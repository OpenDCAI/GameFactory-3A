"""Give older Blender game scripts the migrated gameplay runtime."""

import importlib
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

from . import game


@contextmanager
def game_imports(entry: Path):
    # Older scripts check the old repository layout before importing the game
    # helpers. Provide that marker in the Blender process without a legacy tree.
    legacy = "engine_adapters.blender.game"
    source = entry.read_text(encoding="utf-8")
    if legacy not in source:
        yield
        return
    with tempfile.TemporaryDirectory(prefix="a3-blender-imports-") as directory:
        marker = Path(directory, *legacy.split("."))
        marker.mkdir(parents=True)
        packages = legacy.split(".")
        previous = os.environ.get("GAMEFACTORY3A_ROOT")
        aliases = {}
        for index in range(1, len(packages)):
            name = ".".join(packages[:index])
            module = ModuleType(name)
            module.__path__ = [str(Path(directory, *packages[:index]))]
            aliases[name] = module
        aliases[legacy] = game
        for name in game.__all__:
            aliases[f"{legacy}.{name}"] = importlib.import_module(f"{game.__name__}.{name}")
        saved = {name: sys.modules.get(name) for name in aliases}
        sys.modules.update(aliases)
        os.environ["GAMEFACTORY3A_ROOT"] = directory
        try:
            yield
        finally:
            for name, module in saved.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module
            if directory in sys.path:
                sys.path.remove(directory)
            if previous is None:
                os.environ.pop("GAMEFACTORY3A_ROOT", None)
            else:
                os.environ["GAMEFACTORY3A_ROOT"] = previous
