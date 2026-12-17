"""Assemble separate Godot Mechanic and UI artifacts into a new local project."""

import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

from .native import resource_path

_CONTRACT = "mechanic_contract.json"
_MECHANIC = "scenes/Mechanic.tscn"
_MAIN = "scenes/Main.tscn"
_UI = "CombatUI.tscn"
_CACHE = {".godot", ".git", "__pycache__", ".DS_Store"}
_UI_EXCLUDES = _CACHE | {"Tests", "browser_play"}


def _json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return data


def _check_tree(root: Path, exclude: set[str]) -> None:
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Expected a real artifact directory: {root}")
    for path in root.iterdir():
        if path.name in exclude:
            continue
        if path.is_symlink():
            raise ValueError(f"Assembly inputs must not contain symlinks: {path}")
        if path.is_dir():
            _check_tree(path, exclude)
        elif not path.is_file():
            raise ValueError(f"Assembly inputs must be regular files: {path}")


def _set_entry(text: str) -> str:
    setting = f'run/main_scene="res://{_MAIN}"'
    section = re.search(r"(?ms)^\[application\][ \t]*(?:;[^\n]*)?\n(.*?)(?=^\[[^\n\]]+\]|\Z)", text)
    # Stop only at a new section header; a config string may contain brackets.
    if section is None:
        raise ValueError("project.godot needs an [application] section")
    body = section[1]
    body, replaced = re.subn(r"(?m)^[ \t]*run/main_scene[ \t]*=[^\n]*$", setting, body)
    if replaced > 1:
        raise ValueError("project.godot defines run/main_scene more than once")
    if not replaced:
        body = body.rstrip() + "\n" + setting + "\n\n"
    return text[:section.start(1)] + body + text[section.end(1):]


def assemble_modules(path: str, mechanic_artifact: str, ui_artifact: str,
                     dry_run: bool = False) -> dict:
    """Compose two artifacts; leave both inputs and existing outputs untouched."""
    from pipeline.code_gen.gen_mechanic.contracts import validate_mechanic_contract

    mechanics = Path(mechanic_artifact).expanduser().absolute()
    ui = Path(ui_artifact).expanduser().absolute()
    project = mechanics / "project"
    source = ui / "generated_ui" if (ui / "generated_ui").is_dir() else ui
    destination = Path(path).expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"Assembly destination already exists: {destination}")
    output = destination.resolve()
    if any(output.is_relative_to(root.resolve()) for root in (mechanics, ui)):
        raise ValueError("Assembly destination must be outside both artifacts")
    if mechanics.is_symlink() or ui.is_symlink():
        raise ValueError("Assembly artifacts must not be symlinks")
    _check_tree(project, _CACHE)
    _check_tree(source, _UI_EXCLUDES)
    config = project / "project.godot"
    if not config.is_file() or not (project / _MECHANIC).is_file():
        raise ValueError(f"Mechanic artifact must contain project/project.godot and project/{_MECHANIC}")
    if any((project / relative).exists() for relative in (_MAIN, _CONTRACT, "assembly_manifest.json")):
        raise ValueError("Mechanic project already contains a reserved assembly output")
    contract_path = mechanics / _CONTRACT
    if contract_path.is_symlink() or not contract_path.is_file():
        raise ValueError(f"Missing regular Mechanic contract: {contract_path}")
    contract = _json(contract_path)
    mechanic_name = contract.get("gameplay_module")
    if not isinstance(mechanic_name, str) or not mechanic_name.strip():
        raise ValueError("Mechanic contract requires gameplay_module")
    valid, errors = validate_mechanic_contract(mechanics, mechanic_name)
    if not valid:
        raise ValueError("; ".join(errors))
    public_api = []
    for entry in contract["public_api_paths"]:
        api = (mechanics / entry).resolve()
        if not api.is_relative_to(project.resolve()):
            raise ValueError(f"Mechanic public API must ship in project/: {entry}")
        relative = api.relative_to(project.resolve())
        if _CACHE.intersection(relative.parts):
            raise ValueError(f"Mechanic public API cannot be in an excluded directory: {entry}")
        public_api.append(relative.as_posix())
    if not (source / _UI).is_file():
        raise ValueError(f"UI artifact must contain {_UI}: {source}")
    manifest = source / "ui_binding_manifest.json"
    ui_name = ui.name
    if manifest.is_file():
        data = _json(manifest)
        expected = {key: contract[key] for key in ("schema_version", "contract_version", "gameplay_module")}
        expected["sha256"] = hashlib.sha256(contract_path.read_bytes()).hexdigest()
        associated = data.get("mechanic_contract")
        if (data.get("schema_version") != "gamefactory3a.ui_binding_manifest.v1"
                or not isinstance(associated, dict)
                or any(associated.get(key) != value for key, value in expected.items())):
            raise ValueError("UI binding manifest does not match the Mechanic contract")
        ui_name = data.get("ui_module")
    if not isinstance(ui_name, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", ui_name):
        raise ValueError(f"Invalid UI module name: {ui_name!r}")
    ui_prefix = f"ui/{ui_name}"
    ui_scene = f"{ui_prefix}/{_UI}"
    if (project / ui_prefix).exists() or ((project / "ui").exists() and not (project / "ui").is_dir()):
        raise ValueError(f"Mechanic project already owns UI destination: {ui_prefix}")
    configured = _set_entry(config.read_text(encoding="utf-8"))
    result = {"ok": True, "status": "planned" if dry_run else "assembled", "project": str(output),
              "mechanic_module": mechanic_name, "ui_module": ui_name, "composition_root": _MAIN,
              "mechanic_entry_scene": _MECHANIC, "ui_entry_scene": ui_scene,
              "mechanic_contract": _CONTRACT, "public_api_paths": public_api,
              "ui_contract_verified": manifest.is_file()}
    if dry_run:
        return result
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".godot-assembly-", dir=output.parent) as temporary:
        staging = Path(temporary) / "project"
        shutil.copytree(project, staging, ignore=shutil.ignore_patterns(*_CACHE))
        target = staging / ui_prefix
        shutil.copytree(source, target, ignore=shutil.ignore_patterns(*_UI_EXCLUDES))
        for item in target.rglob("*"):
            if item.suffix.lower() in {".tscn", ".tres", ".gd"} and item.is_file():
                def relocate(match):
                    relative = match[1]
                    if resource_path(target, "res://" + relative).is_file():
                        return f"res://{ui_prefix}/{relative}"
                    return match[0]
                original = item.read_text(encoding="utf-8")
                updated = re.sub(r'res://(?:ui|generated_ui)/([^"\s]+)', relocate, original)
                if updated != original:
                    item.write_text(updated, encoding="utf-8")
        (staging / _MAIN).write_text(
            '[gd_scene load_steps=3 format=3]\n\n'
            f'[ext_resource type="PackedScene" path="res://{_MECHANIC}" id="1"]\n'
            f'[ext_resource type="PackedScene" path="res://{ui_scene}" id="2"]\n\n'
            '[node name="Main" type="Node"]\n\n'
            '[node name="Mechanic" parent="." instance=ExtResource("1")]\n\n'
            '[node name="UI" parent="." instance=ExtResource("2")]\n', encoding="utf-8")
        (staging / "project.godot").write_text(configured, encoding="utf-8")
        shutil.copy2(contract_path, staging / _CONTRACT)
        (staging / "assembly_manifest.json").write_text(
            json.dumps({"schema_version": "gamefactory3a.godot_module_assembly.v1", **result},
                       indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise ValueError(f"Assembly destination already exists: {output}")
        staging.rename(output)
    return result
