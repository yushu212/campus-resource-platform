"""M1 module behavior tests: user overlap mutex, socket types, advance horizon, and QR check-in."""

from __future__ import annotations

import ast
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine, func, select, text

from campus_app.clock import now_local
from campus_app.models import AuditEvent, Reservation, User
from campus_app.security import daily_room_code

from .conftest import login, serve_http
from .test_business_flows import future_start


def test_m1_blocks_same_user_overlapping_seats_but_allows_adjacent_and_cancelled(system) -> None:
    """Invariant I2: one student cannot hold two seats in overlapping slots, even across rooms."""
    client, _sessions = system
    login(client, "student")
    start = datetime.fromisoformat(future_start())

    first = client.post(
        "/api/v1/reservations",
        json={"seat_id": "A01", "start_at": start.isoformat(), "duration_hours": 2},
    )
    assert first.status_code == 201
    first_id = first.json()["id"]

    # Overlapping window (11:00-13:00 vs 10:00-12:00) on a different seat -> must reject with 409
    overlap_same_room = client.post(
        "/api/v1/reservations",
        json={
            "seat_id": "A02",
            "start_at": (start + timedelta(hours=1)).isoformat(),
            "duration_hours": 2,
        },
    )
    assert overlap_same_room.status_code == 409
    detail = overlap_same_room.json()["detail"]
    assert detail["source"]["module"] == "M1"
    assert detail["source"]["source_id"] == first_id

    # Overlapping window in a completely different room -> must also reject with 409
    overlap_other_room = client.post(
        "/api/v1/reservations",
        json={"seat_id": "C201-01", "start_at": start.isoformat(), "duration_hours": 1},
    )
    assert overlap_other_room.status_code == 409
    assert overlap_other_room.json()["detail"]["source"]["source_id"] == first_id

    # Another student can book A02 in that same overlapping window
    with TestClient(client.app) as other:
        login(other, "student2")
        other_resp = other.post(
            "/api/v1/reservations",
            json={
                "seat_id": "A02",
                "start_at": (start + timedelta(hours=1)).isoformat(),
                "duration_hours": 2,
            },
        )
        assert other_resp.status_code == 201

    # Half-open interval [10:00, 12:00) followed by [12:00, 14:00) on another seat -> allowed
    adjacent = client.post(
        "/api/v1/reservations",
        json={
            "seat_id": "A03",
            "start_at": (start + timedelta(hours=2)).isoformat(),
            "duration_hours": 2,
        },
    )
    assert adjacent.status_code == 201

    # Once the 10:00-12:00 booking is cancelled, the student can book a different seat at 10:00-12:00
    assert client.post(f"/api/v1/reservations/{first_id}/cancel").status_code == 200
    rebooked = client.post(
        "/api/v1/reservations",
        json={"seat_id": "C201-01", "start_at": start.isoformat(), "duration_hours": 2},
    )
    assert rebooked.status_code == 201


def test_m1_concurrent_same_user_cross_room_race_allows_only_one_booking(system) -> None:
    """Concurrent requests by the same student across different rooms must serialize via User lock."""
    client, sessions = system
    login(client, "student")
    start = future_start()
    gate = Barrier(2)

    def attempt(browser: TestClient, seat_id: str) -> int:
        gate.wait(timeout=5)
        return browser.post(
            "/api/v1/reservations",
            json={"seat_id": seat_id, "start_at": start, "duration_hours": 2},
        ).status_code

    with TestClient(client.app) as second_tab, ThreadPoolExecutor(max_workers=2) as pool:
        login(second_tab, "student")
        fut_a = pool.submit(attempt, client, "A01")
        fut_b = pool.submit(attempt, second_tab, "C201-01")
        statuses = sorted([fut_a.result(), fut_b.result()])

    assert statuses == [201, 409]
    with sessions() as db:
        active_count = db.scalar(
            select(func.count()).select_from(Reservation).where(Reservation.status == "confirmed")
        )
        assert active_count == 1


