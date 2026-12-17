"""Create or adopt a minimal Unreal project (``.uproject`` + Config + Source)."""

import json
import re
from pathlib import Path

from ..common.shared import install_runtime
from . import native
from .playtest.client import install_recorder

_REQUIRED = ("Config/DefaultEngine.ini", "Config/DefaultGame.ini", "Source")

_TARGET = """using UnrealBuildTool;
using System.Collections.Generic;

public class {name}Target : TargetRules
{{
    public {name}Target(TargetInfo Target) : base(Target)
    {{
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.V4;
        ExtraModuleNames.Add("{name}");
    }}
}}
"""
_EDITOR_TARGET = """using UnrealBuildTool;
using System.Collections.Generic;

public class {name}EditorTarget : TargetRules
{{
    public {name}EditorTarget(TargetInfo Target) : base(Target)
    {{
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.V4;
        ExtraModuleNames.Add("{name}");
    }}
}}
"""
_MODULE = """using UnrealBuildTool;

public class {name} : ModuleRules
{{
    public {name}(ReadOnlyTargetRules Target) : base(Target)
    {{
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new string[] {{ "Core", "CoreUObject", "Engine", "InputCore" }});
    }}
}}
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(text)


def create_project(path: str, name: str = "", install_framework: bool = False,
                   install_dependencies: bool = True, timeout: float = 900, *,
                   install_playtest: bool = False) -> dict:
    """Create a minimal ``.uproject``. Repeats only add what is missing."""

    if type(install_playtest) is not bool:
        raise ValueError('install_playtest must be a boolean')
    root = Path(path).expanduser().resolve()
    existing = native.project_file(root)
    created = existing is None
    if created:
        # A C# module name cannot contain a hyphen, and the .Build.cs file is
        # compiled as C#, so normalise the project name the same way.
        project_name = re.sub(r"[^A-Za-z0-9_]", "", (name or root.name)) or "A3Game"
        uproject = root / f"{project_name}.uproject"
        _write(uproject, json.dumps({
            "FileVersion": 3,
            "EngineAssociation": "5.4",
            "Category": "",
            "Description": "",
            "Modules": [{
                "Name": project_name,
                "Type": "Runtime",
                "LoadingPhase": "Default",
            }],
            "Plugins": [
                {"Name": "PythonScriptPlugin", "Enabled": True},
                {"Name": "AndroidFileServer", "Enabled": False},
            ],
        }, indent=2) + "\n")
        _write(root / "Config" / "DefaultEngine.ini",
               "[/Script/EngineSettings.GameMapsSettings]\n"
               "GameDefaultMap=/Engine/Maps/Entry\n"
               "EditorStartupMap=/Engine/Maps/Entry\n")
        _write(root / "Config" / "DefaultGame.ini", "[/Script/EngineSettings.GeneralProjectSettings]\n")
        (root / "Content").mkdir(parents=True, exist_ok=True)
        # UBT needs a target rules file and a module rules file, or it cannot
        # resolve `<Name>Editor` and the build fails before compiling anything.
        _write(root / "Source" / f"{project_name}.Target.cs", _TARGET.format(name=project_name))
        _write(root / "Source" / f"{project_name}Editor.Target.cs",
               _EDITOR_TARGET.format(name=project_name))
        module = root / "Source" / project_name
        _write(module / f"{project_name}.Build.cs", _MODULE.format(name=project_name))
        _write(module / f"{project_name}.cpp",
               '#include "Modules/ModuleManager.h"\n'
               f'IMPLEMENT_PRIMARY_GAME_MODULE(FDefaultGameModuleImpl, {project_name}, "{project_name}");\n')
    else:
        uproject = existing

    playtest_runtime = install_recorder(root) if install_framework or install_playtest else {"status": "not_requested"}
    if playtest_runtime['status'] == 'conflict':
        return {'ok': False, 'project': str(root), 'playtest_runtime': playtest_runtime,
                'error': playtest_runtime.get('error') or 'Conflicting A3GamePlaytest plugin'}
    framework = {"status": "not_requested"}
    saves = _install_plugin(root, "saves", "A3GameSave") if install_framework else {"status": "not_requested"}
    vfx = _install_plugin(root, "vfx", "A3GameVFX") if install_framework else {"status": "not_requested"}
    if install_framework:
        vfx["editor_presets"] = [install_runtime(root, source, f"Content/Python/a3game_niagara/{source.name}")
                                for source in sorted((Path(__file__).with_name("vfx") / "editor").glob("*.py"))]
    editor = native.editor(native.ue_root())
    return {"ok": True, "project": str(root), "project_file": str(uproject),
            "created": created,
            "entry_point": str(uproject),
            "framework": framework, "playtest_runtime": playtest_runtime,
            "save_runtime": saves, "vfx_runtime": vfx,
            "editor": str(editor) if editor else None,
            "editor_available": editor is not None,
            "missing": [rel for rel in _REQUIRED if not (root / rel).exists()]}


def _install_plugin(root: Path, category: str, name: str) -> dict:
    bundle = Path(__file__).with_name(category) / name
    destination = f"Plugins/{name}"
    files = [install_runtime(root, source, f"{destination}/{source.relative_to(bundle).as_posix()}")
             for source in sorted(bundle.rglob("*")) if source.is_file()]
    statuses = {file["status"] for file in files}
    status = next(value for value in ("preserved", "installed", "already_installed") if value in statuses)
    return {"status": status, "path": destination, "files": files}
