"""Smoke tests for photo-render (stdlib unittest; no network; no LightCraft needed).

Run:  python -m unittest discover -s scripts/tests -v
or:   python scripts/tests/test_smoke.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)

from pipeline import cli  # noqa: E402
from pipeline import config as C  # noqa: E402
from pipeline import render as R  # noqa: E402
from pipeline import xmp_apply  # noqa: E402

XMP_TMPL = """<?xml version='1.0' encoding='utf-8'?>
<x:xmpmeta xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"
 xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns:x="adobe:ns:meta/" xmlns:xmp="http://ns.adobe.com/xap/1.0/"
 xmlns:tiff="http://ns.adobe.com/tiff/1.0/">
<rdf:RDF><rdf:Description rdf:about=""
 crs:AlreadyApplied="False" crs:HasSettings="True" crs:ProcessVersion="{pv}"
 {attrs}>
{children}
</rdf:Description></rdf:RDF></x:xmpmeta>"""


def make_xmp(path, attrs="", children="", pv="11.0"):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(XMP_TMPL.format(attrs=attrs, children=children, pv=pv))


def make_png(path, size=(32, 24), color=(120, 100, 80)):
    img = Image.new("RGB", size, color)
    # add a bit of structure
    arr = np.asarray(img).copy()
    arr[::4, ::4] = (200, 180, 160)
    Image.fromarray(arr, "RGB").save(path)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


class XmpParsing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_core_fields(self):
        p = os.path.join(self.tmp, "a.xmp")
        make_xmp(p, attrs='crs:Exposure2012="1.25" crs:Contrast2012="-40" '
                 'crs:Highlights2012="-20" crs:Shadows2012="30" crs:Whites2012="10" '
                 'crs:Blacks2012="-15" crs:Saturation="25" crs:Vibrance="12" '
                 'crs:WhiteBalance="Custom" crs:Temperature="5200" crs:Tint="-5" '
                 'crs:HasCrop="True" crs:CropTop="0.1" crs:CropLeft="0.05" '
                 'crs:CropBottom="0.95" crs:CropRight="0.9" crs:CropAngle="1.5" '
                 'tiff:Orientation="6" crs:MadeUpField="hello" crs:CameraProfile="Adobe Color" '
                 'xmp:Rating="3"')
        doc = xmp_apply.parse_xmp(p)
        self.assertIsNone(doc.parse_error)
        e = doc.edits
        self.assertAlmostEqual(e.exposure_ev, 1.25)
        self.assertAlmostEqual(e.contrast, -40)
        self.assertAlmostEqual(e.highlights, -20)
        self.assertAlmostEqual(e.shadows, 30)
        self.assertAlmostEqual(e.whites, 10)
        self.assertAlmostEqual(e.blacks, -15)
        self.assertAlmostEqual(e.saturation, 25)
        self.assertAlmostEqual(e.vibrance, 12)
        self.assertEqual(e.white_balance, "Custom")
        self.assertAlmostEqual(e.temperature_k, 5200)
        self.assertAlmostEqual(e.tint, -5)
        self.assertTrue(e.has_crop)
        self.assertAlmostEqual(e.crop_top, 0.1)
        self.assertAlmostEqual(e.crop_left, 0.05)
        self.assertAlmostEqual(e.crop_bottom, 0.95)
        self.assertAlmostEqual(e.crop_right, 0.9)
        self.assertAlmostEqual(e.crop_angle, 1.5)
        self.assertEqual(e.orientation, 6)
        self.assertEqual(e.process_version, "11.0")
        self.assertTrue(e.pv2012)
        applied, unsupported = xmp_apply.classify_for_backend(doc, C.RENDERER_BUILTIN)
        self.assertIn("crs:Exposure2012", applied)
        self.assertIn("crs:Contrast2012", applied)
        self.assertIn("crs:WhiteBalance", applied)
        self.assertIn("crs:HasCrop", applied)
        self.assertIn("tiff:Orientation", applied)
        self.assertIn("crs:ProcessVersion", applied)
        # nothing silently dropped
        self.assertIn("crs:MadeUpField", unsupported)
        self.assertIn("crs:CameraProfile", unsupported)   # can't reproduce profile
        # metadata not counted as rendering
        self.assertNotIn("crs:AlreadyApplied", applied + unsupported)
        self.assertNotIn("xmp:Rating", applied + unsupported)
        self.assertIn("xmp:Rating", doc.known_non_rendering)

    def test_tone_curve_parsing(self):
        p = os.path.join(self.tmp, "curve.xmp")
        make_xmp(p, attrs='crs:ToneCurveName2012="Custom"',
                 children='<crs:ToneCurvePV2012><rdf:Seq>'
                          '<rdf:li>0, 0</rdf:li><rdf:li>128, 150</rdf:li><rdf:li>255, 255</rdf:li>'
                          '</rdf:Seq></crs:ToneCurvePV2012>')
        doc = xmp_apply.parse_xmp(p)
        self.assertIsNotNone(doc.edits.tone_curve)
        self.assertEqual(doc.edits.tone_curve[1], (128.0, 150.0))
        applied, _ = xmp_apply.classify_for_backend(doc, C.RENDERER_BUILTIN)
        self.assertIn("crs:ToneCurvePV2012", applied)
        self.assertIn("crs:ToneCurveName2012", applied)

    def test_process_version_legacy(self):
        p = os.path.join(self.tmp, "old.xmp")
        make_xmp(p, attrs='crs:Exposure="0.5" crs:Contrast="20" crs:Shadows="10"', pv="6.7")
        doc = xmp_apply.parse_xmp(p)
        self.assertFalse(doc.edits.pv2012)
        self.assertAlmostEqual(doc.edits.exposure_ev, 0.5)
        self.assertAlmostEqual(doc.edits.contrast, 20)
        self.assertAlmostEqual(doc.edits.shadows, 10)
        applied, _ = xmp_apply.classify_for_backend(doc, C.RENDERER_BUILTIN)
        self.assertIn("crs:Exposure", applied)
        self.assertIn("crs:Shadows", applied)

    def test_malformed_xmp_clear_error(self):
        p = os.path.join(self.tmp, "bad.xmp")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("<x:xmpmeta><not-closed>")
        doc = xmp_apply.parse_xmp(p)
        self.assertIsNotNone(doc.parse_error)

    def test_lightcraft_extra_supported_only_in_lightcraft_mode(self):
        p = os.path.join(self.tmp, "x.xmp")
        make_xmp(p, attrs='crs:Sharpness="60" crs:Clarity2012="20" crs:LuminanceSmoothing="30" '
                 'crs:ColorNoiseReduction="25" crs:Texture="10" crs:Exposure2012="0.2"')
        doc = xmp_apply.parse_xmp(p)
        _, unsup_builtin = xmp_apply.classify_for_backend(doc, C.RENDERER_BUILTIN)
        applied_lc, unsup_lc = xmp_apply.classify_for_backend(doc, C.RENDERER_LIGHTCRAFT)
        for f in ("crs:Sharpness", "crs:Clarity2012", "crs:LuminanceSmoothing",
                  "crs:ColorNoiseReduction", "crs:Texture"):
            self.assertIn(f, unsup_builtin)      # honest in builtin mode
            self.assertIn(f, applied_lc)         # applied by LightCraft
            self.assertNotIn(f, unsup_lc)


class BuiltinRenderer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_identity_no_edits(self):
        src = os.path.join(self.tmp, "a.png")
        make_png(src, color=(120, 100, 80))
        e = xmp_apply.Edits()
        img = R.render_builtin(src, e)
        out = os.path.join(self.tmp, "out.png")
        img.save(out)
        self.assertTrue(os.path.isfile(out))
        self.assertEqual(img.size, (32, 24))

    def test_exposure_increases_brightness(self):
        src = os.path.join(self.tmp, "a.png")
        make_png(src, color=(100, 100, 100))
        dark = np.asarray(R.render_builtin(src, xmp_apply.Edits(exposure_ev=0.0))).mean()
        bright = np.asarray(R.render_builtin(src, xmp_apply.Edits(exposure_ev=1.0))).mean()
        self.assertGreater(bright, dark)

    def test_saturation_desaturates(self):
        src = os.path.join(self.tmp, "a.png")
        make_png(src, color=(200, 100, 50))
        gray = np.asarray(R.render_builtin(src, xmp_apply.Edits(saturation=-100))).astype(float)
        # channels converge toward luma
        self.assertLess(np.std(gray[0, 0]), 1.0)

    def test_crop_applied(self):
        src = os.path.join(self.tmp, "a.png")
        make_png(src, size=(40, 40))
        e = xmp_apply.Edits(has_crop=True, crop_left=0.25, crop_top=0.25, crop_right=0.75, crop_bottom=0.75)
        img = R.render_builtin(src, e)
        self.assertEqual(img.size, (20, 20))

    def test_tone_curve_applied(self):
        src = os.path.join(self.tmp, "a.png")
        make_png(src, color=(128, 128, 128))
        # linear identity curve -> ~unchanged
        e = xmp_apply.Edits(tone_curve=[(0.0, 0.0), (255.0, 255.0)])
        base = np.asarray(R.render_builtin(src, xmp_apply.Edits())).astype(int)
        curved = np.asarray(R.render_builtin(src, e)).astype(int)
        self.assertLessEqual(np.abs(base - curved).max(), 2)
        # darkening curve -> darker
        e2 = xmp_apply.Edits(tone_curve=[(0.0, 0.0), (255.0, 128.0)])
        darker = np.asarray(R.render_builtin(src, e2)).mean()
        self.assertLess(darker, base.mean())

    def test_render_one_missing_source_clear_error(self):
        log = R.render_one(os.path.join(self.tmp, "nope.png"), None,
                           os.path.join(self.tmp, "o.jpg"), C.RENDERER_BUILTIN,
                           "jpeg", 92, "sRGB", None, None)
        self.assertEqual(log["status"], "error")
        self.assertIn("not found", log["error"])
        self.assertIn("applied_fields", log)
        self.assertIn("unsupported_fields", log)

    def test_formats_and_icc(self):
        src = os.path.join(self.tmp, "a.png")
        make_png(src)
        for fmt, ext in (("jpeg", ".jpg"), ("tiff", ".tif"), ("png", ".png")):
            out = os.path.join(self.tmp, "o" + ext)
            img = R.render_builtin(src, xmp_apply.Edits())
            R.save_output(img, out, fmt, 92, None)
            self.assertTrue(os.path.isfile(out))
            check = Image.open(out); check.load()
            self.assertEqual(check.mode, "RGB")


class XmpDiscovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.src_dir = os.path.join(self.tmp, "session")
        os.makedirs(self.src_dir)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_prefer_photo_develop_photo_ai_xmp(self):
        stem = "DSC1"
        src = os.path.join(self.src_dir, stem + ".JPG")
        make_png(src)
        # adjacent sidecar
        adj = os.path.join(self.src_dir, stem + ".xmp")
        make_xmp(adj, attrs='crs:Exposure2012="9"')
        # photo-develop output
        pd_dir = os.path.join(self.src_dir, "photo-ai", "xmp")
        os.makedirs(pd_dir)
        pd = os.path.join(pd_dir, stem + ".xmp")
        make_xmp(pd, attrs='crs:Exposure2012="0.1"')
        hit = xmp_apply.discover_xmp(src, source_dir=self.src_dir, stem=stem)
        self.assertEqual(os.path.normcase(hit), os.path.normcase(pd))  # prefer photo-develop

    def test_explicit_xmp_dir(self):
        stem = "DSC1"
        src = os.path.join(self.src_dir, stem + ".JPG"); make_png(src)
        xd = os.path.join(self.tmp, "myxmp"); os.makedirs(xd)
        target = os.path.join(xd, stem + ".xmp"); make_xmp(target)
        hit = xmp_apply.discover_xmp(src, xmp_arg=xd, source_dir=self.src_dir, stem=stem)
        self.assertEqual(os.path.normcase(hit), os.path.normcase(target))

    def test_explicit_xmp_file(self):
        stem = "DSC1"
        src = os.path.join(self.src_dir, stem + ".JPG"); make_png(src)
        target = os.path.join(self.tmp, "custom.xmp"); make_xmp(target)
        hit = xmp_apply.discover_xmp(src, xmp_arg=target, source_dir=self.src_dir, stem=stem)
        self.assertEqual(os.path.normcase(hit), os.path.normcase(target))

    def test_no_xmp_returns_none(self):
        stem = "DSC1"; src = os.path.join(self.src_dir, stem + ".JPG"); make_png(src)
        self.assertIsNone(xmp_apply.discover_xmp(src, source_dir=self.src_dir, stem=stem))


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.src = os.path.join(self.tmp, "session"); os.makedirs(self.src)
        self.out = os.path.join(self.tmp, "out")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_pairs(self, n=4):
        names = []
        for i in range(n):
            stem = f"IMG{i:04d}"
            p = os.path.join(self.src, stem + ".png")
            make_png(p, color=(100 + i * 10, 90, 80))
            names.append(p)
        return names

    def test_scan_mode_outputs_and_no_mutation(self):
        srcs = self._make_pairs(3)
        before = {p: sha256(p) for p in srcs}
        rc = cli.main(["--source", self.src, "--output", self.out, "--renderer", "builtin"])
        self.assertEqual(rc, 0)
        rendered = os.path.join(self.out, "rendered")
        self.assertTrue(os.path.isdir(rendered))
        produced = sorted(os.listdir(rendered))
        self.assertEqual(len(produced), 3)
        self.assertTrue(all(p.endswith(".jpg") for p in produced))
        # summary + report + per-image logs
        self.assertTrue(os.path.isfile(os.path.join(self.out, "summary.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.out, "report.html")))
        logs = os.listdir(os.path.join(self.out, "logs"))
        self.assertEqual(len(logs), 3)
        with open(os.path.join(self.out, "summary.json"), encoding="utf-8") as fh:
            summary = json.load(fh)
        self.assertEqual(summary["status"], "ok")
        self.assertTrue(summary["full_pipeline_claim"])
        self.assertEqual(summary["jpeg_quality"], 92)
        self.assertEqual(summary["format"], "jpeg")
        self.assertEqual(summary["color_space"], "sRGB")
        self.assertEqual(summary["counts"]["ok"], 3)
        for lg in summary["images"]:
            for key in ("applied_fields", "unsupported_fields", "source", "xmp",
                        "output", "renderer", "status", "error"):
                self.assertIn(key, lg)
        # no source mutation
        for p, h in before.items():
            self.assertEqual(sha256(p), h)
        # no source XMP created
        self.assertFalse(any(p.endswith(".xmp") for p in os.listdir(self.src)))

    def test_sample_mode_not_full_pipeline_claim(self):
        self._make_pairs(5)
        rc = cli.main(["--source", self.src, "--output", self.out, "--renderer", "builtin", "--sample", "2"])
        self.assertEqual(rc, 0)
        with open(os.path.join(self.out, "summary.json"), encoding="utf-8") as fh:
            summary = json.load(fh)
        self.assertEqual(summary["status"], "sample")
        self.assertFalse(summary["full_pipeline_claim"])
        self.assertTrue(summary["sample_mode"])
        self.assertEqual(summary["counts"]["total"], 2)
        self.assertIn("NOT a full-pipeline success claim", summary["claim"])
        self.assertEqual(len(os.listdir(os.path.join(self.out, "rendered"))), 2)

    def test_format_png_tiff_and_max_long_edge(self):
        self._make_pairs(1)
        rc = cli.main(["--source", self.src, "--output", self.out, "--renderer", "builtin",
                       "--format", "png", "--max-long-edge", "16"])
        self.assertEqual(rc, 0)
        rendered = os.path.join(self.out, "rendered")
        self.assertTrue(os.listdir(rendered)[0].endswith(".png"))
        img = Image.open(os.path.join(rendered, os.listdir(rendered)[0])); img.load()
        self.assertLessEqual(max(img.size), 16)

    def test_emit_xmp_only_when_requested_and_no_source_overwrite(self):
        stem_src = self._make_pairs(1)[0]
        xmp_dir = os.path.join(self.src, "xmps"); os.makedirs(xmp_dir)
        xmp = os.path.join(xmp_dir, os.path.splitext(os.path.basename(stem_src))[0] + ".xmp")
        make_xmp(xmp, attrs='crs:Exposure2012="0.3"')
        before = sha256(xmp)
        # without --emit-xmp: no rendered-xmp
        cli.main(["--source", self.src, "--output", self.out, "--renderer", "builtin", "--xmp", xmp_dir])
        self.assertFalse(os.path.isdir(os.path.join(self.out, "rendered-xmp")))
        # with --emit-xmp
        out2 = os.path.join(self.tmp, "out2")
        cli.main(["--source", self.src, "--output", out2, "--renderer", "builtin", "--xmp", xmp_dir, "--emit-xmp"])
        emitted_dir = os.path.join(out2, "rendered-xmp")
        self.assertTrue(os.path.isdir(emitted_dir))
        self.assertTrue(os.listdir(emitted_dir))
        # source XMP untouched
        self.assertEqual(sha256(xmp), before)
        # emitted copy content equals source bytes
        emitted = os.path.join(emitted_dir, os.listdir(emitted_dir)[0])
        self.assertEqual(sha256(emitted), before)

    def test_cull_keepers_reused_from_photo_cull_schema(self):
        stem = "IMG0001"
        make_png(os.path.join(self.src, stem + ".png"))
        make_png(os.path.join(self.src, "IMG0002.png"))
        cull_dir = os.path.join(self.tmp, "pre-cull-report"); os.makedirs(cull_dir)
        scores = [
            {"file": stem + ".png", "is_keeper": True, "category": "KEEP", "score": 9},
            {"file": "IMG0002.png", "is_keeper": False, "category": "REVIEW", "score": 1},
        ]
        with open(os.path.join(cull_dir, "scores.json"), "w", encoding="utf-8") as fh:
            json.dump(scores, fh)
        rc = cli.main(["--source", self.src, "--output", self.out, "--renderer", "builtin", "--cull", cull_dir])
        self.assertEqual(rc, 0)
        with open(os.path.join(self.out, "summary.json"), encoding="utf-8") as fh:
            summary = json.load(fh)
        self.assertEqual(summary["mode"], "cull")
        self.assertEqual(summary["counts"]["total"], 1)   # only the keeper
        self.assertEqual(os.listdir(os.path.join(self.out, "rendered"))[0], stem + ".jpg")

    def test_missing_cull_source_reported_not_silent(self):
        cull_dir = os.path.join(self.tmp, "cull"); os.makedirs(cull_dir)
        scores = [{"file": "GHOST.png", "is_keeper": True, "category": "KEEP"}]
        with open(os.path.join(cull_dir, "scores.json"), "w", encoding="utf-8") as fh:
            json.dump(scores, fh)
        rc = cli.main(["--source", self.src, "--output", self.out, "--renderer", "builtin", "--cull", cull_dir])
        self.assertEqual(rc, 2)
        with open(os.path.join(self.out, "summary.json"), encoding="utf-8") as fh:
            summary = json.load(fh)
        self.assertEqual(summary["counts"]["error"], 1)
        self.assertEqual(summary["images"][0]["status"], "error")
        self.assertIsNone(summary["images"][0]["xmp"])

    def test_keep_pairs_no_output_collision(self):
        stem = "IMG0009"
        make_png(os.path.join(self.src, stem + ".png"))
        make_png(os.path.join(self.src, stem + ".jpg"))
        rc = cli.main(["--source", self.src, "--output", self.out, "--renderer", "builtin", "--keep-pairs"])
        self.assertEqual(rc, 0)
        rendered = os.listdir(os.path.join(self.out, "rendered"))
        self.assertEqual(len(rendered), 2)
        self.assertEqual(len(set(r.lower() for r in rendered)), 2)
        logs = os.listdir(os.path.join(self.out, "logs"))
        self.assertEqual(len(logs), 2)

    def test_applied_and_unsupported_fields_end_to_end(self):
        stem = "IMG0007"
        make_png(os.path.join(self.src, stem + ".png"))
        xmp = os.path.join(self.src, stem + ".xmp")
        make_xmp(xmp, attrs='crs:Exposure2012="0.5" crs:Contrast2012="15" crs:Bogus="x" crs:CameraProfile="Vivid"')
        cli.main(["--source", self.src, "--output", self.out, "--renderer", "builtin"])
        with open(os.path.join(self.out, "summary.json"), encoding="utf-8") as fh:
            summary = json.load(fh)
        self.assertIn("crs:Exposure2012", summary["applied_fields"])
        self.assertIn("crs:Contrast2012", summary["applied_fields"])
        self.assertIn("crs:Bogus", summary["unsupported_fields"])
        self.assertIn("crs:CameraProfile", summary["unsupported_fields"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
