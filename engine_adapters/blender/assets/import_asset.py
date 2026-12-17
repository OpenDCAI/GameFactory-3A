"""Read staged model, motion or image data with bpy and save a reusable blend."""

import json
import sys
from pathlib import Path

import bpy


def import_objects(source: Path) -> list:
    extension = source.suffix.lower()
    if extension == ".blend":
        with bpy.data.libraries.load(str(source), link=False) as (library, imported):
            imported.objects = library.objects
        return [item for item in imported.objects if item is not None]
    operators = {".glb": bpy.ops.import_scene.gltf, ".gltf": bpy.ops.import_scene.gltf,
                 ".fbx": bpy.ops.import_scene.fbx, ".obj": bpy.ops.wm.obj_import,
                 ".ply": bpy.ops.wm.ply_import, ".bvh": bpy.ops.import_anim.bvh}
    if extension not in operators:
        raise ValueError(f"No Blender object importer for {extension!r}")
    before = set(bpy.data.objects.keys())
    status = operators[extension](filepath=str(source))
    if "FINISHED" not in status:
        raise ValueError(f"Blender {extension} import did not finish: {status}")
    return [item for item in bpy.data.objects if item.name not in before]


def import_resource(source: Path, destination: Path, kind: str) -> dict:
    if kind == "audio":
        import aud

        sound = aud.Sound.file(str(source))
        rate, channels = sound.specs
        if sound.length <= 0 or rate <= 0 or channels <= 0:
            raise ValueError("Blender decoded no audio samples")
        return {"ok": True, "duration_seconds": sound.length / rate, "channels": channels}
    if kind == "cg_video":
        movie = bpy.data.images.load(str(source))
        if movie.source != "MOVIE" or movie.frame_duration <= 0 or min(movie.size) <= 0:
            raise ValueError("Blender decoded no movie frames")
        return {"ok": True, "frames": movie.frame_duration, "size": list(movie.size)}
    bpy.ops.wm.read_factory_settings(use_empty=True)
    extension = source.suffix.lower()
    if extension == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    elif kind in {"material", "texture"}:
        image = bpy.data.images.load(str(source), check_existing=True)
        image.pack()
        image.use_fake_user = True
    else:
        import_objects(source)
    for action in bpy.data.actions:
        action.use_fake_user = True
    if kind == "motion" and not bpy.data.actions:
        raise ValueError("Blender read no animation actions from the source")
    if kind in {"model", "avatar", "prop", "static_mesh"} and not bpy.data.meshes:
        raise ValueError("Blender read no mesh from the source")
    if destination.suffix == ".xyz" and kind == "point_cloud":
        count = 0
        with destination.open("x", encoding="utf-8") as stream:
            stream.write("X Y Z\n")
            for item in bpy.data.objects:
                if item.type != "MESH":
                    continue
                for vertex in item.data.vertices:
                    x, y, z = item.matrix_world @ vertex.co
                    stream.write(f"{x:.9g} {y:.9g} {z:.9g}\n")
                    count += 1
        if not count:
            raise ValueError("PLY contains no points")
        return {"ok": True, "native_path": str(destination), "point_count": count}
    if destination.suffix == ".glb":
        if not any(mesh.polygons for mesh in bpy.data.meshes):
            raise ValueError("PLY has no mesh faces. Use point_cloud or gaussian_splat for point data.")
        bpy.ops.export_scene.gltf(filepath=str(destination), export_format="GLB")
        return {"ok": destination.is_file(), "native_path": str(destination)}
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(destination))
    bpy.ops.wm.open_mainfile(filepath=str(destination), load_ui=False, use_scripts=False)
    return {"ok": True, "native_path": str(destination), "mesh_count": len(bpy.data.meshes),
            "objects": [item.name for item in bpy.data.objects],
            "actions": [item.name for item in bpy.data.actions],
            "images": [item.name for item in bpy.data.images]}


if __name__ == "__main__":
    original, output, asset_type, report_path = sys.argv[sys.argv.index("--") + 1:]
    try:
        result = import_resource(Path(original), Path(output), asset_type)
    except Exception as exc:
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    Path(report_path).write_text(json.dumps(result), encoding="utf-8")
