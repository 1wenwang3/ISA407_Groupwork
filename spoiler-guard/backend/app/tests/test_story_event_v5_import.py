from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.db.migrations import ensure_story_event_v5_schema
from app.models import (  # noqa: F401  (register ORM tables)
    DanmakuHumanReview,
    DanmakuSample,
    EpisodeMapping,
    Series,
    StoryEpisode,
    StoryEvent,
    StoryEventRevealPoint,
    StoryEventTimeCandidate,
    StorySource,
    SubtitleCue,
)
from app.schemas.story import EpisodeMappingCreateRequest
from app.services.story_event_v5_import import (
    StoryEventV5ImportService,
    WorkbookFormatError,
    read_v5_event_workbook,
)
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


@pytest.fixture()
def db(tmp_path) -> Iterator[Session]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'v5_events_test.db'}",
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


def _prepare_series(db: Session) -> None:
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
                evidence="explicit verified test mapping",
                verified=True,
            ),
        )


def _episode(db: Session, ep_no: int) -> StoryEpisode:
    episode = db.scalar(
        select(StoryEpisode).where(
            StoryEpisode.series_key == SERIES_KEY, StoryEpisode.ep_no == ep_no
        )
    )
    assert episode is not None
    return episode


def _count(db: Session, model) -> int:  # type: ignore[no-untyped-def]
    return int(db.scalar(select(func.count()).select_from(model)) or 0)


def test_v5_workbook_parser_reports_full_dataset() -> None:
    assert V5_WORKBOOK.is_file(), f"Missing test fixture: {V5_WORKBOOK}"
    workbook = read_v5_event_workbook(V5_WORKBOOK)

    assert workbook.file_sha256 == V5_SHA256
    assert workbook.sheet_names == ("阶段总表", "使用说明")
    assert len(workbook.notes) == 7
    assert len(workbook.events) == 53
    assert len(workbook.stages) == 161

    events_by_episode: dict[int, int] = {}
    stages_by_episode: dict[int, int] = {}
    for event in workbook.events:
        events_by_episode[event.episode_no] = events_by_episode.get(event.episode_no, 0) + 1
    for stage in workbook.stages:
        stages_by_episode[stage.episode_no] = stages_by_episode.get(stage.episode_no, 0) + 1
    assert events_by_episode == {
        1: 6,
        2: 7,
        3: 5,
        4: 5,
        5: 5,
        6: 5,
        7: 4,
        8: 5,
        9: 5,
        10: 6,
    }
    assert stages_by_episode == {
        1: 22,
        2: 19,
        3: 12,
        4: 14,
        5: 13,
        6: 16,
        7: 14,
        8: 14,
        9: 17,
        10: 20,
    }

    stage = next(item for item in workbook.stages if item.stage_id == "E0904-S5")
    assert stage.window_start == "33:02"
    assert stage.window_start_sec == 1982
    assert stage.raw_window_start_sec == 2063
    assert stage.trigger_sec == 2076
    assert stage.window_end_sec == 2078
    assert stage.time_correction is not None
    assert stage.time_correction["raw_sec"] == 2063
    assert stage.time_correction["effective_sec"] == 1982

    event = next(item for item in workbook.events if item.event_id == "E0905")
    assert event.spoiler_type != "plot_twist"
    assert event.reveal_points
    assert all(spec["level"] >= 1 for spec in event.reveal_points)


def test_v5_import_dry_run_writes_nothing(db: Session) -> None:
    _prepare_series(db)

    result = StoryEventV5ImportService().import_workbook(
        db,
        file_path=V5_WORKBOOK,
        series_key=SERIES_KEY,
        expected_sha256=V5_SHA256,
        expected_ep_ids=EP_IDS,
        dry_run=True,
    )

    assert result.dry_run is True
    assert result.applied is False
    assert result.total_events == 53
    assert result.total_stages == 161
    assert result.imported_events == 0
    assert result.imported_candidates == 0
    assert result.imported_reveal_points == 0
    assert _count(db, StoryEvent) == 0
    assert _count(db, StoryEventTimeCandidate) == 0
    assert _count(db, StoryEventRevealPoint) == 0


