import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import subject


def _row(name, cluster, value, keeper=False, score=90):
    return {"file": name, "cluster": cluster, "is_keeper": keeper, "is_duplicate": not keeper,
            "duplicate_of": None, "technical_category": "KEEP", "category": "KEEP",
            "score": score, "reasons": [], "metrics": {"subject_sharpness": value}}


class SubjectFocusTests(unittest.TestCase):
    def test_focus_ratio_drops_when_the_subject_is_soft(self):
        rng = np.random.default_rng(3)
        sharp = cv2.GaussianBlur(rng.integers(0, 255, (300, 300)).astype(np.float32), (0, 0), 0.7)
        soft = cv2.GaussianBlur(sharp, (0, 0), 2.0)
        region = np.zeros(sharp.shape, bool)
        region[80:220, 80:220] = True
        self.assertGreater(subject.focus_ratio(sharp, region), subject.focus_ratio(soft, region) * 1.5)
        self.assertIsNone(subject.focus_ratio(sharp, np.zeros(sharp.shape, bool)))

    def test_threshold_is_relative_to_the_session(self):
        values = [0.44] * 10 + [None]
        self.assertAlmostEqual(subject.soft_threshold(values, 0.78, 0.3), 0.3432)
        self.assertEqual(subject.soft_threshold([0.5, 0.4], 0.78, 0.3), 0.3)

    def test_soft_leader_gives_way_to_sharp_frame_of_the_same_moment(self):
        rows = [_row("a.jpg", (0, 1), 0.25, keeper=True), _row("b.jpg", (0, 1), 0.46)]
        changes = subject.drop_soft_keepers(rows, 0.34)
        self.assertEqual(len(changes), 1)
        self.assertFalse(rows[0]["is_keeper"])
        self.assertTrue(rows[1]["is_keeper"])
        self.assertEqual(rows[0]["duplicate_of"], "b.jpg")

    def test_soft_moment_leaves_the_delivery(self):
        rows = [_row("a.jpg", (0, 1), 0.25, keeper=True), _row("b.jpg", (0, 1), 0.26)]
        subject.drop_soft_keepers(rows, 0.34)
        self.assertFalse(any(r["is_keeper"] for r in rows))
        self.assertIn("sujeito desfocado", rows[0]["reasons"][0])

    def test_unmeasured_frames_are_left_alone(self):
        rows = [_row("a.jpg", (0, 1), None, keeper=True)]
        self.assertEqual(subject.drop_soft_keepers(rows, 0.34), [])
        self.assertTrue(rows[0]["is_keeper"])


if __name__ == "__main__":
    unittest.main()
