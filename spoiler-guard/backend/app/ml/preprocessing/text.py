"""Configurable, reversible-in-spirit text normalization for danmaku.

The preprocessor keeps the original text next to the normalized form. It does
not remove punctuation or domain keywords by default, because punctuation often
carries the difference between a hint and a reveal (for example ``凶手是医生？``
versus ``凶手是医生！``).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Iterable

_WHITESPACE_RE = re.compile(r"\s+")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)


def _count_meaningful_characters(value: str) -> int:
    # Any Unicode letter or number is meaningful: Chinese ideographs, kana,
    # Hangul, Latin, digits, and other scripts. Pure emoji/symbol noise is not.
    return sum(1 for char in value if unicodedata.category(char)[0] in {"L", "N"})


@dataclass(frozen=True)
class PreprocessConfig:
    """Normalization switches.

    ``keep_punctuation`` is intentionally not a switch: punctuation is always
    preserved. The field exists as documentation of that guarantee and as a
    guard against future accidental defaults.
    """

    normalize_unicode: bool = True
    lowercase_latin: bool = True
    strip_control_chars: bool = True
    collapse_whitespace: bool = True
    remove_urls: bool = False
    min_meaningful_chars: int = 1
    keep_punctuation: bool = True

    def to_dict(self) -> dict[str, object]:
        return {
            "normalize_unicode": self.normalize_unicode,
            "lowercase_latin": self.lowercase_latin,
            "strip_control_chars": self.strip_control_chars,
            "collapse_whitespace": self.collapse_whitespace,
            "remove_urls": self.remove_urls,
            "min_meaningful_chars": self.min_meaningful_chars,
            "keep_punctuation": self.keep_punctuation,
        }

    def with_updates(self, **updates: object) -> PreprocessConfig:
        return replace(self, **updates)


@dataclass(frozen=True)
class PreprocessResult:
    original: str
    normalized: str
    is_valid: bool
    reason: str | None = None

    @property
    def is_empty(self) -> bool:
        return not self.normalized

    @property
    def meaningful_length(self) -> int:
        return _count_meaningful_characters(self.normalized)


class TextPreprocessor:
    def __init__(self, config: PreprocessConfig | None = None) -> None:
        self.config = config or PreprocessConfig()

    def preprocess(self, text: str | None) -> PreprocessResult:
        original = text if isinstance(text, str) else ""
        value = original
        config = self.config

        if config.normalize_unicode:
            value = unicodedata.normalize("NFKC", value)
        if config.strip_control_chars:
            value = "".join(
                " " if ch in {"\n", "\r", "\t"} else ch
                for ch in value
                if unicodedata.category(ch)[0] != "C"
            )
        if config.remove_urls:
            value = _URL_RE.sub(" ", value)
        if config.lowercase_latin:
            value = value.lower()
        if config.collapse_whitespace:
            value = _WHITESPACE_RE.sub(" ", value)
        value = value.strip()

        if not value:
            return PreprocessResult(original, value, False, "empty_text")

        meaningful = _count_meaningful_characters(value)
        if meaningful < config.min_meaningful_chars:
            return PreprocessResult(original, value, False, "no_meaningful_content")

        return PreprocessResult(original, value, True, None)

    def preprocess_many(self, texts: Iterable[str | None]) -> list[PreprocessResult]:
        return [self.preprocess(text) for text in texts]

    def normalize(self, text: str | None) -> str:
        return self.preprocess(text).normalized


DEFAULT_PREPROCESSOR = TextPreprocessor()


__all__ = [
    "DEFAULT_PREPROCESSOR",
    "PreprocessConfig",
    "PreprocessResult",
    "TextPreprocessor",
]
