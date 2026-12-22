"""Generate one object with an injected image or text backend."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from common import paths


def model_inputs(model: Any, inp: dict):
    """Resolve identical inputs for preflight and actual generation."""
    image = inp.get("image")
    settings: dict[str, Any] = {
        "seed": inp.get("seed", 42),
        "decimation_target": inp.get(
            "decimation_target", getattr(model, "default_decimation_target", 1_000_000)
        ),
        "texture_size": inp.get("texture_size", getattr(model, "default_texture_size", 4096)),
    }
    if image is not None or inp.get("image_path"):
        from PIL import Image

        if not isinstance(image, Image.Image):
            if not inp.get("image_path"):
                raise ValueError("image must be a PIL.Image")
            with Image.open(paths.resolve_input_path(inp["image_path"])) as source:
                image = source.convert("RGBA")
    elif inp.get("prompt") and getattr(model, "supports_text_to_3d", False):
        settings["prompt"] = inp["prompt"]
    else:
        raise ValueError("Provide an image, image_path or a prompt for a text-to-3D backend")

    return image, settings


def generate_object(model: Any, inp: dict, output_path: Path) -> tuple[dict, dict]:
    """Return the generated artifact and the inference settings for meta.json."""
    if model is None:
        raise ValueError("Image or text generation requires a model")
    fmt = getattr(model, "output_format", None)
    if fmt:
        output_path = output_path.with_suffix("." + str(fmt).lower().lstrip("."))

    image, settings = model_inputs(model, inp)
    glb_path = model.infer_and_save(image, output_path=str(output_path), **settings)
    result = {"glb_path": str(glb_path)}
    metadata = {
        **settings,
        "prompt": inp.get("prompt"),
        "source_image": inp.get("image_path"),
        "model": type(model).__name__,
    }
    if getattr(model, "last_call_info", None):
        metadata["model_call"] = dict(model.last_call_info)

    strip = inp.get("strip_ground_plate", getattr(model, "default_strip_ground_plate", True))
    if Path(glb_path).suffix.lower() == ".glb" and strip:
        from .mesh_cleanup import strip_ground_plate

        cleanup = strip_ground_plate(glb_path)
        result["ground_plate"] = cleanup
        if cleanup.get("applied"):
            result["warnings"] = [
                f"removed an inferred floor: {cleanup['plate_count']} "
                f"sheets and {cleanup['debris_count']} loose lumps, "
                f"{cleanup['removed_fraction']:.0%} of the mesh"
            ]
        elif cleanup.get("reason") and "nothing" not in cleanup["reason"]:
            result["warnings"] = [f"left the mesh alone: {cleanup['reason']}"]
    return result, metadata
