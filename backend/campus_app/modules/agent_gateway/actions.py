"""Preview and execute confirmed actions via public module operations."""

from __future__ import annotations

from datetime import timedelta

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from campus_app.clock import now_local
from campus_app.contracts.actions import (
    cancel_reservation,
    cancel_work_order,
    create_classroom_application,
    create_reservation,
    create_work_order,
)
from campus_app.domain import (
    find_room_conflict,
    find_seat_conflict,
    new_id,
    room_hours_allow,
    validate_range,
    write_audit,
)
from campus_app.models import (
    ClassroomApplication,
    PendingAgentAction,
    Reservation,
    Room,
    Seat,
    User,
    WorkOrder,
)
from campus_app.rbac import can_access_room, has_permission
from campus_app.schemas import (
    AgentActionPreviewInput,
    ClassroomApplicationInput,
    ReservationInput,
    WorkOrderInput,
)
from campus_app.settings import setting_int


def preview_agent_action(
    db: Session, user: User, data: AgentActionPreviewInput
) -> PendingAgentAction:
    """Validate a model-proposed write action and save a human-readable preview."""
    action = data.action_type
    payload = data.payload
    if action == "reserve_seat":
        if not has_permission(db, user, "reservation:create"):
            raise HTTPException(403, "当前账号没有预约座位的权限")
        try:
            command = ReservationInput.model_validate(payload)
        except ValidationError as error:
            raise HTTPException(422, error.errors()) from error
        start, end = command.start_at, command.start_at + timedelta(hours=command.duration_hours)
        validate_range(start, end)
        maximum_hours = setting_int(db, "max_booking_hours")
        if command.duration_hours > maximum_hours:
            raise HTTPException(422, f"当前系统每次最多可预约 {maximum_hours} 小时")
        seat = db.scalar(select(Seat).where(Seat.id == command.seat_id, Seat.active.is_(True)))
        if seat is None:
            raise HTTPException(404, "没有找到该座位")
        room = db.get(Room, seat.room_id)
        if room is None or not room.active or not room_hours_allow(room, start, end):
            raise HTTPException(409, "该空间在此时段未开放")
        if not can_access_room(db, user, room):
            raise HTTPException(404, "没有找到该座位")
        conflict = find_seat_conflict(db, seat, start, end)
        if conflict:
            raise HTTPException(409, {"message": conflict["reason"], "source": conflict})
        summary = f"预约座位 {seat.label}，{start:%Y-%m-%d %H:%M} 至 {end:%H:%M}"
    elif action == "submit_room_application":
        if not has_permission(db, user, "classroom:create"):
            raise HTTPException(403, "当前账号没有提交教室申请的权限")
        try:
            command = ClassroomApplicationInput.model_validate(payload)
        except ValidationError as error:
            raise HTTPException(422, error.errors()) from error
        validate_range(command.start_at, command.end_at)
        room = db.get(Room, command.room_id)
        if room is None or not room.active:
            raise HTTPException(404, "没有找到可申请的空间")
        if not can_access_room(db, user, room):
            raise HTTPException(404, "没有找到可申请的空间")
        if not room_hours_allow(room, command.start_at, command.end_at):
            raise HTTPException(422, f"该空间开放时间为 {room.open_time}–{room.close_time}")
        conflict = find_room_conflict(db, room, command.start_at, command.end_at)
        if conflict:
            raise HTTPException(409, {"message": conflict["reason"], "source": conflict})
        summary = f"提交教室申请：{room.name}，{command.start_at:%Y-%m-%d %H:%M} 至 {command.end_at:%H:%M}；用途：{command.purpose}"
    elif action == "report_fault":
        if not has_permission(db, user, "work_order:create"):
            raise HTTPException(403, "当前账号没有提交报修的权限")
        try:
            command = WorkOrderInput.model_validate(payload)
        except ValidationError as error:
            raise HTTPException(422, error.errors()) from error
        target = command.seat_id or command.room_id or ""
        if command.seat_id:
            seat = db.get(Seat, command.seat_id)
            room = db.get(Room, seat.room_id) if seat else None
            if seat is None or room is None or not can_access_room(db, user, room):
                raise HTTPException(404, "没有找到报修座位")
        else:
            room = db.get(Room, command.room_id)
            if room is None or not can_access_room(db, user, room):
                raise HTTPException(404, "没有找到报修空间")
        summary = f"提交报修：{target}，{command.title}（{command.severity}）"
    elif action == "cancel_classroom_application":
        application_id = str(payload.get("application_id", ""))
        application = db.get(ClassroomApplication, application_id)
        if application is None or (
            application.applicant_id != user.id
            and not has_permission(db, user, "classroom:manage_all")
        ):
            raise HTTPException(404, "没有找到可取消的本人教室申请")
        if application.status not in {"pending", "approved"}:
            raise HTTPException(409, "当前教室申请状态不能取消")
        summary = f"取消教室申请 {application.id}（{application.room_id}）"
        payload = {"application_id": application.id}
    elif action == "cancel_work_order":
        work_order_id = str(payload.get("work_order_id", ""))
        work_order = db.get(WorkOrder, work_order_id)
        if work_order is None or (
            work_order.reporter_id != user.id
            and not has_permission(db, user, "work_order:manage_all")
        ):
            raise HTTPException(404, "没有找到可取消的本人报修工单")
        if work_order.status not in {"submitted", "assigned"}:
            raise HTTPException(409, "工单已开始维修，不能取消")
        summary = f"取消报修工单 {work_order.id}（{work_order.title}）"
        payload = {"work_order_id": work_order.id}
    else:
        reservation_id = str(payload.get("reservation_id", ""))
        reservation = db.get(Reservation, reservation_id)
        if reservation is None or (
            reservation.user_id != user.id
            and not has_permission(db, user, "reservation:manage_all")
        ):
            raise HTTPException(404, "没有找到可取消的本人预约")
        if reservation.status != "confirmed":
            raise HTTPException(409, "只有未签到的有效预约可以取消")
        summary = f"取消预约 {reservation.id}（座位 {reservation.seat_id}，{reservation.start_at:%Y-%m-%d %H:%M}）"
        payload = {"reservation_id": reservation.id}
    pending = PendingAgentAction(
        id=new_id("ACT"),
        user_id=user.id,
        action_type=action,
        payload=payload,
        summary=summary,
        status="pending",
        expires_at=now_local() + timedelta(minutes=5),
    )
    db.add(pending)
    write_audit(
        db, user.id, "agent_action.previewed", "agent_action", pending.id, {"action": action}
    )
    return pending


