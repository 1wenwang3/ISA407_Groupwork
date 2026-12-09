"""进度感知检测的接口级测试：验证秒级进度确实从请求一路传到判定结果。"""

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app


def _headers(tmp_path, monkeypatch) -> dict[str, str]:
    token = "progress_" + ("y" * 40)
    token_file = tmp_path / ".local_service_token"
    token_file.write_text(token, encoding="utf-8")
    monkeypatch.setattr(settings, "local_token_path", str(token_file))
    return {"X-Local-Token": token}


def _item(text: str, video_time_ms: int | None, client_id: str = "c-1") -> dict:
    return {
        "client_id": client_id,
        "client_id_source": "client_generated",
        "source_type": "danmaku",
        "text": text,
        "ep_id": "204577",
        "cid": "36003632",
        "collected_at_ms": 1000,
        "video_time_ms": video_time_ms,
    }


def test_missing_episode_no_stays_pending(tmp_path, monkeypatch):
    """不传集号时保持旧行为，扩展端按不可遮处理。"""
    headers = _headers(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.post(
        "/api/v1/detect/batch",
        headers=headers,
        json={"items": [_item("凶手是那个幸存者", 900_000)]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["pending_count"] == 1
    assert body["results"][0]["status"] == "pending"


def test_reveal_ahead_is_masked_with_second_level_time(tmp_path, monkeypatch):
    """第 9 集 30:00 时提到第 9 集 39:21 才揭晓的内容 -> 判剧透并给出揭晓时刻。"""
    headers = _headers(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.post(
        "/api/v1/detect/batch",
        headers=headers,
        json={
            "episode_no": 9,
            "items": [_item("查明连环杀手是第8集火灾幸存者高濑文人", 1800_000)],
        },
    )
    result = resp.json()["results"][0]
    assert result["status"] == "ok"
    assert result["is_spoiler"] is True
    assert result["spoiler_time_ms"] == 2361_000
    assert "ahead_in_episode" in result["reason"]


def test_already_revealed_is_not_masked(tmp_path, monkeypatch):
    """同一个内容，看到 40:00（已过揭晓点）就不该再遮。"""
    headers = _headers(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.post(
        "/api/v1/detect/batch",
        headers=headers,
        json={
            "episode_no": 9,
            "items": [_item("查明连环杀手是第8集火灾幸存者高濑文人", 2400_000)],
        },
    )
    result = resp.json()["results"][0]
    assert result["status"] == "ok"
    assert result["is_spoiler"] is False
    assert "already_revealed" in result["reason"]


def test_cross_episode_never_unmasks_in_current_video(tmp_path, monkeypatch):
    """第 1 集就说到第 9 集才揭晓的内容 -> 本集内永远不放开的哨兵值。"""
    headers = _headers(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.post(
        "/api/v1/detect/batch",
        headers=headers,
        json={
            "episode_no": 1,
            "items": [_item("查明连环杀手是第8集火灾幸存者高濑文人", 60_000)],
        },
    )
    result = resp.json()["results"][0]
    assert result["is_spoiler"] is True
    assert result["spoiler_time_ms"] == 10_000_000_000
    assert "cross_episode" in result["reason"]


def test_unrelated_text_is_not_masked(tmp_path, monkeypatch):
    headers = _headers(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.post(
        "/api/v1/detect/batch",
        headers=headers,
        json={"episode_no": 3, "items": [_item("这集的配乐真好听", 600_000)]},
    )
    result = resp.json()["results"][0]
    assert result["is_spoiler"] is False
    assert result["status"] == "ok"