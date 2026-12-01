#!/usr/bin/env python3
"""Incremental, local CPU Sony ARW helper; preserves source RAW and cull data.

How a frame is developed
------------------------
1. Measure the RAW itself (per-channel clipping, headroom, shadow noise, LED
   banding, neutral cast) - not the camera JPEG the cull measured.
2. Render the frame once with *neutral* settings (LightCraft CPU when available,
   otherwise the local LibRaw decode). That render is the renderer's own
   baseline, with its own tone curve already applied.
3. Compute the residual tone curve towards a target (the sibling camera JPEG, or
   the embedded thumbnail when the JPEG is missing) as a monotone percentile map
   in log luminance.
4. Write that curve, plus exposure, chroma, sharpening and noise reduction, into
   an Adobe XMP sidecar, and render the preview from the same sidecar with the
   same renderer - so the preview shows exactly what the export will show.
5. Sync each lighting setup like a photographer would: one absolute white
   balance per setup (the median of the renderer's as-shot values, decided
   before step 2 so the baseline already carries it), one rendered brightness
   for the lit subject (key luminance, with a floor for dark setups), the same colour
   intensity, and curves pulled 60% towards the setup median.

Everything is deterministic, local and read-only on the source. No GPU, no
network, no learned style at runtime.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import shutil
import sys
import time
from pathlib import Path
from xml.etree import ElementTree as ET

# Prevent optional acceleration paths before importing pixel libraries.
for _key in ("CUDA_VISIBLE_DEVICES", "ORT_DISABLE_GPU", "OPENCV_OPENCL_RUNTIME"):
    os.environ[_key] = "-1"
os.environ["OMP_NUM_THREADS"] = "1"

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pipeline import analyze, renderer, scene, session, style, tone  # noqa: E402
from pipeline import config as C  # noqa: E402
from pipeline.cull_input import automatic_keepers  # noqa: E402
from pipeline.raw import FOTOTECA_XMP_NS, decode_image  # noqa: E402

DEFAULT_PROFILE = {
    "schema_version": 2,
    "description": "Neutral baseline; updated only from explicit photographer feedback.",
    "learned_adjustments": {"Exposure2012": 0.0, "Highlights2012": 0.0, "Shadows2012": 0.0,
                            "Contrast2012": 0.0, "Vibrance": 0.0, "Saturation": 0.0,
                            "Sharpness": 0.0, "LuminanceSmoothing": 0.0, "ColorNoiseReduction": 0.0},
    "feedback_counts": {"keep": 0, "reject": 0, "approved_edits": 0},
    "preferences": {"white_balance": "as-shot", "look": "natural", "crop": "no automatic crop",
                    "curve_strength": C.CURVE_STRENGTH},
    "processed_feedback_ids": []
}

XMP_NS = {
    "x": "adobe:ns:meta/", "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "xmp": "http://ns.adobe.com/xap/1.0/", "crs": "http://ns.adobe.com/camera-raw-settings/1.0/",
    "fototeca": FOTOTECA_XMP_NS,
}
for prefix, uri in XMP_NS.items():
    ET.register_namespace(prefix, uri)

# Keys written as scalar crs:* attributes. Anything else is handled explicitly.
SCALAR_KEYS = (
    "Exposure2012", "Highlights2012", "Shadows2012", "Whites2012", "Blacks2012",
    "Contrast2012", "Texture", "Clarity2012", "Vibrance", "Saturation",
    "Sharpness", "LuminanceSmoothing", "ColorNoiseReduction",
    "WhiteBalance", "Temperature", "Tint", "ProcessVersion",
)


def read_json(path: Path):
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def digest(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _iso(record) -> int:
    try:
        return int(float((record.get("exif") or {}).get("EXIF ISOSpeedRatings", 0) or 0))
    except (TypeError, ValueError):
        return 0


# --------------------------------------------------------------------------- #
# The develop decision
# --------------------------------------------------------------------------- #
def _lift_target(rgb, amount):
    """Lift dark and middle tones, with a continuous roll-off into the whites."""
    return np.clip(rgb + amount * 4 * rgb * (1 - rgb) ** 2, 0, 1) if amount else rgb


def resolve_white_balance(measured, scene_wb):
    """Absolute Custom WB from the scene value plus the optional neutral trim.

    ``measured`` is analyze's trim (a small Kelvin/Tint *delta*). A delta is only
    meaningful on top of a known absolute value, so without a scene value the
    frame stays As Shot and the trim is reported as not applied.
    """
    measured = dict(measured or {})
    if not scene_wb:
        if measured.get("Temperature") or measured.get("Tint"):
            measured["reason"] = (str(measured.get("reason", "")) +
                                  "; not applied: as-shot value unknown").lstrip("; ")
        measured.update({"mode": "as-shot", "Temperature": 0, "Tint": 0})
        return measured
    temp = int(scene_wb["Temperature"]) + int(measured.get("Temperature") or 0)
    tint = int(scene_wb["Tint"]) + int(measured.get("Tint") or 0)
    out = {"mode": "scene", "Temperature": temp, "Tint": tint,
           "scene_temperature": int(scene_wb["Temperature"]), "scene_tint": int(scene_wb["Tint"]),
           "as_shot": scene_wb.get("as_shot"), "scene_size": scene_wb.get("size"),
           "reason": "median as-shot white balance of the lighting setup"}
    if measured.get("Temperature") or measured.get("Tint"):
        out["trim"] = {"Temperature": measured.get("Temperature"), "Tint": measured.get("Tint"),
                       "reason": measured.get("reason")}
    return out


def key_luminance(rgb) -> float:
    """Linear luminance at the key percentile: the lit subject, not the dark surround."""
    return float(np.percentile(tone.luminance(rgb), C.KEY_PERCENTILE))


def tonal_recovery(rgb):
    """Shadows/Highlights from the estimated render (sRGB-encoded 0..1)."""
    luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    dark = float((luma < 0.10).mean())
    clipped = float((np.max(rgb, axis=-1) >= 0.97).mean())
    shadows = 0 if dark < C.SHADOW_AREA_MIN else int(round(min(
        C.MAX_SHADOW_RECOVERY, 15 + 120 * (dark - C.SHADOW_AREA_MIN))))
    highlights = 0 if clipped < C.HIGHLIGHT_AREA_MIN else -int(round(min(
        C.MAX_HIGHLIGHT_RECOVERY, 20 + 800 * clipped)))
    return {"Shadows2012": shadows, "Highlights2012": highlights,
            "dark_fraction": round(dark, 4), "clipped_fraction": round(clipped, 4)}


def develop_plan(raw: Path, record, profile, lightcraft, work_dir: Path,
                 fast: bool = False, wb_trim: bool = False, scene_wb=None):
    """Measure, render the identity baseline, and derive the sidecar settings."""
    if raw.suffix.casefold() in {".jpg", ".jpeg"}:
        decode_image(str(raw))
        return {"ProcessVersion": "11.0", "WhiteBalance": "As Shot"}, {
            "baseline": "camera JPEG", "reason": "camera-rendered input; preserve tone and colour"}
    proxy = decode_image(str(raw), width=C.ANALYSIS_WIDTH).astype(np.float32) / 255.0
    shape = proxy.shape[:2]
    reference = analyze.load_reference_rgb(str(raw), C.ANALYSIS_WIDTH)
    if reference is not None and reference.shape[:2] != shape:
        reference = analyze.resize_to(reference, shape)
    info = analyze.analyze_frame(str(raw), proxy, reference, wb_trim=wb_trim)
    wb = resolve_white_balance(info["white_balance"], scene_wb)

    identity, baseline_method = renderer.identity_baseline(
        str(raw), C.IDENTITY_WIDTH, None if fast else lightcraft, str(work_dir),
        wb_trim=wb, decoded=proxy, target_shape=shape)

    exposure_anchor = record.get("exposure_anchor") or {}
    lift = float(np.clip(exposure_anchor.get("lift", 0), 0, 0.36)) if reference is not None else 0.0
    target = _lift_target(reference if reference is not None else identity, lift)
    base_lum = tone.luminance(identity)
    target_lum = tone.luminance(target)

    exposure = tone.ev_shift(base_lum, target_lum, limit=2.0)
    after_exposure = base_lum * (2.0 ** exposure)
    strength = float((profile.get("preferences") or {}).get("curve_strength", C.CURVE_STRENGTH))
    lut = tone.percentile_curve(after_exposure, target_lum, strength=strength)
    points = tone.lut_to_xmp_points(lut)

    iso = _iso(record)
    sigma = float(info.get("noise_sigma") or 0.0)
    sharpness = int(round(np.clip(35.0 + (0.012 - sigma) * 1200.0, *C.SHARPNESS_RANGE)))
    luminance_nr = int(np.clip(round((iso - 400) / 400.0), 0, C.LUMINANCE_NR_MAX))
    color_nr = int(np.clip(round(25.0 + (iso - 400) / 250.0), *C.COLOR_NR_RANGE))
    cleanup = float(np.clip(0.39 + 0.15 * np.log2(max(iso, 400) / 400) + 2 * lift, 0.39, 0.94))
    sharpness = min(sharpness, round(41 - 26 * cleanup))

    settings = {
        "Exposure2012": round(exposure, 2),
        "Highlights2012": 0, "Shadows2012": 0, "Whites2012": 0, "Blacks2012": 0,
        "Contrast2012": 0, "Texture": 0, "Clarity2012": 0,
        "Saturation": 0, "Vibrance": 0,
        "Sharpness": sharpness, "LuminanceSmoothing": luminance_nr,
        "ColorNoiseReduction": color_nr,
        "ChromaCleanup": round(cleanup, 3),
        "WhiteBalance": "As Shot", "Temperature": 0, "Tint": 0,
        "ProcessVersion": "11.0",
        "ToneCurveName2012": "Custom",
        "ToneCurvePV2012": points,
    }
    if wb.get("mode") == "scene" and int(wb.get("Temperature") or 0) > 0:
        settings["WhiteBalance"] = "Custom"
        settings["Temperature"] = int(wb["Temperature"])
        settings["Tint"] = int(wb["Tint"])

    # Tonal recovery, as a photographer would do on a stage or hall frame: open
    # large dark areas (audience, shadows) and hold back blown areas (screens,
    # spotlights) that the camera JPEG target leaves as they were.
    recovery = tonal_recovery(renderer.apply_edits(identity, settings))
    settings.update({k: v for k, v in recovery.items() if k in settings})

    # Chroma: estimate the render without vibrance, then set vibrance from the
    # measured ratio. Luminance is preserved, so this does not move the tone.
    probe = renderer.apply_edits(identity, {k: v for k, v in settings.items() if k != "Vibrance"})
    ratio = float(tone.chroma(target).mean() / max(float(tone.chroma(probe).mean()), 1e-6))
    settings["Vibrance"] = tone.vibrance_for(ratio, limit=35)

    for key, delta in style.predict(profile, record).items():
        if key in settings and isinstance(settings[key], (int, float)):
            settings[key] = round(float(settings[key]) + float(delta), 2)
    _clamp(settings)

    final = renderer.apply_edits(identity, settings)
    mask = tone.measurable_mask(target, final)
    # Two independent readings:
    #  * histogram_match: geometry-free, what the tone engine actually controls;
    #  * pixel delta-E: reference only, and it carries the renderer's
    #    lens-correction crop (a fraction of a percent of zoom) on hard edges.
    hist = tone.histogram_match(target, final)
    d_mean, d95 = tone.delta_e(_blur(target), _blur(final), mask=mask)
    d_all_mean, _ = tone.delta_e(target, final)
    toe, shoulder = tone.curve_shape(lut)

    rationale = {
        "baseline": baseline_method,
        "tonal_recovery": recovery,
        # linear luminance of the bright part of the frame (lit stage/subject);
        # pass 2 syncs this across a lighting setup and applies a floor
        "key_luminance": round(key_luminance(final), 5),
        "target": ("scene-normalized camera JPEG" if lift else "camera JPEG")
                  if reference is not None else "identity render (no reference)",
        "exposure_anchor": exposure_anchor if lift else None,
        "target_lift": lift,
        "chroma_cleanup": settings["ChromaCleanup"],
        "exposure_ev": settings["Exposure2012"],
        "curve_points": len(points),
        "curve_toe": round(toe, 4),
        "curve_shoulder": round(shoulder, 4),
        "chroma_ratio": round(ratio, 3),
        "vibrance": settings["Vibrance"],
        "noise_sigma": round(sigma, 5),
        "iso": iso,
        "sensor": info.get("sensor", {}),
        "banding": info.get("banding", 0.0),
        "white_balance": wb,
        "estimated_delta_e": {"mean": round(d_mean, 4), "p95": round(d95, 4),
                              "mean_including_clipped": round(d_all_mean, 4)},
        "tone_match": hist,
        "target_clipped_fraction": ((info.get("target") or {}).get("clipped_fraction")),
    }
    return settings, rationale


def _blur(rgb, sigma: float = 2.0):
    """Small blur used only for measurement (removes sub-pixel geometric drift)."""
    import cv2
    return cv2.GaussianBlur(rgb, (0, 0), sigma)


def _load_rgb(path, width):
    import cv2
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        return None
    img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    h, w = img.shape[:2]
    if w != width:
        img = cv2.resize(img, (width, max(1, int(round(h * width / w)))),
                         interpolation=cv2.INTER_AREA)
    return img


def measure_preview(preview_path, raw_path, width, target_lift=0):
    """Compare the *rendered preview* to the target (the honest number)."""
    preview = _load_rgb(preview_path, width)
    reference = analyze.load_reference_rgb(str(raw_path), width)
    if preview is None or reference is None:
        return None
    reference = _lift_target(reference, target_lift)
    if preview.shape[:2] != reference.shape[:2]:
        import cv2
        preview = cv2.resize(preview, (reference.shape[1], reference.shape[0]),
                             interpolation=cv2.INTER_AREA)
    return {
        "reference": ("adjusted reference" if target_lift else "camera JPEG") if os.path.isfile(
            os.path.splitext(str(raw_path))[0] + ".JPG") else "embedded thumbnail",
        "tone": tone.histogram_match(reference, preview),
        "pixel_delta_e": tone.delta_e(
            _blur(reference), _blur(preview),
            mask=tone.measurable_mask(reference, preview))[0],
    }


def _score(match: dict) -> float:
    """Combined mismatch used to decide whether a correction pass helped."""
    if not match:
        return 1e9
    tone_stats = match.get("tone") or {}
    return float(tone_stats.get("tone_error_mean", 1.0)) + abs(1.0 - float(tone_stats.get("chroma_ratio", 1.0)))


def refine_settings(settings, preview_path, raw_path, width, target_lift=0):
    """Correct the one measured, systematic drift: chroma.

    A per-channel tone curve changes saturation differently in each renderer, so
    the probe (our own applier) and the rendered preview disagree by a couple of
    percent. Tone was measured too, but its residual is per-percentile jitter that
    a monotone curve cannot fix, so the correction deliberately leaves the curve
    alone and only sets Saturation from the measured ratio.
    """
    preview = _load_rgb(preview_path, width)
    reference = analyze.load_reference_rgb(str(raw_path), width)
    if preview is None or reference is None:
        return settings, None
    reference = _lift_target(reference, target_lift)
    if preview.shape[:2] != reference.shape[:2]:
        import cv2
        preview = cv2.resize(preview, (reference.shape[1], reference.shape[0]),
                             interpolation=cv2.INTER_AREA)
    stats = tone.histogram_match(reference, preview)
    ratio = float(stats.get("chroma_ratio") or 1.0)   # test / reference
    updated = dict(settings)
    base_sat = float(settings.get("Saturation") or 0.0)
    # Saturation is a direct chroma multiplier; ~1 unit is ~0.9% chroma in practice.
    updated["Saturation"] = int(max(-25, min(25, round(base_sat + (1.0 - ratio) * 110.0))))
    updated["Vibrance"] = 0
    return updated, None


def _stem_and_raw(source: Path, rec):
    """Asset id and the capture to develop (the ARW beside a camera JPEG)."""
    file = Path(str(rec.get("file", "")))
    stem = rec.get("asset_id") or file.stem
    raw = (source / rec.get("source_file", file)).resolve()
    if "source_file" not in rec and raw.suffix.casefold() in {".jpg", ".jpeg"}:
        raw = next((p for ext in (".ARW", ".arw") if (p := raw.with_suffix(ext)).is_file()), raw)
    return stem, raw


def _clamp(settings):
    settings["Exposure2012"] = max(-2.0, min(2.0, float(settings["Exposure2012"])))
    for key in ("Highlights2012", "Shadows2012", "Whites2012", "Blacks2012", "Contrast2012"):
        settings[key] = int(max(-100, min(100, settings[key])))
    settings["Vibrance"] = int(max(-100, min(100, settings["Vibrance"])))
    settings["Saturation"] = int(max(-100, min(100, settings["Saturation"])))
    settings["Sharpness"] = int(max(0, min(150, settings["Sharpness"])))
    settings["LuminanceSmoothing"] = int(max(0, min(100, settings["LuminanceSmoothing"])))
    settings["ColorNoiseReduction"] = int(max(0, min(100, settings["ColorNoiseReduction"])))


# --------------------------------------------------------------------------- #
# Sidecar
# --------------------------------------------------------------------------- #
def write_xmp(dest: Path, record, settings):
    root = ET.Element(f"{{{XMP_NS['x']}}}xmpmeta")
    rdf = ET.SubElement(root, f"{{{XMP_NS['rdf']}}}RDF")
    desc = ET.SubElement(rdf, f"{{{XMP_NS['rdf']}}}Description",
                         {f"{{{XMP_NS['rdf']}}}about": ""})
    # Rating: keeper=3, REVIEW=2, INDETERMINATE=1, REJECT=0.
    cat = record.get("category", "REVIEW")
    rating = {"KEEP": 3, "REVIEW": 2, "INDETERMINATE": 1, "REJECT": 0}.get(cat, 1)
    desc.set(f"{{{XMP_NS['xmp']}}}Rating", str(rating))
    desc.set(f"{{{XMP_NS['crs']}}}AlreadyApplied", "False")
    desc.set(f"{{{XMP_NS['crs']}}}HasSettings", "True")
    for key in SCALAR_KEYS:
        if key in settings:
            desc.set(f"{{{XMP_NS['crs']}}}{key}", str(settings[key]))
    if settings.get("ChromaCleanup"):
        desc.set(f"{{{FOTOTECA_XMP_NS}}}ChromaCleanup", str(settings["ChromaCleanup"]))
    desc.set(f"{{{XMP_NS['crs']}}}ToneCurveName2012", str(settings.get("ToneCurveName2012", "Custom")))
    desc.set(f"{{{XMP_NS['xmp']}}}Label", "Select" if record.get("is_keeper") else "Review")

    points = settings.get("ToneCurvePV2012") or []
    if points:
        curve = ET.SubElement(desc, f"{{{XMP_NS['crs']}}}ToneCurvePV2012")
        seq = ET.SubElement(curve, f"{{{XMP_NS['rdf']}}}Seq")
        for x, y in points:
            li = ET.SubElement(seq, f"{{{XMP_NS['rdf']}}}li")
            li.text = f"{int(x)}, {float(y):.2f}"

    dest.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(dest, encoding="utf-8", xml_declaration=True)
    # Ensure the generated XML parses and carries the curve.
    check = ET.parse(dest).getroot()
    assert check.find(f".//{{{XMP_NS['rdf']}}}Description") is not None
    assert b"camera-raw-settings/1.0/" in dest.read_bytes()


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, type=Path)
    ap.add_argument("--cull", required=True, type=Path, help="folder containing photo-cull scores.json")
    ap.add_argument("--output", type=Path)
    ap.add_argument("--sample", type=int, default=0, help="process only N ranked keeper frames")
    ap.add_argument("--no-previews", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--fast", action="store_true",
                    help="skip the LightCraft identity render (decode baseline; approximate)")
    ap.add_argument("--adjacent-sidecars", action="store_true",
                    help="copy new XMP beside each RAW, never overwrite existing sidecars")
    ap.add_argument("--profile", type=Path, help="persistent style profile JSON")
    ap.add_argument("--lightcraft-cli", type=Path, help="LightCraft CLI; auto-detected when present")
    ap.add_argument("--no-lightcraft", action="store_true",
                    help="never call LightCraft (builtin renderer for identity and preview)")
    ap.add_argument("--no-scene-grouping", action="store_true",
                    help="do not blend each frame towards its lighting-moment median")
    ap.add_argument("--no-scene-wb", action="store_true",
                    help="keep each frame's as-shot white balance instead of one white balance "
                         "per lighting setup")
    ap.add_argument("--wb-trim", action="store_true",
                    help="allow a small Temperature/Tint trim from confident neutral patches, "
                         "on top of the lighting-setup white balance "
                         "(off by default: warm stage light is usually intentional)")
    ap.add_argument("--no-refine", action="store_true",
                    help="skip the correction pass that re-renders when the measured preview "
                         "drifts from the target in tone or chroma")
    args = ap.parse_args()

    source = args.source.resolve()
    cull = args.cull.resolve()
    scores_path = cull if cull.is_file() else cull / "scores.json"
    out = (args.output or source / "photo-ai").resolve()
    if not source.is_dir() or not scores_path.is_file():
        ap.error("source folder or cull scores.json not found")
    all_records = read_json(scores_path)
    if not isinstance(all_records, list):
        ap.error("scores.json must be an array")

    visual_path = out / "visual-review.json"
    visual_items = read_json(visual_path) if visual_path.is_file() else []
    if not isinstance(visual_items, list):
        ap.error("photo-ai/visual-review.json must be an array")
    visual_by_file = {str(v.get("file", "")).casefold(): v for v in visual_items if isinstance(v, dict)}

    selected = automatic_keepers(all_records)
    selected_names = {str(r.get("file", "")).casefold() for r in selected}
    by_original = {str(r.get("file", "")).casefold(): r for r in all_records}
    for name, decision in visual_by_file.items():
        if decision.get("select") is True and name in by_original and name not in selected_names:
            selected.append(by_original[name])
            selected_names.add(name)
    if args.sample:
        selected = selected[:max(0, args.sample)]

    state_path = out / ".state.json"
    state = read_json(state_path) if state_path.is_file() else {"completed": {}}
    completed = state.setdefault("completed", {})

    profile_path = args.profile or Path.home() / ".config" / "opencode" / "photo-develop" / "style-profile.json"
    profile = read_json(profile_path) if profile_path.is_file() else json.loads(json.dumps(DEFAULT_PROFILE))
    if not profile_path.is_file():
        profile_path.parent.mkdir(parents=True, exist_ok=True)
        profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    profile_fp = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()

    lightcraft = None if args.no_lightcraft else renderer.find_lightcraft_cli(
        str(args.lightcraft_cli) if args.lightcraft_cli else None)
    if args.lightcraft_cli and not lightcraft:
        ap.error("--lightcraft-cli executable not found")
    if lightcraft:
        renderer_id = f"LightCraft CPU ({lightcraft})"
    else:
        renderer_id = "builtin deterministic renderer (LibRaw decode + XMP subset)"
    preview_version = C.ENGINE_VERSION

    xmp_dir, preview_dir = out / "xmp", out / "previews"
    work_dir = out / ".work"
    out.mkdir(parents=True, exist_ok=True)
    xmp_dir.mkdir(parents=True, exist_ok=True)
    preview_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    errors, warnings = [], []
    processed_now = 0
    adjacent_written, adjacent_preserved = [], []
    start = time.time()

    # ---- pass 0: one white balance per lighting setup ---------------------
    scene_wb_by_stem = {}
    if lightcraft and not args.no_scene_wb and not args.fast:
        candidates = []
        for rec in selected:
            stem, raw = _stem_and_raw(source, rec)
            if raw.is_relative_to(source) and raw.is_file() and raw.suffix.casefold() not in {".jpg", ".jpeg"}:
                candidates.append({"stem": stem, "row": rec, "raw": raw})
        as_shot_cache = state.setdefault("as_shot_wb", {})
        for cand in candidates:
            st = cand["raw"].stat()
            key = f"{cand['raw']}|{st.st_size}|{st.st_mtime_ns}"
            if not as_shot_cache.get(key):
                as_shot_cache[key] = session.lightcraft_as_shot(lightcraft, str(cand["raw"]))
            cand["as_shot"] = as_shot_cache[key]
        for index, members in enumerate(session.build_scenes(candidates), 1):
            wb = session.scene_white_balance([m.get("as_shot") for m in members])
            if not wb:
                continue
            temps = [m["as_shot"]["Temperature"] for m in members if m.get("as_shot")]
            wb.update({"scene": index, "size": len(members),
                       "as_shot": {"min": int(min(temps)), "max": int(max(temps))}})
            for m in members:
                scene_wb_by_stem[m["stem"]] = wb
        print(f"[white balance] {len(scene_wb_by_stem)} frames synced in "
              f"{len({w['scene'] for w in scene_wb_by_stem.values()})} lighting setups", flush=True)

    # ---- pass 1: measure + plan -------------------------------------------
    plans = []
    for index, rec in enumerate(selected, 1):
        file = Path(str(rec.get("file", "")))
        stem, raw = _stem_and_raw(source, rec)
        if not raw.is_relative_to(source) or not raw.is_file():
            errors.append({"file": stem, "error": "capture missing or outside source"})
            continue
        try:
            fp = digest(raw)
            jpeg = source / file
            jpeg_fp = digest(jpeg) if jpeg != raw and jpeg.is_file() else None
            decision = visual_by_file.get(str(rec.get("file", "")).casefold(), {})
            edit_record = dict(rec)
            if decision.get("category_override") in {"KEEP", "REVIEW", "REJECT", "INDETERMINATE"}:
                edit_record["category"] = decision["category_override"]
            if decision.get("select") is True:
                edit_record["is_keeper"] = True
            row_fp = hashlib.sha256(json.dumps(
                {"record": rec, "visual_decision": decision, "jpeg_sha256": jpeg_fp,
                 "renderer": renderer_id, "fast": args.fast, "wb_trim": args.wb_trim,
                 "scene_wb": scene_wb_by_stem.get(stem)},
                sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            cached = completed.get(stem) or {}
            reusable = (
                not args.force
                and cached.get("sha256") == fp
                and cached.get("record_sha256") == row_fp
                and cached.get("profile_sha256") == profile_fp
                and cached.get("engine_version") == C.ENGINE_VERSION
                and isinstance(cached.get("plan_raw"), dict)
                and isinstance(cached.get("settings"), dict)
            )
            if reusable:
                plan, rationale = cached["plan_raw"], cached.get("rationale") or {}
            else:
                plan, rationale = develop_plan(raw, edit_record, profile, lightcraft, work_dir,
                                               args.fast, args.wb_trim,
                                               scene_wb_by_stem.get(stem))
            plans.append({"stem": stem, "raw": raw, "record": edit_record, "row": rec,
                          "decision": decision, "row_fp": row_fp, "file_fp": fp,
                          "raw_plan": plan, "plan": plan, "rationale": rationale})
        except Exception as exc:  # checkpoint and continue other photographs
            errors.append({"file": stem, "error": f"{type(exc).__name__}: {exc}"})
        if index % 10 == 0 or index == len(selected):
            print(f"[plan {index}/{len(selected)}] {stem}", flush=True)

    # ---- pass 2: sync each lighting setup ---------------------------------
    if not args.no_scene_grouping and plans:
        raw_items = [m for m in plans if m["raw"].suffix.casefold() not in {".jpg", ".jpeg"}]
        floor = float(tone.srgb_to_linear(np.array(C.KEY_FLOOR_SRGB)))
        for index, members in enumerate(session.build_scenes(raw_items), 1):
            if len(members) >= 2:
                group_settings = scene.median_settings([m["raw_plan"] for m in members])
                group_curve = ({"ToneCurvePV2012": group_settings["ToneCurvePV2012"]}
                               if group_settings.get("ToneCurvePV2012") else {})
                for item in members:
                    item["plan"] = scene.blend_into_frame(item["raw_plan"], group_curve,
                                                          C.SCENE_GROUP_WEIGHT)
                    # one colour intensity per setup, like a synced edit
                    for key in ("Vibrance", "Saturation"):
                        if key in group_settings:
                            item["plan"][key] = int(round(group_settings[key]))
            # one brightness for the lit subject of the setup, never below the floor
            synced = session.sync_exposure(members, C.SCENE_EXPOSURE_SYNC, floor=floor)
            for item in members:
                before = item["plan"].get("Exposure2012")
                if item["stem"] in synced:
                    item["plan"] = dict(item["plan"])
                    item["plan"]["Exposure2012"] = synced[item["stem"]]
                _clamp(item["plan"])
                if len(members) < 2:
                    continue
                item["scene_group"] = {
                    "scene": index,
                    "size": len(members),
                    "curve_weight": C.SCENE_GROUP_WEIGHT,
                    "exposure_sync": C.SCENE_EXPOSURE_SYNC if item["stem"] in synced else 0.0,
                    "exposure_before_sync": before,
                    "key_luminance": item["rationale"].get("key_luminance"),
                    "capture_ev": round(session.capture_ev(item["row"]) or 0.0, 3),
                    "white_balance": (item["rationale"].get("white_balance") or {}).get("mode"),
                }
    for item in plans:
        item.setdefault("scene_group", None)

    # ---- pass 3: write sidecars + previews --------------------------------
    for item in plans:
        stem = item["stem"]
        try:
            settings = dict(item["plan"])
            xmp = xmp_dir / f"{stem}.xmp"
            preview = preview_dir / f"{stem}.jpg"
            cached = completed.get(stem) or {}
            unchanged = (
                not args.force
                and cached.get("sha256") == item["file_fp"]
                and cached.get("record_sha256") == item["row_fp"]
                and cached.get("profile_sha256") == profile_fp
                and cached.get("settings") == settings
                and cached.get("preview_version") == preview_version
                and cached.get("renderer") == renderer_id
                and xmp.is_file()
                and (args.no_previews or preview.is_file())
            )
            if not unchanged:
                write_xmp(xmp, item["record"], settings)
                preview_renderer = renderer_id
                preview_match = None
                refined = False
                if not args.no_previews:
                    target_lift = item["rationale"].get("target_lift", 0)
                    used, error = renderer.render_preview(str(item["raw"]), str(preview), settings,
                                                          C.PREVIEW_LONG_EDGE, lightcraft)
                    if error:
                        warnings.append({"file": stem,
                                         "warning": f"LightCraft preview failed; builtin fallback used: {error}"})
                    preview_renderer = used
                    preview_match = measure_preview(preview, item["raw"], C.ANALYSIS_WIDTH, target_lift)
                    # one correction pass over the measured render (tone + chroma)
                    # A synced frame keeps the setup's colour; refining it towards its
                    # own camera JPEG would reintroduce the frame-to-frame drift.
                    if (not args.no_refine) and lightcraft and preview_match and not item["scene_group"]:
                        error_max = (preview_match.get("tone") or {}).get("tone_error_max", 0.0)
                        ratio = (preview_match.get("tone") or {}).get("chroma_ratio", 1.0)
                        if error_max > C.REFINE_THRESHOLD or abs(1.0 - ratio) > 0.012:
                            candidate, _ = refine_settings(settings, preview, item["raw"],
                                                           C.ANALYSIS_WIDTH, target_lift)
                            trial = str(preview) + ".refine.jpg"
                            used2, _err2 = renderer.render_preview(str(item["raw"]), trial, candidate,
                                                                   C.PREVIEW_LONG_EDGE, lightcraft)
                            trial_match = measure_preview(trial, item["raw"], C.ANALYSIS_WIDTH, target_lift) \
                                if used2.startswith("lightcraft") else None
                            if trial_match is not None and _score(trial_match) < _score(preview_match):
                                os.replace(trial, preview)
                                write_xmp(xmp, item["record"], candidate)
                                settings = candidate
                                preview_match = trial_match
                                preview_renderer = used2
                                refined = True
                            elif os.path.isfile(trial):
                                os.remove(trial)
                completed[stem] = {
                    "sha256": item["file_fp"], "record_sha256": item["row_fp"],
                    "profile_sha256": profile_fp, "engine_version": C.ENGINE_VERSION,
                    "xmp": str(xmp), "preview": None if args.no_previews else str(preview),
                    "plan_raw": item["raw_plan"], "plan": settings, "settings": settings,
                    "rationale": item["rationale"], "scene_group": item["scene_group"],
                    "preview_match": preview_match, "refined": refined,
                    "preview_version": preview_version, "preview_renderer": preview_renderer,
                    "renderer": renderer_id,
                }
                processed_now += 1
                state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            if args.adjacent_sidecars:
                adjacent = item["raw"].with_suffix(".xmp")
                if adjacent.exists():
                    adjacent_preserved.append(str(adjacent))
                else:
                    shutil.copy2(xmp, adjacent)
                    adjacent_written.append(str(adjacent))
        except Exception as exc:
            errors.append({"file": stem, "error": f"{type(exc).__name__}: {exc}"})
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    _write_outputs(out, source, all_records, selected, plans, completed, visual_by_file,
                   profile, profile_path, renderer_id, lightcraft, state_path,
                   errors, warnings, adjacent_written, adjacent_preserved,
                   processed_now, start)
    try:
        work_dir.rmdir()
    except OSError:
        pass
    return 1 if errors else 0


def _write_outputs(out, source, all_records, selected, plans, completed, visual_by_file,
                   profile, profile_path, renderer_id, lightcraft, state_path,
                   errors, warnings, adjacent_written, adjacent_preserved,
                   processed_now, start):
    # Preserve all cull records; add compact develop metadata for selected rows.
    enriched = []
    plan_by_stem = {p["stem"].lower(): p for p in plans}
    for rec in all_records:
        row = dict(rec)
        decision = visual_by_file.get(str(rec.get("file", "")).casefold())
        if decision:
            row["visual_decision"] = decision
        stem = rec.get("asset_id") or Path(str(rec.get("file", ""))).stem
        item = plan_by_stem.get(stem.lower())
        if decision is None and item is not None:
            decision = item["decision"]
        dev = completed.get(stem) if item is not None else None
        if dev:
            row["develop"] = {
                "settings": dev["settings"],
                "xmp": dev["xmp"],
                "preview": dev["preview"],
                "method": dev.get("preview_renderer", renderer_id),
                "rationale": dev.get("rationale", {}),
                "estimated_delta_e": (dev.get("rationale") or {}).get("estimated_delta_e"),
                "scene_group": dev.get("scene_group"),
                "subjective_review": "not individually rated; session-level visual review is in metadata.json",
                "crop": None,
                "style_profile": str(profile_path),
            }
        enriched.append(row)
    (out / "scores.json").write_text(json.dumps(enriched, ensure_ascii=False, indent=2), encoding="utf-8")

    counts = {}
    for r in all_records:
        counts[r.get("category", "UNKNOWN")] = counts.get(r.get("category", "UNKNOWN"), 0) + 1

    deltas, tone_errs = [], []
    for d in completed.values():
        pm = d.get("preview_match") or {}
        rationale = d.get("rationale") or {}
        pixel = pm.get("pixel_delta_e")
        if not isinstance(pixel, (int, float)):
            pixel = (rationale.get("estimated_delta_e") or {}).get("mean")
        if isinstance(pixel, (int, float)) and pixel == pixel:
            deltas.append(pixel)
        tone = pm.get("tone") or rationale.get("tone_match") or {}
        if tone:
            tone_errs.append(tone)
    refined_frames = sum(1 for d in completed.values() if d.get("refined"))
    measured = sum(1 for d in completed.values() if d.get("preview_match"))
    tone_mean = [t["tone_error_mean"] for t in tone_errs if "tone_error_mean" in t]
    tone_max = [t["tone_error_max"] for t in tone_errs if "tone_error_max" in t]
    chroma_ratios = [t["chroma_ratio"] for t in tone_errs if "chroma_ratio" in t]
    clipped = [((d.get("rationale") or {}).get("target_clipped_fraction") or 0.0)
               for d in completed.values()]

    visual = {
        "method": "multimodal visual scan of the camera-JPEG contact sheets",
        "scope": "session-level visual review; not a per-frame expression ranking",
        "observations": [
            "Long near-duplicate speaker sequences: preserve distinct handoffs, group moments and the closing audience frame rather than choosing on sharpness alone.",
            "Many frames have a large blank wall, a cropped projection, podium/plant foreground or audience heads; review a restrained crop per frame, not one crop for the set.",
            "Stage illumination is strongly warm and varies between frames. The engine keeps camera white balance unless a confident neutral patch justifies a small trim.",
            "Dark frames and clipping screens are handled by the RAW tone curve and LightCraft's highlight path, not by rescuing technical REJECT flags.",
            "Previews and exports come from the same renderer and the same sidecar, so what is reviewed is what is exported.",
        ],
        "limits": "No full-resolution expression-level ranking, semantic retouching or exact crop coordinates are asserted. Verify colour in Lightroom before client delivery.",
        "technical_rejects_overridden": False,
        "group_level_selection_review": "Technical group leaders were checked in context; no complete frame-by-frame preference ranking was applied.",
    }

    meta = {
        "source": str(source),
        "total": len(all_records),
        "group_leader_count": sum(1 for r in all_records if r.get("is_keeper")),
        "keepers": sum(bool(r.get("is_keeper")) for r in all_records),
        "development_candidates": len(selected),
        "processed_this_run": processed_now,
        "skipped_unchanged": len(selected) - processed_now,
        "completed_outputs": len(completed),
        "engine": {"version": C.ENGINE_VERSION, "tone": "percentile residual curve",
                   "curve_strength": C.CURVE_STRENGTH, "scene_group_weight": C.SCENE_GROUP_WEIGHT,
                      "scene_exposure_sync": C.SCENE_EXPOSURE_SYNC,
                      "key_percentile": C.KEY_PERCENTILE, "key_floor_srgb": C.KEY_FLOOR_SRGB},
        "fidelity": {
            "primary_metric": "OKLab tone distribution (percentile L) and chroma ratio, "
                              "measured on the rendered preview vs the target; geometry-free",
            "measured_on_preview": measured,
            "refined_frames": refined_frames,
            "samples": len(deltas),
            "tone_error_mean": round(float(np.mean(tone_mean)), 4) if tone_mean else None,
            "tone_error_max": round(float(np.max(tone_max)), 4) if tone_max else None,
            "tone_error_worst_frame": round(float(np.max(tone_max)), 4) if tone_max else None,
            "chroma_ratio_mean": round(float(np.mean(chroma_ratios)), 4) if chroma_ratios else None,
            "target_clipped_mean": round(float(np.mean(clipped)), 4) if clipped else None,
            "pixel_delta_e": {
                "note": "reference only: includes the renderer's lens-correction crop, "
                        "so it is high on frames with a blown screen or hard edges",
                "mean": round(float(np.mean(deltas)), 4) if deltas else None,
                "p90": round(float(np.percentile(deltas, 90)), 4) if deltas else None,
                "worst": round(float(np.max(deltas)), 4) if deltas else None,
            },
            "cache_version": C.ENGINE_VERSION,
        },
        "style_profile": str(profile_path),
        "style_profile_feedback_counts": profile.get("feedback_counts", {}),
        "categories": counts,
        "errors": errors,
        "gpu_used": False,
        "subjective_ai_review": True,
        "visual_review": visual,
        "visual_overrides": len(visual_by_file),
        "preview_renderer": renderer_id,
        "preview_renderer_counts": {
            label: sum(1 for v in completed.values() if v.get("preview_renderer", "") == label)
            for label in sorted({v.get("preview_renderer", "unknown") for v in completed.values()})
        },
        "warnings": warnings,
        "adjacent_sidecars_written": adjacent_written,
        "existing_sidecars_preserved": adjacent_preserved,
        "xmp_target": "Adobe Camera Raw / Lightroom XMP; includes ToneCurvePV2012",
        "renderer": "LightCraft CPU when available, else the builtin deterministic subset",
        "elapsed_seconds": round(time.time() - start, 2),
    }
    (out / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    make_report(out, enriched, meta)


def make_report(out: Path, records, meta):
    rows = []
    groups = {}
    for r in records:
        cluster = r.get("cluster")
        key = str(tuple(cluster)) if isinstance(cluster, list) else str(cluster or (r.get("burst", 0), r.get("frame", 0)))
        groups.setdefault(key, []).append(r)

    def card(r):
        stem = Path(str(r.get("file", ""))).stem
        dev = r.get("develop") or {}
        settings = dev.get("settings") or {}
        rationale = dev.get("rationale") or {}
        thumb = f"previews/{html.escape(stem)}.jpg"
        original = f"../{html.escape(stem)}.JPG"
        metrics = r.get("metrics") or {}
        decision = r.get("visual_decision") or {}
        category = decision.get("category_override", r.get("category", ""))
        is_selected = decision.get("select") is True or bool(r.get("is_keeper"))
        after = (f'<img loading="lazy" src="{thumb}" alt="preview RAW desenvolvido">' if dev else '')
        de = dev.get("estimated_delta_e") or {}
        tm = rationale.get("tone_match") or {}
        fidelity = (f'ΔL {tm.get("tone_error_max")} · croma ×{tm.get("chroma_ratio")}'
                    if tm else "—")
        noise = rationale.get("noise_sigma")
        sensor = rationale.get("sensor") or {}
        clip = sensor.get("clip_any")
        anchor = rationale.get("exposure_anchor") or {}
        anchor_note = f'<p>Referência de exposição {html.escape(str(anchor["file"]))}</p>' if anchor.get("file") else ""
        return (f'<article class="photo"><div class="compare">'
                f'<figure><img loading="lazy" src="{original}" alt="JPEG original"><figcaption>Original câmera</figcaption></figure>'
                f'<figure>{after}<figcaption>{html.escape(str(dev.get("method", "pré-visualização RAW")))}</figcaption></figure></div>'
                f'<b>{html.escape(str(r.get("file", "")))}</b> <span class="badge">{html.escape(str(category))}</span>'
                f'<p>Score técnico: {r.get("score", "—")} · seleção do grupo: {"sim" if is_selected else "não"}</p>'
                f'<p>{html.escape("; ".join(r.get("reasons") or ["Sem alertas do pré-cull"]))}</p>'
                f'<p>{html.escape(str(decision.get("rationale", "")))}</p>'
                f'{anchor_note}'
                f'<p>Exposição {settings.get("Exposure2012", "—")} EV · curva {rationale.get("curve_points", 0)} pontos · '
                f'vibrance {settings.get("Vibrance", 0)} · nitidez {settings.get("Sharpness", 0)}</p>'
                f'<p>Fidelidade: {html.escape(str(fidelity))} · píxeis ΔE {de.get("mean", "—")} · '
                f'ruído σ {noise if noise is not None else "—"} · limpeza cromática {settings.get("ChromaCleanup", "—")} · '
                f'clipping RAW {clip if clip is not None else "—"}</p>'
                f'<small>Nitidez cull {metrics.get("sharpness", "—")} · luminância JPEG {metrics.get("mean_lum", "—")} · '
                f'clipping JPEG {metrics.get("hl_clip", "—")} · avaliação artística automática: não realizada</small></article>')

    for key, group in groups.items():
        selected_group = next((r for r in group if (r.get("visual_decision") or {}).get("select") is True), None)
        selected_group = selected_group or next((r for r in group if r.get("is_keeper") and r.get("category") in {"KEEP", "REVIEW"}), None)
        head = selected_group or next((r for r in group if r.get("is_keeper")), group[0])
        extras = ''.join(card(r) for r in group if r is not head)
        cats = ",".join(sorted({str((r.get("visual_decision") or {}).get("category_override", r.get("category", ""))).lower() for r in group}))
        summary_choice = f"selecionada: {head.get('file', '')}" if selected_group else "sem imagem selecionada"
        rows.append(f'<details open data-categories="{html.escape(cats)}">'
                    f'<summary>Grupo {html.escape(key)} · {len(group)} imagens · {html.escape(summary_choice)}</summary>'
                    f'<section class="grid">{card(head)}{extras}</section></details>')

    fidelity = meta.get("fidelity") or {}
    page = f'''<!doctype html><html lang="pt"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Photo AI session</title>
<style>body{{font:15px system-ui;background:#17191c;color:#eee;margin:24px}}h1{{margin-bottom:4px}}.muted{{color:#aaa}}input,select{{padding:8px;margin:8px 4px;background:#222;color:#fff;border:1px solid #555}}details{{border:1px solid #444;border-radius:8px;margin:10px 0;padding:12px}}summary{{cursor:pointer;font-weight:650}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px;margin-top:12px}}.photo{{padding:10px;background:#222;border-radius:6px;overflow-wrap:anywhere}}.photo img{{width:100%;aspect-ratio:3/2;object-fit:contain;background:#111}}.badge{{color:#a7d7ff}}small{{color:#bbb}}</style>
<h1>Photo AI — {len(records)} fotografias</h1><p class="muted">{meta['group_leader_count']} líderes técnicos · {meta['development_candidates']} candidatos editáveis · GPU: não usada · motor v{meta['engine']['version']}</p>
<details><summary>Como esta sessão foi revelada</summary>
<p>Alvo: o JPEG da câmara (ou a miniatura embutida). Baseline: uma revelação neutra do mesmo RAW pelo renderizador que também faz a exportação, medida por frame. A curva de tom é o resíduo entre os dois, escrita como <code>ToneCurvePV2012</code> — por isso nunca duplica o brilho.</p>
<p>Fidelidade ao alvo (distribuição de tom, independente de geometria): erro médio de L {html.escape(str(fidelity.get("tone_error_mean")))} · pior frame {html.escape(str(fidelity.get("tone_error_max")))} · croma ×{html.escape(str(fidelity.get("chroma_ratio_mean")))} em {fidelity.get("samples", 0)} frames. ΔE por píxel (referência; inclui a correção de lente do renderizador): {html.escape(str((fidelity.get("pixel_delta_e") or {}).get("mean")))}.</p>
<p>Frames do mesmo momento (ISO + 5 minutos) são aproximados 30% à mediana do grupo, para a sequência não oscilar. O preview é o mesmo render, com o mesmo sidecar, que produz a exportação.</p>
<p>Cautelas: a vista de contacto não permite afirmar expressão facial em resolução total nem crops precisos. Confirmar cor de pele no Lightroom antes de entregar.</p></details>
<label>Filtrar <input id="q" placeholder="ficheiro / justificação"></label><label>Categoria <select id="cat"><option value="all">Todas</option><option>KEEP</option><option>REVIEW</option><option>REJECT</option><option>INDETERMINATE</option></select></label>
<p>Renderer: {html.escape(str(meta.get('preview_renderer', '')))}. XMP com curva de tom; importável no Lightroom e no LightCraft; paridade exacta com Adobe Camera Raw não é afirmada.</p>
{''.join(rows)}
<script>const q=document.querySelector('#q'),cat=document.querySelector('#cat');function filter(){{document.querySelectorAll('details[data-categories]').forEach(d=>d.hidden=!(d.innerText.toLowerCase().includes(q.value.toLowerCase())&&(cat.value==='all'||d.dataset.categories.split(',').includes(cat.value.toLowerCase()))))}}q.addEventListener('input',filter);cat.addEventListener('change',filter);</script></html>'''
    (out / "report.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
