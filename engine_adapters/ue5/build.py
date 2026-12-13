"""Compile a UE5 target or archive a standalone player with AutomationTool."""

import json
import re
from pathlib import Path

from ..common import shared
from . import native


def build_game(path: str, mode: str = "check", preset: str = "", output: str = "",
               timeout: float = 3600, configuration: str = "Development",
               target: str = "", *, maps: list[str] | None = None) -> dict:
    """Check or build the editor target with UBT's incremental compiler.

    UBT compiles code and reports ``: error`` lines with file and line, which the
    diagnostics carry through. Without the engine the result is ``not_verified``.
    """

    root = native.project_root(path)
    uproject = native.project_file(root)
    if uproject is None:
        raise ValueError(f"No .uproject was found in {root}")
    engine_root = native.ue_root()
    if mode == "package":
        return _package(root, uproject, engine_root, output, configuration, target, timeout, maps)
    script = native.build_script(engine_root)
    if engine_root is None or script is None:
        return native.not_verified(
            "build_game",
            "Unreal Build Tool was not found; set A3GAME_UE_ROOT to a UE5 install "
            f"(looked for Engine/Build/BatchFiles/*/Build.sh under "
            f"{engine_root or '<no root>'})",
        ) | {"mode": mode}

    if mode not in {"check", "build"}:
        raise ValueError("Use mode=check or mode=build")
    if not (root / "Source").is_dir():
        return native.not_verified("build_game", "No project C++ targets under Source; Blueprint compilation needs the Unreal Editor") | {"mode": mode}

    resolved_target = target or f"{uproject.stem}Editor"
    command = [str(script), resolved_target, native.platform_name(),
               configuration, f"-Project={uproject}", "-WaitMutex", "-NoHotReload"]
    evidence = native.evidence_dir(root, "build")
    log = evidence / "build.log"
    result = shared.execute(command, cwd=root, log=log, timeout=timeout)
    errors, diagnostics = _diagnostics(result["output"])
    if not result["ok"] or errors:
        return {**result, "ok": False, "mode": mode, "artifacts": [],
                "diagnostics": diagnostics or result["diagnostics"],
                "error": (errors[-1] if errors else "UBT failed; see log")}
    binaries = root / "Binaries" / native.platform_name()
    artifacts = []
    for receipt in sorted(binaries.glob("*.target")):
        try:
            data = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("TargetName") == resolved_target and data.get("Configuration") == configuration:
            artifacts.append({"type": "ue_target_receipt", "path": str(receipt), "state": "ready"})
    if not artifacts and binaries.is_dir():
        artifacts.append({"type": "ue_project_binaries", "path": str(binaries), "state": "ready"})
    return {**result, "ok": True, "mode": mode, "artifacts": artifacts,
            "diagnostics": [], "target": resolved_target, "validation": "ubt"}


def _diagnostics(output: str) -> tuple[list[str], list[dict]]:
    errors = []
    diagnostics = []
    for raw in output.splitlines():
        line = raw.strip()
        # UAT can prefix compiler output with the name of the tool it ran.
        compiler_line = re.sub(r"^(?:UnrealBuildTool|UATHelper: Packaging \([^)]+\)):\s*", "", line)
        location = re.match(r"^(.+?):(\d+)(?::(\d+))?:\s*(?:fatal )?error\b", compiler_line)
        if not location:
            location = re.match(r"^(.+?)\((\d+)(?:,(\d+))?\):\s*(?:fatal )?error\b", compiler_line)
        if not location and not re.search(
            r": (?:fatal )?error(?: |:)|(?:^|\s)ERROR:|\bError: |^Undefined symbols", line
        ):
            continue
        errors.append(line)
        diagnostic = {"message": line}
        if location:
            diagnostic.update(file=location[1], line=int(location[2]))
            if location[3]:
                diagnostic["column"] = int(location[3])
        diagnostics.append(diagnostic)
    return errors, diagnostics


