"""Configuration for the local photo-develop pipeline.

This skill consumes the output of the ``photo-cull`` skill (its ``scores.json``
and ``metadata.json``) and, for the surviving photos, analyzes the RAW (``.arw``)
files to suggest develop parameters (exposure, white balance, highlights,
shadows, contrast, saturation, noise reduction, sharpening) plus composition
suggestions (horizon, subject position, crop). It writes:

  * an editable XMP sidecar per photo (Lightroom Classic compatible),
  * before/after preview JPEGs,
  * an interactive HTML report,
  * JSON results (scores.json / metadata.json).

The pipeline is DETERMINISTIC: the same inputs always produce the same outputs.
No LLM inference happens at runtime. All processing is local. The original ARW
files are never modified and existing edits are never overwritten (the sidecar
is only written when it does not already exist, unless ``--force`` is passed).
"""
from __future__ import annotations

import os

# --- Paths ------------------------------------------------------------------
# The pipeline is portable: the source / output paths are set by run_pipeline.py
# from the CLI. The FocalNet model is bundled next to this package.
SOURCE_DIR = None
OUTPUT_DIR = None
PREVIEW_DIR = None
REPORT_PATH = None
METADATA_PATH = None
SCORES_PATH = None
CULL_SCORES_PATH = None   # path to photo-cull scores.json
CULL_METADATA_PATH = None  # path to photo-cull metadata.json

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # scripts/
MODEL_DIR = os.path.join(HERE, "models")
FOCALNET_MODEL = os.path.join(MODEL_DIR, "focalnet.onnx")

# --- Photo-cull reuse --------------------------------------------------------
# The photo-cull skill lives in the same skills tree. We import its FaceAnalyzer
# (and reuse its face data from scores.json) to avoid re-detecting faces.
PHOTO_CULL_SCRIPTS = os.path.join(
    os.path.dirname(HERE), "photo-cull", "scripts"
)

JPEG_EXT = ".jpg"
RAW_EXT = ".arw"

# --- Analysis resolution ------------------------------------------------------
# The RAW is decoded at full resolution for the sidecar math, but heavy pixel
# metrics run on a downscaled copy for speed (same as photo-cull).
ANALYSIS_WIDTH = 1600
THUMB_WIDTH = 420       # thumbnail width for the HTML report
PREVIEW_WIDTH = 1200    # preview JPEG width for before/after

# --- FocalNet (content-aware crop) -------------------------------------------
FOCALNET_INPUT_SIZE = 256   # model expects 256x256 (letterboxed)
FOCALNET_MEAN = (0.485, 0.456, 0.406)
FOCALNET_STD = (0.229, 0.224, 0.225)
FOCALNET_SHA256 = "87becceb269a2973c359df789783be49a9f840f47170a015d3776d7c4145a2ce"

# --- Exposure -----------------------------------------------------------------
# Target mean luminance (0..255) for the developed image. The exposure
# adjustment nudges the image toward this target.
MEAN_LUM_TARGET = 120.0
MEAN_LUM_TOL = 15.0          # within this of target -> no exposure change
MAX_EXPOSURE_ADJ = 1.0       # max |exposure| adjustment in stops (conservative)

# --- White balance ------------------------------------------------------------
WB_NEUTRAL_TOL = 0.12       # gray-world gain deviation below this -> no WB change
MAX_TEMPERATURE_DELTA = 2000  # max WB temp change (K) from camera WB, conservative
MAX_TINT_DELTA = 60        # max WB tint change, conservative

# --- Highlights / Shadows ------------------------------------------------------
# Fraction of clipped pixels (0..1) on the downscaled grayscale image.
HL_CLIP_THRESHOLD = 0.03     # above this -> suggest lowering highlights
SH_CLIP_THRESHOLD = 0.03     # above this -> suggest raising shadows
MAX_HL_ADJ = 100             # max |highlights| adjustment
MAX_SH_ADJ = 100             # max |shadows| adjustment

