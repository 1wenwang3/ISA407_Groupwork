"""系统一：给定完整事件表，由模型按已看完集数直接定位应遮片段。"""
import argparse
import json

from .事件表读取 import load_events
from .进度条件判别 import classify_spans
from .局部遮罩 import render_mask

def analyze(text, completed_episode, events):
    spans = classify_spans(text, completed_episode, events)
    return {"system": "system1", "completed_episode": completed_episode,
            **render_mask(text, spans)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text")
    parser.add_argument("--completed", nargs="+", type=int, required=True)
    args = parser.parse_args()
    events = load_events()
    for episode in args.completed:
        try:
            result = analyze(args.text, episode, events)
        except (ValueError, KeyError, OSError, TypeError, IndexError) as error:
            parser.exit(1, f"检测未完成：{error}\n")
        print(json.dumps(result, ensure_ascii=False))
