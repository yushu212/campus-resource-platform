"""M3-01 and INT-01: exercise actual HTTP, persistence and the scheduler."""

import os
from datetime import timedelta

import pytest
from sqlalchemy import select

from campus_app import config, worker
from campus_app.clock import now_local
from campus_app.models import AuditEvent, Notification, Reservation, ResourceHold, WorkOrder

from .conftest import login


def report(client, severity="normal", **target):
    reply = client.post(
        "/api/v1/work-orders",
        json={
            "title": "Power socket broken",
            "description": "The socket is sparking.",
            "severity": severity,
            **target,
        },
    )
    assert reply.status_code == 201, reply.text
    return reply.json()


def assign(client, order):
    login(client, "repair")
    path = "/api/v1/work-orders/" + order["id"]
    assert client.post(path + "/assign", json={"assignee_id": 5}).status_code == 200
    return path


def test_sla_deadlines_and_escalation(system):
    client, sessions = system
    login(client, "student")
    for severity, hours in [("low", 48), ("normal", 24), ("high", 8), ("urgent", 2)]:
        order = report(client, severity, seat_id="A01")
        with sessions() as db:
            row = db.get(WorkOrder, order["id"])
            assert row.due_at - row.created_at == timedelta(hours=hours)
            due = row.due_at
    assert worker.process_due_events(due - timedelta(seconds=1))["escalations"] == 0
    assert worker.process_due_events(due)["escalations"] == 1
    assert worker.process_due_events(due)["escalations"] == 0


@pytest.mark.parametrize("whole_room", [False, True])
def test_protection_and_retry(system, whole_room):
    client, sessions = system
    login(client, "student")
    now = now_local()
    with sessions.begin() as db:
        for sid, seat, minutes in [
            ("near", "A01", 5),
            ("neighbor", "A02", 5),
            ("later", "A01", 120),
            ("past", "A01", -65),
            ("using", "A01", -56),
            ("outside", "C201-01", 5),
        ]:
            start = now + timedelta(minutes=minutes)
            db.add(
                Reservation(
                    id=sid,
                    user_id=1,
                    seat_id=seat,
                    start_at=start,
                    end_at=start + timedelta(hours=1),
                    duration_hours=1,
                    status="checked_in" if sid in {"past", "using"} else "confirmed",
                )
            )
    order = report(client, **({"room_id": "LIB-1"} if whole_room else {"seat_id": "A01"}))
    path = assign(client, order)
    for _ in range(2):
        assert client.post(path + "/start").status_code == 200
    with sessions() as db:
        assert db.get(Reservation, "near").status == "maintenance_cancel"
        assert db.get(Reservation, "neighbor").status == (
            "maintenance_cancel" if whole_room else "confirmed"
        )
        assert db.get(Reservation, "outside").status == "confirmed"
        assert db.get(Reservation, "past").status == "checked_in"
        assert db.get(Reservation, "using").status == "maintenance_cancel"
        assert db.get(Reservation, "later").status == "confirmed"
        assert (
            len(db.scalars(select(ResourceHold).where(ResourceHold.source_id == order["id"])).all())
            == 1
        )
        notice = db.scalars(select(Notification).where(Notification.related_id == "near")).one()
        assert "换座" in notice.message and notice.user_id == 1
        assert (
            db.scalars(select(AuditEvent).where(AuditEvent.entity_id == "near"))
            .one()
            .details["source_id"]
            == order["id"]
        )
    assert client.post(path + "/resolve").status_code == 200
    worker.process_due_events(now + timedelta(minutes=104))
    with sessions() as db:
        assert db.get(Reservation, "later").status == "confirmed"
    worker.process_due_events(now + timedelta(minutes=105))
    with sessions() as db:
        assert db.get(Reservation, "later").status == "maintenance_cancel"
    worker.process_due_events(now + timedelta(minutes=136))
    with sessions() as db:
        for rid in ("near", "later"):
            row = db.get(Reservation, rid)
            assert row.status == "maintenance_cancel" and not row.violation
    login(client, "student")
    statuses = {r["id"]: r["status"] for r in client.get("/api/v1/reservations").json()}
    assert statuses["near"] == "cancelled_by_maintenance"
    filtered = client.get("/api/v1/reservations", params={"status": statuses["near"]})
    assert filtered.status_code == 200
    expected = {"near", "using", "later"}
    if whole_room:
        expected.add("neighbor")
    assert {row["id"] for row in filtered.json()} == expected
    release_times = []
    for _ in range(2):
        assert client.post(path + "/accept").status_code == 200
        with sessions() as db:
            hold = db.scalars(
                select(ResourceHold).where(ResourceHold.source_id == order["id"])
            ).one()
            assert not hold.active and hold.released_at is not None
            assert hold.start_at <= hold.released_at < hold.end_at
            release_times.append(hold.released_at)
    assert release_times[0] == release_times[1]
    assert client.post(path + "/rating", json={"rating": 5}).status_code == 200
    assert client.post(path + "/rating", json={"rating": 1}).status_code == 409


def test_network_failure_no_local_fallback(system, monkeypatch):
    client, sessions = system
    login(client, "student")
    path = assign(client, report(client, seat_id="A01"))
    login(client, "student")
    assert client.post(path + "/start").status_code == 403
    login(client, "repair")
    with monkeypatch.context() as m:
        m.setattr(config, "RESOURCE_SERVICE_URL", "http://127.0.0.1:1")
        assert client.post(path + "/start").status_code == 503
    assert client.post(path + "/start").status_code == 200
    assert client.post(path + "/resolve").status_code == 200
    login(client, "student")
    monkeypatch.setattr(config, "RESOURCE_SERVICE_URL", "http://127.0.0.1:1")
    assert client.post(path + "/accept").status_code == 503
    with sessions() as db:
        assert db.scalars(select(ResourceHold)).one().active


@pytest.mark.skipif(os.getenv("RUN_BROWSER_TESTS") != "1", reason="enable with Chromium")
def test_m3_browser(system):
    from playwright.sync_api import expect, sync_playwright

    from .conftest import serve_http

    client, _ = system
    with serve_http(client.app) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))

        def sign_in(user):
            page = browser.new_page(timezone_id="Asia/Shanghai")
            page.set_default_timeout(8000)
            page.goto(url)
            page.fill("#username", user)
            page.fill("#password", "demo-pass-123")
            page.click("#login-form button[type=submit]")
            return page

        student = sign_in("student")
        student.click('[data-action="report-seat"][data-id="A02"]')
        expect(student.locator("#fault-target")).to_have_value("seat:A02")
        student.select_option("#fault-severity", "urgent")
        student.fill("#fault-title", "Power failure")
        student.fill("#fault-description", "The socket is broken.")
        student.click("#work-order-form button")
        orders = student.locator("#work-order-list")
        expect(orders).to_contain_text("剩余")
        student.select_option("#page-repairs .repair-filters select:nth-child(2)", "low")
        expect(orders).to_contain_text("没有符合条件")
        student.select_option("#page-repairs .repair-filters select:nth-child(2)", "urgent")
        expect(orders).to_contain_text("Power failure")
        repair = sign_in("repair")
        repair.click('#main-nav [data-page="operations"]')
        desk = repair.locator("#repair-desk-list")
        for action in ["assign-self", "start-repair", "resolve-repair"]:
            desk.locator(f'[data-action="{action}"]').click()
        expect(desk).to_contain_text("待验收")
        student.click("#refresh-work-orders")
        orders.locator('[data-action="accept-repair"]').click()
        expect(orders).to_contain_text("已验收")
        browser.close()
