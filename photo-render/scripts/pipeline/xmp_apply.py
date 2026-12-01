"""Parse Adobe XMP / Camera Raw sidecars and map them to renderable edits.

Reuses photo-develop's XMP namespace conventions (it writes Adobe Camera Raw
``crs:`` sidecars) but adds a full reader: it collects EVERY namespaced
attribute and child element, applies nothing silently, and reports

    applied_fields      XMP fields read + applied by the active renderer
    unsupported_fields  XMP fields present but NOT applied (never silently
                        ignored); anything unrecognized lands here
    known_non_rendering XMP fields present that are metadata, not edits

Only already-present, non-destructive edits are extracted. No style is invented,
no profile is read, no learned adjustment is applied.

Rendering semantics (see render.py for the exact math):
  Exposure2012            EV stops (legacy crs:Exposure for old process versions)
  WhiteBalance            'As Shot' = no change; numeric Custom + Temperature
                          (Kelvin) + Tint -> documented approximate gains
  Contrast2012            -100..100 (legacy crs:Contrast)
  Highlights2012          -100..100
  Shadows2012             -100..100 (legacy crs:Shadows)
  Whites2012              -100..100
  Blacks2012              -100..100
  Saturation              -100..100
  Vibrance                -100..100
  ToneCurvePV2012(+R/G/B) piecewise-linear 'x, y' points on 0..255
                          (legacy ToneCurve*, ToneCurveName informative)
  HasCrop + CropTop/Left/Bottom/Right + CropAngle   crop + straighten
  tiff:Orientation / crs:Orientation                EXIF orientation 1..8
  ProcessVersion          '11.0' = PV2012; older versions use legacy names

Unsupported extras that LightCraft additionally applies in `lightcraft` mode:
Clarity2012, Texture, Sharpness, LuminanceSmoothing, ColorNoiseReduction.
In `builtin` mode those are honestly reported unsupported.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

from . import config as C

# Register namespaces so round-tripped output (we never write XMP from source,
# only verbatim copies for --emit-xmp) keeps prefixes tidy.
for _prefix, _uri in C.XMP_NS.items():
    try:
        ET.register_namespace(_prefix, _uri)
    except ValueError:
        pass

Point = Tuple[float, float]


# --------------------------------------------------------------------------- #
# Parsed representation
# --------------------------------------------------------------------------- #
@dataclass
class XmpField:
    """One namespaced XMP attribute or child element."""
    qualified_name: str          # e.g. 'crs:Exposure2012'
    namespace: str               # namespace URI
    local_name: str
    value: Any                   # str, or list for rdf:Seq/rdf:Bag children
    kind: str = "attribute"      # 'attribute' | 'element'


@dataclass
class Edits:
    """Renderable subset extracted from XMP."""
    exposure_ev: float = 0.0
    white_balance: str = "As Shot"
    temperature_k: Optional[float] = None
    tint: Optional[float] = None
    contrast: float = 0.0
    highlights: float = 0.0
    shadows: float = 0.0
    whites: float = 0.0
    blacks: float = 0.0
    saturation: float = 0.0
    vibrance: float = 0.0
    process_version: Optional[str] = None
    pv2012: bool = True
    tone_curve: Optional[List[Point]] = None
    tone_curve_red: Optional[List[Point]] = None
    tone_curve_green: Optional[List[Point]] = None
    tone_curve_blue: Optional[List[Point]] = None
    tone_curve_name: Optional[str] = None
    has_crop: bool = False
    crop_top: float = 0.0
    crop_left: float = 0.0
    crop_bottom: float = 1.0
    crop_right: float = 1.0
    crop_angle: float = 0.0
    orientation: Optional[int] = None
    already_applied: Optional[bool] = None
    has_settings: Optional[bool] = None
    chroma_cleanup: float = 0.0


@dataclass
class XmpDoc:
    path: str
    fields: List[XmpField] = field(default_factory=list)
    edits: Edits = field(default_factory=Edits)
    applied_fields: List[str] = field(default_factory=list)
    unsupported_fields: List[str] = field(default_factory=list)
    known_non_rendering: List[str] = field(default_factory=list)
    parse_error: Optional[str] = None


# --------------------------------------------------------------------------- #
# Namespace helpers
# --------------------------------------------------------------------------- #
def _split_tag(tag: str) -> Tuple[str, str]:
    """Return (namespace_uri, local_name) from a Clark-notation tag."""
    if tag.startswith("{"):
        uri, _, local = tag[1:].partition("}")
        return uri, local
    return "", tag


_URI_TO_PREFIX = {uri: prefix for prefix, uri in C.XMP_NS.items()}


def qualified_name(namespace: str, local: str) -> str:
    prefix = _URI_TO_PREFIX.get(namespace)
    if prefix:
        return f"{prefix}:{local}"
    if namespace:
        return f"{{{namespace}}}{local}"
    return local


# --------------------------------------------------------------------------- #
# Value coercion
# --------------------------------------------------------------------------- #
def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        s = str(value).strip()
        if not s:
            return default
        # Adobe sometimes writes e.g. "+1.00" / "-50" / "50"
        return float(s)
    except (TypeError, ValueError):
        return default


def _to_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    s = str(value).strip().lower()
    if s in ("true", "1", "yes"):
        return True
    if s in ("false", "0", "no"):
        return False
    return default


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _parse_points(raw_items: List[Any]) -> List[Point]:
    """Parse Adobe curve points: 'x, y' pairs on a 0..255 grid."""
    pts: List[Point] = []
    for item in raw_items:
        s = str(item).strip()
        if not s:
            continue
        parts = s.replace(";", ",").split(",")
        if len(parts) >= 2:
            try:
                x = float(parts[0].strip())
                y = float(parts[1].strip())
            except ValueError:
                continue
            pts.append((x, y))
    pts.sort(key=lambda p: p[0])
    return pts


def _collect_seq_children(elem: ET.Element) -> List[str]:
    """Collect rdf:li texts under rdf:Seq / rdf:Bag / rdf:Alt inside `elem`."""
    items: List[str] = []
    for child in elem.iter():
        ns, local = _split_tag(child.tag)
        if local == "li":
            if child.text and child.text.strip():
                items.append(child.text.strip())
            else:
                # nested structured li (rare); join inner text
                txt = "".join(child.itertext()).strip()
                if txt:
                    items.append(txt)
    return items


# --------------------------------------------------------------------------- #
# XMP reading
# --------------------------------------------------------------------------- #
def _find_descriptions(root: ET.Element) -> List[ET.Element]:
    descs = [root] if _split_tag(root.tag)[1] == "Description" else []
    descs.extend(root.iter(f"{{{C.RDF_NS}}}Description"))
    # de-dup preserving order
    seen, out = set(), []
    for d in descs:
        if id(d) not in seen:
            seen.add(id(d))
            out.append(d)
    return out


def parse_xmp(path: str) -> XmpDoc:
    """Read an XMP file; never raises for malformed content (returns parse_error)."""
    doc = XmpDoc(path=os.path.abspath(path))
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        doc.parse_error = f"cannot read XMP: {exc}"
        return doc
    if not data.strip():
        doc.parse_error = "empty XMP file"
        return doc
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        doc.parse_error = f"XML parse error: {exc}"
        return doc

    fields: List[XmpField] = []
    for desc in _find_descriptions(root):
        # 1) namespaced ATTRIBUTES on rdf:Description
        for attr_name, attr_val in desc.attrib.items():
            ns, local = _split_tag(attr_name)
            if ns == C.RDF_NS and local == "about":
                continue
            qn = qualified_name(ns, local)
            fields.append(XmpField(qn, ns, local, attr_val, "attribute"))
        # 2) namespaced CHILD ELEMENTS (e.g. <crs:ToneCurvePV2012><rdf:Seq>...)
        for child in list(desc):
            ns, local = _split_tag(child.tag)
            if ns == C.RDF_NS:
                continue
            seq_items = _collect_seq_children(child)
            if seq_items:
                value: Any = seq_items
            else:
                text = (child.text or "").strip()
                value = text if text else "".join(child.itertext()).strip()
            fields.append(XmpField(qualified_name(ns, local), ns, local, value, "element"))

    doc.fields = fields
    _extract_edits(doc)
    return doc


# --------------------------------------------------------------------------- #
# Mapping XMP -> renderable edits + honest applied/unsupported reporting
# --------------------------------------------------------------------------- #
def _field_map(doc: XmpDoc) -> Dict[str, XmpField]:
    """Last-wins map of qualified name -> field."""
    out: Dict[str, XmpField] = {}
    for f in doc.fields:
        out[f.qualified_name] = f
    return out


def _get(fmap: Dict[str, XmpField], *names: str) -> Optional[XmpField]:
    for n in names:
        if n in fmap:
            return fmap[n]
    return None


def _value(fmap: Dict[str, XmpField], *names: str, default: Any = None) -> Any:
    f = _get(fmap, *names)
    return f.value if f is not None else default


def _is_pv2012(process_version: Optional[str]) -> bool:
    """Adobe Process Version 2012 == '11.0' (or newer). Unknown -> assume 2012."""
    if process_version is None or str(process_version).strip() == "":
        return True
    s = str(process_version).strip()
    # e.g. '11.0', '11', '12.0'
    try:
        return float(s) >= 11.0
    except ValueError:
        return s.startswith(C.PROCESS_VERSION_2012_PREFIX)


def _extract_edits(doc: XmpDoc) -> None:
    fmap = _field_map(doc)
    e = Edits()
    cleanup = _to_float(_value(fmap, "fototeca:ChromaCleanup", default=0.0))
    e.chroma_cleanup = cleanup if 0 < cleanup <= 1 else 0.0

    pv = _value(fmap, "crs:ProcessVersion")
    e.process_version = str(pv).strip() if pv not in (None, "") else None
    e.pv2012 = _is_pv2012(e.process_version)

    # --- light ---------------------------------------------------------------
    # Process-version awareness: PV2012 uses *2012 fields; legacy uses old names.
    if e.pv2012:
        e.exposure_ev = _to_float(_value(fmap, "crs:Exposure2012", "crs:Exposure", default=0.0))
        e.contrast = _clamp(_to_float(_value(fmap, "crs:Contrast2012", "crs:Contrast", default=0.0)), -100, 100)
        e.highlights = _clamp(_to_float(_value(fmap, "crs:Highlights2012", default=0.0)), -100, 100)
        e.shadows = _clamp(_to_float(_value(fmap, "crs:Shadows2012", "crs:Shadows", default=0.0)), -100, 100)
        e.whites = _clamp(_to_float(_value(fmap, "crs:Whites2012", default=0.0)), -100, 100)
        e.blacks = _clamp(_to_float(_value(fmap, "crs:Blacks2012", default=0.0)), -100, 100)
    else:
        e.exposure_ev = _to_float(_value(fmap, "crs:Exposure", "crs:Exposure2012", default=0.0))
        e.contrast = _clamp(_to_float(_value(fmap, "crs:Contrast", "crs:Contrast2012", default=0.0)), -100, 100)
        e.highlights = _clamp(_to_float(_value(fmap, "crs:Highlights2012", default=0.0)), -100, 100)
        e.shadows = _clamp(_to_float(_value(fmap, "crs:Shadows", "crs:Shadows2012", default=0.0)), -100, 100)
        e.whites = _clamp(_to_float(_value(fmap, "crs:Whites2012", default=0.0)), -100, 100)
        e.blacks = _clamp(_to_float(_value(fmap, "crs:Blacks2012", default=0.0)), -100, 100)

    # --- white balance -------------------------------------------------------
    wb = _value(fmap, "crs:WhiteBalance", default="As Shot")
    e.white_balance = str(wb).strip() if wb not in (None, "") else "As Shot"
    temp = _value(fmap, "crs:Temperature")
    tint = _value(fmap, "crs:Tint")
    e.temperature_k = _to_float(temp, default=0.0) if temp is not None else None
    e.tint = _to_float(tint, default=0.0) if tint is not None else None

    # --- saturation / vibrance ----------------------------------------------
    e.saturation = _clamp(_to_float(_value(fmap, "crs:Saturation", default=0.0)), -100, 100)
    e.vibrance = _clamp(_to_float(_value(fmap, "crs:Vibrance", default=0.0)), -100, 100)

    # --- tone curve ----------------------------------------------------------
    name = _value(fmap, "crs:ToneCurveName2012", "crs:ToneCurveName")
    e.tone_curve_name = str(name).strip() if name not in (None, "") else None
    e.tone_curve = _curve_points(fmap, "crs:ToneCurvePV2012" if e.pv2012 else "crs:ToneCurve",
                                 "crs:ToneCurvePV2012", "crs:ToneCurve")
    e.tone_curve_red = _curve_points(fmap, "crs:ToneCurvePV2012Red", "crs:ToneCurveRed")
    e.tone_curve_green = _curve_points(fmap, "crs:ToneCurvePV2012Green", "crs:ToneCurveGreen")
    e.tone_curve_blue = _curve_points(fmap, "crs:ToneCurvePV2012Blue", "crs:ToneCurveBlue")

    # --- geometry ------------------------------------------------------------
    e.has_crop = _to_bool(_value(fmap, "crs:HasCrop", default=False))
    e.crop_top = _clamp(_to_float(_value(fmap, "crs:CropTop", default=0.0)), 0.0, 1.0)
    e.crop_left = _clamp(_to_float(_value(fmap, "crs:CropLeft", default=0.0)), 0.0, 1.0)
    e.crop_bottom = _clamp(_to_float(_value(fmap, "crs:CropBottom", default=1.0)), 0.0, 1.0)
    e.crop_right = _clamp(_to_float(_value(fmap, "crs:CropRight", default=1.0)), 0.0, 1.0)
    e.crop_angle = _to_float(_value(fmap, "crs:CropAngle", default=0.0))
    if e.crop_bottom <= e.crop_top:
        e.crop_bottom = e.crop_top
    if e.crop_right <= e.crop_left:
        e.crop_right = e.crop_left

    orient_raw = _value(fmap, "crs:Orientation", "tiff:Orientation")
    if orient_raw not in (None, ""):
        try:
            e.orientation = int(str(orient_raw).strip())
        except ValueError:
            e.orientation = None

    # --- already applied / has settings -------------------------------------
    aa = _value(fmap, "crs:AlreadyApplied")
    e.already_applied = _to_bool(aa) if aa is not None else None
    hs = _value(fmap, "crs:HasSettings")
    e.has_settings = _to_bool(hs) if hs is not None else None

    doc.edits = e
    _classify_fields(doc, e)


def _curve_points(fmap: Dict[str, XmpField], *names: str) -> Optional[List[Point]]:
    f = _get(fmap, *names)
    if f is None:
        return None
    raw_items = f.value if isinstance(f.value, list) else [f.value]
    pts = _parse_points(raw_items)
    return pts or None


# Fields whose presence we "apply" only when they carry an actual effect. A
# supported field at its identity value is still applied (a no-op), matching how
# a renderer honoring the field behaves. We list what we read + applied.
def _classify_fields(doc: XmpDoc, e: Edits) -> None:
    # We report per actual renderer later; store both possibilities by marking
    # raw presence. `render.apply_report` filters by backend. Here we only split
    # known non-rendering from candidate rendering fields.
    known_non_rendering: List[str] = []
    rendering_present: List[str] = []
    seen = set()
    for f in doc.fields:
        qn = f.qualified_name
        if qn in seen:
            continue
        seen.add(qn)
        if _is_known_non_rendering(qn):
            known_non_rendering.append(qn)
        else:
            rendering_present.append(qn)
    doc.known_non_rendering = sorted(known_non_rendering)
    # stash raw rendering-present list for backend-aware classification
    doc._rendering_present = sorted(rendering_present)  # type: ignore[attr-defined]


def _is_known_non_rendering(qn: str) -> bool:
    if qn in C.KNOWN_NON_RENDERING:
        return True
    if ":" in qn:
        prefix, _, _local = qn.partition(":")
        if f"{prefix}:*" in C.KNOWN_NON_RENDERING:
            return True
    return False


def classify_for_backend(doc: XmpDoc, renderer: str) -> Tuple[List[str], List[str]]:
    """Return (applied_fields, unsupported_fields) for a given backend.

    applied_fields   = rendering fields present in XMP AND in the backend's
                       supported set.
    unsupported_fields = rendering fields present in XMP AND NOT applied.
    Nothing present is silently dropped: every rendering field is in exactly
    one of the two lists; known metadata is echoed separately.
    """
    supported = C.supported_fields(renderer)
    present: List[str] = getattr(doc, "_rendering_present", [])
    e = doc.edits
    applied: List[str] = []
    unsupported: List[str] = []
    for qn in present:
        if qn not in supported:
            unsupported.append(qn)
            continue
        if qn == "fototeca:ChromaCleanup" and not e.chroma_cleanup:
            unsupported.append(qn)
            continue
        if qn in ("crs:ToneCurveName2012", "crs:ToneCurveName") and _named_curve_without_points(e):
            # named standard curve (e.g. 'Medium Contrast') with no explicit
            # points is NOT synthesized -> honestly unsupported
            unsupported.append(qn)
            continue
        if _curve_field_without_points(qn, e):
            # curve element present but no parsed points -> not applied
            unsupported.append(qn)
            continue
        applied.append(qn)
    return sorted(applied), sorted(unsupported)


def _curve_field_without_points(qn: str, e: Edits) -> bool:
    mapping = {
        "crs:ToneCurvePV2012": e.tone_curve,
        "crs:ToneCurve": e.tone_curve,
        "crs:ToneCurvePV2012Red": e.tone_curve_red, "crs:ToneCurveRed": e.tone_curve_red,
        "crs:ToneCurvePV2012Green": e.tone_curve_green, "crs:ToneCurveGreen": e.tone_curve_green,
        "crs:ToneCurvePV2012Blue": e.tone_curve_blue, "crs:ToneCurveBlue": e.tone_curve_blue,
    }
    if qn not in mapping:
        return False
    return not bool(mapping[qn])


def _named_curve_without_points(e: Edits) -> bool:
    name = (e.tone_curve_name or "").strip().lower()
    if name in ("", "linear", "custom"):
        return False
    has_points = bool(e.tone_curve or e.tone_curve_red or e.tone_curve_green or e.tone_curve_blue)
    return not has_points


def summarize_edits(doc: XmpDoc) -> Dict[str, Any]:
    e = doc.edits
    return {
        "process_version": e.process_version,
        "pv2012": e.pv2012,
        "exposure_ev": e.exposure_ev,
        "white_balance": e.white_balance,
        "temperature_k": e.temperature_k,
        "tint": e.tint,
        "contrast": e.contrast,
        "highlights": e.highlights,
        "shadows": e.shadows,
        "whites": e.whites,
        "blacks": e.blacks,
        "saturation": e.saturation,
        "vibrance": e.vibrance,
        "chroma_cleanup": e.chroma_cleanup,
        "tone_curve_name": e.tone_curve_name,
        "tone_curve_points": len(e.tone_curve) if e.tone_curve else 0,
        "tone_curve_red_points": len(e.tone_curve_red) if e.tone_curve_red else 0,
        "tone_curve_green_points": len(e.tone_curve_green) if e.tone_curve_green else 0,
        "tone_curve_blue_points": len(e.tone_curve_blue) if e.tone_curve_blue else 0,
        "has_crop": e.has_crop,
        "crop": [e.crop_left, e.crop_top, e.crop_right, e.crop_bottom] if e.has_crop else None,
        "crop_angle": e.crop_angle,
        "orientation": e.orientation,
        "already_applied": e.already_applied,
        "has_settings": e.has_settings,
    }


# --------------------------------------------------------------------------- #
# XMP discovery (prefer photo-develop output; bounded; never writes source)
# --------------------------------------------------------------------------- #
def _norm_key(name: str) -> str:
    return name.casefold()


def _xmp_candidates_for(source_file: str, stem: str) -> List[str]:
    base = os.path.basename(source_file)
    root, _ext = os.path.splitext(base)
    return [
        stem + ".xmp",
        stem + ".XMP",
        root + ".xmp",                 # e.g. DSC08808.ARW.xmp
        root + ".XMP",
        base + ".xmp",                 # e.g. DSC08808.JPG.xmp
        base + ".XMP",
    ]


def _match_in_dir(directory: str, wanted_names: List[str]) -> Optional[str]:
    """Case-insensitive match of `wanted_names` inside `directory` (non-recursive)."""
    if not directory or not os.path.isdir(directory):
        return None
    try:
        entries = {_norm_key(n): n for n in os.listdir(directory)}
    except OSError:
        return None
    for want in wanted_names:
        hit = entries.get(_norm_key(want))
        if hit:
            p = os.path.join(directory, hit)
            if os.path.isfile(p):
                return p
    return None


def _match_stem_in_dir(directory: str, stem: str) -> Optional[str]:
    """Find `<stem>.xmp` (any case, any inner ext form) inside `directory`."""
    if not directory or not os.path.isdir(directory):
        return None
    try:
        entries = os.listdir(directory)
    except OSError:
        return None
    stem_cf = stem.casefold()
    for name in sorted(entries):
        low = name.casefold()
        if not low.endswith(".xmp"):
            continue
        inner = name[:-4]                       # strip .xmp
        inner_stem = os.path.splitext(inner)[0].casefold()
        if inner.casefold() == stem_cf or inner_stem == stem_cf:
            p = os.path.join(directory, name)
            if os.path.isfile(p):
                return p
    return None


def discover_xmp(source_file: str,
                 xmp_arg: Optional[str] = None,
                 source_dir: Optional[str] = None,
                 output_dir: Optional[str] = None,
                 stem: Optional[str] = None) -> Optional[str]:
    """Find the matching non-destructive XMP for `source_file`. Never writes.

    Preference order:
      1. explicit --xmp FILE            (applies to matching stem, or single file)
      2. explicit --xmp DIR             match <stem>.xmp inside it
      3. photo-develop output:
         <source_dir>/photo-ai/xmp/<stem>.xmp   (preferred over adjacent)
         <output_dir>/photo-ai/xmp/<stem>.xmp
         <source_root>/photo-ai/xmp/<stem>.xmp  (via source_dir)
      4. adjacent sidecar next to the source file
      5. None (render with no edits)
    """
    stem = stem or os.path.splitext(os.path.basename(source_file))[0]
    wanted = _xmp_candidates_for(source_file, stem)

    # 1/2. explicit --xmp
    if xmp_arg:
        xmp_arg = os.path.abspath(xmp_arg)
        if os.path.isfile(xmp_arg):
            # a single explicit XMP file
            return xmp_arg
        if os.path.isdir(xmp_arg):
            hit = _match_stem_in_dir(xmp_arg, stem) or _match_in_dir(xmp_arg, wanted)
            if hit:
                return hit
        # fall through to defaults if no match inside provided dir

    src_dir = source_dir or os.path.dirname(os.path.abspath(source_file))
    # 3. photo-develop photo-ai/xmp (preferred)
    photo_ai_dirs = []
    if src_dir:
        photo_ai_dirs.append(os.path.join(src_dir, C.PHOTO_AI_DIRNAME, C.XMP_DIRNAME))
    if output_dir:
        photo_ai_dirs.append(os.path.join(os.path.abspath(output_dir), C.PHOTO_AI_DIRNAME, C.XMP_DIRNAME))
        # our own emitted copies are NOT a source of truth; ignore rendered-xmp
    for d in photo_ai_dirs:
        hit = _match_stem_in_dir(d, stem)
        if hit:
            return hit
    # 4. adjacent sidecar next to source
    adj_dir = os.path.dirname(os.path.abspath(source_file))
    hit = _match_in_dir(adj_dir, wanted)
    if hit:
        return hit
    return None
