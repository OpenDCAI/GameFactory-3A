# Main scene of the Godot executor: builds the stage, loads the effect script translated into _jobs/, calls
# build(ctx) and renders 90 frames. Log lines go to stderr with the prefix [vfx_godot]: BUILD_OK <eid>, FAIL
# <eid>: <reason>, ERR <phase> <type> <file>:<line> <function>: <message>, and RUN_DONE (below). render.py
# starts it in Movie Maker mode:
#   Godot_console.exe --path stage --write-movie <out>/f.png --fixed-fps 30 --quit-after 90 \
#       --resolution 768x768 -- --job=<job.json>
# job.json = {"script": "res://_jobs/<x>.gd", "effect_id": "...", "char": bool, "post": bool}
#   [vfx_godot] RUN_DONE <eid> frames=<n> runtime_errors=<k> shader_errors=<k>
extends Node

const StageScript := preload("res://stage.gd")
const CtxScript := preload("res://effect_ctx.gd")
const TAG := "[vfx_godot]"


class RunLogger:
	extends Logger
	var phase := "stage"
	var entries: Array = []
	var mutex := Mutex.new()

	func _log_error(function: String, file: String, line: int, code: String, rationale: String,
			_editor_notify: bool, error_type: int, _script_backtraces: Array[ScriptBacktrace]) -> void:
		var msg := rationale if rationale != "" else code
		var kind := "error"
		match error_type:
			Logger.ERROR_TYPE_WARNING:
				kind = "warning"
			Logger.ERROR_TYPE_SCRIPT:
				kind = "script"
			Logger.ERROR_TYPE_SHADER:
				kind = "shader"
		mutex.lock()
		entries.append({"phase": phase, "kind": kind, "file": file, "line": line, "function": function,
				"message": msg.strip_edges()})
		mutex.unlock()

	func _log_message(_message: String, _error: bool) -> void:
		pass

	func take(phases: Array, kinds: Array) -> Array:
		mutex.lock()
		var out: Array = []
		for e in entries:
			if e["phase"] in phases and e["kind"] in kinds:
				out.append(e)
		mutex.unlock()
		return out


var logger := RunLogger.new()
var stage: Node3D
var fx = null
var eid := "?"
var frames := 0
var failed := false
var reported := 0


func _fmt(e: Dictionary) -> String:
	return "%s %s %s:%d %s: %s" % [e["phase"], e["kind"], e["file"], e["line"], e["function"], e["message"]]


func _flush_errs() -> void:
	logger.mutex.lock()
	var es: Array = logger.entries.slice(reported)
	reported = logger.entries.size()
	logger.mutex.unlock()
	for e in es:
		printerr("%s ERR %s" % [TAG, _fmt(e).replace("\n", " ")])


func _fail(reason: String, errs: Array) -> void:
	failed = true
	var detail: PackedStringArray = []
	for e in errs:
		detail.append(_fmt(e).replace("\n", " "))
	_flush_errs()
	printerr("%s FAIL %s: %s | %s" % [TAG, eid, reason, " / ".join(detail)])
	get_tree().quit(3)


func _ready() -> void:
	if OS.get_environment("GODOT_WINDOW") != "show":
		get_window().position = Vector2i(-32000, -32000)   # off screen; the frames come from the viewport, not the screen
	OS.add_logger(logger)
	process_priority = -1000
	var job := {}
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--job="):
			var txt := FileAccess.get_file_as_string(a.substr(6))
			var parsed = JSON.parse_string(txt)
			if parsed is Dictionary:
				job = parsed
	if job.is_empty():
		printerr("%s FAIL ?: 没有 --job=<job.json> 或读不到" % TAG)
		get_tree().quit(2)
		return
	eid = str(job.get("effect_id", "?"))
	seed(int(job.get("seed", 12345)))

	logger.phase = "stage"
	stage = StageScript.new()
	stage.name = "Stage"
	add_child(stage)
	stage.setup(bool(job.get("post", false)), bool(job.get("char", false)))
	if bool(job.get("char", false)) and stage.character == null:
		_fail("舞台角色 human_dummy 载入失败", logger.take(["stage"], ["error", "script"]))
		return

	var ctx = CtxScript.new()
	ctx.root = stage.effect_root
	ctx.camera = stage.camera
	ctx.environment = stage.environment
	ctx.sun = stage.sun
	ctx.character = stage.character
	ctx.character_height_m = StageScript.DUMMY_HEIGHT_M if stage.character != null else null
	ctx.character_meshes = stage.character_meshes
	ctx.pillars = stage.pillars
	ctx.effect_id = eid
	ctx._report = func(fn: String, msg: String, file: String, line: int) -> void:
		logger.mutex.lock()
		logger.entries.append({"phase": logger.phase, "kind": "script", "file": file, "line": line,
				"function": fn, "message": msg})
		logger.mutex.unlock()

	logger.phase = "load"
	var path := str(job.get("script", ""))
	var scr = load(path)
	var load_errs := logger.take(["load"], ["script", "error"])
	if scr == null or not (scr is GDScript) or not scr.can_instantiate():
		_fail("脚本加载失败(语法 / 类型错误)", load_errs)
		return
	fx = scr.new()
	if not fx.has_method("build"):
		_fail("脚本里没有 build(ctx)", load_errs)
		return
	if fx is Node:
		fx.name = "EffectScript"
		add_child(fx)

	logger.phase = "build"
	fx.build(ctx)
	var build_errs := logger.take(["load", "build"], ["script"])
	if not build_errs.is_empty():
		_fail("build(ctx) 执行出错", build_errs)
		return
	logger.phase = "run"
	_flush_errs()
	printerr("%s BUILD_OK %s" % [TAG, eid])


func _process(_delta: float) -> void:
	if not failed:
		frames += 1


func _exit_tree() -> void:
	if failed:
		return
	_flush_errs()
	var rt := logger.take(["run"], ["script"]).size()
	var sh := logger.take(["stage", "load", "build", "run"], ["shader"]).size()
	printerr("%s RUN_DONE %s frames=%d runtime_errors=%d shader_errors=%d" % [TAG, eid, frames, rt, sh])
	OS.remove_logger(logger)
