"""Interoperability with photo-render: emitted XMP renders; geometry matches;
output resolution prediction matches actual; synthetic tilt straightened."""
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from photo_compose import siblings  # noqa: E402
from photo_compose import compose as C  # noqa: E402
from photo_compose import geometry as G  # noqa: E402
from photo_compose import orientation as O  # noqa: E402
from photo_compose import xmp_merge as X  # noqa: E402


def _tilted_scene(path, w=320, h=240, tilt_deg=4.0):
    img = Image.new("RGB", (w, h), (200, 200, 205))
    d = ImageDraw.Draw(img)
    # horizon line + verticals + a subject
    horizon_y = h // 2
    d.line([(0, horizon_y), (w, horizon_y)], fill=(60, 90, 60), width=3)
    d.rectangle([w * 0.4, h * 0.3, w * 0.6, h * 0.7], fill=(180, 60, 60))  # subject
    d.line([(w * 0.15, h), (w * 0.15, h * 0.2)], fill=(40, 40, 40), width=2)
    d.line([(w * 0.85, h), (w * 0.85, h * 0.2)], fill=(40, 40, 40), width=2)
    img = img.rotate(tilt_deg, resample=Image.Resampling.BILINEAR, expand=False, fillcolor=(200, 200, 205))
    img.save(path, "JPEG", quality=95)
    return path


class TestInterop(unittest.TestCase):
    def test_apply_straighten_crop_matches_photo_render(self):
        R = siblings.render_module()
        xmp = siblings.xmp_apply_module()
        with tempfile.TemporaryDirectory() as d:
            p = _tilted_scene(os.path.join(d, "scene.jpg"))
            oriented, code, _ = O.load_oriented(p, max_dim=0)
            angle = 3.0; crop = (0.1, 0.1, 0.9, 0.9)
            mine = G.apply_straighten_crop_pil(oriented, angle, crop)
            edits = xmp.Edits(has_crop=True, crop_left=crop[0], crop_top=crop[1],
                              crop_right=crop[2], crop_bottom=crop[3], crop_angle=angle)
            # photo-render applies orientation itself; compare geometry-only on oriented
            theirs = R._straighten_and_crop(oriented, edits)
            self.assertEqual(mine.size, theirs.size)
            a = np.asarray(mine).astype(int); b = np.asarray(theirs).astype(int)
            self.assertLessEqual(int(np.abs(a - b).max()), 0)  # identical PIL call

    def test_emitted_xmp_renders_via_photo_render(self):
        R = siblings.render_module(); xmp = siblings.xmp_apply_module()
        with tempfile.TemporaryDirectory() as d:
            p = _tilted_scene(os.path.join(d, "scene.jpg"))
            res = C.analyze_photo(p, {"file": "scene.jpg"}, detect_faces_flag=False,
                                  min_angle_deg=0.4, max_angle_deg=12.0)
            rec = res["record"]; best = res["best"]
            xmp_p = X.write_geometry_xmp(os.path.join(d, "scene.xmp"), best.angle_deg, best.crop,
                                         res["orientation"], has_crop=rec["changed"])
            doc = xmp.parse_xmp(xmp_p); self.assertIsNone(doc.parse_error)
            rendered = R.render_builtin(p, doc.edits)
            # predicted output resolution matches actual photo-render output
            self.assertEqual(rendered.size, (rec["output_resolution"]["width"], rec["output_resolution"]["height"]))
            # applied geometry fields present
            applied, unsupported = xmp.classify_for_backend(doc, "builtin")
            self.assertIn("crs:HasCrop", applied); self.assertIn("crs:CropAngle", applied)
            self.assertIn("crs:Orientation", applied)
            # no tonal fields invented by photo-compose
            for f in unsupported:
                self.assertNotIn(f, ("crs:Exposure2012", "crs:Contrast2012", "crs:WhiteBalance"))

    def test_output_resolution_matches_actual_fullres(self):
        R = siblings.render_module(); xmp = siblings.xmp_apply_module()
        with tempfile.TemporaryDirectory() as d:
            p = _tilted_scene(os.path.join(d, "s.jpg"), w=200, h=150)
            oriented, code, _ = O.load_oriented(p, max_dim=0)
            W, H = oriented.size
            angle = 2.0; crop = (0.05, 0.05, 0.95, 0.95)
            pred = G.predicted_output_size(W, H, angle, crop)
            xmp_p = X.write_geometry_xmp(os.path.join(d, "s.xmp"), angle, crop, code, has_crop=True)
            rendered = R.render_builtin(p, xmp.parse_xmp(xmp_p).edits)
            self.assertEqual(rendered.size, pred)

    def test_straighten_reduces_horizon_tilt(self):
        with tempfile.TemporaryDirectory() as d:
            p = _tilted_scene(os.path.join(d, "t.jpg"), tilt_deg=5.0)
            oriented, _, _ = O.load_oriented(p, max_dim=0)
            import cv2
            rgb = np.asarray(oriented.convert("RGB"))
            from photo_compose import horizon as HH
            before = HH.analyze(rgb)
            self.assertGreater(abs(before.horizon_tilt_deg or 0), 1.0)
            # apply straighten = horizon_tilt_to_angle
            ang = G.horizon_tilt_to_angle(before.horizon_tilt_deg or 0.0)
            out = G.apply_straighten_crop_pil(oriented, ang, G.FULL_CROP)
            after = HH.analyze(np.asarray(out.convert("RGB")))
            self.assertLess(abs(after.horizon_tilt_deg or 0), abs(before.horizon_tilt_deg or 0))


if __name__ == "__main__":
    unittest.main()
