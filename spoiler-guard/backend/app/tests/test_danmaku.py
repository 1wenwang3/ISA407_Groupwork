from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (  # noqa: F401  (register ORM tables)
    DanmakuSample,
    DanmakuSourceFile,
    EpisodeMapping,
    Series,
    StoryEpisode,
    StoryEvent,
    StorySource,
)
from app.repositories.danmaku_repository import DanmakuRepository
from app.schemas.story import EpisodeMappingCreateRequest
from app.services.danmaku_parser import DanmakuXMLParseError, parse_danmaku_xml
from app.services.danmaku_service import (
    DanmakuEpIdRequiredError,
    DanmakuNoValidRecordsError,
    DanmakuService,
)
from app.services.story_service import StoryService

SERIES_KEY = "unnatural_death_s1"
UID_SENTINEL = "UID_SENTINEL_VALUE"
STORY_FILE = (
    Path(__file__).parent / "fixtures" / "story_source_sample.md"
)


@pytest.fixture()
def db(tmp_path) -> Iterator[Session]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'danmaku_test.db'}",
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
def prepared_db(db: Session) -> Session:
    _prepare_story(db)
    return db


@pytest.fixture()
def danmaku_dir(tmp_path) -> Path:
    directory = tmp_path / "danmaku"
    directory.mkdir()
    return directory


