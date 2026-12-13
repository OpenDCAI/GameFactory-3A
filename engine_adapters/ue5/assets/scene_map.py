"""Unreal editor entry point for the validated static scene layout."""

import json
import os
from pathlib import Path

import unreal


def create_map(request, path):
    levels = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    assets = {key: unreal.load_asset(value) for key, value in request["assets"].items()}
    if not all(isinstance(mesh, unreal.StaticMesh) for mesh in assets.values()):
        raise ValueError("Scene layout has an unreadable StaticMesh reference")
    if unreal.EditorAssetLibrary.does_asset_exist(path) or not levels.new_level(path):
        raise ValueError(f"Could not create a new map: {path}")

    def spawn(label, target, transform, collision=None):
        location = unreal.Vector(*transform["location"])
        pitch, yaw, roll = transform["rotation"]
        rotation = unreal.Rotator(roll=roll, pitch=pitch, yaw=yaw)
        mesh = isinstance(target, unreal.StaticMesh)
        create = actors.spawn_actor_from_object if mesh else actors.spawn_actor_from_class
        actor = create(target, location, rotation)
        if actor is None:
            raise ValueError(f"Could not place {label}")
        actor.set_actor_label(label)
        actor.set_actor_scale3d(unreal.Vector(*transform["scale"]))
        if mesh:
            component = actor.static_mesh_component
            component.set_collision_profile_name("BlockAll" if collision else "NoCollision")
            if component.static_mesh != target:
                raise ValueError(f"Placed mesh did not match its source: {label}")
        return actor

    def transform(location=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1)):
        return {"location": location, "rotation": rotation, "scale": scale}

    placed = []
    for entity in request["entities"]:
        target = assets[entity["asset_ref"]]
        spawn(entity["id"], target, entity["transform"], entity["collision"])
        placed.append({"id": entity["id"], "resource_id": target.get_path_name(),
                       "collision_profile": "BlockAll" if entity["collision"] else "NoCollision"})
    if request["spawn"]:
        spawn("A3Game_PlayerStart", unreal.PlayerStart, request["spawn"])
    if request["ground"]:
        ground = unreal.load_asset("/Engine/BasicShapes/Cube.Cube")
        if ground is None:
            raise ValueError("Unreal's default ground mesh is unavailable")
        spawn("A3Game_Ground", ground, transform((0, 0, -10), scale=(20, 20, .2)), True)
    if request["lighting"]:
        spawn("A3Game_Sun", unreal.DirectionalLight, transform(rotation=(-45, 35, 0)))
        sky = spawn("A3Game_Sky", unreal.SkyLight, transform())
        sky.light_component.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
    if not levels.save_current_level():
        raise ValueError(f"Could not save map: {path}")
    return {"ok": True, "asset_class": "World", "entities": placed}


try:
    request = json.loads(Path(os.environ["A3GAME_UE_SOURCE"]).read_text(encoding="utf-8"))
    result = create_map(request, os.environ["A3GAME_UE_DEST"])
except Exception as exc:
    result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
Path(os.environ["A3GAME_UE_REPORT"]).write_text(json.dumps(result), encoding="utf-8")
