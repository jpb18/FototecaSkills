"""Locate sibling skills and reuse them WITHOUT modifying them.

We reuse, never reimplement:
  * photo-render  `pipeline.render` (_load_source_rgb, _apply_orientation,
                  _straighten_and_crop, render_builtin, _raw_flip),
                  `pipeline.xmp_apply` (XMP parsing + discovery), `pipeline.config`
  * photo-develop `pipeline.raw.decode_image`, `pipeline.cull_input.select_photos`,
                  bundled `scripts/models/*`, neutral conventions
  * photo-cull    `scores.json` schema + `pipeline.config` conventions +
                  bundled `scripts/models/face_landmarker.task`

Sibling packages are all named `pipeline`, so each is loaded under a unique
alias via `importlib` (same trick photo-render uses for photo-develop raw.py).
Loaded by file path; siblings are never written to.
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from typing import Any, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))            # photo-compose/scripts/photo_compose
SCRIPTS_DIR = os.path.dirname(_HERE)                          # photo-compose/scripts
SKILL_DIR = os.path.dirname(SCRIPTS_DIR)                      # photo-compose/
SKILLS_ROOT = os.environ.get(
    "OPENCODE_SKILLS_DIR",
    os.path.dirname(SKILL_DIR),                               # skills/
)

PHOTO_CULL_DIR = os.path.join(SKILLS_ROOT, "photo-cull")
PHOTO_DEVELOP_DIR = os.path.join(SKILLS_ROOT, "photo-develop")
PHOTO_RENDER_DIR = os.path.join(SKILLS_ROOT, "photo-render")
PHOTO_EXPORT_DIR = os.path.join(SKILLS_ROOT, "photo-export")

PHOTO_CULL_SCRIPTS = os.path.join(PHOTO_CULL_DIR, "scripts")
PHOTO_DEVELOP_SCRIPTS = os.path.join(PHOTO_DEVELOP_DIR, "scripts")
PHOTO_RENDER_SCRIPTS = os.path.join(PHOTO_RENDER_DIR, "scripts")
PHOTO_EXPORT_SCRIPTS = os.path.join(PHOTO_EXPORT_DIR, "scripts")

# photo-cull bundled face model (never downloaded)
FACE_LANDMARKER_TASK = os.path.join(PHOTO_CULL_SCRIPTS, "models", "face_landmarker.task")
OCEC_ONNX = os.path.join(PHOTO_CULL_SCRIPTS, "models", "ocec_s.onnx")
# photo-develop bundled saliency model (investigated; optional, off by default)
FOCALNET_ONNX = os.path.join(PHOTO_DEVELOP_SCRIPTS, "models", "focalnet.onnx")

_alias_cache: dict[str, Any] = {}


def _load_package(alias: str, pkg_dir: str):
    """Load a sibling `pipeline` package under `alias`. Cached."""
    if alias in _alias_cache:
        return _alias_cache[alias]
    if not os.path.isdir(pkg_dir):
        raise RuntimeError(f"sibling package not found: {pkg_dir}")
    init_py = os.path.join(pkg_dir, "__init__.py")
    spec = importlib.util.spec_from_file_location(
        alias, init_py, submodule_search_locations=[pkg_dir])
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load sibling package: {pkg_dir}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    _alias_cache[alias] = mod
    return mod


def _load_module(alias: str, path: str):
    """Load a standalone module by path (no package relatives). Cached."""
    if alias in _alias_cache:
        return _alias_cache[alias]
    if not os.path.isfile(path):
        raise RuntimeError(f"sibling module not found: {path}")
    spec = importlib.util.spec_from_file_location(alias, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load sibling module: {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    _alias_cache[alias] = mod
    return mod


# ---- photo-render (reused read-only) ------------------------------------- #
def photo_render_pkg():
    return _load_package("photo_render_pipeline", os.path.join(PHOTO_RENDER_SCRIPTS, "pipeline"))


def render_module():
    photo_render_pkg()
    return importlib.import_module("photo_render_pipeline.render")


def xmp_apply_module():
    photo_render_pkg()
    return importlib.import_module("photo_render_pipeline.xmp_apply")


def render_config_module():
    photo_render_pkg()
    return importlib.import_module("photo_render_pipeline.config")


# ---- photo-cull (reused read-only) --------------------------------------- #
def photo_cull_subject():
    """photo-cull pipeline.subject (saliency model wrapper, subject focus)."""
    return _load_module("photo_cull_subject", os.path.join(PHOTO_CULL_SCRIPTS, "pipeline", "subject.py"))


_subject_focus = None


def subject_importance(rgb):
    """Saliency map (0..1) of an RGB image from the shared focalnet model, or None."""
    global _subject_focus
    try:
        if _subject_focus is None:
            _subject_focus = photo_cull_subject().SubjectFocus(FOCALNET_ONNX)
        if not _subject_focus.available:
            return None
        return _subject_focus.importance(rgb[:, :, ::-1].copy())
    except Exception:
        return None


# ---- photo-develop (reused read-only) ------------------------------------ #
def photo_develop_raw():
    """photo-develop pipeline.raw (decode_image, decode_size, …)."""
    return _load_module("photo_develop_raw", os.path.join(PHOTO_DEVELOP_SCRIPTS, "pipeline", "raw.py"))


def photo_develop_cull_input():
    """photo-develop pipeline.cull_input (select_photos, load_cull_results)."""
    return _load_module("photo_develop_cull_input", os.path.join(PHOTO_DEVELOP_SCRIPTS, "pipeline", "cull_input.py"))


def photo_develop_script() -> str:
    return os.path.join(PHOTO_DEVELOP_SCRIPTS, "run_pipeline.py")


def photo_cull_script() -> str:
    return os.path.join(PHOTO_CULL_SCRIPTS, "run_pipeline.py")


def photo_render_script() -> str:
    return os.path.join(PHOTO_RENDER_SCRIPTS, "run_pipeline.py")


def photo_export_script() -> str:
    return os.path.join(PHOTO_EXPORT_SCRIPTS, "run_pipeline.py")


def sibling_available(name: str) -> bool:
    return os.path.isfile(os.path.join(SKILLS_ROOT, name, "scripts", "run_pipeline.py"))


def python_executable() -> str:
    return sys.executable or "python"


def raw_preference_key(path: str):
    """Same ordering as photo-render `_raw_preference`: RAW first, then name."""
    cfg = render_config_module()
    ext = os.path.splitext(path)[1].lower()
    return (0 if ext in cfg.RAW_EXTS else 1, path.casefold())
