"""Subject-led framing for stage and event photos.

An event photographer crops a stage shot to the people on stage: the backs of
the audience's heads at the bottom and the LED screen at the top are not part
of the story. This module proposes that crop.

- The subjects come from the saliency model shared with photo-cull and
  photo-develop (``focalnet.onnx``), which marks people on stage and ignores
  the dark audience, plus any face boxes that must stay whole.
- The audience is a dark, low-saliency band rising from the bottom edge. It is
  only trusted when the scene above it is a bright stage, so wide hall shots
  where the crowd is the subject are left alone.
- The crop keeps the frame's aspect ratio. When the subjects are too spread out
  for that, a 16:9 crop is tried for landscape frames; otherwise no crop.
"""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

Box = Tuple[float, float, float, float]

SUBJECT_THRESHOLD = 0.30        # saliency (0..1) that counts as subject
SUBJECT_MIN_SHARE = 0.10
# Faint saliency on the stage band may still be a person the model is unsure
# about. The crop keeps those whole too: a looser crop is better than a cut person.
POSSIBLE_PERSON_THRESHOLD = 0.08        # components smaller than this share of the largest are noise
MAX_SUBJECT_AREA = 0.30         # a frame mostly "subject" is a wide scene: leave it
AUDIENCE_DARK_FACTOR = 0.45     # audience rows are darker than this x the stage
AUDIENCE_MAX_HEIGHT = 0.35
HEADROOM = 0.14                 # x the height of the people, above the highest head
SIDE_MARGIN = 0.10              # x the height of the people, beyond the outermost person
MIN_CROP_AREA = 0.35
MAX_CROP_AREA = 0.93            # smaller changes are not worth a crop
WIDE_ASPECT = 16 / 9


def subject_boxes(importance: np.ndarray, threshold: float = SUBJECT_THRESHOLD,
                  widen: bool = True) -> List[Box]:
    """Connected salient regions, widened from heads to bodies."""
    mask = (importance >= threshold).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    if n <= 1:
        return []
    h, w = importance.shape
    biggest = stats[1:, 4].max()
    boxes = []
    for x, y, bw, bh, area in stats[1:]:
        if area < SUBJECT_MIN_SHARE * biggest:
            continue
        l, t, r, b = x / w, y / h, (x + bw) / w, (y + bh) / h
        if not widen:
            if bh >= 0.9 * bw:            # upright, like a person (chairs and tables are wide)
                pad = 0.3 * (r - l)
                boxes.append((max(0.0, l - pad), t, min(1.0, r + pad), b))
            continue
        if bh < 1.6 * bw * w / h:       # a head without its body: shoulders are ~2.5 heads wide
            pad = 0.75 * (r - l)
            l, r = l - pad, r + pad
        boxes.append((max(0.0, l), t, min(1.0, r), b))
    return boxes


def standing_figures(rgb: np.ndarray, top: float, floor: float) -> List[Box]:
    """Tall shapes that stand out from a plain stage wall and reach the floor.

    The saliency model sometimes misses a person at the side of the stage. A
    person is a tall, narrow region that differs from the wall's colour or
    texture and stands on the stage floor; podiums are too wide and wall
    shading does not reach the floor as a narrow column.
    """
    small = cv2.resize(rgb, (360, 240), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_RGB2LAB).astype(np.float32)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32)
    grad = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    y0, y1 = int(top * 240), int(floor * 240)
    if y1 - y0 < 40:
        return []
    band, band_grad = lab[y0:y1], grad[y0:y1]
    wall = np.median(band[band_grad <= np.percentile(band_grad, 50)], axis=0)
    # lightness varies under spotlights, so it counts for less than colour
    delta = np.sqrt(((lab[..., 1:] - wall[1:]) ** 2).sum(-1) + (0.35 * (lab[..., 0] - wall[0])) ** 2)
    mask = ((delta > 14) | (cv2.GaussianBlur(grad, (0, 0), 1.5) > 40)).astype(np.uint8)
    mask[:y0] = 0
    busy = mask.mean(1)
    # the plants / stage front: first row in the lower part where most of the width is busy
    stage_floor = next((y for y in range(int(y0 + 0.3 * (y1 - y0)), y1) if busy[y] > 0.55), y1)
    mask[stage_floor:] = 0
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 3), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    boxes = []
    for x, y, bw, bh, _area in stats[1:]:
        if (bh >= 0.18 * 240 and bh >= 1.8 * bw and y > y0 + 2
                and y + bh >= stage_floor - 0.06 * 240 and bw >= 4):
            boxes.append((x / 360, y / 240, (x + bw) / 360, (y + bh) / 240))
    return boxes


