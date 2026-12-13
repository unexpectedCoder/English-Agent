"""Idempotent stage-column migration for existing SQLite databases."""

import sqlite3

from sqlalchemy import create_engine

from app.migrations import ensure_learning_item_stage


def _legacy_engine(tmp_path):
    path = tmp_path / "legacy.db"
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE TABLE learning_items ("
            "id INTEGER PRIMARY KEY, status VARCHAR(10) NOT NULL)"
        )
        con.execute("INSERT INTO learning_items (status) VALUES ('learning')")
        con.commit()
    finally:
        con.close()
    return create_engine(f"sqlite:///{path}")


def test_migration_adds_stage_columns_and_defaults(tmp_path):
    engine = _legacy_engine(tmp_path)

    ensure_learning_item_stage(engine)
    ensure_learning_item_stage(engine)  # idempotent

    try:
        with engine.connect() as conn:
            columns = {
                row[1]
                for row in conn.exec_driver_sql(
                    "PRAGMA table_info(learning_items)"
                )
            }
            assert {"stage", "stage_successes"} <= columns

            stage, successes = conn.exec_driver_sql(
                "SELECT stage, stage_successes FROM learning_items"
            ).one()
    finally:
        engine.dispose()

    assert stage == "guided"
    assert successes == 0


def test_migration_is_a_noop_without_the_table(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")

    try:
        ensure_learning_item_stage(engine)
        with engine.connect() as conn:
            tables = conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
    finally:
        engine.dispose()

    assert tables == []