# --- Contrast / Saturation -----------------------------------------------------
MAX_CONTRAST_ADJ = 60
MAX_SATURATION_ADJ = 40
MAX_VIBRANCE_ADJ = 30

# --- Noise reduction / Sharpening ---------------------------------------------
MAX_LUMA_NR = 80
MAX_CHROMA_NR = 80
MAX_SHARPNESS = 60

# --- Composition ----------------------------------------------------------------
# Horizon detection.
HORIZON_MIN_LEN_RATIO = 0.25   # min line length (fraction of width) to consider
HORIZON_MAX_ANGLE = 15.0       # max tilt (deg) we will suggest correcting
# Subject / crop.
CROP_ASPECT_RATIOS = ["original", "16:9", "3:2", "1:1", "4:5"]
MIN_CROP_KEEP_FRAC = 0.60      # a crop must keep at least this fraction of area

# --- Visual consistency ----------------------------------------------------------
# Photos shot under similar lighting are grouped so their adjustments stay
# consistent. Grouping keys (combined):
CONSISTENCY_ISO_BUCKETS = 16   # ISO buckets (coarse)
CONSISTENCY_TIME_BUCKETS = 8   # time-of-day buckets (coarse)
CONSISTENCY_SCENE_BUCKETS = 1  # (reserved)

# --- Tone engine -----------------------------------------------------------------
# Bumped whenever the decision maths changes: invalidates .state.json entries so
# an incremental run recomputes instead of silently mixing two engines.
ENGINE_VERSION = 15

# Resolution used for measurement and for the identity baseline render. Small on
# purpose: tone percentiles are stable at 1024 px and a LightCraft identity render
# at this size costs ~1 s instead of ~4 s.
ANALYSIS_WIDTH = 1024
IDENTITY_WIDTH = 1024
# Final preview long edge.
PREVIEW_LONG_EDGE = 1600

# Curve strength: 1.0 = full match to the target tone. Lower it to keep more of
# the renderer's own look; the profile can carry a different value.
CURVE_STRENGTH = 1.0
# Scene consistency blend (0 = no grouping, 1 = every frame identical).
# Used for the tone curve inside a lighting setup (see pipeline/session.py).
SCENE_GROUP_WEIGHT = 0.60
# Share of the exposure difference removed inside a lighting setup (1 = the
# whole setup renders one brightness for one light, like a synced edit).
SCENE_EXPOSURE_SYNC = 1.0
# Exposure is synced on the "key": this percentile of linear luminance, i.e. the
# lit stage or subject, so a wide frame with a dark audience is not brightened
# less than a tight frame of the same light.
KEY_PERCENTILE = 85
# Floor for the key brightness of a lighting setup (sRGB-encoded, 0..1). A setup
# whose key renders darker is lifted as a whole.
KEY_FLOOR_SRGB = 0.66
MAX_KEY_CORRECTION_EV = 1.5

# --- Tonal recovery -------------------------------------------------------------
# Fraction of very dark pixels (sRGB < 0.10) above which Shadows is opened.
SHADOW_AREA_MIN = 0.10
MAX_SHADOW_RECOVERY = 50
# Fraction of clipped pixels above which Highlights is pulled back.
HIGHLIGHT_AREA_MIN = 0.01
MAX_HIGHLIGHT_RECOVERY = 60

# Sensor headroom below which highlight recovery is not worth a slider move.
SENSOR_CLIP_NOTE_THRESHOLD = 0.0005

# One correction pass is applied when the rendered preview drifts more than this
# from the target (OKLab L, 0..1). Measured on the render itself, not on an estimate.
REFINE_THRESHOLD = 0.02

# --- Adaptive detail --------------------------------------------------------------
# Sharpness / noise reduction are derived from measured noise, not fixed numbers.
SHARPNESS_RANGE = (20, 55)
LUMINANCE_NR_MAX = 40
COLOR_NR_RANGE = (15, 60)
