"""Godot 4 direct-play backend powered by simplified engine_adapters.godot."""

from __future__ import annotations

import shutil
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Mapping

from ...godot import GodotClient
from ...godot import native as godot_native
from ...godot.build import build_game as godot_build_game
from ..config import BrowserServingConfig
from ..contracts import serving_result
from ._common import (
    DirectPlayBackend,
    DirectPlaySession,
    option_bool,
    option_value,
)


def _resolve_web_entry(candidate: Path) -> Path | None:
    resolved = candidate.expanduser().resolve()
    if resolved.is_file() and resolved.suffix.lower() == ".html":
        return resolved
    if resolved.is_dir():
        index_html = resolved / "index.html"
        if index_html.is_file():
            return index_html
        htmls = sorted(resolved.glob("*.html"))
        if htmls:
            return htmls[0]
    return None


def _is_valid_godot_web_entry(html_entry: Path | None) -> bool:
    if html_entry is None or not html_entry.is_file():
        return False
    return all(html_entry.with_suffix(ext).is_file() for ext in (".js", ".wasm", ".pck"))


def _web_build_is_stale(project: Path, html_entry: Path) -> bool:
    try:
        built_mtime = html_entry.stat().st_mtime
    except OSError:
        return True
    skip_dirs = {".godot", ".a3game", ".git", "builds", "build"}
    for path in project.rglob("*"):
        if any(part in skip_dirs for part in path.relative_to(project).parts):
            continue
        if path.is_file() and path.suffix.lower() in {
            ".godot",
            ".gd",
            ".tscn",
            ".scn",
            ".tres",
            ".res",
            ".cfg",
            ".glb",
            ".gltf",
            ".png",
            ".wav",
            ".ogg",
        }:
            try:
                if path.stat().st_mtime > built_mtime:
                    return True
            except OSError:
                continue
    return False


