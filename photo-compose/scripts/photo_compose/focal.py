"""Focal-element extraction (deterministic CV + reused photo-cull analysis).

Focal elements are NOT assumed to be people/faces. Types we can emit from CV:
  person_face, person (approx), animal, object, architecture, landscape,
  region (saliency), text... semantic types are added by the multimodal layer
  via `semantic.json`. We reuse photo-cull's `face` record when present, AND
  re-detect faces on our oriented analysis image to recover bounding boxes +
  gaze + pose-lite that photo-cull does not persist.

Reuses photo-cull's bundled MediaPipe `face_landmarker.task` (no download).
Falls back to OpenCV Haar frontal-face. Profile faces may be missed (honest).
NOTE: no pose model is bundled with the pipeline; full body/limb detection and
movement are reported via the semantic layer + saliency, not fabricated.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

from . import siblings

Box = Tuple[float, float, float, float]

# MediaPipe FaceMesh indices
_LEFT_EYE = [33, 160, 158, 133, 153, 144]
_RIGHT_EYE = [362, 385, 387, 263, 373, 380]
_NOSE_TIP = 1
_LEFT_IRIS = [468, 469, 470, 471, 472]
_RIGHT_IRIS = [473, 474, 475, 476, 477]
_LEFT_EAR_LM = 234
_RIGHT_EAR_LM = 233


@dataclass
class FocalElement:
    id: str
    type: str                      # person_face | person | animal | object | architecture | landscape | region | ...
    subtype: str = ""
    box: Box = (0.0, 0.0, 0.0, 0.0)  # normalized in oriented input frame
    score: float = 0.0             # focal strength 0..1
    source: str = "cv"             # cv | saliency | cull | semantic
    gaze: Optional[Tuple[float, float]] = None   # unit gaze direction (x right, y down), None if unknown
    moving: Optional[bool] = None
    protect: bool = True           # don't slice in crop
    note: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "type": self.type, "subtype": self.subtype,
            "box": [round(v, 4) for v in self.box], "score": round(self.score, 4),
            "source": self.source,
            "gaze": None if self.gaze is None else [round(self.gaze[0], 4), round(self.gaze[1], 4)],
            "moving": self.moving, "protect": self.protect, "note": self.note,
            "extra": self.extra,
        }


def _bbox_norm(pts: np.ndarray, w: int, h: int) -> Box:
    xs = pts[:, 0]; ys = pts[:, 1]
    l = float(max(0.0, xs.min() / w)); t = float(max(0.0, ys.min() / h))
    r = float(min(1.0, xs.max() / w)); b = float(min(1.0, ys.max() / h))
    return (l, t, r, b)


def _pt(pts: np.ndarray, i: int, w: int, h: int) -> Tuple[float, float]:
    return (float(pts[i][0] / w), float(pts[i][1] / h))


def _gaze(pts_px: np.ndarray, w: int, h: int) -> Optional[Tuple[float, float]]:
    """Estimate gaze unit vector from iris position within eye corners.

    MediaPipe 478-landmark mesh includes iris (468..477). Gaze proxy: iris
    center offset from eye mid-corner, normalized by eye width. None if iris
    landmarks unavailable. This is a coarse horizontal+vertical gaze hint.
    """
    if len(pts_px) < 478:
        return None
    def center(idxs):
        p = pts_px[idxs]
        return p.mean(axis=0)
    gx = []; gy = []
    for eye, iris in ((_LEFT_EYE, _LEFT_IRIS), (_RIGHT_EYE, _RIGHT_IRIS)):
        try:
            c1 = pts_px[eye[0]]; c2 = pts_px[eye[3]]   # outer/inner corners
            mid = (c1 + c2) / 2.0
            eye_w = float(np.hypot(*(c2 - c1))) + 1e-6
            iris_c = center(iris)
            gx.append((iris_c[0] - mid[0]) / eye_w * 2.0)
            gy.append((iris_c[1] - mid[1]) / eye_w * 2.0)
        except Exception:
            continue
    if not gx:
        return None
    x = float(np.clip(np.mean(gx), -1, 1)); y = float(np.clip(np.mean(gy), -1, 1))
    n = math.hypot(x, y)
    if n < 1e-3:
        return (0.0, 0.0)
    return (x, y)


def _mediapipe_faces(rgb: np.ndarray) -> List[FocalElement]:
    """MediaPipe FaceLandmarker on oriented RGB -> face focal elements (reuses photo-cull model)."""
    try:
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision
    except Exception:
        return []
    if not siblings.FACE_LANDMARKER_TASK or not _isfile(siblings.FACE_LANDMARKER_TASK):
        return []
    h, w = rgb.shape[:2]
    try:
        base = mp_python.BaseOptions(model_asset_path=siblings.FACE_LANDMARKER_TASK)
        opts = vision.FaceLandmarkerOptions(
            base_options=base, num_faces=12, min_face_detection_confidence=0.3,
            min_face_presence_confidence=0.3, output_face_blendshapes=False)
        landmarker = vision.FaceLandmarker.create_from_options(opts)
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
        result = landmarker.detect(mp_img)
        landmarker.close()
    except Exception:
        return []
    faces = getattr(result, "face_landmarks", None) or []
    out: List[FocalElement] = []
    for i, fl in enumerate(faces):
        pts = np.array([[p.x * w, p.y * h] for p in fl], dtype=np.float32)
        if len(pts) == 0:
            continue
        box = _bbox_norm(pts, w, h)
        area = max(0.0, (box[2] - box[0]) * (box[3] - box[1]))
        gaze = _gaze(pts, w, h)
        out.append(FocalElement(
            id=f"face_{i}", type="person_face", subtype="face", box=box,
            score=float(min(1.0, 0.4 + 2.0 * area)), source="mediapipe",
            gaze=gaze, protect=True, note="face landmarks; iris gaze proxy",
            extra={"area": round(area, 5)}))
    out.sort(key=lambda f: f.score, reverse=True)
    return out


def _isfile(p: str) -> bool:
    import os
    return bool(p) and os.path.isfile(p)


def _haar_faces(rgb: np.ndarray) -> List[FocalElement]:
    try:
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    except Exception:
        return []
    h, w = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    rects = cascade.detectMultiScale(gray, 1.1, 5, minSize=(24, 24))
    out: List[FocalElement] = []
    for i, (x, y, cw, ch) in enumerate(rects):
        box = (x / w, y / h, (x + cw) / w, (y + ch) / h)
        out.append(FocalElement(id=f"haar_{i}", type="person_face", subtype="face",
                                box=box, score=float(min(1.0, 0.4 + 2.0 * cw * ch / (w * h))),
                                source="haar", protect=True, note="OpenCV Haar fallback"))
    return out


def detect_faces(rgb: np.ndarray) -> List[FocalElement]:
    faces = _mediapipe_faces(rgb)
    if not faces:
        faces = _haar_faces(rgb)
    return faces


def from_saliency(sal_result, max_regions: int = 6) -> List[FocalElement]:
    out: List[FocalElement] = []
    for i, b in enumerate(sal_result.focal_regions[:max_regions]):
        area = (b[2] - b[0]) * (b[3] - b[1])
        if area <= 0.0005:
            continue
        out.append(FocalElement(
            id=f"sal_{i}", type="region", subtype="saliency", box=tuple(b),
            score=float(min(1.0, 0.3 + area)), source="saliency",
            protect=False, note="saliency region; not necessarily a semantic subject"))
    return out


def cull_face_signal(cull_record: Dict[str, Any]) -> Dict[str, Any]:
    """Summarize photo-cull `face` (reused, not recomputed)."""
    f = (cull_record or {}).get("face") or {}
    return {
        "n_faces": f.get("n_faces", 0),
        "avg_ear": f.get("avg_ear"),
        "eye_state": (cull_record or {}).get("eye_state"),
        "faces": [
            {"area": x.get("area"), "eye_state": x.get("eye_state"),
             "profile_ratio": x.get("profile_ratio"), "conf": x.get("conf")}
            for x in (f.get("faces") or [])
        ],
    }
