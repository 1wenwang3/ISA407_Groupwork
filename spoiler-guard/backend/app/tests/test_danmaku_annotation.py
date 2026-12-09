from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.danmaku_annotation import get_danmaku_annotation_service
from app.core.config import settings
from app.db.base import Base
from app.db.migrations import (
    ensure_danmaku_annotation_tables,
    rollback_danmaku_annotation_tables,
)
from app.db.session import get_db
from app.main import app
from app.models import (  # noqa: F401  (register ORM tables)
    DanmakuAiAnnotation,
    DanmakuAnnotationRun,
    DanmakuHumanReview,
    DanmakuSample,
    EpisodeMapping,
    Series,
    StoryEpisode,
    StoryEvent,
    StorySource,
)
from app.repositories.danmaku_annotation_repository import DanmakuAnnotationRepository
from app.schemas.danmaku_annotation import DanmakuReviewRequest
from app.services.danmaku_annotation_ai_client import (
    AnnotationBatchRequest,
    UnconfiguredDanmakuAnnotationClient,
)
from app.services.danmaku_annotation_service import (
    AnnotationEpisodeNotInScopeError,
    DanmakuAnnotationService,
    InvalidReviewRequestError,
)
from app.services.story_ai_client import AIClientError

SERIES_KEY = "unnatural_death_s1"
EP_ID = "204577"


@pytest.fixture()
def db(tmp_path) -> Iterator[tuple[Session, list[int], list[int]]]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'annotation_test.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session = testing_session()
    ep1_ids, ep2_ids = _prepare(session)
    try:
        yield session, ep1_ids, ep2_ids
    finally:
        session.close()
        engine.dispose()


def _prepare(db: Session) -> tuple[list[int], list[int]]:
    series = Series(series_key=SERIES_KEY, title="Unnatural Death")
    db.add(series)
    db.commit()
    db.refresh(series)

    source = StorySource(
        source_id="src_ep01",
        series_key=SERIES_KEY,
        title="EP01",
        content_sha256="a" * 64,
        encoding="utf-8",
        parser_version="1",
        raw_text="EP01 plot",
    )
    db.add(source)
    db.commit()
    db.refresh(source)

    episode = StoryEpisode(
        story_episode_id="story_ep01",
        source_id=source.id,
        series_key=SERIES_KEY,
        ep_no=1,
        raw_text="EP01 plot",
        content_sha256="b" * 64,
    )
    db.add(episode)
    db.commit()
    db.refresh(episode)

    events = [
        ("E0101", "killer_reveal", "凶手身份揭晓", ["凶手", "身份"]),
        ("E0102", "plot_twist", "案件出现反转", ["反转", "真相"]),
    ]
    for event_id, event_type, description, keywords in events:
        db.add(
            StoryEvent(
                event_id=event_id,
                story_episode_id=episode.id,
                series_key=SERIES_KEY,
                ep_no=1,
                event_description=description,
                characters=[],
                keywords=keywords,
                spoiler_type=event_type,
                extraction_source="manual",
                review_status="draft",
                time_status="unverified",
            )
        )
    db.add(
        EpisodeMapping(
            series_id=series.id,
            ep_no=1,
            ep_id=EP_ID,
            verified=True,
        )
    )
    db.commit()

    ep1_ids: list[int] = []
    ep1_texts = [
        "凶手就是那个医生吧",
        "这段剧情好紧张",
        "我猜后面会有反转",
        "这个镜头真好看",
        "完全看不懂在说什么",
    ]
    for index, text in enumerate(ep1_texts):
        sample = DanmakuSample(
            series_id=series.id,
            episode_id=episode.id,
            episode_no=1,
            ep_id=EP_ID,
            video_time_ms=1000 + index * 1000,
            text=text,
            normalized_text=text,
            mode=1,
            source_file="ep01.danmaku.xml",
            source_record_index=index,
            raw_attributes={},
            content_hash=f"hash1-{index}",
            source_key=f"source1-{index}",
            annotation_status="unlabeled",
        )
        db.add(sample)
        db.flush()
        ep1_ids.append(sample.id)

    ep2_ids: list[int] = []
    for index in range(2):
        sample = DanmakuSample(
            series_id=series.id,
            episode_no=2,
            video_time_ms=index * 1000,
            text=f"第二集弹幕 {index}",
            normalized_text=f"第二集弹幕 {index}",
            mode=1,
            source_file="ep02.danmaku.xml",
            source_record_index=index,
            raw_attributes={},
            content_hash=f"hash2-{index}",
            source_key=f"source2-{index}",
            annotation_status="unlabeled",
        )
        db.add(sample)
        db.flush()
        ep2_ids.append(sample.id)

    db.commit()
    return ep1_ids, ep2_ids


