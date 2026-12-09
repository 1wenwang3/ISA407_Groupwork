"""AI-assisted story-event extraction with deterministic evidence guards.

The flow is intentionally conservative:

1. Load one imported story episode and its verified episode mapping.
2. Load real subtitle cues from ``subtitle_cues`` for that verified ``ep_id``.
3. Ask an injected AI client to extract structured event drafts from both.
4. Re-validate the untrusted model output, including every subtitle reference.
5. Persist events as unverified drafts and time candidates as review-only rows.

Events never receive ``reveal_time_ms``/``reveal_end_ms`` here, and candidates
never auto-promote into an event's reveal window.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.story import EpisodeMapping, StoryEpisode
from app.models.subtitle import SubtitleCue
from app.repositories.story_repository import StoryRepository
from app.repositories.subtitle_repository import SubtitleRepository
from app.schemas.story_extraction import (
    RevealTimeCandidateDraft,
    StoryEventDraft,
    StoryExtractedEventOut,
    StoryExtractionCandidateOut,
    StoryExtractionRequest,
    StoryExtractionResponse,
    StoryExtractionResult,
    StorySubtitleCueEvidence,
)
from app.services.story_ai_client import (
    AIClientError,
    StoryAIClient,
    UnconfiguredStoryAIClient,
)
from app.services.story_event_taxonomy import is_auto_mask_candidate

STORY_EXTRACTION_PROMPT_VERSION = "story_extraction_v1"
STORY_EXTRACTION_MATCH_METHOD = "ai_explicit_reveal"


class StoryExtractionError(ValueError):
    """Base class for extraction failures that are safe to expose."""


class ExtractionEpisodeNotFoundError(StoryExtractionError):
    pass


class MissingVerifiedEpisodeMappingError(StoryExtractionError):
    pass


class NoSubtitleCuesError(StoryExtractionError):
    pass


class InvalidExtractionOutputError(StoryExtractionError):
    pass


@dataclass(frozen=True)
class _PreparedEvent:
    event: StoryEventDraft
    event_id: str
    resolved_candidates: list[RevealTimeCandidateDraft]
    candidate_rows: list[dict[str, Any]]


class StoryExtractionService:
    def __init__(
        self,
        *,
        repository: StoryRepository | None = None,
        subtitle_repository: SubtitleRepository | None = None,
        ai_client: StoryAIClient | None = None,
    ) -> None:
        self._repository = repository or StoryRepository()
        self._subtitle_repository = subtitle_repository or SubtitleRepository()
        self._ai_client = ai_client or UnconfiguredStoryAIClient()

    @property
    def ai_client(self) -> StoryAIClient:
        return self._ai_client

    def extract_episode(
        self,
        db: Session,
        *,
        request: StoryExtractionRequest,
    ) -> StoryExtractionResponse:
        series_key = request.series_key.strip()
        episode = self._repository.get_episode(db, series_key=series_key, ep_no=request.ep_no)
        if episode is None:
            raise ExtractionEpisodeNotFoundError(
                f"Story episode {request.ep_no} not found for {series_key}."
            )

        mapping = self._repository.get_verified_mapping(
            db,
            series_key=series_key,
            ep_no=request.ep_no,
        )
        if mapping is None or not mapping.ep_id:
            raise MissingVerifiedEpisodeMappingError(
                "A verified episode mapping with an explicit ep_id is required "
                "before subtitle evidence can be used."
            )

        cues = self._load_cues(db, mapping=mapping)
        cue_evidence = [
            StorySubtitleCueEvidence(
                subtitle_id=cue.subtitle_id,
                ep_id=cue.ep_id,
                start_time_ms=cue.start_time_ms,
                end_time_ms=cue.end_time_ms,
                text=cue.text,
                cue_index=cue.cue_index,
            )
            for cue in cues
        ]
        prompt, prompt_sha256 = _build_prompt(
            series_key=series_key,
            episode=episode,
            ep_id=mapping.ep_id,
            cues=cue_evidence,
        )
        batch_id = _batch_id(
            series_key=series_key,
            ep_no=request.ep_no,
            episode=episode,
            ep_id=mapping.ep_id,
            cues=cue_evidence,
            client_name=self._ai_client.name,
            model_name=getattr(self._ai_client, "model_name", None),
            prompt_sha256=prompt_sha256,
        )

        try:
            raw_result = self._ai_client.extract_events(prompt)
            if isinstance(raw_result, StoryExtractionResult):
                result = StoryExtractionResult.model_validate(raw_result.model_dump())
            else:
                result = StoryExtractionResult.model_validate(raw_result)
        except AIClientError:
            raise
        except Exception as exc:  # Pydantic validation and malformed fake clients
            raise InvalidExtractionOutputError(
                "AI extraction output failed strict schema validation."
            ) from exc

        _validate_result(result, series_key=series_key, ep_no=request.ep_no)
        cue_map = {cue.subtitle_id: cue for cue in cues}
        warnings = list(result.warnings)
        if not result.events:
            warnings.append("no_events_extracted")

        # Resolve and validate every event before the first database write. A
        # single bad evidence reference must reject the whole batch.
        prepared_events = _prepare_events(
            events=result.events,
            cue_map=cue_map,
            series_key=series_key,
            ep_no=request.ep_no,
            episode=episode,
            ep_id=mapping.ep_id,
        )

        output_events: list[StoryExtractedEventOut] = []
        imported_events = 0
        imported_candidates = 0
        skipped_existing = 0

        for prepared in prepared_events:
            event = prepared.event
            event_id = prepared.event_id
            resolved_candidates = prepared.resolved_candidates
            candidate_rows = prepared.candidate_rows
            if not resolved_candidates:
                warnings.append(
                    f"unlocatable_reveal_time:{event.title} "
                    "(no explicit subtitle-supported candidate)"
                )

            existing = self._repository.get_event_by_event_id(db, event_id=event_id)
            stored = existing is not None
            if existing is not None:
                skipped_existing += 1

            if request.dry_run:
                output_events.append(
                    _event_output(
                        event_id=event_id,
                        ep_id=mapping.ep_id,
                        event=event,
                        candidates=resolved_candidates,
                        review_status=existing.review_status if existing else "draft",
                        time_status=existing.time_status if existing else "unverified",
                        reveal_time_ms=existing.reveal_time_ms if existing else None,
                        reveal_end_ms=existing.reveal_end_ms if existing else None,
                        stored=False,
                    )
                )
                continue

            if existing is None:
                existing = self._repository.create_event_with_candidates(
                    db,
                    event=_event_row(
                        event_id=event_id,
                        episode=episode,
                        series_key=series_key,
                        event=event,
                        batch_id=batch_id,
                        client_name=self._ai_client.name,
                        model_name=getattr(self._ai_client, "model_name", None),
                        prompt_version=STORY_EXTRACTION_PROMPT_VERSION,
                        prompt_sha256=prompt_sha256,
                        ep_id=mapping.ep_id,
                    ),
                    candidates=candidate_rows,
                )
                imported_events += 1
                imported_candidates += len(candidate_rows)
                stored = True
            else:
                if existing.reveal_time_ms is None and existing.reveal_end_ms is None:
                    existing_candidate_ids = self._repository.list_candidate_ids(
                        db, event_id=existing.event_id
                    )
                    for candidate_row in candidate_rows:
                        candidate_id = str(candidate_row["candidate_id"])
                        if candidate_id in existing_candidate_ids:
                            continue
                        self._repository.create_time_candidate(db, candidate=candidate_row)
                        existing_candidate_ids.add(candidate_id)
                        imported_candidates += 1
                elif candidate_rows:
                    warnings.append(
                        f"candidate_skipped_event_has_reveal_time:{event.title}"
                    )

            output_events.append(
                _event_output(
                    event_id=existing.event_id,
                    ep_id=mapping.ep_id,
                    event=event,
                    candidates=resolved_candidates,
                    review_status=existing.review_status,
                    time_status=existing.time_status,
                    reveal_time_ms=existing.reveal_time_ms,
                    reveal_end_ms=existing.reveal_end_ms,
                    stored=stored,
                )
            )

        return StoryExtractionResponse(
            series_key=series_key,
            ep_no=request.ep_no,
            batch_id=batch_id,
            dry_run=request.dry_run,
            imported_events=imported_events,
            imported_candidates=imported_candidates,
            skipped_existing=skipped_existing,
            warnings=_dedupe(warnings),
            model_name=getattr(self._ai_client, "model_name", None),
            prompt_version=STORY_EXTRACTION_PROMPT_VERSION,
            events=output_events,
        )

    def _load_cues(self, db: Session, *, mapping: EpisodeMapping) -> list[SubtitleCue]:
        if not mapping.ep_id:
            raise MissingVerifiedEpisodeMappingError(
                "A verified episode mapping with an explicit ep_id is required."
            )
        rows, total = self._subtitle_repository.list_by_episode(
            db,
            mapping.ep_id,
            limit=50_000,
            offset=0,
        )
        if not rows:
            raise NoSubtitleCuesError(
                f"No subtitle cues found for ep_id={mapping.ep_id}. "
                "Formal SRT evidence is required for event extraction."
            )
        if total > len(rows):
            raise NoSubtitleCuesError(
                "Too many subtitle cues to extract safely in one request; narrow the episode."
            )
        return rows


def _build_prompt(
    *,
    series_key: str,
    episode: StoryEpisode,
    ep_id: str,
    cues: list[StorySubtitleCueEvidence],
) -> tuple[str, str]:
    schema_example = {
        "series_key": series_key,
        "episode_no": episode.ep_no,
        "events": [
            {
                "episode_no": episode.ep_no,
                "event_type": "killer_reveal",
                "severity": "high",
                "title": "简短事件标题",
                "description": "事件描述",
                "involved_characters": ["角色名"],
                "spoiler_content": "会剧透的核心内容",
                "evidence_quotes": ["字幕原文引用"],
                "evidence_subtitle_ids": ["cue-id"],
                "reveal_time_candidates": [
                    {
                        "start_time_ms": 1000,
                        "end_time_ms": 3000,
                        "evidence_subtitle_ids": ["cue-id"],
                        "evidence_quote": "明确揭示字幕原文",
                        "confidence": 0.9,
                        "reason": "这句话明确揭示了答案",
                        "evidence_type": "explicit_reveal",
                    }
                ],
                "confidence": 0.9,
                "extraction_notes": "可选说明",
            }
        ],
        "warnings": [],
    }
    payload = {
        "series_key": series_key,
        "episode_no": episode.ep_no,
        "verified_ep_id": ep_id,
        "story_title": episode.episode_title,
        "story_text": episode.raw_text,
        "subtitle_cues": [cue.model_dump(mode="json") for cue in cues],
    }
    prompt = (
        "你是影视剧剧透事件标注助手。请只输出严格 JSON，不要输出 Markdown。\n"
        "任务：联合剧情简介和带时间轴的字幕，抽取本集的剧透事件。\n"
        "允许的 event_type：killer_reveal, case_truth_reveal, identity_reveal, "
        "death_status_reveal, plot_twist, relationship_change, secret_reveal, ending_reveal。\n"
        "允许的 severity：high, medium, low。\n"
        "规则：\n"
        "1. 每个事件必须引用本集字幕中真实存在的 evidence_subtitle_ids，并提供 "
        "evidence_quotes 原文。剧情简介不能单独作为视频揭晓依据。\n"
        "2. reveal_time_candidates 只允许 evidence_type=explicit_reveal。暗示、怀疑、"
        "误导或不确定内容不得输出为候选；没有明确字幕证据时返回空列表。\n"
        "3. 候选时间必须与所引用字幕的时间轴一致，start_time_ms/end_time_ms 应覆盖"
        "所引用字幕，不得编造。\n"
        "4. 不允许输出 reveal_time_ms、reveal_end_ms、verified、review_status 或任何"
        "自动审核字段。\n"
        "5. 不要遗漏主要角色名；如证据不足，降低 confidence 并写入 extraction_notes。\n"
        "输出 JSON 结构示例（字段必须完整）：\n"
        f"{json.dumps(schema_example, ensure_ascii=False, indent=2)}\n"
        "输入数据：\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )
    return prompt, hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def _validate_result(result: StoryExtractionResult, *, series_key: str, ep_no: int) -> None:
    if result.series_key != series_key:
        raise InvalidExtractionOutputError(
            f"AI output series_key {result.series_key!r} does not match {series_key!r}."
        )
    if result.episode_no != ep_no:
        raise InvalidExtractionOutputError(
            f"AI output episode_no {result.episode_no} does not match {ep_no}."
        )
    if not result.events:
        return
    for event in result.events:
        if event.episode_no != ep_no:
            raise InvalidExtractionOutputError(
                f"AI event episode_no {event.episode_no} does not match {ep_no}."
            )
        if not event.evidence_subtitle_ids:
            raise InvalidExtractionOutputError("AI event has no subtitle evidence ids.")
        if not event.evidence_quotes:
            raise InvalidExtractionOutputError("AI event has no subtitle evidence quotes.")


def _prepare_events(
    *,
    events: list[StoryEventDraft],
    cue_map: dict[str, SubtitleCue],
    series_key: str,
    ep_no: int,
    episode: StoryEpisode,
    ep_id: str,
) -> list[_PreparedEvent]:
    prepared: list[_PreparedEvent] = []
    for event in events:
        _validate_event_evidence(event, cue_map=cue_map)
        resolved_candidates = _resolve_candidates(event, cue_map=cue_map)
        event_id = _event_id(
            series_key=series_key,
            ep_no=ep_no,
            episode=episode,
            event=event,
        )

        candidate_rows: list[dict[str, Any]] = []
        seen_candidate_ids: set[str] = set()
        for candidate in resolved_candidates:
            candidate_id = _candidate_id(
                event_id=event_id,
                ep_id=ep_id,
                candidate=candidate,
            )
            if candidate_id in seen_candidate_ids:
                continue
            seen_candidate_ids.add(candidate_id)
            candidate_rows.append(
                _candidate_row(
                    candidate_id=candidate_id,
                    ep_id=ep_id,
                    candidate=candidate,
                )
            )

        prepared.append(
            _PreparedEvent(
                event=event,
                event_id=event_id,
                resolved_candidates=resolved_candidates,
                candidate_rows=candidate_rows,
            )
        )
    return prepared


def _validate_event_evidence(
    event: StoryEventDraft,
    *,
    cue_map: dict[str, SubtitleCue],
) -> None:
    cited = [
        _require_cue(cue_map, subtitle_id) for subtitle_id in event.evidence_subtitle_ids
    ]
    for quote in event.evidence_quotes:
        if not _quote_exists(quote, cited):
            raise InvalidExtractionOutputError(
                "Event evidence_quote was not found in its cited subtitle cues."
            )


def _resolve_candidates(
    event: StoryEventDraft,
    *,
    cue_map: dict[str, SubtitleCue],
) -> list[RevealTimeCandidateDraft]:
    resolved: list[RevealTimeCandidateDraft] = []
    for candidate in event.reveal_time_candidates:
        cited = [
            _require_cue(cue_map, subtitle_id)
            for subtitle_id in candidate.evidence_subtitle_ids
        ]
        if not _quote_exists(candidate.evidence_quote, cited):
            raise InvalidExtractionOutputError(
                "Candidate evidence_quote was not found in its cited subtitle cues."
            )
        start_time_ms = min(cue.start_time_ms for cue in cited)
        end_time_ms = max(cue.end_time_ms for cue in cited)
        if (
            candidate.start_time_ms != start_time_ms
            or candidate.end_time_ms != end_time_ms
        ):
            raise InvalidExtractionOutputError(
                "Candidate window does not match its cited subtitle cue timing."
            )
        resolved.append(candidate)
    return resolved


def _require_cue(cue_map: dict[str, SubtitleCue], subtitle_id: str) -> SubtitleCue:
    cue = cue_map.get(subtitle_id)
    if cue is None:
        raise InvalidExtractionOutputError(
            f"Subtitle evidence id {subtitle_id!r} does not belong to this episode."
        )
    return cue


def _quote_exists(quote: str, cues: list[SubtitleCue]) -> bool:
    normalized_quote = _normalize_text(quote)
    if not normalized_quote:
        return False
    return any(normalized_quote in _normalize_text(cue.text) for cue in cues)


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


def _event_id(
    *,
    series_key: str,
    ep_no: int,
    episode: StoryEpisode,
    event: StoryEventDraft,
) -> str:
    identity = {
        "series_key": series_key,
        "ep_no": ep_no,
        "story_content_sha256": episode.content_sha256,
        "event_type": event.event_type.value,
        "title": event.title,
        "description": event.description,
        "spoiler_content": event.spoiler_content,
        "involved_characters": sorted(event.involved_characters),
        "evidence_subtitle_ids": sorted(event.evidence_subtitle_ids),
    }
    return hashlib.sha256(_canonical_json(identity).encode("utf-8")).hexdigest()[:32]


def _candidate_id(
    *,
    event_id: str,
    ep_id: str,
    candidate: RevealTimeCandidateDraft,
) -> str:
    identity = {
        "event_id": event_id,
        "ep_id": ep_id,
        "start_time_ms": candidate.start_time_ms,
        "end_time_ms": candidate.end_time_ms,
        "evidence_subtitle_ids": sorted(candidate.evidence_subtitle_ids),
    }
    return hashlib.sha256(_canonical_json(identity).encode("utf-8")).hexdigest()[:32]


def _batch_id(
    *,
    series_key: str,
    ep_no: int,
    episode: StoryEpisode,
    ep_id: str,
    cues: list[StorySubtitleCueEvidence],
    client_name: str,
    model_name: str | None,
    prompt_sha256: str,
) -> str:
    identity = {
        "series_key": series_key,
        "ep_no": ep_no,
        "story_content_sha256": episode.content_sha256,
        "ep_id": ep_id,
        "subtitle_ids": [cue.subtitle_id for cue in cues],
        "client_name": client_name,
        "model_name": model_name,
        "prompt_version": STORY_EXTRACTION_PROMPT_VERSION,
        "prompt_sha256": prompt_sha256,
    }
    return hashlib.sha256(_canonical_json(identity).encode("utf-8")).hexdigest()


def _event_row(
    *,
    event_id: str,
    episode: StoryEpisode,
    series_key: str,
    event: StoryEventDraft,
    batch_id: str,
    client_name: str,
    model_name: str | None,
    prompt_version: str,
    prompt_sha256: str,
    ep_id: str,
) -> dict[str, Any]:
    auto_mask = is_auto_mask_candidate(event.event_type, event.severity)
    trace = {
        "batch_id": batch_id,
        "client": client_name,
        "model_name": model_name,
        "prompt_version": prompt_version,
        "prompt_sha256": prompt_sha256,
        "ep_id": ep_id,
        "story_episode_id": episode.story_episode_id,
        "story_content_sha256": episode.content_sha256,
        "event_type": event.event_type.value,
        "severity": event.severity.value,
        "title": event.title,
        "description": event.description,
        "spoiler_content": event.spoiler_content,
        "auto_mask_candidate": auto_mask,
        "evidence_quotes": event.evidence_quotes,
        "evidence_subtitle_ids": event.evidence_subtitle_ids,
        "ai_extraction_notes": event.extraction_notes,
    }
    return {
        "event_id": event_id,
        "story_episode_id": episode.id,
        "series_key": series_key,
        "ep_no": episode.ep_no,
        "event_index": None,
        "event_description": f"{event.title}: {event.description}",
        "characters": event.involved_characters,
        "keywords": [
            event.event_type.value,
            event.severity.value,
            "auto_mask_candidate" if auto_mask else "auxiliary",
        ],
        "spoiler_type": event.event_type.value,
        "raw_evidence": json.dumps(
            {
                "evidence_quotes": event.evidence_quotes,
                "evidence_subtitle_ids": event.evidence_subtitle_ids,
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        "extraction_source": f"ai:{client_name}"[:64],
        "confidence": event.confidence,
        "review_status": "draft",
        "reveal_time_ms": None,
        "reveal_end_ms": None,
        "time_status": "unverified",
        "extraction_note": json.dumps(trace, ensure_ascii=False, sort_keys=True),
    }


def _candidate_row(
    *,
    candidate_id: str,
    ep_id: str,
    candidate: RevealTimeCandidateDraft,
) -> dict[str, Any]:
    return {
        "candidate_id": candidate_id,
        "subtitle_id": candidate.evidence_subtitle_ids[0],
        "ep_id": ep_id,
        "candidate_start_time_ms": candidate.start_time_ms,
        "candidate_end_time_ms": candidate.end_time_ms,
        "evidence_excerpt": candidate.evidence_quote,
        "match_method": STORY_EXTRACTION_MATCH_METHOD,
        "score": candidate.confidence,
        "review_status": "candidate",
    }


def _event_output(
    *,
    event_id: str,
    ep_id: str,
    event: StoryEventDraft,
    candidates: list[RevealTimeCandidateDraft],
    review_status: str,
    time_status: str,
    reveal_time_ms: int | None,
    reveal_end_ms: int | None,
    stored: bool,
) -> StoryExtractedEventOut:
    return StoryExtractedEventOut(
        event_id=event_id,
        episode_no=event.episode_no,
        event_type=event.event_type.value,
        severity=event.severity.value,
        title=event.title,
        description=event.description,
        involved_characters=event.involved_characters,
        spoiler_content=event.spoiler_content,
        evidence_quotes=event.evidence_quotes,
        evidence_subtitle_ids=event.evidence_subtitle_ids,
        reveal_time_candidates=[
            StoryExtractionCandidateOut(
                candidate_id=_candidate_id(
                    event_id=event_id,
                    ep_id=ep_id,
                    candidate=candidate,
                ),
                subtitle_id=candidate.evidence_subtitle_ids[0],
                ep_id=ep_id,
                start_time_ms=candidate.start_time_ms,
                end_time_ms=candidate.end_time_ms,
                evidence_quote=candidate.evidence_quote,
                confidence=candidate.confidence,
                reason=candidate.reason,
                review_status="candidate",
            )
            for candidate in candidates
        ],
        confidence=event.confidence,
        extraction_notes=event.extraction_notes,
        auto_mask_candidate=is_auto_mask_candidate(event.event_type, event.severity),
        stored=stored,
        review_status=review_status,
        time_status=time_status,
        reveal_time_ms=reveal_time_ms,
        reveal_end_ms=reveal_end_ms,
    )


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result
