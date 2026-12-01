"""Configuration for the local photo-render pipeline.

photo-render is the third stage of the minimal local pipeline::

    photo-cull  ->  photo-develop  ->  photo-render

It reads source RAW (e.g. Sony ``.ARW``) or supported images plus *matching
non-destructive ``*.xmp`` sidecars*, applies ONLY already-present edits
(exposure / white balance / contrast / highlights / shadows / whites / blacks /
saturation / vibrance / tone curve / crop / rotate / straighten, with
process-version awareness), and writes finished images to ``<output>/rendered``.

Everything is local, CPU-only, deterministic, and NON-DESTRUCTIVE:

* source RAW/JPEG/PNG/TIFF bytes are only ever read, never written;
* source ``*.xmp`` sidecars are only ever read, never overwritten;
* outputs (rendered images, per-image logs, summary.json, report.html, optional
  rendered-xmp copies) are written ONLY under ``--output``;
* no style profiles are created/updated and no learned styles are applied
  (that is ``photo-style-edit``, intentionally not part of this skill);
* no retouching;
* no network access.

Renderer backends (``--renderer``):

* ``builtin``   - photo-render's own smallest honest renderer subset (default
                  when LightCraft is absent; see render.py for exact semantics).
* ``lightcraft``- reuse LightCraft CLI (``lightcraft-cli render``) for pixels;
                  LightCraft applies its own supported subset of the XMP.
* ``auto``      - use LightCraft CLI when discoverable, else ``builtin``.
* A renderer may not claim Adobe Lightroom / Capture One / Aftershoot pixel
  parity, and unsupported XMP fields are always reported, never silently
  ignored.

``photo-render`` deliberately does NOT reuse photo-develop's ``style-profile``
preferences: only edits already recorded in a matching XMP sidecar are applied.
"""
from __future__ import annotations

import os

# --- Reuse conventions from sibling skills -----------------------------------
# photo-develop / photo-cull live next to this skill in the skills tree. We
# reuse photo-develop's raw.py, cull_input.py and config values when present
# (loaded by file path to avoid a `pipeline` package-name clash).
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))          # scripts/
SKILL_DIR = os.path.dirname(HERE)                                           # photo-render/
SKILLS_ROOT = os.path.dirname(SKILL_DIR)                                    # skills/
PHOTO_DEVELOP_SCRIPTS = os.path.join(SKILLS_ROOT, "photo-develop", "scripts")
PHOTO_CULL_SCRIPTS = os.path.join(SKILLS_ROOT, "photo-cull", "scripts")

# --- Source conventions (mirror photo-cull / photo-develop) -------------------
JPEG_EXT = ".jpg"            # photo-develop convention
RAW_EXT = ".arw"             # photo-develop convention (Sony ARW primary)

# RAW container extensions accepted as source (best-effort; rawpy/LibRaw decides
# actual decodability). Case-insensitive matching.
RAW_EXTS = (
    ".arw", ".dng", ".cr2", ".cr3", ".nef", ".nrw", ".raf", ".orf", ".rw2",
    ".srw", ".pef", ".srf", ".rwl", ".3fr", ".fff", ".iiq", ".mrw", ".x3f",
    ".raw", ".sr2", ".kdc", ".dcr", ".erf", ".mef", ".mos",
)
JPEG_EXTS = (".jpg", ".jpeg")
IMAGE_EXTS = (".png", ".tif", ".tiff", ".bmp", ".gif", ".webp")   # supported images
SOURCE_EXTS = RAW_EXTS + JPEG_EXTS + IMAGE_EXTS
SIDECAR_EXTS = (".xmp",)

# Never scan into these directories (bounded scans; also protects originals and
# our own outputs from re-ingestion). Mirrors AGENTS.md search discipline.
SCAN_EXCLUDE_DIRS = frozenset({
    "node_modules", ".git", "dist", "build", ".next", "target", "vendor",
    ".venv", "__pycache__", ".vs", "rendered", "rendered-xmp", "logs",
    "photo-ai", "pre-cull-report", "out", ".lcm",
})
MAX_SCAN_DEPTH = 24                 # bound recursive scans
MAX_SCAN_FILES = 100_000            # bound total files considered

