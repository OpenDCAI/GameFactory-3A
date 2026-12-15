"""Tool-side Python client for bpy projects."""

from pathlib import Path

from ..common.assets import import_ordered
from ..common.client import _Client, asset_limit, checked_bind_args, listing, probe_version, timed_keys
from ..common.playtest import input_plan, plan_verdict
from ..common.shared import UnsupportedCapability, checked_options, checked_timeout, v2_operation
from . import native
from .assets import client as assets
from .playtest.client import playtest
from .project import create_project
from .runtime import EditorSessions


def _syntax(path):
    compile(path.read_bytes(), str(path), "exec")


class BlenderClient(_Client):
    _project_root = staticmethod(native.project_root)

    def __init__(self, project: str):
        super().__init__(native.project_root(project, existing=False), EditorSessions())

    @v2_operation("project.create")
    def _create(self, path=None, template=None, *, dry_run=False, timeout=900, engine_options=None):
        checked_options(engine_options)
        plan = self._create_request(path, template, timeout)
        return plan if dry_run else create_project(str(self._root), install_framework=template == "framework", timeout=timeout)

    @v2_operation("project.info")
    def _info(self, check_runtime=False, *, timeout=60, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        tool = probe_version(native.blender(), timeout)
        # Read actual registered operators and enabled add-ons in the current Blender profile.
        capabilities = {"addons": None, "importers": None}
        if tool["available"]:
            import json
            import subprocess
            query = ('import bpy,json; print("A3_INFO="+json.dumps({"addons":sorted(bpy.context.preferences.addons.keys()),'
                     '"importers":{op:op in dir(getattr(bpy.ops,ns)) for ns,op in '
                     '[("wm","obj_import"),("wm","ply_import"),("import_scene","fbx"),'
                     '("import_scene","gltf"),("import_anim","bvh")]}}))')
            try:
                probe = subprocess.run([tool["executable"], "--background", "--disable-autoexec", "--python-exit-code", "1",
                                        "--python-expr", query], capture_output=True, text=True,
                                       errors="replace", timeout=timeout)
                if not probe.returncode:
                    line = next((line for line in probe.stdout.splitlines() if line.startswith("A3_INFO=")), None)
                    if line:
                        capabilities = json.loads(line.removeprefix("A3_INFO="))
            except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
                tool["probe_error"] = str(exc)
        framework = {name: (self._root / name).is_file() for name in ("a3game_save.py", "a3game_vfx.py")}
        return self._describe(check_runtime, engine="blender", engine_version=tool["version"], blender=tool,
                              config_version=None, entry_point=str(self._root / "game.py"),
                              framework_modules=framework, **capabilities)

    @staticmethod
    def _syntax_issues(entry):
        if not entry.is_file():
            return [f"Missing {entry.name}"]
        try:
            _syntax(entry)
        except (SyntaxError, ValueError) as exc:
            return [str(exc)]
        return []

    def _checks(self):
        entry = self._root / "game.py"
        return {"layout": lambda: [] if entry.is_file() else ["Missing game.py"],
                "syntax": lambda: self._syntax_issues(entry)}

    @v2_operation("assets.import_assets")
    def _import(self, sources, *, dry_run=False, timeout=900, engine_options=None):
        checked_options(engine_options)
        return import_ordered(native.project_root(self._root), sources, assets, timeout, dry_run, lambda *_: ())

    @v2_operation("assets.bind")
    def _bind(self, resource_id, target, kind="", *, dry_run=False, timeout=900, engine_options=None):
        options = checked_bind_args(resource_id, target, kind, timeout, engine_options)
        root = native.project_root(self._root)
        if dry_run:
            return {"ok": True, "dry_run": True, "resource_id": resource_id, "target": target,
                    "kind": kind, "options": options}
        return assets.bind_asset(str(root), resource_id=resource_id, target=target,
                                 kind=kind, options=options, timeout=timeout)

    @v2_operation("assets.list")
    def _list(self, kind=None, *, timeout=900, engine_options=None):
        limit = asset_limit(engine_options, timeout)
        root = native.project_root(self._root)
        if kind is not None:
            kind = assets._kind({"image": "texture", "video": "cg_video"}.get(kind, kind))
            if kind not in assets.SUFFIXES:
                raise UnsupportedCapability(f"Unknown Blender asset kind: {kind}")
        rows, seen = [], set()
        for category, directory in assets.DESTINATIONS.items():
            if kind and kind != category:
                continue
            for path in sorted((root / directory).glob("*")):
                if (not path.is_file() or not path.resolve().is_relative_to(root) or path in seen
                        or path.name.endswith(".imported.blend") or path.suffix.lower() not in assets.SUFFIXES[category]):
                    continue
                seen.add(path)
                library = path.with_name(path.name + ".imported.blend")
                resource = library if library.is_file() and not library.is_symlink() else path
                rows.append({"kind": category, "path": str(resource), "resource_id": resource.relative_to(root).as_posix()})
        return listing(rows, limit)

    @v2_operation("build.compile")
    def _compile(self, run_tests=False, *, dry_run=False, timeout=1800, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        if run_tests:
            raise UnsupportedCapability("Blender has no configured test runner; use playtest.run for runtime verification")
        root = native.project_root(self._root)
        if dry_run:
            return {"ok": True, "dry_run": True, "mode": "python_syntax"}
        diagnostics = []
        for path in sorted(root.rglob("*.py")):
            if any(part.startswith(".") or part in {"__pycache__", "venv"} for part in path.relative_to(root).parts):
                continue
            if path.is_file() and path.resolve().is_relative_to(root):
                diagnostics.extend({"message": issue, "file": str(path), "code": "PYTHON_SYNTAX_ERROR"}
                                   for issue in self._syntax_issues(path))
        return {"ok": not diagnostics, "mode": "python_syntax", "diagnostics": diagnostics}

    @v2_operation("build.package")
    def _package(self, platform=None, out="", config="release", maps=None, smoke_test=False,
                 *, dry_run=False, timeout=1800, engine_options=None):
        raise UnsupportedCapability("Blender does not package a standalone player; use runtime.launch or playtest.run")

    def _scene(self, map, extension):
        path = (self._root / Path(map).expanduser()).resolve()
        if not path.is_relative_to(self._root) or not path.is_file() or path.suffix.lower() != extension:
            raise ValueError(f"map must be an existing {extension} file in this project")
        return str(path)

    @v2_operation("runtime.launch")
    def _launch(self, mode="native", map=None, *, dry_run=False, timeout=5, engine_options=None):
        checked_timeout(timeout)
        root = native.project_root(self._root)
        if mode not in {"native", "game", "editor"}:
            raise UnsupportedCapability("Blender runtime modes: native/game and editor")
        options = checked_options(engine_options, "headless", "ready_signal")
        scene = self._scene(map, ".blend" if mode == "editor" else ".py") if map is not None else ""
        if dry_run:
            return {"ok": True, "dry_run": True, "mode": mode, "map": scene or None}
        result = self._sessions.run_game(str(root), mode=mode, main_scene=scene, wait_seconds=min(timeout, 120), **options)
        return result | {"handle": result.get("instance_id"), "mode": mode}

    @v2_operation("playtest.run")
    def _run(self, plan, *, dry_run=False, timeout=1800, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "no_render", "samples", "device", "ffmpeg", "blender", "spec")
        if not isinstance(options.get("spec", {}), dict):
            raise ValueError("spec must be an object")
        if (type(options.get("no_render", False)) is not bool or type(options.get("samples", 8)) is not int
                or options.get("samples", 8) < 1):
            raise ValueError("no_render must be a boolean and samples a positive integer")
        if options.get("no_render") and options.keys() & {"samples", "device", "ffmpeg"}:
            raise UnsupportedCapability("samples, device and ffmpeg apply only to rendered takes")
        root = native.project_root(self._root)
        request = input_plan(plan)
        if request["main_scene"]:
            request["main_scene"] = self._scene(request["main_scene"], ".py")
        scenario = request["scenario"]
        scenario["actions"] = [row | {"key": row["key"].upper()} if "key" in row else row
                               for row in timed_keys(scenario, request.get("duration", 12))]
        if dry_run:
            return {"ok": True, "dry_run": True, "verdict": "needs_review", "request": request}
        return plan_verdict(playtest(str(root), timeout=timeout, **request, **options))
