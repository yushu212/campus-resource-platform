"""M2 application limits and student violation appeals."""

from datetime import datetime, timedelta

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from campus_app.models import Reservation, RoleDefinition, User

from .conftest import login
from .test_business_flows import future_start


def add_violation(sessions, user_name: str, reservation_id: str) -> None:
    start = datetime.fromisoformat(future_start())
    end = start + timedelta(hours=1)
    with sessions() as db:
        user = db.scalar(select(User).where(User.username == user_name))
        db.add(
            Reservation(
                id=reservation_id,
                user_id=user.id,
                seat_id="A01",
                start_at=start,
                end_at=end,
                duration_hours=1,
                status="expired",
                violation=True,
            )
        )
        db.commit()


def application_payload(attendee_count: int = 1, room_id: str = "C201") -> dict:
    start = future_start()
    return {
        "room_id": room_id,
        "start_at": start,
        "end_at": start[:10] + "T12:00",
        "purpose": "Student group meeting",
        "attendee_count": attendee_count,
    }


def test_three_violations_block_and_approved_appeal_releases_one(system):
    client, sessions = system
    for number in range(3):
        add_violation(sessions, "student", f"NO-SHOW-{number}")

    login(client, "student")
    blocked = client.post("/api/v1/classroom-applications", json=application_payload())
    assert blocked.status_code == 403
    assert "3 次" in blocked.json()["detail"]

    response = client.post(
        "/api/v1/reservations/NO-SHOW-0/violation-appeals",
        json={"reason": "I was at the room but the screen was offline."},
    )
    assert response.status_code == 201
    appeal_id = response.json()["id"]
    assert (
        client.post(
            "/api/v1/reservations/NO-SHOW-0/violation-appeals",
            json={"reason": "Submitting the same appeal again."},
        ).status_code
        == 409
    )

    login(client, "approver1")
    assert (
        client.post(
            f"/api/v1/violation-appeals/{appeal_id}/decision",
            json={"decision": "approve", "comment": "Checked the room log."},
        ).json()["status"]
        == "approved"
    )
    with sessions() as db:
        assert db.get(Reservation, "NO-SHOW-0").violation is False

    login(client, "student")
    assert (
        client.post("/api/v1/classroom-applications", json=application_payload()).status_code == 201
    )


def test_appeal_permissions_and_classroom_capacity(system):
    client, sessions = system
    add_violation(sessions, "student", "NO-SHOW-CAPACITY")
    login(client, "student2")
    assert (
        client.post(
            "/api/v1/reservations/NO-SHOW-CAPACITY/violation-appeals",
            json={"reason": "This is not my reservation."},
        ).status_code
        == 404
    )

    login(client, "student")
    too_many = client.post(
        "/api/v1/classroom-applications", json=application_payload(attendee_count=4)
    )
    assert too_many.status_code == 422
    assert "容量 3 人" in too_many.json()["detail"]
    assert (
        client.post(
            "/api/v1/classroom-applications",
            json=application_payload(room_id="LIB-1"),
        ).status_code
        == 404
    )


def test_unauthorized_user_cannot_review_appeal(system):
    client, sessions = system
    add_violation(sessions, "student", "NO-SHOW-REVIEW")
    login(client, "student")
    appeal = client.post(
        "/api/v1/reservations/NO-SHOW-REVIEW/violation-appeals",
        json={"reason": "Please review the check-in issue."},
    ).json()
    login(client, "student2")
    response = client.post(
        f"/api/v1/violation-appeals/{appeal['id']}/decision",
        json={"decision": "approve", "comment": "Not authorized."},
    )
    assert response.status_code == 403


def test_migration_adds_appeal_permissions_to_existing_roles(database_url):
    config = Config()
    config.set_main_option("script_location", "backend/migrations")
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "91f3db2c896a")
    engine = create_engine(database_url)
    with Session(engine) as db:
        db.add_all(
            [
                RoleDefinition(code="student", name="学生", permissions=["classroom:create"]),
                RoleDefinition(
                    code="approver_l1", name="一级审批人", permissions=["classroom:approve"]
                ),
            ]
        )
        db.commit()
    command.upgrade(config, "head")
    with Session(engine) as db:
        permissions = {
            role.code: role.permissions for role in db.scalars(select(RoleDefinition)).all()
        }
    engine.dispose()
    assert "reservation:appeal_own" in permissions["student"]
    assert "classroom:appeal_review" in permissions["approver_l1"]
