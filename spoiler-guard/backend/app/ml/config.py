"""Load JSON model configurations without importing optional ML runtimes.

The shipped configuration files live in ``app/ml/configs``. They are plain data
so that a training job can be described, reviewed, and version controlled
before any model library is installed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG_DIR = Path(__file__).resolve().parent / "configs"


class ConfigError(ValueError):
    """Raised when a model configuration is missing or malformed."""


def load_config_file(path: str | Path) -> dict[str, Any]:
    config_path = Path(path)
    if not config_path.is_absolute() and not config_path.exists():
        config_path = CONFIG_DIR / config_path
    if not config_path.is_file():
        raise ConfigError(f"model config not found: {config_path}")
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # pragma: no cover - defensive
        raise ConfigError(f"invalid JSON in model config: {config_path}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"model config must be a JSON object: {config_path}")
    return data


def load_named_config(name: str) -> dict[str, Any]:
    """Load ``name`` or ``name.json`` from the shipped config directory."""

    candidate = name if name.endswith(".json") else f"{name}.json"
    return load_config_file(CONFIG_DIR / candidate)


def available_configs() -> list[str]:
    if not CONFIG_DIR.is_dir():
        return []
    return sorted(path.name for path in CONFIG_DIR.glob("*.json"))


__all__ = [
    "CONFIG_DIR",
    "ConfigError",
    "available_configs",
    "load_config_file",
    "load_named_config",
]
