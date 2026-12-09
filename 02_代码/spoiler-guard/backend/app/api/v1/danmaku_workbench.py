"""Token-protected APIs for the manual danmaku annotation workbench.

EP02 is the default annotation set; EP01 remains available for its completed
human reviews. Every endpoint scopes its reads and writes by ``episode_no``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.security import require_local_token
from app.db.session import get_db
from app.repositories.danmaku_annotation_repository import DanmakuAnnotationRepository
from app.schemas.danmaku_annotation import (
    DEFAULT_SERIES_KEY,
    DanmakuLabel,
)
from app.schemas.danmaku_workbench import (
    WORKBENCH_DEFAULT_EPISODE_NO,
    WORKBENCH_DEFAULT_PAGE_SIZE,
    WORKBENCH_MAX_PAGE_SIZE,
    DanmakuBulkAnnotationRequest,
    DanmakuBulkAnnotationResponse,
    DanmakuManualAnnotationRequest,
    DanmakuManualAnnotationResponse,
    DanmakuWorkbenchListResponse,
    DanmakuWorkbenchLocateOut,
    DanmakuWorkbenchMetaOut,
    DanmakuWorkbenchStatsOut,
    WorkbenchSort,
    WorkbenchStatus,
)
from app.services.danmaku_workbench_service import (
    DanmakuWorkbenchService,
    InvalidManualAnnotationError,
    WorkbenchEpisodeNotInScopeError,
    WorkbenchSampleNotFoundError,
    WorkbenchSeriesNotFoundError,
)

router = APIRouter(dependencies=[Depends(require_local_token)])


def get_danmaku_workbench_service() -> DanmakuWorkbenchService:
    return DanmakuWorkbenchService(repository=DanmakuAnnotationRepository())


def _raise_workbench_error(exc: Exception) -> None:
    if isinstance(exc, WorkbenchEpisodeNotInScopeError | InvalidManualAnnotationError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if isinstance(exc, WorkbenchSeriesNotFoundError | WorkbenchSampleNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    raise exc


@router.get("/danmaku/workbench/meta", response_model=DanmakuWorkbenchMetaOut)
def get_workbench_meta(
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuWorkbenchService, Depends(get_danmaku_workbench_service)],
    series_key: Annotated[str, Query(min_length=1, max_length=128)] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = WORKBENCH_DEFAULT_EPISODE_NO,
) -> DanmakuWorkbenchMetaOut:
    try:
        return service.get_meta(db, series_key=series_key, episode_no=episode_no)
    except Exception as exc:  # noqa: BLE001 - normalized below
        _raise_workbench_error(exc)


@router.get("/danmaku/workbench/stats", response_model=DanmakuWorkbenchStatsOut)
def get_workbench_stats(
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuWorkbenchService, Depends(get_danmaku_workbench_service)],
    series_key: Annotated[str, Query(min_length=1, max_length=128)] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = WORKBENCH_DEFAULT_EPISODE_NO,
) -> DanmakuWorkbenchStatsOut:
    try:
        return service.get_stats(db, series_key=series_key, episode_no=episode_no)
    except Exception as exc:  # noqa: BLE001 - normalized below
        _raise_workbench_error(exc)


@router.get("/danmaku/workbench/items", response_model=DanmakuWorkbenchListResponse)
def list_workbench_items(
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuWorkbenchService, Depends(get_danmaku_workbench_service)],
    series_key: Annotated[str, Query(min_length=1, max_length=128)] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = WORKBENCH_DEFAULT_EPISODE_NO,
    status_filter: Annotated[WorkbenchStatus, Query(alias="status")] = "unannotated",
    label: Annotated[DanmakuLabel | None, Query()] = None,
    sort: Annotated[WorkbenchSort, Query()] = "video_time_asc",
    limit: Annotated[
        int, Query(ge=1, le=WORKBENCH_MAX_PAGE_SIZE)
    ] = WORKBENCH_DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DanmakuWorkbenchListResponse:
    try:
        return service.list_items(
            db,
            series_key=series_key,
            episode_no=episode_no,
            status=status_filter,
            label=label,
            sort=sort,
            limit=limit,
            offset=offset,
        )
    except Exception as exc:  # noqa: BLE001 - normalized below
        _raise_workbench_error(exc)


@router.post(
    "/danmaku/workbench/items/bulk",
    response_model=DanmakuBulkAnnotationResponse,
)
def bulk_annotate_workbench_items(
    request: DanmakuBulkAnnotationRequest,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuWorkbenchService, Depends(get_danmaku_workbench_service)],
    series_key: Annotated[str, Query(min_length=1, max_length=128)] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = WORKBENCH_DEFAULT_EPISODE_NO,
) -> DanmakuBulkAnnotationResponse:
    try:
        updated, stats_out = service.bulk_annotate(
            db,
            request=request,
            series_key=series_key,
            episode_no=episode_no,
        )
        return DanmakuBulkAnnotationResponse(
            updated_samples=updated, stats=stats_out
        )
    except Exception as exc:  # noqa: BLE001 - normalized below
        _raise_workbench_error(exc)


@router.get(
    "/danmaku/workbench/items/{sample_id}",
    response_model=DanmakuManualAnnotationResponse,
)
def get_workbench_item(
    sample_id: int,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuWorkbenchService, Depends(get_danmaku_workbench_service)],
    series_key: Annotated[str, Query(min_length=1, max_length=128)] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = WORKBENCH_DEFAULT_EPISODE_NO,
) -> DanmakuManualAnnotationResponse:
    try:
        item = service.get_item(
            db,
            sample_id=sample_id,
            series_key=series_key,
            episode_no=episode_no,
        )
        stats_out = service.get_stats(
            db, series_key=series_key, episode_no=episode_no
        )
        return DanmakuManualAnnotationResponse(item=item, stats=stats_out)
    except Exception as exc:  # noqa: BLE001 - normalized below
        _raise_workbench_error(exc)


@router.post(
    "/danmaku/workbench/items/{sample_id}",
    response_model=DanmakuManualAnnotationResponse,
)
def save_workbench_item(
    sample_id: int,
    request: DanmakuManualAnnotationRequest,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuWorkbenchService, Depends(get_danmaku_workbench_service)],
    series_key: Annotated[str, Query(min_length=1, max_length=128)] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = WORKBENCH_DEFAULT_EPISODE_NO,
) -> DanmakuManualAnnotationResponse:
    try:
        return service.save_annotation(
            db,
            sample_id=sample_id,
            request=request,
            series_key=series_key,
            episode_no=episode_no,
        )
    except Exception as exc:  # noqa: BLE001 - normalized below
        _raise_workbench_error(exc)


@router.get("/danmaku/workbench/locate", response_model=DanmakuWorkbenchLocateOut)
def locate_workbench_item(
    sample_id: Annotated[int, Query(ge=1)],
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[DanmakuWorkbenchService, Depends(get_danmaku_workbench_service)],
    series_key: Annotated[str, Query(min_length=1, max_length=128)] = DEFAULT_SERIES_KEY,
    episode_no: Annotated[int, Query(ge=1)] = WORKBENCH_DEFAULT_EPISODE_NO,
    status_filter: Annotated[WorkbenchStatus, Query(alias="status")] = "unannotated",
    label: Annotated[DanmakuLabel | None, Query()] = None,
    sort: Annotated[WorkbenchSort, Query()] = "video_time_asc",
    limit: Annotated[
        int, Query(ge=1, le=WORKBENCH_MAX_PAGE_SIZE)
    ] = WORKBENCH_DEFAULT_PAGE_SIZE,
) -> DanmakuWorkbenchLocateOut:
    try:
        return service.locate(
            db,
            sample_id=sample_id,
            series_key=series_key,
            episode_no=episode_no,
            status=status_filter,
            label=label,
            sort=sort,
            limit=limit,
        )
    except Exception as exc:  # noqa: BLE001 - normalized below
        _raise_workbench_error(exc)
