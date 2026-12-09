"""Token-protected danmaku AI pre-annotation and human-review APIs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.security import require_local_token
from app.db.session import get_db
from app.repositories.danmaku_annotation_repository import DanmakuAnnotationRepository
from app.schemas.danmaku_annotation import (
    DEFAULT_SERIES_KEY,
    PREANNOTATION_EPISODE_NO,
    DanmakuAnnotationListResponse,
    DanmakuAnnotationReviewItemOut,
    DanmakuAnnotationReviewResponse,
    DanmakuAnnotationRunListResponse,
    DanmakuAnnotationRunOut,
    DanmakuAnnotationRunRequest,
    DanmakuAnnotationStatsOut,
    DanmakuReviewRequest,
)
from app.services.danmaku_annotation_service import (
    AnnotationEpisodeNotInScopeError,
    AnnotationNotFoundError,
    AnnotationSeriesNotFoundError,
    DanmakuAnnotationService,
    InvalidReviewRequestError,
)

router = APIRouter(dependencies=[Depends(require_local_token)])


def get_danmaku_annotation_service() -> DanmakuAnnotationService:
    """Default service uses the configured client; it makes no call until run."""

    return DanmakuAnnotationService(repository=DanmakuAnnotationRepository())


@router.post("/danmaku/annotations/run", response_model=DanmakuAnnotationRunOut)
def run_danmaku_preannotation(
    request: DanmakuAnnotationRunRequest,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuAnnotationService, Depends(get_danmaku_annotation_service)],
) -> DanmakuAnnotationRunOut:
    try:
        return service.run_preannotation(
            db,
            series_key=request.series_key,
            episode_no=request.episode_no,
            limit=request.limit,
            batch_size=request.batch_size,
        )
    except AnnotationSeriesNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AnnotationEpisodeNotInScopeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/danmaku/annotations/stats", response_model=DanmakuAnnotationStatsOut)
def get_danmaku_annotation_stats(
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuAnnotationService, Depends(get_danmaku_annotation_service)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = PREANNOTATION_EPISODE_NO,
) -> DanmakuAnnotationStatsOut:
    try:
        return service.get_stats(db, series_key=series_key, episode_no=episode_no)
    except AnnotationSeriesNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/danmaku/annotations/runs", response_model=DanmakuAnnotationRunListResponse)
def list_danmaku_annotation_runs(
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuAnnotationService, Depends(get_danmaku_annotation_service)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = PREANNOTATION_EPISODE_NO,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> DanmakuAnnotationRunListResponse:
    return service.list_runs(
        db, series_key=series_key, episode_no=episode_no, limit=limit
    )


@router.get("/danmaku/annotations", response_model=DanmakuAnnotationListResponse)
def list_danmaku_annotations(
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuAnnotationService, Depends(get_danmaku_annotation_service)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = PREANNOTATION_EPISODE_NO,
    label: Annotated[str | None, Query(max_length=32)] = None,
    min_confidence: Annotated[float | None, Query(ge=0.0, le=1.0)] = None,
    max_confidence: Annotated[float | None, Query(ge=0.0, le=1.0)] = None,
    review_status: Annotated[str | None, Query(max_length=32)] = None,
    priority_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DanmakuAnnotationListResponse:
    if (
        min_confidence is not None
        and max_confidence is not None
        and min_confidence > max_confidence
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="min_confidence must be less than or equal to max_confidence.",
        )
    try:
        return service.list_annotations(
            db,
            series_key=series_key,
            episode_no=episode_no,
            label=label,
            min_confidence=min_confidence,
            max_confidence=max_confidence,
            review_status=review_status,
            priority_only=priority_only,
            limit=limit,
            offset=offset,
        )
    except AnnotationSeriesNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get(
    "/danmaku/annotations/{sample_id}", response_model=DanmakuAnnotationReviewItemOut
)
def get_danmaku_annotation(
    sample_id: int,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuAnnotationService, Depends(get_danmaku_annotation_service)],
) -> DanmakuAnnotationReviewItemOut:
    try:
        return service.get_annotation(db, sample_id=sample_id)
    except AnnotationNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/danmaku/annotations/{sample_id}/review",
    response_model=DanmakuAnnotationReviewResponse,
)
def review_danmaku_annotation(
    sample_id: int,
    request: DanmakuReviewRequest,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuAnnotationService, Depends(get_danmaku_annotation_service)],
) -> DanmakuAnnotationReviewResponse:
    try:
        return service.review(db, sample_id=sample_id, request=request)
    except AnnotationNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidReviewRequestError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
