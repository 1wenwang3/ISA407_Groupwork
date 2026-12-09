"""Manual danmaku annotation workflow.

EP02 is the default annotation set. EP01 remains available so its completed
reviews can still be viewed and edited. This service only reads raw
``danmaku_samples`` rows and writes explicit human decisions to
``danmaku_human_reviews``. It never reads or updates the fake AI pre-annotation
rows, and it never changes any column on ``danmaku_samples``.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.danmaku import DanmakuSample
from app.models.danmaku_annotation import DanmakuHumanReview
from app.models.story import Series, StoryEvent
from app.repositories.danmaku_annotation_repository import DanmakuAnnotationRepository
from app.schemas.danmaku_annotation import (
    DEFAULT_SERIES_KEY,
    DanmakuEventRef,
    DanmakuHumanReviewOut,
)
from app.schemas.danmaku_workbench import (
    WORKBENCH_SUPPORTED_EPISODE_NUMBERS,
    DanmakuBulkAnnotationRequest,
    DanmakuManualAnnotationRequest,
    DanmakuManualAnnotationResponse,
    DanmakuWorkbenchEventOut,
    DanmakuWorkbenchItemOut,
    DanmakuWorkbenchListResponse,
    DanmakuWorkbenchLocateOut,
    DanmakuWorkbenchMetaOut,
    DanmakuWorkbenchStatsOut,
)
from app.services.story_event_taxonomy import allowed_event_type_values


class DanmakuWorkbenchError(ValueError):
    """Base class for safe, user-facing workbench failures."""


class WorkbenchSeriesNotFoundError(DanmakuWorkbenchError):
    pass


class WorkbenchEpisodeNotInScopeError(DanmakuWorkbenchError):
    pass


class WorkbenchSampleNotFoundError(DanmakuWorkbenchError):
    pass


class InvalidManualAnnotationError(DanmakuWorkbenchError):
    pass


class DanmakuWorkbenchService:
    def __init__(self, repository: DanmakuAnnotationRepository | None = None) -> None:
        self._repository = repository or DanmakuAnnotationRepository()

    def list_items(
        self,
        db: Session,
        *,
        series_key: str,
        episode_no: int,
        status: str,
        label: str | None,
        sort: str,
        limit: int,
        offset: int,
    ) -> DanmakuWorkbenchListResponse:
        series = self._resolve_series(db, series_key=series_key, episode_no=episode_no)
        rows, total = self._repository.list_workbench_rows(
            db,
            series_id=series.id,
            episode_no=episode_no,
            status=status,
            label=label,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        event_map = self._event_map(db, rows)
        return DanmakuWorkbenchListResponse(
            series_key=series.series_key,
            episode_no=episode_no,
            items=[
                self._to_item(sample, review, event_map) for sample, review in rows
            ],
            total=total,
            limit=limit,
            offset=offset,
            status=status,  # type: ignore[arg-type]
            label=label,  # type: ignore[arg-type]
            sort=sort,  # type: ignore[arg-type]
        )

    def get_item(
        self,
        db: Session,
        *,
        sample_id: int,
        series_key: str,
        episode_no: int,
    ) -> DanmakuWorkbenchItemOut:
        self._resolve_series(db, series_key=series_key, episode_no=episode_no)
        row = self._get_row_in_scope(
            db,
            sample_id=sample_id,
            series_key=series_key,
            episode_no=episode_no,
        )
        sample, review = row
        return self._to_item(sample, review, self._event_map(db, [row]))

    def get_meta(
        self, db: Session, *, series_key: str, episode_no: int
    ) -> DanmakuWorkbenchMetaOut:
        series = self._resolve_series(db, series_key=series_key, episode_no=episode_no)
        events = self._repository.list_events(
            db, series_key=series.series_key, episode_no=episode_no
        )
        return DanmakuWorkbenchMetaOut(
            series_key=series.series_key,
            episode_no=episode_no,
            spoiler_types=allowed_event_type_values(),
            events=[
                DanmakuWorkbenchEventOut(
                    event_id=event.event_id,
                    event_type=event.spoiler_type,
                    description=event.event_description,
                    event_index=event.event_index,
                )
                for event in events
            ],
        )

    def get_stats(
        self, db: Session, *, series_key: str, episode_no: int
    ) -> DanmakuWorkbenchStatsOut:
        series = self._resolve_series(db, series_key=series_key, episode_no=episode_no)
        counts = self._repository.workbench_stats(
            db, series_id=series.id, episode_no=episode_no
        )
        total = counts["total_samples"]
        annotated = counts["annotated_samples"]
        percent = round(annotated * 100.0 / total, 2) if total else 0.0
        return DanmakuWorkbenchStatsOut(
            series_key=series.series_key,
            episode_no=episode_no,
            completion_percent=percent,
            **counts,
        )

    def save_annotation(
        self,
        db: Session,
        *,
        sample_id: int,
        request: DanmakuManualAnnotationRequest,
        series_key: str,
        episode_no: int,
    ) -> DanmakuManualAnnotationResponse:
        series = self._resolve_series(db, series_key=series_key, episode_no=episode_no)
        sample, _review = self._get_row_in_scope(
            db,
            sample_id=sample_id,
            series_key=series_key,
            episode_no=episode_no,
        )
        review_status, review_action = self._check_payload(
            db,
            series_key=series.series_key,
            episode_no=episode_no,
            label=request.label,
            spoiler_type=request.spoiler_type,
            matched_event_id=request.matched_event_id,
        )
        row = self._repository.bulk_upsert_manual_reviews(
            db,
            rows=[
                {
                    "sample_id": sample.id,
                    "series_id": sample.series_id,
                    "episode_no": sample.episode_no,
                    "ep_id": sample.ep_id,
                    "label": request.label,
                    "spoiler_type": request.spoiler_type,
                    "matched_event_id": request.matched_event_id,
                    "review_status": review_status,
                    "review_action": review_action,
                    "reviewer": request.reviewer,
                    "review_note": request.reasoning,
                }
            ],
        )[0]
        return DanmakuManualAnnotationResponse(
            item=self._to_item(sample, row, self._event_map(db, [(sample, row)])),
            stats=self.get_stats(
                db, series_key=series.series_key, episode_no=episode_no
            ),
        )

    def bulk_annotate(
        self,
        db: Session,
        *,
        request: DanmakuBulkAnnotationRequest,
        series_key: str,
        episode_no: int,
    ) -> tuple[int, DanmakuWorkbenchStatsOut]:
        series = self._resolve_series(db, series_key=series_key, episode_no=episode_no)
        review_status, review_action = self._check_payload(
            db,
            series_key=series.series_key,
            episode_no=episode_no,
            label=request.label,
            spoiler_type=request.spoiler_type,
            matched_event_id=None,
        )
        sample_ids = list(dict.fromkeys(request.sample_ids))
        samples: list[DanmakuSample] = []
        missing: list[int] = []
        for sample_id in sample_ids:
            sample = self._repository.get_sample_in_episode(
                db,
                sample_id=sample_id,
                series_id=series.id,
                episode_no=episode_no,
            )
            if sample is None:
                missing.append(sample_id)
            else:
                samples.append(sample)
        if missing:
            preview = ", ".join(str(value) for value in missing[:10])
            suffix = "..." if len(missing) > 10 else ""
            raise InvalidManualAnnotationError(
                f"These samples are not in EP{episode_no:02d}: {preview}{suffix}"
            )
        rows = [
            {
                "sample_id": sample.id,
                "series_id": sample.series_id,
                "episode_no": sample.episode_no,
                "ep_id": sample.ep_id,
                "label": request.label,
                "spoiler_type": request.spoiler_type,
                "matched_event_id": None,
                "review_status": review_status,
                "review_action": review_action,
                "reviewer": request.reviewer,
                "review_note": request.reasoning,
            }
            for sample in samples
        ]
        saved = self._repository.bulk_upsert_manual_reviews(db, rows=rows)
        return len(saved), self.get_stats(
            db, series_key=series.series_key, episode_no=episode_no
        )

    def locate(
        self,
        db: Session,
        *,
        sample_id: int,
        series_key: str,
        episode_no: int,
        status: str,
        label: str | None,
        sort: str,
        limit: int,
    ) -> DanmakuWorkbenchLocateOut:
        series = self._resolve_series(db, series_key=series_key, episode_no=episode_no)
        row = self._get_row_in_scope(
            db,
            sample_id=sample_id,
            series_key=series_key,
            episode_no=episode_no,
        )
        sample, _review = row
        position, found = self._repository.locate_workbench_position(
            db,
            sample=sample,
            series_id=series.id,
            episode_no=episode_no,
            status=status,
            label=label,
            sort=sort,
        )
        return DanmakuWorkbenchLocateOut(
            sample_id=sample.id,
            position=position,
            offset=(position // limit) * limit,
            found=found,
        )

    # --- Helpers ---

    def _resolve_series(
        self, db: Session, *, series_key: str, episode_no: int
    ) -> Series:
        if episode_no not in WORKBENCH_SUPPORTED_EPISODE_NUMBERS:
            supported = ", ".join(
                f"EP{value:02d}" for value in WORKBENCH_SUPPORTED_EPISODE_NUMBERS
            )
            raise WorkbenchEpisodeNotInScopeError(
                f"Only {supported} are in scope for this workbench."
            )
        cleaned = series_key.strip() or DEFAULT_SERIES_KEY
        series = self._repository.get_series(db, series_key=cleaned)
        if series is None:
            raise WorkbenchSeriesNotFoundError(f"Series not found: {cleaned}")
        return series

    def _get_row_in_scope(
        self,
        db: Session,
        *,
        sample_id: int,
        series_key: str,
        episode_no: int,
    ) -> tuple[DanmakuSample, DanmakuHumanReview | None]:
        series = self._resolve_series(db, series_key=series_key, episode_no=episode_no)
        row = self._repository.get_workbench_row(db, sample_id=sample_id)
        if row is None:
            raise WorkbenchSampleNotFoundError(f"Danmaku sample not found: {sample_id}")
        sample, review = row
        if sample.series_id != series.id or sample.episode_no != episode_no:
            raise WorkbenchSampleNotFoundError(
                f"Danmaku sample {sample_id} is not in EP{episode_no:02d}."
            )
        return sample, review

    def _check_payload(
        self,
        db: Session,
        *,
        series_key: str,
        episode_no: int,
        label: str,
        spoiler_type: str | None,
        matched_event_id: str | None,
    ) -> tuple[str, str]:
        if spoiler_type is not None and spoiler_type not in allowed_event_type_values():
            raise InvalidManualAnnotationError(
                f"Unsupported spoiler_type: {spoiler_type}"
            )
        if label != "spoiler" and (
            spoiler_type is not None or matched_event_id is not None
        ):
            raise InvalidManualAnnotationError(
                "Only spoiler decisions may include spoiler_type or matched_event_id."
            )
        if matched_event_id is not None:
            allowed_event_ids = {
                event.event_id
                for event in self._repository.list_events(
                    db, series_key=series_key, episode_no=episode_no
                )
            }
            if matched_event_id not in allowed_event_ids:
                raise InvalidManualAnnotationError(
                    f"Event {matched_event_id} does not belong to this episode."
                )
        if label == "uncertain":
            return "needs_review", "uncertain"
        return "confirmed", "modified"

    @staticmethod
    def _workbench_status(
        review: DanmakuHumanReview | None,
    ) -> str:
        if review is None:
            return "unannotated"
        if review.review_status == "needs_review":
            return "needs_review"
        return "confirmed"

    def _event_map(
        self,
        db: Session,
        rows: list[tuple[DanmakuSample, DanmakuHumanReview | None]],
    ) -> dict[str, StoryEvent]:
        event_ids = {
            review.matched_event_id
            for _sample, review in rows
            if review is not None and review.matched_event_id
        }
        return self._repository.get_events_by_ids(db, event_ids=event_ids)

    def _to_item(
        self,
        sample: DanmakuSample,
        review: DanmakuHumanReview | None,
        event_map: dict[str, StoryEvent],
    ) -> DanmakuWorkbenchItemOut:
        return DanmakuWorkbenchItemOut(
            sample_id=sample.id,
            series_id=sample.series_id,
            episode_no=sample.episode_no,
            ep_id=sample.ep_id,
            video_time_ms=sample.video_time_ms,
            text=sample.text,
            mode=sample.mode,
            font_size=sample.font_size,
            color=sample.color,
            danmaku_id=sample.danmaku_id,
            content_hash=sample.content_hash,
            source_record_index=sample.source_record_index,
            sample_annotation_status=sample.annotation_status,
            workbench_status=self._workbench_status(review),  # type: ignore[arg-type]
            human_review=(
                self._to_human_out(review, event_map) if review is not None else None
            ),
        )

    def _to_human_out(
        self, review: DanmakuHumanReview, event_map: dict[str, StoryEvent]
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
