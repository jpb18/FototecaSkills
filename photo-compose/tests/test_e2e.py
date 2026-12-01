"""End-to-end integration test (synthetic). Chains photo-cull keepers ->
photo-compose -> merge -> photo-export (sibling CLI), no source mutation."""
import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from PIL import Image, ImageDraw  # noqa: E402
from photo_compose import siblings  # noqa: E402
from photo_compose.pipeline import run_pipeline  # noqa: E402

PHOTO_CULL = siblings.PHOTO_CULL_SCRIPTS
PHOTO_EXPORT = siblings.PHOTO_EXPORT_SCRIPTS


def _sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _make_session(d):
    src = os.path.join(d, "session"); os.makedirs(src)
    img = Image.new("RGB", (200, 150), (190, 195, 200))
    dr = ImageDraw.Draw(img)
    dr.line([(0, 75), (200, 75)], fill=(50, 80, 50), width=3)
    dr.rectangle([80, 45, 120, 105], fill=(180, 50, 50))
    img = img.rotate(4, resample=Image.Resampling.BILINEAR, fillcolor=(190, 195, 200))
    img.save(os.path.join(src, "SCENE.JPG"), "JPEG", quality=92)
    return src


@unittest.skipUnless(os.path.isfile(os.path.join(PHOTO_CULL, "run_pipeline.py"))
                     and os.path.isfile(os.path.join(PHOTO_EXPORT, "run_pipeline.py"))
                     and siblings.sibling_available("photo-cull")
                     and siblings.sibling_available("photo-export"),
                     "siblings photo-cull/photo-export not installed")
class TestEndToEnd(unittest.TestCase):
    def test_full_chain_synthetic(self):
        if not siblings.sibling_available("photo-render"):
            self.skipTest("photo-render not installed")
        with tempfile.TemporaryDirectory() as d:
            src = _make_session(d)
            sha_before = _sha(os.path.join(src, "SCENE.JPG"))
            listing_before = sorted(os.listdir(src))
            work = os.path.join(d, "work")
            summary = run_pipeline(src, work, no_faces=True, no_develop=True,
                                   compose_kwargs={"no_faces": True, "workers": 1})
            self.assertEqual(summary["order"],
                             ["photo-cull", "photo-compose", "photo-develop", "photo-export"])
            # photo-compose ran
            self.assertTrue(os.path.isfile(os.path.join(work, "photo-compose", "compose-manifest.json")))
            # merged XMP produced
            merged = os.path.join(work, "xmp-merged")
            self.assertTrue(os.path.isdir(merged))
            self.assertTrue(any(n.lower().endswith(".xmp") for n in os.listdir(merged)))
            # photo-export produced rendered + Export
            rendered = os.path.join(work, "export-work", "photo-render", "rendered")
            self.assertTrue(os.path.isdir(rendered), rendered)
            self.assertTrue(any(n.lower().endswith((".jpg", ".jpeg")) for n in os.listdir(rendered)))
            export_dir = os.path.join(src, "Export")
            self.assertTrue(os.path.isdir(export_dir))
            self.assertTrue(any(n.lower().endswith((".jpg", ".jpeg")) for n in os.listdir(export_dir)))
            # source unchanged + no adjacent writes in source root (Export is photo-export's, allowed)
            self.assertEqual(_sha(os.path.join(src, "SCENE.JPG")), sha_before)
            self.assertFalse(any(n.lower().endswith(".xmp") for n in os.listdir(src)))
            self.assertEqual([n for n in sorted(os.listdir(src)) if n != "Export"], listing_before)
            # pipeline summary
            self.assertTrue(os.path.isfile(os.path.join(work, "pipeline-summary.json")))


if __name__ == "__main__":
    unittest.main()
