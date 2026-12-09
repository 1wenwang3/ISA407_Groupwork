"""Explicit, deterministic dataset splitting.

IMPORTANT: This utility is capability only. It is never invoked by the dataset
reader, the trainer, or any application startup path. Splitting real human
annotations is a deliberate, separately approved step so that a training run can
never silently repurpose evaluation data.
"""

from __future__ import annotations

import random
from collections import defaultdict
from typing import Callable, Sequence, TypeVar

T = TypeVar("T")


class SplitError(ValueError):
    pass


def stratified_split(
    items: Sequence[T],
    *,
    train_ratio: float = 0.7,
    validation_ratio: float = 0.15,
    test_ratio: float = 0.15,
    seed: int = 42,
    label_getter: Callable[[T], str] = lambda item: item.label,
) -> dict[str, list[T]]:
    if min(train_ratio, validation_ratio, test_ratio) < 0:
        raise SplitError("ratios must be non-negative")
    if abs((train_ratio + validation_ratio + test_ratio) - 1.0) > 1e-9:
        raise SplitError("train/validation/test ratios must sum to 1.0")
    if not items:
        raise SplitError("cannot split an empty dataset")

    grouped: dict[str, list[T]] = defaultdict(list)
    for item in items:
        grouped[label_getter(item)].append(item)

    rng = random.Random(seed)
    result: dict[str, list[T]] = {"train": [], "validation": [], "test": []}
    for label in sorted(grouped):
        group = list(grouped[label])
        rng.shuffle(group)
        count = len(group)
        train_end = int(round(count * train_ratio))
        validation_end = train_end + int(round(count * validation_ratio))
        if count >= 3:
            # Guarantee at least one example per non-empty split.
            train_end = max(1, min(train_end, count - 2))
            validation_end = max(train_end + 1, min(validation_end, count - 1))
        result["train"].extend(group[:train_end])
        result["validation"].extend(group[train_end:validation_end])
        result["test"].extend(group[validation_end:])

    for split_name in result:
        result[split_name].sort(key=lambda item: getattr(item, "sample_id", 0))
    return result


__all__ = ["SplitError", "stratified_split"]
