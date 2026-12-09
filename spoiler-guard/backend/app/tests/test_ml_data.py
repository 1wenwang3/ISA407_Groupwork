from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ml.constants import MULTICLASS_LABELS, MLTask
from app.ml.data.reader import (
    DatasetNotReadyError,
    DatasetQuery,
    HumanReviewDatasetReader,
)
from app.models import DanmakuHumanReview, DanmakuSample
from app.tests._ml_helpers import (
    EP1_ID,
    EP2_ID,
    make_fake_ai,
    make_review,
    make_sample,
    make_series,
    open_test_db,
)


@pytest.fixture()
def review_db(tmp_path) -> Iterator[Session]:
    session, engine = open_test_db(tmp_path)
    try:
        series = make_series(session)
        texts = [
            ("凶手其实就是那个医生", 1, EP1_ID),
            ("这段剧情真的很紧张", 1, EP1_ID),
            ("我猜后面会有反转", 1, EP1_ID),
            ("医生一定有问题", 1, EP1_ID),
            ("这个镜头真好看", 1, EP1_ID),
            ("完全看不懂在说什么", 1, EP1_ID),
            ("!!!", 1, EP1_ID),
            ("结局一定是这样的", 1, EP1_ID),
            ("第二集凶手到底是谁", 2, EP2_ID),
            ("第二集真的很好看", 2, EP2_ID),
        ]
        samples = [
            make_sample(
                session,
                series,
                text=text,
                episode_no=episode_no,
                index=index,
                ep_id=ep_id,
            )
            for index, (text, episode_no, ep_id) in enumerate(texts)
        ]
        # Human decisions are the only label source.
        make_review(session, samples[0], label="spoiler")
        make_review(session, samples[1], label="non_spoiler")
        make_review(
            session,
            samples[2],
            label="uncertain",
            review_status="needs_review",
        )
        make_review(
            session,
            samples[3],
            label="spoiler",
            spoiler_type="killer_reveal",
        )
        make_review(session, samples[4], label="non_spoiler")
        make_review(
            session,
            samples[5],
            label="non_spoiler",
            review_status="needs_review",
        )
        make_review(session, samples[6], label="non_spoiler")
        make_review(
            session,
            samples[7],
            label="spoiler",
            spoiler_type="plot_twist",
            review_status="needs_review",
        )
        make_review(
            session,
            samples[8],
            label="spoiler",
            spoiler_type="identity_reveal",
        )
        make_review(session, samples[9], label="non_spoiler")

        # Contradictory Fake AI output must not influence the dataset.
        make_fake_ai(session, samples[1], label="spoiler")
        make_fake_ai(session, samples[0], label="non_spoiler")
        yield session
    finally:
        session.close()
        engine.dispose()


def test_binary_reader_uses_only_confirmed_human_labels(review_db: Session):
    bundle = HumanReviewDatasetReader().read(review_db, DatasetQuery(task=MLTask.BINARY))

    assert bundle.summary.rows_scanned == 10
    assert bundle.summary.accepted == 6
    assert bundle.summary.excluded == {
        "no_meaningful_content": 1,
        "uncertain": 1,
        "unconfirmed": 2,
    }
    labels_by_text = {sample.text: sample.label for sample in bundle.samples}
    # Fake AI said the opposite for these two rows.
    assert labels_by_text["这段剧情真的很紧张"] == "non_spoiler"
    assert labels_by_text["凶手其实就是那个医生"] == "spoiler"
    assert bundle.label_space == ["non_spoiler", "spoiler"]
    assert bundle.summary.ai_annotation_rows_read == 0
    assert bundle.summary.fake_ai_rows_read == 0
    assert bundle.summary.raw_sample_label_column_read == 0


def test_multiclass_reader_requires_reliable_spoiler_type(review_db: Session):
    bundle = HumanReviewDatasetReader().read(
        review_db, DatasetQuery(task=MLTask.MULTICLASS)
    )

    assert bundle.summary.accepted == 2
    assert bundle.summary.excluded == {
        "missing_spoiler_type": 1,
        "not_spoiler": 5,
        "uncertain": 1,
        "unconfirmed": 1,
    }
    assert {sample.label for sample in bundle.samples} == {
        "killer_reveal",
        "identity_reveal",
    }
    assert bundle.label_space == list(MULTICLASS_LABELS)
    assert len(bundle.label_space) == 8
    # No label is synthesized for the untyped spoiler row.
    assert "plot_twist" not in {sample.label for sample in bundle.samples}


def test_episode_filter_and_unconfirmed_opt_in(review_db: Session):
    reader = HumanReviewDatasetReader()
    ep2 = reader.read(
        review_db,
        DatasetQuery(task=MLTask.BINARY, episode_numbers=(2,)),
    )
    assert [sample.text for sample in ep2.samples] == [
        "第二集凶手到底是谁",
        "第二集真的很好看",
    ]
    assert all(sample.episode_no == 2 for sample in ep2.samples)

    inclusive = reader.read(
        review_db,
        DatasetQuery(task=MLTask.BINARY, require_confirmed=False),
    )
    assert inclusive.summary.accepted == 8
    assert "unconfirmed" not in inclusive.summary.excluded


def test_data_version_is_deterministic_and_tracks_label_changes(review_db: Session):
    reader = HumanReviewDatasetReader()
    first = reader.read(review_db, DatasetQuery(task=MLTask.BINARY))
    second = reader.read(review_db, DatasetQuery(task=MLTask.BINARY))
    assert first.summary.data_version == second.summary.data_version
    assert len(first.summary.data_version) == 64

    review = review_db.scalar(
        select(DanmakuHumanReview).order_by(DanmakuHumanReview.id).limit(1)
    )
    assert review is not None
    review.label = "non_spoiler" if review.label == "spoiler" else "spoiler"
    review_db.commit()
    third = reader.read(review_db, DatasetQuery(task=MLTask.BINARY))
    assert third.summary.data_version != first.summary.data_version


def test_reader_does_not_write_database(review_db: Session):
    sample_count = review_db.scalar(select(func.count(DanmakuSample.id)))
    review_count = review_db.scalar(select(func.count(DanmakuHumanReview.id)))
    sample_label_count = review_db.scalar(
        select(func.count(DanmakuSample.id)).where(DanmakuSample.label.is_not(None))
    )

    HumanReviewDatasetReader().read(review_db, DatasetQuery(task=MLTask.BINARY))

    assert review_db.scalar(select(func.count(DanmakuSample.id))) == sample_count
    assert review_db.scalar(select(func.count(DanmakuHumanReview.id))) == review_count
    assert (
        review_db.scalar(
            select(func.count(DanmakuSample.id)).where(DanmakuSample.label.is_not(None))
        )
        == sample_label_count
    )
    assert not review_db.new and not review_db.dirty and not review_db.deleted


def test_empty_task_reports_actionable_error(review_db: Session):
    reader = HumanReviewDatasetReader()
    empty = reader.read(
        review_db,
        DatasetQuery(task=MLTask.BINARY, episode_numbers=(99,)),
    )
    assert empty.is_empty
    with pytest.raises(DatasetNotReadyError) as excinfo:
        reader.read_or_raise(
            review_db,
            DatasetQuery(task=MLTask.BINARY, episode_numbers=(99,)),
        )
    assert "no usable binary samples" in str(excinfo.value)