def _package(root: Path, uproject: Path, engine_root: Path | None, output: str,
             configuration: str, target: str, timeout: float, maps: list[str] | None) -> dict:
    platform = native.platform_name()
    script_name = "RunUAT.bat" if platform == "Win64" else "RunUAT.sh"
    script = engine_root / "Engine/Build/BatchFiles" / script_name if engine_root else None
    if not script or not script.is_file():
        return native.not_verified("build_game", "RunUAT was not found; set A3GAME_UE_ROOT") | {"mode": "package"}
    if configuration not in {"Development", "Shipping", "Test", "DebugGame"}:
        raise ValueError("UE5 package configuration must be Development, Shipping, Test or DebugGame")
    evidence = native.evidence_dir(root, "package")
    archive = (root / Path(output).expanduser()).resolve() if output else evidence / "archive"
    if archive == root or root.is_relative_to(archive):
        raise ValueError("UE5 package output must be a separate archive directory")
    if archive.exists() and (not archive.is_dir() or any(archive.iterdir())):
        raise ValueError(f"UE5 package output must be a new or empty directory: {archive}")
    command = [str(script), "BuildCookRun", f"-Project={uproject}", f"-Platform={platform}",
               f"-ClientConfig={configuration}", "-Build", "-Cook", "-Stage", "-Pak", "-Package",
               "-Archive", f"-ArchiveDirectory={archive}", "-Unattended", "-NoP4", "-UTF8Output"]
    if target and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target):
        raise ValueError("UE5 package target must be a UBT target name")
    if target:
        command.append(f"-Target={target}")
    if maps:
        command.append("-map=" + "+".join(maps))
    with native.guard_default_engine_ini(root, "UAT") as warnings:
        result = shared.execute(command, cwd=root, log=evidence / "package.log", timeout=timeout)
    errors, diagnostics = _diagnostics(result["output"])
    response = {**result, "mode": "package", "validation": "uat", "archive": str(archive),
                "diagnostics": diagnostics or result["diagnostics"], "artifacts": [],
                **({"warnings": warnings} if warnings else {})}
    if result["timed_out"]:
        return response | {"error": f"UE5 packaging timed out after {timeout:g} seconds"}
    if not result["ok"]:
        return response | {"error": errors[-1] if errors else "UE5 packaging failed; see log"}
    name = target or uproject.stem
    if platform == "Mac":
        players = [p for p in archive.rglob(f"{name}*.app") if (p / "Contents/Info.plist").is_file()]
    else:
        suffix = ".exe" if platform == "Win64" else ".sh"
        players = [p for p in archive.rglob(f"{name}*{suffix}") if p.is_file()]
    players = sorted(players, key=lambda p: (len(p.parts), p.name != f"{name}{p.suffix}", str(p)))
    for player in players:
        try:
            executable = native.player_executable(player)
        except ValueError:
            continue
        return response | {"build_path": str(player), "executable": str(executable), "diagnostics": [],
                           "artifacts": [{"type": "ue_packaged_player", "path": str(player), "state": "ready"}]}
    return response | {"ok": False, "error": "UAT exited successfully but no packaged player was found"}


def automation_tests(root: Path, test_filter: str, timeout: float) -> dict:
    editor = native.editor(native.ue_root())
    if not editor:
        return native.not_verified("build.compile")
    evidence = native.evidence_dir(root, "automation-tests")
    log, report = evidence / "editor.log", evidence / "index.json"
    command = [str(editor), str(native.project_file(root)), "-unattended", "-nop4", "-nosplash",
               "-nullrhi", "-nosound", "-stdout", f"-AbsLog={log}",
               f"-ExecCmds=Automation RunTests {test_filter}", "-TestExit=Automation Test Queue Empty",
               f"-ReportExportPath={evidence}"]
    with native.guard_default_engine_ini(root, "Unreal Editor") as ini_warnings:
        process = native.execute_with_receipt(command, cwd=root, log=evidence / "process.log",
                                              engine_log=log, report=report, timeout=timeout)
    if ini_warnings:
        process = {**process, "warnings": list(process.get("warnings") or []) + ini_warnings}
    try:
        result = json.loads(report.read_text(encoding="utf-8-sig"))
        cases = result["tests"]
        if not isinstance(cases, list) or not all(isinstance(case, dict) for case in cases):
            raise ValueError("Invalid automation cases")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return process | {"ok": False, "log": str(log), "error": f"Unreal did not write an automation receipt: {exc}"}
    passed = sum(case.get("state") == "Success" for case in cases)
    ok = process["ok"] and passed > 0 and passed == len(cases)
    return process | {"ok": ok, "log": str(log), "passed": passed, "tests": len(cases),
                      "artifacts": [{"type": "ue_automation_report", "path": str(report)}],
                      "error": None if ok else "Unreal automation tests failed or no tests passed; see the report"}
