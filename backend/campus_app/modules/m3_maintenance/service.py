"""M3 report and cancellation lifecycle."""

from __future__ import annotations

from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from campus_app.clock import now_local
from campus_app.domain import (
    new_id,
    notify,
    write_audit,
)
from campus_app.models import (
    Room,
    Seat,
    User,
    WorkOrder,
)
from campus_app.modules.m3_maintenance.policy import SLA_HOURS
from campus_app.rbac import can_access_room, has_permission
from campus_app.schemas import (
    WorkOrderInput,
)


def create_work_order(db: Session, user: User, data: WorkOrderInput) -> WorkOrder:
    """Report a fault and set its first response deadline."""
    if not has_permission(db, user, "work_order:create"):
        raise HTTPException(403, "当前账号没有上报故障的权限")
    if data.seat_id:
        seat = db.get(Seat, data.seat_id)
        if seat is None or not seat.active:
            raise HTTPException(404, "没有找到该座位")
        room_id = seat.room_id
        room = db.get(Room, room_id)
        if room is None or not can_access_room(db, user, room):
            raise HTTPException(404, "没有找到可报修的座位")
    else:
        room = db.get(Room, data.room_id)
        if room is None or not room.active:
            raise HTTPException(404, "没有找到该房间")
        if not can_access_room(db, user, room):
            raise HTTPException(404, "没有找到可报修的房间")
        room_id = room.id
    created = now_local()
    work_order = WorkOrder(
        id=new_id("WO"),
        reporter_id=user.id,
        seat_id=data.seat_id,
        room_id=room_id if data.room_id else None,
        title=data.title,
        description=data.description,
        severity=data.severity,
        status="submitted",
        created_at=created,
        due_at=created + timedelta(hours=SLA_HOURS[data.severity]),
    )
    db.add(work_order)
    write_audit(db, user.id, "work_order.created", "work_order", work_order.id)
    for repair_user in db.scalars(
        select(User).where(User.role.in_(("repair", "admin")), User.active.is_(True))
    ):
        notify(
            db,
            repair_user.id,
            "work_order",
            "有新的物业报修工单",
            f"工单 {work_order.id}：{work_order.title}",
            work_order.id,
            f"work-order:{work_order.id}:created:{repair_user.id}",
        )
    return work_order


def cancel_work_order(db: Session, user: User, work_order: WorkOrder) -> WorkOrder:
    """Cancel a report before repair starts; an active repair must be accepted."""
    if work_order.reporter_id != user.id and not has_permission(db, user, "work_order:manage_all"):
        raise HTTPException(404, "没有找到本人报修工单")
    if work_order.reporter_id == user.id and not (
        has_permission(db, user, "work_order:cancel_own")
        or has_permission(db, user, "work_order:manage_all")
    ):
        raise HTTPException(403, "当前账号没有取消报修工单的权限")
    if work_order.status not in {"submitted", "assigned"}:
        raise HTTPException(409, "工单已开始维修，不能取消")
    work_order.status = "cancelled"
    write_audit(db, user.id, "work_order.cancelled", "work_order", work_order.id)
    if work_order.assignee_id:
        notify(
            db,
            work_order.assignee_id,
            "work_order",
            "报修工单已取消",
            f"工单 {work_order.id} 已由报修人取消。",
            work_order.id,
            f"work-order:{work_order.id}:cancelled",
        )
    return work_order
