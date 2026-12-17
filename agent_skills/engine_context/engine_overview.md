# Engine Selection and Usage Boundaries

For gameplay tasks, read [Mechanic](../code_gen/mechanic/game_generation.md) first; for UI tasks, read [UI](../code_gen/ui/game_ui_generation.md) first; for browser serving, see [Browser Serving](browser_serving_api.md). Then read only the target engine page and choose native functions matching the installed version. When automating project operations, consult the Adapter Client table on the same page.

| Engine | Reference Page | Verified Baseline |
|---|---|---|
| Unity | [unity3d_api.md](unity3d_api.md) | 2022.3.62f3c1 |
| Unreal Engine | [ue5_api.md](ue5_api.md) | 5.4.4 |
| Godot | [godot_api.md](godot_api.md) | 4.4.1 |
| Three.js | [three_js_api.md](three_js_api.md) | Template declares `three@^0.170.0`; check installed version per project |
| Blender | [blender_api.md](blender_api.md) | 4.5.3 |

Game scripts, scenes, and asset references should use native engine capabilities—do not `import engine_adapters` in game code. Adapter Clients, MCP, and CLI are optional out-of-project development tools; shipped games do not require an adapter process or Python package.

Client operations are scoped to the project directory and typically follow: `project.create/info` -> `assets.import_assets/list` -> native gameplay authoring -> `build.compile/package` -> `runtime.launch/status/stop`. Read [Playtest Contract](playtest.md) only when running automated playtests. Blender does not provide standalone player packaging.
