"""Deterministic JSON writing + photo-export `.state.json` (resume/reuse; no secrets)."""
from __future__ import annotations

import json
import os
from typing import Any

from . import config as C


def write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def read_json(path: str) -> Any | None:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def state_path(work_dir: str) -> str:
    return os.path.join(os.path.abspath(work_dir), C.STATE_FILENAME)


def load_state(work_dir: str) -> dict:
    data = read_json(state_path(work_dir))
    return data if isinstance(data, dict) else {}


def save_state(work_dir: str, state: dict) -> None:
    write_json(state_path(work_dir), state)