def _default_item(item, event_ids: set[str]) -> dict[str, object]:
    text = item.text
    if "凶手" in text:
        return {
            "sample_id": item.sample_id,
            "label": "spoiler",
            "spoiler_type": "killer_reveal",
            "matched_event_id": "E0101",
            "confidence": 0.9,
            "reasoning": "弹幕直接点出凶手身份。",
            "evidence": text,
        }
    if "猜" in text or "反转" in text:
        return {
            "sample_id": item.sample_id,
            "label": "uncertain",
            "spoiler_type": None,
            "matched_event_id": None,
            "confidence": 0.3,
            "reasoning": "只是猜测，不能确认是否剧透。",
            "evidence": text,
        }
    return {
        "sample_id": item.sample_id,
        "label": "non_spoiler",
        "spoiler_type": None,
        "matched_event_id": None,
        "confidence": 0.95,
        "reasoning": "普通观看感受，没有剧情信息。",
        "evidence": text,
    }


class FakeClient:
    name = "fake"
    model_name = "fake-model"

    def __init__(
        self,
        *,
        fail_sample_ids: set[int] | None = None,
        raise_times: int = 0,
    ) -> None:
        self.fail_sample_ids = fail_sample_ids or set()
        self.raise_times = raise_times
        self.calls = 0

    def annotate_batch(self, request: AnnotationBatchRequest) -> str:
        self.calls += 1
        if self.calls <= self.raise_times:
            raise AIClientError("simulated upstream failure")
        event_ids = {event.event_id for event in request.events}
        items = [
            _default_item(item, event_ids)
            for item in request.items
            if item.sample_id not in self.fail_sample_ids
        ]
        return json.dumps({"items": items}, ensure_ascii=False)


def _service(client: FakeClient | None = None) -> DanmakuAnnotationService:
    return DanmakuAnnotationService(
        repository=DanmakuAnnotationRepository(),
        client=client or FakeClient(),
        sleep_fn=lambda _seconds: None,
    )


def _run(
    db: Session,
    client: FakeClient | None = None,
    *,
    limit: int | None = None,
    batch_size: int | None = 2,
):
    return _service(client).run_preannotation(
        db,
        series_key=SERIES_KEY,
        episode_no=1,
        limit=limit,
        batch_size=batch_size,
    )


def test_run_stores_ai_annotations_and_leaves_raw_rows_unchanged(db):
    session, ep1_ids, ep2_ids = db
    before = {
        sample.id: (
            sample.text,
            sample.video_time_ms,
            sample.content_hash,
            sample.label,
            sample.annotation_status,
        )
        for sample in (
            session.get(DanmakuSample, sample_id) for sample_id in ep1_ids + ep2_ids
        )
    }

    run = _run(session)

    assert run.status == "completed"
    assert run.succeeded_samples == 5
    assert run.failed_samples == 0
    assert run.deferred_samples == 0
    assert run.batch_count == 3
    assert run.model_name == "fake-model"
    assert run.prompt_version

    annotations = session.scalars(select(DanmakuAiAnnotation)).all()
    assert len(annotations) == 5
    assert {row.danmaku_sample_id for row in annotations} == set(ep1_ids)
    assert all(row.review_status == "pending" for row in annotations)
    assert all(row.raw_response for row in annotations)

    for sample_id, expected in before.items():
        sample = session.get(DanmakuSample, sample_id)
        assert (
            sample.text,
            sample.video_time_ms,
            sample.content_hash,
            sample.label,
            sample.annotation_status,
        ) == expected
    assert session.scalars(select(DanmakuHumanReview)).all() == []
    for sample_id in ep2_ids:
        assert session.get(DanmakuSample, sample_id).label is None


