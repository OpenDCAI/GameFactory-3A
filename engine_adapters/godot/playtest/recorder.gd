extends SceneTree

## Generic fixed-tick playtest recorder.
##
## Runs with a fixed clock and sends input through Godot Input.

## Action name -> Godot physical keycode. Games that listen on other keys can
## expose `test_keymap` from the main scene to override individual entries.
const DEFAULT_KEYMAP := {
	"move_forward": KEY_W,
	"move_back": KEY_S,
	"move_left": KEY_A,
	"move_right": KEY_D,
	"jump": KEY_SPACE,
	"attack": KEY_J,
	"interact": KEY_H,
	"dash": KEY_U,
	"pause": KEY_ESCAPE,
	"restart": KEY_ENTER,
}
const MOUSE_BUTTONS := {"left": MOUSE_BUTTON_LEFT, "right": MOUSE_BUTTON_RIGHT, "middle": MOUSE_BUTTON_MIDDLE}

var _scenario := {}
var _output_dir := ""
var _frames_dir := ""
var _main_scene_path := ""
var _fps := 15
var _duration := 10.0
var _viewport := Vector2i(640, 360)
var _game: Node = null
var _captures := 0
var _errors: Array = []
var _executed: Array = []
var _checkpoints: Array = []
var _observed := {}
var _initial_observed := {}
var _applied := {}
var _mouse_position := Vector2.ZERO
var _mouse_mask := 0
var _storage_root := ""
var _user_data_dir := ""
var _invalid_key := false
var _input_gate_reason := ""

func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() != 4:
		quit(2)
		return
	_scenario = JSON.parse_string(FileAccess.get_file_as_string(args[0]))
	_output_dir = args[1]
	_frames_dir = _output_dir + "/frames"
	_main_scene_path = args[2] if not args[2].is_empty() else str(ProjectSettings.get_setting("application/run/main_scene", ""))
	_storage_root = args[3]
	_fps = int(_scenario.fps)
	_duration = float(_scenario.duration)
	_viewport = Vector2i(int(_scenario.width), int(_scenario.height))
	call_deferred("_run")


func _run() -> void:
	_user_data_dir = OS.get_user_data_dir().simplify_path()
	if not (_user_data_dir + "/").begins_with(_storage_root.simplify_path().trim_suffix("/") + "/"):
		_errors.append("Godot user:// is not isolated to this take: " + _user_data_dir)
		_write_report("failed")
		quit(1)
		return
	if _scenario.get("seed") != null:
		seed(int(_scenario.seed))
	var packed := load(_main_scene_path) as PackedScene if not _main_scene_path.is_empty() else null
	if packed == null:
		_errors.append("Main scene could not be loaded: " + _main_scene_path)
		_write_report("failed")
		quit(1)
		return
	_game = packed.instantiate()
	root.add_child(_game)
	await process_frame
	_mouse_position = root.get_visible_rect().size / 2.0
	await physics_frame
	_applied = _apply_initial_state()
	_initial_observed = _read_state().duplicate(true)
	var requested: Dictionary = _scenario.get("initial_state", {})
	if not requested.is_empty():
		if not _applied.get("applied", false):
			_input_gate_reason = _applied.get("reason", "Game rejected initial_state")
		elif not _matches_initial_state(requested, _applied.state):
			_input_gate_reason = "Game receipt did not match initial_state"
		elif not _matches_initial_state(requested, _initial_observed):
			_input_gate_reason = "Game readback did not match initial_state"
		if not _input_gate_reason.is_empty():
			_errors.append(_input_gate_reason)
			_observed = _initial_observed
			_write_report("setup_rejected")
			quit(1)
			return

	var tick_rate := Engine.physics_ticks_per_second
	var total_steps := int(ceil(_duration * tick_rate))
	var actions: Array = _scenario.get("actions", [])
	var action_index := 0
	var next_action_step := 0
	var held := {}
	for step in total_steps:
		if step > 0:
			await physics_frame
		if step >= next_action_step:
			_release_all(held, step)
			if action_index < actions.size():
				var action: Dictionary = actions[action_index]
				var inputs: Array = action.inputs if action.action == "combine" else [action]
				for member in inputs.size():
					_apply_action(inputs[member], held, step, action_index, member)
				next_action_step = step + int(ceil(float(action.get("duration_ms", 100)) * tick_rate / 1000.0))
				action_index += 1
		var video_frame := ((step + 1) * _fps) / float(tick_rate) >= _captures + 1
		var checkpoint: bool = action_index > 0 and step + 1 == next_action_step and actions[action_index - 1].get("capture", false) == true
		if video_frame or checkpoint:
			# A background window can skip frame_post_draw. Render explicitly after physics.
			await process_frame
			RenderingServer.force_draw(false)
			var img := root.get_texture().get_image()
			if img != null and not img.is_empty():
				if video_frame and img.save_png("%s/f%05d.png" % [_frames_dir, _captures + 1]) == OK:
					_captures += 1
				if checkpoint:
					var file := "%s/checkpoints/step-%04d.png" % [_output_dir, action_index - 1]
					if img.save_png(file) == OK:
						_checkpoints.append({"plan_index": action_index - 1, "tick": step,
							"frame": file, "observed_state": _read_state()})
	_release_all(held, total_steps)
	_observed = _read_state()
	var complete := _captures > 0 and action_index == actions.size() and next_action_step <= total_steps and not _invalid_key
	if not complete:
		_errors.append("Recorder did not capture frames or did not finish the action plan")
	_write_report("completed" if complete else "failed")
	quit(0 if complete else 1)


