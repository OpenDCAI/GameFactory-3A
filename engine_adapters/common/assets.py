"""Resolve local pipeline artifacts and stage their relative dependencies."""

import filecmp
import json
import shlex
import shutil
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

_TASK_ALIASES = dict.fromkeys(("avatar", "prop", "weapon", "static_mesh"), "model")
_TASK_ALIASES["environment"] = "scene"
_TASK_ALIASES.update(point_cloud="scene", gaussian_splat="scene")
_TASKS = {"model": "3d_object", "material": "3d_object", "texture": "3d_object",
          "scene": "3d_scene", "motion": "motion", "audio": "audio", "cg_video": "cg_video"}


def resolve_descriptor(source: dict, kind: str, *, reject_links: bool = False) -> Path:
    from pipeline.common import paths

    fields = {
        "game_id": source.get("game_id"), "run_id": source.get("run_id") or paths.DEFAULT_RUN_ID,
        "task_id": source.get("task_id"), "task_kind": source.get("task_kind") or _TASKS.get(_TASK_ALIASES.get(kind, kind)),
    }
    for key, value in fields.items():
        if not isinstance(value, str) or not value or value in {".", ".."} or any(c in value for c in "/\\\0"):
            raise ValueError(f"Expected a single path component for descriptor {key}")
    task = paths.task_output_dir(**fields, create=False)
    if reject_links:
        _check_links(paths.OUTPUT_ROOT, task)
        _check_links(task, task / "meta.json")
    task = task.resolve()
    if not task.is_relative_to(paths.OUTPUT_ROOT.resolve()):
        raise ValueError("Pipeline task directory escapes OUTPUT_ROOT")
    meta = json.loads((task / "meta.json").read_text(encoding="utf-8"))
    if not isinstance(meta, dict) or any(meta.get(key) not in (None, "", value)
                                         for key, value in fields.items()):
        raise ValueError(f"Pipeline metadata identity mismatch: {task / 'meta.json'}")
    artifact = source.get("artifact_key")
    if not artifact:
        keys = [key for key, value in meta.items() if key.endswith("_path") and isinstance(value, str) and value]
        if len(keys) != 1:
            raise ValueError(f"Specify artifact_key. Available keys: {keys}")
        artifact = keys[0]
    if not isinstance(artifact, str) or not isinstance(meta.get(artifact), str) or not meta[artifact]:
        raise ValueError(f"Pipeline metadata has no artifact {artifact!r}")
    relative = Path(meta[artifact])
    if relative.is_absolute() and not relative.is_relative_to(task):
        # A copied run can still point to the generator's original task directory.
        recorded = meta.get("output_dir")
        if isinstance(recorded, str) and Path(recorded).is_absolute() and relative.is_relative_to(recorded):
            relative = relative.relative_to(recorded)
            if ".." in relative.parts:
                raise ValueError("Pipeline artifact path escapes its recorded task directory")
    candidate = task / relative
    if reject_links:
        _check_links(task, candidate)
    path = candidate.resolve()
    if not path.is_relative_to(task):
        raise ValueError("Pipeline artifact path escapes its task directory")
    return path


def sidecars(source: Path) -> list[tuple[Path, Path]]:
    files = {}
    def add(relative: Path):
        if relative.is_absolute() or ".." in relative.parts or "\\" in str(relative):
            raise ValueError(f"Asset dependency must be relative to its source directory: {relative}")
        dependency = (source.parent / relative).resolve()
        if not dependency.is_relative_to(source.parent) or not dependency.is_file() or dependency == source:
            raise ValueError(f"Invalid or missing asset dependency: {relative}")
        files[relative] = dependency
        return dependency

    if source.suffix.lower() == ".gltf":
        data = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("glTF must contain a JSON object")
        for field in ("buffers", "images"):
            items = data.get(field, [])
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                raise ValueError(f"glTF {field} must contain a list of objects")
            for item in items:
                uri = item.get("uri")
                if uri is None:
                    continue
                if not isinstance(uri, str) or not uri:
                    raise ValueError(f"Invalid glTF URI: {uri!r}")
                if uri.startswith("data:"):
                    continue
                parsed = urlsplit(uri)
                if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
                    raise ValueError(f"glTF dependency must be a local relative URI: {uri}")
                add(Path(unquote(parsed.path)))
    elif source.suffix.lower() == ".obj":
        with source.open(encoding="utf-8", errors="replace") as stream:
            libraries = [line.strip().split(maxsplit=1)[1] for line in stream
                         if line.lstrip().startswith(("mtllib ", "mtllib\t")) and line.strip() != "mtllib"]
        for name in libraries:
            # Wavefront permits a bare path with spaces or multiple libraries.
            names = [name] if (source.parent / name).is_file() else shlex.split(name)
            for entry in names:
                relative = Path(entry)
                material = add(relative)
                for line in material.read_text(encoding="utf-8", errors="replace").splitlines():
                    fields = line.strip().split(maxsplit=1)
                    if len(fields) != 2 or not fields[0].lower().startswith(("map_", "bump", "norm", "disp", "decal", "refl")):
                        continue
                    texture = fields[1].strip('"')
                    if texture.startswith("-"):
                        texture = shlex.split(texture)[-1]
                    add(relative.parent / texture)
    return list(files.items())


