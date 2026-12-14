# bench_ctx.gd —— 交给参评脚本 build(ctx) 的上下文(只读约定,改了也不影响舞台)。
extends RefCounted

var root: Node3D                 # 特效节点一律加到这下面(舞台里的 "Effect" 节点,位于原点、无旋转缩放)
var duration_s: float = 3.0      # 成片时长
var fps: int = 30
var n_frames: int = 90
var origin: Vector3 = Vector3.ZERO                # 舞台原点(地面中央),米,Y 向上
var camera_position: Vector3 = Vector3(4.2, 2.3, 0.0)
var camera_target: Vector3 = Vector3(0.0, 0.8, 0.0)
var camera: Camera3D             # 舞台机位(fov 46.4°,768×768);可加子节点、可用 h_offset / v_offset 做抖动
var environment: Environment     # 舞台 WorldEnvironment 的 Environment(可调 glow / adjustments / fog 等整屏效果)
var sun: DirectionalLight3D      # 舞台主光(有投影)
var character: Node3D = null     # 要角色的题:标准角色 human_dummy(站原点、侧身,脸朝画面左侧);否则 null
var character_height_m = null    # 要角色的题:1.75;否则 null
var character_meshes: Array = [] # 要角色的题:角色的 MeshInstance3D 列表(可取网格做表面发射);否则空
var pillars: Array = []          # 后处理题:四根灰柱 MeshInstance3D;否则空
var effect_id: String = ""

# ---------------- 共享素材库(godot_stage/library/,由 godot_render.sync_library 从 results/_library 同步)----------------
# 参评脚本不能 load / preload / ResourceLoader,由 ctx 替它读文件:
#   ctx.texture(id) -> Texture2D:贴图(RGBA8,RGB = A = 原灰度;带 mipmap;原尺寸)。
#   ctx.mesh(id)    -> Mesh:GLB 里的第一个网格(ArrayMesh,表面材质 = GLB 自带的 StandardMaterial3D + 底色贴图),原始尺寸不归一化。
# 同一 id 多次取返回同一个对象(缓存)。id 不存在 / 读不出来:push_error、记一条脚本错误(build 期即判 build 失败),返回 null。
const LIBRARY_DIR := "res://library"
var _tex_cache: Dictionary = {}
var _mesh_cache: Dictionary = {}
var _report: Callable = Callable()   # 运行器注入:把素材库报错记进日志(build 期 = build 失败,之后 = runtime_errors)
var _id_re: RegEx = RegEx.create_from_string("^[A-Za-z0-9_]+$")


func _lib_error(fn: String, msg: String) -> void:
	push_error(msg)
	if not _report.is_valid():
		return
	# 报错位置记成参评脚本里调用 ctx 的那一行(脚本回溯里第一个不在 bench_ctx.gd 的帧)
	var file := "bench_ctx"
	var line := 0
	for bt in Engine.capture_script_backtraces():
		var found := false
		for i in bt.get_frame_count():
			if not bt.get_frame_file(i).ends_with("bench_ctx.gd"):
				file = bt.get_frame_file(i)
				line = bt.get_frame_line(i)
				found = true
				break
		if found:
			break
	_report.call(fn, msg, file, line)


func _lib_file(kind: String, id: String, ext: String) -> String:
	return ProjectSettings.globalize_path("%s/%s/%s.%s" % [LIBRARY_DIR, kind, id, ext])


func texture(id: String) -> Texture2D:
	if _tex_cache.has(id):
		return _tex_cache[id]
	var p := _lib_file("textures", id, "png")
	if _id_re.search(id) == null or not FileAccess.file_exists(p):
		_lib_error("ctx.texture", "ctx.texture(\"%s\"):素材库里没有这张贴图(id 写错了?贴图 id 见【素材库】列表)" % id)
		return null
	var img := Image.load_from_file(p)
	if img == null or img.is_empty():
		_lib_error("ctx.texture", "ctx.texture(\"%s\"):贴图文件读取失败" % id)
		return null
	if img.get_format() != Image.FORMAT_RGBA8:
		img.convert(Image.FORMAT_RGBA8)
	img.generate_mipmaps()
	var tex := ImageTexture.create_from_image(img)
	tex.resource_name = id
	_tex_cache[id] = tex
	return tex


func _first_mesh(n: Node) -> Mesh:
	if n is MeshInstance3D and (n as MeshInstance3D).mesh != null:
		return (n as MeshInstance3D).mesh
	for c in n.get_children():
		var m := _first_mesh(c)
		if m != null:
			return m
	return null


func mesh(id: String) -> Mesh:
	if _mesh_cache.has(id):
		return _mesh_cache[id]
	var p := _lib_file("meshes", id, "glb")
	if _id_re.search(id) == null or not FileAccess.file_exists(p):
		_lib_error("ctx.mesh", "ctx.mesh(\"%s\"):素材库里没有这个网格(id 写错了?网格 id 见【素材库】列表)" % id)
		return null
	var doc := GLTFDocument.new()
	var state := GLTFState.new()
	var err := doc.append_from_file(p, state)
	if err != OK:
		_lib_error("ctx.mesh", "ctx.mesh(\"%s\"):GLB 读取失败 err=%d" % [id, err])
		return null
	var scene: Node = doc.generate_scene(state)
	var m: Mesh = _first_mesh(scene) if scene != null else null
	if scene != null:
		scene.free()
	if m == null:
		_lib_error("ctx.mesh", "ctx.mesh(\"%s\"):GLB 里没有网格" % id)
		return null
	m.resource_name = id
	_mesh_cache[id] = m
	return m
