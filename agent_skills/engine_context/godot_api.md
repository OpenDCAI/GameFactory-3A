# Godot Native APIs and Optional Adapter Client

## Versions

Check the active engine via `godot --version`. Verified baseline: **Godot 4.4.1**. Project `config_version` is the project file format version, not the engine version.

- Godot 3.x instantiates scenes with `PackedScene.instance()`; Godot 4.x uses `instantiate()`.
- 3D characters migrated from 3.x `KinematicBody3D` to 4.x `CharacterBody3D`; in 4.x, assign `velocity` first and then call parameterless `move_and_slide()`.
- Starting with Godot 4.3, the default FBX importer switched to ufbx; older projects may still configure FBX2glTF. Check Import settings against the target version's supported formats.
- Godot 4 uses `res://` for project resource paths and `user://` for persistent user data. Import cache paths are not stable resource IDs.

## Native Engine Functions and Commands

| Capability | Native Entry Point / API | Notes |
|---|---|---|
| Create project | Project Manager -> New Project; create `project.godot` | Configure renderer, main scene, and project directory |
| Environment / Version | `Engine.get_version_info()`; `ProjectSettings` | `config_version` is project format; inspect plugins and export presets separately |
| Project check | `--headless --path <project> --editor --quit`; `ResourceLoader.exists()` | Combine with checks for main scene, scripts, and references |
| Import assets | Place files in project for Editor import; `ResourceLoader.load(path)` | Use `res://` source paths; choose entrypoints explicitly for directory bundles |
| Asset lookup | `ResourceLoader.list_directory(path)`; `DirAccess` | Query `res://` resources; exported packs may differ from source directories |
| Compile / Test | `godot --headless --path <project> --editor --quit`; project test runner | Verifies imports/scripts/scenes; tests require a project runner or plugin |
| Package | `--export-debug <preset> <path>` / `--export-release <preset> <path>` | Requires configured export presets and matching export templates |
| Launch | `godot --path <project>`; `--editor`; `--path <project> <scene>` | Local executable runs in foreground; Player/Web runs exported outputs |
| Status / Stop | OS process query/termination; `SceneTree.quit()` | `quit()` exits from inside the game; external processes are managed by the launcher |
| Playtest / Input | `Input.parse_input_event()`; `--write-movie`; project test scripts | Injected events are in-game synthetic input; recording/assertions use project scripts or test runners |
| Logs | `print()` / `push_warning()` / `push_error()`; process stdout/stderr | Log verbosity and destination depend on launch flags |
| Scenes / Movement | `PackedScene.instantiate()`, `Node.add_child()`; `CharacterBody3D.move_and_slide()` | 3.x used `instance()`; 4.x sets `velocity` before calling `move_and_slide()` |

Common imported resources: models/scenes `PackedScene`, animations `AnimationLibrary` / `Animation`, audio `AudioStream`, textures `Texture2D`, materials `Material`; video playback uses `VideoStreamPlayer` and a supported `VideoStream`. GLB/FBX import results depend on importer settings; verify imported assets with `ResourceLoader.load()`.

Official references: [Godot 4.4 3D Import Formats](https://docs.godotengine.org/en/4.4/tutorials/assets_pipeline/importing_3d_scenes/available_formats.html) · [Command Line Tutorial](https://docs.godotengine.org/en/4.4/tutorials/editor/command_line_tutorial.html) · [CharacterBody3D 4.4](https://docs.godotengine.org/en/4.4/classes/class_characterbody3d.html) · [ResourceLoader 4.4](https://docs.godotengine.org/en/4.4/classes/class_resourceloader.html) · [Input 4.4](https://docs.godotengine.org/en/4.4/classes/class_input.html)

## Optional: Python Adapter Client

Use `from engine_adapters.godot import GodotClient` outside the project. Game scripts do not depend on the Python Client. Results return operation status, data, artifacts, and diagnostics; read playtest outcomes from `data.verdict`.

| Module | Methods | Purpose and Key Parameters |
|---|---|---|
| `project` | `create(template="native"|"framework")`; `info(check_runtime=False)`; `validate(checks=None, fix=False)` | `native` does not install a game framework |
| `assets` | `import_assets(sources)`; `bind(...)`; `list(kind=None)` | `{path, kind, options?}`; set `options.entrypoint` when a scene bundle has multiple `.tscn` files |
| `build` | `compile(run_tests=False)`; `package(platform=None, out="", config="release", smoke_test=False)` | Uses configured export presets; unavailable targets explicitly return unsupported |
| `runtime` | `launch(mode="native"|"game"|"editor"|"player"|"web", map=None)`; `status(handle)`; `stop(handle)` | `game` aliases `native`; pass exported builds via `engine_options.build_path` |
| `playtest` | `run(plan)`; `logs(handle, level="all")` | Recording requires a graphical desktop; verdict is `needs_review` without observable assertions |

Usage pattern: `with GodotClient("/abs/Game") as c:`. See [Playtest Contract and Assertions](playtest.md). When exporting existing projects for macOS universal/arm64, ensure `rendering/textures/vram_compression/import_etc2_astc=true`; when relying on Player stdout, set `application/run/flush_stdout_on_print=true` and re-export the `.app` (unzip `.zip` archives first).
