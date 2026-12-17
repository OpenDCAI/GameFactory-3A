# Godot Arena Duel：玩法与 UI 分离示例

从旧 ArenaDuel3D 复用玩法、公共运行时桥和 HUD 脚本。`mechanic_artifact/` 包含可独立启动的 `project/` 和生产 schema 的 `mechanic_contract.json`。`ui_artifact/generated_ui/` 包含 `CombatUI.tscn`、UI 脚本和绑定清单。HUD 通过 `ArenaDuelRuntime` 查询状态、监听事件和发出命令，不直接访问对战节点。

从仓库根目录运行，选择一个尚不存在的输出目录：

```bash
example=engine_adapters/godot/examples/ArenaDuel3D
python -m engine_adapters.godot --project /absolute/path/to/arena-duel assemble-modules \
  --mechanic-artifact "$example/mechanic_artifact" --ui-artifact "$example/ui_artifact"
python -m engine_adapters.godot --project /absolute/path/to/arena-duel build
python -m engine_adapters.godot --project /absolute/path/to/arena-duel launch-game
```

`assemble-modules --dry-run` 检查输入和契约，不写项目。组装会保留输入，拒绝覆盖已有输出，把两个原生场景作为 `scenes/Main.tscn` 的子场景。原契约按字节复制；`assembly_manifest.json` 的 `public_api_paths` 给出组装后的项目相对路径。提供 UI 绑定清单时核对其所引用的契约身份和 SHA-256。组装本身不运行引擎，随后用 `build` 校验资源和主场景。

只复制原生 UI 模块，不迁 Browser Serving、截图测试或发布流程。示例不自动安装，现有 pipeline 也未切换到该路径。
