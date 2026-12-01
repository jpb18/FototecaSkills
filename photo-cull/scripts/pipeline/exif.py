"""EXIF extraction for JPEG (via exifread) and ARW (minimal TIFF parser).

The JPEG is the reliable source (it carries the full EXIF). The ARW is
parsed best-effort so the raw file is also "inspected"; if parsing fails we
simply return an empty dict and never raise.
"""
from __future__ import annotations

import io
import struct
from contextlib import redirect_stderr
from typing import Any, Dict, Optional

import exifread


# --- JPEG -------------------------------------------------------------------

def extract_exif_jpeg(path: str) -> Dict[str, Any]:
    """Extract EXIF tags from a JPEG file using exifread."""
    try:
        with open(path, "rb") as f:
            # exifread prints "Possibly corrupted field ..." warnings to stderr;
            # suppress them so they don't pollute the output or break shell
            # exit codes.
            with redirect_stderr(io.StringIO()):
                tags = exifread.process_file(f, details=True)
    except Exception:
        return {}
    out: Dict[str, Any] = {}
    for key, val in tags.items():
        # exifread returns ExifTags values; convert to plain strings.
        if key in ("Image Width", "Image Length"):
            continue
        try:
            out[key] = str(val)
        except Exception:
            out[key] = repr(val)
    return out


# --- ARW (TIFF) -------------------------------------------------------------

# TIFF tag -> friendly name (subset we care about).
EXIF_TAGS = {
    0x9003: "DateTimeOriginal",
    0x9004: "DateTimeDigitized",
    0x9005: "ExposureTime",
    0x9006: "FNumber",
    0x9007: "ExposureProgram",
    0x9008: "MeteringMode",
    0x9009: "CameraOrientation",
    0x900A: "Flash",
    0x900B: "FocalLength",
    0x9010: "SubjectDistanceToCamera",
    0x9013: "ISOSpeedRatings",
    0x9014: "Lens",
    0x9015: "LensModel",
    0x9018: "LensModel2",
}
MAIN_TAGS = {
    0x010F: "Make",
    0x0110: "Model",
    0x0111: "Manufacturer",
    0x0112: "SerialNumber",
    0x0116: "Software",
    0x8769: "ExifOffset",
    0x9003: "DateTimeOriginal",
}


def _read_ifd(data: bytes, offset: int, endian: str) -> Dict[int, Any]:
    """Read one IFD. Returns {tag: (type, count, value_bytes_or_offset)}."""
    entries: Dict[int, Any] = {}
    try:
        (count,) = struct.unpack_from(endian + "H", data, offset)
    except Exception:
        return entries
    pos = offset + 2
    for _ in range(count):
        if pos + 12 > len(data):
            break
        try:
            tag, typ, cnt = struct.unpack_from(endian + "HHI", data, pos)
            val_field = data[pos + 8: pos + 16]
        except Exception:
            break
        entries[tag] = (typ, cnt, val_field)
        pos += 12
    return entries


def _read_value(data: bytes, typ: int, cnt: int, val_field: bytes, offset: int, endian: str) -> Any:
    """Resolve an IFD entry value to a Python object (best effort)."""
    size = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 8, 7: 1, 8: 1, 9: 2, 10: 4, 11: 4, 12: 8}.get(typ, 1)
    total = size * cnt
    if total <= 4:
        buf = val_field[:total]
    else:
        # For large values, val_field holds an offset from the IFD start.
        try:
            (off,) = struct.unpack_from(endian + "I", val_field, 0)
        except Exception:
            return None
        off = offset + off
        if off + total > len(data):
            return None
        buf = data[off: off + total]
    try:
        if typ == 2:  # ASCII
            return buf.decode("ascii", "replace").rstrip("\x00")
        if typ in (1, 8):
            return buf[0] if cnt == 1 else list(buf[:cnt])
        if typ in (3, 9):
            fmt = endian + ("h" if typ == 9 else "H") * cnt
            return struct.unpack(fmt, buf)[:cnt]
        if typ in (4, 10):
            fmt = endian + ("i" if typ == 10 else "I") * cnt
            return struct.unpack(fmt, buf)[:cnt]
        if typ in (5, 6):
            nums = struct.unpack(endian + "I" * (cnt * 2), buf)
            return [(nums[i], nums[i + 1]) for i in range(0, cnt * 2, 2)]
        if typ == 11:
            fmt = endian + "f" * cnt
            return struct.unpack(fmt, buf)[:cnt]
        if typ == 12:
            fmt = endian + "d" * cnt
            return struct.unpack(fmt, buf)[:cnt]
        if typ == 7:
            return buf[:cnt].hex()
        return buf[:total].hex()
    except Exception:
        return None


def extract_exif_arw(path: str) -> Dict[str, Any]:
    """Best-effort EXIF extraction from a Sony ARW (TIFF) file."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception:
        return {}
    if len(data) < 8:
        return {}
    if data[:2] == b"II":
        endian = "<"
    elif data[:2] == b"MM":
        endian = ">"
    else:
        return {}
    try:
        (magic,) = struct.unpack_from(endian + "H", data, 2)
        (ifd_off,) = struct.unpack_from(endian + "I", data, 4)
    except Exception:
        return {}
    if magic != 42:
        return {}

    out: Dict[str, Any] = {}

    def store(tag: int, name: str, raw: Any) -> None:
        if raw is None:
            return
        if isinstance(raw, tuple):  # rational
            n, d = raw
            if d and d != 1:
                out[name] = f"{n}/{d}"
            else:
                out[name] = str(n)
        elif isinstance(raw, (list, tuple)):
            out[name] = str(raw[0]) if raw else ""
        else:
            out[name] = str(raw)

    try:
        # Main IFD
        main = _read_ifd(data, ifd_off, endian)
        for tag, (typ, cnt, val) in main.items():
            if tag == 0x8769:  # ExifOffset
                raw = _read_value(data, typ, cnt, val, ifd_off, endian)
                if isinstance(raw, (int,)) :
                    out["_exif_ifd"] = raw
            else:
                name = MAIN_TAGS.get(tag)
                if name:
                    raw = _read_value(data, typ, cnt, val, ifd_off, endian)
                    store(tag, name, raw)

        # EXIF sub-IFD
        exif_off = out.pop("_exif_ifd", None)
        if exif_off:
            exif = _read_ifd(data, exif_off, endian)
            for tag, (typ, cnt, val) in exif.items():
                name = EXIF_TAGS.get(tag)
                if name:
                    raw = _read_value(data, typ, cnt, val, exif_off, endian)
                    store(tag, name, raw)
    except Exception:
        return {}
    return out


def get_exif(jpeg_path: str, arw_path: Optional[str] = None) -> Dict[str, Any]:
    """Merge EXIF from JPEG (primary) and ARW (fill-in)."""
    exif = extract_exif_jpeg(jpeg_path)
    if arw_path:
        arw_exif = extract_exif_arw(arw_path)
        for k, v in arw_exif.items():
            if k not in exif:
                exif[k] = v
    return exif