# XMP sidecar location, in preference order (see xmp_apply.discover_xmp).
XMP_DIRNAME = "xmp"
PHOTO_AI_DIRNAME = "photo-ai"       # photo-develop output folder convention
XMP_OUTPUT_COPIES_DIRNAME = "rendered-xmp"

# --- Outputs ------------------------------------------------------------------
RENDERED_DIRNAME = "rendered"
LOGS_DIRNAME = "logs"
SUMMARY_FILENAME = "summary.json"
REPORT_FILENAME = "report.html"
SCHEMA_VERSION = 1

DEFAULT_FORMAT = "jpeg"
SUPPORTED_FORMATS = ("jpeg", "tiff", "png")
FORMAT_EXT = {"jpeg": ".jpg", "tiff": ".tif", "png": ".png"}
DEFAULT_JPEG_QUALITY = 92           # task requirement
MIN_JPEG_QUALITY = 1
MAX_JPEG_QUALITY = 100
COLOR_SPACE_SRGB = "sRGB"           # only supported output color space
SUPPORTED_COLOR_SPACES = ("sRGB",)

# sRGB ICC profile bundled with the skill (static bytes -> deterministic output).
SRGB_ICC_PATH = os.path.join(SKILL_DIR, "assets", "sRGB.icc")

# --- Renderer selection -------------------------------------------------------
RENDERER_AUTO = "auto"
RENDERER_BUILTIN = "builtin"
RENDERER_LIGHTCRAFT = "lightcraft"
SUPPORTED_RENDERERS = (RENDERER_AUTO, RENDERER_BUILTIN, RENDERER_LIGHTCRAFT)
LIGHTCRAFT_ENV = "LIGHTCRAFT_CLI"   # optional explicit executable override
LIGHTCRAFT_EXE_NAMES = ("lightcraft-cli.exe", "lightcraft-cli")
# Standard local install locations checked when the exe is not on PATH.
LIGHTCRAFT_SEARCH_DIRS = (
    r"C:\Program Files\LightCraft",
    r"C:\Program Files (x86)\LightCraft",
    os.path.join(os.path.expanduser("~"), ".config", "lightcraft"),
    os.path.join(os.path.expanduser("~"), "AppData", "Local", "LightCraft"),
)
# photo-develop reuses these flags for LightCraft; we set them too.
LIGHTCRAFT_ENV_FLAGS = {"LIGHTCRAFT_GPU": "0", "LIGHTCRAFT_NO_PREFS": "1"}
LIGHTCRAFT_TIMEOUT_SEC = 300

# --- CPU guarantee (mirror photo-develop): disable GPU before importing --------
CPU_ENV = {
    "CUDA_VISIBLE_DEVICES": "-1",
    "ORT_DISABLE_GPU": "-1",
    "OPENCV_OPENCL_RUNTIME": "-1",
    "OMP_NUM_THREADS": "1",
}

# --- XMP namespaces -----------------------------------------------------------
XMP_NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "xmp": "http://ns.adobe.com/xap/1.0/",
    "crs": "http://ns.adobe.com/camera-raw-settings/1.0/",
    "tiff": "http://ns.adobe.com/tiff/1.0/",
    "exif": "http://ns.adobe.com/exif/1.0/",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/",
    "xmpMM": "http://ns.adobe.com/xap/1.0/mm/",
    "stEvt": "http://ns.adobe.com/xap/1.0/sType/ResourceEvent#",
    "dc": "http://purl.org/dc/elements/1.1/",
    "lr": "http://ns.adobe.com/lightroom/1.0/",
    "fototeca": "urn:fototeca:finishing:1.0",
}
CRS_NS = XMP_NS["crs"]
TIFF_NS = XMP_NS["tiff"]
RDF_NS = XMP_NS["rdf"]

PROCESS_VERSION_2012 = "11.0"       # Adobe "Process Version 2012"
PROCESS_VERSION_2012_PREFIX = "11"

