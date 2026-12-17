"""Unity WebGL direct-play backend powered by simplified engine_adapters.unity3d."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

from ...common import shared
from ...unity3d import UnityClient
from ...unity3d import native as unity_native
from ..config import BrowserServingConfig
from ..contracts import serving_result
from ._common import (
    DirectPlayBackend,
    DirectPlaySession,
    option_bool,
    option_value,
    wait_for_http,
)


_WEBGL_SERVER = Path(__file__).with_name("_webgl_server.py")


def _resolve_webgl_dir(candidate: Path | None) -> Path | None:
    if candidate is None:
        return None
    resolved = candidate.expanduser().resolve()
    if resolved.is_file() and resolved.name.lower() == "index.html":
        return resolved.parent
    if resolved.is_dir() and (resolved / "index.html").is_file():
        return resolved
    return None


class Unity3DBackend(DirectPlayBackend):
    engine_id = "unity3d"
    display_name = "Unity (WebGL)"
    streaming_transport = "unity_webgl_http"
    default_mode = "webgl"

    def default_project_path(self) -> Path | None:
        return self.config.unity_project

    def status(self) -> dict[str, Any]:
        editor = unity_native.editor()
        default_proj = self.default_project_path()
        project_ready = bool(default_proj and (default_proj / "ProjectSettings").is_dir())
        webgl_dir = _resolve_webgl_dir(self.config.unity_webgl_build) or (
            _resolve_webgl_dir(default_proj / "Builds" / "WebGL")
            if default_proj
            else None
        )
        return serving_result(
            "engine.status",
            engine=self.engine_id,
            ok=True,
            payload={
                "available": bool(editor) or webgl_dir is not None,
                "unity_editor": str(editor) if editor else "",
                "default_project_path": str(default_proj) if default_proj else "",
                "project_ready": project_ready,
                "webgl_build_ready": webgl_dir is not None,
                "webgl_build_dir": str(webgl_dir) if webgl_dir else "",
                "supported_modes": ["webgl"],
                "active_sessions": len(self._sessions),
            },
        )

    def create_session(self, request: Mapping[str, Any]) -> dict[str, Any]:
        raw_project = option_value(request, "project_path", "")
        raw_build = option_value(request, "build_path", "")
        project = (
            Path(str(raw_project)).expanduser().resolve()
            if raw_project
            else self.default_project_path()
        )
        rebuild = option_bool(request, "rebuild", False)
        dry_run = option_bool(request, "dry_run", self.config.dry_run)
        build_config = str(option_value(request, "config", "release") or "release").strip().lower()
        if build_config not in {"debug", "release"}:
            raise ValueError("Unity WebGL build config must be 'release' or 'debug'")

        explicit_webgl = (
            _resolve_webgl_dir(Path(str(raw_build)))
            if raw_build
            else _resolve_webgl_dir(self.config.unity_webgl_build)
        )
        default_webgl_out = (
            project / "Builds" / "WebGL" if project is not None else None
        )
        webgl_dir = explicit_webgl or _resolve_webgl_dir(default_webgl_out)

        if webgl_dir is None and project is None:
            raise ValueError(
                "Unity project_path or WebGL build_path is required "
                "(set A3GAME_UNITY_PROJECT or A3GAME_UNITY_WEBGL_BUILD)"
            )
        if project is not None and (rebuild or webgl_dir is None):
            if not (project / "ProjectSettings").is_dir():
                raise FileNotFoundError(
                    f"Unity ProjectSettings/ not found in project: {project}"
                )

        slot, ports = self._allocate_slot_and_ports(
            host=self.config.pixel_host,
            check_socket=not dry_run,
        )
        http_port = ports["http"]
        session_id = self._new_session_id()
        stream_url = f"http://{self.config.pixel_host}:{http_port}/index.html"

        if dry_run:
            planned_dir = webgl_dir or default_webgl_out or Path()
            session = DirectPlaySession(
                session_id=session_id,
                engine=self.engine_id,
                slot=slot,
                project_path=str(project) if project else "",
                mode="webgl",
                http_port=http_port,
                stream_url=stream_url,
                streaming_transport=self.streaming_transport,
                state="dry_run",
                build_path=str(planned_dir),
            )
            self._register_session(session)
            return serving_result(
                "sessions.create",
                engine=self.engine_id,
                ok=True,
                payload=session.to_dict(),
            )

        build_info: dict[str, Any] = {}
        if rebuild or webgl_dir is None:
            assert project is not None
            out_dir = Path(str(raw_build)).expanduser().resolve() if raw_build else (project / "Builds" / "WebGL")
            client = UnityClient(str(project))
            try:
                built = client.build.package(
                    platform="webgl",
                    out=str(out_dir),
                    config=build_config,
                )
            finally:
                client.close()
            build_info = dict(built)
            if not built.get("ok"):
                return serving_result(
                    "sessions.create",
                    engine=self.engine_id,
                    ok=False,
                    payload={"build": build_info},
                    errors=[
                        str(
                            built.get("error")
                            or "Unity WebGL build failed (ensure Unity WebGL Build Support is installed)"
                        )
                    ],
                )
            data = dict(built.get("data") or built)
            webgl_dir = _resolve_webgl_dir(Path(str(data.get("build_path") or out_dir)))

        if webgl_dir is None or not (webgl_dir / "index.html").is_file():
            raise FileNotFoundError(
                f"Unity WebGL index.html not found under {webgl_dir}"
            )

        log_root = (
            shared.evidence_dir(project, "browser-webgl")
            if project is not None and project.is_dir()
            else webgl_dir
        )
        log_path = log_root / f"webgl-http-{http_port}.log"
        with log_path.open("wb") as stream:
            process = subprocess.Popen(
                [
                    sys.executable,
                    str(_WEBGL_SERVER),
                    str(webgl_dir),
                    str(http_port),
                    self.config.pixel_host,
                ],
                cwd=str(webgl_dir),
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                **shared.spawn_kwargs(),
            )

        ready = wait_for_http(stream_url, timeout=15.0, process=process)
        if not ready:
            shared.terminate(process)
            return serving_result(
                "sessions.create",
                engine=self.engine_id,
                ok=False,
                payload={"log": str(log_path), "build": build_info},
                errors=[f"Unity WebGL HTTP server did not become ready at {stream_url}"],
            )

        session = DirectPlaySession(
            session_id=session_id,
            engine=self.engine_id,
            slot=slot,
            project_path=str(project) if project else str(webgl_dir),
            mode="webgl",
            http_port=http_port,
            stream_url=stream_url,
            streaming_transport=self.streaming_transport,
            state="ready",
            build_path=str(webgl_dir),
            log_path=str(log_path),
            pid=process.pid,
            details={"build": build_info},
            processes=[process],
        )
        self._register_session(session)
        return serving_result(
            "sessions.create",
            engine=self.engine_id,
            ok=True,
            payload=session.to_dict(),
        )


Unity3DExampleBackend = Unity3DBackend


def create_unity3d_backend(
    config: BrowserServingConfig | None = None,
) -> Unity3DBackend:
    return Unity3DBackend(config=config)


create_unity3d_example_backend = create_unity3d_backend
