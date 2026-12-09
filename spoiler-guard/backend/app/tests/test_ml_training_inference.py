from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from app.ml.cli import main as cli_main
from app.ml.constants import MULTICLASS_LABELS, MLTask
from app.ml.data.export import load_bundle, save_bundle
from app.ml.inference import CascadeSpoilerPredictor, Prediction, SpoilerPredictor
from app.ml.models.artifact import ModelArtifact, ModelRegistry
from app.ml.models.macbert import (
    MacBertConfig,
    MacBertDependencyError,
    MacBertModelPathError,
    MacBertSpoilerModel,
)
from app.ml.models.tfidf import TfidfSpoilerModel
from app.ml.models.vectorizer import TfidfConfig
from app.ml.training import (
    DatasetSplitRequiredError,
    Trainer,
    TrainingConfig,
    TrainingDataError,
    stratified_split,
)
from app.ml.training import trainer as trainer_module
from app.tests._ml_helpers import binary_training_pairs, make_bundle

BINARY_VALIDATION = [
    ("原来凶手就是那个医生", "spoiler"),
    ("真正凶手终于现身", "spoiler"),
    ("这个画面真漂亮", "non_spoiler"),
    ("今天心情真的很好", "non_spoiler"),
]


def _binary_model() -> TfidfSpoilerModel:
    pairs = binary_training_pairs()
    return TfidfSpoilerModel.fit(
        MLTask.BINARY,
        [text for text, _ in pairs],
        [label for _, label in pairs],
        vectorizer_config=TfidfConfig(char_ngram_max=3),
        epochs=60,
        learning_rate=0.4,
        seed=11,
    )


def _save_artifact(model: TfidfSpoilerModel, path, version: str) -> ModelArtifact:
    artifact = ModelArtifact.from_model(
        model, version=version, data_version="dv-test"
    )
    artifact.save(path / "artifact.json")
    return artifact


def test_stratified_split_is_deterministic_and_covers_every_row():
    bundle = make_bundle(MLTask.BINARY, binary_training_pairs())
    first = stratified_split(bundle.samples, seed=5)
    second = stratified_split(bundle.samples, seed=5)
    other = stratified_split(bundle.samples, seed=6)

    assert {name: [item.sample_id for item in rows] for name, rows in first.items()} == {
        name: [item.sample_id for item in rows] for name, rows in second.items()
    }
    assert sum(len(rows) for rows in first.values()) == len(bundle.samples)
    assert other["train"] != first["train"]
    assert {item.label for item in first["train"]} == {"spoiler", "non_spoiler"}


def test_trainer_saves_metrics_checkpoints_and_best_model(tmp_path):
    train_bundle = make_bundle(MLTask.BINARY, binary_training_pairs())
    validation_bundle = make_bundle(MLTask.BINARY, BINARY_VALIDATION)
    registry = ModelRegistry(tmp_path / "models")
    config = TrainingConfig(
        task=MLTask.BINARY,
        vectorizer=TfidfConfig(char_ngram_max=3),
        epochs=6,
        learning_rate=0.4,
        l2=1e-4,
        seed=2,
        calibrate=True,
        version="train-test-1",
        checkpoint_dir=str(tmp_path / "checkpoints"),
    )

    result = Trainer(registry).train(train_bundle, validation_bundle, config)

    assert result.artifact_path.is_file()
    assert result.best_artifact_path is not None and result.best_artifact_path.is_file()
    assert result.log_path.is_file()
    lines = result.log_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == config.epochs + 1
    assert json.loads(lines[-1])["event"] == "finished"

    assert set(result.metrics) == {"train", "validation"}
    validation = result.metrics["validation"]
    assert validation["f1_macro"] > 0.5
    assert len(validation["confusion_matrix"]) == 2
    assert set(validation["per_class"]) == {"non_spoiler", "spoiler"}
    assert result.metadata["epochs_completed"] == config.epochs
    assert result.metadata["data_version"] == "test-data-version"
    assert result.metadata["train_data_version"] == "test-data-version"

    loaded = ModelArtifact.load(result.artifact_path)
    assert loaded.task is MLTask.BINARY
    assert loaded.label_map == {"non_spoiler": 0, "spoiler": 1}
    assert loaded.data_version == "test-data-version"
    assert loaded.metadata["backend"] == "pure-python-tfidf"


