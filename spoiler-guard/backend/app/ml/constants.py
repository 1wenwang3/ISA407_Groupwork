"""Shared, dependency-free constants for the spoiler detection model package.

Nothing in this module touches the database, the network, or an ML runtime. It
exists so that data loading, training, and inference agree on label semantics.
"""

from __future__ import annotations

from enum import StrEnum

from app.services.story_event_taxonomy import allowed_event_type_values


class MLTask(StrEnum):
    """The two independent model tasks.

    ``uncertain`` is deliberately not a target label for either task. It is a
    human workbench state used for later review and uncertainty analysis.
    """

    BINARY = "binary"
    MULTICLASS = "multiclass"


# Order matters: index 0 is the negative class. This keeps artifacts stable.
BINARY_LABELS: tuple[str, ...] = ("non_spoiler", "spoiler")
UNCERTAIN_LABEL = "uncertain"

# The eight reliable spoiler types come from the centralized taxonomy. A model
# never invents a type and never fills a missing one with a default value.
MULTICLASS_LABELS: tuple[str, ...] = tuple(allowed_event_type_values())

# Fake AI data was written by the verification harness in an earlier phase. It
# must never be used as a training label. The dataset reader simply never reads
# the AI table, but this constant makes the audit intent explicit.
FAKE_AI_PROVIDER = "verify-fake"
HUMAN_REVIEW_TABLE = "danmaku_human_reviews"
AI_ANNOTATION_TABLE = "danmaku_ai_annotations"

DEFAULT_SERIES_KEY = "unnatural_death_s1"


def labels_for_task(task: MLTask | str) -> tuple[str, ...]:
    normalized = MLTask(str(task))
    if normalized is MLTask.BINARY:
        return BINARY_LABELS
    return MULTICLASS_LABELS


__all__ = [
    "AI_ANNOTATION_TABLE",
    "BINARY_LABELS",
    "DEFAULT_SERIES_KEY",
    "FAKE_AI_PROVIDER",
    "HUMAN_REVIEW_TABLE",
    "MLTask",
    "MULTICLASS_LABELS",
    "UNCERTAIN_LABEL",
    "labels_for_task",
]
