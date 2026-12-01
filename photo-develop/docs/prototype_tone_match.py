"""Reference prototype for the photo-develop tone engine (investigation only).

What it demonstrates
--------------------
1. Decode the Sony ARW with the camera white balance and with highlight
   reconstruction (`rawpy.HighlightMode.Blend`) instead of clipping.
2. Match the *tone* of the render to a reference with a monotone percentile
   mapping in log-linear luminance (the same shape Camera Raw calls a
   "custom tone curve").
3. Match chroma while preserving luminance (saturation, not brightness).
4. Optional local contrast and sharpening, deliberately bounded so they cannot
   crush shadows or halo.

IMPORTANT: the tone curve computed here goes from the *LibRaw no_auto_bright*
baseline to the reference, and that baseline is ~3 EV darker than the camera
JPEG. Applied naively inside Camera Raw this curve would be applied on top of
ACR's own baseline and would double-brighten. The shipped version must compute
the curve as a delta from a baseline calibrated to the target renderer (camera
JPEG proxy, LightCraft default, or a per-camera calibration), never from the
dark LibRaw decode. See docs/afinar-revelacao-investigacao.md, section 6.

Usage:
    python prototype_tone_match.py <source_dir> <preview_dir> [frame ...]
"""
from __future__ import annotations

import os
import sys

import cv2
import numpy as np
import rawpy

W, H = 1024, 683
PCTS = np.array([0.05, 0.2, 0.5, 1, 2, 5, 10, 20, 30, 40, 50,
                 60, 70, 80, 90, 95, 98, 99, 99.5, 99.8, 99.95])


def srgb2lin(x):
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def lin2srgb(x):
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def oklab(rgb):
    r, g, b = (srgb2lin(rgb[..., i]) for i in range(3))
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l, m, s = np.cbrt(l), np.cbrt(m), np.cbrt(s)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def lum(rgb):
    lin = srgb2lin(rgb)
    return 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]


def load_jpg(path):
    im = cv2.imread(path, cv2.IMREAD_COLOR)
    im = cv2.resize(im, (W, H), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(im, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0


def decode_raw(path, highlight_mode=rawpy.HighlightMode.Blend):
    with rawpy.imread(path) as raw:
        img = raw.postprocess(use_camera_wb=True, no_auto_bright=True,
                              output_bps=16, output_color=rawpy.ColorSpace.sRGB,
                              highlight_mode=highlight_mode)
    img = img.astype(np.float32) / 65535.0
    return cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)


def percentile_curve(src_lum, target_lum):
    """Monotone 256-point curve mapping the source tone to the target tone."""
    src_p = np.percentile(np.log10(np.clip(src_lum, 1e-5, 1.0)), PCTS)
    tgt_p = np.percentile(np.log10(np.clip(target_lum, 1e-5, 1.0)), PCTS)
    v = np.linspace(0.0, 1.0, 256)
    lv = np.interp(np.log10(np.clip(srgb2lin(v), 1e-5, 1.0)), src_p, tgt_p)
    return lin2srgb(10.0 ** lv).astype(np.float32)


def apply_curve(rgb, lut):
    idx = np.clip(rgb * 255.0, 0, 255).round().astype(np.uint8)
    return lut[idx]


def match_chroma(rgb, target_rgb, strength=1.0):
    """Saturation match that preserves luminance."""
    _, a1, b1 = oklab(rgb)
    _, a2, b2 = oklab(target_rgb)
    c1 = np.sqrt(a1 * a1 + b1 * b1)
    c2 = np.sqrt(a2 * a2 + b2 * b2)
    k = np.clip(np.median(c2) / max(np.median(c1), 1e-6), 0.7, 1.8)
    k = 1.0 + (k - 1.0) * strength
    lin = srgb2lin(rgb)
    y = lum(rgb)[..., None]
    return lin2srgb(np.clip(y + k * (lin - y), 0.0, 1.0)).astype(np.float32)


def local_detail(rgb, radius_frac=0.02, amount=0.2):
    """Bounded local contrast; never lets the gain fall below 0.6 (no crush)."""
    v = np.max(rgb, axis=2)
    base = cv2.GaussianBlur(v, (0, 0), max(3.0, radius_frac * W))
    v2 = np.clip(v + amount * (v - base), 0.0, 1.0)
    gain = np.clip(v2 / np.maximum(v, 1e-4), 0.6, 1.4)
    return np.clip(rgb * gain[..., None], 0, 1)


def sharpen(rgb, amount=0.4):
    blur = cv2.GaussianBlur(rgb, (0, 0), 1.0)
    return np.clip(rgb + amount * (rgb - blur), 0, 1)


def dE_oklab(ref, test):
    L1, a1, b1 = oklab(ref)
    L2, a2, b2 = oklab(test)
    d = np.sqrt((L1 - L2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2)
    return float(d.mean()), float(np.percentile(d, 95))


def develop(raw_path, reference_rgb):
    """Full reference-matched render; returns sRGB float image."""
    raw = decode_raw(raw_path)
    lut = percentile_curve(lum(raw), lum(reference_rgb))
    out = apply_curve(raw, lut)
    out = match_chroma(out, reference_rgb)
    out = local_detail(out)
    out = sharpen(out)
    return out


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    src, prev = sys.argv[1], sys.argv[2]
    frames = sys.argv[3:] or sorted(
        os.path.splitext(f)[0] for f in os.listdir(src) if f.upper().endswith(".ARW"))[:6]
    for stem in frames:
        cam = load_jpg(os.path.join(src, stem + ".JPG"))
        out = develop(os.path.join(src, stem + ".ARW"), cam)
        cur_path = os.path.join(prev, stem + ".jpg")
        cur = load_jpg(cur_path) if os.path.isfile(cur_path) else None
        raw = decode_raw(os.path.join(src, stem + ".ARW"))
        line = f"{stem}: raw={dE_oklab(cam, raw)[0]:.4f} prototype={dE_oklab(cam, out)[0]:.4f}"
        if cur is not None:
            line += f" current={dE_oklab(cam, cur)[0]:.4f}"
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
