"""Non-invasive bridge from model predictions to the existing batch API schema.

This module is intentionally NOT imported by ``app.services.detection_service``
or registered in ``app.main``. ``/api/v1/detect/batch`` therefore keeps its
documented pending behaviour until a later, separately reviewed integration.

Even if wired later, the adapter never invents ``spoiler_time_ms`` or a
``matched_event_id``: a text classifier has no timeline localization signal.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from app.ml.inference.predictor import Prediction
from app.schemas.detection import (
    BatchDetectionRequest,
    BatchDetectionResponse,
    DetectionItem,
    DetectionResult,
)


class PredictorProtocol(Protocol):
    def predict_one(self, text: str | None) -> Prediction: ...


class DetectionAdapterError(RuntimeError):
    pass


@dataclass(frozen=True)
class DetectionAdapterConfig:
    mask_confidence_threshold: float = 0.85
    shadow_mode: bool = True

    def __post_init__(self) -> None:
        if not 0.0 <= self.mask_confidence_threshold <= 1.0:
            raise DetectionAdapterError("mask_confidence_threshold must be in [0, 1]")


class DetectionModelAdapter:
    """Map model predictions onto the current detection response contract.

    ``shadow_mode`` keeps the adapter safe by default: predictions are attached
    as reasons, but ``is_spoiler`` stays false until a deployment decision flips
    the flag. This is a guard for future wiring, not current API behaviour.
    """

    def __init__(
        self,
        predictor: PredictorProtocol,
        config: DetectionAdapterConfig | None = None,
    ) -> None:
        self.predictor = predictor
        self.config = config or DetectionAdapterConfig()

    def detect_item(self, item: DetectionItem) -> DetectionResult:
        prediction = self.predictor.predict_one(item.text)
        if not prediction.is_valid:
            return DetectionResult(
                client_content_id=item.client_id,
                is_spoiler=False,
                spoiler_time_ms=None,
                confidence=0.0,
                status="invalid",
                error=None,
                reason=prediction.reason or "model_invalid_input",
            )

        should_mask = (
            not self.config.shadow_mode
            and prediction.label == "spoiler"
            and prediction.confidence >= self.config.mask_confidence_threshold
        )
        reason_parts = [
            f"model={prediction.model_kind}",
            f"version={prediction.model_version}",
            f"label={prediction.label}",
            f"confidence={prediction.confidence:.4f}",
        ]
        if prediction.spoiler_type:
            reason_parts.append(f"type={prediction.spoiler_type}")
        return DetectionResult(
            client_content_id=item.client_id,
            is_spoiler=should_mask,
            spoiler_time_ms=None,
            confidence=prediction.confidence,
            status="ok",
            error=None,
            reason=";".join(reason_parts),
        )

    def detect_batch(self, request: BatchDetectionRequest) -> BatchDetectionResponse:
        results: list[DetectionResult] = []
        pending_count = 0
        unsupported_count = 0
        error_count = 0
        for item in request.items:
            try:
                result = self.detect_item(item)
            except Exception as exc:  # pragma: no cover - defensive boundary
                error_count += 1
                results.append(
                    DetectionResult(
                        client_content_id=item.client_id,
                        is_spoiler=False,
                        spoiler_time_ms=None,
                        confidence=0.0,
                        status="error",
                        error=str(exc),
                        reason="model_adapter_error",
                    )
                )
                continue
            if result.status == "pending":
                pending_count += 1
            elif result.status == "unsupported":
                unsupported_count += 1
            elif result.status == "error":
                error_count += 1
            results.append(result)
        return BatchDetectionResponse(
            results=results,
            processed_count=len(results),
            pending_count=pending_count,
            unsupported_count=unsupported_count,
            error_count=error_count,
        )


def prediction_summary(predictions: Sequence[Prediction]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for prediction in predictions:
        key = prediction.label
        summary[key] = summary.get(key, 0) + 1
    return dict(sorted(summary.items()))


__all__ = [
    "DetectionAdapterConfig",
    "DetectionAdapterError",
    "DetectionModelAdapter",
    "PredictorProtocol",
    "prediction_summary",
]
