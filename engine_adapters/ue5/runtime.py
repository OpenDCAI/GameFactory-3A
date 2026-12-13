"""Own the UE5 editor or game process for one adapter session."""

import re
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..common import shared
from . import native


_LOG_PREFIX = re.compile(r"^(?:\[[^\]\r\n]+\]\s*)*Log\w+:\s*(?:(?:Fatal|Error|Warning|Display|Log|Verbose|VeryVerbose):\s*)?")


def _has_ready_message(log: Path, marker: str) -> bool:
    try:
        with log.open(encoding="utf-8-sig", errors="replace") as stream:
            for raw in stream:
                # Only accept complete messages, even while the engine is writing.
                if raw.endswith("\n"):
                    line = raw.rstrip("\n")
                    if marker in (line, _LOG_PREFIX.sub("", line)):
                        return True
    except FileNotFoundError:
        pass
    return False


@dataclass
class Instance:
    root: Path
    process: subprocess.Popen
    log: Path
    mode: str
    process_log: Path
    stopped: bool = False
    ready_signal: str = ""
    ready: bool = False

    def status(self, instance_id: str) -> dict:
        code = self.process.poll()
        log = self.log if self.log.is_file() else self.process_log
        if code is not None:
            state = "stopped" if self.stopped else "exited"
        else:
            if self.ready_signal and not self.ready:
                # Packaged macOS players can write the marker to stdout without honoring -AbsLog.
                ready_log = log if self.mode == "player" else self.log
                self.ready = _has_ready_message(ready_log, self.ready_signal)
            state = "ready" if self.ready else "running"
        return {"ok": code is None or code == 0 or self.stopped, "status": state,
                "instance_id": instance_id, "pid": self.process.pid, "exit_code": code,
                "log": str(log),
                "process_log": str(self.process_log), "mode": self.mode}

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
                 headless: bool = False, map_path: str = "", build_path: str = "") -> dict:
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
        if not isinstance(ready_signal, str) or (ready_signal and (
            not ready_signal.strip() or "\n" in ready_signal or "\r" in ready_signal
        )):
            raise ValueError("ready_signal must be a nonblank single-line log marker or an empty string")
        if not 0 <= wait_seconds <= 120:
            raise ValueError("wait_seconds must be 0–120")
        if mode not in {"native", "editor", "game", "player"}:
            raise ValueError("UE5 runs as mode=native or editor, game or player")
        if mode == "player":
            executable = (root / Path(build_path).expanduser()).resolve()
            executable = native.player_executable(executable)
            command = [str(executable)]
        else:
            editor = native.editor(native.ue_root())
            uproject = native.project_file(root)
            if editor is None or uproject is None:
                return native.not_verified(
                    "run_game", f"UnrealEditor binary or .uproject was not found under {root}")
            command = [str(editor), str(uproject)]
        if map_path:
            if not re.fullmatch(r"/Game/(?:[\w-]+/)*[\w-]+(?:\.[\w-]+)?", map_path):
                raise ValueError("main_scene must be a UE map asset such as /Game/Maps/Main")
            command.append(map_path)
        command.extend(["-stdout", "-FullStdOutLogOutput"])
        if headless:
            command.extend(["-unattended", "-nullrhi", "-nosound"])
        if mode == "game":
            command.extend(["-game", "-windowed", "-ResX=1280", "-ResY=720"])
        evidence = native.evidence_dir(root, "run")
        log = evidence / "ue.log"
        process_log = evidence / "process.log"
        command.append(f"-AbsLog={log}")
        with process_log.open("wb") as stream:
            process = subprocess.Popen(command, cwd=str(root), stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT,
                                       **shared.spawn_kwargs())
        instance_id = uuid.uuid4().hex
        instance = Instance(root, process, log, mode, process_log, ready_signal=ready_signal)
        self.instances[instance_id] = instance
        return shared.wait_status(instance, instance_id, wait_seconds if ready_signal else 0)
