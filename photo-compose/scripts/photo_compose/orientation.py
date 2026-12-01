"""EXIF orientation handling — reuse photo-render's exact semantics.

photo-render applies orientation FIRST (XMP crs:Orientation/tiff:Orientation
if present, else source EXIF/rawpy flip), THEN straighten, THEN crop. We mirror
that exactly so normalized crop coordinates line up with what photo-render
renders. Originals are only read.
"""
from __future__ import annotations

from typing import Tuple

from PIL import Image

from . import siblings

ORIENTATIONS = (1, 2, 3, 4, 5, 6, 7, 8)

# EXIF orientation -> human description
DESCRIPTIONS = {
    1: "normal",
    2: "mirrored horizontal",
    3: "rotated 180",
    4: "mirrored vertical",
    5: "mirrored horizontal + rotated 270 CW",
    6: "rotated 90 CW",
    7: "mirrored horizontal + rotated 90 CW",
    8: "rotated 270 CW",
}


def render_module():
    return siblings.render_module()


def source_orientation(source_path: str) -> int:
    """Effective source orientation code (1..8) photo-render would use.

    RAW -> rawpy sizes.flip mapping (reuse photo-render `_raw_flip`);
    image -> PIL EXIF tag 274. Unknown -> 1. Never raises.
    """
    R = render_module()
    cfg = siblings.render_config_module()
    ext = _ext(source_path)
    try:
        if ext in cfg.RAW_EXTS:
            code = int(R._raw_flip(source_path))
        else:
            with Image.open(source_path) as im:
                exif = im.getexif()
                code = int(exif.get(274, 1) or 1)
    except Exception:
        code = 1
    return code if code in ORIENTATIONS else 1


def _ext(path: str) -> str:
    return path[path.rfind("."):].lower() if "." in path else ""


def load_oriented(source_path: str, orientation_override=None,
                  max_dim: int = 0) -> Tuple[Image.Image, int, Tuple[int, int]]:
    """Return (oriented RGB PIL image, orientation_code, original_size).

    Uses photo-render `_load_source_rgb` (RAW decode reuse) + `_apply_orientation`.
    `original_size` is the pre-orientation (w, h). Optional downscale for
    analysis only (orientation preserved); returned image is for measurement,
    never written back. `max_dim`=0 -> full resolution.
    """
    R = render_module()
    img, source_orient = R._load_source_rgb(source_path, None)
    original_size = img.size
    code = int(orientation_override) if orientation_override in ORIENTATIONS else int(source_orient)
    if code not in ORIENTATIONS:
        code = 1
    cfg = siblings.render_config_module()
    if _ext(source_path) in cfg.RAW_EXTS and code == int(source_orient):
        # LibRaw's postprocess already applies the camera's flip: the decoded
        # RAW is upright. Rotating it again would analyze a sideways portrait.
        oriented = img
        original_size = oriented_dimensions(img.size[0], img.size[1], code)
    else:
        oriented = R._apply_orientation(img, code)
    if max_dim and max_dim > 0 and max(oriented.size) > max_dim:
        scale = max_dim / max(oriented.size)
        new = (max(1, round(oriented.size[0] * scale)), max(1, round(oriented.size[1] * scale)))
        oriented = oriented.resize(new, Image.Resampling.LANCZOS)
    return oriented, code, original_size


def oriented_dimensions(width: int, height: int, orientation: int) -> Tuple[int, int]:
    """Dimensions after applying orientation to a (width, height) frame."""
    if orientation in (5, 6, 7, 8):
        return (height, width)
    return (width, height)


def describe(orientation: int) -> str:
    return DESCRIPTIONS.get(int(orientation), "unknown")
