"""GameFactory Engines MCP server, built purely on top of the five engine Clients.

All engine operations dispatch through the unified v2 Client classes
(`GodotClient`, `ThreeClient`, `UnityClient`, `UEClient`, `BlenderClient`),
returning the standard envelope:
`{operation, ok, data, artifacts, diagnostics}`.

================================================================================
ENGINE-SPECIFIC GUIDE (passed to MCP clients via FastMCP `instructions`)
================================================================================

1. Godot (`engine="godot"`)
   - Env vars: `A3GAME_GODOT` / `GODOT4`
   - Project marker: `project.godot`
   - `create_project`: native by default; `install_framework=True` adds optional helpers; `name` sets project title.
   - `import_asset`: resource IDs are `res://...`; scene directories support `options={"entrypoint": "relative.tscn"}`.
   - `bind_asset`: `target` MUST be `res://scene.tscn::NodePath` (use `.` for root), `resource_id` is `res://...`.
   - `build_game`: `mode="check"` compiles/validates; `mode="debug"|"release"|"package"` exports using a configured
     preset in `export_presets.cfg` (`preset` / `platform` / `output`).
   - `run_game`: modes `native` (default), `editor`, `player`, `web` (`player`/`web` require `build_path` from package).
   - `playtest`: supports `main_scene` (`res://...tscn`), keyboard/action steps, `duration`, `fps`, `width`, `height`.

2. Three.js / Vite (`engine="three_js"`)
   - Env vars: `A3GAME_NODE`, `A3GAME_FFMPEG`, `PLAYWRIGHT_BROWSERS_PATH`
   - Project marker: `package.json`
   - `create_project`: `install_dependencies` defaults to `True` (set `False` to skip `npm install`).
   - `import_asset`: stages files into `public/assets/...` and returns `/assets/...` URLs; supports `options={"metadata": {...}}`.
   - `bind_asset`: writes manifest rows to `public/assets/bindings.json` (not direct mesh edits); PBR accepts `options={"maps": {...}}`.
   - `build_game`: `mode="check"` checks/builds; `mode="build"|"package"` runs Vite production/debug bundle (`output` defaults to `dist`).
   - `run_game`: modes `dev_server` (default; `native` maps to `dev_server`), `preview`, `web` (`port`, `build_path`).
   - `playtest`: launches Vite + headless Playwright Chromium automatically; no `main_scene` override; sustained key
     holds MUST use `action="hold"` with `key` + `duration_ms`.

3. Unity (`engine="unity3d"`)
   - Env vars: `A3GAME_UNITY_EXECUTABLE`
   - Project marker: `ProjectSettings/ProjectVersion.txt`
   - `create_project`: `install_dependencies` defaults to `False` (set `True` to install `com.unity.cloud.gltfast`).
   - `import_asset`: resource IDs are `Assets/...`; FBX `avatar`/`motion` supports `options={"humanoid": True, "avatar": "Assets/..."}`
     (omit for Generic rig — if Humanoid fails, retry without `humanoid`/`avatar`); `.unitypackage` supports `options={"entry_asset": "Assets/...unity"}`.
   - `bind_asset`: `target` is `Assets/path.unity` or `Assets/path.unity::Root/Child`; supports `options={"clip": ..., "slot": ...}`.
   - `build_game`: `mode="check"` compiles C# (and optional EditMode tests via `run_tests=True`); `mode="build"|"package"`
     builds a standalone player (`target`/`preset` = platform, `output`, `maps`).
   - `run_game`: modes `editor` (default, requires display) or `player`/`game` (requires `build_path` from `build_game`).
   - `playtest`: `engine_options={"input_backend": "system_events"}` (default, supports keyboard + mouse via macOS Quartz)
     or `"input_system"` (keyboard only, rejects mouse steps). Do NOT pass `width`/`height` (Unity records the Editor
     Game view size). Recommend `timeout >= 300`.

4. Unreal Engine 5 (`engine="ue5"`)
   - Env vars: `A3GAME_UE_ROOT`
   - Project marker: `*.uproject`
   - `create_project`: set `install_playtest=True` to install the `A3GamePlaytest` plugin for packaged/Editor playtests.
   - `import_asset`: resource IDs are `/Game/...`; FBX `motion` REQUIRES `options={"skeleton": "/Game/..."}`; `.json`
     scene packages support `options={"map_path": "/Game/..."}`. Run `build_game(mode="check")` first if C++ Editor
     module is not yet compiled.
   - `bind_asset`: `target` is `/Game/Level::ActorName` or `/Game/Mesh`.
   - `build_game`: `mode="check"|"build"` compiles C++ (`target`, `configuration`, `run_tests`, `test_filter`);
     `mode="package"` packages a standalone build (`platform`, `output`, `configuration`, `maps`, `smoke_test`,
     `ready_signal`; default timeout 1800s).
   - `run_game`: modes `editor` (default), `game`, `player` (`player` requires `build_path`).
   - `playtest`: supports keyboard + mouse + packaged player (`build_path`); first plugin compile takes ~150-250s,
     so recommend `timeout >= 300`.

5. Blender (`engine="blender"`)
   - Env vars: `A3GAME_BLENDER`, `A3GAME_FFMPEG`
   - Project marker: `game.py`
   - `create_project`: native `bpy` starter (`install_framework=True` adds `a3game_save.py` / `a3game_vfx.py`).
   - `import_asset`: verifies via headless Blender and saves `.imported.blend` libraries for 3D assets.
   - `bind_asset`: `target` MUST be `<project_scene.blend>::<ObjectName>`; supports `options={"slot": 0, "node": "...", "clip"|"material": "..."}`.
   - `build_game`: `mode="check"` runs Python syntax checks across `*.py`; `package` is unsupported.
   - `run_game`: modes `native`/`game` (runs `.py`) or `editor` (opens `.blend`).
   - `playtest`: supports `engine_options` keys `no_render`, `samples`, `device`, `ffmpeg`.
"""

