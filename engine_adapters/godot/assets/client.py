"""Place asset files, then prove that Godot can import and load them."""

import json
import shutil
import tempfile
from pathlib import Path

from ...common.assets import absolute_source, sidecars

from ..native import evidence_dir, execute, project_path, resource_path
from .scene_bundle import stage_scene_bundle

_SCRIPTS = Path(__file__).parent
_MODEL = {".glb", ".gltf", ".fbx", ".obj", ".blend", ".dae"}
_SCENE = {".tscn", ".scn"}
_TYPES = {
    "model": _MODEL | _SCENE, "scene": _MODEL | _SCENE,
    "motion": _MODEL | _SCENE | {".tres", ".res"},
    "audio": {".wav", ".ogg", ".mp3"}, "cg_video": {".ogv"},
    "texture": {".png", ".jpg", ".jpeg", ".webp", ".svg", ".exr", ".hdr", ".ktx"},
    "material": {".tres", ".res"},
}
_ALIASES = {key: "model" for key in ("mesh", "object", "static_mesh", "prop", "avatar", "weapon", "environment", "effect")}


def inspect_resource(root: Path, resource: str, evidence: Path, timeout: float) -> dict:
    report = evidence / "resource.json"
    result = execute(root, ["--headless", "--script", str(_SCRIPTS / "inspect_resource.gd"),
                            "--", resource, str(report)], evidence / "resource.log", timeout)
    details = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
    return {**result, "ok": result["ok"] and details.get("ok") is True, "resource": details}


def import_asset(path: str, source: str | dict, asset_type: str = "model", timeout: float = 120,
                 options: dict | None = None) -> dict:
    root = project_path(path)
    if asset_type == "batch":
        from .batch import import_batch

        if options not in (None, {}):
            raise ValueError("Put batch settings in the source manifest, not options")
        return import_batch(root, source, timeout)
    kind = _ALIASES.get(asset_type, asset_type)
    if kind not in _TYPES:
        raise ValueError(f"Unknown Godot asset type {asset_type!r}. Supported: {sorted(_TYPES)}")
    options = options or {}
    if not isinstance(options, dict) or set(options) - {"entrypoint"} or not isinstance(options.get("entrypoint", ""), str):
        raise ValueError("Godot scene directory supports only a string options.entrypoint")
    entrypoint = options.get("entrypoint", "")
    source_path = absolute_source(source, kind)
    directory = source_path.is_dir()
    if directory and kind != "scene":
        raise ValueError("Godot asset directories require asset_type='scene'")
    if options and not directory:
        raise ValueError("Godot import options require a scene directory")
    if not directory and not source_path.is_file():
        raise ValueError(f"Source file does not exist: {source_path}")
    if not directory and source_path.suffix.lower() not in _TYPES[kind]:
        suffix = source_path.suffix or "(none)"
        detail = ".ogv is supported by Godot; other video formats need a GDExtension" if kind == "cg_video" else (
            f"supported formats: {', '.join(sorted(_TYPES[kind]))}")
        raise ValueError(f"{suffix} cannot be imported as {kind}: {detail}")
    evidence = evidence_dir(root, "import")
    bundle = None
    if directory:
        bundle, target, files = stage_scene_bundle(root, source_path, entrypoint)
        placement = {"status": "copied", "files": files}
    else:
        source_path = source_path.resolve()
        target, placement = _place_file(root, source_path, kind)
    try:
        result = _verify_import(root, target, kind, asset_type, placement, evidence, timeout)
        if not result["ok"] and bundle is not None:
            shutil.rmtree(bundle)
            result.update(placement={**placement, "status": "rolled_back"}, placed_resource=None)
        return result
    except (OSError, ValueError):
        if bundle is not None and bundle.exists():
            shutil.rmtree(bundle)
        raise


