"""Story-source, episode-mapping, event, and time-candidate models.

This module stores raw story material and structured event placeholders.
It does NOT store trusted spoiler decisions and must never auto-fill
reveal timestamps from story summaries.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Series(Base):
    __tablename__ = "series"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    season_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    mappings: Mapped[list[EpisodeMapping]] = relationship(
        back_populates="series",
        cascade="all, delete-orphan",
    )


class EpisodeMapping(Base):
    __tablename__ = "episode_mappings"
    __table_args__ = (
        UniqueConstraint("series_id", "ep_no", name="uq_episode_mapping_series_ep_no"),
        UniqueConstraint("series_id", "ep_id", name="uq_episode_mapping_series_ep_id"),
        Index("ix_episode_mappings_series_verified", "series_id", "verified"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(
        ForeignKey("series.id", ondelete="CASCADE"), nullable=False
    )
    ep_no: Mapped[int] = mapped_column(Integer, nullable=False)

    # Bilibili ep_id is external and must be supplied only after verification.
    ep_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    cid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    aid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
    )

    series: Mapped[Series] = relationship(back_populates="mappings")


class StorySource(Base):
    __tablename__ = "story_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    series_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    relative_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    encoding: Mapped[str] = mapped_column(String(32), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(32), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    source_kind: Mapped[str] = mapped_column(String(32), default="markdown", nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    episodes: Mapped[list[StoryEpisode]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
    )


class StoryEpisode(Base):
    __tablename__ = "story_episodes"
    __table_args__ = (
        UniqueConstraint("source_id", "ep_no", name="uq_story_episode_source_ep_no"),
        Index("ix_story_episodes_series_ep", "series_key", "ep_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_episode_id: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    source_id: Mapped[int] = mapped_column(
        ForeignKey("story_sources.id", ondelete="CASCADE"), nullable=False
    )

    series_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    ep_no: Mapped[int] = mapped_column(Integer, nullable=False)
    episode_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    heading_text: Mapped[str | None] = mapped_column(String(255), nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parse_status: Mapped[str] = mapped_column(String(32), default="parsed", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    source: Mapped[StorySource] = relationship(back_populates="episodes")
    events: Mapped[list[StoryEvent]] = relationship(
        back_populates="story_episode",
        cascade="all, delete-orphan",
    )


class StoryEvent(Base):
    __tablename__ = "story_events"
    __table_args__ = (
        CheckConstraint(
            "(time_status != 'unverified') OR (reveal_time_ms IS NULL AND reveal_end_ms IS NULL)",
            name="ck_story_events_unverified_time_null",
        ),
        CheckConstraint(
            "(reveal_end_ms IS NULL) OR "
            "(reveal_time_ms IS NOT NULL AND reveal_end_ms >= reveal_time_ms)",
            name="ck_story_events_reveal_time_window",
        ),
        CheckConstraint(
            "severity IS NULL OR severity IN ('high', 'medium', 'low')",
            name="ck_story_events_severity",
        ),
        Index("ix_story_events_series_ep", "series_key", "ep_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    story_episode_id: Mapped[int] = mapped_column(
        ForeignKey("story_episodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    series_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    ep_no: Mapped[int] = mapped_column(Integer, nullable=False)
    event_index: Mapped[int | None] = mapped_column(Integer, nullable=True)

    event_description: Mapped[str] = mapped_column(Text, nullable=False)
    characters: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    keywords: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    spoiler_type: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Review-workbench fields. They are nullable/derived so the imported v5
    # rows can stay untouched until a human explicitly edits them.
    severity: Mapped[str | None] = mapped_column(String(32), nullable=True)
    spoiler_content: Mapped[str | None] = mapped_column(Text, nullable=True)

    extraction_source: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)

    # Reveal time is "when viewer learns it from the video", never inferred now.
    reveal_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reveal_end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_status: Mapped[str] = mapped_column(String(32), default="unverified", nullable=False)
    extraction_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Optimistic-lock counter. It is only an internal concurrency token and is
    # never a substitute for a human review decision.
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
    )

    story_episode: Mapped[StoryEpisode] = relationship(back_populates="events")
    time_candidates: Mapped[list[StoryEventTimeCandidate]] = relationship(
        back_populates="event",
        cascade="all, delete-orphan",
    )
    reveal_points: Mapped[list[StoryEventRevealPoint]] = relationship(
        back_populates="event",
        cascade="all, delete-orphan",
        order_by="StoryEventRevealPoint.level",
    )


class StoryEventTimeCandidate(Base):
    __tablename__ = "story_event_time_candidates"
    __table_args__ = (
        CheckConstraint(
            "candidate_end_time_ms > candidate_start_time_ms",
            name="ck_story_time_candidate_window",
        ),
        CheckConstraint(
            "trigger_time_ms IS NULL OR "
            "(trigger_time_ms >= candidate_start_time_ms AND "
            "trigger_time_ms <= candidate_end_time_ms)",
            name="ck_story_time_candidate_trigger_in_window",
        ),
        Index("ix_story_time_candidate_event", "event_id", "review_status"),
        Index("ix_story_time_candidate_ep", "ep_id", "candidate_start_time_ms"),
        Index("ix_story_time_candidate_stage", "stage_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)

    event_id: Mapped[str] = mapped_column(
        ForeignKey("story_events.event_id", ondelete="CASCADE"),
        nullable=False,
    )
    subtitle_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    ep_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    candidate_start_time_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    candidate_end_time_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    match_method: Mapped[str] = mapped_column(String(64), nullable=False)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), default="candidate", nullable=False)

    # v5 stage-level metadata. These are deliberately nullable so old/manual
    # candidates remain valid without being rewritten.
    stage_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stage_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stage_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stage_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    trigger_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trigger_line: Mapped[str | None] = mapped_column(Text, nullable=True)
    trigger_suggestion: Mapped[str | None] = mapped_column(String(64), nullable=True)
    characters_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Human-editable stage context copied out of the imported, immutable
    # raw_evidence. NULL means "use the original v5 value"; editing stores an
    # explicit override without ever rewriting raw_evidence.
    coverage: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[str | None] = mapped_column(String(32), nullable=True)
    boundary_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    event: Mapped[StoryEvent] = relationship(back_populates="time_candidates")


class StoryEventRevealPoint(Base):
    """A review-only reveal/解锁 point for an event.

    An event can be revealed in multiple levels (for example a partial hint at
    the end of one episode and a full confirmation in the next). Rows here are
    *not* a substitute for ``StoryEvent.reveal_time_ms``: the event-level reveal
    time remains NULL while ``time_status='unverified'``. Imported rows stay in
    ``unverified`` or ``needs_review`` until a human confirms them.
    """

    __tablename__ = "story_event_reveal_points"
    __table_args__ = (
        UniqueConstraint(
            "event_id", "level", name="uq_story_event_reveal_point_event_level"
        ),
        CheckConstraint("level >= 1", name="ck_story_event_reveal_point_level"),
        CheckConstraint("ep_no >= 1", name="ck_story_event_reveal_point_ep_no"),
        CheckConstraint(
            "window_start_ms IS NULL OR window_end_ms IS NULL OR "
            "window_end_ms >= window_start_ms",
            name="ck_story_event_reveal_point_window",
        ),
        CheckConstraint(
            "trigger_time_ms IS NULL OR "
            "((window_start_ms IS NULL OR trigger_time_ms >= window_start_ms) AND "
            "(window_end_ms IS NULL OR trigger_time_ms <= window_end_ms))",
            name="ck_story_event_reveal_point_trigger_in_window",
        ),
        CheckConstraint(
            "status IN ('unverified', 'needs_review', 'confirmed')",
            name="ck_story_event_reveal_point_status",
        ),
        CheckConstraint(
            "review_status IN ('needs_review', 'confirmed', 'rejected')",
            name="ck_story_event_reveal_point_review_status",
        ),
        Index("ix_story_event_reveal_point_event", "event_id", "level"),
        Index("ix_story_event_reveal_point_ep", "ep_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(
        ForeignKey("story_events.event_id", ondelete="CASCADE"),
        nullable=False,
    )

    level: Mapped[int] = mapped_column(Integer, nullable=False)
    ep_no: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    window_start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    window_end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str | None] = mapped_column(String(64), nullable=True)
    basis: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="unverified", nullable=False)
    source_stage_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_evidence_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ``status`` records the imported evidence status. ``review_status`` is the
    # human decision and is the value shown in the workbench. Keeping them
    # separate avoids rewriting the original import state or the raw evidence.
    review_status: Mapped[str] = mapped_column(
        String(32), default="needs_review", nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
    )

    event: Mapped[StoryEvent] = relationship(back_populates="reveal_points")


class StoryReviewAuditLog(Base):
    """Append-only audit trail for the story-event review workbench.

    Every accepted update/confirm/reject/reset writes one row in the same
    transaction as the business change. The row keeps the object id, before and
    after snapshots, the changed field names, reviewer, reason and timestamp.
    Raw evidence is never part of an editable payload and is never rewritten.
    """

    __tablename__ = "story_review_audit_logs"
    __table_args__ = (
        CheckConstraint(
            "object_type IN ('event', 'candidate', 'reveal_point')",
            name="ck_story_review_audit_object_type",
        ),
        CheckConstraint(
            "action IN ('update', 'confirm', 'reject', 'reset')",
            name="ck_story_review_audit_action",
        ),
        Index(
            "ix_story_review_audit_object",
            "object_type",
            "object_id",
            "created_at",
        ),
        Index("ix_story_review_audit_event", "event_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    object_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)

    reviewer: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    changed_fields_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
