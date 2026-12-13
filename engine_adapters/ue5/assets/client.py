"""Place UE5 assets under ``Content/`` and report what the editor can load.

UE5 imports through the editor's own asset pipeline. Without the editor the file
is placed and reported as ``staged``, which is not the same as imported, bound,
or playable.
"""

import json
import re
from pathlib import Path

from ...common import shared
from ...common.assets import place, source_file
from .. import native
from .gaussian_splat import is_gaussian_splat_ply, prepare_gaussian_splat_source

SUFFIXES = {
    "model": {".fbx", ".glb", ".gltf", ".obj", ".ply"}, "avatar": {".fbx", ".glb", ".gltf"},
    "prop": {".fbx", ".glb", ".gltf", ".obj", ".ply"}, "static_mesh": {".fbx", ".glb", ".gltf", ".obj", ".ply"},
    "weapon": {".fbx", ".glb", ".gltf"}, "scene": {".fbx", ".glb", ".gltf", ".ply", ".json"},
    "environment": {".fbx", ".glb", ".gltf", ".ply"}, "motion": {".fbx"},
    "gaussian_splat": {".ply"}, "point_cloud": {".ply", ".xyz", ".pts", ".las"},
    "material": {".png", ".jpg", ".jpeg", ".tga", ".exr"},
    "texture": {".png", ".jpg", ".jpeg", ".tga", ".exr", ".hdr"},
    "audio": {".wav", ".ogg", ".mp3", ".flac"},
    "font": {".ttf", ".otf"}, "vfx": {".json"},
    "cg_video": {".mp4"},
    "ue_package": {".json"},
}
DESTINATIONS = {
    "model": "Content/A3Game/Models", "avatar": "Content/A3Game/Avatars",
    "prop": "Content/A3Game/Props", "static_mesh": "Content/A3Game/Props",
    "weapon": "Content/A3Game/Weapons", "scene": "Content/A3Game/Scenes",
    "environment": "Content/A3Game/Scenes", "motion": "Content/A3Game/Motions",
    "material": "Content/A3Game/Materials", "texture": "Content/A3Game/Textures",
    "font": "Content/A3Game/Fonts", "audio": "Content/A3Game/Audio", "cg_video": "Content/Movies",
    "gaussian_splat": "Content/A3Game/GaussianSplats", "point_cloud": "Content/A3Game/PointClouds",
}
_ALIASES = {"object": "prop", "animation": "motion", "mesh": "static_mesh", "world": "scene"}


