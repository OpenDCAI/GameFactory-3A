"""Shared process and path helpers for the Node-based and native engine backends.

The Godot backend has its own ``godot/native.py`` because it also parses Godot
diagnostics. Everything here is engine-neutral: resolve an executable, run a
command with its output captured to a log, and own a child process group.
"""

import os
import plistlib
import re
import shutil
import signal
import subprocess
import time
import tempfile
from functools import wraps
from pathlib import Path
from xml.parsers.expat import ExpatError


def app_bundle_executable(bundle: Path) -> Path:
    """Find the declared entry point of a macOS application bundle."""
    try:
        metadata = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
        name = metadata["CFBundleExecutable"]
        if not isinstance(name, str) or name in {"", ".", ".."} or Path(name).name != name:
            raise ValueError("Invalid CFBundleExecutable")
    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException, ExpatError) as exc:
        raise ValueError(f"Invalid CFBundleExecutable in {bundle / 'Contents/Info.plist'}") from exc
    return bundle / "Contents/MacOS" / name


def install_runtime(root: Path, source: Path, relative: str) -> dict:
    """Install an engine-native runtime file without replacing project files."""
    target = root / relative
    if target.is_symlink() or target.resolve() != target:
        raise ValueError(f"Linked runtime location: {target}")
    content = source.read_bytes()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".a3game-runtime-", dir=target.parent) as staging:
        prepared = Path(staging) / target.name
        prepared.write_bytes(content)
        try:
            target.hardlink_to(prepared)
        except FileExistsError:
            status = ("already_installed" if target.is_file() and not target.is_symlink()
                      and target.read_bytes() == content else "preserved")
        else:
            status = "installed"
    return {"status": status, "path": relative}


def project_root(path: str, marker: str, *, existing: bool = True) -> Path:
    """Resolve a project directory from a directory, marker file, or child path."""

    root = Path(path).expanduser().resolve()
    if root.name == marker or (root.is_file() and root.name == marker):
        root = root.parent
    if existing and not (root / marker).exists():
        raise ValueError(f"{marker} not found in {root}")
    return root


def executable(names: tuple[str, ...], *env_names: str) -> Path | None:
    """Resolve an executable from an env override, then PATH."""

    for name in env_names:
        configured = os.environ.get(name, "").strip()
        if configured:
            candidate = Path(os.path.expanduser(configured))
            return candidate if candidate.is_file() else Path(shutil.which(configured) or configured)
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def package_manager(root: Path) -> str:
    """Pick the package manager the project actually declares, else the first on PATH."""

    for name in ("pnpm", "yarn", "npm"):
        if (root / f"{name}-lock.yaml").exists() or (root / f"{name}-lock.json").exists():
            if shutil.which(name):
                return name
    for name in ("npm", "pnpm", "yarn"):
        if shutil.which(name):
            return name
    raise ValueError("No Node package manager (npm/pnpm/yarn) on PATH")


def evidence_dir(root: Path, operation: str, output_dir: str = "") -> Path:
    base = Path(output_dir).expanduser().resolve() if output_dir else root / ".a3game" / "adapter"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{operation}-", dir=base))


def execute(command: list[str], *, cwd: Path, log: Path, timeout: float = 120,
            env: dict[str, str] | None = None) -> dict:
    """Run a command, teeing output to ``log``. Never raises for a nonzero exit."""

    if not 0 < timeout <= 3600:
        raise ValueError("timeout must be greater than zero and at most 3600 seconds")
    log.parent.mkdir(parents=True, exist_ok=True)
    timed_out = False
    with log.open("wb") as output:
        try:
            with subprocess.Popen(command, cwd=str(cwd), stdout=output,
                                  stderr=subprocess.STDOUT, **spawn_kwargs(),
                                  env={**os.environ, **(env or {})}) as process:
                try:
                    code = process.wait(timeout=timeout)
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    terminate(process)
                    raise
        except subprocess.TimeoutExpired:
            timed_out = True
            code = None
    text = log.read_text(encoding="utf-8", errors="replace")
    diagnostics = [{"message": line.strip()} for line in text.splitlines()
                   if "error" in line.lower() and not line.lstrip().startswith("A3GAME_RESULT ")][-25:]
    if timed_out:
        diagnostics.append({"message": f"Command timed out after {timeout} seconds"})
    return {"ok": code == 0, "exit_code": code, "log": str(log),
            "diagnostics": diagnostics, "timed_out": timed_out, "output": text}


def spawn_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200))}
    return {"start_new_session": True}


def terminate(process: subprocess.Popen) -> int | None:
    """Terminate a process group and return its exit code."""

    if process.poll() is not None:
        return process.returncode
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
        process.wait(timeout=10)
        return process.returncode
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except (ProcessLookupError, OSError):
        process.terminate()
    try:
        return process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            process.kill()
        return process.wait()


