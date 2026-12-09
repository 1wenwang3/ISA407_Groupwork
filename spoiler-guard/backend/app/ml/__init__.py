"""Spoiler Guard model package.

Layers:
- ``data``: read-only human-review dataset construction.
- ``preprocessing``: configurable Chinese-friendly text normalization.
- ``models``: TF-IDF baseline, linear classifiers, versioned artifacts, MacBERT
  adapter interface.
- ``training``: metrics, explicit split utility, interrupt-safe trainer.
- ``inference``: single/batch prediction and binary -> multiclass cascade.
- ``backend_adapter``: non-invasive mapping to the existing batch API schema.
"""

from app.ml.backend_adapter import DetectionModelAdapter
from app.ml.constants import BINARY_LABELS, MULTICLASS_LABELS, MLTask
from app.ml.data import DatasetQuery, HumanReviewDatasetReader
from app.ml.inference import CascadeSpoilerPredictor, Prediction, SpoilerPredictor
from app.ml.models import (
    MacBertConfig,
    MacBertSpoilerModel,
    ModelArtifact,
    ModelRegistry,
    TfidfConfig,
    TfidfSpoilerModel,
    TfidfVectorizer,
)
from app.ml.preprocessing import PreprocessConfig, TextPreprocessor
from app.ml.training import Trainer, TrainingConfig

__all__ = [
    "BINARY_LABELS",
    "CascadeSpoilerPredictor",
    "DatasetQuery",
    "DetectionModelAdapter",
    "HumanReviewDatasetReader",
    "MLTask",
    "MULTICLASS_LABELS",
    "MacBertConfig",
    "MacBertSpoilerModel",
    "ModelArtifact",
    "ModelRegistry",
    "Prediction",
    "PreprocessConfig",
    "SpoilerPredictor",
    "TextPreprocessor",
    "TfidfConfig",
    "TfidfSpoilerModel",
    "TfidfVectorizer",
    "Trainer",
    "TrainingConfig",
]
