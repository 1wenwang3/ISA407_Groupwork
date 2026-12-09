from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import SubtitleCue  # noqa: F401  (registers the ORM table)


@pytest.fixture()
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    token = "correct_token_" + ("x" * 40)
    token_path = tmp_path / ".local_service_token"
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_path))

    engine = create_engine(
        f"sqlite:///{tmp_path / 'test.db'}",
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


def _upload(
    client: TestClient,
    content: str | bytes,
    *,
    filename: str = "episode.srt",
    ep_id: str = "204577",
):
    data = content.encode("utf-8") if isinstance(content, str) else content
    return client.post(
        "/api/v1/subtitles/import",
        data={"ep_id": ep_id},
        files={"file": (filename, data, "text/plain")},
    )


def test_import_standard_srt_and_query(client: TestClient):
    source = (
        "1\n"
        "00:00:01,000 --> 00:00:03,500\n"
        "Hello there\n"
        "\n"
        "2\n"
        "00:01:00,250 --> 00:01:02,000\n"
        "Second cue\n"
    )

    resp = _upload(client, source)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ep_id"] == "204577"
    assert body["filename"] == "episode.srt"
    assert body["source_type"] == "uploaded_srt"
    assert body["detected_encoding"] == "utf-8"
    assert body["valid_count"] == 2
    assert body["imported_count"] == 2
    assert body["skipped_count"] == 0
    assert body["error_count"] == 0
    assert body["errors"] == []

    query = client.get("/api/v1/subtitles/204577")
    assert query.status_code == 200
    listing = query.json()
    assert listing["total"] == 2
    assert listing["limit"] == 200
    assert listing["offset"] == 0
    assert [item["start_time_ms"] for item in listing["items"]] == [1000, 60250]
    first = listing["items"][0]
    assert first["end_time_ms"] == 3500
    assert first["text"] == "Hello there"
    assert first["source_type"] == "uploaded_srt"
    assert first["subtitle_id"]
    assert first["spoiler_label"] is None
    assert first["spoiler_type"] is None
    assert first["target_start_time_ms"] is None


def test_import_standard_vtt_skips_header_and_notes(client: TestClient):
    source = (
        "WEBVTT\n"
        "Kind: captions\n"
        "Language: en\n"
        "\n"
        "NOTE this is a comment\n"
        "with another line\n"
        "\n"
        "cue-1\n"
        "00:00:00.000 --> 00:00:02.000 align:start\n"
        "Hello VTT\n"
        "\n"
        "00:01.000 --> 00:02.500\n"
        "Short timestamp\n"
    )

    resp = _upload(client, source, filename="episode.vtt")
    assert resp.status_code == 200
    body = resp.json()
    assert body["source_type"] == "uploaded_vtt"
    assert body["valid_count"] == 2
    assert body["imported_count"] == 2
    assert body["errors"] == []

    listing = client.get("/api/v1/subtitles/204577").json()
    assert [item["text"] for item in listing["items"]] == ["Hello VTT", "Short timestamp"]
    assert listing["items"][0]["start_time_ms"] == 0
    assert listing["items"][1]["start_time_ms"] == 1000
    assert listing["items"][1]["end_time_ms"] == 2500


def test_multiline_text_is_preserved(client: TestClient):
    source = (
        "1\n"
        "00:00:01,000 --> 00:00:04,000\n"
        "Line one\n"
        "Line two\n"
        "Line three\n"
    )

    resp = _upload(client, source)
    assert resp.status_code == 200

    item = client.get("/api/v1/subtitles/204577").json()["items"][0]
    assert item["text"] == "Line one\nLine two\nLine three"


def test_bom_crlf_and_blank_lines_are_normalized(client: TestClient):
    source = (
        "\ufeff1\r\n"
        "00:00:01,000 --> 00:00:02,000\r\n"
        "First\r\n"
        "\r\n"
        "\r\n"
        "2\r\n"
        "00:00:03,000 --> 00:00:04,000\r\n"
        "Second\r\n"
    )

    resp = _upload(client, source.encode("utf-8"))
    assert resp.status_code == 200
    assert resp.json()["valid_count"] == 2

    items = client.get("/api/v1/subtitles/204577").json()["items"]
    assert [item["text"] for item in items] == ["First", "Second"]


def test_utf16_subtitle_is_decoded(client: TestClient):
    source = (
        "1\n"
        "00:00:01,000 --> 00:00:02,000\n"
        "UTF16 text\n"
    )

    resp = _upload(client, source.encode("utf-16"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["detected_encoding"] == "utf-16-le"
    assert body["valid_count"] == 1

    item = client.get("/api/v1/subtitles/204577").json()["items"][0]
    assert item["text"] == "UTF16 text"


def test_invalid_timestamp_is_reported_but_valid_cues_import(client: TestClient):
    source = (
        "1\n"
        "00:00:01,000 --> 00:00:02,000\n"
        "Good one\n"
        "\n"
        "2\n"
        "00:00:xx,000 --> 00:00:03,000\n"
        "Bad timestamp\n"
        "\n"
        "3\n"
        "00:00:04,000 --> 00:00:05,000\n"
        "Good two\n"
    )

    resp = _upload(client, source)
    assert resp.status_code == 200
    body = resp.json()
    assert body["valid_count"] == 2
    assert body["imported_count"] == 2
    assert body["skipped_count"] == 1
    assert body["errors"][0]["block_index"] == 2
    assert body["errors"][0]["reason"] == "invalid timestamp"


def test_end_time_before_start_is_rejected(client: TestClient):
    source = (
        "1\n"
        "00:00:01,000 --> 00:00:02,000\n"
        "Good\n"
        "\n"
        "2\n"
        "00:00:05,000 --> 00:00:04,000\n"
        "Backwards\n"
    )

    resp = _upload(client, source)
    assert resp.status_code == 200
    body = resp.json()
    assert body["valid_count"] == 1
    assert body["skipped_count"] == 1
    assert body["errors"][0]["reason"] == "end time must be greater than start time"


def test_equal_start_and_end_is_rejected(client: TestClient):
    source = "1\n00:00:05,000 --> 00:00:05,000\nZero length\n"

    resp = _upload(client, source)
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["valid_count"] == 0
    assert detail["errors"][0]["reason"] == "end time must be greater than start time"


def test_empty_cue_text_is_rejected(client: TestClient):
    source = "1\n00:00:01,000 --> 00:00:02,000\n\n"

    resp = _upload(client, source)
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["valid_count"] == 0
    assert detail["errors"][0]["reason"] == "empty subtitle text"


def test_malformed_file_returns_parse_errors(client: TestClient):
    resp = _upload(client, "this is not a subtitle file\nat all\n", filename="bad.srt")
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["valid_count"] == 0
    assert detail["errors"]
    assert detail["errors"][0]["reason"] == "missing timestamp line"


def test_empty_file_is_rejected(client: TestClient):
    resp = _upload(client, b"", filename="empty.srt")
    assert resp.status_code == 400
    assert "empty" in resp.json()["detail"].lower()


def test_whitespace_only_file_is_rejected(client: TestClient):
    resp = _upload(client, "  \n\r\n\t\n", filename="blank.srt")
    assert resp.status_code == 400
    assert "empty" in resp.json()["detail"].lower()


def test_unsupported_format_is_rejected(client: TestClient):
    resp = _upload(client, "plain text without timestamps", filename="notes.txt")
    assert resp.status_code == 400
    assert "Unsupported subtitle format" in resp.json()["detail"]


def test_episode_isolation_and_query_order(client: TestClient):
    first_episode = (
        "1\n"
        "00:00:05,000 --> 00:00:06,000\n"
        "Late\n"
        "\n"
        "2\n"
        "00:00:01,000 --> 00:00:02,000\n"
        "Early\n"
    )
    second_episode = "1\n00:00:01,000 --> 00:00:02,000\nOther episode\n"

    assert _upload(client, first_episode, ep_id="111").status_code == 200
    assert _upload(client, second_episode, ep_id="222").status_code == 200

    first_listing = client.get("/api/v1/subtitles/111").json()
    second_listing = client.get("/api/v1/subtitles/222").json()
    assert first_listing["total"] == 2
    assert second_listing["total"] == 1
    assert [item["text"] for item in first_listing["items"]] == ["Early", "Late"]
    assert all(item["ep_id"] == "111" for item in first_listing["items"])
    assert second_listing["items"][0]["text"] == "Other episode"
    assert second_listing["items"][0]["ep_id"] == "222"

    page = client.get("/api/v1/subtitles/111", params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 2
    assert page["limit"] == 1
    assert page["offset"] == 1
    assert [item["text"] for item in page["items"]] == ["Late"]

    unknown = client.get("/api/v1/subtitles/999").json()
    assert unknown["total"] == 0
    assert unknown["items"] == []


def test_subtitle_file_size_limit(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "max_subtitle_file_bytes", 10)

    resp = _upload(client, "1\n" + ("x" * 100), filename="big.srt")
    assert resp.status_code == 400
    assert "size limit" in resp.json()["detail"]


def test_import_requires_token(client: TestClient):
    del client.headers["X-Local-Token"]

    resp = _upload(client, "1\n00:00:01,000 --> 00:00:02,000\nHello\n")
    assert resp.status_code == 401

    query = client.get("/api/v1/subtitles/204577")
    assert query.status_code == 401


def test_import_rejects_wrong_token(client: TestClient):
    client.headers["X-Local-Token"] = "wrong-token"

    resp = _upload(client, "1\n00:00:01,000 --> 00:00:02,000\nHello\n")
    assert resp.status_code == 403

    query = client.get("/api/v1/subtitles/204577")
    assert query.status_code == 403


def test_blank_ep_id_is_rejected(client: TestClient):
    resp = _upload(
        client,
        "1\n00:00:01,000 --> 00:00:02,000\nHello\n",
        ep_id="   ",
    )
    assert resp.status_code == 400
    assert "ep_id" in resp.json()["detail"]
