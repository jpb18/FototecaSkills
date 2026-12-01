"""Render one source image + matching XMP into a finished output image.

Two backends, honest in both:

* ``builtin``    photo-render's own smallest honest renderer subset (this file).
* ``lightcraft`` reuse LightCraft CLI ``lightcraft-cli render`` for pixels
                 (the sibling photo-develop skill uses the same backend).

Nothing is silently ignored: ``applied_fields`` lists XMP fields read + applied;
``unsupported_fields`` lists XMP fields present but NOT applied. No Adobe
Lightroom / Capture One / Aftershoot pixel-parity claim. No retouching. No
learned styles. Source bytes are never modified. No network.

------------------------------------------------------------------------------
BUILTIN renderer - exact semantics (documented approximation, NOT Adobe)
------------------------------------------------------------------------------
Pipeline order (deterministic):
  1. decode source: rawpy/LibRaw (photo-develop ``pipeline.raw.decode_image``,
     camera white balance, sRGB, linear-no-auto-bright, full resolution) for
     RAW; Pillow + EXIF-transpose for JPEG/PNG/TIFF.
  2. orientation: XMP ``tiff:Orientation`` / ``crs:Orientation`` (1..8) if
     present, else source EXIF orientation (rawpy ``sizes.flip`` / PIL EXIF).
  3. straighten ``crs:CropAngle`` degrees (rotate -angle, expand, bilinear;
     background = edge-fill via constant black? -> we use nearest-edge replicate)
     then crop rectangle when ``crs:HasCrop`` (``CropTop/Left/Bottom/Right``
     0..1 fractions, applied AFTER straightening; Adobe crop semantics
     approximated; no claim of exact Adobe crop geometry). Straightening
     exposes corner pixels which are filled black (documented approximation).
  4. white balance: ``crs:WhiteBalance`` 'As Shot' = identity; numeric
     Custom ``crs:Temperature`` (Kelvin) + ``crs:Tint`` -> documented
     approximate RGB gains (Tanner-Helland blackbody approximation, green
     normalized; +tint = magenta). Applied in LINEAR light. NOT Adobe-exact;
     photo-develop writes As Shot + 0/0 which is a no-op.
  5. exposure ``crs:Exposure2012`` (or legacy ``crs:Exposure``): +EV stops
     multiply by 2**EV in LINEAR light. ``crs:ProcessVersion`` selects 2012
     fields ('11.0'+) vs legacy names.
  6. contrast ``crs:Contrast2012`` (-100..100): pivot around mid-gray in
     sRGB space; slope = 1 + c/100.
  7. tone regions -100..100, documented smoothstep approximations in sRGB
     space, applied AFTER contrast, BEFORE curve:
       highlights h: x += (h/100) * S(0.5,1,x) * (1-x) * 0.5
       shadows    s: x += (s/100) * S(0.5,0,x) * x * 0.5
       whites     w: x += (w/100) * S(0.5,1,x) * (1-x)
       blacks     b: x += (b/100) * S(0.5,0,x) * x
     S(a,b,x)=smoothstep. All outputs clamped 0..1; monotonic. NOT Adobe-exact.
  8. tone curve: piecewise-linear remap on 0..255. PV2012
     ``crs:ToneCurvePV2012`` + per-channel Red/Green/Blue; legacy
     ``crs:ToneCurve`` + ``crs:ToneCurveRed/Green/Blue``. 'x, y' pairs.
     Per-channel overrides composite. Linear / absent = identity.
     ``crs:ToneCurveName2012`` informative; Adobe built-in named curves
     (e.g. 'Medium Contrast') WITHOUT explicit points are NOT synthesized.
  9. saturation ``crs:Saturation`` (-100..100): scale chroma around Rec.709
     luma; -100 = grayscale. Then vibrance ``crs:Vibrance`` (-100..100):
     extra chroma boost weighted toward LESS-saturated pixels; standard
     documented approximation, NOT Adobe-exact.
 10. downscale to ``max_long_edge`` (LANCZOS) AFTER geometry; default full
     resolution; never upscale.
 11. encode sRGB (proper sRGB EOTF), embed static sRGB ICC, deterministic
     encoder settings; JPEG quality default 92, no metadata, no timestamps.

LightCraft extras applied ONLY in lightcraft mode (forwarded untouched in the
XMP): Clarity2012, Texture, Sharpness, LuminanceSmoothing, ColorNoiseReduction.
Everything else present in XMP is reported unsupported.

NOT applied (always reported unsupported when present): crs:CameraProfile,
HSL mixer, split toning, color grading, lens/vignette/optics corrections,
grain, dehaze, noise-reduction detail in builtin mode, local adjustments /
masks, retouching, spot removal, snapshots, history, EXIF-only edits, etc.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

from . import config as C
from . import xmp_apply

# --------------------------------------------------------------------------- #
# Reuse photo-develop raw.py (do not reimplement already-correct RAW decoding).
# Loaded by file path to avoid a `pipeline` package-name clash with our package.
# --------------------------------------------------------------------------- #
_PD_RAW = None


def _photo_develop_raw():
    """Load photo-develop/scripts/pipeline/raw.py as a standalone module."""
    global _PD_RAW
    if _PD_RAW is not None:
        return _PD_RAW
    candidates = [
        os.path.join(C.PHOTO_DEVELOP_SCRIPTS, "pipeline", "raw.py"),
        os.path.join(os.path.dirname(C.PHOTO_DEVELOP_SCRIPTS), "pipeline", "raw.py"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            spec = importlib.util.spec_from_file_location("photo_develop_raw", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            _PD_RAW = mod
            return mod
    raise RuntimeError(
        "photo-develop raw.py not found; expected at "
        + os.path.join(C.PHOTO_DEVELOP_SCRIPTS, "pipeline", "raw.py")
    )


def _raw_flip(path: str) -> int:
    """libraw `sizes.flip` -> EXIF orientation code (1..8). Best-effort."""
    try:
        import rawpy
        with rawpy.imread(path) as raw:
            flip = int(getattr(raw.sizes, "flip", 0) or 0)
    except Exception:
        return 1
    # LibRaw flip: 0=none,1=flipH,2=flipV,3=180,5=90CCW,6=90CW -> EXIF 1..8
    return {0: 1, 1: 2, 2: 4, 3: 3, 5: 8, 6: 6}.get(flip, 1)


# --------------------------------------------------------------------------- #
# Color math (sRGB <-> linear); deterministic
# --------------------------------------------------------------------------- #
def _srgb_to_linear(x: np.ndarray) -> np.ndarray:
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, None)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * (x ** (1.0 / 2.4)) - 0.055)


def _kelvin_to_rgb(kelvin: float) -> Tuple[float, float, float]:
    """Tanner-Helland blackbody approximation -> linear-ish RGB in 0..1.

    Documented approximation for white balance; NOT Adobe-exact.
    """
    t = max(1000.0, min(40000.0, float(kelvin))) / 100.0
    # red
    if t <= 66:
        r = 255.0
    else:
        r = 329.698727446 * ((t - 60.0) ** -0.1332047592)
    # green
    if t <= 66:
        g = 99.4708025861 * np.log(max(t, 1e-6)) - 161.1195681661
    else:
        g = 288.1221695283 * ((t - 60.0) ** -0.0755148492)
    # blue
    if t >= 66:
        b = 255.0
    elif t <= 19:
        b = 0.0
    else:
        b = 138.5177312231 * np.log(t - 10.0) - 305.0447927307
    r = float(np.clip(r, 0, 255)) / 255.0
    g = float(np.clip(g, 0, 255)) / 255.0
    b = float(np.clip(b, 0, 255)) / 255.0
    return r, g, b


def _wb_gains(temperature_k: float, tint: float, reference_k: float = 6500.0) -> Tuple[float, float, float]:
    """Approximate RGB gains for a target white point vs a reference. Green normalized.

    +tint -> magenta (reduces green); -tint -> green. Documented approximation.
    """
    src = _kelvin_to_rgb(temperature_k)
    ref = _kelvin_to_rgb(reference_k)
    gains = [ref[i] / max(src[i], 1e-4) for i in range(3)]
    # normalize green to 1
    g0 = gains[1] if gains[1] > 1e-4 else 1.0
    gains = [g / g0 for g in gains]
    # tint: Adobe +tint = magenta; scale green inversely; split red/blue slightly
    t = float(tint) / 150.0
    gains[1] *= max(0.1, 1.0 - 0.5 * t)
    gains[0] *= (1.0 + 0.15 * t)
    gains[2] *= (1.0 + 0.15 * t)
    return gains[0], gains[1], gains[2]


# --------------------------------------------------------------------------- #
# Geometry
# --------------------------------------------------------------------------- #
def _apply_orientation(img: Image.Image, code: Optional[int]) -> Image.Image:
    """Apply EXIF orientation 1..8. code None/1 = identity."""
    if not code or code == 1:
        return img
    T = Image.Transpose
    ops = {
        2: [T.FLIP_LEFT_RIGHT],
        3: [T.ROTATE_180],
        4: [T.FLIP_TOP_BOTTOM],
        5: [T.TRANSPOSE],
        6: [T.ROTATE_270],      # EXIF 6: rotate 90 CW -> PIL ROTATE_270
        7: [T.TRANSVERSE],
        8: [T.ROTATE_90],
    }
    for op in ops.get(int(code), []):
        img = img.transpose(op)
    return img


def _straighten_and_crop(img: Image.Image, e: xmp_apply.Edits) -> Image.Image:
    w, h = img.size
    angle = float(e.crop_angle or 0.0)
    if abs(angle) > 1e-9:
        # Adobe CropAngle straightens; rotate by -angle. Expand; corner
        # pixels exposed by rotation are filled black - documented approx.
        img = img.rotate(-angle, resample=Image.Resampling.BILINEAR, expand=True,
                         fillcolor=None)
    if e.has_crop:
        W, H = img.size
        left = int(round(e.crop_left * W))
        top = int(round(e.crop_top * H))
        right = int(round(e.crop_right * W))
        bottom = int(round(e.crop_bottom * H))
        right = max(right, left + 1)
        bottom = max(bottom, top + 1)
        left = max(0, min(left, W - 1))
        top = max(0, min(top, H - 1))
        right = max(1, min(right, W))
        bottom = max(1, min(bottom, H))
        img = img.crop((left, top, right, bottom))
    return img


# --------------------------------------------------------------------------- #
# Tone math on sRGB-encoded float 0..1
# --------------------------------------------------------------------------- #
def _smoothstep(a: float, b: float, x: np.ndarray) -> np.ndarray:
    if a == b:
        return np.where(x >= b, 1.0, 0.0)
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _apply_tone_regions(x: np.ndarray, e: xmp_apply.Edits) -> np.ndarray:
    h = e.highlights / 100.0
    s = e.shadows / 100.0
    w = e.whites / 100.0
    b = e.blacks / 100.0
    if h:
        x = x + h * _smoothstep(0.5, 1.0, x) * (1.0 - x) * 0.5
    if s:
        x = x + s * _smoothstep(0.5, 0.0, x) * x * 0.5
    if w:
        x = x + w * _smoothstep(0.5, 1.0, x) * (1.0 - x)
    if b:
        x = x + b * _smoothstep(0.5, 0.0, x) * x
    return np.clip(x, 0.0, 1.0)


def _curve_lut(points: List[Tuple[float, float]], n: int = 256) -> np.ndarray:
    """Piecewise-linear 0..255 -> 0..255 LUT (float). Absent -> identity."""
    if not points:
        return np.linspace(0.0, 1.0, n)
    pts = sorted(points)
    xs = np.array([np.clip(p[0], 0, 255) for p in pts], dtype=np.float64) / 255.0
    ys = np.array([np.clip(p[1], 0, 255) for p in pts], dtype=np.float64) / 255.0
    # ensure endpoints
    if xs[0] > 0.0:
        xs = np.concatenate([[0.0], xs]); ys = np.concatenate([[ys[0]], ys])
    if xs[-1] < 1.0:
        xs = np.concatenate([xs, [1.0]]); ys = np.concatenate([ys, [ys[-1]]])
    grid = np.linspace(0.0, 1.0, n)
    return np.interp(grid, xs, ys)


def _apply_tone_curve(x: np.ndarray, e: xmp_apply.Edits) -> np.ndarray:
    base = e.tone_curve
    name = (e.tone_curve_name or "").strip().lower()
    # If a named standard curve is present WITHOUT explicit points, we do NOT
    # synthesize Adobe's built-in curve (documented limitation).
    linear_name = name in ("", "linear", "custom")
    has_points = bool(base)
    lut_rgb = _curve_lut(base) if (has_points or not linear_name) else None
    if lut_rgb is None and not any([e.tone_curve_red, e.tone_curve_green, e.tone_curve_blue]):
        return x
    if lut_rgb is None:
        lut_rgb = np.linspace(0.0, 1.0, 256)
    out = np.empty_like(x)
    out[..., 0] = np.interp(x[..., 0], np.linspace(0, 1, 256), _curve_lut(e.tone_curve_red) if e.tone_curve_red else lut_rgb)
    out[..., 1] = np.interp(x[..., 1], np.linspace(0, 1, 256), _curve_lut(e.tone_curve_green) if e.tone_curve_green else lut_rgb)
    out[..., 2] = np.interp(x[..., 2], np.linspace(0, 1, 256), _curve_lut(e.tone_curve_blue) if e.tone_curve_blue else lut_rgb)
    return np.clip(out, 0.0, 1.0)


def _apply_saturation_vibrance(x: np.ndarray, saturation: float, vibrance: float) -> np.ndarray:
    if not saturation and not vibrance:
        return x
    # Rec.709 luma on sRGB-encoded values
    luma = (0.2126 * x[..., 0] + 0.7152 * x[..., 1] + 0.0722 * x[..., 2])[..., None]
    chroma = x - luma
    if saturation:
        s = 1.0 + saturation / 100.0
        chroma = chroma * s
        x = luma + chroma
        x = np.clip(x, 0.0, 1.0)
    if vibrance:
        v = vibrance / 100.0
        # current saturation measure: distance from gray, 0..1
        cur_sat = np.clip(np.max(x, axis=-1, keepdims=True) - np.min(x, axis=-1, keepdims=True), 0.0, 1.0)
        weight = (1.0 - cur_sat)  # boost less-saturated pixels more
        x = luma + (x - luma) * (1.0 + v * weight)
        x = np.clip(x, 0.0, 1.0)
    return x


# --------------------------------------------------------------------------- #
# Builtin renderer
# --------------------------------------------------------------------------- #
def _load_source_rgb(source: str, source_orientation_hint: Optional[int]) -> Tuple[Image.Image, int]:
    """Return (RGB image, source_orientation_code)."""
    ext = os.path.splitext(source)[1].lower()
    if ext in C.RAW_EXTS:
        pd_raw = _photo_develop_raw()
        arr = pd_raw.decode_image(source)          # reuse photo-develop raw.py
        img = Image.fromarray(arr.astype(np.uint8), "RGB")
        orient = _raw_flip(source)
        return img, orient
    img = Image.open(source)
    img.load()
    # strip EXIF-based orientation handling: we apply it ourselves
    exif = img.getexif()
    orient = int(exif.get(274, 1) or 1) if exif else 1
    img = img.convert("RGB")
    return img, orient


def render_builtin(source: str, edits: xmp_apply.Edits) -> Image.Image:
    """Apply the documented builtin subset; return an sRGB RGB image."""
    img, source_orient = _load_source_rgb(source, None)
    orient = edits.orientation if edits.orientation is not None else source_orient
    img = _apply_orientation(img, orient)
    img = _straighten_and_crop(img, edits)

    arr = np.asarray(img, dtype=np.float64) / 255.0

    # linear-light stage: white balance + exposure
    lin = _srgb_to_linear(arr)
    wb_applies = (edits.white_balance.strip().lower() not in ("as shot", "asshot", "")) or \
                 ((edits.temperature_k or 0.0) != 0.0) or ((edits.tint or 0.0) != 0.0)
    # Only apply custom numeric WB when NOT 'As Shot'.
    if edits.white_balance.strip().lower() in ("as shot", "asshot", ""):
        wb_applies = False
    if wb_applies:
        temp_k = edits.temperature_k if edits.temperature_k not in (None, 0.0) else 6500.0
        tint = edits.tint or 0.0
        gr, gg, gb = _wb_gains(temp_k, tint)
        lin[..., 0] *= gr
        lin[..., 1] *= gg
        lin[..., 2] *= gb
    if edits.exposure_ev:
        lin = lin * (2.0 ** float(edits.exposure_ev))
    arr = np.clip(_linear_to_srgb(lin), 0.0, 1.0)

    # contrast around mid-gray
    if edits.contrast:
        c = edits.contrast / 100.0
        slope = 1.0 + c
        arr = np.clip((arr - 0.5) * slope + 0.5, 0.0, 1.0)

    arr = _apply_tone_regions(arr, edits)
    arr = _apply_tone_curve(arr, edits)
    arr = _apply_saturation_vibrance(arr, edits.saturation, edits.vibrance)

    out = (np.clip(arr, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    return Image.fromarray(out, "RGB")


# --------------------------------------------------------------------------- #
# LightCraft backend (optional reuse; sibling photo-develop uses the same CLI)
# --------------------------------------------------------------------------- #
def find_lightcraft_cli(explicit: Optional[str] = None) -> Optional[str]:
    """Locate lightcraft-cli executable. No network. Returns abs path or None."""
    if explicit:
        p = os.path.abspath(explicit)
        return p if os.path.isfile(p) else None
    env = os.environ.get(C.LIGHTCRAFT_ENV)
    if env and os.path.isfile(env):
        return os.path.abspath(env)
    found = shutil.which(C.LIGHTCRAFT_EXE_NAMES[0]) or shutil.which(C.LIGHTCRAFT_EXE_NAMES[1])
    if found:
        return found
    for d in C.LIGHTCRAFT_SEARCH_DIRS:
        for name in C.LIGHTCRAFT_EXE_NAMES:
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return p
    return None


def render_lightcraft(executable: str, source: str, xmp_path: Optional[str], output_path: str,
                      color_space: str) -> None:
    """Render via `lightcraft-cli render` to a LOSSLESS intermediate.

    We render full-resolution sRGB PNG; the caller re-encodes deterministically
    with our own `save_output` (format, quality, max-long-edge, static sRGB
    ICC, no metadata). Never passes source XMP for writing.
    """
    cmd = [executable, "render", source, "-o", output_path]
    if xmp_path:
        cmd += ["--settings", xmp_path]
    cmd += ["--opt", f"colorSpace={color_space}"]
    env = os.environ.copy()
    env.update(C.LIGHTCRAFT_ENV_FLAGS)
    result = subprocess.run(cmd, capture_output=True, text=True, env=env,
                            timeout=C.LIGHTCRAFT_TIMEOUT_SEC)
    if result.returncode != 0 or not os.path.isfile(output_path):
        msg = (result.stderr or result.stdout or "").strip()[-1500:]
        raise RuntimeError(f"lightcraft-cli render failed (rc={result.returncode}): {msg}")


# --------------------------------------------------------------------------- #
# Output encoding (sRGB, static ICC, deterministic)
# --------------------------------------------------------------------------- #
def _srgb_icc() -> bytes:
    try:
        with open(C.SRGB_ICC_PATH, "rb") as fh:
            return fh.read()
    except OSError:
        return b""


def save_output(img: Image.Image, output_path: str, fmt: str, jpeg_quality: int,
                max_long_edge: Optional[int]) -> None:
    img = img.convert("RGB")
    if max_long_edge and max(img.size) > int(max_long_edge):
        w, h = img.size
        scale = int(max_long_edge) / max(w, h)
        new = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
        img = img.resize(new, Image.Resampling.LANCZOS)
    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)
    icc = _srgb_icc()
    if fmt == "jpeg":
        img.save(output_path, "JPEG", quality=int(jpeg_quality), optimize=True,
                 subsampling=0, icc_profile=icc or None)
    elif fmt == "tiff":
        img.save(output_path, "TIFF", compression="tiff_lzw", icc_profile=icc or None)
    elif fmt == "png":
        img.save(output_path, "PNG", optimize=True, icc_profile=icc or None)
    else:
        raise ValueError(f"unsupported format: {fmt!r}")


# --------------------------------------------------------------------------- #
# Public: render one image
# --------------------------------------------------------------------------- #
@dataclass
class RenderResult:
    log: Dict[str, Any]


def render_one(source: str, xmp_path: Optional[str], output_path: str,
               renderer: str, fmt: str, jpeg_quality: int, color_space: str,
               max_long_edge: Optional[int], lightcraft_cli: Optional[str],
               extra_unsupported: Optional[List[str]] = None) -> Dict[str, Any]:
    """Render one image; return a per-image log dict (never raises for content).

    Structural problems (missing source) are returned with status='error' and a
    clear `error`; the batch continues. `applied_fields`/`unsupported_fields`
    are always present. `renderer` names the backend actually used.
    """
    source_abs = os.path.abspath(source)
    out_abs = os.path.abspath(output_path)
    log: Dict[str, Any] = {
        "source": source_abs,
        "xmp": os.path.abspath(xmp_path) if xmp_path else None,
        "output": out_abs,
        "renderer": renderer,
        "status": "pending",
        "error": None,
        "applied_fields": [],
        "unsupported_fields": [],
        "known_non_rendering_fields": [],
        "edits": {},
        "notes": [],
    }

    if not os.path.isfile(source_abs):
        log["status"] = "error"
        log["error"] = f"source image not found: {source_abs}"
        return log

    # --- parse XMP -----------------------------------------------------------
    doc: Optional[xmp_apply.XmpDoc] = None
    if xmp_path:
        if not os.path.isfile(xmp_path):
            log["status"] = "error"
            log["error"] = f"XMP sidecar not found: {xmp_path}"
            return log
        doc = xmp_apply.parse_xmp(xmp_path)
        if doc.parse_error:
            log["status"] = "error"
            log["error"] = f"XMP parse error in {xmp_path}: {doc.parse_error}"
            return log
        log["edits"] = xmp_apply.summarize_edits(doc)
        log["known_non_rendering_fields"] = doc.known_non_rendering
    else:
        doc = xmp_apply.XmpDoc(path="")
        log["notes"].append("no matching XMP sidecar; rendering source with no edits")

    # backend actually used (lightcraft falls back to builtin on failure)
    backend_for_report = renderer
    applied, unsupported = xmp_apply.classify_for_backend(doc, backend_for_report)

    # --- render --------------------------------------------------------------
    renderer_used = renderer
    try:
        if renderer == C.RENDERER_LIGHTCRAFT:
            assert lightcraft_cli
            try:
                tmp_png = out_abs + ".lc-tmp.png"
                try:
                    render_lightcraft(lightcraft_cli, source_abs, xmp_path, tmp_png, color_space)
                    with Image.open(tmp_png) as _im:
                        _im.load()
                        _rgb = _im.convert("RGB").copy()
                finally:
                    try:
                        if os.path.isfile(tmp_png):
                            os.remove(tmp_png)
                    except OSError:
                        pass
                renderer_used = f"lightcraft-cli ({lightcraft_cli})"
                img = _rgb
            except Exception as exc:
                # honest fallback (same policy as photo-develop)
                log["notes"].append(f"lightcraft-cli failed; builtin fallback: {exc}")
                img = render_builtin(source_abs, doc.edits)
                renderer_used = "builtin (lightcraft-cli fallback)"
                applied, unsupported = xmp_apply.classify_for_backend(doc, C.RENDERER_BUILTIN)
        else:
            img = render_builtin(source_abs, doc.edits)
            renderer_used = "builtin (photo-render deterministic subset)"
            applied, unsupported = xmp_apply.classify_for_backend(doc, C.RENDERER_BUILTIN)
        if doc.edits.chroma_cleanup:
            img = Image.fromarray(_photo_develop_raw().clean_chroma(
                np.asarray(img.convert("RGB")), doc.edits.chroma_cleanup))
        save_output(img, out_abs, fmt, jpeg_quality, max_long_edge)
    except Exception as exc:  # clear error, keep batch going
        log["status"] = "error"
        log["error"] = f"{type(exc).__name__}: {exc}"
        log["renderer"] = renderer_used
        log["applied_fields"] = applied
        log["unsupported_fields"] = unsupported
        return log

    if extra_unsupported:
        unsupported = sorted(set(unsupported) | set(extra_unsupported))

    log["status"] = "ok"
    log["renderer"] = renderer_used
    log["applied_fields"] = applied
    log["unsupported_fields"] = unsupported
    # output verification
    if not os.path.isfile(out_abs) or os.path.getsize(out_abs) == 0:
        log["status"] = "error"
        log["error"] = f"renderer reported success but output missing/empty: {out_abs}"
    return log
