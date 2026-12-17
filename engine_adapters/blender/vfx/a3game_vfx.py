"""Instance an authored mesh effect, live or on a baked recording timeline."""

import bpy

_START = "a3game_vfx_start_frame"
_LIVE = "a3game_vfx_live"


def _visibility(effect, frame, visible):
    for name in ("hide_render", "hide_viewport"):
        setattr(effect, name, not visible)
        effect.keyframe_insert(data_path=name, frame=frame)


def spawn(template, *, position=None, parent=None, frame=None, duration_frames=None):
    """Link a mesh instance. Position is local to parent, or world without one."""
    if not isinstance(template, bpy.types.Object) or template.type != "MESH":
        raise TypeError("VFX template must be a Blender mesh object")
    if frame is not None and (type(frame) is not int or frame < 1):
        raise ValueError("VFX start frame must be a positive integer")
    if duration_frames is not None and (frame is None or type(duration_frames) is not int or duration_frames < 1):
        raise ValueError("VFX duration needs a start frame and a positive integer frame count")

    effect = bpy.data.objects.new(f"{template.name}_VFX", template.data)
    bpy.context.scene.collection.objects.link(effect)
    effect.parent = parent
    effect.matrix_basis = template.matrix_basis.copy()
    if position is not None:
        effect.location = position
    if frame is None:
        effect[_LIVE] = True
    else:
        effect[_START] = frame
        _visibility(effect, frame - 1, False)
        if duration_frames is not None:
            _visibility(effect, frame + duration_frames, False)
        _visibility(effect, frame, True)
    return effect


def stop(effect, *, frame=None):
    """Remove a live instance, or hide it from a frame without losing earlier evidence."""
    if _START in effect:
        if type(frame) is not int or frame < effect[_START]:
            raise ValueError("Stopping a recorded VFX needs a frame at or after its start")
        _visibility(effect, frame, False)
    elif effect.get(_LIVE) and frame is None:
        bpy.data.objects.remove(effect, do_unlink=True)
    else:
        raise ValueError("Expected a live VFX instance without a stop frame")
