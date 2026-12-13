extends RefCounted
## The game supplies its own state and applies the loaded dictionary.

const DIRECTORY := "user://a3game_saves"
const FORMAT := "a3game.save.v1"
const SLOT_CHARS := "abcdefghijklmnopqrstuvwxyz0123456789_-"

static func save(slot: String, state: Dictionary, version: int = 1) -> Dictionary:
	if not _valid_slot(slot):
		return {"ok": false, "error": "invalid_slot"}
	if version < 1 or version > 2147483647 or not _json_value(state, 0):
		return {"ok": false, "error": "invalid_state"}
	var directory := ProjectSettings.globalize_path(DIRECTORY)
	var result := DirAccess.make_dir_recursive_absolute(directory)
	if result != OK:
		return _storage_error(result)
	var destination := directory.path_join(slot + ".json")
	var token := Crypto.new().generate_random_bytes(16).hex_encode()
	var staging := destination + "." + token + ".tmp"
	var file := FileAccess.open(staging, FileAccess.WRITE)
	if file == null:
		return _storage_error(FileAccess.get_open_error())
	file.store_string(JSON.stringify({"format": FORMAT, "version": version, "state": state}, "", true, true))
	file.flush()
	result = file.get_error()
	file.close()
	if result == OK:
		result = DirAccess.rename_absolute(staging, destination)
	if result != OK:
		DirAccess.remove_absolute(staging)
		return _storage_error(result)
	return {"ok": true, "slot": slot, "version": version}

static func load(slot: String) -> Dictionary:
	if not _valid_slot(slot):
		return {"ok": false, "error": "invalid_slot"}
	var file := FileAccess.open(DIRECTORY.path_join(slot + ".json"), FileAccess.READ)
	if file == null:
		var result := FileAccess.get_open_error()
		return {"ok": false, "error": "not_found"} if result == ERR_FILE_NOT_FOUND else _storage_error(result)
	var text := file.get_as_text()
	file.close()
	var parser := JSON.new()
	if parser.parse(text) != OK:
		return {"ok": false, "error": "invalid_save"}
	var document: Variant = parser.data
	if not document is Dictionary or document.get("format") != FORMAT or not document.get("state") is Dictionary:
		return {"ok": false, "error": "invalid_save"}
	var version: Variant = document.get("version")
	if not (version is float or version is int) or version < 1 or version > 2147483647 or version != floor(version):
		return {"ok": false, "error": "invalid_save"}
	if not _json_value(document.state, 0):
		return {"ok": false, "error": "invalid_save"}
	return {"ok": true, "slot": slot, "version": int(version), "state": document.state}

static func _valid_slot(slot: String) -> bool:
	if slot.is_empty() or slot.length() > 48:
		return false
	for character in slot:
		if not SLOT_CHARS.contains(character):
			return false
	return true

static func _storage_error(code: Error) -> Dictionary:
	return {"ok": false, "error": "storage_error", "detail": error_string(code)}

static func _json_value(value: Variant, depth: int) -> bool:
	# Cap recursion, including dictionaries/arrays that contain themselves.
	if depth > 48:
		return false
	match typeof(value):
		TYPE_NIL, TYPE_BOOL, TYPE_STRING:
			return true
		TYPE_INT:
			return value >= -9007199254740991 and value <= 9007199254740991
		TYPE_FLOAT:
			return is_finite(value)
		TYPE_DICTIONARY:
			for key in value:
				if not key is String or not _json_value(value[key], depth + 1):
					return false
			return true
		TYPE_ARRAY:
			for item in value:
				if not _json_value(item, depth + 1):
					return false
			return true
	return false
