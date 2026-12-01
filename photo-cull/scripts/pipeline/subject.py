"""Subject focus: is the person the picture is about actually sharp?

Global sharpness is fooled when the camera focuses on the foreground (stage
plants, the audience) instead of the speaker: the frame has plenty of crisp
edges, just not on the subject. A photographer checks the face and body.

The bundled saliency model of photo-develop (``focalnet.onnx``) marks where a
viewer looks, which on stage is the people. Inside that region we compare fine
detail with coarse detail: an in-focus subject keeps a high ratio, a soft one
loses the fine band. The ratio is fairly independent of contrast and exposure.

Everything here is optional: without onnxruntime or the model the measure is
``None`` and the cull behaves as before.
"""
from __future__ import annotations

import os
import statistics
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)


class SubjectFocus:
    """Lazily loaded saliency model; ``measure`` returns None when unavailable."""

    def __init__(self, model_path: str):
        self.session = None
        if not os.path.isfile(model_path):
            return
        try:
            import onnxruntime as ort
            self.session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
            self.input = self.session.get_inputs()[0].name
        except Exception:
            self.session = None

    @property
    def available(self) -> bool:
        return self.session is not None

    def importance(self, bgr: np.ndarray, size: int = 256) -> np.ndarray:
        """Saliency map (0..1) at the image's resolution."""
        h, w = bgr.shape[:2]
        scale = size / max(h, w)
        small = cv2.resize(bgr, (max(1, round(w * scale)), max(1, round(h * scale))),
                           interpolation=cv2.INTER_AREA)
        pad = np.zeros((size, size, 3), np.uint8)
        y0, x0 = (size - small.shape[0]) // 2, (size - small.shape[1]) // 2
        pad[y0:y0 + small.shape[0], x0:x0 + small.shape[1]] = small
        x = (pad[:, :, ::-1].astype(np.float32) / 255.0 - _MEAN) / _STD
        out = self.session.run(None, {self.input: x.transpose(2, 0, 1)[None]})[0][0, 0]
        out = cv2.resize(out, (size, size))[y0:y0 + small.shape[0], x0:x0 + small.shape[1]]
        out = cv2.resize(out, (w, h))
        return out / max(float(out.max()), 1e-9)

    def measure(self, bgr: np.ndarray, gray: np.ndarray) -> Optional[float]:
        if not self.available:
            return None
        try:
            region = self.importance(bgr) >= 0.5
        except Exception:
            return None
        return focus_ratio(gray, region)


def focus_ratio(gray: np.ndarray, region: np.ndarray) -> Optional[float]:
    """Fine detail over coarse detail inside ``region`` (higher = sharper)."""
    if region.shape != gray.shape or np.count_nonzero(region) < 200:
        return None
    g = gray.astype(np.float32)
    fine = g - cv2.GaussianBlur(g, (0, 0), 1.2)
    coarse = g - cv2.GaussianBlur(g, (0, 0), 4.0)
    spread = float(coarse[region].std())
    if spread < 1.0:          # flat region: nothing to judge focus on
        return None
    return round(float(fine[region].std()) / spread, 4)


def soft_threshold(values: List[Optional[float]], ratio: float, fallback: float,
                   min_samples: int = 8) -> float:
    """Session-relative limit: a subject well below the session's typical focus."""
    measured = [v for v in values if v is not None]
    if len(measured) < min_samples:
        return fallback
    return round(ratio * statistics.median(measured), 4)


def drop_soft_keepers(records: List[Dict[str, Any]], threshold: float) -> List[str]:
    """Swap each soft group leader for a sharp frame of the same moment, or drop it.

    Returns a description of every change, for the log.
    """
    def soft(row):
        value = row["metrics"].get("subject_sharpness")
        return value is not None and value < threshold

    changes = []
    for row in records:
        if not row.get("is_keeper") or not soft(row):
            continue
        siblings = [r for r in records if r is not row and r.get("cluster") == row.get("cluster")
                    and r["technical_category"] in ("KEEP", "REVIEW") and not soft(r)
                    and r["metrics"].get("subject_sharpness") is not None]
        reason = (f"sujeito desfocado (foco no sujeito={row['metrics']['subject_sharpness']:.2f}, "
                  f"limite {threshold:.2f})")
        row.update(is_keeper=False, category="REVIEW")
        row["reasons"].append(reason)
        if siblings:
            best = max(siblings, key=lambda r: (r["metrics"]["subject_sharpness"], r["score"]))
            best.update(is_keeper=True, is_duplicate=False, duplicate_of=None,
                        category=best["technical_category"])
            best["reasons"] = [x for x in best["reasons"] if not x.startswith("duplicata")]
            for r in records:
                if r.get("cluster") == row.get("cluster") and r is not best:
                    r.update(is_duplicate=True, duplicate_of=best["file"])
            changes.append(f"{row['file']} -> {best['file']} (sujeito nítido)")
        else:
            row["reasons"].append("fora da entrega: nenhuma alternativa nítida do mesmo momento")
            changes.append(f"{row['file']} retirada (sem alternativa nítida)")
    return changes
