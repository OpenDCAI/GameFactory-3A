"""Run one rendered Godot take and evaluate assertions against observed state."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from ...common.playtest import evaluate, state_confirmed
from ..native import evidence_dir, execute, project_path, resource_path

_RECORDER = Path(__file__).with_name("recorder.gd")
_KEY_ACTIONS = {"move", "look", "jump", "attack", "interact", "dash", "pause", "restart"}
_ACTIONS = _KEY_ACTIONS | {"wait", "key", "mouse_move", "mouse_button", "combine"}


def _evaluate(assertions, state, checkpoints, usable, before, executed):
    rows = []
    steps = {row["plan_index"]: row["observed_state"] for row in checkpoints}
    keys = [{"key": row["input"], "phase": "down" if row["pressed"] else "up", "step": row["plan_index"]}
            for row in executed if row.get("device") == "keyboard"]
    for assertion in assertions:
        step = assertion.get('step')
        if not usable or (step is not None and step not in steps):
            rows.append({**assertion, "status": "inconclusive", "ok": None,
                         "reason": "Missing usable runtime evidence"})
            continue
        trace = keys if step is None else [row for row in keys if row['step'] == step]
        _, (row,) = evaluate(steps.get(step, state), [assertion], {}, {}, before=before, inputs=trace)
        rows.append({**assertion, **row, 'ok': {'passed': True, 'failed': False}.get(row['status'])})
    return rows


def _number(value) -> bool:
    return type(value) in (int, float) and abs(value) <= 2 ** 53


def _validate_action(row: dict, duration: float, *, child: bool = False):
    if not isinstance(row, dict) or not isinstance(row.get("action"), str) or row["action"] not in _ACTIONS:
        raise ValueError(f"Invalid playtest action. Supported actions: {sorted(_ACTIONS)}")
    name = row["action"]
    if child and (name in {"wait", "combine"} or set(row) & {"duration_ms", "capture"}):
        raise ValueError("combine inputs are individual inputs without duration_ms or capture")
    if not child:
        ms = row.get("duration_ms", 100)
        if not _number(ms) or not 0 < ms <= duration * 1000 or type(row.get("capture", False)) is not bool:
            raise ValueError("Action duration_ms must be positive and fit the take; capture must be boolean")
    if name == "combine":
        inputs = row.get("inputs")
        if not isinstance(inputs, list) or not 2 <= len(inputs) <= 16:
            raise ValueError("combine requires 2–16 inputs sharing one duration")
        for item in inputs:
            _validate_action(item, duration, child=True)
    elif name == "key" and (not isinstance(row.get("key"), str) or not row["key"].strip()):
        raise ValueError("key requires a Godot key name such as Space or W")
    elif name == "mouse_move":
        fields = set(row) & {"x", "y", "dx", "dy"}
        if fields not in ({"x", "y"}, {"dx", "dy"}) or not all(_number(row[field]) for field in fields):
            raise ValueError("mouse_move requires either absolute x/y or relative dx/dy")
    elif name == "mouse_button" and row.get("button") not in ("left", "right", "middle"):
        raise ValueError("mouse_button requires left, right or middle")
    elif name in _KEY_ACTIONS and any(not _number(row.get(key, 0)) for key in ("x", "y", "yaw")):
        raise ValueError("Keyboard action coordinates must be finite numbers")


def _save_environment(storage: Path) -> dict[str, str]:
    variable = ("APPDATA" if sys.platform == "win32" else "HOME" if sys.platform == "darwin" else "XDG_DATA_HOME")
    return {**os.environ, variable: str(storage)}


def playtest(path: str, scenario: dict | None = None, output_dir: str = "", main_scene: str = "",
             duration: float = 12, fps: int = 20, width: int = 640, height: int = 360,
             timeout: float = 120, dry_run: bool = False) -> dict:
    root = project_path(path)
    scenario = scenario or {}
    scene = main_scene or scenario.get("scene", "")
    if scene and not resource_path(root, scene).is_file():
        raise ValueError(f"Playtest scene is missing: {scene}")
    actions = scenario.get("actions", [])
    initial = scenario.get("initial_state", {})
    assertions = scenario.get("assertions", [])
    seed = scenario.get("seed")
    if not 1 <= fps <= 60 or not 1 / fps <= duration <= 600 or not 64 <= width <= 4096 or not 64 <= height <= 4096:
        raise ValueError("Use 1–60 fps, 64–4096 pixels per axis and a duration of at least one frame and at most 600s")
    if not isinstance(initial, dict) or (seed is not None and (type(seed) is not int or abs(seed) >= 2 ** 53)):
        raise ValueError("initial_state must be an object and seed must be an integer representable in Godot JSON")
    if not isinstance(actions, list):
        raise ValueError("Playtest actions must be an array")
    for row in actions:
        _validate_action(row, duration)
    if sum(row.get("duration_ms", 100) for row in actions) > duration * 1000:
        raise ValueError("Requested actions exceed the recording duration")
    if not isinstance(assertions, list) or any(not isinstance(row, dict) or not (
        row.get("op") == "equals" and isinstance(row.get("path"), str) and row["path"] and "value" in row
        or row.get("op") == "event_occurred" and isinstance(row.get("event"), str) and row["event"]
        and isinstance(row.get("path", "events"), str)
        or row.get('op') in ('delta', 'compare') and isinstance(row.get('path'), str) and row['path']
        and _number(row.get('value')) and row.get('comparison') in ('eq', 'gt', 'gte', 'lt', 'lte')
        or row.get('op') == 'input_sent' and isinstance(row.get('key'), str) and row['key']
        and row.get('phase') in ('down', 'up')) for row in assertions):
        raise ValueError('Invalid Godot assertion: use equals, event_occurred, delta, compare or input_sent (down/up)')
    for row in assertions:
        if "step" in row and (type(row["step"]) is not int or not 0 <= row["step"] < len(actions)
                              or not actions[row["step"]].get("capture")):
            raise ValueError("Assertion step must refer to a zero-based action with capture=true")
    evidence = evidence_dir(root, "playtest", output_dir)
    request = evidence / "scenario.json"
    report = evidence / "report.json"
    frames = evidence / "frames"
    trace = evidence / "actions.jsonl"
    storage = evidence / "user-data"
    request.write_text(json.dumps({**scenario, "actions": actions, "assertions": assertions,
                                   "scene": scene, "duration": duration, "fps": fps,
                                   "width": width, "height": height}, indent=2, allow_nan=False), encoding="utf-8")
    native = {"ok": False}
    observed = {}
    image_count = 0
    video = None
    if not dry_run:
        frames.mkdir()
        storage.mkdir()
        if any(row.get("capture") for row in actions):
            (evidence / "checkpoints").mkdir()
        native = execute(root, ["--fixed-fps", "60", "--resolution", f"{width}x{height}",
                                "--script", str(_RECORDER), "--", str(request), str(evidence), scene, str(storage)],
                         evidence / "godot.log", timeout, env=_save_environment(storage))
        if report.is_file():
            report.rename(evidence / "recorder.json")
            observed = json.loads((evidence / "recorder.json").read_text(encoding="utf-8"))
        image_count = len(list(frames.glob("f*.png")))
        ffmpeg = shutil.which("ffmpeg")
        if image_count and ffmpeg:
            candidate = evidence / "playtest.mp4"
            with (evidence / "encode.log").open("wb") as log:
                try:
                    encoding = subprocess.run([ffmpeg, "-nostdin", "-framerate", str(fps), "-i", str(frames / "f%05d.png"),
                                               "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                                               "-pix_fmt", "yuv420p", str(candidate)], stdout=log,
                                              stderr=subprocess.STDOUT, timeout=timeout)
                    if encoding.returncode == 0 and candidate.is_file():
                        video = str(candidate)
                except subprocess.TimeoutExpired:
                    pass
            if not video:
                candidate.unlink(missing_ok=True)
    confirmation = observed.get("initial_state", {})
    state = observed.get("observed_state", {})
    executed = observed.get("executed_actions", [])
    checkpoints = observed.get("checkpoints", [])
    used_inputs = {(entry["plan_index"], entry.get("input_index", 0)) for entry in executed
                   if entry.get("pressed") is True or entry.get("device") == "mouse_motion"}
    all_inputs = all(row["action"] == "wait" or all((index, member) in used_inputs
                     for member in range(len(row["inputs"]) if row["action"] == "combine" else 1))
                     for index, row in enumerate(actions))
    captured = {row["plan_index"] for row in checkpoints if Path(row["frame"]).is_file()}
    all_checkpoints = all(not row.get("capture") or index in captured for index, row in enumerate(actions))
    initial_observed = observed.get("initial_observed_state", {})
    initial_confirmed = (state_confirmed(initial, confirmation) and
                         state_confirmed(initial, {"applied": True, "state": initial_observed}))
    setup_rejected = observed.get("status") == "setup_rejected"
    engine_ok = bool(native["ok"] and observed.get("status") == "completed" and trace.is_file())
    rows = _evaluate(assertions, state, checkpoints, engine_ok and initial_confirmed and all_inputs and all_checkpoints,
                     initial_observed, executed)
    outcome = "rejected" if setup_rejected else "inconclusive"
    if any(row["status"] == "failed" for row in rows):
        outcome = "failed"
    elif rows and all(row["status"] == "passed" for row in rows):
        outcome = "passed"
    result = {"ok": dry_run or engine_ok, "dry_run": dry_run, "engine_ran": "log" in native,
              "execution_status": ("dry_run" if dry_run else "completed" if engine_ok
                                   else "setup_rejected" if setup_rejected else "failed"),
              "playtest_result": outcome, "scene": scene or observed.get("scene"), "seed_requested": seed,
              "initial_state_requested": initial, "initial_state_applied": confirmation,
              "initial_state_confirmed": initial_confirmed, "initial_observed_state": initial_observed,
              "input_gate_reason": observed.get("input_gate_reason"),
              "observed_state": state, "requested_actions": actions, "executed_actions": executed,
              "input_evidence": "injected" if executed else "none", "all_inputs_injected": all_inputs,
              "checkpoints": checkpoints, "all_checkpoints_captured": all_checkpoints,
              "user_data_dir": observed.get("user_data_dir"),
              "recording": {"frame_count": image_count, "frames": str(frames) if image_count else None, "video": video},
              "assertions": rows, "native": native, "errors": observed.get("errors", []), "output_dir": str(evidence),
              "evidence": [str(report)] + [str(file) for file in sorted(evidence.iterdir())]}
    report.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
