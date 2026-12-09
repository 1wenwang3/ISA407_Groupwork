"""Schemas for the normalized Bilibili danmaku dataset."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_SERIES_KEY = "unnatural_death_s1"


class DanmakuParseIssueOut(BaseModel):
    record_index: int
    reason: str


class DanmakuImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_key: str = Field(default=DEFAULT_SERIES_KEY, min_length=1, max_length=128)
    file_name: str | None = Field(default=None, max_length=255)
    episode_no: int | None = Field(default=None, ge=1)
    dry_run: bool = False
    require_verified_ep_id: bool = False


class DanmakuImportAllRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_key: str = Field(default=DEFAULT_SERIES_KEY, min_length=1, max_length=128)
    dry_run: bool = False
    require_verified_ep_id: bool = False


class DanmakuSampleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    series_id: int
    episode_id: int | None = None
    episode_no: int
    ep_id: str | None = None
    danmaku_id: str | None = None
    video_time_ms: int
    text: str
    normalized_text: str
    mode: int
    font_size: int | None = None
    color: int | None = None
    pool: int | None = None
    source_file: str
    source_record_index: int
    raw_attributes: dict[str, object]
    content_hash: str
    source_key: str
    label: str | None = None
    spoiler_type: str | None = None
    matched_event_id: int | None = None
    annotation_source: str | None = None
    annotation_evidence: str | None = None
    annotation_status: str
    created_at: datetime


class DanmakuSampleListResponse(BaseModel):
    series_key: str
    items: list[DanmakuSampleOut]
    total: int
    limit: int
    offset: int


class DanmakuImportResultOut(BaseModel):
    status: Literal["imported", "dry_run"]
    action: Literal[
        "inserted",
        "replaced",
        "unchanged",
        "dry_run_inserted",
        "dry_run_replaced",
        "dry_run_unchanged",
    ]
    series_key: str
    episode_no: int
    ep_id: str | None = None
    file_name: str
    file_sha256: str
    file_size_bytes: int
    previous_file_sha256: str | None = None
    raw_record_count: int
    parsed_count: int
    imported_count: int
    replaced_count: int = 0
    previous_record_count: int = 0
    updated_episode_link_count: int = 0
    empty_text_count: int
    invalid_record_count: int
    skipped_existing_count: int
    changed_source_count: int
    duplicate_content_count: int
    earliest_video_time_ms: int | None = None
    latest_video_time_ms: int | None = None
    mode_distribution: dict[str, int]
    pool_distribution: dict[str, int]
    unlabeled_count: int
    warnings: list[str]
    errors: list[DanmakuParseIssueOut]
    dry_run: bool


class DanmakuFileSkipOut(BaseModel):
    file_name: str
    episode_no: int | None = None
    reason: str


class DanmakuBatchImportResponse(BaseModel):
    series_key: str
    directory: str
    dry_run: bool
    expected_episode_nos: list[int]
    present_episode_nos: list[int]
    missing_episode_nos: list[int]
    invalid_episode_nos: list[int]
    results: list[DanmakuImportResultOut]
    skipped_files: list[DanmakuFileSkipOut]
    total_raw_record_count: int
    total_imported_count: int
    total_empty_text_count: int
    total_invalid_record_count: int
    total_skipped_existing_count: int
    total_changed_source_count: int
    total_unlabeled_count: int
    duplicate_import_detected: bool


class DanmakuEpisodeStatsOut(BaseModel):
    episode_no: int
    ep_id: str | None = None
    source_file: str | None = None
    source_file_sha256: str | None = None
    sample_count: int
    unlabeled_count: int
    labeled_count: int
    earliest_video_time_ms: int | None = None
    latest_video_time_ms: int | None = None
    mode_distribution: dict[str, int]
    pool_distribution: dict[str, int]


class DanmakuSourceFileQualityOut(BaseModel):
    file_name: str
    file_size_bytes: int
    sha256: str
    status: Literal["ok", "empty", "invalid_xml"]
    raw_record_count: int
    parsed_count: int
    empty_text_count: int
    invalid_record_count: int
    duplicate_content_count: int
    earliest_video_time_ms: int | None = None
    latest_video_time_ms: int | None = None
    mode_distribution: dict[str, int]
    pool_distribution: dict[str, int]
    error: str | None = None


class DanmakuSourceQualityOut(BaseModel):
    directory: str
    files_found: int
    raw_record_count: int
    parsed_count: int
    empty_text_count: int
    invalid_record_count: int
    duplicate_content_count: int
    files: list[DanmakuSourceFileQualityOut]


class DanmakuDatasetStatsOut(BaseModel):
    series_key: str
    total_samples: int
    labeled_count: int
    unlabeled_count: int
    episode_count: int
    duplicate_content_count: int
    missing_episode_nos: list[int]
    episodes: list[DanmakuEpisodeStatsOut]
    mode_distribution: dict[str, int]
    pool_distribution: dict[str, int]
    source_quality: DanmakuSourceQualityOut
