"""Deterministic saliency + edge + visual-weight analysis (OpenCV contrib).

No learned model required. Combines OpenCV `StaticSaliencySpectralResidual`
and `StaticSaliencyFineGrained`, edge density, color rarity and local contrast
into a single saliency map. Focal regions = connected components of the
thresholded map. NOTE: saliency != semantic subject; the multimodal layer
decides what is actually focal. We never assume faces are the focal element.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Tuple

import cv2
import numpy as np

Box = Tuple[float, float, float, float]   # normalized left,top,right,bottom


@dataclass
class SaliencyResult:
    saliency_map: np.ndarray              # float 0..1, HxW
    edge_map: np.ndarray                  # uint8 0/255, HxW
    center_of_mass: Tuple[float, float]   # normalized (x,y)
    focal_regions: List[Box] = field(default_factory=list)
    edge_clutter_border: float = 0.0      # 0..1 edge energy on frame border
    negative_space: float = 0.0           # 0..1 fraction low-saliency area
    salient_area_fraction: float = 0.0


def _norm(m: np.ndarray) -> np.ndarray:
    m = m.astype(np.float32)
    lo = float(m.min()); hi = float(m.max())
    if hi - lo < 1e-9:
        return np.zeros_like(m)
    return (m - lo) / (hi - lo)


def saliency_maps(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    small = cv2.resize(rgb, (min(w, 512), min(h, 512))) if max(w, h) > 512 else rgb
    spectral = np.zeros((small.shape[0], small.shape[1]), np.float32)
    fine = np.zeros_like(spectral)
    try:
        s = cv2.saliency.StaticSaliencySpectralResidual_create()
        ok, m = s.computeSaliency(small)
        if ok:
            spectral = m.astype(np.float32)
    except Exception:
        pass
    try:
        s = cv2.saliency.StaticSaliencyFineGrained_create()
        ok, m = s.computeSaliency(small)
        if ok:
            fine = m.astype(np.float32)
    except Exception:
        pass
    combined_small = 0.55 * _norm(spectral) + 0.45 * _norm(fine)
    combined = cv2.resize(combined_small, (w, h), interpolation=cv2.INTER_LINEAR)

    # add local contrast + edge density cheaply
    g = gray.astype(np.float32) / 255.0
    blur = cv2.GaussianBlur(g, (0, 0), 3.0)
    local_contrast = _norm(np.abs(g - blur))
    edges = cv2.Canny(gray, 60, 160)
    edge_d = cv2.dilate(edges, np.ones((3, 3), np.uint8)).astype(np.float32) / 255.0
    edge_small = cv2.GaussianBlur(edge_d, (0, 0), 3.0)

    sal = 0.6 * _norm(combined) + 0.25 * local_contrast + 0.15 * _norm(edge_small)
    sal = _norm(sal)
    return sal, edges


def _components(mask: np.ndarray, h: int, w: int) -> List[Box]:
    num, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    out: List[Box] = []
    for i in range(1, num):
        x, y, cw, ch, area = stats[i]
        if area < max(8, (h * w) * 0.0008):
            continue
        out.append((x / w, y / h, (x + cw) / w, (y + ch) / h))
    out.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
    return out


def analyze(rgb: np.ndarray, saliency_threshold: float = 0.45) -> SaliencyResult:
    h, w = rgb.shape[:2]
    sal, edges = saliency_maps(rgb)
    total = float(sal.sum()) + 1e-9
    com_x = float((sal * np.arange(w)[None, :]).sum() / total / max(1, w))
    com_y = float((sal * np.arange(h)[:, None]).sum() / total / max(1, h))
    com_x = min(1.0, max(0.0, com_x)); com_y = min(1.0, max(0.0, com_y))

    mask = (sal >= saliency_threshold)
    focal = _components(mask, h, w)

    # border edge clutter
    bw = max(1, int(min(h, w) * 0.06))
    border = np.zeros_like(edges); border[:bw] = 1; border[-bw:] = 1
    border[:, :bw] = 1; border[:, -bw:] = 1
    e01 = (edges > 0)
    border_edges = float(e01[border == 1].mean()) if border.any() else 0.0
    overall_edges = float(e01.mean())
    edge_clutter_border = float(min(1.0, border_edges / (overall_edges + 1e-6))) if overall_edges > 1e-6 else 0.0

    negative_space = float((sal < 0.25).mean())
    salient_area = float(mask.mean())
    return SaliencyResult(
        saliency_map=sal, edge_map=edges, center_of_mass=(round(com_x, 4), round(com_y, 4)),
        focal_regions=[tuple(round(v, 4) for v in b) for b in focal],
        edge_clutter_border=round(edge_clutter_border, 4),
        negative_space=round(negative_space, 4),
        salient_area_fraction=round(salient_area, 4),
    )


def saliency_in_box(sal: np.ndarray, box: Box) -> float:
    h, w = sal.shape
    l = int(max(0, math.floor(box[0] * w))); t = int(max(0, math.floor(box[1] * h)))
    r = int(min(w, math.ceil(box[2] * w))); b = int(min(h, math.ceil(box[3] * h)))
    if r <= l or b <= t:
        return 0.0
    return float(sal[t:b, l:r].mean())
