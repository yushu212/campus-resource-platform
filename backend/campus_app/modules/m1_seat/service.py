"""M1 study-seat reservation, conflict invariants, and dual-mode check-in domain logic."""

from __future__ import annotations

import sys
import uuid
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from campus_app import domain as shared_domain
from campus_app.clock import now_local
from campus_app.config import CHECKIN_LATE_MINUTES
from campus_app.models import Reservation, ResourceHold, Room, Seat, User
from campus_app.modules.m1_seat.schemas import (
    POWER_TYPE_LABELS,
    M1CheckInInput,
    M1QrCheckInInput,
    M1ReservationInput,
)
from campus_app.rbac import can_access_room, has_permission
from campus_app.security import verify_daily_room_code
from campus_app.settings import setting_int

ACTIVE_RESERVATION_STATES = ("confirmed", "checked_in")
VALID_POWER_TYPES = ("fixed", "track", "none")


def current_m1_time() -> datetime:
    """Read current campus local time, honoring test monkeypatches on routers.m1.now_local."""
    legacy_router = sys.modules.get("campus_app.routers.m1")
    hook = getattr(legacy_router, "now_local", None)
    if callable(hook):
        return hook()
    return now_local()


def new_reservation_id() -> str:
    return f"RSV-{uuid.uuid4().hex[:12].upper()}"


def normalize_seat_power_type(seat: Seat) -> str:
    """Return normalized power_type ('fixed', 'track', or 'none') with legacy fallback."""
    raw = getattr(seat, "power_type", None)
    if raw in ("fixed", "track"):
        return raw
    if raw == "none" and not seat.has_power:
        return "none"
    return "fixed" if seat.has_power else "none"


def power_type_label(power_type: str) -> str:
    return POWER_TYPE_LABELS.get(power_type, "无电源")


def room_hours_allow(room: Room, start_at: datetime, end_at: datetime) -> bool:
    """Return whether a time range fits within a room's daily opening hours."""
    return (
        start_at.strftime("%H:%M") >= room.open_time and end_at.strftime("%H:%M") <= room.close_time
    )


def validate_booking_window(
    start_at: datetime,
    end_at: datetime,
    current: datetime,
    max_advance_days: int,
) -> None:
    """Enforce school local naive hour timestamps, same-day rule, and advance-day limit."""
    if start_at.tzinfo is not None or end_at.tzinfo is not None:
        raise HTTPException(422, "请使用学校本地时间，不要带时区偏移")
    if start_at <= current:
        raise HTTPException(422, "预约开始时间必须晚于当前时间")
    if start_at.minute != 0 or start_at.second != 0 or start_at.microsecond != 0:
        raise HTTPException(422, "预约开始时间需要选择整点")
    if end_at <= start_at:
        raise HTTPException(422, "结束时间必须晚于开始时间")
    if end_at.date() != start_at.date():
        raise HTTPException(422, "预约暂不支持跨天")
    if end_at.minute != 0 or end_at.second != 0 or end_at.microsecond != 0:
        raise HTTPException(422, "结束时间需要选择整点")
    days_ahead = (start_at.date() - current.date()).days
    if days_ahead > max_advance_days:
        raise HTTPException(422, f"当前系统最多可提前 {max_advance_days} 天预约座位")


def find_seat_conflict(
    db: Session,
    seat: Seat,
    start_at: datetime,
    end_at: datetime,
    exclude_reservation_id: str | None = None,
) -> dict | None:
    """Invariant I1: check active cross-module holds (M2/M3) and M1 reservations on the seat."""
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


def find_user_overlapping_reservation(
    db: Session,
    user_id: int,
    start_at: datetime,
    end_at: datetime,
    exclude_reservation_id: str | None = None,
) -> Reservation | None:
    """Invariant I2: return an active reservation owned by the same user in an overlapping window."""
    statement = (
        select(Reservation)
        .options(joinedload(Reservation.seat))
        .where(
            Reservation.user_id == user_id,
            Reservation.status.in_(ACTIVE_RESERVATION_STATES),
            Reservation.start_at < end_at,
            Reservation.end_at > start_at,
        )
    )
    if exclude_reservation_id:
        statement = statement.where(Reservation.id != exclude_reservation_id)
    return db.scalar(statement.order_by(Reservation.start_at.asc()).limit(1))


