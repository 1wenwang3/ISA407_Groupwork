"""Import manually curated episode-event windows from an XLSX workbook.

Example (from the repository root):
    python -m app.cli.import_episode_events \
      --series-key unnatural_death_s1 --ep-no 1 --expected-ep-id 204577 \
      --file backend/data/subtitles/ep_events/ep01.xlsx
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.db.session import SessionLocal, init_db
from app.services.story_event_excel_import import StoryEventExcelImportService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import manually curated story-event intervals from .xlsx."
    )
    parser.add_argument(
        "--series-key", required=True, help="Stable series key, e.g. unnatural_death_s1"
    )
    parser.add_argument("--ep-no", required=True, type=int, help="Episode number")
    parser.add_argument("--file", required=True, help="Path to the .xlsx workbook")
    parser.add_argument(
        "--expected-ep-id",
        default=None,
        help="Optional verified Bilibili ep_id that must match the stored mapping",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and report the action without writing events or candidates",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    file_path = Path(args.file)
    if not file_path.is_file():
        print(
            json.dumps(
                {"ok": False, "error": f"File not found: {file_path}"},
                ensure_ascii=False,
            )
        )
        return 2

    init_db()
    db = SessionLocal()
    try:
        service = StoryEventExcelImportService()
        result = service.import_episode_events(
            db,
            file_path=file_path,
            series_key=args.series_key,
            ep_no=args.ep_no,
            expected_ep_id=args.expected_ep_id,
            dry_run=args.dry_run,
        )
        payload = {"ok": True, **result.model_dump(mode="json")}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
