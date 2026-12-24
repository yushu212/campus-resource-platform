"""Contract and behavior tests for the two-stage Agent Gateway (Member F).

All tests run against a real Alembic-migrated database (SQLite or PostgreSQL
via TEST_POSTGRES_URL) with zero mocks of business or permission logic.
"""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import func, select

from campus_app.clock import now_local
from campus_app.models import (
    AuditEvent,
    ClassroomApplication,
    PendingAgentAction,
    Reservation,
    Room,
    Seat,
    WorkOrder,
)

from .conftest import login, serve_http
from .test_business_flows import future_start

REPO_ROOT = Path(__file__).resolve().parents[2]
DSH_PLUGIN_DIR = REPO_ROOT / "optional-agent" / "dsh-campus-resource"


def _tomorrow_hour(hour: int) -> str:
    return (
        (now_local() + timedelta(days=1))
        .replace(hour=hour, minute=0, second=0, microsecond=0)
        .isoformat()
    )


def test_agent_capabilities_reflect_live_rbac_permissions(system) -> None:
    client, _sessions = system
    assert client.get("/api/v1/agent/capabilities").status_code == 401

    login(client, "student")
    student_caps = client.get("/api/v1/agent/capabilities")
    assert student_caps.status_code == 200
    body = student_caps.json()
    assert body["confirmation_policy"]["direct_write_allowed"] is False
    assert body["confirmation_policy"]["requires_explicit_user_confirmation"] is True
    assert set(body["allowed_actions"]) == {
        "reserve_seat",
        "submit_room_application",
        "report_fault",
        "cancel_reservation",
        "cancel_classroom_application",
        "cancel_work_order",
    }
    assert "/api/v1/rooms" in body["public_read_endpoints"]

    login(client, "repair")
    repair_caps = client.get("/api/v1/agent/capabilities").json()
    assert "reserve_seat" not in repair_caps["allowed_actions"]
    assert "submit_room_application" not in repair_caps["allowed_actions"]
    assert repair_caps["action_contracts"]["reserve_seat"]["allowed"] is False


@pytest.mark.parametrize(
    ("action_type", "payload", "expected_missing"),
    [
        ("reserve_seat", {"seat_id": "A01"}, "start_at"),
        ("reserve_seat", {"start_at": "2099-01-01T10:00:00", "duration_hours": 1}, "seat_id"),
        ("submit_room_application", {"room_id": "C201"}, "purpose"),
        ("report_fault", {"title": "Broken lamp", "description": "Lamp flickers badly"}, "seat_id"),
        ("cancel_reservation", {}, "reservation_id"),
        ("cancel_classroom_application", {"application_id": "   "}, "application_id"),
        ("cancel_work_order", {}, "work_order_id"),
    ],
)
def test_agent_preview_rejects_incomplete_payload_for_clarification(
    system, action_type: str, payload: dict, expected_missing: str
) -> None:
    client, sessions = system
    login(client, "student")
    response = client.post(
        "/api/v1/agent/actions/preview",
        json={"action_type": action_type, "payload": payload},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["needs_clarification"] is True
    assert any(expected_missing in field for field in detail["missing_fields"])
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(PendingAgentAction)) == 0
        assert db.scalar(select(func.count()).select_from(Reservation)) == 0


