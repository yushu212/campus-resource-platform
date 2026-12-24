"""D resource-process operations for whole-room holds."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from campus_app.clock import now_local
from campus_app.domain import (
    find_room_conflict,
    room_hours_allow,
)
from campus_app.models import (
    ClassroomApplication,
    ResourceHold,
    Room,
)


def acquire_m2(db: Session, application: ClassroomApplication) -> Room:
    if application.end_at <= now_local():
        raise HTTPException(409, "申请时段已结束，不能批准")
    room = db.scalar(select(Room).where(Room.id == application.room_id).with_for_update())
    if room is None:
        raise HTTPException(404, "教室资料不存在")
    if not room.active or not room_hours_allow(room, application.start_at, application.end_at):
        raise HTTPException(409, "申请时段已不在当前开放时间内")
    conflict = find_room_conflict(db, room, application.start_at, application.end_at)
    if conflict:
        raise HTTPException(
            409, {"message": "教室时段已有占用，申请仍可重新处理", "source": conflict}
        )
    application.status = "approved"
    db.add(
        ResourceHold(
            resource_type="room",
            resource_id=room.id,
            module="M2",
            source_id=application.id,
            start_at=application.start_at,
            end_at=application.end_at,
            reason="整教室预约审批通过",
            active=True,
        )
    )
    return room


def release_m2(db: Session, application: ClassroomApplication) -> None:
    released_at = now_local()
    for hold in db.scalars(
        select(ResourceHold).where(
            ResourceHold.module == "M2",
            ResourceHold.source_id == application.id,
            ResourceHold.active.is_(True),
        )
    ):
        hold.release(released_at)
