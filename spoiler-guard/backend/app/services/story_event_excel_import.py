"""Import manually curated episode-event intervals from an XLSX workbook.

This path is deliberately separate from AI extraction. The workbook already
contains human-reviewed event IDs and time windows, so the importer:

* preserves the original event id, description, windows, confidence text, and
  boundary note in ``story_events.raw_evidence``;
* writes every window as a review-only ``story_event_time_candidates`` row;
* never writes ``reveal_time_ms``/``reveal_end_ms``;
* never writes ``subtitle_cues``;
* uses one transaction for the whole batch.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import zipfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from sqlalchemy.orm import Session

from app.models.story import StoryEpisode
from app.repositories.story_repository import StoryRepository
from app.schemas.story import StoryEventManualImportResponse
from app.services.story_event_taxonomy import StoryEventType

MANUAL_EXTRACTION_SOURCE = "manual_excel_annotation"
MANUAL_MATCH_METHOD = "manual_excel_window"
MANUAL_IMPORT_VERSION = "v1"
# The Excel file does not contain a spoiler taxonomy. ``plot_twist`` is an
# auxiliary (non-auto-mask) default, and the provenance records that it was not
# supplied by the workbook.
MANUAL_SPOILER_TYPE = StoryEventType.PLOT_TWIST.value
MAX_WORKBOOK_BYTES = 10 * 1024 * 1024

_NS = {
    "a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
_PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

_EVENT_HEADERS = (
    "event_id",
    "episode",
    "event_description",
    "primary_start",
    "primary_end",
    "primary_start_sec",
    "primary_end_sec",
    "all_windows",
    "windows_json",
    "confidence",
    "boundary_note",
)
_SEGMENT_HEADERS = (
    "event_id",
    "segment_order",
    "segment_role",
    "start_time",
    "end_time",
    "start_sec",
    "end_sec",
    "plot_coverage",
    "subtitle_evidence",
)
_CONFIDENCE_SCORES = {
    "高": 0.9,
    "中高": 0.75,
    "中": 0.6,
    "低": 0.3,
}


class ManualEventImportError(ValueError):
    """Base class for safe, user-facing manual import errors."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class WorkbookFormatError(ManualEventImportError):
    pass


class WorkbookNotFoundError(ManualEventImportError):
    pass


class StoryEpisodeNotFoundForImportError(ManualEventImportError):
    pass


class MissingVerifiedMappingForImportError(ManualEventImportError):
    pass


class EpisodeMappingMismatchError(ManualEventImportError):
    pass


class ExistingEventConflictError(ManualEventImportError):
    pass


@dataclass(frozen=True)
class ManualEventWindow:
    start: str
    end: str
    start_sec: int
    end_sec: int
    label: str


@dataclass(frozen=True)
class ManualEventSegment:
    event_id: str
    segment_order: int
    segment_role: str
    start_time: str
    end_time: str
    start_sec: int
    end_sec: int
    plot_coverage: str
    subtitle_evidence: str


@dataclass(frozen=True)
class ManualEpisodeEvent:
    event_id: str
    episode_no: int
    event_description: str
    primary_start: str
    primary_end: str
    primary_start_sec: int
    primary_end_sec: int
    all_windows: str
    windows_json_raw: str
    windows: tuple[ManualEventWindow, ...]
    confidence: str
    boundary_note: str
    segments: tuple[ManualEventSegment, ...] = ()


@dataclass(frozen=True)
class ManualEpisodeWorkbook:
    file_name: str
    file_sha256: str
    sheet_names: tuple[str, ...]
    events: tuple[ManualEpisodeEvent, ...]
    notes: dict[str, str]


