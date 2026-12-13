"""Blender: script entry point, process control, and offline recording.

Blender has no project file and no build step. ``create_project`` scaffolds a
``game.py`` entry point; the rest of the tools that need a compiled game report
``unsupported`` rather than pretending.
"""

import shutil
from pathlib import Path

from ..common import shared


def blender(configured: str = "") -> Path | None:
    if configured:
        path = Path(configured).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"Blender executable does not exist: {path}")
        return path
    binary = shared.executable(("blender",), "A3GAME_BLENDER", "BLENDER")
    application = Path("/Applications/Blender.app/Contents/MacOS/Blender")
    return binary or (application if application.is_file() else None)


def project_root(path: str, *, existing: bool = True) -> Path:
    root = Path(path).expanduser().resolve()
    if root.is_file() and root.suffix == ".py":
        root = root.parent
    if existing and not (root / "game.py").is_file():
        raise ValueError(f"game.py not found in {root}")
    return root
