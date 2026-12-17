"""Import assets and bind them through the Unity Editor bridge.

Without a licensed editor the file is placed and reported as ``staged``: that is
not the same as Unity importing it, loading it, or binding it.
"""

import json
import re
import shutil
import tarfile
from pathlib import Path, PurePosixPath

from ...common import shared
from ...common.assets import place, source_file
from .. import native
from ..editor_sources import temporary_editor_sources

SUFFIXES = {
    "model": {".fbx", ".glb", ".gltf", ".obj", ".dae"},
    "avatar": {".fbx", ".glb", ".gltf"},
    "prop": {".fbx", ".glb", ".gltf", ".obj"},
    "static_mesh": {".fbx", ".glb", ".gltf", ".obj"},
    "weapon": {".fbx", ".glb", ".gltf", ".obj"},
    "scene": {".fbx", ".glb", ".gltf", ".unity", ".unitypackage"},
    "environment": {".fbx", ".glb", ".gltf"},
    "motion": {".fbx", ".anim", ".glb", ".gltf"},
    "material": {".mat", ".png", ".jpg", ".jpeg", ".tga"},
    "texture": {".png", ".jpg", ".jpeg", ".tga", ".psd", ".exr"},
    "audio": {".wav", ".ogg", ".mp3", ".aiff"},
    "cg_video": {".mp4", ".webm", ".mov"},
    "font": {".ttf", ".otf"}, "data": {".json", ".csv"}, "vfx": {".vfx", ".prefab"},
}
DESTINATIONS = {
    "model": "Assets/Imported/Models", "avatar": "Assets/Imported/Avatars",
    "prop": "Assets/Imported/Props", "static_mesh": "Assets/Imported/Props",
    "weapon": "Assets/Imported/Weapons", "scene": "Assets/Imported/Scenes",
    "environment": "Assets/Imported/Scenes", "motion": "Assets/Imported/Motions",
    "material": "Assets/Imported/Materials", "texture": "Assets/Imported/Textures",
    "audio": "Assets/Imported/Audio", "cg_video": "Assets/Imported/Video",
    "font": "Assets/Imported/Fonts", "data": "Assets/Imported/Data", "vfx": "Assets/Imported/VFX",
}
_ALIASES = {"object": "prop", "animation": "motion", "mesh": "static_mesh", "world": "scene"}


