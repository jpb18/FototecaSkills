"""Load and filter the photo-cull results.

photo-cull writes one record per photo to ``scores.json`` with the keys
``file``, ``frame``, ``exif``, ``metrics``, ``face``, ``category``,
``score``, ``is_keeper``, ``is_duplicate``, ``duplicate_of``, ``burst``,
``cluster``. This module loads that file and selects the subset of photos to
develop.

Selection strategies (see run_pipeline.py for the CLI flags):
  * ``keepers``      - only photos that are the "head" of their near-duplicate
                       group (``is_keeper == True``). This is the default: it
                       develops one photo per moment.
  * ``category``     - only photos whose final category equals the requested
                       value (e.g. "KEEP", "REVIEW").
  * ``files``        - an explicit list of filenames (manual selection).
  * ``all``          - every photo in the cull output.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_cull_results(scores_path: str,
                      metadata_path: Optional[str] = None) -> Dict[str, Any]:
    """Load photo-cull's scores.json (and metadata.json if present)."""
    scores = _load_json(scores_path)
    metadata = _load_json(metadata_path) if metadata_path and os.path.exists(metadata_path) else {}
    if not isinstance(scores, list):
        raise ValueError(f"scores.json is not a list of records: {scores_path}")
    return {"scores": scores, "metadata": metadata, "scores_path": scores_path}


def _stem_to_name(name: str) -> str:
    """Return the filename without extension (case-insensitive match)."""
    return name.lower().rsplit(".", 1)[0]


def automatic_keepers(scores: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep eligible group leaders, including legacy records without a category."""
    selected = [r for r in scores if isinstance(r, dict) and r.get("is_keeper") is True
                and r.get("category") in (None, "KEEP", "REVIEW")]
    for row in selected:
        asset = row.get("asset_id")
        if asset is not None and (not isinstance(asset, str) or asset in {"", ".", ".."}
                                  or any(char in asset for char in "/\\:")):
            raise ValueError(f"invalid capture asset_id: {asset!r}")
    return selected


def select_photos(scores: List[Dict[str, Any]],
                  strategy: str = "keepers",
                  category: Optional[str] = None,
                  files: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Return the selected subset of photo records.

    ``strategy`` is one of: "keepers", "category", "files", "all".
    """
    if strategy == "keepers":
        return [r for r in scores if r.get("is_keeper")]
    if strategy == "category":
        if not category:
            raise ValueError("category strategy requires a category value")
        return [r for r in scores if r.get("category") == category]
    if strategy == "files":
        if not files:
            raise ValueError("files strategy requires a list of filenames")
        wanted = {_stem_to_name(f) for f in files}
        return [r for r in scores if _stem_to_name(r["file"]) in wanted]
    if strategy == "all":
        return list(scores)
    raise ValueError(f"unknown strategy: {strategy}")


def select_with_source_dir(scores: List[Dict[str, Any]],
                           strategy: str,
                           category: Optional[str],
                           files: Optional[List[str]],
                           source_dir: str) -> List[Dict[str, Any]]:
    """Select photos and drop any whose source file is missing."""
    sel = select_photos(scores, strategy, category, files)
    out = []
    missing = []
    for r in sel:
        src = os.path.join(source_dir, r["file"])
        if os.path.exists(src):
            out.append(r)
        else:
            missing.append(r["file"])
    if missing:
        print(f"  [warn] {len(missing)} selected files not found in {source_dir}: {missing[:10]}")
    return out
