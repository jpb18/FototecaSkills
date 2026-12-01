"""Levelling a confident tilt and keeping the delivery's aspect ratio."""
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from photo_compose import compose as CO  # noqa: E402
from photo_compose import geometry as G  # noqa: E402
from photo_compose import proposals as P  # noqa: E402


def _geo(hz, hc, vt, vc):
    return SimpleNamespace(horizon_tilt_deg=hz, horizon_confidence=hc, vertical_tilt_deg=vt,
                           vertical_confidence=vc, n_horizontal=50, n_vertical=20)


class LevelTests(unittest.TestCase):
    def test_confident_tilt_needs_agreeing_reference_lines(self):
        self.assertEqual(CO.confident_tilt(_geo(-2.09, 0.93, -1.7, 0.85)), -2.09)
        self.assertIsNone(CO.confident_tilt(_geo(-0.3, 0.95, -0.2, 0.9)))      # too small
        self.assertIsNone(CO.confident_tilt(_geo(-1.5, 0.6, -1.4, 0.7)))       # unsure
        self.assertEqual(CO.confident_tilt(_geo(0.83, 0.76, 2.42, 0.87)), 2.42)  # verticals only
        self.assertIsNone(CO.confident_tilt(_geo(1.8, 0.95, -1.0, 0.9)))       # perspective

    def test_levelled_crop_stays_black_free_and_keeps_aspect(self):
        best = P.Candidate(id="original", angle_deg=0.0, crop=G.FULL_CROP, aspect="keep", kind="original")
        cand = CO.levelled_candidate(best, -2.0, 3936, 2648)
        self.assertAlmostEqual(cand.angle_deg, 2.0)
        bounds = G.safe_rect_normalized(3936, 2648, 2.0)
        l, t, r, b = cand.crop
        self.assertTrue(l >= bounds[0] - 1e-6 and r <= bounds[2] + 1e-6)
        self.assertTrue(t >= bounds[1] - 1e-6 and b <= bounds[3] + 1e-6)
        sw, sh = G.straightened_size(3936, 2648, 2.0)
        self.assertAlmostEqual((r - l) * sw / ((b - t) * sh), 3936 / 2648, places=2)

    def test_keep_frame_aspect_protects_subjects(self):
        wide = (0.0, 0.2, 1.0, 1.0)                       # top trimmed: a letterbox strip
        out = CO.keep_frame_aspect(wide, [(0.3, 0.5, 0.5, 0.9)])
        self.assertAlmostEqual(out[2] - out[0], out[3] - out[1], places=4)
        self.assertLessEqual(out[0], 0.3)
        self.assertIsNone(CO.keep_frame_aspect(wide, [(0.05, 0.5, 0.95, 0.9)]))


if __name__ == "__main__":
    unittest.main()
