"""Check or build a Unity player with the real editor in batchmode."""

import json
import os
import platform
import signal
import subprocess
import time
from pathlib import Path
from xml.etree import ElementTree

from ..common import shared
from . import native
from .editor_sources import temporary_editor_sources


_PLAYER_SUFFIXES = {"StandaloneOSX": ".app", "StandaloneWindows64": ".exe",
                    "StandaloneWindows": ".exe", "StandaloneLinux64": ".x86_64"}


def _host_target() -> str:
    return {"Darwin": "StandaloneOSX", "Windows": "StandaloneWindows64"}.get(
        platform.system(), "StandaloneLinux64")


def build_target(requested: str | None) -> str:
    if requested in (None, ""):
        return _host_target()
    if not isinstance(requested, str):
        raise ValueError("platform must be a string")
    return {
        "mac": "StandaloneOSX",
        "macos": "StandaloneOSX",
        "win64": "StandaloneWindows64",
        "windows": "StandaloneWindows64",
        "linux": "StandaloneLinux64",
        "webgl": "WebGL",
        "web": "WebGL",
    }.get(requested.lower(), requested)


def _destination(root: Path, target: str, output: str) -> Path:
    if target == "WebGL":
        if not output:
            return root / "Builds" / "WebGL"
        return root / Path(output).expanduser()
    suffix = _PLAYER_SUFFIXES.get(target, "")
    default_name = "Game" + suffix
    if not output:
        return root / "Builds" / default_name
    path = root / Path(output).expanduser()
    is_app = suffix == ".app" and path.suffix.lower() == suffix
    if suffix and path.is_dir() and not is_app:
        return path / default_name
    if suffix in {".app", ".exe"} and path.suffix.lower() != suffix:
        return path.with_name(path.name + suffix)
    return path


def resolve_player_path(root: Path, build_path: str | Path, target: str | None = None) -> Path:
    """Resolve a standalone player, allowing a containing directory or omitted suffix."""
    candidate = (root / Path(build_path).expanduser()).resolve()
    if candidate.is_file() or (candidate.is_dir() and candidate.suffix.lower() == ".app"):
        return candidate
    suffixes = {_PLAYER_SUFFIXES[target]} if target else set(_PLAYER_SUFFIXES.values())
    if candidate.is_dir():
        players = [path for path in candidate.iterdir() if _is_player(path, suffixes)]
    elif candidate.suffix.lower() not in _PLAYER_SUFFIXES.values():
        siblings = [candidate.with_name(candidate.name + suffix) for suffix in suffixes]
        players = [path for path in siblings if _is_player(path, suffixes)]
    else:
        players = []
    if len(players) == 1:
        return players[0].resolve()
    if len(players) > 1:
        raise ValueError(f"Build output matches multiple Unity players; pass the exact path: {candidate}")
    return candidate


def _is_player(path: Path, suffixes: set[str]) -> bool:
    suffix = path.suffix.lower()
    if suffix == ".app":
        return suffix in suffixes and path.is_dir()
    if not path.is_file() or (suffix == ".exe" and path.name.lower().startswith("unitycrashhandler")):
        return False
    return suffix in suffixes or (
        ".x86_64" in suffixes and suffix not in _PLAYER_SUFFIXES.values()
        and path.with_name(path.name + "_Data").is_dir()
    )


def build_game(path: str, mode: str = "check", preset: str = "", output: str = "",
               timeout: float = 1800, *, maps: list[str] | None = None,
               development: bool = False) -> dict:
    """``check`` compiles through the editor; ``build`` produces a player.

    Both call the same bridge method the editor uses. Without a licensed editor
    the result is ``not_verified`` with the reason, not a fake success.
    """

    root = native.project_root(path)
    editor = native.editor()
    if editor is None:
        return native.not_verified("build_game") | {"mode": mode}

    evidence = shared.evidence_dir(root, "build")
    log = evidence / "build.log"
    target = build_target(preset)
    arguments = [str(editor), "-batchmode", "-nographics", "-quit",
                 "-projectPath", str(root), "-logFile", str(log)]
    if mode == "check":
        arguments += ["-executeMethod", "A3GameBridge.Check"]
    elif mode == "build":
        destination = _destination(root, target, output)
        arguments += ["-executeMethod", "A3GameBridge.Build",
                      "-a3gameTarget", target, "-a3gameOutput", str(destination)]
        if maps:
            arguments += ["-a3gameMaps", json.dumps({"scenes": maps})]
        if development:
            arguments += ["-a3gameDevelopment", "1"]
    else:
        raise ValueError("Use mode=check or mode=build")

    with temporary_editor_sources(root):
        result = native.execute(arguments, cwd=root, log=log, timeout=timeout)
    payload = _last_result(result["output"])
    if not result["ok"] or not payload.get("ok"):
        return {**result, "ok": False, "mode": mode, "artifacts": [],
                "error": payload.get("error") or "Unity build failed; see log",
                "result": payload}
    artifacts = []
    if mode == "build" and target == "WebGL":
        webgl_dir = (root / Path(payload.get("output") or destination).expanduser()).resolve()
        if not (webgl_dir / "index.html").is_file():
            return {
                **result,
                "ok": False,
                "mode": mode,
                "artifacts": [],
                "error": f"Unity WebGL build reported success but index.html was not found under {webgl_dir}",
                "result": payload,
            }
        payload["output"] = str(webgl_dir)
        artifacts.append({"type": "unity_webgl", "path": str(webgl_dir), "state": "ready"})
    elif mode == "build" and target in _PLAYER_SUFFIXES:
        try:
            player = resolve_player_path(root, payload.get("output") or destination, target)
            exists = player.is_dir() if player.suffix.lower() == ".app" else player.is_file()
            if not exists:
                raise ValueError(f"Unity build reported success but no standalone player was found at {player}")
        except ValueError as exc:
            return {**result, "ok": False, "mode": mode, "artifacts": [], "error": str(exc), "result": payload}
        payload["output"] = str(player)
        artifacts.append({"type": "unity_player", "path": payload["output"], "state": "ready"})
    elif mode == "build" and payload.get("output"):
        artifacts.append({"type": "unity_player", "path": payload["output"], "state": "ready"})
    return {**result, "ok": True, "mode": mode, "artifacts": artifacts, "result": payload}


