"""photo-compose — non-destructive composition engine for the photo pipeline.

Sits between photo-cull and photo-develop:
    photo-cull -> photo-compose -> photo-develop -> photo-export

Deterministic geometry + saliency in code; semantic/aesthetic judgment is
supplied by a multimodal agent (or a caller) via a `semantic.json` sidecar.
Originals (ARW/JPEG/…) are only ever read. Everything produced is a
non-destructive, reversible record written under the output directory.
"""
from __future__ import annotations

__version__ = "1.0.0"
TOOL_NAME = "photo-compose"
SCHEMA_VERSION = 1

# CPU-only guarantee (mirror sibling skills). Set before importing pixel libs.
CPU_ENV = {
    "CUDA_VISIBLE_DEVICES": "-1",
    "ORT_DISABLE_GPU": "-1",
    "OPENCV_OPENCL_RUNTIME": "-1",
    "OMP_NUM_THREADS": "1",
}

def apply_cpu_env() -> None:
    import os
    for k, v in CPU_ENV.items():
        os.environ.setdefault(k, v)