class GodotBackend(DirectPlayBackend):
    engine_id = "godot"
    display_name = "Godot 4 (Web)"
    streaming_transport = "godot_web_http"
    default_mode = "web"

    def default_project_path(self) -> Path | None:
        return self.config.godot_project

    def status(self) -> dict[str, Any]:
        default_proj = self.default_project_path()
        godot_bin = ""
        if self.config.godot_executable and self.config.godot_executable.is_file():
            godot_bin = str(self.config.godot_executable)
        else:
            try:
                if default_proj and (default_proj / "project.godot").is_file():
                    godot_bin = godot_native.godot_command(default_proj)[0]
                else:
                    godot_bin = shutil.which("godot4") or shutil.which("godot") or ""
            except Exception:
                godot_bin = shutil.which("godot4") or shutil.which("godot") or ""
        project_ready = bool(default_proj and (default_proj / "project.godot").is_file())
        web_entry = (
            _resolve_web_entry(self.config.godot_web_build)
            if self.config.godot_web_build
            else None
        )
        return serving_result(
            "engine.status",
            engine=self.engine_id,
            ok=True,
            payload={
                "available": bool(godot_bin) or _is_valid_godot_web_entry(web_entry),
                "godot_executable": godot_bin,
                "default_project_path": str(default_proj) if default_proj else "",
                "project_ready": project_ready,
                "web_build_ready": _is_valid_godot_web_entry(web_entry),
                "web_preset": self.config.godot_web_preset,
                "supported_modes": ["web"],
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
                "Godot project_path is required (pass project_path or set A3GAME_GODOT_PROJECT)"
            )
        if not (project / "project.godot").is_file():
            raise FileNotFoundError(f"project.godot not found in Godot project: {project}")

        raw_build = option_value(request, "build_path", "")
        preset = str(
            option_value(request, "preset", self.config.godot_web_preset) or "Web"
        ).strip()
        export_mode = str(option_value(request, "config", "release") or "release").strip().lower()
        if export_mode not in {"debug", "release"}:
            raise ValueError("Godot export config must be 'release' or 'debug'")
        rebuild = option_bool(request, "rebuild", False)
        dry_run = option_bool(request, "dry_run", self.config.dry_run)
        wait_seconds = float(option_value(request, "wait_seconds", 30.0))

        slot, ports = self._allocate_slot_and_ports(
            host="127.0.0.1",
            check_socket=not dry_run,
        )
        http_port = ports["http"]
        session_id = self._new_session_id()

        explicit_entry = (
            _resolve_web_entry(Path(str(raw_build)))
            if raw_build
            else (
                _resolve_web_entry(self.config.godot_web_build)
                if self.config.godot_web_build
                else None
            )
        )
        managed_dir = project / ".a3game" / "browser_serving" / "web"
        managed_entry = managed_dir / "index.html"
        target_entry = explicit_entry or managed_entry

        if dry_run:
            session = DirectPlaySession(
                session_id=session_id,
                engine=self.engine_id,
                slot=slot,
                project_path=str(project),
                mode="web",
                http_port=http_port,
                stream_url=f"http://{self.config.pixel_host}:{http_port}/{target_entry.name}",
                streaming_transport=self.streaming_transport,
                state="dry_run",
                build_path=str(target_entry),
                details={"preset": preset, "config": export_mode},
            )
            self._register_session(session)
            return serving_result(
                "sessions.create",
                engine=self.engine_id,
                ok=True,
                payload=session.to_dict(),
            )

        with ExitStack() as resources:
            build_info: dict[str, Any] = {}
            needs_export = rebuild or not _is_valid_godot_web_entry(target_entry)
            if not needs_export and explicit_entry is None:
                needs_export = _web_build_is_stale(project, target_entry)

            if needs_export:
                # External entries and previous exports are read-only, even when incomplete.
                staging = resources.enter_context(tempfile.TemporaryDirectory(prefix="godot-web-"))
                target_entry = Path(staging) / "index.html"
                built = godot_build_game(
                    str(project),
                    mode=export_mode,
                    preset=preset,
                    output=str(target_entry),
                    timeout=300,
                )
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
                                or f"Godot Web export failed (preset={preset!r})"
                            )
                        ],
                    )

            if not _is_valid_godot_web_entry(target_entry):
                raise FileNotFoundError(
                    f"Godot Web export missing .html/.js/.wasm/.pck at {target_entry}"
                )

            client = resources.enter_context(GodotClient(str(project)))
            started = client.runtime.launch(
                mode="web",
                timeout=wait_seconds,
                engine_options={"build_path": str(target_entry), "port": http_port},
            )
            data = dict(started.get("data") or started)
            if not started.get("ok") or data.get("status") not in {"ready", "running"}:
                return serving_result(
                    "sessions.create",
                    engine=self.engine_id,
                    ok=False,
                    payload={"runtime": started, "build": build_info},
                    errors=[str(started.get("error") or "Godot Web HTTP server failed to start")],
                )

            handle = str(data.get("handle") or data.get("instance_id") or "")
            stream_url = str(
                data.get("url")
                or f"http://localhost:{http_port}/{target_entry.name}"
            )
            if self.config.pixel_host not in {"127.0.0.1", "localhost"}:
                stream_url = f"http://{self.config.pixel_host}:{http_port}/{target_entry.name}"

            session = DirectPlaySession(
                session_id=session_id,
                engine=self.engine_id,
                slot=slot,
                project_path=str(project),
                mode="web",
                http_port=http_port,
                stream_url=stream_url,
                streaming_transport=self.streaming_transport,
                state=str(data.get("status") or "ready"),
                build_path=str(target_entry),
                log_path=str(data.get("log") or ""),
                pid=int(data["pid"]) if data.get("pid") else None,
                details={"handle": handle, "preset": preset, "build": build_info},
                cleanup_callbacks=[resources.pop_all().close],
            )
        self._register_session(session)
        return serving_result(
            "sessions.create",
            engine=self.engine_id,
            ok=True,
            payload=session.to_dict(),
        )


GodotExampleBackend = GodotBackend


def create_godot_backend(
    config: BrowserServingConfig | None = None,
) -> GodotBackend:
    return GodotBackend(config=config)


create_godot_example_backend = create_godot_backend
