"""Checks for the VFX operator that need no engine and no network."""

import json
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from common import paths  # noqa: E402
from operators.gen_vfx.funcs import (  # noqa: E402
    ENGINES, ExecutorRuntime, check_structure, default_preset, load_catalog, load_tree,
    schema_errors,
)
from operators.gen_vfx.funcs.executor_runtime import code_dir  # noqa: E402
from operators.gen_vfx.operator import GenVFXOperator  # noqa: E402

EXAMPLES = sorted((REPO_ROOT / "test" / "vfx_tree_examples").glob("*.json"))
TEST_GAME = "_vfx_unittest_game"
TEST_RUN = "_vfx_unittest"


class FakeRenderer:
    """Stands in for ExecutorRuntime.render: writes a placeholder clip, starts no engine."""

    def render(self, tree_path, work_dir, engine="ue5", preset=None):
        tree = json.loads(Path(tree_path).read_text(encoding="utf-8"))
        video = Path(work_dir) / "videos" / (tree["effect_id"] + ".mp4")
        video.parent.mkdir(parents=True, exist_ok=True)
        video.write_bytes(bytes(4096))
        return {
            "engine": engine, "preset": preset, "video_path": str(video),
            "degraded": [], "code_errors": [], "notes": [], "engine_report": {}, "summary": {},
            "returncode": 0, "log_path": None,
        }

# A stand-in for an executor's run_trees.py: writes what the real runner writes.
FAKE_RUNNER = textwrap.dedent('''
    import argparse, json, os
    ap = argparse.ArgumentParser()
    ap.add_argument("--trees"); ap.add_argument("--out"); ap.add_argument("--preset")
    ap.add_argument("--ue"); ap.add_argument("--godot"); ap.add_argument("--unity")
    a = ap.parse_args()
    eid = json.load(open(a.trees, encoding="utf-8"))["effect_id"]
    clip = b"0" * 4096
    if a.ue:
        os.makedirs(os.path.join(a.out, "videos")); os.makedirs(os.path.join(a.out, "reports"))
        open(os.path.join(a.out, "videos", eid + ".mp4"), "wb").write(clip)
        json.dump({"effect_id": eid, "degraded": ["card: stand-in"]},
                  open(os.path.join(a.out, "reports", eid + ".report.json"), "w"))
        json.dump({"preset": a.preset, "prepare_errors": {eid: ["draw: failed"]}},
                  open(os.path.join(a.out, "summary.json"), "w"))
        raise SystemExit(1)                      # the real runner exits 1 on a degraded element
    open(os.path.join(a.out, eid + ".mp4"), "wb").write(clip)
    extra = {"same_as_ue": ["trail: field not applied"]} if a.godot else {"unity_warnings": ["screen: tint"]}
    json.dump({eid: {"ok": True, "degraded": [], **extra}}, open(os.path.join(a.out, "report.json"), "w"))
''')


class TreeChecks(unittest.TestCase):
    def test_examples_follow_the_schema(self):
        self.assertGreaterEqual(len(EXAMPLES), 4)
        for path in EXAMPLES:
            tree = load_tree(tree_path=path)
            check_structure(tree)
            self.assertEqual(tree["effect_id"], path.stem)
            notes = schema_errors(tree)
            if notes is not None:                # None without the jsonschema package
                self.assertEqual(notes, [], path.name)

    def test_structure_errors(self):
        good = load_tree(tree_path=EXAMPLES[0])
        for change in ({"schema_version": "3.0"}, {"effect_id": "has space"}, {"elements": []}):
            with self.assertRaises(ValueError):
                check_structure({**good, **change})
        twice = {**good, "elements": good["elements"] * 2}
        with self.assertRaises(ValueError):
            check_structure(twice)
        with self.assertRaises(ValueError):
            load_tree()
        with self.assertRaises(ValueError):
            load_tree(tree=good, tree_path=EXAMPLES[0])

    def test_schema_notes_name_the_field(self):
        tree = load_tree(tree_path=EXAMPLES[0])
        tree["elements"][0]["kind"] = "hologram"
        notes = schema_errors(tree)
        if notes is not None:
            self.assertTrue(any(note.startswith("elements/0") for note in notes), notes)


class Catalog(unittest.TestCase):
    def test_catalog_and_code_folders(self):
        catalog = load_catalog()
        self.assertRegex(catalog["revision"], r"^[0-9a-f]{40}$")
        self.assertEqual(set(catalog["engines"]), set(ENGINES))
        self.assertEqual(default_preset("ue5"), "extended")
        self.assertEqual(default_preset("unity3d"), "extended")
        self.assertEqual(default_preset("godot"), "extended")
        for engine in ENGINES:
            self.assertTrue((code_dir(engine) / "run_trees.py").is_file(), engine)

    def test_prepare_lays_code_over_the_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = ExecutorRuntime(tmp)
            with self.assertRaises(FileNotFoundError):
                runtime.prepare(engines=["godot"], download=False)
            (Path(tmp) / "executor_godot").mkdir()
            info = runtime.prepare(engines=["godot"], download=False)
            self.assertGreater(info["code_files_updated"], 20)
            self.assertTrue((Path(tmp) / "executor_godot" / "godot_exec" / "core.py").is_file())
            self.assertEqual(runtime.prepare(engines=["godot"], download=False)["code_files_updated"], 0)


