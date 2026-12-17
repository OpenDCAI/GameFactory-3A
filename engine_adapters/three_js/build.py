"""Check or bundle a Three.js project with Vite."""

import re
from pathlib import Path

from ..common import shared


def build_game(path: str, mode: str = "check", timeout: float = 900, *, destination: Path | None = None,
               vite_mode: str = "") -> dict:
    """Use the project's build script, isolating check output from existing exports."""

    if mode not in {"check", "build"}:
        raise ValueError("Use mode=check or mode=build")
    root = shared.project_root(path, "package.json")
    if not (root / "node_modules").is_dir():
        raise ValueError("node_modules is missing; run create_project with install_dependencies")
    manager = shared.package_manager(root)
    evidence = shared.evidence_dir(root, "build")
    checking = mode == "check"
    dist = evidence / "dist" if checking else destination or root / "dist"
    command = [manager, "run", "build"]
    if checking or destination is not None or vite_mode:
        if manager == "npm":
            command.append("--")
        if checking or destination is not None:
            command.extend(["--outDir", str(dist)])
        if vite_mode:
            command.extend(["--mode", vite_mode])
    result = shared.execute(command, cwd=root, log=evidence / f"{mode}.log", timeout=timeout)
    response = {**result, "mode": mode, "artifacts": [], "dist": None if checking else str(dist)}
    if not result["ok"]:
        # Vite reports source locations from esbuild and Rollup in different formats.
        locations = []
        for line in result["output"].splitlines():
            match = re.match(r"^(.+?):(\d+):(\d+):\s*ERROR:\s*(.*)$", line.strip())
            if match is None:
                match = re.match(r"^(.+?) \((\d+):(\d+)\):\s*(.*)$", line.strip())
            if match:
                file, row, column, message = match.groups()
                locations.append({"message": message, "file": str(root / file), "line": int(row), "column": int(column)})
        return {**response, "diagnostics": locations or result["diagnostics"],
                "error": "Vite build failed; see diagnostics and build log"}
    index = dist / "index.html"
    if not index.is_file():
        return {**response, "ok": False, "error": f"Vite build did not produce {index}"}
    if not checking:
        response["artifacts"] = [{"type": "three_bundle", "path": str(index), "state": "ready"}]
    return response