def test_trainer_refuses_missing_split_or_missing_binary_class(tmp_path):
    trainer = Trainer(ModelRegistry(tmp_path / "models"))
    config = TrainingConfig(
        task=MLTask.BINARY,
        vectorizer=TfidfConfig(char_ngram_max=2),
        epochs=2,
        version="guard-test",
        checkpoint_dir=str(tmp_path / "ckpt"),
    )
    empty = make_bundle(MLTask.BINARY, [])
    valid = make_bundle(MLTask.BINARY, BINARY_VALIDATION)
    with pytest.raises(DatasetSplitRequiredError):
        trainer.train(empty, valid, config)
    with pytest.raises(DatasetSplitRequiredError):
        trainer.train(valid, empty, config)

    only_spoiler = make_bundle(
        MLTask.BINARY, [("凶手就是医生", "spoiler"), ("真相揭晓", "spoiler")]
    )
    with pytest.raises(TrainingDataError):
        trainer.train(only_spoiler, valid, config)


def test_multiclass_training_keeps_eight_class_interface(tmp_path):
    train_bundle = make_bundle(
        MLTask.MULTICLASS,
        [
            ("凶手就是医生", "killer_reveal"),
            ("案件真相终于揭晓", "case_truth_reveal"),
            ("他的真实身份是警察", "identity_reveal"),
        ],
    )
    validation_bundle = make_bundle(
        MLTask.MULTICLASS,
        [
            ("原来凶手就是医生", "killer_reveal"),
            ("案件真相揭晓了", "case_truth_reveal"),
            ("真实身份是警察", "identity_reveal"),
        ],
    )
    config = TrainingConfig(
        task=MLTask.MULTICLASS,
        vectorizer=TfidfConfig(char_ngram_max=2),
        epochs=5,
        learning_rate=0.5,
        require_all_classes=False,
        version="multiclass-test-1",
        checkpoint_dir=str(tmp_path / "mc-ckpt"),
    )
    result = Trainer(ModelRegistry(tmp_path / "models")).train(
        train_bundle, validation_bundle, config
    )

    artifact = ModelArtifact.load(result.artifact_path)
    assert artifact.labels == list(MULTICLASS_LABELS)
    assert artifact.metadata["missing_labels"]
    assert len(artifact.metadata["observed_labels"]) == 3
    assert len(result.metrics["validation"]["confusion_matrix"]) == 8


def test_predictor_handles_low_confidence_invalid_and_unseen_text(tmp_path):
    artifact = _save_artifact(_binary_model(), tmp_path / "binary", "pred-1")
    predictor = SpoilerPredictor(artifact, low_confidence_threshold=0.5)

    prediction = predictor.predict_one("凶手就是那个医生")
    assert prediction.label == "spoiler"
    assert prediction.confidence >= 0.5
    assert prediction.is_valid
    assert "spoiler_time_ms" not in prediction.to_dict()
    assert "matched_event_id" not in prediction.to_dict()

    strict = SpoilerPredictor(artifact, low_confidence_threshold=1.0)
    unsure = strict.predict_one("凶手就是那个医生")
    assert unsure.label == "uncertain"
    assert unsure.low_confidence
    assert unsure.reason == "low_confidence"

    invalid = predictor.predict_one("!!!")
    assert not invalid.is_valid
    assert invalid.label == "uncertain"

    unseen = predictor.predict_one("zzzzzz")
    assert not unseen.is_valid
    assert unseen.reason == "no_known_features"

    batch = predictor.predict_batch(["凶手就是那个医生", "今天天气真好"])
    assert len(batch) == 2


@dataclass
class _FakePredictor:
    task: MLTask
    spoiler: bool
    confidence: float

    def predict_one(self, text: str | None) -> Prediction:
        label = "spoiler" if self.spoiler else "non_spoiler"
        return Prediction(
            task=self.task.value,
            label=label,
            raw_label=label,
            confidence=self.confidence,
            probabilities={label: self.confidence},
            model_version="fake-v1",
            data_version="fake-dv",
            low_confidence=False,
            is_valid=True,
        )


