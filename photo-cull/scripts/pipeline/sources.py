"""Discover Sony RAW and JPEG captures and provide an analysis image."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import cv2
import numpy as np
import rawpy


def captures(root: Path, recursive: bool, excluded: set[Path]):
    pairs = {}
    for folder, dirs, names in os.walk(root):
        directory = Path(folder)
        dirs[:] = sorted(d for d in dirs if recursive
                         and len(directory.relative_to(root).parts) < 12
                         and not d.startswith(".")
                         and d.casefold() not in {"export", "out", "photo-ai", "photo-compose", "pre-cull-report"}
                         and not (directory / d).is_symlink()
                         and (directory / d).resolve() not in excluded)
        for name in sorted(names, key=lambda n: (n.casefold(), n)):
            path = directory / name
            suffix = path.suffix.casefold()
            if suffix not in {".jpg", ".jpeg", ".arw"} or not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(root)
            key = (relative.parent, relative.stem.casefold())
            kind = "raw" if suffix == ".arw" else "jpeg"
            pairs.setdefault(key, {}).setdefault(kind, relative)
    reserved = {next(iter(pair.values())).stem.casefold() for (parent, _), pair in pairs.items()
                if parent == Path(".")}
    for pair in pairs.values():
        file = pair.get("jpeg") or pair["raw"]
        asset_id = file.stem
        if file.parent != Path("."):
            digest = hashlib.sha256(file.with_suffix("").as_posix().encode()).hexdigest()[:16]
            asset_id = f"{file.stem[:80]}-{digest}"
            while asset_id.casefold() in reserved:
                asset_id += "-2"
            reserved.add(asset_id.casefold())
        yield file, pair.get("raw"), asset_id


def raw_proxy(path: Path, output: Path, width: int) -> str:
    with rawpy.imread(str(path)) as raw:
        try:
            thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                image = cv2.imdecode(np.frombuffer(thumb.data, dtype=np.uint8), cv2.IMREAD_COLOR)
            else:
                image = cv2.cvtColor(thumb.data, cv2.COLOR_RGB2BGR)
        except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
            image = None
        if image is None or image.shape[1] < width // 2:
            image = cv2.cvtColor(raw.postprocess(half_size=True, use_camera_wb=True), cv2.COLOR_RGB2BGR)
    if image.shape[1] > width:
        height = max(1, round(image.shape[0] * width / image.shape[1]))
        image = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
    output.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output), image, [cv2.IMWRITE_JPEG_QUALITY, 96]):
        raise OSError(f"could not write RAW proxy: {output}")
    return str(output)
