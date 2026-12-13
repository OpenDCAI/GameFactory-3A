# 引擎选择与使用边界

玩法任务先读 [Mechanic](../code_gen/mechanic/game_generation.md)，UI 任务先读 [UI](../code_gen/ui/game_ui_generation.md)，浏览器服务另查 [Browser Serving](browser_serving_api.md)。再只读目标引擎页，按安装版本选择原生函数。要自动化项目操作时，另查同页的 Adapter Client 表。

| 引擎 | 推荐参考页 | 本仓库验证基线 |
|---|---|---|
| Unity | [unity3d_api.md](unity3d_api.md) | 2022.3.62f3c1 |
| Unreal Engine | [ue5_api.md](ue5_api.md) | 5.4.4 |
| Godot | [godot_api.md](godot_api.md) | 4.4.1 |
| Three.js | [three_js_api.md](three_js_api.md) | 模板声明 `three@^0.170.0`；安装版本按项目查询 |
| Blender | [blender_api.md](blender_api.md) | 4.5.3 |

游戏的脚本、场景和资源引用应使用引擎原生能力，不要在游戏代码中 `import engine_adapters`。Adapter Client、MCP 和 CLI 都是开发阶段的可选工程外工具；成品游戏不需要 Adapter 进程或 Python 包。

Client 操作以项目目录为范围，通常顺序为 `project.create/info` → `assets.import_assets/list` → 原生编写玩法 → `build.compile/package` → `runtime.launch/status/stop`。仅在自动试玩时读 [Playtest 契约](playtest.md)。Blender 不提供独立打包。
