from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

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
)
from app.services.story_source_parser import (
    decode_story_source_bytes,
    parse_story_source_markdown,
)

STORY_FILE = (
    Path(__file__).parent / "fixtures" / "story_source_sample.md"
)


@pytest.fixture()
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    token = "correct_token_" + ("x" * 40)
    token_path = tmp_path / ".local_service_token"
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_path))

    engine = create_engine(
        f"sqlite:///{tmp_path / 'story_test.db'}",
        connect_args={"check_same_thread": False},
    )
    testing_session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    Base.metadata.create_all(engine)

    def override_get_db() -> Iterator[Session]:
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    test_client = TestClient(app)
    test_client.headers["X-Local-Token"] = token
    try:
        yield test_client
    finally:
        test_client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def _story_bytes() -> bytes:
    return STORY_FILE.read_bytes()


def _import_source(client: TestClient, *, series_key: str = "unnatural_death_s1"):
    return client.post(
        "/api/v1/story/sources/import",
        data={"series_key": series_key},
        files={"file": ("unnatural_death_s1.md", _story_bytes(), "text/markdown")},
    )


def _create_event(client: TestClient, *, ep_no: int = 1) -> dict:
    resp = client.post(
        "/api/v1/story/events",
        json={
            "series_key": "unnatural_death_s1",
            "ep_no": ep_no,
            "event_description": "高野岛渡的死亡被怀疑与毒药有关。",
            "characters": ["三澄美琴", "高野岛渡"],
            "keywords": ["毒药", "解剖"],
            "spoiler_type": "cause_of_death",
            "raw_evidence": "她怀疑这可能是毒药导致的死亡。",
            "extraction_source": "manual_draft",
            "confidence": 0.5,
            "review_status": "draft",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_parser_reads_all_ten_episodes():
    text, encoding = decode_story_source_bytes(_story_bytes())
    parsed = parse_story_source_markdown(text)

    assert encoding == "utf-8"
    assert parsed.series_title == "非自然死亡"
    assert parsed.errors == []
    assert [episode.ep_no for episode in parsed.episodes] == list(range(1, 11))
    assert parsed.episodes[0].episode_title == "无名之毒"
    assert parsed.episodes[-1].episode_title == "旅程的终点"
    assert "UDI" in parsed.episodes[0].raw_text


def test_api_imports_ten_episodes_and_preserves_raw_text(client: TestClient):
    resp = _import_source(client)
    assert resp.status_code == 200
    body = resp.json()
    assert body["imported"] is True
    assert body["episode_count"] == 10
    assert len(body["episodes"]) == 10
    assert body["encoding"] == "utf-8"
    assert body["errors"] == []
    assert body["episodes"][0]["ep_no"] == 1
    assert "无名之毒" in body["episodes"][0]["raw_text"]

    listing = client.get(
        "/api/v1/story/episodes",
        params={"series_key": "unnatural_death_s1"},
    )
    assert listing.status_code == 200
    assert len(listing.json()) == 10


def test_import_is_idempotent(client: TestClient):
    first = _import_source(client).json()
    second = _import_source(client).json()

    assert first["imported"] is True
    assert second["imported"] is False
    assert second["source_id"] == first["source_id"]
    assert second["episode_count"] == 10

    sources = client.get(
        "/api/v1/story/sources",
        params={"series_key": "unnatural_death_s1"},
    ).json()
    assert len(sources) == 1


def test_mapping_stays_unverified_until_explicitly_verified(client: TestClient):
    _import_source(client)

    pending = client.put(
        "/api/v1/story/mappings",
        json={"series_key": "unnatural_death_s1", "ep_no": 1},
    )
    assert pending.status_code == 200
    pending_body = pending.json()
    assert pending_body["ep_id"] is None
    assert pending_body["verified"] is False

    verified = client.put(
        "/api/v1/story/mappings",
        json={
            "series_key": "unnatural_death_s1",
            "ep_no": 1,
            "ep_id": "204577",
            "evidence": "user-provided verified test page",
            "verified": True,
        },
    )
    assert verified.status_code == 200
    body = verified.json()
    assert body["ep_id"] == "204577"
    assert body["verified"] is True
    assert body["verified_at"] is not None


def test_verified_mapping_requires_ep_id(client: TestClient):
    _import_source(client)
    resp = client.put(
        "/api/v1/story/mappings",
        json={"series_key": "unnatural_death_s1", "ep_no": 1, "verified": True},
    )
    assert resp.status_code == 400
    assert "requires an ep_id" in resp.json()["detail"]


def test_event_creation_forces_unverified_and_null_reveal_time(client: TestClient):
    _import_source(client)
    event = _create_event(client)

    assert event["event_id"]
    assert event["ep_no"] == 1
    assert event["reveal_time_ms"] is None
    assert event["reveal_end_ms"] is None
    assert event["time_status"] == "unverified"
    assert event["review_status"] == "draft"

    listing = client.get(
        "/api/v1/story/events",
        params={"series_key": "unnatural_death_s1", "ep_no": 1},
    ).json()
    assert listing["total"] == 1
    assert listing["items"][0]["reveal_time_ms"] is None


def test_event_requires_existing_story_episode(client: TestClient):
    _import_source(client)
    resp = client.post(
        "/api/v1/story/events",
        json={
            "series_key": "unnatural_death_s1",
            "ep_no": 99,
            "event_description": "不存在的一集。",
            "spoiler_type": "other",
        },
    )
    assert resp.status_code == 404


def test_time_candidate_does_not_update_event_reveal_time(client: TestClient):
    _import_source(client)
    event = _create_event(client)

    resp = client.post(
        "/api/v1/story/time-candidates",
        json={
            "event_id": event["event_id"],
            "subtitle_id": "subtitle-cue-1",
            "ep_id": "204577",
            "candidate_start_time_ms": 1000,
            "candidate_end_time_ms": 2500,
            "evidence_excerpt": "这可能与毒药有关。",
            "match_method": "keyword",
            "score": 0.7,
            "review_status": "candidate",
        },
    )
    assert resp.status_code == 200
    candidate = resp.json()
    assert candidate["event_id"] == event["event_id"]
    assert candidate["review_status"] == "candidate"

    current = client.get(
        "/api/v1/story/events",
        params={"series_key": "unnatural_death_s1", "ep_no": 1},
    ).json()["items"][0]
    assert current["reveal_time_ms"] is None
    assert current["reveal_end_ms"] is None
    assert current["time_status"] == "unverified"

    candidates = client.get(
        "/api/v1/story/time-candidates",
        params={"event_id": event["event_id"]},
    ).json()
    assert candidates["total"] == 1
    assert candidates["items"][0]["candidate_start_time_ms"] == 1000


def test_time_candidate_rejects_invalid_window(client: TestClient):
    _import_source(client)
    event = _create_event(client)

    resp = client.post(
        "/api/v1/story/time-candidates",
        json={
            "event_id": event["event_id"],
            "subtitle_id": "subtitle-cue-1",
            "ep_id": "204577",
            "candidate_start_time_ms": 2000,
            "candidate_end_time_ms": 1000,
            "match_method": "keyword",
        },
    )
    assert resp.status_code == 400


def test_story_import_rejects_empty_file(client: TestClient):
    resp = client.post(
        "/api/v1/story/sources/import",
        data={"series_key": "unnatural_death_s1"},
        files={"file": ("empty.md", b"", "text/markdown")},
    )
    assert resp.status_code == 400


def test_story_import_rejects_file_without_episode_headings(client: TestClient):
    resp = client.post(
        "/api/v1/story/sources/import",
        data={"series_key": "unnatural_death_s1"},
        files={"file": ("bad.md", "no headings here".encode("utf-8"), "text/markdown")},
    )
    assert resp.status_code == 400


def test_story_routes_require_token(client: TestClient):
    del client.headers["X-Local-Token"]

    assert _import_source(client).status_code == 401
    assert client.get("/api/v1/story/sources").status_code == 401
    assert (
        client.get(
            "/api/v1/story/episodes",
            params={"series_key": "unnatural_death_s1"},
        ).status_code
        == 401
    )


def test_story_routes_reject_wrong_token(client: TestClient):
    client.headers["X-Local-Token"] = "wrong-token"

    assert _import_source(client).status_code == 403
    assert client.get("/api/v1/story/sources").status_code == 403
