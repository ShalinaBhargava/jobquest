"""Config loading. Settings are JSON, category rules are YAML, both hot-reloaded on read."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"

# Both are overridable by environment variable so a test run can be pointed at a scratch
# database and a credential-free config. Without this a test that truncates a table would
# truncate the real one.
DATA_DIR = Path(os.environ.get("JOBQUEST_DATA_DIR") or ROOT / "data")
SETTINGS_PATH = CONFIG_DIR / "settings.json"
SECRETS_PATH = Path(os.environ.get("JOBQUEST_SECRETS") or CONFIG_DIR / "secrets.json")
CATEGORIES_PATH = CONFIG_DIR / "categories.yaml"

_cache: dict[str, tuple[float, Any]] = {}


def _load_cached(path: Path, loader) -> Any:
    """Reload the file only when its mtime changes, so edits take effect without a restart."""
    mtime = path.stat().st_mtime
    hit = _cache.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    with path.open("r", encoding="utf-8") as fh:
        value = loader(fh)
    _cache[str(path)] = (mtime, value)
    return value


def _merge(base: dict, overlay: dict) -> dict:
    """Recursive overlay, so secrets.json can fill in one key without restating a block."""
    out = dict(base)
    for k, v in overlay.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def settings() -> dict:
    """settings.json, with config/secrets.json layered on top if it exists.

    Credentials (IMAP app password, the calendar's secret URL) belong in secrets.json so
    the main config stays safe to share or copy around.
    """
    base = _load_cached(SETTINGS_PATH, json.load)
    if SECRETS_PATH.exists():
        try:
            return _merge(base, _load_cached(SECRETS_PATH, json.load))
        except (json.JSONDecodeError, OSError) as exc:
            import logging
            logging.getLogger("jobquest.config").warning(
                "config/secrets.json could not be read (%s) - ignoring it", exc
            )
    return base


def get(dotted: str, default=None):
    """settings lookup by dotted path, e.g. get('llm.model')."""
    node: Any = settings()
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def rules() -> dict:
    return _load_cached(CATEGORIES_PATH, yaml.safe_load)


def categories() -> dict:
    return rules().get("categories", {})


def productive_categories() -> set[str]:
    return {k for k, v in categories().items() if v.get("productive")}


def category_colors() -> dict[str, str]:
    return {k: v.get("color", "#5b6472") for k, v in categories().items()}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "inbox").mkdir(parents=True, exist_ok=True)
