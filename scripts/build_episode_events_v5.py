"""把人工校对的 v5 事件库（阶段级）转成项目使用的两个 CSV。

输入：非自然死亡_事件库_校验整理版v5.xlsx（阶段总表，161 行阶段 / 53 个事件）
输出：
  1) episode_events_stage.csv  阶段级完整表（161 行，保留全部人工校对字段）
  2) episode_events.csv        事件级兼容表（53 行），供 nlp_core 现有代码直接读取

兼容约定：v5 没有 reveal_episode 列，本脚本按「揭晓集 = 该事件所在集」写入
reveal_episode，使 事件表读取.py / 进度条件判别.py 无需改动即可运行。
阶段级细粒度（trigger_sec）留给后续接入按秒判定使用。

已知人工修正：
  E0904-S5 的 window_start 文本写作 33:02，与同一行的 window_start_sec=2063
  （=34:23）不一致。以秒数为准，把文本改回 34:23。
"""

from __future__ import annotations

import csv
from collections import OrderedDict
from pathlib import Path

import openpyxl

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / "非自然死亡_事件库_校验整理版v5.xlsx"
STAGE_OUT = PROJECT / "episode_events_stage.csv"
EVENT_OUT = PROJECT / "episode_events.csv"

TIME_FIX = {"E0904-S5": {"window_start": "34:23"}}


def load_rows() -> tuple[list[str], list[dict[str, object]]]:
    workbook = openpyxl.load_workbook(SOURCE, read_only=True, data_only=True)
    sheet = workbook["阶段总表"]
    rows = sheet.iter_rows(values_only=True)
    header = [str(cell) for cell in next(rows)]
    records = [
        dict(zip(header, values)) for values in rows if values and values[0]
    ]
    workbook.close()
    return header, records


def write_stage_csv(header: list[str], records: list[dict[str, object]]) -> int:
    columns = header + ["reveal_episode"]
    with STAGE_OUT.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for record in records:
            fix = TIME_FIX.get(str(record["stage_id"]), {})
            row = dict(record)
            row.update(fix)
            row["reveal_episode"] = int(record["episode"])
            writer.writerow(row)
    return len(records)


def write_event_csv(records: list[dict[str, object]]) -> int:
    events: OrderedDict[str, dict[str, object]] = OrderedDict()
    for record in records:
        event_id = str(record["event_id"])
        entry = events.get(event_id)
        if entry is None:
            events[event_id] = {
                "event_id": event_id,
                "episode": int(record["episode"]),
                "reveal_episode": int(record["episode"]),
                "event_description": record["event_description"],
                "stage_count": 1,
                "first_trigger_sec": int(record["trigger_sec"]),
                "characters": record["人物"],
                "note": record["boundary_note"] or "",
            }
        else:
            entry["stage_count"] = int(entry["stage_count"]) + 1

    columns = [
        "event_id",
        "episode",
        "reveal_episode",
        "event_description",
        "stage_count",
        "first_trigger_sec",
        "characters",
        "note",
    ]
    with EVENT_OUT.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for entry in events.values():
            writer.writerow(entry)
    return len(events)


def main() -> int:
    header, records = load_rows()
    stage_count = write_stage_csv(header, records)
    event_count = write_event_csv(records)
    print(f"阶段级 -> {STAGE_OUT.name}: {stage_count} 行")
    print(f"事件级 -> {EVENT_OUT.name}: {event_count} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())