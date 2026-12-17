# Simplified Engine Adapters

Choose an engine from the [Engine Reference](../agent_skills/engine_context/engine_overview.md). Generated games use native engine APIs. The Python Clients, CLI, and MCP Server are out-of-project automation tools only. All three entry points create native projects by default; framework templates must be selected explicitly. New Unity projects can pass `install_dependencies=true` to include glTFast. New Three.js projects install dependencies (including Playwright) by default.

The MCP Server dispatches `create_project`, `build_game`, `run_game`, `import_asset`, `bind_asset`, and `playtest` based on `project.engine`. The tools `project_info`, `validate_project`, `list_assets` and `playtest_logs` provide inspection and diagnostics. `engine_adapters/browser_serving` is integrated with the simplified adapters (supporting browser play for native Three.js, Godot Web, Unity WebGL, and UE5 Pixel Streaming projects).

## Startup

Run from the repository root. MCP requires Python 3.10+ and the `mcp` SDK. Native operations require the corresponding engine installation. The CLI can run without the `mcp` SDK.

Browser Serving is optional. Install its gateway dependencies with `python -m pip install -r engine_adapters/browser_serving/requirements.txt`. Install `gradio` as well for the Admin UI or the `all` launcher.

```bash
python -m pip install -r engine_adapters/requirements.txt
export A3GAME_GODOT_EXECUTABLE=/absolute/path/to/godot4
python -m engine_adapters
```

For example, configure your MCP client with `command` set to the absolute path of the Python interpreter that has `mcp` installed, `args` set to `["-m", "engine_adapters"]`, the working directory set to the repository root, and engine executable paths passed via environment variables. The server communicates over stdio, not HTTP.

## CLI and Generated Assets

The CLI and MCP invoke the same engine implementations. `run` stays attached to the CLI process and stops on Ctrl-C. When querying or stopping a running instance by `instance_id`, use the same MCP session.

```bash
python -m engine_adapters.cli three_js create-project --project /absolute/game
python -m engine_adapters.cli three_js import-asset --project /absolute/game \
  --asset-type model --descriptor /absolute/descriptor.json
python -m engine_adapters.cli three_js run --project /absolute/game \
  --args '{"mode":"dev_server","open_browser":true}'
python -m pipeline.code_gen.playtest.run --engine unity3d --project /absolute/game \
  --action-plan /absolute/plan.json --timeout 300
```

The CLI accepts the same V2 arguments via `--args` or `--args-file`. The `open_browser` convenience flag belongs to the CLI. Use `--batch-file` with `import-asset` for an ordered array of `{"path": ..., "kind": ...}` objects. See the [launcher guides](../scripts/engine_install/README.md) for platform scripts.

Asset descriptors use `game_id`, `task_id`, optional `run_id` and `task_kind`, and an `artifact_key` such as `glb_path` or `retargeted_fbx_path`.

Archives without a standard task directory can be passed as an absolute local path. `import-asset` accepts either `--source` for a local file or `--descriptor` for a task descriptor (mutually exclusive).

Unity `playtest` accepts `engine_options={"input_backend":"input_system"}` for projects that read keyboard input via the Input System package (macOS mouse events require the default `system_events` + Quartz backend). Declare key mappings in `action_bindings`; the recording report preserves the actual keys observed by Unity and the recorded files. Unity FBX `avatar`/`motion` import supports `options.humanoid` (bool) and `options.avatar` (`Assets/...fbx` path to a source Humanoid Avatar); omitting them defaults to a Generic rig. Native Unity scene bundles use `import_asset(asset_type="scene")`; when a bundle contains multiple scenes, specify `Assets/...unity` via `options.entry_asset`.

In raw Three.js `playtest` plans, top-level or action-level `hold` should only be used for sustained key-hold actions (e.g., `KeyW` -> `forward` movement); do not set `hold` on tap actions (e.g., `Space` -> `attack`/`jump`).

UE5 `build_game(mode="package")` invokes UAT, cooks the project's default map configuration, archives the build into `output` or the run build directory, and returns a `build_path` usable by `run_game(mode="player")` and `playtest`. The first cook compiles shaders; package mode defaults to a 1800-second timeout. On macOS, App Sandbox signed bundles initialize their container on first launch—start and stop the bundle once with `run_game(mode="player")`, then pass the same `build_path` to `playtest`.

Local Godot scene bundles use `import_asset(asset_type="scene", options={"entrypoint":"levels/main.tscn"})`, where `source` is an absolute directory path or pipeline descriptor. `entrypoint` may be omitted when only one `.tscn` exists. The returned `resource_id` can be passed as `main_scene` to `run_game`:

```bash
python -m engine_adapters.godot --project /absolute/game import-asset \
  --source /absolute/scene-bundle --asset-type scene --entrypoint levels/main.tscn
```

Local UE5 scene manifests use `import_asset(asset_type="scene", options={"map_path":"/Game/Maps/Layout"})`, returning a map resource ID usable as `main_scene`. Existing maps with the same name are not overwritten.

Blender `audio` and `cg_video` imports load media via native Blender APIs. Bind audio with `scene.blend::Speaker`, and bind video by targeting a mesh and selecting the active material's Image Texture node via `options.node`. Binding saves and verifies the reference without taking over playback timing.

## Verification

Confirm the installed engine version and project path before verifying import, build, launch, and [playtest](../agent_skills/engine_context/playtest.md). Before packaged UE5 playtesting, explicitly enable the recording plugin as described in [UE5 Reference](../agent_skills/engine_context/ue5_api.md). `ok` only indicates operation completion; check `data.verdict` for the unified CLI, Clients and MCP. The pipeline recording command also exposes `playtest_result` at the top level. `dry_run` does not substitute for a real run. Rebuild and launch the game standalone outside this repository to verify zero dependency on this repo.
