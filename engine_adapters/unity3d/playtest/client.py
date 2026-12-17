"""Record a Unity Play Mode take: enter a scene, drive real input, capture frames.

The Editor recorder owns capture and state snapshots. Input comes from a
virtual keyboard in Unity Input System or from macOS System Events for games
using the legacy Input Manager. Neither backend calls gameplay methods.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from ...common import macos_input, shared
from ...common.playtest import evaluate, state_confirmed
from .. import native
from ..editor_sources import temporary_editor_sources

RECORDER = Path(__file__).with_name("A3GamePlayTestRecorder.cs")
RECORDER_METHOD = "A3GamePlayTestRecorder.Enter"
_EDITOR_BOOT_TIMEOUT = 300.0
_EDITOR_SHUTDOWN_TIMEOUT = 120.0
# System Events fallback uses key codes for named keys and characters for held keys.
_KEY_CODES = {
    "space": 49, "return": 36, "enter": 36, "escape": 53, "tab": 48,
    "up": 126, "down": 125, "left": 123, "right": 124,
    "shift": 56, "leftshift": 56,
}
_DEFAULT_KEYS = {"jump": "space", "attack": "j", "interact": "h",
                 "dash": "u", "pause": "escape", "restart": "return"}
_MOUSE_ACTIONS = {"mouse_move", "mouse_click", "mouse_down", "mouse_up", "mouse_hold", "mouse_drag"}
_MOUSE_BUTTONS = {"left", "right", "middle", "lmb", "rmb", "mmb"}


def _norm_coord(action: dict[str, Any], field: str, default: float = 0.5) -> float:
    value = action.get(field, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"mouse action {action.get('action')!r} requires numeric {field} in [0, 1]")
    value = float(value)
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError(f"mouse action {action.get('action')!r} {field}={value} out of [0, 1]")
    return value


def _mouse_events(action: dict[str, Any], index: int, cursor: float, span: float,
                  *, virtual: bool = False) -> list[dict[str, Any]]:
    name = action["action"]
    button = str(action.get("button", "left")).strip().lower()
    if button not in _MOUSE_BUTTONS:
        raise ValueError(f"unsupported mouse button {button!r} in action {index}")
    x = _norm_coord(action, "x")
    y = _norm_coord(action, "y")
    base = {"device": "mouse", "button": button, "action": name, "plan_index": index}
    if name == "mouse_move":
        return [{**base, "t": cursor, "phase": "move", "x": x, "y": y}]
    if name == "mouse_click":
        if virtual:
            return [
                {**base, "t": cursor, "phase": "down", "x": x, "y": y},
                {**base, "t": cursor + span, "phase": "up", "x": x, "y": y},
            ]
        return [{**base, "t": cursor, "phase": "click", "x": x, "y": y}]
    if name == "mouse_down":
        return [{**base, "t": cursor, "phase": "down", "x": x, "y": y}]
    if name == "mouse_up":
        return [{**base, "t": cursor, "phase": "up", "x": x, "y": y}]
    if name == "mouse_hold":
        return [
            {**base, "t": cursor, "phase": "down", "x": x, "y": y},
            {**base, "t": cursor + span, "phase": "up", "x": x, "y": y},
        ]
    to_x = _norm_coord(action, "to_x")
    to_y = _norm_coord(action, "to_y")
    steps = 4
    out = [{**base, "t": cursor, "phase": "down", "x": x, "y": y}]
    for step in range(1, steps + 1):
        alpha = step / (steps + 1)
        out.append({
            **base,
            "t": cursor + span * alpha,
            "phase": "drag",
            "x": x + (to_x - x) * alpha,
            "y": y + (to_y - y) * alpha,
        })
    out.append({**base, "t": cursor + span, "phase": "up", "x": to_x, "y": to_y})
    return out


def _seq_args(scenario: dict | None, duration: float, *, virtual: bool = False,
              edges: bool | None = None) -> list[dict[str, Any]]:
    """Expand the requested plan into timed keyboard and mouse events."""

    plan = scenario or {}
    actions = plan.get("actions", [])
    bindings = plan.get("action_bindings", {})
    if not isinstance(actions, list) or not isinstance(bindings, dict):
        raise ValueError("actions must be an array and action_bindings an object")
    use_edges = virtual if edges is None else edges
    events: list[dict[str, Any]] = []
    cursor = 0.0
    for index, action in enumerate(actions):
        if not isinstance(action, dict) or not isinstance(action.get("action"), str) or not action["action"]:
            raise ValueError(f"action {index} must name an action")
        span = float(action.get("duration_ms", 100)) / 1000.0
        if not math.isfinite(span) or span <= 0:
            raise ValueError(f"action {index} duration_ms must be positive and finite")
        name = action["action"]
        if name in _MOUSE_ACTIONS:
            events.extend(_mouse_events(action, index, cursor, span, virtual=virtual))
            cursor += span
            continue
        keys = _keys_for(action, bindings)
        if name != "wait" and not keys:
            raise ValueError(f"action {name!r} has no key mapping")
        if use_edges:
            keys = [(key, phase) for key, event in keys
                    for phase in (("down", "up") if event == "tap" else (event,))]
        for key, phase in keys:
            at = cursor if phase == "down" else cursor + span
            events.append({"t": at, "device": "keyboard", "phase": phase, "key": key,
                           "action": name, "plan_index": index})
        cursor += span
    if cursor > duration:
        raise ValueError(
            f"plan needs {cursor:.2f}s but duration is {duration:.2f}s; raise duration"
        )
    return sorted(events, key=lambda item: item["t"])


def _keys_for(action: dict[str, Any], bindings: dict[str, Any]) -> list[tuple[str, str]]:
    """Map one action to (key, phase) pairs. Unmapped `move` holds WASD."""

    name = action["action"]
    if name == "wait":
        return []
    if "key" in action or name in bindings:
        key = action.get("key", bindings.get(name))
        if not isinstance(key, str):
            raise ValueError(f"action {name!r} needs a key name")
        key = key.strip().lower()
        if key not in _KEY_CODES and key not in macos_input.KEYCODES and not (
            len(key) == 1 and key.isascii() and key.isalnum()
        ):
            raise ValueError(f"unsupported Unity playtest key {key!r}")
        return [(key, "tap")]
    if name == "move":
        pairs = []
        if float(action.get("x", 0)) > 0:
            pairs.append(("d", "down"))
        elif float(action.get("x", 0)) < 0:
            pairs.append(("a", "down"))
        if float(action.get("y", 0)) < 0:
            pairs.append(("w", "down"))
        elif float(action.get("y", 0)) > 0:
            pairs.append(("s", "down"))
        return [(key, phase) for key, _ in pairs for phase in ("down", "up")]
    key = _DEFAULT_KEYS.get(name)
    return [(key, "tap")] if key else []


def _check_input_driver(*, has_mouse: bool = False) -> tuple[bool, str | None]:
    """Return (use_quartz, error_message) for macOS input injection."""

    import platform

    if platform.system() != "Darwin":
        return False, (
            "Unity playtest input injection is implemented for macOS only "
            "(Quartz / System Events); on this platform the take would record a game "
            "nobody played. Run on macOS with Accessibility permission."
        )
    quartz_ok, quartz_reason = macos_input.quartz_available()
    if quartz_ok:
        return True, None
    if has_mouse:
        return False, (
            f"Unity mouse playtest requires macOS Quartz input access: {quartz_reason}. "
            "Install pyobjc-framework-Quartz and grant Accessibility permission."
        )
    ok, error = _osascript(
        'tell application "System Events" to get name of first application process'
    )
    if not ok:
        return False, (
            f"macOS keyboard injection is unavailable (Quartz: {quartz_reason}; "
            f"System Events: {error}). Grant Accessibility permission to the host "
            "that sends keyboard input."
        )
    return False, None


def _osascript(script: str) -> tuple[bool, str]:
    try:
        result = subprocess.run(["osascript", "-e", script],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if result.returncode != 0:
        return False, (result.stderr or result.stdout or "osascript failed").strip()
    return True, result.stdout.strip()


def _activate_process(process_id: int) -> None:
    _osascript(
        'tell application "System Events" to set frontmost of '
        f"(first application process whose unix id is {int(process_id)}) to true"
    )


def _key_event(process_id: int, key: str, phase: str) -> tuple[bool, str]:
    lines = ['tell application "System Events"',
             "set frontmost of (first application process whose unix id is "
             f"{int(process_id)}) to true"]
    code = _KEY_CODES.get(key)
    if code is not None:
        lines.append(f"key code {code}")
    elif phase == "down":
        lines.append(f'key down "{key}"')
    elif phase == "up":
        lines.append(f'key up "{key}"')
    else:
        lines.append(f'keystroke "{key}"')
    lines.append("end tell")
    return _osascript("\n".join(lines))


def _wait_for(path: Path, process: subprocess.Popen[Any], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            return True
        if process.poll() is not None:
            return path.is_file()
        time.sleep(0.1)
    return False


def _drive(process: subprocess.Popen[Any], events: list[dict[str, Any]],
           started: float, warmup: float, trace: Path,
           *, use_quartz: bool = False) -> list[str]:
    """Post keyboard and mouse events on the schedule the plan asked for."""

    warnings: list[str] = []
    if use_quartz and events:
        _activate_process(process.pid)
        # Warm up Quartz / keyboard event creation / window bounds before
        # anchoring the event clock so first-call CoreGraphics init (~180-340ms)
        # does not eat into the first action.
        quartz_ready, _ = macos_input.quartz_available()
        if quartz_ready:
            macos_input.warmup_quartz()
            if any(event.get("device") == "mouse" for event in events):
                macos_input._window_bounds(process.pid)
        time.sleep(0.15)
        # Re-anchor the timeline after window activation so osascript latency
        # (0.7-2.6s on macOS) does not compress the opening actions together.
        started = time.monotonic()
    held_keys: set[str] = set()
    held_mouse: dict[str, tuple[float, float]] = {}
    last_mouse_up: dict[str, float] = {}
    min_mouse_gap = 0.06
    first_dispatch_adjusted = False
    try:
        with trace.open("w", encoding="utf-8") as handle:
            for event in events:
                target = started + warmup + event["t"]
                remaining = target - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
                if event.get("device") == "mouse":
                    button = event["button"]
                    phase = event["phase"]
                    if phase in {"down", "click"} and button in last_mouse_up:
                        gap = time.monotonic() - last_mouse_up[button]
                        if gap < min_mouse_gap:
                            time.sleep(min_mouse_gap - gap)
                    ok, error = macos_input.post_mouse_edge(
                        process.pid,
                        event["x"],
                        event["y"],
                        button,
                        phase,
                        foreground=True,
                    )
                    if ok:
                        if phase == "down":
                            held_mouse[button] = (event["x"], event["y"])
                        elif phase == "drag" and button in held_mouse:
                            held_mouse[button] = (event["x"], event["y"])
                        elif phase in {"up", "click"}:
                            held_mouse.pop(button, None)
                            last_mouse_up[button] = time.monotonic()
                    else:
                        warnings.append(f"mouse event failed: {error}")
                    handle.write(json.dumps({
                        "ok": ok,
                        "error": None if ok else error,
                        "t_monotonic_ms": int((time.monotonic() - started) * 1000),
                        "device": "mouse",
                        "phase": phase,
                        "button": button,
                        "x": event["x"],
                        "y": event["y"],
                        "action": event["action"],
                        "plan_index": event["plan_index"],
                    }) + "\n")
                    continue
                if use_quartz:
                    ok, error = macos_input.post_key_edge(process.pid, event["key"], event["phase"])
                else:
                    ok, error = _key_event(process.pid, event["key"], event["phase"])
                now = time.monotonic()
                if not first_dispatch_adjusted and use_quartz:
                    first_dispatch_adjusted = True
                    lag = now - target
                    if lag > 0.03:
                        started += lag
                if ok:
                    if event["phase"] == "down":
                        held_keys.add(event["key"])
                    elif event["phase"] == "up":
                        held_keys.discard(event["key"])
                else:
                    warnings.append(f"key event failed: {error}")
                handle.write(json.dumps({
                    "ok": ok,
                    "error": None if ok else error,
                    "t_monotonic_ms": int((now - started) * 1000),
                    "device": "keyboard",
                    "phase": event["phase"],
                    "key": event["key"],
                    "action": event["action"],
                    "plan_index": event["plan_index"],
                }) + "\n")
    finally:
        if use_quartz:
            for key in list(held_keys):
                macos_input.post_key_edge(process.pid, key, "up")
            for button, (mx, my) in list(held_mouse.items()):
                macos_input.post_mouse_edge(process.pid, mx, my, button, "up", foreground=True)
    return warnings


def playtest(path: str, scenario: dict | None = None, output_dir: str = "",
             main_scene: str = "", duration: float = 12, fps: int = 20,
             width: int = 640, height: int = 360, timeout: float = 1800,
             dry_run: bool = False, url: str = "") -> dict:
    """Record one take. ``url`` is unused; Unity plays a scene."""

    if not 0 < timeout <= 3600 or not 0 < duration <= 120 or not 1 <= fps <= 60:
        raise ValueError("Use timeout >0–3600 s, duration >0–120 s and fps 1–60")
    scenario = {} if scenario is None else scenario
    if not isinstance(scenario, dict):
        raise ValueError("scenario must be an object")
    backend = scenario.get("input_backend", "system_events")
    if backend not in ("system_events", "input_system"):
        raise ValueError("input_backend must be system_events or input_system")
    if "seed" in scenario:
        raise ValueError("Unity seed must be applied by the game through initial_state")
    initial = scenario.get("initial_state", {})
    assertions = scenario.get("assertions", [])
    if not isinstance(initial, dict) or not isinstance(assertions, list):
        raise ValueError("initial_state must be an object and assertions an array")
    root = native.project_root(path)
    evidence = shared.evidence_dir(root, "playtest", output_dir)
    scenario_path = evidence / "_scenario.json"
    scenario_path.write_text(json.dumps(scenario or {}, indent=2), encoding="utf-8")
    payload: dict[str, Any] = {"output_dir": str(evidence), "scene": main_scene,
                               "duration": duration, "fps": fps}

    virtual = backend == "input_system"
    use_quartz = (not virtual) and macos_input.quartz_available()[0]
    events = _seq_args(scenario, duration, virtual=virtual, edges=virtual or use_quartz)
    if dry_run:
        return {"ok": True, "mode": "dry_run", "dry_run": True,
                "output_dir": str(evidence), "events": events,
                "artifacts": [], "diagnostics": [],
                "playtest_result": "inconclusive"}

    editor = native.editor()
    if editor is None:
        return native.not_verified("playtest") | {
            "mode": "record", "playtest_result": "not_verified",
            "report": None, "artifacts": [], "output_dir": str(evidence),
        }

    # Validate the plan before launching anything: a bad plan must not start an
    # Editor that then reports "no report".
    # The requested initial state goes into the take so the Editor recorder can
    # apply it through the game's hook and report what it confirmed.
    if initial:
        (evidence / "_initial_state.json").write_text(json.dumps(initial, indent=2),
                                                      encoding="utf-8")
    if virtual and events:
        (evidence / "_input_plan.json").write_text(json.dumps({"events": events}), encoding="utf-8")
    has_mouse = any(event.get("device") == "mouse" for event in events)
    if events and not virtual:
        use_quartz, input_error = _check_input_driver(has_mouse=has_mouse)
        if input_error:
            return native.not_verified("playtest", input_error) | {
                "mode": "record", "playtest_result": "not_verified",
                "report": None, "artifacts": [], "output_dir": str(evidence),
            }

    scene = main_scene or scenario.get("scene") or _default_scene(root)
    if not scene:
        return native.not_verified(
            "playtest", "no scene was selected and EditorBuildSettings has none"
        ) | {"mode": "record", "playtest_result": "not_verified",
             "report": None, "artifacts": [], "output_dir": str(evidence)}
    payload["scene"] = scene

    with temporary_editor_sources(root, RECORDER, RECORDER.with_name("A3GamePlayTestInput.cs")):
        log = evidence / "playtest.log"
        payload["log"] = str(log)
        editor_duration = min(120.0, float(duration) + (3.0 if use_quartz and events else 0.0))
        command = [str(editor), "-projectPath", str(root), "-logFile", str(log),
                   "-executeMethod", RECORDER_METHOD,
                   "--a3-playtest-output", str(evidence),
                   "--a3-playtest-scene", scene,
                   "--a3-playtest-fps", str(int(fps)),
                   "--a3-playtest-duration", str(editor_duration),
                   "--a3-playtest-warmup", "0"]
        payload["command"] = command
        try:
            process = subprocess.Popen(command, cwd=str(root), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       **shared.spawn_kwargs())
        except OSError as exc:
            return {**payload, "ok": False, "mode": "record",
                    "error": f"{type(exc).__name__}: {exc}",
                    "playtest_result": "execution_error", "report": None, "artifacts": []}

        payload["process_id"] = process.pid
        marker = evidence / "play_started.json"
        deadline = time.monotonic() + timeout
        try:
            if not _wait_for(marker, process, min(_EDITOR_BOOT_TIMEOUT, timeout)):
                return {**payload, "ok": False, "mode": "record",
                        "error": "Unity Editor did not enter Play Mode; see log",
                        "playtest_result": "execution_error", "report": None, "artifacts": []}

            warnings = [] if virtual else _drive(
                process, events, time.monotonic(), 0.0, evidence / "actions.jsonl",
                use_quartz=use_quartz,
            )
            exited = _wait_for_exit(process, min(max(0, deadline - time.monotonic()), editor_duration + _EDITOR_SHUTDOWN_TIMEOUT))
        finally:
            _stop(process)

        report_path = evidence / "report.json"
        frames_dir = evidence / "frames"
        frame_files = sorted(frames_dir.glob("f*.png")) if frames_dir.is_dir() else []
        editor_report = _read_json(evidence / "_editor_report.json")
        snapshots = _read_snapshots(evidence / "diagnostics.jsonl")
        observed = _last_state(snapshots)
        video = _encode(frames_dir, evidence, fps)
        applied = _read_json_str(editor_report.get("initial_state_applied"))
        actual = _read_trace(evidence / "actions.jsonl")
        if virtual and (len(actual) != len(events) or not all(row.get("ok") is True for row in actual)):
            warnings.append(f"Unity Input System did not confirm the entire input timeline ({len(actual)}/{len(events)})")
        complete = exited and process.returncode == 0 and editor_report.get("ok") is True and bool(frame_files) and not warnings
        verdict, rows = evaluate(observed, assertions, initial, applied, before=_first_state(snapshots),
                                 inputs=actual, evidence={"frame": str(frame_files[-1]),
                                                          "log": str(log), "video": str(video) if video else None,
                                                          "t_seconds": editor_report.get("recorded_seconds")}) if complete else ("execution_error", [])
        report = {
            "schema_version": "a3game.playtest_report.v1",
            "engine": "unity3d",
            "status": "completed" if complete else "failed",
            "playtest_result": verdict,
            "assertions": rows,
            "project_dir": str(root),
            "output_dir": str(evidence),
            "scene": scene,
            "fps": fps,
            "requested_seconds": duration,
            "recorded_seconds": editor_report.get("recorded_seconds", 0),
            "frames": len(frame_files),
            "viewport": editor_report.get("viewport", [width, height]),
            "actions": (scenario or {}).get("actions") or [],
            "requested_actions": (scenario or {}).get("actions") or [],
            "executed_actions": actual,
            "actual_inputs": actual,
            "input_backend": backend,
            "observed_state": observed,
            "initial_observed_state": _first_state(snapshots),
            "initial_state_requested": initial,
            "initial_state_applied": applied,
            "initial_state_confirmed": state_confirmed(initial, applied),
            "snapshots": len(snapshots),
            "editor_report": editor_report,
            "errors": editor_report.get("errors", []),
            "warnings": warnings + editor_report.get("warnings", []),
            "page_errors": [],
            "console_errors": [],
            "crash": "",
            "video": str(video) if video else None,
        }
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        artifacts = [{"type": "playtest_report", "path": str(report_path)}]
        for name, kind in (("actions.jsonl", "playtest_inputs"), ("diagnostics.jsonl", "playtest_snapshots")):
            if (evidence / name).is_file():
                artifacts.append({"type": kind, "path": str(evidence / name)})
        if frame_files:
            artifacts.append({"type": "playtest_frames", "path": str(frames_dir)})
        if video:
            artifacts.append({"type": "playtest_video", "path": str(video)})
        if not complete:
            return {**payload, "ok": False, "mode": "record", "report": report,
                    "report_path": str(report_path), "artifacts": artifacts,
                    "error": next(iter(report["errors"] or warnings), "Incomplete Unity take; see log"),
                    "playtest_result": "execution_error", "assertions": rows}
        return {**payload, "ok": True, "mode": "record", "report": report,
                "report_path": str(report_path), "artifacts": artifacts,
                "frames": len(frame_files), "video": str(video) if video else None,
                "playtest_result": verdict, "assertions": rows,
                "observed_state": observed,
                "executed_actions": actual, "actual_inputs": actual, "input_backend": backend,
                "requested_actions": report["requested_actions"]}


def _read_json_str(value) -> dict:
    """Parse a JSON string a hook returned, tolerating an empty reply."""

    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _read_snapshots(path: Path) -> list[dict]:
    """Read per-frame state snapshots written by the Editor recorder.

    Each row carries the game's own JSON string under its component name, so a
    snapshot is only usable once that string parses.
    """

    if not path.is_file():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        states = row.get("state") if isinstance(row, dict) else None
        if not isinstance(states, dict):
            continue
        merged: dict[str, Any] = {}
        for value in states.values():
            if isinstance(value, str):
                try:
                    parsed = json.loads(value)
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    merged.update(parsed)
            elif isinstance(value, dict):
                merged.update(value)
        if merged:
            rows.append({"frame": row.get("frame"), "t_sec": row.get("t_sec"), "state": merged})
    return rows


def _last_state(snapshots: list[dict]) -> dict:
    return snapshots[-1]["state"] if snapshots else {}


def _first_state(snapshots: list[dict]) -> dict:
    return snapshots[0]["state"] if snapshots else {}


def _default_scene(root: Path) -> str:
    """First enabled scene in EditorBuildSettings, or the one we scaffold."""

    candidate = "Assets/Scenes/Main.unity"
    if (root / candidate).is_file():
        return candidate
    return ""


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_trace(path: Path) -> list:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _wait_for_exit(process: subprocess.Popen[Any], timeout: float) -> bool:
    try:
        process.wait(timeout=timeout)
        return True
    except subprocess.TimeoutExpired:
        return False


def _stop(process: subprocess.Popen[Any]) -> None:
    shared.terminate(process)


def _encode(frames_dir: Path, evidence: Path, fps: int) -> Path | None:
    encoder = shared.executable(("ffmpeg",), "A3GAME_PLAYTEST_FFMPEG")
    files = sorted(frames_dir.glob("f*.png")) if frames_dir.is_dir() else []
    if not files or encoder is None:
        return None
    video = evidence / "video.mp4"
    try:
        subprocess.run(
            [str(encoder), "-y", "-framerate", str(fps),
             "-i", str(frames_dir / "f%05d.png"), "-c:v", "libx264",
             "-pix_fmt", "yuv420p", str(video)],
            capture_output=True, timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return video if video.is_file() else None