def read_manual_event_workbook(file_path: str | Path) -> ManualEpisodeWorkbook:
    """Parse and validate one manual episode-event workbook."""

    path = Path(file_path)
    if not path.is_file():
        raise WorkbookNotFoundError(f"Workbook not found: {path}")
    content = path.read_bytes()
    if not content:
        raise WorkbookFormatError("Workbook is empty.")
    if len(content) > MAX_WORKBOOK_BYTES:
        raise WorkbookFormatError(
            f"Workbook exceeds the size limit ({MAX_WORKBOOK_BYTES} bytes)."
        )
    file_sha256 = hashlib.sha256(content).hexdigest()

    sheets = _read_xlsx_sheets(path)
    event_sheet = _find_sheet(sheets, exact="第一集事件区间", contains="事件区间")
    segment_sheet = _find_sheet(sheets, exact="分段明细", contains="分段明细")
    notes_sheet = _find_sheet(sheets, exact="使用说明", contains="使用说明")

    events = tuple(
        _parse_event_record(record)
        for record in _records(sheets[event_sheet], required=_EVENT_HEADERS)
    )
    if not events:
        raise WorkbookFormatError("The event sheet contains no event rows.")

    event_ids = [event.event_id for event in events]
    if len(set(event_ids)) != len(event_ids):
        raise WorkbookFormatError("The event sheet contains duplicate event_id values.")

    segments_by_event: dict[str, list[ManualEventSegment]] = {}
    segment_orders: dict[str, set[int]] = {}
    for record in _records(sheets[segment_sheet], required=_SEGMENT_HEADERS):
        segment = _parse_segment_record(record)
        if segment.event_id not in set(event_ids):
            raise WorkbookFormatError(
                f"Segment references unknown event_id: {segment.event_id}"
            )
        orders = segment_orders.setdefault(segment.event_id, set())
        if segment.segment_order in orders:
            raise WorkbookFormatError(
                f"Duplicate segment_order {segment.segment_order} for {segment.event_id}"
            )
        orders.add(segment.segment_order)
        segments_by_event.setdefault(segment.event_id, []).append(segment)

    for event_id in event_ids:
        if not segments_by_event.get(event_id):
            raise WorkbookFormatError(f"Event {event_id} has no segment rows.")
        segments_by_event[event_id].sort(key=lambda segment: segment.segment_order)

    events = tuple(
        replace(event, segments=tuple(segments_by_event[event.event_id]))
        for event in events
    )
    notes = _parse_notes(sheets[notes_sheet])
    return ManualEpisodeWorkbook(
        file_name=path.name,
        file_sha256=file_sha256,
        sheet_names=tuple(sheets),
        events=events,
        notes=notes,
    )