def test_rerun_is_idempotent_and_skips_successful_rows(db):
    session, _ep1_ids, _ep2_ids = db
    first = _run(session)
    second = _run(session)

    assert first.succeeded_samples == 5
    assert second.total_samples == 0
    assert second.succeeded_samples == 0
    assert second.skipped_samples == 5
    assert session.scalar(select(func.count(DanmakuAiAnnotation.id))) == 5


def test_interrupted_run_resumes_only_missing_rows(db):
    session, ep1_ids, _ep2_ids = db
    partial = _run(session, FakeClient(fail_sample_ids={ep1_ids[1]}))
    assert partial.succeeded_samples == 4
    assert partial.deferred_samples == 1

    resumed = _run(session)
    assert resumed.succeeded_samples == 1
    assert resumed.skipped_samples == 4
    assert session.scalar(select(func.count(DanmakuAiAnnotation.id))) == 5


def test_client_failure_leaves_rows_pending_then_resume_works(db, monkeypatch):
    monkeypatch.setattr(settings, "danmaku_annotation_max_attempts", 1)
    session, _ep1_ids, _ep2_ids = db
    failed = _run(session, FakeClient(raise_times=1))

    assert failed.status == "failed"
    assert failed.succeeded_samples == 0
    assert failed.failed_samples == 2
    assert session.scalar(select(func.count(DanmakuAiAnnotation.id))) == 0

    resumed = _run(session)
    assert resumed.status == "completed"
    assert resumed.succeeded_samples == 5
    assert session.scalar(select(func.count(DanmakuAiAnnotation.id))) == 5


def test_unconfigured_client_records_failed_run_without_writing(db, monkeypatch):
    monkeypatch.setattr(settings, "danmaku_annotation_max_attempts", 1)
    session, _ep1_ids, _ep2_ids = db
    service = DanmakuAnnotationService(
        repository=DanmakuAnnotationRepository(),
        client=UnconfiguredDanmakuAnnotationClient(),
        sleep_fn=lambda _seconds: None,
    )
    run = service.run_preannotation(session, series_key=SERIES_KEY, episode_no=1)

    assert run.status == "failed"
    assert "not configured" in (run.error_message or "")
    assert session.scalar(select(func.count(DanmakuAiAnnotation.id))) == 0
    assert session.scalar(select(func.count(DanmakuAnnotationRun.id))) == 1


def test_invalid_event_link_is_rejected_but_other_rows_are_stored(db):
    session, ep1_ids, _ep2_ids = db

    class BadEventClient(FakeClient):
        def annotate_batch(self, request: AnnotationBatchRequest) -> str:
            items = []
            for item in request.items:
                payload = _default_item(item, {"E0101"})
                if item.sample_id == ep1_ids[0]:
                    payload["matched_event_id"] = "E9999"
                items.append(payload)
            return json.dumps({"items": items}, ensure_ascii=False)

    run = _run(session, BadEventClient())
    assert run.failed_samples == 1
    assert run.succeeded_samples == 4
    assert session.scalar(select(func.count(DanmakuAiAnnotation.id))) == 4
    assert (
        session.scalar(
            select(DanmakuAiAnnotation.id).where(
                DanmakuAiAnnotation.danmaku_sample_id == ep1_ids[0]
            )
        )
        is None
    )


