"""Own a Blender window or headless simulation for one adapter session."""

import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..common import shared
from . import native


@dataclass
class Instance:
    root: Path
    process: subprocess.Popen
    log: Path
    mode: str
    stopped: bool = False
    ready_signal: str = ""
    ready: bool = False

    def status(self, instance_id: str) -> dict:
        code = self.process.poll()
        if code is not None:
            state = "stopped" if self.stopped else "exited"
        else:
            self.ready = self.ready or shared.has_log_line(self.log, self.ready_signal)
            state = "ready" if self.ready else "running"
        return {"ok": code is None or code == 0 or self.stopped, "status": state,
                "instance_id": instance_id, "pid": self.process.pid, "exit_code": code,
                "log": str(self.log), "mode": self.mode}

    def stop(self) -> None:
        if self.process.poll() is None:
            self.stopped = True
        shared.terminate(self.process)


class EditorSessions:
    def __init__(self) -> None:
        self.instances: dict[str, Instance] = {}

    def close(self) -> None:
        for instance in self.instances.values():
            instance.stop()

    def run_game(self, path: str, action: str = "start", instance_id: str = "",
                 mode: str = "native", web_entry: str = "", open_browser: bool = False,
                 port: int = 0, ready_signal: str = "", wait_seconds: float = 5,
                 headless: bool = False, play: bool = True, *, main_scene: str = "") -> dict:
        root = native.project_root(path, existing=action == "start")
        if action in {"status", "stop"}:
            instance = self.instances.get(instance_id)
            if instance is None or instance.root != root:
                raise ValueError(f"No instance {instance_id!r} for {root} in this MCP session")
            if action == "stop":
                instance.stop()
            return instance.status(instance_id)
        if action != "start" or instance_id:
            raise ValueError("Use start, status or stop. status/stop need the returned instance_id")
        if mode not in {"native", "game", "editor"}:
            raise ValueError("Blender runs as mode=native, game or editor")
        if not 0 <= wait_seconds <= 120:
            raise ValueError("wait_seconds must be 0–120")
        executable = native.blender()
        if executable is None:
            return {"ok": False, "not_verified": True,
                    "error": "Blender executable was not found; set A3GAME_BLENDER",
                    "artifacts": [], "diagnostics": []}
        evidence = shared.evidence_dir(root, "run")
        command = [str(executable)]
        if headless:
            command.append("--background")
        if mode == "editor" and main_scene:
            command.append(main_scene)
        if mode != "editor":
            command.extend(["--python-exit-code", "1", "--python", str(Path(__file__).with_name("launch.py")),
                            "--", main_scene or str(root / "game.py"), "--out-dir", str(evidence)])
            command.append("--play" if play and not headless else "--no-render")
        log = evidence / "blender.log"
        with log.open("wb") as stream:
            process = subprocess.Popen(command, cwd=str(root), stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT,
                                       **shared.spawn_kwargs())
        instance_id = uuid.uuid4().hex
        instance = Instance(root, process, log, mode, ready_signal=ready_signal)
        self.instances[instance_id] = instance
        return shared.wait_status(instance, instance_id, wait_seconds if ready_signal else 0)
