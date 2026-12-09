"""Token-protected subtitle import and per-episode timeline queries."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import require_local_token
from app.db.session import get_db
from app.schemas.subtitles import SubtitleImportResponse, SubtitleListResponse
from app.services.subtitle_service import (
    EmptySubtitleFileError,
    NoValidSubtitleCuesError,
    SubtitleCueLimitError,
    SubtitleService,
    UnsupportedSubtitleFormatError,
)

router = APIRouter(dependencies=[Depends(require_local_token)])
_subtitle_service = SubtitleService()


@router.post("/subtitles/import", response_model=SubtitleImportResponse)
async def import_subtitle(
    ep_id: Annotated[str, Form(...)],
    file: Annotated[UploadFile, File(...)],
    db: Annotated[Session, Depends(get_db)],
) -> SubtitleImportResponse:
    cleaned_ep_id = ep_id.strip()
    if not cleaned_ep_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ep_id must not be blank.",
        )
    if len(cleaned_ep_id) > 64:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ep_id is too long (max 64 characters).",
        )

    data = await file.read(settings.max_subtitle_file_bytes + 1)
    await file.close()
    if len(data) > settings.max_subtitle_file_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Subtitle file exceeds the size limit "
                f"({settings.max_subtitle_file_bytes} bytes)."
            ),
        )

    try:
        return _subtitle_service.import_subtitle(
            db,
            ep_id=cleaned_ep_id,
            filename=file.filename,
            data=data,
        )
    except (EmptySubtitleFileError, UnsupportedSubtitleFormatError, SubtitleCueLimitError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except NoValidSubtitleCuesError as exc:
        errors = [
            {"block_index": issue.block_index, "reason": issue.reason}
            for issue in exc.issues
        ]
        raise HTTPException(
            status_code=422,
            detail={
                "message": str(exc),
                "valid_count": 0,
                "errors": errors,
            },
        ) from exc


@router.get("/subtitles/{ep_id}", response_model=SubtitleListResponse)
def list_subtitles(
    ep_id: str,
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SubtitleListResponse:
    cleaned_ep_id = ep_id.strip()
    if not cleaned_ep_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ep_id must not be blank.",
        )

    return _subtitle_service.list_subtitles(
        db,
        ep_id=cleaned_ep_id,
        limit=limit,
        offset=offset,
    )
