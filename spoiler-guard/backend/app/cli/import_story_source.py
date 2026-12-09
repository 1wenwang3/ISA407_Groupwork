"""Import a markdown story source into the local database.

Example (from backend/):
    python -m app.cli.import_story_source \
      --series-key unnatural_death_s1 \
      --file data/story_sources/unnatural_death_s1.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.db.session import SessionLocal, init_db
from app.services.story_service import StoryService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Import a markdown story source.")
    parser.add_argument(
        "--series-key", required=True, help="Stable series key, e.g. unnatural_death_s1"
    )
    parser.add_argument("--file", required=True, help="Path to the markdown story source")
    parser.add_argument(
        "--relative-path",
        default=None,
        help="Optional relative path stored for provenance (defaults to the given file path)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    file_path = Path(args.file)
    if not file_path.is_file():
        print(
            json.dumps({"ok": False, "error": f"File not found: {file_path}"}, ensure_ascii=False)
        )
        return 2

    init_db()
    db = SessionLocal()
    try:
        service = StoryService()
        result = service.import_markdown_file(
            db,
            series_key=args.series_key,
            file_path=file_path,
            relative_path=args.relative_path,
        )
        payload = result.model_dump(mode="json")
        print(json.dumps({"ok": True, **payload}, ensure_ascii=False, indent=2))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
