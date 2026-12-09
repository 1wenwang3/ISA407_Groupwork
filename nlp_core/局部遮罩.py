"""将已确定的原文区间渲染成局部遮罩。"""

def render_mask(text, hidden):
    parts = []
    cursor = 0
    for span in sorted(hidden, key=lambda item: (item["start"], item["end"])):
        if span["start"] >= cursor:
            parts.extend([text[cursor:span["start"]], "[剧透已遮盖]"])
        cursor = max(cursor, span["end"])
    parts.append(text[cursor:])
    return {"masked_text": "".join(parts), "hidden_spans": hidden}
