#!/usr/bin/env python3
"""photo-export entry point.

Local CPU-only deterministic NON-DESTRUCTIVE pipeline:
    photo-cull -> photo-develop -> photo-render -> copy rendered into <source>/Export

Reuses sibling skills' EXACT documented CLIs (no reimplementation, no invented
flags). No network. Originals read-only; no source/XMP mutation; no style
learning; no retouching. See SKILL.md.

PowerShell example (quote paths):
    python "$env:USERPROFILE\\.config\\opencode\\skills\\photo-export\\scripts\\run_pipeline.py" `
        --source "C:\\path\\to\\session"
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))           # .../scripts
SKILL_ROOT = os.path.dirname(HERE)                          # .../photo-export
sys.path.insert(0, HERE)                                    # `pipeline` package lives under scripts/

# CPU-only guarantee BEFORE anything imports pixel libraries (mirror siblings).
for _key in ("CUDA_VISIBLE_DEVICES", "ORT_DISABLE_GPU", "OPENCV_OPENCL_RUNTIME"):
    os.environ.setdefault(_key, "-1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("LIGHTCRAFT_GPU", "0")
os.environ.setdefault("LIGHTCRAFT_NO_PREFS", "1")

from pipeline.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
