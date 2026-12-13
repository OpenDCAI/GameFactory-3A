"""Resolve the Unreal Engine root and its editor/build entry points.

A UE5 install is large; every operation that needs one reports the exact path it
looked for rather than failing generically.
"""

from contextlib import contextmanager
import os
import platform
import subprocess
import time
from pathlib import Path

from ..common import shared

_EDITOR = {
    "Darwin": Path("Engine/Binaries/Mac/UnrealEditor.app/Contents/MacOS/UnrealEditor"),
    "Windows": Path("Engine/Binaries/Win64/UnrealEditor.exe"),
    "Linux": Path("Engine/Binaries/Linux/UnrealEditor"),
}
_BUILD = {
    "Darwin": Path("Engine/Build/BatchFiles/Mac/Build.sh"),
    "Windows": Path("Engine/Build/BatchFiles/Build.bat"),
    "Linux": Path("Engine/Build/BatchFiles/Linux/Build.sh"),
}
_PLATFORM = {"Darwin": "Mac", "Windows": "Win64", "Linux": "Linux"}


def ue_root(configured: str = "") -> Path | None:
    """Locate the engine root: explicit path, env, then common install roots."""

    candidates: list[str] = []
    if configured:
        candidates.append(configured)
    for name in ("A3GAME_UE_ROOT", "UE_ROOT", "UE5_ROOT"):
        value = os.environ.get(name, "").strip()
        if value:
            candidates.append(value)
    for base in (
        Path("/Users/Shared/Epic Games"),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Epic Games",
    ):
        if base.is_dir():
            candidates.extend(str(child) for child in sorted(base.iterdir(), reverse=True))
    for candidate in candidates:
        root = Path(candidate).expanduser()
        if (root / "Engine").is_dir():
            return root
    return None


def editor(root: Path | None) -> Path | None:
    if root is None:
        return None
    path = root / _EDITOR.get(platform.system(), _EDITOR["Linux"])
    return path if path.is_file() else None


def build_script(root: Path | None) -> Path | None:
    if root is None:
        return None
    path = root / _BUILD.get(platform.system(), _BUILD["Linux"])
    return path if path.is_file() else None


def platform_name() -> str:
    return _PLATFORM.get(platform.system(), "Linux")


def player_executable(path: Path) -> Path:
    if path.suffix.lower() == ".app":
        try:
            path = shared.app_bundle_executable(path)
        except ValueError as exc:
            raise ValueError(f"Invalid packaged UE5 application bundle: {path}") from exc
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f"Packaged UE5 executable not found or not executable: {path}")
    return path


def project_file(root: Path) -> Path | None:
    found = sorted(root.glob("*.uproject"))
    return found[0] if found else None


def project_root(path: str, *, existing: bool = True) -> Path:
    root = Path(path).expanduser().resolve()
    if root.is_file() and root.suffix == ".uproject":
        root = root.parent
    if existing and project_file(root) is None:
        raise ValueError(f"No .uproject was found in {root}")
    return root


def not_verified(operation: str, detail: str = "") -> dict:
    return {"ok": False, "not_verified": True, "operation": operation,
            "error": detail or ("Unreal Engine 5 editor or build tools are unavailable; "
                                "set A3GAME_UE_ROOT. This engine has not been verified natively."),
            "artifacts": [], "diagnostics": []}


def evidence_dir(root: Path, operation: str, output_dir: str = "") -> Path:
    return shared.evidence_dir(root, operation, output_dir)


@contextmanager
def guard_default_engine_ini(root: Path, source: str = "Unreal Editor"):
    """Restore Config/DefaultEngine.ini if Unreal appends AndroidFileServerRuntimeSettings."""
    ini = root / "Config/DefaultEngine.ini"
    before = ini.read_bytes() if ini.is_file() else None
    warnings: list[str] = []
    try:
        yield warnings
    finally:
        if before is not None and ini.is_file():
            after = ini.read_bytes()
            if (
                after != before
                and b"AndroidFileServerRuntimeSettings" in after
                and b"AndroidFileServerRuntimeSettings" not in before
            ):
                ini.write_bytes(before)
                warnings.append(
                    f"Restored Config/DefaultEngine.ini after {source} appended AndroidFileServerRuntimeSettings"
                )


def execute_with_receipt(command: list[str], *, cwd: Path, log: Path, engine_log: Path,
                         report: Path, timeout: float, env: dict | None = None) -> dict:
    if platform.system() != "Darwin":
        return shared.execute(command, cwd=cwd, log=log, timeout=timeout, env=env)
    # Cocoa can outlive Unreal's shutdown. Reap only our child after both receipts.
    deadline = time.monotonic() + timeout
    closed_at = None
    timed_out = reaped = False
    with log.open("wb") as stream, subprocess.Popen(
        command, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT, **shared.spawn_kwargs(),
        env={**os.environ, **(env or {})},
    ) as process:
        try:
            while process.poll() is None:
                now = time.monotonic()
                if closed_at is not None and now - closed_at >= 3:
                    reaped = True
                    shared.terminate(process)
                    break
                if now >= deadline:
                    timed_out = True
                    shared.terminate(process)
                    break
                if closed_at is None and report.is_file() and engine_log.is_file():
                    with engine_log.open("rb") as native_log:
                        native_log.seek(max(0, os.fstat(native_log.fileno()).st_size - 8192))
                        tail = native_log.read()
                    if b"LogExit: Exiting." in tail and b"Log file closed," in tail:
                        closed_at = now
                time.sleep(.2)
        except BaseException:
            shared.terminate(process)
            raise
    error = f"Unreal timed out after {timeout:.0f} seconds" if timed_out else None
    diagnostics = [{"message": error}] if error else []
    if reaped:
        diagnostics.append({"message": "Closed the lingering macOS app after Unreal completed engine shutdown"})
    return {"ok": not timed_out and (process.returncode == 0 or reaped), "exit_code": process.returncode,
            "log": str(log), "error": error, "diagnostics": diagnostics, "reaped_after_engine_shutdown": reaped}
