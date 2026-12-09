"""Subtitle import/query orchestration.

Uploaded subtitle text is untrusted input. It is only persisted in the
``subtitle_cues`` table and is never merged into a trusted detection timeline.
"""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import settings
from app.repositories.subtitle_repository import SubtitleRepository
from app.schemas.subtitles import (
    SubtitleCueOut,
    SubtitleImportResponse,
    SubtitleListResponse,
    SubtitleParseError,
)
from app.services.subtitle_parser import (
    ParseIssue,
    decode_subtitle_bytes,
    detect_format,
    normalize_subtitle_text,
    parse_subtitle,
)


class SubtitleImportError(ValueError):
    """Base class for import validation failures."""


class EmptySubtitleFileError(SubtitleImportError):
    pass


class UnsupportedSubtitleFormatError(SubtitleImportError):
    pass


class SubtitleCueLimitError(SubtitleImportError):
    pass


class NoValidSubtitleCuesError(SubtitleImportError):
    def __init__(self, issues: list[ParseIssue]) -> None:
        super().__init__("No valid subtitle cues found.")
        self.issues = issues


def _safe_filename(filename: str | None) -> str | None:
    if not filename:
        return None
    name = filename.replace("\\", "/").split("/")[-1].strip()
    if not name:
        return None
    return name[:255]


class SubtitleService:
    def __init__(self, repository: SubtitleRepository | None = None) -> None:
        self._repository = repository or SubtitleRepository()

    def import_subtitle(
        self,
        db: Session,
        *,
        ep_id: str,
        filename: str | None,
        data: bytes,
    ) -> SubtitleImportResponse:
        if not data or not data.strip():
            raise EmptySubtitleFileError("Subtitle file is empty.")

        decoded, encoding = decode_subtitle_bytes(data)
        text = normalize_subtitle_text(decoded)
        if not text.strip():
            raise EmptySubtitleFileError("Subtitle file is empty.")

        subtitle_format = detect_format(filename, text)
        if subtitle_format is None:
            raise UnsupportedSubtitleFormatError(
                "Unsupported subtitle format. Upload a .srt or .vtt file."
            )

        parsed = parse_subtitle(text, subtitle_format)
        if len(parsed.cues) > settings.max_subtitle_cues:
            raise SubtitleCueLimitError(
                f"Subtitle contains too many cues (limit {settings.max_subtitle_cues})."
            )
        if not parsed.cues:
            raise NoValidSubtitleCuesError(parsed.issues)

        safe_name = _safe_filename(filename)
        import_id = uuid4().hex
        source_type = f"uploaded_{subtitle_format}"
        records = [
            {
                "subtitle_id": uuid4().hex,
                "ep_id": ep_id,
                "start_time_ms": cue.start_time_ms,
                "end_time_ms": cue.end_time_ms,
                "text": cue.text,
                "source_type": source_type,
                "import_id": import_id,
                "source_file_name": safe_name,
                "cue_index": cue.cue_index,
            }
            for cue in parsed.cues
        ]
        inserted = self._repository.add_many(db, records)

        errors = [
            SubtitleParseError(block_index=issue.block_index, reason=issue.reason)
            for issue in parsed.issues
        ]
        return SubtitleImportResponse(
            ep_id=ep_id,
            filename=safe_name,
            source_type=source_type,
            detected_encoding=encoding,
            valid_count=len(parsed.cues),
            imported_count=len(inserted),
            skipped_count=len(parsed.issues),
            error_count=len(errors),
            errors=errors,
        )

    def list_subtitles(
        self,
        db: Session,
        *,
        ep_id: str,
        limit: int,
        offset: int,
    ) -> SubtitleListResponse:
        cues, total = self._repository.list_by_episode(
            db,
            ep_id,
            limit=limit,
            offset=offset,
        )
        return SubtitleListResponse(
            ep_id=ep_id,
            items=[SubtitleCueOut.model_validate(cue) for cue in cues],
            total=total,
            limit=limit,
            offset=offset,
        )
