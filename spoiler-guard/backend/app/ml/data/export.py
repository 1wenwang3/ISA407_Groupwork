"""JSON dataset bundle export/import for deliberate, gated split workflows."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.ml.constants import MLTask
from app.ml.data.dataset import DatasetBundle, DatasetSummary, LabeledSample


class BundleExportError(ValueError):
    pass


def bundle_to_dict(bundle: DatasetBundle) -> dict[str, Any]:
    return {
        "format": "spoiler-guard-dataset-bundle-v1",
        "task": bundle.task.value,
        "label_space": list(bundle.label_space),
        "summary": bundle.summary.to_dict(),
        "samples": [
            {
                "sample_id": sample.sample_id,
                "human_review_id": sample.human_review_id,
                "series_id": sample.series_id,
                "series_key": sample.series_key,
                "episode_no": sample.episode_no,
                "ep_id": sample.ep_id,
                "text": sample.text,
                "normalized_text": sample.normalized_text,
                "label": sample.label,
                "label_index": sample.label_index,
                "spoiler_type": sample.spoiler_type,
                "review_status": sample.review_status,
                "review_action": sample.review_action,
                "human_review_ai_annotation_id": sample.human_review_ai_annotation_id,
                "matched_event_id": sample.matched_event_id,
                "review_note": sample.review_note,
            }
            for sample in bundle.samples
        ],
    }


def bundle_from_dict(data: dict[str, Any]) -> DatasetBundle:
    if data.get("format") != "spoiler-guard-dataset-bundle-v1":
        raise BundleExportError("unsupported dataset bundle format")
    try:
        task = MLTask(str(data["task"]))
        label_space = [str(label) for label in data["label_space"]]
        summary = DatasetSummary(**dict(data["summary"]))
        samples = [LabeledSample(**dict(row)) for row in data["samples"]]
    except (KeyError, TypeError) as exc:
        raise BundleExportError(f"malformed dataset bundle: {exc}") from exc
    return DatasetBundle(
        task=task,
        samples=samples,
        label_space=label_space,
        summary=summary,
    )


def save_bundle(bundle: DatasetBundle, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(bundle_to_dict(bundle), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target


def load_bundle(path: str | Path) -> DatasetBundle:
    source = Path(path)
    if not source.is_file():
        raise BundleExportError(f"dataset bundle not found: {source}")
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BundleExportError(f"invalid dataset bundle JSON: {source}") from exc
    return bundle_from_dict(payload)


__all__ = [
    "BundleExportError",
    "bundle_from_dict",
    "bundle_to_dict",
    "load_bundle",
    "save_bundle",
]
