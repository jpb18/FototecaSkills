"""Unit tests for the develop engine (no camera, no LightCraft required).

Run either way:
    python -m unittest discover -s scripts/tests -v
    pytest scripts/tests -q
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import cv2

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from pipeline import analyze, renderer, scene, session, style, tone  # noqa: E402
from pipeline.raw import clean_chroma  # noqa: E402
import run_pipeline  # noqa: E402

RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
CRS = "http://ns.adobe.com/camera-raw-settings/1.0/"


def _grey(level: float, shape=(64, 96)) -> np.ndarray:
    return np.full(shape + (3,), level, dtype=np.float32)


class ToneTests(unittest.TestCase):
    def test_bounded_lift_preserves_black_and_white(self):
        image = np.array([[[0.0, 0.1, 0.25], [0.75, 0.90, 1.0]]])
        target = run_pipeline._lift_target(image, 0.28)
        self.assertEqual(target[0, 0, 0], 0)
        self.assertEqual(target[0, 1, 2], 1)
        self.assertGreater(target[0, 0, 2] - 0.25, 4 * (target[0, 1, 1] - 0.9))

    def test_colour_cleanup_reduces_chroma_grain_without_blurring_luma(self):
        lab = np.full((96, 128, 3), 128, dtype=np.uint8)
        lab[:, :64, 0] = 60
        lab[:, 64:, 0] = 145
        rng = np.random.default_rng(42)
        lab[:, :, 1:] = 128 + rng.integers(-9, 10, lab[:, :, 1:].shape)
        image = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
        before = cv2.cvtColor(image, cv2.COLOR_RGB2LAB).astype(float)
        after = cv2.cvtColor(clean_chroma(image, 0.9), cv2.COLOR_RGB2LAB).astype(float)
        self.assertLess(float(after[:, :58, 1:].std()), 0.45 * float(before[:, :58, 1:].std()))
        self.assertLess(float(np.mean(abs(after[:, :, 0] - before[:, :, 0]))), 1.0)

    def test_curve_is_monotone_and_anchored(self):
        rng = np.random.default_rng(7)
        base = np.clip(rng.normal(0.10, 0.04, (256, 256)).astype(np.float32), 1e-4, 1)
        target = np.clip(base * 3.1, 1e-4, 1)
        lut = tone.percentile_curve(base, target)
        self.assertEqual(lut.shape, (256,))
        self.assertTrue(tone.monotone_ok(lut))
        # the target may never reach white, so the curve need not either
        self.assertGreater(float(lut[128]), float(lut[0]))
        self.assertGreater(float(lut[-1]), 0.5)

    def test_curve_hits_the_target_percentiles(self):
        rng = np.random.default_rng(11)
        base = np.clip(rng.normal(0.12, 0.05, (512, 512)).astype(np.float32), 1e-4, 1)
        target = np.clip(base ** 0.55 * 0.9, 1e-4, 1)
        lut = tone.percentile_curve(base, target)
        # the LUT's input axis is sRGB code, as in the renderer
        mapped = tone.srgb_to_linear(
            np.interp(tone.linear_to_srgb(base), np.linspace(0, 1, 256), lut))
        for p in (10, 50, 90):
            want = np.percentile(target, p)
            got = np.percentile(mapped, p)
            self.assertLess(abs(got - want) / max(want, 1e-4), 0.05,
                            f"p{p}: {got:.4f} vs {want:.4f}")

    def test_strength_zero_is_identity(self):
        base = np.clip(np.linspace(0.01, 0.9, 128 * 128).reshape(128, 128), 0, 1).astype(np.float32)
        lut = tone.percentile_curve(base, np.clip(base * 4, 0, 1), strength=0.0)
        np.testing.assert_allclose(lut, np.linspace(0, 1, 256), atol=1e-6)

    def test_highlights_keep_separation(self):
        """A compressed but not clipped shoulder must not become a flat plateau."""
        base = np.clip(np.linspace(0.0, 1.0, 600 * 600).reshape(600, 600).astype(np.float32), 1e-4, 1)
        target = np.clip(base ** 0.45, 0, 0.96)      # bright shoulder, no clipping
        lut = tone.percentile_curve(base, target)
        self.assertTrue(tone.monotone_ok(lut))
        self.assertGreaterEqual(float(lut[-1]), 0.95)
        top = np.round(lut[220:], 4)
        self.assertGreater(len(np.unique(top)), 20, "top of the curve flattened prematurely")
        self.assertGreater(float(lut[-1]), float(lut[219]))

    def test_ev_shift_is_bounded(self):
        dark = _grey(0.001)
        bright = _grey(0.9)
        self.assertLessEqual(abs(tone.ev_shift(dark, bright, limit=2.0)), 2.0)

    def test_vibrance_is_clamped(self):
        self.assertEqual(tone.vibrance_for(10.0), 35)
        self.assertEqual(tone.vibrance_for(0.0), -35)
        self.assertGreater(tone.vibrance_for(1.2), 0)


class RendererTests(unittest.TestCase):
    def test_neutral_settings_do_not_change_pixels(self):
        img = _grey(0.35)
        out = renderer.apply_edits(img, dict(renderer.IDENTITY_ATTRIBUTES))
        np.testing.assert_allclose(out, img, atol=2e-3)

    def test_exposure_is_linear_light(self):
        img = _grey(0.25)
        out = renderer.apply_edits(img, {"Exposure2012": 1.0})
        lin_in = tone.srgb_to_linear(img)[..., 0]
        lin_out = tone.srgb_to_linear(out)[..., 0]
        np.testing.assert_allclose(lin_out / lin_in, 2.0, rtol=0.05)

    def test_curve_is_applied(self):
        img = np.tile(np.linspace(0, 1, 256, dtype=np.float32).reshape(1, 256, 1), (4, 1, 3))
        lut = np.linspace(0, 1, 256) ** 0.6
        points = tone.lut_to_xmp_points(lut.astype(np.float32))
        out = renderer.apply_edits(img, {"ToneCurvePV2012": points})
        mid = out[0, 128, 0]
        self.assertAlmostEqual(float(mid), float(lut[128]), places=2)


class AnalyzeTests(unittest.TestCase):
    def test_white_balance_trim_is_conservative(self):
        self.assertEqual(analyze.white_balance_trim({"a": 0.0, "b": 0.0, "population": 0.0})["Temperature"], 0)
        small = analyze.white_balance_trim({"a": -0.002, "b": -0.006, "population": 0.10})
        self.assertEqual(small["Temperature"], 0)
        big = analyze.white_balance_trim({"a": 0.0, "b": 0.05, "population": 0.10})
        self.assertLess(big["Temperature"], 0)
        self.assertGreaterEqual(big["Temperature"], -120)

    def test_noise_and_banding_are_bounded(self):
        rng = np.random.default_rng(3)
        flat = _grey(0.4)
        self.assertLess(analyze.noise_sigma(flat), 1e-3)
        noisy = np.clip(flat + rng.normal(0, 0.02, flat.shape).astype(np.float32), 0, 1)
        self.assertGreater(analyze.noise_sigma(noisy), 1e-3)
        self.assertGreaterEqual(analyze.banding_score(noisy), 0.0)
        self.assertLessEqual(analyze.banding_score(noisy), 1.0)


class SceneTests(unittest.TestCase):
    def test_group_key_buckets_iso_and_time(self):
        a = {"exif": {"EXIF ISOSpeedRatings": "1600", "EXIF DateTimeOriginal": "2026:11:29 20:31:07"}}
        b = {"exif": {"EXIF ISOSpeedRatings": "1600", "EXIF DateTimeOriginal": "2026:11:29 20:33:00"}}
        c = {"exif": {"EXIF ISOSpeedRatings": "200", "EXIF DateTimeOriginal": "2026:11:29 20:31:07"}}
        self.assertEqual(scene.group_key(a), scene.group_key(b))
        self.assertNotEqual(scene.group_key(a), scene.group_key(c))

    def test_blend_pulls_towards_group_and_stays_monotone(self):
        own = {"Exposure2012": 0.4, "Vibrance": 10,
               "ToneCurvePV2012": tone.lut_to_xmp_points(np.linspace(0, 1, 256) ** 1.2)}
        group = {"Exposure2012": 0.0, "Vibrance": 0,
                 "ToneCurvePV2012": tone.lut_to_xmp_points(np.linspace(0, 1, 256) ** 1.4)}
        merged = scene.blend_into_frame(own, group, weight=0.5)
        self.assertAlmostEqual(merged["Exposure2012"], 0.2, places=2)
        ys = [p[1] for p in merged["ToneCurvePV2012"]]
        self.assertTrue(tone.monotone_ok(np.array(ys)))
        # never fully collapses to the group
        own_mid = own["ToneCurvePV2012"][128][1]
        group_mid = group["ToneCurvePV2012"][128][1]
        self.assertNotAlmostEqual(merged["ToneCurvePV2012"][128][1], group_mid, places=2)
        self.assertNotAlmostEqual(merged["ToneCurvePV2012"][128][1], own_mid, places=2)


def _shot(stem, clock, shutter="1/100", f="8", iso="640", exposure=0.0):
    row = {"exif": {"EXIF DateTimeOriginal": f"2026:01:10 {clock}", "EXIF ExposureTime": shutter,
                    "EXIF FNumber": f, "EXIF ISOSpeedRatings": iso}}
    return {"stem": stem, "row": row, "plan": {"Exposure2012": exposure}}


class SessionTests(unittest.TestCase):
    def test_scenes_split_on_pause_and_on_a_different_exposure(self):
        items = [_shot("a", "10:00:00"), _shot("b", "10:03:00", shutter="1/125"),
                 _shot("c", "10:04:00", f="22"),            # 3 stops less light: other setup
                 _shot("d", "10:30:00")]                     # after a 26 min pause
        scenes = [[i["stem"] for i in members] for members in session.build_scenes(items)]
        self.assertIn(["a", "b"], scenes)
        self.assertIn(["c"], scenes)
        self.assertIn(["d"], scenes)

    def test_scene_white_balance_is_one_absolute_value(self):
        wb = session.scene_white_balance([{"Temperature": 3285, "Tint": 21},
                                          {"Temperature": 4246, "Tint": 15},
                                          {"Temperature": 4300, "Tint": 12}, None])
        self.assertEqual(wb, {"Temperature": 4250, "Tint": 15})
        self.assertIsNone(session.scene_white_balance([None]))

    def test_exposure_sync_equalizes_the_lit_subject(self):
        items = [_shot("a", "10:00:00", exposure=0.1), _shot("b", "10:00:05", exposure=0.6),
                 _shot("c", "10:00:09", exposure=0.3)]
        for item, key in zip(items, (0.40, 0.20, 0.40)):   # b: wide frame rendered a stop darker
            item["rationale"] = {"key_luminance": key}
        synced = session.sync_exposure(items)
        self.assertEqual(synced["a"], 0.1)
        self.assertAlmostEqual(synced["b"], 1.6, places=2)

    def test_exposure_floor_lifts_a_dark_setup(self):
        items = [_shot("a", "10:00:00", exposure=0.0), _shot("b", "10:00:05", exposure=0.0)]
        for item in items:
            item["rationale"] = {"key_luminance": 0.1}
        synced = session.sync_exposure(items, floor=0.2)
        self.assertEqual((synced["a"], synced["b"]), (1.0, 1.0))

    def test_tonal_recovery_opens_dark_areas_and_holds_highlights(self):
        img = np.full((100, 100, 3), 0.5, np.float32)
        self.assertEqual(run_pipeline.tonal_recovery(img)["Shadows2012"], 0)
        img[:40] = 0.02      # dark audience
        img[:5, :20] = 1.0   # blown screen corner
        rec = run_pipeline.tonal_recovery(img)
        self.assertGreater(rec["Shadows2012"], 0)
        self.assertLess(rec["Highlights2012"], 0)

    def test_trim_needs_an_absolute_base(self):
        trim = {"Temperature": -80, "Tint": 2, "reason": "neutral patch"}
        as_shot = run_pipeline.resolve_white_balance(trim, None)
        self.assertEqual((as_shot["mode"], as_shot["Temperature"]), ("as-shot", 0))
        scene_wb = run_pipeline.resolve_white_balance(trim, {"Temperature": 4250, "Tint": 15})
        self.assertEqual((scene_wb["Temperature"], scene_wb["Tint"]), (4170, 17))
        attrs = renderer.identity_attributes(scene_wb)
        self.assertEqual((attrs["WhiteBalance"], attrs["Temperature"], attrs["Tint"]),
                         ("Custom", 4170, 17))
        self.assertEqual(renderer.identity_attributes(None)["WhiteBalance"], "As Shot")


class StyleTests(unittest.TestCase):
    def test_ridge_recovers_a_known_slope(self):
        rows = []
        for i in range(40):
            iso = 100 + i * 100
            record = {"exif": {"EXIF ISOSpeedRatings": str(iso)},
                      "metrics": {"mean_lum": 100 + i, "hl_clip": 0.0, "sh_clip": 0.001 * i}}
            x = style.feature_vector(record)
            rows.append((x, {"Shadows2012": 0.8 * (iso - 100) / 100.0}))
        model = style.fit_ridge(rows)
        self.assertIsNotNone(model)
        delta_small = style.predict({"regression": model}, rows[0][0] and {
            "exif": {"EXIF ISOSpeedRatings": "100"}, "metrics": {"mean_lum": 100}})
        delta_large = style.predict({"regression": model}, {
            "exif": {"EXIF ISOSpeedRatings": "4000"}, "metrics": {"mean_lum": 100}})
        self.assertGreater(delta_large["Shadows2012"], delta_small["Shadows2012"])

    def test_fallback_to_mean_when_history_is_short(self):
        profile = {"learned_adjustments": {"Shadows2012": 6.0}}
        out = style.predict(profile, {"exif": {"EXIF ISOSpeedRatings": "800"}, "metrics": {}})
        self.assertAlmostEqual(out["Shadows2012"], 6.0)

    def test_deltas_are_bounded(self):
        profile = {"regression": {"coefficients": {"Shadows2012": {
            "features": ["bias"], "values": [500.0]}}}}
        out = style.predict(profile, {})
        self.assertLessEqual(abs(out["Shadows2012"]), style.BOUNDS["Shadows2012"])


class XmpTests(unittest.TestCase):
    def test_sidecar_roundtrip(self):
        lut = np.linspace(0, 1, 256) ** 1.1
        settings = dict(renderer.IDENTITY_ATTRIBUTES)
        settings.update({"Exposure2012": 0.42, "Vibrance": 7, "Sharpness": 41,
                         "ToneCurveName2012": "Custom",
                         "ToneCurvePV2012": [(int(x), round(float(y), 2))
                                             for x, y in tone.lut_to_xmp_points(lut.astype(np.float32))]})
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "DSC0001.xmp"
            run_pipeline.write_xmp(dest, {"category": "KEEP", "is_keeper": True}, settings)
            root = ET.parse(dest).getroot()
            desc = root.find(f".//{{{RDF}}}Description")
            self.assertEqual(desc.get(f"{{{CRS}}}Exposure2012"), "0.42")
            self.assertEqual(desc.get(f"{{{CRS}}}ToneCurveName2012"), "Custom")
            curve = root.find(f".//{{{CRS}}}ToneCurvePV2012")
            self.assertIsNotNone(curve)
            items = curve.findall(f".//{{{RDF}}}li")
            self.assertEqual(len(items), 256)
            first = [float(v) for v in items[0].text.split(",")]
            self.assertEqual(first[0], 0.0)
            self.assertAlmostEqual(first[1], 0.0, places=2)

    def test_no_curve_when_not_requested(self):
        settings = dict(renderer.IDENTITY_ATTRIBUTES)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "DSC0002.xmp"
            run_pipeline.write_xmp(dest, {"category": "REVIEW"}, settings)
            root = ET.parse(dest).getroot()
            self.assertIsNone(root.find(f".//{{{CRS}}}ToneCurvePV2012"))


class ClampTests(unittest.TestCase):
    def test_clamp_keeps_values_legal(self):
        settings = {"Exposure2012": 9, "Highlights2012": -500, "Shadows2012": 500,
                    "Whites2012": 0, "Blacks2012": 0, "Contrast2012": 0,
                    "Vibrance": 900, "Saturation": -900, "Sharpness": 999,
                    "LuminanceSmoothing": -10, "ColorNoiseReduction": 400}
        run_pipeline._clamp(settings)
        self.assertEqual(settings["Exposure2012"], 2.0)
        self.assertEqual(settings["Highlights2012"], -100)
        self.assertEqual(settings["Shadows2012"], 100)
        self.assertEqual(settings["Vibrance"], 100)
        self.assertEqual(settings["Saturation"], -100)
        self.assertEqual(settings["Sharpness"], 150)
        self.assertEqual(settings["LuminanceSmoothing"], 0)
        self.assertEqual(settings["ColorNoiseReduction"], 100)


if __name__ == "__main__":
    unittest.main()
