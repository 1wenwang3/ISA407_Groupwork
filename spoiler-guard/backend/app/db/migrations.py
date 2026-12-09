"""Small, explicit SQLite schema migrations for local datasets.

Alembic is not part of this project's skeleton. This module only performs the
targeted change needed to let danmaku samples be stored before a story episode
link is known. Every migration is idempotent and executed in one transaction.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine


def ensure_danmaku_annotation_tables(engine: Engine) -> dict[str, Any]:
    """Create only the additive AI-annotation tables when they are missing.

    This never touches ``danmaku_samples`` or any existing row. It is safe to
    call repeatedly. It is intentionally *not* called automatically by tests or
    by this phase's verification, so the default database is not modified.
    """

    from app.models.danmaku_annotation import (
        DanmakuAiAnnotation,
        DanmakuAnnotationRun,
        DanmakuHumanReview,
    )

    existing = set(inspect(engine).get_table_names())
    tables = (
        DanmakuAnnotationRun.__table__,
        DanmakuAiAnnotation.__table__,
        DanmakuHumanReview.__table__,
    )
    created: list[str] = []
    with engine.begin() as connection:
        for table in tables:
            if table.name in existing:
                continue
            table.create(bind=connection)
            created.append(table.name)
    return {"changed": bool(created), "created_tables": created}


def rollback_danmaku_annotation_tables(engine: Engine) -> dict[str, Any]:
    """Drop the AI-annotation tables and all pre-annotation/review data.

    Destructive and explicit only. The rollback does not touch
    ``danmaku_samples`` or story-event tables. Drop order respects foreign keys.
    """

    existing = set(inspect(engine).get_table_names())
    dropped: list[str] = []
    with engine.begin() as connection:
        for name in (
            "danmaku_human_reviews",
            "danmaku_ai_annotations",
            "danmaku_annotation_runs",
        ):
            if name not in existing:
                continue
            connection.exec_driver_sql(f'DROP TABLE "{name}"')
            dropped.append(name)
    return {"changed": bool(dropped), "dropped_tables": dropped}


def ensure_danmaku_episode_id_nullable(engine: Engine) -> dict[str, Any]:
    """Rebuild ``danmaku_samples`` only if ``episode_id`` is still NOT NULL.

    SQLite cannot drop a NOT NULL constraint with ``ALTER TABLE``. The table is
    copied to a temporary table, recreated from the current ORM definition, and
    populated in the same transaction. Existing rows are preserved by id.
    """

    inspector = inspect(engine)
    if "danmaku_samples" not in inspector.get_table_names():
        return {"changed": False, "reason": "danmaku_samples table is missing"}

    columns = {column["name"]: column for column in inspector.get_columns("danmaku_samples")}
    episode_id_column = columns.get("episode_id")
    if episode_id_column is None:
        return {"changed": False, "reason": "episode_id column is missing"}
    if episode_id_column.get("nullable"):
        return {"changed": False, "reason": "episode_id is already nullable"}

    # Import here so the migration uses the exact current model definition.
    from app.models.danmaku import DanmakuSample

    column_names = [column.name for column in DanmakuSample.__table__.columns]
    quoted_columns = ", ".join(f'"{name}"' for name in column_names)

    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS danmaku_samples__copy")
        before = int(
            connection.execute(text("SELECT COUNT(*) FROM danmaku_samples")).scalar_one()
        )
        connection.exec_driver_sql(
            "CREATE TABLE danmaku_samples__copy AS SELECT * FROM danmaku_samples"
        )
        connection.exec_driver_sql("DROP TABLE danmaku_samples")
        DanmakuSample.__table__.create(bind=connection)
        connection.exec_driver_sql(
            f"INSERT INTO danmaku_samples ({quoted_columns}) "
            f"SELECT {quoted_columns} FROM danmaku_samples__copy"
        )
        after = int(
            connection.execute(text("SELECT COUNT(*) FROM danmaku_samples")).scalar_one()
        )
        if after != before:
            raise RuntimeError(
                f"danmaku_samples migration count mismatch: {before} -> {after}"
            )
        connection.exec_driver_sql("DROP TABLE danmaku_samples__copy")

    return {
        "changed": True,
        "reason": "episode_id changed from NOT NULL to nullable",
        "record_count": before,
    }


_V5_CANDIDATE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("stage_id", "VARCHAR(64)"),
    ("stage_no", "INTEGER"),
    ("stage_type", "VARCHAR(32)"),
    ("stage_label", "TEXT"),
    ("trigger_time_ms", "INTEGER"),
    ("trigger_line", "TEXT"),
    ("trigger_suggestion", "VARCHAR(64)"),
    ("characters_json", "TEXT"),
)


def ensure_story_event_v5_schema(engine: Engine) -> dict[str, Any]:
    """Add v5 stage metadata and the reveal-point table.

    This is an additive migration. It never deletes or rewrites story events,
    candidates, or any other business data. Existing SQLite tables cannot gain a
    CHECK constraint through ``ALTER TABLE``, so the trigger-window rule is
    additionally enforced with idempotent insert/update triggers. Fresh
    databases get the same rule from the ORM model's CHECK constraint.
    """

    from app.models.story import StoryEventRevealPoint

    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    added_columns: list[str] = []
    created_tables: list[str] = []
    created_triggers: list[str] = []
    missing_reason: str | None = None

    if "story_event_time_candidates" not in table_names:
        missing_reason = "story_event_time_candidates table is missing"
        existing_columns: set[str] = set()
    else:
        existing_columns = {
            column["name"]
            for column in inspector.get_columns("story_event_time_candidates")
        }

    with engine.begin() as connection:
        if missing_reason is None:
            for name, sql_type in _V5_CANDIDATE_COLUMNS:
                if name in existing_columns:
                    continue
                connection.exec_driver_sql(
                    f'ALTER TABLE "story_event_time_candidates" '
                    f'ADD COLUMN "{name}" {sql_type}'
                )
                added_columns.append(name)

            connection.exec_driver_sql(
                'CREATE INDEX IF NOT EXISTS "ix_story_time_candidate_stage" '
                'ON "story_event_time_candidates" ("stage_id")'
            )

            existing_triggers = {
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger'"
                )
            }
            for trigger_name, event in (
                ("trg_story_time_candidate_trigger_insert", "INSERT"),
                ("trg_story_time_candidate_trigger_update", "UPDATE"),
            ):
                connection.exec_driver_sql(
                    f'CREATE TRIGGER IF NOT EXISTS "{trigger_name}" '
                    f"BEFORE {event} ON story_event_time_candidates "
                    "WHEN NEW.trigger_time_ms IS NOT NULL "
                    "AND (NEW.trigger_time_ms < NEW.candidate_start_time_ms "
                    "OR NEW.trigger_time_ms > NEW.candidate_end_time_ms) "
                    "BEGIN SELECT RAISE(ABORT, "
                    "'trigger_time_ms must be within the candidate window'); END"
                )
                if trigger_name not in existing_triggers:
                    created_triggers.append(trigger_name)

        if StoryEventRevealPoint.__tablename__ not in table_names:
            StoryEventRevealPoint.__table__.create(bind=connection)
            created_tables.append(StoryEventRevealPoint.__tablename__)

    return {
        "changed": bool(added_columns or created_tables or created_triggers),
        "added_columns": added_columns,
        "created_tables": created_tables,
        "created_triggers": created_triggers,
        "missing_reason": missing_reason,
    }


_STORY_REVIEW_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "story_events": (
        ("severity", "VARCHAR(32)"),
        ("spoiler_content", "TEXT"),
        ("version", "INTEGER NOT NULL DEFAULT 1"),
    ),
    "story_event_time_candidates": (
        ("coverage", "TEXT"),
        ("evidence", "TEXT"),
        ("confidence", "VARCHAR(32)"),
        ("boundary_note", "TEXT"),
        ("version", "INTEGER NOT NULL DEFAULT 1"),
    ),
    "story_event_reveal_points": (
        ("review_status", "VARCHAR(32) NOT NULL DEFAULT 'needs_review'"),
        ("version", "INTEGER NOT NULL DEFAULT 1"),
    ),
}


def ensure_story_review_schema(engine: Engine) -> dict[str, Any]:
    """Add the additive review-workbench columns and audit table.

    No story rows, review decisions, raw evidence, danmaku samples or human
    annotations are changed. Existing rows receive the documented defaults
    (``version=1``, reveal ``review_status='needs_review'``); the new nullable
    event/stage fields stay NULL so the imported v5 values remain authoritative
    until a human edits them.

    SQLite cannot add a CHECK constraint with ``ALTER TABLE``. Fresh databases
    get the full ORM constraints; an already-created local database still gets
    the same validation in the service layer. This migration is idempotent and
    must be called once at application startup (or by a test fixture).
    """

    from app.models.story import StoryReviewAuditLog

    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    added_columns: dict[str, list[str]] = {}
    created_tables: list[str] = []

    with engine.begin() as connection:
        for table_name, columns in _STORY_REVIEW_COLUMNS.items():
            if table_name not in table_names:
                continue
            existing = {
                column["name"] for column in inspector.get_columns(table_name)
            }
            for name, sql_type in columns:
                if name in existing:
                    continue
                connection.exec_driver_sql(
                    f'ALTER TABLE "{table_name}" ADD COLUMN "{name}" {sql_type}'
                )
                added_columns.setdefault(table_name, []).append(name)

        if StoryReviewAuditLog.__tablename__ not in table_names:
            StoryReviewAuditLog.__table__.create(bind=connection)
            created_tables.append(StoryReviewAuditLog.__tablename__)

    return {
        "changed": bool(added_columns or created_tables),
        "added_columns": added_columns,
        "created_tables": created_tables,
    }
