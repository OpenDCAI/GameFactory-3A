"""Own the Unity editor or player process for one adapter session."""

import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..common import shared
from . import native
from .build import resolve_player_path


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
                 headless: bool = False, build_path: str = "", main_scene: str = "") -> dict:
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
        if not 0 <= wait_seconds <= 120:
            raise ValueError("wait_seconds must be 0–120")
        if mode not in {"native", "editor", "player"}:
            raise ValueError("Unity runs as mode=native (editor) or mode=player (built player)")

        evidence = shared.evidence_dir(root, "run")
        log = evidence / "unity.log"
        if mode == "player":
            if main_scene:
                raise ValueError("A built player opens its configured first scene")
            if not build_path:
                raise ValueError("mode=player needs build_path from build_game")
            executable = resolve_player_path(root, build_path)
            if executable.suffix.lower() == ".app":
                executable = shared.app_bundle_executable(executable)
            if not executable.is_file():
                raise ValueError(f"player executable does not exist: {executable}")
            command = [str(executable), "-logFile", "-"]
            if headless:
                command.extend(["-batchmode", "-nographics"])
        else:
            editor = native.editor()
            if editor is None:
                return native.not_verified("run_game")
            # A headless editor cannot render Play Mode; refuse instead of
            # reporting a running game that produces no frames.
            if headless:
                raise ValueError("Unity Play Mode needs a display; headless cannot render frames")
            command = [str(editor), "-projectPath", str(root), "-logFile", "-"]
            if main_scene:
                scene = (root / main_scene).resolve()
                if not scene.is_relative_to(root / "Assets") or scene.suffix != ".unity" or not scene.is_file():
                    raise ValueError("main_scene must name an existing project Assets/*.unity scene")
                command.append(str(scene))

        with log.open("wb") as stream:
            process = subprocess.Popen(command, cwd=str(root), stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT,
                                       **shared.spawn_kwargs())
        instance_id = uuid.uuid4().hex
        instance = Instance(root, process, log, mode, ready_signal=ready_signal)
        self.instances[instance_id] = instance
        return shared.wait_status(instance, instance_id, wait_seconds if ready_signal else 0)
