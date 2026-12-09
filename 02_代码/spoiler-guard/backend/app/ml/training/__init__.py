"""Training, metrics, and explicit split utilities."""

from app.ml.training.metrics import classification_metrics, confusion_matrix
from app.ml.training.split import SplitError, stratified_split
from app.ml.training.trainer import (
    DatasetSplitRequiredError,
    Trainer,
    TrainingConfig,
    TrainingDataError,
    TrainingError,
    TrainingResult,
    default_artifact_root,
)

__all__ = [
    "DatasetSplitRequiredError",
    "SplitError",
    "Trainer",
    "TrainingConfig",
    "TrainingDataError",
    "TrainingError",
    "TrainingResult",
    "classification_metrics",
    "confusion_matrix",
    "default_artifact_root",
    "stratified_split",
]
