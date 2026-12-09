"""Command line entry points for dataset inspection, gated splitting, and inference.

Examples (run from ``backend/``)::

    python -m app.ml.cli data-stats --database ../data/spoiler_guard.db
    python -m app.ml.cli train --config binary_tfidf --train-json train.json \
        --validation-json validation.json
    python -m app.ml.cli predict --artifact ../data/ml_models/binary/<version> \
        --text "凶手就是那个医生"

``train`` refuses to run without pre-split files. ``export-split`` is gated
behind ``--confirm-split`` so that a casual invocation cannot repurpose human
annotation data.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from app.ml.config import load_named_config
from app.ml.constants import DEFAULT_SERIES_KEY, MLTask
from app.ml.data.export import load_bundle, save_bundle
from app.ml.data.reader import DatasetQuery, HumanReviewDatasetReader
from app.ml.models.artifact import ModelArtifact
from app.ml.training.split import stratified_split
from app.ml.training.trainer import Trainer, TrainingConfig


def _read_only_engine(database: str | Path):
    from sqlalchemy import create_engine

    path = Path(database).resolve()
    if not path.is_file():
        raise SystemExit(f"database not found: {path}")
    # SQLite URI read-only mode: the inspection command cannot write.
    return create_engine(f"sqlite:///file:{path.as_posix()}?mode=ro&uri=true")


def _parse_episodes(value: str | None) -> tuple[int, ...] | None:
    if not value:
        return None
    return tuple(int(part.strip()) for part in value.split(",") if part.strip())


def _cmd_data_stats(args: argparse.Namespace) -> int:
    from sqlalchemy.orm import sessionmaker

    engine = _read_only_engine(args.database)
    session = sessionmaker(bind=engine)()
    reader = HumanReviewDatasetReader()
    output: dict[str, object] = {}
    try:
        for task in (MLTask.BINARY, MLTask.MULTICLASS):
            query = DatasetQuery(
                task=task,
                series_key=args.series_key,
                episode_numbers=_parse_episodes(args.episodes),
            )
            bundle = reader.read(session, query)
            output[task.value] = bundle.summary.to_dict()
    finally:
        session.close()
        engine.dispose()
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


def _cmd_export_split(args: argparse.Namespace) -> int:
    if not args.confirm_split:
        print(
            "Refusing to split real annotations without --confirm-split.\n"
            "Splitting changes which human labels are available for evaluation "
            "and must be an explicit, reviewed step.",
            file=sys.stderr,
        )
        return 2
    from sqlalchemy.orm import sessionmaker

    engine = _read_only_engine(args.database)
    session = sessionmaker(bind=engine)()
    try:
        bundle = HumanReviewDatasetReader().read(
            session,
            DatasetQuery(
                task=MLTask(args.task),
                series_key=args.series_key,
                episode_numbers=_parse_episodes(args.episodes),
            ),
        )
    finally:
        session.close()
        engine.dispose()
    splits = stratified_split(
        bundle.samples,
        train_ratio=args.train_ratio,
        validation_ratio=args.validation_ratio,
        test_ratio=args.test_ratio,
        seed=args.seed,
    )
    output_dir = Path(args.output_dir)
    for split_name, samples in splits.items():
        split_bundle = bundle.__class__(
            task=bundle.task,
            samples=samples,
            label_space=bundle.label_space,
            summary=bundle.summary,
        )
        save_bundle(split_bundle, output_dir / f"{split_name}.json")
    print(json.dumps({name: len(rows) for name, rows in splits.items()}, indent=2))
    return 0


def _cmd_train(args: argparse.Namespace) -> int:
    if not args.train_json or not args.validation_json:
        print(
            "No pre-split dataset provided. Training requires explicit "
            "--train-json and --validation-json bundles. Run the gated "
            "export-split step only after approval; this command never reads the "
            "database directly.",
            file=sys.stderr,
        )
        return 2
    config_payload = load_named_config(args.config)
    vectorizer = dict(config_payload.get("vectorizer", {}))
    training_payload = {
        key: value
        for key, value in config_payload.items()
        if key in TrainingConfig.__dataclass_fields__ and key != "vectorizer"
    }
    training_payload["vectorizer"] = vectorizer
    if args.version:
        training_payload["version"] = args.version
    config = TrainingConfig.from_dict(training_payload)
    train_bundle = load_bundle(args.train_json)
    validation_bundle = load_bundle(args.validation_json)
    result = Trainer().train(train_bundle, validation_bundle, config)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 0


def _cmd_predict(args: argparse.Namespace) -> int:
    artifact = ModelArtifact.load(args.artifact)
    from app.ml.inference.predictor import SpoilerPredictor

    predictor = SpoilerPredictor(
        artifact, low_confidence_threshold=args.low_confidence_threshold
    )
    predictions = predictor.predict_batch(args.text)
    print(
        json.dumps(
            [prediction.to_dict() for prediction in predictions],
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Spoiler Guard ML tooling")
    subparsers = parser.add_subparsers(dest="command", required=True)

    stats = subparsers.add_parser("data-stats", help="read-only human dataset statistics")
    stats.add_argument("--database", default="data/spoiler_guard.db")
    stats.add_argument("--series-key", default=DEFAULT_SERIES_KEY)
    stats.add_argument("--episodes", default="")
    stats.set_defaults(func=_cmd_data_stats)

    export = subparsers.add_parser(
        "export-split", help="gated export of an explicit train/validation/test split"
    )
    export.add_argument("--database", default="data/spoiler_guard.db")
    export.add_argument("--series-key", default=DEFAULT_SERIES_KEY)
    export.add_argument("--episodes", default="")
    export.add_argument("--task", choices=[task.value for task in MLTask], default="binary")
    export.add_argument("--output-dir", default="data/ml_splits")
    export.add_argument("--train-ratio", type=float, default=0.7)
    export.add_argument("--validation-ratio", type=float, default=0.15)
    export.add_argument("--test-ratio", type=float, default=0.15)
    export.add_argument("--seed", type=int, default=42)
    export.add_argument("--confirm-split", action="store_true")
    export.set_defaults(func=_cmd_export_split)

    train = subparsers.add_parser("train", help="train on explicit pre-split bundles")
    train.add_argument("--config", default="binary_tfidf")
    train.add_argument("--train-json", default="")
    train.add_argument("--validation-json", default="")
    train.add_argument("--version", default="")
    train.set_defaults(func=_cmd_train)

    predict = subparsers.add_parser("predict", help="run inference with a saved artifact")
    predict.add_argument("--artifact", required=True)
    predict.add_argument("--text", nargs="+", required=True)
    predict.add_argument("--low-confidence-threshold", type=float, default=0.6)
    predict.set_defaults(func=_cmd_predict)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
