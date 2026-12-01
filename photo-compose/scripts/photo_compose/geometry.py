"""Pure, deterministic geometry. No image I/O. Fully unit-testable.

Coordinate system (matches photo-render EXACTLY):
  * normalized [0,1] coordinates, origin top-left, x→right, y→down
  * crop rect = (left, top, right, bottom), 0<=left<right<=1, 0<=top<bottom<=1
  * crop fractions are applied AFTER straightening, on the EXPANDED image
  * transform order: ORIENTATION -> STRAIGHTEN(rotate) -> CROP -> (downscale)

Rotation convention (matches photo-render `_straighten_and_crop`):
  PIL `img.rotate(-angle, expand=True, BILINEAR)` => output rotated CLOCKWISE
  by `angle` degrees; exposed corners filled (photo-render: black).
  `crs:CropAngle` == `angle`. To straighten a CCW-tilted horizon by φ, set
  angle=+φ. (Rotation is applied before cropping; crop is in rotated frame.)
"""
from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

from PIL import Image

from . import siblings

# ---- types --------------------------------------------------------------- #
Crop = Tuple[float, float, float, float]          # left, top, right, bottom
Box = Tuple[float, float, float, float]          # left, top, right, bottom (normalized)

TRANSFORM_ORDER = ["orientation", "straighten", "crop", "downscale"]
COORD_SYSTEM = {
    "name": "normalized_oriented_frame",
    "origin": "top-left",
    "axes": "x right, y down",
    "units": "fraction of post-orientation, post-straighten image; 0..1",
    "crop": "left,top,right,bottom",
    "crop_applied_after_straighten": True,
    "rotation": "clockwise degrees (PIL rotate(-angle, expand=True)); crs:CropAngle",
    "orientation": "EXIF/CRS 1..8 applied before straighten",
    "matches": "photo-render pipeline.render._straighten_and_crop",
}

FULL_CROP: Crop = (0.0, 0.0, 1.0, 1.0)
EPS = 1e-9


# ---- crop clamping + mapping -------------------------------------------- #
def clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


def clamp_crop(crop: Sequence[float]) -> Crop:
    """Clamp to [0,1] and guarantee left<right, top<bottom (non-empty)."""
    l, t, r, b = (float(crop[0]), float(crop[1]), float(crop[2]), float(crop[3]))
    l, t, r, b = clamp01(l), clamp01(t), clamp01(r), clamp01(b)
    if r < l:
        l, r = r, l
    if b < t:
        t, b = b, t
    if r - l < EPS:
        if l > 0.0:
            l = max(0.0, r - EPS)
        else:
            r = min(1.0, l + EPS)
    if b - t < EPS:
        if t > 0.0:
            t = max(0.0, b - EPS)
        else:
            b = min(1.0, t + EPS)
    return (l, t, r, b)


def normalized_crop_to_pixels(crop: Sequence[float], width: int, height: int) -> Tuple[int, int, int, int]:
    """Normalized crop -> integer pixel (left, top, right, bottom), clamped.

    Mirrors photo-render rounding (`int(round(...))`) + bounds clamping.
    """
    l, t, r, b = clamp_crop(crop)
    W = max(1, int(width))
    H = max(1, int(height))
    left = int(round(l * W))
    top = int(round(t * H))
    right = int(round(r * W))
    bottom = int(round(b * H))
    right = max(right, left + 1)
    bottom = max(bottom, top + 1)
    left = max(0, min(left, W - 1))
    top = max(0, min(top, H - 1))
    right = max(1, min(right, W))
    bottom = max(1, min(bottom, H))
    if right <= left:
        right = min(W, left + 1)
    if bottom <= top:
        bottom = min(H, top + 1)
    return (left, top, right, bottom)


def pixels_to_normalized(box_px: Sequence[int], width: int, height: int) -> Crop:
    """Integer pixel box -> normalized crop."""
    W = max(1, int(width)); H = max(1, int(height))
    l, t, r, b = box_px
    return clamp_crop((l / W, t / H, r / W, b / H))


def crop_width(crop: Crop) -> float: return crop[2] - crop[0]
def crop_height(crop: Crop) -> float: return crop[3] - crop[1]


def crop_area_fraction(crop: Crop) -> float:
    return max(0.0, crop_width(crop)) * max(0.0, crop_height(crop))


def crop_aspect_ratio(crop: Crop, width: int, height: int) -> float:
    """Output width/height ratio of a normalized crop on a WxH frame."""
    pw = max(1e-9, crop_width(crop) * max(1, width))
    ph = max(1e-9, crop_height(crop) * max(1, height))
    return pw / ph


