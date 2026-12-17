"""Tool-side client for Vite projects and browser playtests."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

from ..common import shared
from ..common.assets import import_ordered
from ..common.client import _Client, asset_limit, checked_bind_args, listing, probe_version, timed_keys
from ..common.playtest import input_plan, plan_verdict
from ..common.shared import UnsupportedCapability, checked_options, checked_timeout, v2_operation
from .assets import client as assets
from .build import build_game
from .playtest.client import _browser, _node, _playwright_root, playtest
from .project import _project_name, create_project
from .runtime import DevSessions


def _manifest(path):
    if not path.is_file():
        return {}
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise ValueError(f"Expected an object in {path}")
    return result


def _metadata(kind, options):
    metadata = options.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("options.metadata must be an object")
    json.dumps(metadata, allow_nan=False)


class ThreeClient(_Client):
    @staticmethod
    def _project_root(path, *, existing=True):
        return shared.project_root(path, "package.json", existing=existing)

    def __init__(self, project: str):
        super().__init__(self._project_root(project, existing=False), DevSessions())

    @v2_operation("project.create")
    def _create(self, path=None, template=None, *, dry_run=False, timeout=900, engine_options=None):
        plan = self._create_request(path, template, timeout)
        options = checked_options(engine_options, "name", "install_dependencies")
        if not isinstance(options.get("name", ""), str) or type(options.get("install_dependencies", True)) is not bool:
            raise ValueError("name must be a string and install_dependencies a boolean")
        _project_name(self._root, options.get("name", ""))
        if dry_run:
            return plan
        result = create_project(str(self._root), install_framework=template == "framework",
                                browser_testing=True, timeout=timeout, **options)
        if result["dependencies"]["status"] == "failed":
            return result | {"ok": False, "error": "Dependency installation failed", "log": result["dependencies"]["log"],
                             "diagnostics": result["dependencies"]["diagnostics"]}
        return result

    @v2_operation("project.info")
    def _info(self, check_runtime=False, *, timeout=60, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        manifest = _manifest(self._root / "package.json")
        packages = {}
        for name in ("three", "vite", "playwright"):
            local = _manifest(self._root / "node_modules" / name / "package.json")
            packages[name] = {"declared": manifest.get("dependencies", {}).get(name) or manifest.get("devDependencies", {}).get(name),
                              "installed": bool(local), "version": local.get("version")}
        node = probe_version(shared.executable(("node",), "A3GAME_NODE"), timeout)
        vite_bin = self._root / "node_modules/.bin/vite"
        vite = {**packages["vite"], "executable": str(vite_bin) if vite_bin.is_file() else None,
                "available": node["available"] and vite_bin.is_file()}
        return self._describe(check_runtime, engine="three_js", engine_version=packages["three"]["version"],
                              config_version=manifest.get("version"), node=node, vite=vite, packages=packages,
                              scripts=manifest.get("scripts", {}))

    def _checks(self):
        def layout():
            return [f"Missing {name}" for name in ("package.json", "index.html") if not (self._root / name).is_file()]

        def scripts():
            declared = _manifest(self._root / "package.json").get("scripts", {})
            return [f"Missing package.json script: {name}" for name in ("dev", "build") if not declared.get(name)]

        return {"layout": layout, "scripts": scripts}

    @v2_operation("assets.import_assets")
    def _import(self, sources, *, dry_run=False, timeout=900, engine_options=None):
        checked_options(engine_options)
        backend = SimpleNamespace(_kind=assets._kind, import_asset=assets.import_asset,
                                  SUFFIXES={kind: suffixes for kind, (_, suffixes) in assets.SUFFIXES.items()})
        return import_ordered(self._project_root(self._root), sources, backend, timeout, dry_run,
                              lambda *_: ("metadata",), validate_options=_metadata)

    @v2_operation("assets.bind")
    def _bind(self, resource_id, target, kind="", *, dry_run=False, timeout=900, engine_options=None):
        options = checked_bind_args(resource_id, target, kind, timeout, engine_options)
        root = self._project_root(self._root)
        if dry_run:
            return {"ok": True, "dry_run": True, "resource_id": resource_id, "target": target,
                    "kind": kind, "options": options}
        return assets.bind_asset(str(root), resource_id=resource_id, target=target,
                                 kind=kind, options=options, timeout=timeout)

    @v2_operation("assets.list")
    def _list(self, kind=None, *, timeout=900, engine_options=None):
        limit = asset_limit(engine_options, timeout)
        root = self._project_root(self._root)
        if kind is not None:
            kind = assets._kind({"image": "texture", "video": "cg_video"}.get(kind, kind))
            if kind not in assets.SUFFIXES:
                raise UnsupportedCapability(f"Unknown Three.js asset kind: {kind}")
        rows = []
        for row in assets._load(assets._manifest(root)):
            url, category = row.get("path"), row.get("type")
            if not isinstance(url, str) or not url.startswith("/") or (kind and category != kind):
                continue
            file = (root / "public" / url.lstrip("/")).resolve()
            if file.is_relative_to(root / "public") and file.is_file():
                rows.append({**row, "kind": category, "resource_id": url, "path": str(file)})
        return listing(rows, limit)

    @v2_operation("build.compile")
    def _compile(self, run_tests=False, *, dry_run=False, timeout=1800, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        root = self._project_root(self._root)
        if run_tests and not _manifest(root / "package.json").get("scripts", {}).get("test"):
            raise UnsupportedCapability("Declare a package.json test script to use run_tests=True")
        if dry_run:
            return {"ok": True, "dry_run": True, "run_tests": run_tests}
        deadline = time.monotonic() + timeout
        result = build_game(str(root), timeout=timeout)
        if not run_tests or not result["ok"]:
            return result
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return result | {"ok": False, "timed_out": True, "error": "No time left for the test script"}
        log = shared.evidence_dir(root, "tests") / "tests.log"
        tests = shared.execute([shared.package_manager(root), "run", "test"], cwd=root, log=log, timeout=remaining)
        return result | {"ok": tests["ok"], "timed_out": tests.get("timed_out", False), "error": tests.get("error"),
                         "diagnostics": result["diagnostics"] + tests["diagnostics"],
                         "artifacts": result["artifacts"] + [{"type": "test_log", "path": str(log)}]}

    @v2_operation("build.package")
    def _package(self, platform=None, out="", config="release", maps=None, smoke_test=False,
                 *, dry_run=False, timeout=1800, engine_options=None):
        checked_options(engine_options)
        checked_timeout(timeout)
        root = self._project_root(self._root)
        if platform not in (None, "web") or maps is not None:
            raise UnsupportedCapability("Vite packages for web; entry points belong in the project's Vite configuration")
        if config not in {"debug", "release"}:
            raise ValueError("config must be debug or release")
        candidate = root / Path(out or "dist").expanduser()
        destination = candidate.resolve()
        if root.is_relative_to(destination) or candidate.is_symlink() or (out and destination.exists()):
            raise ValueError("out must be a new output directory and cannot be the project or its ancestor")
        if dry_run:
            return {"ok": True, "dry_run": True, "out": str(destination), "platform": "web"}
        deadline = time.monotonic() + timeout
        result = build_game(str(root), mode="build", timeout=timeout, destination=destination,
                            vite_mode="development" if config == "debug" else "production")
        if not result["ok"]:
            return result
        result.update(build_path=self._bundle(destination), launch_mode="preview")
        if not smoke_test:
            return result
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return result | {"ok": False, "timed_out": True, "error": "No time left for HTTP smoke test"}
        runtime = self._sessions.run_game(str(root), mode="preview", build_path=result["build_path"],
                                          auto_port=True, wait_seconds=min(120, remaining))
        self._runtime_action(runtime["instance_id"], "stop")
        ok = runtime["ok"] and runtime["http_ready"]
        return result | {"ok": ok, "smoke_test": runtime, "error": None if ok else "HTTP preview did not become ready"}

    def _bundle(self, build_path):
        path = (self._root / Path(build_path).expanduser()).resolve()
        directory = path.parent if path.name == "index.html" and path.is_file() else path
        if not (directory / "index.html").is_file():
            raise ValueError(f"Build path must be a Vite output directory or its index.html: {path}")
        return str(path)

    @v2_operation("runtime.launch")
    def _launch(self, mode="dev_server", map=None, *, dry_run=False, timeout=5, engine_options=None):
        checked_timeout(timeout)
        root = self._project_root(self._root)
        if mode not in {"dev_server", "preview", "web"} or map is not None:
            raise UnsupportedCapability("Three.js supports dev_server and preview/web without a map override")
        preview = mode != "dev_server"
        options = checked_options(engine_options, "port", *(("build_path",) if preview else ()))
        port = options.get("port", 0)
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("port must be an integer between 0 and 65535")
        if preview:
            options["build_path"] = self._bundle(options.get("build_path", "dist"))
        if dry_run:
            return {"ok": True, "dry_run": True, "mode": mode, **options}
        result = self._sessions.run_game(str(root), mode=mode, wait_seconds=min(timeout, 120), auto_port=True, **options)
        ready = result["ok"] and result["http_ready"]
        return result | {"ok": ready, "handle": result["instance_id"], "mode": mode,
                         "error": None if ready else "Local HTTP server did not become ready; see runtime log"}

    @v2_operation("playtest.run")
    def _run(self, plan, *, dry_run=False, timeout=1800, engine_options=None):
        checked_timeout(timeout)
        options = checked_options(engine_options, "playwright_root", "browser_executable", "browsers_path",
                                  "library_path", "ffmpeg", "url", "recorder").copy()
        recorder = checked_options(options.pop("recorder", None), "actions", "hold", "warmup", "look", "preview").copy()
        if any(not isinstance(value, str) or not value for value in options.values()):
            raise ValueError("Playtest engine options must be nonempty paths")
        if "browser_executable" in options and not Path(options["browser_executable"]).is_file():
            raise ValueError("browser_executable does not exist")
        root = self._project_root(self._root)
        request = input_plan(plan)
        if "preview" in recorder:
            if not isinstance(recorder["preview"], bool):
                raise ValueError("recorder.preview must be a boolean")
            request["preview"] = recorder.pop("preview")
        if request.pop("main_scene"):
            raise UnsupportedCapability("Three.js records the Vite index page and has no map override")
        scenario = request["scenario"]
        steps = timed_keys(scenario, request.get("duration", 12))
        scenario["actions"] = [{"id": row["action"], "keys": [row["key"]] if "key" in row else [],
                                "duration_ms": row["duration_ms"]} for row in steps]
        if "actions" in recorder:
            if steps:
                raise ValueError("Use either timed steps or a raw recorder action list")
            raw_actions = recorder["actions"]
            if raw_actions is not None and not isinstance(raw_actions, list):
                raise ValueError("Recorder actions must be an array")
        scenario.update(recorder)
        if dry_run:
            return {"ok": True, "dry_run": True, "verdict": "needs_review", "request": request}
        deadline = time.monotonic() + timeout
        playwright = _playwright_root(root, options.get("playwright_root", ""))
        if not _browser(options.get("browser_executable", "")):
            log = shared.evidence_dir(root, "browser") / "install.log"
            environment = {"PLAYWRIGHT_BROWSERS_PATH": options["browsers_path"]} if "browsers_path" in options else None
            installed = shared.execute([str(_node()), str(playwright / "node_modules/playwright/cli.js"),
                                        "install", "--only-shell", "chromium"],
                                       cwd=root, log=log, timeout=timeout, env=environment)
            if not installed["ok"]:
                return installed | {"error": "Could not provision Chromium; see browser install log"}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"ok": False, "timed_out": True, "error": "No time left to start Vite"}
        if "url" in options:
            return plan_verdict(playtest(str(root), timeout=remaining, **request, **options))
        runtime = self._sessions.run_game(str(root), auto_port=True, wait_seconds=min(remaining, 30))
        handle = runtime["instance_id"]
        try:
            if not runtime["http_ready"]:
                return {"ok": False, "error": "Vite did not start; see runtime log", "log": runtime["log"]}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"ok": False, "timed_out": True, "error": "No time left for the recorder", "log": runtime["log"]}
            return plan_verdict(playtest(str(root), url=runtime["url"], timeout=remaining, **request, **options))
        finally:
            self._runtime_action(handle, "stop")
