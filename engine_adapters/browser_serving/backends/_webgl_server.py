"""Serve a Unity WebGL build directory with WASM and gzip/brotli headers."""

from __future__ import annotations

import mimetypes
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


_ENCODINGS = {
    ".gz": "gzip",
    ".br": "br",
}

_MIME_OVERRIDES = {
    ".wasm": "application/wasm",
    ".js": "application/javascript",
    ".mjs": "application/javascript",
    ".data": "application/octet-stream",
    ".unityweb": "application/octet-stream",
    ".json": "application/json",
    ".symbols.json": "application/json",
}


class UnityWebGLHandler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        **{k: v for k, v in _MIME_OVERRIDES.items() if k.count(".") == 1},
    }

    def guess_type(self, path: str) -> str:
        lower = path.lower()
        for ext in _ENCODINGS:
            if lower.endswith(ext):
                path = path[: -len(ext)]
                lower = path.lower()
                break
        for suffix, mime in _MIME_OVERRIDES.items():
            if lower.endswith(suffix):
                return mime
        guessed, _ = mimetypes.guess_type(path)
        return guessed or "application/octet-stream"

    def end_headers(self) -> None:
        raw_path = self.path.split("?", 1)[0].split("#", 1)[0].lower()
        for ext, encoding in _ENCODINGS.items():
            if raw_path.endswith(ext):
                self.send_header("Content-Encoding", encoding)
                break
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit("Usage: _webgl_server.py <directory> <port> [host]")
    directory = str(Path(sys.argv[1]).expanduser().resolve())
    port = int(sys.argv[2])
    host = sys.argv[3] if len(sys.argv) > 3 else "127.0.0.1"
    with ThreadingHTTPServer(
        (host, port),
        partial(UnityWebGLHandler, directory=directory),
    ) as server:
        print(f"PORT={server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
