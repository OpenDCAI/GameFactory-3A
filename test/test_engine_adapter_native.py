"""Project scaffolding and recorded evidence, without requiring installed editors."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from engine_adapters.__main__ import Project, create_project
from engine_adapters.godot.playtest.client import _evaluate
from engine_adapters.ue5 import UEClient


class NativeProjects(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def create(self, engine, **options):
        root = self.root / f'{engine}_game'
        result = create_project(Project(str(root), engine), **options)
        self.assertTrue(result['ok'], result)
        return root

    def test_blender_starter_is_independent(self):
        for framework in (True, False):
            with self.subTest(framework=framework):
                root = self.root / f'game_{framework}'
                result = create_project(Project(str(root), 'blender'), install_framework=framework)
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

    def test_godot_assertions_require_usable_evidence(self):
        checks = [{'op': 'delta', 'path': 'score', 'comparison': 'eq', 'value': 2},
                  {'op': 'input_sent', 'key': 'W', 'phase': 'down'},
                  {'op': 'equals', 'step': 0, 'path': 'score', 'value': 1}]
        checkpoints = [{'plan_index': 0, 'observed_state': {'score': 1}}]
        trace = [{'device': 'keyboard', 'input': 'W', 'pressed': True, 'plan_index': 0}]
        for usable, status in ((True, 'passed'), (False, 'inconclusive')):
            rows = _evaluate(checks, {'score': 3}, checkpoints, usable, {'score': 1}, trace)
            self.assertEqual([row['status'] for row in rows], [status] * 3)

    def test_playtest_plan_and_mouse_steps(self):
        from engine_adapters.common.playtest import input_plan
        from engine_adapters.ue5.playtest.client import _expected_events as ue_expected, _plan as ue_plan
        from engine_adapters.unity3d.playtest.client import _seq_args as unity_seq

        plan = input_plan({
            'steps': [
                {'action': 'mouse_move', 'x': 0.25, 'y': 0.75, 'duration_ms': 100},
                {'action': 'mouse_click', 'x': 0.5, 'y': 0.5, 'button': 'right', 'duration_ms': 200},
                {'action': 'mouse_drag', 'x': 0.2, 'y': 0.2, 'to_x': 0.8, 'to_y': 0.8, 'duration_ms': 400},
            ],
            'recording': {'duration': 2, 'fps': 20},
        })
        self.assertEqual(len(plan['scenario']['actions']), 3)
        with self.assertRaises(ValueError):
            input_plan({'steps': [{'action': 'mouse_click', 'x': 1.5, 'y': 0.5, 'duration_ms': 100}]})

        unity_events = unity_seq({
            'actions': [
                {'action': 'confirm', 'key': 'return', 'duration_ms': 200},
                {'action': 'mouse_click', 'x': 0.4, 'y': 0.6, 'button': 'left', 'duration_ms': 200},
                {'action': 'mouse_drag', 'x': 0.2, 'y': 0.2, 'to_x': 0.8, 'to_y': 0.6, 'duration_ms': 400},
            ],
        }, 2.0, virtual=False, edges=True)
        self.assertEqual([e['phase'] for e in unity_events[:2]], ['down', 'up'])
        self.assertEqual(unity_events[0]['key'], 'return')
        self.assertTrue(any(e.get('device') == 'mouse' and e['phase'] == 'click' for e in unity_events))
        self.assertTrue(any(e.get('device') == 'mouse' and e['phase'] == 'drag' for e in unity_events))
        virtual_events = unity_seq({
            'actions': [
                {'action': 'mouse_click', 'x': 0.5, 'y': 0.5, 'button': 'left', 'duration_ms': 200},
                {'action': 'mouse_drag', 'x': 0.2, 'y': 0.2, 'to_x': 0.8, 'to_y': 0.6, 'duration_ms': 400},
            ],
        }, 2.0, virtual=True)
        self.assertEqual([e['phase'] for e in virtual_events[:2]], ['down', 'up'])
        self.assertTrue(all(e.get('device') == 'mouse' for e in virtual_events))
        self.assertTrue(any(e['phase'] == 'drag' for e in virtual_events))

        ue_actions, _ = ue_plan({
            'actions': [
                {'action': 'move', 'key': 'W', 'duration_ms': 200},
                {'action': 'mouse_move', 'x': 0.3, 'y': 0.4, 'duration_ms': 100},
                {'action': 'mouse_click', 'x': 0.5, 'y': 0.5, 'button': 'right', 'duration_ms': 200},
                {'action': 'mouse_drag', 'x': 0.2, 'y': 0.2, 'to_x': 0.7, 'to_y': 0.7, 'duration_ms': 300},
            ],
        }, 2.0, 20)
        self.assertEqual(ue_actions[1]['kind'], 'mouse_move')
        self.assertEqual(ue_actions[3]['kind'], 'mouse_drag')
        self.assertEqual(ue_expected(ue_actions), 2 + 1 + 2 + (ue_actions[3]['release'] - ue_actions[3]['start'] + 1))

    def test_ue5_validate_checks_ini_section_and_three_host_container(self):
        from engine_adapters.ue5.v2_editor import validate as ue_validate

        root = self.create('ue5')
        ini = root / 'Config/DefaultEngine.ini'
        ini.write_text('[WrongSection]\nGameDefaultMap=/Engine/Maps/Entry\nGlobalDefaultGameMode=/Script/Engine.GameModeBase\n', encoding='utf-8')
        report = ue_validate(root, ['default_map'], False, False, 30)
        self.assertFalse(report['ok'])
        self.assertIn('WrongSection', json.dumps(report))

        three = self.create('three_js', install_dependencies=False)
        main_js = (three / 'src/main.js').read_text(encoding='utf-8')
        self.assertIn('container', main_js)

    def test_godot_runtime_wait_seconds_limit(self):
        from engine_adapters.godot.runtime import GameSessions

        root = self.create('godot')
        with self.assertRaises(ValueError):
            GameSessions().run_game(str(root), wait_seconds=121)

    def test_round4_unity_drive_timing_mouse_gap_and_ue_ini_guard(self):
        import time
        from types import SimpleNamespace
        from unittest import mock

        from engine_adapters.ue5.native import guard_default_engine_ini
        from engine_adapters.unity3d.assets import client as unity_assets
        from engine_adapters.unity3d.playtest import client as unity_playtest

        # R4-2: guard_default_engine_ini restores AndroidFileServerRuntimeSettings appended by Editor/UAT.
        ue_root = self.create('ue5')
        ini = ue_root / 'Config/DefaultEngine.ini'
        before = ini.read_bytes()
        with guard_default_engine_ini(ue_root, 'Unreal Editor') as warnings:
            ini.write_bytes(before + b'\n[/Script/AndroidFileServerEditor.AndroidFileServerRuntimeSettings]\nbEnablePlugin=True\n')
        self.assertEqual(ini.read_bytes(), before)
        self.assertEqual(len(warnings), 1)
        self.assertIn('AndroidFileServerRuntimeSettings', warnings[0])

        # R4-1 & R4-3: Quartz activation time does not compress opening actions, and back-to-back
        # mouse up -> down enforces a >=60ms release gap.
        events = [
            {'t': 0.0, 'device': 'mouse', 'phase': 'down', 'button': 'left', 'x': 0.5, 'y': 0.5, 'action': 'mouse_hold', 'plan_index': 0},
            {'t': 0.15, 'device': 'mouse', 'phase': 'up', 'button': 'left', 'x': 0.5, 'y': 0.5, 'action': 'mouse_hold', 'plan_index': 0},
            {'t': 0.15, 'device': 'mouse', 'phase': 'down', 'button': 'left', 'x': 0.2, 'y': 0.5, 'action': 'mouse_drag', 'plan_index': 1},
            {'t': 0.25, 'device': 'mouse', 'phase': 'up', 'button': 'left', 'x': 0.8, 'y': 0.5, 'action': 'mouse_drag', 'plan_index': 1},
        ]
        trace = self.root / 'actions.jsonl'
        with mock.patch.object(unity_playtest, '_activate_process', side_effect=lambda _pid: time.sleep(0.25)), \
             mock.patch.object(unity_playtest.macos_input, 'post_mouse_edge', return_value=(True, '')):
            warnings = unity_playtest._drive(SimpleNamespace(pid=1234), events, time.monotonic(), 0.0, trace, use_quartz=True)
        self.assertEqual(warnings, [])
        rows = [json.loads(line) for line in trace.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(rows), 4)
        self.assertGreaterEqual(rows[1]['t_monotonic_ms'] - rows[0]['t_monotonic_ms'], 120)
        self.assertGreaterEqual(rows[2]['t_monotonic_ms'] - rows[1]['t_monotonic_ms'], 55)

        # R4-4: Unity motion+avatar failure surfaces error + Generic hint in diagnostics even with licensing noise.
        unity_root = self.create('unity3d')
        fbx = self.root / 'Anim.fbx'
        fbx.write_bytes(b'fake-fbx')
        fake_bridge = {
            'ok': False,
            'output': 'A3GAME_RESULT {"ok":false,"error":"No valid humanoid Avatar at Assets/Imported/Avatars/Hero.fbx"}\n',
            'diagnostics': [{'severity': 'error', 'message': '[Licensing::Module] Error: Access token is unavailable'}],
            'result': {'ok': False, 'error': 'No valid humanoid Avatar at Assets/Imported/Avatars/Hero.fbx'},
        }
        with mock.patch.object(unity_assets.native, 'editor', return_value=Path('/fake/Unity')), \
             mock.patch.object(unity_assets, '_run_bridge', return_value=fake_bridge):
            res = unity_assets.import_asset(str(unity_root), str(fbx), asset_type='motion', options={'avatar': 'Assets/Imported/Avatars/Hero.fbx'})
        self.assertFalse(res['ok'])
        self.assertIn('Generic rig', res['error'])
        self.assertTrue(any('Generic rig' in row.get('message', '') for row in res['diagnostics']))

    def test_mcp_client_dispatch_and_assets_bind(self):
        from engine_adapters import __main__ as mcp_main

        self.assertEqual(set(mcp_main.CLIENTS), {'godot', 'three_js', 'unity3d', 'ue5', 'blender'})
        for engine in ('godot', 'three_js', 'unity3d', 'ue5', 'blender'):
            self.assertIn(f'engine="{engine}"', mcp_main.ENGINE_INSTRUCTIONS)
            extra = {'install_dependencies': False} if engine == 'three_js' else {}
            root = self.create(engine, **extra)
            proj = Project(str(root), engine)
            info = mcp_main.project_info(proj)
            self.assertTrue(info['ok'], info)
            self.assertEqual(info['operation'], 'project.info')
            dry_bind = mcp_main.bind_asset(proj, 'res_id', 'target_id', kind='audio', dry_run=True)
            self.assertTrue(dry_bind['ok'], dry_bind)
            self.assertEqual(dry_bind['operation'], 'assets.bind')
            self.assertTrue(dry_bind['data']['dry_run'])

        # Real end-to-end import + bind + list on Three.js via MCP tools
        three_root = self.root / 'three_js_game'
        three_proj = Project(str(three_root), 'three_js')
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
