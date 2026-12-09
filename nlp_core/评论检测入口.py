"""供后端调用的评论检测入口。

completed_episode 为已完整看完的最后一集；
position_second 为当前正在看的这一集已看到第几秒，省略表示整集已看完（集级判定）。
"""
from functools import lru_cache

from . import system1, system2
from .system3.按进度遮盖 import locate_exact, mask_review
from .system3.模型定位事件片段 import locate_with_model
from .事件检索 import EventRetriever
from .事件表读取 import load_events
from .阶段判定 import event_span, load_stages, locate_stages


@lru_cache(maxsize=1)
def _retriever():
    return EventRetriever()


@lru_cache(maxsize=1)
def _stages():
    return load_stages()


def _locate_with_stages(text, candidates):
    """秒级定位：先按阶段名逐字匹配，再退到事件描述逐字匹配。"""
    stages = _stages()
    event_ids = {event["event_id"] for event in candidates}
    spans = locate_stages(text, stages, event_ids)
    for event in candidates:
        if event["event_description"] in text:
            span = event_span(text, event["event_description"], event["event_id"], stages)
            if span:
                spans.append(span)
    return spans


def analyze_review(text, completed_episode, system="system3_exact", position_second=None):
    """返回 system、completed_episode、position_second、masked_text 和 hidden_spans。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("请输入非空评论")
    if type(completed_episode) is not int or completed_episode < 0:
        raise ValueError("已看完集数应为非负整数")
    if position_second is not None:
        if type(position_second) is not int or position_second < 0:
            raise ValueError("已看到秒数应为非负整数")
    if system not in ("system1", "system2", "system3", "system3_exact"):
        raise ValueError("未知的检测模式")

    if system == "system1":
        result = system1.analyze(text, completed_episode, load_events())
    elif system == "system2":
        candidates = _retriever().search(text)
        result = system2.analyze(text, completed_episode, candidates)
    else:
        candidates = _retriever().search(text)
        if system == "system3_exact":
            matches = _locate_with_stages(text, candidates)
        else:
            matches = locate_with_model(text, candidates)
        result = mask_review(text, matches, completed_episode, position_second)

    return {"system": system, "completed_episode": completed_episode,
            "position_second": position_second,
            "masked_text": result["masked_text"], "hidden_spans": result["hidden_spans"]}