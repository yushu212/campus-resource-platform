"""M1 seat search, booking, dual-mode code/QR check-in, history, and cancellation routes."""

from __future__ import annotations

from datetime import date, time

from fastapi import APIRouter, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from campus_app.dependencies import CurrentUser, DbSession
from campus_app.models import Reservation, Seat
from campus_app.modules.m1_seat.schemas import M1CheckInInput, M1QrCheckInInput, M1ReservationInput
from campus_app.modules.m1_seat.service import (
    cancel_reservation as cancel_owned_reservation,
)
from campus_app.modules.m1_seat.service import (
    check_in_via_room_qr,
    check_in_with_code,
    create_reservation,
    search_available_seats,
)
from campus_app.rbac import has_permission
from campus_app.views import reservation_status_filter, reservation_view

router = APIRouter(prefix="/api/v1", tags=["M1 · 自习座位预约"])


@router.get("/seats")
def search_seats(
    db: DbSession,
    user: CurrentUser,
    booking_date: date = Query(alias="date"),
    start_time: time = Query(default=time(hour=10)),
    duration_hours: int = Query(default=1, ge=1, le=24),
    area: str | None = None,
    has_power: bool | None = None,
    power_type: str | None = Query(default=None),
    accessible: bool | None = None,
) -> dict:
    """Find seats with socket-type filtering and M1/M2/M3/D occupancy provenance."""
    return search_available_seats(
        db=db,
        user=user,
        booking_date=booking_date,
        start_time=start_time,
        duration_hours=duration_hours,
        area=area,
        has_power=has_power,
        power_type=power_type,
        accessible=accessible,
    )


@router.post("/reservations", status_code=201)
def book_seat(
    data: M1ReservationInput,
    db: DbSession,
    user: CurrentUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120),
) -> dict:
    """Create one reservation enforcing seat conflict and same-user overlap invariants."""
    row = create_reservation(db, user, data, idempotency_key)
    db.commit()
    db.refresh(row)
    return reservation_view(row)


@router.get("/reservations")
def list_reservations(
    db: DbSession,
    user: CurrentUser,
    status_filter: str | None = Query(default=None, alias="status"),
    user_id: int | None = None,
) -> list[dict]:
    """List a student's own reservation history or an administrator's view."""
    can_read_all = has_permission(db, user, "reservation:read_all")
    if not can_read_all and not has_permission(db, user, "reservation:read_own"):
        raise HTTPException(403, "当前账号没有查看预约记录的权限")
    if user_id is not None and user_id != user.id and not can_read_all:
        raise HTTPException(403, "只有管理员可以查看其他账号的预约")
    statement = (
        select(Reservation)
        .options(joinedload(Reservation.seat).joinedload(Seat.room))
        .order_by(Reservation.start_at.desc())
    )
    if user_id is not None:
        statement = statement.where(Reservation.user_id == user_id)
    elif not can_read_all:
        statement = statement.where(Reservation.user_id == user.id)
    if status_filter:
        statement = statement.where(Reservation.status == reservation_status_filter(status_filter))
    return [reservation_view(row) for row in db.scalars(statement).unique().all()]


@router.post("/reservations/qr-check-in")
def qr_check_in(
    data: M1QrCheckInInput,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """Check in via the scanned daily QR code displayed on a study-room screen."""
    row = check_in_via_room_qr(db, user, data)
    db.commit()
    db.refresh(row)
    return reservation_view(row)


@router.post("/reservations/{reservation_id}/check-in")
def check_in(
    reservation_id: str,
    data: M1CheckInInput,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """Check in the reservation owner with today's code from the room screen."""
    row = check_in_with_code(db, user, reservation_id, data)
    db.commit()
    db.refresh(row)
    return reservation_view(row)


@router.get("/reservations/{reservation_id}/checkin-code")
def get_checkin_code(reservation_id: str, db: DbSession, user: CurrentUser) -> dict:
    """Return screen instructions without revealing the screen's daily code."""
    row = db.get(Reservation, reservation_id)
    if row is None or (
        row.user_id != user.id and not has_permission(db, user, "reservation:manage_all")
    ):
        raise HTTPException(404, "没有找到本人预约")
    if row.status != "confirmed":
        raise HTTPException(409, "当前预约没有有效签到码")
    return {
        "reservation_id": row.id,
        "room_id": row.seat.room_id if row.seat else "",
        "room_name": row.seat.room.name if row.seat and row.seat.room else "",
        "message": "签到码与动态二维码只显示在预约所在自习室的屏幕上。",
    }


@router.post("/reservations/{reservation_id}/cancel")
def cancel_reservation(
    reservation_id: str,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """Cancel an upcoming reservation owned by the current student."""
    row = cancel_owned_reservation(db, user, reservation_id)
    db.commit()
    db.refresh(row)
    return reservation_view(row)
