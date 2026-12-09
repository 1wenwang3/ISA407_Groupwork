from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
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
from app.repositories.danmaku_annotation_repository import DanmakuAnnotationRepository
from app.schemas.danmaku_workbench import (
    DanmakuBulkAnnotationRequest,
    DanmakuManualAnnotationRequest,
)
from app.services.danmaku_workbench_service import (
    DanmakuWorkbenchService,
    InvalidManualAnnotationError,
    WorkbenchEpisodeNotInScopeError,
    WorkbenchSampleNotFoundError,
)

SERIES_KEY = "unnatural_death_s1"
EP_ID = "204577"
EP2_ID = "204579"
EP2_SAMPLE_COUNT = 105  # more than one default page of 100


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

    for event_id, event_type, description in (
        ("E0101", "killer_reveal", "凶手身份揭晓"),
        ("E0102", "plot_twist", "案件出现反转"),
    ):
        db.add(
            StoryEvent(
                event_id=event_id,
                story_episode_id=episode.id,
                series_key=SERIES_KEY,
                ep_no=1,
                event_description=description,
                characters=[],
                keywords=[],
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
    for index, text in enumerate(
        [
            "凶手就是那个医生吧",
            "这段剧情好紧张",
            "我猜后面会有反转",
            "这个镜头真好看",
            "完全看不懂在说什么",
        ]
    ):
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
    for index in range(EP2_SAMPLE_COUNT):
        sample = DanmakuSample(
            series_id=series.id,
            episode_no=2,
            ep_id=EP2_ID,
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


@pytest.fixture()
def workbench_db(tmp_path) -> Iterator[tuple[Session, list[int], list[int]]]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'workbench_test.db'}",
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


def _service() -> DanmakuWorkbenchService:
    return DanmakuWorkbenchService(repository=DanmakuAnnotationRepository())


def _list(
    service: DanmakuWorkbenchService,
    db: Session,
    *,
    episode_no: int = 1,
    status: str = "all",
    label: str | None = None,
    sort: str = "video_time_asc",
    limit: int = 50,
    offset: int = 0,
):
    return service.list_items(
        db,
        series_key=SERIES_KEY,
        episode_no=episode_no,
        status=status,
        label=label,
        sort=sort,
        limit=limit,
        offset=offset,
    )


def _save(
    service: DanmakuWorkbenchService,
    db: Session,
    sample_id: int,
    *,
    episode_no: int = 1,
    **overrides,
):
    payload = {
        "label": "non_spoiler",
        "reviewer": "reviewer_a",
    }
    payload.update(overrides)
    return service.save_annotation(
        db,
        sample_id=sample_id,
        request=DanmakuManualAnnotationRequest(**payload),
        series_key=SERIES_KEY,
        episode_no=episode_no,
    )


def test_workbench_lists_ep01_only_and_never_exposes_ai(workbench_db):
    session, ep1_ids, ep2_ids = workbench_db
    response = _list(_service(), session, status="all")

    assert response.total == 5
    assert [item.sample_id for item in response.items] == sorted(ep1_ids)
    assert not (set(ep2_ids) & {item.sample_id for item in response.items})
    assert all("ai" not in item.model_dump() for item in response.items)
    assert all(item.workbench_status == "unannotated" for item in response.items)
    assert all(item.human_review is None for item in response.items)


def test_manual_save_and_modify_keep_ai_and_raw_sample_unchanged(workbench_db):
    session, ep1_ids, _ep2_ids = workbench_db
    sample_id = ep1_ids[0]
    sample = session.get(DanmakuSample, sample_id)
    sample_snapshot = (
        sample.text,
        sample.video_time_ms,
        sample.content_hash,
        sample.label,
        sample.annotation_status,
    )
    ai = DanmakuAiAnnotation(
        danmaku_sample_id=sample_id,
        series_id=sample.series_id,
        episode_no=1,
        ep_id=EP_ID,
        label="non_spoiler",
        confidence=0.99,
        reasoning="fake verification output",
        evidence="fake",
        review_status="pending",
        ai_provider="verify-fake",
        model_name="verify-fake-model",
        prompt_version="danmaku-preannotation-v1",
        prompt_sha256="c" * 64,
        batch_id="fake-batch",
        raw_response=json.dumps({"sample_id": sample_id, "label": "non_spoiler"}),
    )
    session.add(ai)
    session.commit()
    session.refresh(ai)
    ai_snapshot = (ai.label, ai.confidence, ai.raw_response, ai.review_status)

    first = _save(
        _service(),
        session,
        sample_id,
        label="spoiler",
        spoiler_type="killer_reveal",
        matched_event_id="E0101",
        reasoning="直接说出凶手身份",
        reviewer="human_a",
    )
    review = first.item.human_review
    assert review is not None
    assert review.label == "spoiler"
    assert review.spoiler_type == "killer_reveal"
    assert review.matched_event_id == "E0101"
    assert review.review_status == "confirmed"
    assert review.review_action == "modified"
    assert review.reviewer == "human_a"
    assert review.review_note == "直接说出凶手身份"
    assert review.ai_annotation_id is None
    assert first.item.workbench_status == "confirmed"

    second = _save(
        _service(),
        session,
        sample_id,
        label="non_spoiler",
        reasoning="只是普通感受",
        reviewer="human_b",
    )
    assert session.scalar(select(func.count(DanmakuHumanReview.id))) == 1
    assert second.item.human_review.label == "non_spoiler"
    assert second.item.human_review.spoiler_type is None
    assert second.item.human_review.matched_event_id is None
    assert second.item.human_review.reviewer == "human_b"
    assert second.item.human_review.reviewed_at >= review.reviewed_at

    session.refresh(sample)
    assert (
        sample.text,
        sample.video_time_ms,
        sample.content_hash,
        sample.label,
        sample.annotation_status,
    ) == sample_snapshot
    session.refresh(ai)
    assert (ai.label, ai.confidence, ai.raw_response, ai.review_status) == ai_snapshot


def test_uncertain_status_and_validation(workbench_db):
    session, ep1_ids, _ep2_ids = workbench_db
    response = _save(
        _service(),
        session,
        ep1_ids[2],
        label="uncertain",
        reasoning="无法判断",
    )
    assert response.item.human_review.review_status == "needs_review"
    assert response.item.human_review.review_action == "uncertain"
    assert response.item.workbench_status == "needs_review"

    with pytest.raises(InvalidManualAnnotationError):
        _save(
            _service(),
            session,
            ep1_ids[0],
            label="spoiler",
            matched_event_id="E9999",
        )
    with pytest.raises(ValidationError):
        _save(
            _service(),
            session,
            ep1_ids[0],
            label="non_spoiler",
            spoiler_type="plot_twist",
        )
    with pytest.raises(WorkbenchSampleNotFoundError):
        _save(_service(), session, 999999)
    with pytest.raises(WorkbenchEpisodeNotInScopeError):
        _service().list_items(
            session,
            series_key=SERIES_KEY,
            episode_no=3,
            status="all",
            label=None,
            sort="video_time_asc",
            limit=50,
            offset=0,
        )


def test_stats_filters_and_time_sort(workbench_db):
    session, ep1_ids, _ep2_ids = workbench_db
    service = _service()
    _save(service, session, ep1_ids[0], label="spoiler", spoiler_type="plot_twist")
    _save(service, session, ep1_ids[1], label="non_spoiler")
    _save(service, session, ep1_ids[3], label="uncertain")

    stats = service.get_stats(session, series_key=SERIES_KEY, episode_no=1)
    assert stats.total_samples == 5
    assert stats.annotated_samples == 3
    assert stats.unannotated_samples == 2
    assert stats.spoiler == 1
    assert stats.non_spoiler == 1
    assert stats.uncertain == 1
    assert stats.confirmed == 2
    assert stats.needs_review == 1
    assert stats.completion_percent == 60.0

    unannotated = _list(service, session, status="unannotated")
    assert unannotated.total == 2
    assert {item.sample_id for item in unannotated.items} == {ep1_ids[2], ep1_ids[4]}

    spoilers = _list(service, session, status="all", label="spoiler")
    assert spoilers.total == 1
    assert spoilers.items[0].sample_id == ep1_ids[0]

    descending = _list(service, session, status="all", sort="video_time_desc")
    assert descending.items[0].video_time_ms > descending.items[-1].video_time_ms


def test_pagination_and_locate(workbench_db):
    session, ep1_ids, _ep2_ids = workbench_db
    service = _service()
    first_page = _list(service, session, limit=2, offset=0)
    second_page = _list(service, session, limit=2, offset=2)
    last_page = _list(service, session, limit=2, offset=4)

    assert first_page.total == 5
    assert len(first_page.items) == 2
    assert len(second_page.items) == 2
    assert len(last_page.items) == 1
    assert {item.sample_id for item in first_page.items}.isdisjoint(
        {item.sample_id for item in second_page.items}
    )

    target = ep1_ids[3]
    located = service.locate(
        session,
        sample_id=target,
        series_key=SERIES_KEY,
        episode_no=1,
        status="all",
        label=None,
        sort="video_time_asc",
        limit=2,
    )
    assert located.found is True
    assert located.position == 3
    assert located.offset == 2


def test_bulk_annotation_and_episode_isolation(workbench_db):
    session, ep1_ids, ep2_ids = workbench_db
    service = _service()
    updated, stats = service.bulk_annotate(
        session,
        request=DanmakuBulkAnnotationRequest(
            sample_ids=[ep1_ids[0], ep1_ids[1], ep1_ids[0]],
            label="non_spoiler",
            reviewer="bulk_reviewer",
        ),
        series_key=SERIES_KEY,
        episode_no=1,
    )
    assert updated == 2
    assert stats.annotated_samples == 2

    with pytest.raises(InvalidManualAnnotationError):
        service.bulk_annotate(
            session,
            request=DanmakuBulkAnnotationRequest(
                sample_ids=[ep2_ids[0]],
                label="non_spoiler",
                reviewer="bulk_reviewer",
            ),
            series_key=SERIES_KEY,
            episode_no=1,
        )
    assert session.scalar(select(func.count(DanmakuHumanReview.id))) == 2


def test_ep02_annotations_do_not_touch_ep01(workbench_db):
    session, ep1_ids, ep2_ids = workbench_db
    service = _service()

    existing = _save(
        service,
        session,
        ep1_ids[0],
        label="spoiler",
        spoiler_type="plot_twist",
        reasoning="EP01 已完成标注",
        reviewer="ep01_reviewer",
    )
    assert existing.item.human_review.reviewer == "ep01_reviewer"
    ep1_review = session.scalar(
        select(DanmakuHumanReview).where(
            DanmakuHumanReview.danmaku_sample_id == ep1_ids[0]
        )
    )
    ep1_review_snapshot = (
        ep1_review.label,
        ep1_review.spoiler_type,
        ep1_review.review_status,
        ep1_review.review_action,
        ep1_review.reviewer,
        ep1_review.review_note,
        ep1_review.reviewed_at,
    )
    ep1_sample = session.get(DanmakuSample, ep1_ids[0])
    ep1_sample_snapshot = (
        ep1_sample.text,
        ep1_sample.video_time_ms,
        ep1_sample.content_hash,
        ep1_sample.label,
        ep1_sample.annotation_status,
    )

    saved = _save(
        service,
        session,
        ep2_ids[0],
        episode_no=2,
        label="non_spoiler",
        reasoning="EP02 标注",
        reviewer="ep02_reviewer",
    )
    assert saved.item.ep_id == EP2_ID
    assert saved.item.human_review.reviewer == "ep02_reviewer"

    ep1_stats = service.get_stats(session, series_key=SERIES_KEY, episode_no=1)
    ep2_stats = service.get_stats(session, series_key=SERIES_KEY, episode_no=2)
    assert (ep1_stats.total_samples, ep1_stats.annotated_samples) == (5, 1)
    assert (ep2_stats.total_samples, ep2_stats.annotated_samples) == (
        EP2_SAMPLE_COUNT,
        1,
    )

    updated, bulk_stats = service.bulk_annotate(
        session,
        request=DanmakuBulkAnnotationRequest(
            sample_ids=[ep2_ids[1], ep2_ids[2]],
            label="uncertain",
            reviewer="ep02_bulk",
        ),
        series_key=SERIES_KEY,
        episode_no=2,
    )
    assert updated == 2
    assert bulk_stats.annotated_samples == 3
    assert bulk_stats.uncertain == 2

    ep1_stats_after = service.get_stats(
        session, series_key=SERIES_KEY, episode_no=1
    )
    assert (
        ep1_stats_after.total_samples,
        ep1_stats_after.annotated_samples,
        ep1_stats_after.spoiler,
    ) == (5, 1, 1)

    session.refresh(ep1_review)
    assert (
        ep1_review.label,
        ep1_review.spoiler_type,
        ep1_review.review_status,
        ep1_review.review_action,
        ep1_review.reviewer,
        ep1_review.review_note,
        ep1_review.reviewed_at,
    ) == ep1_review_snapshot
    session.refresh(ep1_sample)
    assert (
        ep1_sample.text,
        ep1_sample.video_time_ms,
        ep1_sample.content_hash,
        ep1_sample.label,
        ep1_sample.annotation_status,
    ) == ep1_sample_snapshot

    ep1_review_count = session.scalar(
        select(func.count(DanmakuHumanReview.id))
        .join(
            DanmakuSample,
            DanmakuSample.id == DanmakuHumanReview.danmaku_sample_id,
        )
        .where(DanmakuSample.episode_no == 1)
    )
    ep2_review_count = session.scalar(
        select(func.count(DanmakuHumanReview.id))
        .join(
            DanmakuSample,
            DanmakuSample.id == DanmakuHumanReview.danmaku_sample_id,
        )
        .where(DanmakuSample.episode_no == 2)
    )
    assert ep1_review_count == 1
    assert ep2_review_count == 3

    with pytest.raises(WorkbenchSampleNotFoundError):
        _save(service, session, ep1_ids[1], episode_no=2, label="non_spoiler")
    with pytest.raises(WorkbenchSampleNotFoundError):
        _save(service, session, ep2_ids[3], episode_no=1, label="non_spoiler")


@pytest.fixture()
def api_client(tmp_path, monkeypatch) -> Iterator[tuple[TestClient, str, sessionmaker]]:
    token = "workbench_token_" + ("x" * 40)
    token_path = tmp_path / ".local_service_token"
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_path))

    engine = create_engine(
        f"sqlite:///{tmp_path / 'workbench_api_test.db'}",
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

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    try:
        yield client, token, testing_session
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_browser_page_sets_httponly_cookie_without_exposing_token(api_client):
    client, token, _testing_session = api_client
    page = client.get("/annotation")
    assert page.status_code == 200
    assert "第二集 EP02 弹幕人工标注工作台" in page.text
    assert "ep_id=204579" in page.text
    assert "EP01 弹幕人工标注工作台" not in page.text
    assert token not in page.text
    set_cookie = page.headers.get("set-cookie", "")
    assert "httponly" in set_cookie.lower()
    assert "samesite=strict" in set_cookie.lower()

    script = client.get("/annotation/static/app.js")
    styles = client.get("/annotation/static/styles.css")
    assert script.status_code == 200
    assert styles.status_code == 200
    assert token not in script.text
    assert "/api/v1/danmaku/workbench" in script.text
    assert "const EPISODE_NO = 2;" in script.text
    assert "const PAGE_SIZE = 100;" in script.text
    assert 'sg.workbench.ep${String(EPISODE_NO)' in script.text

    # The browser cookie alone authenticates same-origin API calls.
    stats = client.get(
        "/api/v1/danmaku/workbench/stats",
        params={"series_key": SERIES_KEY, "episode_no": 1},
    )
    assert stats.status_code == 200
    assert stats.json()["total_samples"] == 5

    # A fresh client without the cookie is still rejected.
    anonymous = TestClient(app)
    try:
        rejected = anonymous.get(
            "/api/v1/danmaku/workbench/stats",
            params={"series_key": SERIES_KEY, "episode_no": 1},
        )
        assert rejected.status_code == 401
    finally:
        anonymous.close()


def test_default_workbench_is_ep02_with_100_rows_per_page(api_client):
    client, token, _testing_session = api_client
    client.headers["X-Local-Token"] = token

    response = client.get(
        "/api/v1/danmaku/workbench/items",
        params={"series_key": SERIES_KEY},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["episode_no"] == 2
    assert body["status"] == "unannotated"
    assert body["sort"] == "video_time_asc"
    assert body["limit"] == 100
    assert body["total"] == EP2_SAMPLE_COUNT
    assert len(body["items"]) == 100
    assert all(item["episode_no"] == 2 for item in body["items"])
    assert all(item["ep_id"] == EP2_ID for item in body["items"])

    stats = client.get(
        "/api/v1/danmaku/workbench/stats",
        params={"series_key": SERIES_KEY},
    )
    assert stats.status_code == 200
    stats_body = stats.json()
    assert stats_body["episode_no"] == 2
    assert stats_body["total_samples"] == EP2_SAMPLE_COUNT
    assert stats_body["annotated_samples"] == 0
    assert stats_body["unannotated_samples"] == EP2_SAMPLE_COUNT

    ep1_stats = client.get(
        "/api/v1/danmaku/workbench/stats",
        params={"series_key": SERIES_KEY, "episode_no": 1},
    )
    assert ep1_stats.status_code == 200
    assert ep1_stats.json()["total_samples"] == 5


def test_workbench_api_flow_and_payloads(api_client):
    client, token, testing_session = api_client
    client.headers["X-Local-Token"] = token
    list_response = client.get(
        "/api/v1/danmaku/workbench/items",
        params={
            "series_key": SERIES_KEY,
            "episode_no": 1,
            "status": "unannotated",
            "limit": 50,
            "offset": 0,
        },
    )
    assert list_response.status_code == 200
    body = list_response.json()
    assert body["total"] == 5
    assert len(body["items"]) == 5
    assert "ai" not in body["items"][0]
    sample_id = body["items"][0]["sample_id"]

    saved = client.post(
        f"/api/v1/danmaku/workbench/items/{sample_id}",
        params={"series_key": SERIES_KEY, "episode_no": 1},
        json={
            "label": "spoiler",
            "spoiler_type": "killer_reveal",
            "matched_event_id": "E0101",
            "reasoning": "直接揭露凶手",
            "reviewer": "api_human",
        },
    )
    assert saved.status_code == 200
    saved_body = saved.json()
    assert saved_body["item"]["human_review"]["reviewer"] == "api_human"
    assert saved_body["stats"]["annotated_samples"] == 1

    stats = client.get(
        "/api/v1/danmaku/workbench/stats",
        params={"series_key": SERIES_KEY, "episode_no": 1},
    )
    assert stats.json()["spoiler"] == 1
    assert stats.json()["completion_percent"] == 20.0

    bulk = client.post(
        "/api/v1/danmaku/workbench/items/bulk",
        params={"series_key": SERIES_KEY, "episode_no": 1},
        json={
            "sample_ids": [item["sample_id"] for item in body["items"][1:3]],
            "label": "non_spoiler",
            "reviewer": "api_bulk",
        },
    )
    assert bulk.status_code == 200
    assert bulk.json()["updated_samples"] == 2
    assert bulk.json()["stats"]["annotated_samples"] == 3

    with testing_session() as check_db:
        assert check_db.scalar(select(func.count(DanmakuHumanReview.id))) == 3
