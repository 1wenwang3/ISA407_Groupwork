"""Schemas for the story-event review workbench.

The workbench reads and edits the imported v5 story events, stage candidates and
cross-episode reveal points. It never accepts ``raw_evidence`` or an ``event_id``
in an edit payload, and it never promotes a candidate into the formal event
``reveal_time_ms``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.story_event_taxonomy import (
    allowed_event_type_values,
    allowed_severity_values,
)
from app.services.story_timecode import parse_timecode_to_ms

DEFAULT_SERIES_KEY = "unnatural_death_s1"
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100

EventReviewStatus = Literal["draft", "confirmed", "rejected"]
CandidateReviewStatus = Literal["candidate", "confirmed", "rejected"]
RevealReviewStatus = Literal["needs_review", "confirmed", "rejected"]
ReviewAction = Literal["confirm", "reject", "reset"]
Severity = Literal["high", "medium", "low"]

STAGE_TYPES = ("主揭晓", "后续", "铺垫", "延续", "细化")
TRIGGER_SUGGESTIONS = ("独立触发点", "跟随本事件最早触发点")
REVEAL_KINDS = ("full", "hint", "prior_hint", "needs_review")


def _clean_required_text(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("value must not be blank")
    return cleaned


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _clean_string_list(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = str(item).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
    return cleaned


class _TimeFields(BaseModel):
    @field_validator(
        "trigger_time_ms",
        "window_start_ms",
        "window_end_ms",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def _parse_time(cls, value: object) -> int | None:
        try:
            return parse_timecode_to_ms(value)  # type: ignore[arg-type]
        except ValueError as exc:
            raise ValueError(str(exc)) from exc


class ReviewActionRequest(BaseModel):
    """A reviewed decision. ``reason`` is always required for the audit trail."""

    model_config = ConfigDict(extra="forbid")

    action: ReviewAction
    expected_version: int = Field(..., ge=1)
    reviewer: str = Field(..., min_length=1, max_length=128)
    reason: str = Field(..., min_length=1, max_length=2000)

    @field_validator("reviewer", "reason")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _clean_required_text(value)


class EventUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(..., ge=1)
    reviewer: str = Field(..., min_length=1, max_length=128)
    reason: str = Field(..., min_length=1, max_length=2000)

    event_description: str | None = Field(default=None, min_length=1)
    characters: list[str] | None = None
    keywords: list[str] | None = None
    event_type: str | None = Field(default=None, max_length=64)
    severity: Severity | None = None
    spoiler_content: str | None = None
    extraction_note: str | None = None

    @field_validator("reviewer", "reason")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _clean_required_text(value)

    @field_validator("event_description")
    @classmethod
    def _clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_required_text(value)

    @field_validator("event_type")
    @classmethod
    def _validate_event_type(cls, value: str | None) -> str | None:
        cleaned = _clean_optional_text(value)
        if cleaned is None:
            return None
        if cleaned not in allowed_event_type_values():
            raise ValueError(f"unsupported event_type: {cleaned}")
        return cleaned

    @field_validator("severity")
    @classmethod
    def _validate_severity(cls, value: str | None) -> str | None:
        cleaned = _clean_optional_text(value)
        if cleaned is None:
            return None
        if cleaned not in allowed_severity_values():
            raise ValueError(f"unsupported severity: {cleaned}")
        return cleaned

    @field_validator("characters", "keywords")
    @classmethod
    def _clean_list(cls, value: list[str] | None) -> list[str] | None:
        return _clean_string_list(value)

    @field_validator("spoiler_content", "extraction_note")
    @classmethod
    def _clean_optional(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @model_validator(mode="after")
    def _require_change(self) -> EventUpdateRequest:
        editable = {
            "event_description",
            "characters",
            "keywords",
            "event_type",
            "severity",
            "spoiler_content",
            "extraction_note",
        }
        if not (self.model_fields_set & editable):
            raise ValueError("at least one editable field is required")
        return self


class CandidateUpdateRequest(_TimeFields):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(..., ge=1)
    reviewer: str = Field(..., min_length=1, max_length=128)
    reason: str = Field(..., min_length=1, max_length=2000)

    stage_label: str | None = Field(default=None, max_length=2000)
    stage_type: str | None = None
    characters: list[str] | None = None
    trigger_time_ms: int | str | None = None
    window_start_ms: int | str | None = None
    window_end_ms: int | str | None = None
    trigger_line: str | None = None
    trigger_suggestion: str | None = None
    coverage: str | None = None
    evidence: str | None = None
    confidence: str | None = None
    boundary_note: str | None = None

    @field_validator("reviewer", "reason")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _clean_required_text(value)

    @field_validator("stage_type")
    @classmethod
    def _validate_stage_type(cls, value: str | None) -> str | None:
        cleaned = _clean_optional_text(value)
        if cleaned is not None and cleaned not in STAGE_TYPES:
            raise ValueError(f"unsupported stage_type: {cleaned}")
        return cleaned

    @field_validator("trigger_suggestion")
    @classmethod
    def _validate_trigger_suggestion(cls, value: str | None) -> str | None:
        cleaned = _clean_optional_text(value)
        if cleaned is not None and cleaned not in TRIGGER_SUGGESTIONS:
            raise ValueError(f"unsupported trigger_suggestion: {cleaned}")
        return cleaned

    @field_validator("confidence")
    @classmethod
    def _validate_confidence(cls, value: str | None) -> str | None:
        cleaned = _clean_optional_text(value)
        if cleaned is not None and cleaned not in ("高", "中高", "中", "低"):
            raise ValueError("confidence must be 高/中高/中/低")
        return cleaned

    @field_validator("characters")
    @classmethod
    def _clean_list(cls, value: list[str] | None) -> list[str] | None:
        return _clean_string_list(value)

    @field_validator(
        "stage_label",
        "trigger_line",
        "coverage",
        "evidence",
        "boundary_note",
    )
    @classmethod
    def _clean_optional(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @model_validator(mode="after")
    def _require_change(self) -> CandidateUpdateRequest:
        editable = {
            "stage_label",
            "stage_type",
            "characters",
            "trigger_time_ms",
            "window_start_ms",
            "window_end_ms",
            "trigger_line",
            "trigger_suggestion",
            "coverage",
            "evidence",
            "confidence",
            "boundary_note",
        }
        if not (self.model_fields_set & editable):
            raise ValueError("at least one editable field is required")
        return self


class RevealPointUpdateRequest(_TimeFields):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(..., ge=1)
    reviewer: str = Field(..., min_length=1, max_length=128)
    reason: str = Field(..., min_length=1, max_length=2000)

    ep_no: int | None = Field(default=None, ge=1, le=100)
    trigger_time_ms: int | str | None = None
    window_start_ms: int | str | None = None
    window_end_ms: int | str | None = None
    kind: str | None = None
    basis: str | None = None

    @field_validator("reviewer", "reason")
    @classmethod
    def _clean(cls, value: str) -> str:
        return _clean_required_text(value)

    @field_validator("kind")
    @classmethod
    def _validate_kind(cls, value: str | None) -> str | None:
        cleaned = _clean_optional_text(value)
        if cleaned is not None and cleaned not in REVEAL_KINDS:
            raise ValueError(f"unsupported reveal kind: {cleaned}")
        return cleaned

    @field_validator("basis")
    @classmethod
    def _clean_optional(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @model_validator(mode="after")
    def _require_change(self) -> RevealPointUpdateRequest:
        editable = {"ep_no", "trigger_time_ms", "window_start_ms", "window_end_ms", "kind", "basis"}
        if not (self.model_fields_set & editable):
            raise ValueError("at least one editable field is required")
        return self


class ReviewStageOut(BaseModel):
    candidate_id: str
    event_id: str
    subtitle_id: str
    ep_id: str
    stage_id: str | None = None
    stage_no: int | None = None
    stage_type: str | None = None
    stage_label: str | None = None
    characters: list[str] = Field(default_factory=list)
    trigger_time_ms: int | None = None
    window_start_ms: int
    window_end_ms: int
    candidate_start_time_ms: int
    candidate_end_time_ms: int
    trigger_line: str | None = None
    trigger_suggestion: str | None = None
    coverage: str | None = None
    evidence: str | None = None
    confidence: str | None = None
    boundary_note: str | None = None
    evidence_excerpt: str | None = None
    match_method: str
    score: float | None = None
    review_status: str
    reviewed_at: datetime | None = None
    created_at: datetime
    version: int
    is_continuation_follow: bool = False
    is_independent_trigger: bool = True
    effective_trigger_time_ms: int | None = None
    earliest_trigger_time_ms: int | None = None
    original: dict[str, object] | None = None
    has_changes: bool = False


class ReviewRevealPointOut(BaseModel):
    id: int
    event_id: str
    event_ep_no: int | None = None
    event_description: str | None = None
    level: int
    ep_no: int
    trigger_time_ms: int | None = None
    window_start_ms: int | None = None
    window_end_ms: int | None = None
    kind: str | None = None
    basis: str | None = None
    status: str
    evidence_status: str
    review_status: str
    source_stage_id: str | None = None
    raw_evidence_json: str | None = None
    version: int
    original: dict[str, object] | None = None
    has_changes: bool = False
    created_at: datetime
    updated_at: datetime


class ReviewAuditLogOut(BaseModel):
    id: int
    object_type: str
    object_id: str
    event_id: str | None = None
    action: str
    reviewer: str
    reason: str
    before_json: str | None = None
    after_json: str | None = None
    changed_fields_json: str | None = None
    created_at: datetime


class ReviewEventListItemOut(BaseModel):
    event_id: str
    series_key: str
    ep_no: int
    event_index: int | None = None
    event_description: str
    event_type: str
    characters: list[str] = Field(default_factory=list)
    severity: str | None = None
    severity_source: str | None = None
    review_status: str
    time_status: str
    stage_count: int
    confirmed_stage_count: int
    rejected_stage_count: int
    pending_stage_count: int
    review_progress_percent: float
    reveal_point_count: int
    confirmed_reveal_point_count: int
    version: int
    updated_at: datetime


class ReviewEventListResponse(BaseModel):
    series_key: str
    items: list[ReviewEventListItemOut]
    total: int
    limit: int
    offset: int


class ReviewEventDetailOut(ReviewEventListItemOut):
    keywords: list[str] = Field(default_factory=list)
    spoiler_content: str | None = None
    extraction_source: str
    confidence: float | None = None
    extraction_note: str | None = None
    reveal_time_ms: int | None = None
    reveal_end_ms: int | None = None
    raw_evidence: str | None = None
    raw_evidence_json: dict[str, object] | None = None
    created_at: datetime
    stages: list[ReviewStageOut] = Field(default_factory=list)
    reveal_points: list[ReviewRevealPointOut] = Field(default_factory=list)
    audit_logs: list[ReviewAuditLogOut] = Field(default_factory=list)


class ReviewRevealPointListResponse(BaseModel):
    series_key: str
    items: list[ReviewRevealPointOut]
    total: int
    limit: int
    offset: int


class ReviewEpisodeStatsOut(BaseModel):
    ep_no: int
    event_count: int
    stage_count: int
    confirmed_stage_count: int
    rejected_stage_count: int
    pending_stage_count: int
    reveal_point_count: int
    reveal_confirmed_count: int
    reveal_needs_review_count: int
    reveal_rejected_count: int
    reveal_unverified_count: int


class ReviewStatsOut(BaseModel):
    series_key: str
    total_events: int
    total_stages: int
    total_reveal_points: int
    event_review_status_counts: dict[str, int]
    stage_review_status_counts: dict[str, int]
    reveal_review_status_counts: dict[str, int]
    by_episode: list[ReviewEpisodeStatsOut]
