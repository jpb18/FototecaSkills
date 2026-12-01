"""Optional edge crops for strong graphic borders and dark foreground strips."""
from __future__ import annotations

import cv2
import numpy as np


def edge_crop(rgb, protected):
    """Propose a small crop when a screen-like edge is isolated above the subjects."""
    h, w = rgb.shape[:2]
    if w <= h or not any(.18 < box[1] < .66 and box[3] - box[1] >= .03 for box in protected):
        return None
    proxy = cv2.resize(rgb, (240, 160), interpolation=cv2.INTER_AREA).astype(np.float32)
    candidates = []
    for y in range(6, 33):
        diff = np.max(abs(proxy[y-3:y].mean(0) - proxy[y:y+3].mean(0)), axis=1)
        runs = np.diff(np.r_[0, (diff > 24).astype(int), 0])
        for left, right in zip(np.flatnonzero(runs == 1), np.flatnonzero(runs == -1)):
            if right - left < 75:
                continue
            # At least one vertical side of the same rectangle must be visible.
            sides = []
            for x in (left, right):
                if 5 <= x <= 235:
                    delta = np.max(abs(proxy[:, x-3:x].mean(1) - proxy[:, x:x+3].mean(1)), axis=1)
                    sides.append(np.mean(delta[:y-2] > 18) >= 0.60 and np.mean(delta[y+3:y+13] > 18) <= 0.20)
            columns = slice(left+5, right-5)
            top_texture = np.mean(abs(np.diff(proxy[:y-2, columns], axis=1)))
            lower_texture = np.mean(abs(np.diff(proxy[y+3:y+13, columns], axis=1)))
            if any(sides) and lower_texture <= max(3.0, top_texture * 0.8):
                candidates.append((y, right-left))
    if not candidates:
        return None
    peak_y, span = max(candidates, key=lambda p: p[1])
    top = (max(y for y, length in candidates if abs(y - peak_y) <= 4 and length >= 0.55 * span) + 2) / 160
    if top > 0.21 or any(box[1] < top + 0.045 for box in protected):
        return None

    gray = cv2.cvtColor(proxy, cv2.COLOR_RGB2GRAY)
    dark_rows = np.percentile(gray, 65, axis=1) < 52
    bottom = 1.0
    # Trim a small dark foreground strip only when a clear stage-to-foreground
    # transition separates it from the picture above.
    for y in range(144, 154):
        if (np.mean(dark_rows[y:]) > 0.85 and np.mean(dark_rows[y-7:y]) < 0.30
                and all(box[3] < y / 160 - 0.04 for box in protected)):
            bottom = y / 160
            break
    if bottom - top < 0.75:
        bottom = 1.0
    return (0.0, top, 1.0, bottom)