def test_confirm_review_persists_and_ai_row_is_immutable(db):
    session, ep1_ids, _ep2_ids = db
    _run(session)
    sample_id = ep1_ids[0]
    annotation = session.scalar(
        select(DanmakuAiAnnotation).where(
            DanmakuAiAnnotation.danmaku_sample_id == sample_id
        )
    )
    ai_snapshot = (
        annotation.id,
        annotation.label,
        annotation.spoiler_type,
        annotation.matched_event_id,
        annotation.confidence,
        annotation.raw_response,
    )

    response = _service().review(
        session,
        sample_id=sample_id,
        request=DanmakuReviewRequest(action="confirm", reviewer="reviewer_a"),
    )

    assert response.ai_unchanged is True
    assert response.human_review.review_action == "accepted"
    assert response.human_review.review_status == "confirmed"
    assert response.human_review.label == "spoiler"
    assert response.human_review.matched_event_id == "E0101"
    session.refresh(annotation)
    assert (
        annotation.id,
        annotation.label,
        annotation.spoiler_type,
        annotation.matched_event_id,
        annotation.confidence,
        annotation.raw_response,
    ) == ai_snapshot
    assert annotation.review_status == "confirmed"
    assert session.get(DanmakuSample, sample_id).label is None


def test_modify_and_needs_review_decisions_persist(db):
    session, ep1_ids, _ep2_ids = db
    _run(session)
    sample_id = ep1_ids[1]

    modified = _service().review(
        session,
        sample_id=sample_id,
        request=DanmakuReviewRequest(
            action="modify",
            label="spoiler",
            spoiler_type="plot_twist",
            matched_event_id="E0102",
            reviewer="reviewer_b",
            note="人工确认是反转剧透",
        ),
    )
    assert modified.human_review.review_action == "modified"
    assert modified.human_review.review_status == "confirmed"
    assert modified.human_review.matched_event_id == "E0102"
    assert modified.human_review.review_note == "人工确认是反转剧透"

    needs = _service().review(
        session,
        sample_id=ep1_ids[2],
        request=DanmakuReviewRequest(action="needs_review", reviewer="reviewer_c"),
    )
    assert needs.human_review.review_status == "needs_review"
    assert needs.human_review.label == "uncertain"
    assert needs.human_review.matched_event_id is None

    assert session.get(DanmakuSample, sample_id).label is None


def test_invalid_review_event_link_raises(db):
    session, ep1_ids, _ep2_ids = db
    _run(session)
    with pytest.raises(InvalidReviewRequestError):
        _service().review(
            session,
            sample_id=ep1_ids[0],
            request=DanmakuReviewRequest(
                action="modify",
                label="spoiler",
                matched_event_id="E9999",
                reviewer="reviewer_a",
            ),
        )


def test_listing_filters_and_priority_order(db):
    session, ep1_ids, _ep2_ids = db
    _run(session)

    uncertain = _service().list_annotations(
        session,
        series_key=SERIES_KEY,
        episode_no=1,
        label="uncertain",
        min_confidence=None,
        max_confidence=None,
        review_status=None,
        priority_only=False,
        limit=10,
        offset=0,
    )
    assert uncertain.total == 1
    assert uncertain.items[0].sample_id == ep1_ids[2]

    low = _service().list_annotations(
        session,
        series_key=SERIES_KEY,
        episode_no=1,
        label=None,
        min_confidence=None,
        max_confidence=0.5,
        review_status=None,
        priority_only=False,
        limit=10,
        offset=0,
    )
    assert low.total == 1

    priority = _service().list_annotations(
        session,
        series_key=SERIES_KEY,
        episode_no=1,
        label=None,
        min_confidence=None,
        max_confidence=None,
        review_status=None,
        priority_only=True,
        limit=10,
        offset=0,
    )
    assert priority.total == 1
    assert priority.items[0].ai.label == "uncertain"


