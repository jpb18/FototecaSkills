"""Straightening must not leave black corners; crop stays inside valid region."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from photo_compose import geometry as G  # noqa: E402
from photo_compose import orientation as O  # noqa: E402
from photo_compose import proposals as P  # noqa: E402
from photo_compose.compose import analyze_photo  # noqa: E402


def _tilted(path, tilt=5.0, w=400, h=300):
    img = Image.new("RGB", (w, h), (205, 205, 210))
    d = ImageDraw.Draw(img)
    d.line([(0, h // 2), (w, h // 2)], fill=(60, 90, 60), width=3)
    d.rectangle([w * 0.4, h * 0.35, w * 0.6, h * 0.65], fill=(170, 60, 60))
    img = img.rotate(tilt, resample=Image.Resampling.BILINEAR, fillcolor=(205, 205, 210))
    img.save(path, "JPEG", quality=95)
    return path


class TestBlackCorners(unittest.TestCase):
    def test_safe_rect_shrinks_with_angle(self):
        full = G.safe_rect_normalized(400, 300, 0.0)
        self.assertEqual(full, G.FULL_CROP)
        s = G.safe_rect_normalized(400, 300, 6.0)
        self.assertGreater(s[0], 0.0); self.assertLess(s[2], 1.0)
        self.assertGreater(s[1], 0.0); self.assertLess(s[3], 1.0)
        self.assertGreater(G.crop_area_fraction(s), 0.5)

    def test_max_inscribed_rect_positive_and_inside(self):
        rw, rh = G.max_inscribed_axis_rect(400, 300, 8.0)
        self.assertLess(rw, 400); self.assertLess(rh, 300)
        self.assertGreater(rw, 0); self.assertGreater(rh, 0)

    def test_analyze_photo_no_black_corners_when_straightened(self):
        with tempfile.TemporaryDirectory() as d:
            p = _tilted(os.path.join(d, "t.jpg"), tilt=5.0)
            res = analyze_photo(p, {"file": "t.jpg"}, detect_faces_flag=False,
                                min_angle_deg=0.4, max_angle_deg=12.0)
            best = res["best"]
            self.assertGreater(abs(best.angle_deg), 0.4, "expected a straighten candidate")
            rgb = np.asarray(res["render_after"].convert("RGB"))
            black = P._black_border_fraction(rgb)
            self.assertLess(black, 0.02, f"black rotation fill present: {black:.1%}")
            self.assertLess(res["record"]["black_rotation_fill"], 0.02)

    def test_crop_inside_safe_bounds(self):
        bounds = G.safe_rect_normalized(300, 200, 7.0)
        crop = P._crop_for_aspect((0.4, 0.4, 0.6, 0.6), 1.5, 300, 200, bounds=bounds)
        self.assertGreaterEqual(crop[0], bounds[0] - 1e-6)
        self.assertGreaterEqual(crop[1], bounds[1] - 1e-6)
        self.assertLessEqual(crop[2], bounds[2] + 1e-6)
        self.assertLessEqual(crop[3], bounds[3] + 1e-6)


if __name__ == "__main__":
    unittest.main()
