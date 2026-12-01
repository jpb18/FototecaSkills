"""`pipeline`: chain siblings in order WITHOUT modifying them.

Order: photo-cull -> photo-compose -> photo-develop -> photo-export.

We call sibling `scripts/run_pipeline.py` CLIs as subprocesses (exactly their
documented flags) and `merge` ourselves. We do NOT reimplement cull/develop/
render/export. Source read-only; outputs under work dir; no sibling writes.

`--no-cull`/`--cull`, `--no-develop`, `--no-export`, `--work`, `--no-faces`,
`--sample`, `--format`, `--max-long-edge`, `--renderer`, `--lightcraft-cli`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import List, Optional

from . import merge as M
from . import siblings
from .state import write_json

NEUTRAL_PROFILE = os.path.join(siblings.PHOTO_EXPORT_DIR, "assets", "neutral-profile.json")


def _run(stage: str, cmd: List[str]) -> dict:
    print(f"[photo-compose pipeline] {stage}: {' '.join(cmd)}", flush=True)
    env = os.environ.copy()
    for k, v in {"CUDA_VISIBLE_DEVICES": "-1", "ORT_DISABLE_GPU": "-1",
                 "OPENCV_OPENCL_RUNTIME": "-1", "OMP_NUM_THREADS": "1"}.items():
        env.setdefault(k, v)
    res = subprocess.run(cmd, capture_output=True, text=True, env=env)
    tail = (res.stderr or res.stdout or "").strip()[-1500:]
    if res.returncode not in (0, 2):   # photo-render uses 2 for per-image errors; surfaced
        raise RuntimeError(f"[stage={stage}] failed rc={res.returncode}: {tail}")
    return {"stage": stage, "returncode": res.returncode, "command": cmd,
            "stderr_tail": tail, "stdout_tail": (res.stdout or "").strip()[-1500:]}


def run_pipeline(source: str, work: str, *, no_faces: bool = False, no_cull: bool = False,
                 cull: Optional[str] = None, no_develop: bool = False, no_export: bool = False,
                 sample: int = 0, no_previews: bool = False, fmt: str = "jpeg",
                 jpeg_quality: int = 92, max_long_edge: Optional[int] = None,
                 renderer: str = "auto", lightcraft_cli: Optional[str] = None,
                 compose_kwargs: Optional[dict] = None, profile: Optional[str] = None,
                 export_dir: Optional[str] = None) -> dict:
    source = os.path.abspath(source); work = os.path.abspath(work)
    os.makedirs(work, exist_ok=True)
    py = siblings.python_executable()
    stages = []
    pre_cull = os.path.join(work, "pre-cull-report")
    cull_dir = cull or pre_cull

    # 1) photo-cull
    if no_cull or cull:
        stages.append({"stage": "cull", "status": "reused", "cull_dir": os.path.abspath(cull_dir)})
    else:
        cmd = [py, siblings.photo_cull_script(), "--source", source, "--output", pre_cull]
        if no_faces:
            cmd.append("--no-faces")
        stages.append(_run("cull", cmd)); cull_dir = pre_cull

    # 2) photo-compose (this skill)
    compose_out = os.path.join(work, "photo-compose")
    _ck = dict(compose_kwargs or {})
    _ck.pop("no_faces", None); _ck.pop("sample", None)
    compose_result = run_compose(source, cull_dir, compose_out, sample=sample,
                                 no_faces=no_faces, **_ck)
    stages.append({"stage": "compose", "status": "completed", "returncode": 0,
                   "output_dir": compose_out, "counts": compose_result["counts"]})

    # 3) photo-develop
    photo_ai = os.path.join(work, "photo-ai")
    develop_xmp = os.path.join(photo_ai, "xmp")
    if no_develop:
        stages.append({"stage": "develop", "status": "reused", "xmp_dir": develop_xmp})
    else:
        prof = profile or (NEUTRAL_PROFILE if os.path.isfile(NEUTRAL_PROFILE) else None)
        cmd = [py, siblings.photo_develop_script(), "--source", source, "--cull", os.path.abspath(cull_dir),
               "--output", photo_ai]
        if prof:
            cmd += ["--profile", prof]
        if sample:
            cmd += ["--sample", str(int(sample))]
        if no_previews:
            cmd.append("--no-previews")
        stages.append(_run("develop", cmd))

    # 4) merge compose geometry + develop tonal -> merged XMP
    merged_dir = os.path.join(work, "xmp-merged")
    compose_xmp = os.path.join(compose_out, "xmp")
    if os.path.isdir(compose_xmp):
        mres = M.merge_dirs(compose_xmp, develop_xmp if os.path.isdir(develop_xmp) else None, merged_dir)
        stages.append({"stage": "merge", "status": "completed", "returncode": 0,
                       "count": mres["count"], "out_dir": merged_dir})
    else:
        merged_dir = develop_xmp

    # 5) photo-export (existing sibling; reuse cull + no-develop + merged xmp)
    if not no_export:
        cmd = [py, siblings.photo_export_script(), "--source", source,
               "--cull", os.path.abspath(cull_dir), "--no-cull", "--no-develop",
               "--xmp", merged_dir, "--work-dir", os.path.join(work, "export-work"),
               "--format", fmt, "--jpeg-quality", str(int(jpeg_quality)), "--renderer", renderer]
        if export_dir:
            cmd += ["--export-dir", os.path.abspath(export_dir)]
        if sample:
            cmd += ["--sample", str(int(sample))]
        if max_long_edge is not None:
            cmd += ["--max-long-edge", str(int(max_long_edge))]
        if lightcraft_cli:
            cmd += ["--lightcraft-cli", os.path.abspath(lightcraft_cli)]
        stages.append(_run("export", cmd))

    summary = {"schema_version": 1, "tool": "photo-compose", "order":
               ["photo-cull", "photo-compose", "photo-develop", "photo-export"],
               "source": source, "work": work, "merged_xmp": merged_dir, "stages": stages}
    write_json(os.path.join(work, "pipeline-summary.json"), summary)
    return summary


def run_compose(source: str, cull_dir: str, output: str, *, sample: int = 0,
                no_faces: bool = False, **kwargs) -> dict:
    """Reuse the `compose` implementation (kept thin so pipeline can call it)."""
    from .batch import run_compose as _impl
    return _impl(source, cull_dir, output, sample=sample, no_faces=no_faces, **kwargs)
