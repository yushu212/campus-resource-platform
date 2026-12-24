"""Business operations shared by the HTTP routes, worker, and DSH tools."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from campus_app.clock import now_local
from campus_app.config import (
    SMTP_FROM,
    SMTP_HOST,
)
from campus_app.models import (
    ApiCredential,
    AuditEvent,
    Notification,
    Reservation,
    ResourceHold,
    Room,
    Seat,
    User,
)
from campus_app.modules.m3_maintenance.policy import EXEMPT, PUBLIC_EXEMPT
from campus_app.security import new_token, token_hash

ACTIVE_RESERVATION_STATES = ("confirmed", "checked_in")


def new_id(prefix: str) -> str:
    """Return a readable prefix followed by a unique opaque identifier."""
    return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"


def write_audit(
    db: Session,
    actor_id: int | None,
    action: str,
    entity_type: str,
    entity_id: str,
    details: dict | None = None,
) -> None:
    """Add one audit event to the current database transaction."""
    db.add(
        AuditEvent(
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
        )
    )


def notify(
    db: Session,
    user_id: int,
    kind: str,
    title: str,
    message: str,
    related_id: str,
    unique_key: str,
) -> None:
    """Add an in-app notification only once, even when a worker retries."""
    if db.scalar(select(Notification.id).where(Notification.unique_key == unique_key)):
        return
    recipient = db.scalar(select(User.email).where(User.id == user_id))
    db.add(
        Notification(
            user_id=user_id,
            kind=kind,
            title=title,
            message=message,
            related_id=related_id,
            unique_key=unique_key,
            email_queued_at=now_local() if recipient and SMTP_HOST and SMTP_FROM else None,
        )
    )


def exempt(db, row, source):
    row.status = EXEMPT
    row.violation = False
    write_audit(
        db,
        None,
        "reservation." + PUBLIC_EXEMPT,
        "reservation",
        row.id,
        {"module": "M3", "source_id": source},
    )
    notify(
        db,
        row.user_id,
        "reservation",
        "维修免责取消，请换座",
        f"座位 {row.seat_id} 因维修（工单 {source}）无法使用，预约 {row.id} 已免责取消，不记违约，请换座重新预约。",
        row.id,
        f"reservation:{row.id}:maintenance",
    )


def protect_window(db, hold, current):
    # Unknown completion time: act at the first reminder, not on all future bookings.
    target = (
        Reservation.seat_id == hold.resource_id
        if hold.resource_type == "seat"
        else Reservation.seat_id.in_(select(Seat.id).where(Seat.room_id == hold.resource_id))
    )
    for row in db.scalars(
        select(Reservation)
        .where(
            target,
            Reservation.status.in_(ACTIVE_RESERVATION_STATES),
            Reservation.end_at > hold.start_at,
            Reservation.start_at <= current + timedelta(minutes=15),
        )
        .order_by(Reservation.id)
        .with_for_update()
    ):
        exempt(db, row, hold.source_id)


def protect_if_held(db, row, current):
    if row.status != "confirmed" or row.start_at > current + timedelta(minutes=15):
        return False
    source = db.scalar(
        select(ResourceHold.source_id).where(
            ResourceHold.active.is_(True),
            ResourceHold.module == "M3",
            ResourceHold.start_at < row.end_at,
            ResourceHold.start_at <= current,
            ((ResourceHold.resource_type == "seat") & (ResourceHold.resource_id == row.seat_id))
            | (
                (ResourceHold.resource_type == "room")
                & (
                    ResourceHold.resource_id
                    == select(Seat.room_id).where(Seat.id == row.seat_id).scalar_subquery()
                )
            ),
        )
    )
    if not source:
        return False
    exempt(db, row, source)
    return True


def validate_range(start_at: datetime, end_at: datetime | None = None) -> datetime:
    """Reject aware, past, cross-day, or non-hour booking times."""
    if start_at.tzinfo is not None or (end_at is not None and end_at.tzinfo is not None):
        raise HTTPException(422, "请使用学校本地时间，不要带时区偏移")
    if start_at <= now_local():
        raise HTTPException(422, "预约开始时间必须晚于当前时间")
    if start_at.minute != 0 or start_at.second != 0 or start_at.microsecond != 0:
        raise HTTPException(422, "预约开始时间需要选择整点")
    if end_at is not None:
        if end_at <= start_at:
            raise HTTPException(422, "结束时间必须晚于开始时间")
        if end_at.date() != start_at.date():
            raise HTTPException(422, "预约暂不支持跨天")
        if end_at.minute != 0 or end_at.second != 0 or end_at.microsecond != 0:
            raise HTTPException(422, "结束时间需要选择整点")
    return start_at


def room_hours_allow(room: Room, start_at: datetime, end_at: datetime) -> bool:
    """Return whether a time range fits within a room's daily opening hours."""
    return (
        start_at.strftime("%H:%M") >= room.open_time and end_at.strftime("%H:%M") <= room.close_time
    )


