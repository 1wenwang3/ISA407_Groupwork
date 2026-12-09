"""Story import/query/manual-draft service.

Current scope: import markdown raw material, manage mappings, and store manual
event/candidate drafts. AI extraction lives in ``StoryExtractionService`` and
never auto-promotes candidate times into event reveal windows.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models.story import EpisodeMapping
from app.repositories.story_repository import StoryRepository
from app.schemas.story import (
    EpisodeMappingCreateRequest,
    EpisodeMappingOut,
    StoryEpisodeOut,
    StoryEventCreateRequest,
    StoryEventListResponse,
    StoryEventOut,
    StoryEventTimeCandidateCreateRequest,
    StoryEventTimeCandidateListResponse,
    StoryEventTimeCandidateOut,
    StoryParseErrorOut,
    StorySourceImportResponse,
    StorySourceOut,
)
from app.services.story_event_extractor import StoryEventExtractor, UnconfiguredStoryEventExtractor
from app.services.story_source_parser import (
    decode_story_source_bytes,
    normalize_story_text,
    parse_story_source_markdown,
)

STORY_SOURCE_PARSER_VERSION = "v1"


class StoryImportError(ValueError):
    pass


class EmptyStorySourceError(StoryImportError):
    pass


class NoStoryEpisodesError(StoryImportError):
    pass


class MissingStoryEpisodeError(StoryImportError):
    pass


class InvalidRevealTimeRequest(StoryImportError):
    pass


class StoryService:
    def __init__(
        self,
        repository: StoryRepository | None = None,
        extractor: StoryEventExtractor | None = None,
    ) -> None:
        self._repository = repository or StoryRepository()
        self._extractor = extractor or UnconfiguredStoryEventExtractor()

    @property
    def extractor(self) -> StoryEventExtractor:
        return self._extractor

    def import_markdown(
        self,
        db: Session,
        *,
        series_key: str,
        content: bytes,
        file_name: str | None = None,
        relative_path: str | None = None,
    ) -> StorySourceImportResponse:
        if not content or not content.strip():
            raise EmptyStorySourceError("Story source file is empty.")

        text, encoding = decode_story_source_bytes(content)
        normalized = normalize_story_text(text)
        if not normalized.strip():
            raise EmptyStorySourceError("Story source file is empty.")

        parsed = parse_story_source_markdown(normalized)
        if not parsed.episodes:
            raise NoStoryEpisodesError("No story episodes were found in the markdown.")

        self._repository.get_or_create_series(
            db,
            series_key=series_key,
            title=parsed.series_title,
        )
        safe_relative = relative_path or None
        existing = self._repository.get_source_by_hash(
            db,
            series_key=series_key,
            content_sha256=parsed.content_sha256,
            source_kind="markdown",
        )
        imported = False
        if existing:
            source = existing
            if not source.active:
                source.active = True
                db.commit()
                db.refresh(source)
        else:
            source = self._repository.create_source_with_episodes(
                db,
                source={
                    "source_id": uuid4().hex,
                    "series_key": series_key,
                    "title": parsed.series_title,
                    "relative_path": safe_relative,
                    "file_name": _safe_filename(file_name),
                    "content_sha256": parsed.content_sha256,
                    "encoding": encoding,
                    "parser_version": STORY_SOURCE_PARSER_VERSION,
                    "raw_text": normalized,
                    "source_kind": "markdown",
                    "active": True,
                },
                episodes=[
                    {
                        "story_episode_id": uuid4().hex,
                        "series_key": series_key,
                        "ep_no": episode.ep_no,
                        "episode_title": episode.episode_title,
                        "heading_text": episode.heading_text,
                        "raw_text": episode.raw_text,
                        "content_sha256": episode.content_sha256,
                        "char_start": episode.char_start,
                        "char_end": episode.char_end,
                        "parse_status": "parsed",
                    }
                    for episode in parsed.episodes
                ],
            )
            imported = True

        episodes = self._repository.list_episodes(
            db,
            series_key=series_key,
            source_id=source.source_id,
        )
        return StorySourceImportResponse(
            source_id=source.source_id,
            series_key=series_key,
            title=source.title,
            relative_path=source.relative_path,
            file_name=source.file_name,
            content_sha256=source.content_sha256,
            encoding=source.encoding,
            parser_version=source.parser_version,
            imported=imported,
            episode_count=len(episodes),
            episodes=[StoryEpisodeOut.model_validate(episode) for episode in episodes],
            errors=[
                StoryParseErrorOut(message=e.message, line_no=e.line_no) for e in parsed.errors
            ],
        )

    def import_markdown_file(
        self,
        db: Session,
        *,
        series_key: str,
        file_path: str | Path,
        relative_path: str | None = None,
    ) -> StorySourceImportResponse:
        path = Path(file_path)
        content = path.read_bytes()
        return self.import_markdown(
            db,
            series_key=series_key,
            content=content,
            file_name=path.name,
            relative_path=relative_path or str(path),
        )

    def list_sources(self, db: Session, *, series_key: str | None = None) -> list[StorySourceOut]:
        rows = self._repository.list_sources(db, series_key=series_key)
        return [StorySourceOut.model_validate(row) for row in rows]

    def list_episodes(
        self,
        db: Session,
        *,
        series_key: str,
        source_id: str | None = None,
    ) -> list[StoryEpisodeOut]:
        episodes = self._repository.list_episodes(db, series_key=series_key, source_id=source_id)
        return [StoryEpisodeOut.model_validate(episode) for episode in episodes]

    def upsert_mapping(
        self,
        db: Session,
        *,
        request: EpisodeMappingCreateRequest,
    ) -> EpisodeMappingOut:
        row = self._repository.upsert_mapping(
            db,
            series_key=request.series_key.strip(),
            ep_no=request.ep_no,
            ep_id=request.ep_id,
            cid=request.cid,
            aid=request.aid,
            evidence=request.evidence,
            verified=request.verified,
        )
        return EpisodeMappingOut.model_validate(
            {**self._mapping_dict(row), "series_key": request.series_key.strip()}
        )

    def list_mappings(self, db: Session, *, series_key: str) -> list[EpisodeMappingOut]:
        rows = self._repository.list_mappings(db, series_key=series_key)
        return [
            EpisodeMappingOut.model_validate({**self._mapping_dict(row), "series_key": series_key})
            for row in rows
        ]

    @staticmethod
    def _mapping_dict(row: EpisodeMapping) -> dict[str, object]:
        return {
            "ep_no": row.ep_no,
            "ep_id": row.ep_id,
            "cid": row.cid,
            "aid": row.aid,
            "evidence": row.evidence,
            "verified": row.verified,
            "verified_at": row.verified_at,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    def create_event(self, db: Session, *, request: StoryEventCreateRequest) -> StoryEventOut:
        episode = self._repository.get_episode(
            db,
            series_key=request.series_key.strip(),
            ep_no=request.ep_no,
        )
        if not episode:
            raise MissingStoryEpisodeError(
                f"Story episode {request.ep_no} not found for {request.series_key}."
            )

        row = self._repository.create_event(
            db,
            event={
                "event_id": uuid4().hex,
                "story_episode_id": episode.id,
                "series_key": episode.series_key,
                "ep_no": episode.ep_no,
                "event_index": None,
                "event_description": request.event_description.strip(),
                "characters": request.characters,
                "keywords": request.keywords,
                "spoiler_type": request.spoiler_type,
                "raw_evidence": request.raw_evidence,
                "extraction_source": request.extraction_source,
                "confidence": request.confidence,
                "review_status": request.review_status,
                # Mandatory defaults: no reveal time from story summaries.
                "reveal_time_ms": None,
                "reveal_end_ms": None,
                "time_status": "unverified",
                "extraction_note": request.extraction_note,
            },
        )
        return StoryEventOut.model_validate(row)

    def list_events(
        self,
        db: Session,
        *,
        series_key: str,
        ep_no: int | None = None,
    ) -> StoryEventListResponse:
        rows, total = self._repository.list_events(db, series_key=series_key, ep_no=ep_no)
        return StoryEventListResponse(
            series_key=series_key,
            ep_no=ep_no,
            items=[StoryEventOut.model_validate(row) for row in rows],
            total=total,
        )

    def create_time_candidate(
        self,
        db: Session,
        *,
        request: StoryEventTimeCandidateCreateRequest,
    ) -> StoryEventTimeCandidateOut:
        event = self._repository.get_event_by_event_id(db, event_id=request.event_id)
        if not event:
            raise MissingStoryEpisodeError("Story event not found.")

        if request.candidate_end_time_ms <= request.candidate_start_time_ms:
            raise InvalidRevealTimeRequest("Candidate end time must be greater than start time.")
        if event.reveal_time_ms is not None or event.reveal_end_ms is not None:
            raise InvalidRevealTimeRequest(
                "Event already has a reveal time; candidate was not saved."
            )
        if event.time_status != "unverified":
            raise InvalidRevealTimeRequest("Only unverified events can receive candidate times.")

        row = self._repository.create_time_candidate(
            db,
            candidate={
                "candidate_id": uuid4().hex,
                "event_id": request.event_id,
                "subtitle_id": request.subtitle_id,
                "ep_id": request.ep_id,
                "candidate_start_time_ms": request.candidate_start_time_ms,
                "candidate_end_time_ms": request.candidate_end_time_ms,
                "evidence_excerpt": request.evidence_excerpt,
                "match_method": request.match_method,
                "score": request.score,
                "review_status": request.review_status,
            },
        )
        # Deliberately no write to StoryEvent: candidates never become reveal_time_ms automatically.
        return StoryEventTimeCandidateOut.model_validate(row)

    def list_time_candidates(
        self,
        db: Session,
        *,
        event_id: str,
    ) -> StoryEventTimeCandidateListResponse:
        rows, total = self._repository.list_time_candidates(db, event_id=event_id)
        return StoryEventTimeCandidateListResponse(
            event_id=event_id,
            items=[StoryEventTimeCandidateOut.model_validate(row) for row in rows],
            total=total,
        )


def _safe_filename(filename: str | None) -> str | None:
    if not filename:
        return None
    name = Path(filename.replace("\\", "/")).name.strip()
    return name[:255] or None
