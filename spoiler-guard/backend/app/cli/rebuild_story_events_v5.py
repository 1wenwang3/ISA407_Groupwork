"""Rebuild the unnatural-death story events from the v5 stage workbook.

The v5 workbook is the authoritative source for EP01-EP10. This command is
deliberately conservative:

* without ``--apply`` it only parses, validates, and reports (dry run);
* with ``--apply`` it first writes a timestamped SQLite backup and a JSON
  inventory of the rows that will be replaced, then runs the additive schema
  migration, and finally rebuilds events/candidates/reveal points inside a
  single transaction (any failure rolls that transaction back);
* human review / danmaku annotation rows are never deleted. Links to an event
  that still exists after the rebuild are preserved, links to a vanished event
  are nulled explicitly.

Example (from the repository root):
    python -m app.cli.rebuild_story_events_v5 \
      --series-key unnatural_death_s1 \
      --file "非自然死亡_事件库_校验整理版v5.xlsx" \
      --expected-sha256 64312d3731fe6322c6ed6db2b19a2976f94c60e440011fbf4183d49e036c2a0f \
      --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from app.db.migrations import ensure_story_event_v5_schema
from app.db.session import SessionLocal, engine
from app.models.danmaku import DanmakuSample
from app.models.danmaku_annotation import DanmakuAiAnnotation, DanmakuHumanReview
from app.models.story import (
    EpisodeMapping,
    Series,
    StoryEpisode,
    StoryEvent,
    StoryEventRevealPoint,
    StoryEventTimeCandidate,
)
from app.services.story_event_v5_import import (
    StoryEventV5ImportService,
    WorkbookFormatError,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Rebuild EP01-EP10 story events from the v5 stage workbook."
    )
    parser.add_argument(
        "--series-key",
        required=True,
        help="Stable series key, e.g. unnatural_death_s1",
    )
    parser.add_argument("--file", required=True, help="Path to the v5 .xlsx workbook")
    parser.add_argument(
        "--expected-sha256",
        default=None,
        help="Optional SHA-256 the workbook must match before any change",
    )
    parser.add_argument(
        "--expected-ep-id",
        action="append",
        default=[],
        metavar="EP=ID",
        help="Optional verified ep_id guard, repeatable (e.g. 1=204577)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and report only (default when --apply is absent)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Back up, migrate, then rebuild events in one transaction",
    )
    parser.add_argument(
        "--backup-dir",
        default="data/backups",
        help="Directory for the timestamped DB backup and inventory JSON",
    )
    parser.add_argument(
        "--skip-backup",
        action="store_true",
        help="Apply without writing a backup. Not recommended.",
    )
    return parser


def _parse_expected_ep_ids(values: list[str]) -> dict[int, str]:
    result: dict[int, str] = {}
    for value in values:
        if "=" not in value:
            raise SystemExit(f"--expected-ep-id must be EP=ID, got {value!r}")
        ep_part, id_part = value.split("=", 1)
        try:
            ep_no = int(ep_part)
        except ValueError as exc:
            raise SystemExit(f"Invalid episode number in --expected-ep-id: {value!r}") from exc
        cleaned_id = id_part.strip()
        if ep_no < 1 or not cleaned_id:
            raise SystemExit(f"Invalid --expected-ep-id: {value!r}")
        result[ep_no] = cleaned_id
    return result


def _sqlite_path() -> Path | None:
    url = make_url(engine.url)
    if url.get_backend_name() != "sqlite":
        return None
    if not url.database or url.database == ":memory:":
        return None
    return Path(url.database).expanduser().resolve()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _backup_database(backup_dir: Path) -> dict[str, Any] | None:
    database_path = _sqlite_path()
    if database_path is None:
        return None
    if not database_path.is_file():
        raise FileNotFoundError(f"Database file not found: {database_path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"spoiler_guard_{_timestamp()}.db"
    shutil.copy2(database_path, target)
    return {
        "source_path": str(database_path),
        "backup_path": str(target),
        "sha256": _sha256(target),
        "size_bytes": target.stat().st_size,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _build_inventory(db) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    from sqlalchemy import inspect

    table_names = set(inspect(db.get_bind()).get_table_names())
    events = db.execute(
        select(
            StoryEvent.event_id,
            StoryEvent.ep_no,
            StoryEvent.event_description,
            StoryEvent.review_status,
            StoryEvent.time_status,
            StoryEvent.spoiler_type,
        ).order_by(StoryEvent.ep_no, StoryEvent.event_index, StoryEvent.event_id)
    ).all()
    event_ids = [row.event_id for row in events]
    candidates = []
    if event_ids:
        candidates = db.execute(
            select(
                StoryEventTimeCandidate.candidate_id,
                StoryEventTimeCandidate.event_id,
                StoryEventTimeCandidate.candidate_start_time_ms,
                StoryEventTimeCandidate.candidate_end_time_ms,
                StoryEventTimeCandidate.review_status,
            )
            .where(StoryEventTimeCandidate.event_id.in_(event_ids))
            .order_by(StoryEventTimeCandidate.event_id)
        ).all()
    reveal_points = []
    if event_ids and "story_event_reveal_points" in table_names:
        reveal_points = db.execute(
            select(
                StoryEventRevealPoint.id,
                StoryEventRevealPoint.event_id,
                StoryEventRevealPoint.level,
                StoryEventRevealPoint.status,
            ).where(StoryEventRevealPoint.event_id.in_(event_ids))
        ).all()

    human_links = db.execute(
        select(
            DanmakuHumanReview.id,
            DanmakuHumanReview.matched_event_id,
            DanmakuHumanReview.label,
        ).where(DanmakuHumanReview.matched_event_id.is_not(None))
    ).all()
    sample_links = db.execute(
        select(
            DanmakuSample.id,
            DanmakuSample.matched_event_id,
        ).where(DanmakuSample.matched_event_id.is_not(None))
    ).all()

    def _count(model: Any) -> int:
        return int(db.scalar(select(func.count()).select_from(model)) or 0)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "story_events": [dict(row._mapping) for row in events],
        "story_event_time_candidates": [dict(row._mapping) for row in candidates],
        "story_event_reveal_points": [dict(row._mapping) for row in reveal_points],
        "human_review_event_links": [dict(row._mapping) for row in human_links],
        "danmaku_sample_event_links": [dict(row._mapping) for row in sample_links],
        "protected_counts": {
            "series": _count(Series),
            "story_episodes": _count(StoryEpisode),
            "episode_mappings": _count(EpisodeMapping),
            "danmaku_samples": _count(DanmakuSample),
            "danmaku_human_reviews": _count(DanmakuHumanReview),
            "danmaku_ai_annotations": _count(DanmakuAiAnnotation),
        },
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.apply and args.dry_run:
        print(
            json.dumps(
                {"ok": False, "error": "--apply and --dry-run are mutually exclusive."},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2
    apply = bool(args.apply)
    file_path = Path(args.file)
    if not file_path.is_file():
        print(
            json.dumps(
                {"ok": False, "error": f"File not found: {file_path}"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2

    expected_ep_ids = _parse_expected_ep_ids(args.expected_ep_id)

    # Dry runs must not create tables, so init_db() is only called for --apply
    # and only after the backup and inventory have been written.
    db = SessionLocal()
    try:
        service = StoryEventV5ImportService()
        if apply:
            backup_dir = Path(args.backup_dir)
            backup = None if args.skip_backup else _backup_database(backup_dir)
            if args.skip_backup:
                print(
                    json.dumps(
                        {"warning": "Database backup skipped by --skip-backup."},
                        ensure_ascii=False,
                    )
                )
            else:
                inventory_path = backup_dir / f"inventory_before_{_timestamp()}.json"
                inventory_path.write_text(
                    json.dumps(_build_inventory(db), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                assert backup is not None
                backup["inventory_path"] = str(inventory_path)
                print(
                    json.dumps(
                        {
                            "backup": backup,
                            "message": "Backup and inventory written before apply.",
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )

            migration = ensure_story_event_v5_schema(engine)
            print(
                json.dumps(
                    {"schema_migration": migration},
                    ensure_ascii=False,
                    indent=2,
                )
            )

        result = service.import_workbook(
            db,
            file_path=file_path,
            series_key=args.series_key,
            expected_sha256=args.expected_sha256,
            expected_ep_ids=expected_ep_ids or None,
            dry_run=not apply,
            # A dry run plans the same replacement as --apply but never writes.
            replace_existing=True,
        )
        payload: dict[str, Any] = {
            "ok": True,
            "mode": "apply" if apply else "dry-run",
            **result.model_dump(mode="json"),
        }
        if apply and backup is not None:
            payload["backup"] = backup
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except WorkbookFormatError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI must report, not traceback
        print(
            json.dumps(
                {"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
