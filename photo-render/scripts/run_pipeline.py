#!/usr/bin/env python3
"""photo-render entry point.

Third stage of the minimal local pipeline::

    photo-cull -> photo-develop -> photo-render

Reads source RAW (e.g. Sony .ARW) or supported images + matching
non-destructive *.xmp (preferring photo-develop output at
<source-or-output>/photo-ai/xmp/*.xmp), applies ONLY already-present edits,
writes finished sRGB images to <output>/rendered, per-image logs,
summary.json + report.html. Originals are read-only; source XMP is never
overwritten; outputs go only under --output. No style profiles / learned
styles (not photo-style-edit). No retouching. No network. CPU-only.

PowerShell example::

    python "$env:USERPROFILE\\.config\\opencode\\skills\\photo-render\\scripts\\run_pipeline.py" `
      --source "C:\\path\\to\\session" `
      --cull   "C:\\path\\to\\session\\pre-cull-report" `
      --xmp    "C:\\path\\to\\session\\photo-ai\\xmp" `
      --output "C:\\path\\to\\session\\photo-render" --sample 2
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from pipeline import config as C  # noqa: E402

# CPU-only guarantee BEFORE importing pixel libraries (mirror photo-develop).
for _key, _val in C.CPU_ENV.items():
    os.environ.setdefault(_key, _val)

from pipeline.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
