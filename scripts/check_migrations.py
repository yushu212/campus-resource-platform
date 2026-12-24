"""Verify Alembic single-head invariant, empty replay, and data-preserving upgrade.

Works against SQLite (default temporary files) or a PostgreSQL database URL passed via
--database-url (empty disposable database only).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

REPO_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = REPO_ROOT / "backend" / "alembic.ini"
INITIAL_REVISION = "24d3005ea3f6"


def make_config(database_url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def check_single_head(database_url: str) -> str:
    script_dir = ScriptDirectory.from_config(make_config(database_url))
    heads = script_dir.get_heads()
    if len(heads) != 1:
        raise RuntimeError(f"Expected exactly 1 Alembic head, found {len(heads)}: {heads}")
    return heads[0]


def verify_empty_replay(database_url: str) -> None:
    cfg = make_config(database_url)
    command.upgrade(cfg, "head")
    command.check(cfg)
    engine = create_engine(database_url)
    try:
        tables = set(inspect(engine).get_table_names())
        required = {
            "users",
            "rooms",
            "seats",
            "reservations",
            "classroom_applications",
            "work_orders",
            "resource_holds",
            "notifications",
            "audit_events",
            "app_settings",
            "role_definitions",
        }
        missing = required - tables
        if missing:
            raise RuntimeError(f"Empty replay missing tables: {sorted(missing)}")
    finally:
        engine.dispose()


def verify_data_preserving_upgrade(database_url: str) -> None:
    cfg = make_config(database_url)
    command.upgrade(cfg, INITIAL_REVISION)

    engine = create_engine(database_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users "
                    "(id, username, display_name, password_hash, role, active, created_at) "
                    "VALUES (9001, 'mig_student', '迁移验证学生', 'hash', 'student', true, '2026-10-31 12:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO rooms "
                    "(id, name, area, room_type, capacity, open_time, close_time, active) "
                    "VALUES ('MIG-R1', '迁移验证自习室', '北区', 'study', 10, '07:00', '23:00', true)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO seats (id, room_id, label, has_power, accessible, active) "
                    "VALUES ('MIG-S1', 'MIG-R1', 'M01', true, false, true)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO reservations "
                    "(id, seat_id, user_id, start_at, end_at, duration_hours, status, checkin_code_hash, violation, created_at) "
                    "VALUES ('MIG-RES-1', 'MIG-S1', 9001, "
                    "'2026-11-01 09:00:00', '2026-11-01 11:00:00', 2, 'confirmed', 'legacy-hash', false, '2026-10-31 12:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO notifications "
                    "(id, user_id, kind, title, message, related_id, unique_key, created_at) "
                    "VALUES (9201, 9001, 'reservation', '存量提醒', '升级后应保留', "
                    "'MIG-RES-1', 'mig-notice-1', '2026-10-31 12:00:00')"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    command.check(cfg)

    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            user_row = conn.execute(
                text("SELECT username, department_id, email FROM users WHERE id = 9001")
            ).one()
            if user_row[0] != "mig_student":
                raise RuntimeError(f"Legacy user lost after migration: {user_row}")
            res_row = conn.execute(
                text("SELECT id, status, idempotency_key FROM reservations WHERE id = 'MIG-RES-1'")
            ).one()
            if res_row[1] != "confirmed":
                raise RuntimeError(f"Legacy reservation corrupted after migration: {res_row}")
            notice_row = conn.execute(
                text("SELECT title, email_attempts FROM notifications WHERE id = 9201")
            ).one()
            if notice_row != ("存量提醒", 0):
                raise RuntimeError(f"Legacy notification corrupted after migration: {notice_row}")
    finally:
        engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Alembic migration safety.")
    parser.add_argument(
        "--database-url",
        default="",
        help="Optional target database URL (e.g. PostgreSQL) for data-preserving upgrade check.",
    )
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="campus-mig-check-") as tmp:
        tmp_path = Path(tmp)
        empty_sqlite = f"sqlite:///{tmp_path / 'empty.db'}"
        legacy_sqlite = f"sqlite:///{tmp_path / 'legacy.db'}"

        head = check_single_head(empty_sqlite)
        print(f"[OK] Single Alembic head verified: {head}")

        verify_empty_replay(empty_sqlite)
        print("[OK] SQLite empty replay and model comparison succeeded")

        verify_data_preserving_upgrade(legacy_sqlite)
        print("[OK] SQLite data-preserving upgrade (initial -> head) succeeded")

    if args.database_url:
        engine = create_engine(args.database_url)
        try:
            if inspect(engine).get_table_names():
                parser.error("--database-url requires an empty, disposable database")
        finally:
            engine.dispose()
        verify_data_preserving_upgrade(args.database_url)
        print("[OK] External database data-preserving upgrade (initial -> head) succeeded")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[FAIL] Migration check failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
