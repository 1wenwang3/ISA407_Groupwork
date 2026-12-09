from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app


def _make_item(i: int, text: str = "some text") -> dict:
    return {
        "client_id": f"client-{i}",
        "client_id_source": "client_generated",
        "source_type": "comment",
        "text": text,
        "ep_id": "204577",
        "cid": "36003632",
        "collected_at_ms": 1000 + i,
    }


def _auth_headers(token_file, monkeypatch) -> dict[str, str]:
    token = "correct_token_" + ("x" * 40)
    token_file.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_file))
    return {"X-Local-Token": token}


def test_batch_detect_requires_auth(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "local_token_path", str(tmp_path / ".local_service_token"))
    (tmp_path / ".local_service_token").write_text("correct_token_" + ("x" * 40), encoding="utf-8")
    client = TestClient(app)

    resp = client.post("/api/v1/detect/batch", json={"items": [_make_item(1)]})
    assert resp.status_code == 401


def test_batch_detect_rejects_wrong_token(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "local_token_path", str(tmp_path / ".local_service_token"))
    (tmp_path / ".local_service_token").write_text("correct_token_" + ("x" * 40), encoding="utf-8")
    client = TestClient(app)

    resp = client.post(
        "/api/v1/detect/batch",
        headers={"X-Local-Token": "wrong-token"},
        json={"items": [_make_item(1)]},
    )
    assert resp.status_code == 403


def test_batch_detect_accepts_correct_token(tmp_path, monkeypatch):
    headers = _auth_headers(tmp_path / ".local_service_token", monkeypatch)
    client = TestClient(app)

    resp = client.post("/api/v1/detect/batch", headers=headers, json={"items": [_make_item(1)]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["processed_count"] == 1
    assert body["pending_count"] == 1
    assert body["results"][0]["client_content_id"] == "client-1"
    assert body["results"][0]["status"] == "pending"
    assert body["results"][0]["is_spoiler"] is False
    assert body["results"][0]["spoiler_time_ms"] is None


def test_batch_detect_rejects_empty_batch(tmp_path, monkeypatch):
    headers = _auth_headers(tmp_path / ".local_service_token", monkeypatch)
    client = TestClient(app)

    resp = client.post("/api/v1/detect/batch", headers=headers, json={"items": []})
    assert resp.status_code == 422


def test_batch_detect_rejects_oversized_batch(tmp_path, monkeypatch):
    headers = _auth_headers(tmp_path / ".local_service_token", monkeypatch)
    monkeypatch.setattr(settings, "max_batch_items", 2)
    client = TestClient(app)

    resp = client.post(
        "/api/v1/detect/batch",
        headers=headers,
        json={"items": [_make_item(1), _make_item(2), _make_item(3)]},
    )
    assert resp.status_code == 400
    assert "Batch size exceeds limit" in resp.json()["detail"]


def test_batch_detect_rejects_overlong_text(tmp_path, monkeypatch):
    headers = _auth_headers(tmp_path / ".local_service_token", monkeypatch)
    client = TestClient(app)

    long_text = "a" * 501
    resp = client.post(
        "/api/v1/detect/batch",
        headers=headers,
        json={"items": [_make_item(1, long_text)]},
    )
    assert resp.status_code == 422


def test_batch_detect_rejects_blank_text(tmp_path, monkeypatch):
    headers = _auth_headers(tmp_path / ".local_service_token", monkeypatch)
    client = TestClient(app)

    item = _make_item(1, "   ")
    resp = client.post("/api/v1/detect/batch", headers=headers, json={"items": [item]})
    assert resp.status_code == 422
