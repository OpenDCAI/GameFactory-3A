"""Project scaffolding and recorded evidence, without requiring installed editors."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from engine_adapters.blender import BlenderClient
from engine_adapters.godot import GodotClient
from engine_adapters.three_js import ThreeClient
from engine_adapters.ue5 import UEClient
from engine_adapters.unity3d import UnityClient


CLIENTS = {
    'blender': BlenderClient,
    'godot': GodotClient,
    'three_js': ThreeClient,
    'ue5': UEClient,
    'unity3d': UnityClient,
}


class NativeProjects(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def create(self, engine, **options):
        root = self.root / f'{engine}_game'
        with CLIENTS[engine](str(root)) as client:
            result = client.project.create(engine_options=options)
        self.assertTrue(result['ok'], result)
        return root

    def test_blender_starter_is_independent(self):
        for framework in (True, False):
            with self.subTest(framework=framework):
                root = self.root / f'game_{framework}'
                with BlenderClient(str(root)) as client:
                    result = client.project.create(template="framework" if framework else "native")
                self.assertTrue(result['ok'], result)
                source = (root / 'game.py').read_text(encoding='utf-8')
                self.assertNotIn('engine_adapters', source)
                compile(source, 'game.py', 'exec')

    def test_native_defaults_and_adoption(self):
        unity = self.create('unity3d')
        self.assertFalse((unity / 'Assets/Editor/A3GameBridge.cs').exists())
        deps = json.loads((unity / 'Packages/manifest.json').read_bytes())['dependencies']
        self.assertIn('com.unity.modules.audio', deps)
        self.assertNotIn('com.unity.cloud.gltfast', deps)
        three = self.create('three_js', install_dependencies=False)
        self.assertIn('playwright', json.loads((three / 'package.json').read_bytes())['devDependencies'])
        config = self.create('godot') / 'project.godot'
        text = config.read_text(encoding='utf-8')
        self.assertIn('run/flush_stdout_on_print=true', text)
        self.assertIn('textures/vram_compression/import_etc2_astc=true', text)
        custom = text.replace('flush_stdout_on_print=true', 'flush_stdout_on_print=false')
        config.write_text(custom, encoding='utf-8')
        self.create('godot')
        self.assertEqual(config.read_text(encoding='utf-8'), custom)

    def test_unreal_recorder_is_separate_from_framework(self):
        root = self.create('ue5')
        self.assertIn('GameDefaultMap=/Engine/Maps/Entry', (root / 'Config/DefaultEngine.ini').read_text())
        with UEClient(str(root)) as client:
            self.assertFalse(client.project.info()['data']['recorder_present'])
            self.assertTrue(client.project.create(engine_options={'install_playtest': True})['ok'])
            data = client.project.info()['data']
            self.assertTrue(data['recorder_present'])
            self.assertFalse(data['framework_present'])

    def test_public_client_dry_run_contract(self):
        audio = self.root / "sound.wav"
        audio.write_bytes(b"fixture")
        sources = [{"kind": "audio", "path": str(audio)}]
        plan = {"steps": [{"action": "move", "key": "W", "duration_ms": 100}],
                "recording": {"duration": 1, "fps": 20, "out": str(self.root / "takes")}}
        for name, client_type in CLIENTS.items():
            with self.subTest(engine=name), client_type(str(self.root / name)) as client:
                options = {"install_dependencies": False} if name == "three_js" else {}
                created = client.project.create(engine_options=options)
                self.assertTrue(created["ok"], created)
                for operation, method, args in [
                    ("project.validate", client.project.validate, ()),
                    ("assets.import_assets", client.assets.import_assets, (sources,)),
                    ("assets.bind", client.assets.bind, ("sound", "speaker", "audio")),
                    ("build.compile", client.build.compile, ()),
                    ("runtime.launch", client.runtime.launch, ()),
                    ("playtest.run", client.playtest.run, (plan,)),
                ]:
                    with self.subTest(operation=operation):
                        result = method(*args, dry_run=True)
                        self.assertEqual(set(result), {"operation", "ok", "data", "diagnostics", "artifacts"})
                        self.assertTrue(result["ok"], result)
                        self.assertEqual(result["operation"], operation)
                        self.assertTrue(result["data"]["dry_run"])
                        self.assertFalse(result["artifacts"])
                        if operation == "playtest.run":
                            self.assertEqual(result["data"]["verdict"], "needs_review")
                self.assertFalse((self.root / "takes").exists())
                rejected = client.playtest.run({"steps": [{"action": "unbound"}]}, dry_run=True)
                self.assertFalse(rejected["ok"])
                self.assertEqual(rejected["diagnostics"][0]["code"], "INVALID_ARGUMENT")

    def test_playtest_plan_and_mouse_steps(self):
        steps = [
            {"action": "mouse_move", "x": 0.25, "y": 0.75, "duration_ms": 100},
            {"action": "mouse_click", "x": 0.5, "y": 0.5, "button": "right", "duration_ms": 200},
            {"action": "mouse_drag", "x": 0.2, "y": 0.2, "to_x": 0.8, "to_y": 0.6, "duration_ms": 400},
        ]
        recording = {"duration": 2, "fps": 20}
        with UEClient(str(self.create("ue5"))) as ue, UnityClient(str(self.create("unity3d"))) as unity:
            for client in (ue, unity):
                result = client.playtest.run({"steps": [{"action": "mouse_click", "x": 1.5, "y": 0.5}]},
                                             dry_run=True)
                self.assertFalse(result["ok"])
                self.assertEqual(result["diagnostics"][0]["code"], "INVALID_ARGUMENT")

            result = unity.playtest.run({"steps": steps, "recording": recording}, dry_run=True)
            self.assertTrue(result["ok"], result)
            events = result["data"]["events"]
            self.assertEqual({e["plan_index"] for e in events}, {0, 1, 2})
            self.assertTrue(all(e["device"] == "mouse" for e in events))
            self.assertTrue({"move", "click", "drag"} <= {e["phase"] for e in events})

            virtual = [{"action": "confirm", "key": "return", "duration_ms": 200}, *steps[1:]]
            result = unity.playtest.run({"steps": virtual, "recording": recording}, dry_run=True,
                                        engine_options={"input_backend": "input_system"})
            self.assertTrue(result["ok"], result)
            events = result["data"]["events"]
            self.assertEqual([e["phase"] for e in events[:4]], ["down", "up", "down", "up"])
            self.assertEqual(events[0]["key"], "return")
            self.assertTrue(all(e["device"] == "mouse" for e in events[2:]))
            self.assertIn("drag", [e["phase"] for e in events])

            plan = {"steps": [{"action": "move", "key": "W", "duration_ms": 200}, *steps],
                    "recording": recording}
            result = ue.playtest.run(plan, dry_run=True)
            self.assertTrue(result["ok"], result)
            actions = result["data"]["actions"]
            self.assertEqual([row["kind"] for row in actions], ["key", "mouse_move", "mouse_click", "mouse_drag"])
            drag_events = actions[3]["release"] - actions[3]["start"] + 1
            self.assertEqual(result["data"]["expected_events"], 2 + 1 + 2 + drag_events)

    def test_ue5_validate_checks_ini_section_and_three_host_container(self):
        root = self.create("ue5")
        ini = root / "Config/DefaultEngine.ini"
        ini.write_text("[WrongSection]\nGameDefaultMap=/Engine/Maps/Entry\nGlobalDefaultGameMode=/Script/Engine.GameModeBase\n")
        with UEClient(str(root)) as client:
            report = client.project.validate(checks=["default_map"], timeout=30)
        self.assertFalse(report["ok"])
        self.assertIn("WrongSection", json.dumps(report))

        three = self.create("three_js", install_dependencies=False)
        self.assertIn("container", (three / "src/main.js").read_text(encoding="utf-8"))

    def test_ue_package_restores_ini_after_uat_changes_it(self):
        root = self.create("ue5")
        ini = root / "Config/DefaultEngine.ini"
        before = ini.read_bytes()
        batch = self.root / "Engine/Build/BatchFiles"
        batch.mkdir(parents=True)
        for name in ("RunUAT.sh", "RunUAT.bat"):
            (batch / name).touch()

        def run(command, **kwargs):
            self.assertIn("BuildCookRun", command)
            ini.write_bytes(before + b"\n[/Script/AndroidFileServerEditor.AndroidFileServerRuntimeSettings]\nbEnablePlugin=True\n")
            return {"ok": False, "timed_out": False, "output": "packaging failed", "diagnostics": []}

        with UEClient(str(root)) as client, mock.patch.dict("os.environ", {"A3GAME_UE_ROOT": str(self.root)}), \
                mock.patch("engine_adapters.common.shared.execute", side_effect=run) as uat:
            result = client.build.package()
        uat.assert_called_once()
        self.assertFalse(result["ok"])
        self.assertEqual(ini.read_bytes(), before)
        warnings = result["data"]["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("AndroidFileServerRuntimeSettings", warnings[0])

    def test_unity_activation_and_mouse_release_gap(self):
        root = self.create("unity3d")
        plan = {"steps": [
            {"action": "mouse_hold", "x": 0.5, "y": 0.5, "duration_ms": 150},
            {"action": "mouse_drag", "x": 0.2, "y": 0.5, "to_x": 0.8, "to_y": 0.5, "duration_ms": 100},
        ], "recording": {"duration": 1}}

        def launch(command, **kwargs):
            out = Path(command[command.index("--a3-playtest-output") + 1])
            (out / "play_started.json").write_text("{}")
            (out / "_editor_report.json").write_text('{"ok":true}')
            (out / "frames").mkdir()
            (out / "frames/f00001.png").touch()
            process = mock.Mock(pid=1234, returncode=0)
            process.poll.return_value = 0
            return process

        # Model a slow window activation without depending on wall-clock scheduling.
        now = 0.0

        def advance(seconds):
            nonlocal now
            now += seconds

        def run(command, **kwargs):
            if command[0] == "osascript":
                advance(0.25)
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
            self.assertIn("-framerate", command)
            Path(command[-1]).touch()
            return subprocess.CompletedProcess(command, 0)

        with UnityClient(str(root)) as client, \
                mock.patch.dict("os.environ", {"A3GAME_UNITY_EXECUTABLE": sys.executable,
                                                "A3GAME_PLAYTEST_FFMPEG": sys.executable}), \
                mock.patch("time.monotonic", side_effect=lambda: now), mock.patch("time.sleep", side_effect=advance), \
                mock.patch("platform.system", return_value="Darwin"), \
                mock.patch("subprocess.Popen", side_effect=launch), mock.patch("subprocess.run", side_effect=run), \
                mock.patch("engine_adapters.common.macos_input.quartz_available", return_value=(True, "")), \
                mock.patch("engine_adapters.common.macos_input.warmup_quartz"), \
                mock.patch("engine_adapters.common.macos_input._window_bounds"), \
                mock.patch("engine_adapters.common.macos_input.post_mouse_edge", return_value=(True, "")):
            result = client.playtest.run(plan)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["data"]["report"]["warnings"], [])
        rows = result["data"]["actual_inputs"]
        self.assertEqual([row["phase"] for row in rows], ["down", "up", "down", *(["drag"] * 4), "up"])
        self.assertGreaterEqual(rows[1]["t_monotonic_ms"] - rows[0]["t_monotonic_ms"], 120)
        self.assertGreaterEqual(rows[2]["t_monotonic_ms"] - rows[1]["t_monotonic_ms"], 55)

    def test_unity_humanoid_import_exposes_generic_rig_hint(self):
        root = self.create("unity3d")
        fbx = self.root / "Anim.fbx"
        fbx.write_bytes(b"fake-fbx")
        bridge = {
            "ok": False,
            "output": 'A3GAME_RESULT {"ok":false,"error":"No valid humanoid Avatar at Assets/Imported/Avatars/Hero.fbx"}\n',
            "diagnostics": [{"severity": "error", "message": "[Licensing::Module] Error: Access token is unavailable"}],
        }
        item = {"path": str(fbx), "kind": "motion", "options": {"avatar": "Assets/Imported/Avatars/Hero.fbx"}}
        with UnityClient(str(root)) as client, \
                mock.patch.dict("os.environ", {"A3GAME_UNITY_EXECUTABLE": sys.executable}), \
                mock.patch("engine_adapters.common.shared.execute", return_value=bridge) as editor:
            result = client.assets.import_assets([item])
        editor.assert_called_once()
        self.assertFalse(result["ok"])
        errors = [d["message"] for d in result["diagnostics"]]
        self.assertIn("Generic rig", errors[0])
        self.assertIn("No valid humanoid Avatar", errors[0])
        self.assertTrue(any("Licensing" in error for error in errors))

    def test_mcp_client_dispatch_and_assets_bind(self):
        from engine_adapters import __main__ as mcp_main

        self.assertEqual(mcp_main.CLIENTS, CLIENTS)
        for engine in CLIENTS:
            self.assertIn(f'engine="{engine}"', mcp_main.ENGINE_INSTRUCTIONS)
            extra = {'install_dependencies': False} if engine == 'three_js' else {}
            root = self.create(engine, **extra)
            proj = mcp_main.Project(str(root), engine)
            info = mcp_main.project_info(proj)
            self.assertTrue(info['ok'], info)
            self.assertEqual(info['operation'], 'project.info')
            dry_bind = mcp_main.bind_asset(proj, 'res_id', 'target_id', kind='audio', dry_run=True)
            self.assertTrue(dry_bind['ok'], dry_bind)
            self.assertEqual(dry_bind['operation'], 'assets.bind')
            self.assertTrue(dry_bind['data']['dry_run'])

        # Real end-to-end import + bind + list on Three.js via MCP tools
        three_root = self.root / 'three_js_game'
        three_proj = mcp_main.Project(str(three_root), 'three_js')
        tex = self.root / 'albedo.png'
        tex.write_bytes(b'\x89PNG\r\n\x1a\nfake')
        imported = mcp_main.import_asset(three_proj, str(tex), asset_type='texture')
        self.assertTrue(imported['ok'], imported)
        url = imported['data']['items'][0]['resource_id']
        bound = mcp_main.bind_asset(three_proj, url, 'HeroMesh', kind='pbr_material')
        self.assertTrue(bound['ok'], bound)
        self.assertEqual(bound['data']['mode'], 'manifest_binding')
        listed = mcp_main.list_assets(three_proj, kind='texture')
        self.assertTrue(listed['ok'], listed)
        self.assertEqual([row['resource_id'] for row in listed['data']['assets']], [url])
