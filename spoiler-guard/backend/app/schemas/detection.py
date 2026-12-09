from typing import Literal

from pydantic import BaseModel, Field, field_validator

SourceType = Literal["comment", "reply", "danmaku"]
DetectionStatus = Literal[
    "pending",
    "unsupported",
    "ok",
    "error",
    "invalid",
]
ClientIdSource = Literal["bilibili_comment_id", "client_generated"]


class DetectionItem(BaseModel):
    client_id: str = Field(..., min_length=1, max_length=128)
    client_id_source: ClientIdSource = "client_generated"
    source_type: SourceType
    text: str = Field(..., min_length=1, max_length=500)
    ep_id: str | None = Field(default=None, max_length=32)
    cid: str | None = Field(default=None, max_length=32)
    collected_at_ms: int | None = Field(default=None, ge=0)
    # 这条内容出现时，观众播到的位置（毫秒）。秒级进度判定要用它。
    video_time_ms: int | None = Field(default=None, ge=0)

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("text must not be blank")
        return trimmed

    @field_validator("ep_id", "cid")
    @classmethod
    def numeric_or_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        if not trimmed.isdigit():
            raise ValueError("must be numeric")
        return trimmed


class BatchDetectionRequest(BaseModel):
    items: list[DetectionItem] = Field(..., min_length=1)
    # 观众当前在看第几集（1 起）。缺省时后端无法做进度判定，只能返回 pending。
    episode_no: int | None = Field(default=None, ge=1, le=2000)


class DetectionResult(BaseModel):
    client_content_id: str
    is_spoiler: bool = False
    spoiler_time_ms: int | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    status: DetectionStatus
    error: str | None = None
    reason: str | None = None


class BatchDetectionResponse(BaseModel):
    results: list[DetectionResult]
    processed_count: int
    pending_count: int
    unsupported_count: int
    error_count: int