def test_v5_import_applies_full_dataset_without_reveal_times(db: Session) -> None:
    _prepare_series(db)

    result = StoryEventV5ImportService().import_workbook(
        db,
        file_path=V5_WORKBOOK,
        series_key=SERIES_KEY,
        expected_sha256=V5_SHA256,
        expected_ep_ids=EP_IDS,
        dry_run=False,
        replace_existing=True,
    )

    assert result.applied is True
    assert result.deleted_events == 0
    assert result.imported_events == 53
    assert result.imported_candidates == 161
    assert result.imported_reveal_points == 14
    assert _count(db, StoryEvent) == 53
    assert _count(db, StoryEventTimeCandidate) == 161
    assert _count(db, StoryEventRevealPoint) == 14
    assert _count(db, SubtitleCue) == 0

    events = list(db.scalars(select(StoryEvent)))
    assert {event.event_id for event in events} >= {"E0101", "E0904", "E1006"}
    for event in events:
        assert event.review_status == "draft"
        assert event.time_status == "unverified"
        assert event.reveal_time_ms is None
        assert event.reveal_end_ms is None
        assert event.extraction_source == "manual_excel_annotation"
        assert event.spoiler_type != "plot_twist" or event.event_id in {
            "E0302",
            "E0505",
            "E0703",
            "E0704",
            "E0802",
            "E1001",
            "E1003",
        }
        provenance = json.loads(event.raw_evidence or "{}")
        assert provenance["source_kind"] == "manual_annotation_v5_stage_workbook"
        assert provenance["source_file_sha256"] == V5_SHA256
        assert provenance["spoiler_type_status"] == "needs_review"

    candidates = list(db.scalars(select(StoryEventTimeCandidate)))
    assert len(candidates) == 161
    for candidate in candidates:
        assert candidate.review_status == "candidate"
        assert candidate.match_method == "manual_excel_stage_window"
        assert candidate.stage_id is not None
        assert candidate.candidate_end_time_ms > candidate.candidate_start_time_ms
        assert candidate.trigger_time_ms is not None
        assert (
            candidate.candidate_start_time_ms
            <= candidate.trigger_time_ms
            <= candidate.candidate_end_time_ms
        )

    empty_character_stages = {
        item.stage_id: item for item in candidates if item.stage_id in {"E0207-S1", "E0207-S3"}
    }
    assert set(empty_character_stages) == {"E0207-S1", "E0207-S3"}
    assert all(item.characters_json is None for item in empty_character_stages.values())

    e0904_s5 = next(item for item in candidates if item.stage_id == "E0904-S5")
    assert e0904_s5.candidate_start_time_ms == 1_982_000
    assert e0904_s5.trigger_time_ms == 2_076_000
    assert e0904_s5.candidate_end_time_ms == 2_078_000

    e0904 = next(event for event in events if event.event_id == "E0904")
    e0904_provenance = json.loads(e0904.raw_evidence or "{}")
    stage_provenance = next(
        stage
        for stage in e0904_provenance["stages"]
        if stage["stage_id"] == "E0904-S5"
    )
    assert stage_provenance["raw"]["window_start_sec"] == "2063"
    assert stage_provenance["raw_window_start_sec"] == 2063
    assert stage_provenance["effective_window_start_sec"] == 1982
    assert stage_provenance["time_correction"]["reason"]

    reveal_points = list(db.scalars(select(StoryEventRevealPoint)))
    assert {point.event_id for point in reveal_points} == {
        "E0804",
        "E0901",
        "E0902",
        "E0904",
        "E0905",
        "E1005",
    }
    assert all(point.status in {"unverified", "needs_review"} for point in reveal_points)
    assert all(point.status != "confirmed" for point in reveal_points)


