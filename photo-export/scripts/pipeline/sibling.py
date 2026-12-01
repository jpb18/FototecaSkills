"""Locate sibling skill scripts and invoke their EXACT documented CLI.

We never reimplement sibling logic. We never invent sibling flags. We invoke
`python <sibling>/scripts/run_pipeline.py ...` as a subprocess. CPU-only env.
No network. Paths are passed as argv (never a shell); Windows paths with spaces
are safe. A missing tool / sibling script / python raises ToolMissingError.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

from . import config as C
from .errors import ToolMissingError, StageError


@dataclass
class StageResult:
    stage: str
    returncode: int
    stdout: str
    stderr: str
    cmd: list[str]


def python_executable() -> str:
    """The current Python interpreter (fallback: `python` on PATH)."""
    exe = sys.executable
    if exe and os.path.isfile(exe):
        return exe
    found = shutil.which("python") or shutil.which("python3") or shutil.which("python.exe")
    if found:
        return found
    raise ToolMissingError("python executable not found (no sys.executable; nothing on PATH)")


def skill_root() -> str:
    """This skill's root directory (parent of scripts/)."""
    here = os.path.dirname(os.path.abspath(__file__))           # .../scripts/pipeline
    return os.path.dirname(os.path.dirname(here))               # .../<skill-root>


def skills_root() -> str:
    """Directory containing sibling skills. Env override OPENCODE_SKILLS_DIR."""
    env = os.environ.get(C.SKILLS_ROOT_ENV)
    if env:
        root = os.path.abspath(env)
        if not os.path.isdir(root):
            raise ToolMissingError(f"{C.SKILLS_ROOT_ENV} set but not a directory: {root}")
        return root
    return os.path.dirname(skill_root())


def sibling_script(skill_dirname: str) -> str:
    """Absolute path to a sibling skill's scripts/run_pipeline.py. Clear error if missing."""
    root = os.path.join(skills_root(), skill_dirname)
    script = os.path.join(root, C.RUN_PIPELINE_REL.replace("/", os.sep))
    if not os.path.isdir(root):
        raise ToolMissingError(f"sibling skill not found: {root} (expected directory '{skill_dirname}')")
    if not os.path.isfile(script):
        raise ToolMissingError(f"sibling tool not found: {script} (cannot run '{skill_dirname}')")
    return os.path.abspath(script)


LIGHTCRAFT_SEARCH_DIRS = (
    r"C:\Program Files\LightCraft",
    r"C:\Program Files (x86)\LightCraft",
    os.path.join(os.path.expanduser("~"), ".config", "lightcraft"),
    os.path.join(os.path.expanduser("~"), "AppData", "Local", "LightCraft"),
)


def find_lightcraft_cli(explicit: str | None = None) -> str | None:
    """Locate lightcraft-cli (explicit path, LIGHTCRAFT_CLI env, PATH, common dirs).

    No network and no registry: the same deterministic order photo-render uses, so
    both skills agree on which renderer produces the pixels.
    """
    if explicit:
        path = os.path.abspath(explicit)
        return path if os.path.isfile(path) else None
    env = os.environ.get("LIGHTCRAFT_CLI")
    if env and os.path.isfile(os.path.abspath(env)):
        return os.path.abspath(env)
    for name in ("lightcraft-cli.exe", "lightcraft-cli"):
        found = shutil.which(name)
        if found:
            return found
    for directory in LIGHTCRAFT_SEARCH_DIRS:
        for name in ("lightcraft-cli.exe", "lightcraft-cli"):
            path = os.path.join(directory, name)
            if os.path.isfile(path):
                return path
    return None


def neutral_profile_path() -> str:
    """Shipped read-only neutral style profile inside THIS skill."""
    path = os.path.join(skill_root(), C.NEUTRAL_PROFILE_REL.replace("/", os.sep))
    if not os.path.isfile(path):
        raise ToolMissingError(f"bundled neutral profile not found: {path}")
    return os.path.abspath(path)


def _cpu_env(extra: dict | None = None) -> dict:
    env = os.environ.copy()
    for k, v in C.CPU_ENV.items():
        env.setdefault(k, v)
    # never write .pyc / __pycache__ inside sibling skills (no sibling modification)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Never let any layer reach the network implicitly via these tools; siblings
    # are local-only. We do not set proxies. We do not pass secrets.
    if extra:
        env.update(extra)
    return env


def _format_cmd(cmd: list[str]) -> str:
    return " ".join(ps_quote(part) for part in cmd)


def ps_quote(value: str) -> str:
    """PowerShell single-quote a token (safe for spaces/specials)."""
    return "'" + str(value).replace("'", "''") + "'"


def run_stage(stage: str, cmd: list[str], *, python: str | None = None,
              lightcraft_cli: str | None = None) -> StageResult:
    """Run a sibling stage subprocess. Capture output. Do NOT shell."""
    extra_env = {}
    if lightcraft_cli:
        extra_env["LIGHTCRAFT_CLI"] = os.path.abspath(lightcraft_cli)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=_cpu_env(extra_env),
            check=False,
        )
    except FileNotFoundError as exc:
        raise ToolMissingError(f"[stage={stage}] cannot execute {cmd[0]!r}: {exc}") from exc
    except OSError as exc:
        raise StageError(stage, f"failed to launch {cmd[0]!r}: {exc}") from exc
    return StageResult(stage=stage, returncode=proc.returncode,
                       stdout=proc.stdout or "", stderr=proc.stderr or "", cmd=cmd)


def stage_failure(result: StageResult, message: str) -> StageError:
    """Build a clear per-stage error including captured output (trimmed, no secrets)."""
    out = (result.stdout or "").strip()
    err = (result.stderr or "").strip()
    tail = []
    if err:
        tail.append("stderr: " + err[-1500:])
    if out:
        tail.append("stdout: " + out[-1500:])
    msg = message
    if tail:
        msg += "\n" + "\n".join(tail)
    return StageError(result.stage, msg, returncode=result.returncode,
                      stdout=result.stdout, stderr=result.stderr)
