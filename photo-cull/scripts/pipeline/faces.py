"""Face / eye analysis via mediapipe FaceLandmarker + OCEC eye classifier.

For every detected face we:
  * compute the Eye Aspect Ratio (EAR) for each eye (geometric signal),
  * run the OCEC open/closed-eye classifier on each eye (learned signal),
  * compute a frontality indicator (eye-span / ear-span) to spot profile views,

and classify the face's eye state as OPEN / CLOSED / INDETERMINATE.

INDETERMINATE is used when the eye state cannot be reliably determined:
  - the face is too small to analyze,
  - the face is in profile (frontality too low to trust EAR/OCEC),
  - the eye crops are too small for the OCEC classifier,
  - the geometric (EAR) and learned (OCEC) signals conflict.

The goal is to AVOID mis-flagging profile (or otherwise ambiguous) faces as
having closed eyes.

Detection strategy
------------------
The FaceLandmarker is a frontal-face detector, so profile faces are usually not
detected at all (which is exactly what we want). For robustness across face
sizes we detect on the full image plus a 3x3 overlapping tile grid, then merge
duplicates by bounding-box IoU.

API compatibility
-----------------
Newer mediapipe (>= 1.x) returns ``result.face_landmarks`` as a list of faces
where each face is a *list of NormalizedLandmark* (normalized 0-1 coords, no
``.bounding_box`` / ``.score`` / ``.landmark_positions``). Older mediapipe
returns a list of ``FaceLandmarks`` objects. We handle both.
"""
from __future__ import annotations

import os
from typing import Dict, Any, List, Tuple, Optional

import numpy as np
import cv2
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision


class _SuppressNativeStderr:
    """Context manager that points OS fd 2 at devnull temporarily.

    mediapipe prints C++-level warnings (e.g. "Feedback manager requires a
    model with a single signature...") directly to fd 2, which bypasses Python's
    sys.stderr and can make shell tools report a failed exit code. We only
    suppress it around model creation, where those warnings are informational.
    """

    def __enter__(self):
        self._old_fd = os.dup(2)
        self._devnull = os.open(os.devnull, os.O_RDWR)
        os.dup2(self._devnull, 2)
        return self

    def __exit__(self, *exc):
        os.dup2(self._old_fd, 2)
        os.close(self._old_fd)
        os.close(self._devnull)
        return None


# Canonical EAR landmark sets (order: p1, p2, p3, p4, p5, p6).
# p1/p4 = eye corners; p2/p3 = upper lid; p5/p6 = lower lid.
LEFT_EYE = [33, 160, 158, 133, 153, 144]
RIGHT_EYE = [362, 385, 387, 263, 373, 380]
LEFT_EAR_LM = 234
RIGHT_EAR_LM = 233


def _dist(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.hypot(a[0] - b[0], a[1] - b[1]))


def _ear(pts: np.ndarray, idx: List[int]) -> float:
    p = [pts[i] for i in idx]
    p1, p2, p3, p4, p5, p6 = p
    d14 = _dist(p1, p4)
    if d14 < 1e-6:
        return float("nan")
    return (_dist(p2, p6) + _dist(p3, p5)) / (2.0 * d14)


class OCECEyeClassifier:
    """OCEC (open/closed eye) classifier.

    Input: an RGB crop of a single eye (any size). Output: ``prob_open`` in
    [0, 1] (1 = open, 0 = closed). The model expects a 24x40 (HxW) patch,
    normalized to [0, 1], NCHW.
    """

    def __init__(self, model_path: str):
        import onnxruntime as ort
        self._session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])

    def predict(self, rgb_crop: np.ndarray) -> float:
        resized = cv2.resize(rgb_crop, (40, 24), interpolation=cv2.INTER_LINEAR)
        x = resized.astype(np.float32) / 255.0
        x = np.transpose(x, (2, 0, 1))  # HWC -> CHW: [3, 24, 40]
        x = np.expand_dims(x, 0)  # [1, 3, 24, 40]
        out = self._session.run(None, {"images": x})
        return float(np.clip(out[0][0], 0.0, 1.0))

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass


