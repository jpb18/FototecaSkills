"""Per-photo composition analysis + orchestration. Reuses cull; renders via photo-render.

Produces, per keeper photo, a structured manifest record + non-destructive XMP +
before/after/overlay previews. Originals are only read. Resume + cache via state.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
from PIL import Image

from . import focal as F
from . import distractions
from . import framing
from . import geometry as G
from . import horizon as H
from . import orientation as O
from . import proposals as P
from . import saliency as S
from . import scoring as SC
from . import siblings
from . import state as ST
from . import xmp_merge as X

COMPOSITION_HEURISTICS_NOTE = (
    "Rules of thirds, balance, symmetry, leading lines, natural framing, gaze/"
    "movement space, negative space, context retention and resolution are "
    "HEURISTICS, not mandates. An already well-composed photograph is left "
    "unchanged. Faces/people are not assumed to be the focal element."
)

HONESTY = (
    "Local CPU-only; deterministic geometry; no network; no source/XMP mutation; "
    "originals read-only; outputs written only under the output directory; "
    "non-destructive + reversible (manifest records original + all params); "
    "no photo-develop tonal edits duplicated; no Adobe pixel-parity claim; "
    "no pose model bundled (body/limb + movement via semantic layer; no fabrication)."
)


def _load_pr_cli():
    """Reuse photo-render cli helpers (resolve_cull_source, build_index, ...)."""
    path = os.path.join(siblings.PHOTO_RENDER_SCRIPTS, "pipeline", "cli.py")
    pkg = siblings.photo_render_pkg()
    spec = importlib.util.spec_from_file_location("photo_render_pipeline.cli", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["photo_render_pipeline.cli"] = mod
    spec.loader.exec_module(mod)
    return mod


def resolve_source(record: Dict[str, Any], source_dir: str, index: Dict[str, List[str]],
                   recursive: bool) -> Optional[str]:
    cli = _load_pr_cli()
    return cli.resolve_cull_source(record, source_dir, index, recursive)


def build_source_index(source_dir: str, recursive: bool, output_dir: Optional[str]) -> Dict[str, List[str]]:
    cli = _load_pr_cli()
    return cli.build_index(source_dir, recursive, output_dir)


def select_keepers(scores: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return siblings.photo_develop_cull_input().automatic_keepers(scores)


def load_cull(cull_arg: str) -> List[Dict[str, Any]]:
    cull_arg = os.path.abspath(cull_arg)
    scores_path = cull_arg if os.path.isfile(cull_arg) else os.path.join(cull_arg, "scores.json")
    if not os.path.isfile(scores_path):
        raise FileNotFoundError(f"cull scores.json not found: {scores_path}")
    import json
    with open(scores_path, encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError(f"malformed scores.json (not a list): {scores_path}")
    return data


# --------------------------------------------------------------------------- #
def _scene_hint(faces: Sequence[F.FocalElement], sal: S.SaliencyResult, semantic: dict) -> str:
    if semantic.get("scene"):
        return str(semantic["scene"])
    nf = len(faces)
    if nf >= 2:
        return "group"
    if nf == 1:
        return "portrait"
    if sal.salient_area_fraction < 0.12 and sal.negative_space > 0.5:
        return "landscape_or_minimal"
    return "object_or_scene"


def _partial_cropped(focal: Sequence[F.FocalElement], crop: G.Crop = G.FULL_CROP) -> List[str]:
    """Protected focal elements not fully inside `crop` (would be sliced)."""
    out = []
    for f in focal:
        if not getattr(f, "protect", True):
            continue
        if not G.region_inside(f.box, crop):
            out.append(f.id)
    return out


def analyze_photo(source_path: str, cull_record: Dict[str, Any], *,
                  semantic: Optional[dict] = None,
                  analysis_max_dim: int = 1200,
                  preserve_tilt: bool = False,
                  min_angle_deg: float = 0.4,
                  max_angle_deg: float = 12.0,
                  min_improvement: float = 0.02,
                  min_output_px: int = 800,
                  min_output_dim: int = 600,
                  min_crop_area: float = 0.30,
                  min_keep: float = 0.55,
                  allow_aspect_change: bool = False,
                  aspect_choices: Sequence[str] = ("keep",),
                  detect_faces_flag: bool = True,
                  source_orientation_override=None,
                  full_oriented_max_dim: int = 0,
                  prefer_clean_edges: bool = False) -> Dict[str, Any]:
    """Full deterministic analysis + candidate selection for one photo. No I/O writes."""
    semantic = semantic or {}
    # oriented full-res analysis image (orientation EXIF-corrected); reuse photo-render decode
    oriented, orientation, original_size = O.load_oriented(
        source_path, orientation_override=source_orientation_override or semantic.get("orientation"),
        max_dim=full_oriented_max_dim)
    W, Hh = oriented.size
    orig_w, orig_h = original_size

    # analysis copy (downscaled)
    analysis = oriented.copy()
    if max(analysis.size) > analysis_max_dim:
        sc = analysis_max_dim / max(analysis.size)
        analysis = analysis.resize((max(1, round(analysis.size[0] * sc)),
                                    max(1, round(analysis.size[1] * sc))), Image.Resampling.LANCZOS)
    rgb = np.asarray(analysis.convert("RGB"))

    geo_refs = H.analyze(rgb)
    sal = S.analyze(rgb)

    focal: List[F.FocalElement] = []
    if detect_faces_flag:
        try:
            focal.extend(F.detect_faces(np.asarray(analysis.convert("RGB"))))
        except Exception:
            pass
    focal.extend(F.from_saliency(sal))
    # reuse photo-cull face signal (not recomputed)
    cull_face = F.cull_face_signal(cull_record)

    # merge semantic focal elements (multimodal layer); deterministic coords still from code
    sem_focal = semantic.get("focal_elements") or []
    for i, fe in enumerate(sem_focal):
        box = fe.get("box")
        if not (isinstance(box, (list, tuple)) and len(box) == 4):
            continue
        focal.append(F.FocalElement(
            id=str(fe.get("id", f"sem_{i}")), type=str(fe.get("type", "object")),
            subtype=str(fe.get("subtype", "")), box=tuple(float(v) for v in box),
            score=float(fe.get("score", 0.7)), source="semantic",
            gaze=tuple(fe["gaze"]) if isinstance(fe.get("gaze"), (list, tuple)) and len(fe["gaze"]) == 2 else None,
            moving=fe.get("moving"), protect=bool(fe.get("protect", True)),
            note=str(fe.get("note", ""))))

    protected = semantic.get("protected_regions") or []
    protected_boxes = [tuple(float(v) for v in b) for b in protected if isinstance(b, (list, tuple)) and len(b) == 4]

    horizon_tilt = geo_refs.horizon_tilt_deg
    preserve_tilt_eff = preserve_tilt or bool(semantic.get("intentional_tilt"))

    cands = P.generate_candidates(
        oriented, focal, sal, geo_refs, width=W, height=Hh, horizon_tilt_deg=horizon_tilt,
        preserve_tilt=preserve_tilt_eff, min_angle_deg=min_angle_deg, max_angle_deg=max_angle_deg,
        min_keep=min_keep, aspect_choices=aspect_choices, allow_aspect_change=allow_aspect_change,
        min_output_px=min_output_px, protected=protected_boxes, semantic=semantic)

    if prefer_clean_edges:
        guard = protected_boxes + [f.box for f in focal if f.protect]
        # Also protect distant people measured during culling. Stage positions
        # are normalized to the oriented proxy in both skills.
        guard.extend(tuple(f["box"]) for f in (cull_record.get("face") or {}).get("faces", [])
                     if f.get("box") and f["area"] >= 0.0007 and f["box"][1] >= 0.19)
        edge = distractions.edge_crop(rgb, guard)
        importance = siblings.subject_importance(rgb)
        if importance is not None:
            stage = framing.stage_framing(rgb, importance, guard, screen_bottom=edge[1] if edge else None)
            if stage:
                stage_crop, stage_people = stage
                cands.append(P.Candidate(id="stage_frame", angle_deg=0, crop=stage_crop, aspect="free",
                                         kind="crop", notes=["frame the people on stage, without the "
                                                             "audience below and the screen above"]))
                edge = None              # the stage crop already leaves the screen out
        if edge:
            edge = keep_frame_aspect(edge, guard)
        if edge and G.crop_area_fraction(edge) >= max(min_keep, min_crop_area):
            cands.append(P.Candidate(id="clean_edges", angle_deg=0, crop=edge, aspect="free",
                                     kind="crop", notes=["trim a strong graphic edge above the scene"]))

    cands = P.evaluate_candidates(
        oriented, cands, focal, width=W, height=Hh, orientation=orientation,
        min_output_px=min_output_px, preserve_symmetry=bool(semantic.get("symmetry")),
        intentional_tilt=preserve_tilt_eff, min_crop_area=min_crop_area,
        min_output_dim=min_output_dim, analysis_max_dim=analysis_max_dim)

    for candidate in cands:
        if candidate.id == "clean_edges" and min(candidate.output_resolution) >= min_output_dim:
            candidate.score.total = min(1.0, candidate.score.total + 0.14)
        if candidate.id == "stage_frame" and min(candidate.output_resolution) >= min_output_dim:
            candidate.score.total = min(1.0, candidate.score.total + 0.22)
    best, improvement = P.select_best(cands, min_improvement=min_improvement)
    original = next(c for c in cands if c.id == "original")

    # A photographer always levels a confidently measured tilt (stage edge,
    # horizon, verticals), whatever the composition score says. Keep the chosen
    # framing and add the rotation, inside the black-free region.
    level_tilt = None if preserve_tilt_eff else confident_tilt(geo_refs, LEVEL_MIN_DEG, max_angle_deg)
    levelled = False
    if level_tilt is not None and abs(best.angle_deg) < LEVEL_MIN_DEG:
        candidate = levelled_candidate(best, level_tilt, W, Hh)
        if best.id == "stage_frame" and not _keeps_box(candidate, stage_people, W, Hh):
            # levelling shrinks the crop: never at the cost of a person on the edge
            candidate = levelled_candidate(original, level_tilt, W, Hh)
        candidate = P.evaluate_candidates(
            oriented, [candidate], focal, width=W, height=Hh, orientation=orientation,
            min_output_px=min_output_px, preserve_symmetry=bool(semantic.get("symmetry")),
            intentional_tilt=preserve_tilt_eff, min_crop_area=min_crop_area,
            min_output_dim=min_output_dim, analysis_max_dim=analysis_max_dim)[0]
        if candidate.crop_area_fraction >= min_crop_area:
            for c in cands:
                c.selected = False
            candidate.selected = True
            cands.append(candidate)
            base_total = original.score.total if original.score else 0.0
            improvement = round((candidate.score.total if candidate.score else base_total) - base_total, 4)
            best, levelled = candidate, True

    geom = G.manifest_geometry(orig_w, orig_h, orientation, best.angle_deg, best.crop)
    before_score = original.score.total if original.score else 0.0
    after_score = best.score.total if best.score else before_score

    # confidence + review
    partial = _partial_cropped(focal, best.crop)
    tilt_uncertain = horizon_tilt is not None and 0.4 <= abs(horizon_tilt) < min_angle_deg
    confidence = _confidence(geo_refs, sal, focal, improvement, semantic, best)
    if best.id in ("clean_edges", "stage_frame"):
        confidence = max(0.7, confidence)
    # a candidate that already rotates by the confident tilt is a levelling too
    if level_tilt is not None and abs(best.angle_deg - G.horizon_tilt_to_angle(level_tilt)) < 0.3:
        levelled = True
    if levelled:
        confidence = max(0.7, confidence)
    needs_review = bool(
        semantic.get("needs_manual_review")
        or confidence < 0.45
        or partial
        or tilt_uncertain
        or (best.id not in ("original", "stage_frame") and not levelled
            and improvement < 2 * min_improvement)
        or min(geom["output_resolution"].values()) < min_output_dim
    )
    rationale = _rationale(best, improvement, horizon_tilt, sal, focal, partial, semantic)

    render_after = G.apply_straighten_crop_pil(analysis, best.angle_deg, best.crop)
    render_orig = analysis
    black_fill = 0.0
    if abs(best.angle_deg) >= 0.4:
        baseline_black = P._black_border_fraction(np.asarray(render_orig.convert("RGB")))
        black_fill = max(0.0, P._black_border_fraction(np.asarray(render_after.convert("RGB"))) - baseline_black)
        if black_fill > 0.02:
            needs_review = True

    record = {
        "id": cull_record.get("asset_id") or _stem(source_path),
        "stem": cull_record.get("asset_id") or _stem(source_path),
        "original_path": os.path.abspath(source_path),
        "cull_file": cull_record.get("file"),
        "cull_category": cull_record.get("category"),
        "cull_score": cull_record.get("score"),
        "orientation": {
            "code": orientation, "name": O.describe(orientation),
            "applied": "EXIF/CRS before straighten+crop",
            "source_size": {"width": orig_w, "height": orig_h},
            "oriented_size": {"width": W, "height": Hh},
        },
        "scene": _scene_hint(focal, sal, semantic),
        "geometry_references": {
            "horizon_tilt_deg": horizon_tilt,
            "horizon_confidence": geo_refs.horizon_confidence,
            "vertical_tilt_deg": geo_refs.vertical_tilt_deg,
            "vertical_confidence": geo_refs.vertical_confidence,
            "perspective_skew_deg": geo_refs.perspective_skew_deg,
            "symmetry_vertical": geo_refs.symmetry_vertical,
            "symmetry_horizontal": geo_refs.symmetry_horizontal,
            "n_horizontal_lines": geo_refs.n_horizontal,
            "n_vertical_lines": geo_refs.n_vertical,
        },
        "saliency": {
            "center_of_mass": list(sal.center_of_mass),
            "negative_space": sal.negative_space,
            "salient_area_fraction": sal.salient_area_fraction,
            "edge_clutter_border": sal.edge_clutter_border,
            "focal_region_count": len(sal.focal_regions),
        },
        "focal_elements": [f.to_dict() for f in focal],
        "cull_face_signal": cull_face,
        "rotation_deg": geom["rotation_deg"],
        "crop_angle_deg": geom["crop_angle_deg"],
        "crop_normalized": geom["crop_normalized"],
        "coordinate_system": geom["coordinate_system"],
        "transform_order": geom["transform_order"],
        "aspect_ratio": geom["aspect_ratio"],
        "output_orientation": geom["output_orientation"],
        "output_resolution": geom["output_resolution"],
        "source_oriented_resolution": geom["source_oriented_resolution"],
        "crop_area_fraction": geom["crop_area_fraction"],
        "before_score": round(before_score, 4),
        "after_score": round(after_score, 4),
        "score_before": original.score.to_dict() if original.score else None,
        "score_after": best.score.to_dict() if best.score else None,
        "improvement": improvement,
        "confidence": round(confidence, 4),
        "rationale": rationale,
        "alternatives": [c.to_dict(orig_w, orig_h, orientation) for c in cands],
        "selected_candidate": best.id,
        "levelled": levelled,
        "level_tilt_deg": level_tilt,
        "changed": best.id != "original",
        "black_rotation_fill": round(float(black_fill), 4),
        "needs_manual_review": needs_review,
        "partial_cropped_elements": partial,
        "semantic": semantic,
        "composition_heuristics_note": COMPOSITION_HEURISTICS_NOTE,
        "non_destructive": True,
        "reversible": True,
    }
    return {
        "record": record, "oriented": oriented, "analysis": analysis,
        "render_after": render_after, "render_orig": render_orig,
        "best": best, "orientation": orientation,
        "original_size": original_size, "oriented_size": (W, Hh),
        "horizon_tilt": horizon_tilt, "geo_refs": geo_refs,
    }


# Smallest tilt worth correcting, and how sure the line detector must be.
LEVEL_MIN_DEG = 0.5
LEVEL_HORIZON_CONFIDENCE = 0.85
LEVEL_VERTICAL_CONFIDENCE = 0.85
# Horizon and verticals disagreeing by more than this means perspective, not tilt.
LEVEL_MAX_DISAGREEMENT_DEG = 1.5


def confident_tilt(geo, min_deg: float = LEVEL_MIN_DEG, max_deg: float = 12.0) -> Optional[float]:
    """Tilt (horizon convention) that the reference lines agree on, else None."""
    hz, hc = geo.horizon_tilt_deg, float(geo.horizon_confidence or 0.0)
    vt, vc = geo.vertical_tilt_deg, float(geo.vertical_confidence or 0.0)
    h_ok = hz is not None and hc >= LEVEL_HORIZON_CONFIDENCE and geo.n_horizontal
    v_ok = vt is not None and vc >= LEVEL_VERTICAL_CONFIDENCE and geo.n_vertical
    tilt = None
    if h_ok and v_ok and abs(hz - vt) > LEVEL_MAX_DISAGREEMENT_DEG:
        return None
    if h_ok:
        tilt = float(hz)
    elif v_ok:
        tilt = float(vt)
    if tilt is None or not (min_deg <= abs(tilt) <= max_deg):
        return None
    return round(tilt, 4)


def keep_frame_aspect(crop: G.Crop, guard: Sequence = ()) -> Optional[G.Crop]:
    """Shrink a crop to the frame's own aspect ratio; None if a guarded box would be cut."""
    l, t, r, b = crop
    w, h = r - l, b - t
    if w <= 0 or h <= 0:
        return None
    if abs(w - h) < 1e-4:
        return G.clamp_crop(crop)
    boxes = [tuple(float(v) for v in box) for box in guard]
    if w > h:            # too wide: narrow around the guarded subjects
        if boxes:
            centre = (min(bx[0] for bx in boxes) + max(bx[2] for bx in boxes)) / 2.0
        else:
            centre = (l + r) / 2.0
        nl = min(max(l, centre - h / 2.0), r - h)
        out = (nl, t, nl + h, b)
    else:                # too tall: keep the top edge, trim the bottom
        out = (l, t, r, t + w)
    if any(bx[0] < out[0] - 1e-6 or bx[2] > out[2] + 1e-6 or bx[1] < out[1] - 1e-6
           or bx[3] > out[3] + 1e-6 for bx in boxes):
        return None
    return G.clamp_crop(out)


