"""Pure geometry + coordinate + crop-bound tests (no image I/O)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from photo_compose import geometry as G  # noqa: E402


class TestCrop(unittest.TestCase):
    def test_clamp_crop_bounds(self):
        self.assertEqual(G.clamp_crop((-0.5, -1, 2, 3)), (0.0, 0.0, 1.0, 1.0))
        l, t, r, b = G.clamp_crop((0.9, 0.9, 0.1, 0.1))
        self.assertLessEqual(l, r); self.assertLessEqual(t, b)
        self.assertTrue(0 <= l < r <= 1); self.assertTrue(0 <= t < b <= 1)

    def test_crop_never_empty(self):
        c = G.clamp_crop((0.5, 0.5, 0.5, 0.5))
        self.assertGreater(c[2], c[0]); self.assertGreater(c[3], c[1])

    def test_normalized_to_pixels_rounding_and_clamp(self):
        # mirrors photo-render int(round)+clamp
        self.assertEqual(G.normalized_crop_to_pixels((0, 0, 1, 1), 100, 50), (0, 0, 100, 50))
        l, t, r, b = G.normalized_crop_to_pixels((0.1, 0.1, 0.9, 0.9), 100, 100)
        self.assertEqual((l, t, r, b), (10, 10, 90, 90))
        # out-of-range clamped
        self.assertEqual(G.normalized_crop_to_pixels((-1, -1, 2, 2), 100, 100), (0, 0, 100, 100))
        # at least 1px
        l, t, r, b = G.normalized_crop_to_pixels((0.5, 0.5, 0.5001, 0.5001), 100, 100)
        self.assertGreaterEqual(r - l, 1); self.assertGreaterEqual(b - t, 1)
        self.assertLessEqual(r, 100); self.assertLessEqual(b, 100)

    def test_pixels_normalized_roundtrip(self):
        n = G.pixels_to_normalized((10, 20, 30, 40), 100, 100)
        px = G.normalized_crop_to_pixels(n, 100, 100)
        self.assertEqual(px, (10, 20, 30, 40))

    def test_crop_area_and_aspect(self):
        self.assertAlmostEqual(G.crop_area_fraction((0.25, 0.25, 0.75, 0.75)), 0.25)
        self.assertAlmostEqual(G.crop_aspect_ratio((0, 0, 1, 1), 200, 100), 2.0)
        self.assertAlmostEqual(G.crop_aspect_ratio((0, 0, 0.5, 1), 200, 100), 1.0)

    def test_expand_crop_to_contain_protected(self):
        crop = G.expand_crop_to_contain((0.2, 0.2, 0.8, 0.8), [(0.1, 0.1, 0.3, 0.3), (0.7, 0.7, 0.95, 0.95)])
        self.assertTrue(G.region_inside((0.1, 0.1, 0.3, 0.3), crop))
        self.assertTrue(G.region_inside((0.7, 0.7, 0.95, 0.95), crop))
        # never shrink
        self.assertLessEqual(crop[0], 0.2); self.assertGreaterEqual(crop[2], 0.8)

    def test_region_at_edge(self):
        self.assertTrue(G.region_at_edge((0.0, 0.3, 0.2, 0.5)))
        self.assertFalse(G.region_at_edge((0.3, 0.3, 0.5, 0.5)))


class TestOrientationMapping(unittest.TestCase):
    def test_orientation_dimension_swap(self):
        self.assertEqual(G.orientation_mod_swap(100, 50, 1), (100, 50))
        self.assertEqual(G.orientation_mod_swap(100, 50, 6), (50, 100))
        self.assertEqual(G.orientation_mod_swap(100, 50, 8), (50, 100))
        self.assertEqual(G.orientation_mod_swap(100, 50, 3), (100, 50))


class TestRotation(unittest.TestCase):
    def test_horizon_tilt_to_angle_undoes(self):
        # content rotated CW by +φ (tilt>0) -> angle=-φ to undo
        self.assertAlmostEqual(G.horizon_tilt_to_angle(5.0), -5.0)
        self.assertAlmostEqual(G.horizon_tilt_to_angle(-5.0), 5.0)
        self.assertAlmostEqual(G.horizon_tilt_to_angle(0.0), 0.0)

    def test_straightened_size_grows(self):
        w0, h0 = G.straightened_size(100, 100, 0)
        self.assertEqual((w0, h0), (100, 100))
        w, h = G.straightened_size(100, 100, 10)
        self.assertGreater(w, 100); self.assertGreater(h, 100)

    def test_predicted_output_size_full(self):
        self.assertEqual(G.predicted_output_size(100, 50, 0, G.FULL_CROP), (100, 50))

    def test_predicted_output_size_crop(self):
        self.assertEqual(G.predicted_output_size(100, 100, 0, (0.25, 0.25, 0.75, 0.75)), (50, 50))

    def test_transform_order(self):
        self.assertEqual(G.TRANSFORM_ORDER, ["orientation", "straighten", "crop", "downscale"])
        self.assertTrue(G.COORD_SYSTEM["crop_applied_after_straighten"])


if __name__ == "__main__":
    unittest.main()
