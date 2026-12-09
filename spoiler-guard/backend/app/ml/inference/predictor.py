"""Unified inference for saved TF-IDF artifacts.

Predictions contain only classification outputs and provenance. They never
contain a ``matched_event_id`` or a story/video time, because a text classifier
cannot localize a spoiler in the episode timeline.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Sequence

from app.ml.constants import UNCERTAIN_LABEL, MLTask
from app.ml.models.artifact import ModelArtifact, ModelRegistry
from app.ml.preprocessing.text import TextPreprocessor


class InferenceError(ValueError):
    pass


@dataclass(frozen=True)
class Prediction:
    task: str
    label: str
    raw_label: str | None
    confidence: float
    probabilities: dict[str, float]
    model_version: str
    data_version: str
    low_confidence: bool
    is_valid: bool
    reason: str | None = None
    spoiler_type: str | None = None
    type_confidence: float | None = None
    type_probabilities: dict[str, float] = field(default_factory=dict)
    model_kind: str = "tfidf"

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class SpoilerPredictor:
    """Predict on one task with a versioned TF-IDF artifact."""

    def __init__(
        self,
        artifact: ModelArtifact,
        *,
        low_confidence_threshold: float = 0.6,
        preprocessor: TextPreprocessor | None = None,
    ) -> None:
        if not 0.0 <= low_confidence_threshold <= 1.0:
            raise InferenceError("low_confidence_threshold must be between 0 and 1")
        self.artifact = artifact
        self.model = artifact.to_model()
        self.task = artifact.task
        self.low_confidence_threshold = low_confidence_threshold
        self.preprocessor = preprocessor or TextPreprocessor()

    @classmethod
    def from_registry(
        cls,
        registry: ModelRegistry,
        *,
        task: MLTask | str,
        version: str = "latest",
        low_confidence_threshold: float = 0.6,
        preprocessor: TextPreprocessor | None = None,
    ) -> SpoilerPredictor:
        return cls(
            registry.load(task, version),
            low_confidence_threshold=low_confidence_threshold,
            preprocessor=preprocessor,
        )

    def _base_provenance(self) -> dict[str, object]:
        return {
            "task": self.task.value,
            "model_version": self.artifact.version,
            "data_version": self.artifact.data_version,
            "model_kind": "tfidf",
        }

    def _invalid(self, reason: str) -> Prediction:
        return Prediction(
            **self._base_provenance(),  # type: ignore[arg-type]
            label=UNCERTAIN_LABEL,
            raw_label=None,
            confidence=0.0,
            probabilities={},
            low_confidence=True,
            is_valid=False,
            reason=reason,
        )

    def predict_one(self, text: str | None) -> Prediction:
        prepared = self.preprocessor.preprocess(text)
        if not prepared.is_valid:
            return self._invalid(prepared.reason or "invalid_text")

        features = self.model.encode(prepared.normalized)
        if not features:
            return self._invalid("no_known_features")

        probabilities = self.model.classifier.label_probabilities(features)
        raw_label = max(probabilities, key=probabilities.__getitem__)
        confidence = float(probabilities[raw_label])
        low_confidence = confidence < self.low_confidence_threshold

        final_label = UNCERTAIN_LABEL if low_confidence else raw_label
        spoiler_type = None
        if self.task is MLTask.MULTICLASS and not low_confidence:
            spoiler_type = raw_label

        return Prediction(
            **self._base_provenance(),  # type: ignore[arg-type]
            label=final_label,
            raw_label=raw_label,
            confidence=confidence,
            probabilities=probabilities,
            low_confidence=low_confidence,
            is_valid=True,
            reason="low_confidence" if low_confidence else None,
            spoiler_type=spoiler_type,
        )

    def predict_batch(self, texts: Sequence[str | None]) -> list[Prediction]:
        return [self.predict_one(text) for text in texts]


class CascadeSpoilerPredictor:
    """Binary spoiler gate followed by an optional spoiler-type head."""

    def __init__(
        self,
        binary: SpoilerPredictor,
        multiclass: SpoilerPredictor | None = None,
    ) -> None:
        if binary.task is not MLTask.BINARY:
            raise InferenceError("cascade requires a binary predictor")
        if multiclass is not None and multiclass.task is not MLTask.MULTICLASS:
            raise InferenceError("cascade multiclass predictor has the wrong task")
        self.binary = binary
        self.multiclass = multiclass

    @classmethod
    def from_registry(
        cls,
        registry: ModelRegistry,
        *,
        binary_version: str = "latest",
        multiclass_version: str | None = "latest",
        low_confidence_threshold: float = 0.6,
        type_low_confidence_threshold: float = 0.5,
    ) -> CascadeSpoilerPredictor:
        binary = SpoilerPredictor.from_registry(
            registry,
            task=MLTask.BINARY,
            version=binary_version,
            low_confidence_threshold=low_confidence_threshold,
        )
        multiclass: SpoilerPredictor | None = None
        if multiclass_version is not None:
            multiclass = SpoilerPredictor.from_registry(
                registry,
                task=MLTask.MULTICLASS,
                version=multiclass_version,
                low_confidence_threshold=type_low_confidence_threshold,
            )
        return cls(binary, multiclass)

    def predict_one(self, text: str | None) -> Prediction:
        binary_prediction = self.binary.predict_one(text)
        if not binary_prediction.is_valid:
            return Prediction(
                task="cascade",
                label=UNCERTAIN_LABEL,
                raw_label=None,
                confidence=0.0,
                probabilities={},
                model_version=binary_prediction.model_version,
                data_version=binary_prediction.data_version,
                low_confidence=True,
                is_valid=False,
                reason=binary_prediction.reason,
                model_kind="tfidf-cascade",
            )

        if binary_prediction.label != "spoiler":
            return Prediction(
                task="cascade",
                label=binary_prediction.label,
                raw_label=binary_prediction.raw_label,
                confidence=binary_prediction.confidence,
                probabilities=binary_prediction.probabilities,
                model_version=binary_prediction.model_version,
                data_version=binary_prediction.data_version,
                low_confidence=binary_prediction.low_confidence,
                is_valid=True,
                reason=binary_prediction.reason,
                model_kind="tfidf-cascade",
            )

        base = {
            "task": "cascade",
            "label": "spoiler",
            "raw_label": "spoiler",
            "confidence": binary_prediction.confidence,
            "probabilities": binary_prediction.probabilities,
            "model_version": binary_prediction.model_version,
            "data_version": binary_prediction.data_version,
            "low_confidence": binary_prediction.low_confidence,
            "is_valid": True,
            "model_kind": "tfidf-cascade",
        }
        if self.multiclass is None:
            return Prediction(
                **base,  # type: ignore[arg-type]
                reason="multiclass_model_not_configured",
            )

        type_prediction = self.multiclass.predict_one(text)
        if not type_prediction.is_valid:
            return Prediction(
                **base,  # type: ignore[arg-type]
                reason=f"multiclass_{type_prediction.reason or 'invalid'}",
            )
        if type_prediction.low_confidence:
            return Prediction(
                **base,  # type: ignore[arg-type]
                reason="low_confidence_spoiler_type",
                type_confidence=type_prediction.confidence,
                type_probabilities=type_prediction.probabilities,
            )
        return Prediction(
            **base,  # type: ignore[arg-type]
            spoiler_type=type_prediction.raw_label,
            type_confidence=type_prediction.confidence,
            type_probabilities=type_prediction.probabilities,
        )

    def predict_batch(self, texts: Sequence[str | None]) -> list[Prediction]:
        return [self.predict_one(text) for text in texts]


__all__ = [
    "CascadeSpoilerPredictor",
    "InferenceError",
    "Prediction",
    "SpoilerPredictor",
]
