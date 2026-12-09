"""Story event extraction interfaces.

Phase 1 (this round): define interfaces and deterministic guards only.
No AI call is made. No timestamps are inferred.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class StoryEpisodeContext:
    series_key: str
    ep_no: int
    episode_title: str | None
    raw_text: str
    source: str


@dataclass(frozen=True)
class ExtractedStoryEventDraft:
    event_description: str
    characters: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    spoiler_type: str = "plot_reveal"
    raw_evidence: str | None = None
    extraction_source: str = "manual"
    confidence: float | None = None
    extraction_note: str | None = None


@dataclass
class StoryExtractionResult:
    drafts: list[ExtractedStoryEventDraft] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    extractor_name: str = "unconfigured"


class StoryEventExtractor(Protocol):
    """Interface for future AI or rule-based event extractors."""

    name: str

    def extract(self, episode: StoryEpisodeContext) -> StoryExtractionResult:
        """Return event drafts. Implementations must not set reveal times."""
        ...


class UnconfiguredStoryEventExtractor:
    """Explicit placeholder: AI extraction is not implemented this round."""

    name = "unconfigured"

    def extract(self, episode: StoryEpisodeContext) -> StoryExtractionResult:
        return StoryExtractionResult(
            drafts=[],
            errors=[
                "Story event extraction is not configured. "
                "Import only stores raw story material in this phase."
            ],
            extractor_name=self.name,
        )
