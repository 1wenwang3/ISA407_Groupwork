"""Normalized subtitle timeline storage.

Subtitle cues are kept in a dedicated table. They are deliberately separate
from any future "trusted" timeline so untrusted uploaded text cannot silently
become detection ground truth. Annotation columns are nullable placeholders for
later spoiler labeling; they are never populated by the import path.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SubtitleCue(Base):
    __tablename__ = "subtitle_cues"
    __table_args__ = (
        Index("ix_subtitle_cues_ep_start", "ep_id", "start_time_ms"),
        Index("ix_subtitle_cues_ep_source", "ep_id", "source_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Stable public identifier for a single cue. Stored as text (UUID hex) so it
    # remains valid across exports and future dataset versions.
    subtitle_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)

    # Episode/video identifier used for strict per-episode isolation.
    ep_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    start_time_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    end_time_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)

    # uploaded_srt | uploaded_vtt | bilibili | mock
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )

    # Provenance metadata useful for dataset exports and grouped splits.
    import_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cue_index: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Reserved annotation fields (nullable). The import path never fills these.
    spoiler_label: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    spoiler_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_start_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_end_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    annotation_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    annotation_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    annotation_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