def _last_result(output: str) -> dict:
    import json

    for line in reversed((output or "").splitlines()):
        if line.startswith("A3GAME_RESULT "):
            try:
                data = json.loads(line[len("A3GAME_RESULT "):])
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return {}


_EDITMODE_EXIT_GRACE = 10


def _read_editmode_report(report: Path) -> dict:
    result = ElementTree.parse(report).getroot()
    status = result.get("result")
    if result.tag != "test-run" or not status or not result.get("end-time"):
        raise ValueError("expected a completed NUnit test-run")
    counts = {key: int(result.attrib[key]) for key in ("total", "passed", "failed", "inconclusive", "skipped")}
    if min(counts.values()) < 0 or counts["total"] != sum(
        counts[key] for key in ("passed", "failed", "inconclusive", "skipped")
    ):
        raise ValueError("inconsistent NUnit test counts")
    return counts | {"test_result": status}


def automation_tests(root: Path, test_filter: str, timeout: float) -> dict:
    editor = native.editor()
    if editor is None:
        return native.not_verified("build.compile")
    evidence = shared.evidence_dir(root, "editmode-tests")
    log, report = evidence / "editor.log", evidence / "results.xml"
    process_log = evidence / "process.log"
    command = [str(editor), "-batchmode", "-nographics", "-runTests", "-projectPath", str(root),
               "-logFile", str(log), "-testResults", str(report), "-testPlatform", "EditMode"]
    if test_filter:
        command.extend(["-testFilter", test_filter])

    deadline = time.monotonic() + timeout
    report_at = None
    timed_out = terminated = False
    with process_log.open("wb") as stream, subprocess.Popen(
        command, cwd=root, stdout=stream, stderr=subprocess.STDOUT, **shared.spawn_kwargs()
    ) as process:
        try:
            while process.poll() is None:
                now = time.monotonic()
                if now >= deadline:
                    timed_out = True
                    shared.terminate(process)
                    break
                if report_at is None:
                    try:
                        _read_editmode_report(report)
                    except (OSError, ElementTree.ParseError, ValueError, KeyError):
                        pass
                    else:
                        report_at = time.monotonic()
                if report_at is not None and now - report_at >= _EDITMODE_EXIT_GRACE:
                    if process.poll() is None:
                        terminated = True
                        shared.terminate(process)
                    break
                time.sleep(min(0.2, deadline - now))
        except BaseException:
            shared.terminate(process)
            raise

    artifacts = [{"type": "automation_process_log", "path": str(process_log)}]
    if report.is_file():
        artifacts.append({"type": "unity_test_report", "path": str(report)})
    output = "\n".join(path.read_text(encoding="utf-8", errors="replace")
                       for path in (log, process_log) if path.is_file())
    diagnostics = [{"message": line.strip()} for line in output.splitlines()
                   if "error" in line.lower() and line.strip()][-25:]
    if terminated:
        diagnostics.append({
            "severity": "warning",
            "message": "Unity Editor stayed open after writing the NUnit report and was terminated",
        })
    process_result = {"pid": process.pid, "exit_code": process.returncode, "log": str(log),
                      "timed_out": timed_out, "terminated_after_report": terminated,
                      "artifacts": artifacts, "diagnostics": diagnostics}
    timeout_error = "Unity EditMode runner exceeded its time budget" if timed_out else None
    if timed_out:
        diagnostics.append({"code": "TIMEOUT", "message": timeout_error})
    try:
        result = _read_editmode_report(report)
    except (OSError, ElementTree.ParseError, ValueError, KeyError) as exc:
        error = timeout_error or f"Unity did not write a complete NUnit report: {exc}"
        return process_result | {"ok": False, "error": error}

    # Keep unexpected exits (for example a crash during shutdown) visible even
    # when a complete passing report was already written.
    cleanup_codes = {1, -1} if os.name == "nt" else {-signal.SIGTERM, -signal.SIGKILL}
    if timed_out:
        error = timeout_error
    elif result["total"] == 0:
        error = "Unity EditMode ran zero tests; check the test filter"
    elif (result["passed"] == 0 or result["failed"] or result["inconclusive"]
          or result["test_result"] not in {"Passed", "Success"}):
        error = "Unity EditMode tests did not pass; see the NUnit report"
    elif process.returncode != 0 and not (terminated and process.returncode in cleanup_codes):
        error = f"NUnit tests passed, but the Unity Editor exited with code {process.returncode}"
    else:
        error = None
    return process_result | result | {"ok": error is None, "error": error}