def test_v5_import_preserves_human_review_and_danmaku_rows(db: Session) -> None:
    _prepare_series(db)
    episode = _episode(db, 1)
    series = db.scalar(select(Series).where(Series.series_key == SERIES_KEY))
    assert series is not None

    old_event = StoryEvent(
        event_id="E0101",
        story_episode_id=episode.id,
        series_key=SERIES_KEY,
        ep_no=1,
        event_index=1,
        event_description="旧版事件",
        spoiler_type="plot_twist",
        extraction_source="manual_excel_annotation",
        review_status="draft",
        time_status="unverified",
    )
    db.add(old_event)
    db.flush()

    sample = DanmakuSample(
        series_id=series.id,
        episode_id=episode.id,
        episode_no=1,
        ep_id=EP_IDS[1],
        video_time_ms=1000,
        text="测试弹幕",
        normalized_text="测试弹幕",
        mode=1,
        source_file="x.xml",
        source_record_index=0,
        raw_attributes={},
        content_hash="a" * 64,
        source_key="test",
        matched_event_id=old_event.id,
    )
    db.add(sample)
    db.flush()

    review = DanmakuHumanReview(
        danmaku_sample_id=sample.id,
        series_id=series.id,
        episode_no=1,
        ep_id=EP_IDS[1],
        label="spoiler",
        matched_event_id=old_event.event_id,
        review_status="confirmed",
        review_action="accepted",
        reviewer="tester",
    )
    db.add(review)
    db.commit()
    review_id = review.id
    sample_id = sample.id

    result = StoryEventV5ImportService().import_workbook(
        db,
        file_path=V5_WORKBOOK,
        series_key=SERIES_KEY,
        expected_sha256=V5_SHA256,
        expected_ep_ids=EP_IDS,
        dry_run=False,
        replace_existing=True,
    )

    assert result.deleted_events == 1
    assert result.deleted_candidates == 0
    assert result.imported_events == 53
    assert result.human_review_links_checked == 1
    assert result.human_review_links_preserved == 1
    assert result.human_review_links_nulled == 0

    assert _count(db, DanmakuHumanReview) == 1
    assert _count(db, DanmakuSample) == 1
    refreshed_review = db.get(DanmakuHumanReview, review_id)
    assert refreshed_review is not None
    assert refreshed_review.label == "spoiler"
    assert refreshed_review.reviewer == "tester"
    assert refreshed_review.matched_event_id == "E0101"

    refreshed_sample = db.get(DanmakuSample, sample_id)
    assert refreshed_sample is not None
    new_event = db.scalar(select(StoryEvent).where(StoryEvent.event_id == "E0101"))
    assert new_event is not None
    assert refreshed_sample.matched_event_id == new_event.id


def test_v5_import_requires_explicit_replace_opt_in(db: Session) -> None:
    _prepare_series(db)
    episode = _episode(db, 1)
    db.add(
        StoryEvent(
            event_id="E0101",
            story_episode_id=episode.id,
            series_key=SERIES_KEY,
            ep_no=1,
            event_index=1,
            event_description="旧版事件",
            spoiler_type="plot_twist",
            extraction_source="manual_excel_annotation",
        )
    )
    db.commit()

    with pytest.raises(WorkbookFormatError, match="replace_existing"):
        StoryEventV5ImportService().import_workbook(
            db,
            file_path=V5_WORKBOOK,
            series_key=SERIES_KEY,
            dry_run=False,
            replace_existing=False,
        )


def test_v5_import_failure_rolls_back_rebuild(db: Session, monkeypatch) -> None:
    _prepare_series(db)
    episode = _episode(db, 1)
    db.add(
        StoryEvent(
            event_id="E0101",
            story_episode_id=episode.id,
            series_key=SERIES_KEY,
            ep_no=1,
            event_index=1,
            event_description="旧版事件",
            spoiler_type="plot_twist",
            extraction_source="manual_excel_annotation",
        )
    )
    db.commit()

    import app.services.story_event_v5_import as module

    def _broken_count(db: Session, series_key: str) -> int:
        return 999

    monkeypatch.setattr(module, "_count_events", _broken_count)

    with pytest.raises(RuntimeError, match="Event count mismatch"):
        StoryEventV5ImportService().import_workbook(
            db,
            file_path=V5_WORKBOOK,
            series_key=SERIES_KEY,
            dry_run=False,
            replace_existing=True,
        )

    # The old event must survive because the whole rebuild rolled back.
    event_ids = set(db.scalars(select(StoryEvent.event_id)))
    assert event_ids == {"E0101"}
    assert _count(db, StoryEvent) == 1
    assert _count(db, StoryEventTimeCandidate) == 0
    assert _count(db, StoryEventRevealPoint) == 0


