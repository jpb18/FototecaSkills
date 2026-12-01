"""Colour + tone maths for the develop engine (pure numpy, deterministic).

Everything here works on sRGB-encoded float images in 0..1 (the same domain the
renderer works in) and converts to linear light only where it matters.

The two public entry points are:

``percentile_curve(base_lum, target_lum)``
    A monotone 256-point LUT that maps the renderer's *identity* output tone to a
    target tone. Because both sides are percentile-anchored over the same frame,
    the mapping is content-matched: shadows map to shadows, the median maps to
    the median, highlights to highlights. It never inverts and never clips.

``vibrance_for(ratio)``
    Translate a measured chroma ratio into a bounded Vibrance slider value.

No Adobe-exactness is claimed; the curve is a documented, reproducible
approximation of "match this tone".
"""
from __future__ import annotations

from typing import List, Sequence, Tuple

import numpy as np

# Anchors used to match tone. Dense at both ends: a blown specular tip sits in
# the top 0.1% of pixels, and without an anchor there the curve would flatten it
# into one grey value. ~680k pixels at 1024 px still give a stable 99.95th rank.
PCTS = np.array([0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 30, 40, 50,
                 60, 70, 80, 90, 95, 98, 99, 99.5, 99.7, 99.9, 99.95])
# Floor applied before the log so pure black cannot produce -inf.
_LOG_FLOOR = 1e-6


def srgb_to_linear(x: np.ndarray) -> np.ndarray:
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def luminance(rgb: np.ndarray) -> np.ndarray:
    """Rec.709 luminance from sRGB-encoded 0..1 floats (linear light)."""
    lin = srgb_to_linear(rgb)
    return 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]


