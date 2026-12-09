from fastapi import APIRouter, Depends, HTTPException, status

from app.core.config import settings
from app.core.security import require_local_token
from app.schemas.detection import BatchDetectionRequest, BatchDetectionResponse
from app.services.detection_service import DetectionService

router = APIRouter(dependencies=[Depends(require_local_token)])
_detection_service = DetectionService()


@router.post("/detect/batch", response_model=BatchDetectionResponse)
def detect_batch(payload: BatchDetectionRequest) -> BatchDetectionResponse:
    if len(payload.items) > settings.max_batch_items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Batch size exceeds limit ({settings.max_batch_items}).",
        )

    return _detection_service.detect_batch(payload)
