import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from photo_compose.distractions import edge_crop


class DistractionTests(unittest.TestCase):
    def test_crops_visible_graphic_with_subject_clearance(self):
        rgb = np.full((160, 240, 3), 115, dtype=np.uint8)
        rgb[:20, 45:194] = [220, 230, 245]
        rgb[149:] = 28
        crop = edge_crop(rgb, [(0.42, 0.30, 0.51, 0.39)])
        self.assertIsNotNone(crop)
        self.assertGreater(crop[1], 20 / 160)
        self.assertLess(crop[3], 1)
        self.assertIsNone(edge_crop(rgb, [(0.42, 0.10, 0.51, 0.20)]))
        self.assertIsNone(edge_crop(rgb, []))

    def test_keeps_graphic_when_its_top_edge_is_the_visible_boundary(self):
        rgb = np.full((160, 240, 3), 115, dtype=np.uint8)
        rgb[12:59, 45:194] = [220, 230, 245]
        self.assertIsNone(edge_crop(rgb, [(0.42, 0.35, 0.51, 0.44)]))