def search_available_seats(
    db: Session,
    user: User,
    booking_date: date,
    start_time: time,
    duration_hours: int,
    area: str | None = None,
    has_power: bool | None = None,
    power_type: str | None = None,
    accessible: bool | None = None,
) -> dict:
    """Query seats with socket-type filtering and M1/M2/M3/D occupancy provenance."""
    start_at = datetime.combine(booking_date, start_time)
    if start_at.minute or start_at.second or start_at.microsecond:
        raise HTTPException(422, "请选择整点开始时间")
    maximum_hours = setting_int(db, "max_booking_hours")
    if duration_hours > maximum_hours:
        raise HTTPException(422, f"当前系统每次最多可预约 {maximum_hours} 小时")
    end_at = start_at + timedelta(hours=duration_hours)
    if end_at.date() != start_at.date():
        raise HTTPException(422, "预约暂不支持跨天")
    if power_type is not None and power_type not in VALID_POWER_TYPES:
        raise HTTPException(
            422, "电源类型筛选仅支持 fixed（固定插座）、track（移动导轨插座）或 none"
        )

    statement = (
        select(Seat)
        .join(Room)
        .options(joinedload(Seat.room))
        .where(Seat.active.is_(True), Room.active.is_(True))
        .order_by(Room.area, Room.name, Seat.label)
    )
    if area:
        statement = statement.where(Room.area == area)
    if not has_permission(db, user, "resource:manage"):
        accessible_rooms = Room.access_scope == "campus"
        if user.department_id:
            accessible_rooms = or_(accessible_rooms, Room.department_id == user.department_id)
        statement = statement.where(accessible_rooms)
    if has_power is not None:
        statement = statement.where(Seat.has_power.is_(has_power))
    if power_type is not None:
        if power_type == "fixed":
            statement = statement.where(
                or_(
                    Seat.power_type == "fixed",
                    (Seat.power_type == "none") & Seat.has_power.is_(True),
                )
            )
        elif power_type == "track":
            statement = statement.where(Seat.power_type == "track")
        else:
            statement = statement.where(Seat.power_type == "none", Seat.has_power.is_(False))
    if accessible is not None:
        statement = statement.where(Seat.accessible.is_(accessible))

    seats = db.scalars(statement).unique().all()
    conflict_checker = getattr(shared_domain, "find_seat_conflict", find_seat_conflict)
    items: list[dict] = []
    for seat in seats:
        if room_hours_allow(seat.room, start_at, end_at):
            conflict = conflict_checker(db, seat, start_at, end_at)
        else:
            conflict = {
                "module": "D",
                "source_id": seat.room_id,
                "reason": f"该空间开放时间为 {seat.room.open_time}–{seat.room.close_time}",
            }
        from campus_app.views import seat_view

        items.append(seat_view(seat, conflict))

    return {
        "date": booking_date.isoformat(),
        "start_at": start_at.isoformat(timespec="minutes"),
        "end_at": end_at.isoformat(timespec="minutes"),
        "duration_hours": duration_hours,
        "max_advance_days": setting_int(db, "max_advance_days"),
        "available_count": sum(1 for item in items if item["available"]),
        "seats": items,
    }


