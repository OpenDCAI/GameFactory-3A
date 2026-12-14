# stage.gd —— VFX-Bench Godot 舞台(对齐 UE 版 ue_stage/bench_lib.py)。
# 11-06:外观改成 three_stage/web/stage.js 那套对着 UE 底板反推的数字(天空逐行颜色、低角度暖色主光、冷灰地面 + 10 块 kenney 远石、
# 指数雾、cos⁴ 型暗角),用于三引擎(UE / Unity / Godot)并排展示;机位、角色、灰柱的几何不变。旧版备份在会话 scratchpad。
# 坐标米、Y 向上;舞台原点在地面中央。机位 (4.2, 2.3, 0) 看向 (0, 0.8, 0),等效 28 mm / 24 mm 方形胶片。
# 后处理题:主体后方 x=-3 一排四根 0.4×2×0.4 m 灰柱;要角色的题:human_dummy 最长边归一 1.75 m、脚底落地、站原点、侧身(脸朝画面左侧)。
extends Node3D

const FPS := 30
const N_FRAMES := 90
const CAM_POS := Vector3(4.2, 2.3, 0.0)
const CAM_TARGET := Vector3(0.0, 0.8, 0.0)
const FOV_DEG := 46.397          # 2·atan(12/28):28 mm 焦距、24 mm 胶片;方形画面横竖相同
const PILLAR_X := -3.0
const PILLAR_Z := [-2.6, -1.1, 1.1, 2.6]
const PILLAR_SIZE := Vector3(0.4, 2.0, 0.4)
const DUMMY_GLB := "res://assets/human_dummy/model.glb"
const DUMMY_HEIGHT_M := 1.75
const DUMMY_YAW_DEG := 0.0       # glTF 正面 +Z = 画面左侧:侧身,和 UE 执行器的人台一致(10-05 起)
# ---- 11-06 对齐 UE 外观(数字照抄 three_stage/web/stage.js 的 STAGE / LOOK / ROCKS)----
const GROUND_SIZE := 60.0
const FLOOR_LIN := Color(0.09 * 0.65, 0.095 * 0.65, 0.11 * 0.65)   # 线性底色 0.09/0.095/0.11(M_StageFloor)× 0.65:Godot 的漫反射比 UE 亮,对着 UE 底板压的
const FLOOR_ROUGH := 0.75
const SUN_DIR := Vector3(-0.7849, -0.4226, -0.4532)   # UE rotator(pitch -25, yaw 210) 的光线行进方向
const SUN_LIN := Color(1.0, 0.715, 0.36)             # 穿过大气后的实际光色(线性)
const SUN_ENERGY := 1.2
const AMBIENT_LIN := Color(0.136, 0.135, 0.205)       # 天光(上下半球平均,线性)
const AMBIENT_ENERGY := 0.28
const FOG_LIN := Color(0.20, 0.20, 0.25)
const FOG_DENSITY := 0.008
const VIGNETTE_K := 0.40
const PILLAR_LIN := Color(0.80, 0.80, 0.84)
const SKY_STOPS := [[-90.0, 0.131, 0.185, 0.310], [-3.7, 0.131, 0.185, 0.310], [0.0, 0.133, 0.188, 0.315], [1.8, 0.138, 0.189, 0.308],
	[3.5, 0.145, 0.195, 0.287], [12.0, 0.140, 0.190, 0.280], [35.0, 0.100, 0.150, 0.270], [90.0, 0.060, 0.100, 0.240]]
const ROCK_DIR := "res://assets/rocks"
const ROCKS := [["c", 8.8708, -3.0144, 17.383, 2.3498], ["a", -4.8831, 5.4907, 182.677, 1.2525], ["d", -7.3523, 4.1526, 198.377, 1.2828],
	["a", 10.2012, -3.4963, 209.879, 1.2866], ["d", 7.9256, 2.5526, 200.399, 1.3864], ["d", 4.7520, 6.0674, 111.053, 2.3426],
	["b", 8.3166, 6.2898, 67.634, 1.3364], ["a", -9.8497, -4.2160, 178.709, 1.9444], ["c", -12.2489, 2.6894, 130.170, 1.5478],
	["b", -2.6665, -8.0336, 206.793, 1.9353]]
const ROCK_YAW_OFFSET_DEG := 180.0

var camera: Camera3D
var environment: Environment
var world_env: WorldEnvironment
var sun: DirectionalLight3D
var ground: MeshInstance3D
var pillars: Array = []
var character: Node3D = null
var character_meshes: Array = []
var effect_root: Node3D


func setup(post: bool, with_char: bool) -> void:
	_add_environment()
	_add_camera()
	_add_sun()
	_add_ground()
	_add_rocks()
	_add_vignette()
	if post:
		_add_pillars()
	if with_char:
		_add_dummy()
	effect_root = Node3D.new()
	effect_root.name = "Effect"
	add_child(effect_root)


