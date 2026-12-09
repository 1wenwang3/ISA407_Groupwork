"""Injectable AI client for danmaku pre-annotation.

The service never talks to a network endpoint directly. It depends on this
small protocol, so tests can inject a deterministic fake. The OpenAI-compatible
implementation reuses the existing ``LLM_*`` settings and makes no call unless
both ``LLM_ENABLED`` and ``LLM_API_KEY`` are configured explicitly.

Secrets are never logged. Errors only mention the exception type.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

import httpx
from pydantic import ValidationError

from app.core.config import settings
from app.schemas.danmaku_annotation import DanmakuAnnotationBatchResult
from app.services.story_ai_client import AIClientError
from app.services.story_event_taxonomy import allowed_event_type_values

PROMPT_VERSION = "danmaku-preannotation-v1"

_PROMPT_RULES = """你是一个动漫弹幕剧透检测标注助手。输入是一集的剧情事件列表和一批B站弹幕。
请只根据弹幕文本本身，判断这条弹幕是否剧透了本集或后续剧情。

规则：
1. 必须结合弹幕文本和给定事件列表判断，不能仅因为弹幕出现时间接近某个事件就标记为剧透。
2. 不得编造事件列表之外的剧情细节。
3. 如果文本含义模糊、缺少上下文或你不确定，请使用 uncertain，并让 matched_event_id 为 null。
4. matched_event_id 只能取输入事件列表中的 event_id，不确定时必须为 null。
5. spoiler_type 只能取给定的类型值，不确定时可以为 null。
6. 只有明确剧透时才使用 spoiler；明确不剧透时使用 non_spoiler。
7. confidence 是你对本次判断的置信度（0-1），不是准确率。
8. reasoning 用简短中文说明理由；evidence 引用或概述弹幕文本中的依据。
9. 输出必须是 JSON，不要 Markdown 代码块，不要附加解释。
"""


@dataclass(frozen=True)
class AnnotationEventContext:
    event_id: str
    event_type: str
    description: str
    keywords: tuple[str, ...]


@dataclass(frozen=True)
class AnnotationSampleContext:
    sample_id: int
    text: str
    video_time_ms: int


@dataclass(frozen=True)
class AnnotationBatchRequest:
    series_key: str
    episode_no: int
    prompt_version: str
    events: tuple[AnnotationEventContext, ...]
    items: tuple[AnnotationSampleContext, ...]


class DanmakuAnnotationAIClient(Protocol):
    name: str
    model_name: str | None

    def annotate_batch(self, request: AnnotationBatchRequest) -> str:
        """Return raw JSON text; the service validates it again."""
        ...


def build_annotation_prompt(request: AnnotationBatchRequest) -> str:
    payload = {
        "series_key": request.series_key,
        "episode_no": request.episode_no,
        "allowed_spoiler_types": allowed_event_type_values(),
        "events": [
            {
                "event_id": event.event_id,
                "event_type": event.event_type,
                "description": event.description,
                "keywords": list(event.keywords),
            }
            for event in request.events
        ],
        "items": [
            {
                "sample_id": item.sample_id,
                "text": item.text,
                "video_time_ms": item.video_time_ms,
            }
            for item in request.items
        ],
        "output_schema": {
            "items": [
                {
                    "sample_id": "int, must match an input sample_id",
                    "label": "spoiler | non_spoiler | uncertain",
                    "spoiler_type": "allowed type value or null",
                    "matched_event_id": "event_id from events or null",
                    "confidence": "float 0-1",
                    "reasoning": "short Chinese explanation",
                    "evidence": "danmaku text evidence",
                }
            ]
        },
    }
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"{_PROMPT_RULES}\n输入 JSON：\n{body}"


class UnconfiguredDanmakuAnnotationClient:
    """Explicit no-network client used when no usable LLM is configured."""

    name = "unconfigured"
    model_name = None

    def annotate_batch(self, request: AnnotationBatchRequest) -> str:
        raise AIClientError(
            "Danmaku pre-annotation AI is not configured. Configure LLM_ENABLED and "
            "LLM_API_KEY, or inject a client; no external API call was made."
        )


class OpenAICompatibleDanmakuAnnotationClient:
    """Minimal OpenAI-compatible chat-completions client.

    The class is only constructed by :func:`build_default_danmaku_annotation_client`
    when the existing ``LLM_*`` settings are complete. It never logs the API key
    or request body.
    """

    name = "openai-compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._timeout_seconds = timeout_seconds

    @property
    def model_name(self) -> str | None:
        return self._model or None

    def annotate_batch(self, request: AnnotationBatchRequest) -> str:
        prompt = build_annotation_prompt(request)
        payload = {
            "model": self._model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": "You are a careful annotation assistant."},
                {"role": "user", "content": prompt},
            ],
        }
        try:
            response = httpx.post(
                f"{self._base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=self._timeout_seconds,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise AIClientError(
                f"LLM request failed with HTTP status {exc.response.status_code}."
            ) from exc
        except httpx.HTTPError as exc:
            raise AIClientError(
                f"LLM request failed: {type(exc).__name__}."
            ) from exc

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AIClientError("LLM response is missing choices[0].message.content.") from exc
        if not isinstance(content, str) or not content.strip():
            raise AIClientError("LLM response content is empty.")
        return content


def build_default_danmaku_annotation_client() -> DanmakuAnnotationAIClient:
    if settings.llm_enabled and settings.llm_api_key.strip():
        return OpenAICompatibleDanmakuAnnotationClient(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    return UnconfiguredDanmakuAnnotationClient()


def _strip_code_fence(raw: str) -> str:
    text = raw.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def parse_annotation_batch_result(raw: str) -> DanmakuAnnotationBatchResult:
    """Validate raw model output strictly."""

    text = _strip_code_fence(raw)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AIClientError("AI output is not valid JSON.") from exc
    try:
        return DanmakuAnnotationBatchResult.model_validate(parsed)
    except ValidationError as exc:
        raise AIClientError(f"AI output failed schema validation: {exc}") from exc
