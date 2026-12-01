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
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np
import rawpy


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
