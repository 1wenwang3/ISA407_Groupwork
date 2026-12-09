"""Bilibili danmaku XML parser.

The parser is deliberately conservative: one malformed ``<d>`` record is skipped
without failing the whole episode, and only safe, non-personal attributes are
kept. The Bilibili user hash in the ``p`` attribute is never copied into a
record, the database, a log line, or an API response.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

DANMAKU_PARSER_VERSION = "v1"

# Bilibili typically emits 8 fields; the current dumps use 9. Both are accepted.
SUPPORTED_P_FIELD_COUNTS = frozenset({8, 9})

_WHITESPACE_RE = re.compile(r"\s+")


class DanmakuXMLParseError(ValueError):
    """The file itself cannot be parsed as a Bilibili danmaku XML document."""


@dataclass(frozen=True)
class DanmakuParseIssue:
    record_index: int
    reason: str


@dataclass(frozen=True)
class ParsedDanmakuRecord:
    video_time_ms: int
    mode: int
    font_size: int | None
    color: int | None
    pool: int | None
    danmaku_id: str | None
    text: str
    normalized_text: str
    source_record_index: int
    raw_attributes: dict[str, object]
    content_hash: str


@dataclass
class DanmakuParseResult:
    records: list[ParsedDanmakuRecord] = field(default_factory=list)
    issues: list[DanmakuParseIssue] = field(default_factory=list)
    total_records: int = 0
    empty_text_count: int = 0
    invalid_record_count: int = 0
    duplicate_content_count: int = 0


def normalize_danmaku_text(text: str) -> str:
    """Return a searchable normalization without changing the raw sample text.

    Unicode NFKC makes width variants consistent; whitespace is collapsed. We do
    not remove punctuation, emoji, memes, or short text.
    """

    normalized = unicodedata.normalize("NFKC", text)
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def _parse_optional_int(value: str) -> int | None:
    candidate = value.strip()
    if not candidate:
        return None
    try:
        return int(candidate)
    except ValueError:
        return None


def _parse_video_time_ms(value: str) -> int:
    try:
        seconds = Decimal(value.strip())
    except (InvalidOperation, ValueError):
        raise ValueError("invalid video time") from None
    if not seconds.is_finite() or seconds < 0:
        raise ValueError("invalid video time")
    milliseconds = (seconds * 1000).to_integral_value(rounding=ROUND_HALF_UP)
    return int(milliseconds)


def _content_hash(*, text: str, raw_attributes: dict[str, object]) -> str:
    payload = {"text": text, **raw_attributes}
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _parse_record(record: ET.Element, *, record_index: int) -> ParsedDanmakuRecord:
    raw_p = record.get("p")
    if raw_p is None:
        raise ValueError("missing p attribute")

    parts = raw_p.split(",")
    if len(parts) not in SUPPORTED_P_FIELD_COUNTS:
        raise ValueError(f"unexpected p field count: {len(parts)}")

    video_time_ms = _parse_video_time_ms(parts[0])

    try:
        mode = int(parts[1].strip())
    except ValueError:
        raise ValueError("invalid mode") from None
    if mode < 0:
        raise ValueError("invalid mode")

    font_size = _parse_optional_int(parts[2])
    color = _parse_optional_int(parts[3])
    # parts[4] is the send timestamp and parts[6] is the user hash. Neither is
    # needed by this dataset and neither is persisted.
    pool = _parse_optional_int(parts[5])

    danmaku_id_text = parts[7].strip()
    danmaku_id = danmaku_id_text[:64] if danmaku_id_text else None

    text = "".join(record.itertext())
    normalized_text = normalize_danmaku_text(text)
    if not text.strip() or not normalized_text:
        raise ValueError("empty text")

    raw_attributes: dict[str, object] = {
        "field_count": len(parts),
        "extra_field_count": max(0, len(parts) - 8),
        "video_time_raw": parts[0].strip(),
        "mode": mode,
        "font_size": font_size,
        "color": color,
        "pool": pool,
        "danmaku_id": danmaku_id,
    }

    return ParsedDanmakuRecord(
        video_time_ms=video_time_ms,
        mode=mode,
        font_size=font_size,
        color=color,
        pool=pool,
        danmaku_id=danmaku_id,
        text=text,
        normalized_text=normalized_text,
        source_record_index=record_index,
        raw_attributes=raw_attributes,
        content_hash=_content_hash(text=text, raw_attributes=raw_attributes),
    )


def parse_danmaku_xml(data: bytes) -> DanmakuParseResult:
    """Parse one Bilibili danmaku XML byte string."""

    if not data or not data.strip():
        raise DanmakuXMLParseError("Danmaku XML file is empty.")

    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        # ElementTree's message contains only position information, not user data.
        raise DanmakuXMLParseError(f"Invalid danmaku XML: {exc}") from exc

    if root.tag != "i":
        raise DanmakuXMLParseError("Unexpected danmaku XML root element.")

    result = DanmakuParseResult(total_records=len(root.findall("d")))
    seen_hashes: set[str] = set()

    for record_index, record in enumerate(root.findall("d")):
        try:
            parsed = _parse_record(record, record_index=record_index)
        except ValueError as exc:
            reason = str(exc)
            if reason == "empty text":
                result.empty_text_count += 1
            else:
                result.invalid_record_count += 1
            result.issues.append(
                DanmakuParseIssue(record_index=record_index, reason=reason)
            )
            continue

        if parsed.content_hash in seen_hashes:
            result.duplicate_content_count += 1
        else:
            seen_hashes.add(parsed.content_hash)
        result.records.append(parsed)

    return result
