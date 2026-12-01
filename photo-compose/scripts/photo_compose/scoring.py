"""Deterministic composition-quality model. Heuristics, NOT mandates.

A photograph that is already well composed should score ~unchanged; candidates
are only preferred when improvement is clear. Semantic/artistic intent from the
multimodal layer can override or veto (see `semantic` in compose.py). We do NOT
just center subjects: symmetry, negative space, leading lines, gaze/movement
space, natural framing, context retention and resolution all matter.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np

from . import geometry as G
from . import horizon as H
from . import saliency as S

Box = Tuple[float, float, float, float]

# weights (sum need not be 1; total renormalized)
WEIGHTS = {
    "thirds": 1.0,
    "balance": 0.9,
    "symmetry": 0.7,
    "level": 0.9,
    "framing": 1.1,
    "gaze_space": 0.8,
    "movement_space": 0.6,
    "negative_space": 0.5,
    "context": 1.0,
    "resolution": 0.9,
    "focus": 1.2,           # primary focal fully inside + prominent
    "distraction": 0.8,
}

THIRDS_POINTS = [(1/3, 1/3), (2/3, 1/3), (1/3, 2/3), (2/3, 2/3)]


@dataclass
class CompositionScore:
    total: float
    subscores: dict
    notes: List[str] = field(default_factory=list)
    focal_primary_box: Optional[Box] = None

    def to_dict(self) -> dict:
        return {"total": round(self.total, 4), "subscores": {k: round(v, 4) for k, v in self.subscores.items()},
                "notes": list(self.notes),
                "focal_primary_box": None if self.focal_primary_box is None else [round(v, 4) for v in self.focal_primary_box]}


def _clamp01(v: float) -> float:
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def _thirds_score(px: float, py: float, symmetry: float) -> float:
    d = min(((px - tx) ** 2 + (py - ty) ** 2) ** 0.5 for tx, ty in THIRDS_POINTS)
    thirds = _clamp01(1.0 - d / 0.45)
    center_d = ((px - 0.5) ** 2 + (py - 0.5) ** 2) ** 0.5
    center = _clamp01(1.0 - center_d / 0.6)
    # symmetry rewards centering; otherwise reward thirds
    return _clamp01(0.65 * thirds + 0.35 * center * symmetry + 0.15 * center)


def _gaze_space(focal_box: Optional[Box], gaze: Optional[Tuple[float, float]], sal: S.SaliencyResult) -> float:
    if focal_box is None or gaze is None:
        return 0.5
    cx = (focal_box[0] + focal_box[2]) / 2.0; cy = (focal_box[1] + focal_box[3]) / 2.0
    gx, gy = gaze
    n = (gx ** 2 + gy ** 2) ** 0.5
    if n < 1e-3:
        return 0.5
    gx /= n; gy /= n
    # sample saliency just outside focal in gaze direction; want it LOW (room to look)
    fw = max(0.05, focal_box[2] - focal_box[0]); fh = max(0.05, focal_box[3] - focal_box[1])
    probe = (cx + gx * fw * 1.2, cy + gy * fh * 1.2)
    # distance from probe to frame edge in gaze direction -> room
    if gx > 0:
        room_x = (1.0 - probe[0]) / max(0.05, abs(gx))
    else:
        room_x = probe[0] / max(0.05, abs(gx))
    room_y = ((1.0 - probe[1]) if gy > 0 else probe[1]) / max(0.05, abs(gy))
    room = min(room_x, room_y)
    return _clamp01(room / 0.4)


def score_composition(rgb: np.ndarray,
                      focal_elements: Sequence,
                      context_area_fraction: float = 1.0,
                      output_resolution: Tuple[int, int] = (0, 0),
                      preserve_symmetry: bool = False,
                      intentional_tilt: bool = False,
                      min_output_px: int = 800,
                      semantic_weight: float = 0.0) -> CompositionScore:
    h, w = rgb.shape[:2]
    sal = S.analyze(rgb)
    geo = H.analyze(rgb)
    notes: List[str] = []

    # primary focal = highest score, prefer protect + semantic
    prim = None
    prot = [f for f in focal_elements if getattr(f, "protect", True)]
    pool = prot if prot else list(focal_elements)
    if pool:
        prim = max(pool, key=lambda f: f.score)
    fbox = prim.box if prim else None

    if fbox is not None:
        pcx = (fbox[0] + fbox[2]) / 2.0; pcy = (fbox[1] + fbox[3]) / 2.0
    else:
        pcx, pcy = sal.center_of_mass

    sym = max(geo.symmetry_vertical, geo.symmetry_horizontal)
    thirds = _thirds_score(pcx, pcy, sym)
    # balance: saliency center vs frame center
    com_x, com_y = sal.center_of_mass
    balance = _clamp01(1.0 - 0.5 * (abs(com_x - 0.5) + abs(com_y - 0.5)) * 2.0)
    symmetry_score = sym if preserve_symmetry or sym > 0.5 else 0.4 + 0.6 * sym

    # level: residual horizon tilt on OUTPUT (after straightening); intentional exempt
    resid = abs(geo.horizon_tilt_deg or 0.0) if geo.n_horizontal else 0.0
    if intentional_tilt:
        level = 0.7
    else:
        level = _clamp01(1.0 - resid / 6.0) if geo.n_horizontal else 0.6

    # framing: protected focal fully inside + not edge-touching + margins
    if fbox is not None:
        inside = G.region_inside(fbox, (0.0, 0.0, 1.0, 1.0))
        edge = G.region_at_edge(fbox, (0.0, 0.0, 1.0, 1.0), edge_tol=0.012)
        margin_ok = not edge
        framing = (1.0 if inside else 0.3) * (1.0 if margin_ok else 0.55)
        if edge:
            notes.append("primary focal touches frame edge")
    else:
        framing = 0.6
    # penalize general edge clutter on border (distracting partials)
    framing = _clamp01(framing * (1.0 - 0.25 * sal.edge_clutter_border))

    gaze_space = _gaze_space(fbox, getattr(prim, "gaze", None), sal)
    movement_space = gaze_space if getattr(prim, "moving", None) else 0.5

    negative_space = _clamp01(sal.negative_space)
    context = _clamp01(0.5 + 0.5 * context_area_fraction)
    resolution = _clamp01(min(1.0, min(output_resolution) / max(1, min_output_px))) if output_resolution[0] else 0.7
    focus = _clamp01((fbox[2] - fbox[0]) * (fbox[3] - fbox[1]) * 6.0) if fbox is not None else 0.45
    focus = 0.5 * focus + 0.5 * (1.0 if pool else 0.4)
    distraction = _clamp01(1.0 - sal.edge_clutter_border)

    subs = {
        "thirds": thirds, "balance": balance, "symmetry": symmetry_score, "level": level,
        "framing": framing, "gaze_space": gaze_space, "movement_space": movement_space,
        "negative_space": negative_space, "context": context, "resolution": resolution,
        "focus": focus, "distraction": distraction,
    }
    wsum = sum(WEIGHTS.values())
    total = sum(WEIGHTS[k] * v for k, v in subs.items()) / wsum
    # small semantic nudge hook (caller supplies semantic_weight-adjusted total separately)
    return CompositionScore(total=round(_clamp01(total), 4), subscores=subs, notes=notes,
                            focal_primary_box=fbox)
