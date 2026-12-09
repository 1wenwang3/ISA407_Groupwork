"""Strict schemas for AI story-event extraction.

AI output is untrusted input. These models are the boundary: an extraction
result must validate here before any event or time candidate is persisted.
No schema accepts a reveal timestamp for a story event. Candidate windows are
only accepted as proposals and are re-checked against subtitle-cue evidence by
the extraction service.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.story_event_taxonomy import EvidenceType, StoryEventType, StorySeverity


class StorySubtitleCueEvidence(BaseModel):
    """Minimal subtitle cue shape passed to the AI as evidence."""

    model_config = ConfigDict(extra="forbid")

    subtitle_id: str = Field(..., min_length=1, max_length=64)
    ep_id: str = Field(..., min_length=1, max_length=64)
    start_time_ms: int = Field(..., ge=0)
    end_time_ms: int = Field(..., ge=0)
    text: str = Field(..., min_length=1)
    cue_index: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_window(self) -> StorySubtitleCueEvidence:
        if self.end_time_ms <= self.start_time_ms:
            raise ValueError("end_time_ms must be greater than start_time_ms")
        return self


class RevealTimeCandidateDraft(BaseModel):
    """A proposed reveal window backed by explicit subtitle evidence.

    Hints, suspicion, and misdirection are intentionally rejected here. They
    may be useful metadata later, but they must never become reveal-time
    candidates automatically.
    """

    model_config = ConfigDict(extra="forbid")

    start_time_ms: int = Field(..., ge=0)
    end_time_ms: int = Field(..., ge=0)
    evidence_subtitle_ids: list[str] = Field(..., min_length=1)
    evidence_quote: str = Field(..., min_length=1)
    confidence: float = Field(..., ge=0.0, le=1.0)
    reason: str | None = None
    evidence_type: EvidenceType = EvidenceType.EXPLICIT_REVEAL

    @model_validator(mode="after")
    def _validate_candidate(self) -> RevealTimeCandidateDraft:
        if self.end_time_ms <= self.start_time_ms:
            raise ValueError("candidate end_time_ms must be greater than start_time_ms")
        if self.evidence_type != EvidenceType.EXPLICIT_REVEAL:
            raise ValueError(
                "only explicit_reveal evidence can produce a reveal_time_candidate"
            )
        return self


class StoryEventDraft(BaseModel):
    """One spoiler event extracted from a joint story + subtitle input."""

    model_config = ConfigDict(extra="forbid")

    episode_no: int = Field(..., ge=1)
    event_type: StoryEventType
    severity: StorySeverity
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(..., min_length=1)
    involved_characters: list[str] = Field(default_factory=list)
    spoiler_content: str = Field(..., min_length=1)
    evidence_quotes: list[str] = Field(..., min_length=1)
    evidence_subtitle_ids: list[str] = Field(..., min_length=1)
    reveal_time_candidates: list[RevealTimeCandidateDraft] = Field(default_factory=list)
    confidence: float = Field(..., ge=0.0, le=1.0)
    extraction_notes: str | None = None


class StoryExtractionResult(BaseModel):
    """Validated AI extraction result for one episode."""

    model_config = ConfigDict(extra="forbid")

    series_key: str = Field(..., min_length=1, max_length=128)
    episode_no: int = Field(..., ge=1)
    events: list[StoryEventDraft] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_episode_numbers(self) -> StoryExtractionResult:
        for event in self.events:
            if event.episode_no != self.episode_no:
                raise ValueError("event.episode_no must match extraction episode_no")
        return self


class StoryExtractionRequest(BaseModel):
    """Request to extract events for one already-imported story episode.

    Subtitle cues are loaded from the local ``subtitle_cues`` table for the
    verified episode mapping. They are not accepted in the request body, so an
    API caller cannot inject fake evidence.
    """

    model_config = ConfigDict(extra="forbid")

    series_key: str = Field(..., min_length=1, max_length=128)
    ep_no: int = Field(..., ge=1)
    dry_run: bool = False


class StoryExtractionCandidateOut(BaseModel):
    candidate_id: str
    subtitle_id: str
    ep_id: str
    start_time_ms: int
    end_time_ms: int
    evidence_quote: str | None = None
    confidence: float | None = None
    reason: str | None = None
    review_status: str


class StoryExtractedEventOut(BaseModel):
    event_id: str
    episode_no: int
    event_type: str
    severity: str
    title: str
    description: str
    involved_characters: list[str]
    spoiler_content: str
    evidence_quotes: list[str]
    evidence_subtitle_ids: list[str]
    reveal_time_candidates: list[StoryExtractionCandidateOut]
    confidence: float | None = None
    extraction_notes: str | None = None
    auto_mask_candidate: bool
    stored: bool
    review_status: str
    time_status: str
    reveal_time_ms: int | None = None
    reveal_end_ms: int | None = None


class StoryExtractionResponse(BaseModel):
    series_key: str
    ep_no: int
    batch_id: str
    dry_run: bool
    imported_events: int
    imported_candidates: int
    skipped_existing: int
    warnings: list[str]
    model_name: str | None = None
    prompt_version: str | None = None
    events: list[StoryExtractedEventOut]