# ---- rotation ------------------------------------------------------------ #
def rotate_point(px: float, py: float, width: float, height: float, angle_deg: float) -> Tuple[float, float]:
    """Rotate point about image center by `angle_deg` CLOCKWISE (y-down).

    Matches PIL rotate(-angle). Operates on a frame WITHOUT expand; callers
    that need expand should remap into the expanded canvas (see `straightened_size`).
    """
    a = math.radians(angle_deg)
    cx = width / 2.0; cy = height / 2.0
    dx = px - cx; dy = py - cy
    # clockwise rotation in a y-down coordinate system:
    rx = dx * math.cos(a) - dy * math.sin(a)
    ry = dx * math.sin(a) + dy * math.cos(a)
    return (cx + rx, cy + ry)


def straightened_size(width: int, height: int, angle_deg: float) -> Tuple[int, int]:
    """Output size after PIL rotate(-angle, expand=True). Matches photo-render."""
    W = max(1, int(width)); H = max(1, int(height))
    if abs(angle_deg) < EPS:
        return (W, H)
    img = Image.new("RGB", (W, H), (0, 0, 0))
    out = img.rotate(-float(angle_deg), resample=Image.Resampling.BILINEAR, expand=True, fillcolor=None)
    return out.size


def max_inscribed_axis_rect(width: float, height: float, angle_deg: float) -> Tuple[float, float]:
    """Largest axis-aligned rectangle fully inside a width×height rect rotated by |angle|.

    In ORIGINAL (pre-rotation) pixel units, centered. Used to keep crops away
    from the black corners photo-render's expand-rotate exposes.
    """
    w = float(width); h = float(height)
    if w <= 0 or h <= 0:
        return (0.0, 0.0)
    a = math.radians(abs(float(angle_deg)) % 90.0)
    sin_a = abs(math.sin(a)); cos_a = abs(math.cos(a))
    if sin_a < 1e-12 or cos_a < 1e-12:
        return (w, h)
    width_is_longer = w >= h
    side_long, side_short = (w, h) if width_is_longer else (h, w)
    if side_short <= 2.0 * sin_a * cos_a * side_long or abs(sin_a - cos_a) < 1e-10:
        x = 0.5 * side_short
        wr, hr = (x / sin_a, x / cos_a) if width_is_longer else (x / cos_a, x / sin_a)
    else:
        cos_2a = cos_a * cos_a - sin_a * sin_a
        wr = (w * cos_a - h * sin_a) / cos_2a
        hr = (h * cos_a - w * sin_a) / cos_2a
    return (max(0.0, wr), max(0.0, hr))


def safe_rect_normalized(width: int, height: int, angle_deg: float) -> Crop:
    """Normalized (left,top,right,bottom) safe region inside the straightened canvas.

    The straightened canvas (PIL expand) is centered; the black-free region is
    the max inscribed axis-aligned rect centered there. Returns full frame when
    angle ~ 0.
    """
    sw, sh = straightened_size(width, height, angle_deg)
    if abs(angle_deg) < EPS:
        return FULL_CROP
    rw, rh = max_inscribed_axis_rect(width, height, angle_deg)
    l = (sw - rw) / 2.0; t = (sh - rh) / 2.0
    return clamp_crop((l / sw, t / sh, (l + rw) / sw, (t + rh) / sh))


def fit_crop_inside(crop: Crop, bounds: Crop, aspect_w_over_h: Optional[float] = None) -> Crop:
    """Clip `crop` into `bounds`; if asked, keep the output aspect (shrink as needed)."""
    l = max(crop[0], bounds[0]); t = max(crop[1], bounds[1])
    r = min(crop[2], bounds[2]); b = min(crop[3], bounds[3])
    if r - l < EPS or b - t < EPS:
        # crop entirely outside -> fall back to bounds centered
        l, t, r, b = bounds
    return clamp_crop((l, t, r, b))


def horizon_tilt_to_angle(tilt_deg: float) -> float:
    """CropAngle to apply to straighten a horizon tilted `tilt_deg`.

    `tilt_deg`>0 means content is rotated CLOCKWISE relative to level (horizon
    slopes down to the right). To straighten we rotate the image COUNTERclockwise
    => photo-render angle negative. We undo exactly the measured tilt.
    """
    return -float(tilt_deg)


# ---- protected regions (don't slice subjects) --------------------------- #
def expand_crop_to_contain(crop: Crop, regions: Sequence[Box], margin: float = 0.0) -> Crop:
    """Grow `crop` (never shrink) so every protected `region` is fully inside.

    Regions outside the frame are ignored. Result clamped to [0,1].
    """
    l, t, r, b = clamp_crop(crop)
    for reg in regions:
        rl, rt, rr, rb = clamp_crop(reg)
        if rr <= rl or rb <= rt:
            continue
        rl = max(0.0, rl - margin); rt = max(0.0, rt - margin)
        rr = min(1.0, rr + margin); rb = min(1.0, rb + margin)
        l = min(l, rl); t = min(t, rt); r = max(r, rr); b = max(b, rb)
    return clamp_crop((l, t, r, b))


