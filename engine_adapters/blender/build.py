"""Blender has no build step; it renders or plays in-process."""


def build_game(path: str, mode: str = "check", preset: str = "", output: str = "",
               timeout: float = 900) -> dict:
    return {"ok": False, "unsupported": True, "mode": mode, "artifacts": [],
            "diagnostics": [],
            "error": "Blender has no build step. Run the game with run_game or record "
                     "a take with playtest; both drive Blender directly."}
