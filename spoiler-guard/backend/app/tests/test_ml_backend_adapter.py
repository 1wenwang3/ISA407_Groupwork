from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.ml.backend_adapter import DetectionAdapterConfig, DetectionModelAdapter
from app.ml.constants import MLTask
from app.ml.inference import Prediction
from app.schemas.detection import BatchDetectionRequest, DetectionItem


class _Predictor:
    def __init__(self, prediction: Prediction) -> None:
        self.prediction = prediction

    def predict_one(self, text: str | None) -> Prediction:
        return self.prediction


def _prediction(label: str = "spoiler", confidence: float = 0.9) -> Prediction:
    return Prediction(
        task="cascade",
        label=label,
        raw_label=label,
        confidence=confidence,
        probabilities={label: confidence},
        model_version="v-test",
        data_version="dv-test",
        low_confidence=False,
        is_valid=True,
        spoiler_type=None,
        model_kind="tfidf-cascade",
    )


def _item(client_id: str = "c-1", text: str = "凶手就是医生") -> DetectionItem:
    return DetectionItem(
        client_id=client_id,
        source_type="danmaku",
        text=text,
    )


def test_adapter_shadow_mode_never_masks_and_never_invents_time():
    adapter = DetectionModelAdapter(_Predictor(_prediction()))
    result = adapter.detect_item(_item())

    assert result.status == "ok"
    assert result.is_spoiler is False
    assert result.spoiler_time_ms is None
    assert "model=tfidf-cascade" in (result.reason or "")

    armed = DetectionModelAdapter(
        _Predictor(_prediction(confidence=0.95)),
        DetectionAdapterConfig(mask_confidence_threshold=0.9, shadow_mode=False),
    )
    armed_result = armed.detect_item(_item())
    assert armed_result.is_spoiler is True
    assert armed_result.spoiler_time_ms is None


def test_adapter_batch_keeps_counts_and_marks_invalid_input():
    invalid = Prediction(
        task="cascade",
        label="uncertain",
        raw_label=None,
        confidence=0.0,
        probabilities={},
        model_version="v-test",
        data_version="dv-test",
        low_confidence=True,
        is_valid=False,
        reason="empty_text",
    )
    adapter = DetectionModelAdapter(_Predictor(invalid))
    response = adapter.detect_batch(
        BatchDetectionRequest(items=[_item("a"), _item("b", "!!!")])
    )

    assert response.processed_count == 2
    assert response.pending_count == 0
    assert response.error_count == 0
    assert [result.status for result in response.results] == ["invalid", "invalid"]
    assert all(result.is_spoiler is False for result in response.results)
    assert all(result.spoiler_time_ms is None for result in response.results)


def test_existing_batch_endpoint_still_returns_pending_and_is_not_wired(
    tmp_path, monkeypatch
):
    token = "correct_token_" + ("x" * 40)
    token_path = tmp_path / ".local_service_token"
    token_path.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_path))
    client = TestClient(app)

    response = client.post(
        "/api/v1/detect/batch",
        headers={"X-Local-Token": token},
        json={
            "items": [
                {
                    "client_id": "c-1",
                    "source_type": "danmaku",
                    "text": "凶手就是医生",
                }
            ]
        },
    )

    assert response.status_code == 200
    result = response.json()["results"][0]
    assert result["status"] == "pending"
    assert result["is_spoiler"] is False
    assert result["spoiler_time_ms"] is None

    service_source = Path(
        __import__("app.services.detection_service", fromlist=["__file__"]).__file__
    ).read_text(encoding="utf-8")
    main_source = Path(__file__).resolve().parents[1].joinpath("main.py").read_text(
        encoding="utf-8"
    )
    assert "app.ml" not in service_source
    assert "app.ml" not in main_source
    assert MLTask.BINARY.value == "binary"
