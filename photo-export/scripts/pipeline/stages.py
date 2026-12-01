"""Build + run sibling stage commands. EXACT documented sibling CLI; no invented flags."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from . import config as C
from . import sibling
from .errors import StageError, ToolMissingError


@dataclass
class StageOutcome:
    stage: str
    status: str                      # completed | reused | skipped | sample | completed_with_errors
    returncode: int | None = None
    command: list[str] = field(default_factory=list)
    output_dir: str | None = None
    notes: list[str] = field(default_factory=list)
    errors: list = field(default_factory=list)
    reused_artifacts: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {
            "stage": self.stage,
            "status": self.status,
            "returncode": self.returncode,
            "output_dir": self.output_dir,
            "notes": list(self.notes),
            "errors": list(self.errors),
            "reused_artifacts": list(self.reused_artifacts),
        }
        if self.command:
            d["command"] = sibling._format_cmd(self.command)
        if self.extra:
            d["extra"] = self.extra
        return d


def _abs(p: str) -> str:
    return os.path.abspath(p)


# --------------------------------------------------------------------------- #
# photo-cull
# --------------------------------------------------------------------------- #
def cull_command(python: str, source: str, out_dir: str, *, no_faces: bool,
                 recursive: bool, export_dir: str) -> list[str]:
    script = sibling.sibling_script(C.PHOTO_CULL_DIR)
    cmd = [python, script, "--source", _abs(source), "--output", _abs(out_dir)]
    if no_faces:
        cmd.append("--no-faces")
    if recursive:
        cmd += ["--recursive", "--exclude-dir", export_dir]
    return cmd


def run_cull(python: str, source: str, out_dir: str, **options) -> StageOutcome:
    cmd = cull_command(python, source, out_dir, **options)
    res = sibling.run_stage("cull", cmd)
    if res.returncode != 0:
        raise sibling.stage_failure(res, "photo-cull failed")
    return StageOutcome(stage="cull", status="completed", returncode=res.returncode,
                        command=cmd, output_dir=_abs(out_dir))


# --------------------------------------------------------------------------- #
# photo-develop
# --------------------------------------------------------------------------- #
def run_develop(python: str, source: str, cull_dir: str, out_dir: str, *,
                sample: int, no_previews: bool, profile_path: str,
                lightcraft_cli: str | None = None, builtin: bool = False) -> StageOutcome:
    script = sibling.sibling_script(C.PHOTO_DEVELOP_DIR)
    cmd = [python, script,
           "--source", _abs(source),
           "--cull", _abs(cull_dir),
           "--output", _abs(out_dir),
           # documented sibling flag; read-only neutral profile shipped with this
           # skill => no style learning + no style written. NOT --adjacent-sidecars.
           "--profile", _abs(profile_path)]
    if builtin:
        cmd.append("--no-lightcraft")
    elif lightcraft_cli:
        # same renderer for identity baseline and preview, so the sidecar curve
        # is calibrated to the renderer that produces the export
        cmd += ["--lightcraft-cli", _abs(lightcraft_cli)]
    if sample and sample > 0:
        cmd += ["--sample", str(int(sample))]
    if no_previews:
        cmd.append("--no-previews")
    res = sibling.run_stage("develop", cmd, lightcraft_cli=lightcraft_cli)
    status = "sample" if (sample and sample > 0) else "completed"
    # photo-develop returns 1 on per-image errors (e.g. matching ARW missing) yet
    # still writes XMP for images that have ARW. We surface errors; never silent.
    errors = []
    notes = []
    if res.returncode != 0:
        errors.append({"returncode": res.returncode,
                       "stderr_tail": (res.stderr or "").strip()[-800:],
                       "stdout_tail": (res.stdout or "").strip()[-800:]})
        meta = _read_json(os.path.join(_abs(out_dir), C.METADATA_FILENAME))
        if isinstance(meta, dict):
            errors.extend(meta.get("errors") or [])
            notes.append("photo-develop reported per-image errors; surfaced, not silently dropped")
        status = "completed_with_errors"
        # If photo-develop produced no output at all, that's a hard stage failure.
        if not os.path.isdir(_abs(out_dir)) or not os.listdir(_abs(out_dir)):
            raise sibling.stage_failure(res, "photo-develop produced no output")
    return StageOutcome(stage="develop", status=status, returncode=res.returncode,
                        command=cmd, output_dir=_abs(out_dir), errors=errors, notes=notes)


def compose_command(python: str, source: str, cull_dir: str, out_dir: str, xmp_dir: str,
                    *, no_faces: bool, recursive: bool, sample: int) -> list[str]:
    cmd = [python, sibling.sibling_script(C.PHOTO_COMPOSE_DIR), "compose",
           "--source", source, "--cull", cull_dir, "--output", out_dir,
           "--merged-develop", xmp_dir, "--automatic"]
    if no_faces:
        cmd.append("--no-faces")
    if recursive:
        cmd.append("--recursive")
    if sample:
        cmd += ["--sample", str(sample)]
    return cmd


def run_compose(cmd: list[str], out_dir: str) -> StageOutcome:
    res = sibling.run_stage("compose", cmd)
    if res.returncode:
        raise sibling.stage_failure(res, "photo-compose failed")
    return StageOutcome(stage="compose", status="completed", returncode=res.returncode,
                        command=cmd, output_dir=out_dir)

# --------------------------------------------------------------------------- #
# photo-render
# --------------------------------------------------------------------------- #
def run_render(python: str, source: str, cull_dir: str, xmp_dir: str, out_dir: str, *,
               sample: int, fmt: str, jpeg_quality: int, max_long_edge: int | None,
               recursive: bool, keep_pairs: bool, emit_xmp: bool, renderer: str,
               lightcraft_cli: str | None, require_xmp: bool = False) -> StageOutcome:
    script = sibling.sibling_script(C.PHOTO_RENDER_DIR)
    cmd = [python, script,
           "--source", _abs(source),
           "--cull", _abs(cull_dir),
           "--xmp", _abs(xmp_dir),
           "--output", _abs(out_dir),
           "--format", fmt,
           "--jpeg-quality", str(int(jpeg_quality)),
           "--renderer", renderer]
    if sample and sample > 0:
        cmd += ["--sample", str(int(sample))]
    if max_long_edge is not None:
        cmd += ["--max-long-edge", str(int(max_long_edge))]
    if recursive:
        cmd.append("--recursive")
    if keep_pairs:
        cmd.append("--keep-pairs")
    if emit_xmp:
        cmd.append("--emit-xmp")
    if require_xmp:
        cmd.append("--require-xmp")
    if lightcraft_cli:
        cmd += ["--lightcraft-cli", _abs(lightcraft_cli)]
    # NOTE: sRGB is photo-render's only color space; we never pass anything else.
    res = sibling.run_stage("render", cmd, lightcraft_cli=lightcraft_cli)
    status = "sample" if (sample and sample > 0) else "completed"
    summary = _read_json(os.path.join(_abs(out_dir), C.SUMMARY_FILENAME))
    errors = []
    # photo-render returns 2 on any per-image error; 1 on fatal. We read summary.
    if res.returncode not in (0, 2):
        raise sibling.stage_failure(res, "photo-render failed fatally")
    if isinstance(summary, dict):
        if summary.get("status") == "sample":
            status = "sample"
        err_count = (summary.get("counts") or {}).get("error", 0)
        if err_count:
            errors = [img for img in summary.get("images", []) if img.get("status") != "ok"]
            status = "sample" if status == "sample" else "completed_with_errors"
    elif res.returncode == 2:
        status = "completed_with_errors"
    return StageOutcome(stage="render", status=status, returncode=res.returncode,
                        command=cmd, output_dir=_abs(out_dir), errors=errors)


# --------------------------------------------------------------------------- #
def _read_json(path: str):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def require_file(path: str, what: str, stage: str) -> None:
    if not os.path.isfile(path):
        raise StageError(stage, f"required {what} not found: {path}")


def load_scores(scores_path: str, stage: str = "cull") -> list:
    if not os.path.isfile(scores_path):
        raise StageError(stage, f"scores.json not found: {scores_path}")
    try:
        with open(scores_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        raise StageError(stage, f"malformed scores.json at {scores_path}: {exc}") from exc
    except OSError as exc:
        raise StageError(stage, f"cannot read scores.json at {scores_path}: {exc}") from exc
    if not isinstance(data, list):
        raise StageError(stage, f"malformed scores.json (not a list) at {scores_path}")
    return data


def keepers_from_scores(scores: list, stage: str = "cull") -> list:
    keepers = [r for r in scores if isinstance(r, dict) and r.get("is_keeper") is True
               and r.get("category") in (None, "KEEP", "REVIEW")]
    if not keepers:
        raise StageError(stage, "no keepers: no eligible group leaders in scores.json")
    return keepers