class StoryEventExcelImportService:
    """Persist a manual workbook as draft events plus review-only candidates."""

    def __init__(self, repository: StoryRepository | None = None) -> None:
        self._repository = repository or StoryRepository()

    def import_episode_events(
        self,
        db: Session,
        *,
        file_path: str | Path,
        series_key: str,
        ep_no: int,
        expected_ep_id: str | None = None,
        dry_run: bool = False,
    ) -> StoryEventManualImportResponse:
        cleaned_series_key = series_key.strip()
        if not cleaned_series_key:
            raise ManualEventImportError("series_key must not be blank.")
        if ep_no < 1:
            raise ManualEventImportError("ep_no must be at least 1.")

        workbook = read_manual_event_workbook(file_path)
        for event in workbook.events:
            if event.episode_no != ep_no:
                raise WorkbookFormatError(
                    f"Workbook event {event.event_id} belongs to episode "
                    f"{event.episode_no}, not {ep_no}."
                )

        episode = self._repository.get_episode(
            db, series_key=cleaned_series_key, ep_no=ep_no
        )
        if episode is None:
            raise StoryEpisodeNotFoundForImportError(
                f"Story episode {ep_no} not found for {cleaned_series_key}."
            )

        mapping = self._repository.get_verified_mapping(
            db, series_key=cleaned_series_key, ep_no=ep_no
        )
        if mapping is None or not mapping.ep_id:
            raise MissingVerifiedMappingForImportError(
                "A verified episode mapping with an explicit ep_id is required."
            )
        if expected_ep_id is not None and mapping.ep_id != expected_ep_id:
            raise EpisodeMappingMismatchError(
                f"Verified mapping ep_id is {mapping.ep_id}, expected {expected_ep_id}."
            )

        skipped_events = 0
        skipped_candidates = 0
        pending: list[ManualEpisodeEvent] = []
        candidate_counts = {event.event_id: len(event.windows) for event in workbook.events}

        for event in workbook.events:
            existing = self._repository.get_event_by_event_id(
                db, event_id=event.event_id
            )
            if existing is None:
                pending.append(event)
                continue
            if existing.series_key != cleaned_series_key or existing.ep_no != ep_no:
                raise ExistingEventConflictError(
                    f"Event id {event.event_id} already belongs to another episode."
                )

            provenance = _provenance(existing.raw_evidence)
            candidate_rows, candidate_count = self._repository.list_time_candidates(
                db, event_id=existing.event_id
            )
            expected_candidate_ids = {
                _candidate_id(
                    file_sha256=workbook.file_sha256,
                    event_id=event.event_id,
                    window_index=index,
                    window=window,
                )
                for index, window in enumerate(event.windows, start=1)
            }
            same_source = (
                provenance.get("source_file_sha256") == workbook.file_sha256
                and provenance.get("source_file_name") == workbook.file_name
                and provenance.get("original_event_id") == event.event_id
                and existing.event_description == event.event_description
            )
            same_candidates = (
                candidate_count == len(expected_candidate_ids)
                and {row.candidate_id for row in candidate_rows} == expected_candidate_ids
            )
            if not same_source or not same_candidates:
                raise ExistingEventConflictError(
                    f"Event id {event.event_id} already exists from a different source "
                    "or with different candidates; refusing to overwrite it."
                )
            skipped_events += 1
            skipped_candidates += candidate_count

        pending_candidates = sum(len(event.windows) for event in pending)
        if dry_run or not pending:
            return StoryEventManualImportResponse(
                series_key=cleaned_series_key,
                ep_no=ep_no,
                ep_id=mapping.ep_id,
                file_name=workbook.file_name,
                file_sha256=workbook.file_sha256,
                sheet_names=list(workbook.sheet_names),
                workbook_notes_count=len(workbook.notes),
                total_events=len(workbook.events),
                total_windows=sum(candidate_counts.values()),
                imported_events=0,
                imported_candidates=0,
                skipped_events=skipped_events,
                skipped_candidates=skipped_candidates,
                would_import_events=len(pending) if dry_run else 0,
                would_import_candidates=pending_candidates if dry_run else 0,
                event_ids=[event.event_id for event in workbook.events],
                candidate_counts=candidate_counts,
                dry_run=dry_run,
            )

        items: list[tuple[dict[str, object], list[dict[str, object]]]] = []
        for event in pending:
            items.append(
                (
                    _event_row(
                        event=event,
                        episode=episode,
                        series_key=cleaned_series_key,
                        workbook=workbook,
                        ep_id=mapping.ep_id,
                    ),
                    _candidate_rows(
                        event=event,
                        workbook=workbook,
                        ep_id=mapping.ep_id,
                    ),
                )
            )
        self._repository.create_events_with_candidates(db, items=items)

        return StoryEventManualImportResponse(
            series_key=cleaned_series_key,
            ep_no=ep_no,
            ep_id=mapping.ep_id,
            file_name=workbook.file_name,
            file_sha256=workbook.file_sha256,
            sheet_names=list(workbook.sheet_names),
            workbook_notes_count=len(workbook.notes),
            total_events=len(workbook.events),
            total_windows=sum(candidate_counts.values()),
            imported_events=len(pending),
            imported_candidates=pending_candidates,
            skipped_events=skipped_events,
            skipped_candidates=skipped_candidates,
            would_import_events=0,
            would_import_candidates=0,
            event_ids=[event.event_id for event in workbook.events],
            candidate_counts=candidate_counts,
            dry_run=False,
        )


