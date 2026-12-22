"""Run an injected image-to-GLB or multi-view reconstruction model."""
from __future__ import annotations

from pathlib import Path

from .views import DEFAULT_POSE, load_frames, reference_image


def generate_scene(
    model, task: dict, target: Path, points_target: Path, *,
    direct_glb: bool, video_model=None, sky_model=None, save_frames: bool = True,
) -> tuple[dict, dict]:
    """Hi3D returns the final GLB. WorldMirror returns point maps for meshing."""
    seed = task.get("seed", 42)
    meta = {"model": type(model).__name__, "seed": seed}
    if direct_glb:
        image = reference_image(task, "RGBA")
        glb = model.infer_and_save(image, output_path=str(target), seed=seed)
        info = getattr(model, "last_call_info", None) or {}
        meta.update(model_call=dict(info), source_image=task.get("image_path"))
        return {"glb_path": str(glb), "num_faces": info.get("triangles")}, meta

    from ..pointcloud_to_mesh.build_scene_mesh import mesh_prediction

    frames, source = load_frames(task, video_model, task.get("num_frames", 8), seed)
    prediction = model.infer(frames, seed=seed)
    if (sky_model is not None and task.get("remove_sky", True)
            and task.get("sky_masks") is None and not task.get("sky_mask_dir")):
        mask = _predict_sky_masks(sky_model, frames, prediction["depth"].shape, task)
        task = {**task, "sky_masks": mask}

    result, options = mesh_prediction(prediction, task, target, points_target)
    if save_frames and task.get("save_frames", True):
        directory = target.parent / "frames"
        directory.mkdir(parents=True, exist_ok=True)
        for index, frame in enumerate(frames):
            frame.save(directory / f"frame_{index:04d}.png")
        result["frames_dir"] = str(directory)
    meta.update(
        frame_source=source, prompt=task.get("prompt"), pose=task.get("pose", DEFAULT_POSE),
        video_model=type(video_model).__name__ if video_model else None,
        sky_model=type(sky_model).__name__ if sky_model else None,
    )
    return result, {**meta, **options}


def _predict_sky_masks(model, frames, shape, task):
    """Keep pixels whose sky probability is below the requested threshold."""
    import numpy as np
    from PIL import Image

    _, height, width = shape
    predicted = [
        np.asarray(Image.fromarray(model.predict(frame)).resize((width, height), Image.BILINEAR))
        for frame in frames
    ]
    return np.stack(predicted) < task.get("sky_threshold", 0.5)