def _keeps_box(candidate, box, width: int, height: int) -> bool:
    """Whether a (rotated) candidate crop still contains ``box`` of the unrotated frame."""
    sw, sh = G.straightened_size(width, height, candidate.angle_deg)
    ox, oy = (sw - width) / 2.0, (sh - height) / 2.0
    l, t, r, b = candidate.crop
    bl, bt, br, bb = ((box[0] * width + ox) / sw, (box[1] * height + oy) / sh,
                      (box[2] * width + ox) / sw, (box[3] * height + oy) / sh)
    tol = 0.005
    return l <= bl + tol and r >= br - tol and t <= bt + tol and b >= bb - tol


def levelled_candidate(best, tilt: float, width: int, height: int):
    """``best``'s framing, rotated level and kept inside the black-free region."""
    angle = G.horizon_tilt_to_angle(tilt)
    sw, sh = G.straightened_size(width, height, angle)
    bounds = G.safe_rect_normalized(width, height, angle)
    l, t, r, b = best.crop
    ox, oy = (sw - width) / 2.0, (sh - height) / 2.0
    mapped = ((l * width + ox) / sw, (t * height + oy) / sh,
              (r * width + ox) / sw, (b * height + oy) / sh)
    crop = G.fit_crop_inside(mapped, bounds)
    # keep the frame's aspect ratio after clipping
    cw, ch = (crop[2] - crop[0]) * sw, (crop[3] - crop[1]) * sh
    # the frame's own ratio, unless the photographer asked for a named aspect
    lw, lt, lr, lb = best.crop
    target = (width / max(1.0, height) if best.aspect in ("keep", None, "free")
              else (lr - lw) * width / max(1e-9, (lb - lt) * height))
    if cw / max(1.0, ch) > target * 1.005:
        new_w = ch * target / sw
        cx = (crop[0] + crop[2]) / 2.0
        crop = (cx - new_w / 2.0, crop[1], cx + new_w / 2.0, crop[3])
    elif cw / max(1.0, ch) < target / 1.005:
        new_h = cw / target / sh
        cy = (crop[1] + crop[3]) / 2.0
        if best.id == "clean_edges":     # the top edge was trimmed on purpose
            crop = (crop[0], crop[1], crop[2], crop[1] + new_h)
        else:
            crop = (crop[0], cy - new_h / 2.0, crop[2], cy + new_h / 2.0)
    crop = G.clamp_crop(crop)
    return P.Candidate(id=f"{best.id}_level" if best.id != "original" else "level",
                       angle_deg=angle, crop=crop, aspect="keep", kind="straighten+crop",
                       notes=[f"level measured tilt {tilt:+.2f}° (reference lines agree)"])


