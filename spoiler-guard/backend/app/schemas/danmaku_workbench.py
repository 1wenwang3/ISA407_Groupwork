"""Schemas for the manual danmaku annotation workbench.

The workbench deliberately has no AI fields. Human decisions are stored in the
existing ``danmaku_human_reviews`` table and are based only on the raw danmaku
text and video time shown on screen.

EP02 is the default annotation set. EP01 stays supported so its completed human
reviews can still be browsed and edited later without changing the backend.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.danmaku_annotation import DanmakuHumanReviewOut, DanmakuLabel
from app.services.story_event_taxonomy import allowed_event_type_values

WORKBENCH_DEFAULT_EPISODE_NO = 2
WORKBENCH_SUPPORTED_EPISODE_NUMBERS = (1, 2)
WORKBENCH_DEFAULT_PAGE_SIZE = 100
WORKBENCH_MAX_PAGE_SIZE = 200

WorkbenchStatus = Literal[
    "all",
    "unannotated",
    "annotated",
    "confirmed",
    "needs_review",
]
WorkbenchSort = Literal["video_time_asc", "video_time_desc"]


def _normalize_spoiler_type(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned not in allowed_event_type_values():
        raise ValueError(f"unsupported spoiler_type: {cleaned}")
    return cleaned


class DanmakuManualAnnotationRequest(BaseModel):
    """One explicit manual judgement for one in-scope danmaku sample."""

    model_config = ConfigDict(extra="forbid")

    label: DanmakuLabel
    spoiler_type: str | None = Field(default=None, max_length=64)
    matched_event_id: str | None = Field(default=None, max_length=64)
    reasoning: str | None = Field(default=None, max_length=2000)
    reviewer: str = Field(..., min_length=1, max_length=128)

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
        return _normalize_spoiler_type(value)

    @field_validator("reasoning", "matched_event_id")
    @classmethod
    def _clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def _validate_combination(self) -> DanmakuManualAnnotationRequest:
        if self.label != "spoiler" and (
            self.spoiler_type is not None or self.matched_event_id is not None
        ):
            raise ValueError(
                "only spoiler decisions may include spoiler_type or matched_event_id"
            )
        return self


class DanmakuBulkAnnotationRequest(BaseModel):
    """Apply the same label to several selected in-scope samples."""

    model_config = ConfigDict(extra="forbid")

    sample_ids: list[int] = Field(..., min_length=1, max_length=500)
    label: DanmakuLabel
    spoiler_type: str | None = Field(default=None, max_length=64)
    reasoning: str | None = Field(default=None, max_length=2000)
    reviewer: str = Field(..., min_length=1, max_length=128)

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
        return _normalize_spoiler_type(value)

    @field_validator("reasoning")
    @classmethod
    def _clean_reasoning(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def _validate_combination(self) -> DanmakuBulkAnnotationRequest:
        if self.label != "spoiler" and self.spoiler_type is not None:
            raise ValueError("only spoiler decisions may include spoiler_type")
        return self


class DanmakuWorkbenchItemOut(BaseModel):
    sample_id: int
    series_id: int
    episode_no: int
    ep_id: str | None = None
    video_time_ms: int
    text: str
    mode: int
    font_size: int | None = None
    color: int | None = None
    danmaku_id: str | None = None
    content_hash: str
    source_record_index: int
    sample_annotation_status: str
    workbench_status: Literal["unannotated", "confirmed", "needs_review"]
    human_review: DanmakuHumanReviewOut | None = None


class DanmakuWorkbenchListResponse(BaseModel):
    series_key: str
    episode_no: int
    items: list[DanmakuWorkbenchItemOut]
    total: int
    limit: int
    offset: int
    status: WorkbenchStatus
    label: DanmakuLabel | None = None
    sort: WorkbenchSort


class DanmakuWorkbenchStatsOut(BaseModel):
    series_key: str
    episode_no: int
    total_samples: int
    annotated_samples: int
    unannotated_samples: int
    spoiler: int
    non_spoiler: int
    uncertain: int
    confirmed: int
    needs_review: int
    completion_percent: float


class DanmakuWorkbenchEventOut(BaseModel):
    event_id: str
    event_type: str | None = None
    description: str | None = None
    event_index: int | None = None


class DanmakuWorkbenchMetaOut(BaseModel):
    series_key: str
    episode_no: int
    spoiler_types: list[str]
    events: list[DanmakuWorkbenchEventOut]


class DanmakuWorkbenchLocateOut(BaseModel):
    sample_id: int
    position: int
    offset: int
    found: bool


class DanmakuManualAnnotationResponse(BaseModel):
    item: DanmakuWorkbenchItemOut
    stats: DanmakuWorkbenchStatsOut


class DanmakuBulkAnnotationResponse(BaseModel):
    updated_samples: int
    stats: DanmakuWorkbenchStatsOut
