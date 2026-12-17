"""Set up a native Mantaflow gas domain; baking is owned by the project."""
from __future__ import annotations

from tempfile import mkdtemp
from typing import Tuple

#: Voxels along the domain's longest axis. 32 is coarse and quick to bake; the
#: Blender default of 64 is already slow enough to notice on a preview box.
DEFAULT_RESOLUTION = 32

#: Frames the emitter stays open.
DEFAULT_LIFETIME_FRAMES = 120


def spawn(name: str, location: Tuple[float, float, float],
          kind: str = "smoke", domain_size: float = 4.0,
          resolution: int = DEFAULT_RESOLUTION,
          lifetime_frames: int = DEFAULT_LIFETIME_FRAMES,
          **_ignored) -> str:
    """
    Create the domain and its inflow, from the manager's `name` prefix, as
    `<name>_domain` and `<name>_flow`. Returns the domain's name.

    `kind` is `smoke` or `fire`. `domain_size` is the cube's edge in metres, and
    bounds how far the effect can rise: smoke that reaches the wall stops.
    """
    import bpy  # noqa: PLC0415

    if not bpy.app.build_options.fluid:
        raise RuntimeError("This Blender build does not include Mantaflow")
    if kind not in {"smoke", "fire"} or not 6 <= int(resolution) <= 256 or not 1 <= int(lifetime_frames):
        raise ValueError("Expected smoke/fire, resolution 6-256, and a positive lifetime")
    if domain_size <= 0.3:
        raise ValueError("Fluid domain must enclose the emitter (size greater than 0.3 m)")
    scene = bpy.context.scene
    first = scene.frame_current
    last = first + int(lifetime_frames)
    bpy.ops.mesh.primitive_cube_add(size=domain_size, location=location)
    domain = bpy.context.active_object
    domain.name = f"{name}_domain"
    domain_modifier = domain.modifiers.new(name="Fluid", type="FLUID")
    domain_modifier.fluid_type = "DOMAIN"
    gas = domain_modifier.domain_settings
    gas.domain_type = "GAS"
    gas.resolution_max = int(resolution)
    gas.cache_type = "MODULAR"
    gas.cache_directory = mkdtemp(prefix="a3game-fluid-")
    gas.cache_frame_end = last
    gas.cache_frame_start = first

    material = bpy.data.materials.new(f"{name}_volume")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    volume = nodes.new("ShaderNodeVolumePrincipled")
    volume.inputs["Density"].default_value = 2
    volume.inputs["Blackbody Intensity"].default_value = float(kind == "fire")
    material.node_tree.links.new(volume.outputs["Volume"], nodes.get("Material Output").inputs["Volume"])
    nodes.remove(nodes.get("Principled BSDF"))
    domain.data.materials.append(material)

    bpy.ops.mesh.primitive_ico_sphere_add(radius=0.15, location=location)
    flow = bpy.context.active_object
    flow.name = f"{name}_flow"
    flow_modifier = flow.modifiers.new(name="Fluid", type="FLUID")
    flow_modifier.fluid_type = "FLOW"
    flow_modifier.flow_settings.flow_type = "BOTH" if kind == "fire" else "SMOKE"
    flow_modifier.flow_settings.flow_behavior = "INFLOW"
    flow.hide_render = True

    scene.frame_end = max(scene.frame_end, last)
    return domain.name
