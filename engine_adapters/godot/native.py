"""Godot process and project paths shared by MCP and CLI operations."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


def project_path(path: str, *, existing: bool = True) -> Path:
    root = Path(path).expanduser().resolve()
    if root.name == "project.godot":
        root = root.parent
    if existing and not (root / "project.godot").is_file():
        raise ValueError(f"project.godot not found in {root}")
    return root


def resource_path(root: Path, resource: str) -> Path:
    if not resource.startswith("res://"):
        raise ValueError(f"Expected a Godot res:// resource: {resource}")
    relative = Path(resource.removeprefix("res://"))
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError(f"Invalid Godot resource path: {resource}")
    path = root / relative
    if not path.resolve().is_relative_to(root):
        raise ValueError(f"Resource is outside the project: {resource}")
    return path


def godot_command(root: Path) -> list[str]:
    names = ("A3GAME_GODOT_EXECUTABLE", "A3GAME_GODOT", "AAAGF_GODOT")
    configured = next((os.environ[key] for key in names if os.environ.get(key)), "")
    executable = shutil.which(os.path.expanduser(configured)) if configured else (
        shutil.which("godot4") or shutil.which("godot")
    )
    if not executable:
        raise ValueError("Godot 4 executable unavailable. Set A3GAME_GODOT_EXECUTABLE.")
    return [str(Path(executable).absolute()), "--path", str(root)]


def evidence_dir(root: Path, operation: str, output_dir: str = "") -> Path:
    base = Path(output_dir).expanduser().resolve() if output_dir else root / ".godot" / "adapter"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{operation}-", dir=base))


_ERROR = re.compile(r"(?m)^\s*(?:SCRIPT ERROR|ERROR):\s*(.+)")
_LOCATION = re.compile(r"((?:res://|[A-Za-z]:[/\\]|/)[^\n]*?\.[\w]+):(\d+)")
# Under `--headless` Godot uses the dummy renderer. Importing a GLB that carries
# an embedded image makes it log `Parameter "t" is null.` from
# texture_storage.h — the import still succeeds (the .scn is written and loads).
# Suppress only that exact dummy-renderer source and nothing else, so a real
# decode/parse error still fails the call. The original line stays in the log.
_DUMMY_TEXTURE_SOURCE = re.compile(
    r"[ \t]+at: texture_2d_get \(servers/rendering/dummy/storage/texture_storage\.h:\d+\)[ \t]*"
)


def execute(root: Path, args: list[str], log: Path, timeout: float = 120,
            *, env: dict[str, str] | None = None) -> dict:
    if not 0 < timeout <= 3600:
        raise ValueError("timeout must be greater than zero and at most 3600 seconds")
    command = godot_command(root) + args
    timed_out = False
    with log.open("wb") as output:
        try:
            result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT,
                                    cwd=root, timeout=timeout, env=env)
            code = result.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            code = None
    text = re.sub(r"\x1b\[[0-9;]*m", "", log.read_text(encoding="utf-8", errors="replace"))
    # Only an import pass gets the dummy-renderer exemption.
    importing = "--headless" in args and "--import" in args
    diagnoses = []
    suppressed = []
    matches = list(_ERROR.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        location = _LOCATION.search(text, match.start(), end)
        message = match[1].strip()
        source = text[match.end():end].split("\n", 2)[1:2]
        if (importing and message == 'Parameter "t" is null.'
                and match[0].lstrip().startswith("ERROR:")
                and source and _DUMMY_TEXTURE_SOURCE.fullmatch(source[0])):
            suppressed.extend([match[0].strip(), source[0].strip()])
            continue
        entry = {"message": message}
        if message.endswith(":") and any(arg.startswith("--export-") for arg in args):
            # Export configuration errors include unprefixed, localized reasons.
            details = []
            for line in text[match.end():end].splitlines()[1:6]:
                if not line.strip() or line.lstrip().startswith("at:"):
                    break
                details.append(line.strip())
            entry["message"] = "\n".join([message, *details])
        if location:
            entry.update(file=location[1], line=int(location[2]))
        diagnoses.append(entry)
    if timed_out:
        diagnoses.append({"message": f"Godot timed out after {timeout} seconds"})
    return {"ok": code == 0 and not diagnoses, "exit_code": code,
            "log": str(log), "diagnostics": diagnoses,
            "suppressed": suppressed}
