"""Three.js direct-play backend powered by simplified engine_adapters.three_js."""

from __future__ import annotations

import shutil
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Mapping

from ...three_js import ThreeClient
from ..config import BrowserServingConfig
from ..contracts import serving_result
from ._common import (
    DirectPlayBackend,
    DirectPlaySession,
    option_bool,
    option_value,
)


class ThreeJSBackend(DirectPlayBackend):
    engine_id = "three_js"
    display_name = "Three.js (Web)"
    streaming_transport = "three_js_http"
    default_mode = "dev_server"

    def default_project_path(self) -> Path | None:
        return self.config.three_project

    def status(self) -> dict[str, Any]:
        node_bin = shutil.which("node") or ""
        default_proj = self.default_project_path()
        project_ready = bool(default_proj and (default_proj / "package.json").is_file())
        return serving_result(
            "engine.status",
            engine=self.engine_id,
            ok=True,
            payload={
                "available": bool(node_bin) or project_ready,
                "node": node_bin,
                "default_project_path": str(default_proj) if default_proj else "",
                "project_ready": project_ready,
                "supported_modes": ["dev_server", "preview", "web"],
                "active_sessions": len(self._sessions),
            },
        )

    def create_session(self, request: Mapping[str, Any]) -> dict[str, Any]:
        raw_project = option_value(request, "project_path", "")
        project = (
            Path(str(raw_project)).expanduser().resolve()
            if raw_project
            else self.default_project_path()
        )
        if project is None:
            raise ValueError(
                "Three.js project_path is required (pass project_path or set A3GAME_THREE_PROJECT)"
            )
        if not (project / "package.json").is_file():
            raise FileNotFoundError(f"package.json not found in Three.js project: {project}")

        mode = str(option_value(request, "mode", self.default_mode) or "dev_server").strip().lower()
        if mode not in {"dev_server", "preview", "web"}:
            raise ValueError("Three.js mode must be 'dev_server' or 'preview'")
        build_path = str(option_value(request, "build_path", "") or "").strip()
        rebuild = option_bool(request, "rebuild", False)
        dry_run = option_bool(request, "dry_run", self.config.dry_run)
        wait_seconds = float(option_value(request, "wait_seconds", 30.0))

        slot, ports = self._allocate_slot_and_ports(
            host="127.0.0.1",
            check_socket=not dry_run,
        )
        http_port = ports["http"]
        session_id = self._new_session_id()

        if dry_run:
            session = DirectPlaySession(
                session_id=session_id,
                engine=self.engine_id,
                slot=slot,
                project_path=str(project),
                mode=mode,
                http_port=http_port,
                stream_url=f"http://{self.config.pixel_host}:{http_port}/",
                streaming_transport=self.streaming_transport,
                state="dry_run",
                build_path=build_path,
            )
            self._register_session(session)
            return serving_result(
                "sessions.create",
                engine=self.engine_id,
                ok=True,
                payload=session.to_dict(),
            )

        with ExitStack() as resources:
            client = ThreeClient(str(project))
            build_info: dict[str, Any] = {}
            resolved_build_path = build_path
            if mode in {"preview", "web"}:
                dist = (project / build_path).resolve() if build_path else project / "dist"
                if dist.is_file() and dist.name == "index.html":
                    dist = dist.parent
                if rebuild or not (dist / "index.html").is_file():
                    # Check builds are isolated. Package into a fresh session-owned directory.
                    staging = resources.enter_context(tempfile.TemporaryDirectory(prefix="three-web-"))
                    built = client.build.package(out=str(Path(staging) / "dist"))
                    build_info = dict(built)
                    if not built.get("ok"):
                        client.close()
                        return serving_result(
                            "sessions.create",
                            engine=self.engine_id,
                            ok=False,
                            payload={"build": build_info},
                            errors=[str(built.get("error") or "Three.js build failed")],
                        )
                    dist = Path(built["data"]["build_path"])
                resolved_build_path = str(dist)

            engine_options: dict[str, Any] = {"port": http_port}
            if mode in {"preview", "web"}:
                engine_options["build_path"] = resolved_build_path or "dist"

            resources.callback(client.close)
            started = client.runtime.launch(
                mode=mode,
                timeout=wait_seconds,
                engine_options=engine_options,
            )
            data = dict(started.get("data") or started)
            if not started.get("ok"):
                return serving_result(
                    "sessions.create",
                    engine=self.engine_id,
                    ok=False,
                    payload={"runtime": started},
                    errors=[str(started.get("error") or "Three.js server failed to start")],
                )

            handle = str(data.get("handle") or data.get("instance_id") or "")
            stream_url = str(data.get("url") or f"http://127.0.0.1:{http_port}/")
            if self.config.pixel_host not in {"127.0.0.1", "localhost"}:
                stream_url = f"http://{self.config.pixel_host}:{http_port}/"

            session = DirectPlaySession(
                session_id=session_id,
                engine=self.engine_id,
                slot=slot,
                project_path=str(project),
                mode=mode,
                http_port=http_port,
                stream_url=stream_url,
                streaming_transport=self.streaming_transport,
                state="ready" if data.get("http_ready") else "running",
                build_path=resolved_build_path,
                log_path=str(data.get("log") or ""),
                pid=int(data["pid"]) if data.get("pid") else None,
                details={"handle": handle, "build": build_info},
                cleanup_callbacks=[resources.pop_all().close],
            )
        self._register_session(session)
        return serving_result(
            "sessions.create",
            engine=self.engine_id,
            ok=True,
            payload=session.to_dict(),
        )


def create_three_js_backend(
    config: BrowserServingConfig | None = None,
) -> ThreeJSBackend:
    return ThreeJSBackend(config=config)
