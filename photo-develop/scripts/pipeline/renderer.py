"""One renderer for previews and identity baselines.

Why this module exists
----------------------
The old preview applied *only* Exposure2012 with Pillow's brightness filter, on
top of a LibRaw decode that sits ~2-3 stops below what Lightroom shows. So the
preview never represented the sidecar, and any curve written into the XMP could
not be validated against anything.

Here the preview IS the sidecar applied by the same renderer that produces the
export:

* ``lightcraft`` - the real renderer, CPU path, GPU forced off. Also used to
  measure the identity baseline, which is what makes the tone curve correct
  instead of double-applied.
* ``builtin``    - a deterministic local applier that mirrors photo-render's
  documented order (exposure in linear light -> contrast -> tone regions ->
  curve -> saturation/vibrance). It is deliberately the same maths so that a
  machine without LightCraft still gets preview == export.

The identity baseline is the key idea: every renderer has its own base look.
We render (or decode) the frame with *neutral* settings once, measure its tone,
and then compute a small residual curve towards the target. That residual is
what goes in the XMP, so applying it can never double-brighten.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from typing import Any, Dict, Optional, Tuple

import numpy as np

try:
    import cv2
except Exception:  # pragma: no cover
    cv2 = None  # type: ignore

from . import tone
from .raw import clean_chroma, decode_image

XMP_NS = ('xmlns:x="adobe:ns:meta/" '
          'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
          'xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"')

LIGHTCRAFT_ENV = "LIGHTCRAFT_CLI"
LIGHTCRAFT_EXE_NAMES = ("lightcraft-cli.exe", "lightcraft-cli")
LIGHTCRAFT_SEARCH_DIRS = (
    r"C:\Program Files\LightCraft",
    r"C:\Program Files (x86)\LightCraft",
    os.path.join(os.path.expanduser("~"), ".config", "lightcraft"),
    os.path.join(os.path.expanduser("~"), "AppData", "Local", "LightCraft"),
)
LIGHTCRAFT_ENV_FLAGS = {"LIGHTCRAFT_GPU": "0", "LIGHTCRAFT_NO_PREFS": "1"}

# A neutral sidecar: every slider at identity, camera WB, linear curve.
IDENTITY_ATTRIBUTES: Dict[str, Any] = {
    "ProcessVersion": "11.0", "WhiteBalance": "As Shot", "Exposure2012": "0",
    "Contrast2012": "0", "Highlights2012": "0", "Shadows2012": "0",
    "Whites2012": "0", "Blacks2012": "0", "Saturation": "0", "Vibrance": "0",
    "ToneCurveName2012": "Linear",
}


def find_lightcraft_cli(explicit: Optional[str] = None) -> Optional[str]:
    """Locate the LightCraft CLI. No network, no registry, deterministic order."""
    if explicit:
        path = os.path.abspath(str(explicit))
        return path if os.path.isfile(path) else None
    env = os.environ.get(LIGHTCRAFT_ENV)
    if env:
        path = os.path.abspath(env)
        if os.path.isfile(path):
            return path
    for name in LIGHTCRAFT_EXE_NAMES:
        found = shutil.which(name)
        if found:
            return found
    for directory in LIGHTCRAFT_SEARCH_DIRS:
        for name in LIGHTCRAFT_EXE_NAMES:
            path = os.path.join(directory, name)
            if os.path.isfile(path):
                return path
    return None


def _xmp_bytes(attributes: Dict[str, Any], curve_points=None) -> bytes:
    attrs = " ".join(f'crs:{k}="{v}"' for k, v in attributes.items())
    curve = ""
    if curve_points:
        items = "".join(f"<rdf:li>{x:.0f}, {y:.5f}</rdf:li>" for x, y in curve_points)
        curve = f"<crs:ToneCurvePV2012><rdf:Seq>{items}</rdf:Seq></crs:ToneCurvePV2012>"
    return (f'<x:xmpmeta {XMP_NS}><rdf:RDF><rdf:Description rdf:about="" {attrs}>'
            f"{curve}</rdf:Description></rdf:RDF></x:xmpmeta>").encode("utf-8")


def identity_attributes(wb: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Neutral sidecar; ``wb`` is an absolute Custom white balance (Kelvin + Tint)."""
    attrs = dict(IDENTITY_ATTRIBUTES)
    temp = int((wb or {}).get("Temperature") or 0)
    if temp > 0:
        attrs["WhiteBalance"] = "Custom"
        attrs["Temperature"] = temp
        attrs["Tint"] = int((wb or {}).get("Tint") or 0)
    return attrs