def test_agent_preview_confirm_cancel_and_list_for_all_six_actions(system) -> None:
    client, sessions = system
    login(client, "student")
    start_10 = _tomorrow_hour(10)
    end_12 = _tomorrow_hour(12)

    # 1. reserve_seat: preview does not write, confirm creates reservation, cancel_reservation removes it
    seat_preview = client.post(
        "/api/v1/agent/actions/preview",
        json={
            "action_type": "reserve_seat",
            "payload": {"seat_id": "A01", "start_at": start_10, "duration_hours": 1},
        },
    )
    assert seat_preview.status_code == 201
    seat_action_id = seat_preview.json()["id"]
    assert seat_preview.json()["confirmation_required"] is True

    listed_pending = client.get("/api/v1/agent/actions?status=pending").json()
    assert [item["id"] for item in listed_pending] == [seat_action_id]

    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Reservation)) == 0

    seat_confirmed = client.post(
        f"/api/v1/agent/actions/{seat_action_id}/confirm", json={"confirmed": True}
    )
    assert seat_confirmed.status_code == 200
    reservation_id = seat_confirmed.json()["result"]["id"]

    cancel_rsv_preview = client.post(
        "/api/v1/agent/actions/preview",
        json={"action_type": "cancel_reservation", "payload": {"reservation_id": reservation_id}},
    )
    assert cancel_rsv_preview.status_code == 201
    cancel_rsv_confirm = client.post(
        f"/api/v1/agent/actions/{cancel_rsv_preview.json()['id']}/confirm",
        json={"confirmed": True},
    )
    assert cancel_rsv_confirm.status_code == 200
    assert cancel_rsv_confirm.json()["result"]["status"] == "cancelled"

    # 2. submit_room_application + cancel_classroom_application
    room_preview = client.post(
        "/api/v1/agent/actions/preview",
        json={
            "action_type": "submit_room_application",
            "payload": {
                "room_id": "C201",
                "start_at": start_10,
                "end_at": end_12,
                "purpose": "Software process group discussion",
            },
        },
    )
    assert room_preview.status_code == 201
    room_confirm = client.post(
        f"/api/v1/agent/actions/{room_preview.json()['id']}/confirm",
        json={"confirmed": True},
    )
    assert room_confirm.status_code == 200
    application_id = room_confirm.json()["result"]["id"]

    cancel_app_preview = client.post(
        "/api/v1/agent/actions/preview",
        json={
            "action_type": "cancel_classroom_application",
            "payload": {"application_id": application_id},
        },
    )
    assert cancel_app_preview.status_code == 201
    cancel_app_confirm = client.post(
        f"/api/v1/agent/actions/{cancel_app_preview.json()['id']}/confirm",
        json={"confirmed": True},
    )
    assert cancel_app_confirm.status_code == 200
    assert cancel_app_confirm.json()["result"]["status"] == "cancelled"

    # 3. report_fault + cancel_work_order
    fault_preview = client.post(
        "/api/v1/agent/actions/preview",
        json={
            "action_type": "report_fault",
            "payload": {
                "seat_id": "A02",
                "title": "Desk socket sparks",
                "description": "Power socket under seat A02 is loose and cannot supply power.",
                "severity": "high",
            },
        },
    )
    assert fault_preview.status_code == 201
    fault_confirm = client.post(
        f"/api/v1/agent/actions/{fault_preview.json()['id']}/confirm",
        json={"confirmed": True},
    )
    assert fault_confirm.status_code == 200
    work_order_id = fault_confirm.json()["result"]["id"]

    cancel_wo_preview = client.post(
        "/api/v1/agent/actions/preview",
        json={"action_type": "cancel_work_order", "payload": {"work_order_id": work_order_id}},
    )
    assert cancel_wo_preview.status_code == 201
    cancel_wo_confirm = client.post(
        f"/api/v1/agent/actions/{cancel_wo_preview.json()['id']}/confirm",
        json={"confirmed": True},
    )
    assert cancel_wo_confirm.status_code == 200
    assert cancel_wo_confirm.json()["result"]["status"] == "cancelled"

    with sessions() as db:
        assert db.get(Reservation, reservation_id).status == "cancelled"
        assert db.get(ClassroomApplication, application_id).status == "cancelled"
        assert db.get(WorkOrder, work_order_id).status == "cancelled"


def test_agent_rejection_prevents_execution_and_blocks_later_confirm(system) -> None:
    client, sessions = system
    login(client, "student")
    preview = client.post(
        "/api/v1/agent/actions/preview",
        json={
            "action_type": "reserve_seat",
            "payload": {"seat_id": "A01", "start_at": future_start(), "duration_hours": 1},
        },
    )
    assert preview.status_code == 201
    action_id = preview.json()["id"]

    declined = client.post(
        f"/api/v1/agent/actions/{action_id}/confirm",
        json={"confirmed": False},
    )
    assert declined.status_code == 200
    assert declined.json()["status"] == "cancelled"
    assert declined.json()["executed"] is False

    retry_confirm = client.post(
        f"/api/v1/agent/actions/{action_id}/confirm",
        json={"confirmed": True},
    )
    assert retry_confirm.status_code == 409

    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Reservation)) == 0
        assert (
            db.scalar(
                select(AuditEvent.id).where(
                    AuditEvent.action == "agent_action.cancelled",
                    AuditEvent.entity_id == action_id,
                )
            )
            is not None
        )


