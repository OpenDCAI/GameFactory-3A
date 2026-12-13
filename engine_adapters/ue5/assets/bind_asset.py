"""Editor-side mesh, animation and scene component bindings."""

import json
import os
import pathlib
import traceback

result = {"ok": False, "not_implemented": False, "kind": "", "changed": 0, "confirmed": 0}

try:
    import unreal

    kind = os.environ.get("A3GAME_UE_KIND", "")
    resource = os.environ.get("A3GAME_UE_RESOURCE", "")
    target = os.environ.get("A3GAME_UE_TARGET", "")

    result["kind"] = kind
    if kind in {"audio", "cg_video"}:
        level, _, component_target = target.partition("::")
        label, _, component_name = component_target.partition("/")
        if not level.startswith("/Game/") or not label:
            raise ValueError("Media target must be /Game/Maps/Map::ActorLabel[/ComponentName]")
        component_type = unreal.AudioComponent if kind == "audio" else getattr(unreal, "MediaPlateComponent", None)
        if component_type is None:
            raise ValueError("Enable the Media Plate plugin to bind a CG video")
        asset = unreal.load_asset(resource)
        expected = unreal.SoundBase if kind == "audio" else unreal.MediaSource
        if not isinstance(asset, expected):
            raise ValueError(f"Expected {expected.__name__} resource: {resource}")

        def find_component():
            actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
            matches = [component for actor in actors if actor.get_actor_label() == label
                       for component in actor.get_components_by_class(component_type)
                       if not component_name or component.get_name() == component_name]
            if len(matches) != 1:
                raise ValueError(f"Expected one matching component at {target}, found {len(matches)}")
            return matches[0]

        levels = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
        if not levels.load_level(level):
            raise ValueError(f"Could not load level {level}")
        component = find_component()
        if kind == "audio":
            component.set_editor_property("sound", asset)
        else:
            playlist = unreal.new_object(unreal.MediaPlaylist, outer=component)
            playlist.add(asset)
            component.set_editor_property("media_playlist", playlist)
        component.set_editor_property("auto_activate" if kind == "audio" else "auto_play", False)
        if not levels.save_current_level():
            raise ValueError(f"Could not save level {level}")
        unreal.EditorLoadingAndSavingUtils.load_map(level)
        component = find_component()
        saved = (component.get_editor_property("sound") if kind == "audio"
                 else component.get_editor_property("media_playlist").get(0))
        if saved != asset:
            raise ValueError("Saved UE5 level did not contain the media binding")
        result.update(ok=True, changed=1, confirmed=1)
    elif kind == "motion":
        sequence = unreal.load_asset(resource)
        skeleton = unreal.load_asset(target)
        if isinstance(skeleton, unreal.SkeletalMesh):
            skeleton = skeleton.get_editor_property("skeleton")
        if not isinstance(sequence, unreal.AnimSequence) or not isinstance(skeleton, unreal.Skeleton):
            raise ValueError("motion binding requires an AnimSequence resource and Skeleton or SkeletalMesh target")
        current = sequence.get_editor_property("skeleton")
        if current != skeleton:
            raise ValueError("Animation has a different Skeleton. Reimport the FBX with options.skeleton or retarget in UE5")
        # FBX import already wrote the skeleton. Verify that Unreal loads it
        # back; changing skeleton on a foreign rig is not animation retargeting.
        result.update(ok=True, changed=0, confirmed=1, skeleton=skeleton.get_path_name())
    elif kind not in {"pbr_material", "pbr", ""}:
        result["not_implemented"] = True
        result["error"] = (
            f"UE5 {kind} binding is unsupported. Use pbr_material, motion, audio or cg_video."
        )
    elif not resource:
        result["error"] = "resource_id is required"
    else:
        mesh = unreal.load_asset(target)
        source = unreal.load_asset(resource)
        if mesh is None:
            result["error"] = f"target asset not found: {target}"
        elif source is None:
            result["error"] = f"resource not found: {resource}"
        else:
            # Build a MaterialInstanceConstant over the source material.
            # Asset names come from the object's own name, not string surgery on
            # its path, so the instance path UE reports is the one we compare.
            if isinstance(source, unreal.MaterialInstanceConstant):
                instance = source
            else:
                package = resource.rsplit("/", 1)[0]
                name = "MI_" + str(source.get_name())
                factory = unreal.MaterialInstanceConstantFactoryNew()
                instance = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
                    name, package, unreal.MaterialInstanceConstant, factory,
                )
                if instance is None:
                    raise RuntimeError("could not create a MaterialInstanceConstant")
                unreal.MaterialEditingLibrary.set_material_instance_parent(instance, source)
                unreal.EditorAssetLibrary.save_loaded_asset(instance, only_if_is_dirty=False)
            instance_path = instance.get_path_name()

            sections = mesh.get_num_sections(0)
            if sections <= 0:
                result["error"] = f"target has no material slot: {target}"
            else:
                for index in range(sections):
                    mesh.set_material(index, instance)
                    result["changed"] += 1
                unreal.EditorAssetLibrary.save_loaded_asset(mesh, only_if_is_dirty=False)

                # Read back from a freshly loaded copy, comparing the slot's own
                # package path with the instance we just wrote.
                reloaded = unreal.load_asset(target)
                for index in range(reloaded.get_num_sections(0)):
                    assigned = unreal.StaticMesh.get_material(reloaded, index)
                    if assigned is not None and assigned.get_path_name() == instance_path:
                        result["confirmed"] += 1
                result["ok"] = result["confirmed"] == result["changed"] > 0
                if not result["ok"]:
                    result["error"] = "readback did not confirm the assigned material"
            result["instance_path"] = instance_path
            result["ok"] = result["confirmed"] > 0 and result["confirmed"] == result["changed"]
            if not result["ok"]:
                result["error"] = "readback did not confirm the assigned material"

except Exception as exc:  # noqa: BLE001 - reported, never raised
    result["error"] = f"{type(exc).__name__}: {exc}"
    result["traceback"] = traceback.format_exc()[-1500:]

try:
    pathlib.Path(os.environ["A3GAME_UE_REPORT"]).write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
except Exception:
    pass
