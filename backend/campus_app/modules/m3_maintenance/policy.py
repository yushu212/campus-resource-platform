"""M3 deadlines and storage-compatible reservation state."""

from campus_app.config import WORK_ORDER_SLA_HOURS

SLA_HOURS = {"urgent": 2, "high": 8, "normal": WORK_ORDER_SLA_HOURS, "low": 48}
# reservations.status is VARCHAR(20) on PostgreSQL.
EXEMPT = "maintenance_cancel"
PUBLIC_EXEMPT = "cancelled_by_maintenance"
