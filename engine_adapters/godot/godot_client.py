"""Tool-side Godot 4 client; game code is ordinary GDScript and scenes."""

import os
import re
import time
from pathlib import Path
from types import SimpleNamespace

from ..common import shared
from ..common.assets import absolute_source, import_ordered, source_file
from ..common.client import _Client, asset_limit, checked_bind_args, listing, probe_version, timed_keys
from ..common.playtest import input_plan, plan_verdict
from ..common.shared import UnsupportedCapability, checked_options, checked_timeout, v2_operation
from . import native
from .assets import client as assets
from .assets.scene_bundle import plan_scene_bundle
from .build import build_game
from .playtest.client import playtest
from .project import create_project
from .runtime import GameSessions


def _config(path):
    """Read sectioned Godot assignments without treating Variant values as INI."""
    section = ""
    result = {section: {}}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            # A semicolon starts a comment only outside quoted Variant strings.
            line = re.match(r'(?:[^";]|"(?:\\.|[^"\\])*")*', line)[0].strip()
            if match := re.fullmatch(r"\[([^\]]+)\]\s*(?:;.*)?", line):
                section = match[1]
                result.setdefault(section, {})
            elif not line.startswith(";") and "=" in line:
                key, value = line.split("=", 1)
                result[section][key.strip()] = value.strip().strip('"')
    return result


def _presets(root):
    return [{key: values.get(key) for key in ("name", "platform", "export_path", "export_filter")}
            for section, values in _config(root / "export_presets.cfg").items()
            if re.fullmatch(r"preset\.\d+", section) and values.get("name")]


def _kind(kind):
    return assets._ALIASES.get(kind, kind)


def _source(path, kind):
    origin = absolute_source(path, kind)
    return origin if kind == "scene" and origin.is_dir() else source_file(path, kind)


def _bundle(root, source, options):
    entry = options.get("entrypoint", "")
    if not isinstance(entry, str) or ("entrypoint" in options and not entry.strip()):
        raise ValueError("options.entrypoint must be a nonempty bundle-relative .tscn path")
    plan_scene_bundle(root, source, entry)


_IMPORT = SimpleNamespace(_kind=_kind, import_asset=assets.import_asset, preflight_directory=_bundle,
                          SUFFIXES={**assets._TYPES, "scene": assets._TYPES["scene"] | {""}})


