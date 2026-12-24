"""Database invariants for D, exercised on real migrated schemas."""

from datetime import datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError

from campus_app.models import AuditEvent, ResourceHold

from .conftest import login


def migration_config(url):
    config = Config()
    config.set_main_option("script_location", "backend/migrations")
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def test_active_hold_identity(system):
    _, sessions = system
    start = datetime(2026, 12, 24, 10)

    def hold(source="WO-1", module="M3", target="A01", active=True):
        return ResourceHold(
            module=module,
            source_id=source,
            resource_type="seat",
            resource_id=target,
            active=active,
            reason="test",
            start_at=start,
            end_at=start + timedelta(hours=1),
        )

    with sessions.begin() as db:
        db.add_all(
            [
                hold(),
                hold(active=False),
                hold(active=False),
                hold(source="WO-2"),
                hold(target="A02"),
                hold(module="M2"),
            ]
        )
    with pytest.raises(IntegrityError), sessions.begin() as db:
        db.add(hold())
    with sessions() as db:
        assert len(db.scalars(select(ResourceHold)).all()) == 6


def test_upgrade_preserves_and_reports_conflicting_active_holds(database_url):
    config = migration_config(database_url)
    command.upgrade(config, "a1f7c3d9e201")
    engine = create_engine(database_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO resource_holds
                (resource_type, resource_id, module, source_id, start_at, end_at, reason, active, created_at)
                VALUES ('room', 'C201', 'M2', 'APP-1', '2026-12-24 10:00', '2026-12-24 11:00',
                        :reason, true, '2026-12-23 09:00')
            """),
                [{"reason": "original"}, {"reason": "duplicate"}],
            )
        with pytest.raises(RuntimeError, match="duplicate active resource holds"):
            command.upgrade(config, "head")
        with engine.connect() as conn:
            assert conn.scalars(
                text("SELECT reason FROM resource_holds WHERE active ORDER BY id")
            ).all() == ["original", "duplicate"]
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "a1f7c3d9e201"
    finally:
        engine.dispose()


def test_entity_timeline_pagination_resolves_tied_times(system):
    client, sessions = system
    time = datetime(2026, 12, 24, 10)
    with sessions.begin() as db:
        for kind, entity, action, stamp in [
            ("seat", "A01", "seat.created", time),
            ("room", "A01", "room.updated", time),
            ("seat", "A02", "seat.created", time),
            ("seat", "A01", "seat.disabled", time),
            ("seat", "A01", "seat.enabled", time + timedelta(minutes=1)),
        ]:
            db.add(AuditEvent(entity_type=kind, entity_id=entity, action=action, created_at=stamp))
    login(client, "admin")
    actions = []
    for offset in [0, 2]:
        page = client.get(
            "/api/v1/admin/audit",
            params={"entity_type": "seat", "entity_id": "A01", "limit": 2, "offset": offset},
        )
        assert page.status_code == 200
        actions.extend(row["action"] for row in page.json())
    assert actions == ["seat.enabled", "seat.disabled", "seat.created"]
