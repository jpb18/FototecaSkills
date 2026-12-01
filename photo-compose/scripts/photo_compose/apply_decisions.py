"""Apply persisted review decisions (accept/reject/adjust) -> regenerate XMP + manifest.

Reads compose-manifest.json + compose-decisions.json. Re-loads source read-only.
Rejected photos -> identity geometry (no crop; no straighten). Adjusted ->
explicit angle + normalized crop. Outputs a NEW applied/ directory; inputs intact.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from . import geometry as G
from . import orientation as O
from . import state as ST
from . import xmp_merge as X

MANIFEST_FILENAME = "compose-manifest.json"


def _norm_decisions(data: Any) -> List[dict]:
    if isinstance(data, dict):
        return list(data.get("decisions") or [])
    if isinstance(data, list):
        return data
    return []


def apply_decisions(out_dir: str, decisions_path: str, dest_dir: Optional[str] = None,
                    merged_develop_dir: Optional[str] = None) -> dict:
    manifest = ST.read_json(os.path.join(out_dir, MANIFEST_FILENAME)) or {}
    records = manifest.get("records") or manifest.get("photos") or []
    decisions = _norm_decisions(ST.read_json(decisions_path))
    by_stem = {str(d.get("stem")): d for d in decisions if d.get("stem")}

    dest = dest_dir or os.path.join(out_dir, "applied")
    xmp_dir = os.path.join(dest, "xmp"); merged_dir = os.path.join(dest, "xmp-merged")
    os.makedirs(xmp_dir, exist_ok=True); os.makedirs(merged_dir, exist_ok=True)

    applied_records = []
    for rec in records:
        stem = rec["stem"]
        d = by_stem.get(stem, {})
        decision = d.get("decision", "accept")
        angle = rec["rotation_deg"]; crop = _crop_tuple(rec["crop_normalized"]); orientation = rec["orientation"]["code"]
        changed = rec["changed"]
        if decision == "reject":
            angle = 0.0; crop = G.FULL_CROP; changed = False
        elif decision == "adjust":
            angle = float(d.get("angle_deg", angle))
            if isinstance(d.get("crop"), dict):
                c = d["crop"]
                crop = G.clamp_crop((c.get("left", crop[0]), c.get("top", crop[1]),
                                     c.get("right", crop[2]), c.get("bottom", crop[3])))
            changed = (angle != 0.0 or crop != G.FULL_CROP)
        elif decision == "accept":
            pass
        else:
            decision = "accept"

        # re-emit XMP with effective geometry
        xmp_dest = os.path.join(xmp_dir, f"{stem}.xmp")
        X.write_geometry_xmp(xmp_dest, angle, crop, orientation, has_crop=changed,
                             extra_note=f"decision={decision}")
        out = {"stem": stem, "decision": decision, "angle_deg": round(angle, 6),
               "crop": _crop_dict(crop), "orientation": orientation, "changed": changed,
               "xmp": xmp_dest}
        if merged_develop_dir:
            base = os.path.join(merged_develop_dir, f"{stem}.xmp")
            mp = X.merge_into_xmp(base if os.path.isfile(base) else None,
                                  os.path.join(merged_dir, f"{stem}.xmp"),
                                  angle, crop, orientation, has_crop=changed)
            out["xmp_merged"] = mp
        applied_records.append(out)

    summary = {"schema_version": 1, "tool": "photo-compose", "applied": applied_records,
               "counts": {"total": len(applied_records),
                          "accepted": sum(1 for a in applied_records if a["decision"] == "accept"),
                          "rejected": sum(1 for a in applied_records if a["decision"] == "reject"),
                          "adjusted": sum(1 for a in applied_records if a["decision"] == "adjust")}}
    ST.write_json(os.path.join(dest, "applied-decisions.json"), summary)
    return summary


def _crop_tuple(cn: dict) -> G.Crop:
    return G.clamp_crop((cn.get("left", 0.0), cn.get("top", 0.0), cn.get("right", 1.0), cn.get("bottom", 1.0)))


def _crop_dict(c: G.Crop) -> dict:
    return {"left": round(c[0], 6), "top": round(c[1], 6), "right": round(c[2], 6), "bottom": round(c[3], 6)}
