"""API schemas for subtitle import and timeline queries."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

SubtitleSourceType = Literal["uploaded_srt", "uploaded_vtt", "bilibili", "mock"]


class SubtitleParseError(BaseModel):
    block_index: int
    reason: str


class SubtitleImportResponse(BaseModel):
    ep_id: str
    filename: str | None
    source_type: SubtitleSourceType
    detected_encoding: str
    valid_count: int
    imported_count: int
    skipped_count: int
    error_count: int
    errors: list[SubtitleParseError]


class SubtitleCueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    subtitle_id: str
    ep_id: str
    start_time_ms: int
    end_time_ms: int
    text: str
    source_type: SubtitleSourceType
    created_at: datetime
    import_id: str
    source_file_name: str | None = None
    cue_index: int | None = None

    # Reserved for future annotation. Always null immediately after import.
    spoiler_label: bool | None = None
    spoiler_type: str | None = None
    target_start_time_ms: int | None = None
    target_end_time_ms: int | None = None
    annotation_evidence: str | None = None
    annotation_source: str | None = None
    annotation_updated_at: datetime | None = None


class SubtitleListResponse(BaseModel):
    ep_id: str
    items: list[SubtitleCueOut]
    total: int
    limit: int
    offset: int
