# 精简版引擎 Adapter

按 [引擎参考](../agent_skills/engine_context/engine_overview.md) 选择一个引擎。游戏使用原生 API。Python Client、CLI 和 MCP 只用于工程外自动化。三种入口默认创建原生工程；框架需显式选择。Unity 新工程可传 `install_dependencies=true` 加入 glTFast。Three.js 新工程默认安装依赖，含 Playwright。

MCP 根据 `project.engine` 分派 `create_project`、`build_game`、`run_game`、`import_asset`、`bind_asset` 和 `playtest`。`engine_adapters/browser_serving` 已适配新版 `engine_adapters`（支持 Three.js、Godot Web、Unity WebGL、UE5 Pixel Streaming 原生工程直连浏览器游玩）。旧安装脚本、`operators/gen_3d_object/funcs/asset_import.py`、VFX 技能及部分历史测试仍使用 [兼容包](../legacy_engine_adapters/README.md)。Unity 旧示例依赖旧版 `A3GameRuntime`，不作为新版原生验收入口。

## 启动

从仓库根目录执行，MCP 需要 Python 3.10+ 和 `mcp` SDK。原生操作需要项目对应的引擎。CLI 可独立于 MCP SDK 执行。

```bash
python -m pip install -r engine_adapters/requirements.txt
export A3GAME_GODOT_EXECUTABLE=/absolute/path/to/godot4
python -m engine_adapters
```

例如在 MCP 客户端中将 `command` 配置为安装了 SDK 的 Python 绝对路径、`args` 配置为 `["-m", "engine_adapters"]`，工作目录设为仓库根目录，并在环境变量中传入引擎路径。该进程使用 stdio，不是 HTTP 服务。

## CLI 和生成资产

CLI 和 MCP 调用相同的引擎实现。`run` 随 CLI 运行，按 Ctrl-C 停止。需要按 `instance_id` 查询和停止时，通过同一个 MCP 会话操作。

```bash
python -m engine_adapters.cli three_js create-project --project /absolute/game
python -m engine_adapters.cli three_js import-asset --project /absolute/game \
  --asset-type model --descriptor /absolute/descriptor.json
python -m engine_adapters.cli three_js run --project /absolute/game \
  --args '{"mode":"dev_server","open_browser":true}'
python -m pipeline.code_gen.playtest.run --engine unity3d --project /absolute/game \
  --action-plan /absolute/plan.json --timeout 300
```

资产描述符使用 `game_id`、`task_id`、可选的 `run_id` 和 `task_kind`，以及如 `glb_path` 或 `retargeted_fbx_path` 的 `artifact_key`。

没有标准任务目录的归档可直接传本地绝对路径。`import-asset` 用 `--source` 指定本地文件，用 `--descriptor` 指定任务描述符，二选一。

Unity `playtest` 支持 `scenario.input_backend="input_system"`，适用于启用了 Input System 并通过它读取键盘的项目（macOS 鼠标事件需使用默认的 `system_events` + Quartz）。使用 `action_bindings` 声明动作对应的键，录制报告会保留 Unity 读回的实际按键和每次录制的文件。Unity FBX `avatar`/`motion` 导入支持 `options.humanoid`（bool）与 `options.avatar`（源 Humanoid Avatar 的 `Assets/...fbx` 路径），默认不传即按 Generic rig 导入。Unity 原生场景资源包使用 `import_asset(asset_type="scene")`。包里有多个场景时，在 `options.entry_asset` 指定 `Assets/...unity`。

Three.js `playtest` 原始计划中，顶层或动作级 `hold` 仅用于持续按住型按键动作（如 `KeyW`→`forward` 移动），不要对点按型动作（如 `Space`→`attack`/`jump`）同时写 `hold`。

UE5 `build_game(mode="package")` 调用 UAT，按项目的默认地图配置 Cook，归档到 `output` 或本次构建目录，返回可用于 `run_game(mode="player")` 和 `playtest` 的 `build_path`。首次 Cook 会编译 Shader。打包模式默认等待 1800 秒。macOS App Sandbox 签名包首次启动时创建容器，可先通过 `run_game(mode="player")` 启停，再传相同 `build_path` 给 `playtest`。

Godot 本地场景包使用 `import_asset(asset_type="scene", options={"entrypoint":"levels/main.tscn"})`，`source` 是目录的绝对路径或 pipeline descriptor。只有一个 `.tscn` 时可不传 `entrypoint`。返回的 `resource_id` 可作为 `run_game` 的 `main_scene`。例如：

```bash
python -m engine_adapters.godot --project /absolute/game import-asset \
  --source /absolute/scene-bundle --asset-type scene --entrypoint levels/main.tscn
```

UE5 本地场景清单使用 `import_asset(asset_type="scene", options={"map_path":"/Game/Maps/Layout"})`，返回可传给 `main_scene` 的地图资源 ID。同名地图不会覆盖。

Blender 的 `audio` 和 `cg_video` 导入会用 Blender 原生 API 读取媒体。绑定音频时用 `scene.blend::Speaker`，绑定视频时指定 mesh，并用 `options.node` 选择其活动材质的 Image Texture 节点。操作保存并读回引用，不接管播放时机。

## 复验

先核对实际引擎版本和项目路径，再验证导入、构建、启动与[试玩](../agent_skills/engine_context/playtest.md)。UE 打包试玩前需显式启用录制插件，见 [UE 交付说明](../agent_skills/engine_context/ue5_api.md)。`ok` 仅表示操作完成；CLI 试玩结论看 `playtest_result`，Client 看 `data.verdict`。`dry_run` 不能代替实际运行。单独在仓库外重建并启动游戏，验证其不依赖本仓库。
