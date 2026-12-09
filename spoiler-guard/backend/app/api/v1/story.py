"""Token-protected story-source import and read APIs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import require_local_token
from app.db.session import get_db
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
    StorySourceImportResponse,
    StorySourceOut,
)
from app.schemas.story_extraction import (
    StoryExtractionRequest,
    StoryExtractionResponse,
)
from app.services.story_ai_client import AIClientError
from app.services.story_extraction_service import (
    ExtractionEpisodeNotFoundError,
    InvalidExtractionOutputError,
    MissingVerifiedEpisodeMappingError,
    NoSubtitleCuesError,
    StoryExtractionService,
)
from app.services.story_service import (
    EmptyStorySourceError,
    InvalidRevealTimeRequest,
    MissingStoryEpisodeError,
    NoStoryEpisodesError,
    StoryService,
)

router = APIRouter(dependencies=[Depends(require_local_token)])
_story_service = StoryService()


def get_story_extraction_service() -> StoryExtractionService:
    """Default service is explicitly unconfigured and makes no AI call."""

    return StoryExtractionService()


@router.post("/story/sources/import", response_model=StorySourceImportResponse)
async def import_story_source(
    series_key: Annotated[str, Form(...)],
    file: Annotated[UploadFile, File(...)],
    db: Annotated[Session, Depends(get_db)],
) -> StorySourceImportResponse:
    cleaned = series_key.strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="series_key must not be blank."
        )

    content = await file.read(settings.max_story_source_file_bytes + 1)
    await file.close()
    if len(content) > settings.max_story_source_file_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Story source file exceeds the size limit "
                f"({settings.max_story_source_file_bytes} bytes)."
            ),
        )
    try:
        return _story_service.import_markdown(
            db,
            series_key=cleaned,
            content=content,
            file_name=file.filename,
            relative_path=file.filename,
        )
    except (EmptyStorySourceError, NoStoryEpisodesError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/story/sources", response_model=list[StorySourceOut])
def list_story_sources(
    db: Annotated[Session, Depends(get_db)],
    series_key: Annotated[str | None, Query()] = None,
) -> list[StorySourceOut]:
    return _story_service.list_sources(db, series_key=series_key)


@router.get("/story/episodes", response_model=list[StoryEpisodeOut])
def list_story_episodes(
    series_key: Annotated[str, Query()],
    db: Annotated[Session, Depends(get_db)],
    source_id: Annotated[str | None, Query()] = None,
) -> list[StoryEpisodeOut]:
    return _story_service.list_episodes(db, series_key=series_key.strip(), source_id=source_id)


@router.put("/story/mappings", response_model=EpisodeMappingOut)
def upsert_episode_mapping(
    request: EpisodeMappingCreateRequest,
    db: Annotated[Session, Depends(get_db)],
) -> EpisodeMappingOut:
    if request.verified and not (request.ep_id and request.ep_id.strip()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="verified mapping requires an ep_id.",
        )
    return _story_service.upsert_mapping(db, request=request)


@router.get("/story/mappings", response_model=list[EpisodeMappingOut])
def list_episode_mappings(
    series_key: Annotated[str, Query()],
    db: Annotated[Session, Depends(get_db)],
) -> list[EpisodeMappingOut]:
    return _story_service.list_mappings(db, series_key=series_key.strip())


@router.post("/story/events", response_model=StoryEventOut)
def create_story_event(
    request: StoryEventCreateRequest,
    db: Annotated[Session, Depends(get_db)],
) -> StoryEventOut:
    try:
        return _story_service.create_event(db, request=request)
    except MissingStoryEpisodeError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/story/events", response_model=StoryEventListResponse)
def list_story_events(
    series_key: Annotated[str, Query()],
    db: Annotated[Session, Depends(get_db)],
    ep_no: Annotated[int | None, Query(ge=1)] = None,
) -> StoryEventListResponse:
    return _story_service.list_events(db, series_key=series_key.strip(), ep_no=ep_no)


@router.post("/story/extract", response_model=StoryExtractionResponse)
def extract_story_events(
    request: StoryExtractionRequest,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[StoryExtractionService, Depends(get_story_extraction_service)],
) -> StoryExtractionResponse:
    try:
        return service.extract_episode(db, request=request)
    except ExtractionEpisodeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (MissingVerifiedEpisodeMappingError, NoSubtitleCuesError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except InvalidExtractionOutputError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except AIClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc


@router.post("/story/time-candidates", response_model=StoryEventTimeCandidateOut)
def create_story_time_candidate(
    request: StoryEventTimeCandidateCreateRequest,
    db: Annotated[Session, Depends(get_db)],
) -> StoryEventTimeCandidateOut:
    try:
        return _story_service.create_time_candidate(db, request=request)
    except MissingStoryEpisodeError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidRevealTimeRequest as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/story/time-candidates", response_model=StoryEventTimeCandidateListResponse)
def list_story_time_candidates(
    event_id: Annotated[str, Query()],
    db: Annotated[Session, Depends(get_db)],
) -> StoryEventTimeCandidateListResponse:
    return _story_service.list_time_candidates(db, event_id=event_id)
