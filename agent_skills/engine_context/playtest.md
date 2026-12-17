# Automated Playtest Contract

Read this document only when running automated playtests. Games expose observable state directly and do not import adapters. The example below assumes a game implements `jump`, incrementing `jumps` by 1 on each jump.

## Client: `c.playtest.run(plan)`

```json
{
  "setup": {"action_bindings": {"jump": "Space"}, "initial_state": {"jumps": 0}},
  "steps": [{"action": "jump", "duration_ms": 200}, {"action": "wait", "duration_ms": 300}],
  "assertions": [{"op": "equals", "path": "jumps", "value": 1}],
  "recording": {"duration": 2, "fps": 20}
}
```

- `setup` is optional. Non-`wait` steps require `key` or `setup.action_bindings` using the engine key names in the table below. Clients do not accept `move{x,y}`. Total step duration must not exceed `recording.duration`. Use `recording.out` to specify the evidence directory.
- The `get` hook returns the current state, e.g. `{"jumps":0}`. The `apply` hook is required only when `initial_state` or `setup.seed` is requested; apply the state first, return `{"applied":true,"state":{"jumps":0}}`, and ensure subsequent `get` calls reflect the requested values. A bare state object is not a valid apply receipt. Omit `initial_state` and `seed` when no initialization hook is implemented.

| Engine | Space / Key Examples | In-Game get / apply Hooks | Input & Mouse Notes |
|---|---|---|---|
| Unity | `space` / `w` / `return` / `escape` | Scene MonoBehaviour: `string GetStateSnapshot()` / `string ApplyTestState(string json)` | Returns a JSON string. macOS `system_events` (default) uses Quartz edge injection and supports Return/Escape/Tab, sustained holds, and normalized `[0,1]` mouse coordinates; `engine_options={"input_backend":"input_system"}` uses cross-platform virtual keyboard injection (requires the Input System package; supports sustained holds, does not support `mouse_*` actions). |
| UE5 | `SpaceBar` / `W` / `LeftMouseButton` | Active GameMode `UFUNCTION`: `FString GetStateSnapshot()` / `FString ApplyTestState(FString Json)` | Returns a JSON string. Supports keyboard key names, `LeftMouseButton`/`RightMouseButton`, and normalized `[0,1]` viewport mouse actions (`mouse_move/click/down/up/hold/drag`). Packaged playtesting requires [installing the recording plugin](ue5_api.md) beforehand. |
| Godot | `Space` / `W` | Scene root node: `get_test_state()` / `apply_test_state(requested)` | Returns a Dictionary. Keyboard events include both logical and physical keycodes. |
| Three.js | `Space` / `KeyW` / `Mouse0` | `globalThis.__A3GAME_GAME__.getState()` / `applyTestState(requested)` | Returns an object; keep template `host.tick(dt)` and `host.container` and pause internal clocks while recording; supports `hold: true`, DOM `click`, and `Mouse0` bindings. |
| Blender | `SPACE` / `W` | Native `game.py`: `get_test_state(state)` / `apply_test_state(state, requested)` | Returns a dict; `tick(state, keys)` reads active keys per simulation step. |

- Mouse actions (Unity macOS Quartz / UE5 viewport pointer): supports `mouse_move`, `mouse_click`, `mouse_down`, `mouse_up`, `mouse_hold`, and `mouse_drag`. Coordinates `x`/`y` (plus `to_x`/`to_y` for drags) are normalized `[0, 1]` viewport values; `button` is optionally `left`/`right`/`middle` (default `left`).

## Assertions and Verdicts

- In Godot, add a zero-based `step` to an assertion to capture and check that step's state. Missing checkpoint evidence yields `needs_review`.
- In Three.js, pass `engine_options={"recorder": {"preview": true}}` in JSON to request a single-frame preview. A preview yields `needs_review`.
- UE5 dry runs report the planned input event count in `data.expected_events` alongside `data.actions` and `data.target_frames`.

- `equals` uses `path` (dot-separated field) and `value`; `event_occurred` uses `event` and checks the `events` string array by default.
- `compare` checks numeric values and `delta` checks `(final - initial)`; both require `path`, `comparison` (`eq/lt/lte/gt/gte`), and `value`. `delta` requires an initial-frame snapshot and is preferred for Unity, UE5, and Godot.
- `input_sent` requires `key` and `phase` (`down/up`, or `tap` for tap-only backends). It verifies only the input trace and does not replace gameplay assertions. Blender does not currently emit input traces.
- `ok` indicates operation completion. On Clients, check `data.verdict`: `pass` / `fail` / `needs_review`. If `ok=false`, inspect `diagnostics` first. Runs without assertions, without state observations, or with `dry_run` cannot count as passing evidence.

## MCP and CLI

- **MCP (`python -m engine_adapters`)**: The `playtest` tool calls `<Engine>Client.playtest.run(plan)` directly and accepts either a Client `plan` or `scenario` + `duration`/`fps`/`main_scene`. It returns the standard envelope `{operation, ok, data, artifacts, diagnostics}`, with the gameplay verdict in `data.verdict` (`pass` / `fail` / `needs_review`).
- The unified CLI uses `python -m engine_adapters.cli <engine> playtest --project <path> --args-file <request.json>` with `plan` or `scenario` inside the request.
- The recording command `python -m pipeline.code_gen.playtest.run --engine <engine> --project <path> --action-plan <plan.json>` accepts a V2 plan, scenario or action array. Pass `--out-dir` to select the parent directory for the take. Only `playtest_result="passed"` confirms a gameplay pass. Unity uses the Editor Game view dimensions.
- In a scenario, place `action_bindings`, `initial_state` and `seed` alongside `actions`. In a V2 plan, put those fields and the optional scene `map` under `setup`. Use `engine_options.input_backend` to select a Unity input backend.