def test_other_episodes_are_not_processed(db):
    session, _ep1_ids, ep2_ids = db
    _run(session)
    assert session.scalar(select(func.count(DanmakuAiAnnotation.id))) == 5
    for sample_id in ep2_ids:
        assert (
            session.scalar(
                select(DanmakuAiAnnotation.id).where(
                    DanmakuAiAnnotation.danmaku_sample_id == sample_id
                )
            )
            is None
        )
    with pytest.raises(AnnotationEpisodeNotInScopeError):
        _service().run_preannotation(session, series_key=SERIES_KEY, episode_no=2)


@pytest.fixture()
def api_client(tmp_path, monkeypatch) -> Iterator[tuple[TestClient, sessionmaker]]:
    token = "annotation_token_" + ("x" * 40)
    token_path = tmp_path / ".local_service_token"
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_path))

    engine = create_engine(
        f"sqlite:///{tmp_path / 'annotation_api_test.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    with testing_session() as setup_db:
        _prepare(setup_db)

    def override_get_db() -> Iterator[Session]:
        session = testing_session()
        try:
            yield session
        finally:
            session.close()

    def override_service() -> DanmakuAnnotationService:
        return _service()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_danmaku_annotation_service] = override_service
    client = TestClient(app)
    client.headers["X-Local-Token"] = token
    try:
        yield client, testing_session
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_api_run_list_and_review(api_client):
    client, testing_session = api_client

    run_response = client.post(
        "/api/v1/danmaku/annotations/run",
        json={"series_key": SERIES_KEY, "episode_no": 1, "batch_size": 2},
    )
    assert run_response.status_code == 200
    assert run_response.json()["succeeded_samples"] == 5

    list_response = client.get(
        "/api/v1/danmaku/annotations",
        params={"series_key": SERIES_KEY, "episode_no": 1},
    )
    assert list_response.status_code == 200
    body = list_response.json()
    assert body["total"] == 5
    sample_id = body["items"][0]["sample_id"]

    stats_response = client.get(
        "/api/v1/danmaku/annotations/stats",
        params={"series_key": SERIES_KEY, "episode_no": 1},
    )
    assert stats_response.status_code == 200
    assert stats_response.json()["annotated_samples"] == 5

    review_response = client.post(
        f"/api/v1/danmaku/annotations/{sample_id}/review",
        json={"action": "confirm", "reviewer": "api_reviewer"},
    )
    assert review_response.status_code == 200
    assert review_response.json()["human_review"]["review_status"] == "confirmed"
    assert review_response.json()["ai_unchanged"] is True

    detail = client.get(f"/api/v1/danmaku/annotations/{sample_id}")
    assert detail.status_code == 200
    assert detail.json()["human_review"]["reviewer"] == "api_reviewer"

    with testing_session() as check_db:
        assert check_db.scalar(select(func.count(DanmakuHumanReview.id))) == 1


def test_api_requires_token(api_client):
    client, _testing_session = api_client
    client.headers.pop("X-Local-Token")
    response = client.get(
        "/api/v1/danmaku/annotations",
        params={"series_key": SERIES_KEY, "episode_no": 1},
    )
    assert response.status_code == 401


def test_annotation_migration_helpers_are_additive_and_reversible(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'migration_test.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)

    rollback = rollback_danmaku_annotation_tables(engine)
    assert set(rollback["dropped_tables"]) == {
        "danmaku_human_reviews",
        "danmaku_ai_annotations",
        "danmaku_annotation_runs",
    }
    tables_after_rollback = set(inspect(engine).get_table_names())
    assert "danmaku_samples" in tables_after_rollback
    assert "story_events" in tables_after_rollback
    assert not any(name in tables_after_rollback for name in rollback["dropped_tables"])

    created = ensure_danmaku_annotation_tables(engine)
    assert set(created["created_tables"]) == set(rollback["dropped_tables"])
    again = ensure_danmaku_annotation_tables(engine)
    assert again == {"changed": False, "created_tables": []}
    engine.dispose()
