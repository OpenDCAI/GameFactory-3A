"""Drive the Playwright recorder to capture a take with real input.

The recorder advances a fixed clock and injects real keyboard/pointer events, so
``executed_actions`` is what actually happened. ``requested_actions`` is kept
separate and never filled from the plan.
"""

import json
from pathlib import Path

from ...common import shared
from ...common.playtest import evaluate, state_confirmed

RECORDER = Path(__file__).with_name("record.mjs")


def _playwright_root(root: Path, configured: str = "") -> Path:
    candidates = [configured] if configured else []
    candidates.append(str(root))
    for candidate in candidates:
        if candidate and (Path(candidate) / "node_modules" / "playwright").is_dir():
            return Path(candidate).expanduser().resolve()
    raise ValueError(
        "playwright is not installed; run `npm install playwright && npx playwright install chromium` "
        f"in {configured or root}"
    )


def _browser(configured: str = "") -> str:
    """Resolve an explicit Chromium binary, or "" to let Playwright choose.

    A machine may have several browser builds cached; an explicit path is how a
    caller pins the one that actually exists instead of guessing.
    """

    import os

    for value in (configured, os.environ.get("A3GAME_PLAYWRIGHT_BROWSER", "")):
        if value and Path(value).is_file():
            return value
    return ""


def _node() -> Path:
    node = shared.executable(("node",), "A3GAME_NODE")
    if node is None:
        raise ValueError("node was not found on PATH")
    return node


def _codec() -> str:
    import os

    return os.environ.get("A3GAME_PLAYTEST_CODEC", "libx264")


