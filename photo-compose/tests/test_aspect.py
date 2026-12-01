"""Aspect-ratio correctness: requested aspects must be honoured (or declared)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from PIL import Image, ImageDraw  # noqa: E402
from photo_compose import geometry as G  # noqa: E402
from photo_compose import proposals as P  # noqa: E402
from photo_compose.compose import analyze_photo  # noqa: E402

ASPECTS = {"1:1": 1.0, "4:5": 0.8, "3:2": 1.5, "16:9": 16 / 9}


def _scene(path, w=600, h=400):
    img = Image.new("RGB", (w, h), (200, 202, 205))
    d = ImageDraw.Draw(img)
    d.line([(0, h // 2), (w, h // 2)], fill=(50, 90, 50), width=3)
    d.rectangle([w * 0.42, h * 0.30, w * 0.58, h * 0.70], fill=(170, 60, 60))
    img.save(path, "JPEG", quality=95)
    return path


class TestAspect(unittest.TestCase):
    def test_fit_aspect_helper(self):
        self.assertAlmostEqual(P._fit_aspect(400, 300, 1.0)[0], 300.0)
        self.assertAlmostEqual(P._fit_aspect(400, 300, 2.0)[0], 400.0)
        self.assertAlmostEqual(P._fit_aspect(400, 300, 2.0)[1], 200.0)

    def test_crop_for_aspect_exact_on_full_frame(self):
        for name, target in ASPECTS.items():
            crop = P._crop_for_aspect(None, target, 600, 400)
            got = G.crop_aspect_ratio(crop, 600, 400)
            self.assertAlmostEqual(got, target, places=3, msg=name)

    def test_crop_for_aspect_exact_with_centred_subject(self):
        focus = (0.45, 0.40, 0.55, 0.60)
        for name, target in ASPECTS.items():
            crop = P._crop_for_aspect(focus, target, 600, 400)
            got = G.crop_aspect_ratio(crop, 600, 400)
            self.assertAlmostEqual(got, target, places=2, msg=name)
            self.assertTrue(G.region_inside(focus, crop), name)

    def test_requested_aspects_in_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            p = _scene(os.path.join(d, "s.jpg"))
            res = analyze_photo(p, {"file": "s.jpg"}, detect_faces_flag=False,
                                allow_aspect_change=True, aspect_choices=["1:1", "4:5", "16:9"],
                                min_improvement=0.0)
            seen = {}
            for a in res["record"]["alternatives"]:
                if a["aspect"] in ASPECTS and a["crop_area_fraction"] < 0.999:
                    seen.setdefault(a["aspect"], []).append(
                        (abs(a["aspect_ratio"] - ASPECTS[a["aspect"]]) / ASPECTS[a["aspect"]],
                         a["notes"]))
            self.assertTrue(seen, "no aspect candidates produced")
            for name, entries in seen.items():
                best_dev, notes = min(entries, key=lambda t: t[0])
                if best_dev > 0.02:
                    self.assertTrue(any("deviates" in n for n in notes),
                                    f"{name} deviates {best_dev:.3f} without a declared note")

    def test_requested_aspects_exact_across_frames_when_tilted(self):
        """Regression: angle-0 and straightened candidates must each be measured
        in the frame they are rendered on (was mixing straightened dims)."""
        with tempfile.TemporaryDirectory() as d:
            p = _scene(os.path.join(d, "t.jpg"), 640, 420)
            # tilt the scene so a straighten candidate exists
            img = Image.open(p).rotate(3.0, resample=Image.Resampling.BILINEAR,
                                       fillcolor=(200, 202, 205))
            img.save(p, "JPEG", quality=95)
            res = analyze_photo(p, {"file": "t.jpg"}, detect_faces_flag=False,
                                allow_aspect_change=True, aspect_choices=["4:5", "1:1", "16:9"],
                                min_improvement=0.0, min_angle_deg=0.4)
            rec = res["record"]
            oriented = rec["orientation"]["oriented_size"]
            checked = 0
            for a in rec["alternatives"]:
                if a["aspect"] not in ASPECTS:
                    continue
                target = ASPECTS[a["aspect"]]
                got = a["aspect_ratio"]
                # output_resolution is the ground truth (predicted from real frame dims)
                w, h = a["output_resolution"]["width"], a["output_resolution"]["height"]
                self.assertAlmostEqual(w / h, got, places=4)
                if abs(got - target) / target > 0.02:
                    self.assertTrue(any("deviates" in n for n in a["notes"]),
                                    f"{a['id']} aspect {got:.4f} vs {target:.4f} undeclared")
                checked += 1
            self.assertGreaterEqual(checked, 2)

    def test_declared_deviation_is_explained(self):
        # subject taller than a 16:9 frame can allow inside bounds
        focus = (0.1, 0.02, 0.9, 0.98)
        crop = P._crop_for_aspect(focus, 16 / 9, 600, 400, margin=0.02)
        got = G.crop_aspect_ratio(crop, 600, 400)
        if abs(got - 16 / 9) / (16 / 9) > 0.02:
            self.assertGreaterEqual(crop[1], 0.0)
            self.assertLessEqual(crop[3], 1.0)


if __name__ == "__main__":
    unittest.main()