class GodotClient(_Client):
    _project_root = staticmethod(native.project_path)

    def __init__(self, project: str):
        super().__init__(native.project_path(project, existing=False), GameSessions())

    @v2_operation("project.create")
    def _create(self, path=None, template=None, *, dry_run=False, timeout=900, engine_options=None):
        plan = self._create_request(path, template, timeout)
        options = checked_options(engine_options, "name")
        if not isinstance(options.get("name", ""), str):
            raise ValueError("name must be a string")
        return plan if dry_run else create_project(str(self._root), install_framework=template == "framework", **options)

    @v2_operation("project.info")
    def _info(self, check_runtime=False, *, timeout=60, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        config = _config(self._root / "project.godot")
        try:
            binary = native.godot_command(self._root)[0]
        except ValueError:
            binary = None
        tool = probe_version(binary, timeout)
        tool["godot4"] = bool(re.match(r"^4\.", tool["version"] or ""))
        enabled = config.get("editor_plugins", {}).get("enabled", "")
        plugins = [{"path": path, "enabled": f'"{path}"' in enabled,
                    "present": native.resource_path(self._root, path).is_file()}
                   for path in sorted(set(re.findall(r'"(res://[^"\n]+/plugin\.cfg)"', enabled)) |
                                      {"res://" + p.relative_to(self._root).as_posix()
                                       for p in self._root.glob("addons/*/plugin.cfg")})]
        return self._describe(check_runtime, engine="godot", engine_version=tool["version"], godot=tool,
                              config_version=config[""].get("config_version"), plugins=plugins,
                              export_presets=_presets(self._root),
                              default_map=config.get("application", {}).get("run/main_scene"))

    def _scene(self, scene):
        if not isinstance(scene, str) or not scene.strip():
            raise ValueError("map must be a Godot scene path")
        resource = "res://" + scene.removeprefix("res://")
        path = native.resource_path(self._root, resource)
        if path.suffix.lower() not in {".tscn", ".scn"} or not path.is_file():
            raise ValueError(f"Scene does not exist: {resource}")
        return resource

    def _checks(self):
        def layout():
            return [] if _config(self._root / "project.godot")[""].get("config_version") == "5" else ["Expected Godot 4 project.godot (config_version=5)"]

        def default_map():
            scene = _config(self._root / "project.godot").get("application", {}).get("run/main_scene", "")
            if scene.startswith("uid://"):
                return ["Default scene UID needs native resolution; verify it with build.compile()"]
            try:
                self._scene(scene)
            except ValueError as exc:
                return [str(exc)]
            return []

        return {"layout": layout, "default_map": default_map}

    @v2_operation("assets.import_assets")
    def _import(self, sources, *, dry_run=False, timeout=900, engine_options=None):
        checked_options(engine_options)
        return import_ordered(native.project_path(self._root), sources, _IMPORT, timeout, dry_run,
                              lambda kind, suffix: ("entrypoint",) if kind == "scene" and not suffix else (),
                              prepare_source=_source)

    @v2_operation("assets.bind")
    def _bind(self, resource_id, target, kind="", *, dry_run=False, timeout=900, engine_options=None):
        options = checked_bind_args(resource_id, target, kind, timeout, engine_options)
        root = native.project_path(self._root)
        if dry_run:
            return {"ok": True, "dry_run": True, "resource_id": resource_id, "target": target,
                    "kind": kind, "options": options}
        return assets.bind_asset(str(root), resource_id=resource_id, target=target,
                                 kind=kind, options=options, timeout=timeout)

    @v2_operation("assets.list")
    def _list(self, kind=None, *, timeout=900, engine_options=None):
        limit = asset_limit(engine_options, timeout)
        root = native.project_path(self._root)
        kind = _kind({"image": "texture", "video": "cg_video"}.get(kind, kind))
        if kind is not None and kind not in assets._TYPES:
            raise UnsupportedCapability(f"Unknown Godot asset kind: {kind}")
        rows = []
        kinds = (kind,) if kind else ("scene", "texture", "audio", "cg_video", "material", "model", "motion")
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root)
            if any(part.startswith(".") for part in relative.parts) or not path.is_file() or not path.resolve().is_relative_to(root):
                continue
            candidates = [item for item in kinds if path.suffix.lower() in assets._TYPES[item]]
            if candidates:
                category = relative.parts[2] if relative.parts[:2] == ("assets", "imported") and len(relative.parts) > 3 else None
                rows.append({"kind": category if category in candidates else candidates[0],
                             "resource_id": "res://" + relative.as_posix(), "path": str(path)})
        return listing(rows, limit)

    @v2_operation("build.compile")
    def _compile(self, run_tests=False, *, dry_run=False, timeout=1800, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        native.project_path(self._root)
        if run_tests:
            raise UnsupportedCapability("No Godot test runner is configured by this Client")
        return {"ok": True, "dry_run": True, "mode": "check"} if dry_run else build_game(str(self._root), timeout=timeout)

    @v2_operation("build.package")
    def _package(self, platform=None, out="", config="release", maps=None, smoke_test=False,
                 *, dry_run=False, timeout=1800, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "preset", "ready_signal")
        root = native.project_path(self._root)
        if maps is not None:
            raise UnsupportedCapability("Use the project's Godot export preset for scene selection; maps does not rewrite it")
        if config not in {"release", "debug"}:
            raise ValueError("config must be debug or release")
        if platform is not None and not isinstance(platform, str):
            raise ValueError("platform must be a Godot export platform name")
        presets = [p for p in _presets(root) if p["platform"] and (platform is None or platform.casefold() == p["platform"].casefold())
                   and ("preset" not in options or p["name"] == options["preset"])]
        if len(presets) != 1:
            raise UnsupportedCapability("Select one configured Godot export preset with platform and/or engine_options.preset")
        preset = presets[0]
        output = out or preset["export_path"]
        if not output:
            raise ValueError("Set out or the preset export_path")
        candidate = root / Path(output).expanduser()
        destination = candidate.resolve()
        web = preset["platform"].casefold() == "web"
        suffix = destination.suffix.lower()
        platform_name = preset["platform"].casefold()
        if web and (suffix != ".html" or root.is_relative_to(destination.parent)):
            raise ValueError("A Web export needs an .html entry in a dedicated directory")
        if not web and ((platform_name == "windows desktop" and suffix != ".exe")
                        or (platform_name == "linux" and suffix not in {"", ".x86_64", ".arm64"})
                        or (platform_name == "macos" and suffix != ".app")
                        or platform_name not in {"windows desktop", "linux", "macos"}):
            raise UnsupportedCapability("Runnable exports: Web .html, Windows Desktop .exe, Linux executable, macOS .app")
        if destination.exists() or candidate.is_symlink():
            raise ValueError(f"Export destination already exists: {destination}")
        if web and "ready_signal" in options:
            raise UnsupportedCapability("Web smoke checks the local export HTTP entry, not game readiness")
        signal = None if web else shared.smoke_ready_signal(smoke_test, options)
        mode = "web" if web else "player"
        if dry_run:
            return {"ok": True, "dry_run": True, "preset": preset["name"], "out": str(destination), "mode": mode}
        deadline = time.monotonic() + timeout
        result = build_game(str(root), mode=config, preset=preset["name"], output=str(destination), timeout=timeout,
                            **({"app_bundle": True} if platform_name == "macos" else {}))
        result["artifacts"] = [{"type": "godot_export", "path": file} for file in result.get("artifacts", [])]
        if not result["ok"]:
            return result
        self._export_entry(destination, mode)
        result.update(build_path=str(destination), launch_mode=mode)
        if smoke_test and not web:
            return shared.package_smoke(result, self._sessions, root, signal, deadline)
        if smoke_test:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return result | {"ok": False, "timed_out": True, "error": "No time left for Web smoke test"}
            runtime = self._sessions.run_game(str(root), mode=mode, web_entry=str(destination), wait_seconds=min(30, remaining))
            if runtime.get("instance_id"):
                self._runtime_action(runtime["instance_id"], "stop")
            return result | {"ok": runtime["status"] == "ready", "smoke_test": runtime,
                             "error": None if runtime["status"] == "ready" else "Web export did not serve its HTML entry"}
        return result

    def _export_entry(self, path, mode):
        entry = (self._root / Path(path).expanduser()).resolve()
        if mode == "web":
            if (entry.suffix.lower() != ".html" or self._root.is_relative_to(entry.parent)
                    or not all(entry.with_suffix(ext).is_file() for ext in (".html", ".js", ".wasm", ".pck"))):
                raise ValueError(f"Web export needs an HTML entry with matching JS, WASM and PCK: {entry}")
        else:
            binary = shared.app_bundle_executable(entry) if entry.suffix.lower() == ".app" else entry
            if (not binary.is_file() or binary.suffix.lower() in {".html", ".pck", ".zip"}
                    or (binary.suffix.lower() != ".exe" and not os.access(binary, os.X_OK))):
                raise ValueError(f"Expected a native player executable: {entry}")
        return str(entry)

    @v2_operation("runtime.launch")
    def _launch(self, mode="native", map=None, *, dry_run=False, timeout=5, engine_options=None):
        checked_timeout(timeout)
        root = native.project_path(self._root)
        if mode == "game":
            mode = "native"
        if mode not in {"native", "editor", "player", "web"}:
            raise UnsupportedCapability("Godot runtime modes: native, editor, player, web")
        if mode in {"player", "web"} and map is not None:
            raise UnsupportedCapability("A packaged Godot build uses its exported main scene")
        keys = ("build_path", "port") if mode == "web" else ("headless", "ready_signal")
        options = checked_options(engine_options, *(keys + (("build_path",) if mode == "player" else ()))).copy()
        scene = self._scene(map) if map is not None else ""
        port = options.get("port", 0)
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("port must be an integer between 0 and 65535")
        if mode in {"player", "web"}:
            if not options.get("build_path"):
                raise ValueError("Provide engine_options.build_path from build.package")
            entry = self._export_entry(options.pop("build_path"), mode)
            options["web_entry" if mode == "web" else "build_path"] = entry
        if dry_run:
            return {"ok": True, "dry_run": True, "mode": mode, "map": scene or None, **options}
        result = self._sessions.run_game(str(root), mode=mode, main_scene=scene,
                                         wait_seconds=min(timeout, 30) if mode == "web" or options.get("ready_signal") else 0,
                                         **options)
        return result | {"handle": result.get("instance_id"), "mode": mode}

    @v2_operation("playtest.run")
    def _run(self, plan, *, dry_run=False, timeout=1800, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        root = native.project_path(self._root)
        request = input_plan(plan)
        scene = request["main_scene"]
        if scene:
            request["main_scene"] = self._scene(scene)
        scenario = request["scenario"]
        steps = timed_keys(scenario, request.get("duration", 12))
        for assertion in scenario["assertions"]:
            if isinstance(assertion, dict) and "step" in assertion:
                index = assertion["step"]
                if type(index) is not int or not 0 <= index < len(steps):
                    raise ValueError("Assertion step must be a zero-based index into steps")
                steps[index]["capture"] = True
        scenario["actions"] = [row | {"action": "key", "id": row["action"]} if "key" in row else row for row in steps]
        if request.get("duration", 12) < 1 / request.get("fps", 20):
            raise ValueError("The take must last at least one recorded frame")
        if dry_run:
            return {"ok": True, "dry_run": True, "verdict": "needs_review", "request": request}
        result = playtest(str(root), timeout=timeout, **request)
        evidence = Path(result["output_dir"])
        recording = result["recording"]
        artifacts = [{"type": kind, "path": path} for kind, path in (
            ("playtest_report", str(evidence / "report.json")), ("playtest_frames", recording["frames"]),
            ("playtest_video", recording["video"]), ("input_trace", str(evidence / "actions.jsonl")))
                     if path and Path(path).exists()]
        return plan_verdict(result | {"artifacts": artifacts, "log": result["native"].get("log"),
                                      "diagnostics": result["native"].get("diagnostics", []) +
                                      [{"message": error} for error in result["errors"]]})
