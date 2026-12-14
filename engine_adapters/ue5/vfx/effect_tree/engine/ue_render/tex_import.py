# -*- coding: utf-8 -*-
"""Import a PNG into the UE project as a texture asset under /Game/VFXGenEngine/SwapFX."""
import unreal

DST = "/Game/VFXGenEngine/SwapFX"


def import_tex(tools, path, name):
    asset_path = f"{DST}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(asset_path):
        unreal.EditorAssetLibrary.delete_asset(asset_path)
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", path)
    task.set_editor_property("destination_path", DST)
    task.set_editor_property("destination_name", name)
    task.set_editor_property("automated", True)
    task.set_editor_property("save", True)  # the render runs in a separate -game process that reads from disk
    task.set_editor_property("replace_existing", True)
    tools.import_asset_tasks([task])
    tex = unreal.EditorAssetLibrary.load_asset(asset_path)
    if isinstance(tex, unreal.Texture2D):
        tex.set_editor_property("never_stream", True)
        unreal.EditorAssetLibrary.save_asset(asset_path)
        return tex
    return None
