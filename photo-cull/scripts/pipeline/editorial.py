"""Compare repeat frames across illumination changes and suggest exposure anchors."""
from __future__ import annotations

from datetime import datetime
from pathlib import PurePosixPath

import cv2
import numpy as np


def describe(bgr, gray):
    """Keep local structure while suppressing broad changes in illumination."""
    proxy = cv2.resize(gray, (144, 96), interpolation=cv2.INTER_AREA).astype(np.float32)
    smooth = cv2.GaussianBlur(proxy, (0, 0), 0.8)
    detail = smooth - cv2.GaussianBlur(smooth, (0, 0), 3)
    structure = detail / (cv2.GaussianBlur(abs(detail), (0, 0), 3) + 4)
    colour = cv2.resize(bgr, (144, 96), interpolation=cv2.INTER_AREA)
    return structure, proxy, colour, bgr.shape[1] / bgr.shape[0]


def _match(a, b):
    if abs(a[3] / b[3] - 1) > 0.04:
        return 0.0, (0, 0)
    target = a[0][17:76, 13:131]
    search = b[0][12:81, 4:140]
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(search, target, cv2.TM_CCOEFF_NORMED))
    return score, (x - 9, y - 5)


def _capture_time(row):
    raw = row["exif"].get("EXIF DateTimeOriginal") or row["exif"].get("Image DateTime")
    try:
        return datetime.strptime(raw, "%Y:%m:%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


def _subject_region(row, peer, shift):
    """Use a matching positional face patch, or an interior scene sample."""
    def largest(record):
        boxes = [f["box"] for f in record["face"]["faces"] if "box" in f
                 and 0.15 < (f["box"][1] + f["box"][3]) / 2 < 0.78 and f["area"] >= 0.0007]
        return max(boxes, key=lambda x: (x[2]-x[0])*(x[3]-x[1]), default=None)

    dx, dy = shift
    own = largest(row)
    reference = largest(peer)
    if own is not None and reference is not None:
        cx = (own[0] + own[2] - reference[0] - reference[2]) / 2 + dx / 144
        cy = (own[1] + own[3] - reference[1] - reference[3]) / 2 + dy / 96
        if abs(cx) > 0.055 or abs(cy) > 0.055:
            own = reference = None
    box = own or reference
    if box is None:
        return (slice(24, 68), slice(27, 117)), "scene"
    x = round((box[0] + box[2]) * 72) - (dx if own is None else 0)
    y = round((box[1] + box[3]) * 48) - (dy if own is None else 0)
    x, y = min(129, max(14, x)), min(84, max(11, y))
    return (slice(y - 2, y + 3), slice(x - 2, x + 3)), "face"


def _anchor(row, peer, a, b, shift, similarity, *, scene_only=False):
    (ys, xs), region = ((slice(24, 68), slice(27, 117)), "scene") if scene_only else _subject_region(row, peer, shift)
    dx, dy = shift
    peer_y = slice(ys.start + dy, ys.stop + dy)
    peer_x = slice(xs.start + dx, xs.stop + dx)
    dark = float(np.median(a[1][ys, xs])) / 255
    bright = float(np.median(b[1][peer_y, peer_x])) / 255
    if not 0.065 < dark < bright < 0.78 or bright - dark < 0.045:
        return None
    col_a = np.median(a[2][ys, xs], axis=(0, 1))
    col_b = np.median(b[2][peer_y, peer_x], axis=(0, 1))
    if np.max(abs(col_a / max(1, col_a.sum()) - col_b / max(1, col_b.sum()))) > 0.065:
        return None
    if peer["metrics"]["hl_clip"] > max(0.055, row["metrics"]["hl_clip"] + 0.02):
        return None
    # Lift towards a nearby better-lit version of the same subject, with headroom.
    strength = float(np.clip((bright - dark) * 1.6, 0.07, 0.36 if region == "face" else 0.28))
    return {"file": peer["file"], "region": region, "similarity": round(similarity, 3),
            "lift": round(strength, 3), "from_luma": round(dark, 3), "to_luma": round(bright, 3)}


def curate(records, descriptions):
    """Collapse very similar leaders and record brighter matches for tonal consistency."""
    by_name = {r["file"]: r for r in records}
    eligible = [r for r in records if r["technical_category"] in ("KEEP", "REVIEW")]
    dated = [(stamp, r) for r in eligible if (stamp := _capture_time(r)) is not None]
    dated.sort(key=lambda item: (item[0], item[1]["file"]))
    links = set()
    for i, (stamp, a) in enumerate(dated):
        for j in range(i + 1, len(dated)):
            other, b = dated[j]
            gap = (other - stamp).total_seconds()
            if gap > 30:
                break
            fa, fb = a["file"], b["file"]
            if PurePosixPath(fa).parent != PurePosixPath(fb).parent:
                continue
            similarity, shift = _match(descriptions[fa], descriptions[fb])
            dark_a = a["metrics"]["mean_lum"] < 65 and a["metrics"]["sh_clip"] > 0.08
            dark_b = b["metrics"]["mean_lum"] < 65 and b["metrics"]["sh_clip"] > 0.08
            adjacent_dark = dark_a and dark_b and gap <= 2 and abs(a["frame"] - b["frame"]) == 1
            if (similarity >= 0.86 and gap <= 12) or similarity >= 0.935 or (adjacent_dark and similarity >= .715):
                links.add(frozenset((fa, fb)))
            focal_length = a["exif"].get("EXIF FocalLength")
            nearby_dark = (dark_a or dark_b) and gap <= 18 and focal_length and focal_length == b["exif"].get("EXIF FocalLength")
            if similarity >= 0.72:
                for row, peer, delta in ((a, b, shift), (b, a, (-shift[0], -shift[1]))):
                    anchor = _anchor(row, peer, descriptions[row["file"]], descriptions[peer["file"]], delta, similarity)
                    old = row.get("exposure_anchor")
                    if anchor and (not old or (anchor["region"] == "face", anchor["similarity"]) >
                                   (old["region"] == "face", old["similarity"])):
                        row["exposure_anchor"] = anchor
            elif nearby_dark and similarity >= 0.25:
                row, peer = (a, b) if dark_a else (b, a)
                if "exposure_anchor" not in row:
                    anchor = _anchor(row, peer, descriptions[row["file"]], descriptions[peer["file"]],
                                     (0, 0), similarity, scene_only=True)
                    if anchor:
                        row["exposure_anchor"] = anchor

    leaders = [r for r in eligible if r["is_keeper"]]
    def priority(row):
        metrics = row["metrics"]
        face_detail = max((f.get("detail", 0) for f in row["face"]["faces"]
                           if "box" in f and f["area"] >= 0.0007
                           and 0.15 < (f["box"][1]+f["box"][3])/2 < 0.78), default=0)
        return (row["technical_category"] == "KEEP",
                row["score"] + min(face_detail / 8, 2)
                + min(metrics["sharpness"], 15) + 0.16 * min(metrics["mean_lum"], 125)
                - 36 * metrics["sh_clip"] - 85 * metrics["hl_clip"])

    # Complete links prevent A~B and B~C from collapsing unrelated A and C.
    groups = []
    for row in sorted(leaders, key=priority, reverse=True):
        name = row["file"]
        group = next((g for g in groups if all(frozenset((name, peer)) in links for peer in g)), None)
        if group is None:
            groups.append([name])
            continue
        winner = by_name[group[0]]
        group.append(name)
        former_cluster = row["cluster"]
        for related in records:
            if related["cluster"] == former_cluster:
                related.update(cluster=winner["cluster"], burst=winner["burst"], is_keeper=False,
                               is_duplicate=True, duplicate_of=winner["file"])
        row.update(editorial_alternative=winner["file"], category="REVIEW")
        row["reasons"].append(f"fotografia alternativa selecionada para a entrega ({winner['file']})")