def test_m1_power_type_fixed_track_none_filtering_and_admin_creation(system) -> None:
    """Attachment 1 Item 7: fixed socket vs. mobile track socket tagging and search filters."""
    client, _sessions = system
    login(client, "admin")

    track_created = client.post(
        "/api/v1/admin/seats",
        json={
            "id": "A04",
            "room_id": "LIB-1",
            "label": "A04-导轨",
            "power_type": "track",
            "accessible": False,
        },
    )
    assert track_created.status_code == 201
    assert track_created.json()["power_type"] == "track"
    assert track_created.json()["has_power"] is True

    fixed_acc_created = client.post(
        "/api/v1/admin/seats",
        json={
            "id": "A05",
            "room_id": "LIB-1",
            "label": "A05-固定无障碍",
            "power_type": "fixed",
            "accessible": True,
        },
    )
    assert fixed_acc_created.status_code == 201
    assert fixed_acc_created.json()["power_type"] == "fixed"

    login(client, "student")
    day = future_start()[:10]

    track_only = client.get(
        "/api/v1/seats",
        params={"date": day, "start_time": "10:00", "duration_hours": 1, "power_type": "track"},
    )
    assert track_only.status_code == 200
    track_ids = [s["id"] for s in track_only.json()["seats"]]
    assert track_ids == ["A04"]
    assert track_only.json()["seats"][0]["power_label"] == "移动导轨插座"

    fixed_only = client.get(
        "/api/v1/seats",
        params={"date": day, "start_time": "10:00", "duration_hours": 1, "power_type": "fixed"},
    )
    assert fixed_only.status_code == 200
    fixed_ids = {s["id"] for s in fixed_only.json()["seats"]}
    assert fixed_ids == {"A01", "A05"}

    none_only = client.get(
        "/api/v1/seats",
        params={"date": day, "start_time": "10:00", "duration_hours": 1, "power_type": "none"},
    )
    assert none_only.status_code == 200
    assert all(
        s["has_power"] is False and s["power_type"] == "none" for s in none_only.json()["seats"]
    )

    all_powered = client.get(
        "/api/v1/seats",
        params={"date": day, "start_time": "10:00", "duration_hours": 1, "has_power": "true"},
    )
    assert {s["id"] for s in all_powered.json()["seats"]} == {"A01", "A04", "A05"}

    invalid_type = client.get(
        "/api/v1/seats",
        params={"date": day, "start_time": "10:00", "duration_hours": 1, "power_type": "wireless"},
    )
    assert invalid_type.status_code == 422


def test_m1_max_advance_days_configurable_horizon_and_audit(system) -> None:
    """Verify configurable advance-booking horizon (default 7 days) and audit logging."""
    client, sessions = system
    login(client, "student")
    base = now_local().replace(hour=10, minute=0, second=0, microsecond=0)

    pub = client.get("/api/v1/public-settings")
    assert pub.status_code == 200
    assert pub.json()["max_advance_days"] == 7

    too_far = client.post(
        "/api/v1/reservations",
        json={
            "seat_id": "A01",
            "start_at": (base + timedelta(days=8)).isoformat(),
            "duration_hours": 1,
        },
    )
    assert too_far.status_code == 422

    within_limit = client.post(
        "/api/v1/reservations",
        json={
            "seat_id": "A01",
            "start_at": (base + timedelta(days=7)).isoformat(),
            "duration_hours": 1,
        },
    )
    assert within_limit.status_code == 201

    login(client, "admin")
    updated = client.put(
        "/api/v1/admin/settings",
        json={"max_booking_hours": 4, "max_advance_days": 14},
    )
    assert updated.status_code == 200
    assert updated.json()["max_advance_days"] == 14

    login(client, "student")
    ten_days = client.post(
        "/api/v1/reservations",
        json={
            "seat_id": "A02",
            "start_at": (base + timedelta(days=10)).isoformat(),
            "duration_hours": 1,
        },
    )
    assert ten_days.status_code == 201

    fifteen_days = client.post(
        "/api/v1/reservations",
        json={
            "seat_id": "A03",
            "start_at": (base + timedelta(days=15)).isoformat(),
            "duration_hours": 1,
        },
    )
    assert fifteen_days.status_code == 422

    with sessions() as db:
        audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "setting.updated",
                AuditEvent.entity_id == "max_advance_days",
            )
        )
        assert audit is not None
        assert audit.details == {"from": 7, "to": 14}


