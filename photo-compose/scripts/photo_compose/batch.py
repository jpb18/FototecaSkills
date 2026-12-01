"""Batch runner: concurrency + resume + cache + artifacts + manifest + report."""
from __future__ import annotations

import concurrent.futures as _cf
import os
from typing import Any, Dict, List, Optional, Sequence

from . import artifacts as A
from . import geometry as G
from . import report as R
from .compose import (COMPOSITION_HEURISTICS_NOTE, HONESTY, analyze_photo,
                      build_source_index, load_cull, resolve_source, select_keepers, _stem)
from .state import load_state, params_hash, read_json, save_state, sha256_file, write_json


def run_compose(source: str, cull_dir: str, output: str, *,
                sample: int = 0, no_faces: bool = False, recursive: bool = False,
                semantic_path: Optional[str] = None, preserve_tilt: bool = False,
                min_angle_deg: float = 0.4, max_angle_deg: float = 12.0,
                min_improvement: float = 0.02, min_output_px: int = 800,
                min_output_dim: int = 600, min_crop_area: float = 0.30, min_keep: float = 0.55,
                allow_aspect_change: bool = False, aspect_choices: Sequence[str] = ("keep",),
                analysis_max_dim: int = 1200, workers: int = 4, resume: bool = True,
                force: bool = False, emit_previews: bool = True,
                merged_develop_dir: Optional[str] = None,
                automatic: bool = False) -> Dict[str, Any]:
    """Analyze keepers; write XMP + manifest + interactive report. Resume + cache."""
    source = os.path.abspath(source)
    output = os.path.abspath(output)
    os.makedirs(output, exist_ok=True)
    if not os.path.isdir(source):
        raise FileNotFoundError(f"source folder not found: {source}")

    scores = load_cull(cull_dir)
    keepers = select_keepers(scores)
    if sample and sample > 0:
        keepers = keepers[:sample]
    if not keepers:
        raise ValueError("no photo-cull keepers (is_keeper==true); run photo-cull first")

    semantic_map = read_json(semantic_path) or {} if semantic_path else {}
    if isinstance(semantic_map, list):
        semantic_map = {str(s.get("stem") or s.get("id")): s for s in semantic_map if isinstance(s, dict)}
    per_stem = semantic_map.get("per_stem", semantic_map) if isinstance(semantic_map, dict) else {}

    index = build_source_index(source, recursive, output)
    params = {"min_angle_deg": min_angle_deg, "max_angle_deg": max_angle_deg,
              "min_improvement": min_improvement, "min_output_px": min_output_px,
              "min_output_dim": min_output_dim, "min_crop_area": min_crop_area,
              "min_keep": min_keep, "allow_aspect_change": allow_aspect_change,
              "aspect_choices": list(aspect_choices), "analysis_max_dim": analysis_max_dim,
              "preserve_tilt": preserve_tilt, "no_faces": no_faces, "version": 2}
    p_hash = params_hash(params)
    state = load_state(output)
    completed = state.setdefault("completed", {})
    sem_hash = params_hash(per_stem)

    work_items = []
    for rec in keepers:
        src = resolve_source(rec, source, index, recursive)
        stem = rec.get("asset_id") or _stem(str(rec.get("file", "")))
        work_items.append((rec, src, stem))

    def process(item):
        rec, src, stem = item
        if src is None:
            return {"stem": stem, "error": f"source not found for cull record '{rec.get('file')}'", "original_path": None}
        try:
            src_sha = sha256_file(src)
            sem = per_stem.get(stem) or per_stem.get(str(rec.get("file", ""))) or {}
            merged_base = None
            if merged_develop_dir:
                candidate = os.path.join(merged_develop_dir, stem + ".xmp")
                if os.path.isfile(candidate):
                    merged_base = candidate
                elif automatic:
                    raise FileNotFoundError(f"develop XMP missing: {candidate}")
            item_params_hash = params_hash({"p": p_hash, "sem": sem, "automatic": automatic,
                                           "faces": rec.get("face"),
                                           "emit_previews": emit_previews,
                                           "base": sha256_file(merged_base) if merged_base else None})
            prev = completed.get(stem)
            if resume and not force and prev and prev.get("src_sha256") == src_sha \
                    and prev.get("params_hash") == item_params_hash and prev.get("record") \
                    and all(os.path.isfile(path) for path in prev.get("artifacts", {}).values()):
                cached = dict(prev["record"])
                cached["cached"] = True
                return {"record": cached, "artifacts": prev["artifacts"], "cached": True}
            res = analyze_photo(src, rec, semantic=sem, analysis_max_dim=analysis_max_dim,
                                preserve_tilt=preserve_tilt, min_angle_deg=min_angle_deg,
                                max_angle_deg=max_angle_deg, min_improvement=min_improvement,
                                min_output_px=min_output_px, min_output_dim=min_output_dim,
                                min_crop_area=min_crop_area, min_keep=min_keep,
                                allow_aspect_change=allow_aspect_change, aspect_choices=aspect_choices,
                                detect_faces_flag=not no_faces, prefer_clean_edges=automatic)
            paths = {}
            if emit_previews:
                paths = A.emit_for_record(output, res, merged_develop_xmp=merged_base, automatic=automatic)
            record = res["record"]; record["cached"] = False
            return {"record": record, "artifacts": paths, "cached": False,
                    "_state": {"src_sha256": src_sha, "params_hash": item_params_hash,
                               "record": record, "artifacts": paths}}
        except Exception as exc:
            return {"stem": stem, "error": f"{type(exc).__name__}: {exc}", "original_path": src}

    workers = max(1, int(workers))
    if workers > 1 and len(work_items) > 1:
        with _cf.ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(process, work_items))
    else:
        results = [process(it) for it in work_items]

    records: List[Dict[str, Any]] = []
    artifact_paths: Dict[str, dict] = {}
    errors = []
    for (rec, src, stem), out in zip(work_items, results):
        if out.get("error"):
            errors.append({"stem": stem, "error": out["error"]}); continue
        records.append(out["record"]); artifact_paths[stem] = out.get("artifacts", {})
        if out.get("_state"):
            completed[stem] = out["_state"]
        save_state(output, state)   # checkpoint; resume after interruption

    records.sort(key=lambda r: r["stem"])
    changed = sum(1 for r in records if r.get("changed"))
    needs_review = sum(1 for r in records if r.get("needs_manual_review"))
    meta = {"source": source, "cull": os.path.abspath(cull_dir), "keepers": len(keepers),
            "analyzed": len(records), "errors": len(errors), "changed": changed,
            "needs_review": needs_review, "params": params, "honesty": HONESTY,
            "composition_heuristics_note": COMPOSITION_HEURISTICS_NOTE}
    manifest = {"schema_version": 1, "tool": "photo-compose", "schema": _manifest_schema(),
                "meta": meta, "records": records, "errors": errors,
                "artifacts": artifact_paths, "honesty": HONESTY}
    write_json(os.path.join(output, "compose-manifest.json"), manifest)
    write_json(os.path.join(output, "meta.json"), meta)
    report_path = R.build_report(output, records, meta)
    write_json(os.path.join(output, "semantic-template.json"), _semantic_template(records))
    save_state(output, state)
    return {"manifest": os.path.join(output, "compose-manifest.json"), "report": report_path,
            "counts": {"keepers": len(keepers), "analyzed": len(records), "changed": changed,
                       "needs_review": needs_review, "errors": len(errors)},
            "xmp_dir": os.path.join(output, "xmp"), "errors": errors}


