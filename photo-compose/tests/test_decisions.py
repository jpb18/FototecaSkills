"""Persisted decisions: accept/reject/adjust -> regenerate XMP; reject = identity."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from PIL import Image  # noqa: E402
from photo_compose import siblings  # noqa: E402
from photo_compose.batch import run_compose  # noqa: E402
from photo_compose.apply_decisions import apply_decisions  # noqa: E402


def _wjson(p, obj):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f)


class TestDecisions(unittest.TestCase):
    def _setup(self, d):
        src = os.path.join(d, "s"); os.makedirs(src)
        Image.new("RGB", (120, 90), (100, 120, 140)).save(os.path.join(src, "A.JPG"), "JPEG")
        cull = os.path.join(d, "c"); os.makedirs(cull)
        _wjson(os.path.join(cull, "scores.json"), [{"file": "A.JPG", "is_keeper": True, "category": "KEEP"}])
        out = os.path.join(d, "out")
        run_compose(src, cull, out, no_faces=True, workers=1)
        return out

    def test_reject_identity_and_adjust_override(self):
        xmp = siblings.xmp_apply_module()
        with tempfile.TemporaryDirectory() as d:
            out = self._setup(d)
            dec = os.path.join(d, "dec.json")
            _wjson(dec, {"schema_version": 1, "decisions": [
                {"stem": "A", "decision": "adjust", "angle_deg": 3.0,
                 "crop": {"left": 0.1, "top": 0.1, "right": 0.9, "bottom": 0.9}}]})
            summary = apply_decisions(out, dec)
            self.assertEqual(summary["counts"]["adjusted"], 1)
            doc = xmp.parse_xmp(os.path.join(out, "applied", "xmp", "A.xmp"))
            self.assertAlmostEqual(doc.edits.crop_angle, 3.0)
            self.assertAlmostEqual(doc.edits.crop_left, 0.1); self.assertTrue(doc.edits.has_crop)

    def test_reject_resets_identity(self):
        xmp = siblings.xmp_apply_module()
        with tempfile.TemporaryDirectory() as d:
            out = self._setup(d)
            dec = os.path.join(d, "dec.json")
            _wjson(dec, {"decisions": [{"stem": "A", "decision": "reject"}]})
            summary = apply_decisions(out, dec)
            self.assertEqual(summary["counts"]["rejected"], 1)
            doc = xmp.parse_xmp(os.path.join(out, "applied", "xmp", "A.xmp"))
            self.assertFalse(doc.edits.has_crop); self.assertAlmostEqual(doc.edits.crop_angle, 0.0)
            self.assertAlmostEqual(doc.edits.crop_left, 0.0); self.assertAlmostEqual(doc.edits.crop_right, 1.0)

    def test_accept_keeps_proposal(self):
        with tempfile.TemporaryDirectory() as d:
            out = self._setup(d)
            dec = os.path.join(d, "dec.json"); _wjson(dec, {"decisions": [{"stem": "A", "decision": "accept"}]})
            summary = apply_decisions(out, dec)
            self.assertEqual(summary["counts"]["accepted"], 1)


if __name__ == "__main__":
    unittest.main()
