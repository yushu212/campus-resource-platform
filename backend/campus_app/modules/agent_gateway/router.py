"""HTTP routes for the two-stage preview/confirm natural-language agent gateway."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select

from campus_app.contracts.holds_client import release_classroom_hold
from campus_app.dependencies import CurrentUser, DbSession, request_credential
from campus_app.models import PendingAgentAction
from campus_app.modules.agent_gateway.schemas import AgentActionPreviewInput, AgentConfirmInput
from campus_app.modules.agent_gateway.service import (
    GUARDRAIL_NOTICE,
    cancel_pending_action,
    execute_agent_action,
    get_gateway_capabilities,
    get_user_agent_action,
    list_user_agent_actions,
    preview_agent_action,
)

router = APIRouter(prefix="/api/v1/agent", tags=["可选 Agent · 操作确认"])


@router.get("/capabilities")
def agent_capabilities(db: DbSession, user: CurrentUser) -> dict:
    """Expose machine-readable action contracts and live RBAC allowances."""
    return get_gateway_capabilities(db, user)


@router.get("/actions")
def list_actions(
    db: DbSession,
    user: CurrentUser,
    status_filter: str | None = Query(
        default=None, alias="status", pattern="^(pending|executed|cancelled|expired)$"
    ),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    """List only the authenticated user's own pending and recent agent actions."""
    return list_user_agent_actions(db, user, status_filter=status_filter, limit=limit)


@router.post("/actions/preview", status_code=201)
def preview_action(
    data: AgentActionPreviewInput,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """Create a five-minute preview; this endpoint does not mutate business records."""
    row = preview_agent_action(db, user, data)
    db.commit()
    return {
        "id": row.id,
        "action_type": row.action_type,
        "summary": row.summary,
        "payload": row.payload,
        "status": row.status,
        "expires_at": row.expires_at.isoformat(timespec="minutes"),
        "created_at": row.created_at.isoformat(timespec="minutes"),
        "confirmation_required": True,
        "guardrail_notice": GUARDRAIL_NOTICE,
    }


@router.post("/actions/{action_id}/confirm")
def confirm_action(
    action_id: str,
    data: AgentConfirmInput,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """Execute a preview only after the user explicitly confirms this exact action."""
    row = db.scalar(
        select(PendingAgentAction).where(PendingAgentAction.id == action_id).with_for_update()
    )
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "没有找到待确认操作")
    if not data.confirmed:
        return cancel_pending_action(db, user, row)
    if row.action_type == "cancel_classroom_application" and row.status == "pending":
        application_id = row.payload["application_id"]
        db.rollback()
        cancelled = release_classroom_hold(application_id, request_credential(request), action_id)
        return {
            "id": action_id,
            "status": "executed",
            "result": {"id": application_id, "status": cancelled["status"]},
        }
    result = execute_agent_action(db, user, row)
    db.commit()
    return {"id": row.id, "status": row.status, "result": result}


@router.post("/actions/{action_id}/cancel")
def cancel_action(
    action_id: str,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """Explicitly reject and cancel a pending agent preview."""
    row = db.scalar(
        select(PendingAgentAction).where(PendingAgentAction.id == action_id).with_for_update()
    )
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "没有找到待确认操作")
    if row.status == "executed":
        raise HTTPException(409, "该操作已执行完成，无法取消预览")
    return cancel_pending_action(db, user, row)


@router.get("/actions/{action_id}")
def get_action_status(action_id: str, db: DbSession, user: CurrentUser) -> dict:
    """Read only the current user's pending-action status."""
    return get_user_agent_action(db, user, action_id)
