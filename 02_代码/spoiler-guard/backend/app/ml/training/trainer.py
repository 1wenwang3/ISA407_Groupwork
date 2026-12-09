"""Training orchestration for the TF-IDF baseline.

The trainer never reads a database and never splits data. It accepts two
already-separated bundles (train/validation) and fails loudly if they are absent
or inconsistent. This keeps dataset splitting a deliberate, reviewable step.

Each epoch is evaluated, logged as JSONL, and checkpointed. The best validation
Macro-F1 artifact is kept separately. A KeyboardInterrupt saves the in-progress
artifact before propagating, so a long CPU run never leaves nothing behind.
"""

from __future__ import annotations

import json
import os
import platform
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from app.ml.constants import MLTask
from app.ml.data.dataset import DatasetBundle
from app.ml.models.artifact import (
    ModelArtifact,
    ModelRegistry,
    new_version,
    utc_now_iso,
)
from app.ml.models.classifier import ALGORITHM_ALIASES, LinearClassifier
from app.ml.models.tfidf import TfidfSpoilerModel
from app.ml.models.vectorizer import TfidfConfig, TfidfVectorizer
from app.ml.training.metrics import classification_metrics


class TrainingError(ValueError):
    pass


class TrainingDataError(TrainingError):
    pass


class DatasetSplitRequiredError(TrainingError):
    """Raised when a caller asks to train without explicit train/validation data."""


def default_artifact_root() -> Path:
    configured = os.environ.get("SPOILER_GUARD_ML_ARTIFACT_DIR")
    if configured:
        return Path(configured)
    return Path("data/ml_models")


@dataclass(frozen=True)
class TrainingConfig:
    task: MLTask = MLTask.BINARY
    algorithm: str = "logistic_regression"
    vectorizer: TfidfConfig = field(default_factory=TfidfConfig)
    epochs: int = 10
    learning_rate: float = 0.1
    l2: float = 1e-4
    lr_decay: float = 0.0
    seed: int = 42
    class_weight: str | None = "balanced"
    calibrate: bool = True
    early_stopping_patience: int | None = None
    require_all_classes: bool | None = None
    version: str | None = None
    checkpoint_dir: str | None = None

    def __post_init__(self) -> None:
        task = MLTask(str(self.task))
        object.__setattr__(self, "task", task)
        normalized = ALGORITHM_ALIASES.get(self.algorithm)
        if normalized is None:
            raise TrainingError(f"unsupported algorithm: {self.algorithm!r}")
        object.__setattr__(self, "algorithm", normalized)
        if self.epochs < 1:
            raise TrainingError("epochs must be at least 1")
        if self.learning_rate <= 0:
            raise TrainingError("learning_rate must be positive")
        if self.l2 < 0:
            raise TrainingError("l2 must be non-negative")
        if self.class_weight not in (None, "balanced"):
            raise TrainingError("class_weight must be None or 'balanced'")
        if self.early_stopping_patience is not None and self.early_stopping_patience < 1:
            raise TrainingError("early_stopping_patience must be at least 1")

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task.value,
            "algorithm": self.algorithm,
            "vectorizer": self.vectorizer.to_dict(),
            "epochs": self.epochs,
            "learning_rate": self.learning_rate,
            "l2": self.l2,
            "lr_decay": self.lr_decay,
            "seed": self.seed,
            "class_weight": self.class_weight,
            "calibrate": self.calibrate,
            "early_stopping_patience": self.early_stopping_patience,
            "require_all_classes": self.require_all_classes,
            "version": self.version,
            "checkpoint_dir": self.checkpoint_dir,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrainingConfig:
        return cls(
            task=MLTask(str(data.get("task", "binary"))),
            algorithm=str(data.get("algorithm", "logistic_regression")),
            vectorizer=TfidfConfig.from_dict(dict(data.get("vectorizer", {}))),
            epochs=int(data.get("epochs", 10)),
            learning_rate=float(data.get("learning_rate", 0.1)),
            l2=float(data.get("l2", 1e-4)),
            lr_decay=float(data.get("lr_decay", 0.0)),
            seed=int(data.get("seed", 42)),
            class_weight=data.get("class_weight", "balanced"),
            calibrate=bool(data.get("calibrate", True)),
            early_stopping_patience=data.get("early_stopping_patience"),
            require_all_classes=data.get("require_all_classes"),
            version=data.get("version"),
            checkpoint_dir=data.get("checkpoint_dir"),
        )


@dataclass
class TrainingResult:
    version: str
    task: MLTask
    metrics: dict[str, Any]
    epoch_logs: list[dict[str, Any]]
    artifact_path: Path
    best_artifact_path: Path | None
    log_path: Path
    best_epoch: int
    best_validation_macro_f1: float
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "task": self.task.value,
            "metrics": self.metrics,
            "epoch_logs": self.epoch_logs,
            "artifact_path": str(self.artifact_path),
            "best_artifact_path": (
                str(self.best_artifact_path) if self.best_artifact_path else None
            ),
            "log_path": str(self.log_path),
            "best_epoch": self.best_epoch,
            "best_validation_macro_f1": self.best_validation_macro_f1,
            "metadata": self.metadata,
        }


