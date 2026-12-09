"""Database access for danmaku AI pre-annotations and human reviews."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.danmaku import DanmakuSample
from app.models.danmaku_annotation import (
    DanmakuAiAnnotation,
    DanmakuAnnotationRun,
    DanmakuHumanReview,
)
from app.models.story import EpisodeMapping, Series, StoryEvent


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DanmakuAnnotationRepository:
    # --- Lookups ---

    def get_series(self, db: Session, *, series_key: str) -> Series | None:
        return db.scalar(select(Series).where(Series.series_key == series_key))

    def get_series_key(self, db: Session, *, series_id: int) -> str | None:
        return db.scalar(select(Series.series_key).where(Series.id == series_id))

    def count_samples_in_episode(
        self, db: Session, *, series_id: int, episode_no: int
    ) -> int:
        return int(
            db.scalar(
                select(func.count(DanmakuSample.id)).where(
                    DanmakuSample.series_id == series_id,
                    DanmakuSample.episode_no == episode_no,
                )
            )
            or 0
        )

    def get_verified_ep_id(
        self, db: Session, *, series_id: int, episode_no: int
    ) -> str | None:
        ep_id = db.scalar(
            select(EpisodeMapping.ep_id).where(
                EpisodeMapping.series_id == series_id,
                EpisodeMapping.ep_no == episode_no,
                EpisodeMapping.verified.is_(True),
                EpisodeMapping.ep_id.is_not(None),
            )
        )
        return ep_id if ep_id else None

    def list_events(
        self, db: Session, *, series_key: str, episode_no: int
    ) -> list[StoryEvent]:
        stmt = (
            select(StoryEvent)
            .where(
                StoryEvent.series_key == series_key,
                StoryEvent.ep_no == episode_no,
            )
            .order_by(
                func.coalesce(StoryEvent.event_index, 1_000_000).asc(),
                StoryEvent.id.asc(),
            )
        )
        return list(db.scalars(stmt).all())

    def get_sample(
        self, db: Session, *, sample_id: int
    ) -> DanmakuSample | None:
        return db.get(DanmakuSample, sample_id)

    def get_sample_in_episode(
        self,
        db: Session,
        *,
        sample_id: int,
        series_id: int,
        episode_no: int,
    ) -> DanmakuSample | None:
        return db.scalar(
            select(DanmakuSample).where(
                DanmakuSample.id == sample_id,
                DanmakuSample.series_id == series_id,
                DanmakuSample.episode_no == episode_no,
            )
        )

    def annotated_sample_ids(
        self, db: Session, *, series_id: int, episode_no: int
    ) -> set[int]:
        stmt = select(DanmakuAiAnnotation.danmaku_sample_id).where(
            DanmakuAiAnnotation.series_id == series_id,
            DanmakuAiAnnotation.episode_no == episode_no,
        )
        return {int(value) for value in db.scalars(stmt).all()}

    def count_annotations(
        self, db: Session, *, series_id: int, episode_no: int
    ) -> int:
        return int(
            db.scalar(
                select(func.count(DanmakuAiAnnotation.id)).where(
                    DanmakuAiAnnotation.series_id == series_id,
                    DanmakuAiAnnotation.episode_no == episode_no,
                )
            )
            or 0
        )

    def list_pending_samples(
        self,
        db: Session,
        *,
        series_id: int,
        episode_no: int,
        exclude_ids: set[int],
        limit: int | None,
    ) -> list[DanmakuSample]:
        conditions: list[Any] = [
            DanmakuSample.series_id == series_id,
            DanmakuSample.episode_no == episode_no,
        ]
        if exclude_ids:
            conditions.append(DanmakuSample.id.not_in(exclude_ids))
        stmt = (
            select(DanmakuSample)
            .where(*conditions)
            .order_by(
                DanmakuSample.video_time_ms.asc(),
                DanmakuSample.source_record_index.asc(),
                DanmakuSample.id.asc(),
            )
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        return list(db.scalars(stmt).all())

    def get_ai_annotation(
        self, db: Session, *, sample_id: int
    ) -> DanmakuAiAnnotation | None:
        return db.scalar(
            select(DanmakuAiAnnotation).where(
                DanmakuAiAnnotation.danmaku_sample_id == sample_id
            )
        )

    def get_human_review(
        self, db: Session, *, sample_id: int
    ) -> DanmakuHumanReview | None:
        return db.scalar(
            select(DanmakuHumanReview).where(
                DanmakuHumanReview.danmaku_sample_id == sample_id
            )
        )

    def get_events_by_ids(
        self, db: Session, *, event_ids: set[str]
    ) -> dict[str, StoryEvent]:
        if not event_ids:
            return {}
        stmt = select(StoryEvent).where(StoryEvent.event_id.in_(event_ids))
        return {event.event_id: event for event in db.scalars(stmt).all()}

    # --- Writes ---

    def insert_annotations(
        self, db: Session, *, rows: list[dict[str, Any]]
    ) -> tuple[int, int]:
        """Insert AI rows idempotently, returning ``(inserted, skipped)``."""

        if not rows:
            return 0, 0
        sample_ids = [int(row["danmaku_sample_id"]) for row in rows]
        existing = {
            int(value)
            for value in db.scalars(
                select(DanmakuAiAnnotation.danmaku_sample_id).where(
                    DanmakuAiAnnotation.danmaku_sample_id.in_(sample_ids)
                )
            ).all()
        }
        new_rows = [
            row for row in rows if int(row["danmaku_sample_id"]) not in existing
        ]
        skipped = len(rows) - len(new_rows)
        if not new_rows:
            return 0, skipped

        try:
            db.add_all([DanmakuAiAnnotation(**row) for row in new_rows])
            db.commit()
            return len(new_rows), skipped
        except IntegrityError:
            # A concurrent writer inserted the same sample(s). Fall back to
            # per-row savepoints so one conflict cannot discard the batch.
            db.rollback()

        inserted = 0
        for row_data in new_rows:
            sample_id = int(row_data["danmaku_sample_id"])
            if self.get_ai_annotation(db, sample_id=sample_id) is not None:
                skipped += 1
                continue
            try:
                with db.begin_nested():
                    db.add(DanmakuAiAnnotation(**row_data))
                inserted += 1
            except IntegrityError:
                skipped += 1
        db.commit()
        return inserted, skipped

    def update_ai_review_status(
        self, db: Session, *, annotation: DanmakuAiAnnotation, review_status: str
    ) -> None:
        annotation.review_status = review_status
        db.commit()
        db.refresh(annotation)

    def upsert_human_review(
        self,
        db: Session,
        *,
        sample_id: int,
        ai_annotation_id: int | None,
        series_id: int,
        episode_no: int,
        ep_id: str | None,
        label: str,
        spoiler_type: str | None,
        matched_event_id: str | None,
        review_status: str,
        review_action: str,
        reviewer: str,
        review_note: str | None,
    ) -> DanmakuHumanReview:
        row = self.get_human_review(db, sample_id=sample_id)
        if row is None:
            row = DanmakuHumanReview(
                danmaku_sample_id=sample_id,
                ai_annotation_id=ai_annotation_id,
                series_id=series_id,
                episode_no=episode_no,
                ep_id=ep_id,
                label=label,
                spoiler_type=spoiler_type,
                matched_event_id=matched_event_id,
                review_status=review_status,
                review_action=review_action,
                reviewer=reviewer,
                review_note=review_note,
                reviewed_at=_utcnow(),
            )
            db.add(row)
        else:
            # A manual annotation passes ``None`` here. Preserve an existing AI
            # link rather than clearing it, since the AI row itself is immutable.
            if ai_annotation_id is not None:
                row.ai_annotation_id = ai_annotation_id
            row.label = label
            row.spoiler_type = spoiler_type
            row.matched_event_id = matched_event_id
            row.review_status = review_status
            row.review_action = review_action
            row.reviewer = reviewer
            row.review_note = review_note
            row.reviewed_at = _utcnow()
        try:
            db.commit()
            db.refresh(row)
        except Exception:
            db.rollback()
            raise
        return row

    def create_run(self, db: Session, *, data: dict[str, Any]) -> DanmakuAnnotationRun:
        row = DanmakuAnnotationRun(**data)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def update_run(
        self, db: Session, *, run: DanmakuAnnotationRun, data: dict[str, Any]
    ) -> DanmakuAnnotationRun:
        for key, value in data.items():
            setattr(run, key, value)
        db.commit()
        db.refresh(run)
        return run

    def get_run(self, db: Session, *, run_id: str) -> DanmakuAnnotationRun | None:
        return db.scalar(
            select(DanmakuAnnotationRun).where(DanmakuAnnotationRun.run_id == run_id)
        )

    def list_runs(
        self,
        db: Session,
        *,
        series_key: str,
        episode_no: int,
        limit: int,
    ) -> list[DanmakuAnnotationRun]:
        stmt = (
            select(DanmakuAnnotationRun)
            .where(
                DanmakuAnnotationRun.series_key == series_key,
                DanmakuAnnotationRun.episode_no == episode_no,
            )
            .order_by(DanmakuAnnotationRun.started_at.desc(), DanmakuAnnotationRun.id.desc())
            .limit(limit)
        )
        return list(db.scalars(stmt).all())

    # --- Review listing ---

    @staticmethod
    def _review_conditions(
        *,
        series_id: int,
        episode_no: int,
        label: str | None,
        min_confidence: float | None,
        max_confidence: float | None,
        review_status: str | None,
        priority_only: bool,
        low_confidence_threshold: float,
    ) -> list[Any]:
        conditions: list[Any] = [
            DanmakuSample.series_id == series_id,
            DanmakuSample.episode_no == episode_no,
        ]
        if label is not None:
            conditions.append(DanmakuAiAnnotation.label == label)
        if min_confidence is not None:
            conditions.append(DanmakuAiAnnotation.confidence >= min_confidence)
        if max_confidence is not None:
            conditions.append(DanmakuAiAnnotation.confidence <= max_confidence)
        if review_status is not None:
            conditions.append(DanmakuAiAnnotation.review_status == review_status)
        if priority_only:
            conditions.append(
                (DanmakuAiAnnotation.label == "uncertain")
                | (DanmakuAiAnnotation.confidence < low_confidence_threshold)
                | (DanmakuHumanReview.review_status == "needs_review")
            )
        return conditions

    def list_review_rows(
        self,
        db: Session,
        *,
        series_id: int,
        episode_no: int,
        label: str | None,
        min_confidence: float | None,
        max_confidence: float | None,
        review_status: str | None,
        priority_only: bool,
        low_confidence_threshold: float,
        limit: int,
        offset: int,
    ) -> tuple[
        list[tuple[DanmakuSample, DanmakuAiAnnotation, DanmakuHumanReview | None]], int
    ]:
        conditions = self._review_conditions(
            series_id=series_id,
            episode_no=episode_no,
            label=label,
            min_confidence=min_confidence,
            max_confidence=max_confidence,
            review_status=review_status,
            priority_only=priority_only,
            low_confidence_threshold=low_confidence_threshold,
        )
        base = (
            select(DanmakuSample, DanmakuAiAnnotation, DanmakuHumanReview)
            .join(
                DanmakuAiAnnotation,
                DanmakuAiAnnotation.danmaku_sample_id == DanmakuSample.id,
            )
            .outerjoin(
                DanmakuHumanReview,
                DanmakuHumanReview.danmaku_sample_id == DanmakuSample.id,
            )
            .where(*conditions)
        )
        total = int(
            db.scalar(
                select(func.count(DanmakuAiAnnotation.id))
                .select_from(DanmakuSample)
                .join(
                    DanmakuAiAnnotation,
                    DanmakuAiAnnotation.danmaku_sample_id == DanmakuSample.id,
                )
                .outerjoin(
                    DanmakuHumanReview,
                    DanmakuHumanReview.danmaku_sample_id == DanmakuSample.id,
                )
                .where(*conditions)
            )
            or 0
        )
        stmt = (
            base.order_by(
                case((DanmakuAiAnnotation.label == "uncertain", 0), else_=1).asc(),
                case((DanmakuHumanReview.review_status == "needs_review", 0), else_=1).asc(),
                DanmakuAiAnnotation.confidence.asc(),
                DanmakuSample.video_time_ms.asc(),
                DanmakuSample.id.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = [
            (sample, annotation, review)
            for sample, annotation, review in db.execute(stmt).all()
        ]
        return rows, total

    def get_review_row(
        self, db: Session, *, sample_id: int
    ) -> tuple[DanmakuSample, DanmakuAiAnnotation, DanmakuHumanReview | None] | None:
        stmt = (
            select(DanmakuSample, DanmakuAiAnnotation, DanmakuHumanReview)
            .join(
                DanmakuAiAnnotation,
                DanmakuAiAnnotation.danmaku_sample_id == DanmakuSample.id,
            )
            .outerjoin(
                DanmakuHumanReview,
                DanmakuHumanReview.danmaku_sample_id == DanmakuSample.id,
            )
            .where(DanmakuSample.id == sample_id)
        )
        row = db.execute(stmt).first()
        if row is None:
            return None
        sample, annotation, review = row
        return sample, annotation, review

    def stats(
        self,
        db: Session,
        *,
        series_id: int,
        episode_no: int,
        low_confidence_threshold: float,
    ) -> dict[str, int]:
        base = [
            DanmakuAiAnnotation.series_id == series_id,
            DanmakuAiAnnotation.episode_no == episode_no,
        ]

        def count(*extra: Any) -> int:
            return int(
                db.scalar(
                    select(func.count(DanmakuAiAnnotation.id)).where(*base, *extra)
                )
                or 0
            )

        return {
            "annotated_samples": count(),
            "pending_review": count(DanmakuAiAnnotation.review_status == "pending"),
            "confirmed": count(DanmakuAiAnnotation.review_status == "confirmed"),
            "needs_review": count(DanmakuAiAnnotation.review_status == "needs_review"),
            "low_confidence": count(
                DanmakuAiAnnotation.confidence < low_confidence_threshold
            ),
            "uncertain": count(DanmakuAiAnnotation.label == "uncertain"),
            "spoiler": count(DanmakuAiAnnotation.label == "spoiler"),
            "non_spoiler": count(DanmakuAiAnnotation.label == "non_spoiler"),
        }

    # --- Manual workbench (no AI rows are read) ---

    @staticmethod
    def _workbench_conditions(
        *,
        series_id: int,
        episode_no: int,
        status: str,
        label: str | None,
    ) -> list[Any]:
        conditions: list[Any] = [
            DanmakuSample.series_id == series_id,
            DanmakuSample.episode_no == episode_no,
        ]
        if status == "unannotated":
            conditions.append(DanmakuHumanReview.id.is_(None))
        elif status == "annotated":
            conditions.append(DanmakuHumanReview.id.is_not(None))
        elif status == "confirmed":
            conditions.append(DanmakuHumanReview.review_status == "confirmed")
        elif status == "needs_review":
            conditions.append(DanmakuHumanReview.review_status == "needs_review")
        if label is not None:
            conditions.append(DanmakuHumanReview.label == label)
        return conditions

    @staticmethod
    def _workbench_order(sort: str) -> list[Any]:
        reverse = sort == "video_time_desc"
        columns = (
            DanmakuSample.video_time_ms,
            DanmakuSample.source_record_index,
            DanmakuSample.id,
        )
        return [column.desc() if reverse else column.asc() for column in columns]

    def list_workbench_rows(
        self,
        db: Session,
        *,
        series_id: int,
        episode_no: int,
        status: str,
        label: str | None,
        sort: str,
        limit: int,
        offset: int,
    ) -> tuple[list[tuple[DanmakuSample, DanmakuHumanReview | None]], int]:
        conditions = self._workbench_conditions(
            series_id=series_id,
            episode_no=episode_no,
            status=status,
            label=label,
        )
        base = (
            select(DanmakuSample, DanmakuHumanReview)
            .outerjoin(
                DanmakuHumanReview,
                DanmakuHumanReview.danmaku_sample_id == DanmakuSample.id,
            )
            .where(*conditions)
        )
        total = int(
            db.scalar(
                select(func.count(DanmakuSample.id))
                .select_from(DanmakuSample)
                .outerjoin(
                    DanmakuHumanReview,
                    DanmakuHumanReview.danmaku_sample_id == DanmakuSample.id,
                )
                .where(*conditions)
            )
            or 0
        )
        rows = db.execute(
            base.order_by(*self._workbench_order(sort)).limit(limit).offset(offset)
        ).all()
        return [(sample, review) for sample, review in rows], total

    def get_workbench_row(
        self, db: Session, *, sample_id: int
    ) -> tuple[DanmakuSample, DanmakuHumanReview | None] | None:
        stmt = (
            select(DanmakuSample, DanmakuHumanReview)
            .outerjoin(
                DanmakuHumanReview,
                DanmakuHumanReview.danmaku_sample_id == DanmakuSample.id,
            )
            .where(DanmakuSample.id == sample_id)
        )
        row = db.execute(stmt).first()
        if row is None:
            return None
        sample, review = row
        return sample, review

    def locate_workbench_position(
        self,
        db: Session,
        *,
        sample: DanmakuSample,
        series_id: int,
        episode_no: int,
        status: str,
        label: str | None,
        sort: str,
    ) -> tuple[int, bool]:
        conditions = self._workbench_conditions(
            series_id=series_id,
            episode_no=episode_no,
            status=status,
            label=label,
        )
        found = bool(
            db.scalar(
                select(func.count(DanmakuSample.id))
                .select_from(DanmakuSample)
                .outerjoin(
                    DanmakuHumanReview,
                    DanmakuHumanReview.danmaku_sample_id == DanmakuSample.id,
                )
                .where(*conditions, DanmakuSample.id == sample.id)
            )
            or 0
        )
        if sort == "video_time_desc":
            before = or_(
                DanmakuSample.video_time_ms > sample.video_time_ms,
                and_(
                    DanmakuSample.video_time_ms == sample.video_time_ms,
                    DanmakuSample.source_record_index > sample.source_record_index,
                ),
                and_(
                    DanmakuSample.video_time_ms == sample.video_time_ms,
                    DanmakuSample.source_record_index == sample.source_record_index,
                    DanmakuSample.id > sample.id,
                ),
            )
        else:
            before = or_(
                DanmakuSample.video_time_ms < sample.video_time_ms,
                and_(
                    DanmakuSample.video_time_ms == sample.video_time_ms,
                    DanmakuSample.source_record_index < sample.source_record_index,
                ),
                and_(
                    DanmakuSample.video_time_ms == sample.video_time_ms,
                    DanmakuSample.source_record_index == sample.source_record_index,
                    DanmakuSample.id < sample.id,
                ),
            )
        position = int(
            db.scalar(
                select(func.count(DanmakuSample.id))
                .select_from(DanmakuSample)
                .outerjoin(
                    DanmakuHumanReview,
                    DanmakuHumanReview.danmaku_sample_id == DanmakuSample.id,
                )
                .where(*conditions, before)
            )
            or 0
        )
        return position, found

    def workbench_stats(
        self, db: Session, *, series_id: int, episode_no: int
    ) -> dict[str, int]:
        total = self.count_samples_in_episode(
            db, series_id=series_id, episode_no=episode_no
        )
        label_rows = db.execute(
            select(DanmakuHumanReview.label, func.count(DanmakuHumanReview.id))
            .join(
                DanmakuSample,
                DanmakuSample.id == DanmakuHumanReview.danmaku_sample_id,
            )
            .where(
                DanmakuSample.series_id == series_id,
                DanmakuSample.episode_no == episode_no,
            )
            .group_by(DanmakuHumanReview.label)
        ).all()
        labels = {label: int(count) for label, count in label_rows}
        status_rows = db.execute(
            select(
                DanmakuHumanReview.review_status,
                func.count(DanmakuHumanReview.id),
            )
            .join(
                DanmakuSample,
                DanmakuSample.id == DanmakuHumanReview.danmaku_sample_id,
            )
            .where(
                DanmakuSample.series_id == series_id,
                DanmakuSample.episode_no == episode_no,
            )
            .group_by(DanmakuHumanReview.review_status)
        ).all()
        statuses = {status: int(count) for status, count in status_rows}
        annotated = sum(labels.values())
        return {
            "total_samples": total,
            "annotated_samples": annotated,
            "unannotated_samples": max(0, total - annotated),
            "spoiler": labels.get("spoiler", 0),
            "non_spoiler": labels.get("non_spoiler", 0),
            "uncertain": labels.get("uncertain", 0),
            "confirmed": statuses.get("confirmed", 0),
            "needs_review": statuses.get("needs_review", 0),
        }

    def bulk_upsert_manual_reviews(
        self, db: Session, *, rows: list[dict[str, Any]]
    ) -> list[DanmakuHumanReview]:
        """Create or update human decisions for the manual workbench.

        Existing AI links are preserved. No AI table and no ``danmaku_samples``
        column is read or written by this method.
        """

        if not rows:
            return []
        sample_ids = [int(row["sample_id"]) for row in rows]
        existing_rows = db.scalars(
            select(DanmakuHumanReview).where(
                DanmakuHumanReview.danmaku_sample_id.in_(sample_ids)
            )
        ).all()
        existing = {row.danmaku_sample_id: row for row in existing_rows}
        reviewed_at = _utcnow()
        result: list[DanmakuHumanReview] = []
        for data in rows:
            sample_id = int(data["sample_id"])
            row = existing.get(sample_id)
            if row is None:
                row = DanmakuHumanReview(
                    danmaku_sample_id=sample_id,
                    ai_annotation_id=None,
                    series_id=int(data["series_id"]),
                    episode_no=int(data["episode_no"]),
                    ep_id=data.get("ep_id"),
                    label=str(data["label"]),
                    spoiler_type=data.get("spoiler_type"),
                    matched_event_id=data.get("matched_event_id"),
                    review_status=str(data["review_status"]),
                    review_action=str(data["review_action"]),
                    reviewer=str(data["reviewer"]),
                    review_note=data.get("review_note"),
                    reviewed_at=reviewed_at,
                )
                db.add(row)
                existing[sample_id] = row
            else:
                row.series_id = int(data["series_id"])
                row.episode_no = int(data["episode_no"])
                row.ep_id = data.get("ep_id")
                row.label = str(data["label"])
                row.spoiler_type = data.get("spoiler_type")
                row.matched_event_id = data.get("matched_event_id")
                row.review_status = str(data["review_status"])
                row.review_action = str(data["review_action"])
                row.reviewer = str(data["reviewer"])
                row.review_note = data.get("review_note")
                row.reviewed_at = reviewed_at
            result.append(row)
        try:
            db.commit()
            for row in result:
                db.refresh(row)
        except Exception:
            db.rollback()
            raise
        return result
