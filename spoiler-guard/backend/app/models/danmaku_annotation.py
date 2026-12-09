"""AI pre-annotation and human-review storage for danmaku samples.

AI output is deliberately kept in its own tables. The raw AI judgement is never
overwritten by a human reviewer, and AI-only rows never touch the formal
annotation fields on ``danmaku_samples``. Human confirmation is written to the
sample only after an explicit review action.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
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
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DanmakuAiAnnotation(Base):
    """One immutable AI pre-annotation result for one danmaku sample.

    ``raw_response`` stores the validated JSON item derived from the model
    response. Human review lives in :class:`DanmakuHumanReview`, so changing a
    human decision can never destroy the original AI output.
    """

    __tablename__ = "danmaku_ai_annotations"
    __table_args__ = (
        UniqueConstraint(
            "danmaku_sample_id",
            name="uq_danmaku_ai_annotations_sample",
        ),
        CheckConstraint(
            "label IN ('spoiler', 'non_spoiler', 'uncertain')",
            name="ck_danmaku_ai_annotations_label",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_danmaku_ai_annotations_confidence",
        ),
        Index(
            "ix_danmaku_ai_annotations_series_ep_label",
            "series_id",
            "episode_no",
            "label",
        ),
        Index(
            "ix_danmaku_ai_annotations_series_ep_confidence",
            "series_id",
            "episode_no",
            "confidence",
        ),
        Index("ix_danmaku_ai_annotations_batch", "batch_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    danmaku_sample_id: Mapped[int] = mapped_column(
        ForeignKey("danmaku_samples.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    series_id: Mapped[int] = mapped_column(
        ForeignKey("series.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_no: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    ep_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    label: Mapped[str] = mapped_column(String(32), nullable=False)
    spoiler_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    matched_event_id: Mapped[str | None] = mapped_column(
        ForeignKey("story_events.event_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)

    # AI pre-annotation lifecycle. It stays ``pending`` until a human reviewer
    # acts; the human decision is stored separately.
    review_status: Mapped[str] = mapped_column(
        String(32), default="pending", nullable=False, index=True
    )

    ai_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # Exact JSON item returned by the model, kept for audit and never updated by
    # the human review flow.
    raw_response: Mapped[str] = mapped_column(Text, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
    )


class DanmakuHumanReview(Base):
    """Latest explicit human decision for one danmaku sample."""

    __tablename__ = "danmaku_human_reviews"
    __table_args__ = (
        UniqueConstraint(
            "danmaku_sample_id",
            name="uq_danmaku_human_reviews_sample",
        ),
        CheckConstraint(
            "label IN ('spoiler', 'non_spoiler', 'uncertain')",
            name="ck_danmaku_human_reviews_label",
        ),
        CheckConstraint(
            "review_status IN ('confirmed', 'needs_review')",
            name="ck_danmaku_human_reviews_status",
        ),
        CheckConstraint(
            "review_action IN ('accepted', 'modified', 'uncertain')",
            name="ck_danmaku_human_reviews_action",
        ),
        Index(
            "ix_danmaku_human_reviews_series_ep_status",
            "series_id",
            "episode_no",
            "review_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    danmaku_sample_id: Mapped[int] = mapped_column(
        ForeignKey("danmaku_samples.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ai_annotation_id: Mapped[int | None] = mapped_column(
        ForeignKey("danmaku_ai_annotations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    series_id: Mapped[int] = mapped_column(
        ForeignKey("series.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_no: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    ep_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    label: Mapped[str] = mapped_column(String(32), nullable=False)
    spoiler_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    matched_event_id: Mapped[str | None] = mapped_column(
        ForeignKey("story_events.event_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    review_status: Mapped[str] = mapped_column(String(32), nullable=False)
    review_action: Mapped[str] = mapped_column(String(32), nullable=False)
    reviewer: Mapped[str] = mapped_column(String(128), nullable=False)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
    )


class DanmakuAnnotationRun(Base):
    """Audit record for one AI pre-annotation execution batch."""

    __tablename__ = "danmaku_annotation_runs"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_danmaku_annotation_runs_run_id"),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="ck_danmaku_annotation_runs_status",
        ),
        Index(
            "ix_danmaku_annotation_runs_series_ep",
            "series_key",
            "episode_no",
            "started_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    series_id: Mapped[int] = mapped_column(
        ForeignKey("series.id", ondelete="CASCADE"), nullable=False, index=True
    )
    series_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    episode_no: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    ep_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    ai_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="running", nullable=False)

    total_samples: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed_samples: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded_samples: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_samples: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_samples: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deferred_samples: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    batch_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
