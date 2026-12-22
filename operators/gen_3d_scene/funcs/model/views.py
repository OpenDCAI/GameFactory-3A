"""Prepare single-image, video and generated views for scene models."""
from __future__ import annotations

from pathlib import Path

from PIL import Image

from common.paths import resolve_input_path
from models.gen_3d_scene.world_play_model import DEFAULT_POSE

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
VIDEO_SUFFIXES = (".mp4", ".avi", ".mov", ".webm", ".gif")


def reference_image(inp: dict, mode: str) -> Image.Image:
    image = inp.get("image")
    if isinstance(image, Image.Image):
        return image
    if not inp.get("image_path"):
        raise ValueError("Provide one reference image via image or image_path")
    with Image.open(resolve_input_path(inp["image_path"])) as source:
        return source.convert(mode)


def load_frames(inp: dict, video_model, num_frames: int, seed: int) -> tuple[list, str]:
    """
    Produce the frames the scene is reconstructed from.

    Returns `(frames, source)` where `source` records which branch ran, for
    `meta.json`.
    """
    if "frames" in inp and inp["frames"]:
        return list(inp["frames"]), "frames"

    if inp.get("frames_dir"):
        directory = resolve_input_path(inp["frames_dir"])
        paths = sorted(
            p for p in directory.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES
        )
        if not paths:
            raise ValueError(f"No images found in frames_dir {directory}")
        return [Image.open(p).convert("RGB") for p in paths], "frames_dir"

    if inp.get("video_path"):
        video = resolve_input_path(inp["video_path"])
        if video.suffix.lower() not in VIDEO_SUFFIXES:
            raise ValueError(f"Unsupported video format: {video}")
        return _sample_video(video, num_frames), "video_path"

    if inp.get("image_path") or inp.get("image"):
        image = reference_image(inp, "RGB")
        if video_model is None:
            # Single-view reconstruction. The geometry model handles one frame
            # fine; what it cannot do is invent surfaces the camera never saw,
            # so the mesh covers only what is visible in this image.
            return [image], "image"
        frames = video_model.infer(
            image,
            prompt=inp.get("prompt", ""),
            pose=inp.get("pose", DEFAULT_POSE),
            video_length=inp.get("video_length"),
            seed=seed,
        )
        return _subsample(frames, num_frames), "video_model"

    raise ValueError(
        "Input must contain one of 'frames', 'frames_dir', 'video_path', "
        "or 'image_path' / 'image'."
    )


def _sample_video(path: Path, num_frames: int) -> list:
    """Read a video and return `num_frames` evenly spaced RGB frames."""
    import cv2

    capture = cv2.VideoCapture(str(path))
    try:
        frames = []
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            frames.append(Image.fromarray(frame[:, :, ::-1]))
    finally:
        capture.release()

    if not frames:
        raise ValueError(f"Could not read any frames from {path}")
    return _subsample(frames, num_frames)


def _subsample(frames: list, num_frames: int) -> list:
    """Evenly spaced subset, always including the first and last frame."""
    if num_frames <= 0 or len(frames) <= num_frames:
        return frames
    import numpy as np

    picks = np.linspace(0, len(frames) - 1, num_frames).round().astype(int)
    return [frames[i] for i in dict.fromkeys(picks.tolist())]
