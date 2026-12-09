from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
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
from app.schemas.story import EpisodeMappingCreateRequest
from app.services.story_event_excel_import import (
    EpisodeMappingMismatchError,
    ExistingEventConflictError,
    MissingVerifiedMappingForImportError,
    StoryEventExcelImportService,
    read_manual_event_workbook,
)
from app.services.story_service import StoryService

SERIES_KEY = "unnatural_death_s1"
EP_ID = "204577"
STORY_FILE = (
    Path(__file__).parent / "fixtures" / "story_source_sample.md"
)
EVENTS_FILE = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "subtitles"
    / "ep_events"
    / "ep01.xlsx"
)


@pytest.fixture()
def db(tmp_path) -> Iterator[Session]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'manual_events_test.db'}",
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


def _prepare_episode(
    db: Session,
    *,
    with_mapping: bool = True,
    mapping_ep_id: str = EP_ID,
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
                ep_id=mapping_ep_id,
                evidence="explicit verified test mapping",
                verified=True,
            ),
        )


def _service() -> StoryEventExcelImportService:
    return StoryEventExcelImportService()


def test_workbook_parser_preserves_all_windows_segments_notes_and_confidence():
    workbook = read_manual_event_workbook(EVENTS_FILE)

    assert workbook.file_name == "ep01.xlsx"
    assert len(workbook.file_sha256) == 64
    assert workbook.sheet_names == ("第一集事件区间", "分段明细", "使用说明")
    assert len(workbook.events) == 6
    assert len(workbook.notes) == 6
    assert [event.event_id for event in workbook.events] == [
        "E0101",
        "E0102",
        "E0103",
        "E0104",
        "E0105",
        "E0106",
    ]
    assert [len(event.windows) for event in workbook.events] == [2, 2, 3, 3, 5, 4]
    assert [len(event.segments) for event in workbook.events] == [2, 2, 3, 3, 5, 4]

    e0105 = workbook.events[4]
    assert e0105.confidence == "高"
    assert len(e0105.windows) == 5
    assert e0105.windows[0].start_sec == 1817
    assert e0105.windows[0].end_sec == 2019
    assert e0105.windows[-1].label == "医院公开承认"
    assert "机场检疫" in e0105.boundary_note
    assert "MERS" in e0105.segments[0].subtitle_evidence


def test_import_writes_events_and_candidates_without_reveal_times(db: Session):
    _prepare_episode(db)

    result = _service().import_episode_events(
        db,
        file_path=EVENTS_FILE,
        series_key=SERIES_KEY,
        ep_no=1,
        expected_ep_id=EP_ID,
    )

    assert result.imported_events == 6
    assert result.imported_candidates == 19
    assert result.skipped_events == 0
    assert result.skipped_candidates == 0
    assert result.ep_id == EP_ID
    assert result.candidate_counts == {
        "E0101": 2,
        "E0102": 2,
        "E0103": 3,
        "E0104": 3,
        "E0105": 5,
        "E0106": 4,
    }

    events = list(
        db.scalars(
            select(StoryEvent)
            .where(StoryEvent.series_key == SERIES_KEY, StoryEvent.ep_no == 1)
            .order_by(StoryEvent.event_id)
        )
    )
    assert [event.event_id for event in events] == [
        "E0101",
        "E0102",
        "E0103",
        "E0104",
        "E0105",
        "E0106",
    ]
    for event in events:
        assert event.extraction_source == "manual_excel_annotation"
        assert event.review_status == "draft"
        assert event.time_status == "unverified"
        assert event.reveal_time_ms is None
        assert event.reveal_end_ms is None
        assert event.spoiler_type == "plot_twist"
        provenance = json.loads(event.raw_evidence or "{}")
        assert provenance["source"] == "manual_excel_annotation"
        assert provenance["source_kind"] == "manual_annotation"
        assert provenance["source_file_name"] == "ep01.xlsx"
        assert provenance["original_event_id"] == event.event_id
        assert provenance["review_status"] == "draft"
        assert provenance["time_status"] == "unverified"
        assert provenance["workbook_notes"]

    e0101 = events[0]
    e0101_provenance = json.loads(e0101.raw_evidence or "{}")
    assert e0101_provenance["windows_json"] == (
        '[{"start":"03:01","end":"04:04","start_sec":181,"end_sec":244,'
        '"label":"家属提出质疑"},{"start":"06:28","end":"07:09",'
        '"start_sec":388,"end_sec":429,"label":"猝死及警方判定"}]'
    )
    assert len(e0101_provenance["windows"]) == 2
    assert len(e0101_provenance["segments"]) == 2
    assert e0101_provenance["confidence"] == "高"
    assert e0101_provenance["confidence_score"] == 0.9
    assert "中间UDI介绍" in e0101_provenance["boundary_note"]

    e0104 = events[3]
    e0104_provenance = json.loads(e0104.raw_evidence or "{}")
    assert e0104_provenance["confidence"] == "中高"
    assert e0104_provenance["confidence_score"] == 0.75
    assert e0104.confidence == 0.75

    candidates = list(
        db.scalars(
            select(StoryEventTimeCandidate).order_by(
                StoryEventTimeCandidate.event_id,
                StoryEventTimeCandidate.candidate_start_time_ms,
            )
        )
    )
    assert len(candidates) == 19
    counts_by_event: dict[str, int] = {}
    for candidate in candidates:
        counts_by_event[candidate.event_id] = counts_by_event.get(candidate.event_id, 0) + 1
        assert candidate.ep_id == EP_ID
        assert candidate.match_method == "manual_excel_window"
        assert candidate.review_status == "candidate"
        assert candidate.candidate_end_time_ms > candidate.candidate_start_time_ms
        assert candidate.subtitle_id.startswith(f"manual:{candidate.event_id}:w")
    assert counts_by_event == {
        "E0101": 2,
        "E0102": 2,
        "E0103": 3,
        "E0104": 3,
        "E0105": 5,
        "E0106": 4,
    }

    e0105_first = next(
        candidate
        for candidate in candidates
        if candidate.event_id == "E0105" and candidate.candidate_start_time_ms == 1_817_000
    )
    assert e0105_first.candidate_end_time_ms == 2_019_000
    assert "MERS" in (e0105_first.evidence_excerpt or "")

    assert _count(db, StoryEventTimeCandidate) == 19
    assert _count(db, SubtitleCue) == 0


