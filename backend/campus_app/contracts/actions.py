"""Application operations shared with the optional confirmation gateway."""

from campus_app.modules.m1_seat.schemas import M1ReservationInput
from campus_app.modules.m1_seat.service import (
    cancel_reservation,
    check_reservation,
    create_reservation,
    expire_no_show,
)
from campus_app.modules.m2_classroom.service import create_classroom_application, expire_application
from campus_app.modules.m3_maintenance.service import cancel_work_order, create_work_order

__all__ = [
    "check_reservation",
    "M1ReservationInput",
    "expire_no_show",
    "expire_application",
    "create_reservation",
    "cancel_reservation",
    "create_classroom_application",
    "create_work_order",
    "cancel_work_order",
]