# --------------------------------------------------------------------------- #
# LightCraft
# --------------------------------------------------------------------------- #
def lightcraft_render(executable: str, raw_path: str, xmp_path: Optional[str],
                      dest: str, size: Optional[int] = None,
                      quality: int = 95, color_space: str = "sRGB",
                      attempts: int = 2) -> None:
    cmd = [executable, "render", raw_path, "-o", dest]
    if xmp_path:
        cmd += ["--settings", xmp_path]
    cmd += ["--opt", f"colorSpace={color_space}"]
    if size:
        cmd += ["--size", str(int(size))]
    if dest.lower().endswith((".jpg", ".jpeg")):
        cmd += ["--quality", str(int(quality))]
    env = os.environ.copy()
    env.update(LIGHTCRAFT_ENV_FLAGS)
    last = ""
    for attempt in range(max(1, attempts)):
        result = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
        if result.returncode == 0 and os.path.isfile(dest) and os.path.getsize(dest) > 0:
            return
        last = (result.stderr or result.stdout or "").strip()[-800:]
        time.sleep(0.3 * (attempt + 1))
    raise RuntimeError(f"lightcraft-cli render failed: {last}")


def _read_rgb(path: str, attempts: int = 4) -> np.ndarray:
    """Read a rendered image, retrying briefly: the CLI may still release the handle."""
    if cv2 is None:
        raise RuntimeError("OpenCV is required to read rendered images")
    last = None
    for attempt in range(attempts):
        img = cv2.imread(path, cv2.IMREAD_COLOR) if os.path.isfile(path) else None
        if img is not None:
            return cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        last = img
        time.sleep(0.15 * (attempt + 1))
    raise RuntimeError(f"cannot read rendered image: {path}")


# --------------------------------------------------------------------------- #
# Builtin applier (mirrors photo-render's documented order)
# --------------------------------------------------------------------------- #
def _smoothstep(a: float, b: float, x: np.ndarray) -> np.ndarray:
    if a == b:
        return np.where(x >= b, 1.0, 0.0)
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _curve_lut(points, n: int = 256) -> np.ndarray:
    if not points:
        return np.linspace(0.0, 1.0, n)
    pts = sorted(points)
    xs = np.array([p[0] for p in pts], dtype=np.float64) / 255.0
    ys = np.clip(np.array([p[1] for p in pts], dtype=np.float64) / 255.0, 0.0, 1.0)
    if xs[0] > 0.0:
        xs = np.concatenate([[0.0], xs]); ys = np.concatenate([[ys[0]], ys])
    if xs[-1] < 1.0:
        xs = np.concatenate([xs, [1.0]]); ys = np.concatenate([ys, [ys[-1]]])
    return np.interp(np.linspace(0.0, 1.0, n), xs, ys)


def apply_edits(rgb: np.ndarray, edits: Dict[str, Any]) -> np.ndarray:
    """Apply the sidecar subset we write, in photo-render's documented order."""
    arr = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)

    exposure = float(edits.get("Exposure2012") or 0.0)
    if exposure:
        lin = tone.srgb_to_linear(arr) * (2.0 ** exposure)
        arr = np.clip(tone.linear_to_srgb(lin), 0.0, 1.0)

    contrast = float(edits.get("Contrast2012") or 0.0)
    if contrast:
        arr = np.clip((arr - 0.5) * (1.0 + contrast / 100.0) + 0.5, 0.0, 1.0)

    h = float(edits.get("Highlights2012") or 0.0) / 100.0
    s = float(edits.get("Shadows2012") or 0.0) / 100.0
    w = float(edits.get("Whites2012") or 0.0) / 100.0
    b = float(edits.get("Blacks2012") or 0.0) / 100.0
    if h:
        arr = arr + h * _smoothstep(0.5, 1.0, arr) * (1.0 - arr) * 0.5
    if s:
        arr = arr + s * _smoothstep(0.5, 0.0, arr) * arr * 0.5
    if w:
        arr = arr + w * _smoothstep(0.5, 1.0, arr) * (1.0 - arr)
    if b:
        arr = arr + b * _smoothstep(0.5, 0.0, arr) * arr
    arr = np.clip(arr, 0.0, 1.0)

    curve = edits.get("ToneCurvePV2012")
    if curve:
        lut = _curve_lut(curve)
        grid = np.linspace(0.0, 1.0, 256)
        arr = np.stack([np.interp(arr[..., i], grid, lut) for i in range(3)], axis=-1)
        arr = np.clip(arr, 0.0, 1.0)

    saturation = float(edits.get("Saturation") or 0.0)
    vibrance = float(edits.get("Vibrance") or 0.0)
    if saturation or vibrance:
        luma = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2])[..., None]
        if saturation:
            arr = np.clip(luma + (arr - luma) * (1.0 + saturation / 100.0), 0.0, 1.0)
        if vibrance:
            cur_sat = np.clip(np.max(arr, axis=-1, keepdims=True) - np.min(arr, axis=-1, keepdims=True), 0.0, 1.0)
            arr = np.clip(luma + (arr - luma) * (1.0 + vibrance / 100.0 * (1.0 - cur_sat)), 0.0, 1.0)
    return np.clip(arr, 0.0, 1.0)


