"""Database invariants for D, exercised on real migrated schemas."""

from datetime import datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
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


def test_d_upgrade_downgrade_and_replay_with_existing_rows(database_url):
    config = migration_config(database_url)
    previous = "a1f7c3d9e201"
    latest = "91f3db2c896a"
    command.upgrade(config, previous)
    engine = create_engine(database_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO resource_holds
                (resource_type, resource_id, module, source_id, start_at, end_at, reason, active, created_at)
                VALUES ('seat', 'A01', 'M3', 'WO-1', '2026-12-24 10:00', '2026-12-24 11:00',
                        'repair', :active, '2026-12-23 09:00')
            """),
                [{"active": False}, {"active": True}],
            )
            conn.execute(
                text("""
                INSERT INTO audit_events (entity_type, entity_id, action, details, created_at)
                VALUES ('work_order', 'WO-1', 'work_order.started', '{}', '2026-12-24 10:00')
            """)
            )
        for version in [latest, previous, latest]:
            if version == previous:
                command.downgrade(config, version)
            else:
                command.upgrade(config, version)
            schema = inspect(engine)
            columns = {col["name"] for col in schema.get_columns("resource_holds")}
            keys = {idx["name"] for idx in schema.get_indexes("resource_holds")}
            timeline = {i["name"]: i["column_names"] for i in schema.get_indexes("audit_events")}
            assert ("released_at" in columns) == (version == latest)
            assert ("uq_hold_active_source_target" in keys) == (version == latest)
            if version == latest:
                assert timeline["ix_audit_entity_timeline"] == [
                    "entity_type",
                    "entity_id",
                    "created_at",
                    "id",
                ]
            else:
                assert "ix_audit_entity_timeline" not in timeline
            with engine.connect() as conn:
                assert conn.scalar(text("SELECT version_num FROM alembic_version")) == version
                assert conn.execute(
                    text("SELECT source_id, active FROM resource_holds ORDER BY id")
                ).all() == [("WO-1", False), ("WO-1", True)]
                assert conn.execute(text("SELECT entity_id, action FROM audit_events")).one() == (
                    "WO-1",
                    "work_order.started",
                )
                if version == latest:
                    assert conn.scalars(text("SELECT released_at FROM resource_holds")).all() == [
                        None,
                        None,
                    ]
    finally:
        engine.dispose()


def test_downgrade_does_not_discard_recorded_release_time(database_url):
    config = migration_config(database_url)
    command.upgrade(config, "892e45b5fb65")
    engine = create_engine(database_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO resource_holds
                (resource_type, resource_id, module, source_id, start_at, end_at, reason,
                 active, created_at, released_at)
                VALUES ('room', 'C201', 'M2', 'APP-2', '2026-12-24 10:00', '2026-12-24 11:00',
                        'cancelled', false, '2026-12-23 09:00', '2026-12-23 12:00')
            """)
            )
        with pytest.raises(RuntimeError, match="Cannot drop recorded release times"):
            command.downgrade(config, "a11579eeaa53")
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "892e45b5fb65"
            assert (
                conn.scalar(
                    text("SELECT COUNT(*) FROM resource_holds WHERE released_at IS NOT NULL")
                )
                == 1
            )
    finally:
        engine.dispose()