def test_m1_screen_dynamic_qr_svg_and_quick_qr_checkin_lifecycle(system, monkeypatch) -> None:
    """Attachment 1 Item 3: room screen daily QR SVG generation and scanned QR check-in rules."""
    client, sessions = system
    login(client, "admin")
    token_resp = client.post("/api/v1/admin/rooms/LIB-1/screen-token")
    assert token_resp.status_code == 200
    screen_token = token_resp.json()["screen_token"]

    screen_data = client.get(
        "/api/v1/rooms/LIB-1/screen-code",
        params={"origin": "http://127.0.0.1:8000"},
        headers={"Authorization": f"Bearer {screen_token}"},
    )
    assert screen_data.status_code == 200
    assert screen_data.headers["cache-control"] == "no-store"
    body = screen_data.json()
    assert body["qr_target"] == f"http://127.0.0.1:8000/?checkin_room=LIB-1&code={body['code']}"
    assert body["qr_svg"].startswith("<svg") and "<path " in body["qr_svg"]

    # Overlong reverse-proxy origin (>134 UTF-8 bytes) must fall back to checkin_path instead of 500
    long_origin = "https://" + ("gateway-" * 18) + "campus.example.edu.cn"
    fallback_screen = client.get(
        "/api/v1/rooms/LIB-1/screen-code",
        params={"origin": long_origin},
        headers={"Authorization": f"Bearer {screen_token}"},
    )
    assert fallback_screen.status_code == 200
    assert fallback_screen.json()["qr_target"] == fallback_screen.json()["checkin_path"]
    assert fallback_screen.json()["qr_svg"].startswith("<svg")

    login(client, "student")
    start = datetime.fromisoformat(future_start())
    booked = client.post(
        "/api/v1/reservations",
        json={"seat_id": "A02", "start_at": start.isoformat(), "duration_hours": 2},
    )
    assert booked.status_code == 201
    rid = booked.json()["id"]
    day_code = daily_room_code("LIB-1", start.date())
    other_room_code = daily_room_code("C201", start.date())

    # 1. Before start_at -> 409 too early
    monkeypatch.setattr("campus_app.routers.m1.now_local", lambda: start - timedelta(minutes=5))
    early = client.post(
        "/api/v1/reservations/qr-check-in",
        json={"room_id": "LIB-1", "code": day_code},
    )
    assert early.status_code == 409

    # 2. Within check-in window: wrong code or wrong room QR rejected with 403
    monkeypatch.setattr("campus_app.routers.m1.now_local", lambda: start + timedelta(minutes=4))
    forged = client.post(
        "/api/v1/reservations/qr-check-in",
        json={"room_id": "LIB-1", "code": "WRONGCOD"},
    )
    assert forged.status_code == 403

    cross_room = client.post(
        "/api/v1/reservations/qr-check-in",
        json={"room_id": "LIB-1", "code": other_room_code},
    )
    assert cross_room.status_code == 403

    # 3. Valid scanned QR payload checks in the active reservation automatically
    ok = client.post(
        "/api/v1/reservations/qr-check-in",
        json={"room_id": "LIB-1", "code": day_code},
    )
    assert ok.status_code == 200
    assert ok.json()["id"] == rid
    assert ok.json()["status"] == "checked_in"

    # Duplicate scan while already checked_in must return 409 (already checked in), not a confusing 404
    duplicate_scan = client.post(
        "/api/v1/reservations/qr-check-in",
        json={"room_id": "LIB-1", "code": day_code},
    )
    assert duplicate_scan.status_code == 409
    assert "已完成签到" in duplicate_scan.json()["detail"]

    with sessions() as db:
        qr_audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "reservation.checked_in",
                AuditEvent.entity_id == rid,
            )
        )
        assert qr_audit is not None
        assert qr_audit.details.get("channel") == "qr"

    # 4. Overdue (> 15 min) reservation scanned via QR expires and records violation
    late_start = start.replace(hour=14)
    monkeypatch.setattr("campus_app.routers.m1.now_local", lambda: start + timedelta(minutes=5))
    late_booking = client.post(
        "/api/v1/reservations",
        json={"seat_id": "A03", "start_at": late_start.isoformat(), "duration_hours": 1},
    )
    assert late_booking.status_code == 201
    late_id = late_booking.json()["id"]

    monkeypatch.setattr(
        "campus_app.routers.m1.now_local", lambda: late_start + timedelta(minutes=16)
    )
    overdue_scan = client.post(
        "/api/v1/reservations/qr-check-in",
        json={"room_id": "LIB-1", "code": day_code},
    )
    assert overdue_scan.status_code == 409
    with sessions() as db:
        expired_row = db.get(Reservation, late_id)
        assert expired_row is not None
        assert expired_row.status == "expired"
        assert expired_row.violation is True


