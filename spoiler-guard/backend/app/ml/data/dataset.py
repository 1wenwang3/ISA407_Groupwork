"""In-memory dataset objects produced by the read-only human-review reader."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.ml.constants import MLTask


@dataclass(frozen=True)
class LabeledSample:
    """One accepted training/evaluation sample.

    ``text`` is the untouched database text. ``normalized_text`` is the
    preprocessor output used by the vectorizer. Both are kept so that error
    analysis can always look at what the model actually received.
    """

    sample_id: int
    human_review_id: int
    series_id: int
    series_key: str | None
    episode_no: int
    ep_id: str | None
    text: str
    normalized_text: str
    label: str
    label_index: int
    spoiler_type: str | None
    review_status: str
    review_action: str
    # Audit link stored on the human review. It is never used to read AI labels.
    human_review_ai_annotation_id: int | None
    # Kept for audit only. Neither field is a training target or a model input.
    matched_event_id: str | None = None
    review_note: str | None = None


@dataclass
class DatasetSummary:
    task: str
    series_key: str | None
    episode_numbers: list[int] | None
    require_confirmed: bool
    rows_scanned: int = 0
    accepted: int = 0
    excluded: dict[str, int] = field(default_factory=dict)
    label_counts: dict[str, int] = field(default_factory=dict)
    spoiler_type_counts: dict[str, int] = field(default_factory=dict)
    data_version: str = ""
    generated_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    # Explicit audit counters. The reader has no code path that reads either the
    # AI annotation table or a raw sample label column.
    ai_annotation_rows_read: int = 0
    fake_ai_rows_read: int = 0
    raw_sample_label_column_read: int = 0

    def add_exclusion(self, reason: str, amount: int = 1) -> None:
        self.excluded[reason] = self.excluded.get(reason, 0) + amount

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["excluded"] = dict(sorted(self.excluded.items()))
        data["label_counts"] = dict(sorted(self.label_counts.items()))
        data["spoiler_type_counts"] = dict(sorted(self.spoiler_type_counts.items()))
        return data


@dataclass
class DatasetBundle:
    """Accepted samples plus the intact audit trail of what was skipped."""

    task: MLTask
    samples: list[LabeledSample]
    label_space: list[str]
    summary: DatasetSummary

    @property
    def observed_labels(self) -> list[str]:
        present = {sample.label for sample in self.samples}
        return [label for label in self.label_space if label in present]

    @property
    def is_empty(self) -> bool:
        return not self.samples

    def texts(self) -> list[str]:
        return [sample.normalized_text for sample in self.samples]

    def labels(self) -> list[str]:
        return [sample.label for sample in self.samples]

    def label_indices(self) -> list[int]:
        return [sample.label_index for sample in self.samples]


__all__ = ["DatasetBundle", "DatasetSummary", "LabeledSample"]
