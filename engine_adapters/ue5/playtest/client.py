"""Launch one standalone UE game viewport and collect native playtest evidence."""

import json
import math
import platform
import plistlib
import re
import shutil
import subprocess
import tempfile
from contextlib import nullcontext
from pathlib import Path

from ...common import shared
from ...common.playtest import evaluate, state_confirmed
from .. import native
from ..build import build_game

_PLUGIN = "A3GamePlaytest"
_PLUGIN_SOURCE = Path(__file__).resolve().parents[1] / "plugin" / _PLUGIN
_MAP = re.compile(r"/Game/(?:[\w-]+/)*([\w-]+)(?:\.([\w-]+))?\Z")
_MOUSE_ACTIONS = {"mouse_move", "mouse_click", "mouse_down", "mouse_up", "mouse_hold", "mouse_drag"}
_MOUSE_BUTTONS = {"left", "right", "middle", "lmb", "rmb", "mmb"}


def install_recorder(root: Path) -> dict:
    """Install and enable the tool-side recorder without replacing project files."""
    folder = root / "Plugins" / _PLUGIN
    descriptor = native.project_file(root)
    if descriptor is None:
        return {"status": "conflict", "path": str(folder),
                "error": "Cannot enable the playtest plugin without a .uproject"}
    try:
        project_data = json.loads(descriptor.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"status": "conflict", "path": str(folder), "error": f"Invalid .uproject: {exc}"}
    if not isinstance(project_data, dict):
        return {"status": "conflict", "path": str(folder), "error": "Expected a .uproject object"}

    plugins = project_data.setdefault("Plugins", [])
    if not isinstance(plugins, list):
        return {"status": "conflict", "path": str(folder), "error": ".uproject Plugins must be an array"}

    installed_now = False
    if folder.exists():
        if not (folder / f"{_PLUGIN}.uplugin").is_file():
            return {"status": "conflict", "path": str(folder)}
    else:
        shutil.copytree(_PLUGIN_SOURCE, folder)
        installed_now = True

    entry = next((item for item in plugins if isinstance(item, dict) and item.get("Name") == _PLUGIN), None)
    changed = False
    if entry is None:
        plugins.append({"Name": _PLUGIN, "Enabled": True})
        changed = True
    elif entry.get("Enabled") is not True:
        entry["Enabled"] = True
        changed = True
    if changed:
        descriptor.write_text(json.dumps(project_data, indent=2) + "\n", encoding="utf-8")

    return {"status": "installed" if installed_now else "already_present", "path": str(folder),
            "enabled": True, "descriptor_updated": changed}


