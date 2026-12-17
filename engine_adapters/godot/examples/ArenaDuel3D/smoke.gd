extends SceneTree

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var mode := OS.get_cmdline_user_args()[0]
	var game := (load(ProjectSettings.get_setting("application/run/main_scene")) as PackedScene).instantiate()
	root.add_child(game)
	var runtime := root.get_node_or_null("ArenaDuelRuntime")
	if runtime == null or runtime.get_state_snapshot().is_empty():
		_fail("Mechanic did not register its public runtime")
		return
	var ui := game.get_node_or_null("UI")
	if (mode == "assembled") != (ui is CanvasLayer):
		_fail("Unexpected UI scene")
		return
	for _frame in 300:
		await physics_frame
	var state: Dictionary = runtime.get_state_snapshot()
	if int(state.get("damage", 0)) < 30:
		_fail("Mechanic did not run live combat")
		return
	if ui != null:
		if not runtime.set_paused(true).get("ok", false):
			_fail("Public pause command was rejected")
			return
		state = runtime.get_state_snapshot()
		if not state.paused or ui._snapshot != state or ui._left_hp.value != float(state.left_hp) or ui._right_hp.value != float(state.right_hp):
			_fail("HUD did not reflect the public state after pause")
			return
	print("ARENA_DUEL_SMOKE_OK ", mode, " ", JSON.stringify(state))
	quit()

func _fail(message: String) -> void:
	push_error(message)
	quit(1)
