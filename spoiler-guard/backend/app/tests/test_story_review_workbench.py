from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (  # noqa: F401  (register ORM tables)
    DanmakuHumanReview,
    DanmakuSample,
    EpisodeMapping,
    Series,
    StoryEpisode,
    StoryEvent,
    StoryEventRevealPoint,
    StoryEventTimeCandidate,
    StoryReviewAuditLog,
    StorySource,
)
from app.schemas.story import EpisodeMappingCreateRequest
from app.services.story_event_v5_import import StoryEventV5ImportService
from app.services.story_service import StoryService

SERIES_KEY = "unnatural_death_s1"
V5_WORKBOOK = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "subtitles"
    / "ep_events"
    / "unnatural_death_s1_events_v5.xlsx"
)
V5_SHA256 = "64312d3731fe6322c6ed6db2b19a2976f94c60e440011fbf4183d49e036c2a0f"
STORY_FILE = (
    Path(__file__).parent / "fixtures" / "story_source_sample.md"
)
EP_IDS = {
    1: "204577",
    2: "204579",
    3: "204580",
    4: "204582",
    5: "204583",
    6: "204584",
    7: "204585",
    8: "204587",
    9: "204588",
    10: "204589",
}


@contextmanager
def _make_client(
    tmp_path,
    monkeypatch,
    prepare: Callable[[Session], None],
) -> Iterator[tuple[TestClient, sessionmaker, str]]:
    token = "review_workbench_token_" + ("x" * 40)
    token_path = tmp_path / ".local_service_token"
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_path))

    engine = create_engine(
        f"sqlite:///{tmp_path / 'story_review_test.db'}",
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
        prepare(setup_db)

    def override_get_db() -> Iterator[Session]:
        session = testing_session()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    client.headers["X-Local-Token"] = token
    try:
        yield client, testing_session, token
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.fixture()
def v5_api(tmp_path, monkeypatch):
    with _make_client(tmp_path, monkeypatch, _prepare_v5) as value:
        yield value


@pytest.fixture()
def mini_api(tmp_path, monkeypatch):
    with _make_client(tmp_path, monkeypatch, _prepare_mini) as value:
        yield value


def _prepare_v5(db: Session) -> None:
    story_service = StoryService()
    story_service.import_markdown(
        db,
        series_key=SERIES_KEY,
        content=STORY_FILE.read_bytes(),
        file_name=STORY_FILE.name,
    )
    for ep_no, ep_id in EP_IDS.items():
        story_service.upsert_mapping(
            db,
            request=EpisodeMappingCreateRequest(
                series_key=SERIES_KEY,
                ep_no=ep_no,
                ep_id=ep_id,
                evidence="verified review-workbench test mapping",
                verified=True,
            ),
        )
    StoryEventV5ImportService().import_workbook(
        db,
        file_path=V5_WORKBOOK,
        series_key=SERIES_KEY,
        expected_sha256=V5_SHA256,
        expected_ep_ids=EP_IDS,
        dry_run=False,
        replace_existing=True,
    )


def _stage_provenance(
    stage_id: str,
    *,
    stage_type: str,
    start_ms: int,
    end_ms: int,
    trigger_ms: int,
    suggestion: str,
    label: str,
) -> dict[str, object]:
    return {
        "stage_id": stage_id,
        "stage_label": label,
        "stage_type": stage_type,
        "characters": ["三澄", "中堂"],
        "trigger_time_ms": trigger_ms,
        "effective_window_start_ms": start_ms,
        "effective_window_end_ms": end_ms,
        "trigger_line": f"{stage_id} 触发台词",
        "trigger_suggestion": suggestion,
        "coverage": f"{stage_id} 覆盖内容",
        "evidence": f"{stage_id} 证据",
        "confidence": "高",
        "boundary_note": f"{stage_id} 边界说明",
    }


def _reveal_spec(
    *,
    ep_no: int | None,
    trigger_ms: int | None,
    start_ms: int | None,
    end_ms: int | None,
    kind: str | None,
    basis: str | None,
) -> str:
    return json.dumps(
        {
            "spec": {
                "ep_no": ep_no,
                "trigger_time_ms": trigger_ms,
                "window_start_ms": start_ms,
                "window_end_ms": end_ms,
                "kind": kind,
                "basis": basis,
                "source_stage_id": None,
            }
        },
        ensure_ascii=False,
    )


def _prepare_mini(db: Session) -> None:
    series = Series(series_key=SERIES_KEY, title="Unnatural Death")
    db.add(series)
    db.commit()
    db.refresh(series)

    source = StorySource(
        source_id="src_review_mini",
        series_key=SERIES_KEY,
        title="review fixture",
        content_sha256="a" * 64,
        encoding="utf-8",
        parser_version="test",
        raw_text="review fixture",
    )
    db.add(source)
    db.commit()
    db.refresh(source)

    episodes: dict[int, StoryEpisode] = {}
    for ep_no in (1, 9):
        episode = StoryEpisode(
            story_episode_id=f"story_review_ep{ep_no:02d}",
            source_id=source.id,
            series_key=SERIES_KEY,
            ep_no=ep_no,
            raw_text=f"EP{ep_no:02d}",
            content_sha256=f"{ep_no}" * 64,
        )
        db.add(episode)
        db.commit()
        db.refresh(episode)
        episodes[ep_no] = episode

    stages = [
        _stage_provenance(
            "E0104-S1",
            stage_type="铺垫",
            start_ms=1_100_000,
            end_ms=1_400_000,
            trigger_ms=1_284_000,
            suggestion="独立触发点",
            label="发现尸体",
        ),
        _stage_provenance(
            "E0104-S2",
            stage_type="后续",
            start_ms=1_350_000,
            end_ms=1_450_000,
            trigger_ms=1_398_000,
            suggestion="独立触发点",
            label="调查线索",
        ),
        _stage_provenance(
            "E0104-S3",
            stage_type="主揭晓",
            start_ms=1_480_000,
            end_ms=1_550_000,
            trigger_ms=1_505_000,
            suggestion="独立触发点",
            label="主揭晓",
        ),
        _stage_provenance(
            "E0104-S4",
            stage_type="延续",
            start_ms=1_650_000,
            end_ms=1_750_000,
            trigger_ms=1_699_000,
            suggestion="跟随本事件最早触发点",
            label="延续说明",
        ),
    ]
    e0104 = StoryEvent(
        event_id="E0104",
        story_episode_id=episodes[1].id,
        series_key=SERIES_KEY,
        ep_no=1,
        event_index=4,
        event_description="旧描述：主角发现关键线索",
        characters=["三澄", "中堂"],
        keywords=["manual", "fixture"],
        spoiler_type="plot_twist",
        raw_evidence=json.dumps(
            {
                "source_kind": "review_workbench_test_fixture",
                "stages": stages,
            },
            ensure_ascii=False,
        ),
        extraction_source="manual_excel_annotation",
        confidence=0.9,
        review_status="draft",
        time_status="unverified",
    )
    e0901 = StoryEvent(
        event_id="E0901",
        story_episode_id=episodes[9].id,
        series_key=SERIES_KEY,
        ep_no=9,
        event_index=1,
        event_description="中堂恋人被杀未破",
        characters=["中堂"],
        keywords=["manual", "fixture"],
        spoiler_type="case_truth_reveal",
        raw_evidence=json.dumps({"stages": []}, ensure_ascii=False),
        extraction_source="manual_excel_annotation",
        confidence=0.8,
        review_status="draft",
        time_status="unverified",
    )
    db.add_all([e0104, e0901])
    db.commit()

    for stage_no, stage in enumerate(stages, start=1):
        start_ms = int(stage["effective_window_start_ms"])
        end_ms = int(stage["effective_window_end_ms"])
        db.add(
            StoryEventTimeCandidate(
                candidate_id=f"cand-{stage['stage_id']}",
                event_id="E0104",
                subtitle_id="sub-review-1",
                ep_id=EP_IDS[1],
                candidate_start_time_ms=start_ms,
                candidate_end_time_ms=end_ms,
                trigger_time_ms=int(stage["trigger_time_ms"]),
                match_method="manual_excel_stage_window",
                stage_id=str(stage["stage_id"]),
                stage_no=stage_no,
                stage_type=str(stage["stage_type"]),
                stage_label=str(stage["stage_label"]),
                trigger_line=str(stage["trigger_line"]),
                trigger_suggestion=str(stage["trigger_suggestion"]),
                characters_json=json.dumps(stage["characters"], ensure_ascii=False),
                coverage=str(stage["coverage"]),
                evidence=str(stage["evidence"]),
                confidence=str(stage["confidence"]),
                boundary_note=str(stage["boundary_note"]),
                review_status="candidate",
            )
        )

    db.add_all(
        [
            StoryEventRevealPoint(
                event_id="E0901",
                level=1,
                ep_no=4,
                trigger_time_ms=2_589_000,
                kind="prior_hint",
                basis="第4集43:09已提前揭示中堂恋人被杀未破。",
                status="needs_review",
                raw_evidence_json=_reveal_spec(
                    ep_no=4,
                    trigger_ms=2_589_000,
                    start_ms=None,
                    end_ms=None,
                    kind="prior_hint",
                    basis="第4集43:09已提前揭示中堂恋人被杀未破。",
                ),
            ),
            StoryEventRevealPoint(
                event_id="E0901",
                level=2,
                ep_no=5,
                trigger_time_ms=141_000,
                kind="prior_hint",
                basis="第5集02:21已提前揭示中堂恋人被杀未破。",
                status="needs_review",
                raw_evidence_json=_reveal_spec(
                    ep_no=5,
                    trigger_ms=141_000,
                    start_ms=None,
                    end_ms=None,
                    kind="prior_hint",
                    basis="第5集02:21已提前揭示中堂恋人被杀未破。",
                ),
            ),
            StoryEventRevealPoint(
                event_id="E0901",
                level=3,
                ep_no=6,
                trigger_time_ms=None,
                kind="needs_review",
                basis=None,
                status="unverified",
                raw_evidence_json=_reveal_spec(
                    ep_no=6,
                    trigger_ms=None,
                    start_ms=None,
                    end_ms=None,
                    kind="needs_review",
                    basis=None,
                ),
            ),
        ]
    )

    sample = DanmakuSample(
        series_id=series.id,
        episode_id=episodes[1].id,
        episode_no=1,
        ep_id=EP_IDS[1],
        video_time_ms=1000,
        text="我猜凶手就是那个医生",
        normalized_text="我猜凶手就是那个医生",
        mode=1,
        source_file="fixture.xml",
        source_record_index=0,
        raw_attributes={},
        content_hash="b" * 64,
        source_key="review-workbench-fixture-1",
    )
    db.add(sample)
    db.flush()
    db.add(
        DanmakuHumanReview(
            danmaku_sample_id=sample.id,
            series_id=series.id,
            episode_no=1,
            ep_id=EP_IDS[1],
            label="spoiler",
            matched_event_id="E0104",
            review_status="confirmed",
            review_action="accepted",
            reviewer="original_human",
            review_note="这是原始人工标注，不应被剧情审核工作台修改。",
        )
    )
    db.commit()


def _event_detail(client: TestClient, event_id: str = "E0104") -> dict:
    response = client.get(f"/api/v1/story/review/events/{event_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _stage(detail: dict, stage_id: str) -> dict:
    return next(stage for stage in detail["stages"] if stage["stage_id"] == stage_id)


def _review_payload(version: int, action: str = "confirm") -> dict:
    return {
        "action": action,
        "expected_version": version,
        "reviewer": "reviewer_a",
        "reason": f"{action} by review-workbench test",
    }


def _patch(
    client: TestClient,
    path: str,
    *,
    version: int,
    **fields,
) -> dict:
    payload = {
        "expected_version": version,
        "reviewer": "reviewer_a",
        "reason": "review-workbench test update",
    }
    payload.update(fields)
    response = client.patch(f"/api/v1/story/review{path}", json=payload)
    return response


# ---------------------------------------------------------------------------
# Full v5 dataset: 53 events / 161 stages / 14 reveal points, pagination
# ---------------------------------------------------------------------------


def test_full_v5_dataset_stats_and_pagination(v5_api):
    client, testing_session, _token = v5_api

    stats = client.get(
        "/api/v1/story/review/stats", params={"series_key": SERIES_KEY}
    )
    assert stats.status_code == 200, stats.text
    body = stats.json()
    assert body["total_events"] == 53
    assert body["total_stages"] == 161
    assert body["total_reveal_points"] == 14
    assert sum(item["event_count"] for item in body["by_episode"]) == 53
    assert sum(item["stage_count"] for item in body["by_episode"]) == 161
    assert sum(item["reveal_point_count"] for item in body["by_episode"]) == 14

    seen: list[str] = []
    for offset, expected_count in ((0, 20), (20, 20), (40, 13)):
        response = client.get(
            "/api/v1/story/review/events",
            params={"series_key": SERIES_KEY, "limit": 20, "offset": offset},
        )
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["total"] == 53
        assert len(page["items"]) == expected_count
        seen.extend(item["event_id"] for item in page["items"])
    assert len(seen) == 53
    assert len(set(seen)) == 53

    ep1 = client.get(
        "/api/v1/story/review/events",
        params={"series_key": SERIES_KEY, "ep_no": 1},
    )
    assert ep1.status_code == 200
    assert ep1.json()["total"] == 6
    assert {item["ep_no"] for item in ep1.json()["items"]} == {1}

    detail = _event_detail(client, "E0104")
    assert detail["stage_count"] == len(detail["stages"]) == 4
    assert all(stage["event_id"] == "E0104" for stage in detail["stages"])
    assert detail["reveal_time_ms"] is None
    assert detail["time_status"] == "unverified"

    reveals = client.get(
        "/api/v1/story/review/reveal-points",
        params={"series_key": SERIES_KEY, "limit": 100},
    )
    assert reveals.status_code == 200, reveals.text
    reveal_body = reveals.json()
    assert reveal_body["total"] == 14
    assert len(reveal_body["items"]) == 14
    assert all(item["review_status"] == "needs_review" for item in reveal_body["items"])
    assert {item["event_id"] for item in reveal_body["items"]} >= {
        "E0804",
        "E0901",
        "E0902",
        "E0904",
        "E0905",
        "E1005",
    }

    with testing_session() as db:
        assert db.scalar(select(func.count(StoryEvent.id))) == 53
        assert db.scalar(select(func.count(StoryEventTimeCandidate.id))) == 161
        assert db.scalar(select(func.count(StoryEventRevealPoint.id))) == 14
        assert (
            db.scalar(
                select(func.count(StoryEvent.id)).where(
                    StoryEvent.reveal_time_ms.is_not(None)
                )
            )
            == 0
        )
        assert (
            db.scalar(
                select(func.count(StoryEvent.id)).where(
                    StoryEvent.time_status != "unverified"
                )
            )
            == 0
        )


# ---------------------------------------------------------------------------
# Browser page, cookie auth, and unchanged annotation surface
# ---------------------------------------------------------------------------


def test_story_review_page_sets_httponly_cookie_and_api_uses_it(mini_api):
    client, _testing_session, token = mini_api

    page = client.get("/story-review")
    assert page.status_code == 200
    assert "剧情事件审核工作台" in page.text
    assert "/story-review/static/app.js" in page.text
    assert token not in page.text
    set_cookie = page.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie

    script = client.get("/story-review/static/app.js")
    styles = client.get("/story-review/static/styles.css")
    assert script.status_code == 200
    assert styles.status_code == 200
    assert token not in script.text
    assert "/api/v1/story/review" in script.text
    assert "X-Local-Token" not in script.text

    # The page route must not replace the existing danmaku annotation page.
    annotation = client.get("/annotation")
    assert annotation.status_code == 200
    assert "弹幕人工标注工作台" in annotation.text

    # A fresh client authenticates with the HttpOnly cookie set by the page.
    cookie_client = TestClient(app)
    try:
        assert cookie_client.get("/story-review").status_code == 200
        cookie_stats = cookie_client.get(
            "/api/v1/story/review/stats", params={"series_key": SERIES_KEY}
        )
        assert cookie_stats.status_code == 200, cookie_stats.text
        assert cookie_stats.json()["total_events"] == 2
    finally:
        cookie_client.close()


def test_api_rejects_missing_and_wrong_token(mini_api):
    client, _testing_session, _token = mini_api
    anonymous = TestClient(app)
    try:
        missing = anonymous.get(
            "/api/v1/story/review/events", params={"series_key": SERIES_KEY}
        )
        assert missing.status_code == 401
        anonymous.headers["X-Local-Token"] = "wrong-token-" + ("y" * 40)
        wrong = anonymous.get(
            "/api/v1/story/review/events", params={"series_key": SERIES_KEY}
        )
        assert wrong.status_code == 403
    finally:
        anonymous.close()


# ---------------------------------------------------------------------------
# Event edits and audit trail
# ---------------------------------------------------------------------------


def test_event_update_writes_audit_and_preserves_raw_evidence(mini_api):
    client, testing_session, _token = mini_api
    detail = _event_detail(client)
    raw_before = detail["raw_evidence"]
    version = detail["version"]

    response = _patch(
        client,
        "/events/E0104",
        version=version,
        event_description="新描述：主角确认了关键线索",
        severity="high",
        spoiler_content="主角发现尸体与案件有关",
        event_type="case_truth_reveal",
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["event_description"] == "新描述：主角确认了关键线索"
    assert updated["severity"] == "high"
    assert updated["event_type"] == "case_truth_reveal"
    assert updated["version"] == version + 1
    assert updated["raw_evidence"] == raw_before

    logs = updated["audit_logs"]
    assert len(logs) == 1
    log = logs[0]
    assert log["object_type"] == "event"
    assert log["object_id"] == "E0104"
    assert log["action"] == "update"
    assert log["reviewer"] == "reviewer_a"
    before = json.loads(log["before_json"])
    after = json.loads(log["after_json"])
    assert before["event_description"] == "旧描述：主角发现关键线索"
    assert after["event_description"] == "新描述：主角确认了关键线索"
    assert "event_description" in json.loads(log["changed_fields_json"])

    with testing_session() as db:
        assert db.scalar(select(func.count(StoryReviewAuditLog.id))) == 1
        row = db.scalar(select(StoryEvent).where(StoryEvent.event_id == "E0104"))
        assert row is not None
        assert row.raw_evidence == raw_before


def test_raw_evidence_event_id_and_deletion_are_rejected(mini_api):
    client, _testing_session, _token = mini_api

    raw_rejected = _patch(
        client,
        "/events/E0104",
        version=1,
        raw_evidence="overwrite attempt",
    )
    assert raw_rejected.status_code == 422

    event_id_rejected = _patch(
        client,
        "/candidates/cand-E0104-S1",
        version=1,
        event_id="E0901",
        stage_label="hijack",
    )
    assert event_id_rejected.status_code == 422

    delete_event = client.delete("/api/v1/story/review/events/E0104")
    assert delete_event.status_code == 405
    delete_candidate = client.delete(
        "/api/v1/story/review/candidates/cand-E0104-S1"
    )
    assert delete_candidate.status_code == 405

    missing = client.get("/api/v1/story/review/events/E9999")
    assert missing.status_code == 404


# ---------------------------------------------------------------------------
# Stage time rules and continuation rule
# ---------------------------------------------------------------------------


def test_event_review_requires_reason_and_keeps_formal_time_unverified(mini_api):
    client, testing_session, _token = mini_api
    detail = _event_detail(client)

    missing_reason = client.post(
        "/api/v1/story/review/events/E0104/review",
        json={
            "action": "confirm",
            "expected_version": detail["version"],
            "reviewer": "reviewer_a",
            "reason": " ",
        },
    )
    assert missing_reason.status_code == 422

    confirmed = client.post(
        "/api/v1/story/review/events/E0104/review",
        json=_review_payload(detail["version"], "confirm"),
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["review_status"] == "confirmed"
    assert body["reveal_time_ms"] is None
    assert body["time_status"] == "unverified"
    assert any(
        log["object_type"] == "event" and log["action"] == "confirm"
        for log in body["audit_logs"]
    )

    with testing_session() as db:
        row = db.scalar(select(StoryEvent).where(StoryEvent.event_id == "E0104"))
        assert row is not None
        assert row.review_status == "confirmed"
        assert row.reveal_time_ms is None
        assert row.time_status == "unverified"


def test_stage_time_validation_and_continuation_rule(mini_api):
    client, _testing_session, _token = mini_api
    detail = _event_detail(client)
    stage1 = _stage(detail, "E0104-S1")
    stage4 = _stage(detail, "E0104-S4")
    assert stage4["is_continuation_follow"] is True
    assert stage4["effective_trigger_time_ms"] == 1_284_000

    malformed = _patch(
        client,
        f"/candidates/{stage1['candidate_id']}",
        version=stage1["version"],
        trigger_time_ms="99:99",
    )
    assert malformed.status_code == 422

    outside = _patch(
        client,
        f"/candidates/{stage1['candidate_id']}",
        version=stage1["version"],
        trigger_time_ms="01:39:00",
    )
    assert outside.status_code == 422
    assert "inside" in outside.text or "范围" in outside.text

    continuation = _patch(
        client,
        f"/candidates/{stage4['candidate_id']}",
        version=stage4["version"],
        trigger_time_ms="28:30",
    )
    assert continuation.status_code == 422
    assert "延续" in continuation.text

    bad_window = _patch(
        client,
        f"/candidates/{stage1['candidate_id']}",
        version=stage1["version"],
        window_end_ms="21:00",
    )
    assert bad_window.status_code == 422

    valid = _patch(
        client,
        f"/candidates/{stage1['candidate_id']}",
        version=stage1["version"],
        trigger_time_ms="21:30",
    )
    assert valid.status_code == 200, valid.text
    assert valid.json()["trigger_time_ms"] == 1_290_000


def test_stage_confirm_does_not_promote_event_reveal_time(mini_api):
    client, testing_session, _token = mini_api
    detail = _event_detail(client)
    stage1 = _stage(detail, "E0104-S1")
    stage2 = _stage(detail, "E0104-S2")

    confirmed = client.post(
        f"/api/v1/story/review/candidates/{stage1['candidate_id']}/review",
        json=_review_payload(stage1["version"], "confirm"),
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["review_status"] == "confirmed"

    refreshed = _event_detail(client)
    assert _stage(refreshed, "E0104-S1")["review_status"] == "confirmed"
    assert _stage(refreshed, "E0104-S2")["review_status"] == "candidate"
    assert refreshed["reveal_time_ms"] is None
    assert refreshed["reveal_end_ms"] is None
    assert refreshed["time_status"] == "unverified"
    assert refreshed["review_status"] == "draft"

    with testing_session() as db:
        row = db.scalar(select(StoryEvent).where(StoryEvent.event_id == "E0104"))
        assert row is not None
        assert row.reveal_time_ms is None
        assert row.reveal_end_ms is None
        logs = list(db.scalars(select(StoryReviewAuditLog)))
        assert any(
            log.object_type == "candidate"
            and log.object_id == stage1["candidate_id"]
            and log.action == "confirm"
            for log in logs
        )

    stale = client.post(
        f"/api/v1/story/review/candidates/{stage2['candidate_id']}/review",
        json=_review_payload(999, "confirm"),
    )
    assert stale.status_code == 409


def test_stage_confirmation_requires_reason(mini_api):
    client, _testing_session, _token = mini_api
    stage = _stage(_event_detail(client), "E0104-S1")
    missing_reason = client.post(
        f"/api/v1/story/review/candidates/{stage['candidate_id']}/review",
        json={
            "action": "confirm",
            "expected_version": stage["version"],
            "reviewer": "reviewer_a",
            "reason": " ",
        },
    )
    assert missing_reason.status_code == 422


# ---------------------------------------------------------------------------
# Reveal-point evidence rules and isolation
# ---------------------------------------------------------------------------


def test_reveal_confirm_requires_evidence_and_only_affects_one_point(mini_api):
    client, testing_session, _token = mini_api
    response = client.get(
        "/api/v1/story/review/reveal-points",
        params={"series_key": SERIES_KEY, "event_id": "E0901", "limit": 100},
    )
    assert response.status_code == 200, response.text
    points = response.json()["items"]
    assert len(points) == 3
    no_evidence = next(point for point in points if point["level"] == 3)
    point1 = next(point for point in points if point["level"] == 1)

    rejected = client.post(
        f"/api/v1/story/review/reveal-points/{no_evidence['id']}/review",
        json=_review_payload(no_evidence["version"], "confirm"),
    )
    assert rejected.status_code == 422
    assert "basis" in rejected.text or "证据" in rejected.text

    confirmed = client.post(
        f"/api/v1/story/review/reveal-points/{point1['id']}/review",
        json=_review_payload(point1["version"], "confirm"),
    )
    assert confirmed.status_code == 200, confirmed.text
    confirmed_body = confirmed.json()
    assert confirmed_body["review_status"] == "confirmed"
    assert confirmed_body["evidence_status"] == "needs_review"

    after = client.get(
        "/api/v1/story/review/reveal-points",
        params={"series_key": SERIES_KEY, "event_id": "E0901", "limit": 100},
    ).json()["items"]
    by_level = {point["level"]: point for point in after}
    assert by_level[1]["review_status"] == "confirmed"
    assert by_level[2]["review_status"] == "needs_review"
    assert by_level[3]["review_status"] == "needs_review"

    event = _event_detail(client, "E0901")
    assert event["reveal_time_ms"] is None
    assert event["time_status"] == "unverified"

    with testing_session() as db:
        stored = db.get(StoryEventRevealPoint, point1["id"])
        assert stored is not None
        assert stored.review_status == "confirmed"
        assert stored.status == "needs_review"
        audit = db.scalar(
            select(StoryReviewAuditLog).where(
                StoryReviewAuditLog.object_type == "reveal_point",
                StoryReviewAuditLog.object_id == str(point1["id"]),
            )
        )
        assert audit is not None
        assert audit.action == "confirm"


def test_reveal_point_time_must_stay_inside_window(mini_api):
    client, _testing_session, _token = mini_api
    point = client.get(
        "/api/v1/story/review/reveal-points",
        params={"series_key": SERIES_KEY, "event_id": "E0901", "limit": 100},
    ).json()["items"][0]

    response = _patch(
        client,
        f"/reveal-points/{point['id']}",
        version=point["version"],
        trigger_time_ms="10:00",
        window_end_ms="05:00",
    )
    assert response.status_code == 422

    conflict = client.post(
        f"/api/v1/story/review/reveal-points/{point['id']}/review",
        json=_review_payload(999, "confirm"),
    )
    assert conflict.status_code == 409


# ---------------------------------------------------------------------------
# Original human annotation is not touched
# ---------------------------------------------------------------------------


def test_story_review_does_not_modify_human_danmaku_reviews(mini_api):
    client, testing_session, _token = mini_api
    with testing_session() as db:
        review = db.scalar(select(DanmakuHumanReview))
        assert review is not None
        snapshot = (
            review.label,
            review.review_status,
            review.reviewer,
            review.matched_event_id,
            review.review_note,
        )

    detail = _event_detail(client)
    stage = _stage(detail, "E0104-S1")
    response = client.post(
        f"/api/v1/story/review/candidates/{stage['candidate_id']}/review",
        json=_review_payload(stage["version"], "confirm"),
    )
    assert response.status_code == 200

    with testing_session() as db:
        review = db.scalar(select(DanmakuHumanReview))
        assert review is not None
        assert (
            review.label,
            review.review_status,
            review.reviewer,
            review.matched_event_id,
            review.review_note,
        ) == snapshot
        assert db.scalar(select(func.count(DanmakuHumanReview.id))) == 1
        assert db.scalar(select(func.count(DanmakuSample.id))) == 1
