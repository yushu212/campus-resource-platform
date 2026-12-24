"""Member E behavior tests: worker jobs, SMTP transport, audit filtering, and migrations."""

from __future__ import annotations

import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import sessionmaker

from campus_app import domain, worker
from campus_app import seed as seed_module
from campus_app.clock import now_local
from campus_app.models import (
    ClassroomApplication,
    Notification,
    Reservation,
    Room,
    Seat,
    User,
    WorkOrder,
)
from tests.conftest import login

REPO_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = REPO_ROOT / "backend" / "alembic.ini"


class InMemorySmtpTransport:
    """Capture real EmailMessage objects passed to smtplib.SMTP without opening sockets."""

    def __init__(self, sink: list[EmailMessage], fail_send: bool = False) -> None:
        self._sink = sink
        self._fail_send = fail_send

    def __call__(self, host: str, port: int = 0, timeout: float = 15) -> InMemorySmtpTransport:
        self.host = host
        self.port = port
        self.timeout = timeout
        return self

    def __enter__(self) -> InMemorySmtpTransport:
        return self

    def __exit__(self, *_exc) -> None:
        return None

    def starttls(self, **_kwargs) -> None:
        return None

    def login(self, _user: str, _password: str) -> None:
        return None

    def send_message(self, message: EmailMessage) -> dict:
        if self._fail_send:
            raise smtplib.SMTPException("temporary mailbox unavailable")
        self._sink.append(message)
        return {}


