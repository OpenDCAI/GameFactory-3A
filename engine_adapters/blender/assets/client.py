"""Place an asset and persist Blender’s native readback in a .blend library."""

import json
import shutil
from pathlib import Path

from ...common import shared
from ...common.assets import place, source_file
from .. import native

SUFFIXES = {
    "model": {".fbx", ".glb", ".gltf", ".obj", ".blend", ".ply"},
    "avatar": {".fbx", ".glb", ".gltf", ".blend"},
    "prop": {".fbx", ".glb", ".gltf", ".obj", ".blend", ".ply"},
    "static_mesh": {".fbx", ".glb", ".gltf", ".obj", ".blend", ".ply"},
    "scene": {".fbx", ".glb", ".gltf", ".blend"},
    "environment": {".fbx", ".glb", ".gltf", ".blend"},
    "motion": {".fbx", ".bvh", ".blend", ".glb", ".gltf"},
    "point_cloud": {".ply"},
    "material": {".png", ".jpg", ".jpeg", ".exr"},
    "texture": {".png", ".jpg", ".jpeg", ".exr", ".hdr"},
    "audio": {".wav", ".ogg", ".mp3", ".flac"},
    "cg_video": {".mp4", ".mov", ".webm"},
}
DESTINATIONS = {
    "model": "assets/models", "avatar": "assets/avatars", "prop": "assets/props",
    "static_mesh": "assets/props", "scene": "assets/scenes",
    "environment": "assets/scenes", "motion": "assets/motions",
    "point_cloud": "assets/point_clouds",
    "material": "assets/materials", "texture": "assets/textures",
    "audio": "assets/audio", "cg_video": "assets/video",
}
_ALIASES = {"object": "prop", "animation": "motion", "mesh": "static_mesh", "world": "scene"}


def _kind(asset_type: str) -> str:
    value = str(asset_type or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _ALIASES.get(value, value)


def import_asset(path: str, source: str | dict, asset_type: str = "model",
                 timeout: float = 900, *, options: dict | None = None) -> dict:
    shared.checked_options(options)
    root = native.project_root(path)
    kind = _kind(asset_type)
    if kind not in SUFFIXES:
        raise ValueError(f"Unsupported Blender asset type {asset_type!r}; "
                         f"supported: {', '.join(sorted(SUFFIXES))}")
    origin = source_file(source, kind)
    if origin.suffix.lower() not in SUFFIXES[kind]:
        raise ValueError(f"{kind} accepts {', '.join(sorted(SUFFIXES[kind]))}; "
                         f"got {origin.suffix or '<none>'}")
    target, placement = place(origin, root / DESTINATIONS[kind], root)
    relative = target.relative_to(root).as_posix()
    staged = {"ok": True, "mode": "staged", "placement": placement, "resource_id": relative,
              "path": str(target), "asset_type": kind,
              "artifacts": [{"type": kind, "path": str(target), "state": "staged", "resource_id": relative}]}
    executable = native.blender()
    if executable is None:
        return staged | {"not_verified": True, "note": "Blender executable was not found; set A3GAME_BLENDER"}
    evidence = shared.evidence_dir(root, "import")
    build = evidence / "imported.blend"
    report_path = evidence / "asset.json"
    process = shared.execute(
        [str(executable), "--background", "--python-exit-code", "1", "--python",
         str(Path(__file__).with_name("import_asset.py")), "--", str(target), str(build), kind, str(report_path)],
        cwd=root, log=evidence / "import.log", timeout=timeout,
    )
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
    if kind in {"audio", "cg_video"} and process["ok"] and report.get("ok"):
        return staged | process | {"mode": "native_media_import", "readback": report,
                                   "artifacts": [staged["artifacts"][0] | {"state": "verified"}]}
    if not process["ok"] or not report.get("ok") or not build.is_file():
        return staged | process | {"ok": False, "error": report.get("error") or "Blender native import failed; see log"}
    destination = target.with_name(target.name + ".imported.blend")
    if destination.is_symlink():
        raise ValueError(f"Blender library destination is a symbolic link: {destination}")
    shutil.move(build, destination)
    resource = destination.relative_to(root).as_posix()
    imported = {"type": kind, "path": str(destination), "state": "imported", "resource_id": resource}
    return staged | process | {"mode": "native_import", "resource_id": resource,
                               "readback": report | {"native_path": str(destination)},
                               "artifacts": staged["artifacts"] + [imported]}


def bind_asset(path: str, resource_id: str, target: str, kind: str = "",
               options: dict | None = None, timeout: float = 900) -> dict:
    root = native.project_root(path)
    resolved = _kind(kind or "pbr_material")
    resolved = "pbr_material" if resolved == "pbr" else resolved
    if resolved not in {"motion", "pbr_material", "audio", "cg_video"}:
        return {"ok": False, "unsupported": True, "error": f"Blender cannot bind {resolved}", "artifacts": []}
    scene_path, _, object_name = target.partition("::")
    scene = (root / scene_path).resolve()
    source = (root / resource_id).resolve()
    if not object_name:
        raise ValueError("Blender binding needs target=<project scene.blend>::<object name>")
    source_types = SUFFIXES[resolved] if resolved in {"audio", "cg_video"} else {".blend"}
    for file, allowed in ((scene, {".blend"}), (source, source_types)):
        if not file.is_relative_to(root) or file.suffix.lower() not in allowed or not file.is_file():
            raise ValueError(f"Expected a project file of type {', '.join(sorted(allowed))}: {file}")
    executable = native.blender()
    if executable is None:
        return {"ok": False, "not_verified": True, "error": "Set A3GAME_BLENDER to run native binding"}
    config = options or {}
    node = config.get("node", "")
    if resolved == "cg_video" and (not isinstance(node, str) or not node.strip()):
        raise ValueError("Blender CG binding needs options.node naming an Image Texture in the target's active material")
    slot = config.get("slot", 0)
    if type(slot) is not int or slot < 0:
        raise ValueError("options.slot must be a nonnegative integer")
    # A same-directory stage preserves Blender's resolution of // paths. Only
    # publish after bpy reopens the staged file and confirms the assignment.
    evidence = shared.evidence_dir(root, "bind")
    staged = scene.with_name(f".{scene.stem}-{evidence.name}.blend")
    request = evidence / "binding.json"
    report_path = evidence / "readback.json"
    request.write_text(json.dumps({"source": str(source), "scene": str(scene), "output": str(staged),
                                   "object": object_name, "kind": resolved, "slot": slot, "node": node,
                                   "name": config.get("clip" if resolved == "motion" else "material", "")}),
                       encoding="utf-8")
    try:
        process = shared.execute(
            [str(executable), "--background", "--python-exit-code", "1", "--python",
             str(Path(__file__).with_name("bind_asset.py")), "--", str(request), str(report_path)],
            cwd=root, log=evidence / "bind.log", timeout=timeout,
        )
        readback = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
        if not process["ok"] or not readback.get("readback") or not staged.is_file():
            return process | {"ok": False, "error": readback.get("error") or "Blender did not verify the binding"}
        staged.replace(scene)
        return process | {"ok": True, "readback": readback, "target": target, "resource_id": resource_id,
                          "artifacts": [{"type": "blend_scene", "path": str(scene), "state": "bound"}]}
    finally:
        staged.unlink(missing_ok=True)