func _add_environment() -> void:
	# 天空:按视线仰角分段线性插值的 HDR 颜色(线性),数值由 UE 底板逐行反推
	var code := "shader_type sky;\nvoid sky() {\n\tfloat e = degrees(asin(clamp(EYEDIR.y, -1.0, 1.0)));\n"
	code += "\tvec3 c = vec3(%f, %f, %f);\n" % [SKY_STOPS[0][1], SKY_STOPS[0][2], SKY_STOPS[0][3]]
	for i in range(1, SKY_STOPS.size()):
		var a = SKY_STOPS[i - 1]
		var b = SKY_STOPS[i]
		code += "\tif (e >= %f) { c = mix(vec3(%f, %f, %f), vec3(%f, %f, %f), clamp((e - %f) / %f, 0.0, 1.0)); }\n" % [a[0], a[1], a[2], a[3], b[1], b[2], b[3], a[0], max(float(b[0]) - float(a[0]), 0.0001)]
	code += "\tCOLOR = c * 0.93;\n}\n"   # 天空整体压 0.93:Godot 的天空比 UE 底板略亮
	var sh := Shader.new()
	sh.code = code
	var sky_mat := ShaderMaterial.new()
	sky_mat.shader = sh
	var sky := Sky.new()
	sky.sky_material = sky_mat
	environment = Environment.new()
	environment.background_mode = Environment.BG_SKY
	environment.sky = sky
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = AMBIENT_LIN.linear_to_srgb()
	environment.ambient_light_energy = AMBIENT_ENERGY
	environment.reflected_light_source = Environment.REFLECTION_SOURCE_DISABLED
	environment.tonemap_mode = Environment.TONE_MAPPER_ACES
	environment.tonemap_exposure = 1.0
	environment.tonemap_white = 6.0
	environment.fog_enabled = true
	environment.fog_mode = Environment.FOG_MODE_EXPONENTIAL
	environment.fog_density = FOG_DENSITY
	environment.fog_light_color = FOG_LIN.linear_to_srgb()
	environment.fog_light_energy = 1.0
	environment.fog_sky_affect = 0.0
	# 与 UE 默认 bloom 对应:发光材质 / HDR 颜色会自然泛光
	environment.glow_enabled = true
	environment.glow_intensity = 0.8
	environment.glow_strength = 1.0
	environment.glow_bloom = 0.0
	environment.glow_hdr_threshold = 1.0
	environment.glow_blend_mode = Environment.GLOW_BLEND_MODE_SOFTLIGHT
	_glow_override(OS.get_environment("GODOT_GLOW"))
	world_env = WorldEnvironment.new()
	world_env.name = "WorldEnvironment"
	world_env.environment = environment
	add_child(world_env)

# Calibration hook: GODOT_GLOW = "intensity;strength;bloom;hdr_threshold;hdr_scale;blend_mode;l1,l2,l3,l4,l5,l6,l7"
# (blend_mode: 0 additive, 1 screen, 2 softlight). Empty = the settings above.
func _glow_override(s: String) -> void:
	if s == "":
		return
	var p := s.split(";")
	if p.size() < 7:
		push_warning("GODOT_GLOW needs 7 fields: " + s)
		return
	environment.glow_intensity = p[0].to_float()
	environment.glow_strength = p[1].to_float()
	environment.glow_bloom = p[2].to_float()
	environment.glow_hdr_threshold = p[3].to_float()
	environment.glow_hdr_scale = p[4].to_float()
	environment.glow_blend_mode = p[5].to_int() as Environment.GlowBlendMode
	var lv := p[6].split(",")
	for i in mini(7, lv.size()):
		environment.set_glow_level(i, lv[i].to_float())


func _add_camera() -> void:
	camera = Camera3D.new()
	camera.name = "Camera"
	camera.fov = FOV_DEG
	camera.keep_aspect = Camera3D.KEEP_HEIGHT
	camera.near = 0.05
	camera.far = 400.0
	add_child(camera)
	camera.look_at_from_position(CAM_POS, CAM_TARGET, Vector3.UP)
	camera.current = true


func _add_sun() -> void:
	sun = DirectionalLight3D.new()
	sun.name = "Sun"
	sun.light_energy = SUN_ENERGY
	sun.light_color = SUN_LIN.linear_to_srgb()
	sun.shadow_enabled = true
	sun.directional_shadow_mode = DirectionalLight3D.SHADOW_PARALLEL_4_SPLITS
	sun.directional_shadow_max_distance = 40.0
	add_child(sun)
	# UE 舞台的低角度暖光:pitch -25°、yaw 210°,影子落向画面右后方
	sun.look_at_from_position(Vector3.ZERO, SUN_DIR.normalized(), Vector3.UP)

func _floor_material() -> StandardMaterial3D:
	var mat := StandardMaterial3D.new()
	mat.albedo_color = FLOOR_LIN.linear_to_srgb()
	mat.roughness = FLOOR_ROUGH
	mat.metallic = 0.0
	return mat


func _add_ground() -> void:
	var m := PlaneMesh.new()
	m.size = Vector2(GROUND_SIZE, GROUND_SIZE)
	m.material = _floor_material()
	ground = MeshInstance3D.new()
	ground.name = "Ground"
	ground.mesh = m
	add_child(ground)


