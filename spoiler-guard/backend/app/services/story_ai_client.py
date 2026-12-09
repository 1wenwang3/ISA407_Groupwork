"""Injectable AI client for story-event extraction.

The default client performs no network request. Real OpenAI-compatible clients
can be injected later (tests use fakes) without changing extraction logic.
"""

from __future__ import annotations

import json
from typing import Protocol

from pydantic import ValidationError

from app.core.config import settings
from app.schemas.story_extraction import StoryExtractionResult


class AIClientError(RuntimeError):
    """Raised when an AI client is unavailable or returns unusable output."""


class StoryAIClient(Protocol):
    name: str
    model_name: str | None

    def extract_events(self, prompt: str) -> StoryExtractionResult:
        """Return untrusted model output; the service validates it again."""
        ...


class UnconfiguredStoryAIClient:
    """Explicit no-network client used by the default API service."""

    name = "unconfigured"
    model_name = None

    def extract_events(self, prompt: str) -> StoryExtractionResult:
        raise AIClientError(
            "Story extraction AI is not configured. Inject a client for extraction; "
            "no external API call was made."
        )


class OpenAICompatibleStoryAIClient:
    """Placeholder for a future OpenAI-compatible implementation.

    Only existing settings are referenced. This class deliberately does not make
    an HTTP request in this phase, so enabling ``llm_enabled`` cannot spend money
    or send story text anywhere.
    """

    name = "openai-compatible-unimplemented"

    @property
    def model_name(self) -> str | None:
        return settings.llm_model or None

    def extract_events(self, prompt: str) -> StoryExtractionResult:
        if not settings.llm_enabled:
            raise AIClientError("LLM is disabled by configuration.")
        if not settings.llm_api_key:
            raise AIClientError("LLM API key is not configured.")
        raise AIClientError(
            "OpenAI-compatible story extraction client is not implemented; "
            "no external API call is made in this phase."
        )


def parse_ai_json(raw: str) -> StoryExtractionResult:
    """Validate raw model output strictly."""

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AIClientError("AI output is not valid JSON.") from exc
    try:
        return StoryExtractionResult.model_validate(parsed)
    except ValidationError as exc:
        raise AIClientError(f"AI output failed schema validation: {exc}") from exc