@pytest.fixture()
def api_client(
    tmp_path,
    monkeypatch,
    danmaku_dir,
) -> Iterator[tuple[TestClient, sessionmaker, Path]]:
    token = "danmaku_token_" + ("x" * 40)
    token_path = tmp_path / ".local_service_token"
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_path))
    monkeypatch.setattr(settings, "danmaku_data_dir", str(danmaku_dir))

    engine = create_engine(
        f"sqlite:///{tmp_path / 'danmaku_api_test.db'}",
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
        _prepare_story(setup_db)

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
        yield client, testing_session, danmaku_dir
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def _prepare_story(db: Session) -> None:
    StoryService().import_markdown(
        db,
        series_key=SERIES_KEY,
        content=STORY_FILE.read_bytes(),
        file_name=STORY_FILE.name,
    )


def _p(
    *,
    video_time: str = "1.23400",
    mode: int = 1,
    font_size: int = 25,
    color: int = 16777215,
    timestamp: str = "1700000000",
    pool: int = 0,
    uid: str = UID_SENTINEL,
    danmaku_id: str = "10000000000000001",
    extra: str = "10",
) -> str:
    return (
        f"{video_time},{mode},{font_size},{color},{timestamp},{pool},"
        f"{uid},{danmaku_id},{extra}"
    )


def _xml(records: list[tuple[str, str]]) -> bytes:
    body = "".join(
        f"<d p={quoteattr(p)}>{escape(text)}</d>" for p, text in records
    )
    return f'<?xml version="1.0" encoding="UTF-8"?><i>{body}</i>'.encode("utf-8")


def _write_file(directory: Path, episode_no: int, content: bytes) -> Path:
    path = directory / f"ep{episode_no:02d}.danmaku.xml"
    path.write_bytes(content)
    return path


def _service() -> DanmakuService:
    return DanmakuService()


def test_parser_converts_decimal_seconds_to_integer_milliseconds():
    parsed = parse_danmaku_xml(
        _xml([(_p(video_time="1.23400"), "中文弹幕 & 颜文字 😭")])
    )

    assert parsed.total_records == 1
    assert parsed.invalid_record_count == 0
    record = parsed.records[0]
    assert record.video_time_ms == 1234
    assert record.mode == 1
    assert record.font_size == 25
    assert record.color == 16777215
    assert record.pool == 0
    assert record.text == "中文弹幕 & 颜文字 😭"
    assert record.normalized_text == "中文弹幕 & 颜文字 😭"


def test_parser_handles_xml_escapes_and_short_text_without_removing_it():
    parsed = parse_danmaku_xml(_xml([(_p(), "<3 & 好耶")]))

    assert parsed.records[0].text == "<3 & 好耶"
    assert parsed.records[0].normalized_text == "<3 & 好耶"


def test_parser_counts_empty_and_invalid_records_but_keeps_valid_ones():
    parsed = parse_danmaku_xml(
        _xml(
            [
                (_p(video_time="1.0"), "   "),
                (_p(video_time="-1.0"), "negative"),
                (_p(video_time="not-a-time"), "bad"),
                ("1,1,25", "too-few-fields"),
                (_p(video_time="2.0"), "valid"),
            ]
        )
    )

    assert parsed.total_records == 5
    assert parsed.empty_text_count == 1
    assert parsed.invalid_record_count == 3
    assert [record.text for record in parsed.records] == ["valid"]
    assert parsed.records[0].video_time_ms == 2000
    assert all(UID_SENTINEL not in issue.reason for issue in parsed.issues)


def test_parser_rejects_a_file_that_is_not_danmaku_xml():
    with pytest.raises(DanmakuXMLParseError):
        parse_danmaku_xml(b"<not-danmaku />")


def test_import_never_persists_the_bilibili_user_identifier(
    prepared_db: Session,
    danmaku_dir: Path,
):
    path = _write_file(danmaku_dir, 1, _xml([(_p(), "一条普通弹幕")]))

    result = _service().import_file(
        prepared_db,
        series_key=SERIES_KEY,
        file_path=path,
    )

    assert result.imported_count == 1
    sample = prepared_db.scalar(select(DanmakuSample))
    assert sample is not None
    raw = json.dumps(sample.raw_attributes, ensure_ascii=False)
    assert UID_SENTINEL not in raw
    assert UID_SENTINEL not in sample.text
    assert UID_SENTINEL not in sample.source_file
    assert not hasattr(sample, "uid")


def test_same_text_at_different_times_is_kept(
    prepared_db: Session,
    danmaku_dir: Path,
):
    path = _write_file(
        danmaku_dir,
        1,
        _xml(
            [
                (_p(video_time="1.00000", danmaku_id="id-1"), "哈哈"),
                (_p(video_time="2.00000", danmaku_id="id-2"), "哈哈"),
            ]
        ),
    )

    result = _service().import_file(
        prepared_db,
        series_key=SERIES_KEY,
        file_path=path,
    )

    assert result.imported_count == 2
    samples = list(prepared_db.scalars(select(DanmakuSample).order_by(DanmakuSample.id)).all())
    assert [sample.text for sample in samples] == ["哈哈", "哈哈"]
    assert [sample.video_time_ms for sample in samples] == [1000, 2000]


def test_identical_content_at_different_source_positions_is_not_deduplicated(
    prepared_db: Session,
    danmaku_dir: Path,
):
    same_record = (_p(video_time="1.00000", danmaku_id="same-id"), "重复内容")
    path = _write_file(danmaku_dir, 1, _xml([same_record, same_record]))

    result = _service().import_file(
        prepared_db,
        series_key=SERIES_KEY,
        file_path=path,
    )

    assert result.imported_count == 2
    assert result.duplicate_content_count == 1
    assert prepared_db.scalar(select(func.count(DanmakuSample.id))) == 2


def test_reimport_is_idempotent_and_does_not_duplicate_rows(
    prepared_db: Session,
    danmaku_dir: Path,
):
    path = _write_file(
        danmaku_dir,
        1,
        _xml(
            [
                (_p(video_time="1.0", danmaku_id="id-1"), "first"),
                (_p(video_time="2.0", danmaku_id="id-2"), "second"),
            ]
        ),
    )
    service = _service()

    first = service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path)
    second = service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path)

    assert first.imported_count == 2
    assert second.imported_count == 0
    assert second.action == "unchanged"
    assert second.skipped_existing_count == 2
    assert prepared_db.scalar(select(func.count(DanmakuSample.id))) == 2
    source_file = prepared_db.scalar(select(DanmakuSourceFile))
    assert source_file is not None
    assert source_file.file_sha256 == second.file_sha256
    assert source_file.parsed_record_count == 2
    assert source_file.last_action == "unchanged"