def _event_row(
    *,
    event: ManualEpisodeEvent,
    episode: StoryEpisode,
    series_key: str,
    workbook: ManualEpisodeWorkbook,
    ep_id: str,
) -> dict[str, object]:
    confidence_score = _confidence_score(event.confidence)
    provenance = {
        "source": MANUAL_EXTRACTION_SOURCE,
        "source_kind": "manual_annotation",
        "source_file_name": workbook.file_name,
        "source_file_sha256": workbook.file_sha256,
        "workbook_sheets": list(workbook.sheet_names),
        "import_version": MANUAL_IMPORT_VERSION,
        "verified_ep_id": ep_id,
        "original_event_id": event.event_id,
        "episode": event.episode_no,
        "event_description": event.event_description,
        "primary_start": event.primary_start,
        "primary_end": event.primary_end,
        "primary_start_sec": event.primary_start_sec,
        "primary_end_sec": event.primary_end_sec,
        "all_windows": event.all_windows,
        "windows_json": event.windows_json_raw,
        "windows": [asdict(window) for window in event.windows],
        "confidence": event.confidence,
        "confidence_score": confidence_score,
        "boundary_note": event.boundary_note,
        "segments": [asdict(segment) for segment in event.segments],
        "workbook_notes": workbook.notes,
        "spoiler_type": MANUAL_SPOILER_TYPE,
        "spoiler_type_source": "importer_default_not_from_excel",
        "review_status": "draft",
        "time_status": "unverified",
    }
    labels = [window.label for window in event.windows]
    return {
        "event_id": event.event_id,
        "story_episode_id": episode.id,
        "series_key": series_key,
        "ep_no": episode.ep_no,
        "event_index": None,
        "event_description": event.event_description,
        "characters": [],
        "keywords": [
            MANUAL_EXTRACTION_SOURCE,
            f"source_file:{workbook.file_name}",
            f"original_event_id:{event.event_id}",
            f"confidence:{event.confidence}",
            *labels,
        ],
        "spoiler_type": MANUAL_SPOILER_TYPE,
        "raw_evidence": json.dumps(provenance, ensure_ascii=False, sort_keys=True),
        "extraction_source": MANUAL_EXTRACTION_SOURCE,
        "confidence": confidence_score,
        "review_status": "draft",
        "reveal_time_ms": None,
        "reveal_end_ms": None,
        "time_status": "unverified",
        "extraction_note": (
            f"Manual Excel annotation; source_file={workbook.file_name}; "
            f"source_sha256={workbook.file_sha256}; original_event_id={event.event_id}; "
            "review_status=draft."
        ),
    }


def _candidate_rows(
    *,
    event: ManualEpisodeEvent,
    workbook: ManualEpisodeWorkbook,
    ep_id: str,
) -> list[dict[str, object]]:
    segments_by_order = {segment.segment_order: segment for segment in event.segments}
    confidence_score = _confidence_score(event.confidence)
    rows: list[dict[str, object]] = []
    for index, window in enumerate(event.windows, start=1):
        segment = segments_by_order.get(index)
        excerpt = _candidate_excerpt(window=window, segment=segment)
        rows.append(
            {
                "candidate_id": _candidate_id(
                    file_sha256=workbook.file_sha256,
                    event_id=event.event_id,
                    window_index=index,
                    window=window,
                ),
                "subtitle_id": f"manual:{event.event_id}:w{index:02d}",
                "ep_id": ep_id,
                "candidate_start_time_ms": window.start_sec * 1000,
                "candidate_end_time_ms": window.end_sec * 1000,
                "evidence_excerpt": excerpt,
                "match_method": MANUAL_MATCH_METHOD,
                "score": confidence_score,
                "review_status": "candidate",
            }
        )
    return rows


def _candidate_excerpt(
    *,
    window: ManualEventWindow,
    segment: ManualEventSegment | None,
) -> str:
    parts = [window.label]
    if segment is not None:
        if segment.subtitle_evidence:
            parts.append(segment.subtitle_evidence)
        elif segment.plot_coverage:
            parts.append(segment.plot_coverage)
    return " | ".join(part for part in parts if part)


