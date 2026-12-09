"""Import and inspect the Bilibili danmaku XML dataset.

Examples (run from the repository root so the default database resolves to
``data/spoiler_guard.db``):

    python -m app.cli.import_danmaku files
    python -m app.cli.import_danmaku import-all
    python -m app.cli.import_danmaku stats
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.db.migrations import ensure_danmaku_episode_id_nullable
from app.db.session import SessionLocal, engine, init_db
from app.schemas.story import EpisodeMappingCreateRequest
from app.services.danmaku_service import DEFAULT_SERIES_KEY, DanmakuService
from app.services.story_service import StoryService


def _default_directory() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "danmaku"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Bilibili danmaku XML dataset utility.")
    parser.add_argument("--series-key", default=DEFAULT_SERIES_KEY)
    parser.add_argument("--directory", default=str(_default_directory()))
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("files", help="List source files and XML quality counts.")

    import_parser = subparsers.add_parser("import", help="Import one episode/file.")
    import_parser.add_argument("--file", default=None, help="File name inside the data directory.")
    import_parser.add_argument("--episode-no", type=int, default=None)
    import_parser.add_argument("--dry-run", action="store_true")
    import_parser.add_argument("--require-verified-ep-id", action="store_true")

    import_all_parser = subparsers.add_parser(
        "import-all",
        help="Import all ep*.danmaku.xml files.",
    )
    import_all_parser.add_argument("--dry-run", action="store_true")
    import_all_parser.add_argument("--require-verified-ep-id", action="store_true")

    stats_parser = subparsers.add_parser("stats", help="Show database and source quality stats.")
    stats_parser.add_argument("--no-source-quality", action="store_true")

    mapping_parser = subparsers.add_parser(
        "sync-mappings",
        help="Create/update verified Bilibili EP ID mappings via StoryService.",
    )
    mapping_parser.add_argument(
        "--mapping",
        action="append",
        required=True,
        metavar="EP_NO=EP_ID",
        help="Repeat for each episode, e.g. --mapping 1=204577.",
    )
    mapping_parser.add_argument(
        "--evidence",
        default="user-provided verified Bilibili EP ID mapping",
    )

    subparsers.add_parser(
        "migrate-nullable-episode-id",
        help="Make danmaku_samples.episode_id nullable on an existing SQLite DB.",
    )
    return parser


def _print(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _parse_mappings(values: list[str]) -> list[tuple[int, str]]:
    mappings: list[tuple[int, str]] = []
    seen: set[int] = set()
    for value in values:
        if "=" not in value:
            raise ValueError(f"Invalid mapping (expected EP_NO=EP_ID): {value}")
        ep_no_text, ep_id_text = value.split("=", 1)
        ep_no = int(ep_no_text.strip())
        ep_id = ep_id_text.strip()
        if ep_no < 1 or not ep_id:
            raise ValueError(f"Invalid mapping (expected EP_NO=EP_ID): {value}")
        if ep_no in seen:
            raise ValueError(f"Duplicate mapping for episode {ep_no}.")
        seen.add(ep_no)
        mappings.append((ep_no, ep_id))
    return mappings


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    service = DanmakuService()

    if args.command == "files":
        quality = service.scan_source_quality(directory=args.directory)
        _print({"ok": True, **quality.model_dump(mode="json")})
        return 0

    if args.command == "migrate-nullable-episode-id":
        migration = ensure_danmaku_episode_id_nullable(engine)
        init_db()
        _print({"ok": True, **migration})
        return 0

    init_db()
    # Existing databases created by the earlier importer have a NOT NULL
    # episode_id column and no source-file hash table. Apply the targeted,
    # idempotent migration before any read/write command.
    migration = ensure_danmaku_episode_id_nullable(engine)
    db = SessionLocal()
    try:
        if args.command == "sync-mappings":
            try:
                mappings = _parse_mappings(args.mapping)
            except ValueError as exc:
                _print({"ok": False, "error": str(exc)})
                return 2
            story_service = StoryService()
            results = []
            for ep_no, ep_id in mappings:
                output = story_service.upsert_mapping(
                    db,
                    request=EpisodeMappingCreateRequest(
                        series_key=args.series_key,
                        ep_no=ep_no,
                        ep_id=ep_id,
                        evidence=args.evidence,
                        verified=True,
                    ),
                )
                results.append(output.model_dump(mode="json"))
            _print({"ok": True, "mappings": results, "migration": migration})
            return 0

        if args.command == "import":
            if args.file is None and args.episode_no is None:
                _print({"ok": False, "error": "Provide --file or --episode-no."})
                return 2
            file_name = args.file
            if file_name is None:
                file_name = f"ep{args.episode_no:02d}.danmaku.xml"
            try:
                path = service.resolve_data_file(
                    directory=args.directory,
                    file_name=file_name,
                )
                result = service.import_file(
                    db,
                    series_key=args.series_key,
                    file_path=path,
                    episode_no=args.episode_no,
                    dry_run=args.dry_run,
                    require_verified_ep_id=args.require_verified_ep_id,
                )
            except Exception as exc:
                _print({"ok": False, "error": str(exc)})
                return 1
            _print({"ok": True, **result.model_dump(mode="json")})
            return 0

        if args.command == "import-all":
            try:
                result = service.import_all(
                    db,
                    series_key=args.series_key,
                    directory=args.directory,
                    dry_run=args.dry_run,
                    require_verified_ep_id=args.require_verified_ep_id,
                )
            except Exception as exc:
                _print({"ok": False, "error": str(exc)})
                return 1
            _print({"ok": True, **result.model_dump(mode="json")})
            return 0

        if args.command == "stats":
            try:
                result = service.get_dataset_stats(
                    db,
                    series_key=args.series_key,
                    directory=None if args.no_source_quality else args.directory,
                )
            except Exception as exc:
                _print({"ok": False, "error": str(exc)})
                return 1
            _print({"ok": True, **result.model_dump(mode="json")})
            return 0
    finally:
        db.close()

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
