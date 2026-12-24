"""M2 application lifecycle. Only D can supply the final hold operations."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from campus_app.clock import now_local
from campus_app.config import (
    APPROVAL_TIMEOUT_HOURS,
)
from campus_app.domain import (
    find_room_conflict,
    new_id,
    notify,
    room_hours_allow,
    validate_range,
    write_audit,
)
from campus_app.models import (
    ApprovalRecord,
    ClassroomApplication,
    Room,
    User,
)
from campus_app.rbac import can_access_room, has_permission
from campus_app.schemas import (
    ClassroomApplicationInput,
)


def expire_application(db: Session, application: ClassroomApplication, current: datetime) -> bool:
    if application.status != "pending" or current < application.timeout_at:
        return False
    application.status = "expired"
    notify(
        db,
        application.applicant_id,
        "approval",
        "教室申请超时撤销",
        f"申请 {application.id} 超时未完成审批，已自动撤销；时段没有被占用。",
        application.id,
        f"classroom:{application.id}:timeout",
    )
    write_audit(db, None, "classroom_application.expired", "classroom_application", application.id)
    return True


def create_classroom_application(
    db: Session, user: User, data: ClassroomApplicationInput
) -> ClassroomApplication:
    """Submit a two-stage classroom request without blocking seats yet."""
    if not has_permission(db, user, "classroom:create"):
        raise HTTPException(403, "只有学生账号可以提交教室申请")
    validate_range(data.start_at, data.end_at)
    room = db.get(Room, data.room_id, with_for_update=True)
    if room is None or not room.active:
        raise HTTPException(404, "没有找到可申请的空间")
    if not can_access_room(db, user, room):
        raise HTTPException(404, "没有找到可申请的空间")
    if not room_hours_allow(room, data.start_at, data.end_at):
        raise HTTPException(422, f"该教室开放时间为 {room.open_time}–{room.close_time}")
    conflict = find_room_conflict(db, room, data.start_at, data.end_at)
    if conflict:
        raise HTTPException(409, {"message": conflict["reason"], "source": conflict})
    application = ClassroomApplication(
        id=new_id("ROOM"),
        applicant_id=user.id,
        room_id=room.id,
        start_at=data.start_at,
        end_at=data.end_at,
        purpose=data.purpose,
        status="pending",
        current_stage=1,
        timeout_at=now_local() + timedelta(hours=APPROVAL_TIMEOUT_HOURS),
    )
    db.add(application)
    write_audit(
        db, user.id, "classroom_application.created", "classroom_application", application.id
    )
    for approver in db.scalars(select(User).where(User.active.is_(True))):
        if not has_permission(db, approver, "classroom:approve:1"):
            continue
        notify(
            db,
            approver.id,
            "approval",
            "有新的教室预约待审批",
            f"申请 {application.id} 等待第一级审批。",
            application.id,
            f"classroom:{application.id}:stage1:{approver.id}",
        )
    notify(
        db,
        user.id,
        "approval",
        "教室申请已提交",
        f"申请 {application.id} 已进入第一级审批；审批通过前不会占用座位。",
        application.id,
        f"classroom:{application.id}:submitted",
    )
    return application


def decide_classroom_application(
    db: Session,
    user: User,
    application: ClassroomApplication,
    decision: str,
    comment: str,
    *,
    acquire: Callable | None = None,
) -> ClassroomApplication:
    """Record one approval decision and hold the whole room after stage two."""
    if application.status != "pending":
        raise HTTPException(409, "这条申请已处理")
    stage = application.current_stage
    if not has_permission(db, user, "classroom:approve") or not (
        has_permission(db, user, f"classroom:approve:{stage}")
        or has_permission(db, user, "classroom:approve:any")
    ):
        raise HTTPException(403, f"当前申请需要第 {stage} 级审批")
    if expire_application(db, application, now_local()):
        db.commit()
        raise HTTPException(409, "申请已超过审批期限并撤销")
    db.add(
        ApprovalRecord(
            application_id=application.id,
            stage=stage,
            approver_id=user.id,
            decision=decision,
            comment=comment,
        )
    )
    if decision == "reject":
        application.status = "rejected"
        notify(
            db,
            application.applicant_id,
            "approval",
            "教室预约申请被驳回",
            comment or f"申请 {application.id} 未通过审批。",
            application.id,
            f"classroom:{application.id}:rejected",
        )
    elif application.current_stage == 1:
        application.current_stage = 2
        for approver in db.scalars(select(User).where(User.active.is_(True))):
            if not has_permission(db, approver, "classroom:approve:2"):
                continue
            notify(
                db,
                approver.id,
                "approval",
                "教室预约待第二级审批",
                f"申请 {application.id} 已通过第一级审批。",
                application.id,
                f"classroom:{application.id}:stage2:{approver.id}",
            )
        notify(
            db,
            application.applicant_id,
            "approval",
            "教室申请已通过第一级审批",
            f"申请 {application.id} 正等待第二级审批。",
            application.id,
            f"classroom:{application.id}:stage1-approved",
        )
    else:
        if acquire is None:
            raise HTTPException(409, "终审须由资源服务处理")
        room = acquire(db, application)
        notify(
            db,
            application.applicant_id,
            "approval",
            "教室预约申请已通过",
            f"教室 {room.name} 已在批准时段锁定。",
            application.id,
            f"classroom:{application.id}:approved",
        )
    write_audit(
        db,
        user.id,
        f"classroom_application.{decision}",
        "classroom_application",
        application.id,
        {"stage": stage, "comment": comment},
    )
    return application


def authorize_cancellation(db: Session, user: User, application: ClassroomApplication) -> None:
    if application.applicant_id != user.id and not has_permission(db, user, "classroom:manage_all"):
        raise HTTPException(404, "没有找到本人申请")
    if application.applicant_id == user.id and not (
        has_permission(db, user, "classroom:cancel_own")
        or has_permission(db, user, "classroom:manage_all")
    ):
        raise HTTPException(403, "当前账号没有取消教室申请的权限")


def cancel_classroom_application(
    db: Session, user: User, application: ClassroomApplication, *, release: Callable | None = None
) -> ClassroomApplication:
    authorize_cancellation(db, user, application)
    if application.status == "cancelled":
        return application
    if expire_application(db, application, now_local()):
        db.commit()
        raise HTTPException(409, "申请已超过审批期限并撤销")
    if application.status not in {"pending", "approved"}:
        raise HTTPException(409, "当前申请状态不能取消")
    if application.status == "approved":
        if release is None:
            raise HTTPException(409, "已批准的申请须由资源服务释放")
        release(db, application)
    application.status = "cancelled"
    write_audit(
        db, user.id, "classroom_application.cancelled", "classroom_application", application.id
    )
    notify(
        db,
        application.applicant_id,
        "approval",
        "教室预约已取消",
        f"申请 {application.id} 已取消；如已批准，教室时段已释放。",
        application.id,
        f"classroom:{application.id}:cancelled",
    )
    return application
