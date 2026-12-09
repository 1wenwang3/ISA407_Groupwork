from __future__ import annotations

import importlib.util
import json
import math

import pytest

from app.ml.constants import MULTICLASS_LABELS, MLTask
from app.ml.models.artifact import ArtifactError, ModelArtifact, ModelRegistry
from app.ml.models.classifier import ClassifierError, LinearClassifier
from app.ml.models.tfidf import ModelError, TfidfSpoilerModel
from app.ml.models.vectorizer import (
    EmptyVocabularyError,
    OptionalDependencyError,
    TfidfConfig,
    TfidfVectorizer,
    VectorizerError,
)

TOY_TEXTS = [
    "凶手就是那个医生",
    "真相终于揭晓",
    "幕后真凶出现了",
    "今天天气真好",
    "画面拍得很美",
    "配乐真的很好听",
]
TOY_LABELS = ["spoiler", "spoiler", "spoiler", "non_spoiler", "non_spoiler", "non_spoiler"]


def _toy_model() -> TfidfSpoilerModel:
    return TfidfSpoilerModel.fit(
        MLTask.BINARY,
        TOY_TEXTS,
        TOY_LABELS,
        vectorizer_config=TfidfConfig(char_ngram_max=2),
        epochs=40,
        learning_rate=0.4,
        l2=1e-4,
        seed=7,
    )


def test_tfidf_fit_transform_is_l2_normalized_and_deterministic():
    vectorizer = TfidfVectorizer(TfidfConfig(char_ngram_max=2)).fit(TOY_TEXTS)
    assert vectorizer.feature_count > 0

    first = vectorizer.transform(["凶手就是医生"])
    second = TfidfVectorizer(TfidfConfig(char_ngram_max=2)).fit(
        TOY_TEXTS
    ).transform(["凶手就是医生"])
    assert first == second

    squared_sum = sum(value * value for value in first[0].values())
    assert math.isclose(squared_sum, 1.0, rel_tol=1e-9)
    assert vectorizer.transform(["zzzz"])[0] == {}


def test_max_features_and_word_mode_are_supported():
    vectorizer = TfidfVectorizer(
        TfidfConfig(feature_mode="word", tokenizer="regex", max_features=4)
    )
    terms = vectorizer.extract_terms("Hello, 凶手!")
    assert "w:hello" in terms
    assert any(term.startswith("w:凶") for term in terms)

    vectorizer.fit(["hello world 凶手", "hello 医生", "world 好看"])
    assert vectorizer.feature_count <= 4
    again = TfidfVectorizer(
        TfidfConfig(feature_mode="word", tokenizer="regex", max_features=4)
    ).fit(["hello world 凶手", "hello 医生", "world 好看"])
    assert vectorizer.vocabulary == again.vocabulary


def test_invalid_vectorizer_configuration_is_rejected():
    with pytest.raises(VectorizerError):
        TfidfConfig(feature_mode="sentence")
    with pytest.raises(VectorizerError):
        TfidfConfig(char_ngram_min=3, char_ngram_max=2)
    with pytest.raises(VectorizerError):
        TfidfConfig(tokenizer="unknown")
    with pytest.raises(EmptyVocabularyError):
        TfidfVectorizer().fit([])
    with pytest.raises(VectorizerError):
        TfidfVectorizer().transform(["text"])


def test_jieba_backend_fails_loudly_when_absent():
    if importlib.util.find_spec("jieba") is not None:  # pragma: no cover - optional
        pytest.skip("jieba is installed in this environment")
    with pytest.raises(OptionalDependencyError):
        TfidfVectorizer(TfidfConfig(feature_mode="word", tokenizer="jieba"))