def oklab(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """sRGB 0..1 -> OKLab (L, a, b). Used for perceptual error measurement."""
    r, g, b = (srgb_to_linear(rgb[..., i]) for i in range(3))
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l, m, s = np.cbrt(l), np.cbrt(m), np.cbrt(s)
    L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
    A = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    B = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return L, A, B


def chroma(rgb: np.ndarray) -> np.ndarray:
    _, a, b = oklab(rgb)
    return np.sqrt(a * a + b * b)


def delta_e(ref: np.ndarray, test: np.ndarray,
            mask: np.ndarray | None = None) -> Tuple[float, float]:
    """Mean and p95 OKLab delta-E between two same-shape images.

    ``mask`` (bool, broadcastable to HxW) restricts the measurement, e.g. to the
    pixels that are not clipped in either image. A blown projection screen is
    not a colour error, and letting it dominate the score hides the real ones.
    """
    L1, a1, b1 = oklab(ref)
    L2, a2, b2 = oklab(test)
    d = np.sqrt((L1 - L2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2)
    if mask is not None:
        selected = d[mask]
        if selected.size < 64:
            return float("nan"), float("nan")
        d = selected
    return float(d.mean()), float(np.percentile(d, 95))


def measurable_mask(ref: np.ndarray, test: np.ndarray, high: float = 0.97,
                    low: float = 0.02) -> np.ndarray:
    """Pixels that are not clipped in either image (where a delta is meaningful)."""
    ref_max = np.max(ref, axis=2)
    test_max = np.max(test, axis=2)
    return (ref_max < high) & (test_max < high) & (ref_max > low) & (test_max > low)


def histogram_match(ref: np.ndarray, test: np.ndarray) -> dict:
    """Geometry-free comparison: tone and chroma distribution, not pixels.

    A per-pixel delta punishes the renderer's lens-correction crop (a fraction of
    a percent of zoom) on any frame with a hard edge, and says nothing about the
    tone the engine actually controls. This compares the light and colour
    distributions instead: max |Δ OKLab L| across dense percentiles, and the
    relative chroma difference.
    """
    L1, a1, b1 = oklab(ref)
    L2, a2, b2 = oklab(test)
    q = np.array([2, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 98], dtype=np.float64)
    d_l = np.abs(np.percentile(L1, q) - np.percentile(L2, q))
    c1 = float(np.sqrt(a1 * a1 + b1 * b1).mean())
    c2 = float(np.sqrt(a2 * a2 + b2 * b2).mean())
    return {
        "tone_error_mean": round(float(d_l.mean()), 4),
        "tone_error_max": round(float(d_l.max()), 4),
        "chroma_ratio": round(c2 / max(c1, 1e-6), 4),
    }


def log_percentiles(lum: np.ndarray) -> np.ndarray:
    return np.percentile(np.log10(np.clip(lum, _LOG_FLOOR, 1.0)), PCTS)


def monotone(values: Sequence[float]) -> np.ndarray:
    """Enforce non-decreasing order with a tiny epsilon (guards numpy interpolation)."""
    out = np.asarray(values, dtype=np.float64).copy()
    for i in range(1, out.shape[0]):
        if out[i] < out[i - 1]:
            out[i] = out[i - 1]
    return out


def percentile_curve(base_lum: np.ndarray, target_lum: np.ndarray,
                     strength: float = 1.0) -> np.ndarray:
    """Return a 256-entry LUT (0..1) mapping identity tone -> target tone.

    Anchors are matched percentile ranks in log luminance. Outside the anchor
    range the mapping is **extrapolated with the end slope**, never clamped:
    clamping would flatten every specular highlight above the 99.5th percentile
    into one grey value. Extrapolated values are clipped to 0..1 at the end.

    ``strength`` blends the result toward identity: 1.0 = full match, 0.0 = no
    change. Values stay monotone.
    """
    base_p = monotone(log_percentiles(base_lum))
    target_p = monotone(log_percentiles(target_lum))
    grid = np.linspace(0.0, 1.0, 256)
    base_log = np.log10(np.clip(srgb_to_linear(grid), _LOG_FLOOR, 1.0))

    interior = np.interp(base_log, base_p, target_p)
    # slope-extrapolate below the first anchor and above the last one
    lo_slope = (target_p[1] - target_p[0]) / max(base_p[1] - base_p[0], 1e-6)
    hi_slope = (target_p[-1] - target_p[-2]) / max(base_p[-1] - base_p[-2], 1e-6)
    below = base_log < base_p[0]
    above = base_log > base_p[-1]
    interior = np.where(below, target_p[0] + (base_log - base_p[0]) * lo_slope, interior)
    interior = np.where(above, target_p[-1] + (base_log - base_p[-1]) * hi_slope, interior)

    lut = linear_to_srgb(10.0 ** interior)
    if strength != 1.0:
        ident = grid.copy()
        lut = ident + (lut - ident) * float(np.clip(strength, 0.0, 1.0))
    return np.clip(monotone(lut), 0.0, 1.0)


def blend_curves(a: np.ndarray, b: np.ndarray, weight_b: float) -> np.ndarray:
    """Weighted blend of two LUTs, re-monotonised (keeps every curve valid)."""
    w = float(np.clip(weight_b, 0.0, 1.0))
    return np.clip(monotone(a * (1.0 - w) + b * w), 0.0, 1.0)


def lut_to_xmp_points(lut: np.ndarray) -> List[List[float]]:
    """256 [x, y] pairs on Adobe's 0..255 grid, ready for ToneCurvePV2012.

    Plain lists (not tuples) so a JSON round-trip of the settings compares equal
    to a freshly computed plan; the incremental state cache relies on that.
    """
    n = len(lut)
    return [[int(round(i * 255.0 / (n - 1))), round(float(lut[i] * 255.0), 2)] for i in range(n)]


def ev_shift(base_lum: np.ndarray, target_lum: np.ndarray,
             limit: float = 2.0) -> float:
    """Exposure in stops that aligns the medians, bounded for safety."""
    base = float(np.median(base_lum))
    target = float(np.median(target_lum))
    if base <= _LOG_FLOOR or target <= _LOG_FLOOR:
        return 0.0
    ev = float(np.log2(target / base))
    return float(np.clip(round(ev, 2), -limit, limit))


def vibrance_for(ratio: float, limit: float = 35.0) -> int:
    """Map a chroma ratio (target/render) to a bounded Vibrance slider value."""
    value = (float(ratio) - 1.0) * 120.0
    return int(round(max(-limit, min(limit, value))))


def curve_shape(lut: np.ndarray) -> Tuple[float, float]:
    """Return (toe lift, shoulder compression) in 0..1 stops-ish, for the report."""
    grid = np.linspace(0.0, 1.0, len(lut))
    toe = float(lut[np.searchsorted(grid, 0.10)] - 0.10)
    shoulder = float(lut[np.searchsorted(grid, 0.90)] - 0.90)
    return toe, shoulder


def monotone_ok(values: np.ndarray) -> bool:
    return bool(np.all(np.diff(np.asarray(values, dtype=np.float64)) >= -1e-9))
