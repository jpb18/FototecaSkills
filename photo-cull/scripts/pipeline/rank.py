"""Scoring + classification.

For each photo we compute a composite score (0-100, higher = better) and apply
explicit, conservative rules to assign a category:

  REJECT  - clear evidence of a defect (very blurry, extreme exposure, strong
            banding, or confidently-closed eyes on a detected face).
  REVIEW  - moderate / borderline issues worth a human look.
  KEEP    - no meaningful issue.

The rules are deliberately conservative: when in doubt the photo is kept.
"""
from __future__ import annotations

from typing import Dict, Any, List, Optional

from . import config as C


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _norm_sharpness(sharpness: float) -> float:
    """0 (worst) .. 1 (at SHARP_KEEP)."""
    return _clamp(sharpness / C.SHARP_KEEP, 0.0, 1.0)


def _norm_motion(motion: float) -> float:
    """motion is already [0,1], higher = less directional blur."""
    return _clamp(motion, 0.0, 1.0)


def _norm_exposure(hl_clip: float, sh_clip: float, mean_lum: float) -> float:
    """1 (well exposed) .. 0 (clipped / far outside comfort band)."""
    p_hl = _clamp((hl_clip - C.HIGHLIGHT_CLIP_OK) / C.HIGHLIGHT_CLIP_REJECT, 0.0, 1.0)
    p_sh = _clamp((sh_clip - C.SHADOW_CLIP_OK) / C.SHADOW_CLIP_REJECT, 0.0, 1.0)
    # Mean luminance penalty: 0 inside [LOW, HIGH], grows linearly outside.
    if mean_lum > C.MEAN_LUM_HIGH:
        p_lum = _clamp((mean_lum - C.MEAN_LUM_HIGH) / (C.MEAN_LUM_HIGH - C.MEAN_LUM_LOW), 0.0, 1.0)
    elif mean_lum < C.MEAN_LUM_LOW:
        p_lum = _clamp((C.MEAN_LUM_LOW - mean_lum) / (C.MEAN_LUM_HIGH - C.MEAN_LUM_LOW), 0.0, 1.0)
    else:
        p_lum = 0.0
    return _clamp(1.0 - max(p_hl, p_sh, p_lum), 0.0, 1.0)


def _norm_banding(banding: float) -> float:
    """1 (no banding) .. 0 (at BANDING_REJECT)."""
    return _clamp(1.0 - _clamp(banding / C.BANDING_REJECT, 0.0, 1.0), 0.0, 1.0)


def _photo_eye_state(face: Dict[str, Any]) -> tuple:
    """Return the photo-level eye state: (state, reason).

    state is one of ``OPEN``, ``CLOSED`` or ``INDETERMINATE``.

    A photo is:
      * CLOSED when any face has confirmed closed eyes;
      * INDETERMINATE when a face's eye state cannot be determined and no face
        has clearly open eyes;
      * OPEN otherwise (including no face detected).
    """
    faces = face.get("faces", [])
    if not faces:
        return "OPEN", "no face detected"
    states = [f.get("eye_state", "INDETERMINATE") for f in faces]
    if all(s == "UNASSESSED" for s in states):
        return "OPEN", "eyes unassessed on distant faces"
    if any(s == "CLOSED" for s in states):
        n_closed = sum(1 for s in states if s == "CLOSED")
        return "CLOSED", f"{n_closed} face(s) with closed eyes"
    if any(s == "INDETERMINATE" for s in states) and not any(s == "OPEN" for s in states):
        return "INDETERMINATE", "eye state indeterminate (profile / too small / ambiguous)"
    return "OPEN", "visible face(s) have open eyes"


def _norm_face(face: Dict[str, Any]) -> float:
    """1 (no issue / open eyes) .. 0 (confidently closed eyes)."""
    state, _ = _photo_eye_state(face)
    if state == "CLOSED":
        return 0.0
    if state == "INDETERMINATE":
        return 0.5
    return 1.0


def composite_score(metrics: Dict[str, float], face: Dict[str, Any]) -> float:
    """Composite score 0-100 (higher = better)."""
    s = (
        C.WEIGHTS["sharpness"] * _norm_sharpness(metrics["sharpness"])
        + C.WEIGHTS["motion"] * _norm_motion(metrics["motion"])
        + C.WEIGHTS["exposure"] * _norm_exposure(metrics["hl_clip"], metrics["sh_clip"], metrics["mean_lum"])
        + C.WEIGHTS["banding"] * _norm_banding(metrics["banding"])
        + C.WEIGHTS["face"] * _norm_face(face)
    )
    return round(100.0 * s, 2)