# --------------------------------------------------------------------------- #
# Public: identity baseline + final preview
# --------------------------------------------------------------------------- #
def identity_baseline(raw_path: str, width: int, lightcraft: Optional[str],
                      work_dir: Optional[str] = None,
                      wb_trim: Optional[Dict[str, Any]] = None,
                      decoded: Optional[np.ndarray] = None,
                      target_shape: Optional[Tuple[int, int]] = None) -> Tuple[np.ndarray, str]:
    """Render the frame with neutral settings; return (rgb float, method).

    ``decoded`` lets the caller pass an already-decoded proxy so the builtin
    path does not decode the same RAW twice. ``target_shape`` (h, w) forces the
    returned image to the measurement proxy's shape, whatever the source
    orientation is (LightCraft's --size is a long edge).
    """
    if lightcraft:
        tmp_dir = work_dir or tempfile.mkdtemp(prefix="pd-identity-")
        os.makedirs(tmp_dir, exist_ok=True)
        xmp_path = os.path.join(tmp_dir, "identity.xmp")
        png_path = os.path.join(tmp_dir, "identity.png")
        with open(xmp_path, "wb") as fh:
            fh.write(_xmp_bytes(identity_attributes(wb_trim)))
        try:
            size = max(target_shape) if target_shape else width
            lightcraft_render(lightcraft, raw_path, xmp_path, png_path, size=size)
            rgb = _read_rgb(png_path)
            return _fit(rgb, target_shape), f"lightcraft identity ({os.path.basename(lightcraft)})"
        except Exception as exc:
            # honest fallback: measure the decode baseline instead
            if decoded is None:
                decoded = decode_image(raw_path, width=width).astype(np.float32) / 255.0
            return _fit(decoded, target_shape), f"builtin identity (lightcraft failed: {exc})"
        finally:
            for path in (xmp_path, png_path):
                try:
                    os.remove(path)
                except OSError:
                    pass
    if decoded is not None:
        return _fit(decoded, target_shape), "builtin identity (LibRaw decode)"
    rgb = decode_image(raw_path, width=width).astype(np.float32) / 255.0
    return _fit(rgb, target_shape), "builtin identity (LibRaw decode)"


def render_preview(raw_path: str, dest: str, settings: Dict[str, Any],
                   size: int, lightcraft: Optional[str]) -> Tuple[str, Optional[str]]:
    """Render the sidecar to `dest`; return (renderer actually used, error or None)."""
    error: Optional[str] = None
    cleanup = float(settings.get("ChromaCleanup") or 0)
    if lightcraft:
        settings_path = dest + ".settings.xmp"
        try:
            tmp = dest + ".lc-tmp.png"
            with open(settings_path, "wb") as fh:
                camera_raw = {key: value for key, value in settings.items() if key != "ChromaCleanup"}
                fh.write(_xmp_bytes(camera_raw, settings.get("ToneCurvePV2012")))
            lightcraft_render(lightcraft, raw_path, settings_path, tmp, size=None if cleanup else size)
            rgb = _read_rgb(tmp)
            if cleanup:
                rgb = clean_chroma(np.rint(rgb * 255).astype(np.uint8), cleanup).astype(np.float32) / 255
            _save_jpeg(rgb, dest, size)
            return f"lightcraft-cli ({os.path.basename(lightcraft)})", None
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            for path in (dest + ".lc-tmp.png", settings_path):
                try:
                    os.remove(path)
                except OSError:
                    pass
    rgb = decode_image(raw_path, width=size).astype(np.float32) / 255.0
    out = apply_edits(rgb, settings)
    if cleanup:
        out = clean_chroma(np.rint(out * 255).astype(np.uint8), cleanup).astype(np.float32) / 255
    _save_jpeg(out, dest, size)
    return "builtin (LibRaw decode + documented XMP subset)", error


def _fit(rgb: np.ndarray, target_shape: Optional[Tuple[int, int]]) -> np.ndarray:
    if cv2 is None or not target_shape:
        return rgb
    h, w = target_shape
    if rgb.shape[:2] == (h, w):
        return rgb
    return cv2.resize(rgb, (w, h), interpolation=cv2.INTER_AREA)


def _save_jpeg(rgb: np.ndarray, dest: str, max_edge: int) -> None:
    from PIL import Image
    arr = (np.clip(rgb, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    img = Image.fromarray(arr, "RGB")
    if max(img.size) > max_edge:
        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    img.save(dest, "JPEG", quality=88, optimize=True)
