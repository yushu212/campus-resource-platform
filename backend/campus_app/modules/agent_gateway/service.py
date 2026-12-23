"""Business service for the two-stage preview/confirm agent safety gateway.

All write actions proposed by an optional natural-language agent MUST pass
through this service in two phases:
1. preview_agent_action(): strictly validate required fields, live RBAC
   permissions, room visibility, opening hours, and current conflicts without
   mutating business tables; persist a 5-minute PendingAgentAction summary.
2. confirm_agent_action() / cancel_agent_action(): re-verify ownership,
   expiration, live RBAC permissions, and domain invariants under a row lock
   before delegating to canonical domain operations.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from campus_app.clock import now_local
from campus_app.domain import (
    cancel_classroom_application,
    cancel_reservation,
    cancel_work_order,
    create_classroom_application,
    create_reservation,
    create_work_order,
    expire_application,
    expire_no_show,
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
from campus_app.modules.agent_gateway.schemas import (
    ACTION_CONTRACTS,
    PREVIEW_TTL_MINUTES,
    PUBLIC_READ_ENDPOINTS,
    ActionContract,
)
from campus_app.rbac import can_access_room, has_permission
from campus_app.schemas import (
    AgentActionPreviewInput,
    ClassroomApplicationInput,
    ReservationInput,
    WorkOrderInput,
)
from campus_app.settings import setting_int

GUARDRAIL_NOTICE = "此操作尚未写入业务数据，请向用户原样展示摘要并取得明确同意后再确认执行。"


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _raise_missing_fields(action_type: str, missing_fields: list[str]) -> None:
    contract = ACTION_CONTRACTS[action_type]
    field_text = "、".join(missing_fields)
    raise HTTPException(
        422,
        {
            "message": f"缺少必要参数（{field_text}），请先向用户追问澄清，不要自行猜测默认值。",
            "needs_clarification": True,
            "action_type": action_type,
            "missing_fields": missing_fields,
            "clarification_rule": contract.clarification_rule,
        },
    )


def _check_required_fields(action_type: str, payload: dict[str, Any]) -> None:
    if not isinstance(payload, dict):
        _raise_missing_fields(action_type, ["payload"])
    if action_type == "report_fault":
        missing: list[str] = []
        has_seat = not _is_missing(payload.get("seat_id"))
        has_room = not _is_missing(payload.get("room_id"))
        if not has_seat and not has_room:
            missing.append("seat_id 或 room_id")
        if _is_missing(payload.get("title")):
            missing.append("title")
        if _is_missing(payload.get("description")):
            missing.append("description")
        if missing:
            _raise_missing_fields(action_type, missing)
        if has_seat and has_room:
            raise HTTPException(
                422,
                {
                    "message": "请明确指定一个座位或一个房间作为报修位置，不要同时填写两项。",
                    "needs_clarification": True,
                    "action_type": action_type,
                    "missing_fields": ["seat_id|room_id"],
                },
            )
        return

    contract = ACTION_CONTRACTS[action_type]
    missing = [field for field in contract.required_fields if _is_missing(payload.get(field))]
    if missing:
        _raise_missing_fields(action_type, missing)


def _contract_allowed(db: Session, user: User, contract: ActionContract) -> bool:
    if has_permission(db, user, contract.permission):
        return True
    if contract.fallback_admin_permission:
        return has_permission(db, user, contract.fallback_admin_permission)
    return False


def get_gateway_capabilities(db: Session, user: User) -> dict[str, Any]:
    """Return machine-readable gateway capabilities tailored to the caller's RBAC."""
    contracts_view: dict[str, dict[str, Any]] = {}
    allowed_actions: list[str] = []
    for action_type, contract in ACTION_CONTRACTS.items():
        allowed = _contract_allowed(db, user, contract)
        if allowed:
            allowed_actions.append(action_type)
        contracts_view[action_type] = {
            "label": contract.label,
            "required_fields": list(contract.required_fields),
            "permission": contract.permission,
            "allowed": allowed,
            "clarification_rule": contract.clarification_rule,
        }
    return {
        "gateway_version": "1.0",
        "confirmation_policy": {
            "mode": "two_stage_preview_confirm",
            "preview_ttl_minutes": PREVIEW_TTL_MINUTES,
            "requires_explicit_user_confirmation": True,
            "direct_write_allowed": False,
        },
        "public_read_endpoints": list(PUBLIC_READ_ENDPOINTS),
        "allowed_actions": allowed_actions,
        "action_contracts": contracts_view,
    }


def serialize_pending_action(row: PendingAgentAction, current: datetime | None = None) -> dict:
    """Return a user-safe projection of a pending or completed agent action."""
    now = current or now_local()
    is_expired = row.status == "expired" or (row.status == "pending" and row.expires_at <= now)
    effective_status = "expired" if is_expired else row.status
    return {
        "id": row.id,
        "action_type": row.action_type,
        "action_label": ACTION_CONTRACTS.get(row.action_type).label
        if row.action_type in ACTION_CONTRACTS
        else row.action_type,
        "summary": row.summary,
        "payload": row.payload,
        "status": row.status,
        "effective_status": effective_status,
        "expired": is_expired,
        "confirmation_required": effective_status == "pending",
        "expires_at": row.expires_at.isoformat(timespec="minutes"),
        "created_at": row.created_at.isoformat(timespec="minutes"),
        "result": row.result,
    }


