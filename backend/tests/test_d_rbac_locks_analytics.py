"""D-01 / D-02 / INT-01. Public routes, real HTTP and durable business state."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from campus_app import config
from campus_app.models import AuditEvent, Reservation, ResourceHold, Seat

from .conftest import login, serve_http
from .test_business_flows import future_start
from .test_course_acceptance import pending_final, room_seats


def approve(client):
    aid = pending_final(client)
    login(client, "approver2")
    response = client.post(
        f"/api/v1/classroom-applications/{aid}/decision", json={"decision": "approve"}
    )
    assert response.status_code == 200, response.text
    return aid


@pytest.mark.parametrize("agent", [False, True])
def test_d_release_is_remote_authorized_and_retryable(system, monkeypatch, agent):
    client, sessions = system
    aid = approve(client)
    url = f"/api/v1/classroom-applications/{aid}/cancel"
    login(client, "student2")
    assert client.post(url).status_code == 404
    login(client, "student")
    body = {}
    if agent:
        preview = client.post(
            "/api/v1/agent/actions/preview",
            json={
                "action_type": "cancel_classroom_application",
                "payload": {"application_id": aid},
            },
        )
        assert preview.status_code == 201
        url = f"/api/v1/agent/actions/{preview.json()['id']}/confirm"
        body = {"confirmed": True}
    with monkeypatch.context() as patch:
        patch.setattr(config, "RESOURCE_SERVICE_URL", "http://127.0.0.1:1")
        assert client.post(url, json=body).status_code == 503
    assert all(s["blocked_by"]["source_id"] == aid for s in room_seats(client))
    query = select(ResourceHold).where(ResourceHold.source_id == aid)
    with sessions() as db:
        original = db.scalars(query).one()
        assert original.active and original.released_at is None
        scheduled_end = original.end_at
    release_times = []
    for _ in range(2):
        reply = client.post(url, json=body)
        assert reply.status_code == 200, reply.text
        data = reply.json()
        assert (data["result"] if agent else data)["status"] == "cancelled"
        with sessions() as db:
            hold = db.scalars(query).one()
            assert not hold.active and hold.end_at == scheduled_end
            assert hold.released_at is not None
            release_times.append(hold.released_at)
    assert release_times[0] == release_times[1]
    assert all(s["available"] for s in room_seats(client))
    with sessions() as db:
        assert db.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "classroom_application.cancelled", AuditEvent.entity_id == aid
            )
        ).one()


def test_d_analytics_capacity_by_seat_minutes(system):
    client, sessions = system
    login(client, "student")
    url = "/api/v1/admin/analytics?date=" + future_start()[:10]
    assert client.get(url).status_code == 403
    assert client.get("/api/v1/admin/resources").status_code == 403
    assert (
        client.post(
            "/api/v1/reservations",
            json={"seat_id": "A01", "start_at": future_start(), "duration_hours": 1},
        ).status_code
        == 201
    )
    approve(client)
    start = datetime.fromisoformat(future_start())
    with sessions.begin() as db:
        for idx, kind, target in [(1, "seat", "A01"), (2, "room", "LIB-1")]:
            db.add(
                ResourceHold(
                    resource_type=kind,
                    resource_id=target,
                    module="M3",
                    source_id=f"WO-{idx}",
                    start_at=start,
                    end_at=start + timedelta(minutes=30),
                    reason="test",
                    active=True,
                )
            )
        db.add(
            Reservation(
                id="ended",
                user_id=1,
                seat_id="A02",
                start_at=start - timedelta(days=3),
                end_at=start - timedelta(days=3, hours=-1),
                duration_hours=1,
                status="checked_in",
            )
        )
    login(client, "admin")
    assert client.get("/api/v1/admin/overview").json()["active_reservations"] == 1
    response = client.get(url)
    assert response.status_code == 200, response.text
    assert "user_id" not in response.text and "WO-1" not in response.text
    stats = response.json()
    rooms = {r["id"]: r for r in stats["rooms"]}
    assert rooms["LIB-1"]["maintenance_minutes"] == 90
    assert rooms["LIB-1"]["booked_minutes"] == 30
    assert rooms["C201"]["booked_minutes"] == 360
    assert stats["summary"]["available_minutes"] == (16 + 14) * 3 * 60 - 90
    assert stats["summary"]["booked_minutes"] == 390
    assert stats["summary"]["utilization_pct"] == round(390 / 5310 * 100, 2)
    assert stats["hourly"][10]["booked_minutes"] == 210
    assert client.get(url + "&room_id=C201").json()["summary"]["booked_minutes"] == 360
    assert client.get(url + "&room_id=unknown").status_code == 404
    assert client.get("/api/v1/admin/analytics?date=invalid").status_code == 422


@pytest.mark.parametrize("scope", ["rooms/LIB-1", "seats/A01"])
def test_d_disable_serializes_with_booking_and_preserves_history(system, scope):
    client, sessions = system
    login(client, "student")
    url = f"/api/v1/admin/{scope}/active"
    assert client.patch(url, json={"active": False}).status_code == 403
    payload = {"seat_id": "A01", "start_at": future_start(), "duration_hours": 1}
    ready = Barrier(2)

    def attempt(method, *args, **kwargs):
        ready.wait(timeout=5)
        return method(*args, **kwargs)

    with TestClient(client.app) as admin, ThreadPoolExecutor(2) as pool:
        login(admin, "admin")
        toggle = pool.submit(attempt, admin.patch, url, json={"active": False})
        booking = pool.submit(attempt, client.post, "/api/v1/reservations", json=payload)
        result = booking.result()
        if result.status_code == 201:
            assert toggle.result().status_code == 409
            assert (
                client.post(f"/api/v1/reservations/{result.json()['id']}/cancel").status_code == 200
            )
            assert admin.patch(url, json={"active": False}).status_code == 200
        else:
            assert result.status_code in {404, 409}
            assert toggle.result().status_code == 200
        assert client.post("/api/v1/reservations", json=payload).status_code in {404, 409}
        assert admin.patch(url, json={"active": True}).status_code == 200
        assert client.post("/api/v1/reservations", json=payload).status_code == 201
    with sessions() as db:
        assert db.get(Seat, "A01").active
        assert (
            len(
                db.scalars(
                    select(AuditEvent).where(
                        AuditEvent.entity_id == scope.split("/")[1],
                        AuditEvent.action.like("%.active_changed"),
                    )
                ).all()
            )
            == 2
        )


@pytest.mark.skipif(os.getenv("RUN_BROWSER_TESTS") != "1", reason="enable with Chromium")
def test_d_dashboard_browser(system):
    from playwright.sync_api import expect, sync_playwright

    client, _ = system
    approve(client)
    with serve_http(client.app) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(timezone_id="Asia/Shanghai")
        page.goto(url)
        page.fill("#username", "admin")
        page.fill("#password", "demo-pass-123")
        page.click("#login-form button[type=submit]")
        page.click('#main-nav [data-page="admin"]')
        expect(page.locator("#analytics-result strong")).to_be_visible()
        page.locator("#analytics-date").fill(future_start()[:10])
        page.locator("#analytics-room").select_option("C201")
        expect(page.locator("#analytics-result")).to_contain_text("14.29%")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.locator("#analytics").evaluate("el=>el.scrollWidth <= el.clientWidth+1")
        page.on("dialog", lambda dialog: dialog.accept())
        page.click("#resource-switch summary")
        page.select_option("#resource-room", "LIB-1")
        page.select_option("#resource-seat", "A02")
        page.click("#resource-toggle")
        expect(page.locator("#resource-toggle")).to_have_text("启用座位")
        page.click("#resource-toggle")
        expect(page.locator("#resource-toggle")).to_have_text("停用座位")
        browser.close()


def test_d_disable_protects_approved_room_and_empty_capacity(system):
    client, _ = system
    aid = approve(client)
    login(client, "admin")
    for scope in ["rooms/C201", "seats/C201-01"]:
        assert (
            client.patch("/api/v1/admin/" + scope + "/active", json={"active": False}).status_code
            == 409
        )
    assert client.post(f"/api/v1/classroom-applications/{aid}/cancel").status_code == 200
    for seat in ["C201-01", "C201-02", "C201-03"]:
        assert (
            client.patch(f"/api/v1/admin/seats/{seat}/active", json={"active": False}).status_code
            == 200
        )
    result = client.get("/api/v1/admin/analytics?room_id=C201").json()
    assert result["summary"]["utilization_pct"] is None
    assert result["summary"]["available_minutes"] == 0
    assert result["rooms"][0]["seats"] == 0


def test_d_m2_contract_rechecks_identity_and_rejects_ended_slot(system, resource_url):
    import httpx

    from campus_app.models import ClassroomApplication

    client, sessions = system
    aid = pending_final(client)
    url = f"{resource_url}/internal/v1/holds/m2/{aid}"
    with httpx.Client(trust_env=False) as wire:
        assert wire.put(url, json={}).status_code == 401
        assert wire.delete(url).status_code == 401
        assert (
            wire.put(
                url,
                json={},
                headers={"Authorization": "Bearer " + client.cookies["campus_session"]},
            ).status_code
            == 403
        )
        with sessions.begin() as db:
            row = db.get(ClassroomApplication, aid)
            row.start_at -= timedelta(days=3)
            row.end_at -= timedelta(days=3)
        login(client, "approver2")
        headers = {"Authorization": "Bearer " + client.cookies["campus_session"]}
        assert wire.put(url, json={}, headers=headers).status_code == 409
        with sessions() as db:
            assert db.get(ClassroomApplication, aid).status == "pending"
            assert db.scalar(select(ResourceHold).where(ResourceHold.source_id == aid)) is None
