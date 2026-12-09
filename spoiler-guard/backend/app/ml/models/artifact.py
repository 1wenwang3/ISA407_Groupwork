"""Versioned, JSON-only model artifacts and a small filesystem registry.

No pickle is used. An artifact is a plain JSON document containing the
vectorizer, classifier weights, label map, configuration, data version, and
metadata. This keeps loading auditable and avoids executing arbitrary code.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.ml.constants import MLTask, labels_for_task
from app.ml.models.classifier import LinearClassifier
from app.ml.models.tfidf import TfidfSpoilerModel
from app.ml.models.vectorizer import TfidfVectorizer

ARTIFACT_FILENAME = "artifact.json"
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class ArtifactError(ValueError):
    pass


class ArtifactNotFoundError(ArtifactError):
    pass


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_version(prefix: str | None = None) -> str:
    # Microseconds keep two runs in the same second from colliding while the
    # fixed-width format still sorts chronologically.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{prefix + '-' if prefix else ''}{stamp}"


@dataclass
class ModelArtifact:
    task: MLTask
    version: str
    labels: list[str]
    label_map: dict[str, int]
    vectorizer: dict[str, Any]
    classifier: dict[str, Any]
    data_version: str
    config: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)

    def __post_init__(self) -> None:
        self.task = MLTask(str(self.task))
        if not _VERSION_RE.match(self.version):
            raise ArtifactError(f"invalid model version: {self.version!r}")
        if not self.labels:
            raise ArtifactError("artifact labels must not be empty")
        if len(set(self.labels)) != len(self.labels):
            raise ArtifactError("artifact labels contain duplicates")
        if sorted(self.label_map) != sorted(self.labels):
            raise ArtifactError("label_map keys do not match labels")
        if sorted(self.label_map.values()) != list(range(len(self.labels))):
            raise ArtifactError("label_map values must be contiguous from zero")
        classifier_classes = list(self.classifier.get("classes", []))
        if classifier_classes != list(self.labels):
            raise ArtifactError("classifier classes do not match artifact labels")

    @classmethod
    def from_model(
        cls,
        model: TfidfSpoilerModel,
        *,
        version: str,
        data_version: str,
        config: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ModelArtifact:
        return cls(
            task=model.task,
            version=version or new_version(),
            labels=list(model.labels),
            label_map=model.label_map,
            vectorizer=model.vectorizer.to_dict(),
            classifier=model.classifier.to_dict(),
            data_version=data_version,
            config=config or {},
            metadata=metadata or {},
        )

    def to_model(self) -> TfidfSpoilerModel:
        model = TfidfSpoilerModel(
            task=self.task,
            vectorizer=TfidfVectorizer.from_dict(self.vectorizer),
            classifier=LinearClassifier.from_dict(self.classifier),
            labels=list(self.labels),
        )
        if list(model.labels) != list(labels_for_task(self.task)) and self.task is MLTask.BINARY:
            # Binary label semantics are fixed; a mismatched artifact is unsafe.
            raise ArtifactError("binary artifact does not use the canonical label order")
        return model

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_format": "spoiler-guard-tfidf-v1",
            "task": self.task.value,
            "version": self.version,
            "created_at": self.created_at,
            "labels": list(self.labels),
            "label_map": dict(self.label_map),
            "vectorizer": self.vectorizer,
            "classifier": self.classifier,
            "data_version": self.data_version,
            "config": self.config,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModelArtifact:
        try:
            return cls(
                task=MLTask(str(data["task"])),
                version=str(data["version"]),
                labels=[str(label) for label in data["labels"]],
                label_map={str(k): int(v) for k, v in dict(data["label_map"]).items()},
                vectorizer=dict(data["vectorizer"]),
                classifier=dict(data["classifier"]),
                data_version=str(data["data_version"]),
                config=dict(data.get("config", {})),
                metadata=dict(data.get("metadata", {})),
                created_at=str(data.get("created_at", utc_now_iso())),
            )
        except KeyError as exc:  # pragma: no cover - defensive
            raise ArtifactError(f"artifact is missing required field: {exc}") from exc

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        if target.is_dir() or target.suffix == "":
            target = target / ARTIFACT_FILENAME
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, target)
        return target

    @classmethod
    def load(cls, path: str | Path) -> ModelArtifact:
        source = Path(path)
        if source.is_dir():
            source = source / ARTIFACT_FILENAME
        if not source.is_file():
            raise ArtifactNotFoundError(f"model artifact not found: {source}")
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:  # pragma: no cover - defensive
            raise ArtifactError(f"invalid artifact JSON: {source}") from exc
        return cls.from_dict(payload)


class ModelRegistry:
    """``<root>/<task>/<version>/artifact.json`` layout."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def task_dir(self, task: MLTask | str) -> Path:
        return self.root / MLTask(str(task)).value

    def artifact_path(self, task: MLTask | str, version: str) -> Path:
        if not _VERSION_RE.match(version):
            raise ArtifactError(f"invalid model version: {version!r}")
        return self.task_dir(task) / version / ARTIFACT_FILENAME

    def list_versions(self, task: MLTask | str) -> list[str]:
        directory = self.task_dir(task)
        if not directory.is_dir():
            return []
        return sorted(
            path.name
            for path in directory.iterdir()
            if path.is_dir() and (path / ARTIFACT_FILENAME).is_file()
        )

    def latest_version(self, task: MLTask | str) -> str:
        versions = self.list_versions(task)
        if not versions:
            raise ArtifactNotFoundError(f"no saved models for task {MLTask(str(task)).value}")
        return versions[-1]

    def save(self, artifact: ModelArtifact, *, overwrite: bool = False) -> Path:
        target = self.artifact_path(artifact.task, artifact.version)
        if target.exists() and not overwrite:
            raise ArtifactError(f"model version already exists: {target.parent.name}")
        return artifact.save(target)

    def load(self, task: MLTask | str, version: str = "latest") -> ModelArtifact:
        resolved = self.latest_version(task) if version == "latest" else version
        return ModelArtifact.load(self.artifact_path(task, resolved))


__all__ = [
    "ARTIFACT_FILENAME",
    "ArtifactError",
    "ArtifactNotFoundError",
    "ModelArtifact",
    "ModelRegistry",
    "new_version",
    "utc_now_iso",
]
