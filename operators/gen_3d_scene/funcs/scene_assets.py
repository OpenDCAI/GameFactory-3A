"""Legacy scene asset CLI and imports. New code uses ``funcs.load.scene_assets``."""

if __name__ == "__main__" and not __package__:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    __package__ = "operators.gen_3d_scene.funcs"

from .load.scene_assets import (
    CACHE_DIR, GAME_IDS, OUTPUT_ROOT, SCENE_ASSETS, SCENE_CATALOG_PATH,
    _SCENE_ROW_OPTIONAL, _SCENE_ROW_REQUIRED, _scene_entry,
    attribution_lines, download, fetch_scene_assets, find_projects, main, stage,
)

if __name__ == "__main__":
    main()
