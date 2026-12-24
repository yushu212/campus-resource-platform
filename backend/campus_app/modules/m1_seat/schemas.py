"""Request validation schemas owned by the M1 study-seat reservation module."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

PowerType = Literal["fixed", "track", "none"]
POWER_TYPE_LABELS: dict[str, str] = {
    "fixed": "固定插座",
    "track": "移动导轨插座",
    "none": "无电源",
}


class M1ReservationInput(BaseModel):
    """Seat and time range requested by a student."""

    seat_id: str = Field(min_length=1, max_length=40)
    start_at: datetime
    duration_hours: int = Field(ge=1, le=24)


class M1CheckInInput(BaseModel):
    """Daily room dynamic code submitted by a student."""

    code: str = Field(min_length=4, max_length=24)


class M1QrCheckInInput(BaseModel):
    """Payload submitted after scanning a study-room screen QR code."""

    room_id: str = Field(min_length=1, max_length=40)
    code: str = Field(min_length=4, max_length=24)
    reservation_id: str | None = Field(default=None, max_length=40)
