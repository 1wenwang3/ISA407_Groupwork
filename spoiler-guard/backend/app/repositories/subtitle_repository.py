"""Database access for normalized subtitle cues."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.subtitle import SubtitleCue


class SubtitleRepository:
    def add_many(self, db: Session, records: Sequence[dict[str, object]]) -> list[SubtitleCue]:
        cues = [SubtitleCue(**record) for record in records]
        if not cues:
            return []
        db.add_all(cues)
        db.commit()
        for cue in cues:
            db.refresh(cue)
        return cues

    def list_by_episode(
        self,
        db: Session,
        ep_id: str,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[SubtitleCue], int]:
        total = db.scalar(
            select(func.count(SubtitleCue.id)).where(SubtitleCue.ep_id == ep_id)
        )
        statement = (
            select(SubtitleCue)
            .where(SubtitleCue.ep_id == ep_id)
            .order_by(SubtitleCue.start_time_ms.asc(), SubtitleCue.id.asc())
            .limit(limit)
            .offset(offset)
        )
        return list(db.scalars(statement).all()), int(total or 0)
