"""`merge`: fold photo-compose geometry + photo-develop tonal XMP into one XMP dir.

Reads geometry from photo-compose XMP (crs HasCrop/Crop*/CropAngle/Orientation)
and tonal fields from photo-develop XMP, emits merged NEW files. Inputs read-
only. Reuses photo-render `xmp_apply.parse_xmp`. Not reimplementing develop.
"""
from __future__ import annotations

import os
from typing import Optional

from . import geometry as G
from . import siblings
from . import xmp_merge as X


def _geom_from_xmp(xmp_path: str):
    xmp = siblings.xmp_apply_module()
    doc = xmp.parse_xmp(xmp_path)
    e = doc.edits
    crop = G.clamp_crop((e.crop_left, e.crop_top, e.crop_right, e.crop_bottom))
    return (float(e.crop_angle or 0.0), crop, int(e.orientation or 1), bool(e.has_crop))


def merge_dirs(compose_xmp_dir: str, develop_xmp_dir: Optional[str], out_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    xmp = siblings.xmp_apply_module()
    merged = []
    if not os.path.isdir(compose_xmp_dir):
        raise FileNotFoundError(f"compose xmp dir not found: {compose_xmp_dir}")
    for name in sorted(os.listdir(compose_xmp_dir)):
        if not name.lower().endswith(".xmp"):
            continue
        stem = name[:-4]
        cpath = os.path.join(compose_xmp_dir, name)
        angle, crop, orientation, has_crop = _geom_from_xmp(cpath)
        base = None
        if develop_xmp_dir:
            cand = os.path.join(develop_xmp_dir, name)
            if os.path.isfile(cand):
                base = cand
            else:
                # photo-render stem match (any inner ext)
                for d in sorted(os.listdir(develop_xmp_dir)):
                    if d.lower().endswith(".xmp") and d[:-4].split(".")[0].casefold() == stem.casefold():
                        base = os.path.join(develop_xmp_dir, d); break
        dest = os.path.join(out_dir, name)
        X.merge_into_xmp(base, dest, angle, crop, orientation, has_crop=has_crop)
        merged.append({"stem": stem, "compose": cpath, "base": base, "output": dest,
                       "angle_deg": angle, "crop": list(crop), "orientation": orientation, "has_crop": has_crop})
    return {"merged": merged, "count": len(merged), "out_dir": out_dir}