def region_at_edge(reg: Box, crop: Crop = FULL_CROP, edge_tol: float = 0.02) -> bool:
    """True if a region touches/crosses the frame or crop boundary (partially cut)."""
    rl, rt, rr, rb = reg
    cl, ct, cr, cb = crop
    if rl <= cl + edge_tol or rt <= ct + edge_tol or rr >= cr - edge_tol or rb >= cb - edge_tol:
        return True
    return False


def region_inside(reg: Box, crop: Crop) -> bool:
    rl, rt, rr, rb = reg; cl, ct, cr, cb = crop
    return rl >= cl - EPS and rt >= ct - EPS and rr <= cr + EPS and rb <= cb + EPS


def region_intersection_area(reg: Box, crop: Crop) -> float:
    rl, rt, rr, rb = reg; cl, ct, cr, cb = crop
    w = max(0.0, min(rr, cr) - max(rl, cl)); h = max(0.0, min(rb, cb) - max(rt, ct))
    return w * h


# ---- output resolution --------------------------------------------------- #
def predicted_output_size(width: int, height: int, angle_deg: float, crop: Crop) -> Tuple[int, int]:
    """Predicted output (w,h) photo-render would emit BEFORE any --max-long-edge.

    Orientation must already be applied to width/height. Mirrors photo-render
    `_straighten_and_crop` + `normalized_crop_to_pixels`.
    """
    W, H = straightened_size(width, height, angle_deg)
    left, top, right, bottom = normalized_crop_to_pixels(crop, W, H)
    return (max(1, right - left), max(1, bottom - top))


def apply_straighten_crop_pil(oriented_img: Image.Image, angle_deg: float, crop: Crop):
    """Apply photo-render straighten+crop EXACTLY (reuse `_straighten_and_crop`)."""
    xmp = siblings.xmp_apply_module()
    R = siblings.render_module()
    l, t, r, b = clamp_crop(crop)
    edits = xmp.Edits(has_crop=True, crop_left=l, crop_top=t, crop_right=r, crop_bottom=b,
                      crop_angle=float(angle_deg))
    return R._straighten_and_crop(oriented_img, edits)


def orientation_of(orientation: int) -> int:
    return int(orientation) if int(orientation) in (1, 2, 3, 4, 5, 6, 7, 8) else 1


def manifest_geometry(width: int, height: int, orientation: int, angle_deg: float,
                      crop: Crop) -> dict:
    """Build the geometry block shared by manifest + XMP."""
    oriented_w, oriented_h = orientation_mod_swap(width, height, orientation)
    out_w, out_h = predicted_output_size(oriented_w, oriented_h, angle_deg, crop)
    aspect = out_w / max(1, out_h)
    straight_w, straight_h = straightened_size(oriented_w, oriented_h, angle_deg)
    return {
        "rotation_deg": round(float(angle_deg), 6),
        "crop_angle_deg": round(float(angle_deg), 6),
        "crop_normalized": {
            "left": round(crop[0], 6), "top": round(crop[1], 6),
            "right": round(crop[2], 6), "bottom": round(crop[3], 6),
            "order": "left,top,right,bottom",
        },
        "orientation": orientation_of(orientation),
        "coordinate_system": COORD_SYSTEM,
        "transform_order": TRANSFORM_ORDER,
        "crop_area_fraction": round(crop_area_fraction(crop), 6),
        "aspect_ratio": round(aspect, 6),
        "orientation_name": _orient_name(orientation_of(orientation)),
        "output_orientation": "landscape" if out_w > out_h else "portrait" if out_h > out_w else "square",
        "output_resolution": {"width": out_w, "height": out_h},
        "source_oriented_resolution": {"width": oriented_w, "height": oriented_h},
        "straightened_resolution": {"width": straight_w, "height": straight_h},
        "source_resolution": {"width": int(width), "height": int(height)},
    }


def orientation_mod_swap(width: int, height: int, orientation: int) -> Tuple[int, int]:
    if int(orientation) in (5, 6, 7, 8):
        return (int(height), int(width))
    return (int(width), int(height))


def _orient_name(o: int) -> str:
    return {1: "normal", 2: "mirror", 3: "180", 4: "mirror-v", 5: "transpose",
            6: "rot90cw", 7: "transverse", 8: "rot270cw"}.get(o, "normal")