def http_ready(url: str, timeout: float = 1.0) -> bool:
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=timeout):  # noqa: S310 - localhost only
            return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_status(instance, instance_id: str, wait_seconds: float) -> dict:
    deadline = time.monotonic() + wait_seconds
    result = instance.status(instance_id)
    while result["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        result = instance.status(instance_id)
    return result


def has_log_line(log: Path, ready_signal: str) -> bool:
    if not ready_signal or not log.is_file():
        return False
    return ready_signal in log.read_text(encoding="utf-8", errors="replace").splitlines()


class UnsupportedCapability(ValueError):
    pass


def v2_result(operation: str, result: dict) -> dict:
    data = {k: v for k, v in result.items() if k not in {"ok", "artifacts", "diagnostics", "operation", "output", "error"}}
    ok = result.get("ok") is True and not result.get("not_verified")
    diagnostics = []
    lines = list(result.get("diagnostics", []))
    error = result.get("error") or (result.get("note") if not ok else None)
    if error and not any(row.get("message") == error for row in lines):
        lines.append({"message": error, "severity": "error"})
    for row in lines:
        message = row["message"]
        location = re.search(r"^(.+?)\((\d+)(?:,\d+)?\):\s*(?:fatal )?(?:error|warning)\s+(\w+):", message)
        code = "TIMEOUT" if result.get("timed_out") else "CAPABILITY_UNSUPPORTED" if result.get("not_verified") else "ENGINE_DIAGNOSTIC"
        diagnostics.append({"severity": row.get("severity", "warning" if ok else "error"),
                            "code": row.get("code", location[3] if location else code), "message": message,
                            "file": row.get("file", location[1] if location else None),
                            "line": row.get("line", int(location[2]) if location else None),
                            "fix_hint": row.get("fix_hint")})
    artifacts = list(result.get("artifacts", []))
    if result.get("log") and not any(a.get("path") == result["log"] for a in artifacts):
        artifacts.append({"type": "log", "path": result["log"]})
    return {"operation": operation, "ok": ok, "data": data, "artifacts": artifacts, "diagnostics": diagnostics}


def v2_operation(operation: str):
    """Translate native return values only at the new public API boundary."""
    def decorate(function):
        @wraps(function)
        def call(*args, **kwargs):
            try:
                return v2_result(operation, function(*args, **kwargs))
            except (OSError, ValueError, TypeError) as exc:
                code = ("CAPABILITY_UNSUPPORTED" if isinstance(exc, UnsupportedCapability)
                        else "IO_ERROR" if isinstance(exc, OSError) else "INVALID_ARGUMENT")
                return v2_result(operation, {"ok": False, "diagnostics": [{"code": code, "message": str(exc)}]})
        return call
    return decorate


def checked_options(engine_options: dict | None, *allowed: str) -> dict:
    options = {} if engine_options is None else engine_options
    if not isinstance(options, dict):
        raise ValueError("engine_options must be an object")
    unknown = options.keys() - set(allowed)
    if unknown:
        raise UnsupportedCapability(f"Unsupported engine_options: {', '.join(sorted(unknown))}")
    return options


def checked_timeout(timeout: float) -> None:
    if type(timeout) not in (int, float) or not 0 < timeout <= 3600:
        raise ValueError("timeout must be greater than zero and at most 3600 seconds")


def check_compile_options(scope: str, config: str, clean: bool, run_tests: bool, reload: bool) -> None:
    if scope != "all" or clean or run_tests or reload:
        raise UnsupportedCapability("This client supports whole-project incremental compile without tests or hot reload")
    if config not in {"debug", "release"}:
        raise ValueError("config must be debug or release")


def binding_manifest(root: Path) -> Path:
    path = root / '.a3game/bindings.json'
    if path.resolve() != path:
        raise ValueError(f'Linked binding manifest location: {path}')
    return path


def read_bindings(root: Path) -> list:
    import json

    path = binding_manifest(root)
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(data, dict) or data.get('version') != 1
            or not isinstance(data.get('bindings'), list)
            or any(not isinstance(row, dict) or not isinstance(row.get('request'), dict)
                   or not isinstance(row.get('references'), list)
                   or not all(isinstance(ref, str) for ref in row['references'])
                   for row in data['bindings'])):
        raise ValueError(f'Invalid binding manifest: {path}')
    return data['bindings']