def test_m1_cross_month_history_rebooking_and_package_boundary_isolation(system) -> None:
    """Verify cross-month original-seat reuse and strict M1 package import isolation."""
    client, sessions = system
    past_start = datetime.fromisoformat(future_start()) - timedelta(days=70)
    with sessions.begin() as db:
        student = db.scalar(select(User).where(User.username == "student"))
        db.add(
            Reservation(
                id="RSV-OLD-70D",
                user_id=student.id,
                seat_id="A01",
                start_at=past_start,
                end_at=past_start + timedelta(hours=2),
                duration_hours=2,
                status="checked_in",
            )
        )

    login(client, "student")
    history = client.get("/api/v1/reservations")
    assert history.status_code == 200
    old_record = next(item for item in history.json() if item["id"] == "RSV-OLD-70D")
    rebook = client.post(
        "/api/v1/reservations",
        json={
            "seat_id": old_record["seat_id"],
            "start_at": future_start(),
            "duration_hours": old_record["duration_hours"],
        },
    )
    assert rebook.status_code == 201
    assert rebook.json()["seat_id"] == "A01"

    # AST static guard: m1_seat package must never import M2, M3, Agent, or internal hold client/service
    m1_dir = Path(__file__).resolve().parents[1] / "campus_app" / "modules" / "m1_seat"
    forbidden_prefixes = (
        "campus_app.routers.m2",
        "campus_app.routers.m3",
        "campus_app.routers.agent",
        "campus_app.modules.m2_classroom",
        "campus_app.modules.m3_maintenance",
        "campus_app.modules.agent_gateway",
        "campus_app.resource_client",
        "campus_app.resource_service",
    )
    for py_file in m1_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden_prefixes), (
                        f"{py_file.name} illegally imports {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden_prefixes), (
                    f"{py_file.name} illegally imports from {node.module}"
                )


