"""Private HTTP endpoint used by M2/M3 to acquire a D room hold."""

from fastapi import FastAPI, HTTPException

from campus_app.clock import now_local
from campus_app.contracts.types import M2_PATH, AgentRelease
from campus_app.dependencies import CurrentUser, DbSession
from campus_app.domain import write_audit
from campus_app.models import ClassroomApplication, PendingAgentAction
from campus_app.modules.d_shared.holds import acquire_m2, release_m2
from campus_app.modules.m2_classroom.service import (
    cancel_classroom_application,
    decide_classroom_application,
)
from campus_app.modules.m3_maintenance.holds import router as maintenance_router
from campus_app.rbac import has_permission
from campus_app.schemas import FinalApprovalInput
from campus_app.views import application_view

app = FastAPI(title="校园空间占用服务", docs_url=None, redoc_url=None)


app.include_router(maintenance_router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.put("/internal/v1/classroom-holds/{application_id}", include_in_schema=False)
@app.put(M2_PATH + "/{application_id}")
def acquire_classroom_hold(
    application_id: str, data: FinalApprovalInput, db: DbSession, user: CurrentUser
):
    if not has_permission(db, user, "classroom:approve") or not (
        has_permission(db, user, "classroom:approve:2")
        or has_permission(db, user, "classroom:approve:any")
    ):
        raise HTTPException(403, "需要终审权限")
    row = db.get(ClassroomApplication, application_id, with_for_update=True)
    if row is None:
        raise HTTPException(404, "没有找到教室申请")
    if row.status == "approved" and any(
        approval.stage == 2 and approval.approver_id == user.id and approval.comment == data.comment
        for approval in row.approvals
    ):
        return application_view(row)
    if row.current_stage != 2 or row.status != "pending":
        raise HTTPException(409, "申请当前不可终审")
    decide_classroom_application(db, user, row, "approve", data.comment, acquire=acquire_m2)
    db.flush()
    response = application_view(row)
    db.commit()
    return response


@app.delete(M2_PATH + "/{application_id}")
def release_classroom_hold(
    application_id: str, db: DbSession, user: CurrentUser, confirmation: AgentRelease | None = None
):
    """Lock confirmation before application so a rejection cannot race execution."""
    action = None
    if confirmation:
        action = db.get(PendingAgentAction, confirmation.action_id, with_for_update=True)
        if (
            action is None
            or action.user_id != user.id
            or action.action_type != "cancel_classroom_application"
            or action.payload.get("application_id") != application_id
        ):
            raise HTTPException(404, "没有找到匹配的待确认操作")
        if action.status != "executed" and (
            action.status != "pending" or action.expires_at <= now_local()
        ):
            raise HTTPException(409, "待确认操作已失效，请重新发起")
    row = db.get(ClassroomApplication, application_id, with_for_update=True)
    if row is None:
        raise HTTPException(404, "没有找到本人申请")
    cancel_classroom_application(db, user, row, release=release_m2)
    if action and action.status == "pending":
        action.status = "executed"
        action.result = {"id": row.id, "status": row.status}
        write_audit(db, user.id, "agent_action.executed", "agent_action", action.id, action.result)
    db.flush()
    response = application_view(row)
    db.commit()
    return response