def record_binding(root: Path, operation: str, request: dict, references: list[str]) -> Path:
    import json

    path = binding_manifest(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    # The editor serializes its own writes. Also serialize manifest updates from
    # clients whose editor processes finish at nearly the same time.
    lock = path.with_suffix('.lock')
    deadline = time.monotonic() + 5
    while True:
        try:
            lock.mkdir()
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise ValueError(f'Binding manifest is locked: {lock}') from None
            time.sleep(.05)
    try:
        rows = read_bindings(root)
        row = {'operation': operation, 'request': request, 'references': references}
        if row not in rows:
            rows.append(row)
            with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False,
                                             encoding='utf-8') as stream:
                temporary = Path(stream.name)
            try:
                temporary.write_text(json.dumps({'version': 1, 'bindings': rows}, indent=2,
                                                ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
    finally:
        lock.rmdir()
    return path


def asset_vector(value, name: str) -> list:
    import math

    if (not isinstance(value, (tuple, list)) or len(value) != 3
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in value)):
        raise ValueError(f'{name} must contain three finite numbers')
    return list(value)


def scene_instances(instances) -> list:
    if not isinstance(instances, list) or not instances:
        raise ValueError('instances must be a nonempty list')
    rows = []
    for row in instances:
        if not isinstance(row, dict) or row.keys() - {'asset', 'transform', 'role'}:
            raise ValueError('An instance accepts asset, transform and role')
        asset, role = row.get('asset', ''), row.get('role', '')
        if not isinstance(asset, str) or not isinstance(role, str) or not (asset or role):
            raise ValueError('An instance needs an asset or a role')
        transform = checked_options(row.get('transform'), 'location', 'rotation', 'scale')
        rows.append({'asset': asset, 'role': role, **{
            field: asset_vector(transform.get(field, [default] * 3), field)
            for field, default in [('location', 0), ('rotation', 0), ('scale', 1)]}})
    return rows


def instance_logs(status: dict, level: str, limit: int) -> dict:
    if level not in {'all', 'info', 'warning', 'error'} or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Use level all, info, warning or error and a limit between 1 and 1000')
    from collections import deque

    path = Path(status['log'])
    rows = deque(maxlen=limit)
    if path.is_file():
        with path.open(encoding='utf-8', errors='replace') as stream:
            previous = 'info'
            for line in stream:
                text = line.rstrip()
                if not text:
                    continue
                if re.search(r'(?i)exception|\b(?:fatal )?error\b(?:\s+\w+:|:|\s+CS\d+)', text):
                    previous = 'error'
                elif re.search(r'(?i)\bwarning\b(?:\s+\w+:|:)', text):
                    previous = 'warning'
                elif not (line.startswith((' ', '\t')) or '(at ' in text):
                    previous = 'info'
                if level in ('all', previous):
                    rows.append({'severity': previous, 'message': text})
    return {'ok': path.is_file(), 'log': str(path), 'entries': list(rows), 'status': status['status'],
            'error': None if path.is_file() else 'Runtime log is not available'}


PROJECT_CHECKS = ('layout', 'framework', 'contract', 'actions', 'references', 'bindings', 'default_map')


def project_checks(root, checks, problems, framework, fix, dry_run, fix_framework, check_refs):
    import json

    selected = list(PROJECT_CHECKS if checks is None or checks == ["all"] else checks)
    if isinstance(checks, str) or any(name not in PROJECT_CHECKS for name in selected):
        raise ValueError(f'checks must select from {PROJECT_CHECKS}')
    if type(fix) is not bool:
        raise ValueError('fix must be a boolean')
    contract_path = root / 'mechanic_contract.json'
    contract = None
    if contract_path.is_file() and {'contract', 'actions'}.intersection(selected):
        try:
            contract = json.loads(contract_path.read_text(encoding='utf-8'))
            if not isinstance(contract, dict):
                raise ValueError('Expected an object')
            for field in ('state', 'events', 'commands', 'input', 'bindings', 'ui'):
                if field in contract and not isinstance(contract[field], (dict, list)):
                    raise ValueError(f'{field} must be an object or an array')
        except ValueError as exc:
            contract = None
            for check in {'contract', 'actions'}.intersection(selected):
                problems.setdefault(check, []).append(str(exc))
    if contract is not None and 'actions' in selected and isinstance(contract.get('input'), dict):
        for name, key in contract['input'].items():
            if not name.strip() or (isinstance(key, str) and not key.strip()):
                problems.setdefault('actions', []).append(f'Invalid input declaration {name!r}')
    bindings = []
    if {'references', 'bindings'}.intersection(selected):
        try:
            bindings = read_bindings(root)
        except ValueError as exc:
            for check in {'references', 'bindings'}.intersection(selected):
                problems.setdefault(check, []).append(str(exc))
        references = sorted({ref for row in bindings for ref in row['references']})
        if references and not dry_run:
            result = check_refs(references)
            if not result['ok']:
                return result
            for check in {'references', 'bindings'}.intersection(selected):
                problems.setdefault(check, []).extend(f'Missing native reference: {ref}' for ref in result['missing'])
    fixed = None
    if fix and 'framework' in selected and not dry_run:
        fixed = fix_framework()
    rows = [{'check': name, 'status': 'planned' if dry_run else 'failed' if problems.get(name) else 'passed',
             'issues': problems.get(name, [])} for name in selected]
    return {'ok': dry_run or all(not row['issues'] for row in rows), 'checks': rows, 'dry_run': dry_run,
            'framework_present': framework, 'framework_fix': fixed, 'contract_present': contract_path.is_file(),
            'bindings_checked': len(bindings) if not dry_run else 0,
            'diagnostics': [] if dry_run else [{'code': 'PROJECT_VALIDATION_FAILED', 'message': issue}
                                               for row in rows for issue in row['issues']]}


def validate_tabular_source(path: Path) -> None:
    import csv
    import json

    with path.open(encoding="utf-8-sig", newline="") as source:
        if path.suffix.lower() == ".json":
            if not isinstance(json.load(source), (list, dict)):
                raise ValueError("Data JSON must contain an object or array")
        else:
            rows = csv.reader(source, strict=True)
            columns = next(rows, [])
            if not columns or any(not col.strip() for col in columns) or len(columns) != len(set(columns)):
                raise ValueError("CSV needs unique, nonblank column names")
            try:
                for index, row in enumerate(rows, 2):
                    if len(row) != len(columns):
                        raise ValueError(f"CSV record {index} has {len(row)} cells; expected {len(columns)}")
            except csv.Error as exc:
                raise ValueError(f"Invalid CSV: {exc}") from exc


def transcode(root: Path, source: Path, destination: Path, options: list[str], timeout: float) -> dict:
    ffmpeg = executable(("ffmpeg",), "A3GAME_FFMPEG", "FFMPEG")
    if ffmpeg is None:
        raise UnsupportedCapability("This format needs FFmpeg; set A3GAME_FFMPEG or provide a native format")
    log = evidence_dir(root, "transcode") / "ffmpeg.log"
    result = execute([str(ffmpeg), "-nostdin", "-loglevel", "error", "-n", "-i",
                      str(source), *options, str(destination)], cwd=root, log=log, timeout=timeout)
    result["ok"] = result["ok"] and destination.is_file() and destination.stat().st_size > 0
    return result


def package_smoke(result, sessions, root, ready_signal, deadline):
    if not result.get("ok"):
        return result
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return result | {"ok": False, "timed_out": True, "error": "Packaging used the smoke-test time budget"}
    runtime = sessions.run_game(str(root), mode="player", build_path=result["build_path"],
                                ready_signal=ready_signal, wait_seconds=min(120, remaining))
    handle = runtime.get("instance_id")
    if handle:
        stopped = sessions.run_game(str(root), action="stop", instance_id=handle)
        runtime = runtime | {"stop_status": stopped["status"], "stop_exit_code": stopped["exit_code"]}
    ok = runtime.get("status") == "ready" and runtime.get("stop_status") == "stopped"
    artifacts = list(result.get("artifacts", []))
    if runtime.get("log"):
        artifacts.append({"type": "smoke_log", "path": runtime["log"]})
    return result | {"ok": ok, "smoke_test": runtime, "artifacts": artifacts,
                     "error": None if ok else "Packaged player did not confirm main-scene readiness"}


def smoke_ready_signal(smoke_test, options):
    signal = options.get("ready_signal")
    if signal is not None and not smoke_test:
        raise ValueError("ready_signal requires smoke_test=True")
    if smoke_test and (not isinstance(signal, str) or not signal.strip() or "\n" in signal or "\r" in signal):
        raise ValueError("smoke_test=True needs a single-line engine_options.ready_signal emitted by the loaded scene")
    return signal


def with_automation(result, root, runner, test_filter, deadline):
    if not result.get("ok"):
        return result
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return result | {"ok": False, "timed_out": True, "error": "Compile used the automation test time budget"}
    checks = runner(root, test_filter, remaining)
    return result | {"ok": checks["ok"], "automation": {
        key: value for key, value in checks.items() if key not in {"output", "artifacts", "diagnostics"}},
        "artifacts": [*result.get("artifacts", []), *checks.get("artifacts", []),
                      *([{"type": "automation_log", "path": checks["log"]}] if checks.get("log") else [])],
        "not_verified": checks.get("not_verified", False), "diagnostics": [
            *result.get("diagnostics", []), *checks.get("diagnostics", [])], "error": checks.get("error")}


def resource_slots(slots):
    if not isinstance(slots, dict) or not slots or not all(
        isinstance(name, str) and name.strip() and isinstance(asset, str) and asset.strip()
        for name, asset in slots.items()
    ):
        raise ValueError("slots must map serialized property names to native asset IDs")
    return [{"name": name, "asset": asset} for name, asset in slots.items()]
