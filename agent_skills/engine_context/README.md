# 精简引擎参考

本目录供按需读取。每份引擎页分为两部分，分别独立查阅：

1. **引擎原生接口**：按创建、导入、构建、运行和测试列函数、版本差异与限制。生成的游戏使用原生代码，不导入 GameFactory Adapter。
2. **可选 Adapter Client 参考**：列出 Client 的工程外调用方法，供自动化时查阅；不是游戏运行时依赖，也不是原生接口的替代品。

先读 `engine_overview.md`，再只读目标引擎页。Client 是 Adapter 的 Python 接口；MCP Server 是调用这类工程外操作的另一入口。当前实现见仓库根目录 `engine_adapters/`。

| 引擎 | 参考页 | Adapter Client |
|---|---|---|
| Unity | [unity3d_api.md](unity3d_api.md) | `UnityClient` |
| Unreal Engine | [ue5_api.md](ue5_api.md) | `UEClient` |
| Godot | [godot_api.md](godot_api.md) | `GodotClient` |
| Three.js | [three_js_api.md](three_js_api.md) | `ThreeClient` |
| Blender | [blender_api.md](blender_api.md) | `BlenderClient` |

版本号标有“验证基线”表示本仓库有对应实测；“参考”表示需在目标版本复核。资产导入可选交给 Client；原生方式通常需要先把源文件放进项目，再调用引擎自己的导入机制。