def _place_file(root: Path, source_path: Path, kind: str) -> tuple[Path, dict]:
    if source_path.is_relative_to(root) and not any(part.startswith('.') for part in source_path.relative_to(root).parts):
        target = source_path
        placement = {"status": "in_project", "files": [str(target)]}
    else:
        dependencies = sidecars(source_path)
        base = resource_path(root, f"res://assets/imported/{kind}")
        base.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="asset-", dir=base))
        try:
            files = [(Path(source_path.name), source_path)] + dependencies
            for relative, original in files:
                dest = folder / relative
                dest.parent.mkdir(exist_ok=True, parents=True)
                shutil.copy2(original, dest)
        except (OSError, ValueError):
            shutil.rmtree(folder)
            raise
        target = folder / source_path.name
        placement = {"status": "copied", "files": [str(folder / file) for file, _ in files]}
    return target, placement


def resource_matches(kind: str, details: dict) -> bool:
    if kind in {"model", "scene"}:
        valid_type = details.get("instantiable") is True or (kind == "model" and details.get("is_mesh") is True)
    elif kind == "motion":
        valid_type = bool(details.get("animations"))
    elif kind == "cg_video":
        valid_type = details.get("resource_class", "").startswith("VideoStream")
    else:
        valid_type = details.get({"audio": "is_audio_stream", "texture": "is_texture_2d", "material": "is_material"}[kind]) is True
    return valid_type


def _verify_import(root: Path, target: Path, kind: str, asset_type: str, placement: dict,
                   evidence: Path, timeout: float) -> dict:
    resource = "res://" + target.relative_to(root).as_posix()
    imported = execute(root, ["--headless", "--import"], evidence / "import.log", timeout)
    checked = inspect_resource(root, resource, evidence, timeout) if imported["ok"] else {"ok": False}
    ok = bool(imported["ok"] and checked["ok"] and resource_matches(kind, checked.get("resource", {})))
    return {"ok": ok, "resource_id": resource if ok else None, "placed_resource": resource,
            "asset_type": asset_type, "placement": placement,
            "native_import": {**imported, "status": "loaded" if ok else "failed", "inspection": checked},
            **({"error": "Godot import or resource check failed" if not checked["ok"] else
                f"Resource does not provide the requested {kind} data"} if not ok else {})}


def bind_asset(path: str, resource_id: str, target: str, kind: str = "", options: dict | None = None,
               timeout: float = 120) -> dict:
    root = project_path(path)
    # The MCP schema advertises `pbr_material`; the native writer speaks `pbr`.
    # Normalize here so both spellings reach the same write-and-readback path.
    kind = {"pbr_material": "pbr"}.get(kind, kind)
    filename, separator, node = target.partition("::")
    if not separator or not node or node.startswith(("/", "%")) or ".." in node.split("/") or ":" in node:
        raise ValueError("target must be res://scene.tscn::NodePath (use . for the root)")
    scene = resource_path(root, filename)
    if not scene.is_file() or scene.suffix.lower() not in _SCENE or scene.is_symlink():
        raise ValueError(f"Binding target needs an editable project scene: {filename}")
    if not resource_path(root, resource_id).is_file():
        raise ValueError(f"Binding source is missing: {resource_id}")
    if kind not in {"", "pbr", "motion", "audio", "cg_video"}:
        raise ValueError(f"Unknown binding kind: {kind}")
    evidence = evidence_dir(root, "bind")
    temporary = scene.with_name(f".{evidence.name}{scene.suffix}")
    request = evidence / "request.json"
    report = evidence / "binding.json"
    request.write_text(json.dumps({"source": resource_id, "scene": filename, "node": node,
                                   "kind": kind, "options": options or {},
                                   "output": "res://" + temporary.relative_to(root).as_posix()}), encoding="utf-8")
    try:
        result = execute(root, ["--headless", "--script", str(_SCRIPTS / "bind_resource.gd"),
                                "--", str(request), str(report)], evidence / "binding.log", timeout)
        binding = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
        ok = result["ok"] and binding.get("ok") is True and temporary.is_file()
        if ok:
            temporary.replace(scene)
        return {**result, "ok": ok, "target": target, "resource_id": resource_id, "binding": binding,
                **({"error": binding.get("error") or "Godot could not save and read back the binding"} if not ok else {})}
    finally:
        temporary.unlink(missing_ok=True)