func _add_rocks() -> void:
	# 远处散石:UE build_choreo_stage.py 的 random.Random(7) 摆法(7–13 m 环带 10 块),盖地面同款材质
	var mat := _floor_material()
	var src := {}
	for k in ["a", "b", "c", "d"]:
		var doc := GLTFDocument.new()
		var state := GLTFState.new()
		if doc.append_from_file(ProjectSettings.globalize_path("%s/rock_%s.glb" % [ROCK_DIR, k]), state) != OK:
			push_error("[bench_godot] 远石 rock_%s 载入失败" % k)
			continue
		src[k] = doc.generate_scene(state)
	var rocks := Node3D.new()
	rocks.name = "Rocks"
	add_child(rocks)
	for i in ROCKS.size():
		var r = ROCKS[i]
		if not src.has(r[0]):
			continue
		var inst: Node3D = (src[r[0]] as Node3D).duplicate()
		inst.name = "rock_%02d" % i
		inst.position = Vector3(float(r[1]), 0.0, float(r[2]))
		inst.rotation_degrees = Vector3(0.0, -(float(r[3]) + ROCK_YAW_OFFSET_DEG), 0.0)
		inst.scale = Vector3(float(r[4]), float(r[4]), float(r[4]))
		rocks.add_child(inst)
		var ms: Array = []
		_collect_meshes(inst, ms)
		for mi in ms:
			(mi as MeshInstance3D).material_override = mat
			(mi as MeshInstance3D).cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
	for k in src:
		(src[k] as Node).free()


func _add_vignette() -> void:
	# UE 默认暗角(强度 0.4):在线性 HDR 里、色调映射之前乘 1 / (1 + |p|²)²,p = (uv - 0.5)·2·k;全屏四边形 blend_mul,最后画
	var sh := Shader.new()
	sh.code = "shader_type spatial;\nrender_mode unshaded, blend_mul, depth_test_disabled, depth_draw_never, cull_disabled, skip_vertex_transform, fog_disabled;\n" + \
		("uniform float k = %f;\nvoid vertex() { POSITION = vec4(VERTEX.xy * 2.0, 0.0, 1.0); }\n" % VIGNETTE_K) + \
		"void fragment() { vec2 p = (SCREEN_UV - 0.5) * 2.0 * k; float m = 1.0 / (1.0 + dot(p, p)); ALBEDO = vec3(m * m); }\n"
	var mat := ShaderMaterial.new()
	mat.shader = sh
	mat.render_priority = 127
	var q := QuadMesh.new()
	q.size = Vector2(1.0, 1.0)
	q.material = mat
	var mi := MeshInstance3D.new()
	mi.name = "Vignette"
	mi.mesh = q
	mi.extra_cull_margin = 16384.0
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	camera.add_child(mi)
	mi.position = Vector3(0.0, 0.0, -0.1)

func _add_pillars() -> void:
	var mat := StandardMaterial3D.new()
	mat.albedo_color = PILLAR_LIN.linear_to_srgb()
	mat.roughness = 0.8
	for k in PILLAR_Z.size():
		var box := BoxMesh.new()
		box.size = PILLAR_SIZE
		box.material = mat
		var mi := MeshInstance3D.new()
		mi.name = "Pillar%d" % k
		mi.mesh = box
		mi.position = Vector3(PILLAR_X, PILLAR_SIZE.y * 0.5, PILLAR_Z[k])
		add_child(mi)
		pillars.append(mi)


func _collect_meshes(n: Node, out: Array) -> void:
	if n is MeshInstance3D:
		out.append(n)
	for c in n.get_children():
		_collect_meshes(c, out)


func _add_dummy() -> void:
	var doc := GLTFDocument.new()
	var state := GLTFState.new()
	var err := doc.append_from_file(ProjectSettings.globalize_path(DUMMY_GLB), state)
	if err != OK:
		push_error("[bench_godot] human_dummy 载入失败 %s err=%d" % [DUMMY_GLB, err])
		return
	var scene: Node = doc.generate_scene(state)
	# 包两层:外层 Character 只管落位(原点、朝向),内层 Model 管缩放与脚底落地
	character = Node3D.new()
	character.name = "Character"
	var model := Node3D.new()
	model.name = "Model"
	character.add_child(model)
	model.add_child(scene)
	add_child(character)
	var meshes: Array = []
	_collect_meshes(scene, meshes)
	var box := AABB()
	var first := true
	for mi in meshes:
		var xf: Transform3D = model.global_transform.affine_inverse() * mi.global_transform
		var b: AABB = xf * mi.get_aabb()
		box = b if first else box.merge(b)
		first = false
		mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
	var longest: float = max(box.size.x, max(box.size.y, box.size.z), 0.001)
	var s := DUMMY_HEIGHT_M / longest
	model.scale = Vector3(s, s, s)
	var c := box.get_center()
	model.position = Vector3(-c.x * s, -box.position.y * s, -c.z * s)
	character.rotation_degrees = Vector3(0.0, DUMMY_YAW_DEG, 0.0)
	character_meshes = meshes
