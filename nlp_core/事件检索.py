"""Rank Unnatural plot events for a Chinese comment using BGE and FAISS."""

import argparse
import json
from pathlib import Path

import faiss
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


if __package__:
    from .事件表读取 import PROJECT, load_events
else:
    from 事件表读取 import PROJECT, load_events
MODEL = PROJECT / ".models" / "bge-small-zh-v1.5"
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："


class EventRetriever:
    def __init__(self, csv_file=PROJECT / "episode_events.csv", model_dir=MODEL):
        self.events = load_events(csv_file)
        self.tokenizer = Tokenizer.from_file(str(Path(model_dir) / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        self.session = ort.InferenceSession(str(Path(model_dir) / "model.onnx"),
                                            providers=["CPUExecutionProvider"])
        vectors = self.encode([event["event_description"] for event in self.events])
        self.index = faiss.IndexFlatIP(vectors.shape[1])
        self.index.add(vectors)

    def encode(self, texts):
        tokens = self.tokenizer.encode_batch(texts)
        fields = {"input_ids": "ids", "attention_mask": "attention_mask",
                  "token_type_ids": "type_ids"}
        inputs = {
            item.name: np.asarray([getattr(t, fields[item.name]) for t in tokens],
                                  dtype=np.int64)
            for item in self.session.get_inputs()
        }
        hidden = self.session.run(["last_hidden_state"], inputs)[0]
        vectors = np.ascontiguousarray(hidden[:, 0, :], dtype=np.float32)
        faiss.normalize_L2(vectors)
        return vectors

    def search(self, comment, top_k=3):
        if not comment.strip() or top_k < 1:
            raise ValueError("请输入非空文本，并使用正整数 top_k")
        query = self.encode([QUERY_PREFIX + comment.strip()])
        scores, indices = self.index.search(query, min(top_k, len(self.events)))
        return [{**self.events[i], "score": round(float(score), 4)}
                for i, score in zip(indices[0], scores[0])]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("comment")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()
    print(json.dumps(EventRetriever().search(args.comment, args.top_k),
                     ensure_ascii=False, indent=2))