import atexit
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .blender import BlenderClient
from .godot import GodotClient
from .three_js import ThreeClient
from .ue5 import UEClient
from .unity3d import UnityClient

Engine = Literal["godot", "three_js", "unity3d", "ue5", "blender"]

ENGINE_INSTRUCTIONS = __doc__ or ""

CLIENTS: dict[str, type] = {
    "godot": GodotClient,
    "three_js": ThreeClient,
    "unity3d": UnityClient,
    "ue5": UEClient,
    "blender": BlenderClient,
}

_clients: dict[tuple[str, str], Any] = {}


def _close_clients() -> None:
    for client in list(_clients.values()):
        client.close()
    _clients.clear()


atexit.register(_close_clients)


@dataclass
class Project:
    """``engine`` defaults to Godot so Godot-only callers keep working."""

    path: str
    engine: Engine = "godot"


def _get_client(project: Project):
    if not project.path.strip():
        raise ValueError("project.path is required")
    client_cls = CLIENTS.get(project.engine)
    if client_cls is None:
        raise ValueError(f"Unsupported engine: {project.engine}")
    key = (project.engine, str(Path(project.path).expanduser().resolve()))
    client = _clients.get(key)
    if client is None:
        client = client_cls(project.path)
        _clients[key] = client
    return client


def _error(operation: str, message: str) -> dict[str, Any]:
    return {
        "operation": operation,
        "ok": False,
        "data": {},
        "artifacts": [],
        "diagnostics": [{"severity": "error", "code": "INVALID_ARGUMENT", "message": message}],
    }


def create_project(
    project: Project,
    name: str = "",
    install_framework: bool = False,
    install_dependencies: bool | None = None,
    install_playtest: bool = False,
    dry_run: bool = False,
    timeout: float = 900,
) -> dict[str, Any]:
    """Create a project via `<Engine>Client.project.create` (see module header for engine-specific options)."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error("project.create", str(exc))

    engine_options: dict[str, Any] = {}
    if name:
        engine_options["name"] = name
    if install_playtest:
        if project.engine != "ue5":
            return _error("project.create", "install_playtest is only for UE5 packaged/Editor playtests")
        engine_options["install_playtest"] = True
    if install_dependencies is not None:
        engine_options["install_dependencies"] = install_dependencies

    return client.project.create(
        template="framework" if install_framework else "native",
        dry_run=dry_run,
        timeout=timeout,
        engine_options=engine_options or None,
    )


def project_info(
    project: Project,
    check_runtime: bool = False,
    timeout: float = 60,
) -> dict[str, Any]:
    """Inspect engine binary, project configuration, plugins, and active runtime instances."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error("project.info", str(exc))
    return client.project.info(check_runtime=check_runtime, timeout=timeout)


