"""Fine-tune a local Chinese BERT checkpoint on the episode-based CSV splits."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from app.ml.constants import BINARY_LABELS
from app.ml.training.metrics import classification_metrics


def read_splits(directory):
    splits = {}
    seen_ids = set()
    for name, episodes in (("train", range(1, 8)), ("validation", [8]), ("test", [9, 10])):
        rows = []
        found = set()
        path = directory / f"{name}.csv"
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for number, row in enumerate(csv.DictReader(stream), 2):
                episode = int(row["episode_no"])
                label = int(row["binary_label"])
                sample_id = int(row["sample_id"])
                if (episode not in episodes or sample_id in seen_ids or label not in (0, 1)
                        or row["human_label"] != BINARY_LABELS[label] or not row["text"].strip()):
                    raise ValueError(f"Invalid split, label, text or duplicate ID at {path}:{number}")
                rows.append((row["text"], label))
                found.add(episode)
                seen_ids.add(sample_id)
        if found != set(episodes):
            raise ValueError(f"Missing episodes in {path}: {set(episodes) - found}")
        splits[name] = rows
    return splits


def train(args, splits):
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, set_seed

    set_seed(args.seed)
    device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.model, local_files_only=True, num_labels=2,
        id2label=dict(enumerate(BINARY_LABELS)), label2id={s: i for i, s in enumerate(BINARY_LABELS)},
    ).to(device)

    def collate(rows):
        texts, labels = zip(*rows)
        inputs = tokenizer(list(texts), truncation=True, padding=True, max_length=128, return_tensors="pt")
        return inputs.to(device), torch.tensor(labels, device=device)

    def batches(name):
        return torch.utils.data.DataLoader(splits[name], batch_size=args.batch_size,
                                           shuffle=name == "train", collate_fn=collate)

    @torch.inference_mode()
    def evaluate(model, name):
        model.eval()
        predictions, targets = [], []
        for inputs, labels in batches(name):
            predictions.extend(model(**inputs).logits.argmax(-1).tolist())
            targets.extend(labels.tolist())
        return classification_metrics(targets, predictions, BINARY_LABELS)

    counts = Counter(label for _, label in splits["train"])
    if len(counts) != 2:
        raise ValueError("Training requires examples from both classes")
    weights = torch.tensor([1., (counts[0] / counts[1]) ** 0.5], device=device)
    criterion = torch.nn.CrossEntropyLoss(weight=weights)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
    args.output.mkdir(parents=True, exist_ok=False)
    checkpoint = args.output / "best"
    best_f1 = -1.
    history = []
    for epoch in range(1, args.epochs + 1):
        model.train()
        for inputs, labels in batches("train"):
            optimizer.zero_grad()
            criterion(model(**inputs).logits, labels).backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
            optimizer.step()
        metrics = evaluate(model, "validation")
        history.append(metrics)
        score = metrics["per_class"]["spoiler"]["f1"]
        print(f"epoch={epoch} validation_spoiler_f1={score:.4f}", flush=True)
        if score > best_f1:
            best_f1, best_epoch = score, epoch
            model.save_pretrained(checkpoint)
            tokenizer.save_pretrained(checkpoint)
    del optimizer, model
    best = AutoModelForSequenceClassification.from_pretrained(checkpoint, local_files_only=True).to(device)
    report = {"best_epoch": best_epoch, "validation": history, "test": evaluate(best, "test"),
              "settings": vars(args), "device": device, "class_weights": weights.tolist()}
    (args.output / "metrics.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report["test"], indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--model", type=Path, help="Local pretrained checkpoint")
    parser.add_argument("--output", type=Path, help="New run directory")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    splits = read_splits(args.data)
    for name, rows in splits.items():
        print(name, len(rows), dict(Counter(BINARY_LABELS[label] for _, label in rows)), flush=True)
    if args.check_only:
        return
    if not args.model or not args.model.is_dir() or not args.output:
        parser.error("Provide a local pretrained --model directory and a new --output directory")
    if min(args.epochs, args.batch_size, args.lr) <= 0:
        parser.error("epochs, batch-size and lr must be positive")
    train(args, splits)


if __name__ == "__main__":
    main()
