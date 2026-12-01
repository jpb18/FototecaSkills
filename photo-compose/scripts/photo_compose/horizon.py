"""Deterministic geometric references: horizon, verticals, perspective, tilt.

No learned model. Uses OpenCV line segments (LSD if available, HoughLinesP
fallback). Conventions (my sign convention, matches `geometry`):
  horizon_tilt_deg  >0  horizon slopes DOWN to the right (content rotated CW)
                    <0  horizon slopes up to the right
  vertical_tilt_deg >0  vertical lines lean right (top shifted right vs bottom)
  straighten angle (crs:CropAngle) = -horizon_tilt  (undo accidental tilt)

Accidental tilt vs INTENTIONAL tilt cannot be decided by geometry alone; we
expose confidence + raw lines and let the multimodal/semantic layer + the
conservative thresholds decide. `preserve_tilt` disables auto-straighten.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import cv2
import numpy as np


@dataclass
class LineRef:
    x1: float; y1: float; x2: float; y2: float
    angle_deg: float          # CW from horizontal, normalized [-90,90]
    length: float
    kind: str                 # 'horizontal' | 'vertical' | 'other'


@dataclass
class GeometryRefs:
    width: int
    height: int
    horizon_tilt_deg: Optional[float]      # None if no horizon evidence
    horizon_confidence: float              # 0..1
    vertical_tilt_deg: Optional[float]
    vertical_confidence: float
    perspective_skew_deg: Optional[float]  # vertical convergence proxy
    perspective_confidence: float
    n_horizontal: int
    n_vertical: int
    lines: List[LineRef] = field(default_factory=list)
    symmetry_vertical: float = 0.0         # 0..1
    symmetry_horizontal: float = 0.0


def _norm90(angle: float) -> float:
    a = (angle + 90.0) % 180.0 - 90.0
    if a > 90.0:
        a -= 180.0
    if a < -90.0:
        a += 180.0
    return a


def _segments(gray: np.ndarray) -> List[Tuple[float, float, float, float]]:
    segs: List[Tuple[float, float, float, float]] = []
    try:
        lsd = cv2.createLineSegmentDetector()
        out = lsd.detect(gray)[0]
        if out is not None:
            for s in out.reshape(-1, 4):
                segs.append((float(s[0]), float(s[1]), float(s[2]), float(s[3])))
    except Exception:
        pass
    if not segs:
        edges = cv2.Canny(gray, 50, 150)
        lines = cv2.HoughLinesP(edges, 1, np.pi / 180.0, threshold=30,
                                minLineLength=max(8, int(min(gray.shape) * 0.05)),
                                maxLineGap=4)
        if lines is not None:
            for ln in lines.reshape(-1, 4):
                segs.append((float(ln[0]), float(ln[1]), float(ln[2]), float(ln[3])))
    return segs


def _weighted_median(values: List[float], weights: List[float]) -> Optional[float]:
    if not values:
        return None
    order = sorted(range(len(values)), key=lambda i: values[i])
    total = sum(weights)
    if total <= 0:
        return float(np.median(values))
    acc = 0.0
    for i in order:
        acc += weights[i]
        if acc >= total / 2.0:
            return values[i]
    return values[order[-1]]


def _symmetry(gray: np.ndarray) -> Tuple[float, float]:
    h, w = gray.shape
    g = cv2.resize(gray, (min(w, 256), min(h, 256))).astype(np.float32)
    gh, gw = g.shape
    a = g[:, :gw // 2]; b = cv2.flip(g[:, gw - gw // 2:], 1)
    n = min(a.shape[1], b.shape[1]); a = a[:, :n]; b = b[:, :n]
    if n == 0:
        sym_v = 0.0
    else:
        sym_v = float(max(0.0, 1.0 - np.mean(np.abs(a - b)) / 255.0))
    a = g[:gh // 2, :]; b = cv2.flip(g[gh - gh // 2:, :], 0)
    n = min(a.shape[0], b.shape[0]); a = a[:n]; b = b[:n]
    if n == 0:
        sym_h = 0.0
    else:
        sym_h = float(max(0.0, 1.0 - np.mean(np.abs(a - b)) / 255.0))
    return sym_v, sym_h


def analyze(rgb: np.ndarray, horiz_tol_deg: float = 18.0, vert_tol_deg: float = 18.0) -> GeometryRefs:
    h, w = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    small = cv2.resize(gray, (min(w, 800), min(h, 800))) if max(w, h) > 800 else gray
    sx = w / small.shape[1]; sy = h / small.shape[0]
    raw = _segments(small)
    lines: List[LineRef] = []
    horiz_angles: List[float] = []; horiz_w: List[float] = []
    vert_angles: List[float] = []; vert_w: List[float] = []
    min_len = max(6.0, min(small.shape) * 0.04)
    for (x1, y1, x2, y2) in raw:
        X1, Y1, X2, Y2 = x1 * sx, y1 * sy, x2 * sx, y2 * sy
        length = math.hypot(X2 - X1, Y2 - Y1)
        if length < min_len:
            continue
        angle = _norm90(math.degrees(math.atan2(Y2 - Y1, X2 - X1)))
        if abs(angle) <= horiz_tol_deg:
            kind = "horizontal"
            horiz_angles.append(angle); horiz_w.append(length)
        elif abs(abs(angle) - 90.0) <= vert_tol_deg:
            kind = "vertical"
            # vertical tilt: lean from ±90. angle=90->0, 88->-2, -90->0, -88->+2
            lean = (angle - 90.0) if angle >= 0 else (angle + 90.0)
            vert_angles.append(lean)
            vert_w.append(length)
        else:
            kind = "other"
        lines.append(LineRef(X1, Y1, X2, Y2, angle, length, kind))

    horizon_tilt = _weighted_median(horiz_angles, horiz_w)
    vertical_tilt = _weighted_median(vert_angles, vert_w)
    sym_v, sym_h = _symmetry(gray)

    # confidence: agreement + amount of evidence
    def conf(angles: List[float], weights: List[float], denom_len: float) -> float:
        if not angles:
            return 0.0
        total = sum(weights)
        med = _weighted_median(angles, weights) or 0.0
        spread = float(np.mean([abs(a - med) for a in angles])) if angles else 0.0
        agreement = max(0.0, 1.0 - spread / 12.0)
        amount = min(1.0, total / denom_len)
        return round(min(1.0, 0.5 * agreement + 0.5 * amount), 4)

    horiz_conf = conf(horiz_angles, horiz_w, max(1.0, w * 0.5))
    vert_conf = conf(vert_angles, vert_w, max(1.0, h * 0.5))

    # perspective proxy: spread of vertical line angles (convergence)
    perspective = None; persp_conf = 0.0
    if len(vert_angles) >= 2:
        perspective = round(float(np.std(vert_angles)), 4)
        persp_conf = round(min(1.0, len(vert_angles) / 6.0), 4)

    return GeometryRefs(
        width=w, height=h,
        horizon_tilt_deg=None if horizon_tilt is None else round(horizon_tilt, 4),
        horizon_confidence=horiz_conf,
        vertical_tilt_deg=None if vertical_tilt is None else round(vertical_tilt, 4),
        vertical_confidence=vert_conf,
        perspective_skew_deg=perspective, perspective_confidence=persp_conf,
        n_horizontal=len(horiz_angles), n_vertical=len(vert_angles),
        lines=lines, symmetry_vertical=round(sym_v, 4), symmetry_horizontal=round(sym_h, 4),
    )
