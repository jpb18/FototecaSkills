"""Copy final rendered images (and optional extras) into <parent>/Export.

Rules (read directly + inferred from task wording, stated honestly):
  * <parent> = os.path.abspath(<source>)
  * export_dir default = <parent>/Export  (name exactly "Export"); --export-dir overrides
  * COPY, never move; originals read-only; no source EXIF/XMP rewrite
  * nothing else written into <parent>; all intermediates stay under <WORK>
  * stable order (sorted, case-insensitive, then name); deterministic unique names
  * don't overwrite existing Export files unless --overwrite-export
  * collision -> name-2.ext, name-3.ext, ... (also against names added this run)
  * only: final rendered images + optional render-summary + optional report +
    optional export-summary.json manifest + optional emitted XMP
  * no-op if already inside Export (don't nest Export inside Export; don't
    re-copy something already inside export_dir; don't act on a parent already
    inside an 'Export' directory); work dir never inside Export
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field

from . import config as C


@dataclass
class ExportResult:
    export_dir: str
    images: list[str] = field(default_factory=list)
    render_summary: str | None = None
    report: str | None = None
    emitted_xmp: list[str] = field(default_factory=list)
    no_op: bool = False
    overwrite: bool = False
    counts: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "export_dir": self.export_dir,
            "images": list(self.images),
            "render_summary": self.render_summary,
            "report": self.report,
            "emitted_xmp": list(self.emitted_xmp),
            "no_op": self.no_op,
            "overwrite": self.overwrite,
            "counts": dict(self.counts),
        }


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


def is_within(child: str, parent: str) -> bool:
    """True if `child` == `parent` or `child` is inside `parent`."""
    try:
        c = _norm(child)
        p = _norm(parent)
        return os.path.commonpath([c, p]) == p
    except (ValueError, OSError):
        return False


def named_ancestor(p: str, name: str) -> bool:
    """True if `p` itself or any ancestor directory is named `name` (case-insensitive)."""
    cur = os.path.abspath(p)
    target = os.path.normcase(name)
    while True:
        if os.path.normcase(os.path.basename(cur)) == target:
            return True
        nxt = os.path.dirname(cur)
        if nxt == cur:
            return False
        cur = nxt


def _stable_sorted(paths: list[str]) -> list[str]:
    return sorted(paths, key=lambda p: (os.path.basename(p).casefold(), os.path.basename(p)))


def _unique_dest(export_dir: str, name: str, *, overwrite: bool, reserved: set) -> str:
    """Pick destination path; collision -> name-2.ext; honor overwrite."""
    stem, ext = os.path.splitext(name)
    if overwrite:
        # still avoid clobbering a name we've already written THIS run
        candidate = name
        n = 1
        while os.path.normcase(candidate) in reserved:
            n += 1
            candidate = f"{stem}-{n}{ext}"
        reserved.add(os.path.normcase(candidate))
        return os.path.join(export_dir, candidate)
    candidate = name
    n = 1
    existing = {os.path.normcase(x) for x in os.listdir(export_dir)} if os.path.isdir(export_dir) else set()
    while os.path.normcase(candidate) in reserved or os.path.normcase(candidate) in existing:
        n += 1
        candidate = f"{stem}-{n}{ext}"
    reserved.add(os.path.normcase(candidate))
    return os.path.join(export_dir, candidate)


def _copy_into(src: str, export_dir: str, name: str, *, overwrite: bool, reserved: set) -> str:
    dest = _unique_dest(export_dir, name, overwrite=overwrite, reserved=reserved)
    # never overwrite a source; dest is inside export_dir, src never is
    if _norm(dest) == _norm(src):
        raise RuntimeError(f"refusing to copy onto source: {src}")
    shutil.copyfile(src, dest)   # bytes verbatim; no metadata/timestamps; originals untouched
    return os.path.abspath(dest)


def rendered_images(rendered_dir: str) -> list[str]:
    """Stable list of finished image files inside <WORK>/photo-render/rendered."""
    if not os.path.isdir(rendered_dir):
        return []
    out = []
    for name in os.listdir(rendered_dir):
        p = os.path.join(rendered_dir, name)
        if os.path.isfile(p) and os.path.splitext(name)[1].lower() in C.RENDERED_IMAGE_EXTS:
            out.append(os.path.abspath(p))
    return _stable_sorted(out)


def emitted_xmp_files(xmp_dir: str) -> list[str]:
    if not os.path.isdir(xmp_dir):
        return []
    out = [os.path.abspath(os.path.join(xmp_dir, n)) for n in os.listdir(xmp_dir)
           if n.lower().endswith(".xmp") and os.path.isfile(os.path.join(xmp_dir, n))]
    return _stable_sorted(out)


def compute_export_dir(parent: str, export_dir_override: str | None) -> str:
    if export_dir_override:
        return os.path.abspath(export_dir_override)
    return os.path.join(parent, C.EXPORT_DIRNAME)


def listed_artifacts(records: list[dict], field: str, directory: str,
                     extensions: tuple[str, ...]) -> list[str]:
    """Validate successful render outputs before copying any of them."""
    paths = []
    for row in records:
        path = row.get(field)
        if not path and field == "emitted_xmp":
            continue
        if (not isinstance(path, str) or not is_within(path, directory)
                or not is_within(os.path.realpath(path), os.path.realpath(directory))
                or os.path.splitext(path)[1].lower() not in extensions
                or not os.path.isfile(path)):
            raise ValueError(f"invalid render artifact ({field}): {path!r}")
        paths.append(os.path.abspath(path))
    return _stable_sorted(set(paths))


def export_rendered(rendered_dir: str, rendered_xmp_dir: str, render_summary_path: str | None,
                    render_report_path: str | None, export_dir: str, *,
                    parent: str, work_dir: str, overwrite: bool, emit_xmp: bool,
                    copy_summary: bool = True, copy_report: bool = True,
                    source_parent_named_export_noop: bool = False,
                    render_records: list[dict] | None = None) -> ExportResult:
    """Copy finished rendered images + optional extras into export_dir. Honors no-op rules."""
    rendered_dir = os.path.abspath(rendered_dir)
    export_dir = os.path.abspath(export_dir)

    result = ExportResult(export_dir=export_dir, overwrite=overwrite)

    if render_records is None:
        images = rendered_images(rendered_dir)
        emitted = emitted_xmp_files(rendered_xmp_dir) if emit_xmp else []
    else:
        images = listed_artifacts(render_records, "output", rendered_dir, C.RENDERED_IMAGE_EXTS)
        emitted = (listed_artifacts(render_records, "emitted_xmp", rendered_xmp_dir, (".xmp",))
                   if emit_xmp else [])

    # ---- no-op rules -------------------------------------------------------
    # no-op if already inside Export; don't re-copy something already in export_dir;
    # don't nest Export inside Export.
    if source_parent_named_export_noop:
        result.no_op = True
    if is_within(rendered_dir, export_dir):
        result.no_op = True
    if os.path.normcase(os.path.basename(export_dir)) == os.path.normcase(C.EXPORT_DIRNAME) and \
       named_ancestor(parent, C.EXPORT_DIRNAME) and not is_within(rendered_dir, export_dir):
        # parent itself already inside an Export tree; don't create nested Export
        result.no_op = True

    if result.no_op:
        result.counts = {"images": 0, "emitted_xmp": 0}
        return result

    os.makedirs(export_dir, exist_ok=True)
    reserved: set = set()

    for img in images:
        dest = _copy_into(img, export_dir, os.path.basename(img), overwrite=overwrite, reserved=reserved)
        result.images.append(dest)

    if copy_summary and render_summary_path and os.path.isfile(render_summary_path):
        result.render_summary = _copy_into(render_summary_path, export_dir,
                                           C.RENDER_SUMMARY_OUTNAME, overwrite=overwrite, reserved=reserved)
    if copy_report and render_report_path and os.path.isfile(render_report_path):
        result.report = _copy_into(render_report_path, export_dir,
                                   C.REPORT_OUTNAME, overwrite=overwrite, reserved=reserved)
    for x in emitted:
        result.emitted_xmp.append(_copy_into(x, export_dir, os.path.basename(x),
                                             overwrite=overwrite, reserved=reserved))

    result.counts = {
        "images": len(result.images),
        "emitted_xmp": len(result.emitted_xmp),
        "rendered_found": len(images),
    }
    return result
