"""Start a project entry point inside Blender with the adapter on sys.path."""

import os
import runpy
import sys
import traceback
from pathlib import Path

import bpy


def launch(game: Path, argv: list[str]) -> None:
    from engine_adapters.blender.game_entry import game_imports

    previous = sys.argv
    bytecode = sys.dont_write_bytecode
    sys.argv = argv
    sys.dont_write_bytecode = True
    try:
        with game_imports(game):
            runpy.run_path(str(game), run_name="__main__")
    finally:
        sys.dont_write_bytecode = bytecode
        sys.argv = previous


if __name__ == "__main__":
    arguments = sys.argv[:]
    game = Path(arguments.pop(arguments.index("--") + 1)).resolve()
    sys.path[:0] = [str(game.parent), str(Path(__file__).resolve().parents[2])]
    if bpy.app.background:
        launch(game, arguments)
    else:
        def start_after_window():
            try:
                launch(game, arguments)
            except Exception:
                traceback.print_exc()
                sys.stderr.flush()
                os._exit(1)
            return None

        bpy.app.timers.register(start_after_window, first_interval=0.1)
