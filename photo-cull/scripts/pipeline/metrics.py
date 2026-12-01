"""Image-quality metrics computed on a downscaled grayscale copy.

Metrics
-------
sharpness : variance of the Laplacian (higher = sharper)
motion    : min(std(gx), std(gy)) / max(std(gx), std(gy))
            (lower = strong directional motion blur; higher = no directional blur)
hl_clip   : fraction of pixels clipped in the highlights (>= 250)
sh_clip   : fraction of pixels clipped in the shadows (<= 5)
mean_lum  : mean luminance (0..255)
banding   : fraction of low/mid-frequency power in the "LED banding" band
            (higher = stronger periodic horizontal banding)
"""
from __future__ import annotations

import numpy as np
import cv2
from typing import Tuple, Dict, Any


def load_gray(path: str, target_width: int = 1600) -> Tuple[np.ndarray, np.ndarray]:
    """Load an image and return (bgr, gray) downscaled to target_width (if wider)."""
    img = cv2.imread(path, cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(path)
    h, w = img.shape[:2]
    if w > target_width:
        scale = target_width / w
        img = cv2.resize(img, (int(round(w * scale)), int(round(h * scale))),
                         interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img, gray


def sharpness(gray: np.ndarray, sigma: float = 5.0) -> float:
    """Content-robust sharpness: std of (image - blurred image).

    This measures how much fine detail the image contains relative to a blurred
    version of itself. It is robust to large flat regions (a sharp image with a
    big flat wall still has sharp edges, so it scores high), whereas global
    Laplacian variance would penalize it. Blurry / motion-blurred images have
    little detail and score low.
    """
    blurred = cv2.GaussianBlur(gray, (0, 0), sigma)
    diff = gray.astype(np.float64) - blurred.astype(np.float64)
    return float(np.std(diff))


def motion_ratio(gray: np.ndarray) -> float:
    """Directional motion-blur proxy in [0,1] (lower = more directional blur)."""
    gx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
    ex = float(np.std(gx))
    ey = float(np.std(gy))
    mx = max(ex, ey)
    if mx < 1e-9:
        return 1.0
    return float(min(ex, ey) / mx)


def exposure(gray: np.ndarray) -> Dict[str, float]:
    """Clipping fractions and mean luminance."""
    hl = float(np.mean(gray >= 250))
    sh = float(np.mean(gray <= 5))
    ml = float(np.mean(gray))
    return {"hl_clip": hl, "sh_clip": sh, "mean_lum": ml}


def banding_score(gray: np.ndarray,
                  period_min: float = 2.0,
                  period_max: float = 100.0) -> float:
    """Score in [0,1] for periodic horizontal (LED) banding (0..~0.5).

    LED / fluorescent flicker produces *fine, periodic* horizontal stripes, which
    show up as a strong peak in the row-mean power spectrum at the stripe
    frequency. A smooth gradient has its energy at very low frequencies (long
    periods) and texture/noise is flat across the band. So we look only at the
    fine-period band and measure "concentration": the fraction of the band's total
    power held by the single strongest peak. A strong periodic stripe -> one peak
    dominates -> high concentration; flat noise / gradient -> low concentration.
    """
    # Row-mean signal (1-D along the vertical axis).
    row_mean = gray.mean(axis=1).astype(np.float64)
    row_mean = row_mean - row_mean.mean()  # remove DC / overall offset
    n = len(row_mean)
    if n < 8:
        return 0.0
    spectrum = np.abs(np.fft.rfft(row_mean)) ** 2
    freqs = np.fft.rfftfreq(n, d=1.0)  # cycles per pixel
    # period = 1 / freq. We want period in [period_min, period_max]
    # => freq in [1/period_max, 1/period_min]
    f_lo = 1.0 / period_max
    f_hi = 1.0 / period_min
    band_mask = (freqs >= f_lo) & (freqs <= f_hi)
    if band_mask.sum() < 3:
        return 0.0
    band = spectrum[band_mask]
    total = float(band.sum())
    peak = float(band.max())
    if total < 1e-12:
        return 0.0
    return float(peak / total)


def compute_metrics(path: str, target_width: int = 1600,
                    period_min: float = 2.0, period_max: float = 100.0) -> Dict[str, float | None]:
    """Compute all pixel metrics for a single image."""
    _img, gray = load_gray(path, target_width=target_width)
    return measure_gray(gray, period_min, period_max)


def edge_acutance(gray: np.ndarray) -> float | None:
    """Compare fine and broad edges in the interior, away from border graphics."""
    h, w = gray.shape
    scale = min(1.0, 900 / w)
    image = cv2.resize(gray, (round(w * scale), max(1, round(h * scale))),
                       interpolation=cv2.INTER_AREA).astype(np.float32)
    h, w = image.shape
    image = image[int(h * .17):int(h * .70), int(w * .07):int(w * .93)]
    if image.size < 900:
        return None

    def gradient(sigma):
        soft = cv2.GaussianBlur(image, (0, 0), sigma)
        return cv2.magnitude(cv2.Sobel(soft, cv2.CV_32F, 1, 0), cv2.Sobel(soft, cv2.CV_32F, 0, 1))

    broad = gradient(2.6)
    edges = broad >= max(10, np.percentile(broad, 94))
    if np.count_nonzero(edges) < 40:
        return None
    return round(float(np.percentile(gradient(.55)[edges] / broad[edges], 80)), 3)


def measure_gray(gray: np.ndarray, period_min: float, period_max: float) -> Dict[str, Any]:
    light = exposure(gray)
    return {
        "sharpness": sharpness(gray),
        "motion": motion_ratio(gray),
        **light,
        "banding": banding_score(gray, period_min=period_min, period_max=period_max),
        "edge_acutance": edge_acutance(gray),
    }
