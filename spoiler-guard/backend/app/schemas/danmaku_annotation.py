"""Schemas for danmaku AI pre-annotation and human review.

AI output is untrusted input. Every model response is validated here before it
is stored, and the stored AI row is kept separate from any human decision.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.story_event_taxonomy import allowed_event_type_values

DanmakuLabel = Literal["spoiler", "non_spoiler", "uncertain"]
AiReviewStatus = Literal["pending", "confirmed", "needs_review"]
ReviewAction = Literal["confirm", "modify", "needs_review"]

DEFAULT_SERIES_KEY = "unnatural_death_s1"
PREANNOTATION_EPISODE_NO = 1


def _validate_spoiler_type_value(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned not in allowed_event_type_values():
        raise ValueError(f"unsupported spoiler_type: {cleaned}")
    return cleaned


class DanmakuAnnotationDraft(BaseModel):
    """One validated AI judgement for one danmaku sample."""

    model_config = ConfigDict(extra="forbid")

    sample_id: int = Field(..., ge=1)
    label: DanmakuLabel
    spoiler_type: str | None = Field(default=None, max_length=64)
    matched_event_id: str | None = Field(default=None, max_length=64)
    confidence: float = Field(..., ge=0.0, le=1.0)
    reasoning: str = Field(..., min_length=1, max_length=300)
    evidence: str = Field(..., min_length=1, max_length=1000)

    @field_validator("spoiler_type")
    @classmethod
    def _validate_spoiler_type(cls, value: str | None) -> str | None:
        return _validate_spoiler_type_value(value)

    @model_validator(mode="after")
    def _validate_combination(self) -> DanmakuAnnotationDraft:
        if self.label == "non_spoiler" and (
            self.spoiler_type is not None or self.matched_event_id is not None
        ):
            raise ValueError(
                "non_spoiler results must not include spoiler_type or matched_event_id"
            )
        if self.label == "uncertain" and self.matched_event_id is not None:
            raise ValueError("uncertain results must leave matched_event_id null")
        return self


class DanmakuAnnotationBatchResult(BaseModel):
    """Validated model output for one batch."""

    model_config = ConfigDict(extra="forbid")

    items: list[DanmakuAnnotationDraft] = Field(default_factory=list)


class DanmakuAnnotationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_key: str = Field(default=DEFAULT_SERIES_KEY, min_length=1, max_length=128)
    episode_no: int = Field(default=PREANNOTATION_EPISODE_NO, ge=1)
    limit: int | None = Field(default=None, ge=1, le=7200)
    batch_size: int | None = Field(default=None, ge=1, le=100)


class DanmakuReviewRequest(BaseModel):
    """Explicit human decision for one AI pre-annotation."""

    model_config = ConfigDict(extra="forbid")

    action: ReviewAction
    label: DanmakuLabel | None = None
    spoiler_type: str | None = Field(default=None, max_length=64)
    matched_event_id: str | None = Field(default=None, max_length=64)
    reviewer: str = Field(..., min_length=1, max_length=128)
    note: str | None = Field(default=None, max_length=2000)

    @field_validator("reviewer")
    @classmethod
    def _clean_reviewer(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reviewer must not be blank")
        return cleaned

    @field_validator("spoiler_type")
    @classmethod
    def _validate_spoiler_type(cls, value: str | None) -> str | None:
        return _validate_spoiler_type_value(value)

    @model_validator(mode="after")
    def _validate_action_payload(self) -> DanmakuReviewRequest:
        if self.action == "modify" and self.label is None:
            raise ValueError("modify requires an explicit label")
        if self.action == "needs_review" and self.label not in (None, "uncertain"):
            raise ValueError("needs_review must use the uncertain label")
        if self.label in ("non_spoiler", "uncertain") and self.matched_event_id is not None:
            raise ValueError("non-spoiler/uncertain decisions must not link an event")
        return self


class DanmakuEventRef(BaseModel):
    event_id: str
    event_type: str | None = None
    description: str | None = None


class DanmakuAiAnnotationOut(BaseModel):
    id: int
    sample_id: int
    label: str
    spoiler_type: str | None = None
    matched_event_id: str | None = None
    matched_event: DanmakuEventRef | None = None
    confidence: float
    reasoning: str
    evidence: str
    review_status: str
    model_name: str
    prompt_version: str
    batch_id: str
    created_at: datetime


class DanmakuHumanReviewOut(BaseModel):
    id: int
    sample_id: int
    ai_annotation_id: int | None = None
    label: str
    spoiler_type: str | None = None
    matched_event_id: str | None = None
    matched_event: DanmakuEventRef | None = None
    review_status: str
    review_action: str
    reviewer: str
    review_note: str | None = None
    reviewed_at: datetime


class DanmakuAnnotationReviewItemOut(BaseModel):
    sample_id: int
    series_id: int
    episode_no: int
    ep_id: str | None = None
    video_time_ms: int
    text: str
    content_hash: str
    annotation_status: str
    ai: DanmakuAiAnnotationOut
    human_review: DanmakuHumanReviewOut | None = None


class DanmakuAnnotationListResponse(BaseModel):
    series_key: str
    episode_no: int
    items: list[DanmakuAnnotationReviewItemOut]
    total: int
    limit: int
    offset: int
    low_confidence_threshold: float


class DanmakuAnnotationRunOut(BaseModel):
    run_id: str
    series_key: str
    episode_no: int
    ep_id: str | None = None
    status: str
    ai_provider: str
    model_name: str
    prompt_version: str
    total_samples: int
    processed_samples: int
    succeeded_samples: int
    failed_samples: int
    skipped_samples: int
    deferred_samples: int
    batch_count: int
    error_message: str | None = None
    started_at: datetime
    finished_at: datetime | None = None


class DanmakuAnnotationRunListResponse(BaseModel):
    items: list[DanmakuAnnotationRunOut]
    total: int


class DanmakuAnnotationStatsOut(BaseModel):
    series_key: str
    episode_no: int
    total_samples: int
    annotated_samples: int
    pending_review: int
    confirmed: int
    needs_review: int
    low_confidence: int
    uncertain: int
    spoiler: int
    non_spoiler: int
    low_confidence_threshold: float


class DanmakuAnnotationReviewResponse(BaseModel):
    ai: DanmakuAiAnnotationOut
    human_review: DanmakuHumanReviewOut
    ai_unchanged: bool = True
