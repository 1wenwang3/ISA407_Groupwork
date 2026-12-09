from __future__ import annotations

import pytest

from app.ml.preprocessing import PreprocessConfig, TextPreprocessor


def test_nfkc_and_whitespace_normalization_preserves_original():
    preprocessor = TextPreprocessor()
    result = preprocessor.preprocess("　凶手　　是医生！！！\u200b")

    assert result.original == "　凶手　　是医生！！！\u200b"
    assert result.normalized == "凶手 是医生!!!"
    assert result.is_valid
    # NFKC turns full-width punctuation into ASCII, but punctuation is not removed.
    assert "!" in result.normalized


def test_punctuation_is_kept_because_it_carries_intent():
    preprocessor = TextPreprocessor()
    assert preprocessor.normalize("凶手是医生？") == "凶手是医生?"
    assert preprocessor.normalize("凶手是医生！") == "凶手是医生!"


def test_latin_lowercasing_is_configurable():
    default = TextPreprocessor()
    assert default.normalize("HELLO World") == "hello world"

    preserved = TextPreprocessor(PreprocessConfig(lowercase_latin=False))
    assert preserved.normalize("HELLO World") == "HELLO World"


def test_empty_and_meaningless_text_is_rejected():
    preprocessor = TextPreprocessor()
    empty = preprocessor.preprocess("   \n\t ")
    symbols = preprocessor.preprocess("!!! ??? ...")

    assert not empty.is_valid
    assert empty.reason == "empty_text"
    assert not symbols.is_valid
    assert symbols.reason == "no_meaningful_content"


def test_minimum_meaningful_length_can_be_raised():
    preprocessor = TextPreprocessor(PreprocessConfig(min_meaningful_chars=3))
    assert not preprocessor.preprocess("好").is_valid
    assert preprocessor.preprocess("真好看").is_valid


def test_optional_url_removal_does_not_run_by_default():
    text = "看这个 https://example.com/a 真的很好笑"
    assert "https" in TextPreprocessor().normalize(text)
    removed = TextPreprocessor(PreprocessConfig(remove_urls=True)).normalize(text)
    assert "https" not in removed
    assert "真的很好笑" in removed


def test_config_roundtrip_and_validation_helpers():
    config = PreprocessConfig(remove_urls=True, min_meaningful_chars=2)
    updated = config.with_updates(lowercase_latin=False)
    assert updated.remove_urls is True
    assert updated.lowercase_latin is False
    assert config.to_dict()["min_meaningful_chars"] == 2
    assert config.to_dict()["keep_punctuation"] is True
    with pytest.raises(TypeError):
        config.with_updates(not_a_field=True)
