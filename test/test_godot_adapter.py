"""Contracts of the project-bound Godot Client and its native tools."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from engine_adapters.godot import GodotClient
from pipeline.common import paths


class GodotAdapterTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.project = self.root / "Game"
        self.marker = self.project / "project.godot"
        self.client = GodotClient(str(self.project))
        self.addCleanup(self.client.close)
        self.assertOK(self.client.project.create())

    def assertOK(self, result):
        self.assertTrue(result["ok"], result)
        self.assertEqual(set(result), {"operation", "ok", "data", "diagnostics", "artifacts"})
        return result["data"]

    def assertError(self, result, message=""):
        self.assertFalse(result["ok"], result)
        self.assertTrue(result["diagnostics"], result)
        self.assertIn(message, result["diagnostics"][0]["message"])

    def test_project_marker_and_directory_are_equivalent(self):
        with GodotClient(str(self.marker)) as client:
            self.assertFalse(self.assertOK(client.project.create())["created"])
            self.assertOK(client.project.validate())
            self.assertEqual(self.assertOK(client.project.info())["project"], str(self.project))

    def test_dry_run_never_creates_a_project(self):
        target = self.root / "New"
        with GodotClient(str(target)) as client:
            self.assertOK(client.project.create(template="framework", dry_run=True))
            self.assertFalse(target.exists())
            self.assertError(client.project.create(path=str(self.project)))

    def test_native_adoption_preserves_user_settings_and_scene(self):
        scene = self.project / "main.tscn"
        scene.write_text("custom scene")
        self.marker.write_text(self.marker.read_text() + '\n[custom]\nuser=42\n')
        original = self.marker.read_bytes()
        self.assertOK(self.client.project.create())
        self.assertEqual(self.marker.read_bytes(), original)
        self.assertEqual(scene.read_text(), "custom scene")

    def test_last_assignment_wins_and_comments_are_ignored(self):
        self.marker.write_text('config_version=5\n[application]\nrun/main_scene="res://absent.tscn"\n'
                               'run/main_scene="res://main.tscn" ; selected\n;run/main_scene="wrong"\n')
        self.assertOK(self.client.project.validate())

    def test_invalid_project_settings(self):
        for text, check in [('config_version=4', 'layout'),
                            ('[application]\nrun/main_scene="res://absent.tscn"', 'default_map'),
                            ('[application]\nrun/main_scene="uid://unknown"', 'default_map')]:
            with self.subTest(text=text):
                self.marker.write_text(text)
                self.assertError(self.client.project.validate(checks=[check]))

    def test_invalid_validation_checks_fail_structurally(self):
        self.assertError(self.client.project.validate(checks=["missing"]))
        self.assertError(self.client.project.validate(fix=True))
        self.assertOK(self.client.project.validate(checks=["layout"], dry_run=True))

    def test_framework_preserves_enabled_plugins_and_is_idempotent(self):
        for enabled in ('enabled=PackedStringArray("res://addons/other/plugin.cfg") ; keep', ''):
            with self.subTest(enabled=enabled):
                self.marker.write_text('config_version=5\n[editor_plugins]\n' + enabled)
                self.assertOK(self.client.project.create(template="framework"))
                text = self.marker.read_text()
                self.assertEqual(text.count('res://addons/a3game_playable/plugin.cfg'), 1)
                if enabled:
                    self.assertIn('res://addons/other/plugin.cfg', text)
                    self.assertIn('; keep', text)
                self.assertOK(self.client.project.create(template="framework"))
                self.assertEqual(self.marker.read_text(), text)

    def test_framework_conflict_does_not_overwrite_existing_work(self):
        addon = self.project / 'addons/a3game_playable'
        addon.mkdir(parents=True)
        plugin = addon / "plugin.cfg"
        plugin.write_text("user plugin")
        previous = self.marker.read_bytes()
        self.assertError(self.client.project.create(template="framework"))
        self.assertEqual(plugin.read_text(), "user plugin")
        self.assertEqual(self.marker.read_bytes(), previous)

    def test_framework_rejects_linked_addons_directory(self):
        other = self.root / 'other'
        other.mkdir()
        (self.project / 'addons').symlink_to(other, target_is_directory=True)
        self.assertError(self.client.project.create(template="framework"))
        self.assertEqual(list(other.iterdir()), [])

    def test_invalid_framework_configuration_does_not_install_files(self):
        self.marker.write_text('[editor_plugins]\nenabled=wrong\n')
        self.assertError(self.client.project.create(template="framework"))
        self.assertFalse((self.project / 'addons').exists())

    def test_unsupported_capabilities_have_diagnostics(self):
        for operation in (lambda: self.client.project.create(template="unknown"),
                          lambda: self.client.build.compile(run_tests=True),
                          lambda: self.client.assets.list(kind="bad"),
                          lambda: self.client.runtime.launch(mode="bad")):
            with self.subTest(operation=operation):
                self.assertError(operation())

    def test_asset_input_preflight(self):
        for row in (None, [], [{}], [{"kind": "model", "path": "relative.glb"}],
                    [{"kind": "audio", "path": str(self.marker)}],
                    [{"kind": "image", "path": str(self.root / "missing.png")}],
                    [{"kind": "model", "path": str(self.marker), "unknown": True}]):
            with self.subTest(row=row):
                self.assertError(self.client.assets.import_assets(row))
        self.assertFalse((self.project / 'assets').exists())

    def test_task_descriptor_resolves_metadata_and_checks_identity(self):
        with mock.patch.object(paths, "OUTPUT_ROOT", self.root / "outputs"):
            task = paths.task_output_dir("game", "3d_object", "object")
            (task / "model.glb").write_bytes(b"fixture")
            metadata = task / "meta.json"
            metadata.write_text(json.dumps({"glb_path": "model.glb"}))
            descriptor = {"game_id": "game", "task_id": "object", "artifact_key": "glb_path"}
            row = {"kind": "prop", "path": descriptor}
            data = self.assertOK(self.client.assets.import_assets([row], dry_run=True))
            self.assertEqual(data["plan"][0]["path"], str(task / "model.glb"))
            for invalid in ({"task_id": "wrong", "glb_path": "model.glb"}, {"glb_path": "../other.glb"}):
                metadata.write_text(json.dumps(invalid))
                self.assertError(self.client.assets.import_assets([row], dry_run=True))

    @contextmanager
    def godot_process(self, *reports, import_log="", inspect_log=""):
        """Simulate the two Godot subprocesses, including the on-disk inspection report."""
        pending = iter(reports)

        def run(command, *, stdout, **kwargs):
            if "--import" in command:
                stdout.write(import_log.encode())
            else:
                self.assertIn("--script", command)
                stdout.write(inspect_log.encode())
                report = next(pending)
                if report is not None:
                    Path(command[-1]).write_text(json.dumps({"ok": True, **report}))
            return subprocess.CompletedProcess(command, 0)

        with mock.patch.dict(os.environ, {"A3GAME_GODOT_EXECUTABLE": sys.executable}), \
                mock.patch("subprocess.run", side_effect=run) as process:
            yield process

    def test_ordered_import_preflights_whole_batch(self):
        row = {"path": str(self.project / "main.tscn"), "kind": "scene"}
        with self.godot_process() as process:
            self.assertError(self.client.assets.import_assets([row, {}]))
            process.assert_not_called()

    def test_ordered_import_preserves_partial_failure_receipts(self):
        row = {"path": str(self.project / "main.tscn"), "kind": "scene"}
        with self.godot_process({"instantiable": True}, {}) as process:
            result = self.client.assets.import_assets([row] * 3)
        self.assertError(result, "requested scene data")
        self.assertEqual(process.call_count, 4)
        self.assertEqual([x["ok"] for x in result["data"]["items"]], [True, False])
        self.assertEqual(len(result["data"]["unattempted"]), 1)

    def test_resource_type_requires_native_readback(self):
        for kind, suffix, details in (
            ("model", ".glb", {"is_mesh": True}), ("scene", ".tscn", {"instantiable": True}),
            ("motion", ".tres", {"animations": ["walk"]}), ("texture", ".png", {"is_texture_2d": True}),
            ("audio", ".wav", {"is_audio_stream": True}), ("material", ".tres", {"is_material": True}),
            ("cg_video", ".ogv", {"resource_class": "VideoStreamTheora"}),
        ):
            with self.subTest(kind=kind), self.godot_process(details, {}):
                source = self.root / (kind + suffix)
                source.write_bytes(b"fixture")
                row = {"kind": kind, "path": str(source)}
                self.assertOK(self.client.assets.import_assets([row]))
                self.assertError(self.client.assets.import_assets([row]), f"requested {kind} data")

    def test_native_exit_zero_without_loaded_resource_is_failure(self):
        with self.godot_process(None):
            result = self.client.assets.import_assets([{"path": str(self.project / "main.tscn"), "kind": "scene"}])
        self.assertError(result)
        self.assertTrue((self.project / "main.tscn").exists())

    def test_gltf_sidecars_are_staged_together(self):
        gltf = self.root / "mesh.gltf"
        gltf.write_text(json.dumps({"buffers": [{"uri": "data.bin"}], "images": [{"uri": "pic%201.png"}]}))
        row = {"path": str(gltf), "kind": "model"}
        self.assertError(self.client.assets.import_assets([row], dry_run=True))
        for name in ("data.bin", "pic 1.png"):
            (self.root / name).write_bytes(b"test")
        self.assertOK(self.client.assets.import_assets([row], dry_run=True))
        with self.godot_process({"is_mesh": True}):
            item = self.assertOK(self.client.assets.import_assets([row]))["items"][0]
        target = self.project / item["resource_id"].removeprefix("res://")
        self.assertEqual(len(item["placement"]["files"]), 3)
        self.assertEqual((target.parent / "pic 1.png").read_bytes(), b"test")

    def test_bundle_relocates_paths_and_omits_project_files(self):
        source = self.root / "scene"
        source.mkdir()
        (source / 'project.godot').write_text('config_version=5')
        (source / 'main.tscn').write_text('[gd_scene format=3 uid="uid://old"]\n'
                                          '[ext_resource type="Script" path="res://main.gd" id="1"]\n')
        (source / 'main.gd').write_text('extends Node')
        with self.godot_process({"instantiable": True}):
            data = self.assertOK(self.client.assets.import_assets([{"kind": "scene", "path": str(source)}]))
        item = data["items"][0]
        target = self.project / item["resource_id"].removeprefix("res://")
        folder = target.parent
        self.assertEqual(len(item["placement"]["files"]), 2)
        self.assertNotIn("uid://old", target.read_text())
        self.assertIn(f'res://{folder.relative_to(self.project).as_posix()}/main.gd', target.read_text())
        self.assertFalse((folder / 'project.godot').exists())

    def test_bundle_entrypoint_and_rollback(self):
        source = self.root / "bundle"
        source.mkdir()
        for name in ("one.tscn", "two.tscn"):
            (source / name).write_text('[gd_scene format=3]')
        row = {"path": str(source), "kind": "scene"}
        self.assertError(self.client.assets.import_assets([row], dry_run=True))
        row["options"] = {"entrypoint": "two.tscn"}
        self.assertOK(self.client.assets.import_assets([row], dry_run=True))
        with self.godot_process({}):
            result = self.client.assets.import_assets([row])
        self.assertError(result)
        self.assertEqual(result["data"]["items"][0]["placement"]["status"], "rolled_back")
        self.assertEqual(list((self.project / "assets/imported/scene").iterdir()), [])
        self.assertTrue((source / "one.tscn").is_file())

    def test_import_diagnostics_do_not_hide_decode_errors(self):
        dummy = 'ERROR: Parameter "t" is null.\n   at: texture_2d_get (servers/rendering/dummy/storage/texture_storage.h:92)\n'
        for text, importing, ok in [(dummy, True, True), (dummy, False, False),
                                    (dummy + "ERROR: ERR_FILE_CORRUPT\n", True, False),
                                    ("ERROR: Error decoding embedded texture\n", True, False)]:
            with self.subTest(text=text, importing=importing), self.godot_process(
                {"instantiable": True}, import_log=text if importing else "", inspect_log="" if importing else text,
            ):
                result = self.client.build.compile()
                self.assertEqual(result["ok"], ok, result)
                if "ERR_FILE_CORRUPT" in text:
                    self.assertIn("ERR_FILE_CORRUPT", result["diagnostics"][0]["message"])

    def test_web_export_requires_owned_preset_and_new_destination(self):
        out = self.project / 'export/index.html'
        self.assertError(self.client.build.package(platform="Web", out=str(out), dry_run=True))
        (self.project / "export_presets.cfg").write_text('[preset.0]\nname="Browser"\nplatform="Web"\n')
        self.assertOK(self.client.build.package(platform="Web", out=str(out), dry_run=True))
        self.assertError(self.client.build.package(platform="Web", out="index.html", dry_run=True))
        out.parent.mkdir()
        out.write_text("old export")
        self.assertError(self.client.build.package(platform="Web", out=str(out)))
        self.assertEqual(out.read_text(), "old export")

    def test_web_launch_needs_all_companions(self):
        folder = self.project / "web"
        folder.mkdir()
        entry = folder / 'index.html'
        options = {"build_path": str(entry)}
        for suffix in ('.html', '.js', '.wasm', '.pck'):
            self.assertError(self.client.runtime.launch(mode='web', dry_run=True, engine_options=options))
            entry.with_suffix(suffix).write_text("test")
        self.assertOK(self.client.runtime.launch(mode='web', dry_run=True, engine_options=options))

    def test_runtime_checks_scene_and_rejects_unknown_instances(self):
        self.assertOK(self.client.runtime.launch(map='main.tscn', dry_run=True))
        for path in ('missing.tscn', '../missing.tscn', 'project.godot'):
            self.assertError(self.client.runtime.launch(map=path, dry_run=True))
        self.assertError(self.client.runtime.status("unknown"))
        self.assertError(self.client.runtime.stop("unknown"))

    def test_runtime_caps_readiness_wait_and_closes_the_process(self):
        options = {"headless": True, "ready_signal": "READY"}
        self.assertError(self.client.runtime.launch(timeout=3601, engine_options=options))
        process = mock.Mock(pid=1234)
        process.poll.return_value = None
        with mock.patch.dict(os.environ, {"A3GAME_GODOT_EXECUTABLE": sys.executable}), \
                mock.patch("subprocess.Popen", return_value=process), \
                mock.patch("engine_adapters.godot.runtime.time") as clock:
            clock.monotonic.side_effect = [0, 29, 30]
            started = self.assertOK(self.client.runtime.launch(timeout=121, engine_options=options))
        clock.sleep.assert_called_once()
        self.assertEqual(started["status"], "running")
        self.client.close()
        process.terminate.assert_called_once()
        process.poll.return_value = 0
        self.assertEqual(self.assertOK(self.client.runtime.status(started["handle"]))["status"], "stopped")

    def test_assertions_require_usable_checkpoint_evidence(self):
        checks = [{"op": "delta", "path": "score", "comparison": "eq", "value": 2},
                  {"op": "input_sent", "key": "W", "phase": "down"},
                  {"op": "equals", "step": 0, "path": "score", "value": 1}]
        plan = {"steps": [{"action": "move", "key": "W"}, {"action": "wait"}], "assertions": checks}

        def record(command, **kwargs):
            request, directory = command[command.index("--") + 1:][:2]
            actions = json.loads(Path(request).read_text())["actions"]
            self.assertTrue(actions[0]["capture"])
            self.assertNotIn("capture", actions[1])
            out = Path(directory)
            frame = out / "checkpoints/step-0000.png"
            if usable:
                frame.touch()
            event = {"device": "keyboard", "input": "W", "pressed": True, "plan_index": 0}
            (out / "actions.jsonl").write_text(json.dumps(event) + "\n")
            (out / "report.json").write_text(json.dumps({
                "status": "completed", "initial_observed_state": {"score": 1}, "observed_state": {"score": 3},
                "executed_actions": [event],
                "checkpoints": [{"plan_index": 0, "observed_state": {"score": 1}, "frame": str(frame)}],
            }))
            return subprocess.CompletedProcess(command, 0)

        for usable, status, verdict in ((True, "passed", "pass"), (False, "inconclusive", "needs_review")):
            with self.subTest(usable=usable), mock.patch.dict(os.environ, {"A3GAME_GODOT_EXECUTABLE": sys.executable}), \
                    mock.patch("subprocess.run", side_effect=record):
                data = self.assertOK(self.client.playtest.run(plan))
                self.assertEqual(data["verdict"], verdict)
                self.assertEqual([row["status"] for row in data["assertions"]], [status] * 3)
        self.assertNotIn("capture", plan["steps"][0])

    def test_invalid_checkpoint_index_is_rejected_before_launch(self):
        for index in (-1, 1, True, "0"):
            with self.subTest(index=index), mock.patch("subprocess.run") as process:
                plan = {"steps": [{"action": "wait"}],
                        "assertions": [{"op": "equals", "step": index, "path": "score", "value": 1}]}
                for dry_run in (True, False):
                    self.assertError(self.client.playtest.run(plan, dry_run=dry_run), "zero-based")
                process.assert_not_called()

    def test_runtime_rejects_scene_symlink_outside_project(self):
        other = self.root / 'other.tscn'
        other.write_text("external")
        (self.project / 'outside.tscn').symlink_to(other)
        self.assertError(self.client.runtime.launch(map='outside.tscn', dry_run=True))

    def test_cli_returns_structured_error_for_missing_project(self):
        proc = subprocess.run([sys.executable, "-m", "engine_adapters.cli", "godot", "build",
                               "--project", str(self.root / 'absent')], text=True, capture_output=True)
        self.assertEqual(proc.returncode, 1)
        self.assertError(json.loads(proc.stdout))

    def test_godot_executable_priority(self):
        with mock.patch.dict(os.environ, {"A3GAME_GODOT": "missing"}), \
                self.godot_process({"instantiable": True}) as process:
            self.assertOK(self.client.build.compile())
            self.assertEqual(process.call_args.args[0][0], sys.executable)

    @unittest.skipUnless(os.environ.get("A3GAME_TEST_GODOT_EXECUTABLE"), "requires Godot 4")
    def test_real_godot_build_import_and_headless_runtime(self):
        with mock.patch.dict(os.environ, {"A3GAME_GODOT_EXECUTABLE": os.environ["A3GAME_TEST_GODOT_EXECUTABLE"]}):
            self.assertOK(self.client.build.compile(timeout=60))
            scene = self.root / "extra.tscn"
            scene.write_text('[gd_scene format=3]\n\n[node name="Extra" type="Node"]\n')
            row = {"path": str(scene), "kind": "scene"}
            imported = self.assertOK(self.client.assets.import_assets([row], timeout=60))
            scene_id = imported["items"][0]["resource_id"]
            self.assertTrue(scene_id.startswith("res://"))
            started = self.assertOK(self.client.runtime.launch(map=scene_id, engine_options={"headless": True}))
            self.assertOK(self.client.runtime.status(started["handle"]))
            self.assertEqual(self.assertOK(self.client.runtime.stop(started["handle"]))["status"], "stopped")