# --- XMP fields this renderer APPLIES (honest support matrix) -----------------
# Canonical qualified names. Anything present in a source XMP that is not in the
# active support set (and not KNOWN_NON_RENDERING) is reported unsupported.
CRS = "crs"

# Applied by BOTH backends (my parser extracts these; the renderer applies them):
CORE_SUPPORTED = (
    # light
    "crs:Exposure2012", "crs:Exposure",                       # process-version aware
    "crs:Contrast2012", "crs:Contrast",
    "crs:Highlights2012", "crs:Shadows2012", "crs:Whites2012", "crs:Blacks2012",
    "crs:Shadows",                                            # legacy process version
    # white balance
    "crs:WhiteBalance", "crs:Temperature", "crs:Tint",
    # saturation / vibrance
    "crs:Saturation", "crs:Vibrance",
    # tone curve (PV2012 + legacy); applied only if points present (linear = no-op)
    "crs:ToneCurveName2012", "crs:ToneCurveName",
    "crs:ToneCurvePV2012", "crs:ToneCurvePV2012Red",
    "crs:ToneCurvePV2012Green", "crs:ToneCurvePV2012Blue",
    "crs:ToneCurve", "crs:ToneCurveRed", "crs:ToneCurveGreen", "crs:ToneCurveBlue",
    # geometry: crop / rotate / straighten
    "crs:HasCrop", "crs:CropTop", "crs:CropLeft", "crs:CropBottom", "crs:CropRight",
    "crs:CropAngle",
    "crs:Orientation", "tiff:Orientation",
    # process version awareness
    "crs:ProcessVersion",
)
# Read + applied in BOTH modes trivially when value is a no-op default.
# (As Shot WB + zero numeric fields are applied as identity.)

# Extra fields the LightCraft backend additionally applies when using it
# (empirically verified against lightcraft-cli render on this machine; still NOT
# Adobe pixel parity). In `builtin` mode these are honestly reported unsupported.
LIGHTCRAFT_EXTRA_SUPPORTED = (
    "crs:Clarity2012", "crs:Texture", "crs:Sharpness",
    "crs:LuminanceSmoothing", "crs:ColorNoiseReduction",
)

# Fields that are present in XMP but are NOT rendering instructions; not counted
# as applied nor unsupported (still never silently dropped: echoed in logs).
KNOWN_NON_RENDERING = frozenset({
    "crs:AlreadyApplied", "crs:HasSettings",
    "xmp:Rating", "xmp:Label", "xmp:CreatorTool", "xmp:ModifyDate",
    "xmp:CreateDate", "xmp:MetadataDate", "xmp:RatingPercent",
    "rdf:about", "x:xmpmeta", "xmpMM:DocumentID", "xmpMM:InstanceID",
    "xmpMM:OriginalDocumentID", "xmpMM:History", "xmpMM:DerivedFrom",
    "tiff:Make", "tiff:Model", "tiff:ImageWidth", "tiff:ImageLength",
    "tiff:XResolution", "tiff:YResolution", "tiff:ResolutionUnit",
    "tiff:Software", "tiff:DateTime", "tiff:Artist", "tiff:Copyright",
    "exif:*", "photoshop:*", "dc:*", "lr:*",
    "crs:RawFileName", "crs:Version", "crs:ApplicationVersion",
    "crs:SidecarCreator",
})
# NOTE: crs:CameraProfile is deliberately NOT in KNOWN_NON_RENDERING and NOT in
# the supported set: a custom Adobe/camera profile is a rendering field we do
# not reproduce -> it is reported unsupported.

def supported_fields(renderer: str) -> frozenset:
    base = set(CORE_SUPPORTED)
    base.add("fototeca:ChromaCleanup")
    if renderer == RENDERER_LIGHTCRAFT:
        base |= set(LIGHTCRAFT_EXTRA_SUPPORTED)
    # never double-count known non-rendering
    return frozenset(base - KNOWN_NON_RENDERING)
