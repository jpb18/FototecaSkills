"""Constants for the photo-export skill.

photo-export is a thin, local, CPU-only, deterministic, NON-DESTRUCTIVE
orchestrator. It does NOT reimplement any rendering / culling / develop logic;
it chains the sibling skills in order by invoking their exact documented CLIs:

    photo-cull    -> <WORK>/pre-cull-report   (scores.json + metadata.json + thumbs)
    photo-develop -> <WORK>/photo-ai          (+ <WORK>/photo-ai/xmp/<stem>.xmp)
    photo-compose -> <WORK>/photo-compose    (geometry merged with develop XMP)
    photo-render  -> <WORK>/photo-render      (rendered/ + summary.json + report.html)

then COPIES the finished rendered images into <parent>/Export (originals
read-only; nothing else written into <parent>; all intermediates under <WORK>).

No network. No style learning. No retouching. No source / source-XMP mutation.
"""
from __future__ import annotations

SCHEMA_VERSION = 1
TOOL_NAME = "photo-export"

# Sibling skill directory names (must exist next to this skill; or set
# OPENCODE_SKILLS_DIR to the skills root). Never modified.
PHOTO_CULL_DIR = "photo-cull"
PHOTO_DEVELOP_DIR = "photo-develop"
PHOTO_COMPOSE_DIR = "photo-compose"
PHOTO_RENDER_DIR = "photo-render"

# Sibling script relative location.
RUN_PIPELINE_REL = "scripts/run_pipeline.py"

# Env override for the skills root (directory that contains the sibling dirs).
SKILLS_ROOT_ENV = "OPENCODE_SKILLS_DIR"

# Stage output directory names inside <WORK>.
PRE_CULL_DIRNAME = "pre-cull-report"
PHOTO_AI_DIRNAME = "photo-ai"
XMP_DIRNAME = "xmp"                      # <WORK>/photo-ai/xmp
PHOTO_RENDER_DIRNAME = "photo-render"
RENDERED_DIRNAME = "rendered"            # <WORK>/photo-render/rendered
RENDERED_XMP_DIRNAME = "rendered-xmp"    # <WORK>/photo-render/rendered-xmp
SUMMARY_FILENAME = "summary.json"
REPORT_FILENAME = "report.html"
SCORES_FILENAME = "scores.json"
METADATA_FILENAME = "metadata.json"
STATE_FILENAME = ".state.json"

# Export.
EXPORT_DIRNAME = "Export"                # exact name; created inside <parent>
EXPORT_SUMMARY_FILENAME = "export-summary.json"
RENDER_SUMMARY_OUTNAME = "summary.json"          # copied render summary
REPORT_OUTNAME = "report.html"                   # copied render report
DEFAULT_WORK_SUFFIX = ".photo-export-work"       # sibling of <parent>; never inside <parent>

# Output image extensions photo-render can produce (jpeg/tiff/png).
RENDERED_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff")
# Formats passed through to photo-render (its own choices; never invented).
SUPPORTED_FORMATS = ("jpeg", "tiff", "png")
DEFAULT_FORMAT = "jpeg"
DEFAULT_JPEG_QUALITY = 92
MIN_JPEG_QUALITY = 1
MAX_JPEG_QUALITY = 100
COLOR_SPACE_SRGB = "sRGB"
SUPPORTED_RENDERERS = ("auto", "builtin", "lightcraft")
DEFAULT_RENDERER = "auto"

# Read-only neutral style profile shipped with THIS skill; passed to photo-develop
# as its documented `--profile`. It is never written; it has zero learned
# adjustments; it prevents photo-develop from auto-creating a style-profile.json.
NEUTRAL_PROFILE_REL = "assets/neutral-profile.json"

# CPU-only environment (mirror siblings); no GPU; no network.
CPU_ENV = {
    "CUDA_VISIBLE_DEVICES": "-1",
    "ORT_DISABLE_GPU": "-1",
    "OPENCV_OPENCL_RUNTIME": "-1",
    "OMP_NUM_THREADS": "1",
    "LIGHTCRAFT_GPU": "0",
    "LIGHTCRAFT_NO_PREFS": "1",
}

# No-secrets note for manifests.
NO_SECRETS_NOTE = "No secrets/credentials are recorded; only local filesystem paths + parameters."

# Honesty strings reused in manifest.
HONESTY = (
    "Local CPU-only deterministic NON-DESTRUCTIVE export. Originals read-only; "
    "no source/XMP mutation; no network; no style learning; no retouching; "
    "applies ONLY already-present XMP via photo-render; unsupported XMP fields "
    "are reported, never silently dropped; no Adobe Lightroom/Capture One/"
    "Aftershoot pixel parity. sample mode is NOT a full-pipeline claim."
)
