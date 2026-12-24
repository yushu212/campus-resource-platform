"""Per-day planned utilization for the current catalog, without personal data."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from campus_app.clock import now_local
from campus_app.dependencies import CurrentUser, DbSession
from campus_app.domain import ACTIVE_RESERVATION_STATES
from campus_app.models import Reservation, ResourceHold, Room, Seat
from campus_app.rbac import has_permission

router = APIRouter(prefix="/api/v1/admin", tags=["D · 运营统计"])


@dataclass
class Totals:
    open_seconds: float = 0
    maintenance: float = 0
    booked: float = 0

    def record(self, seconds, repairing, reserved):
        self.open_seconds += seconds
        if repairing:
            self.maintenance += seconds
        elif reserved:
            self.booked += seconds

    def view(self):
        available = self.open_seconds - self.maintenance
        return {
            "available_minutes": round(available / 60, 2),
            "booked_minutes": round(self.booked / 60, 2),
            "maintenance_minutes": round(self.maintenance / 60, 2),
            "utilization_pct": round(100 * self.booked / available, 2) if available > 0 else None,
        }


def count_seat(opening, closing, intervals, totals, hourly):
    """Clip events to opening hours and split once per hour or state change."""
    events = [(opening, 0, 0), (closing, 0, 0)]
    mark = opening.replace(minute=0) + timedelta(hours=1)
    while mark < closing:
        events.append((mark, 0, 0))
        mark += timedelta(hours=1)
    for start, end, repair in intervals:
        start, end = max(opening, start), min(closing, end)
        if end > start:
            events.extend(
                [(start, int(repair), int(not repair)), (end, -int(repair), -int(not repair))]
            )
    previous = opening
    repairs = bookings = 0
    for timestamp, repair_delta, booking_delta in sorted(events):
        if timestamp > previous:
            duration = (timestamp - previous).total_seconds()
            for bucket in (*totals, hourly[previous.hour]):
                bucket.record(duration, repairs, bookings)
        repairs += repair_delta
        bookings += booking_delta
        previous = timestamp


@router.get("/analytics")
def analytics(
    db: DbSession,
    user: CurrentUser,
    day: date | None = Query(None, alias="date"),
    room_id: str | None = Query(None, min_length=1, max_length=40),
):
    """Return aggregate booked seat time by room and by hour, in campus time."""
    if not has_permission(db, user, "metrics:read"):
        raise HTTPException(403, "没有查看运营统计的权限")
    day = day or now_local().date()
    if day == date.max:
        raise HTTPException(422, "请选择有效统计日期")
    start = datetime.combine(day, time.min)
    end = start + timedelta(days=1)
    rooms = db.scalars(
        select(Room).where(Room.active.is_(True)).order_by(Room.area, Room.name, Room.id)
    ).all()
    options = [{"id": r.id, "name": r.name} for r in rooms]
    if room_id:
        rooms = [r for r in rooms if r.id == room_id]
        if not rooms:
            raise HTTPException(404, "找不到启用中的空间")
    seats = defaultdict(list)
    for rid, sid in db.execute(
        select(Seat.room_id, Seat.id).where(
            Seat.active.is_(True), Seat.room_id.in_([r.id for r in rooms])
        )
    ):
        seats[rid].append(sid)
    windows = defaultdict(list)
    for sid, left, right in db.execute(
        select(Reservation.seat_id, Reservation.start_at, Reservation.end_at).where(
            Reservation.status.in_(ACTIVE_RESERVATION_STATES),
            Reservation.start_at < end,
            Reservation.end_at > start,
        )
    ):
        windows["seat", sid].append((left, right, False))
    for hold in db.scalars(
        select(ResourceHold).where(
            ResourceHold.active.is_(True),
            ResourceHold.module.in_(("M2", "M3")),
            ResourceHold.start_at < end,
            ResourceHold.end_at > start,
        )
    ):
        windows[hold.resource_type, hold.resource_id].append(
            (hold.start_at, hold.end_at, hold.module == "M3")
        )
    summary = Totals()
    hourly = [Totals() for _ in range(24)]
    rows = []
    for room in rooms:
        one = Totals()
        opening = datetime.combine(day, time.fromisoformat(room.open_time))
        closing = datetime.combine(day, time.fromisoformat(room.close_time))
        for sid in seats[room.id]:
            count_seat(
                opening,
                closing,
                windows["room", room.id] + windows["seat", sid],
                (one, summary),
                hourly,
            )
        rows.append({"id": room.id, "name": room.name, "seats": len(seats[room.id]), **one.view()})
    return {
        "date": day.isoformat(),
        "options": options,
        "summary": summary.view(),
        "rooms": rows,
        "hourly": [{"hour": idx, **row.view()} for idx, row in enumerate(hourly)],
    }
