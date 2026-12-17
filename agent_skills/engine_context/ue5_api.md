# Unreal Engine Native APIs and Optional Adapter Client

## Versions

Check the actual Editor version in **Help -> About Unreal Editor**; `.uproject` `EngineAssociation` is an installation association identifier, not always a full version string. Verified baseline: **UE 5.4.4**. UE 5.5/5.6 are reference ranges and should be verified with the matching Editor and UBT.

- Editor Python requires enabling `PythonScriptPlugin`. The Python API runs inside the Unreal Editor process, not via `import unreal` in system Python.
- FBX import pipelines vary across engine versions and project settings. When using Interchange, do not rely on `AssetImportTask.destination_name` for renaming; configure naming in the pipeline and read back imported assets from the receipt.
- `EngineAssociation` is determined by the installed/associated Unreal version; do not treat a hardcoded template string as the active engine version.

## Native Engine Functions and Commands

| Capability | Native Entry Point / API | Notes |
|---|---|---|
| Create project | Unreal Project Browser templates; `.uproject`, `Config`, `Source` | For C++ projects, verify Game/Editor targets and module rules |
| Environment / Version | Editor About; startup log `Engine Version`; Python `unreal.SystemLibrary.get_engine_version()` | `.uproject` `EngineAssociation` is an installation identifier |
| Project check | UBT/UHT compilation; Editor project load and asset reference checks | Map and folder rules can be checked via Editor Python or validation scripts |
| Import assets | `AssetImportTask`; `AssetToolsHelpers...import_asset_tasks([task])`; `task.get_objects()` | Editor Python; disk path source -> `/Game/...` destination; requires `PythonScriptPlugin` |
| Asset lookup | Asset Registry `get_assets(ARFilter)` / `get_assets_by_path()` | Returns `AssetData`; wait for Asset Registry scanning to finish before querying |
| Compile / Test | UBT `Build.sh` / `Build.bat`; Automation Test Framework | Match target, platform, and configuration to the project; tests are project-defined |
| Package | UAT `RunUAT BuildCookRun` | Specify maps, platform, and configuration; retain Cook/Package logs |
| Launch | `UnrealEditor <uproject> <map> -game`; Player executable | `-game` and Editor PIE are different runtime modes |
| Status / Stop | OS process/PID query and termination; Unreal log status | Editor, Game, and Player processes are managed by the launcher tool |
| Playtest / Input | Automation Test Framework / Functional Testing; OS keyboard/mouse injection tools | Distinguish synthetic test input from OS input; expose a project state hook |
| Logs | `-log` / `-AbsLog=<file>`; Automation Test Report | Editor/Game can direct output to a specific log file |
| Runtime Input / Refs | `UInputComponent::BindKey`; C++ `UPROPERTY` or Blueprint references | Separate from Editor import Python scripts |

Common native asset types include `StaticMesh`, `SkeletalMesh`, `AnimSequence`, `Texture2D`, `Material`, `SoundWave`, Media Framework assets, fonts, and DataTables. Inspect actual imported classes via `task.get_objects()`; FBX, GLB, PLY, video, and Gaussian Splat import support depends on engine version, Interchange pipelines, and plugins.

Official references: [AssetImportTask UE 5.4](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AssetImportTask?application_version=5.4) · [AssetImportTask UE 5.6](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AssetImportTask?application_version=5.6) · [Asset Registry Python 5.4](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AssetRegistry?application_version=5.4) · [Automation Tests](https://dev.epicgames.com/documentation/en-us/unreal-engine/run-automation-tests-in-unreal-engine) · [BuildCookRun](https://dev.epicgames.com/documentation/en-us/unreal-engine/build-operations-cooking-packaging-deploying-and-running-projects-in-unreal-engine) · [Command Line](https://dev.epicgames.com/documentation/en-us/unreal-engine/command-line-arguments-in-unreal-engine)

## Optional: Python Adapter Client

Use `from engine_adapters.ue5 import UEClient` outside the project. Generated C++, Blueprints, and asset references do not depend on this package. Check `ok`, `diagnostics`, and `artifacts` on returned results.

| Module | Methods | Purpose and Key Parameters |
|---|---|---|
| `project` | `create(template="native"|"framework")` | Create/attach C++ project; `info(check_runtime=False)`; `validate(checks=None, fix=False)` |
| `assets` | `import_assets(sources)`; `bind(...)`; `list(kind=None)` | Supports local assets and scene manifests; animation FBX accepts `options.skeleton` |
| `build` | `compile(run_tests=False)`; `package(platform=None, out="", config="release", maps=None, smoke_test=False)` | Compilation supports `engine_options.target/configuration`; set `timeout` for long operations |
| `runtime` | `launch(mode="editor"|"game"|"player", map=None)`; `status(handle)`; `stop(handle)` | Player mode requires `engine_options.build_path` |
| `playtest` | `run(plan)`; `logs(handle, level="all")` | Requires a renderable desktop; assertions read game snapshots; verdict in `data.verdict` |

Usage pattern: `with UEClient("/abs/Game") as c:`. New `native` projects start on the empty `/Engine/Maps/Entry` map—before release, update `GameDefaultMap` and `EditorStartupMap` in `Config/DefaultEngine.ini` to your `/Game/...` level.

[Automated Playtest](playtest.md): The `native` template does not install the recording plugin by default. Editor playtesting installs and enables `A3GamePlaytest` automatically; packaged playtesting requires running `c.project.create(engine_options={"install_playtest": True})` before packaging (or passing `install_playtest=true` via CLI/MCP). Prefer running this on a test copy. Before final delivery, close the Editor, remove the plugin entry from `.uproject` `Plugins`, move `Plugins/A3GamePlaytest` out of the project, recompile and repackage to a clean directory, and verify standalone launch. Do not make gameplay depend on the plugin.