func _keymap() -> Dictionary:
	var merged: Dictionary = DEFAULT_KEYMAP.duplicate(true)
	if _game != null and _game.has_method("test_keymap"):
		var custom = _game.test_keymap()
		if custom is Dictionary:
			merged.merge(custom, true)
	return merged

func _apply_action(action: Dictionary, held: Dictionary, tick: int, index: int, member: int) -> void:
	var name := str(action.action)
	var info := {"action": name, "plan_index": index, "input_index": member}
	if name == "mouse_move":
		var end := Vector2(float(action.get("x", 0)), float(action.get("y", 0)))
		var delta := end - _mouse_position
		if action.has("dx"):
			delta = Vector2(float(action.dx), float(action.dy))
			end = _mouse_position + delta
		var bounds := root.get_visible_rect()
		if not action.has("dx") and not bounds.has_point(end):
			_errors.append("Mouse position is outside the viewport at step %d" % index)
			return
		_mouse_position = end.clamp(bounds.position, bounds.end - Vector2.ONE)
		var motion := InputEventMouseMotion.new()
		motion.relative = delta
		if "screen_relative" in motion:
			motion.set("screen_relative", delta)
		_set_mouse(motion)
		_dispatch(motion, info, tick, {"device": "mouse_motion", "input": name,
			"relative": [delta.x, delta.y], "position": [_mouse_position.x, _mouse_position.y]})
		return
	if name == "mouse_button":
		var slot := "mouse:" + str(action.button)
		if not held.has(slot):
			info.merge({"device": "mouse_button", "code": MOUSE_BUTTONS[action.button], "input": action.button})
			held[slot] = info
			_send_button(info, true, tick)
		return
	var keymap := _keymap()
	var keys: Array = []
	match name:
		"key":
			var code := OS.find_keycode_from_string(str(action.key))
			if code == KEY_NONE:
				_invalid_key = true
				_errors.append("Unknown Godot key name: " + str(action.key))
			else:
				keys.append(code)
		"move":
			var x := float(action.get("x", 0))
			var y := float(action.get("y", 0))
			if x < 0.0:
				keys.append(keymap["move_left"])
			elif x > 0.0:
				keys.append(keymap["move_right"])
			if y < 0.0:
				keys.append(keymap["move_forward"])
			elif y > 0.0:
				keys.append(keymap["move_back"])
		"look":
			var yaw := float(action.get("yaw", 0))
			if yaw != 0.0:
				keys.append(keymap["move_right"] if yaw > 0.0 else keymap["move_left"])
		"wait":
			pass
		_:
			if keymap.has(name):
				keys.append(keymap[name])
	for code in keys:
		if not code is int or code <= 0 or held.has("key:" + str(code)):
			return
	for code in keys:
		var slot := "key:" + str(code)
		if not held.has(slot):
			var key_info := info.merged({"device": "keyboard", "code": code, "input": OS.get_keycode_string(code)})
			held[slot] = key_info
			_send_button(key_info, true, tick)

func _release_all(held: Dictionary, tick: int) -> void:
	for info in held.values():
		_send_button(info, false, tick)
	held.clear()

func _send_button(info: Dictionary, pressed: bool, tick: int) -> void:
	var details := {"device": info.device, "input": info.input, "pressed": pressed}
	if info.device == "keyboard":
		var key := InputEventKey.new()
		key.keycode = info.code
		key.physical_keycode = info.code
		key.pressed = pressed
		_dispatch(key, info, tick, details)
	else:
		var flag := 1 << (int(info.code) - 1)
		_mouse_mask = (_mouse_mask | flag) if pressed else (_mouse_mask & ~flag)
		var button := InputEventMouseButton.new()
		button.button_index = info.code
		button.pressed = pressed
		_set_mouse(button)
		details["position"] = [_mouse_position.x, _mouse_position.y]
		_dispatch(button, info, tick, details)


