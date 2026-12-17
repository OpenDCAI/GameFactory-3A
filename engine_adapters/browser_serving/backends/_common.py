"""Shared direct-play session and backend scaffolding for simplified adapters."""

from __future__ import annotations

import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from ...common import shared
from ..config import BrowserServingConfig
from ..contracts import (
    AssetImportRequest,
    EngineCapabilities,
    EngineDescriptor,
    serving_result,
)


def is_tcp_port_free(host: str, port: int) -> bool:
    if port <= 0 or port > 65535:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
            return True
        except OSError:
            return False


def wait_for_http(
    url: str,
    *,
    timeout: float = 30.0,
    process: subprocess.Popen[Any] | None = None,
) -> bool:
    deadline = time.monotonic() + max(0.2, float(timeout))
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=1.0) as response:
                if int(response.status) < 500:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(0.15)
    return False


def option_value(
    request: Mapping[str, Any],
    key: str,
    default: Any = None,
) -> Any:
    options = request.get("options")
    if isinstance(options, Mapping) and key in options and options[key] not in (None, ""):
        return options[key]
    if key in request and request[key] not in (None, ""):
        return request[key]
    return default


def option_bool(
    request: Mapping[str, Any],
    key: str,
    default: bool = False,
) -> bool:
    raw = option_value(request, key, None)
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class DirectPlaySession:
    session_id: str
    engine: str
    slot: int
    project_path: str
    mode: str
    http_port: int
    stream_url: str
    streaming_transport: str
    state: str = "running"
    build_path: str = ""
    log_path: str = ""
    pid: int | None = None
    extra_ports: dict[str, int] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    processes: list[subprocess.Popen[Any]] = field(default_factory=list)
    cleanup_callbacks: list[Callable[[], None]] = field(default_factory=list)

    def is_alive(self) -> bool:
        if self.state in {"stopped", "dry_run"}:
            return self.state == "dry_run"
        if not self.processes and not self.cleanup_callbacks:
            return self.state in {"running", "ready"}
        if self.processes:
            return all(proc.poll() is None for proc in self.processes)
        return True

    def stop(self) -> None:
        self.state = "stopped"
        for callback in list(self.cleanup_callbacks):
            try:
                callback()
            except Exception:
                pass
        self.cleanup_callbacks.clear()
        for proc in list(self.processes):
            try:
                shared.terminate(proc)
            except Exception:
                pass
        self.processes.clear()

    def to_dict(self) -> dict[str, Any]:
        alive = self.is_alive()
        state = self.state
        if state in {"running", "ready"} and not alive:
            state = "exited"
        return {
            "session_id": self.session_id,
            "engine": self.engine,
            "slot": self.slot,
            "state": state,
            "project_path": self.project_path,
            "mode": self.mode,
            "http_port": self.http_port,
            "stream_url": self.stream_url,
            "streaming_transport": self.streaming_transport,
            "build_path": self.build_path,
            "log": self.log_path,
            "pid": self.pid,
            "ports": {"http": self.http_port, **self.extra_ports},
            "details": dict(self.details),
            "created_at": self.created_at,
        }


