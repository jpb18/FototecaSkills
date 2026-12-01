import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import editorial, rank


class EditorialTests(unittest.TestCase):
    def test_selects_clearer_equivalent_frame_across_lighting_change(self):
        rng = np.random.default_rng(42)
        frame = rng.integers(30, 180, (240, 360), dtype=np.uint8)
        brighter = (frame.astype(float) * 1.35).astype(np.uint8)
        different = rng.integers(30, 180, (240, 360), dtype=np.uint8)
        rows = []
        descriptions = {}
        for i, image in enumerate((frame, brighter, different)):
            name = f"picture{i}.jpg"
            descriptions[name] = editorial.describe(cv2.cvtColor(image, cv2.COLOR_GRAY2BGR), image)
            rows.append({"file": name, "frame": i, "burst": 0, "cluster": (0, i),
                         "face": {"faces": []}, "score": 90 + i, "is_keeper": True,
                         "technical_category": "KEEP", "category": "KEEP", "reasons": [],
                         "exif": {"EXIF DateTimeOriginal": f"2026:11:29 12:00:0{i}"},
                         "metrics": {"sharpness": 10, "mean_lum": float(image.mean()),
                                     "hl_clip": 0, "sh_clip": 0}})
        editorial.curate(rows, descriptions)
        self.assertFalse(rows[0]["is_keeper"])
        self.assertEqual(rows[0]["duplicate_of"], rows[1]["file"])
        self.assertGreater(rows[0]["exposure_anchor"]["lift"], 0)
        self.assertTrue(rows[1]["is_keeper"])
        self.assertTrue(rows[2]["is_keeper"])

    def test_blurry_edges_only_reject_with_low_whole_frame_sharpness(self):
        values = {"sharpness": 7, "motion": 1, "mean_lum": 100, "hl_clip": 0,
                  "sh_clip": 0, "banding": 0, "edge_acutance": 1.9}
        self.assertEqual(rank.classify(values, {})["technical_category"], "REJECT")
        self.assertEqual(rank.classify({**values, "edge_acutance": None}, {})["technical_category"], "REVIEW")
