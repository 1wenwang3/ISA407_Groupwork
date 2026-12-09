"""Timecode helpers for the story-event review workbench.

The browser edits times as ``mm:ss`` (or ``hh:mm:ss``). Every persisted value is
milliseconds. These helpers are intentionally strict: a malformed value must be
rejected instead of silently becoming zero or an estimated time.
"""

from __future__ import annotations

import re

_TIMECODE_RE = re.compile(r"^(?:(\d+):)?([0-5]?\d):([0-5]\d)$")


def parse_timecode_to_ms(value: int | str | None) -> int | None:
    """Convert ``mm:ss`` / ``hh:mm:ss`` (or an explicit millisecond int) to ms.

    ``None`` and blank strings map to ``None`` so optional reveal-point times can
    stay empty. Numeric strings are rejected because ``"181"`` is ambiguous
    between seconds and milliseconds.
    """

    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("timecode must be mm:ss or hh:mm:ss")
    if isinstance(value, int):
        if value < 0:
            raise ValueError("timecode must not be negative")
        return value
    if isinstance(value, float):
        raise ValueError("timecode must be mm:ss or hh:mm:ss")

    text = str(value).strip()
    if not text:
        return None
    match = _TIMECODE_RE.fullmatch(text)
    if not match:
        raise ValueError("timecode must be mm:ss or hh:mm:ss (seconds 00-59)")

    hours_text, minutes_text, seconds_text = match.groups()
    hours = int(hours_text) if hours_text else 0
    minutes = int(minutes_text)
    seconds = int(seconds_text)
    if hours and minutes > 59:
        raise ValueError("minutes must be 00-59 when hours are present")
    total_seconds = hours * 3600 + minutes * 60 + seconds
    return total_seconds * 1000


def format_ms_as_timecode(value: int | None) -> str:
    """Format milliseconds as ``mm:ss`` / ``h:mm:ss`` for API error messages."""

    if value is None:
        return ""
    total_seconds = max(0, int(value)) // 1000
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"