class DirectPlayBackend:
    """Base backend for direct native-project browser play sessions."""

    engine_id: str = ""
    display_name: str = ""
    streaming_transport: str = "http"
    default_mode: str = "web"

    def __init__(self, config: BrowserServingConfig | None = None) -> None:
        self.config = config or BrowserServingConfig.from_environment()
        self._lock = threading.RLock()
        self._sessions: dict[str, DirectPlaySession] = {}

    @property
    def descriptor(self) -> EngineDescriptor:
        return EngineDescriptor(
            engine_id=self.engine_id,
            display_name=self.display_name,
            backend_kind="direct_play",
            capabilities=EngineCapabilities(
                runtime_sessions=True,
                streaming=True,
                pixel_streaming=(self.engine_id == "ue5"),
            ),
        )

    def default_project_path(self) -> Path | None:
        return None

    def _allocate_slot_and_ports(
        self,
        *,
        host: str | None = None,
        extra_offsets: Mapping[str, int] | None = None,
        check_socket: bool = True,
    ) -> tuple[int, dict[str, int]]:
        bind_host = host or self.config.pixel_host
        used_slots = {session.slot for session in self._sessions.values()}
        stride = max(1, int(self.config.session_port_stride))
        for slot in range(max(1, int(self.config.max_sessions))):
            if slot in used_slots:
                continue
            base_http = int(self.config.base_pixel_http_port) + slot * stride
            ports: dict[str, int] = {"http": base_http}
            for name, base_port in (extra_offsets or {}).items():
                ports[name] = int(base_port) + slot * stride
            if not check_socket or all(is_tcp_port_free(bind_host, port) for port in ports.values()):
                return slot, ports
        raise RuntimeError(
            f"No free browser serving session slots/ports available for {self.engine_id}"
        )

    def _new_session_id(self) -> str:
        return f"{self.engine_id}-{uuid.uuid4().hex[:10]}"

    def _register_session(self, session: DirectPlaySession) -> DirectPlaySession:
        with self._lock:
            self._sessions[session.session_id] = session
        return session

    def _require_session(self, session_id: str) -> DirectPlaySession:
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Unknown {self.engine_id} browser session: {session_id}")
        return session

    def _first_session(self) -> DirectPlaySession | None:
        with self._lock:
            for session in reversed(list(self._sessions.values())):
                if session.is_alive():
                    return session
            values = list(self._sessions.values())
            return values[-1] if values else None

    def close(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.stop()

    def list_sessions(self) -> dict[str, Any]:
        with self._lock:
            items = [session.to_dict() for session in self._sessions.values()]
        return serving_result(
            "sessions.list",
            engine=self.engine_id,
            ok=True,
            payload={"sessions": items, "count": len(items)},
        )

    def get_session(self, session_id: str) -> dict[str, Any]:
        session = self._require_session(session_id)
        return serving_result(
            "sessions.get",
            engine=self.engine_id,
            ok=True,
            payload=session.to_dict(),
        )

    def stop_session(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is None:
            raise KeyError(f"Unknown {self.engine_id} browser session: {session_id}")
        session.stop()
        return serving_result(
            "sessions.stop",
            engine=self.engine_id,
            ok=True,
            payload={"removed": True, **session.to_dict()},
        )

    def debug(
        self,
        operation: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        del payload
        session = self._first_session()
        if operation == "viewer_config":
            default_proj = self.default_project_path()
            return serving_result(
                "debug.viewer_config",
                engine=self.engine_id,
                ok=True,
                payload={
                    "engine_id": self.engine_id,
                    "display_name": self.display_name,
                    "streaming_transport": self.streaming_transport,
                    "default_mode": self.default_mode,
                    "default_project_path": str(default_proj) if default_proj else "",
                    "stream_url": session.stream_url if session else "",
                    "active_session_id": session.session_id if session else "",
                },
            )
        if operation == "pixel_status":
            url = session.stream_url if session else ""
            reachable = bool(url and wait_for_http(url, timeout=1.0))
            return serving_result(
                "debug.pixel_status",
                engine=self.engine_id,
                ok=True,
                payload={
                    "reachable": reachable,
                    "stream_url": url,
                    "transport": self.streaming_transport,
                    "session_id": session.session_id if session else "",
                },
            )
        return serving_result(
            f"debug.{operation}",
            engine=self.engine_id,
            ok=False,
            errors=[f"Unsupported debug operation '{operation}' for {self.engine_id}"],
        )

    # Legacy protocol methods kept as clean stubs for contract compliance
    def import_asset(self, request: AssetImportRequest) -> dict[str, Any]:
        del request
        raise NotImplementedError(
            f"{self.engine_id} browser backend runs native projects directly; "
            "import assets via engine_adapters CLI/MCP."
        )

    def inspect_asset(self, artifact_id: str) -> dict[str, Any]:
        del artifact_id
        raise NotImplementedError("Asset inspection is not used in direct-play mode.")

    def list_assets(self, asset_type: str = "", *, root_uri: str = "") -> list[dict[str, Any]]:
        del asset_type, root_uri
        return []

    def list_worlds(self, *, project_id: str = "") -> list[dict[str, Any]]:
        del project_id
        return []

    def build_world(self, request: AssetImportRequest) -> dict[str, Any]:
        del request
        raise NotImplementedError("World packaging is not used in direct-play mode.")

    def recover_session(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        session_id = str(snapshot.get("session_id") or "")
        if session_id and session_id in self._sessions:
            return self.get_session(session_id)
        raise KeyError(f"Session cannot be recovered: {session_id!r}")

    def session_catalog(self, *, project_id: str = "") -> dict[str, Any]:
        del project_id
        return serving_result(
            "sessions.catalog",
            engine=self.engine_id,
            ok=True,
            payload={"avatars": [], "motions": [], "worlds": []},
        )

    def configure_session(self, session_id: str, character: Mapping[str, Any]) -> dict[str, Any]:
        del session_id, character
        raise NotImplementedError("Runtime character configuration is not used in direct-play mode.")

    def play_preview_animation(
        self,
        session_id: str,
        animation: str,
        *,
        loop: bool = True,
        play_rate: float = 1.0,
    ) -> dict[str, Any]:
        del session_id, animation, loop, play_rate
        raise NotImplementedError("Preview animation is not used in direct-play mode.")

    def load_world(
        self,
        session_id: str,
        *,
        package_id: str = "",
        world_id: str = "",
        project_id: str = "",
    ) -> dict[str, Any]:
        del session_id, package_id, world_id, project_id
        raise NotImplementedError("World loading is not used in direct-play mode.")

    def join_world(self, session_id: str, *, server_uri: str = "") -> dict[str, Any]:
        del server_uri
        return self.get_session(session_id)

    def leave_world(self, session_id: str) -> dict[str, Any]:
        return self.get_session(session_id)

    def apply_input(self, session_id: str, input_state: Mapping[str, Any]) -> dict[str, Any]:
        del session_id, input_state
        raise NotImplementedError("Play directly inside the browser canvas/iframe.")

    def apply_preview_camera(self, session_id: str, camera_input: Mapping[str, Any]) -> dict[str, Any]:
        del session_id, camera_input
        raise NotImplementedError("Preview camera is not used in direct-play mode.")

    def handle_runtime_event(
        self,
        session_id: str,
        event: str,
        *,
        world_name: str = "",
        entity_name: str = "",
    ) -> dict[str, Any]:
        del event, world_name, entity_name
        return self.get_session(session_id)
