"""End-to-end integration test (synthetic). Chains photo-cull keepers ->
photo-compose -> merge -> photo-export (sibling CLI), no source mutation."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from PIL import Image, ImageDraw  # noqa: E402
import numpy as np  # noqa: E402
from photo_compose import siblings  # noqa: E402
from photo_compose.pipeline import run_pipeline  # noqa: E402

PHOTO_CULL = siblings.PHOTO_CULL_SCRIPTS
PHOTO_EXPORT = siblings.PHOTO_EXPORT_SCRIPTS


def _sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _write_photo(path, seed):
    img = Image.fromarray(np.random.default_rng(seed).integers(65, 195, (600, 800, 3), dtype=np.uint8))
    dr = ImageDraw.Draw(img)
    dr.line([(0, 300), (800, 300)], fill=(50, 80, 50), width=3)
    img = img.rotate(4, resample=Image.Resampling.BILINEAR, fillcolor=(190, 195, 200))
    img.save(path, "JPEG", quality=92)


def _make_session(d):
    src = os.path.join(d, "session")
    os.makedirs(src)
    _write_photo(os.path.join(src, "SCENE.JPG"), seed=42)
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
                             ["photo-cull", "photo-develop", "photo-compose", "photo-export"])
            # photo-compose ran
            self.assertTrue(os.path.isfile(os.path.join(work, "photo-compose", "compose-manifest.json")))
            # merged XMP produced
            merged = summary["merged_xmp"]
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

    def test_autonomous_export_subfolders_and_reduced_rerun(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = root / "captures"
            for folder, seed in [("card1", 42), ("card2", 73)]:
                parent = source / folder
                parent.mkdir(parents=True)
                _write_photo(parent / "IMG001.jpeg", seed)
            work = root / "work"
            first = root / "first"
            second = root / "second"
            command = [sys.executable, os.path.join(PHOTO_EXPORT, "run_pipeline.py"),
                       "--source", str(source), "--work-dir", str(work), "--renderer", "builtin",
                       "--recursive", "--no-faces", "--no-previews", "--emit-xmp"]

            def export(*args):
                result = subprocess.run([*command, *map(str, args)], capture_output=True,
                                        text=True, encoding="utf-8", errors="replace")
                self.assertEqual(result.returncode, 0, result.stderr)

            export("--export-dir", first)
            scores = work / "pre-cull-report" / "scores.json"
            records = json.loads(scores.read_text(encoding="utf-8"))
            self.assertEqual({row["file"] for row in records}, {"card1/IMG001.jpeg", "card2/IMG001.jpeg"})
            a, b = [row["asset_id"] for row in records]
            self.assertNotEqual(a, b)
            self.assertEqual({p.stem for p in first.glob("*.jpg")}, {a, b})
            records[1]["category"] = "REJECT"
            self.assertTrue(records[1]["is_keeper"])
            scores.write_text(json.dumps(records), encoding="utf-8")
            reused = root / "reused"
            export("--reuse-cull", "--no-develop", "--no-render", "--export-dir", reused)
            self.assertEqual({p.stem for p in reused.glob("*.jpg")}, {a})
            export("--reuse-cull", "--export-dir", second)
            self.assertTrue((work / "photo-render" / "rendered" / f"{b}.jpg").is_file())
            self.assertEqual({p.stem for p in second.glob("*.jpg")}, {a})
            self.assertEqual({p.stem for p in second.glob("*.xmp")}, {a})

            for record in records:
                record["category"] = "REJECT"
            scores.write_text(json.dumps(records), encoding="utf-8")
            rejected = root / "rejected"
            compose = str(Path(__file__).resolve().parents[1] / "scripts" / "run_pipeline.py")
            result = subprocess.run([sys.executable, compose, "pipeline", "--source", str(source),
                                     "--work", str(root / "compose-work"), "--cull", str(scores),
                                     "--no-faces", "--renderer", "builtin", "--export-dir", str(rejected)],
                                    capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no photo-cull keepers", result.stderr)
            self.assertFalse(rejected.exists())


if __name__ == "__main__":
    unittest.main()
