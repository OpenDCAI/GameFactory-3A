"""Install self-contained editor packages without renaming or overwriting them."""

import filecmp
import json
from pathlib import Path
import re
import shutil

from .. import native
from .client import _run_asset_script

_ASSET_FILE = re.compile(r"(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.uasset")
_SIDECARS = (".uexp", ".ubulk", ".uptnl", ".m.ubulk", ".o.ubulk", ".opt.ubulk", ".upayload")


def _destination(content: Path, relative: str) -> Path:
    destination = content
    for part in relative.split("/"):
        if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
            raise ValueError(f"Not a real project content directory: {destination}")
        if destination.is_dir() and any(p.name != part and p.name.casefold() == part.casefold()
                                        for p in destination.iterdir()):
            raise ValueError(f"Case-insensitive UE package collision: {destination / part}")
        destination /= part
    if destination.is_symlink():
        raise ValueError(f"Destination package is a symbolic link: {destination}")
    return destination


def _plan(root: Path, manifest: Path) -> tuple[str, dict[str, tuple[Path, Path, bool]]]:
    if manifest.suffix.lower() != ".json":
        raise ValueError("ue_package requires a JSON bundle manifest, not a loose .uasset")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("schema") != "a3game.ue_package.v1"
            or not isinstance(data.get("entry"), str) or not isinstance(data.get("files"), list)):
        raise ValueError("ue_package manifest requires schema a3game.ue_package.v1, entry and files")
    source = manifest.parent / "Content"
    if source.is_symlink():
        raise ValueError("Bundle Content must be a real directory")
    plan = {}
    seen = set()
    folders = {}
    for relative in data["files"]:
        if not isinstance(relative, str) or not _ASSET_FILE.fullmatch(relative):
            raise ValueError(f"Expected an uncooked .uasset path relative to Content: {relative!r}")
        if relative.casefold() in seen:
            raise ValueError(f"Duplicate UE package: {relative}")
        seen.add(relative.casefold())
        for parent in Path(relative).parents:
            name = parent.as_posix()
            if folders.setdefault(name.casefold(), name) != name:
                raise ValueError(f"Inconsistent case in bundle Content path: {relative}")
        original = source / relative
        if not original.is_file() or original.resolve() != original:
            raise ValueError(f"Bundle package is missing or linked: {original}")
        destination = _destination(root / "Content", relative)
        sidecars = {original.stem.casefold() + ext for ext in _SIDECARS}
        for filename in (original, destination):
            if filename.parent.is_dir() and any(sibling.name.casefold() in sidecars
                                                for sibling in filename.parent.iterdir()):
                raise ValueError(f"Package sidecars are not supported: {filename}")
        level = _destination(root / "Content", relative.removesuffix(".uasset") + ".umap")
        if level.exists():
            raise ValueError(f"Destination already contains a level with this package name: {destination}")
        reused = destination.is_file() and filecmp.cmp(original, destination, shallow=False)
        if destination.exists() and not reused:
            raise ValueError(f"Destination package differs; will not overwrite: {destination}")
        plan["/Game/" + relative.removesuffix(".uasset")] = (original, destination, reused)
    entry = data["entry"]
    if entry not in plan:
        raise ValueError("Manifest entry must be the /Game package name of a listed .uasset")
    return entry, plan


def import_native_package(root: Path, manifest: Path, timeout: float,
                          expected_classes: tuple[str, ...] = ()) -> dict:
    entry, plan = _plan(root, manifest)
    response = {"mode": "native_package", "asset_type": "ue_package", "resource_id": None,
                "artifacts": [], "placement": {"status": "not_written", "files": []}}
    editor = native.editor(native.ue_root())
    if editor is None:
        return native.not_verified("import_asset") | response

    evidence = native.evidence_dir(root, "native-package")
    request = evidence / "request.json"
    report = evidence / "report.json"
    request.write_text(json.dumps({"entry": entry, "packages": list(plan), "expected_classes": expected_classes}), encoding="utf-8")
    created_dirs, copied = [], []
    reused = [str(target) for _, target, exists in plan.values() if exists]
    completed, rollback_errors = False, []
    result = {}
    try:
        for original, target, exists in plan.values():
            if exists:
                continue
            new_dirs = []
            directory = target.parent
            while not directory.exists():
                new_dirs.append(directory)
                directory = directory.parent
            for directory in reversed(new_dirs):
                directory.mkdir()
                created_dirs.append(directory)
            with original.open("rb") as src, target.open("xb") as dst:
                copied.append(target)
                shutil.copyfileobj(src, dst)
        result = _run_asset_script(root, editor, Path(__file__).with_name("verify_native_package.py"),
                                   report, evidence / "editor.log", timeout,
                                   {"A3GAME_UE_REQUEST": str(request), "A3GAME_UE_REPORT": str(report)},
                                   commandlet=True)
        completed = result.get("ok") is True and bool(result.get("asset_path"))
    except OSError as exc:
        result = {"ok": False, "error": str(exc)}
    finally:
        if not completed:
            # Never roll back packages that were already in the project.
            for target in reversed(copied):
                try:
                    target.unlink(missing_ok=True)
                except OSError as exc:
                    rollback_errors.append({"path": str(target), "error": str(exc)})
            for directory in reversed(created_dirs):
                try:
                    directory.rmdir()
                except OSError:
                    pass  # Unreal or another operation may have added files.

    if completed:
        placement = {"status": "copied" if copied else "reused",
                     "files": [str(target) for target in copied] + reused, "reused": reused}
    else:
        placement = {"status": "rolled_back" if copied else "not_written", "files": reused, "reused": reused}
        if rollback_errors:
            placement.update(status="rollback_failed", rollback_errors=rollback_errors,
                             files=reused + [row["path"] for row in rollback_errors])
    response.update(result, placement=placement, ok=completed, report=str(report))
    if completed:
        resource = result["asset_path"]
        response.update(resource_id=resource, artifacts=[{"type": "ue_package", "path": resource,
                                                         "resource_id": resource, "state": "imported"}])
    elif not response.get("error"):
        response["error"] = "Unreal did not confirm the package entry object"
    return response
