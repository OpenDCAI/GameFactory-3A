"""Write a resource binding to an explicit Blender object and reopen it."""

import json
import re
import sys
from pathlib import Path

import bpy


def _movie_node(target, name):
    material = target.active_material if target.type == "MESH" else None
    node = material.node_tree.nodes.get(name) if material and material.node_tree else None
    if node is None or node.type != "TEX_IMAGE":
        raise ValueError(f"No Image Texture node {name!r} in the target mesh's active material")
    return node


def _bind_media(request, target):
    source = request["source"]
    audio = request["kind"] == "audio"
    if audio:
        if target.type != "SPEAKER":
            raise ValueError("Audio binding needs a Speaker object")
        import aud

        if aud.Sound.file(source).length <= 0:
            raise ValueError("Blender decoded no audio samples")
        target.data = target.data.copy() if target.data.users > 1 else target.data
        resource = target.data.sound = bpy.data.sounds.load(source)
    else:
        node = _movie_node(target, request["node"])
        resource = bpy.data.images.load(source)
        if resource.source != "MOVIE" or resource.frame_duration <= 0 or min(resource.size) <= 0:
            raise ValueError("Blender decoded no movie frames")
        # Do not change other objects that share the material or mesh.
        if target.data.users > 1:
            target.data = target.data.copy()
        if target.active_material.users > 1:
            target.active_material = target.active_material.copy()
        node = _movie_node(target, request["node"])
        node.image = resource
        node.image_user.frame_duration = resource.frame_duration
    resource.filepath = bpy.path.relpath(source, start=str(Path(request["scene"]).parent))
    bpy.ops.wm.save_as_mainfile(filepath=request["output"], relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=request["output"], load_ui=False, use_scripts=False)
    saved = bpy.data.objects[request["object"]]
    confirmed = saved.data.sound if audio else _movie_node(saved, request["node"]).image
    if not confirmed or Path(bpy.path.abspath(confirmed.filepath)).resolve() != Path(source):
        raise ValueError("Saved Blender scene did not contain the media binding")
    return {"ok": True, "readback": True, "name": confirmed.name, "filepath": confirmed.filepath}


def bind(request: dict) -> dict:
    bpy.ops.wm.open_mainfile(filepath=request["scene"], load_ui=False, use_scripts=False)
    target = bpy.data.objects.get(request["object"])
    if target is None or target.name not in bpy.context.scene.objects:
        raise ValueError(f"Object not found in the active scene: {request['object']}")
    kind = request["kind"]
    if kind in {"audio", "cg_video"}:
        return _bind_media(request, target)
    collection = "actions" if kind == "motion" else "materials"
    with bpy.data.libraries.load(request["source"], link=False) as (available, loaded):
        names = getattr(available, collection)
        name = request["name"] or (names[0] if len(names) == 1 else "")
        if name not in names:
            raise ValueError(f"Select one of the source {collection}: {names}")
        setattr(loaded, collection, [name])
    resource = getattr(loaded, collection)[0]
    if resource is None:
        raise ValueError(f"Could not append {name}")
    if kind == "motion":
        if target.type != "ARMATURE":
            raise ValueError("Motion needs an armature object")
        curves = list(getattr(resource, "fcurves", ()))
        if not curves:
            curves = [curve for layer in resource.layers for strip in layer.strips
                      for bag in strip.channelbags for curve in bag.fcurves]
        bones = {match[1] for curve in curves
                 if (match := re.match(r'^pose\.bones\["([^"\\]+)"\]', curve.data_path))}
        if not bones or not bones.issubset(set(target.pose.bones.keys())):
            raise ValueError("Action has missing or incompatible pose bones. Retarget the action first.")
        target.animation_data_create().action = resource
    else:
        if target.type != "MESH":
            raise ValueError("PBR binding needs a mesh object")
        slot = request["slot"]
        if slot > len(target.data.materials):
            raise ValueError(f"Material slot {slot} is out of range")
        if slot == len(target.data.materials):
            target.data.materials.append(resource)
        else:
            target.data.materials[slot] = resource
    name = resource.name
    bpy.ops.wm.save_as_mainfile(filepath=request["output"])
    bpy.ops.wm.open_mainfile(filepath=request["output"], load_ui=False, use_scripts=False)
    saved = bpy.data.objects[request["object"]]
    confirmed = saved.animation_data.action if kind == "motion" else saved.data.materials[request["slot"]]
    if confirmed is None or confirmed.name != name:
        raise ValueError("Saved Blender scene did not contain the binding")
    return {"ok": True, "readback": True, "name": name}


if __name__ == "__main__":
    request, report = [Path(path) for path in sys.argv[sys.argv.index("--") + 1:]]
    try:
        result = bind(json.loads(request.read_text(encoding="utf-8")))
    except Exception as exc:
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    report.write_text(json.dumps(result), encoding="utf-8")
