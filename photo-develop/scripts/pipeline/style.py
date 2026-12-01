"""Style profile: turn explicit feedback into small, bounded deltas.

Two representations live in the profile, in order of preference:

``regression``
    Ridge regression per slider over features measured on the frame
    (ISO, camera-JPEG mean luminance, highlight/shadow clipping). This is what
    lets the skill learn things like "this photographer always lifts shadows on
    ISO-1600 stage shots" instead of one global average that fights every
    bright frame.

``learned_adjustments``
    The plain mean delta per slider. Always written for back-compat and for the
    report, and used as the fallback whenever there is not enough history to fit
    a regression honestly.

Everything is deterministic (closed-form ridge, no randomness, no network) and
bounded so one odd edit cannot become an unsafe global preset.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

# Sliders we are willing to learn. Order is stable and part of the schema.
KEYS = ("Exposure2012", "Highlights2012", "Shadows2012", "Contrast2012",
        "Vibrance", "Saturation", "Sharpness", "LuminanceSmoothing",
        "ColorNoiseReduction")

FEATURES = ("bias", "iso", "mean_lum", "hl_clip", "sh_clip")

# Per-slider hard bounds for a learned delta (never a "preset", only a nudge).
BOUNDS = {
    "Exposure2012": 1.5, "Highlights2012": 30.0, "Shadows2012": 30.0,
    "Contrast2012": 20.0, "Vibrance": 25.0, "Saturation": 20.0,
    "Sharpness": 20.0, "LuminanceSmoothing": 25.0, "ColorNoiseReduction": 25.0,
}

# Ridge strength: a few units of evidence before the fit is trusted.
RIDGE_LAMBDA = 2.0
# Below this many approved edits, the regression is not honest: use the mean.
MIN_ROWS_FOR_REGRESSION = 8


def feature_vector(record: Dict[str, Any]) -> List[float]:
    exif = record.get("exif") or {}
    metrics = record.get("metrics") or {}
    try:
        iso = float(exif.get("EXIF ISOSpeedRatings", 0) or 0)
    except (TypeError, ValueError):
        iso = 0.0
    try:
        mean_lum = float(metrics.get("mean_lum", 128) or 128)
    except (TypeError, ValueError):
        mean_lum = 128.0
    try:
        hl = float(metrics.get("hl_clip", 0.0) or 0.0)
        sh = float(metrics.get("sh_clip", 0.0) or 0.0)
    except (TypeError, ValueError):
        hl = sh = 0.0
    return [
        1.0,
        float(np.log2(max(iso, 100.0))) / 12.0,
        (mean_lum - 128.0) / 128.0,
        hl * 10.0,
        sh * 10.0,
    ]


def _clamp(key: str, value: float) -> float:
    bound = BOUNDS.get(key, 30.0)
    return float(max(-bound, min(bound, value)))


def fit_ridge(rows: Iterable[Tuple[Sequence[float], Dict[str, float]]],
              lam: float = RIDGE_LAMBDA) -> Optional[Dict[str, Any]]:
    """Closed-form ridge per key. Returns None when there is nothing to fit."""
    rows = list(rows)
    if not rows:
        return None
    X = np.asarray([r[0] for r in rows], dtype=np.float64)
    model: Dict[str, Any] = {"features": list(FEATURES), "rows": len(rows),
                             "lambda": lam, "coefficients": {}}
    if X.ndim != 2 or X.shape[0] < MIN_ROWS_FOR_REGRESSION:
        return None
    # Drop constant columns (e.g. every frame has no highlight clipping).
    keep = [i for i in range(X.shape[1]) if i == 0 or float(np.std(X[:, i])) > 1e-6]
    Xk = X[:, keep]
    gram = Xk.T @ Xk + lam * np.eye(Xk.shape[1])
    gram[0, 0] -= lam * 0.5          # do not shrink the intercept as hard
    for key in KEYS:
        y = np.asarray([float(r[1].get(key, 0.0)) for r in rows], dtype=np.float64)
        if not np.any(np.abs(y) > 1e-9):
            continue
        try:
            beta = np.linalg.solve(gram, Xk.T @ y)
        except np.linalg.LinAlgError:
            continue
        residual = y - Xk @ beta
        model["coefficients"][key] = {
            "features": [FEATURES[i] for i in keep],
            "values": [round(float(b), 6) for b in beta],
            "rmse": round(float(np.sqrt(np.mean(residual ** 2))), 4),
        }
    return model if model["coefficients"] else None


def predict(profile: Optional[Dict[str, Any]], record: Dict[str, Any]) -> Dict[str, float]:
    """Per-slider delta for this frame: regression when available, else the mean."""
    profile = profile or {}
    x = feature_vector(record)
    out: Dict[str, float] = {}
    model = profile.get("regression") or {}
    coefficients = model.get("coefficients") or {}
    if coefficients:
        index = {name: i for i, name in enumerate(FEATURES)}
        for key, entry in coefficients.items():
            names = entry.get("features") or []
            values = entry.get("values") or []
            total = 0.0
            for name, coeff in zip(names, values):
                total += float(coeff) * x[index.get(name, 0)]
            out[key] = _clamp(key, total)
        return out
    for key, delta in (profile.get("learned_adjustments") or {}).items():
        if isinstance(delta, (int, float)):
            out[key] = _clamp(key, float(delta))
    return out


def mean_deltas(rows: Iterable[Tuple[Sequence[float], Dict[str, float]]]) -> Dict[str, float]:
    """Plain per-slider mean delta (the legacy `learned_adjustments`)."""
    rows = list(rows)
    out: Dict[str, float] = {}
    for key in KEYS:
        values = [float(r[1].get(key, 0.0)) for r in rows]
        if values:
            out[key] = round(_clamp(key, float(np.mean(values))), 3)
    return out
