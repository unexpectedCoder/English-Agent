"""Tiny, idempotent SQLite schema migrations.

The project intentionally has no migration framework: ``create_all`` creates
new tables at import time, but it never alters an existing table. Adding a
column to a live table therefore needs an explicit ``ALTER TABLE``. These
steps are idempotent and are a no-op on a freshly created database.
"""

from sqlalchemy import Engine

_STAGE_COLUMNS = {
    "stage": (
        "ALTER TABLE learning_items "
        "ADD COLUMN stage VARCHAR(20) NOT NULL DEFAULT 'guided'"
    ),
    "stage_successes": (
        "ALTER TABLE learning_items "
        "ADD COLUMN stage_successes INTEGER NOT NULL DEFAULT 0"
    ),
}


def ensure_learning_item_stage(engine: Engine) -> None:
    """Add the stage columns to an existing ``learning_items`` table."""
    with engine.begin() as conn:
        existing = {
            row[1]
            for row in conn.exec_driver_sql("PRAGMA table_info(learning_items)")
        }
        if not existing:
            # No table yet; ``create_all`` is responsible for creating it.
            return

        for column, statement in _STAGE_COLUMNS.items():
            if column not in existing:
                conn.exec_driver_sql(statement)
