"""Command-line interface + batch orchestration for photo-render.

Batch-capable, local CPU, deterministic, NON-DESTRUCTIVE. Reads source RAW /
supported images + matching non-destructive *.xmp, applies only already-present
edits, writes finished images to <output>/rendered, per-image logs to
<output>/logs, summary.json + report.html under <output>, and optional
rendered-xmp/ copies only when --emit-xmp is passed. Source files and source
XMP are never modified. No network. No style profiles. No learned styles.

Selection:
  * with --cull DIR-or-FILE (photo-cull scores.json; photo-develop enriched
    scores.json also works): keepers (is_keeper==true), stable input order,
    matching source preferred as RAW (stem match) else the listed image.
  * without --cull: scan --source (bounded; --recursive; excluded dirs pruned;
    symlinks not followed), stable sorted order; RAW+JPEG same-stem pairs are
    rendered once from RAW unless --keep-pairs.
  * --sample N renders only the first N keepers/images. SAMPLE MODE IS NOT a
    full-pipeline success claim.

XMP discovery per image (prefer photo-develop output; never write source XMP):
  1. --xmp FILE | DIR (match <stem>.xmp inside DIR; a lone FILE applies to all)
  2. <source>/photo-ai/xmp/<stem>.xmp   (photo-develop output; preferred)
     <output>/photo-ai/xmp/<stem>.xmp
     <source-root>/photo-ai/xmp/<stem>.xmp
  3. adjacent sidecar next to source (<stem>.xmp, <name>.xmp, <name>.xmp variants)
  4. none -> render source unchanged
"""
from __future__ import annotations

import argparse
import html
import importlib.util
import json
import os
import shutil
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from . import config as C
from . import render as R
from . import xmp_apply

