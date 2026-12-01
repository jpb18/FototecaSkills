"""Resume/checkpoint + cache. `.state.json` + per-photo cache. No secrets."""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Optional

STATE_FILENAME = ".state.json"


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def params_hash(params: dict) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def load_state(out_dir: str) -> dict:
    p = os.path.join(out_dir, STATE_FILENAME)
    try:
        with open(p, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"schema_version": 1, "tool": "photo-compose", "completed": {}}


def save_state(out_dir: str, state: dict) -> None:
    os.makedirs(out_dir, exist_ok=True)
    tmp = os.path.join(out_dir, STATE_FILENAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp, os.path.join(out_dir, STATE_FILENAME))


def write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def read_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except OSError:
        return default
    except ValueError as exc:
        # a malformed file must fail loudly instead of being silently ignored
        raise ValueError(f"malformed JSON in {path}: {exc}") from exc
