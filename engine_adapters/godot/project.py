"""Create the minimal project and install the bundled editor addon."""

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from ..common.shared import install_runtime
from .native import project_path

_ADDON = Path(__file__).with_name("plugin") / "A3GamePlayable"
_SAVE_RUNTIME = Path(__file__).with_name("saves") / "save_slots.gd"
_PLUGIN = '"res://addons/a3game_playable/plugin.cfg"'


def _enable_addon(text: str) -> str:
    section, key = "editor_plugins", "enabled"
    value = f"PackedStringArray({_PLUGIN})"
    header = re.search(rf"(?m)^\[{re.escape(section)}\][ \t]*(?:;[^\n]*)?$", text)
    if not header:
        return text.rstrip() + f"\n\n[{section}]\n\n{key}={value}\n"
    following = re.search(r"(?m)^\[", text[header.end():])
    end = header.end() + following.start() if following else len(text)
    body = text[header.end():end]
    entry = re.search(rf"(?m)^([ \t]*{re.escape(key)}[ \t]*=[ \t]*)([^\n]*)", body)
    if not entry:
        return text[:end].rstrip() + f"\n{key}={value}\n\n" + text[end:]
    old = entry[2].strip()
    array = re.fullmatch(r"PackedStringArray\((.*)\)\s*(?:;.*)?", old)
    if not array:
        raise ValueError("Cannot merge [editor_plugins] enabled in project.godot")
    if _PLUGIN in re.findall(r'"(?:[^"\\]|\\.)*"', array[1]):
        return text
    inner = array[1].strip()
    suffix = old[array.end(1) + 1:]
    value = f"PackedStringArray({inner + ', ' if inner else ''}{_PLUGIN}){suffix}"
    return text[:header.end() + entry.start(2)] + value + text[header.end() + entry.end(2):]


def create_project(path: str, name: str = "", install_framework: bool = False) -> dict:
    root = project_path(path, existing=False)
    root.mkdir(parents=True, exist_ok=True)
    config = root / "project.godot"
    created = False
    if not config.exists():
        scene = root / "main.tscn"
        if not scene.exists():
            with scene.open("x", encoding="utf-8") as file:
                file.write('[gd_scene format=3]\n\n[node name="Main" type="Node2D"]\n')
        with config.open("x", encoding="utf-8") as file:
            file.write('config_version=5\n\n[application]\n\n'
                       f'config/name={json.dumps(name or root.name, ensure_ascii=False)}\n'
                       'run/main_scene="res://main.tscn"\n'
                       'run/flush_stdout_on_print=true\n\n[rendering]\n\n'
                       'textures/vram_compression/import_etc2_astc=true\n'
                       'renderer/rendering_method="gl_compatibility"\n'
                       'renderer/rendering_method.mobile="gl_compatibility"\n')
        created = True
    addon = root / "addons" / "a3game_playable"
    if not install_framework:
        return {"ok": True, "project": str(root), "created": created,
                "framework": {"status": "not_requested"}, "save_runtime": {"status": "not_requested"},
                "vfx_runtime": {"status": "not_requested"}}
    if config.is_symlink() or addon.parent.is_symlink() or addon.is_symlink():
        raise ValueError("Linked project configuration or framework directory")
    text = config.read_bytes().decode("utf-8")
    updated = _enable_addon(text)
    files = sorted(file.name for file in _ADDON.iterdir() if file.is_file())
    had_addon = addon.exists()
    if had_addon:
        conflicts = [name for name in files if (addon / name).is_symlink()
                     or not (addon / name).is_file()
                     or (addon / name).read_bytes() != (_ADDON / name).read_bytes()]
        if conflicts:
            return {"ok": False, "project": str(root), "created": created,
                    "framework": {"status": "conflict", "files": conflicts},
                    "error": "Existing framework files differ from the bundled addon"}
    else:
        addon.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".a3game-addon-", dir=addon.parent) as staging:
            copied = Path(staging) / addon.name
            shutil.copytree(_ADDON, copied)
            copied.rename(addon)
    if updated != text:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as file:
            file.write(updated)
        try:
            os.chmod(file.name, config.stat().st_mode & 0o777)
            os.replace(file.name, config)
        finally:
            Path(file.name).unlink(missing_ok=True)
    status = "installed" if not had_addon else "enabled" if updated != text else "already_installed"
    saves = install_runtime(root, _SAVE_RUNTIME, "addons/a3game_save/save_slots.gd")
    return {"ok": True, "project": str(root), "created": created,
            "save_runtime": saves,
            "vfx_runtime": {"status": status, "path": "addons/a3game_playable/media_director.gd"},
            "framework": {"status": status, "path": str(addon), "files": files,
                          "project_config_changed": updated != text}}