def _kind(asset_type: str) -> str:
    value = str(asset_type or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _ALIASES.get(value, value)


def _run_bridge(root: Path, method: str, extra: list[str], timeout: float) -> dict:
    editor = native.editor()
    if editor is None:
        return native.not_verified(method)
    evidence = shared.evidence_dir(root, method.lower())
    log = evidence / f"{method.lower()}.log"
    with temporary_editor_sources(root):
        result = native.execute(
            [str(editor), "-batchmode", "-nographics", "-quit", "-projectPath", str(root),
             "-logFile", str(log), "-executeMethod", f"A3GameBridge.{method}", *extra],
            cwd=root, log=log, timeout=timeout,
        )
    for line in (result["output"] or "").splitlines():
        if line.startswith("A3GAME_RESULT "):
            try:
                payload = json.loads(line[len("A3GAME_RESULT "):])
            except ValueError:
                continue
            if isinstance(payload, dict):
                return {**result, "result": payload}
    return {**result, "result": {}}


def _humanoid_import_error(output: str, filename: str, error: str) -> str:
    marker = re.escape(f"File '{filename}' ")
    reason = r"(?:avatar creation failed:|copied Avatar Rig Configuration mis-match[^\n]*)"
    failure = re.search(rf"^{marker}{reason}[ \t]*\n(?:[ \t]+[^\n]+\n?)+", output, re.MULTILINE)
    hint = " Retry without humanoid/avatar options to import as a Generic rig."
    if not failure:
        return error + hint
    return error + " (" + " ".join(line.strip() for line in failure[0].splitlines()) + ")" + hint


def normalize_humanoid_rig(root: Path, avatar: str, dry_run: bool, timeout: float) -> dict:
    if not isinstance(avatar, str) or any(c in avatar for c in "\\:\0\r\n"):
        raise ValueError("avatar must be an Assets/.../Name.fbx resource ID")
    route = PurePosixPath(avatar)
    if (route.parts[:1] != ("Assets",) or ".." in route.parts
            or route.as_posix() != avatar or route.suffix.lower() != ".fbx"):
        raise ValueError("avatar must be an Assets/.../Name.fbx resource ID")
    target = root / avatar
    meta = target.with_suffix(target.suffix + ".meta")
    if not target.is_file() or target.resolve() != target or not meta.is_file() or meta.is_symlink():
        raise ValueError(f"Expected an existing FBX and its .meta at {avatar}")
    if dry_run:
        return {"ok": True, "dry_run": True, "request": {"avatar": avatar, "preserve_hierarchy": False}}
    if native.editor() is None:
        return native.not_verified("normalize_humanoid_rig")
    result = _run_bridge(root, "NormalizeHumanoidRig", ["-a3gameAsset", avatar], timeout)
    receipt = result.pop("result", {})
    if not result["ok"] or receipt.get("ok") is not True:
        error = receipt.get("error") or "Unity could not normalize the Humanoid Rig; see log"
        return {**result, "ok": False, "error": _humanoid_import_error(result["output"], target.stem, error)}
    return {**result, **receipt, "resource_id": avatar,
            "artifacts": [{"type": "avatar", "path": avatar, "resource_id": avatar}]}


def import_asset(path: str, source: str | dict, asset_type: str = "model",
                 timeout: float = 900, options: dict | None = None) -> dict:
    root = native.project_root(path)
    kind = _kind(asset_type)
    if kind not in SUFFIXES:
        raise ValueError(f"Unsupported Unity asset type {asset_type!r}; "
                         f"supported: {', '.join(sorted(SUFFIXES))}")
    origin = source_file(source, kind)
    if origin.suffix.lower() not in SUFFIXES[kind]:
        raise ValueError(f"{kind} accepts {', '.join(sorted(SUFFIXES[kind]))}; "
                         f"got {origin.suffix or '<none>'}")

    if origin.suffix.lower() == ".unitypackage":
        return _import_package(root, origin, options or {}, timeout)

    if kind == "data":
        shared.validate_tabular_source(origin)
    dest_candidate = root / DESTINATIONS[kind] / origin.name
    existed_before = dest_candidate.exists()
    meta_path = dest_candidate.with_name(dest_candidate.name + ".meta")
    meta_backup = meta_path.read_bytes() if meta_path.is_file() else None
    target, placement = place(origin, root / DESTINATIONS[kind], root)
    meta_path = target.with_name(target.name + ".meta")
    relative = target.relative_to(root).as_posix()

    if native.editor() is None:
        return {"ok": True, "mode": "staged", "placement": placement, "resource_id": relative,
                "asset_type": kind, "path": str(target),
                "not_verified": True,
                "note": "File placed under Assets/; Unity has not imported or loaded it.",
                "artifacts": [{"type": kind, "path": relative, "state": "staged",
                               "resource_id": relative}]}

    config = options or {}
    native_args = ["-a3gameAsset", relative, "-a3gameKind", kind]
    humanoid = config.get("humanoid") or config.get("avatar")
    if humanoid:
        if origin.suffix.lower() != ".fbx" or kind not in {"avatar", "motion"}:
            raise ValueError("Humanoid import options require an FBX avatar or motion")
        native_args.extend(["-a3gameHumanoid", "1"])
        if config.get("avatar"):
            native_args.extend(["-a3gameAvatar", str(config["avatar"])])
    result = _run_bridge(root, "Import", native_args, timeout)
    payload = result.get("result") or {}
    font_error = None
    if kind == "font":
        marker = f"FreeType error: The font {relative} "
        font_error = next((line.strip() for line in result["output"].splitlines()
                           if line.strip().startswith(marker)), None)
    if not result["ok"] or not payload.get("ok") or font_error:
        # Roll back .meta (and newly placed asset) so a failed humanoid import
        # never leaves a poisoned .meta that breaks subsequent Generic imports.
        if not existed_before and placement.get("status") == "copied":
            target.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
        elif meta_backup is not None:
            meta_path.write_bytes(meta_backup)
        else:
            meta_path.unlink(missing_ok=True)
        error = font_error or payload.get("error") or "Unity import failed; see log"
        if humanoid and payload.get("error"):
            error = _humanoid_import_error(result["output"], target.stem, error)
        diagnostics = list(result.get("diagnostics") or [])
        if not any(isinstance(row, dict) and row.get("message") == error for row in diagnostics):
            diagnostics.insert(0, {"severity": "error", "message": error})
        return {**result, "ok": False, "mode": "native_import", "placement": placement,
                "artifacts": [], "error": error, "diagnostics": diagnostics}
    return {**result, "ok": True, "mode": "native_import", "placement": placement,
            "resource_id": payload.get("asset_path", relative),
            "asset_type": kind, "type": payload.get("type"), "clips": payload.get("clips", []),
            "artifacts": [{"type": kind, "path": relative, "state": "imported",
                           "resource_id": payload.get("asset_path", relative)}]}


def _import_package(root: Path, source: Path, options: dict, timeout: float) -> dict:
    """Import an asset-only Unity package and identify the scene by its GUID."""
    if native.editor() is None:
        return native.not_verified("import_asset") | {"placement": {"status": "not_copied"}}
    entries: dict[str, tuple[str, bool]] = {}
    occupied = set()
    try:
        with tarfile.open(source, "r:gz") as archive:
            files = {}
            for member in archive:
                if member.isdir() and re.fullmatch(r"[a-fA-F0-9]{32}", member.name):
                    continue
                if not member.isfile() or not re.fullmatch(r"[a-fA-F0-9]{32}/(?:pathname|asset|asset.meta|preview.png)", member.name):
                    raise ValueError(f"Unexpected Unity package entry: {member.name}")
                if member.name in files:
                    raise ValueError(f"Duplicate Unity package entry: {member.name}")
                files[member.name] = member
            for name, member in files.items():
                if not name.endswith("/pathname"):
                    continue
                guid = name.split("/", 1)[0]
                with archive.extractfile(member) as stream:
                    relative = stream.read(4097).decode("utf-8").strip()
                route = PurePosixPath(relative)
                if (len(relative) > 4096 or route.parts[:1] != ("Assets",) or len(route.parts) < 2
                        or relative != route.as_posix() or ".." in route.parts
                        or any(c in relative for c in "\\:\0\r\n")):
                    raise ValueError(f"Unity package path must be inside Assets/: {relative!r}")
                target = root / relative
                if relative.casefold() in occupied or target != target.resolve():
                    raise ValueError(f"Duplicate or redirected Unity package path: {relative}")
                occupied.add(relative.casefold())
                is_asset = f"{guid}/asset" in files
                meta = files.get(f"{guid}/asset.meta")
                if meta is None:
                    raise ValueError(f"Missing Unity package metadata: {relative}")
                with archive.extractfile(meta) as stream:
                    if not re.search(rb"^guid: " + guid.encode() + rb"\r?$", stream.read(65536), re.MULTILINE | re.IGNORECASE):
                        raise ValueError(f"Unity package GUID mismatch: {relative}")
                if target.exists() or target.with_name(target.name + ".meta").exists():
                    raise ValueError(f"Package would replace an existing asset or folder: {relative}")
                entries[relative] = (guid, is_asset)
            scenes = [path for path, (_, is_asset) in entries.items() if is_asset and path.endswith(".unity")]
            entry = options.get("entry_asset", scenes[0] if len(scenes) == 1 else "")
            if entry not in scenes:
                raise ValueError(f"Select options.entry_asset from the package scenes: {scenes}")
            evidence = shared.evidence_dir(root, "package-import")
            for guid, is_asset in entries.values():
                folder = evidence / guid
                folder.mkdir()
                for filename in (["asset", "asset.meta"] if is_asset else ["asset.meta"]):
                    with archive.extractfile(files[f"{guid}/{filename}"]) as stream, (folder / filename).open("xb") as output:
                        shutil.copyfileobj(stream, output)
    except (tarfile.TarError, UnicodeError) as exc:
        raise ValueError(f"Invalid Unity package: {source}") from exc
    manifest = evidence / "package.json"
    assets = [{"asset_path": path, "guid": guid} for path, (guid, _) in entries.items()]
    manifest.write_text(json.dumps({"assets": assets}), encoding="utf-8")
    result = _run_bridge(root, "ImportPackage", ["-a3gamePackageManifest", str(manifest),
                                               "-a3gameAsset", entry], timeout)
    payload = result.get("result") or {}
    if not result["ok"] or not payload.get("ok"):
        return {**result, "ok": False, "error": payload.get("error") or result.get("error") or "Unity package import failed; see log"}
    return {**result, "mode": "native_import", "asset_type": "scene", "resource_id": entry,
            "type": payload.get("type"), "imported_paths": [row["asset_path"] for row in assets],
            "artifacts": [{"type": "scene", "path": entry, "state": "imported", "resource_id": entry}]}


def bind_asset(path: str, resource_id: str, target: str, kind: str = "",
               options: dict | None = None, timeout: float = 900) -> dict:
    root = native.project_root(path)
    resolved = _kind(kind) if kind else "pbr_material"
    resolved = "pbr_material" if resolved == "pbr" else resolved
    if resolved not in {"pbr_material", "motion", "audio", "cg_video"}:
        raise ValueError(f"Unsupported Unity binding: {resolved}")
    if not resource_id or not target:
        raise ValueError("resource_id and target are both required")
    if native.editor() is None:
        return {"ok": False, "not_verified": True, "mode": "bridge_required",
                "error": "Unity binding needs a licensed editor; set A3GAME_UNITY_EXECUTABLE",
                "artifacts": [], "diagnostics": []}
    scene, _, object_path = target.partition("::")
    if not (root / scene).resolve().is_relative_to(root) or not scene.startswith("Assets/") or not scene.endswith(".unity"):
        raise ValueError("target must be Assets/path.unity or Assets/path.unity::Root/Child")
    if not resource_id.startswith("Assets/") or not (root / resource_id).resolve().is_relative_to(root):
        raise ValueError("resource_id must be a project Assets/ path")
    if resolved != "pbr_material" and not object_path:
        raise ValueError(f"Unity {resolved} needs a specific target: Assets/path.unity::Root/Child")
    config = options or {}
    arguments = ["-a3gameKind", resolved, "-a3gameAsset", resource_id, "-a3gameTarget", scene]
    if object_path:
        arguments += ["-a3gameObject", object_path]
    for key in ("clip", "slot"):
        if config.get(key):
            arguments.extend([f"-a3game{key.title()}", str(config[key])])
    result = _run_bridge(root, "Bind", arguments, timeout)
    payload = result.get("result") or {}
    if not result["ok"] or not payload.get("ok"):
        return {**result, "ok": False, "mode": "native_binding", "artifacts": [],
                "error": payload.get("error") or "Unity binding failed; see log"}
    return {**result, "ok": True, "mode": "native_binding", "kind": resolved,
            "resource_id": resource_id, "target": target, "changed": payload.get("changed"),
            "confirmed": payload.get("confirmed"),
            "bound_guid": payload.get("bound_guid"),
            "artifacts": [{"type": "unity_scene", "path": scene, "state": "bound"}]}
