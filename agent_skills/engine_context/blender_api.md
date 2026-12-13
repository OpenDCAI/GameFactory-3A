# Blender 原生接口与可选 Adapter Client

## 版本

查 `blender --version` 或 `bpy.app.version`。仓库验证基线：**4.5.3**。

- Blender 4.x OBJ 导入为 `bpy.ops.wm.obj_import`；旧脚本可能使用旧版 importer operator。运行时检查 operator 是否注册，不要只凭大版本推断。
- PLY 使用 `bpy.ops.wm.ply_import`（版本和构建需确认 operator 注册）。FBX/ glTF 使用相应 importer operator，资产操作需在 Blender Python 环境中执行。
- Blender 工程通常保存为 `.blend` 文件；脚本驱动的游戏也可使用 `.py` 入口。Blender 没有通用的独立 Player 打包步骤。
- Blender 4.4 起 Action/F-Curve 数据结构引入 layered/slotted Action；不要假设旧版 `action.fcurves` 访问方式在新旧工程间通用。

## 引擎原生函数与命令

| 功能 | 原生入口 / API | 使用要点 |
|---|---|---|
| 创建工程 | 创建项目目录；GUI 保存 `.blend`；`bpy.ops.wm.save_as_mainfile()` | 工程组织和入口脚本由项目决定 |
| 环境/版本 | `bpy.app.version_string`、`bpy.app.version`、`bpy.data.filepath`、`bpy.context.preferences.addons` | Blender Python 与可执行文件绑定；可检查 importer operator 是否注册 |
| 工程检查 | 打开 `.blend`；用 `bpy.data` 检查场景/对象；`python -m py_compile` 检查脚本 | 语法通过不代表 Blender API 调用成功 |
| 导入资源 | `bpy.ops.wm.obj_import(filepath=...)`；`bpy.ops.wm.ply_import(...)`；FBX/glTF importer | 源为磁盘路径；保留 MTL/贴图；检查 `FINISHED` 和新对象 |
| 资产检索 | `pathlib.Path.glob()` / `os.scandir()`；`bpy.data.objects/materials/actions` | 文件枚举与当前 `.blend` 数据块查询用途不同 |
| 编译/测试 | `blender --background --python-exit-code 1 --python <script.py>`；`python -m py_compile` | Blender 脚本须在 Blender 进程执行；测试逻辑由项目提供 |
| 打包/发布 | 保存 `.blend`；打包外部资源 | Blender 没有通用独立 Player 打包入口 |
| 启动 | `blender <file.blend>`；`blender --python <game.py>` | GUI 与后台运行环境不同；后台无 View3D 区域上下文 |
| 状态/停止 | OS 进程查询/终止；脚本可用 `bpy.ops.wm.quit_blender()` 退出自身 | 进程生命周期由启动它的工具管理 |
| 试玩/输入 | Blender `bpy`、定时器和渲染；项目自写确定性模拟 | 测试驱动、输入及断言逻辑由项目提供 |
| 日志 | Blender stdout/stderr、System Console；Python `logging` | 运行日志输出位置由启动方式决定 |
| 动画 | `keyframe_insert()`；Action slot/channelbag API | Blender 4.4+ layered Action 与旧 Action 曲线访问有差异 |

常见资产入口：OBJ/PLY/FBX/glTF 使用相应 `bpy.ops` importer；贴图用 `bpy.data.images.load()`，音频用 `bpy.data.sounds.load()`，视频用 `bpy.data.movieclips.load()`，字体用 `bpy.data.fonts.load()`。具体 operator 名称按 Blender 版本和已启用 importer 检查。

官方参考：[OBJ Import 4.5](https://docs.blender.org/api/4.5/bpy.ops.wm.html#bpy.ops.wm.obj_import) · [OBJ Import 3.6](https://docs.blender.org/api/3.6/bpy.ops.import_scene.html#bpy.ops.import_scene.obj) · [Blender 4.4 Python API release notes](https://developer.blender.org/docs/release_notes/4.4/python_api/)

## 可选：Python Adapter Client

工程外使用 `from engine_adapters.blender import BlenderClient`。Blender 内部游戏逻辑仍使用 `bpy`；Adapter Client 不是 `.blend` 或 `game.py` 的运行依赖。

| 模块 | 方法 | 用途与主要参数 |
|---|---|---|
| `project` | `create(template="native"|"framework")`；`info(check_runtime=False)`；`validate(checks=None, fix=False)` | 创建 `game.py` 工程或检查现有工程 |
| `assets` | `import_assets(sources)`；`list(kind=None)` | 按类别放置资产；媒体和模型验证取决于 Blender 是否可用 |
| `build` | `compile(run_tests=False)`；`package(...)` | compile 只检查 Python 语法；package 返回 unsupported（无独立 Player 打包） |
| `runtime` | `launch(mode="native"|"game"|"editor", map=None)`；`status(handle)`；`stop(handle)` | 运行脚本或打开 `.blend` |
| `playtest` | `run(plan)`；`logs(handle, level="all")` | 固定步长模拟；`engine_options.no_render=True` 可无渲染运行；日志按 Client 实例读取 |

调用形态：`with BlenderClient("/abs/Game") as c:`。见 [试玩计划与状态钩子](playtest.md)。
