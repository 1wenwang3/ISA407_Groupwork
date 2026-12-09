"""Database access for story sources, episodes, mappings, events, and time candidates."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.story import (
    EpisodeMapping,
    Series,
    StoryEpisode,
    StoryEvent,
    StoryEventTimeCandidate,
    StorySource,
)


class StoryRepository:
    # --- Series / mappings ---

    def get_or_create_series(
        self, db: Session, *, series_key: str, title: str | None = None
    ) -> Series:
        series = db.scalar(select(Series).where(Series.series_key == series_key))
        if series:
            if title and not series.title:
                series.title = title
                db.commit()
                db.refresh(series)
            return series
        series = Series(series_key=series_key, title=title)
        db.add(series)
        db.commit()
        db.refresh(series)
        return series

    def list_mappings(self, db: Session, *, series_key: str) -> list[EpisodeMapping]:
        series = db.scalar(select(Series).where(Series.series_key == series_key))
        if not series:
            return []
        stmt = (
            select(EpisodeMapping)
            .where(EpisodeMapping.series_id == series.id)
            .order_by(EpisodeMapping.ep_no.asc(), EpisodeMapping.id.asc())
        )
        return list(db.scalars(stmt).all())

    def get_verified_mapping(
        self, db: Session, *, series_key: str, ep_no: int
    ) -> EpisodeMapping | None:
        series = db.scalar(select(Series).where(Series.series_key == series_key))
        if not series:
            return None
        stmt = select(EpisodeMapping).where(
            EpisodeMapping.series_id == series.id,
            EpisodeMapping.ep_no == ep_no,
            EpisodeMapping.verified.is_(True),
            EpisodeMapping.ep_id.is_not(None),
        )
        mapping = db.scalar(stmt)
        if mapping is None or not mapping.ep_id:
            return None
        return mapping

    def upsert_mapping(
        self,
        db: Session,
        *,
        series_key: str,
        ep_no: int,
        ep_id: str | None,
        cid: str | None,
        aid: str | None,
        evidence: str | None,
        verified: bool,
    ) -> EpisodeMapping:
        series = self.get_or_create_series(db, series_key=series_key)
        mapping = db.scalar(
            select(EpisodeMapping).where(
                EpisodeMapping.series_id == series.id,
                EpisodeMapping.ep_no == ep_no,
            )
        )
        if mapping is None:
            mapping = EpisodeMapping(series_id=series.id, ep_no=ep_no)
            db.add(mapping)

        # Safety: never auto-verify and never guess IDs. verified mappings require explicit ep_id.
        mapping.ep_id = ep_id.strip() if ep_id and ep_id.strip() else None
        mapping.cid = cid.strip() if cid and cid.strip() else None
        mapping.aid = aid.strip() if aid and aid.strip() else None
        mapping.evidence = evidence.strip() if evidence and evidence.strip() else None
        mapping.verified = bool(verified and mapping.ep_id)
        if mapping.verified:
            mapping.verified_at = mapping.verified_at or datetime.now(timezone.utc)
        else:
            mapping.verified_at = None

        db.commit()
        db.refresh(mapping)
        return mapping

    # --- Sources / episodes ---

    def get_source_by_hash(
        self,
        db: Session,
        *,
        series_key: str,
        content_sha256: str,
        source_kind: str,
    ) -> StorySource | None:
        stmt = select(StorySource).where(
            StorySource.series_key == series_key,
            StorySource.content_sha256 == content_sha256,
            StorySource.source_kind == source_kind,
        )
        return db.scalar(stmt)

    def create_source_with_episodes(
        self,
        db: Session,
        *,
        source: dict[str, object],
        episodes: Sequence[dict[str, object]],
    ) -> StorySource:
        db_source = StorySource(**source)
        db.add(db_source)
        db.flush()
        for episode in episodes:
            db.add(StoryEpisode(source_id=db_source.id, **episode))
        db.commit()
        db.refresh(db_source)
        return db_source

    def list_sources(self, db: Session, *, series_key: str | None = None) -> list[StorySource]:
        stmt = select(StorySource)
        if series_key:
            stmt = stmt.where(StorySource.series_key == series_key)
        stmt = stmt.order_by(StorySource.imported_at.desc(), StorySource.id.desc())
        return list(db.scalars(stmt).all())

    def list_episodes(
        self,
        db: Session,
        *,
        series_key: str,
        source_id: str | None = None,
    ) -> list[StoryEpisode]:
        stmt = select(StoryEpisode).where(StoryEpisode.series_key == series_key)
        if source_id:
            stmt = stmt.join(StorySource, StorySource.id == StoryEpisode.source_id).where(
                StorySource.source_id == source_id
            )
        stmt = stmt.order_by(StoryEpisode.ep_no.asc(), StoryEpisode.id.asc())
        return list(db.scalars(stmt).all())

    def get_episode(self, db: Session, *, series_key: str, ep_no: int) -> StoryEpisode | None:
        stmt = (
            select(StoryEpisode)
            .where(StoryEpisode.series_key == series_key, StoryEpisode.ep_no == ep_no)
            .order_by(StoryEpisode.created_at.desc(), StoryEpisode.id.desc())
        )
        return db.scalar(stmt)

    # --- Events ---

    def list_events(
        self,
        db: Session,
        *,
        series_key: str,
        ep_no: int | None = None,
    ) -> tuple[list[StoryEvent], int]:
        stmt = select(StoryEvent).where(StoryEvent.series_key == series_key)
        count_stmt = select(func.count(StoryEvent.id)).where(StoryEvent.series_key == series_key)
        if ep_no is not None:
            stmt = stmt.where(StoryEvent.ep_no == ep_no)
            count_stmt = count_stmt.where(StoryEvent.ep_no == ep_no)
        stmt = stmt.order_by(
            StoryEvent.ep_no.asc(), StoryEvent.event_index.asc().nulls_last(), StoryEvent.id.asc()
        )
        total = int(db.scalar(count_stmt) or 0)
        return list(db.scalars(stmt).all()), total

    def create_event(self, db: Session, *, event: dict[str, object]) -> StoryEvent:
        row = StoryEvent(**event)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def create_event_with_candidates(
        self,
        db: Session,
        *,
        event: dict[str, object],
        candidates: Sequence[dict[str, object]],
    ) -> StoryEvent:
        """Insert one event and its candidates in a single transaction."""

        row = StoryEvent(**event)
        db.add(row)
        db.flush()
        for candidate in candidates:
            db.add(
                StoryEventTimeCandidate(
                    **candidate,
                    event_id=row.event_id,
                )
            )
        db.commit()
        db.refresh(row)
        return row

    def create_events_with_candidates(
        self,
        db: Session,
        *,
        items: Sequence[tuple[dict[str, object], Sequence[dict[str, object]]]],
    ) -> list[StoryEvent]:
        """Insert multiple events and their candidates atomically.

        Manual/import batches must commit together. A single bad event or
        candidate must roll back the whole batch instead of leaving a partially
        imported episode behind.
        """

        rows: list[StoryEvent] = []
        try:
            for event, candidates in items:
                row = StoryEvent(**event)
                db.add(row)
                db.flush()
                for candidate in candidates:
                    db.add(
                        StoryEventTimeCandidate(
                            **candidate,
                            event_id=row.event_id,
                        )
                    )
                rows.append(row)
            db.commit()
        except Exception:
            db.rollback()
            raise

        for row in rows:
            db.refresh(row)
        return rows

    # --- Time candidates ---

    def get_event_by_event_id(self, db: Session, *, event_id: str) -> StoryEvent | None:
        return db.scalar(select(StoryEvent).where(StoryEvent.event_id == event_id))

    def create_time_candidate(
        self, db: Session, *, candidate: dict[str, object]
    ) -> StoryEventTimeCandidate:
        row = StoryEventTimeCandidate(**candidate)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def list_candidate_ids(self, db: Session, *, event_id: str) -> set[str]:
        stmt = select(StoryEventTimeCandidate.candidate_id).where(
            StoryEventTimeCandidate.event_id == event_id
        )
        return set(db.scalars(stmt).all())

    def list_time_candidates(
        self, db: Session, *, event_id: str
    ) -> tuple[list[StoryEventTimeCandidate], int]:
        stmt = (
            select(StoryEventTimeCandidate)
            .where(StoryEventTimeCandidate.event_id == event_id)
            .order_by(
                StoryEventTimeCandidate.candidate_start_time_ms.asc(),
                StoryEventTimeCandidate.id.asc(),
            )
        )
        total = int(
            db.scalar(
                select(func.count(StoryEventTimeCandidate.id)).where(
                    StoryEventTimeCandidate.event_id == event_id
                )
            )
            or 0
        )
        return list(db.scalars(stmt).all()), total