def validate_project(
    project: Project,
    checks: list[str] | None = None,
    fix: bool = False,
    dry_run: bool = False,
    timeout: float = 900,
) -> dict[str, Any]:
    """Run engine-native project validation checks."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error("project.validate", str(exc))
    return client.project.validate(checks=checks, fix=fix, dry_run=dry_run, timeout=timeout)


def import_asset(
    project: Project,
    source: str | dict | list[dict],
    asset_type: str = "model",
    timeout: float | None = None,
    options: dict | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Import one asset (or a list of `{path, kind, options}` dicts) via `<Engine>Client.assets.import_assets`."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error("assets.import_assets", str(exc))

    if isinstance(source, list):
        sources = []
        for item in source:
            if isinstance(item, dict) and "source" in item and "path" not in item:
                item = dict(item)
                item["path"] = item.pop("source")
            sources.append(item)
    else:
        sources = [{"path": source, "kind": asset_type, **({"options": options} if options else {})}]
    resolved_timeout = 900 if timeout is None else timeout
    return client.assets.import_assets(sources, dry_run=dry_run, timeout=resolved_timeout)


def bind_asset(
    project: Project,
    resource_id: str,
    target: str,
    kind: Literal["", "pbr", "pbr_material", "motion", "audio", "cg_video"] = "",
    options: dict | None = None,
    timeout: float = 900,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Bind an imported asset to an engine target via `<Engine>Client.assets.bind`."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error("assets.bind", str(exc))
    return client.assets.bind(
        resource_id=resource_id,
        target=target,
        kind=kind,
        dry_run=dry_run,
        timeout=timeout,
        engine_options=options,
    )


def list_assets(
    project: Project,
    kind: str | None = None,
    limit: int = 1000,
    timeout: float = 900,
) -> dict[str, Any]:
    """List imported/project assets via `<Engine>Client.assets.list`."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error("assets.list", str(exc))
    return client.assets.list(kind=kind, timeout=timeout, engine_options={"limit": limit})


