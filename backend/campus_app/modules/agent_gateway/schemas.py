"""Request and contract metadata definitions for the agent gateway module."""

from __future__ import annotations

from dataclasses import dataclass

from campus_app.schemas import AgentActionPreviewInput, AgentConfirmInput

PREVIEW_TTL_MINUTES = 5

PUBLIC_READ_ENDPOINTS: tuple[str, ...] = (
    "/api/v1/rooms",
    "/api/v1/seats",
    "/api/v1/reservations",
    "/api/v1/classroom-applications",
    "/api/v1/work-orders",
    "/api/v1/notifications",
    "/api/v1/public-settings",
)


@dataclass(frozen=True)
class ActionContract:
    """Machine-readable contract describing one guarded agent write action."""

    action_type: str
    label: str
    required_fields: tuple[str, ...]
    permission: str
    fallback_admin_permission: str | None
    clarification_rule: str


ACTION_CONTRACTS: dict[str, ActionContract] = {
    "reserve_seat": ActionContract(
        action_type="reserve_seat",
        label="预约自习座位",
        required_fields=("seat_id", "start_at", "duration_hours"),
        permission="reservation:create",
        fallback_admin_permission=None,
        clarification_rule="缺失座位编号、整点开始时间或预约时长时必须向用户反问澄清，禁止自行猜测默认值。",
    ),
    "submit_room_application": ActionContract(
        action_type="submit_room_application",
        label="提交整教室申请",
        required_fields=("room_id", "start_at", "end_at", "purpose"),
        permission="classroom:create",
        fallback_admin_permission=None,
        clarification_rule="缺失教室编号、整点起止时间或申请用途时必须向用户反问澄清，禁止脑补教室或时间。",
    ),
    "report_fault": ActionContract(
        action_type="report_fault",
        label="提交物业报修",
        required_fields=("seat_id|room_id", "title", "description"),
        permission="work_order:create",
        fallback_admin_permission=None,
        clarification_rule="必须明确指定单个座位或单个房间（二选一），以及故障标题与详细描述；缺失时必须追问。",
    ),
    "cancel_reservation": ActionContract(
        action_type="cancel_reservation",
        label="取消座位预约",
        required_fields=("reservation_id",),
        permission="reservation:cancel_own",
        fallback_admin_permission="reservation:manage_all",
        clarification_rule="缺失具体预约单号时必须先查询本人预约并向用户确认要取消的单号，禁止猜测。",
    ),
    "cancel_classroom_application": ActionContract(
        action_type="cancel_classroom_application",
        label="取消教室申请",
        required_fields=("application_id",),
        permission="classroom:cancel_own",
        fallback_admin_permission="classroom:manage_all",
        clarification_rule="缺失具体申请单号时必须先查询本人申请并向用户确认目标单号，禁止猜测。",
    ),
    "cancel_work_order": ActionContract(
        action_type="cancel_work_order",
        label="取消物业报修",
        required_fields=("work_order_id",),
        permission="work_order:cancel_own",
        fallback_admin_permission="work_order:manage_all",
        clarification_rule="缺失具体工单号时必须先查询本人报修单并向用户确认目标单号，禁止猜测。",
    ),
}

__all__ = [
    "ACTION_CONTRACTS",
    "PREVIEW_TTL_MINUTES",
    "PUBLIC_READ_ENDPOINTS",
    "ActionContract",
    "AgentActionPreviewInput",
    "AgentConfirmInput",
]
