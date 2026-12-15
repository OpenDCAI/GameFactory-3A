"""
engine_adapters/blender/game

The Blender adapter's gameplay modules simulate a match at a fixed timestep,
bake it onto keyframes and render it. `../runtime.py` manages the Blender
process for interactive and headless sessions.

    kernel       fixed-timestep loop, actors, event log, the `Game` base class
    prims        shared unit meshes; spawning, aiming, stretching, ribbons
    materials    cached Principled and emissive materials, plus a palette
    assets       resolving an asset reference to a file, and importing it once
    figures      posing a humanoid model from the numbers the rules compute
    clips        playing authored glTF actions (walk, punch, death) on a rig
    camera_rigs  first-person, chase and side-on cameras
    hud          screen-space bars, pips, labels and vignettes as camera-parented geometry
    recorder     keyframe baking, Cycles setup, MP4 and thumbnail export
    controls     the input surface a player drives, and how keys map onto it
    interactive  the same rules stepped live in a window, from a keyboard

A generated mechanic can therefore be watched or played, and the two are not
separate implementations: `interactive` steps the same `tick()` at the same fixed
timestep, and a played session records its input so `Game.run(source=...)` can
re-render it offline and get the same run back.

A generated game subclasses `kernel.Game`. Run modules that import `bpy`
inside Blender or a Python environment with the `bpy` wheel. See
`../../../agent_skills/engine_context/blender_api.md` for the client API.
"""
from __future__ import annotations

__all__ = ["kernel", "prims", "materials", "assets", "figures", "clips", "hud",
           "camera_rigs", "recorder", "controls", "interactive"]
