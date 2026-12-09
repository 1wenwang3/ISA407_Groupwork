"""Token-protected Bilibili danmaku dataset APIs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import require_local_token
from app.db.session import get_db
from app.schemas.danmaku import (
    DEFAULT_SERIES_KEY,
    DanmakuBatchImportResponse,
    DanmakuDatasetStatsOut,
    DanmakuEpisodeStatsOut,
    DanmakuImportAllRequest,
    DanmakuImportRequest,
    DanmakuImportResultOut,
    DanmakuSampleListResponse,
)
from app.services.danmaku_service import (
    DanmakuEpIdRequiredError,
    DanmakuEpisodeNotFoundError,
    DanmakuFileError,
    DanmakuNoValidRecordsError,
    DanmakuSeriesNotFoundError,
    DanmakuService,
)

router = APIRouter(dependencies=[Depends(require_local_token)])
_danmaku_service = DanmakuService()


def _raise_import_error(exc: Exception) -> None:
    if isinstance(exc, (DanmakuSeriesNotFoundError, DanmakuEpisodeNotFoundError)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, DanmakuEpIdRequiredError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(exc, (DanmakuFileError, DanmakuNoValidRecordsError)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    raise exc


@router.post("/danmaku/import", response_model=DanmakuImportResultOut)
def import_danmaku_file(
    request: DanmakuImportRequest,
    db: Annotated[Session, Depends(get_db)],
) -> DanmakuImportResultOut:
    if request.file_name is None and request.episode_no is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide file_name or episode_no.",
        )
    file_name = request.file_name
    if file_name is None and request.episode_no is not None:
        file_name = f"ep{request.episode_no:02d}.danmaku.xml"

    try:
        path = _danmaku_service.resolve_data_file(
            directory=settings.danmaku_data_dir,
            file_name=file_name,
        )
        return _danmaku_service.import_file(
            db,
            series_key=request.series_key.strip(),
            file_path=path,
            episode_no=request.episode_no,
            dry_run=request.dry_run,
            require_verified_ep_id=request.require_verified_ep_id,
        )
    except Exception as exc:
        _raise_import_error(exc)
        raise


@router.post("/danmaku/import-all", response_model=DanmakuBatchImportResponse)
def import_all_danmaku(
    request: DanmakuImportAllRequest,
    db: Annotated[Session, Depends(get_db)],
) -> DanmakuBatchImportResponse:
    try:
        return _danmaku_service.import_all(
            db,
            series_key=request.series_key.strip(),
            dry_run=request.dry_run,
            require_verified_ep_id=request.require_verified_ep_id,
        )
    except Exception as exc:
        _raise_import_error(exc)
        raise


@router.get("/danmaku/episodes", response_model=list[DanmakuEpisodeStatsOut])
def list_danmaku_episodes(
    db: Annotated[Session, Depends(get_db)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
) -> list[DanmakuEpisodeStatsOut]:
    try:
        return _danmaku_service.list_episodes(db, series_key=series_key.strip())
    except DanmakuSeriesNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/danmaku/samples", response_model=DanmakuSampleListResponse)
def list_danmaku_samples(
    db: Annotated[Session, Depends(get_db)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int | None, Query(ge=1)] = None,
    start_time_ms: Annotated[int | None, Query(ge=0)] = None,
    end_time_ms: Annotated[int | None, Query(ge=0)] = None,
    mode: Annotated[int | None, Query(ge=0)] = None,
    annotation_status: Annotated[str | None, Query(max_length=32)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DanmakuSampleListResponse:
    if (
        start_time_ms is not None
        and end_time_ms is not None
        and start_time_ms > end_time_ms
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="start_time_ms must be less than or equal to end_time_ms.",
        )
    try:
        return _danmaku_service.list_samples(
            db,
            series_key=series_key.strip(),
            episode_no=episode_no,
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
            mode=mode,
            annotation_status=annotation_status,
            unlabeled_only=False,
            limit=limit,
            offset=offset,
        )
    except DanmakuSeriesNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/danmaku/unlabeled", response_model=DanmakuSampleListResponse)
def list_unlabeled_danmaku(
    db: Annotated[Session, Depends(get_db)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int | None, Query(ge=1)] = None,
    start_time_ms: Annotated[int | None, Query(ge=0)] = None,
    end_time_ms: Annotated[int | None, Query(ge=0)] = None,
    mode: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DanmakuSampleListResponse:
    if (
        start_time_ms is not None
        and end_time_ms is not None
        and start_time_ms > end_time_ms
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="start_time_ms must be less than or equal to end_time_ms.",
        )
    try:
        return _danmaku_service.list_samples(
            db,
            series_key=series_key.strip(),
            episode_no=episode_no,
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
            mode=mode,
            annotation_status=None,
            unlabeled_only=True,
            limit=limit,
            offset=offset,
        )
    except DanmakuSeriesNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/danmaku/stats", response_model=DanmakuDatasetStatsOut)
def get_danmaku_stats(
    db: Annotated[Session, Depends(get_db)],
    series_key: Annotated[str, Query()] = DEFAULT_SERIES_KEY,
) -> DanmakuDatasetStatsOut:
    try:
        return _danmaku_service.get_dataset_stats(db, series_key=series_key.strip())
    except DanmakuSeriesNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
