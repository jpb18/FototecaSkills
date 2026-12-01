"""Session consistency: one white balance and one exposure per lighting setup.

A photographer editing an event does not develop each frame on its own. They
correct one frame of a lighting setup and sync the white balance, exposure and
look to every frame shot under the same light, then fix the few that differ.

Camera auto white balance breaks that: on a stage lit by the same lamps, the
camera's "as shot" value can swing by more than 2000 K from frame to frame, and
matching each frame to its own camera JPEG copies that swing into the delivery.

This module reproduces the sync step deterministically:

* ``build_scenes`` splits the selection into lighting setups: frames in capture
  order, cut where the shooting pauses, then clustered by captured exposure
  (shutter, aperture, ISO) so a frame metered for a different light is not
  dragged into the wrong group.
* ``scene_white_balance`` picks one absolute Temperature/Tint per scene, the
  median of the renderer's "as shot" values, so the session keeps the warmth
  the camera saw on average while every frame shares it.
* ``sync_exposure`` gives the lit subject of every frame in a setup the same
  rendered brightness (the setup median of the key luminance, with a floor so a
  dark setup is lifted as a whole).
"""
from __future__ import annotations

import json
import math
import os
import subprocess
from fractions import Fraction
from typing import Any, Dict, Iterable, List, Optional

import numpy as np

from . import scene

# Pause in shooting (minutes) after which the lighting setup is assumed new.
SCENE_GAP_MIN = 10.0
# Frames whose captured exposure differs by more than this (EV) from the first
# frame of the cluster are a different lighting setup.
SCENE_EV_SPAN = 1.0
# Exposure differences larger than this are never synced (EV).
MAX_EXPOSURE_SYNC = 1.5


def _number(value: Any) -> Optional[float]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(Fraction(text))
    except (ValueError, ZeroDivisionError):
        try:
            return float(text)
        except ValueError:
            return None


def capture_ev(record: Dict[str, Any]) -> Optional[float]:
    """log2 of the light the sensor recorded: t * ISO / N^2 (None if unknown)."""
    exif = record.get("exif") or {}
    t = _number(exif.get("EXIF ExposureTime"))
    n = _number(exif.get("EXIF FNumber"))
    iso = _number(exif.get("EXIF ISOSpeedRatings"))
    if not t or not n or not iso or t <= 0 or n <= 0 or iso <= 0:
        return None
    return math.log2(t * iso / (n * n))


def build_scenes(items: Iterable[Dict[str, Any]], gap_min: float = SCENE_GAP_MIN,
                 ev_span: float = SCENE_EV_SPAN) -> List[List[Dict[str, Any]]]:
    """Group items (each with a ``row`` cull record) into lighting setups.

    Items without capture time or exposure stay alone. The order inside a scene
    is capture order, and the scene list is deterministic.
    """
    timed, alone = [], []
    for item in items:
        row = item.get("row") or {}
        seconds = scene._capture_seconds(row)
        ev = capture_ev(row)
        if seconds is None or ev is None:
            alone.append([item])
        else:
            timed.append((seconds, str(item.get("stem", "")), ev, item))
    timed.sort(key=lambda x: (x[0], x[1]))

    segments: List[List[tuple]] = []
    last = None
    for entry in timed:
        if last is None or entry[0] - last > gap_min * 60:
            segments.append([])
        segments[-1].append(entry)
        last = entry[0]

    scenes: List[List[Dict[str, Any]]] = []
    for segment in segments:
        clusters: List[List[tuple]] = []
        for entry in sorted(segment, key=lambda x: (x[2], x[0], x[1])):
            if clusters and entry[2] - clusters[-1][0][2] <= ev_span:
                clusters[-1].append(entry)
            else:
                clusters.append([entry])
        for cluster in clusters:
            scenes.append([e[3] for e in sorted(cluster, key=lambda x: (x[0], x[1]))])
    scenes.sort(key=lambda members: (scene._capture_seconds(members[0].get("row") or {}) or 0,
                                     str(members[0].get("stem", ""))))
    return scenes + alone


def lightcraft_as_shot(executable: str, raw_path: str, timeout: int = 120) -> Optional[Dict[str, float]]:
    """The renderer's own "as shot" Temperature (K) and Tint for one capture."""
    env = os.environ.copy()
    env.update({"LIGHTCRAFT_GPU": "0", "LIGHTCRAFT_NO_PREFS": "1"})
    try:
        result = subprocess.run([executable, "run", "--import", raw_path, "develop.get"],
                                capture_output=True, text=True, env=env, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            reply = json.loads(line)
        except ValueError:
            continue
        if reply.get("command") != "develop.get" or not reply.get("ok"):
            continue
        wb = ((reply.get("result") or {}).get("wb") or {})
        temp, tint = _number(wb.get("temp")), _number(wb.get("tint"))
        if temp and 1500 <= temp <= 50000:
            return {"Temperature": float(temp), "Tint": float(tint or 0.0)}
    return None


def scene_white_balance(as_shot: List[Optional[Dict[str, float]]]) -> Optional[Dict[str, int]]:
    """Median as-shot Temperature/Tint of a scene, as absolute Custom values."""
    known = [w for w in as_shot if w]
    if not known:
        return None
    # Kelvin is not perceptually linear; the median in mired is the robust centre.
    mired = float(np.median([1e6 / w["Temperature"] for w in known]))
    tint = float(np.median([w["Tint"] for w in known]))
    return {"Temperature": int(round(1e6 / mired / 10.0) * 10), "Tint": int(round(tint))}


def sync_exposure(items: List[Dict[str, Any]], strength: float = 1.0,
                  floor: float = 0.0) -> Dict[str, float]:
    """Exposure2012 per stem so the setup's lit subject renders one brightness.

    Each item carries ``rationale.key_luminance``: the linear luminance of the
    bright part of its estimated render at ``raw_plan.Exposure2012``. The target
    is the setup median, raised to ``floor`` (linear) when the whole setup is
    dark. Measuring the key instead of the mean keeps a wide frame with a dark
    audience as bright on stage as a tight frame of the same light.
    """
    keys = {}
    for item in items:
        key = (item.get("rationale") or {}).get("key_luminance")
        exposure = (item.get("raw_plan") or item.get("plan") or {}).get("Exposure2012")
        if not isinstance(key, (int, float)) or key <= 0 or not isinstance(exposure, (int, float)):
            continue
        keys[item["stem"]] = (float(key), float(exposure))
    if not keys:
        return {}
    target = float(np.median([k for k, _ in keys.values()]))
    target = max(target, float(floor))
    out = {}
    for stem, (key, exposure) in keys.items():
        delta = float(np.clip(math.log2(target / key), -MAX_EXPOSURE_SYNC, MAX_EXPOSURE_SYNC))
        out[stem] = round(float(np.clip(exposure + strength * delta, -2.0, 2.0)), 2)
    return out
