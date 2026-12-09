"""A deterministic TF-IDF vectorizer with no mandatory third-party runtime.

The core encoder is pure Python. It supports character n-grams (the reliable
default for short Chinese danmaku), an optional word-level channel, document
frequency pruning, ``max_features``, sublinear term frequency, and L2 norms.

A real word segmenter can be injected. That is important because danmaku are
short and unsegmented; the fallback tokenizer deliberately does not pretend to
know Chinese word boundaries. Install ``jieba`` and select ``tokenizer="jieba"``
in an isolated training environment to use real word segmentation.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

_LATIN_WORD_RE = re.compile(r"[0-9a-z_]+")
_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_TOKEN_RE = re.compile(r"[0-9a-z_]+|[\u3400-\u4dbf\u4e00-\u9fff]")
_WHITESPACE_RE = re.compile(r"\s+")

TokenizeFn = Callable[[str], Sequence[str]]
VALID_FEATURE_MODES = ("char", "word", "char+word")
VALID_TOKENIZERS = ("regex", "jieba")


class VectorizerError(ValueError):
    pass


class EmptyVocabularyError(VectorizerError):
    pass


class OptionalDependencyError(RuntimeError):
    """Raised when an optional tokenizer backend is requested but absent."""


@dataclass(frozen=True)
class TfidfConfig:
    feature_mode: str = "char"
    char_ngram_min: int = 1
    char_ngram_max: int = 4
    word_ngram_min: int = 1
    word_ngram_max: int = 2
    max_features: int = 20000
    min_df: int = 1
    sublinear_tf: bool = True
    lowercase: bool = True
    tokenizer: str = "regex"

    def __post_init__(self) -> None:
        if self.feature_mode not in VALID_FEATURE_MODES:
            raise VectorizerError(
                f"feature_mode must be one of {VALID_FEATURE_MODES}, got {self.feature_mode!r}"
            )
        if self.tokenizer not in VALID_TOKENIZERS:
            raise VectorizerError(
                f"tokenizer must be one of {VALID_TOKENIZERS}, got {self.tokenizer!r}"
            )
        if self.char_ngram_min < 1 or self.char_ngram_max < self.char_ngram_min:
            raise VectorizerError("invalid char n-gram range")
        if self.word_ngram_min < 1 or self.word_ngram_max < self.word_ngram_min:
            raise VectorizerError("invalid word n-gram range")
        if self.max_features < 1:
            raise VectorizerError("max_features must be positive")
        if self.min_df < 1:
            raise VectorizerError("min_df must be positive")

    def to_dict(self) -> dict[str, object]:
        return {
            "feature_mode": self.feature_mode,
            "char_ngram_min": self.char_ngram_min,
            "char_ngram_max": self.char_ngram_max,
            "word_ngram_min": self.word_ngram_min,
            "word_ngram_max": self.word_ngram_max,
            "max_features": self.max_features,
            "min_df": self.min_df,
            "sublinear_tf": self.sublinear_tf,
            "lowercase": self.lowercase,
            "tokenizer": self.tokenizer,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> TfidfConfig:
        allowed = {field_name for field_name in cls.__dataclass_fields__}
        unknown = set(data) - allowed
        if unknown:
            raise VectorizerError(f"unknown TfidfConfig keys: {sorted(unknown)}")
        return cls(**data)  # type: ignore[arg-type]


def _jieba_tokenizer() -> TokenizeFn:
    try:
        import jieba  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise OptionalDependencyError(
            "tokenizer='jieba' requires the optional 'jieba' package. "
            "Install it in the isolated training environment, or use tokenizer='regex'."
        ) from exc

    def tokenize(text: str) -> list[str]:
        return [token for token in jieba.lcut(text) if token.strip()]

    return tokenize


def _regex_tokenizer(text: str) -> list[str]:
    # Latin/digit runs stay together; each CJK character is a token. This is an
    # honest fallback, not a claim of Chinese word segmentation.
    return _TOKEN_RE.findall(text)


def resolve_tokenizer(name: str) -> TokenizeFn:
    if name == "jieba":
        return _jieba_tokenizer()
    if name == "regex":
        return _regex_tokenizer
    raise VectorizerError(f"unsupported tokenizer: {name}")


@dataclass
class TfidfVectorizer:
    config: TfidfConfig = field(default_factory=TfidfConfig)
    tokenizer: TokenizeFn | None = None
    vocabulary: list[str] = field(default_factory=list)
    idf: list[float] = field(default_factory=list)
    _index: dict[str, int] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if self.tokenizer is None:
            self.tokenizer = resolve_tokenizer(self.config.tokenizer)
        if self.vocabulary and not self._index:
            self._index = {term: index for index, term in enumerate(self.vocabulary)}

    @property
    def feature_count(self) -> int:
        return len(self.vocabulary)

    def _tokenize(self, text: str) -> list[str]:
        assert self.tokenizer is not None
        return list(self.tokenizer(text))

    def extract_terms(self, text: str) -> list[str]:
        value = text or ""
        if self.config.lowercase:
            value = value.lower()
        terms: list[str] = []
        mode = self.config.feature_mode

        if mode in ("char", "char+word"):
            compact = _WHITESPACE_RE.sub("", value)
            for size in range(self.config.char_ngram_min, self.config.char_ngram_max + 1):
                if len(compact) < size:
                    continue
                terms.extend(
                    f"c:{compact[start : start + size]}"
                    for start in range(len(compact) - size + 1)
                )

        if mode in ("word", "char+word"):
            tokens = self._tokenize(value)
            for size in range(self.config.word_ngram_min, self.config.word_ngram_max + 1):
                if len(tokens) < size:
                    continue
                terms.extend(
                    "w:" + " ".join(tokens[start : start + size])
                    for start in range(len(tokens) - size + 1)
                )

        return terms

    def fit(self, texts: Iterable[str]) -> TfidfVectorizer:
        documents = list(texts)
        if not documents:
            raise EmptyVocabularyError("cannot fit TF-IDF on an empty corpus")

        document_frequency: Counter[str] = Counter()
        for text in documents:
            document_frequency.update(set(self.extract_terms(text)))

        candidates = [
            (term, count)
            for term, count in document_frequency.items()
            if count >= self.config.min_df
        ]
        if not candidates:
            raise EmptyVocabularyError(
                "no term survived min_df; check text preprocessing and min_df"
            )
        # Deterministic ranking: most frequent first, then lexical order.
        candidates.sort(key=lambda item: (-item[1], item[0]))
        candidates = candidates[: self.config.max_features]

        self.vocabulary = [term for term, _ in candidates]
        self._index = {term: index for index, term in enumerate(self.vocabulary)}
        total = len(documents)
        self.idf = [
            math.log((1.0 + total) / (1.0 + count)) + 1.0 for _, count in candidates
        ]
        return self

    def transform(self, texts: Iterable[str]) -> list[dict[int, float]]:
        if not self.vocabulary:
            raise VectorizerError("vectorizer is not fitted")
        return [self._transform_one(text) for text in texts]

    def transform_features(self, texts: Iterable[str]) -> list[dict[str, float]]:
        if not self.vocabulary:
            raise VectorizerError("vectorizer is not fitted")
        result: list[dict[str, float]] = []
        for text in texts:
            indexed = self._transform_one(text)
            result.append(
                {self.vocabulary[index]: value for index, value in indexed.items()}
            )
        return result

    def _transform_one(self, text: str) -> dict[int, float]:
        counts = Counter(
            term for term in self.extract_terms(text) if term in self._index
        )
        if not counts:
            return {}
        values: dict[int, float] = {}
        for term, count in counts.items():
            index = self._index[term]
            tf = 1.0 + math.log(count) if self.config.sublinear_tf else float(count)
            values[index] = tf * self.idf[index]
        norm = math.sqrt(sum(value * value for value in values.values()))
        if norm > 0:
            values = {index: value / norm for index, value in values.items()}
        return values

    def to_dict(self) -> dict[str, object]:
        return {
            "config": self.config.to_dict(),
            "vocabulary": list(self.vocabulary),
            "idf": list(self.idf),
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> TfidfVectorizer:
        config = TfidfConfig.from_dict(dict(data["config"]))  # type: ignore[arg-type]
        vocabulary = [str(term) for term in data["vocabulary"]]  # type: ignore[union-attr]
        idf = [float(value) for value in data["idf"]]  # type: ignore[union-attr]
        if len(vocabulary) != len(idf):
            raise VectorizerError("vocabulary/idf length mismatch")
        vectorizer = cls(config=config, vocabulary=vocabulary, idf=idf)
        vectorizer._index = {term: index for index, term in enumerate(vocabulary)}
        return vectorizer

    def save(self, path: str | Path) -> None:
        import json

        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @classmethod
    def load(cls, path: str | Path) -> TfidfVectorizer:
        import json

        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


__all__ = [
    "EmptyVocabularyError",
    "OptionalDependencyError",
    "TfidfConfig",
    "TfidfVectorizer",
    "VectorizerError",
    "resolve_tokenizer",
]
