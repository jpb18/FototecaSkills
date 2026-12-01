"""XMP merge: preserve tonal fields verbatim, override geometry, never mutate input."""
import os
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from photo_compose import siblings  # noqa: E402
from photo_compose import xmp_merge as X  # noqa: E402

CRS = "http://ns.adobe.com/camera-raw-settings/1.0/"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"

BASE = f"""<?xml version="1.0" encoding="utf-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" xmlns:rdf="{RDF}" xmlns:crs="{CRS}" xmlns:xmp="http://ns.adobe.com/xap/1.0/">
<rdf:RDF><rdf:Description rdf:about=""
  crs:ProcessVersion="11.0" crs:Exposure2012="0.35" crs:Highlights2012="-5" crs:Shadows2012="3"
  crs:WhiteBalance="As Shot" crs:Temperature="0" crs:Tint="0" crs:Contrast2012="0"
  crs:Saturation="0" crs:Vibrance="0" crs:Sharpness="35" xmp:Rating="3"
  crs:CameraProfile="Adobe Color" crs:ToneCurveName2012="Linear"
  crs:HasCrop="true" crs:CropLeft="0.01" crs:CropTop="0.01" crs:CropRight="0.99" crs:CropBottom="0.99" crs:CropAngle="9"/>
</rdf:RDF></x:xmpmeta>"""


def _read(p):
    with open(p, "rb") as f:
        return f.read()


def _write(p, s):
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


class TestXmpMerge(unittest.TestCase):
    def test_preserve_tonal_and_override_geometry(self):
        with tempfile.TemporaryDirectory() as d:
            base = os.path.join(d, "base.xmp"); dest = os.path.join(d, "out.xmp")
            _write(base, BASE); before = _read(base)
            X.merge_into_xmp(base, dest, 1.5, (0.1, 0.1, 0.9, 0.9), 1, has_crop=True)
            self.assertEqual(_read(base), before)
            desc = ET.parse(dest).getroot().find(f".//{{{RDF}}}Description")
            a = desc.attrib
            self.assertEqual(a[f"{{{CRS}}}Exposure2012"], "0.35")
            self.assertEqual(a[f"{{{CRS}}}Highlights2012"], "-5")
            self.assertEqual(a[f"{{{CRS}}}CameraProfile"], "Adobe Color")
            self.assertEqual(a[f"{{{CRS}}}Sharpness"], "35")
            self.assertEqual(a[f"{{{CRS}}}CropLeft"], "0.1")
            self.assertEqual(a[f"{{{CRS}}}CropAngle"], "1.5")
            self.assertEqual(a[f"{{{CRS}}}Orientation"], "1")

    def test_photo_render_can_parse_merged(self):
        xmp = siblings.xmp_apply_module()
        with tempfile.TemporaryDirectory() as d:
            base = os.path.join(d, "base.xmp"); dest = os.path.join(d, "out.xmp")
            _write(base, BASE)
            X.merge_into_xmp(base, dest, 2.0, (0.1, 0.2, 0.9, 0.8), 1, has_crop=True)
            doc = xmp.parse_xmp(dest); self.assertIsNone(doc.parse_error)
            self.assertAlmostEqual(doc.edits.exposure_ev, 0.35)
            self.assertTrue(doc.edits.has_crop); self.assertAlmostEqual(doc.edits.crop_angle, 2.0)
            self.assertAlmostEqual(doc.edits.crop_left, 0.1); self.assertAlmostEqual(doc.edits.crop_bottom, 0.8)

    def test_geometry_only_when_no_base(self):
        xmp = siblings.xmp_apply_module()
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "g.xmp")
            X.merge_into_xmp(None, dest, 0.0, (0, 0, 1, 1), 1, has_crop=False)
            doc = xmp.parse_xmp(dest); self.assertIsNone(doc.parse_error)
            self.assertFalse(doc.edits.has_crop); self.assertAlmostEqual(doc.edits.crop_angle, 0.0)

    def test_write_geometry_xmp_never_overwrites_source(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "keep.ARW")
            with open(src, "wb") as f: f.write(b"RAWBYTES")
            X.write_geometry_xmp(os.path.join(d, "keep.xmp"), 1, (0, 0, 1, 1), 1)
            self.assertEqual(_read(src), b"RAWBYTES")


if __name__ == "__main__":
    unittest.main()