def test_m1_alembic_upgrade_backfills_legacy_powered_seats(tmp_path, monkeypatch) -> None:
    """Verify upgrading from initial schema preserves legacy seats and backfills power_type."""
    db_url = f"sqlite:///{(tmp_path / 'legacy_m1.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr("campus_app.config.DATABASE_URL", db_url)

    cfg = Config("backend/alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "24d3005ea3f6")

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO rooms (id, name, area, room_type, capacity, open_time, close_time, active) "
                    "VALUES ('OLD-R1', '旧版自习室', '南区', 'study', 10, '08:00', '22:00', 1)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO seats (id, room_id, label, has_power, accessible, active) VALUES "
                    "('OLD-S1', 'OLD-R1', 'S1', 1, 0, 1), "
                    "('OLD-S2', 'OLD-R1', 'S2', 0, 0, 1)"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    try:
        with engine.connect() as conn:
            rows = dict(
                conn.execute(
                    text("SELECT id, power_type FROM seats WHERE room_id = 'OLD-R1'")
                ).all()
            )
            assert rows == {"OLD-S1": "fixed", "OLD-S2": "none"}
    finally:
        engine.dispose()

    # Verify rollback downgrade -> re-upgrade round-trip succeeds cleanly
    command.downgrade(cfg, "6cb13fe2a19d")
    command.upgrade(cfg, "head")


def test_m1_qr_for_update_query_avoids_postgresql_outer_join(system, monkeypatch) -> None:
    """Compile every live FOR UPDATE query in M1 booking & QR check-in under PostgreSQL dialect to forbid OUTER JOIN."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.orm import Session
    from sqlalchemy.sql import Select

    client, _sessions = system
    captured_pg_for_update_sql: list[str] = []
    orig_scalars = Session.scalars
    orig_scalar = Session.scalar

    def assert_pg_for_update_safe(statement) -> None:
        if isinstance(statement, Select) and statement._for_update_arg is not None:
            pg_sql = str(statement.compile(dialect=postgresql.dialect())).upper()
            assert "OUTER JOIN" not in pg_sql, (
                f"PostgreSQL rejects FOR UPDATE with OUTER JOIN:\n{pg_sql}"
            )
            captured_pg_for_update_sql.append(pg_sql)

    def checked_scalars(self, statement, *args, **kwargs):
        assert_pg_for_update_safe(statement)
        return orig_scalars(self, statement, *args, **kwargs)

    def checked_scalar(self, statement, *args, **kwargs):
        assert_pg_for_update_safe(statement)
        return orig_scalar(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "scalars", checked_scalars)
    monkeypatch.setattr(Session, "scalar", checked_scalar)

    login(client, "student")
    start = datetime.fromisoformat(future_start())
    booked = client.post(
        "/api/v1/reservations",
        json={"seat_id": "A01", "start_at": start.isoformat(), "duration_hours": 1},
    )
    assert booked.status_code == 201
    monkeypatch.setattr("campus_app.routers.m1.now_local", lambda: start + timedelta(minutes=2))
    resp = client.post(
        "/api/v1/reservations/qr-check-in",
        json={"room_id": "LIB-1", "code": daily_room_code("LIB-1", start.date())},
    )
    assert resp.status_code == 200
    assert len(captured_pg_for_update_sql) >= 3
    assert all("FOR UPDATE" in sql for sql in captured_pg_for_update_sql)


@pytest.mark.skipif(
    os.getenv("RUN_BROWSER_TESTS") != "1",
    reason="enable with RUN_BROWSER_TESTS=1 and an installed Chromium",
)
def test_m1_browser_screen_qr_renders_and_one_click_scan_checkin(system) -> None:
    """Browser E2E: room screen renders daily code + SVG QR, and scanned link scrubs URL and checks in."""
    client, sessions = system
    login(client, "admin")
    screen_token = client.post("/api/v1/admin/rooms/LIB-1/screen-token").json()["screen_token"]
    now = now_local()
    with sessions.begin() as db:
        student = db.scalar(select(User).where(User.username == "student"))
        db.add(
            Reservation(
                id="RSV-QR-E2E",
                user_id=student.id,
                seat_id="A01",
                start_at=now - timedelta(minutes=3),
                end_at=now + timedelta(minutes=57),
                duration_hours=1,
                status="confirmed",
            )
        )

    with serve_http(client.app) as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(timezone_id="Asia/Shanghai")
        page.goto(f"{url}/screen.html?room_id=LIB-1")
        page.locator("#screen-token").fill(screen_token)
        page.locator("#token-form button[type=submit]").click()
        expect(page.locator("#daily-code")).to_have_text(daily_room_code("LIB-1", now.date()))
        expect(page.locator("#screen-qr-svg svg")).to_be_visible()

        # Simulate student phone scanning QR jump URL -> login -> URL code scrubbed -> 1-click check-in
        page.locator("#qr-jump-preview").click()
        expect(page).to_have_url(f"{url}/")
        page.locator("#username").fill("student")
        page.locator("#password").fill("demo-pass-123")
        page.locator("#login-form button[type=submit]").click()
        expect(page.locator("#qr-checkin-banner")).to_be_visible()
        page.locator("#confirm-qr-checkin").click()
        expect(page.locator("#page-message")).to_contain_text("扫码签到成功")
        browser.close()

    with sessions() as db:
        checked = db.get(Reservation, "RSV-QR-E2E")
        assert checked is not None and checked.status == "checked_in"
