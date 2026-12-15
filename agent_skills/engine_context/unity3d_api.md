# Unity Native APIs and Optional Adapter Client

## Versions

Check the project version in `ProjectSettings/ProjectVersion.txt`, and the active Editor version via `Application.unityVersion`. Verified baseline: **2022.3.62f3c1**. Unity 6 corresponds to `6000.x`. When switching versions, verify packages, platform modules, and builds with the target Editor—do not assume a glTF importer is present based on version number alone.

- Both 2022.3 and Unity 6 provide `AssetDatabase.ImportAsset`, `AssetDatabase.LoadAssetAtPath<T>`, and `BuildPipeline.BuildPlayer`.
- Unity 6 projects may use the Build Profile overload `BuildPlayerWithProfileOptions`; 2022.3 commonly uses `BuildPlayerOptions`. Always specify the scene list and target platform explicitly.
- Input APIs depend on project settings: legacy Input Manager uses `Input.GetKeyDown`, while the Input System package uses `Keyboard.current`. Having the package installed does not guarantee Active Input Handling is enabled.

## Native Engine Functions and Commands

| Capability | Native Entry Point / API | Notes |
|---|---|---|
| Create project | Unity Hub New Project; Editor CLI `-createProject <dir>` | After choosing a template, verify packages, default scene, and folders |
| Environment / Version | `Application.unityVersion`; `ProjectVersion.txt`; `Packages/manifest.json` | Distinguish active Editor, recorded project version, and package manifest |
| Project check | Editor `-batchmode -quit -projectPath <dir>`; Editor log / compilation result | Folder layout and asset reference checks are defined by project scripts |
| Import assets | `AssetDatabase.Refresh()`, `ImportAsset(path)`, `LoadAssetAtPath<T>(path)` | Place source files under `Assets/` first; APIs run in Editor context |
| Asset lookup | `AssetDatabase.FindAssets(filter, folders)`, `GUIDToAssetPath(guid)` | Query by GUID and folder in the Editor |
| Compile / Test | Editor `-batchmode -quit -projectPath <dir>`; Unity Test Framework `-runTests` | Tests require Unity Test Framework and declared test assemblies |
| Package | `BuildPipeline.BuildPlayer(BuildPlayerOptions)`; CLI build script | 2022.3 commonly uses `BuildPlayerOptions`; Unity 6 adds `BuildPlayerWithProfileOptions`; inspect `BuildReport` |
| Launch | Editor CLI `-projectPath <dir>`; Player executable; `EditorApplication.isPlaying = true` | Editor Play Mode and standalone Player are distinct runtime targets |
| Status / Stop | `EditorApplication.isPlaying`; OS process query/termination | Player process lifecycle is managed by the launcher tool |
| Playtest / Input | Play Mode, Unity Test Framework; OS keyboard/mouse injection tools | Distinguish real OS input from synthetic test input; expose a project state hook for assertions |
| Logs | Editor `Editor.log`; Player log; `Application.logMessageReceived` | Locate Player log files per target platform |
| GLB | Project-installed glTF importer | Verify package installation and version compatibility; do not assume built-in GLB import |

Common native asset types: models/scenes `GameObject`, animations `AnimationClip`, textures `Texture2D`, audio `AudioClip`, video `VideoClip`, fonts `Font`, JSON/CSV `TextAsset`; Visual Effect Graph assets use their package types. Supported extensions depend on Editor importers and installed packages.

Official references: [AssetDatabase.ImportAsset 2022.3](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/AssetDatabase.ImportAsset.html) · [BuildPlayer 2022.3](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/BuildPipeline.BuildPlayer.html) · [BuildPlayer Unity 6](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/BuildPipeline.BuildPlayer.html) · [Editor CLI](https://docs.unity3d.com/2022.3/Documentation/Manual/EditorCommandLineArguments.html) · [FindAssets](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/AssetDatabase.FindAssets.html) · [EditorApplication.isPlaying](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/EditorApplication-isPlaying.html)

## Optional: Python Adapter Client

Use `from engine_adapters.unity3d import UnityClient` outside the game project. Game scripts do not depend on this package. Every call returns a unified result envelope; check `ok` first, and inspect `diagnostics` and `artifacts` on failure.

| Module | Methods | Purpose and Key Parameters |
|---|---|---|
| `project` | `create(template="native"|"framework")` | Create/attach project; `info(check_runtime=False)`; `validate(checks=None, fix=False)` |
| `assets` | `import_assets(sources)`; `bind(...)`; `list(kind=None)` | `sources` are `{path, kind, options?}`; supports batch native import and verification |
| `build` | `compile(run_tests=False)`; `package(platform=None, out="", config="release", maps=None, smoke_test=False)` | Supports `timeout`; configure platform and scenes per target project |
| `runtime` | `launch(mode="editor"|"game"|"player", map=None)`; `status(handle)`; `stop(handle)` | `game`/`player` launch requires `engine_options.build_path` |
| `playtest` | `run(plan)`; `logs(handle, level="all")` | Playtest requires a renderable desktop; read gameplay outcome from `data.verdict` |

Usage pattern: `with UnityClient("/abs/Game") as c:`. The `native` template does not install glTFast by default. When a new project needs GLB support, check version compatibility and pass `engine_options={"install_dependencies": True}`; for existing projects, configure packages directly. See [Playtest Contract and Input Backends](playtest.md).
