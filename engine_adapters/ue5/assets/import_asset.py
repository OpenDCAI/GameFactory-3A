"""Editor-side UE5 asset import, run by ``UnrealEditor -ExecutePythonScript``.

Reads the source/destination/report paths from the environment so one script
serves every import, runs a real ``AssetImportTask`` and reads the result back
out of the asset registry.

Reporting contract: the JSON written to ``A3GAME_UE_REPORT`` says whether an
asset actually exists. A failed or empty import must never look like success.
"""

import json
import os
import pathlib
import traceback

result = {"ok": False, "imported_paths": [], "asset_path": None, "asset_class": None}

def import_point_cloud(unreal, source, destination):
    if not hasattr(unreal, "LidarPointCloudFactory"):
        raise ValueError("Enable the LiDAR Point Cloud plugin in this project before importing a point cloud")
    name = pathlib.Path(source).stem
    asset_path = f"{destination}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(asset_path):
        raise ValueError(f"Point cloud asset already exists: {asset_path}")
    asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        name, destination, unreal.LidarPointCloud, unreal.LidarPointCloudFactory())
    if asset is None:
        raise ValueError(f"Could not create LiDAR Point Cloud at {asset_path}")
    try:
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        asset.set_source_path(source)
        asset.reimport(world, False, unreal.LatentActionInfo())
        if asset.get_num_points() == 0:
            raise ValueError(f"LiDAR Point Cloud read no points from {source}")
        if not unreal.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False):
            raise ValueError(f"Could not save LiDAR Point Cloud at {asset_path}")
    except Exception:
        unreal.EditorAssetLibrary.delete_loaded_asset(asset)
        raise
    path = asset.get_path_name()
    loaded = unreal.load_asset(path)
    if not isinstance(loaded, unreal.LidarPointCloud) or loaded.get_num_points() == 0:
        raise ValueError(f"Could not read back LiDAR Point Cloud at {path}")
    return {"ok": True, "asset_path": path, "asset_class": "LidarPointCloud",
            "point_count": loaded.get_num_points(), "imported_paths": [path]}


try:
    import unreal

    source = os.environ["A3GAME_UE_SOURCE"]
    destination = os.environ["A3GAME_UE_DEST"]
    report_path = pathlib.Path(os.environ["A3GAME_UE_REPORT"])
    kind = os.environ.get("A3GAME_UE_KIND", "model")
    config = json.loads(os.environ.get("A3GAME_UE_OPTIONS", "{}"))

    if kind == "point_cloud":
        result = import_point_cloud(unreal, source, destination)
    else:
        task = unreal.AssetImportTask()
        task.set_editor_property("filename", source)
        task.set_editor_property("destination_path", destination)
        task.set_editor_property("automated", True)
        task.set_editor_property("replace_existing", True)
        task.set_editor_property("save", kind != "gaussian_splat")
        if kind == "motion" or kind == "avatar" and pathlib.Path(source).suffix.lower() == ".fbx":
            options = unreal.FbxImportUI()
            importing_motion = kind == "motion"
            options.set_editor_property("automated_import_should_detect_type", False)
            import_type = unreal.FBXImportType.FBXIT_ANIMATION if importing_motion else unreal.FBXImportType.FBXIT_SKELETAL_MESH
            options.set_editor_property("mesh_type_to_import", import_type)
            options.set_editor_property("original_import_type", import_type)
            options.set_editor_property("import_mesh", not importing_motion)
            options.set_editor_property("import_as_skeletal", not importing_motion)
            options.set_editor_property("import_animations", importing_motion)
            if importing_motion:
                skeleton_path = config.get("skeleton", "")
                skeleton = unreal.load_asset(skeleton_path) if skeleton_path else None
                if not isinstance(skeleton, unreal.Skeleton):
                    raise ValueError("motion import needs options.skeleton with an existing /Game/ Skeleton asset")
                options.set_editor_property("skeleton", skeleton)
            task.set_editor_property("options", options)

        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
        paths = [str(item) for item in (task.get_editor_property("imported_object_paths") or [])]
        result["imported_paths"] = paths
        if kind == "gaussian_splat":
            buffer = next((asset for path in paths if (asset := unreal.load_asset(path)) is not None
                           and asset.get_class().get_name() == "GSRuntimeBuffer"), None)
            if buffer is None:
                raise ValueError("No GSRuntimeBuffer was imported. Enable a compatible XV3dGS plugin in the project.")
            buffer_path = buffer.get_path_name().split(".", 1)[0]
            actor_path = buffer_path + "_actor"
            unreal.AssetRegistryHelpers.get_asset_registry().scan_paths_synchronous([destination], True)
            actor_class = unreal.EditorAssetLibrary.load_blueprint_class(actor_path)
            if actor_class is None:
                raise ValueError("XV3dGS did not create the companion actor Blueprint")
            actor = unreal.get_default_object(actor_class)
            if str(actor.get_editor_property("buffer_package_path")) != buffer_path:
                actor.set_editor_property("buffer_package_path", buffer_path)
            if not all(unreal.EditorAssetLibrary.save_asset(path, only_if_is_dirty=False) for path in (buffer_path, actor_path)):
                raise ValueError("XV3dGS could not save the buffer and actor Blueprint")
            result["buffer_path"] = buffer_path
            result["imported_paths"] = paths + [actor_path]

        # A mesh is the interesting product; pick it over the material and texture
        # that a textured glTF also produces.
        preferred = (actor_path, "Blueprint") if kind == "gaussian_splat" else None
        for path in paths if preferred is None else ():
            asset = unreal.load_asset(path)
            if asset is None:
                continue
            klass = asset.get_class().get_name()
            allowed = {"font": {"Font", "FontFace"}, "audio": {"SoundWave"}, "cg_video": {"FileMediaSource"}}
            if kind in allowed and klass not in allowed[kind]:
                continue
            if kind == "motion" and isinstance(asset, unreal.AnimSequence):
                preferred = (path, klass)
                result["skeleton"] = asset.get_editor_property("skeleton").get_path_name()
                break
            if kind == "motion" or (kind == "avatar" and pathlib.Path(source).suffix.lower() == ".fbx"
                                    and klass != "SkeletalMesh"):
                continue
            if klass in {"StaticMesh", "SkeletalMesh"}:
                preferred = (path, klass)
                if klass == "SkeletalMesh":
                    skeleton = asset.get_editor_property("skeleton")
                    if skeleton:
                        skeleton_path = skeleton.get_path_name()
                        # AssetImportTask can save the mesh without saving its new Skeleton.
                        if not unreal.EditorAssetLibrary.save_loaded_asset(skeleton, only_if_is_dirty=False):
                            raise ValueError(f"Could not save the imported Skeleton: {skeleton_path}")
                        result["skeleton"] = skeleton_path
                        if skeleton_path not in result["imported_paths"]:
                            result["imported_paths"].append(skeleton_path)
                    elif kind == "avatar" and pathlib.Path(source).suffix.lower() == ".fbx":
                        raise ValueError("FBX avatar did not produce a Skeleton")
                break
            if preferred is None:
                preferred = (path, klass)

        if preferred is not None:
            result["asset_path"], result["asset_class"] = preferred
            result["ok"] = True
        else:
            result["error"] = "no importable asset was produced"

except Exception as exc:  # noqa: BLE001 - reported, never raised
    result["error"] = f"{type(exc).__name__}: {exc}"
    result["traceback"] = traceback.format_exc()[-1500:]

try:
    pathlib.Path(os.environ["A3GAME_UE_REPORT"]).write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
except Exception:
    pass
