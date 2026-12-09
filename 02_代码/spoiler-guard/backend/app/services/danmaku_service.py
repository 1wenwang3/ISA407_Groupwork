"""Import and query normalized Bilibili danmaku samples.

The import path is intentionally annotation-free: it never labels a sample as a
spoiler, never associates a story event, and never treats the danmaku appearance
time as a story reveal time.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.repositories.danmaku_repository import DanmakuRepository
from app.schemas.danmaku import (
    DanmakuBatchImportResponse,
    DanmakuDatasetStatsOut,
    DanmakuEpisodeStatsOut,
    DanmakuFileSkipOut,
    DanmakuImportResultOut,
    DanmakuParseIssueOut,
    DanmakuSampleListResponse,
    DanmakuSampleOut,
    DanmakuSourceFileQualityOut,
    DanmakuSourceQualityOut,
)
from app.services.danmaku_parser import (
    DanmakuXMLParseError,
    ParsedDanmakuRecord,
    parse_danmaku_xml,
)

DEFAULT_SERIES_KEY = "unnatural_death_s1"
EXPECTED_EPISODE_NOS = tuple(range(1, 11))
_EPISODE_FILE_RE = re.compile(r"^ep(\d+)\.danmaku\.xml$", re.IGNORECASE)


class DanmakuImportError(ValueError):
    """Base class for safe, user-facing danmaku import failures."""


class DanmakuSeriesNotFoundError(DanmakuImportError):
    pass


class DanmakuEpisodeNotFoundError(DanmakuImportError):
    pass


class DanmakuFileError(DanmakuImportError):
    pass


class DanmakuNoValidRecordsError(DanmakuImportError):
    pass


class DanmakuEpIdRequiredError(DanmakuImportError):
    pass


def _episode_no_from_file_name(file_name: str) -> int | None:
    match = _EPISODE_FILE_RE.match(file_name)
    return int(match.group(1)) if match else None


def _safe_file_name(file_name: str) -> str:
    candidate = file_name.strip().replace("\\", "/")
    if not candidate or "/" in candidate:
        raise DanmakuFileError("file_name must be a single XML filename, not a path.")
    if candidate != file_name.strip():
        raise DanmakuFileError("file_name must be a single XML filename, not a path.")
    return candidate


def _distribution(records: list[ParsedDanmakuRecord]) -> tuple[dict[str, int], dict[str, int]]:
    mode_counter = Counter(record.mode for record in records)
    pool_counter = Counter(record.pool for record in records)
    modes = {str(key): count for key, count in sorted(mode_counter.items())}
    pools = {
        ("unknown" if key is None else str(key)): count
        for key, count in sorted(pool_counter.items(), key=lambda item: str(item[0]))
    }
    return modes, pools


def _source_key(
    *,
    episode_no: int,
    source_file: str,
    source_record_index: int,
    content_hash: str,
) -> str:
    payload = {
        "episode_no": episode_no,
        "source_file": source_file,
        "source_record_index": source_record_index,
        "content_hash": content_hash,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _source_quality_empty(directory: Path) -> DanmakuSourceQualityOut:
    return DanmakuSourceQualityOut(
        directory=str(directory),
        files_found=0,
        raw_record_count=0,
        parsed_count=0,
        empty_text_count=0,
        invalid_record_count=0,
        duplicate_content_count=0,
        files=[],
    )


def _quality_for_file(path: Path) -> DanmakuSourceFileQualityOut:
    data = path.read_bytes()
    file_sha256 = hashlib.sha256(data).hexdigest()
    try:
        parsed = parse_danmaku_xml(data)
    except DanmakuXMLParseError as exc:
        return DanmakuSourceFileQualityOut(
            file_name=path.name,
            file_size_bytes=len(data),
            sha256=file_sha256,
            status="invalid_xml",
            raw_record_count=0,
            parsed_count=0,
            empty_text_count=0,
            invalid_record_count=0,
            duplicate_content_count=0,
            mode_distribution={},
            pool_distribution={},
            error=str(exc),
        )

    modes, pools = _distribution(parsed.records)
    earliest = min((record.video_time_ms for record in parsed.records), default=None)
    latest = max((record.video_time_ms for record in parsed.records), default=None)
    return DanmakuSourceFileQualityOut(
        file_name=path.name,
        file_size_bytes=len(data),
        sha256=file_sha256,
        status="ok" if parsed.records else "empty",
        raw_record_count=parsed.total_records,
        parsed_count=len(parsed.records),
        empty_text_count=parsed.empty_text_count,
        invalid_record_count=parsed.invalid_record_count,
        duplicate_content_count=parsed.duplicate_content_count,
        earliest_video_time_ms=earliest,
        latest_video_time_ms=latest,
        mode_distribution=modes,
        pool_distribution=pools,
    )


class DanmakuService:
    def __init__(self, repository: DanmakuRepository | None = None) -> None:
        self._repository = repository or DanmakuRepository()

    def resolve_data_file(self, *, directory: str | Path, file_name: str) -> Path:
        safe_name = _safe_file_name(file_name)
        base = Path(directory).expanduser().resolve()
        candidate = (base / safe_name).resolve()
        if candidate.parent != base:
            raise DanmakuFileError("file_name must stay inside the danmaku data directory.")
        if not candidate.is_file():
            raise DanmakuFileError(f"Danmaku file not found: {safe_name}")
        return candidate

    def import_file(
        self,
        db: Session,
        *,
        series_key: str,
        file_path: str | Path,
        episode_no: int | None = None,
        dry_run: bool = False,
        require_verified_ep_id: bool = False,
    ) -> DanmakuImportResultOut:
        path = Path(file_path).expanduser().resolve()
        file_name = path.name
        inferred_episode_no = _episode_no_from_file_name(file_name)
        if episode_no is None:
            episode_no = inferred_episode_no
        if episode_no is None:
            raise DanmakuFileError(
                "Cannot infer episode number from filename; provide episode_no explicitly."
            )
        if inferred_episode_no is not None and inferred_episode_no != episode_no:
            raise DanmakuFileError(
                "episode_no does not match the episode number in the filename."
            )
        if not path.is_file():
            raise DanmakuFileError(f"Danmaku file not found: {file_name}")

        series = self._repository.get_series(db, series_key=series_key)
        if series is None:
            raise DanmakuSeriesNotFoundError(f"Series not found: {series_key}")

        # Importing raw samples must not require the story episode or the
        # external Bilibili EP mapping. `episode_no` comes from the filename and
        # remains the stable association; links can be filled later.
        episode = self._repository.get_story_episode(
            db,
            series_key=series_key,
            episode_no=episode_no,
        )
        story_episode_id = episode.id if episode is not None else None

        ep_id = self._repository.get_verified_ep_id(
            db,
            series_id=series.id,
            episode_no=episode_no,
        )
        if require_verified_ep_id and not ep_id:
            raise DanmakuEpIdRequiredError(
                f"Episode {episode_no} has no verified Bilibili ep_id mapping."
            )

        try:
            data = path.read_bytes()
        except OSError as exc:
            raise DanmakuFileError(f"Cannot read danmaku file: {file_name}") from exc

        file_sha256 = hashlib.sha256(data).hexdigest()
        try:
            parsed = parse_danmaku_xml(data)
        except DanmakuXMLParseError as exc:
            raise DanmakuFileError(str(exc)) from exc
        if not parsed.records:
            raise DanmakuNoValidRecordsError(
                f"No valid danmaku records found in {file_name}."
            )

        existing = self._repository.existing_source_records(
            db,
            series_id=series.id,
            source_file=file_name,
        )
        source_record = self._repository.get_source_file(
            db,
            series_id=series.id,
            source_file=file_name,
        )
        previous_file_sha256 = (
            source_record.file_sha256 if source_record is not None else None
        )
        previous_record_count = len(existing)
        exact_match = len(existing) == len(parsed.records) and all(
            existing.get(record.source_record_index) == record.content_hash
            for record in parsed.records
        )

        if previous_file_sha256 == file_sha256 and exact_match:
            action = "unchanged"
        elif previous_record_count == 0 and previous_file_sha256 != file_sha256:
            action = "inserted"
        elif previous_file_sha256 is not None and previous_file_sha256 != file_sha256:
            action = "replaced"
        elif exact_match:
            # Legacy rows imported before file-level SHA tracking existed.
            action = "unchanged"
        else:
            action = "replaced"

        new_rows: list[dict[str, Any]] = []
        seen_source_keys: set[str] = set()
        if action in {"inserted", "replaced"}:
            for record in parsed.records:
                source_key = _source_key(
                    episode_no=episode_no,
                    source_file=file_name,
                    source_record_index=record.source_record_index,
                    content_hash=record.content_hash,
                )
                if source_key in seen_source_keys:
                    continue
                seen_source_keys.add(source_key)
                new_rows.append(
                    {
                        "series_id": series.id,
                        "episode_id": story_episode_id,
                        "episode_no": episode_no,
                        "ep_id": ep_id,
                        "danmaku_id": record.danmaku_id,
                        "video_time_ms": record.video_time_ms,
                        "text": record.text,
                        "normalized_text": record.normalized_text,
                        "mode": record.mode,
                        "font_size": record.font_size,
                        "color": record.color,
                        "pool": record.pool,
                        "source_file": file_name,
                        "source_record_index": record.source_record_index,
                        "raw_attributes": record.raw_attributes,
                        "content_hash": record.content_hash,
                        "source_key": source_key,
                        "annotation_status": "unlabeled",
                    }
                )

        early_times = [record.video_time_ms for record in parsed.records]
        source_file_data = {
            "series_id": series.id,
            "episode_no": episode_no,
            "source_file": file_name,
            "file_sha256": file_sha256,
            "file_size_bytes": len(data),
            "raw_record_count": parsed.total_records,
            "parsed_record_count": len(parsed.records),
            "empty_text_count": parsed.empty_text_count,
            "invalid_record_count": parsed.invalid_record_count,
            "duplicate_content_count": parsed.duplicate_content_count,
            "earliest_video_time_ms": min(early_times, default=None),
            "latest_video_time_ms": max(early_times, default=None),
            "last_action": action,
        }

        warnings: list[str] = []
        if episode is None:
            warnings.append(
                "Story episode not found; episode_id was left null for later relinking."
            )
        imported_count = 0
        replaced_count = previous_record_count if action == "replaced" else 0
        updated_episode_link_count = 0

        if not dry_run:
            if action == "unchanged":
                updated_episode_link_count = self._repository.update_episode_links(
                    db,
                    series_id=series.id,
                    episode_no=episode_no,
                    ep_id=ep_id,
                    story_episode_id=story_episode_id,
                    source_file=file_name,
                )
                self._repository.save_source_file(
                    db,
                    source_file_data=source_file_data,
                )
            else:
                replace_info = self._repository.replace_source_file(
                    db,
                    series_id=series.id,
                    source_file=file_name,
                    rows=new_rows,
                    source_file_data=source_file_data,
                )
                previous_file_sha256 = replace_info["previous_file_sha256"]
                previous_record_count = replace_info["previous_record_count"]
                imported_count = len(new_rows)
                replaced_count = (
                    previous_record_count if action == "replaced" else 0
                )
        else:
            if action in {"inserted", "replaced"}:
                warnings.append("Dry run: no rows were written.")

        if action == "replaced":
            warnings.append(
                f"Source file changed; replaced {replaced_count} row(s) for "
                f"{file_name} only."
            )
        if parsed.duplicate_content_count:
            warnings.append(
                f"{parsed.duplicate_content_count} duplicate-content record(s) were kept "
                "(not deduplicated)."
            )

        unlabeled_count = self._repository.count_samples(
            db,
            series_id=series.id,
            episode_no=episode_no,
            unlabeled_only=True,
        )

        modes, pools = _distribution(parsed.records)
        return DanmakuImportResultOut(
            status="dry_run" if dry_run else "imported",
            action=f"dry_run_{action}" if dry_run else action,
            series_key=series_key,
            episode_no=episode_no,
            ep_id=ep_id,
            file_name=file_name,
            file_sha256=file_sha256,
            file_size_bytes=len(data),
            previous_file_sha256=previous_file_sha256,
            raw_record_count=parsed.total_records,
            parsed_count=len(parsed.records),
            imported_count=imported_count,
            replaced_count=replaced_count,
            previous_record_count=previous_record_count,
            updated_episode_link_count=updated_episode_link_count,
            empty_text_count=parsed.empty_text_count,
            invalid_record_count=parsed.invalid_record_count,
            skipped_existing_count=(
                len(existing) if action == "unchanged" else 0
            ),
            changed_source_count=(
                previous_record_count if action == "replaced" else 0
            ),
            duplicate_content_count=parsed.duplicate_content_count,
            earliest_video_time_ms=min(early_times, default=None),
            latest_video_time_ms=max(early_times, default=None),
            mode_distribution=modes,
            pool_distribution=pools,
            unlabeled_count=unlabeled_count,
            warnings=warnings,
            errors=[
                DanmakuParseIssueOut(record_index=issue.record_index, reason=issue.reason)
                for issue in parsed.issues
            ],
            dry_run=dry_run,
        )

    def import_all(
        self,
        db: Session,
        *,
        series_key: str = DEFAULT_SERIES_KEY,
        directory: str | Path | None = None,
        dry_run: bool = False,
        require_verified_ep_id: bool = False,
    ) -> DanmakuBatchImportResponse:
        base = Path(directory or settings.danmaku_data_dir).expanduser().resolve()
        if not base.is_dir():
            raise DanmakuFileError(f"Danmaku data directory not found: {base}")

        files = sorted(
            path
            for path in base.iterdir()
            if path.is_file() and _EPISODE_FILE_RE.match(path.name)
        )
        present_episode_nos = sorted(
            {
                episode_no
                for path in files
                if (episode_no := _episode_no_from_file_name(path.name)) is not None
            }
        )

        results: list[DanmakuImportResultOut] = []
        skipped_files: list[DanmakuFileSkipOut] = []
        invalid_episode_nos: list[int] = []

        for path in files:
            episode_no = _episode_no_from_file_name(path.name)
            try:
                result = self.import_file(
                    db,
                    series_key=series_key,
                    file_path=path,
                    episode_no=episode_no,
                    dry_run=dry_run,
                    require_verified_ep_id=require_verified_ep_id,
                )
            except DanmakuImportError as exc:
                if episode_no is not None:
                    invalid_episode_nos.append(episode_no)
                skipped_files.append(
                    DanmakuFileSkipOut(
                        file_name=path.name,
                        episode_no=episode_no,
                        reason=str(exc),
                    )
                )
                continue
            results.append(result)

        missing_episode_nos = [
            episode_no
            for episode_no in EXPECTED_EPISODE_NOS
            if episode_no not in present_episode_nos
        ]
        return DanmakuBatchImportResponse(
            series_key=series_key,
            directory=str(base),
            dry_run=dry_run,
            expected_episode_nos=list(EXPECTED_EPISODE_NOS),
            present_episode_nos=present_episode_nos,
            missing_episode_nos=missing_episode_nos,
            invalid_episode_nos=sorted(set(invalid_episode_nos)),
            results=results,
            skipped_files=skipped_files,
            total_raw_record_count=sum(result.raw_record_count for result in results),
            total_imported_count=sum(result.imported_count for result in results),
            total_empty_text_count=sum(result.empty_text_count for result in results),
            total_invalid_record_count=sum(result.invalid_record_count for result in results),
            total_skipped_existing_count=sum(
                result.skipped_existing_count for result in results
            ),
            total_changed_source_count=sum(result.changed_source_count for result in results),
            total_unlabeled_count=sum(result.unlabeled_count for result in results),
            duplicate_import_detected=any(
                result.skipped_existing_count > 0 for result in results
            ),
        )

    def scan_source_quality(
        self, *, directory: str | Path | None = None
    ) -> DanmakuSourceQualityOut:
        base = Path(directory or settings.danmaku_data_dir).expanduser().resolve()
        if not base.is_dir():
            return _source_quality_empty(base)

        files = sorted(
            path
            for path in base.iterdir()
            if path.is_file() and _EPISODE_FILE_RE.match(path.name)
        )
        file_qualities = [_quality_for_file(path) for path in files]
        return DanmakuSourceQualityOut(
            directory=str(base),
            files_found=len(file_qualities),
            raw_record_count=sum(item.raw_record_count for item in file_qualities),
            parsed_count=sum(item.parsed_count for item in file_qualities),
            empty_text_count=sum(item.empty_text_count for item in file_qualities),
            invalid_record_count=sum(item.invalid_record_count for item in file_qualities),
            duplicate_content_count=sum(
                item.duplicate_content_count for item in file_qualities
            ),
            files=file_qualities,
        )

    def list_episodes(self, db: Session, *, series_key: str) -> list[DanmakuEpisodeStatsOut]:
        series = self._repository.get_series(db, series_key=series_key)
        if series is None:
            raise DanmakuSeriesNotFoundError(f"Series not found: {series_key}")

        stats_by_episode = {
            int(row["episode_no"]): row
            for row in self._repository.episode_stats(db, series_id=series.id)
        }
        source_files_by_episode = {
            row.episode_no: row
            for row in self._repository.list_source_files(db, series_id=series.id)
        }
        story_episodes = self._repository.list_story_episodes(db, series_key=series_key)
        episode_nos = sorted(
            {episode.ep_no for episode in story_episodes}
            | set(stats_by_episode)
        )

        items: list[DanmakuEpisodeStatsOut] = []
        for episode_no in episode_nos:
            row = stats_by_episode.get(episode_no, {})
            source_file_row = source_files_by_episode.get(episode_no)
            sample_count = int(row.get("sample_count", 0) or 0)
            unlabeled_count = int(row.get("unlabeled_count", 0) or 0)
            ep_id = row.get("ep_id") or self._repository.get_verified_ep_id(
                db,
                series_id=series.id,
                episode_no=episode_no,
            )
            items.append(
                DanmakuEpisodeStatsOut(
                    episode_no=episode_no,
                    ep_id=ep_id,
                    source_file=(
                        source_file_row.source_file
                        if source_file_row is not None
                        else None
                    ),
                    source_file_sha256=(
                        source_file_row.file_sha256
                        if source_file_row is not None
                        else None
                    ),
                    sample_count=sample_count,
                    unlabeled_count=unlabeled_count,
                    labeled_count=sample_count - unlabeled_count,
                    earliest_video_time_ms=row.get("earliest_video_time_ms"),
                    latest_video_time_ms=row.get("latest_video_time_ms"),
                    mode_distribution=(
                        self._repository.distribution(
                            db,
                            series_id=series.id,
                            field="mode",
                            episode_no=episode_no,
                        )
                        if sample_count
                        else {}
                    ),
                    pool_distribution=(
                        self._repository.distribution(
                            db,
                            series_id=series.id,
                            field="pool",
                            episode_no=episode_no,
                        )
                        if sample_count
                        else {}
                    ),
                )
            )
        return items

    def list_samples(
        self,
        db: Session,
        *,
        series_key: str,
        episode_no: int | None,
        start_time_ms: int | None,
        end_time_ms: int | None,
        mode: int | None,
        annotation_status: str | None,
        unlabeled_only: bool,
        limit: int,
        offset: int,
    ) -> DanmakuSampleListResponse:
        series = self._repository.get_series(db, series_key=series_key)
        if series is None:
            raise DanmakuSeriesNotFoundError(f"Series not found: {series_key}")
        rows, total = self._repository.list_samples(
            db,
            series_id=series.id,
            episode_no=episode_no,
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
            mode=mode,
            annotation_status=annotation_status,
            unlabeled_only=unlabeled_only,
            limit=limit,
            offset=offset,
        )
        return DanmakuSampleListResponse(
            series_key=series_key,
            items=[DanmakuSampleOut.model_validate(row) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_dataset_stats(
        self,
        db: Session,
        *,
        series_key: str,
        directory: str | Path | None = None,
    ) -> DanmakuDatasetStatsOut:
        series = self._repository.get_series(db, series_key=series_key)
        if series is None:
            raise DanmakuSeriesNotFoundError(f"Series not found: {series_key}")

        counts = self._repository.dataset_counts(db, series_id=series.id)
        episodes = self.list_episodes(db, series_key=series_key)
        episodes_with_data = {item.episode_no for item in episodes if item.sample_count > 0}
        return DanmakuDatasetStatsOut(
            series_key=series_key,
            total_samples=counts["total_samples"],
            labeled_count=counts["labeled_count"],
            unlabeled_count=counts["unlabeled_count"],
            episode_count=counts["episode_count"],
            duplicate_content_count=counts["duplicate_content_count"],
            missing_episode_nos=[
                episode_no
                for episode_no in EXPECTED_EPISODE_NOS
                if episode_no not in episodes_with_data
            ],
            episodes=episodes,
            mode_distribution=self._repository.distribution(
                db,
                series_id=series.id,
                field="mode",
            ),
            pool_distribution=self._repository.distribution(
                db,
                series_id=series.id,
                field="pool",
            ),
            source_quality=self.scan_source_quality(directory=directory),
        )
