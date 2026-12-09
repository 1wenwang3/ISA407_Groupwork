"""Parse and rebuild the v5 stage-level story-event workbook.

The v5 workbook is the single authoritative source for EP01-EP10 events. It
uses a different layout from the legacy ``ep01.xlsx`` importer:

* one ``阶段总表`` sheet with 20 columns;
* one row per stage (161 rows), grouped by ``event_id`` (53 events);
* no reveal-time columns and no spoiler-type column.

This module therefore stays separate from :mod:`story_event_excel_import`. It
never infers a formal reveal time, never writes ``subtitle_cues``, and never
overwrites human-review rows. Cross-episode information is stored as
``needs_review`` reveal points, not as a confirmed event reveal time.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, inspect, select, update
from sqlalchemy.orm import Session

from app.models.danmaku import DanmakuSample
from app.models.danmaku_annotation import DanmakuHumanReview
from app.models.story import (
    EpisodeMapping,
    Series,
    StoryEpisode,
    StoryEvent,
    StoryEventRevealPoint,
    StoryEventTimeCandidate,
)
from app.repositories.story_repository import StoryRepository
from app.schemas.story import StoryEventV5ImportResponse
from app.services.story_event_excel_import import (
    _CONFIDENCE_SCORES,
    MANUAL_EXTRACTION_SOURCE,
    MAX_WORKBOOK_BYTES,
    WorkbookFormatError,
    WorkbookNotFoundError,
    _canonical_json,
    _find_sheet,
    _parse_notes,
    _read_xlsx_sheets,
    _records,
    _required_text,
    _time_to_seconds,
)
from app.services.story_event_taxonomy import StoryEventType

V5_IMPORT_VERSION = "v5"
V5_STAGE_SHEET = "阶段总表"
V5_NOTES_SHEET = "使用说明"
V5_MATCH_METHOD = "manual_excel_stage_window"
V5_SOURCE_KIND = "manual_annotation_v5_stage_workbook"
V5_STAGE_TYPES = ("主揭晓", "后续", "铺垫", "延续", "细化")
V5_TRIGGER_SUGGESTIONS = ("", "独立触发点", "跟随本事件最早触发点")
V5_EXPECTED_EPISODES = tuple(range(1, 11))
V5_STAGE_HEADERS = (
    "event_id",
    "episode",
    "stage_id",
    "stage_no",
    "stage_label",
    "stage_type",
    "人物",
    "trigger_point",
    "trigger_sec",
    "触发点台词",
    "window_start",
    "window_end",
    "window_start_sec",
    "window_end_sec",
    "coverage",
    "evidence",
    "trigger_suggestion",
    "confidence",
    "boundary_note",
    "event_description",
)
V5_EVENT_ID_RE = re.compile(r"^E(?P<ep>\d{2})(?P<index>\d{2})$")
V5_STAGE_ID_RE = re.compile(r"^(?P<event>E\d{4})-S(?P<no>\d+)$")

# The only approved time correction. The raw seconds cell is preserved in
# provenance; the effective window start is the value written on the time
# string (33:02 = 1982 seconds). Any other mismatch is a hard validation error.
V5_TIME_CORRECTIONS: dict[str, dict[str, Any]] = {
    "E0904-S5": {
        "field": "window_start",
        "raw_value": "33:02",
        "raw_sec": 2063,
        "effective_sec": 1982,
        "reason": (
            "Approved manual correction: 33:02 is 1982s. The Excel seconds cell "
            "2063 is inconsistent and is preserved only as raw provenance."
        ),
    }
}

# Explicit, reviewable event-type mapping. The workbook has no spoiler_type
# column, so no value is silently defaulted. Every event must be listed here;
# an unknown event id is a hard error rather than a plot_twist fallback.
EVENT_SPOILER_TYPES: dict[str, tuple[str, str]] = {
    "E0101": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "建立死者死亡事实与警方初步判定。",
    ),
    "E0102": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "解剖发现心脏无异常和急性肾功能不全，推翻原死因。",
    ),
    "E0103": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "同公司女同事在次日突然死亡，形成连续死亡事实。",
    ),
    "E0104": (
        StoryEventType.IDENTITY_REVEAL.value,
        "揭示死者未婚妻从事剧毒药品开发并成为头号嫌疑人。",
    ),
    "E0105": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "查明两人真正死因为MERS感染并指向医院责任。",
    ),
    "E0106": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "追出医院未检疫、未通报的责任。",
    ),
    "E0201": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "集体烧炭现场四具遗体及警方不立案主张。",
    ),
    "E0202": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "三名死者一氧化碳中毒，一名少女却是冻死。",
    ),
    "E0203": (
        StoryEventType.SECRET_REVEAL.value,
        "少女胃内纸条暗含被隐藏的关键线索。",
    ),
    "E0204": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "推测少女被关入冷库冻死后混入集体自杀。",
    ),
    "E0205": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "三澄推测有鹿温泉是少女死亡地点。",
    ),
    "E0206": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "查明少女在冷冻仓库内被冻死及纸条传递的信息。",
    ),
    "E0207": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "三澄与久部获救，案件定性为杀人。",
    ),
    "E0301": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "主妇博主被杀案开庭并交代被告已认罪的案件背景。",
    ),
    "E0302": (
        StoryEventType.PLOT_TWIST.value,
        "三澄指出凶器与伤口不符，被告当庭翻供。",
    ),
    "E0303": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "资深法医质疑三澄经验，庭审转为资历与证据对决。",
    ),
    "E0304": (
        StoryEventType.KILLER_REVEAL.value,
        "查明真凶是被害者经营京料理店的弟弟。",
    ),
    "E0305": (
        StoryEventType.SECRET_REVEAL.value,
        "弟弟因店铺经营困难和食谱被夺而动手的动机被揭开。",
    ),
    "E0401": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "工厂生产负责人佐野祐斗在摩托车事故中身亡。",
    ),
    "E0402": (
        StoryEventType.SECRET_REVEAL.value,
        "工厂、摩托车店和医院三方互相推责，隐藏责任。",
    ),
    "E0403": (
        StoryEventType.SECRET_REVEAL.value,
        "佐野长期过劳、月加班超过140小时且家属无法获赔。",
    ),
    "E0404": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "解剖查明脊椎动脉早已破裂及社长临时派送蛋糕。",
    ),
    "E0405": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "最终认定为工作原因致死并追究工厂责任。",
    ),
    "E0501": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "铃木巧坚称未婚妻果步不是跳海自杀并请求解剖。",
    ),
    "E0502": (
        StoryEventType.SECRET_REVEAL.value,
        "遗体是从殡仪馆偷来的，三澄未获家属同意解剖。",
    ),
    "E0503": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "浮游生物检验证明果步是被推入海中。",
    ),
    "E0504": (
        StoryEventType.KILLER_REVEAL.value,
        "凶手是果步的同事，动机是嫉妒其项链与生活。",
    ),
    "E0505": (
        StoryEventType.PLOT_TWIST.value,
        "铃木巧持刀行凶但凶手被救回，复仇落空。",
    ),
    "E0601": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "东海林醒来发现权田原已死亡并成为嫌疑人。",
    ),
    "E0602": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "另一名男子路边猝死，两具遗体均有红点。",
    ),
    "E0603": (
        StoryEventType.SECRET_REVEAL.value,
        "红点来自健康监测手环，心率数据可以回放。",
    ),
    "E0604": (
        StoryEventType.KILLER_REVEAL.value,
        "查明社长利用手环放电杀人及独吞诈骗收益的动机。",
    ),
    "E0605": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "截停轻型飞机救下飞行员并逮捕社长。",
    ),
    "E0701": (
        StoryEventType.SECRET_REVEAL.value,
        "美琴收到杀人者S的直播视频并被要求判断死因。",
    ),
    "E0702": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "死者横山伸也的身份、年龄和长期受暴事实被揭示。",
    ),
    "E0703": (
        StoryEventType.PLOT_TWIST.value,
        "直播是白井为被霸凌朋友设计的杀人游戏。",
    ),
    "E0704": (
        StoryEventType.PLOT_TWIST.value,
        "真相是横山自杀并设计栽赃霸凌者。",
    ),
    "E0801": (
        StoryEventType.DEATH_STATUS_REVEAL.value,
        "增子地区火灾造成十具焦黑遗体、身份大多无法辨认。",
    ),
    "E0802": (
        StoryEventType.PLOT_TWIST.value,
        "美琴一度怀疑有人为掩盖杀人而纵火，形成误导。",
    ),
    "E0803": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "查明起火原因是居酒屋投影仪，属责任事故。",
    ),
    "E0804": (
        StoryEventType.IDENTITY_REVEAL.value,
        "火灾幸存者高濑文人以证人身份出现，身份信息被揭示。",
    ),
    "E0805": (
        StoryEventType.RELATIONSHIP_CHANGE.value,
        "垃圾屋老人拒绝认领妻子遗体，家庭关系成为主线。",
    ),
    "E0901": (
        StoryEventType.SECRET_REVEAL.value,
        "中堂恋人夕希子被杀未破及红金鱼印记的秘密被揭示。",
    ),
    "E0902": (
        StoryEventType.IDENTITY_REVEAL.value,
        "行李箱女性遗体身份确认为橘芹菜。",
    ),
    "E0903": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "三具遗体带同一印记，UDI判断为同一凶手所为。",
    ),
    "E0904": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "追出肉毒杆菌、蚁酸、甲醛等手法并指向字母顺序杀人。",
    ),
    "E0905": (
        StoryEventType.KILLER_REVEAL.value,
        "查明连环杀手是第8集火灾幸存者高濑文人。",
    ),
    "E1001": (
        StoryEventType.PLOT_TWIST.value,
        "高濑自首却只承认破坏遗体、否认杀人。",
    ),
    "E1002": (
        StoryEventType.CASE_TRUTH_REVEAL.value,
        "因缺乏直接杀人证据，UDI继续寻找定罪材料。",
    ),
    "E1003": (
        StoryEventType.PLOT_TWIST.value,
        "中堂准备亲手报仇，注射物与解药身份连续反转。",
    ),
    "E1004": (
        StoryEventType.SECRET_REVEAL.value,
        "六郎向周刊提供UDI内部情报的事曝光。",
    ),
    "E1005": (
        StoryEventType.KILLER_REVEAL.value,
        "最终确认高濑就是杀害夕希子等多名女性的凶手。",
    ),
    "E1006": (
        StoryEventType.ENDING_REVEAL.value,
        "久部回到UDI应聘，表达走法医学道路的结局。",
    ),
}

# Cross-episode notes are deliberately review-only. Where the note itself gives
# an explicit time we keep it as a needs_review candidate; we never copy it to
# StoryEvent.reveal_time_ms.
CROSS_EPISODE_REVEAL_POINTS: dict[str, list[dict[str, Any]]] = {
    "E0804": [
        {
            "level": 1,
            "ep_no": 9,
            "trigger_time_ms": 2_361_000,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "full",
            "basis": (
                "高濑在第8集仅以生还的11号/证人出现，凶手身份第9集39:21才揭晓；"
                "剧透门槛应按第9集处理。"
            ),
            "source_stage_id": "E0905-S2",
        }
    ],
    "E0901": [
        {
            "level": 1,
            "ep_no": 4,
            "trigger_time_ms": 2_589_000,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "prior_hint",
            "basis": "第4集43:09已提前揭示中堂恋人被杀未破。",
            "source_stage_id": None,
        },
        {
            "level": 2,
            "ep_no": 5,
            "trigger_time_ms": 141_000,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "prior_hint",
            "basis": "第5集02:21已提前揭示中堂恋人被杀未破。",
            "source_stage_id": None,
        },
        {
            "level": 3,
            "ep_no": 6,
            "trigger_time_ms": 24_000,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "prior_hint",
            "basis": "第6集00:24已提前揭示中堂恋人被杀未破。",
            "source_stage_id": None,
        },
        {
            "level": 4,
            "ep_no": 7,
            "trigger_time_ms": 98_000,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "prior_hint",
            "basis": "第7集01:38已提前揭示中堂恋人被杀未破。",
            "source_stage_id": None,
        },
        {
            "level": 5,
            "ep_no": 8,
            "trigger_time_ms": 1_474_000,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "prior_hint",
            "basis": "第8集24:34提及遗体被丢垃圾场。",
            "source_stage_id": None,
        },
        {
            "level": 6,
            "ep_no": 9,
            "trigger_time_ms": 359_000,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "full",
            "basis": "第9集05:59新增红金鱼关联。",
            "source_stage_id": "E0901-S1",
        },
    ],
    "E0902": [
        {
            "level": 1,
            "ep_no": 8,
            "trigger_time_ms": 2_703_000,
            "window_start_ms": 2_703_000,
            "window_end_ms": 2_709_000,
            "kind": "hint",
            "basis": "第8集结尾45:03-45:09出现有红色金鱼的遗体镜头（集末钩子）。",
            "source_stage_id": None,
        },
        {
            "level": 2,
            "ep_no": 9,
            "trigger_time_ms": 71_000,
            "window_start_ms": 71_000,
            "window_end_ms": 72_000,
            "kind": "full",
            "basis": "第9集01:11正式确认「有红色金鱼的遗体」细节。",
            "source_stage_id": "E0902-S1",
        },
    ],
    "E0904": [
        {
            "level": 1,
            "ep_no": 9,
            "trigger_time_ms": None,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "hint",
            "basis": "第9集仅出现字母F线索，完整概念尚未点明。",
            "source_stage_id": None,
        },
        {
            "level": 2,
            "ep_no": 10,
            "trigger_time_ms": 514_000,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "full",
            "basis": "第10集08:34「杀了26个人」才点明按字母顺序杀人。",
            "source_stage_id": None,
        },
    ],
    "E0905": [
        {
            "level": 1,
            "ep_no": 9,
            "trigger_time_ms": 2_361_000,
            "window_start_ms": 2_360_000,
            "window_end_ms": 2_388_000,
            "kind": "full",
            "basis": "核心揭示（高濑=凶手）在第9集39:21，台词证据充分。",
            "source_stage_id": "E0905-S2",
        },
        {
            "level": 2,
            "ep_no": 10,
            "trigger_time_ms": 514_000,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "hint",
            "basis": "「26种」数量第10集08:34才明确。",
            "source_stage_id": None,
        },
    ],
    "E1005": [
        {
            "level": 1,
            "ep_no": 10,
            "trigger_time_ms": None,
            "window_start_ms": None,
            "window_end_ms": None,
            "kind": "needs_review",
            "basis": "原事件表episode=0（全季事件），本版归入EP10，仍需人工审核。",
            "source_stage_id": None,
        }
    ],
}


@dataclass(frozen=True)
class V5Stage:
    event_id: str
    episode_no: int
    stage_id: str
    stage_no: int
    stage_label: str
    stage_type: str
    characters_raw: str
    trigger_point: str
    trigger_sec: int
    trigger_line: str
    window_start: str
    window_end: str
    window_start_sec: int
    window_end_sec: int
    coverage: str
    evidence: str
    trigger_suggestion: str
    confidence: str
    boundary_note: str
    event_description: str
    raw: dict[str, str]
    raw_window_start_sec: int | None = None
    time_correction: dict[str, Any] | None = None


@dataclass(frozen=True)
class V5Event:
    event_id: str
    episode_no: int
    event_description: str
    stages: tuple[V5Stage, ...]
    characters: tuple[str, ...]
    boundary_notes: tuple[str, ...]
    confidence: str
    confidence_score: float | None
    confidence_basis: dict[str, Any]
    spoiler_type: str
    spoiler_type_rationale: str
    cross_episode_note: str | None
    reveal_points: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class V5Workbook:
    file_name: str
    file_sha256: str
    sheet_names: tuple[str, ...]
    notes: dict[str, str]
    events: tuple[V5Event, ...]
    stages: tuple[V5Stage, ...]


def read_v5_event_workbook(file_path: str | Path) -> V5Workbook:
    """Parse and validate the v5 stage workbook without touching the database."""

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
    stage_sheet = _find_sheet(sheets, exact=V5_STAGE_SHEET, contains="阶段总表")
    notes_sheet = _find_sheet(sheets, exact=V5_NOTES_SHEET, contains="使用说明")

    stages = tuple(
        _parse_stage_record(record)
        for record in _records(sheets[stage_sheet], required=V5_STAGE_HEADERS)
    )
    if not stages:
        raise WorkbookFormatError("The v5 stage sheet contains no stage rows.")
    _validate_stages(stages)

    events: list[V5Event] = []
    grouped: OrderedDict[str, list[V5Stage]] = OrderedDict()
    for stage in stages:
        grouped.setdefault(stage.event_id, []).append(stage)
    for event_id, event_stages in grouped.items():
        events.append(_build_event(event_id=event_id, stages=event_stages))

    notes = _parse_notes(sheets[notes_sheet])
    return V5Workbook(
        file_name=path.name,
        file_sha256=file_sha256,
        sheet_names=tuple(sheets),
        notes=notes,
        events=tuple(events),
        stages=stages,
    )


class StoryEventV5ImportService:
    """Rebuild one series' story events from the v5 stage workbook.

    ``dry_run=True`` only parses and reports. ``replace_existing=True`` is the
    approved rebuild mode: it deletes only this series' old events, candidates,
    and reveal points, then inserts the v5 rows in the same transaction.
    """

    def __init__(self, repository: StoryRepository | None = None) -> None:
        self._repository = repository or StoryRepository()

    def import_workbook(
        self,
        db: Session,
        *,
        file_path: str | Path,
        series_key: str,
        expected_sha256: str | None = None,
        expected_ep_ids: dict[int, str] | None = None,
        dry_run: bool = True,
        replace_existing: bool = False,
    ) -> StoryEventV5ImportResponse:
        cleaned_series_key = series_key.strip()
        if not cleaned_series_key:
            raise WorkbookFormatError("series_key must not be blank.")

        workbook = read_v5_event_workbook(file_path)
        if expected_sha256 and workbook.file_sha256 != expected_sha256:
            raise WorkbookFormatError(
                f"Workbook SHA-256 is {workbook.file_sha256}, expected {expected_sha256}."
            )

        series = db.scalar(select(Series).where(Series.series_key == cleaned_series_key))
        if series is None:
            raise WorkbookFormatError(
                f"Series {cleaned_series_key!r} does not exist; import story source first."
            )

        episode_by_no = self._load_episodes(db, cleaned_series_key, workbook)
        mapping_by_no = self._load_verified_mappings(
            db,
            cleaned_series_key,
            workbook,
            expected_ep_ids=expected_ep_ids,
        )

        old_events = list(
            db.execute(
                select(StoryEvent.id, StoryEvent.event_id).where(
                    StoryEvent.series_key == cleaned_series_key
                )
            )
        )
        old_event_ids = [row.event_id for row in old_events]
        old_event_db_ids = {row.event_id: row.id for row in old_events}
        existing_candidates = _count_candidates(db, old_event_ids)
        existing_reveal_points = _count_reveal_points(db, old_event_ids)

        if old_event_ids and not replace_existing:
            raise WorkbookFormatError(
                "Existing story events were found; pass replace_existing=True to rebuild."
            )

        human_review_links = _capture_human_review_links(db, old_event_ids)
        sample_links = _capture_sample_links(db, old_event_db_ids)

        event_rows: list[tuple[V5Event, StoryEpisode, str, dict[str, Any]]] = []
        for event in workbook.events:
            episode = episode_by_no.get(event.episode_no)
            if episode is None:
                raise WorkbookFormatError(
                    f"Story episode {event.episode_no} is missing for {cleaned_series_key}."
                )
            event_rows.append(
                (event, episode, mapping_by_no[event.episode_no].ep_id or "", {})
            )

        candidate_rows = _build_candidate_rows(
            workbook=workbook,
            event_rows=event_rows,
        )
        reveal_point_rows = _build_reveal_point_rows(workbook=workbook)
        events_by_episode = _count_by_episode(workbook.events)
        stages_by_episode = _count_stages_by_episode(workbook.stages)

        planned = StoryEventV5ImportResponse(
            series_key=cleaned_series_key,
            file_name=workbook.file_name,
            file_sha256=workbook.file_sha256,
            sheet_names=list(workbook.sheet_names),
            workbook_notes_count=len(workbook.notes),
            total_events=len(workbook.events),
            total_stages=len(workbook.stages),
            events_by_episode=events_by_episode,
            stages_by_episode=stages_by_episode,
            existing_events_before=len(old_event_ids),
            existing_candidates_before=existing_candidates,
            existing_reveal_points_before=existing_reveal_points,
            deleted_events=0,
            deleted_candidates=0,
            deleted_reveal_points=0,
            imported_events=0,
            imported_candidates=0,
            imported_reveal_points=0,
            events_by_episode_after=events_by_episode,
            candidates_by_episode_after=stages_by_episode,
            human_review_links_checked=len(human_review_links),
            human_review_links_preserved=0,
            human_review_links_nulled=0,
            time_corrections=_collect_time_corrections(workbook),
            cross_episode_events=sorted(CROSS_EPISODE_REVEAL_POINTS),
            dry_run=True,
            applied=False,
        )
        if dry_run:
            return planned

        deleted_events = 0
        deleted_candidates = 0
        deleted_reveal_points = 0
        preserved_links = 0
        nulled_links = 0
        try:
            if old_event_ids:
                deleted_candidates = _delete_candidates(db, old_event_ids)
                deleted_reveal_points = _delete_reveal_points(db, old_event_ids)
            deleted_events = int(
                db.execute(
                    delete(StoryEvent).where(StoryEvent.series_key == cleaned_series_key)
                ).rowcount
                or 0
            )

            new_event_by_id: dict[str, StoryEvent] = {}
            for event, episode, ep_id, _ in event_rows:
                row = _event_row(
                    event=event,
                    episode=episode,
                    series_key=cleaned_series_key,
                    workbook=workbook,
                    ep_id=ep_id,
                )
                db_event = StoryEvent(**row)
                db.add(db_event)
                new_event_by_id[event.event_id] = db_event
            db.flush()

            for candidate in candidate_rows:
                db.add(StoryEventTimeCandidate(**candidate))
            for reveal_point in reveal_point_rows:
                db.add(StoryEventRevealPoint(**reveal_point))
            db.flush()

            preserved_links, nulled_links = _restore_human_review_links(
                db,
                links=human_review_links,
                new_event_ids=set(new_event_by_id),
            )
            _restore_sample_links(
                db,
                links=sample_links,
                new_event_by_id=new_event_by_id,
            )

            imported_events = _count_events(db, cleaned_series_key)
            imported_candidates = _count_candidates(db, list(new_event_by_id))
            imported_reveal_points = _count_reveal_points(db, list(new_event_by_id))
            if imported_events != len(workbook.events):
                raise RuntimeError(
                    f"Event count mismatch after rebuild: {imported_events} "
                    f"!= {len(workbook.events)}"
                )
            if imported_candidates != len(workbook.stages):
                raise RuntimeError(
                    f"Candidate count mismatch after rebuild: {imported_candidates} "
                    f"!= {len(workbook.stages)}"
                )
            if imported_reveal_points != len(reveal_point_rows):
                raise RuntimeError(
                    f"Reveal-point count mismatch after rebuild: {imported_reveal_points} "
                    f"!= {len(reveal_point_rows)}"
                )
            db.commit()
        except Exception:
            db.rollback()
            raise

        actual_events = _count_by_episode(
            db.scalars(
                select(StoryEvent).where(StoryEvent.series_key == cleaned_series_key)
            ).all()
        )
        actual_candidates = _count_candidates_by_episode(
            db,
            series_key=cleaned_series_key,
        )
        return planned.model_copy(
            update={
                "deleted_events": deleted_events,
                "deleted_candidates": deleted_candidates,
                "deleted_reveal_points": deleted_reveal_points,
                "imported_events": imported_events,
                "imported_candidates": imported_candidates,
                "imported_reveal_points": imported_reveal_points,
                "events_by_episode_after": actual_events,
                "candidates_by_episode_after": actual_candidates,
                "human_review_links_preserved": preserved_links,
                "human_review_links_nulled": nulled_links,
                "dry_run": False,
                "applied": True,
            }
        )

    def _load_episodes(
        self,
        db: Session,
        series_key: str,
        workbook: V5Workbook,
    ) -> dict[int, StoryEpisode]:
        expected = sorted({event.episode_no for event in workbook.events})
        episodes: dict[int, StoryEpisode] = {}
        for ep_no in expected:
            episode = self._repository.get_episode(db, series_key=series_key, ep_no=ep_no)
            if episode is None:
                raise WorkbookFormatError(
                    f"Story episode {ep_no} not found for {series_key}."
                )
            episodes[ep_no] = episode
        return episodes

    def _load_verified_mappings(
        self,
        db: Session,
        series_key: str,
        workbook: V5Workbook,
        *,
        expected_ep_ids: dict[int, str] | None,
    ) -> dict[int, EpisodeMapping]:
        expected = sorted({event.episode_no for event in workbook.events})
        mappings: dict[int, EpisodeMapping] = {}
        for ep_no in expected:
            mapping = self._repository.get_verified_mapping(
                db, series_key=series_key, ep_no=ep_no
            )
            if mapping is None or not mapping.ep_id:
                raise WorkbookFormatError(
                    f"A verified episode mapping with ep_id is required for episode {ep_no}."
                )
            if expected_ep_ids is not None:
                expected_id = expected_ep_ids.get(ep_no)
                if expected_id is not None and mapping.ep_id != expected_id:
                    raise WorkbookFormatError(
                        f"Verified mapping ep_id for episode {ep_no} is {mapping.ep_id}, "
                        f"expected {expected_id}."
                    )
            mappings[ep_no] = mapping
        return mappings


def _parse_stage_record(record: dict[str, str]) -> V5Stage:
    event_id = _required_text(record, "event_id")
    event_match = V5_EVENT_ID_RE.match(event_id)
    if event_match is None:
        raise WorkbookFormatError(f"Invalid event_id: {event_id!r}")
    episode_no = _parse_int(record.get("episode"), field=f"{event_id}.episode", minimum=1)
    if episode_no > 10:
        raise WorkbookFormatError(f"{event_id}.episode must be between 1 and 10.")
    if int(event_match.group("ep")) != episode_no:
        raise WorkbookFormatError(
            f"{event_id} event-id episode prefix does not match episode {episode_no}."
        )

    stage_id = _required_text(record, "stage_id")
    stage_match = V5_STAGE_ID_RE.match(stage_id)
    if stage_match is None or stage_match.group("event") != event_id:
        raise WorkbookFormatError(f"Invalid stage_id {stage_id!r} for event {event_id}.")
    stage_no = _parse_int(record.get("stage_no"), field=f"{stage_id}.stage_no", minimum=1)
    if int(stage_match.group("no")) != stage_no:
        raise WorkbookFormatError(
            f"{stage_id} suffix does not match stage_no {stage_no}."
        )

    stage_type = _required_text(record, "stage_type")
    if stage_type not in V5_STAGE_TYPES:
        raise WorkbookFormatError(f"{stage_id}.stage_type is invalid: {stage_type!r}")
    trigger_suggestion = record.get("trigger_suggestion", "").strip()
    if trigger_suggestion not in V5_TRIGGER_SUGGESTIONS:
        raise WorkbookFormatError(
            f"{stage_id}.trigger_suggestion is invalid: {trigger_suggestion!r}"
        )
    confidence = _required_text(record, "confidence")
    if confidence not in _CONFIDENCE_SCORES:
        raise WorkbookFormatError(f"{stage_id}.confidence is invalid: {confidence!r}")

    trigger_point = _required_text(record, "trigger_point")
    trigger_sec = _parse_int(record.get("trigger_sec"), field=f"{stage_id}.trigger_sec", minimum=0)
    _require_time_match(trigger_point, trigger_sec, field=f"{stage_id}.trigger_point")

    window_start = _required_text(record, "window_start")
    window_end = _required_text(record, "window_end")
    window_start_sec = _parse_int(
        record.get("window_start_sec"), field=f"{stage_id}.window_start_sec", minimum=0
    )
    window_end_sec = _parse_int(
        record.get("window_end_sec"), field=f"{stage_id}.window_end_sec", minimum=0
    )
    raw_window_start_sec: int | None = None
    time_correction: dict[str, Any] | None = None
    correction = V5_TIME_CORRECTIONS.get(stage_id)
    if correction is not None:
        if window_start != correction["raw_value"] or window_start_sec != correction["raw_sec"]:
            raise WorkbookFormatError(
                f"{stage_id} time correction no longer matches the workbook: "
                f"window_start={window_start!r}, window_start_sec={window_start_sec}."
            )
        raw_window_start_sec = window_start_sec
        window_start_sec = int(correction["effective_sec"])
        time_correction = {**correction, "stage_id": stage_id}

    _require_time_match(window_start, window_start_sec, field=f"{stage_id}.window_start")
    _require_time_match(window_end, window_end_sec, field=f"{stage_id}.window_end")
    if window_end_sec <= window_start_sec:
        raise WorkbookFormatError(
            f"{stage_id} window_end_sec must be greater than window_start_sec."
        )
    if not window_start_sec <= trigger_sec <= window_end_sec:
        raise WorkbookFormatError(
            f"{stage_id} trigger_sec {trigger_sec} is outside "
            f"[{window_start_sec}, {window_end_sec}]."
        )

    return V5Stage(
        event_id=event_id,
        episode_no=episode_no,
        stage_id=stage_id,
        stage_no=stage_no,
        stage_label=_required_text(record, "stage_label"),
        stage_type=stage_type,
        characters_raw=record.get("人物", "").strip(),
        trigger_point=trigger_point,
        trigger_sec=trigger_sec,
        trigger_line=_required_text(record, "触发点台词"),
        window_start=window_start,
        window_end=window_end,
        window_start_sec=window_start_sec,
        window_end_sec=window_end_sec,
        coverage=_required_text(record, "coverage"),
        evidence=record.get("evidence", "").strip(),
        trigger_suggestion=trigger_suggestion,
        confidence=confidence,
        boundary_note=record.get("boundary_note", "").strip(),
        event_description=_required_text(record, "event_description"),
        raw=dict(record),
        raw_window_start_sec=raw_window_start_sec,
        time_correction=time_correction,
    )


def _validate_stages(stages: tuple[V5Stage, ...]) -> None:
    seen_stage_ids: set[str] = set()
    grouped: dict[str, list[V5Stage]] = {}
    for stage in stages:
        if stage.stage_id in seen_stage_ids:
            raise WorkbookFormatError(f"Duplicate stage_id: {stage.stage_id}")
        seen_stage_ids.add(stage.stage_id)
        grouped.setdefault(stage.event_id, []).append(stage)

    for event_id, event_stages in grouped.items():
        episodes = {stage.episode_no for stage in event_stages}
        if len(episodes) != 1:
            raise WorkbookFormatError(f"Event {event_id} spans multiple episodes: {episodes}")
        descriptions = {stage.event_description for stage in event_stages}
        if len(descriptions) != 1:
            raise WorkbookFormatError(f"Event {event_id} has inconsistent event_description.")
        numbers = sorted(stage.stage_no for stage in event_stages)
        if numbers != list(range(1, len(numbers) + 1)):
            raise WorkbookFormatError(
                f"Event {event_id} stage_no is not a 1..n sequence: {numbers}"
            )


def _build_event(*, event_id: str, stages: list[V5Stage]) -> V5Event:
    if event_id not in EVENT_SPOILER_TYPES:
        raise WorkbookFormatError(
            f"No spoiler_type mapping for event {event_id}; refusing to guess a default."
        )
    spoiler_type, rationale = EVENT_SPOILER_TYPES[event_id]
    ordered_stages = tuple(sorted(stages, key=lambda stage: stage.stage_no))
    main_stages = [stage for stage in ordered_stages if stage.stage_type == "主揭晓"]
    representative = main_stages[0] if main_stages else ordered_stages[0]
    confidence = representative.confidence
    confidence_score = _CONFIDENCE_SCORES[confidence]
    characters = _union_characters(ordered_stages)
    boundary_notes = tuple(
        note for note in _ordered_unique(stage.boundary_note for stage in ordered_stages) if note
    )
    cross_note = _cross_episode_note(event_id, boundary_notes)
    reveal_points = tuple(CROSS_EPISODE_REVEAL_POINTS.get(event_id, ()))
    _validate_reveal_points(event_id, reveal_points)
    return V5Event(
        event_id=event_id,
        episode_no=ordered_stages[0].episode_no,
        event_description=ordered_stages[0].event_description,
        stages=ordered_stages,
        characters=characters,
        boundary_notes=boundary_notes,
        confidence=confidence,
        confidence_score=confidence_score,
        confidence_basis={
            "strategy": "first_main_reveal_stage_else_first_stage",
            "stage_id": representative.stage_id,
            "stage_confidence": representative.confidence,
            "confidence_by_stage": {
                stage.stage_id: stage.confidence for stage in ordered_stages
            },
        },
        spoiler_type=spoiler_type,
        spoiler_type_rationale=rationale,
        cross_episode_note=cross_note,
        reveal_points=reveal_points,
    )


def _event_row(
    *,
    event: V5Event,
    episode: StoryEpisode,
    series_key: str,
    workbook: V5Workbook,
    ep_id: str,
) -> dict[str, Any]:
    provenance = {
        "source": MANUAL_EXTRACTION_SOURCE,
        "source_kind": V5_SOURCE_KIND,
        "source_file_name": workbook.file_name,
        "source_file_sha256": workbook.file_sha256,
        "workbook_sheets": list(workbook.sheet_names),
        "workbook_notes": workbook.notes,
        "import_version": V5_IMPORT_VERSION,
        "verified_ep_id": ep_id,
        "original_event_id": event.event_id,
        "episode": event.episode_no,
        "event_description": event.event_description,
        "stage_count": len(event.stages),
        "stages": [_stage_provenance(stage) for stage in event.stages],
        "confidence": event.confidence,
        "confidence_score": event.confidence_score,
        "confidence_basis": event.confidence_basis,
        "characters": list(event.characters),
        "boundary_notes": list(event.boundary_notes),
        "cross_episode_note": event.cross_episode_note,
        "reveal_point_specs": list(event.reveal_points),
        "time_corrections": [
            stage.time_correction for stage in event.stages if stage.time_correction
        ],
        "spoiler_type": event.spoiler_type,
        "spoiler_type_source": "v5_rule_based_classification",
        "spoiler_type_status": "needs_review",
        "spoiler_type_rationale": event.spoiler_type_rationale,
        "review_status": "draft",
        "time_status": "unverified",
    }
    return {
        "event_id": event.event_id,
        "story_episode_id": episode.id,
        "series_key": series_key,
        "ep_no": episode.ep_no,
        "event_index": _event_index(event.event_id),
        "event_description": event.event_description,
        "characters": list(event.characters),
        "keywords": _keywords(event=event, workbook=workbook),
        "spoiler_type": event.spoiler_type,
        "raw_evidence": json.dumps(provenance, ensure_ascii=False, sort_keys=True),
        "extraction_source": MANUAL_EXTRACTION_SOURCE,
        "confidence": event.confidence_score,
        "review_status": "draft",
        "reveal_time_ms": None,
        "reveal_end_ms": None,
        "time_status": "unverified",
        "extraction_note": (
            f"v5 stage workbook; source_file={workbook.file_name}; "
            f"source_sha256={workbook.file_sha256}; original_event_id={event.event_id}; "
            "review_status=draft; time_status=unverified."
        ),
    }


def _build_candidate_rows(
    *,
    workbook: V5Workbook,
    event_rows: list[tuple[V5Event, StoryEpisode, str, dict[str, Any]]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for event, _episode, ep_id, _ in event_rows:
        for stage in event.stages:
            rows.append(_candidate_row(stage=stage, workbook=workbook, ep_id=ep_id))
    return rows


def _candidate_row(
    *,
    stage: V5Stage,
    workbook: V5Workbook,
    ep_id: str,
) -> dict[str, Any]:
    characters = _split_characters(stage.characters_raw)
    candidate_id = _candidate_id(
        file_sha256=workbook.file_sha256,
        stage=stage,
    )
    excerpt_parts = [
        stage.stage_label,
        stage.trigger_line,
        stage.coverage,
        stage.evidence,
    ]
    return {
        "candidate_id": candidate_id,
        "event_id": stage.event_id,
        "subtitle_id": f"manual:{stage.stage_id}",
        "ep_id": ep_id,
        "candidate_start_time_ms": stage.window_start_sec * 1000,
        "candidate_end_time_ms": stage.window_end_sec * 1000,
        "evidence_excerpt": " | ".join(part for part in excerpt_parts if part),
        "match_method": V5_MATCH_METHOD,
        "score": _CONFIDENCE_SCORES[stage.confidence],
        "review_status": "candidate",
        "stage_id": stage.stage_id,
        "stage_no": stage.stage_no,
        "stage_type": stage.stage_type,
        "stage_label": stage.stage_label,
        "trigger_time_ms": stage.trigger_sec * 1000,
        "trigger_line": stage.trigger_line,
        "trigger_suggestion": stage.trigger_suggestion or None,
        # Keep a genuinely empty Excel cell empty instead of inventing "[]".
        "characters_json": json.dumps(characters, ensure_ascii=False) if characters else None,
    }


def _build_reveal_point_rows(*, workbook: V5Workbook) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    event_by_id = {event.event_id: event for event in workbook.events}
    for event_id, specs in CROSS_EPISODE_REVEAL_POINTS.items():
        event = event_by_id.get(event_id)
        if event is None:
            raise WorkbookFormatError(
                f"Cross-episode reveal points reference unknown event {event_id}."
            )
        for spec in specs:
            rows.append(
                {
                    "event_id": event_id,
                    "level": spec["level"],
                    "ep_no": spec["ep_no"],
                    "trigger_time_ms": spec.get("trigger_time_ms"),
                    "window_start_ms": spec.get("window_start_ms"),
                    "window_end_ms": spec.get("window_end_ms"),
                    "kind": spec.get("kind"),
                    "basis": spec.get("basis"),
                    "status": "needs_review",
                    "source_stage_id": spec.get("source_stage_id"),
                    "raw_evidence_json": json.dumps(
                        {
                            "source": "v5_cross_episode_boundary_note",
                            "source_file_name": workbook.file_name,
                            "source_file_sha256": workbook.file_sha256,
                            "event_id": event_id,
                            "episode": event.episode_no,
                            "spec": spec,
                            "note": event.cross_episode_note,
                            "status": "needs_review",
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                }
            )
    return rows


def _stage_provenance(stage: V5Stage) -> dict[str, Any]:
    return {
        "raw": stage.raw,
        "event_id": stage.event_id,
        "episode": stage.episode_no,
        "stage_id": stage.stage_id,
        "stage_no": stage.stage_no,
        "stage_label": stage.stage_label,
        "stage_type": stage.stage_type,
        "characters": _split_characters(stage.characters_raw),
        "characters_raw": stage.characters_raw,
        "trigger_point": stage.trigger_point,
        "trigger_sec": stage.trigger_sec,
        "trigger_time_ms": stage.trigger_sec * 1000,
        "trigger_line": stage.trigger_line,
        "window_start": stage.window_start,
        "window_end": stage.window_end,
        "effective_window_start_sec": stage.window_start_sec,
        "effective_window_start_ms": stage.window_start_sec * 1000,
        "effective_window_end_sec": stage.window_end_sec,
        "effective_window_end_ms": stage.window_end_sec * 1000,
        "raw_window_start_sec": stage.raw_window_start_sec
        if stage.raw_window_start_sec is not None
        else stage.window_start_sec,
        "time_correction": stage.time_correction,
        "coverage": stage.coverage,
        "evidence": stage.evidence,
        "trigger_suggestion": stage.trigger_suggestion,
        "confidence": stage.confidence,
        "boundary_note": stage.boundary_note,
        "event_description": stage.event_description,
    }


def _candidate_id(*, file_sha256: str, stage: V5Stage) -> str:
    identity = {
        "source_file_sha256": file_sha256,
        "stage_id": stage.stage_id,
        "window_start_sec": stage.window_start_sec,
        "window_end_sec": stage.window_end_sec,
        "trigger_sec": stage.trigger_sec,
    }
    return hashlib.sha256(_canonical_json(identity).encode("utf-8")).hexdigest()[:32]


def _validate_reveal_points(event_id: str, specs: tuple[dict[str, Any], ...]) -> None:
    levels: set[int] = set()
    for spec in specs:
        level = int(spec["level"])
        if level in levels:
            raise WorkbookFormatError(f"Duplicate reveal level {level} for {event_id}.")
        levels.add(level)
        if int(spec["ep_no"]) < 1:
            raise WorkbookFormatError(f"Reveal point {event_id} level {level} has invalid ep_no.")
        trigger = spec.get("trigger_time_ms")
        start = spec.get("window_start_ms")
        end = spec.get("window_end_ms")
        if start is not None and end is not None and end < start:
            raise WorkbookFormatError(f"Reveal point {event_id} level {level} has invalid window.")
        if trigger is not None:
            if start is not None and trigger < start:
                raise WorkbookFormatError(
                    f"Reveal point {event_id} level {level} trigger is before window."
                )
            if end is not None and trigger > end:
                raise WorkbookFormatError(
                    f"Reveal point {event_id} level {level} trigger is after window."
                )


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


def _require_time_match(value: str, seconds: int, *, field: str) -> None:
    if _time_to_seconds(value) != seconds:
        raise WorkbookFormatError(
            f"{field} time {value!r} does not match seconds {seconds}."
        )


def _split_characters(raw: str) -> list[str]:
    if not raw:
        return []
    parts = re.split(r"[、,，;；/]+", raw)
    return _ordered_unique(part.strip() for part in parts if part.strip())


def _union_characters(stages: tuple[V5Stage, ...]) -> tuple[str, ...]:
    values: list[str] = []
    for stage in stages:
        values.extend(_split_characters(stage.characters_raw))
    return tuple(_ordered_unique(values))


def _ordered_unique(values: Any) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _cross_episode_note(event_id: str, notes: tuple[str, ...]) -> str | None:
    if event_id in CROSS_EPISODE_REVEAL_POINTS:
        return "；".join(notes) if notes else None
    return None


def _event_index(event_id: str) -> int:
    match = V5_EVENT_ID_RE.match(event_id)
    if match is None:
        return 0
    return int(match.group("index"))


def _keywords(*, event: V5Event, workbook: V5Workbook) -> list[str]:
    stage_types = _ordered_unique(stage.stage_type for stage in event.stages)
    return [
        MANUAL_EXTRACTION_SOURCE,
        f"source_file:{workbook.file_name}",
        f"source_sha256:{workbook.file_sha256}",
        f"original_event_id:{event.event_id}",
        f"import_version:{V5_IMPORT_VERSION}",
        f"confidence:{event.confidence}",
        *[f"stage_type:{value}" for value in stage_types],
    ]


def _collect_time_corrections(workbook: V5Workbook) -> list[dict[str, object]]:
    return [
        dict(stage.time_correction)
        for stage in workbook.stages
        if stage.time_correction is not None
    ]


def _count_events(db: Session, series_key: str) -> int:
    return int(
        db.scalar(
            select(func.count(StoryEvent.id)).where(StoryEvent.series_key == series_key)
        )
        or 0
    )


def _count_candidates(db: Session, event_ids: list[str]) -> int:
    if not event_ids:
        return 0
    return int(
        db.scalar(
            select(func.count(StoryEventTimeCandidate.id)).where(
                StoryEventTimeCandidate.event_id.in_(event_ids)
            )
        )
        or 0
    )


def _count_reveal_points(db: Session, event_ids: list[str]) -> int:
    if not event_ids:
        return 0
    # The table is created by the additive migration; a dry run may execute
    # against a database that has not been migrated yet.
    if StoryEventRevealPoint.__tablename__ not in set(
        inspect(db.get_bind()).get_table_names()
    ):
        return 0
    return int(
        db.scalar(
            select(func.count(StoryEventRevealPoint.id)).where(
                StoryEventRevealPoint.event_id.in_(event_ids)
            )
        )
        or 0
    )


def _delete_candidates(db: Session, event_ids: list[str]) -> int:
    return int(
        db.execute(
            delete(StoryEventTimeCandidate).where(
                StoryEventTimeCandidate.event_id.in_(event_ids)
            )
        ).rowcount
        or 0
    )


def _delete_reveal_points(db: Session, event_ids: list[str]) -> int:
    return int(
        db.execute(
            delete(StoryEventRevealPoint).where(
                StoryEventRevealPoint.event_id.in_(event_ids)
            )
        ).rowcount
        or 0
    )


def _capture_human_review_links(
    db: Session, event_ids: list[str]
) -> list[tuple[int, str]]:
    if not event_ids:
        return []
    rows = db.execute(
        select(DanmakuHumanReview.id, DanmakuHumanReview.matched_event_id).where(
            DanmakuHumanReview.matched_event_id.in_(event_ids)
        )
    )
    return [(row.id, row.matched_event_id) for row in rows if row.matched_event_id]


def _capture_sample_links(
    db: Session, old_event_db_ids: dict[str, int]
) -> list[tuple[int, str]]:
    if not old_event_db_ids:
        return []
    id_to_event = {db_id: event_id for event_id, db_id in old_event_db_ids.items()}
    rows = db.execute(
        select(DanmakuSample.id, DanmakuSample.matched_event_id).where(
            DanmakuSample.matched_event_id.in_(list(id_to_event))
        )
    )
    return [(row.id, id_to_event[row.matched_event_id]) for row in rows]


def _restore_human_review_links(
    db: Session,
    *,
    links: list[tuple[int, str]],
    new_event_ids: set[str],
) -> tuple[int, int]:
    preserved = 0
    nulled = 0
    for review_id, event_id in links:
        if event_id in new_event_ids:
            db.execute(
                update(DanmakuHumanReview)
                .where(DanmakuHumanReview.id == review_id)
                .values(matched_event_id=event_id)
            )
            preserved += 1
        else:
            db.execute(
                update(DanmakuHumanReview)
                .where(DanmakuHumanReview.id == review_id)
                .values(matched_event_id=None)
            )
            nulled += 1
    return preserved, nulled


def _restore_sample_links(
    db: Session,
    *,
    links: list[tuple[int, str]],
    new_event_by_id: dict[str, StoryEvent],
) -> None:
    for sample_id, event_id in links:
        new_event = new_event_by_id.get(event_id)
        if new_event is None:
            continue
        db.execute(
            update(DanmakuSample)
            .where(DanmakuSample.id == sample_id)
            .values(matched_event_id=new_event.id)
        )


def _count_by_episode(events: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for event in events:
        episode_no = getattr(event, "episode_no", None)
        if episode_no is None:
            episode_no = event.ep_no
        key = str(episode_no)
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: int(item[0])))


def _count_stages_by_episode(stages: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for stage in stages:
        key = str(stage.episode_no)
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: int(item[0])))


def _count_candidates_by_episode(db: Session, *, series_key: str) -> dict[str, int]:
    rows = db.execute(
        select(StoryEvent.ep_no, func.count(StoryEventTimeCandidate.id))
        .join(
            StoryEventTimeCandidate,
            StoryEventTimeCandidate.event_id == StoryEvent.event_id,
        )
        .where(StoryEvent.series_key == series_key)
        .group_by(StoryEvent.ep_no)
        .order_by(StoryEvent.ep_no)
    )
    return {str(ep_no): int(count) for ep_no, count in rows}
