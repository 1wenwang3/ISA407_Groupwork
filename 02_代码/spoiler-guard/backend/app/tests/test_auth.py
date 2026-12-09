from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app


def _reset_token_state():
    # Token state is reloaded from settings on each request.
    pass


@pytest.fixture()
def token_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    token_path = tmp_path / ".local_service_token"
    monkeypatch.setattr(settings, "local_token_path", str(token_path))
    return token_path


def test_health_is_public(token_file: Path):
    # Even without token file, /health should remain public (T2 requirement).
    if token_file.exists():
        token_file.unlink()
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_protected_missing_token_returns_401(token_file: Path):
    token_file.write_text("a" * 48, encoding="utf-8")
    client = TestClient(app)
    resp = client.get("/api/v1/auth/status")
    assert resp.status_code == 401


def test_protected_wrong_token_returns_403(token_file: Path):
    token_file.write_text("correct_token_" + ("a" * 40), encoding="utf-8")
    client = TestClient(app)
    resp = client.get("/api/v1/auth/status", headers={"X-Local-Token": "wrong-token"})
    assert resp.status_code == 403


def test_protected_correct_token_returns_200(token_file: Path):
    token = "correct_token_" + ("b" * 40)
    token_file.write_text(token, encoding="utf-8")
    client = TestClient(app)
    resp = client.get("/api/v1/auth/status", headers={"X-Local-Token": token})
    assert resp.status_code == 200
    body = resp.json()
    assert body["authenticated"] is True
    assert "token" not in str(body).lower()


def test_existing_unreadable_or_invalid_token_fails_loudly(token_file: Path):
    token_file.write_text("short", encoding="utf-8")
    client = TestClient(app)
    resp = client.get("/api/v1/auth/status", headers={"X-Local-Token": "anything"})
    # Should not silently regenerate; should report service unavailable/error
    assert resp.status_code == 503
    body = resp.text.lower()
    assert "token" not in body or "local service token unavailable" in body