def list_user_agent_actions(
    db: Session,
    user: User,
    status_filter: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """List only the authenticated user's own preview/confirm actions."""
    rows = db.scalars(
        select(PendingAgentAction)
        .where(PendingAgentAction.user_id == user.id)
        .order_by(PendingAgentAction.created_at.desc())
        .limit(limit * 2 if status_filter else limit)
    ).all()
    now = now_local()
    items = [serialize_pending_action(row, now) for row in rows]
    if status_filter:
        items = [item for item in items if item["effective_status"] == status_filter]
    return items[:limit]


def get_user_agent_action(db: Session, user: User, action_id: str) -> dict:
    """Return status details for one pending action owned by the current user."""
    row = db.scalar(
        select(PendingAgentAction).where(
            PendingAgentAction.id == action_id,
            PendingAgentAction.user_id == user.id,
        )
    )
    if row is None:
        raise HTTPException(404, "没有找到待确认操作")
    return serialize_pending_action(row)


def preview_agent_action(
    db: Session, user: User, data: AgentActionPreviewInput
) -> PendingAgentAction:
    """Validate a proposed write action and persist a 5-minute preview summary."""
    action = data.action_type
    if action not in ACTION_CONTRACTS:
        raise HTTPException(422, "不支持的业务操作类型")
    payload = dict(data.payload or {})
    _check_required_fields(action, payload)

    if action == "reserve_seat":
        if not has_permission(db, user, "reservation:create"):
            raise HTTPException(403, "当前账号没有预约座位的权限")
        try:
            command = ReservationInput.model_validate(payload)
        except ValidationError as error:
            raise HTTPException(422, error.errors()) from error
        start = command.start_at
        end = start + timedelta(hours=command.duration_hours)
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
        summary = f"预约座位 {seat.label}（{room.name}），{start:%Y-%m-%d %H:%M} 至 {end:%H:%M}"
        normalized_payload = {
            "seat_id": seat.id,
            "start_at": start.isoformat(timespec="minutes"),
            "duration_hours": command.duration_hours,
        }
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
        summary = (
            f"提交教室申请：{room.name}，{command.start_at:%Y-%m-%d %H:%M} "
            f"至 {command.end_at:%H:%M}；用途：{command.purpose}"
        )
        normalized_payload = {
            "room_id": room.id,
            "start_at": command.start_at.isoformat(timespec="minutes"),
            "end_at": command.end_at.isoformat(timespec="minutes"),
            "purpose": command.purpose,
        }
    elif action == "report_fault":
        if not has_permission(db, user, "work_order:create"):
            raise HTTPException(403, "当前账号没有提交报修的权限")
        try:
            command = WorkOrderInput.model_validate(payload)
        except ValidationError as error:
            raise HTTPException(422, error.errors()) from error
        if command.seat_id:
            seat = db.get(Seat, command.seat_id)
            room = db.get(Room, seat.room_id) if seat else None
            if (
                seat is None
                or not seat.active
                or room is None
                or not room.active
                or not can_access_room(db, user, room)
            ):
                raise HTTPException(404, "没有找到报修座位")
            target = f"座位 {seat.label}（{room.name}）"
        else:
            room = db.get(Room, command.room_id)
            if room is None or not room.active or not can_access_room(db, user, room):
                raise HTTPException(404, "没有找到报修空间")
            target = f"空间 {room.name}"
        summary = f"提交报修：{target}，{command.title}（{command.severity}）"
        normalized_payload = {
            "seat_id": command.seat_id,
            "room_id": command.room_id,
            "title": command.title,
            "description": command.description,
            "severity": command.severity,
        }
    elif action == "cancel_classroom_application":
        application_id = str(payload.get("application_id", "")).strip()
        application = db.get(ClassroomApplication, application_id)
        if application is None or (
            application.applicant_id != user.id
            and not has_permission(db, user, "classroom:manage_all")
        ):
            raise HTTPException(404, "没有找到可取消的本人教室申请")
        if application.applicant_id == user.id and not (
            has_permission(db, user, "classroom:cancel_own")
            or has_permission(db, user, "classroom:manage_all")
        ):
            raise HTTPException(403, "当前账号没有取消教室申请的权限")
        if expire_application(db, application, now_local()):
            db.commit()
            raise HTTPException(409, "申请已超过审批期限并撤销")
        if application.status not in {"pending", "approved"}:
            raise HTTPException(409, "当前教室申请状态不能取消")
        summary = f"取消教室申请 {application.id}（{application.room_id}）"
        normalized_payload = {"application_id": application.id}
    elif action == "cancel_work_order":
        work_order_id = str(payload.get("work_order_id", "")).strip()
        work_order = db.get(WorkOrder, work_order_id)
        if work_order is None or (
            work_order.reporter_id != user.id
            and not has_permission(db, user, "work_order:manage_all")
        ):
            raise HTTPException(404, "没有找到可取消的本人报修工单")
        if work_order.reporter_id == user.id and not (
            has_permission(db, user, "work_order:cancel_own")
            or has_permission(db, user, "work_order:manage_all")
        ):
            raise HTTPException(403, "当前账号没有取消报修工单的权限")
        if work_order.status not in {"submitted", "assigned"}:
            raise HTTPException(409, "工单已开始维修，不能取消")
        summary = f"取消报修工单 {work_order.id}（{work_order.title}）"
        normalized_payload = {"work_order_id": work_order.id}
    elif action == "cancel_reservation":
        reservation_id = str(payload.get("reservation_id", "")).strip()
        reservation = db.get(Reservation, reservation_id)
        if reservation is None or (
            reservation.user_id != user.id
            and not has_permission(db, user, "reservation:manage_all")
        ):
            raise HTTPException(404, "没有找到可取消的本人预约")
        if reservation.user_id == user.id and not (
            has_permission(db, user, "reservation:cancel_own")
            or has_permission(db, user, "reservation:manage_all")
        ):
            raise HTTPException(403, "当前账号没有取消预约的权限")
        if expire_no_show(db, reservation, now_local()):
            db.commit()
            raise HTTPException(409, "签到期限已过，预约已释放并记录违约")
        if reservation.status != "confirmed":
            raise HTTPException(409, "只有未签到的有效预约可以取消")
        summary = (
            f"取消预约 {reservation.id}"
            f"（座位 {reservation.seat_id}，{reservation.start_at:%Y-%m-%d %H:%M}）"
        )
        normalized_payload = {"reservation_id": reservation.id}
    else:
        raise HTTPException(422, "不支持的业务操作类型")

    pending = PendingAgentAction(
        id=new_id("ACT"),
        user_id=user.id,
        action_type=action,
        payload=normalized_payload,
        summary=summary,
        status="pending",
        expires_at=now_local() + timedelta(minutes=PREVIEW_TTL_MINUTES),
    )
    db.add(pending)
    write_audit(
        db,
        user.id,
        "agent_action.previewed",
        "agent_action",
        pending.id,
        {"action": action},
    )
    return pending


def _mark_expired_if_needed(db: Session, user: User, row: PendingAgentAction) -> bool:
    if row.status == "pending" and row.expires_at <= now_local():
        row.status = "expired"
        write_audit(db, user.id, "agent_action.expired", "agent_action", row.id)
        return True
    return False


def cancel_pending_action(db: Session, user: User, row: PendingAgentAction) -> dict:
    """Cancel a pending preview owned by the current user without executing it."""
    if row.user_id != user.id:
        raise HTTPException(404, "没有找到待确认操作")
    if _mark_expired_if_needed(db, user, row):
        db.commit()
        return {
            "id": row.id,
            "status": row.status,
            "executed": False,
            "message": "待确认操作已过期",
        }
    if row.status == "pending":
        row.status = "cancelled"
        write_audit(db, user.id, "agent_action.cancelled", "agent_action", row.id)
        db.commit()
        return {"id": row.id, "status": row.status, "executed": False, "message": "操作已取消"}
    return {"id": row.id, "status": row.status, "executed": False, "message": "操作已取消"}


def execute_agent_action(db: Session, user: User, pending: PendingAgentAction) -> dict:
    """Execute a confirmed preview once while re-verifying all RBAC and domain rules."""
    if pending.user_id != user.id:
        raise HTTPException(404, "没有找到待确认操作")
    if pending.status == "executed" and pending.result is not None:
        return pending.result
    if _mark_expired_if_needed(db, user, pending):
        db.commit()
        raise HTTPException(409, "待确认操作已失效，请重新发起")
    if pending.status != "pending":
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
        application = db.get(
            ClassroomApplication, pending.payload["application_id"], with_for_update=True
        )
        if application is None:
            raise HTTPException(404, "没有找到教室申请")
        cancel_classroom_application(db, user, application)
        result = {"id": application.id, "status": application.status}
    elif pending.action_type == "cancel_work_order":
        work_order = db.get(WorkOrder, pending.payload["work_order_id"], with_for_update=True)
        if work_order is None:
            raise HTTPException(404, "没有找到报修工单")
        cancel_work_order(db, user, work_order)
        result = {"id": work_order.id, "status": work_order.status}
    elif pending.action_type == "cancel_reservation":
        row = cancel_reservation(db, user, pending.payload["reservation_id"])
        result = {"id": row.id, "status": row.status}
    else:
        raise HTTPException(422, "不支持的业务操作类型")

    pending.status = "executed"
    pending.result = result
    write_audit(db, user.id, "agent_action.executed", "agent_action", pending.id, result)
    return result
