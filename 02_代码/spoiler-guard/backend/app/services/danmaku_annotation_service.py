"""Batch AI pre-annotation and human review for danmaku samples.

Design constraints:

* AI output is stored in ``danmaku_ai_annotations`` and is immutable.
* Human decisions are stored in ``danmaku_human_reviews`` and never overwrite
  the AI row.
* No column on ``danmaku_samples`` is modified here: raw text, video time,
  hashes, and formal annotation fields stay exactly as imported.
* The only episode processed in this phase is EP01. Reruns skip samples that
  already have a stored AI result, so interrupted runs can be resumed safely.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.danmaku import DanmakuSample
from app.models.danmaku_annotation import (
    DanmakuAiAnnotation,
    DanmakuAnnotationRun,
    DanmakuHumanReview,
)
from app.models.story import StoryEvent
from app.repositories.danmaku_annotation_repository import DanmakuAnnotationRepository
from app.schemas.danmaku_annotation import (
    PREANNOTATION_EPISODE_NO,
    DanmakuAiAnnotationOut,
    DanmakuAnnotationDraft,
    DanmakuAnnotationListResponse,
    DanmakuAnnotationReviewItemOut,
    DanmakuAnnotationReviewResponse,
    DanmakuAnnotationRunListResponse,
    DanmakuAnnotationRunOut,
    DanmakuAnnotationStatsOut,
    DanmakuEventRef,
    DanmakuHumanReviewOut,
    DanmakuReviewRequest,
)
from app.services.danmaku_annotation_ai_client import (
    PROMPT_VERSION,
    AnnotationBatchRequest,
    AnnotationEventContext,
    AnnotationSampleContext,
    DanmakuAnnotationAIClient,
    build_annotation_prompt,
    build_default_danmaku_annotation_client,
    parse_annotation_batch_result,
)
from app.services.story_ai_client import AIClientError


class DanmakuAnnotationError(ValueError):
    """Base class for safe, user-facing annotation failures."""


class AnnotationSeriesNotFoundError(DanmakuAnnotationError):
    pass


class AnnotationEpisodeNotInScopeError(DanmakuAnnotationError):
    pass


class AnnotationNotFoundError(DanmakuAnnotationError):
    pass


class InvalidReviewRequestError(DanmakuAnnotationError):
    pass


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars]


class DanmakuAnnotationService:
    def __init__(
        self,
        repository: DanmakuAnnotationRepository | None = None,
        client: DanmakuAnnotationAIClient | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._repository = repository or DanmakuAnnotationRepository()
        self._client = client or build_default_danmaku_annotation_client()
        self._sleep = sleep_fn or time.sleep

    # --- Run ---

    def run_preannotation(
        self,
        db: Session,
        *,
        series_key: str,
        episode_no: int,
        limit: int | None = None,
        batch_size: int | None = None,
        client: DanmakuAnnotationAIClient | None = None,
    ) -> DanmakuAnnotationRunOut:
        series_key = series_key.strip()
        if episode_no != PREANNOTATION_EPISODE_NO:
            raise AnnotationEpisodeNotInScopeError(
                f"Only EP{PREANNOTATION_EPISODE_NO:02d} is in scope for this phase."
            )
        series = self._repository.get_series(db, series_key=series_key)
        if series is None:
            raise AnnotationSeriesNotFoundError(f"Series not found: {series_key}")

        active_client = client or self._client
        ep_id = self._repository.get_verified_ep_id(
            db, series_id=series.id, episode_no=episode_no
        )
        events = self._repository.list_events(
            db, series_key=series_key, episode_no=episode_no
        )
        existing_ids = self._repository.annotated_sample_ids(
            db, series_id=series.id, episode_no=episode_no
        )
        pending = self._repository.list_pending_samples(
            db,
            series_id=series.id,
            episode_no=episode_no,
            exclude_ids=existing_ids,
            limit=limit,
        )

        run_id = f"danmaku-{uuid4().hex}"
        run = self._repository.create_run(
            db,
            data={
                "run_id": run_id,
                "series_id": series.id,
                "series_key": series_key,
                "episode_no": episode_no,
                "ep_id": ep_id,
                "ai_provider": active_client.name,
                "model_name": active_client.model_name or "unknown",
                "prompt_version": PROMPT_VERSION,
                "status": "running",
                "total_samples": len(pending),
                "skipped_samples": len(existing_ids),
            },
        )

        counters: dict[str, int] = {
            "processed_samples": 0,
            "succeeded_samples": 0,
            "failed_samples": 0,
            "skipped_samples": len(existing_ids),
            "deferred_samples": 0,
            "batch_count": 0,
        }
        fatal_error: str | None = None

        if pending:
            batch_size = min(
                max(1, batch_size or settings.danmaku_annotation_batch_size),
                100,
            )
            event_contexts = tuple(
                AnnotationEventContext(
                    event_id=event.event_id,
                    event_type=event.spoiler_type,
                    description=event.event_description,
                    keywords=tuple(event.keywords or []),
                )
                for event in events
            )
            allowed_event_ids = {event.event_id for event in events}

            for start in range(0, len(pending), batch_size):
                batch = pending[start : start + batch_size]
                request = self._build_request(
                    series_key=series_key,
                    episode_no=episode_no,
                    events=event_contexts,
                    samples=batch,
                )
                raw_output, error = self._call_client(active_client, request)
                if raw_output is None:
                    counters["failed_samples"] += len(batch)
                    counters["processed_samples"] += len(batch)
                    fatal_error = error or "AI client failed."
                    self._repository.update_run(
                        db, run=run, data={**counters}
                    )
                    break

                counters["batch_count"] += 1
                counters["processed_samples"] += len(batch)
                try:
                    result = parse_annotation_batch_result(raw_output)
                except AIClientError as exc:
                    counters["failed_samples"] += len(batch)
                    self._repository.update_run(db, run=run, data={**counters})
                    fatal_error = str(exc)
                    continue

                rows, invalid, absent = self._build_rows(
                    batch=batch,
                    drafts=result.items,
                    allowed_event_ids=allowed_event_ids,
                    run_id=run_id,
                    batch_index=counters["batch_count"],
                    series_id=series.id,
                    episode_no=episode_no,
                    ep_id=ep_id,
                    ai_provider=active_client.name,
                    model_name=active_client.model_name or "unknown",
                    prompt_sha256=hashlib.sha256(
                        build_annotation_prompt(request).encode("utf-8")
                    ).hexdigest(),
                )
                inserted, duplicate_skips = self._repository.insert_annotations(
                    db, rows=rows
                )
                counters["succeeded_samples"] += inserted
                counters["failed_samples"] += invalid
                counters["deferred_samples"] += absent
                counters["skipped_samples"] += duplicate_skips
                self._repository.update_run(db, run=run, data={**counters})

                interval = max(0.0, settings.danmaku_annotation_min_interval_seconds)
                if interval and start + batch_size < len(pending):
                    self._sleep(interval)

        status = "failed" if fatal_error else "completed"
        run = self._repository.update_run(
            db,
            run=run,
            data={
                **counters,
                "status": status,
                "error_message": fatal_error,
                "finished_at": _now(),
            },
        )
        return self._to_run_out(run)

    def _build_request(
        self,
        *,
        series_key: str,
        episode_no: int,
        events: tuple[AnnotationEventContext, ...],
        samples: list[DanmakuSample],
    ) -> AnnotationBatchRequest:
        max_chars = max(1, settings.danmaku_annotation_max_text_chars)
        return AnnotationBatchRequest(
            series_key=series_key,
            episode_no=episode_no,
            prompt_version=PROMPT_VERSION,
            events=events,
            items=tuple(
                AnnotationSampleContext(
                    sample_id=sample.id,
                    text=_truncate(sample.text, max_chars),
                    video_time_ms=sample.video_time_ms,
                )
                for sample in samples
            ),
        )

    def _call_client(
        self, client: DanmakuAnnotationAIClient, request: AnnotationBatchRequest
    ) -> tuple[str | None, str | None]:
        max_attempts = max(1, settings.danmaku_annotation_max_attempts)
        delay = max(0.0, settings.danmaku_annotation_retry_delay_seconds)
        last_error: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                return client.annotate_batch(request), None
            except Exception as exc:  # noqa: BLE001 - any client failure is retryable
                last_error = exc
                if attempt < max_attempts and delay:
                    self._sleep(delay * attempt)
        message = (
            f"{type(last_error).__name__}: {last_error}"
            if last_error is not None
            else "AI client failed."
        )
        return None, message

    def _build_rows(
        self,
        *,
        batch: list[DanmakuSample],
        drafts: list[DanmakuAnnotationDraft],
        allowed_event_ids: set[str],
        run_id: str,
        batch_index: int,
        series_id: int,
        episode_no: int,
        ep_id: str | None,
        ai_provider: str,
        model_name: str,
        prompt_sha256: str,
    ) -> tuple[list[dict[str, Any]], int, int]:
        batch_by_id = {sample.id: sample for sample in batch}
        drafts_by_id: dict[int, DanmakuAnnotationDraft] = {}
        for draft in drafts:
            if draft.sample_id not in batch_by_id:
                # Never annotate a sample that was not part of this batch.
                continue
            if draft.sample_id in drafts_by_id:
                # Keep the first result for a duplicated sample id.
                continue
            drafts_by_id[draft.sample_id] = draft

        rows: list[dict[str, Any]] = []
        invalid = 0
        batch_id = f"{run_id}-b{batch_index:04d}"
        for sample_id, draft in drafts_by_id.items():
            if (
                draft.matched_event_id is not None
                and draft.matched_event_id not in allowed_event_ids
            ):
                invalid += 1
                continue
            rows.append(
                {
                    "danmaku_sample_id": sample_id,
                    "series_id": series_id,
                    "episode_no": episode_no,
                    "ep_id": ep_id,
                    "label": draft.label,
                    "spoiler_type": draft.spoiler_type,
                    "matched_event_id": draft.matched_event_id,
                    "confidence": draft.confidence,
                    "reasoning": draft.reasoning,
                    "evidence": draft.evidence,
                    "review_status": "pending",
                    "ai_provider": ai_provider,
                    "model_name": model_name,
                    "prompt_version": PROMPT_VERSION,
                    "prompt_sha256": prompt_sha256,
                    "batch_id": batch_id,
                    "raw_response": json.dumps(
                        draft.model_dump(), ensure_ascii=False, sort_keys=True
                    ),
                }
            )
        absent = len(batch) - len(drafts_by_id)
        return rows, invalid, absent

    # --- Reads ---

    def list_annotations(
        self,
        db: Session,
        *,
        series_key: str,
        episode_no: int,
        label: str | None,
        min_confidence: float | None,
        max_confidence: float | None,
        review_status: str | None,
        priority_only: bool,
        limit: int,
        offset: int,
    ) -> DanmakuAnnotationListResponse:
        series_key = series_key.strip()
        series = self._repository.get_series(db, series_key=series_key)
        if series is None:
            raise AnnotationSeriesNotFoundError(f"Series not found: {series_key}")
        threshold = settings.danmaku_annotation_low_confidence_threshold
        rows, total = self._repository.list_review_rows(
            db,
            series_id=series.id,
            episode_no=episode_no,
            label=label,
            min_confidence=min_confidence,
            max_confidence=max_confidence,
            review_status=review_status,
            priority_only=priority_only,
            low_confidence_threshold=threshold,
            limit=limit,
            offset=offset,
        )
        event_map = self._event_map(db, rows)
        return DanmakuAnnotationListResponse(
            series_key=series_key,
            episode_no=episode_no,
            items=[
                self._to_review_item(sample, annotation, review, event_map)
                for sample, annotation, review in rows
            ],
            total=total,
            limit=limit,
            offset=offset,
            low_confidence_threshold=threshold,
        )

    def get_annotation(
        self, db: Session, *, sample_id: int
    ) -> DanmakuAnnotationReviewItemOut:
        row = self._repository.get_review_row(db, sample_id=sample_id)
        if row is None:
            raise AnnotationNotFoundError(
                f"No AI pre-annotation found for sample {sample_id}."
            )
        sample, annotation, review = row
        event_map = self._event_map(db, [row])
        return self._to_review_item(sample, annotation, review, event_map)

    def get_stats(
        self, db: Session, *, series_key: str, episode_no: int
    ) -> DanmakuAnnotationStatsOut:
        series_key = series_key.strip()
        series = self._repository.get_series(db, series_key=series_key)
        if series is None:
            raise AnnotationSeriesNotFoundError(f"Series not found: {series_key}")
        threshold = settings.danmaku_annotation_low_confidence_threshold
        counts = self._repository.stats(
            db,
            series_id=series.id,
            episode_no=episode_no,
            low_confidence_threshold=threshold,
        )
        return DanmakuAnnotationStatsOut(
            series_key=series_key,
            episode_no=episode_no,
            total_samples=self._repository.count_samples_in_episode(
                db, series_id=series.id, episode_no=episode_no
            ),
            low_confidence_threshold=threshold,
            **counts,
        )

    def list_runs(
        self, db: Session, *, series_key: str, episode_no: int, limit: int
    ) -> DanmakuAnnotationRunListResponse:
        series_key = series_key.strip()
        runs = self._repository.list_runs(
            db, series_key=series_key, episode_no=episode_no, limit=limit
        )
        return DanmakuAnnotationRunListResponse(
            items=[self._to_run_out(run) for run in runs],
            total=len(runs),
        )

    # --- Human review ---

    def review(
        self,
        db: Session,
        *,
        sample_id: int,
        request: DanmakuReviewRequest,
    ) -> DanmakuAnnotationReviewResponse:
        sample = self._repository.get_sample(db, sample_id=sample_id)
        if sample is None:
            raise AnnotationNotFoundError(f"Danmaku sample not found: {sample_id}")
        annotation = self._repository.get_ai_annotation(db, sample_id=sample_id)
        if annotation is None:
            raise AnnotationNotFoundError(
                f"No AI pre-annotation found for sample {sample_id}."
            )

        series_key = self._repository.get_series_key(db, series_id=sample.series_id)
        allowed_event_ids = {
            event.event_id
            for event in self._repository.list_events(
                db,
                series_key=series_key or "",
                episode_no=sample.episode_no,
            )
        }

        if request.action == "confirm":
            label = annotation.label
            spoiler_type = annotation.spoiler_type
            matched_event_id = annotation.matched_event_id
            review_status = "confirmed"
            review_action = "accepted"
        elif request.action == "modify":
            if request.label is None:
                raise InvalidReviewRequestError("modify requires an explicit label.")
            label = request.label
            spoiler_type = request.spoiler_type
            matched_event_id = request.matched_event_id
            review_status = "confirmed"
            review_action = "modified"
        else:
            label = "uncertain"
            spoiler_type = request.spoiler_type
            matched_event_id = None
            review_status = "needs_review"
            review_action = "uncertain"

        if matched_event_id is not None and matched_event_id not in allowed_event_ids:
            raise InvalidReviewRequestError(
                f"Event {matched_event_id} does not belong to this episode."
            )
        if label in {"non_spoiler", "uncertain"} and matched_event_id is not None:
            raise InvalidReviewRequestError(
                "non_spoiler/uncertain decisions must not link an event."
            )

        review = self._repository.upsert_human_review(
            db,
            sample_id=sample_id,
            ai_annotation_id=annotation.id,
            series_id=sample.series_id,
            episode_no=sample.episode_no,
            ep_id=sample.ep_id,
            label=label,
            spoiler_type=spoiler_type,
            matched_event_id=matched_event_id,
            review_status=review_status,
            review_action=review_action,
            reviewer=request.reviewer,
            review_note=request.note,
        )
        self._repository.update_ai_review_status(
            db, annotation=annotation, review_status=review_status
        )
        event_map = self._event_map(db, [(sample, annotation, review)])
        return DanmakuAnnotationReviewResponse(
            ai=self._to_ai_out(annotation, event_map),
            human_review=self._to_human_out(review, event_map),
            ai_unchanged=True,
        )

    # --- Serialization helpers ---

    def _event_map(
        self,
        db: Session,
        rows: list[tuple[DanmakuSample, DanmakuAiAnnotation, DanmakuHumanReview | None]],
    ) -> dict[str, StoryEvent]:
        event_ids: set[str] = set()
        for _sample, annotation, review in rows:
            if annotation.matched_event_id:
                event_ids.add(annotation.matched_event_id)
            if review is not None and review.matched_event_id:
                event_ids.add(review.matched_event_id)
        return self._repository.get_events_by_ids(db, event_ids=event_ids)

    @staticmethod
    def _event_ref(
        event_id: str | None, event_map: dict[str, StoryEvent]
    ) -> DanmakuEventRef | None:
        if not event_id:
            return None
        event = event_map.get(event_id)
        if event is None:
            return DanmakuEventRef(event_id=event_id)
        return DanmakuEventRef(
            event_id=event.event_id,
            event_type=event.spoiler_type,
            description=event.event_description,
        )

    def _to_ai_out(
        self,
        annotation: DanmakuAiAnnotation,
        event_map: dict[str, StoryEvent],
    ) -> DanmakuAiAnnotationOut:
        return DanmakuAiAnnotationOut(
            id=annotation.id,
            sample_id=annotation.danmaku_sample_id,
            label=annotation.label,
            spoiler_type=annotation.spoiler_type,
            matched_event_id=annotation.matched_event_id,
            matched_event=self._event_ref(annotation.matched_event_id, event_map),
            confidence=annotation.confidence,
            reasoning=annotation.reasoning,
            evidence=annotation.evidence,
            review_status=annotation.review_status,
            model_name=annotation.model_name,
            prompt_version=annotation.prompt_version,
            batch_id=annotation.batch_id,
            created_at=annotation.created_at,
        )

    def _to_human_out(
        self,
        review: DanmakuHumanReview,
        event_map: dict[str, StoryEvent],
    ) -> DanmakuHumanReviewOut:
        return DanmakuHumanReviewOut(
            id=review.id,
            sample_id=review.danmaku_sample_id,
            ai_annotation_id=review.ai_annotation_id,
            label=review.label,
            spoiler_type=review.spoiler_type,
            matched_event_id=review.matched_event_id,
            matched_event=self._event_ref(review.matched_event_id, event_map),
            review_status=review.review_status,
            review_action=review.review_action,
            reviewer=review.reviewer,
            review_note=review.review_note,
            reviewed_at=review.reviewed_at,
        )

    def _to_review_item(
        self,
        sample: DanmakuSample,
        annotation: DanmakuAiAnnotation,
        review: DanmakuHumanReview | None,
        event_map: dict[str, StoryEvent],
    ) -> DanmakuAnnotationReviewItemOut:
        return DanmakuAnnotationReviewItemOut(
            sample_id=sample.id,
            series_id=sample.series_id,
            episode_no=sample.episode_no,
            ep_id=sample.ep_id,
            video_time_ms=sample.video_time_ms,
            text=sample.text,
            content_hash=sample.content_hash,
            annotation_status=sample.annotation_status,
            ai=self._to_ai_out(annotation, event_map),
            human_review=(
                self._to_human_out(review, event_map) if review is not None else None
            ),
        )

    @staticmethod
    def _to_run_out(run: DanmakuAnnotationRun) -> DanmakuAnnotationRunOut:
        return DanmakuAnnotationRunOut(
            run_id=run.run_id,
            series_key=run.series_key,
            episode_no=run.episode_no,
            ep_id=run.ep_id,
            status=run.status,
            ai_provider=run.ai_provider,
            model_name=run.model_name,
            prompt_version=run.prompt_version,
            total_samples=run.total_samples,
            processed_samples=run.processed_samples,
            succeeded_samples=run.succeeded_samples,
            failed_samples=run.failed_samples,
            skipped_samples=run.skipped_samples,
            deferred_samples=run.deferred_samples,
            batch_count=run.batch_count,
            error_message=run.error_message,
            started_at=run.started_at,
            finished_at=run.finished_at,
        )


def _now() -> datetime:
    return datetime.now(timezone.utc)