def _confidence(geo, sal, focal, improvement, semantic, best) -> float:
    horizon = geo.horizon_confidence if geo.n_horizontal else 0.4
    focal_strength = max([f.score for f in focal], default=0.3)
    sal_quality = 0.3 + 0.7 * min(1.0, sal.salient_area_fraction * 3.0)
    base = 0.35 * horizon + 0.35 * focal_strength + 0.3 * sal_quality
    if best.id == "original":
        base = 0.55 + 0.45 * base   # leaving unchanged is itself confident
    if semantic.get("confidence") is not None:
        base = 0.5 * base + 0.5 * float(semantic["confidence"])
    return max(0.0, min(1.0, base))


def _rationale(best, improvement, horizon_tilt, sal, focal, partial, semantic) -> str:
    if best.id == "original":
        return ("Kept original: no candidate improved composition clearly "
                f"(best improvement {improvement:+.3f}); photograph already acceptable. "
                + (f"Horizon tilt {horizon_tilt}° left as-is." if horizon_tilt else ""))
    parts = [f"Selected '{best.id}' (improvement {improvement:+.3f})."]
    if abs(best.angle_deg) >= 0.4:
        parts.append(f"Straighten {best.angle_deg:+.2f}°" + (f" (measured tilt {horizon_tilt}°)" if horizon_tilt is not None else "") + ".")
    if best.kind.endswith("crop") or "crop" in best.kind:
        cn = best.crop
        parts.append(f"Crop L{cn[0]:.3f} T{cn[1]:.3f} R{cn[2]:.3f} B{cn[3]:.3f}"
                     f" keeping {best.crop_area_fraction:.0%}.")
    if partial:
        parts.append(f"Note: edge-touching protected elements {partial} (review).")
    return " ".join(parts)


def _stem(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0]
