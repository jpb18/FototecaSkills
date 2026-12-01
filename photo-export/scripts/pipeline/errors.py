"""Error types for photo-export. Clear, per-stage, no silent failure."""
from __future__ import annotations


class PhotoExportError(Exception):
    """Base error. Message is safe to print (no secrets)."""


class ToolMissingError(PhotoExportError):
    """A required tool / sibling script / executable is missing."""


class StageError(PhotoExportError):
    """A pipeline stage failed; message names the stage and the cause."""

    def __init__(self, stage: str, message: str, *, returncode: int | None = None,
                 stdout: str = "", stderr: str = ""):
        self.stage = stage
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        full = f"[stage={stage}] {message}"
        if returncode is not None:
            full += f" (returncode={returncode})"
        super().__init__(full)