def classify(metrics: Dict[str, float], face: Dict[str, Any]) -> Dict[str, Any]:
    """Assign the *technical* category + reasons (sharpness, exposure, banding,
    eyes). Duplicate/sequence logic is applied separately in ``finalize``.

    Returns a dict with ``technical_category`` (REJECT/REVIEW/KEEP), ``reject``,
    ``review``, ``reasons``, ``score``, ``eye_state``, ``eye_reason``.
    """
    reasons: List[str] = []
    reject: List[str] = []
    review: List[str] = []

    sharp = metrics["sharpness"]
    motion = metrics["motion"]
    hl = metrics["hl_clip"]
    sh = metrics["sh_clip"]
    ml = metrics["mean_lum"]
    band = metrics["banding"]

    # --- Sharpness / motion blur ---
    if sharp < C.SHARP_REJECT:
        reject.append(f"baixa nitidez (nitidez={sharp:.2f})")
    elif sharp < C.SHARP_KEEP:
        acutance = metrics.get("edge_acutance")
        if acutance is not None and acutance < 2.10:
            reject.append(f"arestas pouco definidas na zona central (acutância={acutance:.2f})")
        else:
            review.append(f"nitidez intermediária (nitidez={sharp:.2f})")

    if motion < C.MOTION_REJECT:
        # Only treat as reject when sharpness is also low (true motion blur)
        if sharp < C.SHARP_KEEP:
            reject.append(f"desfoque por movimento (ratio={motion:.2f})")
        else:
            review.append(f"possível desfoque por movimento (ratio={motion:.2f})")
    elif motion < C.MOTION_OK:
        review.append(f"desfoque direcional leve (ratio={motion:.2f})")

    # --- Exposure ---
    if hl > C.HIGHLIGHT_CLIP_REJECT:
        reject.append(f"sobrexposta (destaque clip {hl*100:.1f}%)")
    elif hl > C.HIGHLIGHT_CLIP_OK:
        review.append(f"destaque leve (clip {hl*100:.1f}%)")

    if sh > C.SHADOW_CLIP_REJECT:
        reject.append(f"subexposta (sombra clip {sh*100:.1f}%)")
    elif sh > C.SHADOW_CLIP_OK:
        review.append(f"sombra leve (clip {sh*100:.1f}%)")

    if ml > C.MEAN_LUM_HIGH:
        review.append(f"luminância alta (média={ml:.0f})")
    elif ml < C.MEAN_LUM_LOW:
        review.append(f"luminância baixa (média={ml:.0f})")

    # --- Banding ---
    if band > C.BANDING_REJECT:
        reject.append(f"banding (score={band:.2f})")
    elif band > C.BANDING_OK:
        review.append(f"banding leve (score={band:.2f})")

    # --- Eyes ---
    eye_state, eye_reason = _photo_eye_state(face)
    if eye_state == "CLOSED":
        reject.append(f"olhos fechados ({eye_reason})")

    # Technical category from reject/review reasons (the INDETERMINATE eye
    # marker is handled by the overlay below, not counted here as a normal
    # review reason).
    technical_category = "KEEP"
    if reject:
        technical_category = "REJECT"
    elif review:
        technical_category = "REVIEW"

    # Overlay the eye state: CLOSED forces REJECT; INDETERMINATE only applies
    # when there are no other issues (base is KEEP).
    if eye_state == "CLOSED":
        technical_category = "REJECT"
    elif eye_state == "INDETERMINATE" and technical_category == "KEEP":
        technical_category = "INDETERMINATE"

    reasons = reject + review
    if eye_state == "INDETERMINATE" and technical_category == "INDETERMINATE":
        reasons.append(f"estado dos olhos indeterminado ({eye_reason})")

    return {"technical_category": technical_category,
            "score": composite_score(metrics, face),
            "reject": reject, "review": review, "reasons": reasons,
            "eye_state": eye_state, "eye_reason": eye_reason}


def finalize(technical: Dict[str, Any], is_duplicate: bool, is_keeper: bool,
             duplicate_of: Optional[str] = None) -> Dict[str, Any]:
    """Combine the technical classification with the duplicate/sequence status.

    - A clear technical defect always -> REJECT.
    - A duplicate of a better photo (no defect) -> REVIEW (conservative; a
      duplicate is redundancy, not a defect).
    - A keeper keeps its technical category (KEEP if clean, REVIEW if it has a
      moderate issue).
    """
    cat = technical["technical_category"]
    reasons = list(technical["reasons"])
    if is_duplicate:
        if cat != "REJECT":
            cat = "REVIEW"
            reason = f"duplicata da sequência"
            if duplicate_of:
                reason += f" (a melhor é {duplicate_of})"
            reasons.append(reason)
    return {"category": cat, "score": technical["score"],
            "reject": technical["reject"], "review": technical["review"],
            "reasons": reasons, "eye_state": technical["eye_state"],
            "eye_reason": technical["eye_reason"],
            "is_duplicate": is_duplicate, "is_keeper": is_keeper,
            "duplicate_of": duplicate_of}
