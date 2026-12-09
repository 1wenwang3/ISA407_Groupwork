"""将评论片段关联到检索出的事件。"""
from ..模型调用与片段校验 import PROMPT, request_spans, resolve_spans


def locate_with_model(text, candidates):
    evidence = [{k: e[k] for k in ("event_id", "event_description")} for e in candidates]
    reply = request_spans(PROMPT, {"text": text, "candidates": evidence})
    return resolve_spans(text, candidates, reply)