class Render(unittest.TestCase):
    def _runtime(self, tmp: Path) -> ExecutorRuntime:
        for folder in ("executor_ue", "executor_godot"):
            (tmp / folder).mkdir()
            (tmp / folder / "run_trees.py").write_text(FAKE_RUNNER, encoding="utf-8")
        return ExecutorRuntime(tmp, engine_bins={"ue5": "ue.exe", "godot": "godot.exe"})

    def test_reads_each_engine_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            runtime = self._runtime(tmp)
            tree = tmp / "syn_accept_06.json"
            tree.write_bytes(EXAMPLES[0].read_bytes())

            ue = runtime.render(tree, tmp / "ue_out", engine="ue5")
            self.assertEqual(ue["preset"], "extended")
            self.assertTrue(Path(ue["video_path"]).is_file())
            self.assertEqual(ue["degraded"], ["card: stand-in"])
            self.assertEqual(ue["code_errors"], ["draw: failed"])
            self.assertEqual(ue["returncode"], 1)

            godot = runtime.render(tree, tmp / "godot_out", engine="godot")
            self.assertEqual(godot["preset"], "extended")
            self.assertTrue(Path(godot["video_path"]).is_file())
            self.assertEqual(godot["degraded"], [])

            with self.assertRaises(ValueError):
                runtime.render(tree, tmp / "x", engine="godot", preset="no_such_preset")
            with self.assertRaises(RuntimeError):
                runtime.render(tree, tmp / "y", engine="unity3d")

    def test_operator_end_to_end_with_a_fake_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            operator = GenVFXOperator(self._runtime(tmp), output_dir=str(tmp / "out"))
            result = operator.run({"task_id": "t1", "tree_path": str(EXAMPLES[0]), "engine": "ue5"})
            self.assertEqual(result["degraded_count"], 1)
            report = json.loads(Path(result["report_path"]).read_text(encoding="utf-8"))
            self.assertEqual(report["effect_id"], "syn_accept_06")
            self.assertEqual(report["code_errors"], ["draw: failed"])
            score = operator.eval(result, {})
            self.assertTrue(score["rendered"])
            self.assertFalse(score["passed"])        # degraded element and failed tree code

            clean = operator.run({"task_id": "t2", "tree_path": str(EXAMPLES[0]), "engine": "godot"})
            score = operator.eval(clean, {})
            self.assertTrue(score["passed"])
            # Executor notes do not fail a task, but they reach the report and are counted.
            self.assertEqual(clean["engine_note_count"], 1)
            self.assertEqual(score["engine_note_count"], 1)
            report = json.loads(Path(clean["report_path"]).read_text(encoding="utf-8"))
            self.assertEqual(report["engine_notes"], ["trail: field not applied"])

    def test_no_video_raises_after_writing_the_report(self):
        class NoVideo(FakeRenderer):
            def render(self, **kwargs):
                return {**super().render(**kwargs), "video_path": None}

        with tempfile.TemporaryDirectory() as tmp:
            operator = GenVFXOperator(NoVideo(), output_dir=tmp)
            with self.assertRaises(RuntimeError):
                operator.run({"task_id": "t3", "tree_path": str(EXAMPLES[0])})
            self.assertTrue((Path(tmp) / "t3.report.json").is_file())
            self.assertFalse((Path(tmp) / "t3.mp4").exists())

    def test_per_game_layout(self):
        self.addCleanup(shutil.rmtree, paths.game_output_dir(TEST_GAME), ignore_errors=True)
        operator = GenVFXOperator(FakeRenderer(), run_id=TEST_RUN)
        result = operator.run({"game_id": TEST_GAME, "task_id": "spark",
                               "tree_path": str(EXAMPLES[0]), "engine": "godot"})
        task_dir = paths.task_output_dir(TEST_GAME, "vfx", "spark", run_id=TEST_RUN, create=False)
        self.assertEqual(result["game_id"], TEST_GAME)
        self.assertEqual(result["task_kind"], "vfx")
        self.assertEqual(Path(result["output_dir"]), task_dir)
        for key in ("tree_path", "video_path", "report_path"):
            self.assertEqual(Path(result[key]).parent, task_dir, key)
            self.assertTrue(Path(result[key]).is_file(), key)
        self.assertEqual(Path(result["video_path"]).name, "video.mp4")
        self.assertTrue((task_dir / "meta.json").is_file())

        from pipeline.assets_gen.gen_vfx.eval import evaluate_task
        score = evaluate_task("spark", game_id=TEST_GAME, run_id=TEST_RUN)
        self.assertTrue(score["passed"])
        self.assertFalse(evaluate_task("never_rendered", game_id=TEST_GAME, run_id=TEST_RUN)["passed"])

    def test_flat_layout_names_files_by_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            operator = GenVFXOperator(FakeRenderer(), output_dir=tmp)
            result = operator.run({"task_id": "spark", "tree_path": str(EXAMPLES[0])})
            for key in ("tree_path", "video_path", "report_path"):
                self.assertEqual(Path(result[key]).parent, Path(tmp), key)
                self.assertTrue(Path(result[key]).name.startswith("spark."), key)
            self.assertFalse((Path(tmp) / "meta.json").exists())
            self.assertFalse(result["game_id"])


if __name__ == "__main__":
    unittest.main()
