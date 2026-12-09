"""Normalized Bilibili danmaku dataset storage.

Danmaku rows are raw dataset samples, not spoiler ground truth. The import path
never fills ``label``, ``spoiler_type``, ``matched_event_id``, or annotation
fields. A danmaku's video time is its appearance time, never a story reveal time.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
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


class DanmakuSample(Base):
    __tablename__ = "danmaku_samples"
    __table_args__ = (
        # One imported sample per source position. A changed source file is
        # replaced only for its own series + source file; other files are kept.
        UniqueConstraint(
            "series_id",
            "source_file",
            "source_record_index",
            name="uq_danmaku_samples_source_position",
        ),
        UniqueConstraint("source_key", name="uq_danmaku_samples_source_key"),
        CheckConstraint("video_time_ms >= 0", name="ck_danmaku_samples_video_time"),
        CheckConstraint("source_record_index >= 0", name="ck_danmaku_samples_source_index"),
        Index(
            "ix_danmaku_samples_series_ep_time",
            "series_id",
            "episode_no",
            "video_time_ms",
        ),
        Index(
            "ix_danmaku_samples_series_ep_status",
            "series_id",
            "episode_no",
            "annotation_status",
        ),
        Index("ix_danmaku_samples_content_hash", "content_hash"),
        Index("ix_danmaku_samples_label", "label"),
        Index("ix_danmaku_samples_mode", "mode"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    series_id: Mapped[int] = mapped_column(
        ForeignKey("series.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Optional story-episode link. Danmaku samples can be stored before the
    # story episode (or later episode mapping) is confirmed; `episode_no` is the
    # stable filename-derived association.
    episode_id: Mapped[int | None] = mapped_column(
        ForeignKey("story_episodes.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    episode_no: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

    # External Bilibili EP ID is nullable and is only filled from a verified
    # episode mapping. It is never inferred from a filename.
    ep_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    danmaku_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    # Appearance time in the video, not story reveal time.
    video_time_ms: Mapped[int] = mapped_column(Integer, nullable=False)

    text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)

    mode: Mapped[int] = mapped_column(Integer, nullable=False)
    font_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    color: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pool: Mapped[int | None] = mapped_column(Integer, nullable=True)

    source_file: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    source_record_index: Mapped[int] = mapped_column(Integer, nullable=False)
    # Safe, non-sensitive original attributes only. User identifiers are never
    # written here.
    raw_attributes: Mapped[dict[str, object]] = mapped_column(JSON, default=dict, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    # Annotation placeholders. Import leaves all of these empty.
    label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    spoiler_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    matched_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("story_events.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    annotation_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    annotation_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    annotation_status: Mapped[str] = mapped_column(
        String(32), default="unlabeled", nullable=False, index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class DanmakuSourceFile(Base):
    """Latest successfully imported XML file identity for one episode/file.

    The file-level SHA-256 lets a later import distinguish "same source, skip"
    from "source file replaced, update only this episode/file". Raw XML files are
    never modified by the importer.
    """

    __tablename__ = "danmaku_source_files"
    __table_args__ = (
        UniqueConstraint(
            "series_id",
            "source_file",
            name="uq_danmaku_source_files_series_file",
        ),
        Index("ix_danmaku_source_files_series_ep", "series_id", "episode_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(
        ForeignKey("series.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_no: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    source_file: Mapped[str] = mapped_column(String(255), nullable=False, index=True)

    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)

    raw_record_count: Mapped[int] = mapped_column(Integer, nullable=False)
    parsed_record_count: Mapped[int] = mapped_column(Integer, nullable=False)
    empty_text_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    invalid_record_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_content_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    previous_record_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    earliest_video_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latest_video_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # inserted / replaced / unchanged
    last_action: Mapped[str] = mapped_column(String(32), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
    )
