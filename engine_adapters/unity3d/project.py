"""Create or adopt a Unity project with the Editor bridge in place."""

import json
from pathlib import Path
from uuid import uuid4

from ..common.shared import install_runtime
from . import native

_EDITOR_VERSION = "2022.3.0f1"
_OPTIONAL_DEPENDENCIES = {"com.unity.cloud.gltfast": "6.16.0"}
_BUILTIN_MODULES = dict.fromkeys((
    "com.unity.modules.animation", "com.unity.modules.audio", "com.unity.modules.imageconversion",
    "com.unity.modules.imgui", "com.unity.modules.jsonserialize", "com.unity.modules.particlesystem",
    "com.unity.modules.physics", "com.unity.modules.physics2d", "com.unity.modules.screencapture",
    "com.unity.modules.ui", "com.unity.modules.video",
), "1.0.0")
_PARTICLE_PACKAGE = "com.unity.modules.particlesystem"
_GRAPH_PACKAGE = "com.unity.visualeffectgraph"


def _project_packages(root: Path) -> set[str]:
    packages = set()
    for name in ("manifest.json", "packages-lock.json"):
        try:
            data = json.loads((root / "Packages" / name).read_bytes())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("dependencies"), dict):
            packages.update(data["dependencies"])
    return packages


def _install_vfx(root: Path) -> dict:
    source = Path(__file__).with_name("vfx")
    dest = "Assets/A3Game/VFX"
    result = install_runtime(root, source / "A3GameVFX.cs", f"{dest}/A3GameVFX.cs")
    packages = _project_packages(root)
    for key, requirements, files in (
        ("particle_presets", {_PARTICLE_PACKAGE}, ("A3GameParticlePresets.cs", "Resources/A3GameSoftParticle.shader")),
        ("graph", {_GRAPH_PACKAGE, "com.unity.modules.vfx"}, ("A3GameVFXGraph.cs",)),
    ):
        if packages.isdisjoint(requirements):
            result[key] = {"status": "missing_dependency", "packages": sorted(requirements)}
        else:
            installed = [install_runtime(root, source / Path(file).name, f"{dest}/{file}") for file in files]
            states = {file["status"] for file in installed}
            result[key] = {"status": next(state for state in ("preserved", "installed", "already_installed")
                                          if state in states), "files": installed}
    result["graph"]["authoring_package_declared"] = _GRAPH_PACKAGE in packages
    return result


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(text)


def create_project(path: str, name: str = "", install_framework: bool = False,
                   install_dependencies: bool = True, timeout: float = 900, *,
                   include_builtin_modules: bool = False) -> dict:
    """Create a minimal Unity project. Repeats only add what is missing."""

    root = Path(path).expanduser().resolve()
    settings = root / "ProjectSettings" / "ProjectVersion.txt"
    editor = native.editor()
    created = False
    if not settings.exists():
        for relative in ("Assets/Imported", "Assets/Scenes", "Packages"):
            (root / relative).mkdir(parents=True, exist_ok=True)
        _write(settings, f"m_EditorVersion: {native.editor_version(editor) or _EDITOR_VERSION}\n")
        manifest = root / "Packages" / "manifest.json"
        if not manifest.exists():
            dependencies = dict(_BUILTIN_MODULES) if include_builtin_modules else {}
            if install_dependencies:
                dependencies.update(_OPTIONAL_DEPENDENCIES)
                dependencies["com.unity.modules.animation"] = "1.0.0"
                if install_framework:
                    dependencies[_PARTICLE_PACKAGE] = "1.0.0"
            _write(manifest, json.dumps({"dependencies": dependencies}, indent=2) + "\n")
        scene = root / "Assets/Scenes/Main.unity"
        if not scene.exists():
            _write(scene, "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!29 &1\n"
                   "SceneSettings:\n  m_ObjectHideFlags: 0\n")
        build_settings = settings.with_name("EditorBuildSettings.asset")
        if not build_settings.exists():
            meta = scene.with_suffix(".unity.meta")
            if not meta.exists():
                _write(meta, f"fileFormatVersion: 2\nguid: {uuid4().hex}\nDefaultImporter:\n  externalObjects: {{}}\n")
            guid = next((line[5:].strip() for line in meta.read_text().splitlines()
                         if line.startswith("guid:")), "")
            if not guid:
                raise ValueError("Main.unity.meta is missing its scene GUID")
            _write(build_settings,
                   "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!1045 &1\n"
                   "EditorBuildSettings:\n  m_ObjectHideFlags: 0\n  serializedVersion: 2\n"
                   "  m_Scenes:\n  - enabled: 1\n    path: Assets/Scenes/Main.unity\n"
                   f"    guid: {guid}\n  m_configObjects: {{}}\n")
        created = True

    framework = {"status": "not_requested"}
    if install_framework:
        bridge = root / native.BRIDGE
        bridge.parent.mkdir(parents=True, exist_ok=True)
        if bridge.is_file() and bridge.read_text(encoding="utf-8") != native.bridge_source():
            framework = {"status": "updated", "path": str(bridge)}
        elif bridge.is_file():
            framework = {"status": "already_installed", "path": str(bridge)}
        else:
            bridge.write_text(native.bridge_source(), encoding="utf-8")
            framework = {"status": "installed", "path": str(bridge)}

    saves = (install_runtime(root, Path(__file__).with_name("saves") / "PlayerSaveSlots.cs",
                             "Assets/A3Game/Save/PlayerSaveSlots.cs") if install_framework else {"status": "not_requested"})
    vfx = _install_vfx(root) if install_framework else {"status": "not_requested"}
    return {"ok": True, "project": str(root), "created": created,
            "entry_point": str(root / "Assets" / "Scenes" / "Main.unity"),
            "framework": framework, "save_runtime": saves, "vfx_runtime": vfx,
            "editor": str(editor) if editor else None,
            "editor_available": editor is not None,
            "dependencies": {"status": "not_requested"}}
