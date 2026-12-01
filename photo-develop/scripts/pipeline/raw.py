"""RAW (Sony ARW) decoding via rawpy.

The RAW is the source of truth for develop analysis. We decode it twice:

  * ``decode_image``  - camera-default develop (camera white balance applied).
    This is the "before" baseline and the image we measure metrics on.
  * ``decode_linear`` - no white balance applied (use_camera_wb=False,
    user_wb=[1,1,1,1]), linear output (gamma=(1.0, 1.0)). Used for the
    gray-world white-balance estimate and for reading the raw channel means.

Both decoders decode at full resolution and then downscale with OpenCV when a
smaller size is requested (rawpy 0.28 does not support output_width/height).

The original file is only ever read, never written.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np
import rawpy


FOTOTECA_XMP_NS = "urn:fototeca:finishing:1.0"


def clean_chroma(rgb: np.ndarray, amount: float) -> np.ndarray:
    """Reduce small chroma variations at native resolution while preserving luminance."""
    amount = float(np.clip(amount, 0.0, 1.0))
    if not amount:
        return rgb
    lab = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2LAB)
    luminance = lab[:, :, 0]
    smooth_luma = cv2.GaussianBlur(luminance, (0, 0), 1.3).astype(np.float32)
    edge = cv2.morphologyEx(smooth_luma, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
    weight = amount * np.clip(1.0 - edge / 24.0, 0.12, 1.0)
    weight *= 0.6 + 0.4 * np.clip((180 - smooth_luma) / 135.0, 0.0, 1.0)
    for channel in (1, 2):
        samples = lab[:, :, channel].astype(np.float32)
        filtered = cv2.GaussianBlur(samples, (0, 0), 0.85 + 2.0 * amount)
        # Preserve distinctive colour boundaries even when luminance is similar.
        blend = weight * np.clip((32 - abs(samples - filtered)) / 19, 0.0, 1.0)
        lab[:, :, channel] = np.rint(samples + blend * (filtered - samples)).astype(np.uint8)
    return cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)


def _open(path: str):
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    return rawpy.imread(path)


def _downscale(img: np.ndarray, width: Optional[int], height: Optional[int]) -> np.ndarray:
    """Downscale with OpenCV (area interpolation) to the requested size."""
    if width is None and height is None:
        return img
    h, w = img.shape[:2]
    if width is not None and height is not None:
        out_w, out_h = width, height
    elif width is not None:
        out_w = width
        out_h = max(1, int(round(h * width / w)))
    else:
        out_h = height
        out_w = max(1, int(round(w * height / h)))
    if (out_w, out_h) == (w, h):
        return img
    img_bgr = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    img_bgr = cv2.resize(img_bgr, (out_w, out_h), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)


def decode_image(path: str, width: Optional[int] = None,
                 height: Optional[int] = None) -> np.ndarray:
    """Decode the RAW with the camera's white balance (the straight-RAW baseline).

    Returns a uint8 HxWx3 sRGB image (gamma encoded, default sRGB curve).
    """
    if Path(path).suffix.casefold() in {".jpg", ".jpeg"}:
        image = cv2.imread(path, cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError(f"could not decode JPEG: {path}")
        return _downscale(cv2.cvtColor(image, cv2.COLOR_BGR2RGB), width, height)
    with _open(path) as raw:
        img = raw.postprocess(
            use_camera_wb=True,
            use_auto_wb=False,
            no_auto_bright=True,
            bright=1.0,
            output_color=rawpy.ColorSpace.sRGB,
        )
    img = img.astype(np.uint8)
    return _downscale(img, width, height)


def decode_linear(path: str, width: Optional[int] = None,
                  height: Optional[int] = None) -> np.ndarray:
    """Decode the RAW with NO white balance (neutral sensor data) and linear gamma.

    Returns a uint8 HxWx3 linear sRGB image (color matrix applied, WB not
    applied, no gamma). Used for the gray-world white-balance estimate.
    """
    with _open(path) as raw:
        img = raw.postprocess(
            use_camera_wb=False,
            use_auto_wb=False,
            user_wb=[1.0, 1.0, 1.0, 1.0],
            output_color=rawpy.ColorSpace.sRGB,
            gamma=(1.0, 1.0),
        )
    img = img.astype(np.uint8)
    return _downscale(img, width, height)


def decode_linear_camera_wb(path: str, width: Optional[int] = None,
                            height: Optional[int] = None) -> np.ndarray:
    """Decode with camera WB but linear gamma (no gamma encoding).

    Returns a uint8 HxWx3 linear sRGB image with the camera white balance
    applied. Used for comparing camera-WB vs no-WB linear means.
    """
    with _open(path) as raw:
        img = raw.postprocess(
            use_camera_wb=True,
            use_auto_wb=False,
            output_color=rawpy.ColorSpace.sRGB,
            gamma=(1.0, 1.0),
        )
    img = img.astype(np.uint8)
    return _downscale(img, width, height)


def camera_wb_gains(path: str) -> Dict[str, Any]:
    """Return the camera's white-balance gains as normalized floats.

    ``camera_whitebalance`` is [R, G, B, W] scaled by 1024. We return the
    gains normalized so the green channel is 1.0: ``{r, g, b}``.
    """
    with _open(path) as raw:
        wb = np.array(raw.camera_whitebalance, dtype=np.float64)
    if wb.shape[0] < 3:
        return {"r": 1.0, "g": 1.0, "b": 1.0, "raw": None}
    r, g, b = wb[0], wb[1], wb[2]
    if g <= 0:
        return {"r": 1.0, "g": 1.0, "b": 1.0, "raw": None}
    return {
        "r": float(r / g),
        "g": 1.0,
        "b": float(b / g),
        "raw": [float(x) for x in wb],
    }


def decode_size(path: str) -> Tuple[int, int]:
    """Return (width, height) of the RAW image."""
    with _open(path) as raw:
        return int(raw.sizes.width), int(raw.sizes.height)
