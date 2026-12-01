"""photo-export CLI + orchestration.

Local CPU-only deterministic NON-DESTRUCTIVE. Chains exact sibling CLIs in
order (photo-cull -> photo-develop -> photo-compose -> photo-render) then copies finished
rendered images into <parent>/Export. No network; no sibling modification; no
source/XMP mutation; no style learning; no retouching; no invented flags.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Optional

from . import config as C
from . import exporting
from . import sibling
from . import stages
from . import state
from .errors import PhotoExportError, StageError, ToolMissingError


# --------------------------------------------------------------------------- #
def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="photo-export",
        description="Local CPU-only deterministic non-destructive export: "
                    "photo-cull -> photo-develop -> photo-compose -> photo-render -> export.",
    )
    ap.add_argument("--source", required=True, help="session folder (read-only); <parent>=os.path.abspath(<source>)")
    ap.add_argument("--work-dir", default=None,
                    help="intermediate work dir (default <parent>.photo-export-work; never inside <parent>/Export)")
    ap.add_argument("--export-dir", default=None,
                    help="override export target (default <parent>/Export; name 'Export' exactly by default)")
    ap.add_argument("--overwrite-export", action="store_true",
                    help="overwrite existing files in Export (default: don't; collision -> name-2.ext)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print planned stages + export targets; write nothing; run no siblings")

    # --- reuse -------------------------------------------------------------
    ap.add_argument("--reuse-cull", action="store_true",
                    help="skip photo-cull; reuse <work>/pre-cull-report")
    ap.add_argument("--cull", default=None,
                    help="reuse existing cull dir (or scores.json); skip photo-cull")
    ap.add_argument("--xmp", default=None,
                    help="reuse existing XMP dir; default <work>/photo-ai/xmp")
    ap.add_argument("--no-cull", action="store_true", help="skip photo-cull; reuse existing cull artifacts")
    ap.add_argument("--no-develop", action="store_true", help="skip photo-develop; reuse existing photo-ai/xmp")
    ap.add_argument("--no-compose", action="store_true", help="skip automatic composition")
    ap.add_argument("--no-render", action="store_true", help="skip photo-render; reuse existing <work>/photo-render")
    ap.add_argument("--allow-missing-xmp", action="store_true",
                    help="render keepers that have no XMP sidecar with default settings "
                         "(default: skip them and report, because the develop stage chose "
                         "not to develop those frames)")

    # --- photo-cull passthrough -------------------------------------------
    ap.add_argument("--no-faces", action="store_true", help="photo-cull: skip face/eye detection")

    # --- photo-develop passthrough ----------------------------------------
    ap.add_argument("--no-previews", action="store_true", help="photo-develop: don't write previews")

    # --- photo-render passthrough -----------------------------------------
    ap.add_argument("--sample", type=int, default=0, help="N images; sample mode (NOT a full-pipeline claim)")
    ap.add_argument("--format", default=C.DEFAULT_FORMAT, choices=list(C.SUPPORTED_FORMATS),
                    help="photo-render output format (default jpeg)")
    ap.add_argument("--jpeg-quality", type=int, default=C.DEFAULT_JPEG_QUALITY,
                    help=f"JPEG quality {C.MIN_JPEG_QUALITY}..{C.MAX_JPEG_QUALITY} (default {C.DEFAULT_JPEG_QUALITY})")
    ap.add_argument("--max-long-edge", type=int, default=None,
                    help="downscale long edge <= N px (default full resolution; never upscale)")
    ap.add_argument("--recursive", action="store_true", help="scan source subfolders throughout the pipeline")
    ap.add_argument("--keep-pairs", action="store_true", help="photo-render: render both halves of RAW+JPEG pairs")
    ap.add_argument("--emit-xmp", action="store_true", help="photo-render: emit verbatim XMP copies (also into Export)")
    ap.add_argument("--renderer", default=C.DEFAULT_RENDERER, choices=list(C.SUPPORTED_RENDERERS),
                    help="photo-render backend (default auto)")
    ap.add_argument("--lightcraft-cli", default=None, help="optional path to lightcraft-cli executable")
    return ap


# --------------------------------------------------------------------------- #
def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


def _resolve_scores_path(cull: str) -> str:
    cull = os.path.abspath(cull)
    if os.path.isfile(cull):
        return cull
    return os.path.join(cull, C.SCORES_FILENAME)


def _ensure_not_inside(child: str, parent: str, what: str) -> None:
    if exporting.is_within(child, parent):
        raise PhotoExportError(f"{what} must not be inside {parent}: {child}")


# --------------------------------------------------------------------------- #
def run(args: argparse.Namespace) -> int:
    # --- source -------------------------------------------------------------
    source = os.path.abspath(args.source)
    if not os.path.isdir(source):
        raise PhotoExportError(f"source folder not found or not a directory: {source}")
    parent = source  # <parent> = os.path.abspath(<source>)

    # --- work dir (never inside <parent>; never inside Export) -------------
    if args.work_dir:
        work_dir = os.path.abspath(args.work_dir)
    else:
        work_dir = parent + C.DEFAULT_WORK_SUFFIX   # sibling, NOT inside <parent>
    export_dir = exporting.compute_export_dir(parent, args.export_dir)
    # safety: work never inside Export; export never inside work; work never inside source
    _ensure_not_inside(work_dir, export_dir, "--work-dir")
    _ensure_not_inside(export_dir, work_dir, "--export-dir")
    _ensure_not_inside(work_dir, source, "--work-dir (would write inside read-only source)")

    # default export dir name check
    # (no-op-if-already-inside-Export handled at copy time)

    # --- python + siblings (fail clearly if a tool is missing) -------------
    python = sibling.python_executable()

    def need(skill: str) -> str:
        return sibling.sibling_script(skill)

    # LightCraft CLI: explicit path, else auto-detect (no network; local file).
    # The SAME executable is used for the develop identity baseline + previews and
    # for the final render, so the sidecar curve is calibrated to the renderer that
    # actually produces the export.
    lightcraft_cli = sibling.find_lightcraft_cli(args.lightcraft_cli)
    if args.lightcraft_cli and not lightcraft_cli:
        raise ToolMissingError(f"--lightcraft-cli not found: {args.lightcraft_cli}")
    if args.renderer == "lightcraft" and not lightcraft_cli:
        raise ToolMissingError(
            "renderer=lightcraft requested but no lightcraft-cli was found "
            "(use --lightcraft-cli PATH)")

    profile_path = sibling.neutral_profile_path()

    # --- reuse resolution ---------------------------------------------------
    work_pre_cull = os.path.join(work_dir, C.PRE_CULL_DIRNAME)
    work_photo_ai = os.path.join(work_dir, C.PHOTO_AI_DIRNAME)
    work_render = os.path.join(work_dir, C.PHOTO_RENDER_DIRNAME)

    skip_cull = bool(args.no_cull or args.reuse_cull or args.cull)
    skip_develop = bool(args.no_develop)
    skip_render = bool(args.no_render)

    cull_dir = None
    if args.cull:
        cull_path = os.path.abspath(args.cull)
        cull_dir = os.path.dirname(cull_path) if os.path.basename(cull_path) == C.SCORES_FILENAME and os.path.isfile(cull_path) else cull_path
    elif skip_cull:
        cull_dir = work_pre_cull
    else:
        cull_dir = work_pre_cull

    xmp_dir = os.path.abspath(args.xmp) if args.xmp else os.path.join(work_photo_ai, C.XMP_DIRNAME)
    compose_out = os.path.join(work_dir, "photo-compose")
    do_compose = not (skip_develop or skip_render or args.no_compose or args.xmp)

    sample = int(args.sample) if args.sample and args.sample > 0 else None
    sample_mode = sample is not None

    # --- which siblings we need --------------------------------------------
    needed = []
    if not skip_cull:
        needed.append(C.PHOTO_CULL_DIR)
    if not skip_develop:
        needed.append(C.PHOTO_DEVELOP_DIR)
    if do_compose:
        needed.append(C.PHOTO_COMPOSE_DIR)
    if not skip_render:
        needed.append(C.PHOTO_RENDER_DIR)
    if not args.dry_run:
        for s in needed:
            need(s)

    # -----------------------------------------------------------------------
    # DRY RUN
    # -----------------------------------------------------------------------
    if args.dry_run:
        planned: list[dict] = []
        if not skip_cull:
            cmd = stages.cull_command(python, source, work_pre_cull, no_faces=args.no_faces,
                                      recursive=args.recursive, export_dir=export_dir)
            planned.append({"stage": "cull", "status": "planned", "command": sibling._format_cmd(cmd)})
        else:
            planned.append({"stage": "cull", "status": "reused", "cull_dir": cull_dir})
        if not skip_develop:
            cmd = [python, need(C.PHOTO_DEVELOP_DIR), "--source", source, "--cull", cull_dir,
                   "--output", work_photo_ai, "--profile", profile_path]
            if sample:
                cmd += ["--sample", str(sample)]
            if args.no_previews:
                cmd.append("--no-previews")
            if args.renderer == "builtin":
                cmd.append("--no-lightcraft")
            elif lightcraft_cli:
                cmd += ["--lightcraft-cli", lightcraft_cli]
            planned.append({"stage": "develop", "status": "planned", "command": sibling._format_cmd(cmd)})
        else:
            planned.append({"stage": "develop", "status": "reused", "xmp_dir": xmp_dir})
        if do_compose:
            cmd = stages.compose_command(python, source, cull_dir, compose_out, xmp_dir,
                                         no_faces=args.no_faces, recursive=args.recursive, sample=sample or 0)
            planned.append({"stage": "compose", "status": "planned", "command": sibling._format_cmd(cmd)})
            xmp_dir = os.path.join(compose_out, "xmp-merged")
        if not skip_render:
            cmd = [python, need(C.PHOTO_RENDER_DIR), "--source", source, "--cull", cull_dir,
                   "--xmp", xmp_dir, "--output", work_render, "--format", args.format,
                   "--jpeg-quality", str(args.jpeg_quality), "--renderer", args.renderer]
            if sample:
                cmd += ["--sample", str(sample)]
            if args.max_long_edge is not None:
                cmd += ["--max-long-edge", str(args.max_long_edge)]
            if args.recursive:
                cmd.append("--recursive")
            if args.keep_pairs:
                cmd.append("--keep-pairs")
            if args.emit_xmp:
                cmd.append("--emit-xmp")
            if not args.allow_missing_xmp:
                cmd.append("--require-xmp")
            if lightcraft_cli:
                cmd += ["--lightcraft-cli", lightcraft_cli]
            planned.append({"stage": "render", "status": "planned", "command": sibling._format_cmd(cmd)})
        else:
            planned.append({"stage": "render", "status": "reused",
                            "rendered_dir": os.path.join(work_render, C.RENDERED_DIRNAME)})
        rendered_dir = os.path.join(work_render, C.RENDERED_DIRNAME)
        planned.append({
            "stage": "export", "status": "planned",
            "from": rendered_dir, "to": export_dir,
            "already_rendered": exporting.rendered_images(rendered_dir),
            "copy_summary": os.path.join(work_render, C.SUMMARY_FILENAME),
            "copy_report": os.path.join(work_render, C.REPORT_FILENAME),
            "emit_xmp": bool(args.emit_xmp),
            "overwrite_export": bool(args.overwrite_export),
            "note": "dry-run: nothing written; exact rendered names known only after render",
        })
        print(json.dumps({
            "schema_version": C.SCHEMA_VERSION, "tool": C.TOOL_NAME, "status": "dry-run",
            "source": source, "parent": parent, "work_dir": work_dir, "export_dir": export_dir,
            "sample": sample, "full_pipeline_claim": False, "stages": planned,
        }, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    # -----------------------------------------------------------------------
    # REAL RUN
    # -----------------------------------------------------------------------
    os.makedirs(work_dir, exist_ok=True)
    stage_outcomes: dict[str, stages.StageOutcome] = {}

    # 1) photo-cull
    if skip_cull:
        stage_outcomes["cull"] = stages.StageOutcome(
            stage="cull", status="reused", output_dir=cull_dir,
            reused_artifacts=[_resolve_scores_path(cull_dir)])
    else:
        stage_outcomes["cull"] = stages.run_cull(
            python, source, work_pre_cull, no_faces=args.no_faces,
            recursive=args.recursive, export_dir=export_dir)
        cull_dir = work_pre_cull

    # read scores + keepers (clear errors: malformed / no-keepers)
    scores_path = _resolve_scores_path(cull_dir)
    scores = stages.load_scores(scores_path, stage="cull")
    keepers = stages.keepers_from_scores(scores, stage="cull")
    stage_outcomes["cull"].extra = {
        "total_records": len(scores), "keepers": len(keepers), "scores_path": scores_path}

    # 2) photo-develop
    if skip_develop:
        stage_outcomes["develop"] = stages.StageOutcome(
            stage="develop", status="reused", output_dir=work_photo_ai,
            reused_artifacts=[xmp_dir, os.path.join(work_photo_ai, C.STATE_FILENAME)])
    else:
        need(C.PHOTO_DEVELOP_DIR)
        stage_outcomes["develop"] = stages.run_develop(
            python, source, cull_dir, work_photo_ai,
            sample=sample or 0, no_previews=bool(args.no_previews), profile_path=profile_path,
            lightcraft_cli=lightcraft_cli, builtin=args.renderer == "builtin")
        if stage_outcomes["develop"].errors and not args.xmp:
            raise StageError("develop", f"development failed: {stage_outcomes['develop'].errors}")

    if do_compose:
        cmd = stages.compose_command(python, source, cull_dir, compose_out, xmp_dir,
                                     no_faces=args.no_faces, recursive=args.recursive, sample=sample or 0)
        stage_outcomes["compose"] = stages.run_compose(cmd, compose_out)
        xmp_dir = os.path.join(compose_out, "xmp-merged")

    # 3) photo-render
    rendered_dir = os.path.join(work_render, C.RENDERED_DIRNAME)
    rendered_xmp_dir = os.path.join(work_render, C.RENDERED_XMP_DIRNAME)
    render_summary_path = os.path.join(work_render, C.SUMMARY_FILENAME)
    render_report_path = os.path.join(work_render, C.REPORT_FILENAME)

    if skip_render:
        stage_outcomes["render"] = stages.StageOutcome(
            stage="render", status="reused", output_dir=work_render,
            reused_artifacts=[rendered_dir, render_summary_path, render_report_path])
        if not os.path.isdir(rendered_dir):
            raise StageError("render", f"--no-render but no rendered output to reuse: {rendered_dir}")
    else:
        need(C.PHOTO_RENDER_DIR)
        stage_outcomes["render"] = stages.run_render(
            python, source, cull_dir, xmp_dir, work_render,
            sample=sample or 0, fmt=args.format, jpeg_quality=int(args.jpeg_quality),
            max_long_edge=args.max_long_edge, recursive=bool(args.recursive),
            keep_pairs=bool(args.keep_pairs), emit_xmp=bool(args.emit_xmp),
            renderer=args.renderer, lightcraft_cli=lightcraft_cli,
            # the develop stage decides which frames are worth exporting; frames it
            # left without a sidecar are skipped and reported, not silently rendered
            # with default settings
            require_xmp=not args.allow_missing_xmp)

    # The render manifest is authoritative even when reusing the work directory.
    render_summary = state.read_json(render_summary_path) or {}
    if not isinstance(render_summary, dict) or not isinstance(render_summary.get("images"), list):
        raise StageError("render", f"missing or invalid render manifest: {render_summary_path}")
    if any(not isinstance(row, dict) for row in render_summary["images"]):
        raise StageError("render", f"invalid render records in {render_summary_path}")
    render_records = [row for row in render_summary["images"] if row.get("status") == "ok"]
    if skip_render:
        selected = keepers[:sample] if sample else keepers
        wanted = {Path(row.get("source_file") or row["file"]).with_suffix("").as_posix().casefold()
                  for row in selected}
        render_records = [row for row in render_records
                          if isinstance(row.get("source"), str) and exporting.is_within(row["source"], source)
                          and Path(os.path.relpath(row["source"], source)).with_suffix("").as_posix().casefold() in wanted]

    # --- no silent drop: surface applied/unsupported -----------------------
    applied_fields = render_summary.get("applied_fields", {})
    unsupported_fields = render_summary.get("unsupported_fields", [])
    unsupported_field_counts = render_summary.get("unsupported_field_counts", {})
    renderer_label = render_summary.get("renderer")
    renderer_backend = render_summary.get("renderer_backend")
    render_status = render_summary.get("status")
    render_full = bool(render_summary.get("full_pipeline_claim", False))
    if sample_mode:
        render_full = False

    # --- counts -------------------------------------------------------------
    render_counts = render_summary.get("counts", {})
    rendered_count = len(render_records)
    expected_count = min(sample, len(keepers)) if sample else len(keepers)

    # 4) EXPORT -------------------------------------------------------------
    already_inside = exporting.named_ancestor(parent, C.EXPORT_DIRNAME)
    er = exporting.export_rendered(
        rendered_dir=rendered_dir,
        rendered_xmp_dir=rendered_xmp_dir,
        render_summary_path=render_summary_path if os.path.isfile(render_summary_path) else None,
        render_report_path=render_report_path if os.path.isfile(render_report_path) else None,
        export_dir=export_dir, parent=parent, work_dir=work_dir,
        overwrite=bool(args.overwrite_export), emit_xmp=bool(args.emit_xmp),
        source_parent_named_export_noop=already_inside and not args.export_dir,
        render_records=render_records,
    )
    stage_outcomes["export"] = stages.StageOutcome(
        stage="export", status=("no_op" if er.no_op else "completed"),
        output_dir=export_dir, extra=er.to_dict())

    # --- honesty: stage errors / sample ------------------------------------
    any_stage_errors = any(s.status in ("completed_with_errors", "failed") for s in stage_outcomes.values())
    any_stage_errors = any_stage_errors or bool(stage_outcomes["render"].errors) or bool(stage_outcomes["develop"].errors)

    full_pipeline_claim = (
        (not sample_mode)
        and render_full
        and not any_stage_errors
        and not er.no_op
        and rendered_count > 0
        and rendered_count == expected_count
    )

    if er.no_op:
        status = "no_op"
    elif any_stage_errors or render_status in ("partial", "error") or render_counts.get("error"):
        status = "partial"
    elif rendered_count == 0 and not er.no_op:
        status = "error"
    elif rendered_count < expected_count:
        status = "partial"
    elif sample_mode:
        status = "sample"
    else:
        status = "ok"

    reused_artifacts: list[str] = []
    for s in stage_outcomes.values():
        reused_artifacts.extend(s.reused_artifacts)
    reused_artifacts = sorted(set(reused_artifacts))

    # --- manifest -----------------------------------------------------------
    exported_images = er.images
    manifest = {
        "schema_version": C.SCHEMA_VERSION,
        "tool": C.TOOL_NAME,
        "status": status,
        "full_pipeline_claim": full_pipeline_claim,
        "sample": sample,
        "sample_mode": sample_mode,
        "honesty": C.HONESTY,
        "no_secrets": C.NO_SECRETS_NOTE,
        # source / dirs
        "source": source,
        "parent": parent,
        "work_dir": work_dir,
        "export_dir": export_dir,
        "rendered_dir": rendered_dir,
        # stages
        "stages": {k: v.to_dict() for k, v in stage_outcomes.items()},
        "reused_artifacts": reused_artifacts,
        "reused": {
            "cull": skip_cull, "develop": skip_develop, "render": skip_render,
            "reuse_cull": bool(args.reuse_cull), "cull_dir": cull_dir, "xmp_dir": xmp_dir,
        },
        # counts / keepers
        "counts": {
            "total_records": len(scores),
            "keepers": len(keepers),
            "rendered": rendered_count,
            "exported_images": len(exported_images),
            "emitted_xmp": len(er.emitted_xmp),
            "render_ok": render_counts.get("ok"),
            "render_error": render_counts.get("error"),
            "applied_field_instances": render_counts.get("applied_field_instances"),
            "unsupported_field_instances": render_counts.get("unsupported_field_instances"),
            "unsupported_dropped": 0,   # nothing silently dropped
        },
        "keepers": len(keepers),
        # rendering honesty
        "applied_fields": applied_fields,
        "unsupported_fields": unsupported_fields,
        "unsupported_field_counts": unsupported_field_counts,
        "renderer": args.renderer,
        "renderer_used": renderer_label,
        "renderer_backend": renderer_backend,
        "lightcraft_cli": lightcraft_cli,
        "render_status": render_status,
        "render_full_pipeline_claim": render_full,
        # output params (actual applied values from render summary; fallbacks to requested)
        "format": render_summary.get("format", args.format),
        "jpeg_quality": int(render_summary.get("jpeg_quality", int(args.jpeg_quality))),
        "color_space": render_summary.get("color_space", C.COLOR_SPACE_SRGB),
        "max_long_edge": render_summary.get("max_long_edge", args.max_long_edge),
        "recursive": bool(args.recursive),
        "keep_pairs": bool(args.keep_pairs),
        "emit_xmp": bool(args.emit_xmp),
        "overwrite_export": bool(args.overwrite_export),
        # no-op
        "no_op": er.no_op,
        # artifacts in Export
        "exported_images": exported_images,
        "render_summary": er.render_summary,
        "report": er.report,
        "emitted_xmp": er.emitted_xmp,
    }

    # write manifest (collision-safe; honor overwrite)
    if not er.no_op:
        os.makedirs(export_dir, exist_ok=True)
        reserved: set = set()
        for name in os.listdir(export_dir):
            reserved.add(os.path.normcase(name))
        summary_name = C.EXPORT_SUMMARY_FILENAME
        stem, ext = os.path.splitext(summary_name)
        candidate = summary_name
        if not args.overwrite_export:
            n = 1
            while os.path.normcase(candidate) in reserved:
                n += 1
                candidate = f"{stem}-{n}{ext}"
        manifest_path = os.path.join(export_dir, candidate)
        manifest["manifest_path"] = os.path.abspath(manifest_path)
        state.write_json(manifest_path, manifest)
    else:
        manifest["manifest_path"] = None

    # --- photo-export .state.json in <WORK> (no secrets; reuse) ------------
    st = state.load_state(work_dir)
    st.update({
        "schema_version": C.SCHEMA_VERSION,
        "tool": C.TOOL_NAME,
        "source": source, "parent": parent, "work_dir": work_dir, "export_dir": export_dir,
        "status": status, "full_pipeline_claim": full_pipeline_claim,
        "sample": sample, "sample_mode": sample_mode,
        "cull_dir": cull_dir, "xmp_dir": xmp_dir, "rendered_dir": rendered_dir,
        "photo_ai_dir": work_photo_ai, "pre_cull_dir": work_pre_cull, "render_dir": work_render,
        "stages": {k: v.status for k, v in stage_outcomes.items()},
        "reused_artifacts": reused_artifacts,
        "keepers": len(keepers),
        "applied_fields": applied_fields,
        "unsupported_fields": unsupported_fields,
        "renderer": args.renderer, "format": args.format, "jpeg_quality": int(args.jpeg_quality),
        "color_space": C.COLOR_SPACE_SRGB, "max_long_edge": args.max_long_edge,
        "last_manifest": manifest.get("manifest_path"),
    })
    state.save_state(work_dir, st)

    print(json.dumps({
        "tool": C.TOOL_NAME, "status": status, "full_pipeline_claim": full_pipeline_claim,
        "sample_mode": sample_mode, "source": source, "work_dir": work_dir,
        "export_dir": export_dir, "exported_images": len(exported_images),
        "rendered": rendered_count, "keepers": len(keepers),
        "applied_fields": applied_fields, "unsupported_fields": unsupported_fields,
        "renderer": renderer_label or args.renderer, "no_op": er.no_op,
        "manifest": manifest.get("manifest_path"),
    }, ensure_ascii=False, indent=2, sort_keys=True))

    return 2 if any_stage_errors or status in ("error", "partial") else 0


# --------------------------------------------------------------------------- #
def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    # CPU-only; no GPU. (Siblings also set this; belt + braces.)
    for k, v in C.CPU_ENV.items():
        os.environ.setdefault(k, v)
    try:
        return run(args)
    except PhotoExportError as exc:
        print(f"photo-export: error: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"photo-export: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