def test_dry_run_and_reimport_are_idempotent(db: Session):
    _prepare_episode(db)

    dry_run = _service().import_episode_events(
        db,
        file_path=EVENTS_FILE,
        series_key=SERIES_KEY,
        ep_no=1,
        expected_ep_id=EP_ID,
        dry_run=True,
    )
    assert dry_run.imported_events == 0
    assert dry_run.imported_candidates == 0
    assert dry_run.would_import_events == 6
    assert dry_run.would_import_candidates == 19
    assert _count(db, StoryEvent) == 0
    assert _count(db, StoryEventTimeCandidate) == 0

    first = _service().import_episode_events(
        db,
        file_path=EVENTS_FILE,
        series_key=SERIES_KEY,
        ep_no=1,
        expected_ep_id=EP_ID,
    )
    second = _service().import_episode_events(
        db,
        file_path=EVENTS_FILE,
        series_key=SERIES_KEY,
        ep_no=1,
        expected_ep_id=EP_ID,
    )

    assert first.imported_events == 6
    assert second.imported_events == 0
    assert second.skipped_events == 6
    assert second.skipped_candidates == 19
    assert _count(db, StoryEvent) == 6
    assert _count(db, StoryEventTimeCandidate) == 19


def test_existing_event_from_different_source_is_not_overwritten(db: Session):
    _prepare_episode(db)
    episode = StoryRepository().get_episode(db, series_key=SERIES_KEY, ep_no=1)
    assert episode is not None
    StoryRepository().create_event(
        db,
        event={
            "event_id": "E0101",
            "story_episode_id": episode.id,
            "series_key": SERIES_KEY,
            "ep_no": 1,
            "event_index": None,
            "event_description": "existing unrelated event",
            "characters": [],
            "keywords": [],
            "spoiler_type": "plot_twist",
            "raw_evidence": json.dumps({"source": "other"}),
            "extraction_source": "manual",
            "confidence": None,
            "review_status": "draft",
            "reveal_time_ms": None,
            "reveal_end_ms": None,
            "time_status": "unverified",
            "extraction_note": None,
        },
    )

    with pytest.raises(ExistingEventConflictError):
        _service().import_episode_events(
            db,
            file_path=EVENTS_FILE,
            series_key=SERIES_KEY,
            ep_no=1,
            expected_ep_id=EP_ID,
        )

    assert _count(db, StoryEvent) == 1
    existing = StoryRepository().get_event_by_event_id(db, event_id="E0101")
    assert existing is not None
    assert existing.event_description == "existing unrelated event"
    assert _count(db, StoryEventTimeCandidate) == 0


def test_missing_mapping_or_unexpected_ep_id_is_rejected(db: Session):
    _prepare_episode(db, with_mapping=False)
    with pytest.raises(MissingVerifiedMappingForImportError):
        _service().import_episode_events(
            db,
            file_path=EVENTS_FILE,
            series_key=SERIES_KEY,
            ep_no=1,
            expected_ep_id=EP_ID,
        )

    _prepare_episode(db, mapping_ep_id="999999")
    with pytest.raises(EpisodeMappingMismatchError):
        _service().import_episode_events(
            db,
            file_path=EVENTS_FILE,
            series_key=SERIES_KEY,
            ep_no=1,
            expected_ep_id=EP_ID,
        )
    assert _count(db, StoryEvent) == 0


def _count(db: Session, model: type[object]) -> int:
    return int(db.scalar(select(func.count()).select_from(model)) or 0)
