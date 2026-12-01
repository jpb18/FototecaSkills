"""Write previews (EXIF-corrected before / after / overlay) + XMP. Read-only sources."""
from __future__ import annotations

import os
from typing import Tuple

import cv2
import numpy as np
from PIL import Image

from . import geometry as G
from . import xmp_merge as X

PREVIEW_WIDTH = 1200


def _save_jpg(img: Image.Image, dest: str, width: int = PREVIEW_WIDTH) -> str:
    im = img.convert("RGB")
    if im.size[0] > width:
        h = max(1, round(im.size[1] * width / im.size[0]))
        im = im.resize((width, h), Image.Resampling.LANCZOS)
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    im.save(dest, "JPEG", quality=88, optimize=True)
    return dest


def write_overlay(oriented: Image.Image, stem: str, dest: str, *, angle_deg: float, crop: G.Crop,
                  horizon_tilt=None, focal=None, saliency_center=None) -> str:
    """Overlay: straightened image + crop rectangle + horizon + focal boxes + center."""
    R = _render_module()
    straightened = oriented
    if abs(angle_deg) > 1e-9:
        straightened = oriented.rotate(-angle_deg, resample=Image.Resampling.BILINEAR, expand=True, fillcolor=None)
    arr = np.asarray(straightened.convert("RGB")).copy()
    h, w = arr.shape[:2]
    img = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    # crop rectangle on straightened frame
    l, t, r, b = G.clamp_crop(crop)
    p0 = (int(round(l * w)), int(round(t * h))); p1 = (int(round(r * w)), int(round(b * h)))
    cv2.rectangle(img, p0, p1, (0, 220, 0), max(2, w // 400))
    # dim outside crop
    mask = np.zeros((h, w), np.uint8); mask[p0[1]:p1[1], p0[0]:p1[0]] = 255
    dim = (img * 0.45).astype(np.uint8); img = np.where(mask[..., None] == 255, img, dim)
    # horizon line
    if horizon_tilt is not None:
        import math
        ang = math.radians(horizon_tilt); cx = w / 2; cy = h / 2; L = w
        dx = L * math.cos(ang); dy = L * math.sin(ang)
        cv2.line(img, (int(cx - dx), int(cy - dy)), (int(cx + dx), int(cy + dy)), (0, 200, 255), max(1, w // 600))
    # saliency center
    if saliency_center is not None:
        cv2.circle(img, (int(saliency_center[0] * w), int(saliency_center[1] * h)), max(4, w // 150), (255, 0, 255), -1)
    # thirds grid
    for k in (1, 2):
        cv2.line(img, (int(w * k / 3), 0), (int(w * k / 3), h), (200, 200, 200), 1)
        cv2.line(img, (0, int(h * k / 3)), (w, int(h * k / 3)), (200, 200, 200), 1)
    out = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    return _save_jpg(Image.fromarray(out), dest)


def _render_module():
    from . import siblings
    return siblings.render_module()


def emit_for_record(out_dir: str, res: dict, *, merged_develop_xmp=None, automatic=False) -> dict:
    """Write before/after/overlay previews + geometry XMP + (optional) merged XMP."""
    stem = res["record"]["stem"]
    previews_dir = os.path.join(out_dir, "previews")
    xmp_dir = os.path.join(out_dir, "xmp")
    best = res["best"]; orientation = res["orientation"]
    analysis = res["analysis"]
    rec = res["record"]
    angle, crop, changed = best.angle_deg, best.crop, rec["changed"]
    use_original = automatic and rec["needs_manual_review"]
    if use_original:
        angle, crop, changed = 0.0, G.FULL_CROP, False
        rec["automatic_geometry"] = "original_framing"
    os.makedirs(previews_dir, exist_ok=True); os.makedirs(xmp_dir, exist_ok=True)

    before_p = _save_jpg(analysis, os.path.join(previews_dir, f"{stem}_before.jpg"))
    after_p = _save_jpg(analysis if use_original else res["render_after"],
                        os.path.join(previews_dir, f"{stem}_after.jpg"))
    overlay_p = write_overlay(
        analysis, stem, os.path.join(previews_dir, f"{stem}_overlay.jpg"),
        angle_deg=angle, crop=crop, horizon_tilt=res.get("horizon_tilt"),
        saliency_center=res["record"]["saliency"]["center_of_mass"])

    xmp_p = X.write_geometry_xmp(
        os.path.join(xmp_dir, f"{stem}.xmp"), angle, crop, orientation,
        has_crop=changed, extra_note=rec["rationale"][:200])
    paths = {"before": before_p, "after": after_p, "overlay": overlay_p, "xmp": xmp_p}

    if merged_develop_xmp is not None:
        merged_dir = os.path.join(out_dir, "xmp-merged")
        os.makedirs(merged_dir, exist_ok=True)
        mp = X.merge_into_xmp(merged_develop_xmp, os.path.join(merged_dir, f"{stem}.xmp"),
                              angle, crop, orientation, has_crop=changed)
        paths["xmp_merged"] = mp
    return paths
