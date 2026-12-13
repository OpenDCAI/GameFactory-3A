# 自动试玩契约

只在自动试玩时读取。游戏自己提供可观测状态，不导入 Adapter。示例假定游戏实现 `jump`，每次跳跃把 `jumps` 加一。

## Client：`c.playtest.run(plan)`

```json
{
  "setup": {"action_bindings": {"jump": "Space"}, "initial_state": {"jumps": 0}},
  "steps": [{"action": "jump", "duration_ms": 200}, {"action": "wait", "duration_ms": 300}],
  "assertions": [{"op": "equals", "path": "jumps", "value": 1}],
  "recording": {"duration": 2, "fps": 20}
}
```

- `setup` 可选。非 `wait` 步骤需要 `key` 或 `setup.action_bindings`，用下表的引擎键名。Client 不接受 `move{x,y}`。步骤总时长不能超过录制秒数。`recording.out` 指定证据目录。
- `get` 钩子返回当前状态，如 `{"jumps":0}`。仅在请求 `initial_state` 或 `setup.seed` 时需要 `apply`；先应用，再返回 `{"applied":true,"state":{"jumps":0}}`，随后 `get` 也要读到请求值。裸状态不是应用回执。无初始化钩子时省略初态和种子。

| 引擎 | 空格 / 字母键示例 | 游戏内 get / apply | 输入与鼠标说明 |
|---|---|---|---|
| Unity | `space` / `w` / `return` / `escape` | 场景内 MonoBehaviour 的 `string GetStateSnapshot()` / `string ApplyTestState(string json)` | 返回 JSON 字符串。macOS `system_events`（默认）优先走 Quartz 边沿注入，支持 Return/Escape/Tab、持续按住与归一化 `[0,1]` 坐标鼠标；`engine_options={"input_backend":"input_system"}` 走跨平台虚拟键盘注入（需启用 Input System 包，支持键盘持续按住，不支持 `mouse_*` 动作） |
| UE5 | `SpaceBar` / `W` / `LeftMouseButton` | 当前 GameMode 的 `UFUNCTION`：`FString GetStateSnapshot()` / `FString ApplyTestState(FString Json)` | 返回 JSON 字符串。支持键盘键名、`LeftMouseButton`/`RightMouseButton` 按键及归一化 `[0,1]` 坐标鼠标（`mouse_move/click/down/up/hold/drag`）。打包试玩需提前[安装录制插件](ue5_api.md) |
| Godot | `Space` / `W` | 场景根节点 `get_test_state()` / `apply_test_state(requested)` | 返回 Dictionary。键盘事件同时带逻辑键和物理键 |
| Three.js | `Space` / `KeyW` / `Mouse0` | `globalThis.__A3GAME_GAME__.getState()` / `applyTestState(requested)` | 返回对象；保留模板 `host.tick(dt)` 与 `host.container`，录制时暂停自己的时钟；动作支持 `hold: true` 持续按住、DOM `click` 及 `Mouse0` 绑定 |
| Blender | `SPACE` / `W` | 原生 `game.py` 的 `get_test_state(state)` / `apply_test_state(state, requested)` | 字典；`tick(state, keys)` 按模拟步读取按键 |

- 鼠标动作（Unity macOS Quartz / UE5 视口指针）：支持 `mouse_move`、`mouse_click`、`mouse_down`、`mouse_up`、`mouse_hold`、`mouse_drag`，坐标 `x`/`y`（拖拽另加 `to_x`/`to_y`）为 `[0, 1]` 视口归一化值，`button` 可选 `left`/`right`/`middle`（默认 `left`）。

## 断言与判定

- `equals` 使用 `path`（点分字段）和 `value`；`event_occurred` 使用 `event`，默认查 `events` 字符串数组。
- `compare` 比较数值，`delta` 比较末值减初值；均需 `path`、`comparison`（`eq/lt/lte/gt/gte`）和 `value`。`delta` 需要首帧状态，优先用于 Unity、UE、Godot。
- `input_sent` 需要 `key` 和 `phase`（`down/up`，点按后端用 `tap`）。仅验证输入轨迹，不能代替玩法断言。Blender 当前不提供这类轨迹。
- `ok` 表示操作完成。Client 看 `data.verdict`：`pass` / `fail` / `needs_review`。若 `ok=false`，先看 `diagnostics`。没断言、缺观测或 `dry_run` 都不能作为通过证据。

## MCP 与旧 CLI

- **MCP（`python -m engine_adapters`）**：`playtest` 工具底层直接调用 `<Engine>Client.playtest.run(plan)`，既支持直接传 Client 的 `plan`，也兼容传 `scenario` + `duration`/`fps`/`main_scene`。返回统一信封 `{operation, ok, data, artifacts, diagnostics}`，玩法结论同样看 `data.verdict`（`pass` / `fail` / `needs_review`）。
- **原始 CLI**：`pipeline.code_gen.playtest.run --action-plan` 读取的是原始 `scenario` 或动作数组，结果看 `playtest_result`（只有 `passed` 表示玩法通过）。
