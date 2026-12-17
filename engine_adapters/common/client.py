"""Shared plumbing for the tool-side, five-module Python clients."""

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

from . import shared
from .shared import UnsupportedCapability, checked_options, checked_timeout, v2_operation


class _Client:
    api_version = "2"

    def __init__(self, root, sessions):
        self._root, self._sessions = root, sessions
        self.project = SimpleNamespace(create=self._create, info=self._info, validate=self._validate)
        self.assets = SimpleNamespace(import_assets=self._import, bind=self._bind, list=self._list)
        self.build = SimpleNamespace(compile=self._compile, package=self._package)
        self.runtime = SimpleNamespace(launch=self._launch, status=self._status, stop=self._stop)
        self.playtest = SimpleNamespace(run=self._run, logs=self._logs)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self._sessions.close()

    def _create_request(self, path, template, timeout):
        checked_timeout(timeout)
        if path is not None and self._project_root(path, existing=False) != self._root:
            raise ValueError("path must match the project bound to this Client")
        if template not in (None, "native", "framework"):
            raise UnsupportedCapability("Supported templates: native, framework")
        return {"ok": True, "dry_run": True, "project": str(self._root), "template": template or "native"}

    def _describe(self, check_runtime, **data):
        result = {"ok": True, "project": str(self._root), "api_version": self.api_version, **data}
        if check_runtime:
            result["instances"] = [instance.status(handle) for handle, instance in self._sessions.instances.items()]
        return result

    @v2_operation("project.validate")
    def _validate(self, checks=None, fix=False, *, dry_run=False, timeout=900, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        available = self._checks()
        if fix:
            raise UnsupportedCapability("Project validation is read-only for this engine")
        if checks is None or checks == ["all"]:
            checks = list(available)
        if not isinstance(checks, list) or any(not isinstance(key, str) or key not in available for key in checks):
            raise UnsupportedCapability(f"Supported validation checks: {', '.join(available)}")
        rows = []
        for key in checks:
            issues = [] if dry_run else available[key]()
            rows.append({"check": key, "status": "planned" if dry_run else "failed" if issues else "passed",
                         "issues": issues})
        diagnostics = [{"code": "PROJECT_VALIDATION_FAILED", "message": issue}
                       for row in rows for issue in row["issues"]]
        return {"ok": not diagnostics, "checks": rows, "diagnostics": diagnostics, "dry_run": dry_run}

    def _runtime_action(self, handle, action="status"):
        if not isinstance(handle, str) or not handle:
            raise ValueError("Use the handle returned by runtime.launch")
        return self._sessions.run_game(str(self._root), action=action, instance_id=handle) | {"handle": handle}

    @v2_operation("runtime.status")
    def _status(self, handle):
        return self._runtime_action(handle)

    @v2_operation("runtime.stop")
    def _stop(self, handle, *, dry_run=False):
        return self._runtime_action(handle, "status" if dry_run else "stop") | {"dry_run": dry_run}

    @v2_operation("playtest.logs")
    def _logs(self, handle, level="all", *, timeout=30, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "limit")
        return shared.instance_logs(self._runtime_action(handle), level, options.get("limit", 200))


def probe_version(binary, timeout, *args):
    result = {"executable": str(binary) if binary else None, "available": False, "version": None}
    if not binary or not Path(binary).is_file() or not os.access(binary, os.X_OK):
        return result
    try:
        probe = subprocess.run([str(binary), *(args or ("--version",))], timeout=timeout,
                               capture_output=True, text=True, errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return result | {"error": str(exc)}
    lines = (probe.stdout or probe.stderr).strip().splitlines()
    return result | {"available": probe.returncode == 0,
                     "version": lines[0].strip() if probe.returncode == 0 and lines else None}


def asset_limit(engine_options, timeout):
    checked_timeout(timeout)
    limit = checked_options(engine_options, "limit").get("limit", 1000)
    if type(limit) is not int or not 1 <= limit <= 5000:
        raise ValueError("limit must be an integer between 1 and 5000")
    return limit


def checked_bind_args(resource_id, target, kind, timeout, engine_options):
    checked_timeout(timeout)
    if not isinstance(resource_id, str) or not resource_id.strip():
        raise ValueError("resource_id must be a nonempty string")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target must be a nonempty string")
    if not isinstance(kind, str):
        raise ValueError("kind must be a string")
    if engine_options is not None and not isinstance(engine_options, dict):
        raise ValueError("engine_options must be an object")
    return {} if engine_options is None else engine_options


def listing(rows, limit):
    return {"ok": True, "assets": rows[:limit], "truncated": len(rows) > limit}


def timed_keys(scenario, duration):
    """Resolve explicit keys before any recorder or server starts."""
    steps = []
    for row in scenario["actions"]:
        step = {"action": row["action"], "duration_ms": row.get("duration_ms", 100)}
        if step["action"] != "wait":
            step["key"] = row.get("key", scenario["action_bindings"].get(step["action"]))
        steps.append(step)
    if sum(step["duration_ms"] for step in steps) > duration * 1000:
        raise ValueError("Step durations exceed the recording duration")
    return steps
