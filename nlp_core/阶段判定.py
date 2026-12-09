"""秒级进度判定：把「揭晓集 > 已看完集」推广到「（集, 秒）>（已看完集, 已看到秒）」。

旧规则只能判断整集：第 9 集没看完就全遮、看完就全放开。
新规则用 episode_events_stage.csv 的 trigger_sec，判断到「第 9 集第 34 分 36 秒」。

术语：
  trigger_sec   该阶段被观众看到的那一刻（集内秒数）
  unlock_sec    该阶段最早可以放开的秒数；stage_type=延续 的阶段跟随所属事件最早的触发点
  position_second  观众当前看到本集的第几秒；None 表示这一集已经看完
"""

import csv
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
STAGE_FILE = PROJECT / "episode_events_stage.csv"


def load_stages(csv_file=STAGE_FILE):
    stages = []
    with open(csv_file, encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            stages.append({
                "event_id": row["event_id"],
                "stage_id": row["stage_id"],
                "stage_no": int(row["stage_no"]),
                "stage_label": row["stage_label"],
                "stage_type": row["stage_type"],
                "episode": int(row["episode"]),
                "trigger_sec": int(float(row["trigger_sec"])),
                "window_start_sec": int(float(row["window_start_sec"])),
                "window_end_sec": int(float(row["window_end_sec"])),
                "event_description": row["event_description"],
                "reveal_episode": int(row["reveal_episode"]),
            })
    if not stages:
        raise ValueError("阶段表为空")
    return stages


def _same_event(stages, event_id):
    return [stage for stage in stages if stage["event_id"] == event_id]


def unlock_sec(stage, stages):
    """该阶段最早可放开的集内秒数。"""
    if stage["stage_type"] == "延续":
        return min(item["trigger_sec"] for item in _same_event(stages, stage["event_id"]))
    return stage["trigger_sec"]


def event_unlock_sec(event_id, stages):
    """只知道事件、不知道具体阶段时的解锁秒数。

    取该事件最后一个阶段的触发点：宁可多遮一会儿，也不提前放开。
    """
    return max(item["trigger_sec"] for item in _same_event(stages, event_id))


def should_mask(episode, sec, completed_episode, position_second=None):
    """判断 (episode, sec) 这一刻的内容，对当前观众是否还需要遮盖。"""
    if episode > completed_episode:
        return True
    if episode < completed_episode:
        return False
    if position_second is None:
        return False
    return sec > position_second


def locate_stages(text, stages, event_ids=None):
    """用阶段名在原文中逐字定位，返回带秒级信息的片段。"""
    spans = []
    for stage in stages:
        if event_ids is not None and stage["event_id"] not in event_ids:
            continue
        quote = stage["stage_label"]
        if not quote:
            continue
        start = text.find(quote)
        while start >= 0:
            end = start + len(quote)
            spans.append({
                "start": start,
                "end": end,
                "quote": quote,
                "event_id": stage["event_id"],
                "stage_id": stage["stage_id"],
                "episode": stage["episode"],
                "trigger_sec": unlock_sec(stage, stages),
                "reveal_episode": stage["reveal_episode"],
            })
            start = text.find(quote, end)
    return spans


def event_span(text, event_description, event_id, stages):
    """原文逐字引用事件描述时，给一个事件级的片段（取该事件最晚的触发点）。"""
    start = text.find(event_description)
    if start < 0:
        return None
    same = _same_event(stages, event_id)
    return {
        "start": start,
        "end": start + len(event_description),
        "quote": event_description,
        "event_id": event_id,
        "episode": same[0]["episode"],
        "trigger_sec": event_unlock_sec(event_id, stages),
        "reveal_episode": same[0]["reveal_episode"],
    }


if __name__ == "__main__":
    items = load_stages()
    print(f"阶段 {len(items)} 条，事件 {len({item['event_id'] for item in items})} 个")
    for stage in items[:3]:
        print(stage["stage_id"], stage["episode"], unlock_sec(stage, items), stage["stage_label"][:30])