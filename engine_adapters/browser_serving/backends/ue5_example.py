"""UE5 Pixel Streaming direct-play backend powered by simplified engine_adapters.ue5."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ...common import shared
from ...ue5 import native as ue_native
from ..config import BrowserServingConfig
from ..contracts import serving_result
from ._common import (
    DirectPlayBackend,
    DirectPlaySession,
    option_bool,
    option_value,
    wait_for_http,
)
from ._pixel_streaming import start_signalling_server


def _pixel_stream_url(base_url: str) -> str:
    parts = urlsplit(base_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.setdefault("AutoPlayVideo", "true")
    query.setdefault("AutoConnect", "true")
    query.setdefault("HoveringMouse", "true")
    query.setdefault("MatchViewportRes", "true")
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )


class UE5Backend(DirectPlayBackend):
    engine_id = "ue5"
    display_name = "Unreal Engine 5 (Pixel Streaming)"
    streaming_transport = "pixel_streaming"
    default_mode = "game"

    def default_project_path(self) -> Path | None:
        return self.config.ue_project

    def _resolved_ue_root(self) -> Path | None:
        if self.config.ue_root and self.config.ue_root.is_dir():
            return self.config.ue_root
        return ue_native.ue_root()

    def status(self) -> dict[str, Any]:
        engine_root = self._resolved_ue_root()
        editor = ue_native.editor(engine_root)
        default_proj = self.default_project_path()
        uproject = ue_native.project_file(default_proj) if default_proj and default_proj.is_dir() else (
            default_proj if default_proj and default_proj.suffix.lower() == ".uproject" and default_proj.is_file() else None
        )
        return serving_result(
            "engine.status",
            engine=self.engine_id,
            ok=True,
            payload={
                "available": bool(editor),
                "ue_root": str(engine_root) if engine_root else "",
                "ue_editor": str(editor) if editor else "",
                "default_project_path": str(default_proj) if default_proj else "",
                "project_ready": uproject is not None,
                "supported_modes": ["game", "player"],
                "active_sessions": len(self._sessions),
            },
        )

    def create_session(self, request: Mapping[str, Any]) -> dict[str, Any]:
        raw_project = option_value(request, "project_path", "")
        raw_build = option_value(request, "build_path", "")
        mode = str(option_value(request, "mode", self.default_mode) or "game").strip().lower()
        if mode not in {"game", "player"}:
            raise ValueError("UE5 browser mode must be 'game' or 'player'")

        project_input = (
            Path(str(raw_project)).expanduser().resolve()
            if raw_project
            else self.default_project_path()
        )
        if project_input is None:
            raise ValueError(
                "UE5 project_path is required (pass project_path or set A3GAME_UE_PROJECT)"
            )
        project_root = ue_native.project_root(str(project_input))

        engine_root = self._resolved_ue_root()
        map_path = str(option_value(request, "map_path", self.config.preview_map) or "").strip()
        render_offscreen = option_bool(request, "render_offscreen", self.config.render_offscreen)
        res_x = int(option_value(request, "width", 1280))
        res_y = int(option_value(request, "height", 720))
        dry_run = option_bool(request, "dry_run", self.config.dry_run)

        slot, ports = self._allocate_slot_and_ports(
            host=self.config.pixel_host,
            extra_offsets={
                "streamer": self.config.base_pixel_streamer_port,
                "sfu": self.config.base_pixel_sfu_port,
            },
            check_socket=not dry_run,
        )
        http_port = ports["http"]
        streamer_port = ports["streamer"]
        sfu_port = ports["sfu"]
        session_id = self._new_session_id()
        pixel_url = f"http://{self.config.pixel_host}:{http_port}/player.html"
        stream_url = _pixel_stream_url(pixel_url)

        if mode == "player":
            candidate = (
                Path(str(raw_build)).expanduser()
                if raw_build
                else self.config.ue_build_path
            )
            if candidate is None:
                raise ValueError(
                    "UE5 mode='player' requires build_path (or A3GAME_UE_BUILD_PATH)"
                )
            resolved_build = (project_root / candidate).resolve()
            executable = ue_native.player_executable(resolved_build) if not dry_run else resolved_build
            command = [str(executable)]
            build_path_str = str(resolved_build)
        else:
            uproject = ue_native.project_file(project_root)
            if uproject is None:
                raise FileNotFoundError(f"No .uproject file found under {project_root}")
            editor = ue_native.editor(engine_root)
            if editor is None and not dry_run:
                raise FileNotFoundError(
                    "UnrealEditor binary not found; set A3GAME_UE_ROOT or A3GAME_UE_EDITOR"
                )
            command = [str(editor or "UnrealEditor"), str(uproject)]
            if map_path:
                command.append(map_path)
            command.append("-game")
            build_path_str = ""

        command.extend(
            [
                f"-PixelStreamingURL=ws://{self.config.pixel_host}:{streamer_port}",
                "-PixelStreamingHideCursor=false",
                "-AllowPixelStreamingCommands",
                "-windowed",
                f"-ResX={res_x}",
                f"-ResY={res_y}",
                "-stdout",
                "-FullStdOutLogOutput",
                "-AudioMixer",
            ]
        )
        if render_offscreen:
            command.append("-RenderOffScreen")

        if dry_run:
            session = DirectPlaySession(
                session_id=session_id,
                engine=self.engine_id,
                slot=slot,
                project_path=str(project_root),
                mode=mode,
                http_port=http_port,
                stream_url=stream_url,
                streaming_transport=self.streaming_transport,
                state="dry_run",
                build_path=build_path_str,
                extra_ports={"streamer": streamer_port, "sfu": sfu_port},
                details={"command": command, "pixel_streaming_url": pixel_url},
            )
            self._register_session(session)
            return serving_result(
                "sessions.create",
                engine=self.engine_id,
                ok=True,
                payload=session.to_dict(),
            )

        if engine_root is None:
            raise FileNotFoundError(
                "UE5 engine root is required for Pixel Streaming SignallingWebServer "
                "(set A3GAME_UE_ROOT)"
            )

        signalling_proc = start_signalling_server(
            engine_root,
            http_port=http_port,
            streamer_port=streamer_port,
            sfu_port=sfu_port,
            use_frontend=self.config.pixel_use_frontend,
        )
        if not wait_for_http(
            pixel_url,
            timeout=self.config.pixel_start_timeout,
            process=signalling_proc,
        ):
            shared.terminate(signalling_proc)
            return serving_result(
                "sessions.create",
                engine=self.engine_id,
                ok=False,
                payload={"pixel_streaming_url": pixel_url},
                errors=[
                    f"UE5 Pixel Streaming signalling server did not become ready at {pixel_url}"
                ],
            )

        evidence = ue_native.evidence_dir(project_root, "browser-pixel-streaming")
        log_path = evidence / f"ue-{session_id}.log"
        command.append(f"-AbsLog={log_path}")
        process_log = evidence / f"ue-{session_id}.process.log"
        with process_log.open("wb") as stream:
            ue_proc = subprocess.Popen(
                command,
                cwd=str(project_root),
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                **shared.spawn_kwargs(),
            )

        session = DirectPlaySession(
            session_id=session_id,
            engine=self.engine_id,
            slot=slot,
            project_path=str(project_root),
            mode=mode,
            http_port=http_port,
            stream_url=stream_url,
            streaming_transport=self.streaming_transport,
            state="ready",
            build_path=build_path_str,
            log_path=str(log_path),
            pid=ue_proc.pid,
            extra_ports={"streamer": streamer_port, "sfu": sfu_port},
            details={
                "pixel_streaming_url": pixel_url,
                "signalling_pid": signalling_proc.pid,
                "process_log": str(process_log),
                "command": command,
            },
            processes=[ue_proc, signalling_proc],
        )
        self._register_session(session)
        return serving_result(
            "sessions.create",
            engine=self.engine_id,
            ok=True,
            payload=session.to_dict(),
        )


UE5ExampleBackend = UE5Backend


def create_ue5_backend(
    config: BrowserServingConfig | None = None,
) -> UE5Backend:
    return UE5Backend(config=config)


create_ue5_example_backend = create_ue5_backend
