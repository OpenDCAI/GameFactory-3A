# Engine prerequisites for importing generated assets

Use Python 3.10+ for the unified CLI. See the [engine reference](../../agent_skills/engine_context/engine_overview.md) for native APIs and optional clients. The launcher guides cover [Three.js](three_js/README.md), [Unity](unity/README.md), [Unreal](ue5/README.md), [Godot](godot/README.md) and [Blender](blender/README.md).

## UE5

| Requirement | How |
|---|---|
| **Python Editor Script Plugin** enabled | `Edit ▸ Plugins ▸ Scripting ▸ Python Editor Script Plugin`, or add to the `.uproject`: `"Plugins": [{"Name": "PythonScriptPlugin", "Enabled": true}]` |
| glTF import | Interchange handles `.glb` / `.gltf` in UE 5.x with no extra plugin. If an import yields nothing, check that the Interchange plugins are enabled |
| Editor binary | Set `A3GAME_UE_ROOT` to the Unreal installation. Compile the project Editor module before imports. |

Without touching the `.uproject`, the plugin can be enabled for one run by
passing `-EnablePlugins=PythonScriptPlugin` to `UnrealEditor`.

## Unity

| Requirement | How |
|---|---|
| **glTFast** | `Window ▸ Package Manager ▸ + ▸ Add package by name ▸ com.unity.cloud.gltfast`, or add `"com.unity.cloud.gltfast": "6.16.0"` to `Packages/manifest.json`. Unity has no built-in glTF importer |
| Editor binary | Set `A3GAME_UNITY_EXECUTABLE` to a licensed Editor executable. |

FBX and OBJ need nothing installed. If glTFast cannot be added to a project,
generate FBX instead: `MeshyModel(output_format="fbx")`.

Verified against Unity 6000.5.2f1 with glTFast 6.16.0, built-in render pipeline.
URP and HDRP material conversion is untested.

## Godot 4

| Requirement | How |
|---|---|
| Engine install | Run `scripts/engine_install/godot/install.sh --json` or `install.cmd --json`; the pinned official archive is SHA-512 verified, atomically installed/reused, version-probed, and emitted as PATH/config output |
| Project | Use a directory containing `project.godot`; after engine validation, create a minimal project with `python3 -m engine_adapters.godot --project <dir> create-project` |
| Editor binary | Set `A3GAME_GODOT_EXECUTABLE`; `A3GAME_GODOT` and legacy `AAAGF_GODOT` are fallbacks, followed by `godot4` or `godot` on `PATH` |
| Import | Godot's built-in glTF/GLB importer needs no addon; the adapter stages the file under `res://` and runs `godot --headless --path <project> --import` |
| Python | Python 3.10+ standard library; the adapter does not require Python 3.12 or an engine SDK package |

Use GLB when practical. A `.gltf` file may reference sidecar buffers and images;
the public `GodotClient.assets` path validates and stages those sidecars
together.
See the [Godot installer guide](godot/README.md).

## Editor sessions

Close a project before importing it through a separate Editor process to avoid project locks and stale asset views.
