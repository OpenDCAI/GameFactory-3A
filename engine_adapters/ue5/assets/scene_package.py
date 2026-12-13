"""Import a generated static-mesh layout into a local Unreal map."""

import json
import math
import re
import time
from pathlib import Path

from ...common import shared
from ...common.assets import place, sidecars
from .. import native
from .gaussian_splat import is_gaussian_splat_ply


def _id(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError(f"Invalid scene package {field}: {value!r}")
    return value


def _transform(value):
    if not isinstance(value, dict):
        raise ValueError("Expected a scene transform object")
    fields = (("location", ("x", "y", "z"), 0), ("rotation", ("pitch", "yaw", "roll"), 0),
              ("scale", ("x", "y", "z"), 1))
    result = {}
    for field, keys, default in fields:
        raw = value.get(field, {})
        if isinstance(raw, dict) and raw.keys() <= set(keys):
            values = [raw.get(key, default) for key in keys]
        elif isinstance(raw, list) and len(raw) == 3:
            values = raw
        else:
            raise ValueError(f"Invalid transform {field}: {raw!r}")
        if any(type(item) not in (int, float) or not math.isfinite(item) for item in values):
            raise ValueError(f"Transform {field} must contain finite numbers")
        result[field] = values
    return result


def load_package(manifest: Path) -> tuple[dict, dict]:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") not in ("a3game_scene", "openwl_scene") or str(data.get("version")) != "1.0":
        raise ValueError("Expected a3game_scene or openwl_scene format, version 1.0")
    coordinates = data.get("coordinate_system", {})
    if (not isinstance(coordinates, dict) or coordinates.get("transform_space", "unreal") != "unreal"
            or coordinates.get("unit", "cm") not in ("cm", "centimeter", "centimeters")):
        raise ValueError("Scene package transforms must use Unreal coordinates in centimeters")
    assets, entities = data.get("assets"), data.get("entities")
    if not isinstance(assets, list) or not assets or not isinstance(entities, list) or not entities:
        raise ValueError("Scene package requires nonempty assets and entities arrays")
    base = manifest.resolve().parent
    imports = {}
    for item in assets:
        if not isinstance(item, dict):
            raise ValueError("Expected a scene package asset object")
        asset_id = _id(item.get("id"), "asset ID")
        filename = item.get("source") or item.get("source_path")
        if not isinstance(filename, str) or "\\" in filename or Path(filename).is_absolute():
            raise ValueError(f"Scene asset {asset_id} needs a package-relative source")
        source = (base / filename).resolve()
        if not source.is_relative_to(base) or not source.is_file():
            raise ValueError(f"Scene asset {asset_id} is missing or outside the package: {filename}")
        if source.suffix.lower() not in {".fbx", ".glb", ".gltf", ".obj", ".ply"}:
            raise ValueError(f"Unsupported static scene asset {filename}")
        if source.suffix.lower() == ".ply" and is_gaussian_splat_ply(source):
            raise ValueError("Scene layout supports static meshes; import splats separately with gaussian_splat")
        sidecars(source)
        if asset_id in imports:
            raise ValueError(f"Duplicate scene asset: {asset_id}")
        material = item.get("material")
        if material not in (None, False) and not isinstance(material, dict):
            raise ValueError(f"Invalid scene asset material: {asset_id}")
        if isinstance(material, dict) and material.get("enabled", True) and (material.get("textures") or material.get("two_sided")):
            raise ValueError(f"External PBR overrides for {asset_id} need a separate bind_asset call; embed materials in the mesh for scene import")
        collision = item.get("collision", True)
        if type(collision) is not bool:
            raise ValueError(f"Scene asset collision must be boolean: {asset_id}")
        imports[asset_id] = (source, collision)
    rows = {}
    for item in entities:
        if not isinstance(item, dict):
            raise ValueError("Expected a scene package entity object")
        label = _id(item.get("id") or item.get("entity_id"), "entity ID")
        reference = _id(item.get("asset_ref"), "asset reference")
        if label in rows or reference not in imports:
            raise ValueError(f"Duplicate entity or undeclared asset: {label} -> {reference}")
        collision = item.get("collision", imports[reference][1])
        if type(collision) is not bool:
            raise ValueError(f"Scene entity collision must be boolean: {label}")
        rows[label] = {"id": label, "asset_ref": reference, "collision": collision,
                       "transform": _transform(item.get("transform", {}))}
    for flag in ("add_default_ground", "add_default_lighting"):
        if flag in data and type(data[flag]) is not bool:
            raise ValueError(f"Scene package {flag} must be boolean")
    return imports, {"entities": list(rows.values()),
                     "spawn": _transform(data["spawn_point"]) if "spawn_point" in data else None,
                     "ground": data.get("add_default_ground", False), "lighting": data.get("add_default_lighting", True)}


def import_scene_package(root: Path, source: Path, timeout: float, options: dict) -> dict:
    from .client import _import_ply, _native_import

    imports, layout = load_package(source)
    if options.keys() - {"map_path"}:
        raise ValueError("Scene package options only accepts map_path")
    editor = native.editor(native.ue_root())
    if editor is None:
        return native.not_verified("import_asset", "Scene packages require Unreal Editor to create a map")
    deadline = time.monotonic() + timeout
    evidence = shared.evidence_dir(root, "scene")
    token = evidence.name.replace("-", "_")
    map_path = options.get("map_path", f"/Game/A3Game/Scenes/{token}/Layout")
    if not isinstance(map_path, str) or not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", map_path):
        raise ValueError("options.map_path must be a /Game/ map package path")
    map_file = root / "Content" / (map_path.removeprefix("/Game/") + ".umap")
    if not map_file.resolve().is_relative_to(root) or map_file.exists() or map_file.with_suffix(".uasset").exists():
        raise ValueError(f"Map target already exists or escapes the project: {map_path}")
    placed, resources, logs = [], {}, []
    common = {"mode": "native_scene_import", "asset_type": "scene", "source": str(source),
              "placement": {"status": "copied", "files": placed}, "imported_assets": resources, "logs": logs}

    def remaining():
        return max(0, deadline - time.monotonic())

    for index, reference in enumerate(dict.fromkeys(row["asset_ref"] for row in layout["entities"])):
        if not remaining():
            return common | {"ok": False, "error": "Scene import timed out"}
        target, placement = place(imports[reference][0], evidence / "sources" / str(index), root)
        placed.extend(placement["files"])
        importer = _import_ply if target.suffix.lower() == ".ply" else _native_import
        result = importer(root, editor, target, f"/Game/A3Game/Scenes/{token}/Asset_{index}", remaining(), "static_mesh", {})
        if result.get("log"):
            logs.append(result["log"])
        if not result.get("ok") or result.get("asset_class") != "StaticMesh":
            return common | {"ok": False, "error": f"Scene asset {reference}: {result.get('error') or 'no StaticMesh'}"}
        resources[reference] = result["asset_path"]
    request = evidence / "layout.json"
    request.write_text(json.dumps(layout | {"assets": resources}), encoding="utf-8")
    if not remaining():
        return common | {"ok": False, "error": "Scene import timed out before map creation"}
    result = _native_import(root, editor, request, map_path, remaining(), "scene", {},
                            script=Path(__file__).with_name("scene_map.py"))
    ok = result.get("ok") is True and map_file.is_file()
    return common | result | {"ok": ok, "resource_id": map_path if ok else None,
                              "error": None if ok else result.get("error") or "Unreal did not save the scene map",
                              "artifacts": [{"type": "ue_map", "path": str(map_file), "resource_id": map_path,
                                             "state": "imported"}] if ok else []}
