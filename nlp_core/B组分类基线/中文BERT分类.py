"""冻结中文 BERT 的 CLS 特征，在 train 行训练逻辑回归，在 test 行比较两个基线。"""
import argparse
import csv
import json

import numpy as np
import onnxruntime as ort
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, precision_recall_fscore_support
from tokenizers import Tokenizer

from ..事件表读取 import PROJECT
from .关键词分类 import classify, load_characters


class FrozenBert:
    def __init__(self):
        folder = PROJECT / ".models" / "bert-base-chinese"
        self.session = ort.InferenceSession(str(folder / "encoder.onnx"),
                                            providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()

    def encode(self, texts):
        vectors = []
        fields = {"input_ids": "ids", "attention_mask": "attention_mask",
                  "token_type_ids": "type_ids"}
        for offset in range(0, len(texts), 8):
            batch = self.tokenizer.encode_batch(texts[offset:offset + 8])
            inputs = {node.name: np.array([getattr(t, fields[node.name]) for t in batch],
                                         dtype=np.int64)
                      for node in self.session.get_inputs()}
            hidden = self.session.run(None, inputs)[0]
            vectors.append(hidden[:, 0, :].copy())
        return np.concatenate(vectors)


def load_split(path):
    groups = {"train": {}, "test": {}}
    with open(path, encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"text", "label", "split"} <= set(reader.fieldnames or []):
            raise ValueError("CSV 需要 text、label、split 三列")
        for line, row in enumerate(reader, 2):
            text = (row["text"] or "").strip()
            split, label = row["split"], row["label"]
            if not text or split not in groups or label not in {"0", "1"}:
                raise ValueError(f"第 {line} 行的原文、标签或集合无效")
            if text in groups[split]:
                raise ValueError(f"第 {line} 行原文重复")
            groups[split][text] = int(label)
    train, test = groups["train"], groups["test"]
    if train.keys() & test.keys():
        raise ValueError("训练集和测试集包含相同原文")
    if set(train.values()) != {0, 1} or not test:
        raise ValueError("训练集需要两类标签，测试集至少需要一条原文")
    return train, test


def metrics(gold, predictions):
    p, r, f1, _ = precision_recall_fscore_support(
        gold, predictions, average="binary", zero_division=0)
    return {"precision": p, "recall": r, "f1": f1,
            "confusion_matrix_TN_FP_FN_TP": confusion_matrix(
                gold, predictions, labels=[0, 1]).ravel().tolist()}


def compare(path):
    train, test = load_split(path)
    encoder = FrozenBert()
    head = LogisticRegression(max_iter=1000)
    head.fit(encoder.encode(list(train)), list(train.values()))
    predicted = head.predict(encoder.encode(list(test)))
    roles = load_characters()
    keyword = [classify(t, roles)["prediction"] for t in test]
    gold = list(test.values())
    return {"train_count": len(train), "test_count": len(test),
            "bert": metrics(gold, predicted), "keyword": metrics(gold, keyword)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="?", help="带人工标签与集合划分的 CSV")
    parser.add_argument("--encode", metavar="原文", help="仅查看真实编码器的输出维度")
    args = parser.parse_args()
    if args.encode:
        print("BERT 特征维度：", FrozenBert().encode([args.encode]).shape)
    elif args.csv:
        try:
            print(json.dumps(compare(args.csv), ensure_ascii=False, indent=2))
        except ValueError as error:
            parser.error(str(error))
    else:
        parser.error("请提供 CSV 或 --encode 原文")
