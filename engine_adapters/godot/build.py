"""Check with Godot's editor or export using a project-owned preset."""

import os
import tempfile
from pathlib import Path

from .assets.client import inspect_resource
from .native import evidence_dir, execute, project_path


def build_game(path: str, mode: str = "check", preset: str = "", output: str = "",
               timeout: float = 120, *, app_bundle: bool = False) -> dict:
    root = project_path(path)
    evidence = evidence_dir(root, "build")
    if mode == "check":
        result = execute(root, ["--headless", "--import"], evidence / "build.log", timeout)
        check = inspect_resource(root, "", evidence, timeout) if result["ok"] else None
        if check is not None:
            result["ok"] = check["ok"] and check.get("resource", {}).get("instantiable") is True
            result["diagnostics"] += check["diagnostics"]
            if not result["ok"] and not check["diagnostics"]:
                result["diagnostics"].append({"message": check.get("resource", {}).get("error") or "Main scene is not instantiable"})
        return {**result, "mode": mode, "artifacts": [], "scene_check": check}
    if mode not in {"debug", "release"} or not preset or not output:
        raise ValueError("Use mode=check or provide preset and output with mode=debug/release")
    if not (root / "export_presets.cfg").is_file():
        raise ValueError("export_presets.cfg is missing. Configure a Godot export preset first.")
    destination = (root / Path(output).expanduser()).absolute()
    parent = destination.parent.resolve()
    destination = parent / destination.name
    app_bundle = app_bundle or destination.suffix.lower() == '.app'
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"Export destination already exists: {destination}")
    parent.mkdir(parents=True, exist_ok=True)
    imported = execute(root, ["--headless", "--import"], evidence / "import.log", timeout)
    if not imported["ok"]:
        return {**imported, "mode": mode, "artifacts": []}
    with tempfile.TemporaryDirectory(prefix=".godot-export-", dir=parent) as temp:
        staging = Path(temp)
        result = execute(root, ["--headless", f"--export-{mode}", preset, str(staging / destination.name)],
                         evidence / "build.log", timeout)
        files = sorted(staging.iterdir())
        entry = staging / destination.name
        if not result["ok"] or not (entry.is_dir() if app_bundle else entry.is_file()):
            return {**result, "ok": False, "mode": mode, "artifacts": [],
                    "error": "Godot export did not produce the requested file"}
        installed = []
        try:
            for file in files:
                target = parent / file.name
                if app_bundle and file == entry:
                    if target.exists() or target.is_symlink():
                        raise ValueError(f"Export destination already exists: {target}")
                    file.rename(target)
                elif file.is_file():
                    os.link(file, target)
                else:
                    raise ValueError(f"Export produced an unsupported directory: {file.name}")
                installed.append(target)
        except (OSError, ValueError):
            for target in installed:
                if app_bundle and target == destination:
                    target.rename(staging / target.name)
                else:
                    target.unlink()
            raise
    return {**result, "mode": mode, "artifacts": [str(file) for file in installed],
            "output": str(destination)}
