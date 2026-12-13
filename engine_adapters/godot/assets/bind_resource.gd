extends SceneTree


func _initialize() -> void:
	call_deferred("_bind")


func _bind() -> void:
	var args := OS.get_cmdline_user_args()
	var request: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(args[0]))
	var report := _apply(request)
	var handle := FileAccess.open(args[1], FileAccess.WRITE)
	if handle:
		handle.store_string(JSON.stringify(report, "  ") + "\n")
		handle.close()
	quit(0 if report.get("ok", false) else 1)


func _apply(request: Dictionary) -> Dictionary:
	var source := ResourceLoader.load(request.source)
	var packed := ResourceLoader.load(request.scene) as PackedScene
	if source == null or packed == null:
		return {"error": "Godot could not load the source or editable scene. Run build_game check and verify the required importer or plugin."}
	var scene := packed.instantiate(PackedScene.GEN_EDIT_STATE_INSTANCE)
	var node := scene.get_node_or_null(NodePath(request.node))
	var report: Dictionary
	if node == null:
		report = {"error": "Target node not found: " + str(request.node)}
	else:
		report = _assign(scene, node, source, request)
	if report.has("error"):
		scene.free()
		return report
	var updated := PackedScene.new()
	var code := updated.pack(scene)
	scene.free()
	if code == OK:
		code = ResourceSaver.save(updated, request.output)
	if code != OK:
		return {"error": "Could not save binding: " + error_string(code)}
	var saved := ResourceLoader.load(request.output, "PackedScene", ResourceLoader.CACHE_MODE_IGNORE) as PackedScene
	if saved == null:
		return {"error": "Could not reopen saved scene"}
	var reloaded := saved.instantiate()
	var saved_node := reloaded.get_node_or_null(NodePath(request.node))
	var confirmed := false
	if saved_node != null and report.has("property"):
		var resource = saved_node.get(report.property)
		confirmed = resource is Resource and resource.resource_path == source.resource_path
	elif saved_node is Skeleton3D and report.has("player"):
		var player := reloaded.get_node_or_null(NodePath(report.player)) as AnimationPlayer
		if player != null and player.has_animation(report.animation):
			var animation := player.get_animation(report.animation)
			var animation_root := player.get_node_or_null(player.root_node)
			confirmed = animation.get_track_count() == report.tracks and animation_root != null
			for index in animation.get_track_count():
				var track := animation.track_get_path(index)
				var bone_node := animation_root.get_node_or_null(NodePath(str(track.get_concatenated_names()))) if animation_root else null
				if bone_node != saved_node or track.get_subname_count() != 1 or saved_node.find_bone(track.get_subname(0)) < 0:
					confirmed = false
	reloaded.free()
	if not confirmed:
		return {"error": "Scene readback did not confirm the binding. The target must be editable in the project scene."}
	report["ok"] = true
	report["readback"] = true
	return report


func _assign(scene: Node, node: Node, source: Resource, request: Dictionary) -> Dictionary:
	var kind: String = request.kind
	if kind.is_empty():
		if source is Material:
			kind = "pbr"
		elif source is AudioStream:
			kind = "audio"
		elif source is VideoStream:
			kind = "cg_video"
		else:
			kind = "motion"
	match kind:
		"pbr":
			if node is MeshInstance3D and source is BaseMaterial3D:
				node.material_override = source
				return {"kind": kind, "property": "material_override"}
			return {"error": "PBR binding requires a StandardMaterial3D or ORMMaterial3D and a MeshInstance3D target"}
		"audio":
			if (node is AudioStreamPlayer or node is AudioStreamPlayer2D or node is AudioStreamPlayer3D) and source is AudioStream:
				node.set("stream", source)
				return {"kind": kind, "property": "stream"}
			return {"error": "Audio binding requires an AudioStream and an AudioStreamPlayer component"}
		"cg_video":
			if node is VideoStreamPlayer and source is VideoStream:
				node.stream = source
				return {"kind": kind, "property": "stream"}
			return {"error": "CG binding requires a VideoStream and VideoStreamPlayer. Use .ogv or install a compatible decoder plugin."}
		"motion":
			if node is Skeleton3D:
				return _bind_motion(scene, node, source, request.options)
			return {"error": "Motion binding requires a Skeleton3D target"}
	return {"error": "Unknown binding kind: " + kind}


func _bind_motion(scene: Node, skeleton: Skeleton3D, source: Resource, options: Dictionary) -> Dictionary:
	var clips := {}
	if source is Animation:
		clips["motion"] = source
	elif source is AnimationLibrary:
		for key in source.get_animation_list():
			clips[str(key)] = source.get_animation(key)
	elif source is PackedScene:
		var donor: Node = source.instantiate()
		var players := donor.find_children("*", "AnimationPlayer", true, false)
		if donor is AnimationPlayer:
			players.push_front(donor)
		if players.size() == 1:
			for key in players[0].get_animation_list():
				if key != &"RESET":
					clips[str(key)] = players[0].get_animation(key)
		donor.free()
	var clip := str(options.get("animation", ""))
	if clip.is_empty() and clips.size() == 1:
		clip = clips.keys()[0]
	if not clips.has(clip):
		return {"error": "Choose one animation with options.animation. Available: " + str(clips.keys())}
	var player_path := NodePath(str(options.get("animation_player", "")))
	var player := scene.get_node_or_null(player_path) as AnimationPlayer if not player_path.is_empty() else null
	if not player_path.is_empty() and (player == null or not scene.is_ancestor_of(player)):
		return {"error": "options.animation_player must resolve to an AnimationPlayer within the target scene"}
	if player == null:
		player = AnimationPlayer.new()
		player.name = "A3GameMotion"
		scene.add_child(player, true)
		player.owner = scene
	var animation_root := player.get_node_or_null(player.root_node)
	if animation_root == null:
		return {"error": "AnimationPlayer root_node does not resolve"}
	var animation := clips[clip].duplicate() as Animation
	var skeleton_path := str(animation_root.get_path_to(skeleton))
	var tracks := 0
	for index in range(animation.get_track_count() - 1, -1, -1):
		if animation.track_get_type(index) not in [Animation.TYPE_POSITION_3D, Animation.TYPE_ROTATION_3D, Animation.TYPE_SCALE_3D]:
			animation.remove_track(index)
			continue
		var original := animation.track_get_path(index)
		if original.get_subname_count() != 1:
			animation.remove_track(index)
			continue
		var bone := original.get_subname(0)
		if skeleton.find_bone(bone) < 0:
			return {"error": "Target skeleton has no bone named " + str(bone)}
		animation.track_set_path(index, NodePath(skeleton_path + ":" + str(bone)))
		tracks += 1
	if tracks == 0:
		return {"error": "Animation has no 3D transform tracks that target bones"}
	var library := AnimationLibrary.new()
	var library_name := "a3game_motion"
	var suffix := 2
	while player.has_animation_library(library_name):
		library_name = "a3game_motion_" + str(suffix)
		suffix += 1
	if library.add_animation("motion", animation) != OK or player.add_animation_library(library_name, library) != OK:
		return {"error": "AnimationPlayer rejected the motion library"}
	return {"kind": "motion", "player": str(scene.get_path_to(player)), "animation": library_name + "/motion", "tracks": tracks}
