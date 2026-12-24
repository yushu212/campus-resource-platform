"""M1 seat booking, cancellation and expiry."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from campus_app import domain
from campus_app.clock import now_local
from campus_app.config import (
    CHECKIN_LATE_MINUTES,
)
from campus_app.domain import (
    new_id,
    notify,
    protect_if_held,
    room_hours_allow,
    validate_range,
    write_audit,
)
from campus_app.models import (
    Reservation,
    User,
)
from campus_app.modules.d_shared.locks import lock_seat
from campus_app.rbac import can_access_room, has_permission
from campus_app.schemas import (
    ReservationInput,
)
from campus_app.settings import setting_int


def create_reservation(
    db: Session,
    user: User,
    data: ReservationInput,
    idempotency_key: str | None = None,
) -> Reservation:
    """Create one conflict-free seat booking; check-in codes belong to room screens."""
    if not has_permission(db, user, "reservation:create"):
        raise HTTPException(403, "只有学生账号可以预约座位")
    if idempotency_key:
        # Serialize retries of the same user-scoped key, even across rooms.
        db.scalar(select(User.id).where(User.id == user.id).with_for_update())
        previous = db.scalar(
            select(Reservation).where(
                Reservation.user_id == user.id,
                Reservation.idempotency_key == idempotency_key,
            )
        )
        if previous is not None:
            same_request = (
                previous.seat_id == data.seat_id
                and previous.start_at == data.start_at
                and previous.duration_hours == data.duration_hours
            )
            if not same_request:
                raise HTTPException(409, "该请求编号已用于其他预约内容")
            return previous
    start_at = data.start_at
    end_at = start_at + timedelta(hours=data.duration_hours)
    validate_range(start_at, end_at)
    maximum_hours = setting_int(db, "max_booking_hours")
    if data.duration_hours > maximum_hours:
        raise HTTPException(422, f"当前系统每次最多可预约 {maximum_hours} 小时")
    room, seat = lock_seat(db, data.seat_id)
    if seat is None or not seat.active:
        raise HTTPException(404, "没有找到可预约的座位")
    if room is None or not room.active:
        raise HTTPException(409, "该座位所在空间当前未开放")
    if not can_access_room(db, user, room):
        raise HTTPException(404, "没有找到可预约的座位")
    if not room_hours_allow(room, start_at, end_at):
        raise HTTPException(422, f"该自习室开放时间为 {room.open_time}–{room.close_time}")
    conflict = domain.find_seat_conflict(db, seat, start_at, end_at)
    if conflict:
        raise HTTPException(409, {"message": conflict["reason"], "source": conflict})
    reservation = Reservation(
        id=new_id("RSV"),
        user_id=user.id,
        seat_id=seat.id,
        start_at=start_at,
        end_at=end_at,
        duration_hours=data.duration_hours,
        status="confirmed",
        idempotency_key=idempotency_key,
    )
    db.add(reservation)
    write_audit(
        db,
        user.id,
        "reservation.created",
        "reservation",
        reservation.id,
        {"seat_id": seat.id, "start_at": start_at.isoformat(), "end_at": end_at.isoformat()},
    )
    notify(
        db,
        user.id,
        "reservation",
        "座位预约成功",
        f"座位 {seat.label}，{start_at:%m-%d %H:%M} 开始。请按时签到。",
        reservation.id,
        f"reservation:{reservation.id}:created",
    )
    return reservation


def expire_no_show(db: Session, row: Reservation, current: datetime) -> bool:
    if row.status != "confirmed" or current < row.start_at + timedelta(
        minutes=CHECKIN_LATE_MINUTES
    ):
        return False
    row.status = "expired"
    row.violation = True
    notify(
        db,
        row.user_id,
        "reservation",
        "未签到，预约已释放",
        f"预约 {row.id} 未在签到期限内签到，座位已释放并记录一次违约。",
        row.id,
        f"reservation:{row.id}:no-show",
    )
    write_audit(db, None, "reservation.no_show", "reservation", row.id, {"violation": True})
    return True


def cancel_reservation(db: Session, user: User, reservation_id: str) -> Reservation:
    row = db.get(Reservation, reservation_id, with_for_update=True)
    if row is None or (
        row.user_id != user.id and not has_permission(db, user, "reservation:manage_all")
    ):
        raise HTTPException(404, "没有找到本人预约")
    if row.user_id == user.id and not has_permission(db, user, "reservation:cancel_own"):
        raise HTTPException(403, "当前账号没有取消预约的权限")
    current = now_local()
    if protect_if_held(db, row, current):
        return row
    if expire_no_show(db, row, current):
        db.commit()
        raise HTTPException(409, "签到期限已过，预约已释放并记录违约")
    if row.status != "confirmed":
        raise HTTPException(409, "只有未签到的有效预约可以取消")
    row.status = "cancelled"
    write_audit(db, user.id, "reservation.cancelled", "reservation", row.id)
    return row
