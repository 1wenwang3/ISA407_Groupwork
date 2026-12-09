"""MacBERT adapter interface (not installed or trained in this phase).

The adapter is intentionally lazy: importing ``app.ml.models.macbert`` never
imports PyTorch or Transformers. Loading a real checkpoint requires both a
separate training environment and an existing local model directory.

Hard guarantees:

* ``local_files_only=True`` is always passed to ``from_pretrained``.
* A missing local directory raises before any library is asked to resolve a
  model name, so a Hub download cannot be triggered by accident.
* There is no HTTP client and no online AI API code path in this module.
"""

from __future__ import annotations

import importlib.util
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from app.ml.constants import MLTask, labels_for_task


class MacBertError(RuntimeError):
    pass


class MacBertDependencyError(MacBertError):
    pass


class MacBertModelPathError(MacBertError):
    pass


@dataclass(frozen=True)
class MacBertConfig:
    task: MLTask = MLTask.BINARY
    model_path: str = ""
    labels: tuple[str, ...] = ()
    max_length: int = 128
    batch_size: int = 16
    device: str = "cpu"
    problem_type: str = "single_label_classification"

    def __post_init__(self) -> None:
        task = MLTask(str(self.task))
        object.__setattr__(self, "task", task)
        labels = tuple(self.labels) if self.labels else labels_for_task(task)
        object.__setattr__(self, "labels", labels)
        if len(set(labels)) != len(labels):
            raise MacBertError("MacBERT labels contain duplicates")
        if self.max_length < 1:
            raise MacBertError("max_length must be positive")
        if self.batch_size < 1:
            raise MacBertError("batch_size must be positive")

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task.value,
            "model_path": self.model_path,
            "labels": list(self.labels),
            "max_length": self.max_length,
            "batch_size": self.batch_size,
            "device": self.device,
            "problem_type": self.problem_type,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MacBertConfig:
        return cls(
            task=MLTask(str(data.get("task", "binary"))),
            model_path=str(data.get("model_path", "")),
            labels=tuple(str(label) for label in data.get("labels", ())),
            max_length=int(data.get("max_length", 128)),
            batch_size=int(data.get("batch_size", 16)),
            device=str(data.get("device", "cpu")),
            problem_type=str(data.get("problem_type", "single_label_classification")),
        )

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return target

    @classmethod
    def load(cls, path: str | Path) -> MacBertConfig:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass
class MacBertSpoilerModel:
    config: MacBertConfig
    _tokenizer: Any = field(default=None, repr=False)
    _model: Any = field(default=None, repr=False)
    _torch: Any = field(default=None, repr=False)

    @staticmethod
    def dependencies_available() -> bool:
        return (
            importlib.util.find_spec("torch") is not None
            and importlib.util.find_spec("transformers") is not None
        )

    @property
    def is_loaded(self) -> bool:
        return self._model is not None and self._tokenizer is not None

    def _require_dependencies(self) -> None:
        missing = [
            name
            for name in ("torch", "transformers")
            if importlib.util.find_spec(name) is None
        ]
        if missing:
            raise MacBertDependencyError(
                "MacBERT requires the optional packages "
                + ", ".join(missing)
                + ". Install them in a separate training environment; do not "
                "add them to the runtime backend environment automatically."
            )

    def _require_local_path(self) -> Path:
        if not self.config.model_path:
            raise MacBertModelPathError(
                "MacBERT model_path is empty; set an existing local checkpoint directory"
            )
        path = Path(self.config.model_path)
        if not path.is_dir():
            raise MacBertModelPathError(
                f"MacBERT checkpoint directory not found: {path}. "
                "Runtime downloads are disabled."
            )
        return path

    def load(self) -> MacBertSpoilerModel:
        self._require_dependencies()
        path = self._require_local_path()

        import torch  # type: ignore[import-not-found]
        from transformers import (  # type: ignore[import-not-found]
            AutoModelForSequenceClassification,
            AutoTokenizer,
        )

        self._torch = torch
        self._tokenizer = AutoTokenizer.from_pretrained(
            str(path), local_files_only=True
        )
        self._model = AutoModelForSequenceClassification.from_pretrained(
            str(path),
            local_files_only=True,
            num_labels=len(self.config.labels),
        )
        self._model.to(self.config.device)
        self._model.eval()
        return self

    def predict_proba(self, text: str) -> dict[str, float]:
        return self.predict_proba_batch([text])[0]

    def predict_proba_batch(self, texts: Sequence[str]) -> list[dict[str, float]]:
        if not self.is_loaded:
            self.load()
        assert self._torch is not None and self._tokenizer is not None
        assert self._model is not None

        results: list[dict[str, float]] = []
        with self._torch.no_grad():
            for start in range(0, len(texts), self.config.batch_size):
                chunk = list(texts[start : start + self.config.batch_size])
                if not chunk:
                    continue
                encoded = self._tokenizer(
                    chunk,
                    padding=True,
                    truncation=True,
                    max_length=self.config.max_length,
                    return_tensors="pt",
                )
                encoded = {
                    key: value.to(self.config.device) for key, value in encoded.items()
                }
                logits = self._model(**encoded).logits
                probabilities = self._torch.softmax(logits, dim=-1).cpu().tolist()
                for row in probabilities:
                    results.append(
                        {
                            label: float(row[index])
                            for index, label in enumerate(self.config.labels)
                        }
                    )
        return results

    def predict(self, text: str) -> tuple[str, float, dict[str, float]]:
        probabilities = self.predict_proba(text)
        label = max(probabilities, key=probabilities.__getitem__)
        return label, float(probabilities[label]), probabilities


__all__ = [
    "MacBertConfig",
    "MacBertDependencyError",
    "MacBertError",
    "MacBertModelPathError",
    "MacBertSpoilerModel",
]
