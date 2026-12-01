"""Generate + rank rotation/crop candidates. ORIGINAL always included.

Candidate evaluation uses photo-render's OWN `_straighten_and_crop` on a
downscaled analysis image, then scores the rendered output. Geometry numbers
(crop fractions, output resolution) come from `geometry`, never from an LLM.
A candidate is only *selected* over the original when improvement is clear
(`min_improvement`) and confidence is sufficient. Composition rules are
heuristics, not mandates.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from . import geometry as G
from . import scoring as SC

Box = Tuple[float, float, float, float]

ASPECTS = {
    "keep": None, "1:1": 1.0, "3:2": 1.5, "2:3": 2 / 3, "4:3": 4 / 3, "3:4": 3 / 4,
    "4:5": 4 / 5, "5:4": 5 / 4, "16:9": 16 / 9, "9:16": 9 / 16,
}


@dataclass
class Candidate:
    id: str
    angle_deg: float
    crop: G.Crop
    aspect: Optional[str]
    kind: str                       # original | straighten | crop | straighten+crop | aspect
    # filled after evaluation:
    score: Optional[SC.CompositionScore] = None
    output_resolution: Tuple[int, int] = (0, 0)
    crop_area_fraction: float = 1.0
    notes: List[str] = field(default_factory=list)
    selected: bool = False

    def geometry_dict(self, width: int, height: int, orientation: int) -> dict:
        return G.manifest_geometry(width, height, orientation, self.angle_deg, self.crop)

    def to_dict(self, width: int, height: int, orientation: int) -> dict:
        g = self.geometry_dict(width, height, orientation)
        return {
            "id": self.id, "kind": self.kind, "angle_deg": round(self.angle_deg, 4),
            "aspect": self.aspect, "crop_normalized": g["crop_normalized"],
            "output_resolution": g["output_resolution"], "aspect_ratio": g["aspect_ratio"],
            "crop_area_fraction": g["crop_area_fraction"],
            "score": None if self.score is None else self.score.to_dict(),
            "selected": self.selected, "notes": list(self.notes),
        }


def _focal_union(focal: Sequence) -> Optional[Box]:
    boxes = [f.box for f in focal if getattr(f, "protect", True)]
    if not boxes:
        boxes = [f.box for f in focal]
    if not boxes:
        return None
    l = min(b[0] for b in boxes); t = min(b[1] for b in boxes)
    r = max(b[2] for b in boxes); b = max(b[3] for b in boxes)
    return (l, t, r, b)


def _primary_focal(focal: Sequence) -> Optional[Box]:
    prot = [f for f in focal if getattr(f, "protect", True)] or list(focal)
    if not prot:
        return None
    return max(prot, key=lambda f: f.score).box


def _fit_aspect(w: float, h: float, aspect: float):
    """Largest width x height of `aspect` that fits inside w x h."""
    if w / h >= aspect:
        return h * aspect, h
    return w, w / aspect


def _crop_for_aspect(focus: Optional[Box], aspect: float, src_w: int, src_h: int,
                     bounds: G.Crop = G.FULL_CROP, margin: float = 0.06,
                     min_keep: float = 0.55) -> G.Crop:
    """Pixel-space crop of target output `aspect` containing `focus`, inside `bounds`.

    `focus` is normalized in the (straightened) source frame; src_w/src_h are
    its pixel dims. `bounds` is the black-free safe region (normalized) of the
    straightened canvas. Output aspect = crop_px_w / crop_px_h == aspect, unless
    the subject cannot fit at that aspect inside bounds (then bounds win and the
    caller records the deviation as a note).
    """
    src_w = max(1, int(src_w)); src_h = max(1, int(src_h))
    bl, bt, br, bb = bounds
    bw_px = max(1.0, (br - bl) * src_w); bh_px = max(1.0, (bb - bt) * src_h)
    bounds_area = bw_px * bh_px
    cw_px, ch_px = _fit_aspect(bw_px, bh_px, aspect)
    # min area retention (relative to the usable bounds area)
    if cw_px * ch_px < min_keep * bounds_area:
        s = ((min_keep * bounds_area) / max(1e-9, cw_px * ch_px)) ** 0.5
        cw_px, ch_px = _fit_aspect(min(bw_px, cw_px * s), min(bh_px, ch_px * s), aspect)
    if focus is not None:
        fw_px = (focus[2] - focus[0]) * src_w; fh_px = (focus[3] - focus[1]) * src_h
        fcx_px = (focus[0] + focus[2]) / 2.0 * src_w; fcy_px = (focus[1] + focus[3]) / 2.0 * src_h
        need_w = fw_px + 2 * margin * src_w; need_h = fh_px + 2 * margin * src_h
        cw2 = max(cw_px, need_w); ch2 = cw2 / aspect
        if ch2 < need_h:
            ch2 = need_h; cw2 = ch2 * aspect
        if cw2 <= bw_px + 1e-6 and ch2 <= bh_px + 1e-6:
            cw_px, ch_px = cw2, ch2
            l_px = fcx_px - cw_px / 2.0; t_px = fcy_px - ch_px / 2.0
        else:
            # subject cannot fit at this aspect inside the safe area: keep it whole
            cw_px, ch_px = bw_px, bh_px
            l_px = bl * src_w; t_px = bt * src_h
    else:
        l_px = bl * src_w + (bw_px - cw_px) / 2.0
        t_px = bt * src_h + (bh_px - ch_px) / 2.0
    # clamp inside bounds
    min_l = bl * src_w; max_l = bl * src_w + bw_px - cw_px
    min_t = bt * src_h; max_t = bt * src_h + bh_px - ch_px
    l_px = max(min_l, min(max_l, l_px)); t_px = max(min_t, min(max_t, t_px))
    return G.clamp_crop((l_px / src_w, t_px / src_h,
                         (l_px + cw_px) / src_w, (t_px + ch_px) / src_h))


def generate_candidates(oriented: Image.Image,
                        focal: Sequence,
                        saliency_result,
                        geo_refs,
                        *,
                        width: int, height: int,
                        horizon_tilt_deg: Optional[float],
                        preserve_tilt: bool = False,
                        min_angle_deg: float = 0.4,
                        max_angle_deg: float = 12.0,
                        straighten_confidence_min: float = 0.25,
                        min_keep: float = 0.55,
                        aspect_choices: Sequence[str] = ("keep",),
                        allow_aspect_change: bool = False,
                        min_output_px: int = 800,
                        protected: Optional[Sequence[Box]] = None,
                        semantic: Optional[dict] = None) -> List[Candidate]:
    """Build candidate list (always includes original). Deterministic order."""
    semantic = semantic or {}
    focus = _primary_focal(focal)
    union = _focal_union(focal)
    prot_boxes: List[Box] = list(protected or [])
    prot_boxes += [f.box for f in focal if getattr(f, "protect", True)]

    cands: List[Candidate] = []
    cands.append(Candidate(id="original", angle_deg=0.0, crop=G.FULL_CROP, aspect="keep", kind="original"))

    # straighten angle
    straighten = 0.0
    if not preserve_tilt and not semantic.get("intentional_tilt"):
        if horizon_tilt_deg is not None and abs(horizon_tilt_deg) >= min_angle_deg:
            ang = G.horizon_tilt_to_angle(horizon_tilt_deg)
            if abs(ang) <= max_angle_deg and geo_refs.horizon_confidence >= straighten_confidence_min:
                straighten = ang
    straighten = round(straighten, 4)

    if abs(straighten) >= min_angle_deg:
        cands.append(Candidate(id="straighten", angle_deg=straighten, crop=G.FULL_CROP,
                               aspect="keep", kind="straighten",
                               notes=[f"straighten accidental tilt {horizon_tilt_deg}°"]))

    # frame dims are resolved per-candidate below (rotated candidates use the
    # straightened canvas; angle-0 candidates use the oriented frame)
    oriented_w, oriented_h = oriented.size

    def rescale_focus_to_straightened(fb: Optional[Box]) -> Optional[Box]:
        # approximate: keep normalized (straightening slightly moves edges)
        return fb

    focus_s = rescale_focus_to_straightened(focus)

    aspect_list = list(aspect_choices) if allow_aspect_change else ["keep"]
    if "keep" not in aspect_list:
        aspect_list = ["keep"] + aspect_list

    angles = sorted({straighten, 0.0} if abs(straighten) >= min_angle_deg else {0.0})
    for ang in angles:
        straight_on = abs(ang) >= min_angle_deg
        # each candidate must be computed in the frame it is actually rendered on
        if straight_on:
            fw, fh = G.straightened_size(oriented_w, oriented_h, ang)
            bounds = G.safe_rect_normalized(oriented_w, oriented_h, ang)
        else:
            fw, fh = oriented_w, oriented_h
            bounds = G.FULL_CROP
        frame_aspect = fw / max(1, fh)
        for aspect_name in aspect_list:
            target_aspect = ASPECTS.get(aspect_name)
            aspect_out = frame_aspect if target_aspect is None else target_aspect
            crop = _crop_for_aspect(focus_s, aspect_out, fw, fh, bounds=bounds, min_keep=min_keep)
            aspect_note = ""
            if target_aspect is not None:
                got = G.crop_aspect_ratio(crop, fw, fh)
                if abs(got - target_aspect) / target_aspect > 0.02:
                    aspect_note = (f"aspect {got:.3f} deviates from requested {aspect_name} "
                                   f"({target_aspect:.3f}); subject cannot fit at that aspect")
            # protect subjects
            if prot_boxes:
                crop = G.expand_crop_to_contain(crop, prot_boxes, margin=0.01)
                if target_aspect is not None:
                    got2 = G.crop_aspect_ratio(crop, fw, fh)
                    if abs(got2 - target_aspect) / target_aspect > 0.02:
                        aspect_note = (f"aspect {got2:.3f} deviates from requested {aspect_name} "
                                       f"({target_aspect:.3f}); protected subject forced widening")
            # never leave the black-free region
            if straight_on:
                crop = G.fit_crop_inside(crop, bounds)
            crop = G.clamp_crop(crop)
            is_full = (crop == G.FULL_CROP)
            if is_full and aspect_name == "keep" and not straight_on:
                continue
            kind = "straighten+crop" if straight_on else "crop"
            cid = f"crop_{aspect_name}" + ("_straight" if straight_on else "")
            cands.append(Candidate(id=cid, angle_deg=ang, crop=crop, aspect=aspect_name,
                                   kind=kind, notes=[aspect_note] if aspect_note else []))
        # straighten-only candidate: full crop but clipped to the safe region
        if straight_on:
            crop = G.clamp_crop(bounds)
            cands.append(Candidate(id="straighten_safe", angle_deg=ang, crop=crop,
                                   aspect="keep", kind="straighten",
                                   notes=["straighten clipped to black-free region"]))

    # dedupe by (angle,crop,aspect)
    seen = set(); out: List[Candidate] = []
    for c in cands:
        key = (round(c.angle_deg, 3), tuple(round(v, 4) for v in c.crop), c.aspect)
        if key in seen:
            continue
        seen.add(key); out.append(c)
    return out


def evaluate_candidates(oriented: Image.Image, cands: Sequence[Candidate],
                        focal: Sequence, *, width: int, height: int,
                        orientation: int, min_output_px: int = 800,
                        preserve_symmetry: bool = False, intentional_tilt: bool = False,
                        min_crop_area: float = 0.30, min_output_dim: int = 600,
                        analysis_max_dim: int = 700) -> List[Candidate]:
    """Render each candidate on a downscaled copy + score. Deterministic."""
    # downscale analysis image for speed; normalized coords unaffected
    analysis = oriented.copy()
    if max(analysis.size) > analysis_max_dim:
        scale = analysis_max_dim / max(analysis.size)
        analysis = analysis.resize((max(1, round(analysis.size[0] * scale)),
                                    max(1, round(analysis.size[1] * scale))), Image.Resampling.LANCZOS)
    aw, ah = analysis.size
    oriented_w, oriented_h = oriented.size

    baseline_black = None
    for c in cands:
        out_img = G.apply_straighten_crop_pil(analysis, c.angle_deg, c.crop)
        rgb = np.asarray(out_img.convert("RGB"))
        black = _black_border_fraction(rgb)
        if baseline_black is None and abs(c.angle_deg) < 1e-9 and c.crop == G.FULL_CROP:
            baseline_black = black       # dark content already present in the photo
        # focal on output: cheap re-detect not needed; saliency used inside scoring
        area = G.crop_area_fraction(c.crop)
        # full-res output size from geometry (not the downscaled analysis)
        full = G.predicted_output_size(oriented_w, oriented_h, c.angle_deg, c.crop)
        c.output_resolution = full
        c.crop_area_fraction = round(area, 4)
        # preservation: predicted output dims + crop area
        notes = []
        if area < min_crop_area:
            notes.append(f"crop keeps {area:.0%} < {min_crop_area:.0%}; risk of context loss")
        if min(full) < min_output_dim:
            notes.append(f"output {full} below {min_output_dim}px; resolution risk")
        # score output image; pass focal from input (approx) -> scoring re-derives saliency
        sc = SC.score_composition(
            rgb, focal, context_area_fraction=area, output_resolution=full,
            preserve_symmetry=preserve_symmetry, intentional_tilt=intentional_tilt,
            min_output_px=min_output_px)
        # penalize candidates that slice protected regions (check on input space crop)
        pen = _slicing_penalty(c, focal)
        excess = max(0.0, black - (baseline_black or 0.0))
        if abs(c.angle_deg) >= 0.4 and excess > 0.02:
            pen = max(pen, min(0.45, excess * 2.5))
            notes.append(f"black rotation fill {excess:.1%} above source")
        total = sc.total * (1.0 - pen)
        sc.total = round(total, 4)
        sc.notes = sc.notes + notes
        if pen:
            sc.notes.append(f"protected region sliced penalty {pen:.2f}")
        c.score = sc
        c.notes = list(c.notes) + notes
    return list(cands)


def _black_border_fraction(rgb: np.ndarray) -> float:
    """Fraction of the outer 8% ring that is near-black (rotation fill artifact)."""
    h, w = rgb.shape[:2]
    ring = max(1, int(min(h, w) * 0.08))
    g = rgb.mean(axis=2)
    mask = np.zeros((h, w), bool)
    mask[:ring, :] = True; mask[-ring:, :] = True
    mask[:, :ring] = True; mask[:, -ring:] = True
    if not mask.any():
        return 0.0
    dark = (g < 12.0) & mask
    return float(dark.sum() / max(1, mask.sum()))


def _slicing_penalty(c: Candidate, focal: Sequence) -> float:
    """Penalty if crop slices a protected focal region in straightened input space."""
    prot = [f.box for f in focal if getattr(f, "protect", True)]
    if not prot:
        return 0.0
    # in straightened frame focal positions shift slightly; approximate with original normalized
    l, t, r, b = c.crop
    worst = 0.0
    for pb in prot:
        full_area = max(EPS_AREA, (pb[2] - pb[0]) * (pb[3] - pb[1]))
        inside_area = G.region_intersection_area(pb, (l, t, r, b))
        if inside_area + 1e-6 < full_area:
            worst = max(worst, 1.0 - inside_area / full_area)
    return round(min(0.5, worst), 4)


EPS_AREA = 1e-6


def select_best(cands: Sequence[Candidate], *, min_improvement: float = 0.02,
                confidence_min: float = 0.0, original_id: str = "original") -> Tuple[Candidate, float]:
    """Pick best candidate; default to original unless clear improvement."""
    original = next((c for c in cands if c.id == original_id), cands[0])
    base = original.score.total if original.score else 0.0
    best = original
    best_total = base
    for c in cands:
        if c.id == original_id or c.score is None:
            continue
        if c.score.total > best_total + min_improvement and c.score.total >= base + min_improvement:
            if min(c.output_resolution) >= 1 and c.crop_area_fraction >= 0.30:
                best = c; best_total = c.score.total
    # clear tie preference for original
    if best is not original and best_total - base < min_improvement:
        best = original
    for c in cands:
        c.selected = (c is best)
    original.selected = (original is best)
    improvement = round((best_total - base), 4)
    return best, improvement
