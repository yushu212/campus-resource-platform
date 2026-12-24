"""All resource writers lock the parent first, then re-read the child under lock."""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from campus_app.clock import now_local
from campus_app.models import Reservation, ResourceHold, Room, Seat


def lock_seat(db: Session, seat_id: str) -> tuple[Room | None, Seat | None]:
    parent = db.scalar(select(Seat.room_id).where(Seat.id == seat_id))
    if parent is None:
        return None, None
    room = db.scalar(
        select(Room)
        .where(Room.id == parent)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    seat = db.scalar(
        select(Seat)
        .where(Seat.id == seat_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if seat is None or seat.room_id != parent:
        raise HTTPException(409, "座位目录已变化，请刷新重试")
    return room, seat


def ensure_idle(db: Session, room_id: str, seat_id: str | None = None) -> None:
    """Called with the room locked. Do not strand students with live bookings."""
    now = now_local()
    bookings = (
        select(Reservation.id)
        .join(Seat)
        .where(
            Seat.room_id == room_id,
            Reservation.status.in_(("confirmed", "checked_in")),
            Reservation.end_at > now,
        )
    )
    if seat_id:
        bookings = bookings.where(Seat.id == seat_id)
    approved = select(ResourceHold.id).where(
        ResourceHold.module == "M2",
        ResourceHold.resource_type == "room",
        ResourceHold.resource_id == room_id,
        ResourceHold.active.is_(True),
        ResourceHold.end_at > now,
    )
    if db.scalar(bookings.limit(1)) or db.scalar(approved.limit(1)):
        raise HTTPException(409, "仍有未结束的预约，请先协调取消或改期。突发故障请走报修流程。")