class FaceAnalyzer:
    def __init__(self, model_path: str, num_faces: int = 6,
                 min_detection_confidence: float = 0.30,
                 min_presence_confidence: float = 0.30,
                 target_width: int = 1200,
                 ocec_model_path: Optional[str] = None):
        self.num_faces = num_faces
        self.target_width = target_width
        base = python.BaseOptions(model_asset_path=model_path)
        with _SuppressNativeStderr():
            self._landmarker = vision.FaceLandmarker.create_from_options(
                vision.FaceLandmarkerOptions(
                    base_options=base,
                    num_faces=num_faces,
                    min_face_detection_confidence=min_detection_confidence,
                    min_face_presence_confidence=min_presence_confidence,
                ))
        # OCEC is optional: disable if onnxruntime is missing or model missing.
        self._ocec: Optional[OCECEyeClassifier] = None
        if ocec_model_path and os.path.exists(ocec_model_path):
            try:
                self._ocec = OCECEyeClassifier(ocec_model_path)
            except Exception:
                self._ocec = None
        self.has_ocec = self._ocec is not None

    # -- detection windows ---------------------------------------------------

    def _windows(self, w: int, h: int, grid: int = 3, overlap: float = 0.25) -> List[Tuple[int, int, int, int]]:
        """Return (x0, y0, x1, y1) windows: full image + an overlapping grid."""
        windows = [(0, 0, w, h)]
        step_w, step_h = w / grid, h / grid
        tile_w, tile_h = int(step_w * (1 + overlap)), int(step_h * (1 + overlap))
        for i in range(grid):
            for j in range(grid):
                x0, y0 = int(i * step_w), int(j * step_h)
                x1, y1 = min(w, x0 + tile_w), min(h, y0 + tile_h)
                if x1 > x0 and y1 > y0:
                    windows.append((x0, y0, x1, y1))
        return windows

    def _detect_window(self, crop: np.ndarray) -> list:
        try:
            result = self._landmarker.detect(
                mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)))
        except Exception:
            return []
        if result is None or result.face_landmarks is None:
            return []
        return list(result.face_landmarks)

    @staticmethod
    def _face_to_pixels(face, cw: int, ch: int, ox: int, oy: int):
        """Convert one detected face to full-image pixel coords. Returns (pts, score)."""
        if hasattr(face, "landmark_positions"):
            pts = np.array(face.landmark_positions, dtype=np.float64)
            score = getattr(face, "score", None)
        else:
            pts = np.array([[p.x, p.y] for p in face], dtype=np.float64)
            pts = pts * np.array([cw, ch], dtype=np.float64)
            score = None
        if pts.shape[0] < 2:
            return None, None
        pts = pts + np.array([ox, oy], dtype=np.float64)
        return pts, score

    @staticmethod
    def _bbox(pts: np.ndarray) -> Tuple[Tuple[float, float], Tuple[float, float]]:
        return (tuple(pts.min(axis=0)), tuple(pts.max(axis=0)))

    @staticmethod
    def _iou(a: Tuple, b: Tuple) -> float:
        (ax1, ay1), (ax2, ay2) = a
        (bx1, by1), (bx2, by2) = b
        ix1, iy1 = max(ax1, bx1), max(ay1, by1)
        ix2, iy2 = min(ax2, bx2), min(ay2, by2)
        inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
        area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
        area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
        union = area_a + area_b - inter
        return inter / union if union > 0 else 0.0

    # -- public ----------------------------------------------------------------

    def analyze(self, path: str, cfg: "object") -> Dict[str, Any]:
        """Analyze one image. Returns dict with faces, per-face eye state, etc."""
        img = cv2.imread(path, cv2.IMREAD_COLOR)
        if img is None:
            return {"n_faces": 0, "faces": [], "avg_ear": None}
        h, w = img.shape[:2]
        area_total = float(w * h)

        raw_faces = []
        def detect_window(x0, y0, x1, y1, metering_only=False):
            crop = img[y0:y1, x0:x1]
            cw, ch = crop.shape[1], crop.shape[0]
            if cw > self.target_width:
                scale = self.target_width / cw
                crop = cv2.resize(crop, (self.target_width, int(round(ch * scale))),
                                  interpolation=cv2.INTER_AREA)
            for face in self._detect_window(crop):
                pts, score = self._face_to_pixels(face, cw, ch, x0, y0)
                if pts is not None:
                    raw_faces.append({"pts": pts, "score": score, "metering_only": metering_only})

        for window in self._windows(w, h):
            detect_window(*window)
        if not raw_faces and w >= h:
            # Distant people on stage may occupy too few pixels in the general tiles.
            for cy in (0.25, 0.46, 0.67):
                for cx in (0.18, 0.39, 0.61, 0.82):
                    detect_window(round((cx - 0.12) * w), round((cy - 0.16) * h),
                                  round((cx + 0.12) * w), round((cy + 0.16) * h), metering_only=True)

        # Deduplicate by IoU, keeping the largest.
        def area(f):
            (lo, hi) = self._bbox(f["pts"])
            return (hi[0] - lo[0]) * (hi[1] - lo[1])

        merged: List[Dict[str, Any]] = []
        for f in sorted(raw_faces, key=area, reverse=True):
            if all(self._iou(self._bbox(f["pts"]), self._bbox(m["pts"])) < 0.5 for m in merged):
                merged.append(f)

        faces: List[Dict[str, Any]] = []
        ears: List[float] = []
        for f in merged:
            pts = f["pts"]
            (lo, hi) = self._bbox(pts)
            face_area = (hi[0] - lo[0]) * (hi[1] - lo[1]) / area_total
            l_ear = _ear(pts, LEFT_EYE)
            r_ear = _ear(pts, RIGHT_EYE)
            eye_span = _dist(pts[LEFT_EYE[0]], pts[RIGHT_EYE[0]])
            ear_span = _dist(pts[LEFT_EAR_LM], pts[RIGHT_EAR_LM])
            profile_ratio = eye_span / ear_span if ear_span > 1e-6 else float("nan")

            # OCEC per eye (only when the eye crop is large enough).
            ocec_l = None
            ocec_r = None
            eye_w = 0
            eye_h = 0
            if self._ocec is not None:
                for idx, name in ((LEFT_EYE, "l"), (RIGHT_EYE, "r")):
                    e = pts[idx]
                    x1, y1 = e.min(axis=0).round(0).astype(int)
                    x2, y2 = e.max(axis=0).round(0).astype(int)
                    x1 = max(0, int(x1)); y1 = max(0, int(y1))
                    x2 = min(w, int(x2)); y2 = min(h, int(y2))
                    cw_e = x2 - x1; ch_e = y2 - y1
                    eye_w = max(eye_w, cw_e)
                    eye_h = max(eye_h, ch_e)
                    if cw_e >= cfg.EYE_MIN_W and ch_e >= cfg.EYE_MIN_H:
                        crop = img[y1:y2, x1:x2]
                        try:
                            prob = self._ocec.predict(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))
                        except Exception:
                            prob = None
                        if name == "l":
                            ocec_l = prob
                        else:
                            ocec_r = prob

            face = {
                "conf": None if f["score"] is None else float(f["score"]),
                "area": float(face_area),
                "ear_left": None if np.isnan(l_ear) else float(l_ear),
                "ear_right": None if np.isnan(r_ear) else float(r_ear),
                "profile_ratio": None if np.isnan(profile_ratio) else float(profile_ratio),
                "ocec_left": ocec_l,
                "ocec_right": ocec_r,
                "eye_w": int(eye_w),
                "eye_h": int(eye_h),
                "box": [float(np.clip(v, 0, 1)) for v in (lo[0]/w, lo[1]/h, hi[0]/w, hi[1]/h)],
            }
            x1, y1 = max(0, int(lo[0])), max(0, int(lo[1]))
            x2, y2 = min(w, int(hi[0])), min(h, int(hi[1]))
            if x2 - x1 >= 32 and y2 - y1 >= 32:
                region = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
                region = cv2.resize(region, (48, 48), interpolation=cv2.INTER_AREA)
                face["detail"] = round(float(np.std(cv2.Laplacian(region, cv2.CV_32F))), 2)
            # Per-face eye state.
            state, reason = self._classify_eye_state(face, cfg)
            face["eye_state"] = "UNASSESSED" if f["metering_only"] else state
            face["eye_reason"] = "distant face used for metering only" if f["metering_only"] else reason
            faces.append(face)
            for e in (l_ear, r_ear):
                if not np.isnan(e):
                    ears.append(float(e))
        avg_ear = float(np.mean(ears)) if ears else None
        return {"n_faces": len(faces), "faces": faces, "avg_ear": avg_ear}

    @staticmethod
    def _classify_eye_state(face: Dict[str, Any], cfg: "object") -> Tuple[str, str]:
        """Classify a single face's eye state as OPEN / CLOSED / INDETERMINATE."""
        if face["area"] < cfg.MIN_FACE_AREA:
            return "INDETERMINATE", "face too small"
        if face["profile_ratio"] is not None and face["profile_ratio"] > cfg.PROFILE_RATIO_MAX:
            return "INDETERMINATE", "profile view"
        ears = [e for e in (face["ear_left"], face["ear_right"]) if e is not None]
        if not ears:
            return "INDETERMINATE", "no reliable EAR"
        worst_ear = min(ears)
        oecs = [e for e in (face["ocec_left"], face["ocec_right"]) if e is not None]
        worst_ocec = min(oecs) if oecs else None
        ocec_ok = len(oecs) > 0

        if worst_ear < cfg.EAR_CLOSED:
            # Eyes look closed.
            if ocec_ok:
                if worst_ocec < cfg.OCEC_CLOSED:
                    return "CLOSED", "closed eyes (EAR + OCEC)"
                return "INDETERMINATE", "EAR/OCEC conflict (closed/open)"
            if worst_ear < cfg.EAR_CLOSED_VERY:
                return "CLOSED", "closed eyes (EAR)"
            return "INDETERMINATE", "closed eyes (EAR only, unconfirmed)"
        if worst_ear < cfg.EAR_WARN:
            return "INDETERMINATE", "possible blink"
        # Open.
        if ocec_ok and worst_ocec < cfg.OCEC_CLOSED:
            return "INDETERMINATE", "EAR/OCEC conflict (open/closed)"
        return "OPEN", "open eyes"

    def close(self) -> None:
        try:
            self._landmarker.close()
        except Exception:
            pass
        if self._ocec is not None:
            self._ocec.close()