def find_seat_conflict(
    db: Session,
    seat: Seat,
    start_at: datetime,
    end_at: datetime,
    exclude_reservation_id: str | None = None,
) -> dict | None:
    """Return the first active booking/hold that overlaps a seat time range."""
    hold = db.scalar(
        select(ResourceHold)
        .where(
            ResourceHold.active.is_(True),
            ResourceHold.start_at < end_at,
            (ResourceHold.module == "M3") | (ResourceHold.end_at > start_at),
            ((ResourceHold.resource_type == "seat") & (ResourceHold.resource_id == seat.id))
            | ((ResourceHold.resource_type == "room") & (ResourceHold.resource_id == seat.room_id)),
        )
        .order_by((ResourceHold.module == "M3").desc(), ResourceHold.id)
        .limit(1)
    )
    if hold is not None:
        return {"module": hold.module, "source_id": hold.source_id, "reason": hold.reason}
    reservation_query = select(Reservation).where(
        Reservation.seat_id == seat.id,
        Reservation.status.in_(ACTIVE_RESERVATION_STATES),
        Reservation.start_at < end_at,
        Reservation.end_at > start_at,
    )
    if exclude_reservation_id:
        reservation_query = reservation_query.where(Reservation.id != exclude_reservation_id)
    reservation = db.scalar(reservation_query.limit(1))
    if reservation is not None:
        return {
            "module": "M1",
            "source_id": reservation.id,
            "reason": "座位已被个人预约",
        }

    return None


def find_room_conflict(
    db: Session, room: Room, start_at: datetime, end_at: datetime
) -> dict | None:
    """Return the first active booking or hold that uses any part of a room."""
    seat_ids = select(Seat.id).where(Seat.room_id == room.id)
    reservation = db.scalar(
        select(Reservation)
        .where(
            Reservation.seat_id.in_(seat_ids),
            Reservation.status.in_(ACTIVE_RESERVATION_STATES),
            Reservation.start_at < end_at,
            Reservation.end_at > start_at,
        )
        .limit(1)
    )
    if reservation is not None:
        return {"module": "M1", "source_id": reservation.id, "reason": "已有个人座位预约"}
    hold = db.scalar(
        select(ResourceHold)
        .where(
            ResourceHold.active.is_(True),
            ResourceHold.start_at < end_at,
            (ResourceHold.module == "M3") | (ResourceHold.end_at > start_at),
            ((ResourceHold.resource_type == "room") & (ResourceHold.resource_id == room.id))
            | ((ResourceHold.resource_type == "seat") & (ResourceHold.resource_id.in_(seat_ids))),
        )
        .limit(1)
    )
    if hold is not None:
        return {"module": hold.module, "source_id": hold.source_id, "reason": hold.reason}
    return None


def issue_api_token(db: Session, user: User, label: str) -> str:
    """Create a 90-day personal token; the caller receives it only once."""
    raw = new_token()
    db.add(
        ApiCredential(
            token_hash=token_hash(raw),
            user_id=user.id,
            kind="personal",
            label=label,
            expires_at=now_local() + timedelta(days=90),
        )
    )
    write_audit(db, user.id, "api_token.created", "api_token", label)
    return raw