def playtest(path: str, scenario: dict | None = None, output_dir: str = "",
             main_scene: str = "", duration: float = 12, fps: int = 20,
             width: int = 640, height: int = 360, timeout: float = 900,
             dry_run: bool = False, url: str = "", playwright_root: str = "",
             browser_executable: str = "", preview: bool = False, hold: str | list | None = None,
             warmup: float | None = None, look: str = "", browsers_path: str = "",
             library_path: str = "", ffmpeg: str = "") -> dict:
    """Record one take. ``main_scene`` is unused; Three.js serves a URL."""

    root = shared.project_root(path, "package.json")
    if not RECORDER.is_file():
        raise ValueError(f"Recorder script is missing: {RECORDER}")
    evidence = shared.evidence_dir(root, "playtest", output_dir)
    target_url = url or f"http://127.0.0.1:5173/"
    arguments = [str(_node()), str(RECORDER), "--url", target_url,
                 "--output-dir", str(evidence), "--duration", str(float(duration)),
                 "--fps", str(int(fps)), "--width", str(int(width)), "--height", str(int(height))]
    actions = (scenario or {}).get("actions")
    plan_path = None
    if actions is not None:
        plan_path = evidence / "_action_plan.json"
        plan_path.write_text(json.dumps({"actions": actions}, indent=2), encoding="utf-8")
        arguments.extend(["--action-plan", str(plan_path)])
    initial = (scenario or {}).get("initial_state") or {}
    initial_path = None
    if initial:
        initial_path = evidence / "_initial_state.json"
        initial_path.write_text(json.dumps(initial, indent=2), encoding="utf-8")
        arguments.extend(["--initial-state", str(initial_path)])
    assertions = (scenario or {}).get("assertions") or []
    if preview:
        arguments.append("--preview")
    for flag, value in (("--look", look or (scenario or {}).get("look")),
                        ("--warmup", warmup if warmup is not None else (scenario or {}).get("warmup")),
                        ("--hold", hold or (scenario or {}).get("hold") or (scenario or {}).get("sustained"))):
        if value is not None and value != "":
            if flag == "--look" and value is False:
                value = "off"
            arguments.extend([flag, ",".join(value) if isinstance(value, list) else str(value)])
    browser = _browser(browser_executable)
    if browser:
        arguments.extend(["--browser-executable", browser])

    if dry_run:
        return {"ok": True, "mode": "dry_run", "dry_run": True, "output_dir": str(evidence),
                "command": arguments, "artifacts": [], "diagnostics": [],
                "playtest_result": "inconclusive"}

    resolved = _playwright_root(root, playwright_root)
    arguments.extend(["--playwright-root", str(resolved)])
    environment = {"A3GAME_PLAYTEST_CODEC": _codec()}
    if browsers_path:
        environment["PLAYWRIGHT_BROWSERS_PATH"] = browsers_path
    if library_path:
        import os

        environment["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, [library_path, os.environ.get("LD_LIBRARY_PATH")]))
    if ffmpeg:
        environment["A3GAME_PLAYTEST_FFMPEG"] = ffmpeg
    result = shared.execute(arguments, cwd=root, log=evidence / "recorder.log",
                             timeout=timeout, env=environment)
    final = _last_json(result["output"])
    take = Path(str(final.get("output_dir") or evidence)).resolve()
    if take.parent != evidence.resolve():
        take = evidence
    # The child creates a dedicated take. A forced exit can happen before it
    # emits the final summary, so recover that take's partial evidence as well.
    if take == evidence and not final:
        takes = [item for item in evidence.iterdir()
                 if item.is_dir() and not item.is_symlink() and (item / "frames").is_dir()]
        if len(takes) == 1:
            take = takes[0]
    report_path = take / "report.json"
    try:
        if take == evidence or report_path.is_symlink():
            raise ValueError("No unique recorder take")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            report = {}
    except (OSError, ValueError):
        report = {}
    # Only accept evidence from this invocation's fresh take, never a previous report.
    verified = (result["ok"] and not result.get("timed_out")
                and final.get("report") == str(report_path)
                and report.get("output_dir") == str(take)
                and final.get("status") == report.get("status")
                and final.get("source_hash") == report.get("source_hash")
                and not any(report.get(k) for k in ("page_errors", "console_errors", "crash", "partial_plan")))
    artifacts = [{"type": "playtest_report", "path": str(report_path)}] if report else []
    for key, label in (("video", "playtest_video"), ("poster", "playtest_poster")):
        if preview and key == "video":
            continue
        file = Path(report[key]) if isinstance(report.get(key), str) else None
        if file and file.is_file() and file.resolve().parent == take:
            artifacts.append({"type": label, "path": str(file)})
        else:
            verified = False
    frames = take / "frames"
    if frames.is_dir() and any(frames.iterdir()):
        artifacts.append({"type": "playtest_frames", "path": str(frames)})
    state = report.get("game_state") or {}
    applied = report.get("initial_state_applied") or {}
    initial_observed = report.get("initial_observed_state") or {}
    initial_confirmed = (state_confirmed(initial, applied) and
                         state_confirmed(initial, {"applied": True, "state": initial_observed}))
    gate_reason = report.get("input_gate_reason")
    input_trace = report.get("input_trace")
    count = max(1, int(duration * fps + 0.5))
    video = report.get("video_metadata")
    complete = (verified and not preview and report.get("status") == "completed"
                and report.get("frames") == report.get("target_frames") == count
                and report.get("recorded_seconds") == count / fps
                and isinstance(video, dict) and video.get("frames") == count
                and video.get("fps") == fps and video.get("width") == width and video.get("height") == height)
    preview_complete = preview and verified and report.get("status") == "preview_completed"
    if complete:
        verdict, rows = evaluate(state, assertions, initial, applied if initial_confirmed else {},
                                 inputs=input_trace if isinstance(input_trace, list) else None)
    elif preview_complete:
        verdict, rows = "inconclusive", []
    else:
        rejected = report.get("status") == "setup_rejected" or report.get("rejection")
        verdict, rows = ("rejected" if rejected else "execution_error"), []
    details = {"playtest_result": verdict, "assertions": rows,
               "initial_state_requested": initial, "initial_state_applied": applied,
               "initial_state_confirmed": initial_confirmed, "initial_observed_state": initial_observed,
               "input_gate_reason": gate_reason, "execution_status": report.get("status"), "observed_state": state,
               "executed_actions": report.get("executed_actions", []), "actual_inputs": report.get("input_trace", []),
               "requested_actions": actions}
    if report:
        report.update(details)
        temp_report = report_path.with_suffix(".tmp")
        temp_report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        temp_report.replace(report_path)
    return {**details, "ok": complete or preview_complete, "mode": "record", "output_dir": str(take),
            "report": report or None, "report_path": str(report_path) if report else None,
            "artifacts": artifacts, "diagnostics": result["diagnostics"], "log": result["log"],
            "frames": report.get("frames"), "video": report.get("video"),
            "error": None if complete or preview_complete else (gate_reason or report.get("rejection") or report.get("crash")
                      or result.get("error") or "Incomplete browser recording; see recorder.log")}


def _last_json(output: str) -> dict:
    try:
        data = json.loads(output.rstrip().splitlines()[-1])
    except (IndexError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
