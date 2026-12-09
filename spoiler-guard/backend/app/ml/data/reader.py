"""Read-only dataset loader for human danmaku annotations.

Design guarantees
-----------------
* The only label source is ``danmaku_human_reviews``.
* ``danmaku_ai_annotations`` is never joined or queried, so Fake AI output can
  never become a training label even if it exists for the same sample.
* ``danmaku_samples.label`` / ``spoiler_type`` are never read; those columns are
  legacy placeholders and are not an annotation source.
* ``uncertain`` rows are excluded from both tasks.
* The multiclass task uses only confirmed ``spoiler`` rows that already carry a
  valid human ``spoiler_type`` from the centralized taxonomy. Missing types are
  reported, never filled with a default.
* Filters are applied with SELECT statements only. This module never commits,
  flushes, or writes to the database.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ml.constants import (
    BINARY_LABELS,
    MULTICLASS_LABELS,
    UNCERTAIN_LABEL,
    MLTask,
)
from app.ml.data.dataset import DatasetBundle, DatasetSummary, LabeledSample
from app.ml.preprocessing.text import TextPreprocessor
from app.models.danmaku import DanmakuSample
from app.models.danmaku_annotation import DanmakuHumanReview
from app.models.story import Series

_CONFIRMED = "confirmed"
_SPOILER = "spoiler"
_NON_SPOILER = "non_spoiler"


class DatasetReaderError(ValueError):
    """Base error for invalid dataset requests."""


class UnsupportedTaskError(DatasetReaderError):
    pass


class DatasetNotReadyError(DatasetReaderError):
    """Raised when a task has no usable labelled samples."""

    def __init__(self, task: MLTask, summary: DatasetSummary) -> None:
        self.task = task
        self.summary = summary
        detail = summary.to_dict()
        super().__init__(
            f"no usable {task.value} samples in {detail['rows_scanned']} human-review "
            f"rows; exclusions={detail['excluded']}"
        )


@dataclass(frozen=True)
class DatasetQuery:
    task: MLTask = MLTask.BINARY
    series_key: str | None = None
    episode_numbers: tuple[int, ...] | None = None
    require_confirmed: bool = True

    def normalized(self) -> DatasetQuery:
        return DatasetQuery(
            task=MLTask(str(self.task)),
            series_key=self.series_key,
            episode_numbers=self.episode_numbers,
            require_confirmed=self.require_confirmed,
        )


def _compute_data_version(
    *,
    task: MLTask,
    label_space: list[str],
    samples: list[LabeledSample],
    preprocessor: TextPreprocessor,
) -> str:
    hasher = hashlib.sha256()
    hasher.update(task.value.encode("utf-8"))
    hasher.update(b"\x00")
    hasher.update("|".join(label_space).encode("utf-8"))
    hasher.update(b"\x00")
    hasher.update(repr(preprocessor.config.to_dict()).encode("utf-8"))
    for sample in sorted(samples, key=lambda item: (item.episode_no, item.sample_id)):
        row = "\x1f".join(
            [
                str(sample.sample_id),
                str(sample.human_review_id),
                str(sample.series_id),
                sample.series_key or "",
                str(sample.episode_no),
                sample.ep_id or "",
                sample.label,
                sample.spoiler_type or "",
                sample.review_status,
                sample.review_action,
                sample.normalized_text,
            ]
        )
        hasher.update(row.encode("utf-8"))
        hasher.update(b"\x1e")
    return hasher.hexdigest()


class HumanReviewDatasetReader:
    """Build an in-memory dataset from confirmed human decisions."""

    def __init__(self, preprocessor: TextPreprocessor | None = None) -> None:
        self.preprocessor = preprocessor or TextPreprocessor()

    def read(self, db: Session, query: DatasetQuery | None = None) -> DatasetBundle:
        query = (query or DatasetQuery()).normalized()
        if query.task is MLTask.BINARY:
            label_space = list(BINARY_LABELS)
        elif query.task is MLTask.MULTICLASS:
            label_space = list(MULTICLASS_LABELS)
        else:  # pragma: no cover - MLTask is exhaustive
            raise UnsupportedTaskError(f"unsupported task: {query.task}")

        summary = DatasetSummary(
            task=query.task.value,
            series_key=query.series_key,
            episode_numbers=(
                list(query.episode_numbers) if query.episode_numbers else None
            ),
            require_confirmed=query.require_confirmed,
        )

        stmt = (
            select(DanmakuHumanReview, DanmakuSample, Series.series_key)
            .join(
                DanmakuSample,
                DanmakuSample.id == DanmakuHumanReview.danmaku_sample_id,
            )
            .join(Series, Series.id == DanmakuHumanReview.series_id)
            .order_by(DanmakuHumanReview.episode_no, DanmakuHumanReview.danmaku_sample_id)
        )
        if query.series_key is not None:
            stmt = stmt.where(Series.series_key == query.series_key)
        if query.episode_numbers:
            stmt = stmt.where(
                DanmakuHumanReview.episode_no.in_(list(query.episode_numbers))
            )

        samples: list[LabeledSample] = []
        for review, sample, series_key in db.execute(stmt).all():
            summary.rows_scanned += 1
            accepted = self._accept(
                query=query,
                review=review,
                sample=sample,
                series_key=series_key,
                label_space=label_space,
                summary=summary,
            )
            if accepted is not None:
                samples.append(accepted)

        samples.sort(key=lambda item: (item.episode_no, item.sample_id))
        summary.accepted = len(samples)
        summary.label_counts = dict(Counter(item.label for item in samples))
        summary.spoiler_type_counts = dict(
            Counter(item.spoiler_type for item in samples if item.spoiler_type)
        )
        summary.data_version = _compute_data_version(
            task=query.task,
            label_space=label_space,
            samples=samples,
            preprocessor=self.preprocessor,
        )
        return DatasetBundle(
            task=query.task,
            samples=samples,
            label_space=label_space,
            summary=summary,
        )

    def read_or_raise(self, db: Session, query: DatasetQuery | None = None) -> DatasetBundle:
        bundle = self.read(db, query)
        if bundle.is_empty:
            raise DatasetNotReadyError(bundle.task, bundle.summary)
        return bundle

    # --- internals ---

    def _accept(
        self,
        *,
        query: DatasetQuery,
        review: DanmakuHumanReview,
        sample: DanmakuSample,
        series_key: str | None,
        label_space: list[str],
        summary: DatasetSummary,
    ) -> LabeledSample | None:
        label = (review.label or "").strip()

        # ``uncertain`` is a review state, not a model target, for both tasks.
        if label == UNCERTAIN_LABEL:
            summary.add_exclusion("uncertain")
            return None

        if query.task is MLTask.BINARY:
            if label not in BINARY_LABELS:
                summary.add_exclusion("unsupported_label")
                return None
        else:
            if label != _SPOILER:
                summary.add_exclusion("not_spoiler")
                return None
            spoiler_type = (review.spoiler_type or "").strip()
            if not spoiler_type:
                summary.add_exclusion("missing_spoiler_type")
                return None
            if spoiler_type not in MULTICLASS_LABELS:
                summary.add_exclusion("invalid_spoiler_type")
                return None

        if query.require_confirmed and review.review_status != _CONFIRMED:
            summary.add_exclusion("unconfirmed")
            return None

        result = self.preprocessor.preprocess(sample.text)
        if not result.is_valid:
            summary.add_exclusion(result.reason or "invalid_text")
            return None

        if query.task is MLTask.BINARY:
            target_label = label
            spoiler_type = (review.spoiler_type or "").strip() or None
        else:
            target_label = (review.spoiler_type or "").strip()
            spoiler_type = target_label
            if target_label not in label_space:  # pragma: no cover - checked above
                summary.add_exclusion("invalid_spoiler_type")
                return None

        return LabeledSample(
            sample_id=int(sample.id),
            human_review_id=int(review.id),
            series_id=int(sample.series_id),
            series_key=series_key,
            episode_no=int(review.episode_no),
            ep_id=review.ep_id,
            text=sample.text,
            normalized_text=result.normalized,
            label=target_label,
            label_index=label_space.index(target_label),
            spoiler_type=spoiler_type,
            review_status=review.review_status,
            review_action=review.review_action,
            human_review_ai_annotation_id=review.ai_annotation_id,
            matched_event_id=review.matched_event_id,
            review_note=review.review_note,
        )


__all__ = [
    "DatasetNotReadyError",
    "DatasetQuery",
    "DatasetReaderError",
    "HumanReviewDatasetReader",
    "UnsupportedTaskError",
]
