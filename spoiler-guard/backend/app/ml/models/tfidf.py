"""TF-IDF baseline bundle: vectorizer + linear classifier + label mapping."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from app.ml.constants import MLTask, labels_for_task
from app.ml.models.classifier import LinearClassifier
from app.ml.models.vectorizer import TfidfConfig, TfidfVectorizer


class ModelError(ValueError):
    pass


@dataclass
class TfidfSpoilerModel:
    task: MLTask
    vectorizer: TfidfVectorizer
    classifier: LinearClassifier
    labels: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.task = MLTask(str(self.task))
        if not self.labels:
            self.labels = list(self.classifier.classes)
        if list(self.classifier.classes) != list(self.labels):
            raise ModelError("classifier classes do not match model labels")

    @property
    def label_map(self) -> dict[str, int]:
        return {label: index for index, label in enumerate(self.labels)}

    def encode(self, text: str) -> dict[int, float]:
        return self.vectorizer.transform([text])[0]

    def predict_proba(self, text: str) -> dict[str, float]:
        features = self.encode(text)
        return self.classifier.label_probabilities(features)

    def predict(self, text: str) -> tuple[str, float, dict[str, float]]:
        features = self.encode(text)
        probabilities = self.classifier.label_probabilities(features)
        label = self.classifier.predict(features)
        return label, float(probabilities[label]), probabilities

    @classmethod
    def fit(
        cls,
        task: MLTask,
        texts: Sequence[str],
        labels: Sequence[str],
        *,
        classes: Sequence[str] | None = None,
        vectorizer_config: TfidfConfig | None = None,
        algorithm: str = "logistic_regression",
        epochs: int = 10,
        seed: int = 42,
        learning_rate: float = 0.1,
        l2: float = 1e-4,
        lr_decay: float = 0.0,
        sample_weights: Sequence[float] | None = None,
        epoch_callback=None,
    ) -> TfidfSpoilerModel:
        task = MLTask(str(task))
        if len(texts) != len(labels):
            raise ModelError("text/label length mismatch")
        if not texts:
            raise ModelError("cannot train on an empty dataset")
        class_list = list(classes) if classes is not None else list(labels_for_task(task))
        if len(set(class_list)) != len(class_list):
            raise ModelError("duplicate class labels")
        unknown = sorted(set(labels) - set(class_list))
        if unknown:
            raise ModelError(f"labels outside the configured class space: {unknown}")

        vectorizer = TfidfVectorizer(config=vectorizer_config or TfidfConfig())
        vectorizer.fit(texts)
        X = vectorizer.transform(texts)
        label_map = {label: index for index, label in enumerate(class_list)}
        y = [label_map[label] for label in labels]
        classifier = LinearClassifier(
            classes=class_list,
            algorithm=algorithm,
            l2=l2,
            learning_rate=learning_rate,
            lr_decay=lr_decay,
        )
        classifier.fit(
            X,
            y,
            epochs=epochs,
            seed=seed,
            learning_rate=learning_rate,
            l2=l2,
            sample_weights=sample_weights,
            epoch_callback=epoch_callback,
        )
        return cls(
            task=task,
            vectorizer=vectorizer,
            classifier=classifier,
            labels=class_list,
        )


__all__ = ["ModelError", "TfidfSpoilerModel"]
