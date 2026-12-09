"""Database access for normalized Bilibili danmaku samples."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.orm import Session

from app.models.danmaku import DanmakuSample, DanmakuSourceFile
from app.models.story import EpisodeMapping, Series, StoryEpisode


class DanmakuRepository:
    def get_series(self, db: Session, *, series_key: str) -> Series | None:
        return db.scalar(select(Series).where(Series.series_key == series_key))

    def get_story_episode(
        self, db: Session, *, series_key: str, episode_no: int
    ) -> StoryEpisode | None:
        return db.scalar(
            select(StoryEpisode)
            .where(
                StoryEpisode.series_key == series_key,
                StoryEpisode.ep_no == episode_no,
            )
            .order_by(StoryEpisode.created_at.desc(), StoryEpisode.id.desc())
        )

    def list_story_episodes(self, db: Session, *, series_key: str) -> list[StoryEpisode]:
        stmt = (
            select(StoryEpisode)
            .where(StoryEpisode.series_key == series_key)
            .order_by(StoryEpisode.ep_no.asc(), StoryEpisode.id.asc())
        )
        return list(db.scalars(stmt).all())

    def get_verified_ep_id(
        self, db: Session, *, series_id: int, episode_no: int
    ) -> str | None:
        stmt = select(EpisodeMapping.ep_id).where(
            EpisodeMapping.series_id == series_id,
            EpisodeMapping.ep_no == episode_no,
            EpisodeMapping.verified.is_(True),
            EpisodeMapping.ep_id.is_not(None),
        )
        ep_id = db.scalar(stmt)
        return ep_id if ep_id else None

    def existing_source_records(
        self,
        db: Session,
        *,
        series_id: int,
        source_file: str,
    ) -> dict[int, str]:
        stmt = select(
            DanmakuSample.source_record_index,
            DanmakuSample.content_hash,
        ).where(
            DanmakuSample.series_id == series_id,
            DanmakuSample.source_file == source_file,
        )
        return {int(index): str(content_hash) for index, content_hash in db.execute(stmt).all()}

    def get_source_file(
        self,
        db: Session,
        *,
        series_id: int,
        source_file: str,
    ) -> DanmakuSourceFile | None:
        stmt = select(DanmakuSourceFile).where(
            DanmakuSourceFile.series_id == series_id,
            DanmakuSourceFile.source_file == source_file,
        )
        return db.scalar(stmt)

    def list_source_files(
        self,
        db: Session,
        *,
        series_id: int,
    ) -> list[DanmakuSourceFile]:
        stmt = (
            select(DanmakuSourceFile)
            .where(DanmakuSourceFile.series_id == series_id)
            .order_by(
                DanmakuSourceFile.episode_no.asc(),
                DanmakuSourceFile.source_file.asc(),
            )
        )
        return list(db.scalars(stmt).all())

    def update_episode_links(
        self,
        db: Session,
        *,
        series_id: int,
        episode_no: int,
        ep_id: str | None,
        story_episode_id: int | None,
        source_file: str | None = None,
    ) -> int:
        """Refresh external/internal episode links without touching sample content.

        When ``source_file`` is given, only rows from that one imported file are
        touched. Sample text, times, hashes, labels, and annotation fields are
        never part of the update.
        """

        values: dict[str, Any] = {"ep_id": ep_id}
        if story_episode_id is not None:
            values["episode_id"] = story_episode_id
        conditions = [
            DanmakuSample.series_id == series_id,
            DanmakuSample.episode_no == episode_no,
        ]
        if source_file is not None:
            conditions.append(DanmakuSample.source_file == source_file)
        try:
            result = db.execute(
                update(DanmakuSample).where(*conditions).values(**values)
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        return int(result.rowcount or 0)

    def save_source_file(
        self,
        db: Session,
        *,
        source_file_data: dict[str, Any],
    ) -> DanmakuSourceFile:
        """Insert/update file metadata without replacing sample rows."""

        series_id = int(source_file_data["series_id"])
        source_file = str(source_file_data["source_file"])
        row = self.get_source_file(db, series_id=series_id, source_file=source_file)
        if row is None:
            row = DanmakuSourceFile(
                series_id=series_id,
                episode_no=int(source_file_data["episode_no"]),
                source_file=source_file,
                file_sha256=str(source_file_data["file_sha256"]),
                file_size_bytes=int(source_file_data["file_size_bytes"]),
                raw_record_count=int(source_file_data["raw_record_count"]),
                parsed_record_count=int(source_file_data["parsed_record_count"]),
                empty_text_count=int(source_file_data.get("empty_text_count", 0)),
                invalid_record_count=int(source_file_data.get("invalid_record_count", 0)),
                duplicate_content_count=int(
                    source_file_data.get("duplicate_content_count", 0)
                ),
                earliest_video_time_ms=source_file_data.get("earliest_video_time_ms"),
                latest_video_time_ms=source_file_data.get("latest_video_time_ms"),
                last_action=str(source_file_data["last_action"]),
            )
        else:
            row.episode_no = int(source_file_data["episode_no"])
            row.file_sha256 = str(source_file_data["file_sha256"])
            row.file_size_bytes = int(source_file_data["file_size_bytes"])
            row.raw_record_count = int(source_file_data["raw_record_count"])
            row.parsed_record_count = int(source_file_data["parsed_record_count"])
            row.empty_text_count = int(source_file_data.get("empty_text_count", 0))
            row.invalid_record_count = int(source_file_data.get("invalid_record_count", 0))
            row.duplicate_content_count = int(
                source_file_data.get("duplicate_content_count", 0)
            )
            row.earliest_video_time_ms = source_file_data.get("earliest_video_time_ms")
            row.latest_video_time_ms = source_file_data.get("latest_video_time_ms")
            row.last_action = str(source_file_data["last_action"])
        try:
            db.add(row)
            db.commit()
            db.refresh(row)
        except Exception:
            db.rollback()
            raise
        return row

    def replace_source_file(
        self,
        db: Session,
        *,
        series_id: int,
        source_file: str,
        rows: Sequence[dict[str, Any]],
        source_file_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Replace exactly one series+source file in one transaction.

        Other episodes/files are deliberately excluded from both the delete and
        insert. The file metadata row is updated in the same transaction so a
        failed update cannot leave a half-replaced source.
        """

        existing_record = self.get_source_file(
            db,
            series_id=series_id,
            source_file=source_file,
        )
        previous_file_sha256 = (
            existing_record.file_sha256 if existing_record is not None else None
        )
        previous_record_count = int(
            db.scalar(
                select(func.count(DanmakuSample.id)).where(
                    DanmakuSample.series_id == series_id,
                    DanmakuSample.source_file == source_file,
                )
            )
            or 0
        )

        try:
            db.execute(
                delete(DanmakuSample).where(
                    DanmakuSample.series_id == series_id,
                    DanmakuSample.source_file == source_file,
                )
            )
            if rows:
                db.add_all([DanmakuSample(**row) for row in rows])

            record = existing_record
            if record is None:
                record = DanmakuSourceFile(
                    series_id=series_id,
                    episode_no=int(source_file_data["episode_no"]),
                    source_file=source_file,
                    file_sha256=str(source_file_data["file_sha256"]),
                    previous_file_sha256=previous_file_sha256,
                    previous_record_count=previous_record_count,
                    file_size_bytes=int(source_file_data["file_size_bytes"]),
                    raw_record_count=int(source_file_data["raw_record_count"]),
                    parsed_record_count=int(source_file_data["parsed_record_count"]),
                    empty_text_count=int(source_file_data.get("empty_text_count", 0)),
                    invalid_record_count=int(
                        source_file_data.get("invalid_record_count", 0)
                    ),
                    duplicate_content_count=int(
                        source_file_data.get("duplicate_content_count", 0)
                    ),
                    earliest_video_time_ms=source_file_data.get(
                        "earliest_video_time_ms"
                    ),
                    latest_video_time_ms=source_file_data.get("latest_video_time_ms"),
                    last_action=str(source_file_data["last_action"]),
                )
            else:
                record.episode_no = int(source_file_data["episode_no"])
                record.previous_file_sha256 = previous_file_sha256
                record.previous_record_count = previous_record_count
                record.file_sha256 = str(source_file_data["file_sha256"])
                record.file_size_bytes = int(source_file_data["file_size_bytes"])
                record.raw_record_count = int(source_file_data["raw_record_count"])
                record.parsed_record_count = int(source_file_data["parsed_record_count"])
                record.empty_text_count = int(source_file_data.get("empty_text_count", 0))
                record.invalid_record_count = int(
                    source_file_data.get("invalid_record_count", 0)
                )
                record.duplicate_content_count = int(
                    source_file_data.get("duplicate_content_count", 0)
                )
                record.earliest_video_time_ms = source_file_data.get(
                    "earliest_video_time_ms"
                )
                record.latest_video_time_ms = source_file_data.get("latest_video_time_ms")
                record.last_action = str(source_file_data["last_action"])
            db.add(record)
            db.commit()
        except Exception:
            db.rollback()
            raise

        return {
            "previous_file_sha256": previous_file_sha256,
            "previous_record_count": previous_record_count,
        }

    def add_many(self, db: Session, records: Sequence[dict[str, Any]]) -> int:
        if not records:
            return 0
        rows = [DanmakuSample(**record) for record in records]
        try:
            db.add_all(rows)
            db.commit()
        except Exception:
            db.rollback()
            raise
        return len(rows)

    @staticmethod
    def _sample_conditions(
        *,
        series_id: int,
        episode_no: int | None = None,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
        mode: int | None = None,
        annotation_status: str | None = None,
        unlabeled_only: bool = False,
    ) -> list[Any]:
        conditions: list[Any] = [DanmakuSample.series_id == series_id]
        if episode_no is not None:
            conditions.append(DanmakuSample.episode_no == episode_no)
        if start_time_ms is not None:
            conditions.append(DanmakuSample.video_time_ms >= start_time_ms)
        if end_time_ms is not None:
            conditions.append(DanmakuSample.video_time_ms <= end_time_ms)
        if mode is not None:
            conditions.append(DanmakuSample.mode == mode)
        if annotation_status is not None:
            conditions.append(DanmakuSample.annotation_status == annotation_status)
        if unlabeled_only:
            conditions.append(DanmakuSample.label.is_(None))
        return conditions

    def count_samples(
        self,
        db: Session,
        *,
        series_id: int,
        episode_no: int | None = None,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
        mode: int | None = None,
        annotation_status: str | None = None,
        unlabeled_only: bool = False,
    ) -> int:
        conditions = self._sample_conditions(
            series_id=series_id,
            episode_no=episode_no,
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
            mode=mode,
            annotation_status=annotation_status,
            unlabeled_only=unlabeled_only,
        )
        return int(
            db.scalar(select(func.count(DanmakuSample.id)).where(*conditions)) or 0
        )

    def list_samples(
        self,
        db: Session,
        *,
        series_id: int,
        episode_no: int | None = None,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
        mode: int | None = None,
        annotation_status: str | None = None,
        unlabeled_only: bool = False,
        limit: int,
        offset: int,
    ) -> tuple[list[DanmakuSample], int]:
        conditions = self._sample_conditions(
            series_id=series_id,
            episode_no=episode_no,
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
            mode=mode,
            annotation_status=annotation_status,
            unlabeled_only=unlabeled_only,
        )
        total = int(
            db.scalar(select(func.count(DanmakuSample.id)).where(*conditions)) or 0
        )
        stmt = (
            select(DanmakuSample)
            .where(*conditions)
            .order_by(
                DanmakuSample.episode_no.asc(),
                DanmakuSample.video_time_ms.asc(),
                DanmakuSample.source_record_index.asc(),
                DanmakuSample.id.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        return list(db.scalars(stmt).all()), total

    def episode_stats(
        self, db: Session, *, series_id: int
    ) -> list[dict[str, Any]]:
        stmt = (
            select(
                DanmakuSample.episode_no,
                func.count(DanmakuSample.id).label("sample_count"),
                func.sum(case((DanmakuSample.label.is_(None), 1), else_=0)).label(
                    "unlabeled_count"
                ),
                func.min(DanmakuSample.video_time_ms).label("earliest_video_time_ms"),
                func.max(DanmakuSample.video_time_ms).label("latest_video_time_ms"),
                func.max(DanmakuSample.ep_id).label("ep_id"),
            )
            .where(DanmakuSample.series_id == series_id)
            .group_by(DanmakuSample.episode_no)
            .order_by(DanmakuSample.episode_no.asc())
        )
        return [dict(row._mapping) for row in db.execute(stmt).all()]

    def distribution(
        self,
        db: Session,
        *,
        series_id: int,
        field: str,
        episode_no: int | None = None,
    ) -> dict[str, int]:
        if field not in {"mode", "pool"}:
            raise ValueError("unsupported distribution field")
        column = DanmakuSample.mode if field == "mode" else DanmakuSample.pool
        conditions = self._sample_conditions(
            series_id=series_id,
            episode_no=episode_no,
        )
        stmt = (
            select(column, func.count(DanmakuSample.id))
            .where(*conditions)
            .group_by(column)
            .order_by(column.asc())
        )
        result: dict[str, int] = {}
        for value, count in db.execute(stmt).all():
            key = "unknown" if value is None else str(value)
            result[key] = int(count)
        return result

    def dataset_counts(self, db: Session, *, series_id: int) -> dict[str, int]:
        stmt = select(
            func.count(DanmakuSample.id),
            func.sum(case((DanmakuSample.label.is_(None), 1), else_=0)),
            func.count(func.distinct(DanmakuSample.content_hash)),
            func.count(func.distinct(DanmakuSample.episode_no)),
        ).where(DanmakuSample.series_id == series_id)
        total, unlabeled, distinct_hashes, episode_count = db.execute(stmt).one()
        total_count = int(total or 0)
        return {
            "total_samples": total_count,
            "unlabeled_count": int(unlabeled or 0),
            "labeled_count": total_count - int(unlabeled or 0),
            "duplicate_content_count": total_count - int(distinct_hashes or 0),
            "episode_count": int(episode_count or 0),
        }
