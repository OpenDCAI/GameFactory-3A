"""End-to-end entry points that must remain usable without an Editor installation."""

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engine_adapters import __main__ as adapter, cli
from pipeline.code_gen.playtest.run import record_playtest


ROOT = Path(__file__).resolve().parents[1]


class EngineEntryPoints(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.addCleanup(adapter._close_clients)

    def create(self, engine):
        project = adapter.Project(str(self.root / "SampleGame"), engine)
        options = {"install_dependencies": False} if engine == "three_js" else {}
        result = adapter.create_project(project, **options)
        self.assertTrue(result["ok"], result)
        return project

    def invoke(self, *argv):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = cli.main(list(argv))
        return code, json.loads(stdout.getvalue())

    def test_cli_create_import_and_list(self):
        project = str(self.root / "game")
        code, result = self.invoke("three_js", "create-project", "--project-path", project, "--skip-install")
        self.assertEqual(code, 0, result)
        audio = self.root / "bell.wav"
        audio.write_bytes(b"audio")
        batch = self.root / "sources.json"
        batch.write_text(json.dumps([{"path": str(audio), "kind": "audio"}]))
        code, result = self.invoke("three_js", "import-asset", "import-batch",
                                   "--project", project, "--batch-file", str(batch))
        self.assertEqual(code, 0, result)
        _, listing = self.invoke("three_js", "list-assets", "--project", project)
        self.assertEqual(listing["data"]["assets"][0]["resource_id"], "/assets/audio/bell.wav")

    def test_batch_source_alias_does_not_modify_the_request(self):
        project = self.create("three_js")
        sound = self.root / "sound.wav"
        sound.write_bytes(b"fixture")
        rows = [{"kind": "audio", "source": str(sound)}]
        result = adapter.import_asset(project, rows, dry_run=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(rows, [{"kind": "audio", "source": str(sound)}])
        self.assertEqual(result["data"]["plan"][0]["path"], str(sound))

    def test_run_waits_for_nested_exit_code(self):
        launched = {"ok": True, "data": {"handle": "session"}}
        statuses = [{"ok": True, "data": {"exit_code": None}}, {"ok": True, "data": {"exit_code": 0}}]
        with patch.dict(cli.TOOLS, run=lambda p: launched), patch.object(adapter, "run_game", side_effect=statuses) as run:
            code, _ = self.invoke("three_js", "run", "--project", str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.kwargs, {"action": "status", "instance_id": "session"})

    def test_keyboard_interrupt_stops_the_launched_handle(self):
        launched = {"ok": True, "data": {"instance_id": "session"}}
        with patch.dict(cli.TOOLS, run=lambda p: launched), \
                patch.object(adapter, "run_game", side_effect=[KeyboardInterrupt(), {"ok": True}]) as run:
            code, _ = self.invoke("godot", "run", "--project", str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual(run.call_args.kwargs, {"action": "stop", "instance_id": "session"})

    def test_mcp_scenario_matches_plan_on_every_engine(self):
        for engine in adapter.CLIENTS:
            with self.subTest(engine=engine):
                project = adapter.Project(str(self.root / ("Sample" + engine.replace("_", ""))), engine)
                options = {"install_dependencies": False} if engine == "three_js" else {}
                self.assertTrue(adapter.create_project(project, **options)["ok"])
                setup = {"seed": 0, "initial_state": {"score": 0}, "action_bindings": {"move": "W"}}
                steps = [{"action": "move", "duration_ms": 100}]
                plan = {"setup": setup, "steps": steps, "recording": {"duration": 1, "fps": 20}}
                direct = adapter.playtest(project, plan=plan, dry_run=True)
                converted = adapter.playtest(project, scenario={**setup, "actions": steps}, duration=1, dry_run=True)
                self.assertTrue(direct["ok"], direct)
                self.assertEqual(converted, direct)

    def test_main_scene_and_output_dir_do_not_mutate_the_plan(self):
        project = self.create("godot")
        plan = {"setup": {"seed": 0}}
        result = adapter.playtest(project, plan=plan, main_scene="res://main.tscn", output_dir="takes", dry_run=True)
        request = result["data"]["request"]
        self.assertEqual(request["main_scene"], "res://main.tscn")
        self.assertEqual(request["output_dir"], "takes")
        self.assertEqual(plan, {"setup": {"seed": 0}})

    def test_pipeline_uses_unity_game_view_size(self):
        project = self.create("unity3d")
        result = record_playtest(engine="unity3d", project=project.path, dry_run=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["playtest_result"], "inconclusive")
        self.assertFalse(adapter.playtest(project, scenario={"input_backend": "invalid"}, dry_run=True)["ok"])

    def test_pipeline_preserves_browser_raw_actions_and_v2_keys(self):
        project = self.create("three_js")
        plan = self.root / "plan.json"
        for raw in ([{"keys": ["KeyW"], "hold": True}], {"steps": [{"action": "move", "key": "KeyW"}]},
                    {"setup": {"action_bindings": {"move": "KeyW"}}, "steps": [{"action": "move"}]}):
            with self.subTest(raw=raw):
                plan.write_text(json.dumps(raw))
                result = record_playtest(project=project.path, action_plan=plan, dry_run=True)
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["request"]["scenario"]["actions"][0]["keys"], ["KeyW"])

    def test_unity_scene_guid_and_adoption(self):
        project = self.create("unity3d")
        path = Path(project.path)
        meta = (path / "Assets/Scenes/Main.unity.meta").read_text()
        guid = next(line for line in meta.splitlines() if line.startswith("guid: "))
        settings = path / "ProjectSettings/EditorBuildSettings.asset"
        self.assertIn(guid, settings.read_text())
        self.assertTrue(adapter.validate_project(project)["ok"])
        settings.write_text("custom settings")
        self.assertTrue(adapter.create_project(project)["ok"])
        self.assertEqual(settings.read_text(), "custom settings")

    def test_unity_job_runs_in_order_and_stops_on_error(self):
        job = self.root / "job.json"
        job.write_text(json.dumps({"assets": [{"path": "missing", "kind": "audio"}]}))
        with patch.object(adapter, "build_game") as build:
            code, result = self.invoke("unity3d", "generate-game", "--project", str(self.root / "game"),
                                       "--job-file", str(job))
            build.assert_not_called()
        self.assertEqual(code, 1)
        self.assertEqual([step["operation"] for step in result["data"]["steps"]],
                         ["project.create", "assets.import_assets"])

    def test_wrappers_work_outside_checkout(self):
        for name in ("unity", "three_js", "ue5"):
            for operation in ("create_project", "import_asset", "run") + (("generate_game",) if name == "unity" else ()):
                with self.subTest(engine=name, operation=operation):
                    base = ROOT / "scripts" / "engine_install" / name / operation
                    cmd = base.with_suffix(".cmd")
                    shell = base.with_suffix(".sh")
                    self.assertIn("engine_adapters.cli", cmd.read_text())
                    self.assertIn("engine_adapters.cli", shell.read_text())
                    runner = [str(cmd)] if os.name == "nt" else [shutil.which("bash"), str(shell)]
                    proc = subprocess.run([*runner, "--help"], cwd=self.root, capture_output=True, text=True,
                                          env={**os.environ, "A3GAME_PYTHON": sys.executable, "PYTHONPATH": ""})
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertIn("--project", proc.stdout)