def test_agent_expired_preview_cannot_be_confirmed_and_is_marked_expired(system) -> None:
    client, sessions = system
    login(client, "student")
    preview = client.post(
        "/api/v1/agent/actions/preview",
        json={
            "action_type": "reserve_seat",
            "payload": {"seat_id": "A02", "start_at": future_start(), "duration_hours": 1},
        },
    )
    action_id = preview.json()["id"]
    with sessions.begin() as db:
        row = db.get(PendingAgentAction, action_id)
        row.expires_at = now_local() - timedelta(minutes=1)

    status_view = client.get(f"/api/v1/agent/actions/{action_id}").json()
    assert status_view["expired"] is True
    assert status_view["effective_status"] == "expired"
    assert client.get("/api/v1/agent/actions?status=pending").json() == []
    assert [row["id"] for row in client.get("/api/v1/agent/actions?status=expired").json()] == [
        action_id
    ]

    confirmed = client.post(
        f"/api/v1/agent/actions/{action_id}/confirm",
        json={"confirmed": True},
    )
    assert confirmed.status_code == 409
    with sessions() as db:
        assert db.get(PendingAgentAction, action_id).status == "expired"
        assert db.scalar(select(func.count()).select_from(Reservation)) == 0
        assert (
            db.scalar(
                select(AuditEvent.id).where(
                    AuditEvent.action == "agent_action.expired",
                    AuditEvent.entity_id == action_id,
                )
            )
            is not None
        )


def test_agent_action_isolation_and_personal_bearer_token_flow(system) -> None:
    client, sessions = system
    login(client, "student")
    token_resp = client.post("/api/v1/auth/tokens", json={"label": "DSH Student Test"})
    assert token_resp.status_code == 201
    token = token_resp.json()["token"]
    token_id = client.get("/api/v1/auth/tokens").json()[0]["id"]

    # Use a fresh cookie-less HTTP client with ONLY the personal Bearer token (simulating DSH plugin).
    with TestClient(client.app) as dsh_client:
        auth_headers = {"Authorization": f"Bearer {token}"}
        rooms = dsh_client.get("/api/v1/rooms", headers=auth_headers)
        assert rooms.status_code == 200
        assert {room["id"] for room in rooms.json()} >= {"LIB-1", "C201"}

        preview = dsh_client.post(
            "/api/v1/agent/actions/preview",
            headers=auth_headers,
            json={
                "action_type": "reserve_seat",
                "payload": {"seat_id": "A03", "start_at": future_start(), "duration_hours": 1},
            },
        )
        assert preview.status_code == 201
        action_id = preview.json()["id"]

        # Another student cannot inspect, cancel, or confirm this pending action.
        with TestClient(client.app) as other_student:
            login(other_student, "student2")
            assert other_student.get(f"/api/v1/agent/actions/{action_id}").status_code == 404
            assert other_student.get("/api/v1/agent/actions").json() == []
            assert (
                other_student.post(
                    f"/api/v1/agent/actions/{action_id}/confirm", json={"confirmed": True}
                ).status_code
                == 404
            )
            assert (
                other_student.post(f"/api/v1/agent/actions/{action_id}/cancel").status_code == 404
            )

        # Owner confirms via Bearer token.
        confirmed = dsh_client.post(
            f"/api/v1/agent/actions/{action_id}/confirm",
            headers=auth_headers,
            json={"confirmed": True},
        )
        assert confirmed.status_code == 200
        assert confirmed.json()["result"]["seat_id"] == "A03"

        # Revoking the personal token immediately invalidates DSH access.
        assert client.delete(f"/api/v1/auth/tokens/{token_id}").status_code == 204
        assert dsh_client.get("/api/v1/rooms", headers=auth_headers).status_code == 401

    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Reservation)) == 1


def test_agent_preview_blocks_inactive_targets_and_department_rooms(system) -> None:
    client, sessions = system
    with sessions.begin() as db:
        db.add(
            Room(
                id="MED-1",
                name="Medical Faculty Study",
                area="South Campus",
                room_type="study",
                access_scope="department",
                department_id="医学院",
                capacity=1,
                open_time="08:00",
                close_time="22:00",
            )
        )
        db.flush()
        db.add(Seat(id="MED-01", room_id="MED-1", label="MED-01"))
        db.get(Seat, "A03").active = False

    login(client, "student")
    dept_denied = client.post(
        "/api/v1/agent/actions/preview",
        json={
            "action_type": "reserve_seat",
            "payload": {"seat_id": "MED-01", "start_at": future_start(), "duration_hours": 1},
        },
    )
    assert dept_denied.status_code == 404

    inactive_fault = client.post(
        "/api/v1/agent/actions/preview",
        json={
            "action_type": "report_fault",
            "payload": {
                "seat_id": "A03",
                "title": "Inactive seat test",
                "description": "Attempting to report a fault on a deactivated seat.",
            },
        },
    )
    assert inactive_fault.status_code == 404


