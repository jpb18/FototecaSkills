"""Robustness: BOM'd JSON (PowerShell), malformed JSON, missing inputs, stale sample."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from PIL import Image  # noqa: E402
from photo_compose import state as ST  # noqa: E402
from photo_compose.batch import run_compose  # noqa: E402


class TestRobustness(unittest.TestCase):
    def test_read_json_with_bom(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "bom.json")
            with open(p, "wb") as f:
                f.write("\ufeff{\"a\": 1}".encode("utf-8"))
            self.assertEqual(ST.read_json(p), {"a": 1})

    def test_read_json_malformed_raises(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "bad.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write("{not json")
            with self.assertRaises(ValueError):
                ST.read_json(p)

    def test_read_json_missing_returns_default(self):
        self.assertEqual(ST.read_json(os.path.join(tempfile.gettempdir(), "nope-xyz.json"), {"x": 1}),
                         {"x": 1})

    def test_missing_cull_raises_clear_error(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "s"); os.makedirs(src)
            Image.new("RGB", (20, 20)).save(os.path.join(src, "a.jpg"))
            with self.assertRaises(FileNotFoundError) as ctx:
                run_compose(src, os.path.join(d, "no-cull"), os.path.join(d, "out"), no_faces=True, workers=1)
            self.assertIn("scores.json", str(ctx.exception))

    def test_no_keepers_raises_clear_error(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "s"); os.makedirs(src)
            Image.new("RGB", (20, 20)).save(os.path.join(src, "a.jpg"))
            cull = os.path.join(d, "c"); os.makedirs(cull)
            with open(os.path.join(cull, "scores.json"), "w", encoding="utf-8") as f:
                json.dump([{"file": "a.jpg", "is_keeper": False}], f)
            with self.assertRaises(ValueError) as ctx:
                run_compose(src, cull, os.path.join(d, "out"), no_faces=True, workers=1)
            self.assertIn("keeper", str(ctx.exception).lower())

    def test_bom_semantic_file_is_honoured(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "s"); os.makedirs(src)
            Image.new("RGB", (80, 60), (120, 130, 140)).save(os.path.join(src, "A.JPG"), "JPEG")
            cull = os.path.join(d, "c"); os.makedirs(cull)
            with open(os.path.join(cull, "scores.json"), "w", encoding="utf-8") as f:
                json.dump([{"file": "A.JPG", "is_keeper": True}], f)
            sem = os.path.join(d, "sem.json")
            with open(sem, "wb") as f:
                f.write("\ufeff".encode("utf-8"))
                f.write(json.dumps({"per_stem": {"A": {"scene": "architecture", "confidence": 0.9}}}).encode("utf-8"))
            out = os.path.join(d, "out")
            run_compose(src, cull, out, no_faces=True, workers=1, semantic_path=sem)
            with open(os.path.join(out, "compose-manifest.json"), encoding="utf-8-sig") as f:
                rec = json.load(f)["records"][0]
            self.assertEqual(rec["scene"], "architecture")


if __name__ == "__main__":
    unittest.main()
