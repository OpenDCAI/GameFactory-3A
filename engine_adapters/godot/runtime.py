"""Own native game and localhost preview processes for one adapter session."""

import os
import re
import subprocess
import sys
import time
import uuid
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import urlopen

from ..common.shared import app_bundle_executable
from .native import evidence_dir, godot_command, project_path, resource_path


@dataclass
class Instance:
    root: Path
    process: subprocess.Popen
    log: Path
    entry: str = ""
    ready_signal: str = ""
    url: str = ""
    stopped: bool = False
    ready: bool = False

    def status(self, instance_id: str) -> dict:
        code = self.process.poll()
        if code is not None:
            status = "stopped" if self.stopped else "exited"
        else:
            if not self.ready and (self.entry or self.ready_signal):
                text = self.log.read_text(encoding="utf-8", errors="replace")
                if self.entry:
                    port = re.search(r"(?m)^PORT=(\d+)$", text)
                    if port:
                        self.url = f"http://localhost:{port[1]}/{quote(self.entry)}"
                        try:
                            with urlopen(self.url, timeout=0.3) as response:
                                self.ready = response.status == 200 and response.headers.get_content_type() == "text/html"
                        except (OSError, URLError):
                            pass
                else:
                    self.ready = self.ready_signal in text.splitlines()
            status = "ready" if self.ready else "running"
        return {"ok": code is None or code == 0 or self.stopped, "status": status,
                "instance_id": instance_id, "pid": self.process.pid, "exit_code": code,
                "log": str(self.log), "url": self.url or None}

    def stop(self):
        if self.process.poll() is None:
            self.stopped = True
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


class GameSessions:
    def __init__(self):
        self.instances: dict[str, Instance] = {}

    def close(self):
        for instance in self.instances.values():
            instance.stop()

    def run_game(self, path: str, action: str = "start", instance_id: str = "",
                 mode: str = "native", web_entry: str = "", open_browser: bool = False,
                 port: int = 0, ready_signal: str = "", wait_seconds: float = 2,
                 headless: bool = False, main_scene: str = "", build_path: str = "") -> dict:
        root = project_path(path, existing=action == "start")
        if action in {"status", "stop"}:
            instance = self.instances.get(instance_id)
            if instance is None or instance.root != root:
                raise ValueError(f"No instance {instance_id!r} for {root} in this MCP session")
            if action == "stop":
                instance.stop()
            return instance.status(instance_id)
        if action != "start" or instance_id:
            raise ValueError("Use start, status or stop. status/stop require the returned instance_id.")
        if not 0 <= wait_seconds <= 120 or not 0 <= port <= 65535:
            raise ValueError("wait_seconds must be 0–120 and port must be 0–65535")
        entry = ""
        if mode == "web":
            page = (root / Path(web_entry).expanduser()).resolve()
            if page.suffix.lower() != ".html" or not page.is_file():
                raise ValueError(f"Expected an exported Godot HTML entry: {page}")
            if page.parent == root or root.is_relative_to(page.parent):
                raise ValueError("Serve Web exports from a dedicated directory")
            if not all(page.with_suffix(suffix).is_file() for suffix in (".js", ".wasm", ".pck")):
                raise ValueError("Exported Godot HTML needs matching .js, .wasm and .pck files")
            entry = page.name
            command = [sys.executable, str(Path(__file__).with_name("web.py")), str(page.parent), str(port)]
        elif mode in {"native", "editor", "player"}:
            if open_browser:
                raise ValueError("open_browser applies only to mode=web")
            if mode == "player":
                player = (root / Path(build_path).expanduser()).resolve()
                if player.suffix.lower() == ".app":
                    player = app_bundle_executable(player)
                if not player.is_file() or not os.access(player, os.X_OK):
                    raise ValueError(f"Expected an executable Godot export: {player}")
                command = [str(player)]
            else:
                command = godot_command(root) + (["--editor"] if mode == "editor" else [])
            if headless:
                command.append("--headless")
            if main_scene:
                if mode == "player":
                    raise ValueError("An exported player uses its packaged main scene")
                scene = "res://" + main_scene.removeprefix("res://")
                if not resource_path(root, scene).is_file():
                    raise ValueError(f"Game scene does not exist: {scene}")
                command.append(scene)
        else:
            raise ValueError("Use mode=native, editor, player or web")
        log = evidence_dir(root, "run") / "game.log"
        with log.open("wb") as stream:
            process = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT)
        instance_id = uuid.uuid4().hex
        instance = Instance(root, process, log, entry, ready_signal)
        self.instances[instance_id] = instance
        deadline = time.monotonic() + wait_seconds
        result = instance.status(instance_id)
        while result["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.05)
            result = instance.status(instance_id)
        if open_browser:
            try:
                result["browser_opened"] = bool(result["status"] == "ready" and webbrowser.open(result["url"]))
            except (OSError, webbrowser.Error) as exc:
                result.update(browser_opened=False, browser_error=str(exc))
        return result
