"""Settings: config/settings.yaml (defaults) + data/settings.override.yaml (UI changes) + .env."""
from __future__ import annotations

import copy
import logging
import os
import threading
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
MODELS_DIR = ROOT / "models"
LOG_DIR = DATA_DIR / "logs"

DATA_DIR.mkdir(exist_ok=True)
LOG_DIR.mkdir(exist_ok=True)

load_dotenv(ROOT / ".env")

_ENV_OVERRIDES = {
    "NV_OLLAMA_URL": "brain.ollama_url",
    "NV_MODEL": "brain.model",
    "NV_PORT": "server.port",
}


def _deep_merge(base: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


class Settings:
    """Dotted-path access to merged settings. Thread-safe writes go to the override file."""

    def __init__(self, defaults_path: Path | None = None, override_path: Path | None = None):
        self.defaults_path = defaults_path or CONFIG_DIR / "settings.yaml"
        self.override_path = override_path or DATA_DIR / "settings.override.yaml"
        self._lock = threading.Lock()
        self.reload()

    def reload(self) -> None:
        data = yaml.safe_load(self.defaults_path.read_text(encoding="utf-8")) or {}
        self._overrides: dict = {}
        if self.override_path.exists():
            self._overrides = yaml.safe_load(self.override_path.read_text(encoding="utf-8")) or {}
            _deep_merge(data, copy.deepcopy(self._overrides))
        for env, path in _ENV_OVERRIDES.items():
            if os.getenv(env):
                val: Any = os.environ[env]
                if val.isdigit():
                    val = int(val)
                self._set_in(data, path, val)
        self.data = data

    @staticmethod
    def _set_in(d: dict, path: str, value: Any) -> None:
        keys = path.split(".")
        for k in keys[:-1]:
            d = d.setdefault(k, {})
        d[keys[-1]] = value

    def get(self, path: str, default: Any = None) -> Any:
        cur: Any = self.data
        for k in path.split("."):
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur

    def set(self, path: str, value: Any, persist: bool = True) -> None:
        with self._lock:
            self._set_in(self.data, path, value)
            if persist:
                self._set_in(self._overrides, path, value)
                self.override_path.write_text(yaml.safe_dump(self._overrides, sort_keys=False), encoding="utf-8")

    def section(self, name: str) -> dict:
        return copy.deepcopy(self.data.get(name, {}))


def load_aliases() -> dict:
    p = CONFIG_DIR / "aliases.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    data.setdefault("apps", {})
    data["folders"] = data.get("folders") or {}
    return data


def resolve_path(p: str) -> Path:
    path = Path(os.path.expandvars(os.path.expanduser(p)))
    return path if path.is_absolute() else ROOT / path


settings = Settings()


def setup_logging(level: int = logging.INFO, console: bool = False) -> None:
    root = logging.getLogger()
    if any(getattr(h, "_nv", False) for h in root.handlers):
        return
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    from logging.handlers import RotatingFileHandler

    fh = RotatingFileHandler(LOG_DIR / "nv.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    fh._nv = True  # type: ignore[attr-defined]
    root.addHandler(fh)
    if console:
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        ch._nv = True  # type: ignore[attr-defined]
        root.addHandler(ch)
    for noisy in ("httpx", "httpcore", "primp", "urllib3", "trafilatura", "comtypes", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
