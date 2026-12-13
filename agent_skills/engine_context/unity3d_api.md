# Unity 原生接口与可选 Adapter Client

## 版本

查项目版本：`ProjectSettings/ProjectVersion.txt`；运行时 Editor 版本：`Application.unityVersion`。验证基线：**2022.3.62f3c1**。Unity 6 对应 `6000.x`。切换版本时用目标 Editor 检查包、平台模块和构建结果；不要按版本号假定 glTF 导入器存在。

- 2022.3 与 Unity 6 均有 `AssetDatabase.ImportAsset`、`AssetDatabase.LoadAssetAtPath<T>` 和 `BuildPipeline.BuildPlayer`。
- Unity 6 项目可选 Build Profile 的 `BuildPlayerWithProfileOptions` 重载；2022.3 常用 `BuildPlayerOptions`。场景列表和目标平台需明确。
- 输入 API 取决于项目设置：旧 Input Manager 的 `Input.GetKeyDown`；Input System 的 `Keyboard.current`。包已安装不代表 Active Input Handling 已启用。

## 引擎原生函数与命令

| 功能 | 原生入口 / API | 使用要点 |
|---|---|---|
| 创建工程 | Unity Hub New Project；Editor CLI `-createProject <dir>` | 选择模板后检查包、默认场景和目录 |
| 环境/版本 | `Application.unityVersion`；`ProjectVersion.txt`；`Packages/manifest.json` | 区分当前 Editor、项目记录版本和依赖声明 |
| 工程检查 | Editor `-batchmode -quit -projectPath <dir>`；Editor log / 编译结果 | 具体目录、资源引用规则由项目检查脚本定义 |
| 导入资产 | `AssetDatabase.Refresh()`、`ImportAsset(path)`、`LoadAssetAtPath<T>(path)` | 源文件先放到 `Assets/`；API 在 Editor 中使用 |
| 资产检索 | `AssetDatabase.FindAssets(filter, folders)`、`GUIDToAssetPath(guid)` | Editor 中按 GUID 和目录查询 |
| 编译/测试 | Editor `-batchmode -quit -projectPath <dir>`；Unity Test Framework `-runTests` | 测试需安装 Test Framework 并声明测试程序集 |
| 打包 | `BuildPipeline.BuildPlayer(BuildPlayerOptions)`；CLI build script | 2022.3 常用 `BuildPlayerOptions`；Unity 6 另有 `BuildPlayerWithProfileOptions`；检查 `BuildReport` |
| 启动 | Editor CLI `-projectPath <dir>`；Player 可执行文件；`EditorApplication.isPlaying = true` | Editor Play Mode 与独立 Player 是不同运行目标 |
| 状态/停止 | `EditorApplication.isPlaying`；操作系统进程查询/终止 | Player 生命周期由启动进程的工具管理 |
| 试玩/输入 | Play Mode、Unity Test Framework；OS 键鼠输入工具 | 真实玩家输入与测试代码合成输入应区分；状态断言需项目提供观测接口 |
| 日志 | Editor `Editor.log`；Player 日志；`Application.logMessageReceived` | 按平台定位 Player 日志文件 |
| GLB | 项目所装 glTF importer | 先确认包与支持版本，不假设 Unity 内置可直接导入 GLB |

常见原生资源类型：模型/场景 `GameObject`、动作 `AnimationClip`、贴图 `Texture2D`、音频 `AudioClip`、视频 `VideoClip`、字体 `Font`、JSON/CSV `TextAsset`；Visual Effect Graph 资源使用对应包类型。实际能导入的扩展名由 Editor importer 和项目包决定。

官方参考：[AssetDatabase.ImportAsset 2022.3](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/AssetDatabase.ImportAsset.html) · [BuildPlayer 2022.3](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/BuildPipeline.BuildPlayer.html) · [BuildPlayer Unity 6](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/BuildPipeline.BuildPlayer.html) · [Editor CLI](https://docs.unity3d.com/2022.3/Documentation/Manual/EditorCommandLineArguments.html) · [FindAssets](https://docs.unity3d.com/2022.3/Documentation/ScriptReference/AssetDatabase.FindAssets.html) · [EditorApplication.isPlaying](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/EditorApplication-isPlaying.html)

## 可选：Python Adapter Client

工程外使用 `from engine_adapters.unity3d import UnityClient`。游戏脚本不使用该包。返回统一操作结果；先检查 `ok`，失败检查 `diagnostics`、`artifacts`。

| 模块 | 方法 | 用途与主要参数 |
|---|---|---|
| `project` | `create(template="native"|"framework")` | 创建/接入项目；`info(check_runtime=False)`；`validate(checks=None, fix=False)` |
| `assets` | `import_assets(sources)`；`list(kind=None)` | sources 为 `{path, kind, options?}`；支持逐批原生导入与读回 |
| `build` | `compile(run_tests=False)`；`package(platform=None, out="", config="release", maps=None, smoke_test=False)` | 可用 `timeout`；平台和场景按目标项目设置 |
| `runtime` | `launch(mode="editor"|"game"|"player", map=None)`；`status(handle)`；`stop(handle)` | `game`/`player` 启动需 `engine_options.build_path` |
| `playtest` | `run(plan)`；`logs(handle, level="all")` | Playtest 要求可渲染桌面；玩法结果读 `data.verdict` |

调用形态：`with UnityClient("/abs/Game") as c:`。原生模板默认不加 glTFast。新项目需要 GLB 时先检查版本兼容性，再传 `engine_options={"install_dependencies":True}`；已有项目自行配置包。见 [试玩计划与输入后端](playtest.md)。
