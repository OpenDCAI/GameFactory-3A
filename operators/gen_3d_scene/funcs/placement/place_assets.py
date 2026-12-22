"""Place existing assets in a scene or replace props without changing their pose."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable, Sequence

from common.paths import resolve_input_path
from ..code.terrain_code_edit import Prop, Scene

#: Material name -> asset id in `scene_assets.SCENE_ASSETS`. Read by
#: `stage_scene_textures` to fetch the files a finished scene needs.
MATERIAL_TEXTURES: dict[str, str] = {
    "ground": "tex_grass_ground",
    "wall": "tex_brick_wall",
    "block": "tex_grain_noise",
    "water": "tex_water_normals",
}


def place_assets(scene: Scene, placements: Iterable[dict]) -> Scene:
    """Add props to a copy of the layout. Each source names a local GLB."""
    props = list(scene.props)
    for record in placements:
        prop = Prop(**record)
        if prop.source:
            prop.source = str(resolve_input_path(prop.source))
        props.append(prop)
    return replace(scene, props=props)


def swap_mesh(
    scene: Scene, prop_id: str, source: str | Path, height: float | None = None
) -> Scene:
    """Replace one greybox prop with an existing mesh, keeping its placement.

    The position is what the greybox already validated, so the mesh drops into
    the spot the block occupied.

    `height` is how tall the mesh should end up. Without it the prop's declared
    box is used, and because a mesh is fitted by a single factor that means its
    *largest* dimension — swapping a figure into a wide flat dais would scale
    the figure to the dais's width. State the height whenever the mesh is not
    the same shape as the block it replaces.
    """
    if not any(prop.id == prop_id for prop in scene.props):
        raise KeyError(f"no prop {prop_id!r} in scene {scene.name!r}")

    source = resolve_input_path(source)
    size = None
    if height is not None:
        from models.common.glb_writer import mesh_unit_extent

        extent = mesh_unit_extent(str(source))[1]
        if extent <= 0:
            raise ValueError(f"{source} has no height to scale")
        scale = float(height) / extent
        size = (scale, scale, scale)

    return replace(
        scene,
        props=[
            replace(prop, source=str(source), **({"size": size} if size else {}))
            if prop.id == prop_id
            else prop
            for prop in scene.props
        ],
    )


def swap_material(scene: Scene, material: str, colour: Sequence[float],
                  roughness: float = 0.8, metallic: float = 0.0) -> Scene:
    """Recolour one material across the whole scene."""
    colours = list(colour)
    if len(colours) == 3:
        colours.append(1.0)
    materials = dict(scene.materials)
    materials[material] = {
        "baseColor": [float(v) for v in colours],
        "roughness": float(roughness),
        "metallic": float(metallic),
    }
    return replace(scene, materials=materials)


def texture_ids(scene: Scene) -> list[str]:
    """Catalogue asset ids covering the materials this scene uses."""
    used = {scene.terrain.material} | {prop.material for prop in scene.props}
    return sorted({MATERIAL_TEXTURES[name] for name in used if name in MATERIAL_TEXTURES})


def stage_scene_textures(
    project_dir: str | Path, scene: Scene, cache_dir: str | Path | None = None
) -> list[dict[str, Any]]:
    """Copy this scene's ground and wall textures into a game project.

    Returns one record per staged file, as `scene_assets.stage` does.
    """
    from . import scene_assets

    return [
        scene_assets.stage(Path(project_dir), asset_id,
                           cache_dir=Path(cache_dir) if cache_dir else None)
        for asset_id in texture_ids(scene)
    ]
