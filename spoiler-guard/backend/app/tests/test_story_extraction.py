from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.story import get_story_extraction_service
from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (  # noqa: F401  (register ORM tables)
    EpisodeMapping,
    Series,
    StoryEpisode,
    StoryEvent,
    StoryEventTimeCandidate,
    StorySource,
    SubtitleCue,
)
from app.repositories.story_repository import StoryRepository
from app.repositories.subtitle_repository import SubtitleRepository
from app.schemas.story import EpisodeMappingCreateRequest
from app.schemas.story_extraction import (
    StoryEventDraft,
    StoryExtractionRequest,
    StoryExtractionResult,
)
from app.services.story_ai_client import AIClientError
from app.services.story_event_taxonomy import (
    StoryEventType,
    StorySeverity,
    is_auto_mask_candidate,
)
from app.services.story_extraction_service import (
    InvalidExtractionOutputError,
    MissingVerifiedEpisodeMappingError,
    NoSubtitleCuesError,
    StoryExtractionService,
)
from app.services.story_service import StoryService

SERIES_KEY = "unnatural_death_s1"
EP_ID = "204577"
STORY_FILE = (
    Path(__file__).parent / "fixtures" / "story_source_sample.md"
)


@pytest.fixture()
def db(tmp_path) -> Iterator[Session]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'story_extraction_test.db'}",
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
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def api_client(tmp_path, monkeypatch) -> Iterator[tuple[TestClient, sessionmaker]]:
    token = "extract_token_" + ("x" * 40)
    token_path = tmp_path / ".local_service_token"
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_path))

    engine = create_engine(
        f"sqlite:///{tmp_path / 'story_extraction_api_test.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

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
        yield client, testing_session
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


class FakeAIClient:
    name = "fake"
    model_name = "fake-extraction-model"

    def __init__(self, payload: dict | StoryExtractionResult | Exception) -> None:
        self.payload = payload
        self.prompts: list[str] = []

    def extract_events(self, prompt: str) -> StoryExtractionResult:
        self.prompts.append(prompt)
        if isinstance(self.payload, Exception):
            raise self.payload
        if isinstance(self.payload, StoryExtractionResult):
            return self.payload
        return StoryExtractionResult.model_validate(self.payload)


def _event_payload(
    *,
    event_type: str = "killer_reveal",
    severity: str = "high",
    title: str = "凶手身份揭晓",
    evidence_subtitle_ids: list[str] | None = None,
    evidence_quotes: list[str] | None = None,
    candidates: list[dict] | None = None,
) -> dict:
    return {
        "episode_no": 1,
        "event_type": event_type,
        "severity": severity,
        "title": title,
        "description": "本集明确揭示了案件凶手。",
        "involved_characters": ["三澄美琴", "高野岛渡"],
        "spoiler_content": "凶手身份被直接指出。",
        "evidence_quotes": evidence_quotes or ["凶手就是你"],
        "evidence_subtitle_ids": evidence_subtitle_ids or ["cue-1"],
        "reveal_time_candidates": candidates
        if candidates is not None
        else [
            {
                "start_time_ms": 1000,
                "end_time_ms": 3000,
                "evidence_subtitle_ids": ["cue-1"],
                "evidence_quote": "凶手就是你",
                "confidence": 0.91,
                "reason": "字幕直接指认凶手",
                "evidence_type": "explicit_reveal",
            }
        ],
        "confidence": 0.93,
        "extraction_notes": "字幕证据明确。",
    }


def _result_payload(*, events: list[dict] | None = None, episode_no: int = 1) -> dict:
    return {
        "series_key": SERIES_KEY,
        "episode_no": episode_no,
        "events": events if events is not None else [_event_payload()],
        "warnings": [],
    }


def _prepare_episode(
    db: Session,
    *,
    with_mapping: bool = True,
    with_cues: bool = True,
) -> None:
    story_service = StoryService()
    story_service.import_markdown(
        db,
        series_key=SERIES_KEY,
        content=STORY_FILE.read_bytes(),
        file_name=STORY_FILE.name,
    )
    if with_mapping:
        story_service.upsert_mapping(
            db,
            request=EpisodeMappingCreateRequest(
                series_key=SERIES_KEY,
                ep_no=1,
                ep_id=EP_ID,
                evidence="explicit verified test mapping",
                verified=True,
            ),
        )
    if with_cues:
        SubtitleRepository().add_many(
            db,
            [
                {
                    "subtitle_id": "cue-1",
                    "ep_id": EP_ID,
                    "start_time_ms": 1000,
                    "end_time_ms": 3000,
                    "text": "三澄美琴：凶手就是你。",
                    "source_type": "mock",
                    "import_id": "test-import",
                    "cue_index": 1,
                },
                {
                    "subtitle_id": "cue-2",
                    "ep_id": EP_ID,
                    "start_time_ms": 3000,
                    "end_time_ms": 5000,
                    "text": "高野岛渡：其实死者还活着。",
                    "source_type": "mock",
                    "import_id": "test-import",
                    "cue_index": 2,
                },
            ],
        )


def _service(client: FakeAIClient) -> StoryExtractionService:
    return StoryExtractionService(ai_client=client)


def _request(*, dry_run: bool = False) -> StoryExtractionRequest:
    return StoryExtractionRequest(series_key=SERIES_KEY, ep_no=1, dry_run=dry_run)


def test_taxonomy_marks_high_impact_reveals_as_auto_mask_candidates():
    assert is_auto_mask_candidate(StoryEventType.KILLER_REVEAL, StorySeverity.HIGH)
    assert is_auto_mask_candidate(StoryEventType.ENDING_REVEAL, StorySeverity.MEDIUM)
    assert not is_auto_mask_candidate(StoryEventType.PLOT_TWIST, StorySeverity.HIGH)
    assert not is_auto_mask_candidate(StoryEventType.SECRET_REVEAL, StorySeverity.HIGH)


@pytest.mark.parametrize(
    "override",
    [
        {"event_type": "not_a_real_type"},
        {"severity": "critical"},
        {"confidence": None},
        {"reveal_time_ms": 1200},
        {"review_status": "verified"},
        {"verified": True},
        {"evidence_quotes": []},
    ],
)
def test_ai_event_schema_rejects_unknown_or_unsafe_fields(override: dict):
    payload = _event_payload()
    payload.update(override)

    with pytest.raises(ValidationError):
        StoryEventDraft.model_validate(payload)


def test_non_explicit_hint_cannot_be_a_reveal_candidate():
    payload = _event_payload()
    payload["reveal_time_candidates"][0]["evidence_type"] = "hint"

    with pytest.raises(ValidationError):
        StoryEventDraft.model_validate(payload)


def test_extract_persists_unverified_draft_and_candidate_without_promoting_time(db: Session):
    _prepare_episode(db)
    client = FakeAIClient(_result_payload())

    result = _service(client).extract_episode(db, request=_request())

    assert result.imported_events == 1
    assert result.imported_candidates == 1
    assert result.skipped_existing == 0
    assert result.events[0].stored is True
    assert result.events[0].reveal_time_ms is None
    assert result.events[0].reveal_end_ms is None
    assert result.events[0].time_status == "unverified"
    assert result.events[0].review_status == "draft"
    assert result.events[0].auto_mask_candidate is True

    event = db.scalar(select(StoryEvent))
    assert event is not None
    assert event.reveal_time_ms is None
    assert event.reveal_end_ms is None
    assert event.time_status == "unverified"
    assert event.review_status == "draft"
    assert event.spoiler_type == "killer_reveal"
    assert event.extraction_source == "ai:fake"

    candidate = db.scalar(select(StoryEventTimeCandidate))
    assert candidate is not None
    assert candidate.event_id == event.event_id
    assert candidate.subtitle_id == "cue-1"
    assert candidate.ep_id == EP_ID
    assert candidate.candidate_start_time_ms == 1000
    assert candidate.candidate_end_time_ms == 3000
    assert candidate.review_status == "candidate"
    assert candidate.match_method == "ai_explicit_reveal"

    trace = json.loads(event.extraction_note or "{}")
    assert trace["batch_id"] == result.batch_id
    assert trace["model_name"] == "fake-extraction-model"
    assert trace["prompt_version"] == "story_extraction_v1"
    assert trace["evidence_subtitle_ids"] == ["cue-1"]
    assert trace["evidence_quotes"] == ["凶手就是你"]

    # The candidate must never write a reveal window onto the event.
    db.refresh(event)
    assert event.reveal_time_ms is None
    assert event.reveal_end_ms is None


def test_repeated_extraction_is_idempotent(db: Session):
    _prepare_episode(db)
    client = FakeAIClient(_result_payload())

    first = _service(client).extract_episode(db, request=_request())
    second = _service(client).extract_episode(db, request=_request())

    assert first.imported_events == 1
    assert first.imported_candidates == 1
    assert second.imported_events == 0
    assert second.imported_candidates == 0
    assert second.skipped_existing == 1
    assert db.scalar(select(func.count(StoryEvent.id))) == 1
    assert db.scalar(select(func.count(StoryEventTimeCandidate.id))) == 1
    assert second.events[0].event_id == first.events[0].event_id


def test_dry_run_validates_but_does_not_write(db: Session):
    _prepare_episode(db)
    client = FakeAIClient(_result_payload())

    result = _service(client).extract_episode(db, request=_request(dry_run=True))

    assert result.dry_run is True
    assert result.imported_events == 0
    assert result.imported_candidates == 0
    assert result.events[0].stored is False
    assert result.events[0].reveal_time_ms is None
    assert db.scalar(select(func.count(StoryEvent.id))) == 0
    assert db.scalar(select(func.count(StoryEventTimeCandidate.id))) == 0
    assert len(client.prompts) == 1
    assert "subtitle_cues" in client.prompts[0]
    assert "story_text" in client.prompts[0]


def test_candidate_times_must_match_cited_subtitle_cue(db: Session):
    _prepare_episode(db)
    event = _event_payload()
    event["reveal_time_candidates"][0]["start_time_ms"] = 1200
    client = FakeAIClient(_result_payload(events=[event]))

    with pytest.raises(InvalidExtractionOutputError, match="timing"):
        _service(client).extract_episode(db, request=_request())

    assert db.scalar(select(func.count(StoryEvent.id))) == 0
    assert db.scalar(select(func.count(StoryEventTimeCandidate.id))) == 0


def test_out_of_episode_subtitle_id_is_rejected(db: Session):
    _prepare_episode(db)
    event = _event_payload(
        evidence_subtitle_ids=["cue-from-another-episode"],
        evidence_quotes=["凶手就是你"],
        candidates=[],
    )
    client = FakeAIClient(_result_payload(events=[event]))

    with pytest.raises(InvalidExtractionOutputError, match="does not belong"):
        _service(client).extract_episode(db, request=_request())

    assert db.scalar(select(func.count(StoryEvent.id))) == 0


def test_quote_must_exist_in_cited_subtitles(db: Session):
    _prepare_episode(db)
    event = _event_payload(
        evidence_subtitle_ids=["cue-2"],
        evidence_quotes=["这句字幕不存在"],
        candidates=[],
    )
    client = FakeAIClient(_result_payload(events=[event]))

    with pytest.raises(InvalidExtractionOutputError, match="evidence_quote"):
        _service(client).extract_episode(db, request=_request())


def test_invalid_later_event_rejects_entire_batch_before_writes(db: Session):
    _prepare_episode(db)
    valid = _event_payload()
    invalid = _event_payload(
        title="第二个事件",
        evidence_subtitle_ids=["missing-cue"],
        evidence_quotes=["凶手就是你"],
        candidates=[],
    )
    client = FakeAIClient(_result_payload(events=[valid, invalid]))

    with pytest.raises(InvalidExtractionOutputError, match="does not belong"):
        _service(client).extract_episode(db, request=_request())

    assert db.scalar(select(func.count(StoryEvent.id))) == 0
    assert db.scalar(select(func.count(StoryEventTimeCandidate.id))) == 0


def test_event_without_explicit_candidate_stays_unlocatable_and_unverified(db: Session):
    _prepare_episode(db)
    event = _event_payload(candidates=[])
    client = FakeAIClient(_result_payload(events=[event]))

    result = _service(client).extract_episode(db, request=_request())

    assert result.imported_events == 1
    assert result.imported_candidates == 0
    assert any("unlocatable_reveal_time" in warning for warning in result.warnings)
    assert result.events[0].reveal_time_candidates == []
    assert result.events[0].reveal_time_ms is None
    assert result.events[0].time_status == "unverified"
    assert db.scalar(select(func.count(StoryEventTimeCandidate.id))) == 0


def test_verified_episode_mapping_is_required_before_extraction(db: Session):
    _prepare_episode(db, with_mapping=False)
    client = FakeAIClient(_result_payload())

    with pytest.raises(MissingVerifiedEpisodeMappingError):
        _service(client).extract_episode(db, request=_request())

    assert client.prompts == []


def test_real_subtitle_cues_are_required_before_extraction(db: Session):
    _prepare_episode(db, with_cues=False)
    client = FakeAIClient(_result_payload())

    with pytest.raises(NoSubtitleCuesError):
        _service(client).extract_episode(db, request=_request())

    assert client.prompts == []
    assert db.scalar(select(func.count(StoryEvent.id))) == 0


def test_ai_client_error_is_not_swallowed(db: Session):
    _prepare_episode(db)
    client = FakeAIClient(AIClientError("unavailable"))

    with pytest.raises(AIClientError, match="unavailable"):
        _service(client).extract_episode(db, request=_request())

    assert db.scalar(select(func.count(StoryEvent.id))) == 0


def test_event_series_or_episode_mismatch_is_rejected(db: Session):
    _prepare_episode(db)
    payload = _result_payload()
    payload["series_key"] = "another_series"
    client = FakeAIClient(payload)

    with pytest.raises(InvalidExtractionOutputError, match="series_key"):
        _service(client).extract_episode(db, request=_request())


def test_story_repository_returns_only_verified_mapping(db: Session):
    _prepare_episode(db, with_mapping=False)
    story_service = StoryService()
    story_service.upsert_mapping(
        db,
        request=EpisodeMappingCreateRequest(
            series_key=SERIES_KEY,
            ep_no=1,
            ep_id=EP_ID,
            verified=False,
        ),
    )

    assert (
        StoryRepository().get_verified_mapping(db, series_key=SERIES_KEY, ep_no=1)
        is None
    )


def test_extract_route_requires_local_token(api_client: tuple[TestClient, sessionmaker]):
    client, _ = api_client
    del client.headers["X-Local-Token"]

    response = client.post(
        "/api/v1/story/extract",
        json={"series_key": SERIES_KEY, "ep_no": 1},
    )

    assert response.status_code == 401


def test_extract_route_returns_503_without_ai_client(
    api_client: tuple[TestClient, sessionmaker],
):
    client, testing_session = api_client
    with testing_session() as db:
        _prepare_episode(db)

    response = client.post(
        "/api/v1/story/extract",
        json={"series_key": SERIES_KEY, "ep_no": 1},
    )

    assert response.status_code == 503
    assert "no external API call" in response.json()["detail"]

    with testing_session() as db:
        assert db.scalar(select(func.count(StoryEvent.id))) == 0
        assert db.scalar(select(func.count(StoryEventTimeCandidate.id))) == 0


def test_extract_route_uses_injected_ai_client_and_never_promotes_time(
    api_client: tuple[TestClient, sessionmaker],
):
    client, testing_session = api_client
    with testing_session() as db:
        _prepare_episode(db)

    fake = FakeAIClient(_result_payload())
    app.dependency_overrides[get_story_extraction_service] = lambda: _service(fake)

    response = client.post(
        "/api/v1/story/extract",
        json={"series_key": SERIES_KEY, "ep_no": 1},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported_events"] == 1
    assert body["events"][0]["reveal_time_ms"] is None
    assert body["events"][0]["time_status"] == "unverified"

    with testing_session() as db:
        event = db.scalar(select(StoryEvent))
        assert event is not None
        assert event.reveal_time_ms is None
        assert event.reveal_end_ms is None
        assert db.scalar(select(func.count(StoryEventTimeCandidate.id))) == 1
