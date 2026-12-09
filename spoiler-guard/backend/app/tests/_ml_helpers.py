"""Shared helpers for the ML test modules (not collected as tests)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.ml.constants import BINARY_LABELS, MLTask, labels_for_task
from app.ml.data.dataset import DatasetBundle, DatasetSummary, LabeledSample
from app.models import (  # noqa: F401  (register ORM tables)
    DanmakuAiAnnotation,
    DanmakuHumanReview,
    DanmakuSample,
    EpisodeMapping,
    Series,
    StoryEpisode,
    StoryEvent,
    StorySource,
)

SERIES_KEY = "unnatural_death_s1"
EP1_ID = "204577"
EP2_ID = "204579"


def open_test_db(tmp_path: Path) -> tuple[Session, object]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'ml_test.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    return factory(), engine


def make_series(session: Session) -> Series:
    series = Series(series_key=SERIES_KEY, title="Unnatural Death")
    session.add(series)
    session.commit()
    session.refresh(series)
    return series


def make_sample(
    session: Session,
    series: Series,
    *,
    text: str,
    episode_no: int = 1,
    index: int = 0,
    ep_id: str | None = None,
) -> DanmakuSample:
    sample = DanmakuSample(
        series_id=series.id,
        episode_no=episode_no,
        ep_id=ep_id,
        video_time_ms=index * 1000,
        text=text,
        normalized_text=text,
        mode=1,
        source_file=f"ep{episode_no:02d}.xml",
        source_record_index=index,
        raw_attributes={},
        content_hash=f"hash-{episode_no}-{index}",
        source_key=f"source-{episode_no}-{index}",
        annotation_status="unlabeled",
    )
    session.add(sample)
    session.commit()
    session.refresh(sample)
    return sample


def make_review(
    session: Session,
    sample: DanmakuSample,
    *,
    label: str,
    review_status: str = "confirmed",
    spoiler_type: str | None = None,
    review_action: str | None = None,
    reviewer: str = "tester",
) -> DanmakuHumanReview:
    if review_action is None:
        review_action = "uncertain" if label == "uncertain" else "modified"
    review = DanmakuHumanReview(
        danmaku_sample_id=sample.id,
        ai_annotation_id=None,
        series_id=sample.series_id,
        episode_no=sample.episode_no,
        ep_id=sample.ep_id,
        label=label,
        spoiler_type=spoiler_type,
        matched_event_id=None,
        review_status=review_status,
        review_action=review_action,
        reviewer=reviewer,
        review_note=None,
    )
    session.add(review)
    session.commit()
    session.refresh(review)
    return review


def make_fake_ai(
    session: Session,
    sample: DanmakuSample,
    *,
    label: str,
) -> DanmakuAiAnnotation:
    row = DanmakuAiAnnotation(
        danmaku_sample_id=sample.id,
        series_id=sample.series_id,
        episode_no=sample.episode_no,
        ep_id=sample.ep_id,
        label=label,
        confidence=0.99,
        reasoning="fake verification output",
        evidence="fake",
        review_status="pending",
        ai_provider="verify-fake",
        model_name="verify-fake-model",
        prompt_version="danmaku-preannotation-v1",
        prompt_sha256="c" * 64,
        batch_id="fake-batch",
        raw_response="{}",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def make_bundle(
    task: MLTask,
    pairs: list[tuple[str, str]],
    *,
    label_space: list[str] | None = None,
    data_version: str = "test-data-version",
) -> DatasetBundle:
    space = label_space or list(labels_for_task(task))
    samples: list[LabeledSample] = []
    for index, (text, label) in enumerate(pairs):
        samples.append(
            LabeledSample(
                sample_id=index + 1,
                human_review_id=index + 1,
                series_id=1,
                series_key=SERIES_KEY,
                episode_no=1,
                ep_id=EP1_ID,
                text=text,
                normalized_text=text,
                label=label,
                label_index=space.index(label),
                spoiler_type=label if task is MLTask.MULTICLASS else None,
                review_status="confirmed",
                review_action="modified",
                human_review_ai_annotation_id=None,
            )
        )
    summary = DatasetSummary(
        task=task.value,
        series_key=SERIES_KEY,
        episode_numbers=[1],
        require_confirmed=True,
        rows_scanned=len(samples),
        accepted=len(samples),
        label_counts={label: sum(1 for _, item in pairs if item == label) for label in space},
        data_version=data_version,
    )
    return DatasetBundle(
        task=task,
        samples=samples,
        label_space=list(BINARY_LABELS) if task is MLTask.BINARY else space,
        summary=summary,
    )


def binary_training_pairs() -> list[tuple[str, str]]:
    spoiler_texts = [
        "凶手就是那个医生",
        "医生其实就是凶手",
        "真相揭晓了原来是医生",
        "案件真相终于揭晓",
        "他就是幕后真凶",
        "死者其实没有死",
    ]
    non_spoiler_texts = [
        "今天天气真好",
        "这段画面拍得很美",
        "好喜欢这个角色",
        "配乐真的很好听",
        "我还没看懂",
        "这个镜头有点晃",
    ]
    return [(text, "spoiler") for text in spoiler_texts] + [
        (text, "non_spoiler") for text in non_spoiler_texts
    ]
