"""Native bpy starter copied verbatim to a project's game.py."""

import bpy


def build():
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    bpy.ops.object.camera_add(location=(5, -7, 4))
    camera = bpy.context.object
    camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.camera = camera
    bpy.ops.object.light_add(type="AREA", location=(2, -4, 6))
    bpy.context.object.data.energy = 1200
    bpy.context.object.data.size = 5
    return {"cube": cube, "hits": 0}


def tick(state, keys):
    if "SPACE" in keys:
        state["hits"] += 1
        state["cube"].rotation_euler.z += 0.1


def get_test_state(state):
    return {"hits": state["hits"]}


def apply_test_state(state, requested):
    if type(requested.get("hits")) is int and set(requested) == {"hits"}:
        state["hits"] = requested["hits"]
        return {"applied": True, "state": get_test_state(state)}
    return {"applied": False, "state": {}}


class NativeGame(bpy.types.Operator):
    bl_idname = "wm.native_game"
    bl_label = "Native Game"

    def invoke(self, context, event):
        self.state = build()
        self.keys = set()
        manager = context.window_manager
        self.timer = manager.event_timer_add(1 / 20, window=context.window)
        manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "ESC":
            context.window_manager.event_timer_remove(self.timer)
            return {"FINISHED"}
        if event.type == "TIMER" and event.timer == self.timer:
            tick(self.state, self.keys)
        elif event.type == "SPACE":
            if event.value == "PRESS":
                self.keys.add(event.type)
            elif event.value == "RELEASE":
                self.keys.discard(event.type)
        return {"PASS_THROUGH"} if event.type not in {"TIMER", "SPACE"} else {"RUNNING_MODAL"}


if __name__ == "__main__":
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    if bpy.app.background:
        build()
    else:
        bpy.utils.register_class(NativeGame)
        bpy.ops.wm.native_game("INVOKE_DEFAULT")
