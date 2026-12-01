"""Real-sibling end-to-end test (no network; no sibling modification; read-only source).

Uses a REAL Sony .ARW without a matching JPEG, copied into a temp source.
Skips cleanly if rawpy or a real .ARW is unavailable. Sets HOME/USERPROFILE to a
temp dir to prove no style-profile is written.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
SKILLS_ROOT = os.path.dirname(os.path.dirname(SCRIPTS))
sys.path.insert(0, SCRIPTS)

from pipeline import cli  # noqa: E402

def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


def find_arw():
    path = os.getenv("FOTOTECA_TEST_ARW")
    return path if path and os.path.isfile(path) else None


def have_rawpy():
    try:
        import rawpy  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


def snapshot(root):
    out = {}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [dirname for dirname in dirs if dirname != "__pycache__"]
        for n in files:
            p = os.path.join(dirpath, n)
            out[os.path.normcase(os.path.abspath(p))] = sha256(p)
    return out


class TestRealEndToEnd(unittest.TestCase):
    def test_real_chain(self):
        if not have_rawpy():
            self.skipTest("rawpy/Pillow unavailable")
        arw_src = find_arw()
        if not arw_src:
            self.skipTest("no real .ARW available")
        siblings = SKILLS_ROOT
        skill_names = ("photo-cull", "photo-develop", "photo-compose", "photo-render", "photo-export")
        for s in skill_names:
            if not os.path.isfile(os.path.join(siblings, s, "scripts", "run_pipeline.py")):
                self.skipTest(f"sibling {s} not found under {siblings}")

        tmp = tempfile.mkdtemp()
        old_env = dict(os.environ)
        try:
            source = os.path.join(tmp, "session"); os.makedirs(source)
            arw_dst = os.path.join(source, "sample.ARW")
            shutil.copyfile(arw_src, arw_dst)  # copy; original ARW untouched
            home = os.path.join(tmp, "home"); os.makedirs(home)
            os.environ["OPENCODE_SKILLS_DIR"] = siblings
            os.environ["HOME"] = home; os.environ["USERPROFILE"] = home
            os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

            before_src = snapshot(source)
            before_sib = {s: snapshot(os.path.join(siblings, s)) for s in skill_names}
            work = os.path.join(tmp, "work")

            rc = cli.main(["--source", source, "--work-dir", work, "--no-faces", "--renderer", "builtin"])
            self.assertEqual(rc, 0)

            parent = os.path.abspath(source)
            exp = os.path.join(parent, "Export")
            self.assertTrue(os.path.isdir(exp))

            # photo-ai/xmp produced + preferred
            xmp_dir = os.path.join(work, "photo-ai", "xmp")
            self.assertTrue(os.path.isdir(xmp_dir))
            xmps = [n for n in os.listdir(xmp_dir) if n.lower().endswith(".xmp")]
            self.assertTrue(xmps, "expected photo-ai/xmp/<stem>.xmp")
            with open(os.path.join(xmp_dir, xmps[0]), encoding="utf-8") as fh:
                xmp_blob = fh.read()
            self.assertIn("camera-raw-settings/1.0/", xmp_blob)
            self.assertIn('crs:ProcessVersion="11.0"', xmp_blob)   # PV2012
            self.assertIn('crs:AlreadyApplied="False"', xmp_blob)

            # rendered produced in work; exported image copied (not moved)
            rendered = os.path.join(work, "photo-render", "rendered")
            self.assertTrue(os.listdir(rendered))
            exported_imgs = [n for n in os.listdir(exp) if n.lower().endswith((".jpg", ".tif", ".png"))]
            self.assertTrue(exported_imgs)
            self.assertTrue(os.listdir(rendered))  # still in work (copied, not moved)

            # scores.json keepers
            scores = json.load(open(os.path.join(work, "pre-cull-report", "scores.json"), encoding="utf-8"))
            self.assertTrue(any(r.get("is_keeper") is True for r in scores))
            self.assertEqual(scores[0]["source_file"], "sample.ARW")
            self.assertTrue(os.path.isfile(os.path.join(work, "pre-cull-report", "thumbs", "sample.jpg")))

            # render summary sRGB q92
            summary = json.load(open(os.path.join(work, "photo-render", "summary.json"), encoding="utf-8"))
            self.assertEqual(summary["color_space"], "sRGB")
            self.assertEqual(summary["jpeg_quality"], 92)
            self.assertTrue(summary["full_pipeline_claim"])
            self.assertEqual(os.path.dirname(summary["images"][0]["xmp"]),
                             os.path.join(work, "photo-compose", "xmp-merged"))
            self.assertIn("applied_fields", summary); self.assertIn("unsupported_fields", summary)

            # manifest schema
            manifest = json.load(open(os.path.join(exp, "export-summary.json"), encoding="utf-8"))
            for key in ("schema_version", "stages", "counts", "keepers", "sample", "full_pipeline_claim",
                        "applied_fields", "unsupported_fields", "renderer", "format", "jpeg_quality",
                        "color_space", "max_long_edge", "work_dir", "reused_artifacts", "exported_images"):
                self.assertIn(key, manifest, key)
            self.assertEqual(manifest["color_space"], "sRGB")
            self.assertEqual(manifest["jpeg_quality"], 92)
            self.assertTrue(manifest["full_pipeline_claim"])

            # sRGB ICC embedded in exported JPEG
            if any(n.lower().endswith(".jpg") for n in exported_imgs):
                from PIL import Image
                img = Image.open(os.path.join(exp, [n for n in exported_imgs if n.lower().endswith(".jpg")][0]))
                self.assertTrue(img.info.get("icc_profile"), "expected embedded sRGB ICC")

            # NOTHING in parent outside Export + work; no source photo-ai/pre-cull; no style
            after_parent = set(os.listdir(parent))
            self.assertIn("Export", after_parent)
            self.assertNotIn("photo-ai", after_parent); self.assertNotIn("pre-cull-report", after_parent)
            self.assertFalse(os.path.exists(os.path.join(parent, "style-profile.json")))
            # no style-profile created anywhere in temp home
            for dirpath, _d, files in os.walk(home):
                for n in files:
                    self.assertNotIn("style", n.lower())

            # source bytes + source XMP unchanged; siblings unchanged
            for _k, _v in before_src.items():
                self.assertEqual(snapshot(source).get(_k), _v, _k)
            self.assertEqual(before_sib, {s: snapshot(os.path.join(siblings, s)) for s in skill_names})
            # no adjacent source XMP written
            self.assertFalse(os.path.exists(os.path.join(source, "sample.xmp")))

            # .state.json in work
            self.assertTrue(os.path.isfile(os.path.join(work, ".state.json")))
            self.assertTrue(os.path.isfile(os.path.join(work, "photo-ai", ".state.json")))
        finally:
            os.environ.clear(); os.environ.update(old_env)
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)