def _norm_coord(row: dict, field: str, index: int, default: float = 0.5) -> float:
    value = row.get(field, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Action {index} requires numeric {field} in [0, 1]")
    value = float(value)
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError(f"Action {index} {field}={value} out of [0, 1]")
    return value


def _expected_events(actions: list[dict]) -> int:
    total = 0
    for action in actions:
        kind = action.get("kind", "key")
        if kind == "wait" or (kind == "key" and not action.get("key")):
            continue
        if kind in {"key", "mouse_click", "mouse_hold"}:
            total += 2
        elif kind in {"mouse_move", "mouse_down", "mouse_up"}:
            total += 1
        elif kind == "mouse_drag":
            total += max(2, int(action["release"]) - int(action["start"]) + 1)
    return total


def _plan(scenario: dict, duration: float, fps: int) -> tuple[list[dict], int]:
    raw = scenario.get("actions", [])
    bindings = scenario.get("action_bindings", {})
    if not isinstance(raw, list) or not isinstance(bindings, dict):
        raise ValueError("scenario.actions must be an array and action_bindings an object")
    total = max(1, round(duration * fps))
    frame = 0
    actions = []
    for index, row in enumerate(raw):
        if not isinstance(row, dict):
            raise ValueError(f"Action {index} must be an object")
        name = row.get("action", "")
        if not isinstance(name, str):
            raise ValueError(f"Action {index} needs an action name or key")
        milliseconds = row.get("duration_ms", 250)
        if type(milliseconds) not in (float, int) or not math.isfinite(milliseconds) or not 0 < milliseconds <= duration * 1000:
            raise ValueError(f"Action {index} duration_ms must be positive and fit within the take")
        if name in _MOUSE_ACTIONS:
            button = str(row.get("button", "left")).strip().lower()
            if button not in _MOUSE_BUTTONS:
                raise ValueError(f"Action {index} has unsupported mouse button {button!r}")
            x = _norm_coord(row, "x", index)
            y = _norm_coord(row, "y", index)
            to_x = _norm_coord(row, "to_x", index, x) if name == "mouse_drag" else x
            to_y = _norm_coord(row, "to_y", index, y) if name == "mouse_drag" else y
            min_frames = 3 if name == "mouse_drag" else (2 if name in {"mouse_click", "mouse_hold"} else 1)
            frames = max(min_frames, round(milliseconds * fps / 1000))
            end = frame + frames
            if end > total:
                raise ValueError(f"Action {index} exceeds the take duration at {fps} fps")
            actions.append({
                "kind": name, "key": "", "x": x, "y": y, "to_x": to_x, "to_y": to_y,
                "button": button, "start": frame, "release": end - 1,
            })
            frame = end
            continue
        key = row.get("key", bindings.get(name, ""))
        if name == "wait":
            if row.get("key"):
                raise ValueError(f"Wait action {index} cannot send a key")
            key = ""
        elif not isinstance(key, str) or not key.strip():
            raise ValueError(f"Action {index} ({name!r}) needs a UE key or a declared action_bindings entry")
        frames = max(2 if key else 1, round(milliseconds * fps / 1000))
        end = frame + frames
        if end > total:
            raise ValueError(f"Action {index} exceeds the take duration at {fps} fps")
        actions.append({"kind": "wait" if name == "wait" else "key", "key": key, "start": frame, "release": end - 1})
        frame = end
    return actions, total


def _mac_sandbox_tmp(executable: Path) -> Path | None:
    """Use the signed app’s container for this take without changing its entitlements."""
    if platform.system() != "Darwin":
        return None
    bundle = next((parent for parent in executable.parents if parent.suffix.lower() == ".app"), None)
    if bundle is None:
        return None
    signed = subprocess.run(["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", str(bundle)],
                            capture_output=True, check=False, timeout=10)
    if not signed.stdout or not plistlib.loads(signed.stdout).get("com.apple.security.app-sandbox"):
        return None
    info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
    identifier = info.get("CFBundleIdentifier", "")
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*", identifier):
        raise ValueError(f"Invalid CFBundleIdentifier for sandboxed UE5 app: {bundle}")
    directory = Path.home() / "Library/Containers" / identifier / "Data/tmp"
    if not directory.is_dir():
        raise ValueError("Launch the packaged app once with run_game(mode='player') and stop it before playtest. "
                         f"macOS must create the app's sandbox container first: {directory}")
    return directory


def playtest(path: str, scenario: dict | None = None, output_dir: str = "",
             main_scene: str = "", duration: float = 12, fps: int = 20,
             width: int = 640, height: int = 360, timeout: float = 1800,
             dry_run: bool = False, url: str = "", build_path: str = "") -> dict:
    root = native.project_root(path)
    scenario = scenario if scenario is not None else {}
    if not isinstance(scenario, dict):
        raise ValueError("scenario must be an object")
    initial = scenario.get("initial_state", {})
    assertions = scenario.get("assertions", [])
    if not isinstance(initial, dict) or not isinstance(assertions, list):
        raise ValueError("initial_state must be an object and assertions an array")
    if "seed" in scenario:
        raise ValueError("UE5 seed must be applied by the game through initial_state")
    if not 0 < duration <= 120 or not 1 <= fps <= 60 or not 64 <= width <= 3840 or not 64 <= height <= 2160:
        raise ValueError("Use duration >0–120 s, fps 1–60, width 64–3840 and height 64–2160")
    if not 0 < timeout <= 3600:
        raise ValueError("timeout must be greater than zero and at most 3600 seconds")
    if main_scene:
        match = _MAP.fullmatch(main_scene)
        if not match or match[2] and match[1] != match[2]:
            raise ValueError("main_scene must be a project map such as /Game/Maps/Main")
        main_scene = main_scene.split(".", 1)[0]
        if not build_path and not (root / "Content" / (main_scene.removeprefix("/Game/") + ".umap")).is_file():
            raise ValueError(f"Project map not found: {main_scene}")
    try:
        actions, total = _plan(scenario, duration, fps)
    except ValueError as exc:
        return {"ok": False, "playtest_result": "rejected", "error": str(exc), "artifacts": []}
    evidence = native.evidence_dir(root, "playtest", output_dir)
    request = evidence / "request.json"
    request.write_text(json.dumps({"fps": fps, "target_frames": total, "initial_state": initial,
                                   "actions": actions, "scenario": scenario}, indent=2), encoding="utf-8")
    common = {"output_dir": str(evidence), "request_path": str(request), "artifacts": []}
    if dry_run:
        return common | {"ok": True, "mode": "dry_run", "dry_run": True, "playtest_result": "inconclusive"}
    sandbox_tmp = None
    if build_path:
        executable = (root / Path(build_path).expanduser()).resolve()
        executable = native.player_executable(executable)
        launcher = [str(executable)]
        try:
            sandbox_tmp = _mac_sandbox_tmp(executable)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return common | {"ok": False, "playtest_result": "execution_error", "error": str(exc)}
    else:
        editor = native.editor(native.ue_root())
        if editor is None:
            return common | native.not_verified(
                "playtest", "Set A3GAME_UE_ROOT to an Unreal Editor installation.") | {
                    "playtest_result": "not_verified"}
        plugin = install_recorder(root)
        if plugin["status"] == "conflict":
            return common | native.not_verified("playtest", plugin.get("error") or
                "Could not install Plugins/A3GamePlaytest without replacing project files.") | {
                    "playtest_result": "not_verified"}
        compiled = build_game(path, mode="build", timeout=timeout)
        if not compiled.get("ok"):
            return common | {**compiled, "playtest_result": "not_verified",
                             "error": compiled.get("error") or "Could not incrementally compile the playtest plugin."}
        launcher = [str(editor), str(native.project_file(root)), "-game"]
    frames = evidence / "frames"
    engine_log = evidence / "unreal.log"
    try:
        workspace = (tempfile.TemporaryDirectory(prefix="a3-playtest-", dir=sandbox_tmp)
                     if sandbox_tmp else nullcontext(evidence))
        with workspace as temporary:
            take = Path(temporary)
            (take / "frames").mkdir()
            if sandbox_tmp:
                shutil.copyfile(request, take / request.name)
            command = [*launcher, *([main_scene] if main_scene else []),
                       "-unattended", "-nosplash", "-windowed", "-NoVSync", "-NoScreenMessages",
                       f"-ResX={width}", f"-ResY={height}", f"-AbsLog={take / engine_log.name}",
                       f"-A3PlaytestRequest={take / request.name}"]
            process_log = evidence / "process.log"
            ini_guard = native.guard_default_engine_ini(root, "Unreal Editor") if not build_path else nullcontext([])
            with ini_guard:
                process = (native.execute_with_receipt(command, cwd=root, log=process_log, timeout=timeout,
                                                       engine_log=take / engine_log.name, report=take / "_engine_report.json")
                           if not build_path
                           else shared.execute(command, cwd=root, log=process_log, timeout=timeout))
            if sandbox_tmp:
                # Preserve evidence from incomplete recordings as well.
                shutil.copytree(take / "frames", frames)
                for name in ("_engine_report.json", "actions.jsonl", engine_log.name):
                    if (take / name).is_file():
                        shutil.copyfile(take / name, evidence / name)
    except OSError as exc:
        return common | {"ok": False, "playtest_result": "execution_error", "error": str(exc)}
    engine_report = evidence / "_engine_report.json"
    try:
        observed = json.loads(engine_report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        observed = {}
    status = observed.get("status")
    frame_files = sorted(frames.glob("f*.png"))
    recorded = len(frame_files)
    trace = evidence / "actions.jsonl"
    executed = observed.get("executed_actions", [])
    if not executed and trace.is_file():
        for line in trace.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                executed.append(json.loads(line))
            except ValueError:
                continue  # A process killed during a write can leave an incomplete last line.
    complete = (process["ok"] and status == "completed" and recorded == total + 1
                and len(executed) == _expected_events(actions))
    applied = observed.get("initial_state_applied", {})
    state = observed.get("observed_state", {})
    if not complete:
        verdict = "rejected" if status == "rejected" else "execution_error"
    error = None if complete else (observed.get("error") or process.get("error")
                                   or "Incomplete Unreal take. Check unreal.log and build the recorder plugin with build_game.")
    # A failed gameplay assertion still produces a complete recording.
    video = None
    ffmpeg = shared.executable(("ffmpeg",), "A3GAME_PLAYTEST_FFMPEG", "FFMPEG")
    if recorded and ffmpeg:
        candidate = evidence / "video.mp4"
        encoded = shared.execute([str(ffmpeg), "-n", "-loglevel", "error", "-framerate", str(fps),
                                   "-i", str(frames / "f%06d.png"), "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                                   "-c:v", "libx264", "-pix_fmt", "yuv420p", str(candidate)],
                                  cwd=root, log=evidence / "encode.log", timeout=120)
        if encoded["ok"] and candidate.is_file() and candidate.stat().st_size > 0:
            video = str(candidate)
    if complete:
        verdict, rows = evaluate(state, assertions, initial, applied,
                                 before=observed.get("initial_observed_state"), inputs=executed,
                                 evidence={"frame": str(frame_files[-1]), "log": str(engine_log),
                                           "video": video, "t_seconds": total / fps})
    else:
        rows = []
    report = {
        **observed, "status": "completed" if complete else "failed", "error": error,
        "schema_version": "a3game.playtest_report.v1", "engine": "ue5", "scene": main_scene,
        "output_dir": str(evidence), "fps": fps, "frames": recorded, "video": video,
        "playtest_result": verdict, "assertions": rows, "observed_state": state,
        "initial_state_requested": initial, "initial_state_applied": applied,
        "initial_state_confirmed": state_confirmed(initial, applied),
        "requested_actions": scenario.get("actions", []), "executed_actions": executed,
    }
    report_path = evidence / "report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    artifacts = [{"type": "playtest_report", "path": str(report_path)}]
    if trace.is_file():
        artifacts.append({"type": "playtest_inputs", "path": str(trace)})
    if recorded:
        artifacts.append({"type": "playtest_frames", "path": str(frames)})
    if video:
        artifacts.append({"type": "playtest_video", "path": video})
    return common | report | {"ok": complete, "mode": "record", "report": report,
                              "report_path": str(report_path), "artifacts": artifacts,
                              "log": str(engine_log if engine_log.exists() else process["log"]),
                              "exit_code": process["exit_code"],
                              "reaped_after_engine_shutdown": process.get("reaped_after_engine_shutdown", False),
                              "diagnostics": process["diagnostics"]}