def _kind(asset_type: str) -> str:
    value = str(asset_type or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _ALIASES.get(value, value)


def validate_import_options(kind: str, options: dict) -> None:
    if kind == "motion":
        skeleton = options.get("skeleton")
        if not isinstance(skeleton, str) or not skeleton.strip():
            raise ValueError("FBX motion import requires options.skeleton. Use the skeleton path from the avatar import receipt.")


def import_asset(path: str, source: str | dict, asset_type: str = "model",
                 timeout: float = 900, options: dict | None = None) -> dict:
    root = native.project_root(path)
    kind = _kind(asset_type)
    if kind not in SUFFIXES:
        raise ValueError(f"Unsupported UE5 asset type {asset_type!r}; "
                         f"supported: {', '.join(sorted(SUFFIXES))}")
    origin = source_file(source, kind)
    if kind in {"ue_package", "vfx"}:
        from .native_package import import_native_package

        if options:
            raise ValueError("ue_package preserves /Game paths and does not accept import options")
        return import_native_package(root, origin, timeout,
                                     expected_classes=("NiagaraSystem", "ParticleSystem") if kind == "vfx" else ())
    if kind == "scene" and origin.suffix.lower() == ".json":
        from .scene_package import import_scene_package

        return import_scene_package(root, origin, timeout, options or {})
    if origin.suffix.lower() == ".ply" and is_gaussian_splat_ply(origin):
        kind = "gaussian_splat"
    if origin.suffix.lower() not in SUFFIXES[kind]:
        raise ValueError(f"{kind} accepts {', '.join(sorted(SUFFIXES[kind]))}; "
                         f"got {origin.suffix or '<none>'}")

    config = options or {}
    validate_import_options(kind, config)

    if kind == "audio" and origin.suffix.lower() != ".wav":
        import tempfile
        import time

        with tempfile.TemporaryDirectory(prefix="a3-ue-audio-") as tmp:
            converted = Path(tmp) / (origin.stem + ".wav")
            deadline = time.monotonic() + timeout
            transcode = shared.transcode(root, origin, converted,
                                          ["-vn", "-c:a", "pcm_s16le"], timeout)
            if not transcode["ok"]:
                return transcode
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"ok": False, "timed_out": True, "error": "Asset import deadline expired after audio conversion"}
            result = import_asset(path, str(converted), kind, remaining, options)
            result["transcode_log"] = transcode["log"]
            return result

    target, placement = place(origin, root / DESTINATIONS[kind], root)
    relative = target.relative_to(root).as_posix()
    content = "/Game/" + relative.removeprefix("Content/").rsplit(".", 1)[0]
    editor = native.editor(native.ue_root())
    if editor is None:
        return {"ok": True, "mode": "staged", "placement": placement, "resource_id": content, "asset_type": kind,
                "path": str(target), "not_verified": True,
                "note": "File placed under Content/; UE5 has not imported or loaded it.",
                "artifacts": [{"type": kind, "path": content, "state": "staged",
                               "resource_id": content}]}
    # The editor is present: run a real AssetImportTask through its Python and
    # report what actually landed. A failed import keeps the placement visible
    # and says why, rather than claiming success.
    dest = "/Game/" + relative.removeprefix("Content/").rsplit(".", 1)[0]
    dest_package = dest.rsplit("/", 1)[0]
    if kind == "gaussian_splat":
        with prepare_gaussian_splat_source(target) as prepared:
            native_result = _native_import(root, editor, prepared.import_path, dest_package, timeout, kind, config)
    elif target.suffix.lower() == ".ply":
        native_result = _import_ply(root, editor, target, dest_package, timeout, kind, config)
    else:
        native_result = _native_import(root, editor, target, dest_package, timeout, kind, config)
    if native_result.get("ok"):
        return {"ok": True, "mode": "native_import", "placement": placement, "asset_type": kind,
                "resource_id": native_result.get("asset_path") or content,
                "asset_class": native_result.get("asset_class"),
                "skeleton": native_result.get("skeleton"), "log": native_result.get("log"),
                "buffer_path": native_result.get("buffer_path"),
                "point_count": native_result.get("point_count"),
                "imported_paths": native_result.get("imported_paths", []),
                "path": str(target), "editor": str(editor),
                "artifacts": [{"type": kind, "path": native_result.get("asset_path") or content,
                               "state": "imported",
                               "resource_id": native_result.get("asset_path") or content}]}
    return {"ok": False, "mode": "native_import", "placement": placement, "asset_type": kind,
            "resource_id": None, "placed_resource": content,
            "path": str(target), "editor": str(editor),
            "error": native_result.get("error") or "UE5 native import failed",
            "log": native_result.get("log"),
            "staged_path": content,
            "note": "The file is under Content/ but Unreal did not import it; "
                    "the returned resource_id is empty on purpose.",
            "artifacts": [{"type": kind, "path": content, "state": "staged"}]}


_IMPORT_SCRIPT = Path(__file__).with_name("import_asset.py")
_MISSING_EDITOR_MODULE = re.compile(
    r"missing or (?:(?:was|were) )?built with a different engine version"
    r"|game module\b.*\bcould not be found\b"
    r"|could not be compiled\.\s*try rebuilding from source"
    r"|游戏模块.*无法被找到",
    re.IGNORECASE,
)
_EDITOR_MODULE_BUILD_HINT = "Project C++ Editor module is not built yet; run build.compile() before assets.import_assets()."


def _import_ply(root: Path, editor: Path, source: Path, dest_package: str, timeout: float,
                kind: str, options: dict) -> dict:
    from ...blender.native import blender

    executable = blender()
    if executable is None:
        return {"error": "PLY conversion needs Blender. Set A3GAME_BLENDER or import GLB for meshes or XYZ for point clouds."}
    evidence = shared.evidence_dir(root, "ply")
    point_cloud = kind == "point_cloud"
    converted = evidence / (source.stem + (".xyz" if point_cloud else ".glb"))
    report = evidence / "conversion.json"
    script = Path(__file__).parents[2] / "blender/assets/import_asset.py"
    result = shared.execute([str(executable), "--background", "--python-exit-code", "1", "--python",
                              str(script), "--", str(source), str(converted), "point_cloud" if point_cloud else "model", str(report)],
                             cwd=root, log=evidence / "conversion.log", timeout=timeout)
    conversion = _read_json(report)
    if not result["ok"] or not conversion.get("ok") or not converted.is_file():
        return {"error": conversion.get("error") or f"Could not convert PLY to {converted.suffix}", "log": result["log"]}
    return _native_import(root, editor, converted, dest_package, timeout, kind, options)


