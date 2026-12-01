"""Subject-led stage framing: drop the audience, keep every person whole."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from photo_compose import framing as FR  # noqa: E402


def _stage(people, audience_from=0.8, h=400, w=600):
    rgb = np.full((h, w, 3), (200, 180, 140), np.uint8)       # lit stage wall
    importance = np.zeros((h, w), np.float32)
    for l, t, r, b in people:
        rgb[int(t * h):int(b * h), int(l * w):int(r * w)] = (60, 50, 90)
        importance[int(t * h):int((t + 0.08) * h), int(l * w):int(r * w)] = 1.0
    if audience_from < 1.0:
        rows = slice(int(audience_from * h), h)
        rgb[rows] = 20                                          # dark heads
        rgb[rows, ::7] = 45
    return rgb, importance


class StageFramingTests(unittest.TestCase):
    def test_crop_removes_audience_and_keeps_people(self):
        people = [(0.40, 0.18, 0.46, 0.75), (0.55, 0.20, 0.61, 0.75)]
        rgb, imp = _stage(people)
        crop = FR.stage_crop(rgb, imp)
        self.assertIsNotNone(crop)
        l, t, r, b = crop
        self.assertLessEqual(b, 0.81)
        for pl, pt, pr, pb in people:
            self.assertTrue(l <= pl and r >= pr and t <= pt and b >= pb)
        self.assertAlmostEqual(r - l, b - t, places=3)            # frame's own aspect ratio

    def test_no_audience_no_crop(self):
        rgb, imp = _stage([(0.40, 0.30, 0.46, 0.75)], audience_from=1.0)
        self.assertIsNone(FR.stage_crop(rgb, imp))

    def test_guarded_faces_stay_inside_the_crop(self):
        rgb, imp = _stage([(0.45, 0.20, 0.51, 0.75)])
        face = (0.10, 0.25, 0.14, 0.31)
        l, t, r, b = FR.stage_crop(rgb, imp, guard=[face])
        self.assertTrue(l <= face[0] and r >= face[2] and t <= face[1] and b >= face[3])

    def test_faint_person_at_head_height_is_kept_whole(self):
        rgb, imp = _stage([(0.40, 0.18, 0.46, 0.75)])
        imp[int(0.20 * 400):int(0.70 * 400), int(0.80 * 600):int(0.84 * 600)] = 0.12   # unsure person
        l, t, r, b = FR.stage_crop(rgb, imp)
        self.assertGreaterEqual(r, 0.84)


if __name__ == "__main__":
    unittest.main()
