"""Emit + merge non-destructive XMP geometry (crs Camera Raw namespace).

photo-compose ONLY emits geometry (crs:HasCrop/Crop*/CropAngle/Orientation) +
provenance. It never touches source XMP, never writes adjacent to sources, and
never reimplements tonal develop (photo-develop owns that). `merge` folds
photo-compose geometry INTO an existing XMP (e.g. photo-develop output) while
preserving every original field verbatim, producing a NEW file; inputs unread-
only, outputs under our own output dir.

photo-render applies: orientation -> straighten(CropAngle) -> crop. Crop
fractions are 0..1 in the straightened frame. (reuses photo-render parser.)
"""
from __future__ import annotations

import os
from typing import Optional
from xml.etree import ElementTree as ET

from . import geometry as G
from . import siblings

# geometry keys photo-render reads
GEOMETRY_KEYS = [
    "crs:HasCrop", "crs:CropTop", "crs:CropLeft", "crs:CropBottom", "crs:CropRight",
    "crs:CropAngle", "crs:Orientation", "crs:CropConstrainToWarp",
]

PROVENANCE_TOOL = "photo-compose"


def _ns():
    return siblings.render_config_module().XMP_NS


def _q(prefix: str, local: str) -> str:
    return f"{{{_ns()[prefix]}}}{local}"


def _register():
    for prefix, uri in _ns().items():
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass


def _fmt(v: float) -> str:
    return f"{float(v):.6f}".rstrip("0").rstrip(".") or "0"


def geometry_attrs(angle_deg: float, crop: G.Crop, orientation: int,
                   has_crop: bool = True) -> dict:
    l, t, r, b = G.clamp_crop(crop)
    return {
        _q("crs", "HasCrop"): "true" if has_crop else "false",
        _q("crs", "CropLeft"): _fmt(l),
        _q("crs", "CropTop"): _fmt(t),
        _q("crs", "CropRight"): _fmt(r),
        _q("crs", "CropBottom"): _fmt(b),
        _q("crs", "CropAngle"): _fmt(angle_deg),
        _q("crs", "Orientation"): str(G.orientation_of(orientation)),
    }


def write_geometry_xmp(dest: str, angle_deg: float, crop: G.Crop, orientation: int,
                       *, process_version: str = "11.0", extra_note: str = "",
                       has_crop: bool = True) -> str:
    """Write a geometry-only XMP sidecar (NEW file; never overwrites source)."""
    _register()
    crs = _ns()["crs"]
    root = ET.Element(_q("x", "xmpmeta"))
    rdf = ET.SubElement(root, _q("rdf", "RDF"))
    desc = ET.SubElement(rdf, _q("rdf", "Description"), {_q("rdf", "about"): ""})
    desc.set(_q("crs", "ProcessVersion"), process_version)
    desc.set(_q("crs", "AlreadyApplied"), "False")
    desc.set(_q("crs", "HasSettings"), "True")
    for k, v in geometry_attrs(angle_deg, crop, orientation, has_crop=has_crop).items():
        desc.set(k, v)
    desc.set(_q("xmp", "CreatorTool"), PROVENANCE_TOOL)
    if extra_note:
        desc.set(_q("xmp", "Label"), "Select")
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    ET.ElementTree(root).write(dest, encoding="utf-8", xml_declaration=True)
    return dest


def _split_tag(tag: str):
    if tag.startswith("{"):
        uri, _, local = tag[1:].partition("}")
        return uri, local
    return "", tag


def _prefix_for(uri: str) -> str:
    for p, u in _ns().items():
        if u == uri:
            return p
    return ""


def merge_into_xmp(base_xmp: Optional[str], dest: str, angle_deg: float, crop: G.Crop,
                   orientation: int, *, has_crop: bool = True) -> str:
    """Merge photo-compose geometry INTO a copy of `base_xmp` -> `dest`.

    Preserves every original namespaced attribute + child element; removes any
    pre-existing geometry keys, then sets photo-compose values. `base_xmp`
    None -> geometry-only XMP. Never modifies `base_xmp`.
    """
    _register()
    crs_uri = _ns()["crs"]
    if base_xmp and os.path.isfile(base_xmp):
        tree = ET.parse(base_xmp)
        root = tree.getroot()
    else:
        root = ET.Element(_q("x", "xmpmeta"))
        rdf = ET.SubElement(root, _q("rdf", "RDF"))
        ET.SubElement(rdf, _q("rdf", "Description"), {_q("rdf", "about"): ""})
        tree = ET.ElementTree(root)
    # find or create rdf:Description
    descs = [root] if _split_tag(root.tag)[1] == "Description" else list(root.iter(_q("rdf", "Description")))
    if not descs:
        rdf = root.find(_q("rdf", "RDF"))
        if rdf is None:
            rdf = ET.SubElement(root, _q("rdf", "RDF"))
        desc = ET.SubElement(rdf, _q("rdf", "Description"), {_q("rdf", "about"): ""})
        descs = [desc]
    desc = descs[0]
    # remove pre-existing geometry keys (crs + tiff Orientation)
    for attr in list(desc.attrib.keys()):
        uri, local = _split_tag(attr)
        qn = f"{_prefix_for(uri)}:{local}" if _prefix_for(uri) else local
        if qn in GEOMETRY_KEYS or local in ("Orientation", "CropConstrainToWarp"):
            del desc.attrib[attr]
    # remove pre-existing geometry child elements
    for child in list(desc):
        uri, local = _split_tag(child.tag)
        qn = f"{_prefix_for(uri)}:{local}" if _prefix_for(uri) else local
        if qn in GEOMETRY_KEYS:
            desc.remove(child)
    for k, v in geometry_attrs(angle_deg, crop, orientation, has_crop=has_crop).items():
        desc.set(k, v)
    desc.set(_q("xmp", "CreatorTool"), PROVENANCE_TOOL)
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    tree.write(dest, encoding="utf-8", xml_declaration=True)
    return dest
