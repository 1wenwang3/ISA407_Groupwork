"""把导出的 CSV 划分文件转成训练器能吃的 JSON bundle。

背景：app/ml 的训练器只接受 --train-json / --validation-json（bundle 格式），
而 2026-12-08 导出的数据是三个 CSV。本脚本做一对一转换，不改变任何样本。

用法（在 backend 目录下）：
    PY="../../.venv-retrieval/bin/python"
    "$PY" scripts/csv_to_bundle.py --input-dir data/ml/datasets --output-dir data/ml/bundles
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path

from app.ml.constants import BINARY_LABELS, DEFAULT_SERIES_KEY, MLTask
from app.ml.data.dataset import DatasetBundle, DatasetSummary, LabeledSample
from app.ml.data.export import save_bundle

SPLITS = ("train", "validation", "test")


def load_split(path: Path, task: MLTask, label_space: list[str]) -> DatasetBundle:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))

    samples: list[LabeledSample] = []
    label_counts: dict[str, int] = {}
    episodes: set[int] = set()

    for row in rows:
        label = (row.get("human_label") or "").strip()
        if label not in label_space:
            continue
        text = row.get("text") or ""
        episode_no = int(row["episode_no"])
        episodes.add(episode_no)
        label_counts[label] = label_counts.get(label, 0) + 1

        samples.append(
            LabeledSample(
                sample_id=int(row["sample_id"]),
                # CSV 只导出了 sample_id；用它兼作 review id，保留唯一性，仅作审计
                human_review_id=int(row["sample_id"]),
                series_id=1,
                series_key=DEFAULT_SERIES_KEY,
                episode_no=episode_no,
                ep_id=row.get("ep_id") or None,
                text=text,
                normalized_text=text,
                label=label,
                label_index=label_space.index(label),
                spoiler_type=None,
                review_status="confirmed",
                review_action="modified",
                human_review_ai_annotation_id=None,
            )
        )

    summary = DatasetSummary(
        task=task.value,
        series_key=DEFAULT_SERIES_KEY,
        episode_numbers=sorted(episodes),
        require_confirmed=True,
        rows_scanned=len(rows),
        accepted=len(samples),
        excluded={},
        label_counts=label_counts,
        spoiler_type_counts={},
        data_version=f"csv-export-{datetime.now(timezone.utc).date().isoformat()}",
        ai_annotation_rows_read=0,
        fake_ai_rows_read=0,
        raw_sample_label_column_read=0,
    )
    return DatasetBundle(
        task=task, samples=samples, label_space=label_space, summary=summary
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", default="data/ml/datasets")
    parser.add_argument("--output-dir", default="data/ml/bundles")
    args = parser.parse_args()

    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    label_space = list(BINARY_LABELS)

    for split in SPLITS:
        source = input_dir / f"{split}.csv"
        if not source.is_file():
            raise SystemExit(f"缺少文件：{source}")
        bundle = load_split(source, MLTask.BINARY, label_space)
        target = save_bundle(bundle, output_dir / f"{split}.bundle.json")
        counts = bundle.summary.label_counts
        print(
            f"{split:10s} 样本 {len(bundle.samples):6d}  "
            f"non_spoiler {counts.get('non_spoiler', 0):6d}  "
            f"spoiler {counts.get('spoiler', 0):5d}  -> {target}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())