def audience_line(rgb: np.ndarray, importance: np.ndarray) -> float:
    """Top of the audience band at the bottom (normalized y), or 1.0 when there is none."""
    gray = cv2.cvtColor(cv2.resize(rgb, (240, 160), interpolation=cv2.INTER_AREA),
                        cv2.COLOR_RGB2GRAY).astype(np.float32)
    salient = cv2.resize(importance.astype(np.float32), (240, 160))
    stage = float(np.median(gray[30:110]))
    dark = (gray < AUDIENCE_DARK_FACTOR * stage).mean(1)
    quiet = (salient < 0.25).mean(1)
    y = 160
    while y > 160 * (1 - AUDIENCE_MAX_HEIGHT) and dark[y - 1] >= 0.35 and quiet[y - 1] > 0.9:
        y -= 1
    if 160 - y < 6:
        return 1.0
    # The stage above must be bright: a crowd-filled hall is not "audience at the bottom".
    above = dark[max(0, y - 40):y]
    if above.size == 0 or float(above.mean()) > 0.30:
        return 1.0
    return y / 160


def _fit(subjects: Box, guard: Sequence[Box], top: float, bottom: float,
         aspect: float) -> Optional[Box]:
    """Crop of frame-relative ``width = aspect * height`` around ``subjects``.

    The bottom edge stays put; the top rises when the subjects need more width.
    """
    l, _, r, _ = subjects
    height = max(bottom - top, (r - l) / aspect)
    if height > bottom + 1e-6:
        return None
    width = aspect * height
    if width > 1.0:
        width, height = 1.0, 1.0 / aspect
    top = bottom - height
    centre = (l + r) / 2
    left = min(max(0.0, centre - width / 2), 1.0 - width)
    crop = (left, max(0.0, top), left + width, bottom)
    for box in guard:
        if box[0] < crop[0] - 1e-3 or box[2] > crop[2] + 1e-3 or box[1] < crop[1] - 1e-3                 or box[3] > crop[3] + 1e-3:
            return None
    return crop


def stage_crop(rgb: np.ndarray, importance: np.ndarray, guard: Sequence[Box] = (),
               screen_bottom: Optional[float] = None) -> Optional[Box]:
    """Crop to the people on stage, without the audience below and the screen above."""
    found = stage_framing(rgb, importance, guard, screen_bottom)
    return found[0] if found else None


def stage_framing(rgb: np.ndarray, importance: np.ndarray, guard: Sequence[Box] = (),
                  screen_bottom: Optional[float] = None) -> Optional[Tuple[Box, Box]]:
    """``(crop, people)``: the stage crop and the box of everyone it must keep whole."""
    h, w = rgb.shape[:2]
    if importance.shape != (h, w):
        importance = cv2.resize(importance.astype(np.float32), (w, h))
    importance = importance / max(float(importance.max()), 1e-9)
    if float((importance >= SUBJECT_THRESHOLD).mean()) > MAX_SUBJECT_AREA:
        return None
    boxes = subject_boxes(importance)
    if not boxes:
        return None
    guard = [tuple(float(v) for v in b) for b in guard]
    bottom = audience_line(rgb, importance)
    if bottom >= 1.0:                    # no audience to remove: leave the framing alone
        return None
    head = min(b[1] for b in boxes + guard)
    figures = standing_figures(rgb, max(0.04, (screen_bottom or 0.0) + 0.01, head - 0.08), bottom)
    possible = [b for b in subject_boxes(importance, POSSIBLE_PERSON_THRESHOLD, widen=False)
                if head - 0.05 <= (b[1] + b[3]) / 2 <= bottom - 0.02
                and head - 0.12 <= b[1] <= head + 0.12]    # standing: head near the others' heads
    every = boxes + guard + figures + possible
    subjects = (min(b[0] for b in every), min(b[1] for b in every),
                max(b[2] for b in every), max(b[3] for b in every))
    if subjects[3] > bottom:
        if subjects[3] - bottom > 0.06:  # someone stands in front of the "audience": not one
            return None
        bottom = min(1.0, subjects[3] + 0.01)   # keep the feet, lose the heads below
    people = max(bottom - subjects[1], 0.2)
    top = max(0.0, subjects[1] - HEADROOM * people)
    if screen_bottom is not None and screen_bottom < subjects[1] - 0.02:
        top = max(top, min(screen_bottom, subjects[1] - 0.02))
    margin = SIDE_MARGIN * people * h / w
    padded = (max(0.0, subjects[0] - margin), subjects[1], min(1.0, subjects[2] + margin), subjects[3])

    # frame-relative aspect: 1.0 keeps the frame's own ratio
    choices = [1.0]
    if w > h:
        choices.append(WIDE_ASPECT / (w / h))
    for aspect in choices:
        crop = _fit(padded, guard, top, bottom, aspect)
        if crop is not None:
            area = (crop[2] - crop[0]) * (crop[3] - crop[1])
            if MIN_CROP_AREA <= area <= MAX_CROP_AREA:
                return tuple(round(v, 4) for v in crop), subjects
    return None
