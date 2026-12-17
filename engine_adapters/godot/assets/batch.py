"""Update one Godot-managed asset group, with native readback before commit."""

import hashlib
import json
import re
import shutil
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from ...common.assets import absolute_source, sidecars
from ..native import evidence_dir, execute
from .client import _ALIASES, _TYPES, inspect_resource, resource_matches

_BASE = Path("assets/imported/batch")
_RECEIPT = ".adapter-batch.json"
_CACHE = Path(".godot/imported")
_UID_CACHE = Path(".godot/uid_cache.bin")


def _name(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value) is not None


def _relative(value: str) -> Path:
    if not isinstance(value, str) or any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_. -]*", part)
                                        or part.endswith((".", " ")) for part in value.split("/")):
        raise ValueError(f"Invalid batch-relative asset path: {value!r}")
    path = Path(value)
    if path.suffix.lower() in {".import", ".uid", ".godot", ".gdignore"}:
        raise ValueError(f"Cannot supply Godot metadata as an asset: {value}")
    return path


def _unlinked(root: Path, relative: Path) -> Path:
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError(f"Symbolic link is not allowed: {path}")
    return path


def _plan(manifest: dict) -> tuple[dict, dict]:
    if (not isinstance(manifest, dict) or set(manifest) - {"group", "replace", "assets"}
            or not _name(manifest.get("group")) or not isinstance(manifest.get("replace", False), bool)
            or not isinstance(manifest.get("assets"), list) or not manifest["assets"]):
        raise ValueError("Batch source requires group, a nonempty assets list, and optional boolean replace")
    members, files, paths = {}, {}, {}
    order = TopologicalSorter()
    for item in manifest["assets"]:
        if (not isinstance(item, dict) or set(item) - {"id", "asset_type", "path", "source", "depends_on", "avatar", "skeleton"}
                or not _name(item.get("id")) or item["id"] in members
                or not isinstance(item.get("asset_type"), str) or not isinstance(item.get("source"), (str, dict))):
            raise ValueError(f"Invalid batch asset or duplicate id: {item!r}")
        asset_id, kind = item["id"], item["asset_type"]
        native_kind = _ALIASES.get(kind, kind)
        path = _relative(item.get("path"))
        suffix = path.suffix.lower()
        if suffix not in _TYPES.get(native_kind, ()) or suffix == ".blend":
            raise ValueError(f"Unsupported batch type or path for {asset_id}: {kind}, {path}")
        deps = item.get("depends_on", [])
        if not isinstance(deps, list) or not all(_name(dep) for dep in deps):
            raise ValueError(f"{asset_id}: depends_on must be a list of asset ids")
        avatar, skeleton = item.get("avatar"), item.get("skeleton")
        if "avatar" in item and (kind != "motion" or not _name(avatar)):
            raise ValueError(f"{asset_id}: avatar must name a batch avatar and is valid only for motion")
        if "skeleton" in item and (not avatar or not isinstance(skeleton, str) or not skeleton):
            raise ValueError(f"{asset_id}: skeleton requires an associated avatar and a node path")
        order.add(asset_id, *deps, *([avatar] if avatar else []))
        source = absolute_source(item["source"], native_kind, reject_links=True)
        if source.is_symlink() or not source.is_file() or source.suffix.lower() != suffix:
            raise ValueError(f"{asset_id}: source must be a regular, non-linked {suffix} file: {source}")
        source = source.resolve()
        for relative, original in [(path, source)] + [(path.parent / _relative(rel.as_posix()),
                                                       _unlinked(source.parent, rel)) for rel, _ in sidecars(source)]:
            key = relative.as_posix().casefold()
            if key in paths:
                raise ValueError(f"Batch path collision: {relative} and {paths[key]}")
            paths[key] = relative
            files[relative] = original
        members[asset_id] = {"path": path.as_posix(), "asset_type": kind, "avatar": avatar, "skeleton": skeleton}
    for path in paths.values():
        for parent in path.parents:
            canonical = parent.as_posix().casefold()
            if canonical in paths:
                raise ValueError(f"Batch file/directory collision: {parent}")
    try:
        ordered = tuple(order.static_order())
    except CycleError as exc:
        raise ValueError(f"Cyclic batch dependencies: {exc.args[1]}") from exc
    for asset_id in ordered:
        if asset_id not in members:
            raise ValueError(f"Unknown batch dependency: {asset_id}")
        avatar = members[asset_id]["avatar"]
        if avatar and members.get(avatar, {}).get("asset_type") != "avatar":
            raise ValueError(f"{asset_id}: {avatar} is not a batch avatar")
    return {asset_id: members[asset_id] for asset_id in ordered}, files