def test_logistic_and_svm_classifiers_produce_real_probabilities():
    vectorizer = TfidfVectorizer(TfidfConfig(char_ngram_max=2)).fit(TOY_TEXTS)
    X = vectorizer.transform(TOY_TEXTS)
    y = [1, 1, 1, 0, 0, 0]

    for algorithm in ("logistic_regression", "linear_svm"):
        classifier = LinearClassifier(
            classes=["non_spoiler", "spoiler"],
            algorithm=algorithm,
            learning_rate=0.4,
            l2=1e-4,
        ).fit(X, y, epochs=40, seed=3)
        probabilities = classifier.predict_proba(vectorizer.transform(["凶手就是医生"])[0])
        assert math.isclose(sum(probabilities), 1.0, rel_tol=1e-9)
        assert all(0.0 <= value <= 1.0 for value in probabilities)
        assert classifier.temperature > 0


def test_classifier_rejects_invalid_training_inputs():
    classifier = LinearClassifier(classes=["a", "b"])
    with pytest.raises(ClassifierError):
        classifier.fit([], [])
    with pytest.raises(ClassifierError):
        classifier.fit([{0: 1.0}], [5], epochs=2)


def test_toy_model_learns_and_artifact_roundtrips(tmp_path):
    model = _toy_model()
    label, confidence, probabilities = model.predict("凶手就是那个医生")
    assert label == "spoiler"
    assert confidence > 0.5
    assert math.isclose(sum(probabilities.values()), 1.0, rel_tol=1e-9)

    artifact = ModelArtifact.from_model(
        model,
        version="binary-test-1",
        data_version="dv-123",
        config={"note": "unit-test"},
        metadata={"source": "synthetic"},
    )
    registry = ModelRegistry(tmp_path / "models")
    path = registry.save(artifact)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["label_map"] == {"non_spoiler": 0, "spoiler": 1}
    assert payload["data_version"] == "dv-123"
    assert payload["config"] == {"note": "unit-test"}
    assert payload["metadata"] == {"source": "synthetic"}
    assert "pickle" not in path.read_text(encoding="utf-8").lower()

    loaded = registry.load(MLTask.BINARY, "binary-test-1")
    loaded_model = loaded.to_model()
    loaded_label, loaded_confidence, _ = loaded_model.predict("凶手就是那个医生")
    assert loaded_label == label
    assert math.isclose(loaded_confidence, confidence, rel_tol=1e-9)
    assert registry.list_versions(MLTask.BINARY) == ["binary-test-1"]
    assert registry.latest_version(MLTask.BINARY) == "binary-test-1"

    with pytest.raises(ArtifactError):
        registry.save(artifact)
    registry.save(artifact, overwrite=True)
    with pytest.raises(ArtifactError):
        registry.artifact_path(MLTask.BINARY, "../escape")


def test_artifact_validation_rejects_inconsistent_label_map():
    model = _toy_model()
    artifact = ModelArtifact.from_model(
        model, version="binary-test-2", data_version="dv"
    )
    payload = artifact.to_dict()
    payload["label_map"] = {"non_spoiler": 0}
    with pytest.raises(ArtifactError):
        ModelArtifact.from_dict(payload)


def test_multiclass_model_exposes_fixed_eight_class_head():
    texts = [
        "凶手就是医生",
        "案件真相终于揭晓",
        "其实他才是真正的身份",
        "今天天气真好",
        "画面很美",
        "配乐好听",
    ]
    labels = [
        "killer_reveal",
        "case_truth_reveal",
        "identity_reveal",
        "plot_twist",
        "relationship_change",
        "secret_reveal",
    ]
    model = TfidfSpoilerModel.fit(
        MLTask.MULTICLASS,
        texts,
        labels,
        classes=list(MULTICLASS_LABELS),
        vectorizer_config=TfidfConfig(char_ngram_max=2),
        epochs=40,
        learning_rate=0.4,
    )
    probabilities = model.predict_proba("凶手就是医生")
    assert list(probabilities) == list(MULTICLASS_LABELS)
    assert math.isclose(sum(probabilities.values()), 1.0, rel_tol=1e-9)

    with pytest.raises(ModelError):
        TfidfSpoilerModel.fit(
            MLTask.MULTICLASS,
            ["text"],
            ["not_a_real_type"],
            classes=list(MULTICLASS_LABELS),
        )
