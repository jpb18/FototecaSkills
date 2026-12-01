"""Originals preserved: run compose; verify source bytes + source XMP unchanged."""
import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from PIL import Image  # noqa: E402
from photo_compose.batch import run_compose  # noqa: E402


def _sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _make_session(d, n=2):
    src = os.path.join(d, "session"); os.makedirs(src)
    for i in range(n):
        img = Image.new("RGB", (120, 90), (100 + i * 20, 120, 140))
        img.save(os.path.join(src, f"IMG_{i}.JPG"), "JPEG", quality=92)
    return src


def _make_cull(d, src, keep=True):
    cull = os.path.join(d, "cull"); os.makedirs(cull)
    recs = []
    for name in sorted(os.listdir(src)):
        recs.append({"file": name, "is_keeper": keep, "category": "KEEP", "score": 1.0,
                     "metrics": {"sharpness": 10, "mean_lum": 120}, "face": {"n_faces": 0, "faces": []}})
    with open(os.path.join(cull, "scores.json"), "w", encoding="utf-8") as f:
        json.dump(recs, f, ensure_ascii=False)
    return cull


class TestOriginalsPreserved(unittest.TestCase):
    def test_source_bytes_unchanged_and_no_adjacent_writes(self):
        with tempfile.TemporaryDirectory() as d:
            src = _make_session(d); cull = _make_cull(d, src)
            before = {n: _sha(os.path.join(src, n)) for n in os.listdir(src)}
            src_listing_before = sorted(os.listdir(src))
            out = os.path.join(d, "out")
            run_compose(src, cull, out, no_faces=True, workers=1)
            after = {n: _sha(os.path.join(src, n)) for n in os.listdir(src)}
            self.assertEqual(before, after)
            self.assertEqual(src_listing_before, sorted(os.listdir(src)))
            self.assertFalse(any(n.lower().endswith(".xmp") for n in os.listdir(src)))
            self.assertTrue(os.path.isdir(os.path.join(out, "xmp")))

    def test_only_keepers_processed(self):
        with tempfile.TemporaryDirectory() as d:
            src = _make_session(d, 3); cull = _make_cull(d, src, keep=False)
            with open(os.path.join(cull, "scores.json"), encoding="utf-8") as f:
                recs = json.load(f)
            recs[0]["is_keeper"] = True
            with open(os.path.join(cull, "scores.json"), "w", encoding="utf-8") as f:
                json.dump(recs, f)
            out = os.path.join(d, "out")
            res = run_compose(src, cull, out, no_faces=True, workers=1)
            self.assertEqual(res["counts"]["keepers"], 1)
            self.assertEqual(res["counts"]["analyzed"], 1)


if __name__ == "__main__":
    unittest.main()
