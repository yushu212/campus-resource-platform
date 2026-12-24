"""Application operations shared with the optional confirmation gateway."""

from campus_app.modules.m1_seat.booking import cancel_reservation, create_reservation
from campus_app.modules.m2_classroom.service import create_classroom_application
from campus_app.modules.m3_maintenance.service import cancel_work_order, create_work_order

__all__ = [
    "create_reservation",
    "cancel_reservation",
    "create_classroom_application",
    "create_work_order",
    "cancel_work_order",
]