def execute_agent_action(db: Session, user: User, pending: PendingAgentAction) -> dict:
    """Execute a confirmed action once, rechecking domain rules before commit."""
    if pending.user_id != user.id:
        raise HTTPException(404, "没有找到待确认操作")
    if pending.status == "executed" and pending.result is not None:
        return pending.result
    if pending.status != "pending" or pending.expires_at <= now_local():
        raise HTTPException(409, "待确认操作已失效，请重新发起")
    if pending.action_type == "reserve_seat":
        row = create_reservation(
            db,
            user,
            ReservationInput.model_validate(pending.payload),
            idempotency_key=f"agent-action:{pending.id}",
        )
        result = {"id": row.id, "seat_id": row.seat_id, "status": row.status}
    elif pending.action_type == "submit_room_application":
        row = create_classroom_application(
            db, user, ClassroomApplicationInput.model_validate(pending.payload)
        )
        result = {"id": row.id, "status": row.status, "current_stage": row.current_stage}
    elif pending.action_type == "report_fault":
        row = create_work_order(db, user, WorkOrderInput.model_validate(pending.payload))
        result = {"id": row.id, "status": row.status}
    elif pending.action_type == "cancel_classroom_application":
        raise HTTPException(409, "教室取消须经资源服务确认")
    elif pending.action_type == "cancel_work_order":
        work_order = db.get(WorkOrder, pending.payload["work_order_id"], with_for_update=True)
        if work_order is None:
            raise HTTPException(404, "没有找到报修工单")
        cancel_work_order(db, user, work_order)
        result = {"id": work_order.id, "status": work_order.status}
    else:
        row = cancel_reservation(db, user, pending.payload["reservation_id"])
        result = {"id": row.id, "status": row.status}
    pending.status = "executed"
    pending.result = result
    write_audit(db, user.id, "agent_action.executed", "agent_action", pending.id, result)
    return result
