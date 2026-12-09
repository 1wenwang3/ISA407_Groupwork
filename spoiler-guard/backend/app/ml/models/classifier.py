"""Small deterministic linear classifiers (softmax regression and linear SVM).

The implementation is dependency-free so that the TF-IDF baseline is runnable
and testable on the project's Python 3.14 environment, where no scientific
stack is currently installed. Models remain interchangeable with a future
NumPy/sklearn backend through the same ``fit`` / ``predict_proba`` contract.

Probabilities are real model probabilities, not constants: softmax outputs are
temperature-scaled on a calibration split when one is supplied.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Callable, Sequence

ALGORITHM_ALIASES = {
    "logistic_regression": "logistic_regression",
    "logistic": "logistic_regression",
    "softmax": "logistic_regression",
    "linear_svm": "linear_svm",
    "svm": "linear_svm",
    "hinge": "linear_svm",
}

EpochCallback = Callable[[int, "LinearClassifier"], bool | None]


class ClassifierError(ValueError):
    pass


def _softmax(scores: Sequence[float]) -> list[float]:
    if not scores:
        raise ClassifierError("cannot compute softmax over zero scores")
    peak = max(scores)
    exps = [math.exp(value - peak) for value in scores]
    total = sum(exps)
    if total <= 0:  # pragma: no cover - exp is positive for finite input
        raise ClassifierError("invalid softmax normalization")
    return [value / total for value in exps]


def _argmax(values: Sequence[float]) -> int:
    best_index = 0
    best_value = values[0]
    for index in range(1, len(values)):
        if values[index] > best_value:
            best_index = index
            best_value = values[index]
    return best_index


@dataclass
class LinearClassifier:
    classes: list[str]
    algorithm: str = "logistic_regression"
    weights: list[dict[int, float]] = field(default_factory=list)
    bias: list[float] = field(default_factory=list)
    temperature: float = 1.0
    n_features: int = 0
    l2: float = 1e-4
    learning_rate: float = 0.1
    lr_decay: float = 0.0

    def __post_init__(self) -> None:
        if not self.classes:
            raise ClassifierError("classes must not be empty")
        self.algorithm = ALGORITHM_ALIASES.get(self.algorithm, "")
        if not self.algorithm:
            raise ClassifierError(f"unsupported algorithm: {self.algorithm!r}")
        if self.weights and len(self.weights) != len(self.classes):
            raise ClassifierError("weight matrix does not match class count")
        if self.temperature <= 0:
            raise ClassifierError("temperature must be positive")

    # --- training ---

    def fit(
        self,
        X: Sequence[dict[int, float]],
        y: Sequence[int],
        *,
        epochs: int = 10,
        seed: int = 42,
        learning_rate: float | None = None,
        l2: float | None = None,
        sample_weights: Sequence[float] | None = None,
        epoch_callback: EpochCallback | None = None,
    ) -> LinearClassifier:
        if len(X) != len(y):
            raise ClassifierError("X/y length mismatch")
        if not X:
            raise ClassifierError("cannot fit on an empty dataset")
        if epochs < 1:
            raise ClassifierError("epochs must be at least 1")
        if sample_weights is not None and len(sample_weights) != len(X):
            raise ClassifierError("sample weight length mismatch")

        class_count = len(self.classes)
        for index in y:
            if index < 0 or index >= class_count:
                raise ClassifierError(f"label index out of range: {index}")

        self.learning_rate = learning_rate if learning_rate is not None else self.learning_rate
        self.l2 = l2 if l2 is not None else self.l2
        self.n_features = max(
            (feature for row in X for feature in row),
            default=0,
        ) + 1
        self.weights = [dict() for _ in range(class_count)]
        self.bias = [0.0] * class_count

        rng = random.Random(seed)
        order = list(range(len(X)))
        for epoch in range(epochs):
            rng.shuffle(order)
            lr = self.learning_rate / (1.0 + self.lr_decay * epoch)
            if self.algorithm == "logistic_regression":
                self._epoch_softmax(X, y, order, lr, sample_weights)
            else:
                self._epoch_hinge(X, y, order, lr)
            if epoch_callback is not None and epoch_callback(epoch, self) is False:
                break
        return self

    def _epoch_softmax(
        self,
        X: Sequence[dict[int, float]],
        y: Sequence[int],
        order: Sequence[int],
        lr: float,
        sample_weights: Sequence[float] | None,
    ) -> None:
        class_count = len(self.classes)
        for row_index in order:
            features = X[row_index]
            target = y[row_index]
            weight = 1.0 if sample_weights is None else float(sample_weights[row_index])
            if weight <= 0:
                continue
            scores = self._decision_scores(features)
            probabilities = _softmax(scores)
            step = lr * weight
            for class_index in range(class_count):
                gradient = probabilities[class_index] - (
                    1.0 if class_index == target else 0.0
                )
                if abs(gradient) < 1e-12:
                    continue
                class_weights = self.weights[class_index]
                for feature, value in features.items():
                    current = class_weights.get(feature, 0.0)
                    class_weights[feature] = current - step * (
                        gradient * value + self.l2 * current
                    )
                self.bias[class_index] -= step * gradient

    def _epoch_hinge(
        self,
        X: Sequence[dict[int, float]],
        y: Sequence[int],
        order: Sequence[int],
        lr: float,
    ) -> None:
        shrink = max(0.0, 1.0 - lr * self.l2)
        for row_index in order:
            features = X[row_index]
            target = y[row_index]
            scores = self._decision_scores(features)
            predicted = _argmax(scores)
            if predicted != target:
                target_weights = self.weights[target]
                predicted_weights = self.weights[predicted]
                for feature, value in features.items():
                    target_weights[feature] = target_weights.get(feature, 0.0) + lr * value
                    predicted_weights[feature] = (
                        predicted_weights.get(feature, 0.0) - lr * value
                    )
            if shrink != 1.0:
                for class_weights in self.weights:
                    for feature in features:
                        if feature in class_weights:
                            class_weights[feature] *= shrink

    # --- calibration ---

    def calibrate(
        self,
        X: Sequence[dict[int, float]],
        y: Sequence[int],
        *,
        candidates: Sequence[float] = (0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0),
    ) -> float:
        """Fit temperature scaling by minimizing held-out negative log-likelihood."""

        if not X:
            return self.temperature
        raw_scores = [self._decision_scores(features) for features in X]
        best_temperature = 1.0
        best_loss = self._nll(raw_scores, y, 1.0)
        for temperature in candidates:
            if temperature <= 0:
                continue
            loss = self._nll(raw_scores, y, temperature)
            if loss < best_loss - 1e-12:
                best_loss = loss
                best_temperature = temperature
        self.temperature = best_temperature
        return best_temperature

    @staticmethod
    def _nll(
        raw_scores: Sequence[Sequence[float]],
        y: Sequence[int],
        temperature: float,
    ) -> float:
        if not raw_scores:
            return 0.0
        total = 0.0
        for scores, target in zip(raw_scores, y, strict=False):
            probabilities = _softmax([score / temperature for score in scores])
            total -= math.log(max(probabilities[target], 1e-12))
        return total / len(raw_scores)

    # --- inference ---

    def _decision_scores(self, features: dict[int, float]) -> list[float]:
        scores = list(self.bias) if self.bias else [0.0] * len(self.classes)
        for class_index, class_weights in enumerate(self.weights):
            score = scores[class_index]
            for feature, value in features.items():
                score += class_weights.get(feature, 0.0) * value
            scores[class_index] = score
        return scores

    def predict_proba(self, features: dict[int, float]) -> list[float]:
        scores = self._decision_scores(features)
        return _softmax([score / self.temperature for score in scores])

    def predict_proba_many(self, X: Sequence[dict[int, float]]) -> list[list[float]]:
        return [self.predict_proba(features) for features in X]

    def predict_index(self, features: dict[int, float]) -> int:
        return _argmax(self.predict_proba(features))

    def predict(self, features: dict[int, float]) -> str:
        return self.classes[self.predict_index(features)]

    def label_probabilities(self, features: dict[int, float]) -> dict[str, float]:
        probabilities = self.predict_proba(features)
        return {
            label: float(probabilities[index])
            for index, label in enumerate(self.classes)
        }

    # --- persistence ---

    def to_dict(self) -> dict[str, object]:
        return {
            "algorithm": self.algorithm,
            "classes": list(self.classes),
            "weights": [
                {str(feature): value for feature, value in class_weights.items()}
                for class_weights in self.weights
            ],
            "bias": list(self.bias),
            "temperature": self.temperature,
            "n_features": self.n_features,
            "l2": self.l2,
            "learning_rate": self.learning_rate,
            "lr_decay": self.lr_decay,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> LinearClassifier:
        classes = [str(label) for label in data["classes"]]  # type: ignore[union-attr]
        weights = [
            {int(feature): float(value) for feature, value in class_weights.items()}
            for class_weights in data["weights"]  # type: ignore[union-attr]
        ]
        classifier = cls(
            classes=classes,
            algorithm=str(data.get("algorithm", "logistic_regression")),
            weights=weights,
            bias=[float(value) for value in data["bias"]],  # type: ignore[union-attr]
            temperature=float(data.get("temperature", 1.0)),
            n_features=int(data.get("n_features", 0)),
            l2=float(data.get("l2", 1e-4)),
            learning_rate=float(data.get("learning_rate", 0.1)),
            lr_decay=float(data.get("lr_decay", 0.0)),
        )
        return classifier


__all__ = [
    "ALGORITHM_ALIASES",
    "ClassifierError",
    "LinearClassifier",
]