func _set_mouse(event: InputEventMouse) -> void:
	event.position = _mouse_position
	event.global_position = _mouse_position
	event.button_mask = _mouse_mask


func _dispatch(event: InputEvent, info: Dictionary, tick: int, details: Dictionary) -> void:
	Input.parse_input_event(event)
	Input.flush_buffered_events()
	_executed.append(details.merged({
		"seq": _executed.size() + 1,
		"action": info.action,
		"plan_index": info.plan_index,
		"input_index": info.input_index,
		"tick": tick,
	}))

func _apply_initial_state() -> Dictionary:
	## A game opts in by exposing `apply_test_state(dict) -> Dictionary`.
	## Without it the requested state is reported as not applied.
	var requested: Dictionary = _scenario.get("initial_state", {})
	if requested.is_empty():
		return {"requested": false}
	if _game == null or not _game.has_method("apply_test_state"):
		return {"requested": true, "applied": false,
			"reason": "initial_state was requested but the game exposes no apply_test_state()"}
	var result = _game.apply_test_state(requested.duplicate(true))
	# Flatten the game's own reply so the report has one level of state.
	if result is Dictionary:
		var state = result.get("state", {})
		var applied: Variant = result.get("applied", false)
		var receipt := {
			"requested": true,
			"applied": applied is bool and applied,
			"state": state.duplicate(true) if state is Dictionary else {"raw": str(state)},
		}
		var reason: Variant = result.get("reason")
		if reason is String and not reason.is_empty():
			receipt["reason"] = reason
		return receipt
	return {"requested": true, "applied": false, "reason": "Game returned an invalid initial_state receipt"}

func _matches_initial_state(requested: Dictionary, state: Dictionary) -> bool:
	for key in requested:
		if not state.has(key) or not _same_json(requested[key], state[key]):
			return false
	return true

func _same_json(expected: Variant, actual: Variant) -> bool:
	if (expected is int or expected is float) and (actual is int or actual is float):
		return expected == actual
	if typeof(expected) != typeof(actual):
		return false
	if expected is Dictionary:
		return expected.size() == actual.size() and _matches_initial_state(expected, actual)
	if expected is Array:
		if expected.size() != actual.size():
			return false
		for index in expected.size():
			if not _same_json(expected[index], actual[index]):
				return false
		return true
	return expected == actual

func _read_state() -> Dictionary:
	## `get_test_state()` is the read side of the same opt-in interface.
	if _game == null or not _game.has_method("get_test_state"):
		return {}
	var state = _game.get_test_state()
	return state if state is Dictionary else {}

func _write_report(status: String) -> void:
	var executed := _executed.size()
	# executed_actions mirrors the injected input only; it is never filled in
	# from the requested plan, so an empty list means "no input evidence".
	var report := {
		"schema_version": "a3game.playtest_report.v1",
		"engine": "godot",
		"status": status,
		"project_dir": ProjectSettings.globalize_path("res://"),
		"output_dir": _output_dir,
		"scene": _main_scene_path,
		"fps": _fps,
		"requested_seconds": _duration,
		"recorded_seconds": float(_captures) / float(_fps) if _fps > 0 else 0.0,
		"viewport": {"width": _viewport.x, "height": _viewport.y},
		"actions": _scenario.get("actions", []),
		"requested_actions": _scenario.get("actions", []),
		"executed_actions": _executed,
		"executed_count": executed,
		"input_evidence": "injected" if executed > 0 else "none",
		"frames": _captures,
		"initial_state": _applied,
		"input_gate_reason": _input_gate_reason if not _input_gate_reason.is_empty() else null,
		"observed_state": _observed,
		"initial_observed_state": _initial_observed,
		"checkpoints": _checkpoints,
		"user_data_dir": _user_data_dir,
		"errors": _errors,
	}
	var handle: FileAccess = FileAccess.open("%s/report.json" % _output_dir, FileAccess.WRITE)
	if handle == null:
		print("RECORDER_ERROR: cannot write report.json")
		return
	handle.store_string(JSON.stringify(report, "  ", true, true))
	handle.close()

	var trace: FileAccess = FileAccess.open("%s/actions.jsonl" % _output_dir, FileAccess.WRITE)
	if trace == null:
		return
	for entry in _executed:
		trace.store_line(JSON.stringify(entry))
	trace.close()
