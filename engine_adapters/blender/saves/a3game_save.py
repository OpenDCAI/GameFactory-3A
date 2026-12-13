"""Persist progress provided by the game under the Blender user profile."""

import json
import os
import re
import tempfile
from pathlib import Path

import bpy

_FORMAT = "a3game.save.v1"
_NAME = re.compile(r"[a-z0-9_-]{1,48}")


class SaveSlots:
    def __init__(self, game_id: str):
        self._game_id = self._valid_name(game_id)

    @staticmethod
    def _valid_name(value: str) -> str:
        if not isinstance(value, str) or not _NAME.fullmatch(value):
            raise ValueError("Use 1–48 lowercase letters, digits, underscores or hyphens")
        return value

    def _path(self, slot: str) -> Path:
        directory = bpy.utils.user_resource("DATAFILES")
        if not directory:
            raise OSError("Blender user data directory is unavailable")
        return Path(directory) / "a3game_saves" / self._game_id / (self._valid_name(slot) + ".json")

    def save(self, slot: str, state: dict, version: int = 1) -> None:
        path = self._path(slot)
        if not isinstance(state, dict) or type(version) is not int or not 1 <= version <= 2147483647:
            raise ValueError("Save requires a JSON object and a positive integer version")
        serialized = json.dumps({"format": _FORMAT, "version": version, "state": state},
                                ensure_ascii=False, allow_nan=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", mode="w",
                                         encoding="utf-8", delete=False) as staging:
            temporary = Path(staging.name)
            try:
                staging.write(serialized)
                staging.flush()
                staging.close()
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)

    def load(self, slot: str) -> dict | None:
        try:
            text = self._path(slot).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        document = json.loads(text)
        if (not isinstance(document, dict) or document.get("format") != _FORMAT
                or not isinstance(document.get("state"), dict) or type(document.get("version")) is not int
                or not 1 <= document["version"] <= 2147483647):
            raise ValueError(f"Invalid save: {slot}")
        # Python's JSON parser accepts NaN and Infinity by default. The writer does not.
        json.dumps(document["state"], allow_nan=False)
        return {"version": document["version"], "state": document["state"]}
