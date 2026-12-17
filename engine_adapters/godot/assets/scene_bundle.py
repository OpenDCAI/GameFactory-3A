"""Stage a Godot scene directory under its own res:// prefix."""

import json
import posixpath
import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath

from ..native import resource_path

_TEXT = {".tscn", ".tres", ".gd", ".gdshader", ".gdshaderinc"}
_PROJECT_FILES = {"project.godot", "export_presets.cfg"}
_ROOTED = re.compile(r'"res://(?:[^"\\\n]|\\.)+"')
_EXT_PATH = re.compile(r'(?<=\bpath=)"(?:[^"\\\n]|\\.)+"')
_UID = re.compile(r'\s+uid="uid://[^"\n]+"')


def _files(source: Path) -> list[Path]:
    files = []
    for item in sorted(source.iterdir()):
        if item.name.startswith(".") or item.name in _PROJECT_FILES or item.suffix in {".uid", ".import"}:
            continue
        if item.is_symlink():
            raise ValueError(f"Scene bundle must not contain symbolic links: {item}")
        if item.is_dir():
            files.extend(_files(item))
        elif item.is_file():
            files.append(item)
        else:
            raise ValueError(f"Scene bundle must contain only regular files and directories: {item}")
    return files


def _relocate(text: str, relative: str, files: dict[str, Path], prefix: str) -> str:
    def rooted(match: re.Match) -> str:
        value = json.loads(match[0]).removeprefix("res://")
        return json.dumps(f"{prefix}/{value}", ensure_ascii=False) if value in files else match[0]

    if files[relative].suffix.lower() not in {".tscn", ".tres"}:
        return _ROOTED.sub(rooted, text)

    def external(match: re.Match) -> str:
        value = json.loads(match[0])
        if value.startswith("res://"):
            resolved = value.removeprefix("res://")
        else:
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(relative), value))
        if resolved not in files:
            raise ValueError(f"Scene bundle dependency {value!r} from {relative} is missing or outside the bundle")
        return json.dumps(f"{prefix}/{resolved}", ensure_ascii=False)

    lines = []
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("[ext_resource "):
            line = _UID.sub("", _EXT_PATH.sub(external, line))
        elif line.lstrip().startswith(("[gd_scene ", "[gd_resource ")):
            line = _UID.sub("", line)
        else:
            line = _ROOTED.sub(rooted, line)
        lines.append(line)
    return "".join(lines)


def plan_scene_bundle(root: Path, source: Path, entrypoint: str = "") -> tuple[Path, dict, str]:
    if source.is_symlink():
        raise ValueError(f"Scene bundle must not be a symbolic link: {source}")
    source = source.resolve()
    base = resource_path(root, "res://assets/imported/scene")
    if base.resolve().is_relative_to(source):
        raise ValueError("Scene bundle must not contain the destination asset directory")
    files = {path.relative_to(source).as_posix(): path for path in _files(source)}
    if entrypoint:
        entry = PurePosixPath(entrypoint)
        if entry.is_absolute() or ".." in entry.parts or "\\" in entrypoint or entry.suffix.lower() != ".tscn":
            raise ValueError("Scene bundle entrypoint must be a bundle-relative .tscn path")
        chosen = entry.as_posix()
        if chosen not in files:
            raise ValueError(f"Scene bundle entrypoint not found: {entrypoint}")
    else:
        scenes = [name for name in files if name.lower().endswith(".tscn")]
        if len(scenes) != 1:
            raise ValueError(f"Scene bundle contains {len(scenes)} .tscn files; specify options.entrypoint")
        chosen = scenes[0]
    return base, files, chosen


def stage_scene_bundle(root: Path, source: Path, entrypoint: str = "") -> tuple[Path, Path, list[str]]:
    base, files, chosen = plan_scene_bundle(root, source, entrypoint)
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="scene-", dir=base))
    prefix = "res://" + folder.relative_to(root).as_posix()
    try:
        for relative, path in files.items():
            dest = folder / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix.lower() in _TEXT:
                text = path.read_text(encoding="utf-8")
                dest.write_text(_relocate(text, relative, files, prefix), encoding="utf-8")
            else:
                shutil.copy2(path, dest)
    except (OSError, ValueError):
        shutil.rmtree(folder)
        raise
    return folder, folder / chosen, [str(folder / name) for name in files]
