"""秒级进度判定的单元测试（不依赖检索模型与聊天模型）。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nlp_core.阶段判定 import (
    event_unlock_sec,
    load_stages,
    locate_stages,
    should_mask,
    unlock_sec,
)


def test_cross_episode_always_masked():
    # 第 9 集的内容，观众只看到第 8 集：无论秒数多大都要遮
    assert should_mask(9, 60, 8, 99999) is True


def test_past_episode_never_masked():
    assert should_mask(7, 3000, 9, 0) is False


def test_same_episode_second_level():
    # 第 9 集 39 分 21 秒揭晓：看到 35 分钟时仍要遮，看到 39 分 30 秒放开
    assert should_mask(9, 2361, 9, 2100) is True
    assert should_mask(9, 2361, 9, 2370) is False


def test_whole_episode_watched_unmasks():
    # position_second 省略 = 该集已看完
    assert should_mask(9, 2361, 9, None) is False


def test_continuation_follows_event_first_trigger():
    stages = load_stages()
    continuation = [s for s in stages if s["stage_type"] == "延续"][0]
    same_event = [s for s in stages if s["event_id"] == continuation["event_id"]]
    earliest = min(s["trigger_sec"] for s in same_event)
    assert unlock_sec(continuation, stages) == earliest


def test_event_level_uses_last_trigger():
    stages = load_stages()
    assert event_unlock_sec("E0905", stages) == 2407


def test_locate_stages_finds_label():
    stages = load_stages()
    text = "查到字母表闪现，原来凶手是他"
    spans = locate_stages(text, stages, {"E0905"})
    assert spans and spans[0]["stage_id"] == "E0905-S1"
    assert spans[0]["quote"] == "字母表闪现"
    assert spans[0]["trigger_sec"] == 2287