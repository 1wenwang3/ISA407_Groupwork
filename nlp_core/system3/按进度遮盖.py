"""根据观看进度遮盖已定位的剧透片段，支持精确定位和模型定位。

进度支持两种粒度：
  集级    只传 completed_episode，看完第 N 集就放开第 N 集的内容
  秒级    同时传 position_second，第 N 集要看到 trigger_sec 那一刻才放开
"""
import argparse
import json

from ..局部遮罩 import render_mask
from ..阶段判定 import load_stages, locate_stages, should_mask

def locate_exact(text, candidates):
    spans = []
    for event in candidates:
        quote = event["event_description"]
        if not quote:
            continue
        start = text.find(quote)
        while start >= 0:
            end = start + len(quote)
            spans.append({"start": start, "end": end, "quote": quote,
                          "event_id": event["event_id"],
                          "reveal_episode": event["reveal_episode"]})
            start = text.find(quote, end)
    return spans


def mask_review(text, spans, completed_episode, position_second=None):
    if completed_episode < 0:
        raise ValueError("已看完集数必须大于或等于 0")
    if position_second is not None and position_second < 0:
        raise ValueError("已看到秒数必须大于或等于 0")
    hidden = []
    for span in spans:
        start, end = span["start"], span["end"]
        if not 0 <= start < end <= len(text) or text[start:end] != span["quote"]:
            raise ValueError("片段位置与原文不一致")
        if "trigger_sec" in span and "episode" in span:
            need_mask = should_mask(span["episode"], span["trigger_sec"],
                                    completed_episode, position_second)
        else:
            need_mask = span["reveal_episode"] > completed_episode
        if need_mask:
            hidden.append(span)
    return render_mask(text, hidden)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text")
    parser.add_argument("--completed", type=int, nargs="+", required=True)
    parser.add_argument("--second", type=int, nargs="*", default=None,
                        help="已看到本集的第几秒；与 --completed 一一对应，省略则按整集处理")
    parser.add_argument("--locator", choices=["exact", "model"], default="exact")
    parser.add_argument("--stage-table", action="store_true",
                        help="用阶段表做秒级定位（匹配 stage_label）")
    args = parser.parse_args()
    if args.second is not None and len(args.second) not in (0, len(args.completed)):
        parser.error("--second 的个数必须与 --completed 相同")

    from ..事件检索 import EventRetriever
    candidates = EventRetriever().search(args.text)

    if args.stage_table:
        stages = load_stages()
        event_ids = {event["event_id"] for event in candidates}
        matches = locate_stages(args.text, stages, event_ids)
        for event in candidates:
            span = None
            if event["event_description"] in args.text:
                from ..阶段判定 import event_span
                span = event_span(args.text, event["event_description"],
                                  event["event_id"], stages)
            if span:
                matches.append(span)
    elif args.locator == "model":
        from .模型定位事件片段 import locate_with_model
        matches = locate_with_model(args.text, candidates)
    else:
        matches = locate_exact(args.text, candidates)

    for index, progress in enumerate(args.completed):
        second = None if not args.second else args.second[index]
        print(json.dumps({"completed_episode": progress,
                          "position_second": second,
                          "located_count": len(matches),
                          **mask_review(args.text, matches, progress, second)},
                         ensure_ascii=False))
