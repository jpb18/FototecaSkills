#!/usr/bin/env python3
"""photo-compose CLI. Non-destructive composition: rotate + align + smart crop.

Subcommands:
  compose          analyze photo-cull keepers -> XMP + manifest + interactive report
  merge            fold photo-compose geometry + photo-develop tonal XMP -> merged XMP
  apply-decisions  apply persisted accept/reject/adjust -> regenerate XMP
  serve            local server for the interactive report + persist decisions
  pipeline         chain photo-cull -> photo-compose -> photo-develop -> photo-export

CPU-only; no network; source read-only; outputs only under --output. Reuses
sibling skills read-only. See SKILL.md.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# CPU-only BEFORE importing pixel libraries (set in photo_compose; re-assert)
for _k, _v in (("CUDA_VISIBLE_DEVICES", "-1"), ("ORT_DISABLE_GPU", "-1"),
               ("OPENCV_OPENCL_RUNTIME", "-1"), ("OMP_NUM_THREADS", "1")):
    os.environ.setdefault(_k, _v)

from photo_compose import siblings  # noqa: E402

ASPECTS = ["keep", "1:1", "3:2", "2:3", "4:3", "3:4", "4:5", "5:4", "16:9", "9:16"]


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))

def _default_workers() -> int:
    return max(1, min(4, (os.cpu_count() or 2)))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="photo-compose", description=__doc__)
    sub = ap.add_subparsers(dest="cmd")

    def compose_args(p, require_source=True):
        if require_source:
            p.add_argument("--source", required=True, help="source session folder (read-only)")
            p.add_argument("--cull", required=True, help="photo-cull dir (scores.json) or scores.json path")
            p.add_argument("--output", required=True, help="output dir (created; never inside source originals)")
        p.add_argument("--sample", type=int, default=0, help="process first N keepers (NOT a full claim)")
        p.add_argument("--no-faces", action="store_true", help="skip face detection")
        p.add_argument("--recursive", action="store_true", help="scan source recursively (bounded)")
        p.add_argument("--semantic", default=None, help="semantic.json (multimodal per-stem judgments)")
        p.add_argument("--preserve-tilt", action="store_true", help="never auto-straighten; keep intentional tilt")
        p.add_argument("--min-angle-deg", type=float, default=0.4, help="min accidental tilt to correct")
        p.add_argument("--max-angle-deg", type=float, default=12.0, help="max auto straighten angle")
        p.add_argument("--min-improvement", type=float, default=0.02, help="clear-improvement threshold to change")
        p.add_argument("--min-output-px", type=int, default=800, help="min output long-edge px target")
        p.add_argument("--min-output-dim", type=int, default=600, help="min output short-edge px; flag review")
        p.add_argument("--min-crop-area", type=float, default=0.30, help="min retained area fraction; flag risk")
        p.add_argument("--min-keep", type=float, default=0.55, help="candidate crops keep at least this area")
        p.add_argument("--allow-aspect-change", action="store_true", help="generate alt aspect-ratio crops")
        p.add_argument("--aspects", nargs="*", default=["keep"], choices=ASPECTS, help="aspect choices")
        p.add_argument("--analysis-max-dim", type=int, default=1200, help="analysis downscale max dim")
        p.add_argument("--workers", type=int, default=_default_workers(), help="parallel workers (hardware-aware)")
        p.add_argument("--no-resume", action="store_true", help="ignore .state.json cache")
        p.add_argument("--force", action="store_true", help="recompute, overwrite pipeline-owned outputs")
        p.add_argument("--no-previews", action="store_true", help="don't write preview images")
        p.add_argument("--merged-develop", default=None, help="photo-develop XMP dir to fold geometry into")

    compose = sub.add_parser("compose", help="analyze keepers -> XMP + manifest + report")
    compose_args(compose)
    compose.add_argument("--automatic", action="store_true", help="keep original framing when confidence is low")

    merge = sub.add_parser("merge", help="merge compose geometry + photo-develop XMP")
    merge.add_argument("--compose-xmp", required=True, help="photo-compose xmp dir (geometry)")
    merge.add_argument("--develop", default=None, help="photo-develop XMP dir (tonal)")
    merge.add_argument("--output", required=True, help="merged XMP output dir")

    app = sub.add_parser("apply-decisions", help="apply persisted accept/reject/adjust")
    app.add_argument("--output", required=True, help="photo-compose output dir (compose-manifest.json)")
    app.add_argument("--decisions", required=True, help="compose-decisions.json")
    app.add_argument("--dest", default=None, help="applied output dir (default <output>/applied)")
    app.add_argument("--merged-develop", default=None, help="photo-develop XMP dir to fold into")

    srv = sub.add_parser("serve", help="serve interactive report + persist decisions")
    srv.add_argument("--output", required=True, help="photo-compose output dir")
    srv.add_argument("--port", type=int, default=8765)

    pipe = sub.add_parser("pipeline", help="chain cull->develop->compose->export")
    pipe.add_argument("--source", required=True)
    pipe.add_argument("--work", required=True, help="work dir (not inside source)")
    pipe.add_argument("--no-faces", action="store_true")
    pipe.add_argument("--no-cull", action="store_true")
    pipe.add_argument("--cull", default=None)
    pipe.add_argument("--no-develop", action="store_true")
    pipe.add_argument("--no-export", action="store_true")
    pipe.add_argument("--no-previews", action="store_true")
    pipe.add_argument("--sample", type=int, default=0)
    pipe.add_argument("--format", default="jpeg", choices=["jpeg", "tiff", "png"])
    pipe.add_argument("--jpeg-quality", type=int, default=92)
    pipe.add_argument("--max-long-edge", type=int, default=None)
    pipe.add_argument("--renderer", default="auto", choices=["auto", "builtin", "lightcraft"])
    pipe.add_argument("--lightcraft-cli", default=None)
    pipe.add_argument("--profile", default=None)
    pipe.add_argument("--export-dir", default=None)
    pipe.add_argument("--semantic", default=None)
    pipe.add_argument("--preserve-tilt", action="store_true")
    pipe.add_argument("--workers", type=int, default=_default_workers())
    pipe.add_argument("--min-improvement", type=float, default=0.02)
    pipe.add_argument("--min-angle-deg", type=float, default=0.4)
    pipe.add_argument("--max-angle-deg", type=float, default=12.0)
    pipe.add_argument("--min-crop-area", type=float, default=0.30)
    pipe.add_argument("--min-keep", type=float, default=0.55)
    pipe.add_argument("--min-output-dim", type=int, default=600)
    pipe.add_argument("--analysis-max-dim", type=int, default=1200)
    pipe.add_argument("--allow-aspect-change", action="store_true")
    pipe.add_argument("--aspects", nargs="*", default=["keep"], choices=ASPECTS)
    pipe.add_argument("--recursive", action="store_true")

    # backwards-compatible flat invocation: `python run_pipeline.py --source ... --cull ... --output ...`
    ap.add_argument("--source", help=argparse.SUPPRESS)
    ap.add_argument("--cull", help=argparse.SUPPRESS)
    ap.add_argument("--output", help=argparse.SUPPRESS)
    return ap


def _compose_kwargs(args) -> dict:
    return {
        "recursive": getattr(args, "recursive", False),
        "semantic_path": getattr(args, "semantic", None),
        "preserve_tilt": getattr(args, "preserve_tilt", False),
        "min_angle_deg": getattr(args, "min_angle_deg", 0.4),
        "max_angle_deg": getattr(args, "max_angle_deg", 12.0),
        "min_improvement": getattr(args, "min_improvement", 0.02),
        "min_output_px": getattr(args, "min_output_px", 800),
        "min_output_dim": getattr(args, "min_output_dim", 600),
        "min_crop_area": getattr(args, "min_crop_area", 0.30),
        "min_keep": getattr(args, "min_keep", 0.55),
        "allow_aspect_change": getattr(args, "allow_aspect_change", False),
        "aspect_choices": getattr(args, "aspects", ["keep"]) or ["keep"],
        "analysis_max_dim": getattr(args, "analysis_max_dim", 1200),
        "workers": getattr(args, "workers", 4),
        "resume": not getattr(args, "no_resume", False),
        "force": getattr(args, "force", False),
        "emit_previews": not getattr(args, "no_previews", False),
        "merged_develop_dir": getattr(args, "merged_develop", None),
        "automatic": getattr(args, "automatic", False),
    }


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    # Windows consoles default to a legacy codepage; emit UTF-8 so '°' etc. survive
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    from photo_compose import apply_cpu_env
    apply_cpu_env()

    cmd = args.cmd
    # backwards-compatible flat form
    if cmd is None:
        if args.source and args.cull and args.output:
            cmd = "compose"
            args.sample = getattr(args, "sample", 0)
            args.no_faces = getattr(args, "no_faces", False)
        else:
            ap.print_help(); return 1

    try:
        if cmd == "compose":
            from photo_compose.batch import run_compose
            res = run_compose(args.source, args.cull, args.output,
                              sample=args.sample, no_faces=getattr(args, "no_faces", False),
                              **_compose_kwargs(args))
            _print(res); return 0 if res["counts"]["errors"] == 0 else 2
        if cmd == "merge":
            from photo_compose.merge import merge_dirs
            res = merge_dirs(args.compose_xmp, args.develop, args.output)
            _print(res); return 0
        if cmd == "apply-decisions":
            from photo_compose.apply_decisions import apply_decisions
            res = apply_decisions(args.output, args.decisions, dest_dir=args.dest,
                                  merged_develop_dir=args.merged_develop)
            _print(res); return 0
        if cmd == "serve":
            from photo_compose.serve import serve
            serve(args.output, args.port); return 0
        if cmd == "pipeline":
            from photo_compose.pipeline import run_pipeline
            compose_kwargs = {"semantic_path": args.semantic, "preserve_tilt": args.preserve_tilt,
                              "workers": args.workers, "recursive": args.recursive,
                              "min_improvement": args.min_improvement,
                              "min_angle_deg": args.min_angle_deg,
                              "max_angle_deg": args.max_angle_deg,
                              "min_crop_area": args.min_crop_area,
                              "min_keep": args.min_keep,
                              "min_output_dim": args.min_output_dim,
                              "analysis_max_dim": args.analysis_max_dim,
                              "allow_aspect_change": args.allow_aspect_change,
                              "aspect_choices": args.aspects or ["keep"]}
            res = run_pipeline(args.source, args.work, no_faces=args.no_faces, no_cull=args.no_cull,
                               cull=args.cull, no_develop=args.no_develop, no_export=args.no_export,
                               sample=args.sample, no_previews=args.no_previews, fmt=args.format,
                               jpeg_quality=args.jpeg_quality, max_long_edge=args.max_long_edge,
                               renderer=args.renderer, lightcraft_cli=args.lightcraft_cli,
                               compose_kwargs=compose_kwargs, profile=args.profile,
                               export_dir=args.export_dir)
            _print(res)
            return 2 if any(stage.get("returncode") == 2 for stage in res["stages"]) else 0
    except (FileNotFoundError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"photo-compose: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
