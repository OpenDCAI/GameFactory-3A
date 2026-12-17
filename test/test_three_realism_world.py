"""Native Three.js recording. Environment rendering is exercised by the plugin Vitest suites."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from engine_adapters.three_js import ThreeClient


class TestThreePlaytest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.project = self.root / "project"
        self.out = self.root / "takes"
        self.client = ThreeClient(str(self.project))
        self.addCleanup(self.client.close)
        created = self.client.project.create(engine_options={"install_dependencies": False})
        self.assertTrue(created["ok"], created)
        (self.project / "node_modules/playwright").mkdir(parents=True)
        self.url = "http://127.0.0.1:5170/games/example/"

    def command(self, stdout, returncode=0, timed_out=False):
        return {"ok": returncode == 0 and not timed_out, "output": stdout,
                "timed_out": timed_out, "diagnostics": []}

    def evidence(self, *, parent=None, preview=False, change=None, summary_change=None):
        parent = parent or self.current
        parent.mkdir(parents=True, exist_ok=True)
        take = Path(tempfile.mkdtemp(prefix="gameplay-take-", dir=parent))
        (take / "frames").mkdir()
        for name in ("video.mp4", "init.png", "poster.png"):
            (take / name).write_bytes(b"test fixture")
        report = {
            "status": "preview_completed" if preview else "completed", "output_dir": str(take),
            "source_hash": "AbC123", "mode": "gameplay", "url": self.url,
            "frames": 0 if preview else 2, "target_frames": 2, "fps": 20,
            "recorded_seconds": 0 if preview else 0.1, "viewport": {"width": 1280, "height": 720},
            "video": None if preview else str(take / "video.mp4"),
            "video_metadata": {"frames": 2, "seconds": 0.1, "fps": 20, "width": 1280, "height": 720},
            "init": str(take / "init.png"), "poster": str(take / "poster.png"),
            "warnings": [], "page_errors": [], "console_errors": [], "crash": "",
            "preview": preview, "png_frames": 1 if preview else 0,
        }
        if change:
            change(report, take)
        report_path = take / "report.json"
        report_path.write_text(json.dumps(report), encoding="utf-8")
        summary = {"status": report["status"], "output_dir": str(take),
                   "report": str(report_path), "source_hash": "AbC123"}
        if summary_change:
            summary_change(summary, take)
        return self.command("diagnostic output\n" + json.dumps(summary) + "\n")

    def record(self, callback, *, preview=False):
        def execute(command, **kw):
            self.assertEqual("--preview" in command, preview)
            self.assertEqual(command[command.index("--url") + 1], self.url)
            self.current = Path(command[command.index("--output-dir") + 1])
            self.assertEqual(kw["log"], self.current / "recorder.log")
            return {**callback(), "log": str(kw["log"])}

        plan = {"recording": {"duration": 0.1, "fps": 20, "width": 1280, "height": 720, "out": str(self.out)}}
        options = {"url": self.url, "browser_executable": sys.executable}
        if preview:
            options["recorder"] = {"preview": True}
        with patch.dict("os.environ", {"A3GAME_NODE": sys.executable}), \
                patch("engine_adapters.common.shared.execute", side_effect=execute) as run:
            result = self.client.playtest.run(plan, engine_options=options)
        run.assert_called_once()
        self.assertEqual(result["operation"], "playtest.run")
        return result

    def test_dry_run_resolves_timed_keys_and_does_not_write(self):
        plan = {"recording": {"duration": 1, "out": str(self.out)},
                "setup": {"action_bindings": {"jump": "Space"}},
                "steps": [{"action": "jump", "duration_ms": 100}]}
        result = self.client.playtest.run(plan, dry_run=True)
        self.assertTrue(result["ok"], result)
        request = result["data"]["request"]
        self.assertEqual(request["scenario"]["actions"][0]["keys"], ["Space"])
        self.assertEqual(request["output_dir"], str(self.out))
        self.assertFalse(self.out.exists())

    def test_current_unique_take_and_artifacts_are_accepted(self):
        result = self.record(self.evidence)
        self.assertTrue(result["ok"], result)
        take = Path(result["data"]["output_dir"])
        self.assertEqual(Path(result["data"]["report_path"]), take / "report.json")
        paths = {item["type"]: Path(item["path"]) for item in result["artifacts"]}
        self.assertEqual(paths, {"playtest_report": take / "report.json", "playtest_video": take / "video.mp4",
                                 "playtest_poster": take / "poster.png", "log": self.current / "recorder.log"})

    def test_old_root_report_is_never_a_fallback(self):
        self.out.mkdir()
        old = self.out / "report.json"
        old.write_text('{"status":"completed","frames":200}', encoding="utf-8")
        for stdout in ("", "not JSON", json.dumps({"report": str(old), "output_dir": str(self.out)})):
            with self.subTest(stdout=stdout):
                result = self.record(lambda: self.command(stdout))
                self.assertFalse(result["ok"])
        self.assertTrue(old.exists())

    def test_preexisting_take_and_outside_paths_are_rejected(self):
        stale = self.evidence(parent=self.out)
        result = self.record(lambda: stale)
        self.assertFalse(result["ok"])
        result = self.record(lambda: self.evidence(parent=self.root / "outside"))
        self.assertFalse(result["ok"])
        result = self.record(lambda: self.evidence(
            summary_change=lambda s, t: s.update(report="report.json")))
        self.assertFalse(result["ok"])

    def test_symlink_artifact_escape_is_rejected(self):
        outside = self.root / "other.mp4"
        outside.write_bytes(b"old evidence")
        def change(report, take):
            link = take / "escape.mp4"
            link.symlink_to(outside)
            report["video"] = str(link)
        result = self.record(lambda: self.evidence(change=change))
        self.assertFalse(result["ok"])

    def test_failed_or_unverified_capture_cannot_be_success(self):
        for update in ({"status": "failed"}, {"video_metadata": None}, {"frames": 1},
                       {"page_errors": ["bad shader"]}, {"console_errors": ["asset failed"]},
                       {"crash": "renderer died"}, {"partial_plan": True},
                       {"recorded_seconds": 9}, {"source_hash": "old"}):
            with self.subTest(update=update):
                result = self.record(lambda: self.evidence(change=lambda r, t: r.update(update)))
                self.assertFalse(result["ok"], result)
                self.assertIn("report", result["data"])

    def test_nonzero_exit_or_timeout_rejects_even_completed_report(self):
        for timeout in (False, True):
            def run():
                completed = self.evidence()
                return self.command(completed["output"], returncode=0 if timeout else 1, timed_out=timeout)
            result = self.record(run)
            self.assertFalse(result["ok"])

    def test_preview_requires_explicit_flag_and_png(self):
        result = self.record(lambda: self.evidence(preview=True), preview=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["verdict"], "needs_review")
        self.assertEqual([item["type"] for item in result["artifacts"]], ["playtest_report", "playtest_poster", "log"])
        result = self.record(lambda: self.evidence(preview=True))
        self.assertFalse(result["ok"])
        result = self.record(self.evidence, preview=True)
        self.assertFalse(result["ok"])
        result = self.record(lambda: self.evidence(preview=True, change=lambda r, t: (t / "poster.png").unlink()),
                             preview=True)
        self.assertFalse(result["ok"])

    def test_summary_hash_and_last_line_must_match(self):
        result = self.record(lambda: self.evidence(
            summary_change=lambda s, t: s.update(source_hash="old")))
        self.assertFalse(result["ok"])
        result = self.record(lambda: self.command(self.evidence()["output"] + "trailing garbage"))
        self.assertFalse(result["ok"])

    def test_invalid_arguments_fail_before_running_node(self):
        for plan in ({"recording": {"width": 1}}, {"recording": {"duration": float("nan")}},
                     {"recording": {"fps": 2.5}}, {"steps": [{"action": "missing"}]},
                     {"setup": {"map": "other"}}, {"steps": [{"action": "wait", "key": "W"}]}):
            with self.subTest(plan=plan), patch("engine_adapters.common.shared.execute") as run:
                result = self.client.playtest.run(plan)
                self.assertFalse(result["ok"])
                self.assertIn(result["diagnostics"][0]["code"], {"INVALID_ARGUMENT", "CAPABILITY_UNSUPPORTED"})
                run.assert_not_called()

    def test_preview_option_is_boolean_and_does_not_mutate_request(self):
        options = {"recorder": {"preview": True}}
        result = self.client.playtest.run({}, dry_run=True, engine_options=options)
        self.assertTrue(result["data"]["request"]["preview"])
        self.assertEqual(options, {"recorder": {"preview": True}})
        invalid = self.client.playtest.run({}, dry_run=True, engine_options={"recorder": {"preview": "false"}})
        self.assertFalse(invalid["ok"])
        self.assertEqual(invalid["diagnostics"][0]["code"], "INVALID_ARGUMENT")


if __name__ == "__main__":
    unittest.main()
