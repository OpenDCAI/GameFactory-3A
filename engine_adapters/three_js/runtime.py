"""Own the Vite dev server process for one adapter session.

HTTP 200 proves the server answered; it does not prove the game is playable.
The status string therefore stays ``running`` until a game-declared ready
signal appears, and ``ready`` is only reported when that signal is seen.
"""

import socket
import subprocess
import sys
import time
import uuid
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path

from ..common import shared

DEFAULT_PORT = 5173


@dataclass
class Instance:
    root: Path
    process: subprocess.Popen
    log: Path
    url: str
    ready_signal: str = ""
    stopped: bool = False
    ready: bool = False
    extra: dict = field(default_factory=dict)

    def status(self, instance_id: str) -> dict:
        code = self.process.poll()
        if code is not None:
            state = "stopped" if self.stopped else "exited"
        else:
            if not self.ready and self.ready_signal:
                text = self.log.read_text(encoding="utf-8", errors="replace")
                self.ready = self.ready_signal in text.splitlines()
            # Without a declared signal we report "running": the HTTP probe only
            # proves the dev server answered, not that the game is playable.
            state = "ready" if self.ready else "running"
        return {"ok": code is None or code == 0 or self.stopped, "status": state,
                "instance_id": instance_id, "pid": self.process.pid, "exit_code": code,
                "log": str(self.log), "url": self.url, **self.extra}

    def stop(self) -> None:
        if self.process.poll() is None:
            self.stopped = True
        shared.terminate(self.process)


class DevSessions:
    def __init__(self) -> None:
        self.instances: dict[str, Instance] = {}

    def close(self) -> None:
        for instance in self.instances.values():
            instance.stop()

    def run_game(self, path: str, action: str = "start", instance_id: str = "",
                 mode: str = "dev_server", port: int = 0, script: str = "dev",
                 ready_signal: str = "", wait_seconds: float = 30, open_browser: bool = False,
                 *, build_path: str = "", auto_port: bool = False) -> dict:
        root = shared.project_root(path, "package.json", existing=action == "start")
        if action in {"status", "stop"}:
            instance = self.instances.get(instance_id)
            if instance is None or instance.root != root:
                raise ValueError(f"No instance {instance_id!r} for {root} in this MCP session")
            if action == "stop":
                instance.stop()
            return instance.status(instance_id)
        if action != "start" or instance_id:
            raise ValueError("Use start, status or stop. status/stop need the returned instance_id.")
        if mode not in {"dev_server", "preview", "web"}:
            raise ValueError("Three.js runs as mode=dev_server or mode=preview")
        if not 0 <= port <= 65535:
            raise ValueError("port must be 0–65535")
        if not 0 <= wait_seconds <= 120:
            raise ValueError("wait_seconds must be 0–120")
        resolved_port = port or DEFAULT_PORT
        with socket.socket() as probe:
            if not port and auto_port:
                probe.bind(("127.0.0.1", 0))
                resolved_port = probe.getsockname()[1]
            elif probe.connect_ex(("127.0.0.1", resolved_port)) == 0:
                raise ValueError(f"Local port {resolved_port} is already in use")
        hostname = "127.0.0.1" if auto_port else "localhost"
        url = f"http://{hostname}:{resolved_port}/"
        if mode in {"preview", "web"}:
            dist = (root / build_path).resolve() if build_path else root / "dist"
            if dist.is_file() and dist.name == "index.html":
                dist = dist.parent
            if not (dist / "index.html").is_file():
                raise ValueError(f"Missing {dist / 'index.html'}; build the project first")
            command = [sys.executable, "-m", "http.server", str(resolved_port),
                       "--bind", "127.0.0.1", "--directory", str(dist)]
        else:
            if not (root / "node_modules").is_dir():
                raise ValueError("node_modules is missing; run create_project with install_dependencies")
            manager = shared.package_manager(root)
            command = [manager, "run", script]
            if manager == "npm":
                command.append("--")
            command.extend(["--host", "127.0.0.1", "--port", str(resolved_port), "--strictPort"])
        evidence = shared.evidence_dir(root, "run")
        log = evidence / "dev-server.log"
        with log.open("wb") as stream:
            process = subprocess.Popen(command, cwd=str(root), stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT,
                                       **shared.spawn_kwargs())
        instance_id = uuid.uuid4().hex
        instance = Instance(root, process, log, url, ready_signal)
        self.instances[instance_id] = instance
        deadline = time.monotonic() + wait_seconds
        result = instance.status(instance_id)
        http_ready = False
        while process.poll() is None:
            if shared.http_ready(url):
                http_ready = True
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        result = instance.status(instance_id)
        result["http_ready"] = http_ready and result["exit_code"] is None
        if open_browser:
            result["browser_opened"] = bool(result["ok"] and result["http_ready"] and webbrowser.open(url))
        return result
