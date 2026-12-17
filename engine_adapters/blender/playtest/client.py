"""Launch the bpy recorder and return the take's evidence and assertions."""

import json
import math
from pathlib import Path

from ...common import shared
from ...common.playtest import evaluate, state_confirmed
from .. import native


RECORDER = Path(__file__).with_name("record.py")


def playtest(path: str, scenario: dict | None = None, output_dir: str = "",
             main_scene: str = "", duration: float = 12, fps: int = 20,
             width: int = 640, height: int = 360, timeout: float = 1800,
             dry_run: bool = False, url: str = "", blender: str = "", ffmpeg: str = "",
             spec: dict | None = None, samples: int = 8, device: str = "CPU",
             no_render: bool = False) -> dict:
    root = native.project_root(path)
    scenario = {} if scenario is None else scenario
    if not isinstance(scenario, dict):
        raise ValueError("scenario must be an object")
    initial = scenario.get("initial_state", {})
    assertions = scenario.get("assertions", [])
    if not isinstance(initial, dict) or not isinstance(assertions, list):
        raise ValueError("initial_state must be an object and assertions an array")
    if not math.isfinite(duration) or duration <= 0 or min(fps, width, height, samples) <= 0:
        raise ValueError("duration, fps, width, height and samples must be positive")
    game = (root / (main_scene or "game.py")).resolve()
    if not game.is_relative_to(root) or not game.is_file() or game.suffix.lower() != ".py":
        raise ValueError("main_scene must name a Python game entry point in the project")
    evidence = shared.evidence_dir(root, "playtest", output_dir)
    spec_path = evidence / "spec.json"
    settings = {**(spec or {}), "playtest_initial_state": initial}
    if "seed" in scenario:
        settings["seed"] = scenario["seed"]
    spec_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    executable = native.blender(blender)
    arguments = [str(executable or blender or "blender"), "--background", "--python-exit-code", "1",
                 "--python", str(RECORDER), "--", "--game", str(game), "--output-dir", str(evidence),
                 "--spec", str(spec_path), "--fps", str(fps), "--duration", str(duration),
                 "--width", str(width), "--height", str(height), "--samples", str(samples),
                 "--device", device]
    if "actions" in scenario:
        plan_path = evidence / "plan.json"
        plan_path.write_text(json.dumps({"actions": scenario["actions"]}, indent=2), encoding="utf-8")
        arguments.extend(["--action-plan", str(plan_path)])
    if no_render:
        arguments.append("--no-render")
    if ffmpeg:
        arguments.extend(["--ffmpeg", ffmpeg])
    common = {"output_dir": str(evidence), "spec": str(spec_path), "command": arguments,
              "requested_actions": scenario.get("actions"), "initial_state_requested": initial}
    if dry_run:
        return {**common, "ok": True, "mode": "dry_run", "dry_run": True,
                "playtest_result": "inconclusive", "artifacts": [], "diagnostics": []}
    if executable is None:
        return {**common, "ok": False, "not_verified": True, "mode": "record",
                "error": "Blender executable was not found; set A3GAME_BLENDER",
                "playtest_result": "not_verified", "artifacts": [], "diagnostics": []}
    result = shared.execute(arguments, cwd=root, log=evidence / "record.log", timeout=timeout)
    report_path = evidence / "report.json"
    if not report_path.is_file():
        return {**result, **common, "ok": False, "mode": "record",
                "error": "Blender recorder produced no report; see log",
                "playtest_result": "execution_error", "report": None, "artifacts": []}
    report = json.loads(report_path.read_text(encoding="utf-8"))
    complete = result["ok"] and report.get("status") in {"completed", "simulated"}
    state = report.get("game_state") or {}
    applied = report.get("initial_state_applied") or {}
    verdict, rows = evaluate(state, assertions, initial, applied) if complete else ("execution_error", [])
    if complete and any(not row.get("ok") for row in report["executed_actions"]):
        verdict = "inconclusive"
    details = {"playtest_result": verdict, "assertions": rows, "observed_state": state,
               "initial_state_applied": applied, "initial_state_confirmed": state_confirmed(initial, applied),
               "actual_inputs": report.get("input_trace", []), "executed_actions": report["executed_actions"]}
    report.update(details, requested_actions=scenario.get("actions"), initial_state_requested=initial)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    artifacts = [{"type": "playtest_report", "path": str(report_path)}]
    for artifact, label in ((evidence / "frames", "playtest_frames"),
                            (evidence / "video.mp4", "playtest_video"),
                            (evidence / "session.blend", "playtest_scene")):
        if artifact.is_file() or artifact.is_dir() and any(artifact.iterdir()):
            artifacts.append({"type": label, "path": str(artifact)})
    return {**result, **common, **details, "ok": complete, "mode": "record",
            "report": report, "report_path": str(report_path), "artifacts": artifacts,
            "frames": report.get("frames"), "video": report.get("video"),
            "error": None if complete else report.get("crash") or "Blender did not complete the take"}