def test_cascade_attaches_type_only_for_spoiler_predictions():
    binary = _FakePredictor(MLTask.BINARY, spoiler=True, confidence=0.9)
    multiclass = _FakePredictor(MLTask.MULTICLASS, spoiler=True, confidence=0.8)
    multiclass.predict_one = lambda text: Prediction(  # type: ignore[method-assign]
        task="multiclass",
        label="killer_reveal",
        raw_label="killer_reveal",
        confidence=0.8,
        probabilities={"killer_reveal": 0.8},
        model_version="mc-v1",
        data_version="dv",
        low_confidence=False,
        is_valid=True,
        spoiler_type="killer_reveal",
    )

    cascade = CascadeSpoilerPredictor(binary, multiclass)
    result = cascade.predict_one("凶手就是医生")
    assert result.label == "spoiler"
    assert result.spoiler_type == "killer_reveal"
    assert result.type_confidence == 0.8
    assert "spoiler_time_ms" not in result.to_dict()

    non_spoiler = CascadeSpoilerPredictor(
        _FakePredictor(MLTask.BINARY, spoiler=False, confidence=0.95), multiclass
    )
    negative = non_spoiler.predict_one("今天天气真好")
    assert negative.label == "non_spoiler"
    assert negative.spoiler_type is None

    untyped = CascadeSpoilerPredictor(binary, None)
    no_type = untyped.predict_one("凶手就是医生")
    assert no_type.spoiler_type is None
    assert no_type.reason == "multiclass_model_not_configured"


def test_macbert_interface_requires_optional_dependencies_and_local_path(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("app.ml.models.macbert.importlib.util.find_spec", lambda name: None)
    assert MacBertSpoilerModel.dependencies_available() is False
    model = MacBertSpoilerModel(
        MacBertConfig(task=MLTask.BINARY, model_path=str(tmp_path / "missing"))
    )
    with pytest.raises(MacBertDependencyError):
        model.load()

    # Simulate installed libraries: the missing local path must still win, so no
    # Hub resolution/download can happen.
    monkeypatch.setattr(
        "app.ml.models.macbert.importlib.util.find_spec",
        lambda name: object(),
    )
    with pytest.raises(MacBertModelPathError):
        model.load()


def test_macbert_config_roundtrip(tmp_path):
    config = MacBertConfig(task=MLTask.MULTICLASS, model_path="somewhere")
    assert len(config.labels) == 8
    path = config.save(tmp_path / "macbert.json")
    loaded = MacBertConfig.load(path)
    assert loaded.to_dict() == config.to_dict()


def test_cli_refuses_ungated_split_and_missing_training_data(capsys):
    assert cli_main(["export-split"]) == 2
    assert "--confirm-split" in capsys.readouterr().err

    assert cli_main(["train"]) == 2
    assert "No pre-split dataset provided" in capsys.readouterr().err


def test_bundle_export_import_roundtrip(tmp_path):
    bundle = make_bundle(MLTask.BINARY, binary_training_pairs())
    path = save_bundle(bundle, tmp_path / "splits" / "train.json")
    loaded = load_bundle(path)

    assert loaded.task is bundle.task
    assert loaded.label_space == bundle.label_space
    assert [sample.sample_id for sample in loaded.samples] == [
        sample.sample_id for sample in bundle.samples
    ]
    assert loaded.summary.data_version == bundle.summary.data_version


def test_trainer_saves_interrupted_model_before_propagating(tmp_path, monkeypatch):
    train_bundle = make_bundle(MLTask.BINARY, binary_training_pairs())
    validation_bundle = make_bundle(MLTask.BINARY, BINARY_VALIDATION)
    checkpoint_dir = tmp_path / "interrupted"
    config = TrainingConfig(
        task=MLTask.BINARY,
        vectorizer=TfidfConfig(char_ngram_max=2),
        epochs=3,
        version="interrupt-test",
        checkpoint_dir=str(checkpoint_dir),
    )

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(trainer_module.LinearClassifier, "fit", interrupt)
    with pytest.raises(KeyboardInterrupt):
        Trainer(ModelRegistry(tmp_path / "models")).train(
            train_bundle, validation_bundle, config
        )

    assert (checkpoint_dir / "interrupted-model.json").is_file()
    events = [
        json.loads(line)["event"]
        for line in (checkpoint_dir / "training-log.jsonl")
        .read_text(encoding="utf-8")
        .strip()
        .splitlines()
    ]
    assert events == ["interrupted"]
    assert not (tmp_path / "models" / "binary" / "interrupt-test").exists()
