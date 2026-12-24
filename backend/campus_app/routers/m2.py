"""M2 whole-classroom request and two-stage approval routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from campus_app.contracts.holds_client import acquire_classroom_hold, release_classroom_hold
from campus_app.dependencies import CurrentUser, DbSession, request_credential
from campus_app.models import ApprovalRecord, ClassroomApplication, ViolationAppeal
from campus_app.modules.m2_classroom.service import (
    cancel_classroom_application,
    create_classroom_application,
    create_violation_appeal,
    decide_classroom_application,
    decide_violation_appeal,
)
from campus_app.rbac import has_permission
from campus_app.schemas import (
    ApprovalInput,
    ClassroomApplicationInput,
    ViolationAppealDecisionInput,
    ViolationAppealInput,
)
from campus_app.views import application_view, violation_appeal_view

router = APIRouter(prefix="/api/v1", tags=["M2 · 整教室预约审批"])


@router.post("/classroom-applications", status_code=201)
def submit_application(
    data: ClassroomApplicationInput,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """Submit a room request; a pending request does not block seats."""
    row = create_classroom_application(db, user, data)
    db.commit()
    db.refresh(row)
    return application_view(row)


@router.get("/classroom-applications")
def list_applications(
    db: DbSession,
    user: CurrentUser,
    status_filter: str | None = Query(default=None, alias="status"),
) -> list[dict]:
    """List a student's requests or all requests visible to approvers/admins."""
    statement = (
        select(ClassroomApplication)
        .options(
            joinedload(ClassroomApplication.applicant),
            joinedload(ClassroomApplication.room),
            joinedload(ClassroomApplication.approvals).joinedload(ApprovalRecord.approver),
        )
        .order_by(ClassroomApplication.created_at.desc())
    )
    if has_permission(db, user, "classroom:read_all"):
        pass
    elif has_permission(db, user, "classroom:read_own"):
        statement = statement.where(ClassroomApplication.applicant_id == user.id)
    else:
        raise HTTPException(403, "当前账号没有查看教室申请的权限")
    if status_filter:
        statement = statement.where(ClassroomApplication.status == status_filter)
    return [application_view(row) for row in db.scalars(statement).unique().all()]


@router.post("/classroom-applications/{application_id}/decision")
def decide_application(
    application_id: str,
    data: ApprovalInput,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """Approve the current stage or reject the application with a reason."""
    if not has_permission(db, user, "classroom:approve"):
        raise HTTPException(403, "只有审批人可以处理教室申请")
    row = db.get(ClassroomApplication, application_id, with_for_update=True)
    if row is None:
        raise HTTPException(404, "没有找到该教室申请")
    if (
        data.decision == "approve"
        and row.current_stage == 2
        and row.status in {"pending", "approved"}
    ):
        # Release both the application lock and SQLite writer slot before the remote transaction.
        db.rollback()
        return acquire_classroom_hold(application_id, data.comment, request_credential(request))
    result = decide_classroom_application(db, user, row, data.decision, data.comment)
    db.commit()
    db.refresh(result)
    return application_view(result)


@router.post("/classroom-applications/{application_id}/cancel")
def cancel_application(
    application_id: str,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    """Cancel an applicant's pending request or an approved booking."""
    row = db.get(ClassroomApplication, application_id, with_for_update=True)
    if row is None:
        raise HTTPException(404, "没有找到本人申请")
    if row.status in {"approved", "cancelled"}:
        db.rollback()
        return release_classroom_hold(application_id, request_credential(request))
    cancel_classroom_application(db, user, row)
    db.commit()
    db.refresh(row)
    return application_view(row)


@router.get("/violation-appeals")
def list_violation_appeals(db: DbSession, user: CurrentUser) -> list[dict]:
    if has_permission(db, user, "classroom:appeal_review"):
        statement = select(ViolationAppeal).order_by(ViolationAppeal.created_at.desc())
    elif has_permission(db, user, "reservation:appeal_own"):
        statement = (
            select(ViolationAppeal)
            .where(ViolationAppeal.user_id == user.id)
            .order_by(ViolationAppeal.created_at.desc())
        )
    else:
        raise HTTPException(403, "当前账号没有查看违约申诉的权限")
    return [violation_appeal_view(row) for row in db.scalars(statement).all()]


@router.post("/reservations/{reservation_id}/violation-appeals", status_code=201)
def submit_violation_appeal(
    reservation_id: str, data: ViolationAppealInput, db: DbSession, user: CurrentUser
) -> dict:
    appeal = create_violation_appeal(db, user, reservation_id, data.reason)
    db.commit()
    db.refresh(appeal)
    return violation_appeal_view(appeal)


@router.post("/violation-appeals/{appeal_id}/decision")
def review_violation_appeal(
    appeal_id: str,
    data: ViolationAppealDecisionInput,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    appeal = db.get(ViolationAppeal, appeal_id, with_for_update=True)
    if appeal is None:
        raise HTTPException(404, "没有找到该违约申诉")
    result = decide_violation_appeal(db, user, appeal, data.decision, data.comment)
    db.commit()
    db.refresh(result)
    return violation_appeal_view(result)
