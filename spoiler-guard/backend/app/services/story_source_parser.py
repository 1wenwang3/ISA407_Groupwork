"""Parse markdown story-source files into episode blocks.

The parser is deterministic and local-only. It never infers ep_id and never
creates spoiler timestamps.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

_EPISODE_HEADING_RE = re.compile(r"^《(?P<series>[^》]+)》第\s*(?P<no>\d+)\s*集剧情介绍\s*$")


@dataclass(frozen=True)
class ParsedStoryEpisode:
    ep_no: int
    episode_title: str | None
    heading_text: str
    raw_text: str
    char_start: int
    char_end: int
    content_sha256: str


@dataclass(frozen=True)
class StoryParseError:
    message: str
    line_no: int | None = None


@dataclass
class StorySourceParseResult:
    series_title: str | None
    episodes: list[ParsedStoryEpisode] = field(default_factory=list)
    errors: list[StoryParseError] = field(default_factory=list)
    content_sha256: str = ""


def decode_story_source_bytes(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    if data.startswith(b"\xff\xfe"):
        return data.decode("utf-16-le"), "utf-16-le"
    if data.startswith(b"\xfe\xff"):
        return data.decode("utf-16-be"), "utf-16-be"
    for encoding in ("utf-8", "utf-8-sig", "gb18030", "cp1252", "latin-1"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "latin-1"


def normalize_story_text(text: str) -> str:
    text = text.replace("\ufeff", "")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for index, char in enumerate(text):
        if char == "\n":
            starts.append(index + 1)
    return starts


def parse_story_source_markdown(text: str) -> StorySourceParseResult:
    normalized = normalize_story_text(text)
    result = StorySourceParseResult(series_title=None)
    result.content_sha256 = hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    lines = normalized.split("\n")
    line_starts = _line_starts(normalized)

    headings: list[tuple[int, re.Match[str]]] = []
    for line_no, line in enumerate(lines, start=1):
        match = _EPISODE_HEADING_RE.match(line.strip())
        if match:
            headings.append((line_no, match))

    if not headings:
        result.errors.append(StoryParseError("No episode headings found."))
        return result

    result.series_title = headings[0][1].group("series").strip() or None
    seen: set[int] = set()

    for idx, (line_no, match) in enumerate(headings):
        ep_no = int(match.group("no"))
        if ep_no in seen:
            result.errors.append(
                StoryParseError(f"Duplicate episode number: {ep_no}", line_no=line_no)
            )
            continue
        seen.add(ep_no)

        start_line = line_no
        if idx + 1 < len(headings):
            end_line_exclusive = headings[idx + 1][0]
        else:
            end_line_exclusive = len(lines) + 1

        char_start = line_starts[start_line - 1]
        block_source = "\n".join(lines[start_line - 1 : end_line_exclusive - 1])
        block = block_source.strip()
        char_end = min(len(normalized), char_start + len(block_source))

        block_lines = [ln.rstrip() for ln in block.split("\n")]
        # Find episode title: first non-empty line after heading.
        episode_title = None
        for candidate in block_lines[1:]:
            stripped = candidate.strip()
            if not stripped:
                continue
            episode_title = stripped
            break

        body_text = block.strip()
        if not body_text:
            result.errors.append(
                StoryParseError(f"Episode {ep_no} has empty content.", line_no=line_no)
            )
            continue

        result.episodes.append(
            ParsedStoryEpisode(
                ep_no=ep_no,
                episode_title=episode_title,
                heading_text=match.group(0).strip(),
                raw_text=body_text,
                char_start=char_start,
                char_end=char_end,
                content_sha256=hashlib.sha256(body_text.encode("utf-8")).hexdigest(),
            )
        )

    result.episodes.sort(key=lambda episode: episode.ep_no)
    return result


def parse_story_source_file(path: str | Path) -> tuple[StorySourceParseResult, str, str]:
    file_path = Path(path)
    data = file_path.read_bytes()
    text, encoding = decode_story_source_bytes(data)
    return parse_story_source_markdown(text), encoding, normalize_story_text(text)
