"""Main entry point for the photo pre-culling pipeline.

Usage:
    python run_pipeline.py --source "<photo-folder>"
    python run_pipeline.py --source "<photo-folder>" --no-faces
    python run_pipeline.py --source "<photo-folder>" --output "<out-dir>"

Outputs go to <source>/out by default (or --output): report.html,
scores.json, metadata.json and thumbs/.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Dict, Any

from pipeline import config as C
from pipeline import metrics as M
from pipeline import exif as E
from pipeline import rank as R
from pipeline import group as G
from pipeline import grouping as GGRP
from pipeline import perceptual as P
from pipeline import report as RP
from pipeline.faces import FaceAnalyzer


def _setup_paths(source: str, output: str | None) -> None:
    """Resolve output paths (default: <source>/out) and attach to config."""
    out = output or os.path.join(source, "out")
    C.SOURCE_DIR = source
    C.OUTPUT_DIR = out
    C.THUMB_DIR = os.path.join(out, "thumbs")
    C.REPORT_PATH = os.path.join(out, "report.html")
    C.METADATA_PATH = os.path.join(out, "metadata.json")
    C.SCORES_PATH = os.path.join(out, "scores.json")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-faces", action="store_true", help="skip face/eye detection")
    ap.add_argument("--source", required=True, help="source photo directory")
    ap.add_argument("--output", default=None, help="output directory (default: <source>/out)")
    args = ap.parse_args()

    source = args.source
    _setup_paths(source, args.output)
    jpgs = sorted(f for f in os.listdir(source) if f.lower().endswith(C.JPEG_EXT))
    print(f"Found {len(jpgs)} JPEG photos in {source}")

    # Face analyzer (created once, reused for all images).
    face_analyzer: FaceAnalyzer | None = None
    if not args.no_faces and os.path.exists(C.FACE_MODEL):
        print("Initializing FaceLandmarker ...")
        t0 = time.time()
        face_analyzer = FaceAnalyzer(
            model_path=C.FACE_MODEL,
            num_faces=C.FACE_NUM_FACES,
            min_detection_confidence=C.FACE_MIN_DET_CONF,
            min_presence_confidence=C.FACE_MIN_PRESENCE_CONF,
            target_width=C.FACE_TARGET_WIDTH,
            ocec_model_path=C.OCEC_MODEL,
        )
        print(f"FaceLandmarker ready in {time.time() - t0:.2f}s"
              + (" (OCEC eye classifier enabled)" if face_analyzer.has_ocec else " (OCEC disabled)"))
    else:
        print("Face detection disabled.")

    records: list[Dict[str, Any]] = []
    phashes: Dict[str, bytes] = {}
    dhashes: Dict[str, bytes] = {}
    t_start = time.time()
    for i, fname in enumerate(jpgs):
        src = os.path.join(source, fname)
        arw = os.path.join(source, fname[:-len(C.JPEG_EXT)] + C.RAW_EXT)

        # Pixel metrics.
        m = M.compute_metrics(
            src,
            target_width=C.ANALYSIS_WIDTH,
            period_min=C.BAND_PERIOD_MIN,
            period_max=C.BAND_PERIOD_MAX,
        )

        # EXIF (JPEG primary, ARW fill-in).
        exif = E.get_exif(src, arw_path=arw if os.path.exists(arw) else None)

        # Face / eye analysis.
        if face_analyzer is not None:
            face = face_analyzer.analyze(src, C)
        else:
            face = {"n_faces": 0, "faces": [], "avg_ear": None}

        # Technical classification (sharpness, exposure, banding, eyes).
        res = R.classify(m, face)

        # Perceptual hashes (for near-duplicate grouping).
        try:
            p_h, d_h = P.hashes(src)
        except Exception as e:
            p_h, d_h = b"", b""
            print(f"  [warn] hash failed for {fname}: {e}")
        phashes[fname] = p_h
        dhashes[fname] = d_h

        records.append({
            "file": fname,
            "frame": G.frame_number(fname),
            "exif": exif,
            "metrics": m,
            "face": face,
            "technical_category": res["technical_category"],
            "score": res["score"],
            "reject": res["reject"],
            "review": res["review"],
            "reasons": res["reasons"],
            "eye_state": res["eye_state"],
            "eye_reason": res["eye_reason"],
        })

        if (i + 1) % 50 == 0:
            print(f"  {i + 1}/{len(jpgs)} done ({time.time() - t_start:.1f}s)")

    total_time = time.time() - t_start
    print(f"Analyzed {len(records)} photos in {total_time:.1f}s")

    # --- Group into sequences + near-duplicate clusters ---------------------
    filenames = [r["file"] for r in records]
    frame_numbers = {r["file"]: r["frame"] for r in records}
    quality = {r["file"]: r["score"] for r in records}
    defective = {r["file"]: (r["technical_category"] == "REJECT") for r in records}

    print("Grouping photos into sequences / near-duplicate clusters ...")
    groups = GGRP.group_photos(filenames, frame_numbers, phashes, dhashes, quality,
                               p_threshold=C.PHASH_DUP_THRESHOLD,
                               d_threshold=C.DHASH_DUP_THRESHOLD)

    # Finalize each photo's category (technical + duplicate/keeper).
    for r in records:
        f = r["file"]
        r["burst"] = groups["photo_burst"].get(f, 0)
        r["cluster"] = groups["photo_cluster"].get(f, (0, 0))
        r["is_duplicate"] = groups["photo_is_duplicate"].get(f, False)
        r["is_keeper"] = groups["cluster_best"].get(f, False)
        r["duplicate_of"] = groups["photo_duplicate_of"].get(f, None)
        fin = R.finalize(
            {"technical_category": r["technical_category"],
             "score": r["score"], "reject": r["reject"], "review": r["review"],
             "reasons": r["reasons"], "eye_state": r["eye_state"],
             "eye_reason": r["eye_reason"]},
            is_duplicate=r["is_duplicate"],
            is_keeper=r["is_keeper"],
            duplicate_of=r["duplicate_of"],
        )
        r["category"] = fin["category"]
        r["reasons"] = fin["reasons"]

    # Write report + JSON.
    print("Building report ...")
    RP.build_report(records)
    RP.dump_json(records)

    # Tally.
    counts = {"KEEP": 0, "REVIEW": 0, "REJECT": 0, "INDETERMINATE": 0}
    for r in records:
        counts[r["category"]] = counts.get(r["category"], 0) + 1
    n_dup = sum(1 for r in records if r["is_duplicate"])
    n_keep = sum(1 for r in records if r["is_keeper"])
    n_bursts = len(groups["groups"])
    n_moments = sum(len(g["moments"]) for g in groups["groups"])
    print(f"\nSummary: {counts['KEEP']} keep / {counts['REVIEW']} review / {counts['REJECT']} reject / {counts['INDETERMINATE']} indeterminate")
    print(f"  keepers: {n_keep}, duplicates: {n_dup}, moments: {n_moments} (in {n_bursts} sequences)")
    print(f"Report: {C.REPORT_PATH}")
    print(f"Scores: {C.SCORES_PATH}")
    print(f"Metadata/JSON: {C.METADATA_PATH}")


if __name__ == "__main__":
    main()
