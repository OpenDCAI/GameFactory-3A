"""Tool-side Unity v2 Client; generated games do not import this package."""

import time
from types import SimpleNamespace

from ..common import shared
from ..common.assets import import_ordered
from ..common.client import checked_bind_args
from ..common.playtest import input_plan, plan_verdict
from ..common.shared import UnsupportedCapability, checked_options, checked_timeout, v2_operation
from . import native, v2_editor
from .assets import client as assets
from .build import automation_tests, build_game, build_target
from .playtest.client import _seq_args, playtest
from .project import create_project
from .runtime import EditorSessions

def _asset_options(kind, suffix):
    if suffix == ".unitypackage":
        return ("entry_asset",)
    if suffix == ".fbx" and kind in {"avatar", "motion"}:
        return ("humanoid", "avatar")
    return ()

class UnityClient:
    api_version = "2"

    def __init__(self, project: str):
        self._root = native.project_root(project, existing=False)
        self._sessions = EditorSessions()
        self.project = SimpleNamespace(create=self._create, info=self._info, validate=self._validate)
        self.assets = SimpleNamespace(import_assets=self._import, bind=self._bind, list=self._list)
        self.build = SimpleNamespace(compile=self._compile, package=self._package)
        self.runtime = SimpleNamespace(launch=self._launch, status=self._status, stop=self._stop)
        self.playtest = SimpleNamespace(run=self._run, logs=self._logs)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self._sessions.close()

    @v2_operation("project.create")
    def _create(self, path=None, template=None, *, dry_run=False, timeout=900, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "name", "install_dependencies")
        if path is not None and native.project_root(path, existing=False) != self._root:
            raise ValueError("path must match the project bound to this Client")
        if template not in (None, "native", "framework"):
            raise UnsupportedCapability("Supported Unity templates: native, framework")
        if dry_run:
            return {"ok": True, "dry_run": True, "project": str(self._root), "template": template or "native"}
        options = {"install_dependencies": False, **options}
        return create_project(str(self._root), install_framework=template == "framework",
                              include_builtin_modules=True, timeout=timeout, **options)

    @v2_operation("assets.import_assets")
    def _import(self, sources, *, dry_run=False, timeout=900, engine_options=None):
        checked_options(engine_options)
        return import_ordered(native.project_root(str(self._root)), sources, assets, timeout, dry_run, _asset_options)

    @v2_operation("assets.bind")
    def _bind(self, resource_id, target, kind="", *, dry_run=False, timeout=900, engine_options=None):
        options = checked_bind_args(resource_id, target, kind, timeout, engine_options)
        root = native.project_root(str(self._root))
        if dry_run:
            return {"ok": True, "dry_run": True, "resource_id": resource_id, "target": target,
                    "kind": kind, "options": options}
        return assets.bind_asset(str(root), resource_id=resource_id, target=target,
                                 kind=kind, options=options, timeout=timeout)

    @v2_operation("build.compile")
    def _compile(self, run_tests=False, *, dry_run=False, timeout=1800, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "test_filter")
        root = native.project_root(str(self._root))
        test_filter = options.get("test_filter", "")
        if not isinstance(test_filter, str) or ("test_filter" in options and not run_tests):
            raise ValueError("test_filter must be a string and requires run_tests=True")
        if run_tests and "com.unity.test-framework" not in v2_editor._project_packages(root):
            raise UnsupportedCapability("Enable com.unity.test-framework for Unity EditMode tests")
        if dry_run:
            return {"ok": True, "dry_run": True, "mode": "check", "run_tests": run_tests}
        deadline = time.monotonic() + timeout
        result = build_game(str(root), mode="check", timeout=timeout)
        return shared.with_automation(result, root, automation_tests, test_filter, deadline) if run_tests else result

    @v2_operation("build.package")
    def _package(self, platform=None, out="", config="release", maps=None, smoke_test=False,
                 *, dry_run=False, timeout=1800, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "ready_signal")
        signal = shared.smoke_ready_signal(smoke_test, options)
        root = native.project_root(str(self._root))
        if config not in {"debug", "release"}:
            raise ValueError("config must be debug or release")
        if maps is not None and (not isinstance(maps, list) or not maps or any(
                not isinstance(path, str) or not path.startswith("Assets/") or not path.endswith(".unity")
                or not (root / path).resolve().is_relative_to(root / "Assets")
                or not (root / path).is_file() for path in maps)):
            raise ValueError("maps must list existing Assets/*.unity scenes in build order")
        target = build_target(platform)
        if dry_run:
            return {"ok": True, "dry_run": True, "platform": platform, "target": target,
                    "out": out, "maps": maps, "smoke_test": smoke_test}
        deadline = time.monotonic() + timeout
        result = build_game(str(root), mode="build", preset=target, output=out, timeout=timeout,
                            maps=maps, development=config == "debug")
        if result.get("ok"):
            result["build_path"] = result["result"]["output"]
        return shared.package_smoke(result, self._sessions, root, signal, deadline) if smoke_test else result

    @v2_operation("runtime.launch")
    def _launch(self, mode="editor", map=None, *, dry_run=False, timeout=5, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "build_path", "headless", "ready_signal")
        native.project_root(str(self._root))
        if mode not in {"editor", "game", "player"}:
            raise ValueError("mode must be editor, game or player")
        if mode != "editor" and not options.get("build_path"):
            raise UnsupportedCapability("Unity needs a built player here. Use build.package or playtest.run for Editor Play Mode")
        if mode != "editor" and map:
            raise UnsupportedCapability("A Unity player uses the first scene in Build Settings")
        if mode == "editor" and (options.get("build_path") or options.get("headless")):
            raise UnsupportedCapability("Unity Editor launch needs a display and does not take a build_path")
        if dry_run:
            return {"ok": True, "dry_run": True, "mode": mode, "map": map}
        result = self._sessions.run_game(str(self._root), mode="editor" if mode == "editor" else "player",
                                         main_scene=map or "", wait_seconds=min(timeout, 120), **options)
        return result | {"handle": result.get("instance_id"), "mode": mode}

    @v2_operation("runtime.status")
    def _status(self, handle):
        return self._sessions.run_game(str(self._root), action="status", instance_id=handle) | {"handle": handle}

    @v2_operation("runtime.stop")
    def _stop(self, handle, *, dry_run=False):
        action = "status" if dry_run else "stop"
        return self._sessions.run_game(str(self._root), action=action, instance_id=handle) | {"handle": handle, "dry_run": dry_run}

    @v2_operation("playtest.run")
    def _run(self, plan, *, dry_run=False, timeout=1800, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "input_backend")
        native.project_root(str(self._root))
        request = input_plan(plan)
        if {"width", "height"} & request.keys():
            raise UnsupportedCapability("Unity records the Game view size; select its resolution in the Editor")
        backend = options.get("input_backend", "system_events")
        if backend not in {"input_system", "system_events"}:
            raise UnsupportedCapability("Unity input_backend must be input_system or system_events")
        request["scenario"]["input_backend"] = backend
        if dry_run:
            events = _seq_args(request["scenario"], request.get("duration", 12), virtual=backend == "input_system")
            return {"ok": True, "dry_run": True, "verdict": "needs_review", "events": events}
        return plan_verdict(playtest(str(self._root), timeout=timeout, **request))

    @v2_operation("project.info")
    def _info(self, check_runtime=False, *, timeout=60, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        result = v2_editor.info(self._root)
        result["api_version"] = self.api_version
        if check_runtime:
            result["instances"] = [instance.status(handle) for handle, instance in self._sessions.instances.items()]
        return result

    @v2_operation("project.validate")
    def _validate(self, checks=None, fix=False, *, dry_run=False, timeout=900, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        root = native.project_root(str(self._root))
        return v2_editor.validate(root, checks, fix, dry_run, timeout)

    @v2_operation("assets.list")
    def _list(self, kind=None, *, timeout=900, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "limit")
        limit = options.get("limit", 1000)
        if type(limit) is not int or not 1 <= limit <= 5000:
            raise ValueError("limit must be an integer between 1 and 5000")
        kinds = {"mesh", "avatar", "motion", "scene", "texture", "material", "image", "audio", "video", "font", "data", "vfx"}
        if kind is not None and kind not in kinds:
            raise UnsupportedCapability(f"Unknown asset kind: {kind}")
        return v2_editor.edit(native.project_root(str(self._root)), "list", {"kind": kind or "", "limit": limit}, timeout)

    @v2_operation("playtest.logs")
    def _logs(self, handle, level="all", *, timeout=30, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "limit")
        status = self._sessions.run_game(str(self._root), action="status", instance_id=handle)
        return shared.instance_logs(status, level, options.get("limit", 200))
