# Unreal Engine 原生接口与可选 Adapter Client

## 版本

在 Editor 的 **Help → About Unreal Editor** 查看实际版本；`.uproject` 的 `EngineAssociation` 是关联标识，不总是完整版本号。验证基线：**UE 5.4.4**。5.5/5.6 为参考范围，需用对应 Editor 和 UBT 实测。

- Editor Python 依赖启用 `PythonScriptPlugin`，Python API 在 Unreal Editor 进程内运行，不是系统 Python 的 `import unreal`。
- FBX 导入管线会随版本/项目设置变化。走 Interchange 时，不要依赖 `AssetImportTask.destination_name` 改名；在 pipeline 设置命名并用实际导入回执读回资源。
- `EngineAssociation` 由安装/关联的 Unreal 版本设置；不要把项目模板里的固定字符串当作当前安装版本。

## 引擎原生函数与命令

| 功能 | 原生入口 / API | 使用要点 |
|---|---|---|
| 创建工程 | Unreal Project Browser 模板；`.uproject`、Config、Source | 创建 C++ 项目时确认 Game/Editor targets 和模块规则 |
| 环境/版本 | Editor About；启动日志 `Engine Version`；Python `unreal.SystemLibrary.get_engine_version()` | `.uproject EngineAssociation` 是安装关联标识 |
| 工程检查 | UBT/UHT 编译；Editor 加载项目并检查资产引用 | 地图、目录等项目规则可由 Editor Python 或验证脚本检查 |
| 导入资产 | `AssetImportTask`；`AssetToolsHelpers...import_asset_tasks([task])`；`task.get_objects()` | Editor Python；源为磁盘路径，目标为 `/Game/...`；启用 PythonScriptPlugin |
| 资产检索 | Asset Registry `get_assets(ARFilter)` / `get_assets_by_path()` | 返回 AssetData；等待 Registry 扫描完成后查询 |
| 编译/测试 | UBT `Build.sh` / `Build.bat`；Automation Test Framework | target、平台、configuration 与项目一致；测试由项目定义 |
| 打包 | UAT `RunUAT BuildCookRun` | 明确地图、平台和配置；保留 Cook/Package 日志 |
| 启动 | `UnrealEditor <uproject> <map> -game`；Player 可执行文件 | `-game` 与 Editor PIE 是不同模式 |
| 状态/停止 | OS 进程/PID 查询与终止；Unreal 日志状态 | Editor、Game、Player 进程由启动工具管理 |
| 试玩/输入 | Automation Test Framework / Functional Testing；OS 键鼠输入工具 | 测试输入与真实玩家输入应区分；玩法状态由项目提供观测点 |
| 日志 | `-log` / `-AbsLog=<file>`；Automation Test Report | Editor/Game 可指定日志文件路径 |
| 运行时输入/引用 | `UInputComponent::BindKey`；C++ `UPROPERTY` 或蓝图引用 | 与 Editor 导入 Python 分离 |

常见原生资源类型包括 `StaticMesh`、`SkeletalMesh`、`AnimSequence`、`Texture2D`、`Material`、`SoundWave`、Media Framework 资源、字体和 DataTable。由 `task.get_objects()` 读实际对象类型；FBX、GLB、PLY、视频和高斯泼溅的导入能力依版本、Interchange pipeline 与插件而定。

官方参考：[AssetImportTask UE 5.4](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AssetImportTask?application_version=5.4) · [AssetImportTask UE 5.6](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AssetImportTask?application_version=5.6) · [Asset Registry Python 5.4](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AssetRegistry?application_version=5.4) · [Automation Tests](https://dev.epicgames.com/documentation/en-us/unreal-engine/run-automation-tests-in-unreal-engine) · [BuildCookRun](https://dev.epicgames.com/documentation/en-us/unreal-engine/build-operations-cooking-packaging-deploying-and-running-projects-in-unreal-engine) · [Command Line](https://dev.epicgames.com/documentation/en-us/unreal-engine/command-line-arguments-in-unreal-engine)

## 可选：Python Adapter Client

工程外使用 `from engine_adapters.ue5 import UEClient`。生成的 C++、蓝图和资源引用不依赖该包。检查结果的 `ok`、`diagnostics` 和 `artifacts`。

| 模块 | 方法 | 用途与主要参数 |
|---|---|---|
| `project` | `create(template="native"|"framework")` | 创建/接入 C++ 工程；`info(check_runtime=False)`；`validate(checks=None, fix=False)` |
| `assets` | `import_assets(sources)`；`list(kind=None)` | 支持本地资源及场景清单；动画 FBX 可用 `options.skeleton` |
| `build` | `compile(run_tests=False)`；`package(platform=None, out="", config="release", maps=None, smoke_test=False)` | 编译支持 `engine_options.target/configuration`；耗时操作设 `timeout` |
| `runtime` | `launch(mode="editor"|"game"|"player", map=None)`；`status(handle)`；`stop(handle)` | Player 需 `engine_options.build_path` |
| `playtest` | `run(plan)`；`logs(handle, level="all")` | 需要可渲染桌面；状态断言来自游戏快照，结果看 `data.verdict` |

调用形态：`with UEClient("/abs/Game") as c:`。新建 `native` 工程以 `/Engine/Maps/Entry` 空地图启动，发布前将 `Config/DefaultEngine.ini` 的 `GameDefaultMap` 和 `EditorStartupMap` 改为自己的 `/Game/...` 关卡。

[自动试玩](playtest.md)：原生模板默认不装录制插件。Editor 试玩会安装并启用 `A3GamePlaytest`；打包试玩须先 `c.project.create(engine_options={"install_playtest":True})` 再打包，CLI/MCP 则传 `install_playtest=true`。建议在测试副本操作。交付时关闭 Editor，从 `.uproject` 的 `Plugins` 移除对应条目，将 `Plugins/A3GamePlaytest` 移出工程，重新编译和打包到新目录，验证独立启动。不要让玩法依赖插件。