def _balanced_weights(y: Sequence[int], class_count: int) -> list[float]:
    counts = Counter(y)
    present = len(counts)
    total = len(y)
    return [
        total / (present * counts[label]) if counts.get(label) else 1.0 for label in y
    ]


def _predict_indices(
    classifier: LinearClassifier,
    vectorizer: TfidfVectorizer,
    texts: Sequence[str],
) -> list[int]:
    return [
        classifier.predict_index(features)
        for features in vectorizer.transform(texts)
    ]


class Trainer:
    def __init__(
        self,
        registry: ModelRegistry | None = None,
        *,
        checkpoint_root: str | Path | None = None,
    ) -> None:
        self.registry = registry or ModelRegistry(default_artifact_root())
        self.checkpoint_root = Path(checkpoint_root) if checkpoint_root else None

    def train(
        self,
        train_bundle: DatasetBundle,
        validation_bundle: DatasetBundle,
        config: TrainingConfig,
    ) -> TrainingResult:
        task = config.task
        if train_bundle.task is not task or validation_bundle.task is not task:
            raise TrainingDataError("train/validation bundles do not match the configured task")
        if train_bundle.is_empty:
            raise DatasetSplitRequiredError(
                "training bundle is empty; provide an explicitly split dataset"
            )
        if validation_bundle.is_empty:
            raise DatasetSplitRequiredError(
                "validation bundle is empty; provide an explicitly split dataset"
            )

        class_space = list(train_bundle.label_space)
        observed = train_bundle.observed_labels
        missing = [label for label in class_space if label not in observed]
        require_all = (
            config.require_all_classes
            if config.require_all_classes is not None
            else task is MLTask.BINARY
        )
        if require_all and missing:
            raise TrainingDataError(
                f"training data is missing required classes: {missing}"
            )
        if len(observed) < 2:
            raise TrainingDataError(
                f"training needs at least two classes, observed={observed}"
            )
        unknown_validation = sorted(set(validation_bundle.labels()) - set(class_space))
        if unknown_validation:
            raise TrainingDataError(
                f"validation labels outside the class space: {unknown_validation}"
            )

        train_texts = train_bundle.texts()
        train_labels = train_bundle.labels()
        y_train = [class_space.index(label) for label in train_labels]
        val_texts = validation_bundle.texts()
        val_labels = validation_bundle.labels()
        y_val = [class_space.index(label) for label in val_labels]

        if config.class_weight == "balanced":
            sample_weights: list[float] | None = _balanced_weights(
                y_train, len(class_space)
            )
        else:
            sample_weights = None

        version = config.version or new_version(f"{task.value}-{config.algorithm}")
        checkpoint_dir = (
            Path(config.checkpoint_dir)
            if config.checkpoint_dir
            else (self.checkpoint_root or self.registry.root / "_checkpoints") / version
        )
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        log_path = checkpoint_dir / "training-log.jsonl"
        log_path.write_text("", encoding="utf-8")

        vectorizer = TfidfVectorizer(config=config.vectorizer).fit(train_texts)
        classifier = LinearClassifier(
            classes=class_space,
            algorithm=config.algorithm,
            l2=config.l2,
            learning_rate=config.learning_rate,
            lr_decay=config.lr_decay,
        )

        epoch_logs: list[dict[str, Any]] = []
        state: dict[str, Any] = {
            "best_epoch": 0,
            "best_macro_f1": -1.0,
            "best_path": None,
            "epochs_without_improvement": 0,
            "completed_epochs": 0,
        }
        started = time.time()

        def append_log(entry: dict[str, Any]) -> None:
            epoch_logs.append(entry)
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

        def build_artifact(epoch: int, stage: str) -> ModelArtifact:
            model = TfidfSpoilerModel(
                task=task,
                vectorizer=vectorizer,
                classifier=classifier,
                labels=class_space,
            )
            return ModelArtifact.from_model(
                model,
                version=version,
                data_version=train_bundle.summary.data_version,
                config=config.to_dict(),
                metadata={
                    "task": task.value,
                    "algorithm": config.algorithm,
                    "stage": stage,
                    "epoch": epoch,
                    "seed": config.seed,
                    "temperature": classifier.temperature,
                    "observed_labels": observed,
                    "missing_labels": missing,
                    "class_space": class_space,
                    "train_data_version": train_bundle.summary.data_version,
                    "validation_data_version": validation_bundle.summary.data_version,
                    "data_version": train_bundle.summary.data_version,
                    "train_summary": train_bundle.summary.to_dict(),
                    "validation_summary": validation_bundle.summary.to_dict(),
                    "python": platform.python_version(),
                    "backend": "pure-python-tfidf",
                    "created_at": utc_now_iso(),
                },
            )

        def epoch_callback(epoch: int, current: LinearClassifier) -> bool | None:
            state["completed_epochs"] = epoch + 1
            train_predictions = _predict_indices(current, vectorizer, train_texts)
            validation_predictions = _predict_indices(current, vectorizer, val_texts)
            train_metrics = classification_metrics(y_train, train_predictions, class_space)
            validation_metrics = classification_metrics(
                y_val, validation_predictions, class_space
            )
            macro_f1 = float(validation_metrics["f1_macro"])
            improved = macro_f1 > state["best_macro_f1"] + 1e-12
            if improved:
                state["best_macro_f1"] = macro_f1
                state["best_epoch"] = epoch + 1
                state["epochs_without_improvement"] = 0
                best_artifact = build_artifact(epoch + 1, "best")
                best_path = checkpoint_dir / "best-model.json"
                best_artifact.save(best_path)
                state["best_path"] = best_path
            else:
                state["epochs_without_improvement"] += 1

            checkpoint = build_artifact(epoch + 1, "checkpoint")
            checkpoint.save(checkpoint_dir / f"checkpoint-epoch-{epoch + 1:03d}.json")
            append_log(
                {
                    "event": "epoch",
                    "epoch": epoch + 1,
                    "train": {
                        "accuracy": train_metrics["accuracy"],
                        "f1_macro": train_metrics["f1_macro"],
                        "f1_weighted": train_metrics["f1_weighted"],
                    },
                    "validation": {
                        "accuracy": validation_metrics["accuracy"],
                        "f1_macro": validation_metrics["f1_macro"],
                        "f1_weighted": validation_metrics["f1_weighted"],
                    },
                    "best": improved,
                    "elapsed_seconds": round(time.time() - started, 3),
                }
            )
            patience = config.early_stopping_patience
            if patience is not None and state["epochs_without_improvement"] >= patience:
                return False
            return None

        try:
            classifier.fit(
                vectorizer.transform(train_texts),
                y_train,
                epochs=config.epochs,
                seed=config.seed,
                learning_rate=config.learning_rate,
                l2=config.l2,
                sample_weights=sample_weights,
                epoch_callback=epoch_callback,
            )
        except KeyboardInterrupt:
            # Persist the in-progress model and log before propagating so an
            # interrupted long run is still inspectable.
            append_log(
                {
                    "event": "interrupted",
                    "epoch": state["completed_epochs"],
                    "elapsed_seconds": round(time.time() - started, 3),
                }
            )
            build_artifact(state["completed_epochs"], "interrupted").save(
                checkpoint_dir / "interrupted-model.json"
            )
            raise

        if config.calibrate and val_texts:
            classifier.calibrate(vectorizer.transform(val_texts), y_val)

        train_predictions = _predict_indices(classifier, vectorizer, train_texts)
        validation_predictions = _predict_indices(classifier, vectorizer, val_texts)
        train_metrics = classification_metrics(y_train, train_predictions, class_space)
        validation_metrics = classification_metrics(
            y_val, validation_predictions, class_space
        )

        final_artifact = build_artifact(state["completed_epochs"], "final")
        artifact_path = self.registry.save(final_artifact)

        metadata = dict(final_artifact.metadata)
        metadata.update(
            {
                "epochs_requested": config.epochs,
                "epochs_completed": state["completed_epochs"],
                "best_epoch": state["best_epoch"],
                "best_validation_macro_f1": state["best_macro_f1"],
                "log_path": str(log_path),
                "artifact_path": str(artifact_path),
                "elapsed_seconds": round(time.time() - started, 3),
            }
        )
        metrics = {"train": train_metrics, "validation": validation_metrics}
        append_log(
            {
                "event": "finished",
                "version": version,
                "best_epoch": state["best_epoch"],
                "validation": {
                    "accuracy": validation_metrics["accuracy"],
                    "f1_macro": validation_metrics["f1_macro"],
                    "f1_weighted": validation_metrics["f1_weighted"],
                },
                "artifact_path": str(artifact_path),
            }
        )
        return TrainingResult(
            version=version,
            task=task,
            metrics=metrics,
            epoch_logs=epoch_logs,
            artifact_path=artifact_path,
            best_artifact_path=state["best_path"],
            log_path=log_path,
            best_epoch=state["best_epoch"],
            best_validation_macro_f1=float(state["best_macro_f1"]),
            metadata=metadata,
        )


__all__ = [
    "DatasetSplitRequiredError",
    "Trainer",
    "TrainingConfig",
    "TrainingDataError",
    "TrainingError",
    "TrainingResult",
    "default_artifact_root",
]