def build_game(
    project: Project,
    mode: Literal["check", "compile", "debug", "release", "build", "package"] = "check",
    preset: str = "",
    output: str = "",
    timeout: float | None = None,
    target: str = "",
    configuration: str = "Development",
    platform: str | None = None,
    maps: list[str] | None = None,
    run_tests: bool = False,
    test_filter: str = "",
    smoke_test: bool = False,
    ready_signal: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Compile (`check`/`compile`, or UE5 `build`) or package (`package`/`debug`/`release`, or Unity/Three `build`)."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error("build", str(exc))

    is_compile = mode in {"check", "compile"} or (project.engine == "ue5" and mode == "build")
    if is_compile:
        compile_opts: dict[str, Any] = {}
        if project.engine == "ue5":
            if target:
                compile_opts["target"] = target
            if configuration:
                compile_opts["configuration"] = configuration
        if test_filter:
            compile_opts["test_filter"] = test_filter
        resolved_timeout = 1800 if timeout is None else timeout
        return client.build.compile(
            run_tests=run_tests,
            dry_run=dry_run,
            timeout=resolved_timeout,
            engine_options=compile_opts or None,
        )

    package_opts: dict[str, Any] = {}
    if project.engine == "godot" and preset:
        package_opts["preset"] = preset
    if project.engine == "ue5":
        if target:
            package_opts["target"] = target
        if configuration:
            package_opts["configuration"] = configuration
    if ready_signal:
        package_opts["ready_signal"] = ready_signal

    resolved_platform = platform or (target or preset or None if project.engine == "unity3d" else None)
    config = "debug" if mode == "debug" else "release"
    resolved_timeout = 1800 if timeout is None else timeout
    return client.build.package(
        platform=resolved_platform,
        out=output,
        config=config,
        maps=maps,
        smoke_test=smoke_test,
        dry_run=dry_run,
        timeout=resolved_timeout,
        engine_options=package_opts or None,
    )


def run_game(
    project: Project,
    action: Literal["start", "launch", "status", "stop"] = "start",
    instance_id: str = "",
    mode: Literal["native", "web", "dev_server", "player", "game", "preview", "editor"] = "native",
    port: int = 0,
    ready_signal: str = "",
    wait_seconds: float = 5,
    headless: bool = False,
    build_path: str = "",
    main_scene: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Launch, inspect, or stop a game/editor session via `<Engine>Client.runtime`."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error(f"runtime.{action}", str(exc))

    if action == "status":
        return client.runtime.status(instance_id)
    if action == "stop":
        return client.runtime.stop(instance_id, dry_run=dry_run)

    resolved_mode = mode
    if project.engine == "three_js" and mode == "native":
        resolved_mode = "dev_server"
    elif project.engine in {"unity3d", "ue5"} and mode == "native":
        resolved_mode = "editor"

    launch_opts: dict[str, Any] = {}
    if build_path:
        launch_opts["build_path"] = build_path
    if port:
        launch_opts["port"] = port
    if headless:
        launch_opts["headless"] = headless
    if ready_signal:
        launch_opts["ready_signal"] = ready_signal

    return client.runtime.launch(
        mode=resolved_mode,
        map=main_scene or None,
        dry_run=dry_run,
        timeout=wait_seconds,
        engine_options=launch_opts or None,
    )


def playtest(
    project: Project,
    plan: dict | None = None,
    scenario: dict | None = None,
    main_scene: str = "",
    duration: float = 12,
    fps: int = 20,
    width: int | None = None,
    height: int | None = None,
    timeout: float = 600,
    dry_run: bool = False,
    build_path: str = "",
    engine_options: dict | None = None,
    output_dir: str = "",
) -> dict[str, Any]:
    """Run a recorded playtest with real inputs via `<Engine>Client.playtest.run`."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error("playtest.run", str(exc))

    if plan is not None and scenario is not None:
        return _error("playtest.run", "Use either plan or scenario")
    opts = dict(engine_options or {})
    if plan is not None:
        request_plan = dict(plan)
    else:
        raw = scenario or {}
        recording = {"duration": duration, "fps": fps}
        if width is not None:
            recording["width"] = width
        if height is not None:
            recording["height"] = height
        setup = {key: raw[key] for key in ("action_bindings", "initial_state", "seed")
                 if raw.get(key) is not None}
        request_plan = {
            "setup": setup,
            "steps": raw.get("steps", raw.get("actions", [])),
            "recording": recording,
            "assertions": raw.get("assertions", []),
        }
        if "input_backend" in raw:
            opts.setdefault("input_backend", raw["input_backend"])
    if main_scene:
        setup = request_plan.get("setup") or {}
        if not isinstance(setup, dict):
            return _error("playtest.run", "plan.setup must be an object")
        request_plan["setup"] = {**setup, "map": main_scene}
    if output_dir:
        recording = request_plan.get("recording") or {}
        if not isinstance(recording, dict):
            return _error("playtest.run", "plan.recording must be an object")
        request_plan["recording"] = {**recording, "out": output_dir}

    if build_path:
        opts["build_path"] = build_path

    return client.playtest.run(
        request_plan,
        dry_run=dry_run,
        timeout=timeout,
        engine_options=opts or None,
    )


def playtest_logs(
    project: Project,
    handle: str,
    level: Literal["all", "info", "warning", "error"] = "all",
    limit: int = 200,
    timeout: float = 30,
) -> dict[str, Any]:
    """Read structured runtime/playtest logs for a running or stopped handle."""
    try:
        client = _get_client(project)
    except (OSError, ValueError, TypeError) as exc:
        return _error("playtest.logs", str(exc))
    return client.playtest.logs(handle, level=level, timeout=timeout, engine_options={"limit": limit})


def main() -> None:
    try:
        from mcp.server.fastmcp import FastMCP
    except ModuleNotFoundError as exc:
        if exc.name != "mcp":
            raise
        raise SystemExit("Install the MCP SDK: python -m pip install -r engine_adapters/requirements.txt") from exc

    mcp = FastMCP("GameFactory Engines", instructions=ENGINE_INSTRUCTIONS)
    for operation in (
        create_project,
        project_info,
        validate_project,
        import_asset,
        bind_asset,
        list_assets,
        build_game,
        run_game,
        playtest,
        playtest_logs,
    ):
        mcp.tool(structured_output=True)(operation)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
