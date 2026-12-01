"""RAW-side analysis: what the sensor actually recorded.

The cull measures the camera JPEG, i.e. the tone curve Sony already applied.
That is fine for culling but wrong for developing: it hides 1-2 stops of sensor
headroom and makes "mean luminance" a property of the camera's look rather than
of the exposure. This module measures the RAW itself:

* per-channel clipping (bayer-level, before demosaic)
* highlight headroom in stops
* shadow noise sigma (robust MAD on a high-pass in the darkest region)
* LED banding energy (row-period periodicity)
* neutral-patch cast + confidence (for an optional white-balance trim)
* the target tone curve, taken from the sibling camera JPEG (or the embedded
  thumbnail when the JPEG is missing)

Everything is read-only and deterministic. numpy/rawpy only, CPU only.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

import numpy as np
import rawpy

try:  # cv2 is already a hard dependency of raw.py, but keep analysis importable
    import cv2
except Exception:  # pragma: no cover - defensive
    cv2 = None  # type: ignore

from . import tone


# --------------------------------------------------------------------------- #
# Sensor-level measurements
# --------------------------------------------------------------------------- #
def _bayer_view(raw):
    """Downsampled (samples, colour-index) view of the visible bayer plane."""
    plane = getattr(raw, "raw_image_visible", None)
    if plane is None:
        plane = raw.raw_image
    colours = getattr(raw, "raw_colors_visible", None)
    if colours is None:
        colours = raw.raw_colors
    step = max(1, int(min(plane.shape) // 900))   # ~900 samples per axis
    return plane[::step, ::step].astype(np.int32), colours[::step, ::step]


def sensor_stats(path: str) -> Dict[str, Any]:
    """Per-channel saturation of the RAW sensor data, before any demosaic."""
    out: Dict[str, Any] = {"channels": {}, "clip_any": 0.0, "headroom_ev": 0.0}
    try:
        with rawpy.imread(path) as raw:
            samples, colours = _bayer_view(raw)
            blacks = list(getattr(raw, "black_level_per_channel", None) or [0, 0, 0, 0])
            white = int(getattr(raw, "white_level", 0) or 0)
            if white <= 0:
                white = int(samples.max()) or 1
            cfa = getattr(raw, "color_desc", b"RGBG")
            names = "".join(chr(c) for c in cfa) if isinstance(cfa, (bytes, bytearray)) else str(cfa)
    except Exception as exc:  # unreadable RAW: report, never guess
        return {"channels": {}, "clip_any": 0.0, "headroom_ev": 0.0,
                "error": f"{type(exc).__name__}: {exc}"}

    margin = max(16, int(0.0005 * white))
    clipped_any = np.zeros(samples.shape, dtype=bool)
    for idx in range(min(4, len(blacks))):
        mask = colours == idx
        if not mask.any():
            continue
        values = samples[mask]
        limit = white - margin
        # 99.9th percentile tells us how close the channel got, even unclipped
        peak = float(np.percentile(values, 99.9)) - float(blacks[idx])
        span = max(1.0, float(white) - float(blacks[idx]))
        clip = float((values >= limit).mean())
        headroom = float(np.log2(max(1.0, span / max(peak, 1.0))))
        name = names[idx] if idx < len(names) else f"c{idx}"
        out["channels"][name] = {"clip": round(clip, 6),
                                 "peak_frac": round(peak / span, 5),
                                 "headroom_ev": round(headroom, 3)}
        if clip > 0.0:
            clipped_any |= mask & (samples >= limit)
    out["clip_any"] = round(float(clipped_any.mean()), 6)
    ev = [c["headroom_ev"] for c in out["channels"].values()]
    out["headroom_ev"] = round(min(2.0, max(ev)) if ev else 0.0, 3)
    out["partially_clipped"] = bool(out["clip_any"] > 0.0 and out["headroom_ev"] > 0.0)
    return out


def noise_sigma(rgb: np.ndarray) -> float:
    """Robust noise estimate from the darkest fifth of the frame (0..1 scale)."""
    lum = tone.luminance(rgb)
    thresh = np.percentile(lum, 20.0)
    dark = lum <= thresh
    if dark.sum() < 256:
        return 0.0
    if cv2 is None:
        return float(np.std(lum[dark]))
    high = lum - cv2.GaussianBlur(lum, (0, 0), 1.2)
    values = high[dark]
    mad = float(np.median(np.abs(values - np.median(values))))
    return float(min(0.25, 1.4826 * mad))


def banding_score(rgb: np.ndarray) -> float:
    """Row-periodic energy (LED banding) as a 0..1 score."""
    if cv2 is None or rgb.shape[0] < 32:
        return 0.0
    lum = tone.luminance(rgb)
    rows = lum.mean(axis=1)
    rows = rows - cv2.GaussianBlur(rows.reshape(-1, 1), (0, 0), 20.0).ravel()
    spectrum = np.abs(np.fft.rfft(rows))
    if spectrum.size < 16 or spectrum[0] <= 0:
        return 0.0
    band = spectrum[8:min(spectrum.size, 64)]          # periods ~ 2..16 px
    total = spectrum[1:].sum()
    if total <= 1e-9:
        return 0.0
    return float(min(1.0, band.sum() / total))


def neutral_cast(rgb: np.ndarray) -> Dict[str, float]:
    """Mean OKLab (a, b) of low-chroma mid-tone pixels + population confidence."""
    L, a, b = tone.oklab(rgb)
    C = np.sqrt(a * a + b * b)
    mid = (L > 0.25) & (L < 0.80) & (C < 0.02)
    frac = float(mid.mean())
    if frac <= 0.0:
        return {"a": 0.0, "b": 0.0, "population": 0.0}
    return {"a": float(np.median(a[mid])), "b": float(np.median(b[mid])),
            "population": round(frac, 5)}


def white_balance_trim(cast: Dict[str, float], *, min_population: float = 0.04,
                       max_shift: float = 0.015) -> Dict[str, int]:
    """Optional small Temperature/Tint trim from neutral patches.

    Deliberately conservative: it needs a real neutral population and a cast
    clearly above the noise floor, and it can only move the sliders a little.
    The event session this skill was tuned on produces 0 trims, because warm
    stage light is not a cast to be removed.
    """
    if cast.get("population", 0.0) < min_population:
        return {"Temperature": 0, "Tint": 0, "reason": "no confident neutral patch"}
    a, b = abs(cast.get("a", 0.0)), abs(cast.get("b", 0.0))
    if a < max_shift and b < max_shift:
        return {"Temperature": 0, "Tint": 0, "reason": "within neutral tolerance"}
    # OKLab b>0 is yellow (too warm) -> lower Temperature; a>0 is magenta -> raise Tint.
    temp = int(round(np.clip(-cast["b"] * 6000.0, -120, 120)))
    tint = int(round(np.clip(cast["a"] * 4000.0, -3, 3)))
    return {"Temperature": temp, "Tint": tint,
            "reason": f"neutral patch cast a={cast['a']:+.4f} b={cast['b']:+.4f}"}


# --------------------------------------------------------------------------- #
# Target tone (what the frame should look like)
# --------------------------------------------------------------------------- #
def load_reference_rgb(raw_path: str, width: int, jpeg_path: Optional[str] = None) -> Optional[np.ndarray]:
    """Return the target sRGB float image: sibling camera JPEG, else embedded thumb."""
    candidates = []
    if jpeg_path:
        candidates.append(jpeg_path)
    stem = os.path.splitext(raw_path)[0]
    for ext in (".JPG", ".jpg", ".jpeg", ".JPEG"):
        candidates.append(stem + ext)
    for path in candidates:
        if path and os.path.isfile(path):
            rgb = _read_image(path)
            if rgb is not None:
                return _resize(rgb, width)
    # fall back to the camera's embedded JPEG preview
    try:
        with rawpy.imread(raw_path) as raw:
            thumb = raw.extract_thumb()
        if thumb.format == rawpy.ThumbFormat.JPEG:
            arr = np.frombuffer(thumb.data, dtype=np.uint8)
            if cv2 is None:
                return None
            rgb = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if rgb is not None:
                return _resize(cv2.cvtColor(rgb, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0, width)
    except Exception:
        return None
    return None


def _read_image(path: str) -> Optional[np.ndarray]:
    if cv2 is None:
        return None
    img = cv2.imread(path, cv2.IMREAD_COLOR)
    if img is None:
        return None
    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0


def _resize(rgb: np.ndarray, width: int) -> np.ndarray:
    if cv2 is None or rgb.shape[1] == width:
        return rgb
    h, w = rgb.shape[:2]
    out_h = max(1, int(round(h * width / w)))
    return cv2.resize(rgb, (width, out_h), interpolation=cv2.INTER_AREA)


def resize_to(rgb: np.ndarray, shape: Tuple[int, int]) -> np.ndarray:
    """Resize to an exact (h, w) shape (measurement proxies share it)."""
    if cv2 is None or rgb.shape[:2] == tuple(shape):
        return rgb
    h, w = shape
    return cv2.resize(rgb, (w, h), interpolation=cv2.INTER_AREA)


def analyze_frame(raw_path: str, analysis_rgb: np.ndarray,
                  reference_rgb: Optional[np.ndarray],
                  wb_trim: bool = False) -> Dict[str, Any]:
    """Bundle every measurement the develop decision needs for one frame."""
    info: Dict[str, Any] = {
        "sensor": sensor_stats(raw_path),
        "noise_sigma": round(noise_sigma(analysis_rgb), 5),
        "banding": round(banding_score(analysis_rgb), 4),
        "neutral": neutral_cast(analysis_rgb),
    }
    if wb_trim:
        info["white_balance"] = white_balance_trim(info["neutral"])
    else:
        info["white_balance"] = {"Temperature": 0, "Tint": 0,
                                 "reason": "disabled (warm stage light is intentional)"}
    if reference_rgb is not None:
        info["target"] = {
            "median_luma": round(float(np.median(tone.luminance(reference_rgb))), 6),
            "chroma": round(float(tone.chroma(reference_rgb).mean()), 5),
            "clipped_fraction": round(float((np.max(reference_rgb, axis=2) >= 0.97).mean()), 5),
        }
    return info