def create_reservation(
    db: Session,
    user: User,
    data: M1ReservationInput,
    idempotency_key: str | None = None,
) -> Reservation:
    """Create a reservation enforcing both seat mutex (I1) and user time-window mutex (I2)."""
    if not has_permission(db, user, "reservation:create"):
        raise HTTPException(403, "只有学生账号可以预约座位")

    # Fixed lock ordering (User -> Room) serializes same-user concurrent requests across rooms
    # while preventing AB-BA lock cycles.
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())

    if idempotency_key:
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

    current = current_m1_time()
    start_at = data.start_at
    end_at = start_at + timedelta(hours=data.duration_hours)
    max_advance_days = setting_int(db, "max_advance_days")
    validate_booking_window(start_at, end_at, current, max_advance_days)

    maximum_hours = setting_int(db, "max_booking_hours")
    if data.duration_hours > maximum_hours:
        raise HTTPException(422, f"当前系统每次最多可预约 {maximum_hours} 小时")

    seat = db.scalar(select(Seat).where(Seat.id == data.seat_id, Seat.active.is_(True)))
    if seat is None:
        raise HTTPException(404, "没有找到可预约的座位")
    room = db.scalar(select(Room).where(Room.id == seat.room_id).with_for_update())
    if room is None or not room.active:
        raise HTTPException(409, "该座位所在空间当前未开放")
    if not can_access_room(db, user, room):
        raise HTTPException(404, "没有找到可预约的座位")
    if not room_hours_allow(room, start_at, end_at):
        raise HTTPException(422, f"该自习室开放时间为 {room.open_time}–{room.close_time}")

    conflict_checker = getattr(shared_domain, "find_seat_conflict", find_seat_conflict)
    conflict = conflict_checker(db, seat, start_at, end_at)
    if conflict:
        raise HTTPException(409, {"message": conflict["reason"], "source": conflict})

    user_overlap = find_user_overlapping_reservation(db, user.id, start_at, end_at)
    if user_overlap is not None:
        booked_label = user_overlap.seat.label if user_overlap.seat else user_overlap.seat_id
        raise HTTPException(
            409,
            {
                "message": f"您在该时段已有有效预约（座位 {booked_label}，单号 {user_overlap.id}），同一时段不可重复占座",
                "source": {
                    "module": "M1",
                    "source_id": user_overlap.id,
                    "reason": "同一学生重叠时段已有有效预约",
                },
            },
        )

    reservation = Reservation(
        id=new_reservation_id(),
        user_id=user.id,
        seat_id=seat.id,
        start_at=start_at,
        end_at=end_at,
        duration_hours=data.duration_hours,
        status="confirmed",
        idempotency_key=idempotency_key,
    )
    db.add(reservation)
    shared_domain.write_audit(
        db,
        user.id,
        "reservation.created",
        "reservation",
        reservation.id,
        {"seat_id": seat.id, "start_at": start_at.isoformat(), "end_at": end_at.isoformat()},
    )
    shared_domain.notify(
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
    """Release an un-checked-in reservation 15+ minutes after start and record one violation."""
    if row.status != "confirmed" or current < row.start_at + timedelta(
        minutes=CHECKIN_LATE_MINUTES
    ):
        return False
    row.status = "expired"
    row.violation = True
    shared_domain.notify(
        db,
        row.user_id,
        "reservation",
        "未签到，预约已释放",
        f"预约 {row.id} 未在签到期限内签到，座位已释放并记录一次违约。",
        row.id,
        f"reservation:{row.id}:no-show",
    )
    shared_domain.write_audit(
        db, None, "reservation.no_show", "reservation", row.id, {"violation": True}
    )
    return True


def cancel_reservation(db: Session, user: User, reservation_id: str) -> Reservation:
    """Cancel an owned confirmed reservation while preventing late-cancel violation evasion."""
    row = db.get(Reservation, reservation_id, with_for_update=True)
    if row is None or (
        row.user_id != user.id and not has_permission(db, user, "reservation:manage_all")
    ):
        raise HTTPException(404, "没有找到本人预约")
    if row.user_id == user.id and not has_permission(db, user, "reservation:cancel_own"):
        raise HTTPException(403, "当前账号没有取消预约的权限")
    current = current_m1_time()
    if shared_domain.protect_if_held(db, row, current):
        return row
    if expire_no_show(db, row, current):
        db.commit()
        raise HTTPException(409, "签到期限已过，预约已释放并记录违约")
    if row.status != "confirmed":
        raise HTTPException(409, "只有未签到的有效预约可以取消")
    row.status = "cancelled"
    shared_domain.write_audit(db, user.id, "reservation.cancelled", "reservation", row.id)
    return row


def check_in_with_code(
    db: Session,
    user: User,
    reservation_id: str,
    data: M1CheckInInput,
) -> Reservation:
    """Verify today's dynamic room code and complete check-in for one reservation."""
    row = db.get(Reservation, reservation_id, with_for_update=True)
    if row is None or (
        row.user_id != user.id and not has_permission(db, user, "reservation:manage_all")
    ):
        raise HTTPException(404, "没有找到本人预约")
    if row.status != "confirmed":
        raise HTTPException(409, "预约当前状态不能签到")
    if row.user_id == user.id and not has_permission(db, user, "reservation:checkin"):
        raise HTTPException(403, "当前账号没有签到预约的权限")

    now = current_m1_time()
    room_id = row.seat.room_id if row.seat else ""
    if not verify_daily_room_code(data.code, room_id, now.date()):
        raise HTTPException(403, "签到码不正确，请核对预约房间屏幕上的今日编码")
    if now < row.start_at:
        raise HTTPException(409, f"预约开始时间为 {row.start_at:%H:%M}，请到时再签到")
    if shared_domain.protect_if_held(db, row, now):
        db.commit()
        raise HTTPException(409, "维修中，预约已免责取消，请换座")
    if expire_no_show(db, row, now):
        db.commit()
        raise HTTPException(409, "签到时间已过，预约已按违约规则释放")

    row.status = "checked_in"
    row.checked_in_at = now
    shared_domain.write_audit(
        db, user.id, "reservation.checked_in", "reservation", row.id, {"channel": "code"}
    )
    return row


def check_in_via_room_qr(
    db: Session,
    user: User,
    data: M1QrCheckInInput,
) -> Reservation:
    """Verify a room screen's daily QR payload and check in the user's active room booking."""
    if not has_permission(db, user, "reservation:checkin"):
        raise HTTPException(403, "当前账号没有签到预约的权限")

    now = current_m1_time()
    room = db.get(Room, data.room_id)
    if room is None or not room.active:
        raise HTTPException(404, "没有找到开放中的自习室")
    if not verify_daily_room_code(data.code, room.id, now.date()):
        raise HTTPException(403, "二维码签到码不正确或已过期，请扫描所在自习室屏幕上的今日二维码")

    if data.reservation_id:
        row = db.get(Reservation, data.reservation_id, with_for_update=True)
        if row is None or row.user_id != user.id:
            raise HTTPException(404, "没有找到本人预约")
        if not row.seat or row.seat.room_id != room.id:
            raise HTTPException(403, "所扫二维码与该预约所在自习室不匹配")
        if row.status == "checked_in":
            raise HTTPException(409, f"预约 {row.id} 已完成签到，无需重复扫码")
        if row.status != "confirmed":
            raise HTTPException(409, "预约当前状态不能签到")
        if now < row.start_at:
            raise HTTPException(409, f"预约开始时间为 {row.start_at:%H:%M}，请到时再扫码签到")
        if shared_domain.protect_if_held(db, row, now):
            db.commit()
            raise HTTPException(409, "维修中，预约已免责取消，请换座")
        if expire_no_show(db, row, now):
            db.commit()
            raise HTTPException(409, "签到时间已过，预约已按违约规则释放")
        row.status = "checked_in"
        row.checked_in_at = now
        shared_domain.write_audit(
            db,
            user.id,
            "reservation.checked_in",
            "reservation",
            row.id,
            {"channel": "qr", "room_id": room.id},
        )
        return row

    day_start = datetime.combine(now.date(), time.min)
    day_end = day_start + timedelta(days=1)
    # Use selectinload rather than joinedload so FOR UPDATE never emits LEFT OUTER JOIN on PostgreSQL.
    candidates = (
        db.scalars(
            select(Reservation)
            .join(Seat)
            .options(selectinload(Reservation.seat).selectinload(Seat.room))
            .where(
                Reservation.user_id == user.id,
                Seat.room_id == room.id,
                Reservation.status == "confirmed",
                Reservation.start_at >= day_start,
                Reservation.start_at < day_end,
            )
            .order_by(Reservation.start_at.asc())
            .with_for_update()
        )
        .unique()
        .all()
    )

    if not candidates:
        already_checked = db.scalar(
            select(Reservation)
            .join(Seat)
            .options(selectinload(Reservation.seat))
            .where(
                Reservation.user_id == user.id,
                Seat.room_id == room.id,
                Reservation.status == "checked_in",
                Reservation.start_at >= day_start,
                Reservation.start_at < day_end,
            )
            .order_by((Reservation.end_at > now).desc(), Reservation.start_at.desc())
            .limit(1)
        )
        if already_checked is not None:
            seat_label = (
                already_checked.seat.label if already_checked.seat else already_checked.seat_id
            )
            if already_checked.start_at <= now < already_checked.end_at:
                raise HTTPException(
                    409,
                    f"您在 {room.name} 当前时段的预约（座位 {seat_label}）已完成签到，无需重复扫码",
                )
            raise HTTPException(
                409,
                f"您今日在 {room.name} 的预约（座位 {seat_label}）已完成签到，当前无其他待签到预约",
            )
        raise HTTPException(404, f"没有找到您今日在 {room.name} 的待签到预约")

    expired_any = False
    exempted_any = False
    upcoming: Reservation | None = None
    for row in candidates:
        if shared_domain.protect_if_held(db, row, now):
            exempted_any = True
            continue
        if expire_no_show(db, row, now):
            expired_any = True
            continue
        if row.start_at <= now:
            row.status = "checked_in"
            row.checked_in_at = now
            shared_domain.write_audit(
                db,
                user.id,
                "reservation.checked_in",
                "reservation",
                row.id,
                {"channel": "qr", "room_id": room.id},
            )
            return row
        if upcoming is None:
            upcoming = row

    if exempted_any or expired_any:
        db.commit()
        if upcoming is None:
            if exempted_any:
                raise HTTPException(409, "维修中，预约已免责取消，请换座")
            raise HTTPException(409, "签到时间已过，预约已按违约规则释放")

    assert upcoming is not None
    raise HTTPException(
        409, f"您在 {room.name} 的预约开始时间为 {upcoming.start_at:%H:%M}，请到时再扫码签到"
    )