def test_dsh_plugin_static_isolation_uses_public_http_api_only() -> None:
    """Verify the optional DSH Node package never imports Python or accesses DB directly."""
    if not DSH_PLUGIN_DIR.exists():
        pytest.skip("optional-agent/ is intentionally omitted from the core API container image")
    source_files = [
        DSH_PLUGIN_DIR / "index.js",
        DSH_PLUGIN_DIR / "tools.js",
    ]
    forbidden_tokens = [
        "sqlite3",
        "psycopg",
        "sqlalchemy",
        "campus_app",
        "SELECT ",
        "INSERT ",
        "UPDATE ",
        "DELETE FROM",
        "/internal/v1/",
    ]
    for path in source_files:
        assert path.exists(), f"Missing DSH plugin source: {path}"
        content = path.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            assert token not in content, f"Forbidden direct access token {token!r} found in {path}"
        assert "/api/v1/" in (DSH_PLUGIN_DIR / "tools.js").read_text(encoding="utf-8")


@pytest.mark.skipif(
    os.getenv("RUN_BROWSER_TESTS") != "1",
    reason="enable with RUN_BROWSER_TESTS=1 and an installed Chromium",
)
def test_browser_agent_confirmation_drawer_flow(system) -> None:
    """Verify the Web Agent Assistant confirmation drawer end-to-end in Chromium."""
    client, sessions = system
    with serve_http(client.app) as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(timezone_id="Asia/Shanghai")
        page.goto(url)

        page.locator("#username").fill("student")
        page.locator("#password").fill("demo-pass-123")
        page.locator("#login-form button[type=submit]").click()
        expect(page.locator("#agent-drawer-toggle")).to_be_visible()

        page.locator("#agent-drawer-toggle").click()
        expect(page.locator("#agent-assistant-drawer")).to_be_visible()

        # 1. Verify ambiguous prompt guardrail in Sandbox tab.
        page.locator('[data-agent-tab="sandbox"]').click()
        page.locator('[data-sample-prompt="帮我约间明天下午的教室"]').click()
        expect(page.locator("#agent-ambiguity-result")).to_contain_text("已拦截")

        # 2. Preview a seat booking (does not create a reservation yet).
        page.locator("#agent-seat-id").fill("A02")
        page.locator("#agent-preview-form button[type=submit]").click()
        expect(page.locator("#agent-panel-pending")).to_be_visible()
        expect(page.locator("#agent-pending-badge")).to_have_text("1")
        with sessions() as db:
            assert db.scalar(select(func.count()).select_from(Reservation)) == 0

        # 3. Reject the first preview -> still zero reservations.
        page.locator("[data-agent-cancel]").first.click()
        expect(page.locator("#agent-feedback")).to_contain_text("已拒绝取消")
        with sessions() as db:
            assert db.scalar(select(func.count()).select_from(Reservation)) == 0

        # 4. Preview again and confirm -> creates exactly one reservation.
        page.locator('[data-agent-tab="sandbox"]').click()
        page.locator("#agent-preview-form button[type=submit]").click()
        expect(page.locator("[data-agent-confirm]").first).to_be_visible()
        page.locator("[data-agent-confirm]").first.click()
        expect(page.locator("#agent-feedback")).to_contain_text("确认并执行成功")
        browser.close()

    with sessions() as db:
        rows = db.scalars(select(Reservation)).all()
        assert len(rows) == 1
        assert rows[0].seat_id == "A02"
        assert rows[0].status == "confirmed"


def test_preview_enforces_m1_user_overlap_and_advance_limit(system) -> None:
    client, sessions = system
    login(client, "student")
    payload = {"seat_id": "A01", "start_at": future_start(), "duration_hours": 1}
    booked = client.post("/api/v1/reservations", json=payload)
    assert booked.status_code == 201
    payload["seat_id"] = "A02"
    preview = {"action_type": "reserve_seat", "payload": payload}
    response = client.post("/api/v1/agent/actions/preview", json=preview)
    assert response.status_code == 409
    assert booked.json()["id"] in response.text
    payload["start_at"] = (
        (now_local() + timedelta(days=8))
        .replace(hour=10, minute=0, second=0, microsecond=0)
        .isoformat()
    )
    response = client.post("/api/v1/agent/actions/preview", json=preview)
    assert response.status_code == 422
    assert "提前" in response.text
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(PendingAgentAction)) == 0
