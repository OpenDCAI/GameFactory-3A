"""Scaffold the Blender game entry point."""

from pathlib import Path

from ..common.shared import install_runtime
from . import native


def create_project(path: str, name: str = "", install_framework: bool = False,
                   install_dependencies: bool = True, timeout: float = 900) -> dict:
    """Blender has no project file; ``game.py`` is the entry point."""

    root = Path(path).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    game = root / "game.py"
    created = not game.exists()
    if created:
        source = Path(__file__).with_name("native_game.py").read_text(encoding="utf-8")
        with game.open("x", encoding="utf-8") as stream:
            stream.write(source)
    saves = (install_runtime(root, Path(__file__).with_name("saves") / "a3game_save.py", "a3game_save.py")
             if install_framework else {"status": "not_requested"})
    vfx = (install_runtime(root, Path(__file__).with_name("vfx") / "a3game_vfx.py", "a3game_vfx.py")
           if install_framework else {"status": "not_requested"})
    if install_framework:
        vfx["presets"] = [install_runtime(root, source, f"a3game_vfx_presets/{source.name}")
                          for source in sorted((Path(__file__).with_name("vfx") / "presets").glob("*.py"))]
    executable = native.blender()
    return {"ok": True, "project": str(root), "created": created,
            "entry_point": str(game), "save_runtime": saves, "vfx_runtime": vfx,
            "framework": {"status": "not_applicable",
                          "note": "Blender extends bpy, not an installed addon"},
            "blender": str(executable) if executable else None,
            "blender_available": executable is not None,
            "dependencies": {"status": "not_applicable"}}