# --- reuse photo-develop / photo-cull conventions (loaded by file path) -------
def _load_module(name: str, path: str):
    if not os.path.isfile(path):
        raise RuntimeError(f"cannot reuse {name}: file not found: {path}")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _cull_input():
    candidates = [
        os.path.join(C.PHOTO_DEVELOP_SCRIPTS, "pipeline", "cull_input.py"),
        os.path.join(C.PHOTO_CULL_SCRIPTS, "pipeline", "cull_input.py"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return _load_module("photo_cull_input", path)
    raise RuntimeError("cannot reuse photo-develop cull_input.py; not found")


# --------------------------------------------------------------------------- #
# Source scanning (bounded; never follows symlinks; prunes excluded dirs)
# --------------------------------------------------------------------------- #
def scan_sources(source_dir: str, recursive: bool, output_dir: Optional[str],
                 exclude_stems: Optional[set] = None) -> List[str]:
    source_dir = os.path.abspath(source_dir)
    out_abs = os.path.abspath(output_dir) if output_dir else None
    found: List[str] = []
    count = 0

    def _add(p: str) -> None:
        nonlocal count
        count += 1
        if count > C.MAX_SCAN_FILES:
            return
        found.append(p)

    if not recursive:
        try:
            names = sorted(os.listdir(source_dir))
        except OSError:
            return []
        for name in names:
            p = os.path.join(source_dir, name)
            if os.path.isfile(p) and os.path.splitext(name)[1].lower() in C.SOURCE_EXTS:
                _add(p)
        return _dedupe(found)

    base_depth = source_dir.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(source_dir, followlinks=False):
        depth = dirpath.rstrip(os.sep).count(os.sep) - base_depth
        if depth >= C.MAX_SCAN_DEPTH:
            dirnames[:] = []
        # prune excluded + output + symlinks
        pruned = []
        for d in dirnames:
            full = os.path.join(dirpath, d)
            if d in C.SCAN_EXCLUDE_DIRS or d.startswith("."):
                continue
            if out_abs and os.path.abspath(full) == out_abs:
                continue
            if os.path.islink(full):
                continue
            pruned.append(d)
        dirnames[:] = sorted(pruned)
        if out_abs and os.path.abspath(dirpath) == out_abs:
            continue
        for name in sorted(filenames):
            if os.path.splitext(name)[1].lower() in C.SOURCE_EXTS:
                p = os.path.join(dirpath, name)
                if os.path.isfile(p) and not os.path.islink(p):
                    _add(p)
    return _dedupe(found)


def _dedupe(paths: List[str]) -> List[str]:
    seen, out = set(), []
    for p in paths:
        key = os.path.normcase(os.path.abspath(p))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def build_index(source_dir: str, recursive: bool, output_dir: Optional[str]) -> Dict[str, List[str]]:
    """stem.casefold() -> [paths], for matching cull records to files."""
    idx: Dict[str, List[str]] = {}
    for p in scan_sources(source_dir, recursive, output_dir):
        stem = os.path.splitext(os.path.basename(p))[0].casefold()
        idx.setdefault(stem, []).append(p)
    for stem in idx:
        idx[stem].sort(key=_raw_preference)
    return idx


def _raw_preference(path: str) -> Tuple[int, str]:
    ext = os.path.splitext(path)[1].lower()
    return (0 if ext in C.RAW_EXTS else 1, path.casefold())


def collapse_pairs(paths: List[str], keep_pairs: bool) -> List[str]:
    """Render once per stem preferring RAW, unless keep_pairs."""
    if keep_pairs:
        return sorted(paths, key=lambda p: p.casefold())
    best: Dict[str, str] = {}
    for p in paths:
        stem = os.path.splitext(os.path.basename(p))[0].casefold()
        key = stem + "\x00" + os.path.dirname(p).casefold()
        cur = best.get(key)
        if cur is None or _raw_preference(p) < _raw_preference(cur):
            best[key] = p
    return sorted(best.values(), key=lambda p: p.casefold())


def resolve_cull_source(record: Dict[str, Any], source_dir: str,
                        index: Dict[str, List[str]], recursive: bool) -> Optional[str]:
    """Find the actual image file for a cull record. Prefer RAW; stable."""
    name = str(record.get("file", "")).strip()
    if not name:
        return None
    stem = os.path.splitext(os.path.basename(name))[0].casefold()
    # explicit relative path inside source
    direct = os.path.join(source_dir, name)
    cands: List[str] = []
    if stem in index:
        cands.extend(index[stem])
    if os.path.isfile(direct):
        cands.append(os.path.abspath(direct))
    # record may name the JPG while RAW shares stem (index has both)
    if not cands:
        # bounded fallback: same-stem search one level / recursive index already built
        for key, vals in index.items():
            if key == stem:
                cands.extend(vals)
    if not cands:
        return None
    cands = _dedupe(cands)
    cands.sort(key=_raw_preference)
    return cands[0]


# --------------------------------------------------------------------------- #
# Keeper selection (reuse photo-develop/photo-cull cull_input.select_photos)
# --------------------------------------------------------------------------- #
def select_keepers(scores: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cull = _cull_input()
    sel = cull.select_photos(scores, strategy="keepers")
    # stable input order preserved; do not re-rank. (photo-develop applies extra
    # visual-review overrides; photo-render renders exactly the cull keepers.)
    return list(sel)


def load_cull(cull_arg: str) -> List[Dict[str, Any]]:
    cull_arg = os.path.abspath(cull_arg)
    if os.path.isdir(cull_arg):
        scores_path = os.path.join(cull_arg, "scores.json")
        metadata_path = os.path.join(cull_arg, "metadata.json")
    else:
        scores_path = cull_arg
        metadata_path = os.path.join(os.path.dirname(cull_arg), "metadata.json")
    if not os.path.isfile(scores_path):
        raise RuntimeError(f"cull scores.json not found: {scores_path}")
    cull = _cull_input()
    # reuse photo-develop/photo-cull cull_input.load_cull_results + select schema
    loaded = cull.load_cull_results(scores_path, metadata_path if os.path.isfile(metadata_path) else None)
    return loaded["scores"]


# --------------------------------------------------------------------------- #
# XMP output copies (--emit-xmp): verbatim copies to <output>/rendered-xmp;
# NEVER overwrite source XMP; only emitted for successfully rendered images.
# --------------------------------------------------------------------------- #
def emit_xmp_copy(xmp_src: Optional[str], output_xmp_dir: str, stem: str) -> Optional[str]:
    if not xmp_src or not os.path.isfile(xmp_src):
        return None
    os.makedirs(output_xmp_dir, exist_ok=True)
    dest = os.path.join(output_xmp_dir, stem + ".xmp")
    # never overwrite the source XMP itself
    if os.path.abspath(dest) == os.path.abspath(xmp_src):
        return None
    shutil.copyfile(xmp_src, dest)   # copyfile doesn't copy metadata/timestamps; bytes verbatim
    return os.path.abspath(dest)


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #
def _fmt(v: Any) -> str:
    return html.escape(str(v))


def build_report(summary: Dict[str, Any], logs: List[Dict[str, Any]], output_dir: str) -> str:
    rows = []
    for log in logs:
        stem = os.path.splitext(os.path.basename(log.get("source", "")))[0]
        out = log.get("output") or ""
        rel_out = os.path.relpath(out, output_dir).replace(os.sep, "/") if out else ""
        applied = ", ".join(log.get("applied_fields") or []) or "—"
        unsupported = ", ".join(log.get("unsupported_fields") or []) or "—"
        status = log.get("status", "?")
        err = log.get("error") or ""
        img = f'<img loading="lazy" src="{_fmt(rel_out)}" alt="{_fmt(stem)}">' if status == "ok" and rel_out else ""
        rows.append(
            f'<article class="photo {"err" if status!="ok" else ""}">'
            f'<div class="thumb">{img}</div>'
            f'<b>{_fmt(os.path.basename(log.get("source","")))}</b> '
            f'<span class="badge {_fmt(status)}">{_fmt(status)}</span>'
            f'<p class="muted">XMP: {_fmt(log.get("xmp") or "—")}</p>'
            f'<p class="muted">renderer: {_fmt(log.get("renderer",""))}</p>'
            f'<p><small>applied: {_fmt(applied)}</small></p>'
            f'<p><small>unsupported: {_fmt(unsupported)}</small></p>'
            + (f'<p class="err">error: {_fmt(err)}</p>' if err else "")
            + f'<p><small>output: {_fmt(os.path.basename(out))}</small></p></article>'
        )
    claim = summary.get("claim", "")
    page = f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>photo-render</title>
<style>
 body{{font:15px system-ui;background:#17191c;color:#eee;margin:24px}}
 h1{{margin-bottom:4px}} .muted{{color:#aaa}} .err{{color:#ff8a8a}}
 .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;margin-top:12px}}
 .photo{{padding:10px;background:#222;border-radius:6px;overflow-wrap:anywhere}}
 .photo img{{width:100%;aspect-ratio:3/2;object-fit:contain;background:#111}}
 .photo.err{{border:1px solid #a33}} .badge{{color:#a7d7ff}} .badge.error{{color:#ff8a8a}} small{{color:#bbb}}
 .notice{{padding:10px;border:1px solid #555;border-radius:8px;background:#1e2126;margin:10px 0}}
</style>
<h1>photo-render</h1>
<p class="muted">renderer: {_fmt(summary.get("renderer",""))} | format: {_fmt(summary.get("format",""))}
 | quality: {_fmt(summary.get("jpeg_quality",""))} | color space: {_fmt(summary.get("color_space",""))}
 | max long edge: {_fmt(summary.get("max_long_edge") or "full")}</p>
<div class="notice"><b>{_fmt(summary.get("status",""))}</b> {_fmt(claim)}
<p>{_fmt(summary.get("honesty",""))}</p></div>
<p class="muted">{summary.get("counts",{}).get("ok",0)} ok | {summary.get("counts",{}).get("error",0)} error
| {len(logs)} image(s) | applied fields aggregate + per-image logs in logs/ | source files read-only</p>
<section class="grid">{''.join(rows)}</section></html>'''
    return page


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="photo-render",
        description="Local deterministic non-destructive renderer: apply existing XMP edits -> finished images.",
    )
    ap.add_argument("--source", required=True, help="source folder (RAW/JPEG/PNG/TIFF); read-only")
    ap.add_argument("--output", default=None, help="output folder (default <source>/photo-render)")
    ap.add_argument("--cull", default=None,
                    help="photo-cull folder (scores.json) or scores.json; render keepers; photo-develop output OK")
    ap.add_argument("--xmp", default=None,
                    help="explicit XMP sidecar FILE or DIR of *.xmp (prefer photo-develop <source>/photo-ai/xmp)")
    ap.add_argument("--sample", type=int, default=0, help="render only first N keepers/images; NOT a full-pipeline claim")
    ap.add_argument("--format", default=C.DEFAULT_FORMAT, choices=list(C.SUPPORTED_FORMATS),
                    help="output image format (default jpeg)")
    ap.add_argument("--jpeg-quality", type=int, default=C.DEFAULT_JPEG_QUALITY,
                    help=f"JPEG quality {C.MIN_JPEG_QUALITY}..{C.MAX_JPEG_QUALITY} (default {C.DEFAULT_JPEG_QUALITY})")
    ap.add_argument("--color-space", default=C.COLOR_SPACE_SRGB, choices=list(C.SUPPORTED_COLOR_SPACES),
                    help="output color space (only sRGB supported)")
    ap.add_argument("--max-long-edge", type=int, default=None,
                    help="downscale so the long edge is <= N px (default full resolution; never upscale)")
    ap.add_argument("--recursive", action="store_true", help="scan --source recursively (bounded; pruned)")
    ap.add_argument("--keep-pairs", action="store_true",
                    help="render BOTH halves of RAW+JPEG same-stem pairs (default renders once preferring RAW)")
    ap.add_argument("--emit-xmp", action="store_true",
                    help="copy applied source XMP verbatim to <output>/rendered-xmp/ (never overwrite source)")
    ap.add_argument("--renderer", default=C.RENDERER_AUTO, choices=list(C.SUPPORTED_RENDERERS),
                    help="renderer backend (default auto: LightCraft if present else builtin)")
    ap.add_argument("--lightcraft-cli", default=None,
                    help="explicit path to lightcraft-cli executable (reuse optional backend)")
    ap.add_argument("--require-xmp", action="store_true",
                    help="render only sources with a matching XMP sidecar; skip and report the rest "
                         "(use when a develop stage decided which frames are worth exporting)")
    return ap


def run(args: argparse.Namespace) -> int:
    source = os.path.abspath(args.source)
    if not os.path.isdir(source):
        raise RuntimeError(f"source folder not found: {source}")
    output = os.path.abspath(args.output or os.path.join(source, "photo-render"))
    rendered_dir = os.path.join(output, C.RENDERED_DIRNAME)
    xmp_out_dir = os.path.join(output, C.XMP_OUTPUT_COPIES_DIRNAME)
    logs_dir = os.path.join(output, C.LOGS_DIRNAME)
    os.makedirs(rendered_dir, exist_ok=True)
    os.makedirs(logs_dir, exist_ok=True)

    fmt = args.format
    jpeg_quality = max(C.MIN_JPEG_QUALITY, min(C.MAX_JPEG_QUALITY, int(args.jpeg_quality)))
    color_space = args.color_space
    max_long_edge = args.max_long_edge
    if max_long_edge is not None and max_long_edge <= 0:
        raise RuntimeError("--max-long-edge must be a positive integer")
    ext = C.FORMAT_EXT[fmt]

    # --- renderer selection ---------------------------------------------------
    lightcraft_cli = R.find_lightcraft_cli(args.lightcraft_cli)
    requested = args.renderer
    if requested == C.RENDERER_LIGHTCRAFT and not lightcraft_cli:
        raise RuntimeError(
            "renderer=lightcraft requested but lightcraft-cli was not found "
            "(use --lightcraft-cli PATH or set LIGHTCRAFT_CLI)")
    if requested == C.RENDERER_AUTO:
        backend = C.RENDERER_LIGHTCRAFT if lightcraft_cli else C.RENDERER_BUILTIN
    else:
        backend = requested
    renderer_label = (f"lightcraft-cli ({lightcraft_cli})" if backend == C.RENDERER_LIGHTCRAFT
                      else "builtin (photo-render deterministic subset)")

    # --- build work list ------------------------------------------------------
    index = build_index(source, args.recursive, output)
    work: List[Dict[str, Any]] = []   # {source, xmp_key_stem, record?}
    mode = "cull" if args.cull else "scan"

    if args.cull:
        scores = load_cull(args.cull)
        keepers = select_keepers(scores)
        total_keepers = len(keepers)
        for rec in keepers:
            src = resolve_cull_source(rec, source, index, args.recursive)
            if src is None:
                # keep a record so it's reported as an error, not silently dropped
                work.append({"source": os.path.join(source, str(rec.get("file", ""))),
                             "stem": os.path.splitext(os.path.basename(str(rec.get("file", ""))))[0],
                             "record": rec, "missing": True})
            else:
                stem = os.path.splitext(os.path.basename(src))[0]
                work.append({"source": src, "stem": stem, "record": rec, "missing": False})
    else:
        paths = scan_sources(source, args.recursive, output)
        paths = collapse_pairs(paths, args.keep_pairs)
        total_keepers = len(paths)
        for p in paths:
            stem = os.path.splitext(os.path.basename(p))[0]
            work.append({"source": p, "stem": stem, "record": None, "missing": False})

    # source dir for XMP discovery per item
    for item in work:
        item["source_dir"] = os.path.dirname(os.path.abspath(item["source"])) or source

    # --- sample N -------------------------------------------------------------
    sample = args.sample if args.sample and args.sample > 0 else None
    total_before_sample = len(work)
    if sample is not None:
        work = work[:sample]
    sample_mode = sample is not None

    # --- render ---------------------------------------------------------------
    logs: List[Dict[str, Any]] = []
    emitted_xmp: List[str] = []
    started = time.time()

    # Deterministic UNIQUE output stems (case-insensitive FS; flat output dirs;
    # keep-pairs / recursive same-stem sources must not overwrite each other).
    used_names: set = set()
    for item in work:
        base = item["stem"] or "image"
        uniq = base
        n = 1
        while uniq.casefold() in used_names:
            n += 1
            uniq = f"{base}-{n}"
        used_names.add(uniq.casefold())
        item["unique_stem"] = uniq

    for item in work:
        stem = item["unique_stem"]
        src = os.path.abspath(item["source"])
        output_path = os.path.join(rendered_dir, stem + ext)
        # never write output onto a source path
        if os.path.abspath(output_path) == src:
            output_path = os.path.join(rendered_dir, stem + ".rendered" + ext)

        if item.get("missing"):
            log = {
                "source": src, "xmp": None, "output": os.path.abspath(output_path),
                "renderer": renderer_label, "status": "error",
                "error": f"no source image found in {source} for cull record '{item['record'].get('file') if item['record'] else stem}'",
                "applied_fields": [], "unsupported_fields": [], "known_non_rendering_fields": [],
                "edits": {}, "notes": [],
            }
        else:
            xmp_path = xmp_apply.discover_xmp(
                src, xmp_arg=args.xmp, source_dir=item["source_dir"],
                output_dir=output, stem=stem)
            if args.require_xmp and not xmp_path:
                log = {
                    "source": src, "xmp": None, "output": os.path.abspath(output_path),
                    "renderer": renderer_label, "status": "skipped",
                    "error": None,
                    "skip_reason": "no matching XMP sidecar and --require-xmp set "
                                   "(the develop stage did not select this frame)",
                    "applied_fields": [], "unsupported_fields": [],
                    "known_non_rendering_fields": [], "edits": {}, "notes": [],
                }
            else:
                log = R.render_one(
                    source=src, xmp_path=xmp_path, output_path=output_path,
                    renderer=backend, fmt=fmt, jpeg_quality=jpeg_quality,
                    color_space=color_space, max_long_edge=max_long_edge,
                    lightcraft_cli=lightcraft_cli)
                if log["status"] == "ok" and args.emit_xmp:
                    copied = emit_xmp_copy(log.get("xmp"), xmp_out_dir, stem)
                    if copied:
                        log["emitted_xmp"] = copied
                        emitted_xmp.append(copied)

        # per-image log (deterministic)
        log_path = os.path.join(logs_dir, stem + ".json")
        _write_json(log_path, log)
        log["log"] = os.path.abspath(log_path)
        logs.append(log)

    # --- summary --------------------------------------------------------------
    ok = sum(1 for l in logs if l["status"] == "ok")
    skipped = sum(1 for l in logs if l["status"] == "skipped")
    err = sum(1 for l in logs if l["status"] not in ("ok", "skipped"))
    applied_agg: Dict[str, int] = {}
    unsupported_agg: Dict[str, int] = {}
    unsupported_set = set()
    for l in logs:
        for f in l.get("applied_fields", []):
            applied_agg[f] = applied_agg.get(f, 0) + 1
        for f in l.get("unsupported_fields", []):
            unsupported_agg[f] = unsupported_agg.get(f, 0) + 1
            unsupported_set.add(f)

    if sample_mode:
        status = "sample"
        claim = (f"SAMPLE MODE (--sample {sample}): rendered first {len(work)} of "
                 f"{total_before_sample}; NOT a full-pipeline success claim; "
                 f"run without --sample for a full render.")
    elif err == 0:
        status = "ok"
        claim = f"full render: {ok} image(s) rendered; no per-image errors."
        if skipped:
            claim += f" {skipped} image(s) skipped for lack of an XMP sidecar (--require-xmp)."
    elif ok == 0:
        status = "error"
        claim = f"no image rendered; {err} error(s)."
    else:
        status = "partial"
        claim = f"partial render: {ok} ok, {err} error(s)."

    summary: Dict[str, Any] = {
        "schema_version": C.SCHEMA_VERSION,
        "tool": "photo-render",
        "status": status,
        "claim": claim,
        "sample_mode": sample_mode,
        "full_pipeline_claim": (not sample_mode) and err == 0,
        "mode": mode,
        "source": source,
        "output": output,
        "rendered_dir": rendered_dir,
        "xmp_arg": os.path.abspath(args.xmp) if args.xmp else None,
        "cull": os.path.abspath(args.cull) if args.cull else None,
        "renderer": renderer_label,
        "renderer_backend": backend,
        "lightcraft_cli": lightcraft_cli if backend == C.RENDERER_LIGHTCRAFT else None,
        "format": fmt,
        "jpeg_quality": jpeg_quality,
        "color_space": color_space,
        "max_long_edge": max_long_edge,
        "recursive": bool(args.recursive),
        "keep_pairs": bool(args.keep_pairs),
        "emit_xmp": bool(args.emit_xmp),
        "require_xmp": bool(args.require_xmp),
        "total_candidates": total_before_sample,
        "total_keepers": total_keepers,
        "sample": sample,
        "counts": {"total": len(logs), "ok": ok, "error": err, "skipped": skipped,
                   "applied_field_instances": sum(applied_agg.values()),
                   "unsupported_field_instances": sum(unsupported_agg.values())},
        "applied_fields": dict(sorted(applied_agg.items())),
        "unsupported_fields": sorted(unsupported_set),
        "unsupported_field_counts": dict(sorted(unsupported_agg.items())),
        "emitted_xmp": sorted(emitted_xmp),
        "images": logs,
        "honesty": ("Applies ONLY already-present non-destructive XMP edits. No style profiles, no learned "
                    "styles, no retouching, no network, originals read-only. Unsupported XMP fields are "
                    "reported, never silently ignored. No Adobe Lightroom / Capture One / Aftershoot pixel "
                    "parity; builtin renderer is a documented approximation; LightCraft is not Adobe."),
        "elapsed_seconds": round(time.time() - started, 3),
    }
    _write_json(os.path.join(output, C.SUMMARY_FILENAME), summary)
    with open(os.path.join(output, C.REPORT_FILENAME), "w", encoding="utf-8") as fh:
        fh.write(build_report(summary, logs, output))

    # console summary (stable; nothing secret)
    print(json.dumps({k: summary[k] for k in (
        "tool", "status", "claim", "sample_mode", "full_pipeline_claim", "renderer",
        "rendered_dir", "counts", "unsupported_fields")}, ensure_ascii=False, indent=2))
    return 0 if err == 0 else 2


def _write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def main(argv: Optional[List[str]] = None) -> int:
    # CPU-only guarantee before importing pixel libraries (set in config).
    for key, val in C.CPU_ENV.items():
        os.environ.setdefault(key, val)
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        return run(args)
    except RuntimeError as exc:
        print(f"photo-render: error: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"photo-render: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