def _check_links(root: Path, path: Path) -> None:
    relative = path.relative_to(root)
    if ".." in relative.parts:
        raise ValueError(f"Path may not traverse outside its source directory: {path}")
    for part in relative.parts:
        root = root / part
        if root.is_symlink():
            raise ValueError(f"Symbolic link is not allowed: {root}")


def absolute_source(source: str | dict, kind: str, *, reject_links: bool = False) -> Path:
    path = resolve_descriptor(source, kind, reject_links=reject_links) if isinstance(source, dict) else Path(source).expanduser()
    if not path.is_absolute():
        raise ValueError(f"An absolute path is required: {path}")
    return path


def source_file(source: str | dict, kind: str) -> Path:
    path = absolute_source(source, kind)
    if not path.is_file():
        raise ValueError(f"Source file does not exist: {path}")
    return path.resolve()


def import_ordered(root: Path, sources: list, backend, timeout: float, dry_run: bool,
                   asset_options, *, validate_options=None, prepare_source=None) -> dict:
    """Preflight an ordered batch; keep receipts for every attempted native import."""
    from .shared import UnsupportedCapability, checked_options, checked_timeout, v2_operation, v2_result

    checked_timeout(timeout)
    if not isinstance(sources, list) or not sources:
        raise ValueError("sources must be a nonempty list")
    plan = []
    for index, row in enumerate(sources):
        if (not isinstance(row, dict) or row.keys() - {"path", "kind", "usage", "options"}
                or not isinstance(row.get("path"), (str, dict)) or not isinstance(row.get("kind"), str)
                or not isinstance(row.get("usage", ""), str)):
            raise ValueError(f"Invalid asset entry at index {index}")
        kind = backend._kind({"video": "cg_video", "image": "texture"}.get(row["kind"], row["kind"]))
        if kind not in backend.SUFFIXES:
            raise UnsupportedCapability(f"Unsupported asset kind at index {index}: {row['kind']}")
        origin = (prepare_source(row["path"], kind) if prepare_source else source_file(row["path"], kind))
        suffix = origin.suffix.lower() if not origin.is_dir() else ""
        accepted = backend.SUFFIXES[kind]
        if suffix not in accepted:
            raise UnsupportedCapability(f"{kind} accepts {', '.join(sorted(accepted))}; got {suffix}")
        options = checked_options(row.get("options"), *asset_options(kind, suffix))
        if validate_options is not None:
            validate_options(kind, options)
        if origin.is_dir():
            backend.preflight_directory(root, origin, options)
        else:
            sidecars(origin)
        plan.append({"path": str(origin), "kind": kind, "usage": row.get("usage", ""), "options": options})
    if dry_run:
        return {"ok": True, "dry_run": True, "plan": plan}

    execute_item = v2_operation("assets.import_assets.item")(backend.import_asset)
    deadline = time.monotonic() + timeout
    items, diagnostics, artifacts = [], [], []
    for entry in plan:
        remaining = deadline - time.monotonic()
        outcome = (execute_item(str(root), entry["path"], asset_type=entry["kind"], options=entry["options"], timeout=remaining)
                   if remaining > 0 else v2_result("assets.import_assets.item", {"ok": False, "timed_out": True, "error": "Import batch timed out"}))
        details = outcome["data"]
        if not outcome["ok"] and "resource_id" in details:
            details["placed_resource"] = details.pop("resource_id")
        items.append({"ok": outcome["ok"], **entry, **details})
        diagnostics.extend(outcome["diagnostics"])
        artifacts.extend(outcome["artifacts"])
        if not outcome["ok"]:
            break
    return {"ok": len(items) == len(plan) and all(item["ok"] for item in items),
            "items": items, "unattempted": plan[len(items):], "artifacts": artifacts, "diagnostics": diagnostics}


def place(source: Path, directory: Path, root: Path) -> tuple[Path, dict]:
    # Pipeline tasks reuse filenames such as model.glb. Keep existing resource
    # IDs intact, including the relative dependencies of glTF and OBJ bundles.
    dependencies = sidecars(source)
    if not directory.resolve().is_relative_to(root):
        raise ValueError(f"Asset destination escapes project: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    filename = directory / source.name
    if not dependencies and filename.is_symlink():
        raise ValueError(f"Asset destination is a symbolic link: {filename}")
    same_file = not dependencies and filename.is_file() and filecmp.cmp(source, filename, shallow=False)
    bundle = (Path(tempfile.mkdtemp(prefix="Asset_", dir=directory))
              if dependencies or (filename.exists() and not same_file) else None)
    target = (bundle or directory) / source.name
    pairs = [(target, source)] + [((bundle or directory) / rel, src) for rel, src in dependencies]
    try:
        for destination, original in pairs:
            if destination != original and not same_file:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, destination)
    except (OSError, ValueError):
        if bundle:
            shutil.rmtree(bundle)
        raise
    status = "in_project" if target == source else "reused" if same_file else "copied"
    return target, {"status": status,
                    "files": [str(destination) for destination, _ in pairs]}