def _semantic_template(records: List[Dict[str, Any]]) -> dict:
    return {"schema_version": 1,
            "instructions": ("Multimodal agent: inspect previews (EXIF-corrected) + geometry; "
                             "fill per-stem semantic judgments. Deterministic code keeps coords."),
            "per_stem": {r["stem"]: {"scene": None, "intentional_tilt": None, "symmetry": None,
                                     "focal_elements": [], "protected_regions": [], "confidence": None,
                                     "needs_manual_review": None, "notes": ""} for r in records}}


def _manifest_schema() -> dict:
    return {
        "id": "stem", "original_path": "absolute source path (read-only; never modified)",
        "rotation_deg": "crs:CropAngle; clockwise; applied after orientation, before crop",
        "crop_normalized": "left,top,right,bottom in [0,1], oriented+straightened frame",
        "coordinate_system": G.COORD_SYSTEM, "transform_order": G.TRANSFORM_ORDER,
        "orientation": "EXIF/CRS 1..8 applied first", "aspect_ratio": "output w/h",
        "output_resolution": "width,height px before any downscale",
        "focal_elements": "list; type not assumed; box normalized; gaze; protect",
        "before_score": "composition score original", "after_score": "composition score selected",
        "confidence": "0..1", "rationale": "human-readable", "alternatives": "all candidates incl original",
        "needs_manual_review": "bool", "changed": "bool", "non_destructive": True, "reversible": True,
    }
