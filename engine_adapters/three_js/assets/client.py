"""Place assets under ``public/`` and record bindings in a manifest.

Three.js loads assets by URL, so an import is a file placement plus a manifest
entry. That is reported as ``file_placed``: it is not proof the game loaded,
bound, or played the asset.
"""

import json
from pathlib import Path

from ...common import shared
from ...common.assets import place, source_file

# asset type -> (destination directory, accepted suffixes)
SUFFIXES = {
    "model": ("public/assets/models", {".glb", ".gltf", ".fbx", ".obj"}),
    "avatar": ("public/assets/models", {".glb", ".gltf", ".fbx", ".obj"}),
    "prop": ("public/assets/models", {".glb", ".gltf", ".fbx", ".obj"}),
    "static_mesh": ("public/assets/models", {".glb", ".gltf", ".fbx", ".obj"}),
    "weapon": ("public/assets/models", {".glb", ".gltf", ".fbx", ".obj"}),
    "scene": ("public/assets/scenes", {".glb", ".gltf", ".fbx", ".obj"}),
    "environment": ("public/assets/scenes", {".glb", ".gltf", ".fbx", ".obj"}),
    "motion": ("public/assets/motions", {".glb", ".gltf", ".fbx"}),
    "point_cloud": ("public/assets/point_clouds", {".ply"}),
    "gaussian_splat": ("public/assets/point_clouds", {".ply", ".splat"}),
    "material": ("public/assets/materials", {".png", ".jpg", ".jpeg", ".webp"}),
    "texture": ("public/assets/textures", {".png", ".jpg", ".jpeg", ".webp", ".ktx"}),
    "audio": ("public/assets/audio", {".mp3", ".ogg", ".wav", ".m4a"}),
    "cg_video": ("public/assets/video", {".mp4", ".webm", ".ogv"}),
}
_ALIASES = {"object": "prop", "animation": "motion", "mesh": "static_mesh", "world": "scene"}


def _kind(asset_type: str) -> str:
    value = str(asset_type or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _ALIASES.get(value, value)


def _manifest(root: Path) -> Path:
    return root / "public" / "assets" / "manifest.json"


def _load(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    assets = data.get("assets") if isinstance(data, dict) else None
    return [item for item in assets if isinstance(item, dict)] if isinstance(assets, list) else []


def _save(path: Path, assets: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"assets": assets}, indent=2) + "\n", encoding="utf-8")


def _reference(relative: str) -> str:
    """Turn a project-relative public path into the URL a game script loads."""

    return "/" + relative.removeprefix("public/")


def import_asset(path: str, source: str | dict, asset_type: str = "model",
                 timeout: float = 120, options: dict | None = None) -> dict:
    """Copy a local asset into ``public/`` and register it in the manifest."""

    root = shared.project_root(path, "package.json")
    kind = _kind(asset_type)
    if kind not in SUFFIXES:
        raise ValueError(f"Unsupported Three.js asset type {asset_type!r}; "
                         f"supported: {', '.join(sorted(SUFFIXES))}")
    origin = source_file(source, kind)
    directory, accepted = SUFFIXES[kind]
    if origin.suffix.lower() not in accepted:
        raise ValueError(f"{kind} accepts {', '.join(sorted(accepted))}; "
                         f"got {origin.suffix or '<none>'}")

    target, placement = place(origin, root / directory, root)
    relative = target.relative_to(root).as_posix()
    reference = _reference(relative)

    metadata = (options or {}).get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("options.metadata must be an object")
    manifest = _manifest(root)
    assets = [item for item in _load(manifest) if item.get("path") != reference]
    assets.append({"path": reference, "type": kind, "source": origin.name,
                   "bytes": target.stat().st_size, **({"metadata": metadata} if metadata else {})})
    _save(manifest, assets)
    return {"ok": True, "mode": "file_placed", "placement": placement, "resource_id": reference,
            "reference": reference, "asset_type": kind, "path": str(target),
            "manifest": str(manifest),
            "note": "Placed as a URL; loading, binding and playback are the game's job.",
            "artifacts": [{"type": kind, "path": str(target), "state": "staged",
                           "resource_id": reference}]}


def bind_asset(path: str, resource_id: str, target: str, kind: str = "",
               options: dict | None = None, timeout: float = 120) -> dict:
    """Record that ``target`` uses ``resource_id``.

    A manifest binding is not a scene edit: it is a row the game reads at boot,
    so this reports ``manifest_binding`` and never claims the mesh changed.
    """

    root = shared.project_root(path, "package.json")
    resolved = _kind(kind) if kind else "pbr_material"
    resolved = "pbr_material" if resolved == "pbr" else resolved
    if resolved not in {"pbr_material", "motion", "audio", "cg_video"}:
        raise ValueError(f"Three.js supports pbr_material, motion, audio and cg_video bindings; "
                         f"got {kind!r}")
    assets = {row.get("path"): row.get("type") for row in _load(_manifest(root))}
    supported = {"pbr_material": {"material", "texture"}, "motion": {"motion"},
                 "audio": {"audio"}, "cg_video": {"cg_video"}}
    def check_resource(url: str, kinds: set[str]):
        public = (root / "public").resolve()
        file = (public / url.lstrip("/")).resolve()
        if (not url.startswith("/") or not file.is_relative_to(public)
                or not file.is_file() or assets.get(url) not in kinds):
            raise ValueError(f"No matching imported {', '.join(sorted(kinds))} asset for {url!r}")
    check_resource(resource_id, supported[resolved])
    options = options or {}
    if "maps" in options:
        maps = options["maps"]
        if resolved != "pbr_material" or not isinstance(maps, dict):
            raise ValueError("options.maps must be an object for PBR bindings")
        for url in maps.values():
            if not isinstance(url, str):
                raise ValueError("PBR texture URLs must be strings")
            check_resource(url, supported[resolved])
    if not target.strip():
        raise ValueError("target must name the object or event the resource binds to")

    bindings = root / "public" / "assets" / "bindings.json"
    rows: list[dict] = []
    if bindings.is_file():
        try:
            data = json.loads(bindings.read_text(encoding="utf-8"))
            rows = [row for row in data.get("bindings", []) if isinstance(row, dict)]
        except (OSError, ValueError, AttributeError) as exc:
            raise ValueError(f"Cannot read existing Three.js bindings: {bindings}") from exc
    rows = [row for row in rows if (row.get("target"), row.get("kind")) != (target, resolved)]
    rows.append({"target": target, "resource": resource_id, "kind": resolved, "options": options})
    bindings.parent.mkdir(parents=True, exist_ok=True)
    bindings.write_text(json.dumps({"bindings": rows}, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "mode": "manifest_binding", "kind": resolved,
            "resource_id": resource_id, "target": target, "manifest": str(bindings),
            "note": "Call loadBindings in src/a3game/assets.js with named game targets.",
            "artifacts": [{"type": "three_binding", "path": str(bindings), "state": "recorded"}]}
