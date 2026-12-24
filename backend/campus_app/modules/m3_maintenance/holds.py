"""Private D HTTP operations. Work order, hold, exemption and outbox commit together."""

from datetime import datetime

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from campus_app.clock import now_local
from campus_app.contracts.types import M3_PATH
from campus_app.dependencies import CurrentUser, DbSession
from campus_app.domain import notify, protect_window, write_audit
from campus_app.models import ResourceHold, Room, Seat, User, WorkOrder
from campus_app.rbac import has_permission
from campus_app.views import work_order_view

router = APIRouter(prefix=M3_PATH)


def start_work_order(db: Session, user: User, work_order: WorkOrder) -> WorkOrder:
    """Mark a ticket in repair and place a source-traceable resource hold."""
    if work_order.status != "assigned":
        raise HTTPException(409, "工单必须先派单")
    if not has_permission(db, user, "work_order:manage_all") and work_order.assignee_id != user.id:
        raise HTTPException(403, "只有被派单的维修人员可以开始维修")
    if work_order.seat_id:
        target_type, target_id = "seat", work_order.seat_id
        seat = db.get(Seat, work_order.seat_id)
        if seat is None:
            raise HTTPException(404, "报修座位资料不存在")
        room_id = seat.room_id
    else:
        target_type, target_id = "room", work_order.room_id or ""
        room_id = work_order.room_id
    if room_id:
        db.scalar(select(Room).where(Room.id == room_id).with_for_update())
    hold = ResourceHold(
        resource_type=target_type,
        resource_id=target_id,
        module="M3",
        source_id=work_order.id,
        start_at=now_local(),
        end_at=datetime.max,
        reason="物业工单维修中",
        active=True,
    )
    db.add(hold)
    protect_window(db, hold, hold.start_at)
    work_order.status = "in_repair"
    write_audit(db, user.id, "work_order.started", "work_order", work_order.id)
    notify(
        db,
        work_order.reporter_id,
        "work_order",
        "工单已开始维修",
        f"工单 {work_order.id} 正在维修；受影响资源暂不可预约。",
        work_order.id,
        f"work-order:{work_order.id}:started",
    )
    return work_order


def release_work_order_holds(db: Session, work_order_id: str) -> None:
    """Release every active M3 hold made by a ticket after acceptance."""
    released_at = now_local()
    for hold in db.scalars(
        select(ResourceHold).where(
            ResourceHold.module == "M3",
            ResourceHold.source_id == work_order_id,
            ResourceHold.active.is_(True),
        )
    ):
        protect_window(db, hold, released_at)
        hold.release(released_at)


def load(db, order_id):
    row = db.get(WorkOrder, order_id, with_for_update=True)
    if row is None:
        raise HTTPException(404, "没有找到该报修工单")
    return row


def commit(db, row):
    db.flush()
    result = work_order_view(row)
    db.commit()
    return result


@router.put("/{order_id}")
def acquire(order_id: str, db: DbSession, user: CurrentUser):
    if not has_permission(db, user, "work_order:repair"):
        raise HTTPException(403, "只有维修人员可以开始维修")
    row = load(db, order_id)
    if row.status == "in_repair" and (
        row.assignee_id == user.id or has_permission(db, user, "work_order:manage_all")
    ):
        return work_order_view(row)
    return commit(db, start_work_order(db, user, row))


@router.delete("/{order_id}")
def release(order_id: str, db: DbSession, user: CurrentUser):
    row = load(db, order_id)
    if not has_permission(db, user, "work_order:manage_all") and (
        row.reporter_id != user.id or not has_permission(db, user, "work_order:accept_own")
    ):
        raise HTTPException(403, "只有报修人或管理员可以验收")
    if row.status == "accepted":
        return work_order_view(row)
    if row.status != "resolved":
        raise HTTPException(409, "工单尚未提交维修完成")
    row.status = "accepted"
    release_work_order_holds(db, row.id)
    write_audit(db, user.id, "work_order.accepted", "work_order", row.id)
    notify(
        db,
        row.assignee_id or row.reporter_id,
        "work_order",
        "维修工单已验收",
        f"工单 {row.id} 已验收，受影响资源已恢复。",
        row.id,
        f"work-order:{row.id}:accepted",
    )
    return commit(db, row)
