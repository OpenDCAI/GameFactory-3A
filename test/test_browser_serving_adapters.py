"""Tests for simplified engine_adapters integration in browser_serving."""

from __future__ import annotations

import gzip
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from engine_adapters.browser_serving import BrowserServingConfig, create_app
from engine_adapters.browser_serving.backends import (
    create_godot_backend,
    create_three_js_backend,
    create_ue5_backend,
    create_unity3d_backend,
)
from engine_adapters.browser_serving.registry import EngineRegistry
from engine_adapters.unity3d import UnityClient


class BrowserServingAdaptersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="a3game-browser-serving-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _config(self, **overrides) -> BrowserServingConfig:
        base = {
            "base_pixel_http_port": 19100,
            "base_pixel_streamer_port": 19200,
            "base_pixel_sfu_port": 19300,
            "session_port_stride": 4,
            "max_sessions": 4,
        }
        base.update(overrides)
        return BrowserServingConfig(**base)

    def test_registry_and_aliases_cover_all_four_engines(self) -> None:
        cfg = self._config()
        registry = EngineRegistry(
            [
                create_three_js_backend(cfg),
                create_godot_backend(cfg),
                create_unity3d_backend(cfg),
                create_ue5_backend(cfg),
            ]
        )
        self.assertEqual("three_js", registry.resolve("three").descriptor.engine_id)
        self.assertEqual("three_js", registry.resolve("threejs").descriptor.engine_id)
        self.assertEqual("godot", registry.resolve("godot4").descriptor.engine_id)
        self.assertEqual("unity3d", registry.resolve("unity").descriptor.engine_id)
        self.assertEqual("ue5", registry.resolve("unreal").descriptor.engine_id)

    def test_unity_build_target_supports_webgl(self) -> None:
        with UnityClient(str(self.root / "unity")) as client:
            self.assertTrue(client.project.create()["ok"])
            for platform in ("webgl", "web", "WebGL"):
                with self.subTest(platform=platform):
                    result = client.build.package(platform=platform, dry_run=True)
                    self.assertTrue(result["ok"], result)
                    self.assertEqual(result["data"]["target"], "WebGL")

    def test_three_js_preview_serves_real_http_and_stops(self) -> None:
        proj = self.root / "three-game"
        (proj / "dist").mkdir(parents=True)
        (proj / "package.json").write_text(
            json.dumps({"name": "three-game", "version": "1.0.0"}),
            encoding="utf-8",
        )
        (proj / "dist" / "index.html").write_text(
            "<!doctype html><html><body>Three Playable</body></html>",
            encoding="utf-8",
        )
        backend = create_three_js_backend(self._config(three_project=proj))
        self.addCleanup(backend.close)

        created = backend.create_session({"mode": "preview"})
        self.assertTrue(created["ok"], created)
        self.assertEqual("three_js_http", created["streaming_transport"])
        url = created["stream_url"]
        with urllib.request.urlopen(url, timeout=5.0) as resp:
            self.assertEqual(200, resp.status)
            self.assertIn("Three Playable", resp.read().decode("utf-8"))

        stopped = backend.stop_session(created["session_id"])
        self.assertTrue(stopped["ok"])
        self.assertEqual(0, backend.list_sessions()["count"])

    def test_godot_web_serves_real_http_with_coop_coep_headers(self) -> None:
        proj = self.root / "godot-game"
        proj.mkdir(parents=True)
        (proj / "project.godot").write_text(
            'config_version=5\n[application]\nconfig/name="Godot Test"\n',
            encoding="utf-8",
        )
        web_dir = self.root / "godot-web-export"
        web_dir.mkdir(parents=True)
        html = web_dir / "index.html"
        html.write_text("<!doctype html><html><body>Godot Web</body></html>", encoding="utf-8")
        (web_dir / "index.js").write_text("// js", encoding="utf-8")
        (web_dir / "index.wasm").write_bytes(b"\x00asm\x01\x00\x00\x00")
        (web_dir / "index.pck").write_bytes(b"GDPC")

        backend = create_godot_backend(
            self._config(godot_project=proj, godot_web_build=web_dir)
        )
        self.addCleanup(backend.close)

        created = backend.create_session({"mode": "web"})
        self.assertTrue(created["ok"], created)
        self.assertEqual("godot_web_http", created["streaming_transport"])
        with urllib.request.urlopen(created["stream_url"], timeout=5.0) as resp:
            self.assertEqual(200, resp.status)
            self.assertEqual("same-origin", resp.headers.get("Cross-Origin-Opener-Policy"))
            self.assertEqual("require-corp", resp.headers.get("Cross-Origin-Embedder-Policy"))
            self.assertIn("Godot Web", resp.read().decode("utf-8"))

        stopped = backend.stop_session(created["session_id"])
        self.assertTrue(stopped["ok"])

    def test_godot_rebuild_preserves_external_files_on_success_and_failure(self):
        project = self.root / "project"
        project.mkdir()
        (project / "project.godot").write_text("config_version=5\n")
        source = self.root / "shared"
        source.mkdir()
        html = source / "index.html"
        html.write_text("previous version")
        keep = source / "keep.txt"
        keep.write_text("important")
        backend = create_godot_backend(self._config(godot_project=project))
        self.addCleanup(backend.close)

        (project / "export_presets.cfg").write_text('[preset.0]\nname="Web"\nplatform="Web"\n')
        environment = mock.patch.dict("os.environ", {"A3GAME_GODOT_EXECUTABLE": sys.executable})
        environment.start()
        self.addCleanup(environment.stop)

        def export(command, **kwargs):
            if "--import" in command:
                return subprocess.CompletedProcess(command, 0)
            self.assertIn("--export-release", command)
            self.assertEqual(command[-2], "Web")
            destination = Path(command[-1])
            self.assertFalse(destination.is_relative_to(source))
            for suffix in (".js", ".pck", ".wasm", ".html"):
                destination.with_suffix(suffix).write_text("new export")
            return subprocess.CompletedProcess(command, 0)

        def fail_export(command, **kwargs):
            return subprocess.CompletedProcess(command, 0 if "--import" in command else 1)

        with mock.patch("subprocess.run", side_effect=fail_export) as failed:
            result = backend.create_session({"build_path": str(html)})
            self.assertFalse(result["ok"])
            self.assertEqual(failed.call_count, 2)
            self.assertFalse(Path(failed.call_args.args[0][-1]).parent.parent.exists())
            self.assertEqual(html.read_text(), "previous version")
            self.assertEqual(keep.read_text(), "important")

        for suffix in (".js", ".pck", ".wasm"):
            html.with_suffix(suffix).write_text("original")
        with mock.patch("subprocess.run", side_effect=export):
            result = backend.create_session({"build_path": str(source), "rebuild": True})
            self.assertTrue(result["ok"], result)
            with urllib.request.urlopen(result["stream_url"], timeout=5) as response:
                self.assertEqual(response.read(), b"new export")
            backend.stop_session(result["session_id"])
            self.assertFalse(Path(result["build_path"]).exists())
        self.assertEqual(keep.read_text(), "important")
        self.assertEqual(html.read_text(), "previous version")

    def test_three_preview_serves_new_package_without_overwriting_dist(self):
        project = self.root / "project"
        project.mkdir()
        (project / "package.json").write_text("{}")
        backend = create_three_js_backend(self._config(three_project=project))
        self.addCleanup(backend.close)
        old = project / "dist/index.html"

        (project / "node_modules").mkdir()

        def package(command, **kwargs):
            directory = Path(command[command.index("--outDir") + 1])
            directory.mkdir()
            (directory / "index.html").write_text("fresh")
            return {"ok": True, "diagnostics": [], "output": ""}

        with mock.patch("engine_adapters.common.shared.package_manager", return_value="npm"), \
                mock.patch("engine_adapters.common.shared.execute", side_effect=package):
            for mode in ("preview", "web"):
                with self.subTest(mode=mode):
                    result = backend.create_session({"mode": mode, "rebuild": old.exists()})
                    self.assertTrue(result["ok"], result)
                    with urllib.request.urlopen(result["stream_url"], timeout=5) as response:
                        self.assertEqual(response.read(), b"fresh")
                    backend.stop_session(result["session_id"])
                    self.assertFalse(Path(result["build_path"]).exists())
                    if not old.exists():
                        old.parent.mkdir()
                        old.write_text("previous")
        self.assertEqual(old.read_text(), "previous")

    def test_unity_webgl_serves_real_http_with_wasm_and_gzip_headers(self) -> None:
        webgl_dir = self.root / "unity-webgl"
        (webgl_dir / "Build").mkdir(parents=True)
        (webgl_dir / "index.html").write_text(
            "<!doctype html><html><body>Unity WebGL</body></html>",
            encoding="utf-8",
        )
        wasm_bytes = gzip.compress(b"\x00asm\x01\x00\x00\x00")
        (webgl_dir / "Build" / "game.wasm.gz").write_bytes(wasm_bytes)

        backend = create_unity3d_backend(self._config(unity_webgl_build=webgl_dir))
        self.addCleanup(backend.close)

        created = backend.create_session({"mode": "webgl"})
        self.assertTrue(created["ok"], created)
        self.assertEqual("unity_webgl_http", created["streaming_transport"])

        with urllib.request.urlopen(created["stream_url"], timeout=5.0) as resp:
            self.assertEqual(200, resp.status)
            self.assertIn("Unity WebGL", resp.read().decode("utf-8"))

        wasm_url = created["stream_url"].rsplit("/", 1)[0] + "/Build/game.wasm.gz"
        with urllib.request.urlopen(wasm_url, timeout=5.0) as resp:
            self.assertEqual(200, resp.status)
            self.assertEqual("gzip", resp.headers.get("Content-Encoding"))
            self.assertEqual("application/wasm", resp.headers.get_content_type())

        stopped = backend.stop_session(created["session_id"])
        self.assertTrue(stopped["ok"])

    def test_ue5_pixel_streaming_dry_run_builds_expected_command_and_url(self) -> None:
        ue_proj = self.root / "ue-game"
        ue_proj.mkdir(parents=True)
        (ue_proj / "Demo.uproject").write_text(
            json.dumps({"FileVersion": 3, "EngineAssociation": "5.5"}),
            encoding="utf-8",
        )
        backend = create_ue5_backend(self._config(ue_project=ue_proj))
        self.addCleanup(backend.close)

        created = backend.create_session(
            {
                "mode": "game",
                "map_path": "/Game/Maps/Main",
                "dry_run": True,
            }
        )
        self.assertTrue(created["ok"], created)
        self.assertEqual("pixel_streaming", created["streaming_transport"])
        self.assertIn("player.html?", created["stream_url"])
        self.assertIn("AutoConnect=true", created["stream_url"])
        command = created["details"]["command"]
        self.assertIn("-game", command)
        self.assertIn("/Game/Maps/Main", command)
        self.assertTrue(any(arg.startswith("-PixelStreamingURL=ws://") for arg in command))
        self.assertIn("-RenderOffScreen", command)

        stopped = backend.stop_session(created["session_id"])
        self.assertTrue(stopped["ok"])

    def test_gateway_registers_all_four_engines_and_serves_viewer(self) -> None:
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi TestClient not installed")

        app = create_app(config=self._config())
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)

        health = client.get("/api/health")
        self.assertEqual(200, health.status_code)
        engines = health.json()["engines"]
        self.assertEqual(["godot", "three_js", "ue5", "unity3d"], engines)

        viewer = client.get("/")
        self.assertEqual(200, viewer.status_code)
        self.assertIn("3AGameFactory Browser Player", viewer.text)

        proj = self.root / "gateway-three"
        (proj / "dist").mkdir(parents=True)
        (proj / "package.json").write_text('{"name":"gw"}', encoding="utf-8")
        (proj / "dist" / "index.html").write_text("<h1>GW</h1>", encoding="utf-8")

        created = client.post(
            "/api/sessions",
            json={
                "engine": "three_js",
                "project_path": str(proj),
                "mode": "preview",
            },
        )
        self.assertEqual(200, created.status_code, created.text)
        body = created.json()
        self.assertTrue(body["ok"])
        sid = body["session_id"]

        deleted = client.delete(f"/api/sessions/{sid}", params={"engine": "three_js"})
        self.assertEqual(200, deleted.status_code)
        self.assertTrue(deleted.json()["removed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
