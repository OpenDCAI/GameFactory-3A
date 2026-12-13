# Godot 原生接口与可选 Adapter Client

## 版本

用 `godot --version` 查看运行的引擎。验证基线：**Godot 4.4.1**。项目 `config_version` 是工程格式字段，不等于引擎版本。

- Godot 3.x 场景实例化用 `PackedScene.instance()`；4.x 用 `instantiate()`。
- 3D 角色从 3.x `KinematicBody3D` 迁到 4.x `CharacterBody3D`；4.x 先设 `velocity`，再调用无参数 `move_and_slide()`。
- Godot 4.3 起 FBX 默认导入器改为 ufbx；旧工程可能仍配置 FBX2glTF。检查 Import 设置并对照目标版本格式支持表。
- Godot 4 原生资源路径使用 `res://`，持久化用户数据使用 `user://`。导入缓存路径不是稳定资源 ID。

## 引擎原生函数与命令

| 功能 | 原生入口 / API | 使用要点 |
|---|---|---|
| 创建工程 | Project Manager → New Project；建立 `project.godot` | 设置 renderer、默认场景和项目目录 |
| 环境/版本 | `Engine.get_version_info()`；`ProjectSettings` | `config_version` 是项目格式；插件和导出预设需分别查看 |
| 工程检查 | `--headless --path <project> --editor --quit`；`ResourceLoader.exists()` | 配合检查默认场景、脚本和引用 |
| 导入资产 | 文件放进项目后由 Editor 导入；`ResourceLoader.load(path)` | 使用 `res://` 源资源路径；目录包入口需显式选择 |
| 资产检索 | `ResourceLoader.list_directory(path)`；`DirAccess` | 查询 `res://` 资源；导出包内容可能与源目录不同 |
| 编译/测试 | `godot --headless --path <project> --editor --quit`；项目测试 runner | 可检查导入/脚本/场景；测试需项目自带 runner 或插件 |
| 打包 | `--export-debug <preset> <path>` / `--export-release <preset> <path>` | 需导出预设和匹配模板；默认场景由项目配置 |
| 启动 | `godot --path <project>`；`--editor`；`--path <project> <scene>` | 本地执行器前台运行；Player/Web 运行导出产物 |
| 状态/停止 | OS 进程查询/终止；`SceneTree.quit()` | `quit()` 使游戏自行退出；外部进程由启动工具管理 |
| 试玩/输入 | `Input.parse_input_event()`；`--write-movie`；项目测试脚本 | 注入事件是游戏内合成输入；录屏/断言需项目脚本或测试 runner |
| 日志 | `print()` / `push_warning()` / `push_error()`；进程 stdout/stderr | 日志级别和输出位置按启动方式配置 |
| 场景/移动 | `PackedScene.instantiate()`、`Node.add_child()`；`CharacterBody3D.move_and_slide()` | 3.x 实例化是 `instance()`；4.x 先设置 velocity 再无参调用 |

常见导入资源：模型/场景 `PackedScene`，动作 `AnimationLibrary` / `Animation`，音频 `AudioStream`，贴图 `Texture2D`，材质 `Material`；视频播放使用 `VideoStreamPlayer` 和该版本支持的 `VideoStream`。GLB/FBX 的导入结果由 importer 设置决定，导入后用 `ResourceLoader.load()` 读回实际资源。

官方参考：[Godot 4.4 3D 导入格式](https://docs.godotengine.org/en/4.4/tutorials/assets_pipeline/importing_3d_scenes/available_formats.html) · [命令行教程](https://docs.godotengine.org/en/4.4/tutorials/editor/command_line_tutorial.html) · [CharacterBody3D 4.4](https://docs.godotengine.org/en/4.4/classes/class_characterbody3d.html) · [ResourceLoader 4.4](https://docs.godotengine.org/en/4.4/classes/class_resourceloader.html) · [Input 4.4](https://docs.godotengine.org/en/4.4/classes/class_input.html)

## 可选：Python Adapter Client

工程外使用 `from engine_adapters.godot import GodotClient`。游戏脚本不依赖 Python Client。结果为操作状态、数据、产物和诊断；试玩结论读 `data.verdict`。

| 模块 | 方法 | 用途与主要参数 |
|---|---|---|
| `project` | `create(template="native"|"framework")`；`info(check_runtime=False)`；`validate(checks=None, fix=False)` | native 不安装游戏框架 |
| `assets` | `import_assets(sources)`；`list(kind=None)` | `{path, kind, options?}`；场景目录多入口时设 `options.entrypoint` |
| `build` | `compile(run_tests=False)`；`package(platform=None, out="", config="release", smoke_test=False)` | 使用项目中已配置的导出 preset；不可用项明确返回 unsupported |
| `runtime` | `launch(mode="native"|"game"|"editor"|"player"|"web", map=None)`；`status(handle)`；`stop(handle)` | `game` 是 `native` 别名；导出产物经 `engine_options.build_path` 提供 |
| `playtest` | `run(plan)`；`logs(handle, level="all")` | 录制需图形环境；无可观测断言时 verdict 是 `needs_review` |

调用形态：`with GodotClient("/abs/Game") as c:`。见 [试玩计划与断言](playtest.md)。已有工程导出 macOS universal/arm64 时检查 `rendering/textures/vram_compression/import_etc2_astc=true`；依赖 Player 标准输出时设置 `application/run/flush_stdout_on_print=true`，然后重新导出 `.app`。`.zip` 需先解压。