def _native_import(root: Path, editor: Path, source: Path, dest_package: str,
                   timeout: float, kind: str, options: dict, *, script: Path = _IMPORT_SCRIPT) -> dict:
    """Run the editor's AssetImportTask and read back the imported asset."""

    evidence = shared.evidence_dir(root, "import")
    report = evidence / "import_report.json"
    log = evidence / "import.log"
    if not script.is_file():
        return {"error": f"import script is missing: {script}"}
    env = {
        "A3GAME_UE_SOURCE": str(source),
        "A3GAME_UE_DEST": dest_package,
        "A3GAME_UE_REPORT": str(report),
        "A3GAME_UE_KIND": kind,
        "A3GAME_UE_OPTIONS": json.dumps(options),
    }
    return _run_asset_script(root, editor, script, report, log, timeout, env)


def _run_asset_script(root: Path, editor: Path, script: Path, report: Path,
                      log: Path, timeout: float, env: dict, *, commandlet: bool = False, editor_args=()) -> dict:
    script_args = (["-run=pythonscript", f"-script={script}"] if commandlet
                   else [f"-ExecutePythonScript={script}"])
    project = native.project_file(root)
    command = [str(editor), str(project), *script_args, *editor_args,
               "-unattended", "-nosplash", "-nullrhi", "-nosound", f"-AbsLog={log}"]
    try:
        with native.guard_default_engine_ini(root, "Unreal Editor") as ini_warnings:
            process = native.execute_with_receipt(command, cwd=root, log=log.with_name("process.log"),
                                                  engine_log=log, report=report, timeout=timeout, env=env)
    except OSError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "log": str(log)}
    data = _read_json(report)
    ok = process["ok"] and data.get("ok") is True
    error = None
    if not ok:
        if _editor_module_needs_build(log, project):
            error = _EDITOR_MODULE_BUILD_HINT
        else:
            error = process.get("error") or data.get("error")
        if not error:
            error = (f"Unreal operation timed out after {timeout:.0f}s" if process.get("timed_out")
                     else f"Unreal exited with code {process['exit_code']}" if not process["ok"]
                     else "Unreal produced no valid operation report")
    warnings = list(data.get("warnings") or []) + ini_warnings
    return data | {"ok": ok, "log": str(log), "error": error, "exit_code": process["exit_code"],
                   "diagnostics": process["diagnostics"],
                   "reaped_after_engine_shutdown": process.get("reaped_after_engine_shutdown", False),
                   **({"warnings": warnings} if warnings else {})}


def _editor_module_needs_build(log: Path, project: Path | None) -> bool:
    project_error = f"{project.stem.casefold()} could not be compiled" if project else None
    try:
        with log.open(encoding="utf-8", errors="replace") as stream:
            return any(_MISSING_EDITOR_MODULE.search(line) or (project_error and project_error in line.casefold())
                       for line in stream)
    except OSError:
        return False


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def bind_asset(path: str, resource_id: str, target: str, kind: str = "",
               options: dict | None = None, timeout: float = 900) -> dict:
    root = native.project_root(path)
    resolved = _kind(kind) if kind else "pbr_material"
    resolved = "pbr_material" if resolved == "pbr" else resolved
    if resolved not in {"pbr_material", "motion", "audio", "cg_video"}:
        raise ValueError(f"Unsupported UE5 binding: {kind!r}")
    if not resource_id or not target:
        raise ValueError("resource_id and target are both required")
    editor = native.editor(native.ue_root())
    uproject = next(iter(sorted(root.glob("*.uproject"))), None)
    if editor is None or uproject is None:
        return native.not_verified(
            "bind_asset", "UE5 editor binary or .uproject was not found; set A3GAME_UE_ROOT")
    script = Path(__file__).with_name("bind_asset.py")
    if not script.is_file():
        return native.not_verified("bind_asset", f"binding script is missing: {script}")
    evidence = shared.evidence_dir(root, "bind")
    report = evidence / "bind_report.json"
    log = evidence / "bind.log"
    environment = {"A3GAME_UE_KIND": resolved, "A3GAME_UE_RESOURCE": resource_id,
                   "A3GAME_UE_TARGET": target, "A3GAME_UE_REPORT": str(report)}
    payload = _run_asset_script(root, editor, script, report, log, timeout, environment)
    if not payload.get("ok"):
        return {**payload, "ok": False, "mode": "native_binding", "artifacts": [],
                "log": str(log),
                "error": payload.get("error") or "UE5 binding failed; see log"}
    return {**payload, "ok": True, "mode": "native_binding", "kind": resolved,
            "resource_id": resource_id, "target": target,
            "changed": payload.get("changed"), "confirmed": payload.get("confirmed"),
            "instance_path": payload.get("instance_path"), "log": str(log),
            "artifacts": [{"type": {"motion": "ue_animation", "pbr_material": "ue_mesh"}.get(resolved, "ue_level"),
                           "path": resource_id if resolved == "motion" else target.split("::", 1)[0], "state": "bound"}]}
