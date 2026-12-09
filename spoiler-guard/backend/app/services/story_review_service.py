"""Review-only service for story events, stages and reveal points.

The service deliberately never promotes stage candidates into
``StoryEvent.reveal_time_ms``. It validates edits, keeps the imported raw
evidence immutable, uses optimistic locking, and writes one audit row in the
same transaction as every accepted change.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.story import (
    StoryEvent,
    StoryEventRevealPoint,
    StoryEventTimeCandidate,
    StoryReviewAuditLog,
)
from app.repositories.story_review_repository import StoryReviewRepository
from app.schemas.story_review import (
    CandidateReviewStatus,
    CandidateUpdateRequest,
    EventUpdateRequest,
    RevealPointUpdateRequest,
    RevealReviewStatus,
    ReviewActionRequest,
    ReviewAuditLogOut,
    ReviewEpisodeStatsOut,
    ReviewEventDetailOut,
    ReviewEventListItemOut,
    ReviewEventListResponse,
    ReviewRevealPointListResponse,
    ReviewRevealPointOut,
    ReviewStageOut,
    ReviewStatsOut,
)
from app.services.story_event_taxonomy import (
    DEFAULT_SEVERITY_BY_TYPE,
    StoryEventType,
    allowed_event_type_values,
)
from app.services.story_timecode import format_ms_as_timecode

FOLLOW_EARLIEST = "跟随本事件最早触发点"
CONTINUATION = "延续"

EVENT_REVIEW_STATUSES = ("draft", "confirmed", "rejected")
CANDIDATE_REVIEW_STATUSES = ("candidate", "confirmed", "rejected")
REVEAL_REVIEW_STATUSES = ("needs_review", "confirmed", "rejected")


class StoryReviewError(Exception):
    """Base class for normalized review-workbench errors."""


class StoryReviewNotFoundError(StoryReviewError):
    pass


class StoryReviewValidationError(StoryReviewError):
    pass


class StoryReviewConflictError(StoryReviewError):
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _json_default(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _json_dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=_json_default)


def _json_loads_dict(value: str | None) -> dict[str, Any] | None:
    if not value:
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _characters_from_json(value: str | None) -> list[str] | None:
    if value is None:
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, list):
        return None
    return [str(item) for item in parsed if str(item).strip()]


def _as_text_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item).strip()]


def _normalize_event_status_filter(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = value.strip()
    if cleaned in ("", "all"):
        return None
    if cleaned in ("pending", "unreviewed", "unverified"):
        return "draft"
    if cleaned not in EVENT_REVIEW_STATUSES:
        raise StoryReviewValidationError(
            f"unsupported event review_status filter: {cleaned}"
        )
    return cleaned


class StoryReviewService:
    def __init__(self, repository: StoryReviewRepository | None = None) -> None:
        self.repository = repository or StoryReviewRepository()

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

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
    ) -> ReviewEventListResponse:
        if event_type and event_type not in allowed_event_type_values():
            raise StoryReviewValidationError(f"unsupported event_type filter: {event_type}")
        status_filter = _normalize_event_status_filter(review_status)
        rows, total = self.repository.list_events(
            db,
            series_key=series_key,
            ep_no=ep_no,
            event_type=event_type or None,
            review_status=status_filter,
            keyword=(keyword or "").strip() or None,
            limit=limit,
            offset=offset,
        )
        event_ids = [row.event_id for row in rows]
        candidates = self.repository.list_candidates_for_events(
            db, event_ids=event_ids
        )
        reveals = self.repository.list_reveal_points_for_events(
            db, event_ids=event_ids
        )
        stage_counts, reveal_counts = self._group_counts(candidates, reveals)
        items = [
            self._event_list_item(
                row,
                stage_counts.get(row.event_id, {}),
                reveal_counts.get(row.event_id, {}),
            )
            for row in rows
        ]
        return ReviewEventListResponse(
            series_key=series_key,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_event_detail(self, db: Session, *, event_id: str) -> ReviewEventDetailOut:
        event = self._get_event(db, event_id)
        candidates = self.repository.list_candidates_for_events(
            db, event_ids=[event.event_id]
        )
        reveals = self.repository.list_reveal_points_for_events(
            db, event_ids=[event.event_id]
        )
        stage_counts, reveal_counts = self._group_counts(candidates, reveals)
        raw = _json_loads_dict(event.raw_evidence)
        originals = self._stage_originals(raw)
        earliest = self._earliest_trigger(candidates)
        stages = [
            self._stage_out(candidate, originals, earliest)
            for candidate in candidates
        ]
        reveal_points = [
            self._reveal_out(point, event=event)
            for point in reveals
        ]
        logs = self.repository.list_audit_logs(
            db, event_id=event.event_id, limit=100
        )
        base = self._event_list_item(
            event,
            stage_counts.get(event.event_id, {}),
            reveal_counts.get(event.event_id, {}),
        )
        return ReviewEventDetailOut(
            **base.model_dump(),
            keywords=_as_text_list(event.keywords),
            spoiler_content=event.spoiler_content,
            extraction_source=event.extraction_source,
            confidence=event.confidence,
            extraction_note=event.extraction_note,
            reveal_time_ms=event.reveal_time_ms,
            reveal_end_ms=event.reveal_end_ms,
            raw_evidence=event.raw_evidence,
            raw_evidence_json=raw,
            created_at=event.created_at,
            stages=stages,
            reveal_points=reveal_points,
            audit_logs=[self._audit_out(log) for log in logs],
        )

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
    ) -> ReviewRevealPointListResponse:
        if review_status and review_status not in REVEAL_REVIEW_STATUSES:
            raise StoryReviewValidationError(
                f"unsupported reveal review_status filter: {review_status}"
            )
        rows, total = self.repository.list_reveal_points(
            db,
            series_key=series_key,
            ep_no=ep_no,
            event_id=event_id or None,
            review_status=review_status or None,
            kind=kind or None,
            limit=limit,
            offset=offset,
        )
        events: dict[str, StoryEvent] = {}
        for point in rows:
            if point.event_id not in events:
                event = self.repository.get_event(db, event_id=point.event_id)
                if event is not None:
                    events[point.event_id] = event
        items = [
            self._reveal_out(point, event=events.get(point.event_id))
            for point in rows
        ]
        return ReviewRevealPointListResponse(
            series_key=series_key,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_stats(self, db: Session, *, series_key: str) -> ReviewStatsOut:
        events = self.repository.list_all_events(db, series_key=series_key)
        candidates = self.repository.list_candidates_for_events(
            db, event_ids=[event.event_id for event in events]
        )
        reveals = self.repository.list_all_reveal_points(db, series_key=series_key)
        episode_numbers = self.repository.list_mapping_episode_numbers(
            db, series_key=series_key
        )
        for event in events:
            if event.ep_no not in episode_numbers:
                episode_numbers.append(event.ep_no)
        for point in reveals:
            if point.ep_no not in episode_numbers:
                episode_numbers.append(point.ep_no)
        if not episode_numbers:
            episode_numbers = list(range(1, 11))

        event_ep_by_id = {event.event_id: event.ep_no for event in events}
        by_episode: dict[int, dict[str, int]] = {
            ep_no: {
                "event_count": 0,
                "stage_count": 0,
                "confirmed_stage_count": 0,
                "rejected_stage_count": 0,
                "pending_stage_count": 0,
                "reveal_point_count": 0,
                "reveal_confirmed_count": 0,
                "reveal_needs_review_count": 0,
                "reveal_rejected_count": 0,
                "reveal_unverified_count": 0,
            }
            for ep_no in sorted(set(episode_numbers))
        }

        event_status_counts = {status: 0 for status in EVENT_REVIEW_STATUSES}
        stage_status_counts = {status: 0 for status in CANDIDATE_REVIEW_STATUSES}
        reveal_status_counts = {status: 0 for status in REVEAL_REVIEW_STATUSES}

        for event in events:
            bucket = by_episode[event.ep_no]
            bucket["event_count"] += 1
            event_status_counts[event.review_status] = (
                event_status_counts.get(event.review_status, 0) + 1
            )

        for candidate in candidates:
            ep_no = event_ep_by_id.get(candidate.event_id)
            if ep_no is None:
                continue
            bucket = by_episode[ep_no]
            bucket["stage_count"] += 1
            if candidate.review_status == "confirmed":
                bucket["confirmed_stage_count"] += 1
            elif candidate.review_status == "rejected":
                bucket["rejected_stage_count"] += 1
            else:
                bucket["pending_stage_count"] += 1
            stage_status_counts[candidate.review_status] = (
                stage_status_counts.get(candidate.review_status, 0) + 1
            )

        for point in reveals:
            bucket = by_episode.get(point.ep_no)
            if bucket is None:
                continue
            bucket["reveal_point_count"] += 1
            if point.review_status == "confirmed":
                bucket["reveal_confirmed_count"] += 1
            elif point.review_status == "rejected":
                bucket["reveal_rejected_count"] += 1
            else:
                bucket["reveal_needs_review_count"] += 1
            if point.status == "unverified":
                bucket["reveal_unverified_count"] += 1
            reveal_status_counts[point.review_status] = (
                reveal_status_counts.get(point.review_status, 0) + 1
            )

        by_episode_rows = [
            ReviewEpisodeStatsOut(ep_no=ep_no, **values)
            for ep_no, values in sorted(by_episode.items())
        ]
        return ReviewStatsOut(
            series_key=series_key,
            total_events=len(events),
            total_stages=len(candidates),
            total_reveal_points=len(reveals),
            event_review_status_counts=event_status_counts,
            stage_review_status_counts=stage_status_counts,
            reveal_review_status_counts=reveal_status_counts,
            by_episode=by_episode_rows,
        )

    # ------------------------------------------------------------------
    # Event mutations
    # ------------------------------------------------------------------

    def update_event(
        self, db: Session, *, event_id: str, request: EventUpdateRequest
    ) -> ReviewEventDetailOut:
        event = self._get_event(db, event_id)
        self._ensure_version(event, request.expected_version)
        before = self._event_snapshot(event)
        changed = request.model_fields_set

        try:
            if "event_description" in changed and request.event_description is not None:
                event.event_description = request.event_description
            if "characters" in changed and request.characters is not None:
                event.characters = list(request.characters)
            if "keywords" in changed and request.keywords is not None:
                event.keywords = list(request.keywords)
            if "event_type" in changed and request.event_type is not None:
                event.spoiler_type = request.event_type
            if "severity" in changed:
                event.severity = request.severity
            if "spoiler_content" in changed:
                event.spoiler_content = request.spoiler_content
            if "extraction_note" in changed:
                event.extraction_note = request.extraction_note

            event.version += 1
            after = self._event_snapshot(event)
            self._write_audit(
                db,
                series_key=event.series_key,
                object_type="event",
                object_id=event.event_id,
                event_id=event.event_id,
                action="update",
                reviewer=request.reviewer,
                reason=request.reason,
                before=before,
                after=after,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        db.refresh(event)
        return self.get_event_detail(db, event_id=event.event_id)

    def review_event(
        self, db: Session, *, event_id: str, request: ReviewActionRequest
    ) -> ReviewEventDetailOut:
        event = self._get_event(db, event_id)
        self._ensure_version(event, request.expected_version)
        target = {
            "confirm": "confirmed",
            "reject": "rejected",
            "reset": "draft",
        }[request.action]
        before = self._event_snapshot(event)
        try:
            event.review_status = target
            event.version += 1
            after = self._event_snapshot(event)
            self._write_audit(
                db,
                series_key=event.series_key,
                object_type="event",
                object_id=event.event_id,
                event_id=event.event_id,
                action=request.action if request.action != "confirm" else "confirm",
                reviewer=request.reviewer,
                reason=request.reason,
                before=before,
                after=after,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        db.refresh(event)
        return self.get_event_detail(db, event_id=event.event_id)

    # ------------------------------------------------------------------
    # Candidate mutations
    # ------------------------------------------------------------------

    def update_candidate(
        self,
        db: Session,
        *,
        candidate_id: str,
        request: CandidateUpdateRequest,
    ) -> ReviewStageOut:
        candidate = self._get_candidate(db, candidate_id)
        self._ensure_version(candidate, request.expected_version)
        event = self._get_event(db, candidate.event_id)
        all_candidates = self.repository.list_candidates_for_events(
            db, event_ids=[candidate.event_id]
        )
        originals = self._stage_originals(_json_loads_dict(event.raw_evidence))
        earliest = self._earliest_trigger(all_candidates)
        original = originals.get(candidate.stage_id)
        before = self._candidate_snapshot(candidate, original, earliest)
        changed = request.model_fields_set

        new_start = candidate.candidate_start_time_ms
        new_end = candidate.candidate_end_time_ms
        new_trigger = candidate.trigger_time_ms
        if "window_start_ms" in changed:
            if request.window_start_ms is None:
                raise StoryReviewValidationError("candidate window start cannot be empty")
            new_start = int(request.window_start_ms)
        if "window_end_ms" in changed:
            if request.window_end_ms is None:
                raise StoryReviewValidationError("candidate window end cannot be empty")
            new_end = int(request.window_end_ms)
        if "trigger_time_ms" in changed:
            new_trigger = request.trigger_time_ms

        if new_end <= new_start:
            raise StoryReviewValidationError(
                "candidate window end must be greater than window start"
            )
        if new_trigger is not None and not (new_start <= new_trigger <= new_end):
            raise StoryReviewValidationError(
                "trigger_time_ms must be inside the candidate window "
                f"({format_ms_as_timecode(new_start)}-{format_ms_as_timecode(new_end)})"
            )

        new_stage_type = (
            request.stage_type
            if "stage_type" in changed
            else candidate.stage_type
        )
        new_suggestion = (
            request.trigger_suggestion
            if "trigger_suggestion" in changed
            else candidate.trigger_suggestion
        )
        follows_earliest = (
            new_stage_type == CONTINUATION and new_suggestion == FOLLOW_EARLIEST
        )
        if follows_earliest and "trigger_time_ms" in changed:
            if new_trigger != candidate.trigger_time_ms:
                raise StoryReviewValidationError(
                    "延续阶段必须跟随本事件最早触发点，不能单独修改触发时间"
                )

        try:
            if "stage_label" in changed:
                candidate.stage_label = request.stage_label
            if "stage_type" in changed:
                candidate.stage_type = request.stage_type
            if "characters" in changed:
                candidate.characters_json = (
                    None
                    if request.characters is None
                    else _json_dumps(list(request.characters))
                )
            if "trigger_time_ms" in changed:
                candidate.trigger_time_ms = request.trigger_time_ms
            if "window_start_ms" in changed:
                candidate.candidate_start_time_ms = new_start
            if "window_end_ms" in changed:
                candidate.candidate_end_time_ms = new_end
            if "trigger_line" in changed:
                candidate.trigger_line = request.trigger_line
            if "trigger_suggestion" in changed:
                candidate.trigger_suggestion = request.trigger_suggestion
            if "coverage" in changed:
                candidate.coverage = request.coverage
            if "evidence" in changed:
                candidate.evidence = request.evidence
            if "confidence" in changed:
                candidate.confidence = request.confidence
            if "boundary_note" in changed:
                candidate.boundary_note = request.boundary_note

            candidate.version += 1
            after = self._candidate_snapshot(candidate, original, earliest)
            self._write_audit(
                db,
                series_key=event.series_key,
                object_type="candidate",
                object_id=candidate.candidate_id,
                event_id=candidate.event_id,
                action="update",
                reviewer=request.reviewer,
                reason=request.reason,
                before=before,
                after=after,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        db.refresh(candidate)
        return self._stage_out(candidate, originals, earliest)

    def review_candidate(
        self,
        db: Session,
        *,
        candidate_id: str,
        request: ReviewActionRequest,
    ) -> ReviewStageOut:
        candidate = self._get_candidate(db, candidate_id)
        self._ensure_version(candidate, request.expected_version)
        event = self._get_event(db, candidate.event_id)
        all_candidates = self.repository.list_candidates_for_events(
            db, event_ids=[candidate.event_id]
        )
        originals = self._stage_originals(_json_loads_dict(event.raw_evidence))
        earliest = self._earliest_trigger(all_candidates)
        original = originals.get(candidate.stage_id)
        before = self._candidate_snapshot(candidate, original, earliest)

        if candidate.candidate_end_time_ms <= candidate.candidate_start_time_ms:
            raise StoryReviewValidationError("candidate window is invalid")
        if candidate.trigger_time_ms is not None and not (
            candidate.candidate_start_time_ms
            <= candidate.trigger_time_ms
            <= candidate.candidate_end_time_ms
        ):
            raise StoryReviewValidationError(
                "candidate trigger_time_ms is outside its window"
            )

        target: CandidateReviewStatus = {
            "confirm": "confirmed",
            "reject": "rejected",
            "reset": "candidate",
        }[request.action]
        try:
            candidate.review_status = target
            candidate.reviewed_at = _utcnow()
            candidate.version += 1
            after = self._candidate_snapshot(candidate, original, earliest)
            self._write_audit(
                db,
                series_key=event.series_key,
                object_type="candidate",
                object_id=candidate.candidate_id,
                event_id=candidate.event_id,
                action=request.action,
                reviewer=request.reviewer,
                reason=request.reason,
                before=before,
                after=after,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        db.refresh(candidate)
        return self._stage_out(candidate, originals, earliest)

    # ------------------------------------------------------------------
    # Reveal-point mutations
    # ------------------------------------------------------------------

    def update_reveal_point(
        self,
        db: Session,
        *,
        point_id: int,
        request: RevealPointUpdateRequest,
    ) -> ReviewRevealPointOut:
        point = self._get_reveal_point(db, point_id)
        self._ensure_version(point, request.expected_version)
        event = self._get_event(db, point.event_id)
        before = self._reveal_snapshot(point)
        changed = request.model_fields_set

        new_ep_no = point.ep_no if "ep_no" not in changed else request.ep_no
        if new_ep_no is None or new_ep_no < 1:
            raise StoryReviewValidationError("reveal point ep_no must be >= 1")
        new_trigger = (
            point.trigger_time_ms
            if "trigger_time_ms" not in changed
            else request.trigger_time_ms
        )
        new_start = (
            point.window_start_ms
            if "window_start_ms" not in changed
            else request.window_start_ms
        )
        new_end = (
            point.window_end_ms
            if "window_end_ms" not in changed
            else request.window_end_ms
        )
        if new_start is not None and new_end is not None and new_end < new_start:
            raise StoryReviewValidationError(
                "reveal point window end must not be before window start"
            )
        if new_trigger is not None:
            if new_start is not None and new_trigger < new_start:
                raise StoryReviewValidationError(
                    "reveal trigger_time_ms must be inside the window"
                )
            if new_end is not None and new_trigger > new_end:
                raise StoryReviewValidationError(
                    "reveal trigger_time_ms must be inside the window"
                )

        try:
            point.ep_no = new_ep_no
            if "trigger_time_ms" in changed:
                point.trigger_time_ms = request.trigger_time_ms
            if "window_start_ms" in changed:
                point.window_start_ms = request.window_start_ms
            if "window_end_ms" in changed:
                point.window_end_ms = request.window_end_ms
            if "kind" in changed:
                point.kind = request.kind
            if "basis" in changed:
                point.basis = request.basis

            point.version += 1
            after = self._reveal_snapshot(point)
            self._write_audit(
                db,
                series_key=event.series_key,
                object_type="reveal_point",
                object_id=str(point.id),
                event_id=point.event_id,
                action="update",
                reviewer=request.reviewer,
                reason=request.reason,
                before=before,
                after=after,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        db.refresh(point)
        return self._reveal_out(point, event=event)

    def review_reveal_point(
        self,
        db: Session,
        *,
        point_id: int,
        request: ReviewActionRequest,
    ) -> ReviewRevealPointOut:
        point = self._get_reveal_point(db, point_id)
        self._ensure_version(point, request.expected_version)
        event = self._get_event(db, point.event_id)
        before = self._reveal_snapshot(point)

        if request.action == "confirm":
            if not (point.basis or "").strip():
                raise StoryReviewValidationError(
                    "confirmed reveal points require an explicit basis"
                )
            if point.trigger_time_ms is None:
                raise StoryReviewValidationError(
                    "reveal point has no explicit time; keep it needs_review instead"
                )
            if point.window_start_ms is not None and point.trigger_time_ms < point.window_start_ms:
                raise StoryReviewValidationError(
                    "reveal trigger_time_ms must be inside the window"
                )
            if point.window_end_ms is not None and point.trigger_time_ms > point.window_end_ms:
                raise StoryReviewValidationError(
                    "reveal trigger_time_ms must be inside the window"
                )

        target: RevealReviewStatus = {
            "confirm": "confirmed",
            "reject": "rejected",
            "reset": "needs_review",
        }[request.action]
        try:
            point.review_status = target
            point.version += 1
            after = self._reveal_snapshot(point)
            self._write_audit(
                db,
                series_key=event.series_key,
                object_type="reveal_point",
                object_id=str(point.id),
                event_id=point.event_id,
                action=request.action,
                reviewer=request.reviewer,
                reason=request.reason,
                before=before,
                after=after,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        db.refresh(point)
        return self._reveal_out(point, event=event)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_event(self, db: Session, event_id: str) -> StoryEvent:
        event = self.repository.get_event(db, event_id=event_id)
        if event is None:
            raise StoryReviewNotFoundError(f"story event not found: {event_id}")
        return event

    def _get_candidate(
        self, db: Session, candidate_id: str
    ) -> StoryEventTimeCandidate:
        candidate = self.repository.get_candidate(db, candidate_id=candidate_id)
        if candidate is None:
            raise StoryReviewNotFoundError(
                f"story event candidate not found: {candidate_id}"
            )
        return candidate

    def _get_reveal_point(self, db: Session, point_id: int) -> StoryEventRevealPoint:
        point = self.repository.get_reveal_point(db, point_id=point_id)
        if point is None:
            raise StoryReviewNotFoundError(f"reveal point not found: {point_id}")
        return point

    @staticmethod
    def _ensure_version(row: object, expected: int) -> None:
        current = int(getattr(row, "version", 1) or 1)
        if current != expected:
            raise StoryReviewConflictError(
                f"object was modified by another reviewer (current version {current})"
            )

    def _write_audit(
        self,
        db: Session,
        *,
        series_key: str,
        object_type: str,
        object_id: str,
        event_id: str,
        action: str,
        reviewer: str,
        reason: str,
        before: dict[str, object],
        after: dict[str, object],
    ) -> None:
        changed_fields = sorted(
            key
            for key in set(before) | set(after)
            if before.get(key) != after.get(key)
        )
        self.repository.add_audit_log(
            db,
            StoryReviewAuditLog(
                series_key=series_key,
                object_type=object_type,
                object_id=object_id,
                event_id=event_id,
                action=action,
                reviewer=reviewer,
                reason=reason,
                before_json=_json_dumps(before),
                after_json=_json_dumps(after),
                changed_fields_json=_json_dumps(changed_fields),
            ),
        )

    @staticmethod
    def _group_counts(
        candidates: list[StoryEventTimeCandidate],
        reveals: list[StoryEventRevealPoint],
    ) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, int]]]:
        stage_counts: dict[str, dict[str, int]] = defaultdict(
            lambda: {"total": 0, "confirmed": 0, "rejected": 0, "pending": 0}
        )
        for candidate in candidates:
            bucket = stage_counts[candidate.event_id]
            bucket["total"] += 1
            if candidate.review_status == "confirmed":
                bucket["confirmed"] += 1
            elif candidate.review_status == "rejected":
                bucket["rejected"] += 1
            else:
                bucket["pending"] += 1

        reveal_counts: dict[str, dict[str, int]] = defaultdict(
            lambda: {"total": 0, "confirmed": 0}
        )
        for point in reveals:
            bucket = reveal_counts[point.event_id]
            bucket["total"] += 1
            if point.review_status == "confirmed":
                bucket["confirmed"] += 1
        return dict(stage_counts), dict(reveal_counts)

    def _event_list_item(
        self,
        event: StoryEvent,
        stage_counts: dict[str, int],
        reveal_counts: dict[str, int],
    ) -> ReviewEventListItemOut:
        severity, severity_source = self._severity(event)
        total_stages = int(stage_counts.get("total", 0))
        confirmed = int(stage_counts.get("confirmed", 0))
        progress = round(confirmed / total_stages * 100, 1) if total_stages else 0.0
        return ReviewEventListItemOut(
            event_id=event.event_id,
            series_key=event.series_key,
            ep_no=event.ep_no,
            event_index=event.event_index,
            event_description=event.event_description,
            event_type=event.spoiler_type,
            characters=_as_text_list(event.characters),
            severity=severity,
            severity_source=severity_source,
            review_status=event.review_status,
            time_status=event.time_status,
            stage_count=total_stages,
            confirmed_stage_count=confirmed,
            rejected_stage_count=int(stage_counts.get("rejected", 0)),
            pending_stage_count=int(stage_counts.get("pending", 0)),
            review_progress_percent=progress,
            reveal_point_count=int(reveal_counts.get("total", 0)),
            confirmed_reveal_point_count=int(reveal_counts.get("confirmed", 0)),
            version=int(event.version or 1),
            updated_at=event.updated_at,
        )

    @staticmethod
    def _severity(event: StoryEvent) -> tuple[str | None, str | None]:
        if event.severity:
            return event.severity, "manual"
        try:
            event_type = StoryEventType(event.spoiler_type)
        except ValueError:
            return None, None
        default = DEFAULT_SEVERITY_BY_TYPE.get(event_type)
        if default is None:
            return None, None
        return default.value, "taxonomy_default"

    def _stage_out(
        self,
        candidate: StoryEventTimeCandidate,
        originals: dict[str, dict[str, object]],
        earliest_trigger: int | None,
    ) -> ReviewStageOut:
        original = originals.get(candidate.stage_id or "")
        characters = _characters_from_json(candidate.characters_json)
        if characters is None:
            characters = _as_text_list(original.get("characters")) if original else []
        follow = (
            candidate.stage_type == CONTINUATION
            and candidate.trigger_suggestion == FOLLOW_EARLIEST
        )
        effective_trigger = (
            earliest_trigger if follow else candidate.trigger_time_ms
        )
        return ReviewStageOut(
            candidate_id=candidate.candidate_id,
            event_id=candidate.event_id,
            subtitle_id=candidate.subtitle_id,
            ep_id=candidate.ep_id,
            stage_id=candidate.stage_id,
            stage_no=candidate.stage_no,
            stage_type=candidate.stage_type or self._original_value(original, "stage_type"),
            stage_label=candidate.stage_label or self._original_value(original, "stage_label"),
            characters=characters,
            trigger_time_ms=candidate.trigger_time_ms,
            window_start_ms=candidate.candidate_start_time_ms,
            window_end_ms=candidate.candidate_end_time_ms,
            candidate_start_time_ms=candidate.candidate_start_time_ms,
            candidate_end_time_ms=candidate.candidate_end_time_ms,
            trigger_line=candidate.trigger_line or self._original_value(original, "trigger_line"),
            trigger_suggestion=(
                candidate.trigger_suggestion
                or self._original_value(original, "trigger_suggestion")
            ),
            coverage=candidate.coverage or self._original_value(original, "coverage"),
            evidence=candidate.evidence
            if candidate.evidence is not None
            else self._original_value(original, "evidence"),
            confidence=candidate.confidence
            or self._original_value(original, "confidence"),
            boundary_note=candidate.boundary_note
            or self._original_value(original, "boundary_note"),
            evidence_excerpt=candidate.evidence_excerpt,
            match_method=candidate.match_method,
            score=candidate.score,
            review_status=candidate.review_status,
            reviewed_at=candidate.reviewed_at,
            created_at=candidate.created_at,
            version=int(candidate.version or 1),
            is_continuation_follow=follow,
            is_independent_trigger=not follow,
            effective_trigger_time_ms=effective_trigger,
            earliest_trigger_time_ms=earliest_trigger,
            original=original,
            has_changes=self._stage_has_changes(candidate, original),
        )

    @staticmethod
    def _original_value(
        original: dict[str, object] | None, key: str
    ) -> object | None:
        if not original:
            return None
        return original.get(key)

    @staticmethod
    def _stage_has_changes(
        candidate: StoryEventTimeCandidate,
        original: dict[str, object] | None,
    ) -> bool:
        if not original:
            return False
        current = {
            "stage_label": candidate.stage_label,
            "stage_type": candidate.stage_type,
            "characters": _characters_from_json(candidate.characters_json),
            "trigger_time_ms": candidate.trigger_time_ms,
            "window_start_ms": candidate.candidate_start_time_ms,
            "window_end_ms": candidate.candidate_end_time_ms,
            "trigger_line": candidate.trigger_line,
            "trigger_suggestion": candidate.trigger_suggestion,
            "coverage": candidate.coverage,
            "evidence": candidate.evidence,
            "confidence": candidate.confidence,
            "boundary_note": candidate.boundary_note,
        }
        for key, value in current.items():
            if value is None:
                continue
            if original.get(key) != value:
                return True
        return False

    @staticmethod
    def _stage_originals(
        raw: dict[str, Any] | None,
    ) -> dict[str, dict[str, object]]:
        if not raw:
            return {}
        stages = raw.get("stages")
        if not isinstance(stages, list):
            return {}
        result: dict[str, dict[str, object]] = {}
        for stage in stages:
            if not isinstance(stage, dict):
                continue
            stage_id = stage.get("stage_id")
            if not isinstance(stage_id, str) or not stage_id:
                continue
            raw_fields = stage.get("raw")
            if not isinstance(raw_fields, dict):
                raw_fields = {}
            result[stage_id] = {
                "stage_label": stage.get("stage_label")
                or raw_fields.get("stage_label"),
                "stage_type": stage.get("stage_type")
                or raw_fields.get("stage_type"),
                "characters": stage.get("characters")
                or _as_text_list(raw_fields.get("人物")),
                "trigger_time_ms": stage.get("trigger_time_ms"),
                "window_start_ms": stage.get("effective_window_start_ms"),
                "window_end_ms": stage.get("effective_window_end_ms"),
                "trigger_line": stage.get("trigger_line")
                or raw_fields.get("触发点台词"),
                "trigger_suggestion": stage.get("trigger_suggestion")
                or raw_fields.get("trigger_suggestion"),
                "coverage": stage.get("coverage") or raw_fields.get("coverage"),
                "evidence": stage.get("evidence") or raw_fields.get("evidence"),
                "confidence": stage.get("confidence")
                or raw_fields.get("confidence"),
                "boundary_note": stage.get("boundary_note")
                or raw_fields.get("boundary_note"),
            }
        return result

    @staticmethod
    def _earliest_trigger(
        candidates: list[StoryEventTimeCandidate],
    ) -> int | None:
        values = [
            candidate.trigger_time_ms
            for candidate in candidates
            if candidate.trigger_time_ms is not None
        ]
        return min(values) if values else None

    def _reveal_out(
        self,
        point: StoryEventRevealPoint,
        *,
        event: StoryEvent | None,
    ) -> ReviewRevealPointOut:
        original = self._reveal_original(point)
        return ReviewRevealPointOut(
            id=point.id,
            event_id=point.event_id,
            event_ep_no=event.ep_no if event else None,
            event_description=event.event_description if event else None,
            level=point.level,
            ep_no=point.ep_no,
            trigger_time_ms=point.trigger_time_ms,
            window_start_ms=point.window_start_ms,
            window_end_ms=point.window_end_ms,
            kind=point.kind,
            basis=point.basis,
            status=point.review_status,
            evidence_status=point.status,
            review_status=point.review_status,
            source_stage_id=point.source_stage_id,
            raw_evidence_json=point.raw_evidence_json,
            version=int(point.version or 1),
            original=original,
            has_changes=self._reveal_has_changes(point, original),
            created_at=point.created_at,
            updated_at=point.updated_at,
        )

    @staticmethod
    def _reveal_original(
        point: StoryEventRevealPoint,
    ) -> dict[str, object] | None:
        raw = _json_loads_dict(point.raw_evidence_json)
        if not raw:
            return None
        spec = raw.get("spec")
        if not isinstance(spec, dict):
            return None
        return {
            "ep_no": spec.get("ep_no"),
            "trigger_time_ms": spec.get("trigger_time_ms"),
            "window_start_ms": spec.get("window_start_ms"),
            "window_end_ms": spec.get("window_end_ms"),
            "kind": spec.get("kind"),
            "basis": spec.get("basis"),
            "source_stage_id": spec.get("source_stage_id"),
        }

    @staticmethod
    def _reveal_has_changes(
        point: StoryEventRevealPoint,
        original: dict[str, object] | None,
    ) -> bool:
        if not original:
            return False
        current = {
            "ep_no": point.ep_no,
            "trigger_time_ms": point.trigger_time_ms,
            "window_start_ms": point.window_start_ms,
            "window_end_ms": point.window_end_ms,
            "kind": point.kind,
            "basis": point.basis,
            "source_stage_id": point.source_stage_id,
        }
        for key, value in current.items():
            if original.get(key) != value:
                return True
        return False

    @staticmethod
    def _event_snapshot(event: StoryEvent) -> dict[str, object]:
        return {
            "event_description": event.event_description,
            "characters": _as_text_list(event.characters),
            "keywords": _as_text_list(event.keywords),
            "event_type": event.spoiler_type,
            "severity": event.severity,
            "spoiler_content": event.spoiler_content,
            "extraction_note": event.extraction_note,
            "review_status": event.review_status,
            "time_status": event.time_status,
            "reveal_time_ms": event.reveal_time_ms,
            "reveal_end_ms": event.reveal_end_ms,
        }

    @staticmethod
    def _candidate_snapshot(
        candidate: StoryEventTimeCandidate,
        original: dict[str, object] | None,
        earliest_trigger: int | None,
    ) -> dict[str, object]:
        follow = (
            candidate.stage_type == CONTINUATION
            and candidate.trigger_suggestion == FOLLOW_EARLIEST
        )
        return {
            "stage_label": candidate.stage_label,
            "stage_type": candidate.stage_type,
            "characters": _characters_from_json(candidate.characters_json),
            "trigger_time_ms": candidate.trigger_time_ms,
            "window_start_ms": candidate.candidate_start_time_ms,
            "window_end_ms": candidate.candidate_end_time_ms,
            "trigger_line": candidate.trigger_line,
            "trigger_suggestion": candidate.trigger_suggestion,
            "coverage": candidate.coverage,
            "evidence": candidate.evidence,
            "confidence": candidate.confidence,
            "boundary_note": candidate.boundary_note,
            "review_status": candidate.review_status,
            "is_continuation_follow": follow,
            "effective_trigger_time_ms": (
                earliest_trigger if follow else candidate.trigger_time_ms
            ),
            "original_stage_label": original.get("stage_label") if original else None,
        }

    @staticmethod
    def _reveal_snapshot(point: StoryEventRevealPoint) -> dict[str, object]:
        return {
            "ep_no": point.ep_no,
            "trigger_time_ms": point.trigger_time_ms,
            "window_start_ms": point.window_start_ms,
            "window_end_ms": point.window_end_ms,
            "kind": point.kind,
            "basis": point.basis,
            "source_stage_id": point.source_stage_id,
            "review_status": point.review_status,
            "evidence_status": point.status,
        }

    @staticmethod
    def _audit_out(log: StoryReviewAuditLog) -> ReviewAuditLogOut:
        return ReviewAuditLogOut(
            id=log.id,
            object_type=log.object_type,
            object_id=log.object_id,
            event_id=log.event_id,
            action=log.action,
            reviewer=log.reviewer,
            reason=log.reason,
            before_json=log.before_json,
            after_json=log.after_json,
            changed_fields_json=log.changed_fields_json,
            created_at=log.created_at,
        )