def test_candidate_trigger_must_stay_inside_window(db: Session) -> None:
    _prepare_series(db)
    episode = _episode(db, 1)
    db.add(
        StoryEvent(
            event_id="E0101",
            story_episode_id=episode.id,
            series_key=SERIES_KEY,
            ep_no=1,
            event_index=1,
            event_description="事件",
            spoiler_type="plot_twist",
            extraction_source="manual_excel_annotation",
        )
    )
    db.commit()

    db.add(
        StoryEventTimeCandidate(
            candidate_id="bad",
            event_id="E0101",
            subtitle_id="manual:bad",
            ep_id=EP_IDS[1],
            candidate_start_time_ms=1000,
            candidate_end_time_ms=2000,
            match_method="manual_excel_stage_window",
            trigger_time_ms=3000,
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_reveal_point_event_level_is_unique(db: Session) -> None:
    _prepare_series(db)
    episode = _episode(db, 1)
    db.add(
        StoryEvent(
            event_id="E0101",
            story_episode_id=episode.id,
            series_key=SERIES_KEY,
            ep_no=1,
            event_index=1,
            event_description="事件",
            spoiler_type="plot_twist",
            extraction_source="manual_excel_annotation",
        )
    )
    db.commit()

    db.add(
        StoryEventRevealPoint(event_id="E0101", level=1, ep_no=1, status="unverified")
    )
    db.commit()
    db.add(
        StoryEventRevealPoint(event_id="E0101", level=1, ep_no=2, status="needs_review")
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_additive_migration_is_idempotent(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'migration_test.db'}")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            'CREATE TABLE "story_event_time_candidates" ('
            '"id" INTEGER PRIMARY KEY AUTOINCREMENT, '
            '"candidate_id" VARCHAR(64) NOT NULL UNIQUE, '
            '"event_id" VARCHAR(64) NOT NULL, '
            '"subtitle_id" VARCHAR(64) NOT NULL, '
            '"ep_id" VARCHAR(64) NOT NULL, '
            '"candidate_start_time_ms" INTEGER NOT NULL, '
            '"candidate_end_time_ms" INTEGER NOT NULL, '
            '"evidence_excerpt" TEXT, '
            '"match_method" VARCHAR(64) NOT NULL, '
            '"score" FLOAT, '
            '"review_status" VARCHAR(32) NOT NULL, '
            '"created_at" DATETIME NOT NULL, '
            '"reviewed_at" DATETIME'
            ")"
        )

    first = ensure_story_event_v5_schema(engine)
    second = ensure_story_event_v5_schema(engine)

    assert first["changed"] is True
    assert set(first["added_columns"]) == {
        "stage_id",
        "stage_no",
        "stage_type",
        "stage_label",
        "trigger_time_ms",
        "trigger_line",
        "trigger_suggestion",
        "characters_json",
    }
    assert "story_event_reveal_points" in inspect(engine).get_table_names()
    assert second["changed"] is False
    assert second["added_columns"] == []
    assert second["created_triggers"] == []

    with engine.connect() as connection:
        trigger_names = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'trigger' "
                    "AND name LIKE 'trg_story_time_candidate_trigger_%'"
                )
            )
        }
    assert trigger_names == {
        "trg_story_time_candidate_trigger_insert",
        "trg_story_time_candidate_trigger_update",
    }

    # The migrated table has no ALTER-able CHECK, so the trigger is the
    # enforcement point for the trigger-in-window rule.
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO story_event_time_candidates ("
                "candidate_id, event_id, subtitle_id, ep_id, "
                "candidate_start_time_ms, candidate_end_time_ms, "
                "match_method, review_status, created_at, trigger_time_ms"
                ") VALUES ('bad', 'E0101', 'manual:bad', '204577', "
                "1000, 2000, 'manual_excel_stage_window', 'candidate', "
                "'2026-01-01 00:00:00', 3000)"
            )
    engine.dispose()
