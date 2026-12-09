"""进度感知的剧透检测器（C 线落地版）。

它把「弹幕文本」和「观众看到哪儿」两件事合起来判断：

    1. 用字符级 TF-IDF 把这条文本匹配到事件库里的某个剧情阶段；
    2. 查这个阶段在第几集第几秒揭晓（stage_type=延续 的阶段跟随本事件最早触发点）；
    3. 如果揭晓时刻比观众当前进度还靠后 —— 这条是剧透，要遮。

和 app/ml 里的文本分类器本质不同：那个只看文本像不像剧透，与进度无关；
这个不需要训练，判断完全由事件库和进度决定。

对接口的语义约定（扩展端据此决定遮不遮）：
    spoiler_time_ms = 本视频时间轴上「从第几毫秒起可以放开」
        同集未揭晓  -> 该阶段揭晓的秒数 * 1000
        后续集才揭晓 -> NEVER_UNMASK_MS（本视频内永远不会放开）
        已揭晓      -> is_spoiler=false，不涉及
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

NEVER_UNMASK_MS = 10_000_000_000  # 约 277 小时，远大于任何视频时长
STAGE_FILE_NAME = "episode_events_stage.csv"


@dataclass(frozen=True)
class Stage:
    stage_id: str
    event_id: str
    stage_label: str
    stage_type: str
    episode: int
    trigger_sec: int
    unlock_sec: int


@dataclass(frozen=True)
class StageVerdict:
    is_spoiler: bool
    spoiler_time_ms: int | None
    confidence: float
    reason: str


def _resolve_stage_file(configured: str) -> Path:
    """依次尝试：配置路径（相对 backend 工作目录）→ 向上若干层的同名文件。"""
    candidate = Path(configured).expanduser()
    if candidate.is_file():
        return candidate
    for base in [Path.cwd(), *Path.cwd().parents]:
        found = base / configured
        if found.is_file():
            return found
        found = base / STAGE_FILE_NAME
        if found.is_file():
            return found
    raise FileNotFoundError(f"找不到阶段表：{configured}")


def load_stages(csv_file: Path) -> list[Stage]:
    rows: list[dict] = []
    with csv_file.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            rows.append(row)
    if not rows:
        raise ValueError("阶段表为空")

    # 每个事件最早的触发点：stage_type=延续 的阶段跟随它，避免提前放开。
    earliest: dict[str, int] = {}
    for row in rows:
        trigger = int(float(row["trigger_sec"]))
        event_id = row["event_id"]
        earliest[event_id] = min(earliest.get(event_id, trigger), trigger)

    stages: list[Stage] = []
    for row in rows:
        trigger = int(float(row["trigger_sec"]))
        event_id = row["event_id"]
        unlock = earliest[event_id] if row["stage_type"] == "延续" else trigger
        stages.append(Stage(
            stage_id=row["stage_id"],
            event_id=event_id,
            stage_label=row["stage_label"],
            stage_type=row["stage_type"],
            episode=int(row["episode"]),
            trigger_sec=trigger,
            unlock_sec=unlock,
        ))
    return stages


class ProgressDetector:
    """文本 → 剧情阶段 → 与观众进度比较。"""

    def __init__(
        self,
        stage_table_path: str = "../../episode_events_stage.csv",
        min_similarity: float = 0.15,
        cosine_threshold: float | None = None,
    ) -> None:
        from sklearn.feature_extraction.text import TfidfVectorizer

        self.stage_file = _resolve_stage_file(stage_table_path)
        self.stages = load_stages(self.stage_file)
        self.min_similarity = (
            min_similarity if cosine_threshold is None else cosine_threshold
        )
        self.vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(1, 3))
        self.matrix = self.vectorizer.fit_transform(
            [self._stage_text(stage) for stage in self.stages]
        )

    @staticmethod
    def _stage_text(stage: Stage) -> str:
        """阶段名 + 事件描述一起入索引，短弹幕更容易命中关键词。"""
        return stage.stage_label

    def match(self, text: str) -> tuple[Stage, float]:
        from sklearn.metrics.pairwise import cosine_similarity

        vector = self.vectorizer.transform([text])
        sims = cosine_similarity(vector, self.matrix)[0]
        best = int(sims.argmax())
        return self.stages[best], float(sims[best])

    def detect(
        self,
        text: str,
        episode_no: int | None,
        video_time_ms: int | None,
    ) -> StageVerdict:
        stage, similarity = self.match(text)
        if similarity < self.min_similarity:
            return StageVerdict(
                is_spoiler=False,
                spoiler_time_ms=None,
                confidence=round(similarity, 4),
                reason=f"no_stage_match(sim={similarity:.3f},best={stage.stage_id})",
            )

        if episode_no is None:
            # 只知道集号缺失时不猜：宁可漏判，也不误遮。
            return StageVerdict(
                is_spoiler=False,
                spoiler_time_ms=None,
                confidence=round(similarity, 4),
                reason=f"missing_episode(stage={stage.stage_id})",
            )

        reveal_ms = stage.unlock_sec * 1000
        position_sec = (video_time_ms or 0) // 1000

        if stage.episode > episode_no:
            return StageVerdict(
                is_spoiler=True,
                spoiler_time_ms=NEVER_UNMASK_MS,
                confidence=round(similarity, 4),
                reason=f"cross_episode(stage={stage.stage_id},reveal_ep={stage.episode})",
            )
        if stage.episode < episode_no or stage.unlock_sec <= position_sec:
            return StageVerdict(
                is_spoiler=False,
                spoiler_time_ms=None,
                confidence=round(similarity, 4),
                reason=f"already_revealed(stage={stage.stage_id},unlock={stage.unlock_sec}s)",
            )
        return StageVerdict(
            is_spoiler=True,
            spoiler_time_ms=reveal_ms,
            confidence=round(similarity, 4),
            reason=f"ahead_in_episode(stage={stage.stage_id},unlock={stage.unlock_sec}s)",
        )