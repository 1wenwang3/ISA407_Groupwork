"""Schemas for story sources, episodes, mappings, events, and time candidates."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class StoryParseErrorOut(BaseModel):
    message: str
    line_no: int | None = None


class StoryEpisodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    story_episode_id: str
    series_key: str
    ep_no: int
    episode_title: str | None = None
    heading_text: str | None = None
    raw_text: str
    content_sha256: str
    char_start: int | None = None
    char_end: int | None = None
    parse_status: str
    created_at: datetime


class StorySourceImportResponse(BaseModel):
    source_id: str
    series_key: str
    title: str | None = None
    relative_path: str | None = None
    file_name: str | None = None
    content_sha256: str
    encoding: str
    parser_version: str
    imported: bool
    episode_count: int
    episodes: list[StoryEpisodeOut]
    errors: list[StoryParseErrorOut]


class StorySourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_id: str
    series_key: str
    title: str | None = None
    relative_path: str | None = None
    file_name: str | None = None
    content_sha256: str
    encoding: str
    parser_version: str
    source_kind: str
    imported_at: datetime
    active: bool


class EpisodeMappingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    series_key: str
    ep_no: int
    ep_id: str | None = None
    cid: str | None = None
    aid: str | None = None
    evidence: str | None = None
    verified: bool
    verified_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class EpisodeMappingCreateRequest(BaseModel):
    series_key: str = Field(..., min_length=1, max_length=128)
    ep_no: int = Field(..., ge=1)
    ep_id: str | None = Field(default=None, max_length=64)
    cid: str | None = Field(default=None, max_length=64)
    aid: str | None = Field(default=None, max_length=64)
    evidence: str | None = Field(default=None, max_length=2000)
    verified: bool = False


class StoryEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: str
    series_key: str
    ep_no: int
    event_index: int | None = None
    event_description: str
    characters: list[str]
    keywords: list[str]
    spoiler_type: str
    raw_evidence: str | None = None
    extraction_source: str
    confidence: float | None = None
    review_status: str
    reveal_time_ms: int | None = None
    reveal_end_ms: int | None = None
    time_status: str
    extraction_note: str | None = None
    created_at: datetime
    updated_at: datetime


class StoryEventCreateRequest(BaseModel):
    # This endpoint is for controlled/manual draft creation or future AI pipeline
    # ingestion. It never accepts reveal times.
    series_key: str = Field(..., min_length=1, max_length=128)
    ep_no: int = Field(..., ge=1)
    event_description: str = Field(..., min_length=1)
    characters: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    spoiler_type: str = Field(..., min_length=1, max_length=64)
    raw_evidence: str | None = None
    extraction_source: str = Field(default="manual", min_length=1, max_length=64)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    review_status: str = Field(default="draft", min_length=1, max_length=32)
    extraction_note: str | None = None


class StoryEventListResponse(BaseModel):
    series_key: str
    ep_no: int | None = None
    items: list[StoryEventOut]
    total: int


class StoryEventTimeCandidateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    candidate_id: str
    event_id: str
    subtitle_id: str
    ep_id: str
    candidate_start_time_ms: int
    candidate_end_time_ms: int
    evidence_excerpt: str | None = None
    match_method: str
    score: float | None = None
    review_status: str
    stage_id: str | None = None
    stage_no: int | None = None
    stage_type: str | None = None
    stage_label: str | None = None
    trigger_time_ms: int | None = None
    trigger_line: str | None = None
    trigger_suggestion: str | None = None
    characters_json: str | None = None
    created_at: datetime
    reviewed_at: datetime | None = None


class StoryEventTimeCandidateCreateRequest(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=64)
    subtitle_id: str = Field(..., min_length=1, max_length=64)
    ep_id: str = Field(..., min_length=1, max_length=64)
    candidate_start_time_ms: int = Field(..., ge=0)
    candidate_end_time_ms: int = Field(..., ge=0)
    evidence_excerpt: str | None = None
    match_method: str = Field(..., min_length=1, max_length=64)
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    review_status: str = Field(default="candidate", min_length=1, max_length=32)


class StoryEventTimeCandidateListResponse(BaseModel):
    event_id: str
    items: list[StoryEventTimeCandidateOut]
    total: int


class StoryEventManualImportResponse(BaseModel):
    """Result of importing a manually curated episode-event workbook."""

    series_key: str
    ep_no: int
    ep_id: str
    file_name: str
    file_sha256: str
    sheet_names: list[str]
    workbook_notes_count: int
    total_events: int
    total_windows: int
    imported_events: int
    imported_candidates: int
    skipped_events: int
    skipped_candidates: int
    would_import_events: int
    would_import_candidates: int
    event_ids: list[str]
    candidate_counts: dict[str, int]
    dry_run: bool


class StoryEventRevealPointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: str
    level: int
    ep_no: int
    trigger_time_ms: int | None = None
    window_start_ms: int | None = None
    window_end_ms: int | None = None
    kind: str | None = None
    basis: str | None = None
    status: str
    source_stage_id: str | None = None
    raw_evidence_json: str | None = None
    created_at: datetime
    updated_at: datetime


class StoryEventV5ImportResponse(BaseModel):
    """Result of the v5 stage-workbook parse/import/rebuild command."""

    series_key: str
    file_name: str
    file_sha256: str
    sheet_names: list[str]
    workbook_notes_count: int
    total_events: int
    total_stages: int
    events_by_episode: dict[str, int]
    stages_by_episode: dict[str, int]
    existing_events_before: int
    existing_candidates_before: int
    existing_reveal_points_before: int
    deleted_events: int
    deleted_candidates: int
    deleted_reveal_points: int
    imported_events: int
    imported_candidates: int
    imported_reveal_points: int
    events_by_episode_after: dict[str, int]
    candidates_by_episode_after: dict[str, int]
    human_review_links_checked: int
    human_review_links_preserved: int
    human_review_links_nulled: int
    time_corrections: list[dict[str, object]]
    cross_episode_events: list[str]
    dry_run: bool
    applied: bool
    backup_path: str | None = None
    backup_sha256: str | None = None
