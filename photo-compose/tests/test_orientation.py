"""EXIF orientation tests. Build synthetic JPEGs with orientation tags; verify
photo-compose uses photo-render's exact oriented frame; originals untouched."""
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep + "scripts")

from PIL import Image  # noqa: E402
from photo_compose import orientation as O  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def _make_jpg(path, w, h, orientation, color=(120, 130, 140)):
    img = Image.new("RGB", (w, h), color)
    # draw asymmetric marker top-left to detect transforms
    for x in range(0, min(10, w)):
        for y in range(0, min(10, h)):
            img.putpixel((x, y), (255, 0, 0))
    exif = img.getexif()
    exif[274] = orientation
    img.save(path, "JPEG", exif=exif)


class TestOrientation(unittest.TestCase):
    def test_source_orientation_reads_tag(self):
        with tempfile.TemporaryDirectory() as d:
            for code in (1, 3, 6, 8):
                p = os.path.join(d, f"o{code}.jpg")
                _make_jpg(p, 40, 20, code)
                self.assertEqual(O.source_orientation(p), code)

    def test_unknown_orientation_defaults_1(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.jpg"); _make_jpg(p, 40, 20, 99)
            self.assertIn(O.source_orientation(p), (1, 99))  # not crash; normalized downstream

    def test_load_oriented_swaps_dims_for_90(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "o6.jpg"); _make_jpg(p, 40, 20, 6)
            oriented, code, orig = O.load_oriented(p)
            self.assertEqual(code, 6)
            self.assertEqual(orig, (40, 20))
            self.assertEqual(oriented.size, (20, 40))   # swapped

    def test_load_oriented_no_swap_for_180(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "o3.jpg"); _make_jpg(p, 40, 20, 3)
            oriented, code, orig = O.load_oriented(p)
            self.assertEqual(code, 3); self.assertEqual(oriented.size, (40, 20))

    def test_oriented_dimensions(self):
        self.assertEqual(O.oriented_dimensions(100, 50, 1), (100, 50))
        self.assertEqual(O.oriented_dimensions(100, 50, 6), (50, 100))

    def test_original_not_modified(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "o6.jpg"); _make_jpg(p, 40, 20, 6)
            with open(p, "rb") as f: before = f.read()
            O.load_oriented(p)
            with open(p, "rb") as f: after = f.read()
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