def _inventory(root: Path) -> set[str]:
    files = set()
    for entry in root.rglob("*"):
        if entry.is_symlink() or not (entry.is_dir() or entry.is_file()):
            raise ValueError(f"Not a regular batch file or directory: {entry}")
        if entry.is_file():
            files.add(entry.relative_to(root).as_posix())
    return files


def _cache_files(root: Path, group_path: Path, files: set[str]) -> set[Path]:
    # Godot names native cache products <source basename>-<md5 of res:// path>.*.
    prefixes = set()
    for filename in files:
        if filename.endswith(".import"):
            source = group_path / filename.removesuffix(".import")
            checksum = hashlib.md5(f"res://{source.as_posix()}".encode(), usedforsecurity=False).hexdigest()
            prefixes.add(f"{source.name}-{checksum}")
    directory = _unlinked(root, _CACHE)
    products = set()
    if directory.is_dir():
        for file in directory.iterdir():
            basename, separator, tail = file.name.rpartition("-")
            if basename + separator + tail.split(".", 1)[0] in prefixes:
                products.add(_CACHE / file.name)
    return products


def _inspect(root: Path, prefix: str, members: dict, out: Path, timeout: float, results: dict) -> None:
    out.mkdir()
    for asset_id, item in members.items():
        kind = item["asset_type"]
        evidence = out / asset_id
        evidence.mkdir()
        resource = f"{prefix}/{item['path']}"
        checked = inspect_resource(root, resource, evidence, timeout)
        details = checked["resource"]
        results[asset_id] = {"resource_id": resource, "native_import": checked}
        if not checked["ok"] or not resource_matches(_ALIASES.get(kind, kind), details):
            raise ValueError(f"{asset_id}: Godot did not load the requested {kind} data at {resource}")
        if details.get("resource_uid") and not details.get("uid_resolves_to_resource"):
            raise ValueError(f"{asset_id}: Godot did not resolve {details['resource_uid']} to {resource}")
        if kind == "avatar" and not _skinned_skeletons(details):
            raise ValueError(f"{asset_id}: avatar needs a skinned mesh and a resolved nonempty skeleton")
        if item["avatar"]:
            donor = results[item["avatar"]]["native_import"]["resource"]
            rigs = _skinned_skeletons(donor)
            skeleton = item["skeleton"] or (next(iter(rigs)) if len(rigs) == 1 else None)
            if skeleton not in rigs:
                raise ValueError(f"{asset_id}: select a skinned skeleton from {sorted(rigs)}")
            bones = {track["bone"] for clip in details["animation_details"] if clip["name"] != "RESET"
                     for track in clip["tracks"] if track["type"] in {1, 2, 3} and track["bone"]}
            if not bones or bones - rigs[skeleton]:
                raise ValueError(f"{asset_id}: no compatible bone tracks or unknown bones: {sorted(bones - rigs[skeleton])}")
            results[asset_id]["compatible_tracks"] = {"skeleton": skeleton, "bones": sorted(bones)}


def _skinned_skeletons(details: dict) -> dict:
    paths = {mesh["skeleton_path"] for mesh in details["skinned_meshes"]
             if mesh["has_skin"] and mesh["skeleton_resolved"] and mesh["has_mesh"]}
    return {rig["path"]: set(rig["bones"]) for rig in details["skeletons"] if rig["path"] in paths and rig["bones"]}


def _uids(results: dict) -> dict:
    return {key: item["native_import"]["resource"].get("resource_uid") for key, item in results.items()}


def _stage(root: Path, stage: Path) -> None:
    def ignore(directory, names):
        here = Path(directory)
        excluded = {".git"} | ({".godot"} if here == root else set())
        for name in set(names) - excluded:
            item = here / name
            if item.is_symlink() or not (item.is_file() or item.is_dir()):
                raise ValueError(f"Batch staging requires ordinary project files: {item}")
        return excluded

    shutil.copytree(root, stage, ignore=ignore)
    cached = _unlinked(root, _CACHE)
    if cached.exists():
        shutil.copytree(cached, stage / _CACHE, ignore=ignore)
    uid_cache = _unlinked(root, _UID_CACHE)
    if uid_cache.exists():
        (stage / _UID_CACHE).parent.mkdir(exist_ok=True)
        shutil.copy2(uid_cache, stage / _UID_CACHE)