def test_source_change_replaces_only_the_matching_episode_and_file(
    prepared_db: Session,
    danmaku_dir: Path,
):
    path1 = _write_file(danmaku_dir, 1, _xml([(_p(danmaku_id="fixed-id"), "old text")]))
    path2 = _write_file(danmaku_dir, 2, _xml([(_p(danmaku_id="other-id"), "other episode")]))
    service = _service()
    service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path1)
    service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path2)

    path1.write_bytes(_xml([(_p(danmaku_id="fixed-id"), "new text")]))
    result = service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path1)

    assert result.action == "replaced"
    assert result.imported_count == 1
    assert result.replaced_count == 1
    assert result.changed_source_count == 1
    assert any("replaced 1 row" in warning for warning in result.warnings)
    ep1 = list(
        prepared_db.scalars(
            select(DanmakuSample).where(DanmakuSample.episode_no == 1)
        ).all()
    )
    ep2 = list(
        prepared_db.scalars(
            select(DanmakuSample).where(DanmakuSample.episode_no == 2)
        ).all()
    )
    assert [sample.text for sample in ep1] == ["new text"]
    assert [sample.text for sample in ep2] == ["other episode"]


def test_failed_source_replacement_rolls_back_existing_rows(
    prepared_db: Session,
    danmaku_dir: Path,
):
    path = _write_file(danmaku_dir, 1, _xml([(_p(danmaku_id="fixed-id"), "old text")]))
    service = _service()
    service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path)
    series = service._repository.get_series(prepared_db, series_key=SERIES_KEY)
    assert series is not None

    invalid_row = {
        "series_id": series.id,
        "episode_id": None,
        "episode_no": 1,
        "video_time_ms": 2000,
        "text": "bad",
        "normalized_text": "bad",
        "mode": 1,
        "source_file": path.name,
        "source_record_index": 1,
        "raw_attributes": {},
        "content_hash": "bad-hash",
        "source_key": "bad-key",
        "annotation_status": "unlabeled",
    }
    with pytest.raises(IntegrityError):
        DanmakuRepository().replace_source_file(
            prepared_db,
            series_id=series.id,
            source_file=path.name,
            rows=[invalid_row, invalid_row],
            source_file_data={
                "series_id": series.id,
                "episode_no": 1,
                "source_file": path.name,
                "file_sha256": "should-not-be-stored",
                "file_size_bytes": 1,
                "raw_record_count": 2,
                "parsed_record_count": 2,
                "last_action": "replaced",
            },
        )

    samples = list(prepared_db.scalars(select(DanmakuSample)).all())
    assert [sample.text for sample in samples] == ["old text"]


def test_import_without_story_episode_leaves_episode_id_null(
    db: Session,
    danmaku_dir: Path,
):
    db.add(Series(series_key=SERIES_KEY))
    db.commit()
    path = _write_file(danmaku_dir, 1, _xml([(_p(), "仅弹幕数据")]))

    result = _service().import_file(db, series_key=SERIES_KEY, file_path=path)

    assert result.action == "inserted"
    assert result.imported_count == 1
    sample = db.scalar(select(DanmakuSample))
    assert sample is not None
    assert sample.episode_id is None
    assert sample.episode_no == 1
    assert any("episode_id was left null" in warning for warning in result.warnings)


def test_unchanged_reimport_refreshes_only_the_episode_link(
    prepared_db: Session,
    danmaku_dir: Path,
):
    path = _write_file(danmaku_dir, 1, _xml([(_p(), "内容不变")]))
    service = _service()
    service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path)
    original = prepared_db.scalar(select(DanmakuSample))
    assert original is not None
    original_id = original.id
    assert original.ep_id is None

    StoryService().upsert_mapping(
        prepared_db,
        request=EpisodeMappingCreateRequest(
            series_key=SERIES_KEY,
            ep_no=1,
            ep_id="204577",
            evidence="user-provided verified test mapping",
            verified=True,
        ),
    )
    result = service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path)

    assert result.action == "unchanged"
    assert result.imported_count == 0
    assert result.updated_episode_link_count == 1
    sample = prepared_db.scalar(select(DanmakuSample))
    assert sample is not None
    assert sample.id == original_id
    assert sample.text == "内容不变"
    assert sample.ep_id == "204577"


def test_episode_link_refresh_is_scoped_to_the_imported_source_file(
    prepared_db: Session,
    danmaku_dir: Path,
):
    path = _write_file(danmaku_dir, 1, _xml([(_p(danmaku_id="main-id"), "main file")]))
    extra_path = danmaku_dir / "extra.danmaku.xml"
    extra_path.write_bytes(_xml([(_p(danmaku_id="extra-id"), "extra file")]))
    service = _service()
    service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path)
    service.import_file(
        prepared_db,
        series_key=SERIES_KEY,
        file_path=extra_path,
        episode_no=1,
    )
    StoryService().upsert_mapping(
        prepared_db,
        request=EpisodeMappingCreateRequest(
            series_key=SERIES_KEY,
            ep_no=1,
            ep_id="204577",
            evidence="user-provided verified test mapping",
            verified=True,
        ),
    )

    service.import_file(prepared_db, series_key=SERIES_KEY, file_path=path)

    by_file = {
        sample.source_file: sample
        for sample in prepared_db.scalars(select(DanmakuSample)).all()
    }
    assert by_file[path.name].ep_id == "204577"
    assert by_file[extra_path.name].ep_id is None


