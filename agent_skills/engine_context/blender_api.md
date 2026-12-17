# Blender Native APIs and Optional Adapter Client

## Versions

Check `blender --version` or `bpy.app.version`. Repository verified baseline: **4.5.3**.

- In Blender 4.x, OBJ import uses `bpy.ops.wm.obj_import`; older scripts may use legacy importer operators. Check operator registration at runtime rather than inferring solely from the major version.
- PLY uses `bpy.ops.wm.ply_import` (confirm registration for the target build). FBX/glTF use their respective importer operators, and all `bpy` asset operations must execute inside Blender's Python environment.
- Blender projects are typically saved as `.blend` files; script-driven games may also use a `.py` entry point. Blender does not have a general-purpose standalone Player packaging step.
- Starting in Blender 4.4, Action/F-Curve data structures introduced layered/slotted Actions; do not assume legacy `action.fcurves` access works uniformly across old and new projects.

## Native Engine Functions and Commands

| Capability | Native Entry Point / API | Notes |
|---|---|---|
| Create project | Create project directory; save `.blend` via GUI or `bpy.ops.wm.save_as_mainfile()` | Project layout and entry script are project-defined |
| Environment / Version | `bpy.app.version_string`, `bpy.app.version`, `bpy.data.filepath`, `bpy.context.preferences.addons` | Blender Python is bundled with the executable; verify importer operator registration |
| Project check | Open `.blend`; inspect scene/objects via `bpy.data`; `python -m py_compile` for scripts | Valid Python syntax does not guarantee runtime Blender API calls succeed |
| Import assets | `bpy.ops.wm.obj_import(filepath=...)`; `bpy.ops.wm.ply_import(...)`; FBX/glTF importers | Disk path source; preserve MTL/textures; verify `FINISHED` and created objects |
| Asset lookup | `pathlib.Path.glob()` / `os.scandir()`; `bpy.data.objects/materials/actions` | File enumeration and active `.blend` datablock queries serve different purposes |
| Compile / Test | `blender --background --python-exit-code 1 --python <script.py>`; `python -m py_compile` | Blender scripts must run inside Blender; tests are project-defined |
| Package / Publish | Save `.blend`; pack external resources | No general standalone Player packaging step |
| Launch | `blender <file.blend>`; `blender --python <game.py>` | GUI and background environments differ; background mode lacks a View3D context |
| Status / Stop | OS process query/termination; scripts may exit via `bpy.ops.wm.quit_blender()` | Process lifecycle is managed by the launcher tool |
| Playtest / Input | Blender `bpy`, timers, and rendering; project-authored deterministic simulation | Test driver, input handling, and assertions are project-defined |
| Logs | Blender stdout/stderr, System Console; Python `logging` | Log destination depends on launch mode |
| Animation | `keyframe_insert()`; Action slot/channelbag API | Blender 4.4+ layered Actions differ from legacy Action F-Curve access |

Common asset loaders: OBJ/PLY/FBX/glTF via `bpy.ops` importers; textures via `bpy.data.images.load()`, audio via `bpy.data.sounds.load()`, video via `bpy.data.movieclips.load()`, fonts via `bpy.data.fonts.load()`. Verify exact operator names for the installed Blender version and enabled importers.

Official references: [OBJ Import 4.5](https://docs.blender.org/api/4.5/bpy.ops.wm.html#bpy.ops.wm.obj_import) · [OBJ Import 3.6](https://docs.blender.org/api/3.6/bpy.ops.import_scene.html#bpy.ops.import_scene.obj) · [Blender 4.4 Python API release notes](https://developer.blender.org/docs/release_notes/4.4/python_api/)

## Optional: Python Adapter Client

Use `from engine_adapters.blender import BlenderClient` outside the project. Game logic inside Blender still uses `bpy`; the Adapter Client is not a runtime dependency of `.blend` or `game.py`.

| Module | Methods | Purpose and Key Parameters |
|---|---|---|
| `project` | `create(template="native"|"framework")`; `info(check_runtime=False)`; `validate(checks=None, fix=False)` | Creates a `game.py` project or inspects an existing project |
| `assets` | `import_assets(sources)`; `bind(...)`; `list(kind=None)` | Places assets by category; media and model verification depend on Blender availability |
| `build` | `compile(run_tests=False)`; `package(...)` | `compile` checks Python syntax only; `package` returns unsupported (no standalone Player) |
| `runtime` | `launch(mode="native"|"game"|"editor", map=None)`; `status(handle)`; `stop(handle)` | Runs a script or opens a `.blend` file |
| `playtest` | `run(plan)`; `logs(handle, level="all")` | Fixed-timestep simulation; `engine_options.no_render=True` runs headless; logs are read per Client instance |

Usage pattern: `with BlenderClient("/abs/Game") as c:`. See [Playtest Contract and State Hooks](playtest.md).
