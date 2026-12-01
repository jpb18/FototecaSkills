"""Scene grouping: keep a sequence looking like one photographer shot it.

Individual per-frame matching is the right default for a single photograph, but
across a burst it produces visible brightness jumps: two frames of the same
speaker under the same light end up a third of a stop apart because the camera
JPEG underneath differed. This module groups frames that share lighting
(ISO bucket + capture-time bucket) and nudges each frame's curve/exposure
towards the group's median.

Blend is deliberately asymmetric: 70% own look, 30% group, so a genuinely
different frame (a screen flaring up) is not dragged back by its neighbours.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import tone
from .renderer import _curve_lut

# Coarse ISO buckets by powers of two (100, 200, 400, 800, 1600, ...).
_ISO_BUCKET = 1.0
# Frames captured within this many minutes under the same ISO are one scene.
_TIME_BUCKET_MIN = 5
# Weight of the group median when blending.
GROUP_WEIGHT = 0.30


def _iso(record: Dict[str, Any]) -> int:
    exif = record.get("exif") or {}
    try:
        return int(float(exif.get("EXIF ISOSpeedRatings", 0) or 0))
    except (TypeError, ValueError):
        return 0


def _capture_seconds(record: Dict[str, Any]) -> Optional[int]:
    exif = record.get("exif") or {}
    for key in ("EXIF DateTimeOriginal", "EXIF CreateDate", "EXIF ModifyDate"):
        raw = exif.get(key)
        if not raw:
            continue
        text = str(raw).replace(":", "-", 2)     # 2026:11:29 20:31:07 -> 2026-11-29 20:31:07
        try:
            date, _, clock = text.partition(" ")
            y, m, d = (int(x) for x in date.split("-"))
            hh, mm, ss = (int(float(x)) for x in clock.split(":"))
            return ((y * 12 + m) * 31 + d) * 86400 + hh * 3600 + mm * 60 + ss
        except (TypeError, ValueError):
            continue
    return None


def group_key(record: Dict[str, Any]) -> Tuple[Any, ...]:
    """Stable grouping key: ISO bucket + 5-minute capture bucket."""
    iso = _iso(record)
    iso_bucket = int(np.floor(np.log2(max(iso, 100)) / _ISO_BUCKET)) if iso else -1
    seconds = _capture_seconds(record)
    time_bucket = (seconds // (_TIME_BUCKET_MIN * 60)) if seconds is not None else -1
    return iso_bucket, time_bucket


def build_groups(records: List[Dict[str, Any]]) -> Dict[Tuple[Any, ...], List[str]]:
    groups: Dict[Tuple[Any, ...], List[str]] = {}
    for rec in records:
        stem = str(rec.get("_stem") or "")
        if stem:
            groups.setdefault(group_key(rec), []).append(stem)
    return groups


def _curve_points_to_lut(points: Optional[List[Tuple[float, float]]]) -> np.ndarray:
    return _curve_lut(points) if points else np.linspace(0.0, 1.0, 256)


def _lut_to_curve_points(lut: np.ndarray) -> List[Tuple[int, float]]:
    return tone.lut_to_xmp_points(lut)


def median_settings(settings_list: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Median of the scalar channels and of the tone curves of a group."""
    if not settings_list:
        return {}
    out: Dict[str, Any] = {}
    for key in ("Exposure2012", "Vibrance", "Saturation", "Highlights2012",
                "Shadows2012", "Whites2012", "Blacks2012", "Contrast2012",
                "Sharpness", "LuminanceSmoothing", "ColorNoiseReduction"):
        values = [float(s[key]) for s in settings_list if isinstance(s.get(key), (int, float))]
        if values:
            out[key] = float(np.median(values))
    luts = [_curve_points_to_lut(s.get("ToneCurvePV2012")) for s in settings_list]
    if luts:
        out["ToneCurvePV2012"] = _lut_to_curve_points(np.median(np.stack(luts), axis=0))
    return out


def blend_into_frame(settings: Dict[str, Any], group_settings: Dict[str, Any],
                     weight: float = GROUP_WEIGHT) -> Dict[str, Any]:
    """Nudge one frame's settings towards its group median (deterministic)."""
    if not group_settings:
        return settings
    merged = dict(settings)
    for key, group_value in group_settings.items():
        if key == "ToneCurvePV2012":
            own = _curve_points_to_lut(settings.get("ToneCurvePV2012"))
            group = _curve_points_to_lut(group_value)
            merged[key] = _lut_to_curve_points(tone.blend_curves(own, group, weight))
            continue
        own_value = settings.get(key)
        if not isinstance(own_value, (int, float)):
            continue
        merged[key] = round(float(own_value) * (1.0 - weight) + float(group_value) * weight, 2)
    if "ToneCurvePV2012" in merged:
        merged["ToneCurveName2012"] = "Custom"
    return merged
