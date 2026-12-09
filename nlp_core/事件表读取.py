import csv
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def load_events(csv_file=PROJECT / "episode_events.csv"):
    events = []
    with open(csv_file, encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            events.append({
                "event_id": row["event_id"],
                "event_description": row["event_description"],
                "reveal_episode": int(row["reveal_episode"]),
            })
    if not events:
        raise ValueError("事件表为空")
    return events
