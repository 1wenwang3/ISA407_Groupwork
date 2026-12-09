from .模型调用与片段校验 import PROMPT, request_spans, resolve_spans

PROGRESS_PROMPT = PROMPT + """
用户输入中 completed_episode 是已完整看完的最后一集，events 是本次提供的候选事件。
只圈出原文中确实透露了 reveal_episode 大于 completed_episode 的事件事实的片段。
已揭晓的内容和安全评价应保留。多个事件分别判断，没有应遮片段时返回 {"spans":[]}。"""


def classify_spans(text, completed_episode, events):
    if not text.strip() or completed_episode < 0:
        raise ValueError("需要非空评论及非负的已看完集数")
    payload = {"text": text, "completed_episode": completed_episode, "events": events}
    reply = request_spans(PROGRESS_PROMPT, payload)
    return resolve_spans(text, events, reply)