def _candidate_id(
    *,
    file_sha256: str,
    event_id: str,
    window_index: int,
    window: ManualEventWindow,
) -> str:
    identity = {
        "source_file_sha256": file_sha256,
        "event_id": event_id,
        "window_index": window_index,
        "start_sec": window.start_sec,
        "end_sec": window.end_sec,
        "label": window.label,
    }
    return hashlib.sha256(_canonical_json(identity).encode("utf-8")).hexdigest()[:32]


def _provenance(raw_evidence: str | None) -> dict[str, Any]:
    if not raw_evidence:
        return {}
    try:
        value = json.loads(raw_evidence)
    except (TypeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _confidence_score(value: str) -> float | None:
    return _CONFIDENCE_SCORES.get(value.strip())


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _read_xlsx_sheets(path: Path) -> dict[str, list[dict[str, str]]]:
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise WorkbookFormatError("File is not a readable .xlsx workbook.") from exc

    with archive:
        names = set(archive.namelist())
        if "xl/workbook.xml" not in names:
            raise WorkbookFormatError("Workbook is missing xl/workbook.xml.")
        try:
            workbook_root = ElementTree.fromstring(archive.read("xl/workbook.xml"))
            relationships_root = ElementTree.fromstring(
                archive.read("xl/_rels/workbook.xml.rels")
            )
        except (KeyError, ElementTree.ParseError) as exc:
            raise WorkbookFormatError("Workbook XML is malformed.") from exc

        relationships: dict[str, str] = {}
        for relation in _package_relationships(relationships_root):
            relation_id = relation.attrib.get("Id")
            target = relation.attrib.get("Target")
            if relation_id and target:
                relationships[relation_id] = target

        shared_strings = _read_shared_strings(archive, names)
        sheets: dict[str, list[dict[str, str]]] = {}
        for sheet in workbook_root.findall("a:sheets/a:sheet", _NS):
            name = sheet.attrib.get("name", "").strip()
            relation_id = sheet.attrib.get(f"{{{_NS['r']}}}id")
            if not name or not relation_id:
                continue
            target = relationships.get(relation_id)
            if not target:
                raise WorkbookFormatError(f"Workbook sheet {name!r} has no target.")
            target = _resolve_target(target)
            if target not in names:
                raise WorkbookFormatError(
                    f"Workbook sheet {name!r} target is missing: {target}"
                )
            try:
                sheet_root = ElementTree.fromstring(archive.read(target))
            except ElementTree.ParseError as exc:
                raise WorkbookFormatError(f"Sheet XML is malformed: {name}") from exc
            sheets[name] = _sheet_rows(sheet_root, shared_strings)
        if not sheets:
            raise WorkbookFormatError("Workbook contains no readable sheets.")
        return sheets


def _package_relationships(root: ElementTree.Element) -> list[ElementTree.Element]:
    namespaced = root.findall(f".//{{{_PACKAGE_REL_NS}}}Relationship")
    return namespaced or root.findall(".//Relationship")


def _read_shared_strings(
    archive: zipfile.ZipFile, names: set[str]
) -> list[str]:
    if "xl/sharedStrings.xml" not in names:
        return []
    try:
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    except ElementTree.ParseError as exc:
        raise WorkbookFormatError("Shared strings XML is malformed.") from exc
    return [_element_text(item) for item in root.findall("a:si", _NS)]


def _sheet_rows(
    root: ElementTree.Element, shared_strings: list[str]
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for row in root.findall(".//a:sheetData/a:row", _NS):
        cells: dict[str, str] = {}
        for cell in row.findall("a:c", _NS):
            column = _column_letters(cell.attrib.get("r", ""))
            if not column:
                continue
            value = _cell_value(cell, shared_strings)
            if value is None:
                continue
            value = value.strip()
            if value:
                cells[column] = value
        if cells:
            rows.append(cells)
    return rows


def _cell_value(
    cell: ElementTree.Element, shared_strings: list[str]
) -> str | None:
    cell_type = cell.attrib.get("t")
    if cell_type == "inlineStr":
        inline = cell.find("a:is", _NS)
        return _element_text(inline) if inline is not None else None

    value = cell.find("a:v", _NS)
    if value is None or value.text is None:
        return None
    if cell_type == "s":
        try:
            return shared_strings[int(value.text)]
        except (ValueError, IndexError) as exc:
            raise WorkbookFormatError("Workbook has an invalid shared-string index.") from exc
    return value.text


def _element_text(element: ElementTree.Element) -> str:
    return "".join(node.text or "" for node in element.findall(".//a:t", _NS))


def _column_letters(reference: str) -> str:
    match = re.match(r"^[A-Z]+", reference)
    return match.group(0) if match else ""


def _resolve_target(target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join("xl", target))


def _find_sheet(
    sheets: dict[str, list[dict[str, str]]], *, exact: str, contains: str
) -> str:
    if exact in sheets:
        return exact
    matches = [name for name in sheets if contains in name]
    if len(matches) == 1:
        return matches[0]
    raise WorkbookFormatError(f"Required worksheet not found: {exact}")


def _records(
    rows: list[dict[str, str]], *, required: tuple[str, ...]
) -> list[dict[str, str]]:
    if not rows:
        raise WorkbookFormatError("Worksheet is empty.")
    header_by_name = {value.strip(): column for column, value in rows[0].items()}
    missing = [header for header in required if header not in header_by_name]
    if missing:
        raise WorkbookFormatError(
            "Worksheet is missing required columns: " + ", ".join(missing)
        )
    records: list[dict[str, str]] = []
    for row in rows[1:]:
        record = {
            header: row.get(header_by_name[header], "").strip() for header in required
        }
        if any(record.values()):
            records.append(record)
    return records


def _parse_event_record(record: dict[str, str]) -> ManualEpisodeEvent:
    event_id = _required_text(record, "event_id")
    episode_no = _parse_int(record.get("episode"), field="episode", minimum=1)
    event_description = _required_text(record, "event_description")
    primary_start = _required_text(record, "primary_start")
    primary_end = _required_text(record, "primary_end")
    primary_start_sec = _parse_int(
        record.get("primary_start_sec"), field="primary_start_sec", minimum=0
    )
    primary_end_sec = _parse_int(
        record.get("primary_end_sec"), field="primary_end_sec", minimum=0
    )
    _validate_window(
        start=primary_start,
        end=primary_end,
        start_sec=primary_start_sec,
        end_sec=primary_end_sec,
        field=f"{event_id}.primary",
    )
    windows_json_raw = _required_text(record, "windows_json")
    windows = _parse_windows(windows_json_raw, event_id=event_id)
    return ManualEpisodeEvent(
        event_id=event_id,
        episode_no=episode_no,
        event_description=event_description,
        primary_start=primary_start,
        primary_end=primary_end,
        primary_start_sec=primary_start_sec,
        primary_end_sec=primary_end_sec,
        all_windows=_required_text(record, "all_windows"),
        windows_json_raw=windows_json_raw,
        windows=windows,
        confidence=_required_text(record, "confidence"),
        boundary_note=_required_text(record, "boundary_note"),
    )


def _parse_segment_record(record: dict[str, str]) -> ManualEventSegment:
    event_id = _required_text(record, "event_id")
    segment_order = _parse_int(
        record.get("segment_order"), field="segment_order", minimum=1
    )
    start_time = _required_text(record, "start_time")
    end_time = _required_text(record, "end_time")
    start_sec = _parse_int(record.get("start_sec"), field="start_sec", minimum=0)
    end_sec = _parse_int(record.get("end_sec"), field="end_sec", minimum=0)
    _validate_window(
        start=start_time,
        end=end_time,
        start_sec=start_sec,
        end_sec=end_sec,
        field=f"{event_id}.segment[{segment_order}]",
    )
    return ManualEventSegment(
        event_id=event_id,
        segment_order=segment_order,
        segment_role=_required_text(record, "segment_role"),
        start_time=start_time,
        end_time=end_time,
        start_sec=start_sec,
        end_sec=end_sec,
        plot_coverage=_required_text(record, "plot_coverage"),
        subtitle_evidence=record.get("subtitle_evidence", "").strip(),
    )


def _parse_windows(raw: str, *, event_id: str) -> tuple[ManualEventWindow, ...]:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WorkbookFormatError(f"{event_id}.windows_json is not valid JSON.") from exc
    if not isinstance(payload, list) or not payload:
        raise WorkbookFormatError(f"{event_id}.windows_json must be a non-empty list.")

    windows: list[ManualEventWindow] = []
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise WorkbookFormatError(f"{event_id}.windows_json[{index}] is not an object.")
        start = _dict_text(item, "start", field=f"{event_id}.windows[{index}].start")
        end = _dict_text(item, "end", field=f"{event_id}.windows[{index}].end")
        start_sec = _parse_int(
            item.get("start_sec"),
            field=f"{event_id}.windows[{index}].start_sec",
            minimum=0,
        )
        end_sec = _parse_int(
            item.get("end_sec"),
            field=f"{event_id}.windows[{index}].end_sec",
            minimum=0,
        )
        _validate_window(
            start=start,
            end=end,
            start_sec=start_sec,
            end_sec=end_sec,
            field=f"{event_id}.windows[{index}]",
        )
        windows.append(
            ManualEventWindow(
                start=start,
                end=end,
                start_sec=start_sec,
                end_sec=end_sec,
                label=_dict_text(
                    item, "label", field=f"{event_id}.windows[{index}].label"
                ),
            )
        )
    return tuple(windows)


def _parse_notes(rows: list[dict[str, str]]) -> dict[str, str]:
    notes: dict[str, str] = {}
    for row in rows:
        key = row.get("A", "").strip()
        value = row.get("B", "").strip()
        if key:
            notes[key] = value
    return notes


def _required_text(record: dict[str, str], field: str) -> str:
    value = record.get(field, "").strip()
    if not value:
        raise WorkbookFormatError(f"Required cell is empty: {field}")
    return value


def _dict_text(record: dict[str, Any], key: str, *, field: str) -> str:
    value = record.get(key)
    text = str(value).strip() if value is not None else ""
    if not text:
        raise WorkbookFormatError(f"Required window value is empty: {field}")
    return text


def _parse_int(value: object, *, field: str, minimum: int) -> int:
    if value is None or str(value).strip() == "":
        raise WorkbookFormatError(f"Required integer is empty: {field}")
    try:
        number = float(str(value).strip())
    except ValueError as exc:
        raise WorkbookFormatError(f"Invalid integer value for {field}: {value!r}") from exc
    if not number.is_integer():
        raise WorkbookFormatError(f"Non-integer value for {field}: {value!r}")
    parsed = int(number)
    if parsed < minimum:
        raise WorkbookFormatError(f"{field} must be >= {minimum}.")
    return parsed


def _validate_window(
    *,
    start: str,
    end: str,
    start_sec: int,
    end_sec: int,
    field: str,
) -> None:
    if _time_to_seconds(start) != start_sec:
        raise WorkbookFormatError(f"{field} start time does not match start_sec.")
    if _time_to_seconds(end) != end_sec:
        raise WorkbookFormatError(f"{field} end time does not match end_sec.")
    if end_sec <= start_sec:
        raise WorkbookFormatError(f"{field} end_sec must be greater than start_sec.")


def _time_to_seconds(value: str) -> int:
    parts = value.strip().split(":")
    if len(parts) == 2:
        minutes, seconds = parts
        hours = "0"
    elif len(parts) == 3:
        hours, minutes, seconds = parts
    else:
        raise WorkbookFormatError(f"Invalid time value: {value!r}")
    try:
        hour_value = int(hours)
        minute_value = int(minutes)
        second_value = int(seconds)
    except ValueError as exc:
        raise WorkbookFormatError(f"Invalid time value: {value!r}") from exc
    if hour_value < 0 or not 0 <= minute_value < 60 or not 0 <= second_value < 60:
        raise WorkbookFormatError(f"Invalid time value: {value!r}")
    return hour_value * 3600 + minute_value * 60 + second_value