def _publish(root: Path, stage: Path, backup: Path, paths: list[Path], verify, receipt: dict) -> None:
    backups, published, dirs = [], [], []
    try:
        for relative in paths:
            destination = _unlinked(root, relative)
            saved = backup / relative
            if destination.exists():
                saved.parent.mkdir(parents=True, exist_ok=True)
                destination.replace(saved)
                backups.append((destination, saved))
            candidate = stage / relative
            if candidate.exists():
                for parent in reversed(relative.parents):
                    if not (root / parent).exists():
                        (root / parent).mkdir()
                        dirs.append(root / parent)
                candidate.replace(destination)
                published.append(destination)
        verify()
    except Exception:
        try:
            for destination in reversed(published):
                if destination.is_dir():
                    shutil.rmtree(destination)
                else:
                    destination.unlink()
            for destination, saved in reversed(backups):
                saved.replace(destination)
            for directory in reversed(dirs):
                directory.rmdir()
        except OSError as exc:
            receipt["placement"] = {"status": "rollback_failed", "backup": str(backup)}
            raise ValueError(f"Could not restore the previous batch; backups at {backup}: {exc}") from exc
        receipt["placement"] = {"status": "rolled_back"}
        raise


def import_batch(root: Path, manifest: dict, timeout: float) -> dict:
    members, files = _plan(manifest)
    inputs = {file.as_posix() for file in files}
    group_path = _BASE / manifest["group"]
    group = _unlinked(root, group_path)
    old_files, record = set(), {}
    if group.exists():
        if not manifest.get("replace") or not group.is_dir() or not (group / _RECEIPT).is_file():
            raise ValueError(f"Batch destination exists; only an adapter-owned batch may be replaced: {group_path}")
        old_files = _inventory(group) - {_RECEIPT}
        record = json.loads((group / _RECEIPT).read_text(encoding="utf-8"))
        if (not isinstance(record, dict) or record.get("group") != manifest["group"] or record.get("members") != members
                or record.get("files") != sorted(old_files)):
            raise ValueError("Batch replacement must keep the same asset members and managed file inventory")
        old_inputs = set(record.get("inputs", []))
        if old_inputs - inputs or (inputs - old_inputs) & old_files:
            raise ValueError("Replacement cannot remove a source dependency or overwrite a generated file")
    _unlinked(root, Path(".godot/adapter"))
    evidence = evidence_dir(root, "batch-import")
    stage, backup = evidence / "staged-project", evidence / "backup"
    prefix = f"res://{group_path.as_posix()}"
    staged_group = stage / group_path
    staged, verified = {}, {}
    receipt = {"ok": False, "group": manifest["group"], "prefix": prefix, "evidence_dir": str(evidence),
               "placement": {"status": "unchanged"}, "stage_inspection": staged, "target_inspection": verified}
    try:
        _stage(root, stage)
        # Keep extracted images and their cache: Godot reuses them when a GLB's embedded bytes are unchanged.
        old_products = _cache_files(stage, group_path, old_files)
        for relative in _cache_files(stage, group_path, {name + ".import" for name in inputs}):
            (stage / relative).unlink()
        for relative, source in files.items():
            target = staged_group / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        imported = execute(stage, ["--headless", "--import"], evidence / "import.log", timeout)
        receipt["native_import"] = imported
        if not imported["ok"]:
            raise ValueError("Godot staging import failed; see native_import diagnostics")
        new_files = _inventory(staged_group) - {_RECEIPT}
        for filename in new_files:
            if filename.endswith(".import") and filename.removesuffix(".import") not in new_files:
                (staged_group / filename).unlink()
        new_files = _inventory(staged_group) - {_RECEIPT}
        if old_files - new_files:
            raise ValueError(f"Replacement would remove managed files: {sorted(old_files - new_files)}")
        _inspect(stage, prefix, members, evidence / "staging", timeout, staged)
        uids = _uids(staged)
        if record and uids != record.get("uids"):
            raise ValueError("Replacement would change existing Godot resource UIDs")
        (staged_group / _RECEIPT).write_text(json.dumps({"group": manifest["group"], "members": members,
                                                       "files": sorted(new_files), "inputs": sorted(inputs),
                                                       "uids": uids}, indent=2) + "\n")
        new_products = _cache_files(stage, group_path, new_files)

        def verify():
            _inspect(root, prefix, members, evidence / "target", timeout, verified)
            if _uids(verified) != uids:
                raise ValueError("Target project resolved different Godot resource UIDs")

        _publish(root, stage, backup, [group_path, *sorted(old_products | new_products), _UID_CACHE], verify, receipt)
        receipt.update(ok=True, placement={"status": "replaced" if record else "copied", "files": sorted(new_files)},
                       resource_ids={key: item["resource_id"] for key, item in verified.items()}, resource_uids=uids)
    except (OSError, ValueError) as exc:
        receipt["error"] = str(exc)
    finally:
        if receipt["placement"]["status"] != "rollback_failed":
            shutil.rmtree(stage, ignore_errors=True)
            shutil.rmtree(backup, ignore_errors=True)
    return receipt
