"""Database access for the story-event review workbench."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.orm import Session

from app.models.story import (
    EpisodeMapping,
    Series,
    StoryEvent,
    StoryEventRevealPoint,
    StoryEventTimeCandidate,
    StoryReviewAuditLog,
)


class StoryReviewRepository:
    def get_event(self, db: Session, *, event_id: str) -> StoryEvent | None:
        return db.scalar(select(StoryEvent).where(StoryEvent.event_id == event_id))

    def list_events(
        self,
        db: Session,
        *,
        series_key: str,
        ep_no: int | None = None,
        event_type: str | None = None,
        review_status: str | None = None,
        keyword: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[StoryEvent], int]:
        stmt = select(StoryEvent).where(StoryEvent.series_key == series_key)
        count_stmt = select(func.count(StoryEvent.id)).where(
            StoryEvent.series_key == series_key
        )
        if ep_no is not None:
            stmt = stmt.where(StoryEvent.ep_no == ep_no)
            count_stmt = count_stmt.where(StoryEvent.ep_no == ep_no)
        if event_type:
            stmt = stmt.where(StoryEvent.spoiler_type == event_type)
            count_stmt = count_stmt.where(StoryEvent.spoiler_type == event_type)
        if review_status:
            stmt = stmt.where(StoryEvent.review_status == review_status)
            count_stmt = count_stmt.where(StoryEvent.review_status == review_status)
        if keyword:
            pattern = f"%{keyword.strip()}%"
            condition = or_(
                StoryEvent.event_id.ilike(pattern),
                StoryEvent.event_description.ilike(pattern),
                cast(StoryEvent.characters, Text).ilike(pattern),
                cast(StoryEvent.keywords, Text).ilike(pattern),
            )
            stmt = stmt.where(condition)
            count_stmt = count_stmt.where(condition)

        stmt = stmt.order_by(
            StoryEvent.ep_no.asc(),
            StoryEvent.event_index.asc().nulls_last(),
            StoryEvent.id.asc(),
        )
        stmt = stmt.limit(limit).offset(offset)
        total = int(db.scalar(count_stmt) or 0)
        return list(db.scalars(stmt).all()), total

    def list_all_events(self, db: Session, *, series_key: str) -> list[StoryEvent]:
        stmt = (
            select(StoryEvent)
            .where(StoryEvent.series_key == series_key)
            .order_by(StoryEvent.ep_no.asc(), StoryEvent.event_index.asc().nulls_last())
        )
        return list(db.scalars(stmt).all())

    def list_candidates_for_events(
        self, db: Session, *, event_ids: Sequence[str]
    ) -> list[StoryEventTimeCandidate]:
        if not event_ids:
            return []
        stmt = (
            select(StoryEventTimeCandidate)
            .where(StoryEventTimeCandidate.event_id.in_(list(event_ids)))
            .order_by(
                StoryEventTimeCandidate.event_id.asc(),
                StoryEventTimeCandidate.stage_no.asc().nulls_last(),
                StoryEventTimeCandidate.id.asc(),
            )
        )
        return list(db.scalars(stmt).all())

    def get_candidate(
        self, db: Session, *, candidate_id: str
    ) -> StoryEventTimeCandidate | None:
        return db.scalar(
            select(StoryEventTimeCandidate).where(
                StoryEventTimeCandidate.candidate_id == candidate_id
            )
        )

    def list_reveal_points_for_events(
        self, db: Session, *, event_ids: Sequence[str]
    ) -> list[StoryEventRevealPoint]:
        if not event_ids:
            return []
        stmt = (
            select(StoryEventRevealPoint)
            .where(StoryEventRevealPoint.event_id.in_(list(event_ids)))
            .order_by(
                StoryEventRevealPoint.event_id.asc(),
                StoryEventRevealPoint.level.asc(),
                StoryEventRevealPoint.id.asc(),
            )
        )
        return list(db.scalars(stmt).all())

    def get_reveal_point(
        self, db: Session, *, point_id: int
    ) -> StoryEventRevealPoint | None:
        return db.get(StoryEventRevealPoint, point_id)

    def list_reveal_points(
        self,
        db: Session,
        *,
        series_key: str,
        ep_no: int | None = None,
        event_id: str | None = None,
        review_status: str | None = None,
        kind: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[StoryEventRevealPoint], int]:
        stmt = (
            select(StoryEventRevealPoint)
            .join(StoryEvent, StoryEvent.event_id == StoryEventRevealPoint.event_id)
            .where(StoryEvent.series_key == series_key)
        )
        count_stmt = (
            select(func.count(StoryEventRevealPoint.id))
            .join(StoryEvent, StoryEvent.event_id == StoryEventRevealPoint.event_id)
            .where(StoryEvent.series_key == series_key)
        )
        if ep_no is not None:
            stmt = stmt.where(StoryEventRevealPoint.ep_no == ep_no)
            count_stmt = count_stmt.where(StoryEventRevealPoint.ep_no == ep_no)
        if event_id:
            stmt = stmt.where(StoryEventRevealPoint.event_id == event_id)
            count_stmt = count_stmt.where(StoryEventRevealPoint.event_id == event_id)
        if review_status:
            stmt = stmt.where(
                StoryEventRevealPoint.review_status == review_status
            )
            count_stmt = count_stmt.where(
                StoryEventRevealPoint.review_status == review_status
            )
        if kind:
            stmt = stmt.where(StoryEventRevealPoint.kind == kind)
            count_stmt = count_stmt.where(StoryEventRevealPoint.kind == kind)

        stmt = stmt.order_by(
            StoryEventRevealPoint.event_id.asc(),
            StoryEventRevealPoint.level.asc(),
            StoryEventRevealPoint.id.asc(),
        ).limit(limit).offset(offset)
        total = int(db.scalar(count_stmt) or 0)
        return list(db.scalars(stmt).all()), total

    def list_all_reveal_points(
        self, db: Session, *, series_key: str
    ) -> list[StoryEventRevealPoint]:
        stmt = (
            select(StoryEventRevealPoint)
            .join(StoryEvent, StoryEvent.event_id == StoryEventRevealPoint.event_id)
            .where(StoryEvent.series_key == series_key)
            .order_by(
                StoryEventRevealPoint.event_id.asc(),
                StoryEventRevealPoint.level.asc(),
            )
        )
        return list(db.scalars(stmt).all())

    def list_mapping_episode_numbers(self, db: Session, *, series_key: str) -> list[int]:
        stmt = (
            select(EpisodeMapping.ep_no)
            .join(Series, Series.id == EpisodeMapping.series_id)
            .where(Series.series_key == series_key)
            .order_by(EpisodeMapping.ep_no.asc())
        )
        return [int(value) for value in db.scalars(stmt).all()]

    def list_audit_logs(
        self,
        db: Session,
        *,
        event_id: str | None = None,
        object_type: str | None = None,
        object_id: str | None = None,
        limit: int = 50,
    ) -> list[StoryReviewAuditLog]:
        stmt = select(StoryReviewAuditLog)
        if event_id:
            stmt = stmt.where(StoryReviewAuditLog.event_id == event_id)
        if object_type:
            stmt = stmt.where(StoryReviewAuditLog.object_type == object_type)
        if object_id:
            stmt = stmt.where(StoryReviewAuditLog.object_id == object_id)
        stmt = stmt.order_by(
            StoryReviewAuditLog.created_at.desc(), StoryReviewAuditLog.id.desc()
        ).limit(limit)
        return list(db.scalars(stmt).all())

    def add_audit_log(self, db: Session, row: StoryReviewAuditLog) -> None:
        db.add(row)
