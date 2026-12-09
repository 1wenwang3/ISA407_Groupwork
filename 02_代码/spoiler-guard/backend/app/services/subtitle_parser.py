"""Pure SRT/VTT parsing helpers.

Design goals:
- tolerate malformed blocks instead of failing the whole file
- normalize newlines/BOM/encodings
- return millisecond timestamps with ``end_time_ms > start_time_ms``
- never depend on the database, network, or an AI model
"""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

SubtitleFormat = Literal["srt", "vtt"]

_TIMESTAMP_RE = re.compile(r"^(?:(\d{1,3}):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})$")
_BLOCK_SEPARATOR_RE = re.compile(r"\n[ \t]*\n")


@dataclass(frozen=True)
class ParsedCue:
    start_time_ms: int
    end_time_ms: int
    text: str
    cue_index: int


@dataclass(frozen=True)
class ParseIssue:
    block_index: int
    reason: str


@dataclass
class ParseResult:
    format: SubtitleFormat
    cues: list[ParsedCue] = field(default_factory=list)
    issues: list[ParseIssue] = field(default_factory=list)


def decode_subtitle_bytes(data: bytes) -> tuple[str, str]:
    """Decode common subtitle encodings and report the encoding used.

    BOMs are checked first because a UTF-16 file may otherwise decode as
    garbage under a single-byte fallback.
    """

    if data.startswith(codecs.BOM_UTF16_LE):
        return data.decode("utf-16-le"), "utf-16-le"
    if data.startswith(codecs.BOM_UTF16_BE):
        return data.decode("utf-16-be"), "utf-16-be"

    for encoding in ("utf-8", "utf-8-sig", "gb18030", "big5", "cp1252"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue

    return data.decode("latin-1"), "latin-1"


def normalize_subtitle_text(text: str) -> str:
    """Remove BOM characters and normalize CRLF/CR to LF."""

    text = text.replace("\ufeff", "")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def detect_format(filename: str | None, text: str) -> SubtitleFormat | None:
    """Detect format from extension first, then from file content."""

    suffix = Path(filename or "").suffix.lower()
    if suffix == ".srt":
        return "srt"
    if suffix == ".vtt":
        return "vtt"

    stripped = text.lstrip("\n \t")
    if stripped.upper().startswith("WEBVTT"):
        return "vtt"
    if "-->" in text:
        return "srt"
    return None


def _parse_timestamp(value: str) -> int | None:
    match = _TIMESTAMP_RE.match(value.strip())
    if match is None:
        return None

    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    fraction = match.group(4)

    if minutes > 59 or seconds > 59:
        return None

    milliseconds = int(fraction.ljust(3, "0")[:3])
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + milliseconds


def _parse_timestamp_line(line: str) -> tuple[int, int] | None:
    if "-->" not in line:
        return None

    left, _, right = line.partition("-->")
    left_parts = left.strip().split()
    right_parts = right.strip().split()
    if not left_parts or not right_parts:
        return None

    start = _parse_timestamp(left_parts[0])
    end = _parse_timestamp(right_parts[0])
    if start is None or end is None:
        return None
    return start, end


def _strip_vtt_header(text: str) -> str:
    """Drop ``WEBVTT`` plus its optional metadata header block."""

    lines = text.split("\n")
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index >= len(lines) or not lines[index].lstrip().upper().startswith("WEBVTT"):
        return text

    index += 1
    # Header metadata normally ends at a blank line. Tolerate a missing blank
    # line by stopping as soon as a cue timestamp appears.
    while index < len(lines) and lines[index].strip() and "-->" not in lines[index]:
        index += 1
    return "\n".join(lines[index:])


def _is_vtt_metadata_block(block: str) -> bool:
    first_line = next((line.strip() for line in block.split("\n") if line.strip()), "")
    upper = first_line.upper()
    return upper.startswith("NOTE") or upper.startswith("STYLE") or upper.startswith("REGION")


def parse_subtitle(text: str, subtitle_format: SubtitleFormat) -> ParseResult:
    """Parse normalized subtitle text into ordered cues and per-block issues."""

    normalized = normalize_subtitle_text(text)
    if subtitle_format == "vtt":
        normalized = _strip_vtt_header(normalized)

    result = ParseResult(format=subtitle_format)

    for block_index, raw_block in enumerate(_BLOCK_SEPARATOR_RE.split(normalized), start=1):
        block = raw_block.strip("\n")
        if not block.strip():
            continue
        if subtitle_format == "vtt" and _is_vtt_metadata_block(block):
            continue

        lines = [line.rstrip() for line in block.split("\n")]
        timestamp_index = next(
            (index for index, line in enumerate(lines) if "-->" in line),
            None,
        )
        if timestamp_index is None:
            result.issues.append(ParseIssue(block_index, "missing timestamp line"))
            continue

        times = _parse_timestamp_line(lines[timestamp_index])
        if times is None:
            result.issues.append(ParseIssue(block_index, "invalid timestamp"))
            continue

        start_time_ms, end_time_ms = times
        if end_time_ms <= start_time_ms:
            result.issues.append(
                ParseIssue(block_index, "end time must be greater than start time")
            )
            continue

        text_lines = lines[timestamp_index + 1 :]
        while text_lines and not text_lines[0].strip():
            text_lines.pop(0)
        while text_lines and not text_lines[-1].strip():
            text_lines.pop()

        cue_text = "\n".join(line.strip() for line in text_lines).strip()
        if not cue_text:
            result.issues.append(ParseIssue(block_index, "empty subtitle text"))
            continue

        result.cues.append(
            ParsedCue(
                start_time_ms=start_time_ms,
                end_time_ms=end_time_ms,
                text=cue_text,
                cue_index=len(result.cues) + 1,
            )
        )

    return result
