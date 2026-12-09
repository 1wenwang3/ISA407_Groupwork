"""Token-protected API for the story-event review workbench.

The workbench is a human-review surface only. It never promotes a stage
candidate into a formal event reveal time, never marks imported evidence as
human-confirmed on its own, and never rewrites the imported raw evidence.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.security import require_local_token
from app.db.session import get_db
from app.schemas.story_review import (
    CandidateUpdateRequest,
    EventUpdateRequest,
    RevealPointUpdateRequest,
    ReviewActionRequest,
    ReviewEventDetailOut,
    ReviewEventListResponse,
    ReviewRevealPointListResponse,
    ReviewRevealPointOut,
    ReviewStageOut,
    ReviewStatsOut,
)
from app.services.story_review_service import (
    StoryReviewConflictError,
    StoryReviewNotFoundError,
    StoryReviewService,
    StoryReviewValidationError,
)

DEFAULT_SERIES_KEY = "unnatural_death_s1"

router = APIRouter(
    prefix="/story/review",
    dependencies=[Depends(require_local_token)],
)
_service = StoryReviewService()


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, StoryReviewNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(exc, StoryReviewConflictError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    if isinstance(exc, StoryReviewValidationError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    raise exc


def _series_key(value: str | None) -> str:
    cleaned = (value or DEFAULT_SERIES_KEY).strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="series_key must not be blank.",
        )
    return cleaned


@router.get("/events", response_model=ReviewEventListResponse)
def list_review_events(
    db: Annotated[Session, Depends(get_db)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
    ep_no: Annotated[int | None, Query(ge=1, le=100)] = None,
    event_type: Annotated[str | None, Query()] = None,
    review_status: Annotated[str | None, Query()] = None,
    keyword: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReviewEventListResponse:
    try:
        return _service.list_events(
            db,
            series_key=_series_key(series_key),
            ep_no=ep_no,
            event_type=event_type,
            review_status=review_status,
            keyword=keyword,
            limit=limit,
            offset=offset,
        )
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover - _raise_http always raises


@router.get("/events/{event_id}", response_model=ReviewEventDetailOut)
def get_review_event(
    event_id: str,
    db: Annotated[Session, Depends(get_db)],
) -> ReviewEventDetailOut:
    try:
        return _service.get_event_detail(db, event_id=event_id.strip())
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.patch("/events/{event_id}", response_model=ReviewEventDetailOut)
def update_review_event(
    event_id: str,
    request: EventUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
) -> ReviewEventDetailOut:
    try:
        return _service.update_event(
            db, event_id=event_id.strip(), request=request
        )
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.post("/events/{event_id}/review", response_model=ReviewEventDetailOut)
def review_review_event(
    event_id: str,
    request: ReviewActionRequest,
    db: Annotated[Session, Depends(get_db)],
) -> ReviewEventDetailOut:
    try:
        return _service.review_event(
            db, event_id=event_id.strip(), request=request
        )
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.patch("/candidates/{candidate_id}", response_model=ReviewStageOut)
def update_review_candidate(
    candidate_id: str,
    request: CandidateUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
) -> ReviewStageOut:
    try:
        return _service.update_candidate(
            db, candidate_id=candidate_id.strip(), request=request
        )
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.post("/candidates/{candidate_id}/review", response_model=ReviewStageOut)
def review_review_candidate(
    candidate_id: str,
    request: ReviewActionRequest,
    db: Annotated[Session, Depends(get_db)],
) -> ReviewStageOut:
    try:
        return _service.review_candidate(
            db, candidate_id=candidate_id.strip(), request=request
        )
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.get("/reveal-points", response_model=ReviewRevealPointListResponse)
def list_review_reveal_points(
    db: Annotated[Session, Depends(get_db)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
    ep_no: Annotated[int | None, Query(ge=1, le=100)] = None,
    event_id: Annotated[str | None, Query()] = None,
    review_status: Annotated[str | None, Query()] = None,
    kind: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReviewRevealPointListResponse:
    try:
        return _service.list_reveal_points(
            db,
            series_key=_series_key(series_key),
            ep_no=ep_no,
            event_id=event_id,
            review_status=review_status,
            kind=kind,
            limit=limit,
            offset=offset,
        )
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.patch("/reveal-points/{point_id}", response_model=ReviewRevealPointOut)
def update_review_reveal_point(
    point_id: int,
    request: RevealPointUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
) -> ReviewRevealPointOut:
    try:
        return _service.update_reveal_point(
            db, point_id=point_id, request=request
        )
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.post("/reveal-points/{point_id}/review", response_model=ReviewRevealPointOut)
def review_review_reveal_point(
    point_id: int,
    request: ReviewActionRequest,
    db: Annotated[Session, Depends(get_db)],
) -> ReviewRevealPointOut:
    try:
        return _service.review_reveal_point(
            db, point_id=point_id, request=request
        )
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.get("/stats", response_model=ReviewStatsOut)
def get_review_stats(
    db: Annotated[Session, Depends(get_db)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
) -> ReviewStatsOut:
    try:
        return _service.get_stats(db, series_key=_series_key(series_key))
    except (StoryReviewNotFoundError, StoryReviewConflictError, StoryReviewValidationError) as exc:
        _raise_http(exc)
        raise  # pragma: no cover