def test_import_leaves_annotation_fields_empty(
    prepared_db: Session,
    danmaku_dir: Path,
):
    path = _write_file(danmaku_dir, 1, _xml([(_p(), "未标注样本")]))

    _service().import_file(prepared_db, series_key=SERIES_KEY, file_path=path)

    sample = prepared_db.scalar(select(DanmakuSample))
    assert sample is not None
    assert sample.label is None
    assert sample.spoiler_type is None
    assert sample.matched_event_id is None
    assert sample.annotation_source is None
    assert sample.annotation_evidence is None
    assert sample.annotation_status == "unlabeled"
    assert prepared_db.scalar(select(func.count(StoryEvent.id))) == 0


def test_batch_imports_ten_episodes(prepared_db: Session, danmaku_dir: Path):
    for episode_no in range(1, 11):
        _write_file(
            danmaku_dir,
            episode_no,
            _xml([(_p(danmaku_id=f"id-{episode_no}"), f"第{episode_no}集")]),
        )

    result = _service().import_all(prepared_db, series_key=SERIES_KEY, directory=danmaku_dir)

    assert result.present_episode_nos == list(range(1, 11))
    assert result.missing_episode_nos == []
    assert result.invalid_episode_nos == []
    assert len(result.results) == 10
    assert result.total_imported_count == 10
    assert prepared_db.scalar(select(func.count(DanmakuSample.id))) == 10


def test_batch_reports_empty_and_malformed_files(
    prepared_db: Session,
    danmaku_dir: Path,
):
    for episode_no in range(1, 11):
        if episode_no == 5:
            content = b'<?xml version="1.0" encoding="UTF-8"?><i></i>'
        elif episode_no == 7:
            content = b"<i><d p='broken'></i>"
        else:
            content = _xml([(_p(danmaku_id=f"id-{episode_no}"), f"第{episode_no}集")])
        _write_file(danmaku_dir, episode_no, content)

    result = _service().import_all(prepared_db, series_key=SERIES_KEY, directory=danmaku_dir)

    assert result.invalid_episode_nos == [5, 7]
    assert len(result.skipped_files) == 2
    assert result.total_imported_count == 8
    assert "No valid danmaku records" in result.skipped_files[0].reason


def test_verified_mapping_is_the_only_source_of_ep_id(
    prepared_db: Session,
    danmaku_dir: Path,
):
    story_service = StoryService()
    story_service.upsert_mapping(
        prepared_db,
        request=EpisodeMappingCreateRequest(
            series_key=SERIES_KEY,
            ep_no=1,
            ep_id="999999",
            verified=False,
        ),
    )
    path = _write_file(danmaku_dir, 1, _xml([(_p(), "未验证映射")]))

    result = _service().import_file(
        prepared_db,
        series_key=SERIES_KEY,
        file_path=path,
    )

    assert result.ep_id is None
    sample = prepared_db.scalar(select(DanmakuSample))
    assert sample is not None
    assert sample.ep_id is None


def test_verified_mapping_sets_ep_id_without_guessing(
    prepared_db: Session,
    danmaku_dir: Path,
):
    StoryService().upsert_mapping(
        prepared_db,
        request=EpisodeMappingCreateRequest(
            series_key=SERIES_KEY,
            ep_no=1,
            ep_id="204577",
            evidence="user-provided verified test page",
            verified=True,
        ),
    )
    path = _write_file(danmaku_dir, 1, _xml([(_p(), "已验证映射")]))

    result = _service().import_file(
        prepared_db,
        series_key=SERIES_KEY,
        file_path=path,
    )

    assert result.ep_id == "204577"
    sample = prepared_db.scalar(select(DanmakuSample))
    assert sample is not None
    assert sample.ep_id == "204577"