def _alembic_config(database_url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def test_admin_audit_multi_dimensional_filters_and_rbac(system) -> None:
    """Only admins can query /admin/audit, and filters narrow results accurately."""
    client, sessions = system

    login(client, "student")
    denied = client.get("/api/v1/admin/audit")
    assert denied.status_code == 403

    start_at = (now_local() + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    booking = client.post(
        "/api/v1/reservations",
        json={"seat_id": "A01", "start_at": start_at.isoformat(), "duration_hours": 1},
    )
    assert booking.status_code == 201, booking.text
    reservation_id = booking.json()["id"]

    login(client, "admin")
    for _ in range(2):
        room_toggle = client.patch("/api/v1/admin/rooms/C201/active", json={"active": False})
        assert room_toggle.status_code == 200

    # Trigger one system-generated audit event via worker timeout
    with sessions() as db:
        student = db.scalar(select(User).where(User.username == "student"))
        assert student is not None
        db.add(
            ClassroomApplication(
                id="APP-AUDIT-1",
                room_id="C201",
                applicant_id=student.id,
                purpose="Audit test",
                start_at=start_at,
                end_at=start_at + timedelta(hours=1),
                status="pending",
                timeout_at=start_at - timedelta(days=2),
            )
        )
        db.commit()

    # Run worker against the test session factory
    original_session_local = worker.SessionLocal
    worker.SessionLocal = sessions
    try:
        worker.process_due_events(now=start_at - timedelta(days=1))
    finally:
        worker.SessionLocal = original_session_local

    by_entity = client.get(
        "/api/v1/admin/audit",
        params={"entity_type": "reservation", "entity_id": reservation_id},
    )
    assert by_entity.status_code == 200
    rows = by_entity.json()
    assert len(rows) == 1
    assert rows[0]["action"] == "reservation.created"
    assert rows[0]["actor_username"] == "student"

    by_action = client.get("/api/v1/admin/audit", params={"action": "room.active"})
    assert by_action.status_code == 200
    assert all("room.active" in item["action"] for item in by_action.json())
    assert [item["entity_id"] for item in by_action.json()] == ["C201"]

    by_system = client.get("/api/v1/admin/audit", params={"actor": "system"})
    assert by_system.status_code == 200
    assert any(item["entity_id"] == "APP-AUDIT-1" for item in by_system.json())
    assert all(item["actor_username"] == "system" for item in by_system.json())

    future_only = client.get(
        "/api/v1/admin/audit",
        params={"from_at": (now_local() + timedelta(days=30)).isoformat()},
    )
    assert future_only.status_code == 200
    assert future_only.json() == []


def test_worker_three_stage_reminders_idempotency_and_smtp_delivery(system, monkeypatch) -> None:
    """Worker delivers real SMTP emails once, respects privacy, and retries failures safely."""
    _client, sessions = system
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    start_at = datetime(2026, 12, 24, 14, 0, 0)
    with sessions() as db:
        student = db.scalar(select(User).where(User.username == "student"))
        student2 = db.scalar(select(User).where(User.username == "student2"))
        admin = db.scalar(select(User).where(User.username == "admin"))
        assert student is not None and student2 is not None and admin is not None

        # Only student opts into email notifications; student2 leaves email blank.
        student.email = "student@campus.example"
        student2.email = None
        admin.email = "admin@campus.example"

        db.add_all(
            [
                Reservation(
                    id="RES-MAIL-1",
                    seat_id="A01",
                    user_id=student.id,
                    start_at=start_at,
                    end_at=start_at + timedelta(hours=2),
                    duration_hours=2,
                    status="confirmed",
                ),
                Reservation(
                    id="RES-NO-EMAIL",
                    seat_id="A02",
                    user_id=student2.id,
                    start_at=start_at,
                    end_at=start_at + timedelta(hours=2),
                    duration_hours=2,
                    status="confirmed",
                ),
                WorkOrder(
                    id="WO-SLA-1",
                    room_id="LIB-1",
                    seat_id="A01",
                    reporter_id=student.id,
                    title="插座打火",
                    severity="urgent",
                    description="Outlet sparks",
                    status="submitted",
                    due_at=start_at - timedelta(minutes=30),
                ),
            ]
        )
        db.commit()

    sent_messages: list[EmailMessage] = []
    monkeypatch.setattr(domain, "SMTP_HOST", "mailpit")
    monkeypatch.setattr(domain, "SMTP_FROM", "noreply@campus.local")
    monkeypatch.setattr(worker, "SMTP_HOST", "mailpit")
    monkeypatch.setattr(worker, "SMTP_PORT", 1025)
    monkeypatch.setattr(worker, "SMTP_FROM", "noreply@campus.local")
    monkeypatch.setattr(worker, "SMTP_STARTTLS", False)
    monkeypatch.setattr(worker, "SMTP_SSL", False)
    monkeypatch.setattr(worker, "SMTP_USERNAME", "")
    monkeypatch.setattr(worker, "SMTP_PASSWORD", "")
    monkeypatch.setattr(smtplib, "SMTP", InMemorySmtpTransport(sent_messages))

    # Stage 1: 15 minutes before start -> reminder + SLA escalation
    first = worker.process_due_events(now=start_at - timedelta(minutes=15))
    assert first["reminders"] == 2
    assert first["escalations"] == 1
    assert first["emails_sent"] == 2  # student reminder + admin escalation; student2 skipped
    assert first["emails_failed"] == 0

    # Repeating at the same timestamp must be idempotent
    repeat = worker.process_due_events(now=start_at - timedelta(minutes=15))
    assert repeat == {
        "reminders": 0,
        "no_shows": 0,
        "expired_applications": 0,
        "escalations": 0,
        "emails_sent": 0,
        "emails_failed": 0,
    }

    # Stage 2: 10 minutes after start -> late check-in reminder
    stage2 = worker.process_due_events(now=start_at + timedelta(minutes=10))
    assert stage2["reminders"] == 2
    assert stage2["emails_sent"] == 1

    # Stage 3: 15 minutes after start -> no-show release + violation persisted in DB
    stage3 = worker.process_due_events(now=start_at + timedelta(minutes=15))
    assert stage3["no_shows"] == 2
    assert stage3["emails_sent"] == 1

    with sessions() as db:
        for res_id in ("RES-MAIL-1", "RES-NO-EMAIL"):
            row = db.get(Reservation, res_id)
            assert row is not None
            assert row.status == "expired"
            assert row.violation is True

    recipients = [str(msg["To"]) for msg in sent_messages]
    assert recipients.count("student@campus.example") == 3
    assert recipients.count("admin@campus.example") == 1
    assert all("student2" not in r for r in recipients)

    # Verify failure path records sanitized error while keeping in-app notice intact
    with sessions() as db:
        student = db.scalar(select(User).where(User.username == "student"))
        assert student is not None
        db.add(
            Notification(
                user_id=student.id,
                kind="reservation",
                title="SMTP failure test",
                message="Should stay visible in app even when SMTP fails.",
                related_id="RES-MAIL-1",
                unique_key="reservation:RES-MAIL-1:smtp-fail-test",
                email_queued_at=start_at,
            )
        )
        db.commit()

    monkeypatch.setattr(smtplib, "SMTP", InMemorySmtpTransport(sent_messages, fail_send=True))
    counts = worker.deliver_pending_emails(now=start_at + timedelta(minutes=20))
    assert counts["emails_failed"] == 1
    assert counts["emails_sent"] == 0

    with sessions() as db:
        notice = db.scalar(
            select(Notification).where(
                Notification.unique_key == "reservation:RES-MAIL-1:smtp-fail-test"
            )
        )
        assert notice is not None
        assert notice.email_sent_at is None
        assert notice.email_attempts == 1
        assert "邮件发送失败" in notice.email_last_error


def test_alembic_single_head_empty_replay_and_data_preserving_upgrade(
    tmp_path: Path, monkeypatch
) -> None:
    """Migrations have a single head, replay cleanly from empty, and preserve existing data."""
    config_probe = _alembic_config(f"sqlite:///{tmp_path / 'probe.db'}")
    script_dir = ScriptDirectory.from_config(config_probe)
    heads = script_dir.get_heads()
    assert len(heads) == 1, f"Multiple Alembic heads detected: {heads}"

    # 1. Empty database full replay + idempotent seed check
    empty_db = tmp_path / "empty.db"
    empty_url = f"sqlite:///{empty_db}"
    monkeypatch.setenv("DATABASE_URL", empty_url)
    command.upgrade(_alembic_config(empty_url), "head")

    empty_engine = create_engine(empty_url)
    tables = set(inspect(empty_engine).get_table_names())
    assert {
        "users",
        "rooms",
        "seats",
        "reservations",
        "classroom_applications",
        "work_orders",
        "resource_holds",
        "notifications",
        "audit_events",
        "app_settings",
        "role_definitions",
    } <= tables

    empty_sessions = sessionmaker(bind=empty_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(seed_module, "SessionLocal", empty_sessions)
    seed_module.seed_demo_data()
    with empty_sessions() as db:
        first_counts = (
            db.scalar(select(func.count(User.id))),
            db.scalar(select(func.count(Room.id))),
            db.scalar(select(func.count(Seat.id))),
        )
    seed_module.seed_demo_data()
    with empty_sessions() as db:
        second_counts = (
            db.scalar(select(func.count(User.id))),
            db.scalar(select(func.count(Room.id))),
            db.scalar(select(func.count(Seat.id))),
        )
    assert first_counts == second_counts and first_counts[0] and first_counts[0] >= 5
    empty_engine.dispose()

    # 2. Data-preserving upgrade from initial schema (24d3005ea3f6) to head
    legacy_db = tmp_path / "legacy_with_data.db"
    legacy_url = f"sqlite:///{legacy_db}"
    monkeypatch.setenv("DATABASE_URL", legacy_url)
    legacy_config = _alembic_config(legacy_url)
    command.upgrade(legacy_config, "24d3005ea3f6")

    legacy_engine = create_engine(legacy_url)
    with legacy_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, username, display_name, password_hash, role, active, created_at) "
                "VALUES (101, 'legacy_student', '存量学生', 'hash', 'student', 1, '2026-10-31 12:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO rooms (id, name, area, room_type, capacity, open_time, close_time, active) "
                "VALUES ('LEGACY-R1', '历史自习室', '北区', 'study', 10, '07:00', '23:00', 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO seats (id, room_id, label, has_power, accessible, active) "
                "VALUES ('LEGACY-S1', 'LEGACY-R1', 'L01', 1, 0, 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO reservations "
                "(id, seat_id, user_id, start_at, end_at, duration_hours, status, checkin_code_hash, violation, created_at) "
                "VALUES ('LEGACY-RES-1', 'LEGACY-S1', 101, "
                "'2026-11-01 09:00:00', '2026-11-01 11:00:00', 2, 'confirmed', 'legacy-hash', 0, '2026-10-31 12:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO notifications "
                "(id, user_id, kind, title, message, related_id, unique_key, created_at) "
                "VALUES (201, 101, 'reservation', '存量通知', '历史记录不应丢失', "
                "'LEGACY-RES-1', 'legacy-key-1', '2026-10-31 12:00:00')"
            )
        )
    legacy_engine.dispose()

    # Upgrade to head while preserving all legacy rows
    command.upgrade(legacy_config, "head")

    upgraded_engine = create_engine(legacy_url)
    with upgraded_engine.connect() as conn:
        user_row = conn.execute(
            text("SELECT username, department_id, email FROM users WHERE id = 101")
        ).one()
        assert user_row == ("legacy_student", None, None)

        res_row = conn.execute(
            text("SELECT id, status, idempotency_key FROM reservations WHERE id = 'LEGACY-RES-1'")
        ).one()
        assert res_row == ("LEGACY-RES-1", "confirmed", None)

        notice_row = conn.execute(
            text("SELECT title, email_attempts, email_last_error FROM notifications WHERE id = 201")
        ).one()
        assert notice_row == ("存量通知", 0, "")
    upgraded_engine.dispose()
