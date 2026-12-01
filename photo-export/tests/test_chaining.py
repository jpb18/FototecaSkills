"""Chaining order + reuse + no-silent-drop + no-mutation tests using fake siblings."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, HERE)

from pipeline import cli  # noqa: E402
from pipeline import config as C  # noqa: E402

import _fakes  # noqa: E402


class ChainingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.skills = _fakes.make_fake_siblings(self.tmp, sys.executable)
        self.log = os.path.join(self.tmp, "invocations.jsonl")
        self._old_env = dict(os.environ)
        os.environ["OPENCODE_SKILLS_DIR"] = self.skills
        os.environ["PHOTO_EXPORT_TEST_LOG"] = self.log
        # source session
        self.source = os.path.join(self.tmp, "session")
        os.makedirs(self.source)
        for name in ("DSC00001.jpg", "DSC00002.jpg"):
            with open(os.path.join(self.source, name), "wb") as fh:
                fh.write(b"\xff\xd8\xff\xe0SRC" + name.encode() + b"\xff\xd9")
        self.work = os.path.join(self.tmp, "work")

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._old_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_main(self, extra=None, source=None):
        argv = ["--source", source or self.source, "--work-dir", self.work]
        argv += (extra or [])
        return cli.main(argv)

    def stages(self):
        return _fakes.read_log(self.log)


class TestChainingOrder(ChainingBase):
    def test_order_cull_develop_compose_render_then_export(self):
        before_src = _fakes.tree_hashes(self.source)
        before_skills = _fakes.tree_hashes(self.skills)
        rc = self.run_main(["--no-faces"])
        self.assertEqual(rc, 0)
        seq = [s["stage"] for s in self.stages()]
        self.assertEqual(seq, ["cull", "develop", "compose", "render"])

        cull = self.stages()[0]["argv"]
        dev = self.stages()[1]
        compose = self.stages()[2]["argv"]
        ren = self.stages()[3]["argv"]
        self.assertIn("--automatic", compose)

        # photo-cull: only documented flags; output into <WORK>, not parent
        self.assertIn("--source", cull); self.assertIn("--output", cull)
        self.assertIn("--no-faces", cull)
        self.assertNotIn("--adjacent-sidecars", cull)
        cull_out = cull[cull.index("--output") + 1]
        self.assertEqual(os.path.normcase(cull_out),
                         os.path.normcase(os.path.join(self.work, "pre-cull-report")))
        self.assertNotEqual(os.path.normcase(cull_out), os.path.normcase(self.source))

        # photo-develop: exact source/cull/output; neutral read-only profile; NOT adjacent
        dargv = dev["argv"]
        self.assertIn("--source", dargv); self.assertIn("--cull", dargv); self.assertIn("--output", dargv)
        self.assertIn("--profile", dargv)
        self.assertFalse(dev["adjacent"]); self.assertFalse(dev["force"])
        d_out = dargv[dargv.index("--output") + 1]
        self.assertEqual(os.path.normcase(d_out), os.path.normcase(os.path.join(self.work, "photo-ai")))
        d_cull = dargv[dargv.index("--cull") + 1]
        self.assertEqual(os.path.normcase(d_cull), os.path.normcase(os.path.join(self.work, "pre-cull-report")))
        prof = dargv[dargv.index("--profile") + 1]
        self.assertTrue(os.path.isfile(prof))
        self.assertNotEqual(os.path.normcase(os.path.dirname(prof)), os.path.normcase(self.source))

        # photo-render: cull + preferred xmp + output inside <WORK>; sRGB defaults q92
        self.assertIn("--cull", ren); self.assertIn("--xmp", ren); self.assertIn("--output", ren)
        xmp = ren[ren.index("--xmp") + 1]
        self.assertEqual(os.path.normcase(xmp),
                         os.path.normcase(os.path.join(self.work, "photo-compose", "xmp-merged")))
        r_out = ren[ren.index("--output") + 1]
        self.assertEqual(os.path.normcase(r_out), os.path.normcase(os.path.join(self.work, "photo-render")))
        self.assertEqual(ren[ren.index("--format") + 1], "jpeg")
        self.assertEqual(ren[ren.index("--jpeg-quality") + 1], "92")
        self.assertEqual(ren[ren.index("--renderer") + 1], "auto")
        self.assertNotIn("--color-space", ren)   # sRGB default; not overridden
        self.assertNotIn("--adjacent-sidecars", ren)

        # photo-ai/xmp produced + preferred
        self.assertTrue(os.path.isdir(os.path.join(self.work, "photo-ai", "xmp")))
        self.assertTrue(os.listdir(os.path.join(self.work, "photo-ai", "xmp")))

        # source ORIGINALS unchanged (a new Export/ dir is added inside source);
        # sibling tree unchanged
        after_src = _fakes.tree_hashes(self.source)
        for k, v in before_src.items():
            self.assertEqual(after_src.get(k), v, k)
        self.assertEqual(before_skills, _fakes.tree_hashes(self.skills))

    def test_nothing_written_into_parent_outside_export_and_work(self):
        parent = os.path.abspath(self.source)
        before = set(os.listdir(parent))
        rc = self.run_main()
        self.assertEqual(rc, 0)
        after = set(os.listdir(parent))
        new = after - before
        # only Export created inside parent; work is sibling by explicit --work-dir here
        self.assertEqual(new, {"Export"})
        # no source photo-ai / pre-cull-report
        self.assertFalse(os.path.exists(os.path.join(parent, "photo-ai")))
        self.assertFalse(os.path.exists(os.path.join(parent, "pre-cull-report")))
        # no style written anywhere in source/parent
        for dirpath, _d, files in os.walk(parent):
            for n in files:
                self.assertNotIn("style", n.lower())

    def test_export_created_and_rendered_copied(self):
        rc = self.run_main()
        self.assertEqual(rc, 0)
        exp = os.path.join(os.path.abspath(self.source), "Export")
        self.assertTrue(os.path.isdir(exp))
        names = sorted(os.listdir(exp))
        self.assertIn("DSC00001.jpg", names)
        self.assertIn("DSC00002.jpg", names)
        self.assertIn("export-summary.json", names)
        self.assertIn("summary.json", names)      # render summary
        self.assertIn("report.html", names)        # report
        # no intermediates in Export
        for bad in ("logs", "rendered", "pre-cull-report", "photo-ai", "thumbs"):
            self.assertNotIn(bad, names)

    def test_scores_json_keepers_used(self):
        rc = self.run_main()
        self.assertEqual(rc, 0)
        scores = json.load(open(os.path.join(self.work, "pre-cull-report", "scores.json"), encoding="utf-8"))
        self.assertTrue(all(r["is_keeper"] is True for r in scores))
        self.assertEqual(len(scores), 2)
        manifest = json.load(open(os.path.join(self.source, "Export", "export-summary.json"), encoding="utf-8"))
        self.assertEqual(manifest["keepers"], 2)

    def test_no_silent_drop_applied_unsupported(self):
        self.run_main()
        manifest = json.load(open(os.path.join(self.source, "Export", "export-summary.json"), encoding="utf-8"))
        self.assertIn("crs:Exposure2012", manifest["applied_fields"])
        self.assertIn("crs:CameraProfile", manifest["unsupported_fields"])
        self.assertIn("crs:Bogus", manifest["unsupported_fields"])
        self.assertEqual(manifest["counts"]["unsupported_dropped"], 0)
        self.assertIn("crs:CameraProfile", manifest["unsupported_field_counts"])

    def test_passthrough_flags_forwarded(self):
        rc = self.run_main(["--no-faces", "--no-previews", "--format", "png", "--jpeg-quality", "80",
                            "--max-long-edge", "512", "--recursive", "--keep-pairs", "--emit-xmp",
                            "--renderer", "builtin", "--sample", "1"])
        self.assertEqual(rc, 0)
        cull = self.stages()[0]["argv"]; dev = self.stages()[1]["argv"]; ren = self.stages()[3]["argv"]
        self.assertIn("--no-faces", cull)
        self.assertIn("--recursive", cull)
        self.assertIn("--no-lightcraft", dev)
        self.assertIn("--no-previews", dev)
        self.assertEqual(dev[dev.index("--sample") + 1], "1")
        self.assertEqual(ren[ren.index("--format") + 1], "png")
        self.assertEqual(ren[ren.index("--jpeg-quality") + 1], "80")
        self.assertEqual(ren[ren.index("--max-long-edge") + 1], "512")
        self.assertIn("--recursive", ren); self.assertIn("--keep-pairs", ren); self.assertIn("--emit-xmp", ren)
        self.assertEqual(ren[ren.index("--renderer") + 1], "builtin")
        self.assertEqual(ren[ren.index("--sample") + 1], "1")
        # emitted XMP copied into Export only with --emit-xmp
        exp = os.path.join(self.source, "Export")
        self.assertTrue(any(n.endswith(".xmp") for n in os.listdir(exp)))

    def test_sample_not_full_claim(self):
        rc = self.run_main(["--sample", "1"])
        self.assertEqual(rc, 0)
        manifest = json.load(open(os.path.join(self.source, "Export", "export-summary.json"), encoding="utf-8"))
        self.assertTrue(manifest["sample_mode"]); self.assertEqual(manifest["sample"], 1)
        self.assertEqual(manifest["status"], "sample")
        self.assertFalse(manifest["full_pipeline_claim"])
        self.assertFalse(manifest["render_full_pipeline_claim"])

    def test_color_space_srgb_q92_defaults(self):
        self.run_main()
        manifest = json.load(open(os.path.join(self.source, "Export", "export-summary.json"), encoding="utf-8"))
        self.assertEqual(manifest["color_space"], "sRGB")
        self.assertEqual(manifest["jpeg_quality"], 92)
        self.assertEqual(manifest["format"], "jpeg")
        self.assertIsNone(manifest["max_long_edge"])  # full resolution

    def test_max_long_edge_forwarded(self):
        self.run_main(["--max-long-edge", "1024"])
        ren = self.stages()[3]["argv"]
        self.assertEqual(ren[ren.index("--max-long-edge") + 1], "1024")
        manifest = json.load(open(os.path.join(self.source, "Export", "export-summary.json"), encoding="utf-8"))
        self.assertEqual(manifest["max_long_edge"], 1024)


class TestReuse(ChainingBase):
    def test_no_cull_no_develop_no_render(self):
        # first full run
        self.assertEqual(self.run_main(), 0)
        n = len(self.stages())
        # second run reusing work; clear log
        os.remove(self.log)
        rc = self.run_main(["--no-cull", "--no-develop", "--no-render", "--overwrite-export"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.stages(), [])   # no sibling invoked
        with open(os.path.join(self.source, "Export", "export-summary.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
        self.assertTrue(manifest["reused"]["cull"] and manifest["reused"]["develop"] and manifest["reused"]["render"])
        self.assertEqual(n, 4)

    def test_reuse_cull_and_xmp(self):
        self.assertEqual(self.run_main(), 0)
        os.remove(self.log)
        rc = self.run_main(["--reuse-cull", "--no-develop", "--xmp", os.path.join(self.work, "photo-ai", "xmp")])
        self.assertEqual(rc, 0)
        seq = [s["stage"] for s in self.stages()]
        self.assertEqual(seq, ["render"])    # cull+develop skipped; render reuses
        ren = self.stages()[0]["argv"]
        self.assertEqual(os.path.normcase(ren[ren.index("--xmp") + 1]),
                         os.path.normcase(os.path.join(self.work, "photo-ai", "xmp")))

    def test_cull_dir_reuse(self):
        self.assertEqual(self.run_main(), 0)
        os.remove(self.log)
        rc = self.run_main(["--cull", os.path.join(self.work, "pre-cull-report"), "--no-develop"])
        self.assertEqual(rc, 0)
        seq = [s["stage"] for s in self.stages()]
        self.assertEqual(seq, ["render"])

    def test_state_json_written_and_reused(self):
        self.run_main()
        sp = os.path.join(self.work, C.STATE_FILENAME)
        self.assertTrue(os.path.isfile(sp))
        st = json.load(open(sp, encoding="utf-8"))
        self.assertEqual(st["schema_version"], C.SCHEMA_VERSION)
        self.assertEqual(st["tool"], "photo-export")
        self.assertIn("xmp_dir", st); self.assertIn("cull_dir", st)
        self.assertNotIn("secret", json.dumps(st).lower())
        # photo-develop's own checkpoint in work
        self.assertTrue(os.path.isfile(os.path.join(self.work, "photo-ai", ".state.json")))


class TestErrors(ChainingBase):
    def test_missing_source_clear(self):
        rc = cli.main(["--source", os.path.join(self.tmp, "nope"), "--work-dir", self.work])
        self.assertEqual(rc, 1)

    def test_missing_tool_clear(self):
        # point skills root at empty dir => sibling missing
        empty = os.path.join(self.tmp, "empty-skills"); os.makedirs(empty)
        os.environ["OPENCODE_SKILLS_DIR"] = empty
        rc = self.run_main()
        self.assertEqual(rc, 1)
        self.assertEqual(self.stages(), [])

    def test_no_keepers_clear(self):
        os.environ["FAKE_CULL_EMPTY"] = "1"
        rc = self.run_main()
        self.assertEqual(rc, 1)
        self.assertEqual([s["stage"] for s in self.stages()], ["cull"])  # stops before develop

    def test_malformed_scores_clear(self):
        os.environ["FAKE_CULL_MALFORMED"] = "1"
        rc = self.run_main()
        self.assertEqual(rc, 1)
        self.assertEqual([s["stage"] for s in self.stages()], ["cull"])

    def test_dry_run_writes_nothing(self):
        parent = os.path.abspath(self.source)
        before_parent = set(os.listdir(parent))
        before_work = os.path.exists(self.work)
        rc = self.run_main(["--dry-run", "--no-faces"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.stages(), [])            # no sibling invoked
        self.assertEqual(set(os.listdir(parent)), before_parent)  # no Export
        self.assertEqual(os.path.exists(self.work), before_work)  # no work created
        self.assertFalse(os.path.exists(os.path.join(parent, "Export")))

    def test_no_network_no_sibling_modification_after_run(self):
        before = _fakes.tree_hashes(self.skills)
        self.run_main(["--no-faces"])
        self.assertEqual(before, _fakes.tree_hashes(self.skills))


if __name__ == "__main__":
    unittest.main(verbosity=2)

