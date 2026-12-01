"""Unit tests for exporting.py: collision, overwrite, stable order, no-op, nothing extra."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)

from pipeline import exporting  # noqa: E402


def touch(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


class TestExporting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.rendered = os.path.join(self.tmp, "work", "photo-render", "rendered")
        self.export = os.path.join(self.tmp, "session", "Export")
        self.parent = os.path.join(self.tmp, "session")
        self.work = os.path.join(self.tmp, "work")
        os.makedirs(self.parent, exist_ok=True)
        # create rendered images out of order
        touch(os.path.join(self.rendered, "B.jpg"), b"B")
        touch(os.path.join(self.rendered, "a.jpg"), b"a")
        touch(os.path.join(self.rendered, "C.PNG"), b"C")
        touch(os.path.join(self.rendered, "notimage.txt"), b"nope")  # ignored
        touch(os.path.join(self.rendered, "nested", "x.jpg"), b"nested")  # not recursed
        # render summary + report + rendered-xmp
        touch(os.path.join(self.tmp, "work", "photo-render", "summary.json"), b"{}")
        touch(os.path.join(self.tmp, "work", "photo-render", "report.html"), b"<html></html>")
        touch(os.path.join(self.tmp, "work", "photo-render", "rendered-xmp", "B.xmp"), b"<x/>")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def rendered_xmp(self):
        return os.path.join(self.tmp, "work", "photo-render", "rendered-xmp")

    def summary(self):
        return os.path.join(self.tmp, "work", "photo-render", "summary.json")

    def report(self):
        return os.path.join(self.tmp, "work", "photo-render", "report.html")

    def test_copy_not_move_stable_order_unique(self):
        res = exporting.export_rendered(self.rendered, self.rendered_xmp(), self.summary(), self.report(),
                                        self.export, parent=self.parent, work_dir=self.work,
                                        overwrite=False, emit_xmp=False)
        names = sorted(os.path.basename(p) for p in res.images)
        self.assertEqual(names, ["B.jpg", "C.PNG", "a.jpg"])   # stable; non-images + nested excluded
        # COPIED not moved: sources remain
        self.assertTrue(os.path.isfile(os.path.join(self.rendered, "B.jpg")))
        # order stable
        self.assertEqual([os.path.basename(p) for p in res.images], ["a.jpg", "B.jpg", "C.PNG"])
        # summary + report copied
        self.assertTrue(os.path.isfile(os.path.join(self.export, "summary.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.export, "report.html")))
        # rendered-xmp NOT copied unless emit_xmp
        self.assertFalse(os.path.isfile(os.path.join(self.export, "B.xmp")))

    def test_emit_xmp_copied(self):
        res = exporting.export_rendered(self.rendered, self.rendered_xmp(), self.summary(), self.report(),
                                        self.export, parent=self.parent, work_dir=self.work,
                                        overwrite=False, emit_xmp=True)
        self.assertEqual([os.path.basename(p) for p in res.emitted_xmp], ["B.xmp"])
        self.assertTrue(os.path.isfile(os.path.join(self.export, "B.xmp")))
        self.assertTrue(os.path.isfile(os.path.join(self.rendered_xmp(), "B.xmp")))  # source untouched

    def test_collision_name_2_ext(self):
        os.makedirs(self.export, exist_ok=True)
        touch(os.path.join(self.export, "a.jpg"), b"old")  # pre-existing
        res = exporting.export_rendered(self.rendered, self.rendered_xmp(), None, None,
                                        self.export, parent=self.parent, work_dir=self.work,
                                        overwrite=False, emit_xmp=False, copy_summary=False, copy_report=False)
        names = sorted(os.path.basename(p) for p in res.images)
        self.assertIn("a-2.jpg", names)      # collision -> name-2.ext
        on_disk = sorted(os.listdir(self.export))
        self.assertIn("a.jpg", on_disk)      # pre-existing untouched
        self.assertIn("a-2.jpg", on_disk)
        with open(os.path.join(self.export, "a.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), b"old")

    def test_overwrite_export(self):
        os.makedirs(self.export, exist_ok=True)
        touch(os.path.join(self.export, "a.jpg"), b"old")
        res = exporting.export_rendered(self.rendered, self.rendered_xmp(), None, None,
                                        self.export, parent=self.parent, work_dir=self.work,
                                        overwrite=True, emit_xmp=False, copy_summary=False, copy_report=False)
        names = sorted(os.path.basename(p) for p in res.images)
        self.assertIn("a.jpg", names)
        self.assertNotIn("a-2.jpg", names)   # no collision name when overwriting
        with open(os.path.join(self.export, "a.jpg"), "rb") as fh:
            self.assertEqual(fh.read(), b"a")

    def test_noop_if_already_inside_export(self):
        inside = os.path.join(self.export, "rendered")
        os.makedirs(inside, exist_ok=True); touch(os.path.join(inside, "a.jpg"))
        before = sorted(os.listdir(self.export))
        res = exporting.export_rendered(inside, self.rendered_xmp(), None, None,
                                        self.export, parent=self.parent, work_dir=self.work,
                                        overwrite=False, emit_xmp=False)
        self.assertTrue(res.no_op)
        self.assertEqual(sorted(os.listdir(self.export)), before)

    def test_nothing_extra_written(self):
        res = exporting.export_rendered(self.rendered, self.rendered_xmp(), self.summary(), self.report(),
                                        self.export, parent=self.parent, work_dir=self.work,
                                        overwrite=False, emit_xmp=True)
        allowed_exts = {".jpg", ".png", ".tif", ".tiff", ".jpeg", ".xmp", ".json", ".html"}
        for n in os.listdir(self.export):
            self.assertIn(os.path.splitext(n)[1].lower(), allowed_exts)

    def test_compute_export_dir(self):
        self.assertEqual(os.path.basename(exporting.compute_export_dir(self.parent, None)), "Export")
        self.assertEqual(exporting.compute_export_dir(self.parent, None), os.path.join(self.parent, "Export"))
        ov = os.path.join(self.tmp, "elsewhere")
        self.assertEqual(exporting.compute_export_dir(self.parent, ov), os.path.abspath(ov))

    def test_named_ancestor(self):
        self.assertTrue(exporting.named_ancestor(os.path.join(self.parent, "Export"), "Export"))
        self.assertTrue(exporting.named_ancestor(os.path.join(self.parent, "Export", "sub"), "Export"))
        self.assertFalse(exporting.named_ancestor(self.parent, "Export"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