def test_require_verified_ep_id_skips_unmapped_episode(
    prepared_db: Session,
    danmaku_dir: Path,
):
    path = _write_file(danmaku_dir, 1, _xml([(_p(), "无映射")]))

    with pytest.raises(DanmakuEpIdRequiredError):
        _service().import_file(
            prepared_db,
            series_key=SERIES_KEY,
            file_path=path,
            require_verified_ep_id=True,
        )

    assert prepared_db.scalar(select(func.count(DanmakuSample.id))) == 0


def test_empty_file_is_not_imported(prepared_db: Session, danmaku_dir: Path):
    path = _write_file(danmaku_dir, 1, b'<?xml version="1.0" encoding="UTF-8"?><i></i>')

    with pytest.raises(DanmakuNoValidRecordsError):
        _service().import_file(prepared_db, series_key=SERIES_KEY, file_path=path)


def test_pagination_and_filters(prepared_db: Session, danmaku_dir: Path):
    _write_file(
        danmaku_dir,
        1,
        _xml(
            [
                (_p(video_time="1.0", mode=1, danmaku_id="a"), "a"),
                (_p(video_time="2.0", mode=5, danmaku_id="b"), "b"),
                (_p(video_time="3.0", mode=1, danmaku_id="c"), "c"),
            ]
        ),
    )
    _write_file(danmaku_dir, 2, _xml([(_p(video_time="1.0", mode=1), "d")]))
    _service().import_all(prepared_db, series_key=SERIES_KEY, directory=danmaku_dir)

    listing = _service().list_samples(
        prepared_db,
        series_key=SERIES_KEY,
        episode_no=1,
        start_time_ms=1500,
        end_time_ms=3500,
        mode=1,
        annotation_status="unlabeled",
        unlabeled_only=False,
        limit=1,
        offset=0,
    )

    assert listing.total == 1
    assert listing.items[0].text == "c"
    assert listing.items[0].video_time_ms == 3000

    unlabeled = _service().list_samples(
        prepared_db,
        series_key=SERIES_KEY,
        episode_no=None,
        start_time_ms=None,
        end_time_ms=None,
        mode=None,
        annotation_status=None,
        unlabeled_only=True,
        limit=10,
        offset=0,
    )
    assert unlabeled.total == 4


def test_api_requires_token(api_client: tuple[TestClient, sessionmaker, Path]):
    client, _, _ = api_client
    del client.headers["X-Local-Token"]

    response = client.get("/api/v1/danmaku/stats")

    assert response.status_code == 401


def test_api_import_all_and_query_endpoints(
    api_client: tuple[TestClient, sessionmaker, Path],
):
    client, _, danmaku_dir = api_client
    _write_file(danmaku_dir, 1, _xml([(_p(), "第一条弹幕")]))
    _write_file(danmaku_dir, 2, _xml([(_p(mode=5), "第二条弹幕")]))

    response = client.post("/api/v1/danmaku/import-all", json={"series_key": SERIES_KEY})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total_imported_count"] == 2
    assert body["missing_episode_nos"] == list(range(3, 11))

    episodes = client.get("/api/v1/danmaku/episodes").json()
    assert len(episodes) == 10
    assert episodes[0]["sample_count"] == 1

    samples = client.get(
        "/api/v1/danmaku/samples",
        params={"episode_no": 1},
    ).json()
    assert samples["total"] == 1
    assert samples["items"][0]["label"] is None
    assert samples["items"][0]["matched_event_id"] is None
    assert samples["items"][0]["annotation_status"] == "unlabeled"
    assert UID_SENTINEL not in json.dumps(samples, ensure_ascii=False)

    unlabeled = client.get("/api/v1/danmaku/unlabeled").json()
    assert unlabeled["total"] == 2

    stats = client.get("/api/v1/danmaku/stats").json()
    assert stats["total_samples"] == 2
    assert stats["unlabeled_count"] == 2
    assert stats["source_quality"]["files_found"] == 2


def test_api_rejects_path_traversal(api_client: tuple[TestClient, sessionmaker, Path]):
    client, _, _ = api_client

    response = client.post(
        "/api/v1/danmaku/import",
        json={"series_key": SERIES_KEY, "file_name": "../outside.xml"},
    )

    assert response.status_code == 400
    assert "single XML filename" in response.json()["detail"]
