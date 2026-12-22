"""Build a GLB from a layout, an image-to-GLB model, or multi-view point maps.

An injected Hi3D model writes the final GLB directly. WorldMirror reconstructs
geometry from supplied or WorldPlay-generated frames. A template, placements
or a precomputed prediction needs no model.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from common import paths

#: Registered task kind for this operator (see common/paths.py).
TASK_KIND = "3d_scene"

#: Artifact names used by the per-game layout.
GLB_FILENAME = "scene.glb"
POINTS_FILENAME = "scene_points.ply"


class Gen3DSceneOperator:
    """Use an injected geometry or direct GLB model, or omit it for local tasks.

    video_model synthesizes additional views and sky_model masks the sky.
    direct_glb overrides detection of models with infer_and_save, including Hi3D.
    Set output_dir for flat files or omit it to group artifacts by game and run.
    """

    def __init__(
        self,
        model: Any = None,
        video_model: Any = None,
        sky_model: Any = None,
        output_dir: str | None = None,
        run_id: str = "default",
        default_game_id: str | None = None,
        direct_glb: bool | None = None,
    ):
        self.model = model
        self.video_model = video_model
        self.sky_model = sky_model
        self.run_id = run_id
        self.default_game_id = default_game_id
        self.direct_glb = (
            callable(getattr(model, "infer_and_save", None)) if direct_glb is None else direct_glb
        )
        self.output_dir = Path(output_dir) if output_dir else None
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_out_paths(self, inp: dict, task_id: str) -> tuple[str, Path, Path, Path]:
        """Return `(game_id, task_dir, glb_path, points_path)` for either mode."""
        if self.output_dir is not None:
            game_id = str(inp.get("game_id") or inp.get("game") or "")
            return (
                game_id,
                self.output_dir,
                self.output_dir / f"{task_id}.glb",
                self.output_dir / f"{task_id}_points.ply",
            )

        game_id = paths.infer_game_id(inp, fallback=self.default_game_id)
        task_dir = paths.task_output_dir(game_id, TASK_KIND, task_id, run_id=self.run_id)
        return game_id, task_dir, task_dir / GLB_FILENAME, task_dir / POINTS_FILENAME

    def run(self, inp: dict) -> dict:
        """Build a layout, mesh existing point maps or run an injected model.

        A template and placements can be combined. Without a template, props
        stand on flat ground. A prediction is a WorldMirror output dictionary.
        """
        task_id = inp.get("task_id", f"task_{int(time.time())}")
        layout = inp.get("template") is not None or inp.get("placements") is not None
        prediction = inp.get("prediction")
        view_keys = ("frames", "frames_dir", "video_path", "image_path", "image")
        view_count = sum(inp.get(key) is not None for key in view_keys)
        if layout + (prediction is not None) + view_count != 1:
            raise ValueError("Provide a layout, a prediction or one source of views")

        game_id, task_dir, target, points_target = self._resolve_out_paths(inp, task_id)
        started = time.perf_counter()
        if layout:
            from models.common.glb_utils import glb_triangle_count
            from .funcs.code.terrain_code_edit import build_layout, check_scene, write_scene

            scene = build_layout(inp)
            if inp.get("placements"):
                from .funcs.placement.place_assets import place_assets

                scene = place_assets(scene, inp["placements"])
            problems = check_scene(scene)
            if problems:
                raise ValueError("Invalid layout: " + ", ".join(problems))
            write_scene(scene, target)
            result = {"num_faces": glb_triangle_count(target.read_bytes())}
            fields = ("template", "placements", "ground_args", "foreground_args", "seed")
            meta = {key: inp[key] for key in fields if key in inp}
        elif prediction is not None:
            from .funcs.pointcloud_to_mesh.build_scene_mesh import mesh_prediction

            result, meta = mesh_prediction(prediction, inp, target, points_target)
            meta["frame_source"] = "prediction"
        else:
            if self.model is None:
                raise ValueError("Generation from views requires a scene model")
            from .funcs.model.generate_scene import generate_scene

            result, meta = generate_scene(
                self.model, inp, target, points_target,
                direct_glb=self.direct_glb, video_model=self.video_model,
                sky_model=self.sky_model, save_frames=self.output_dir is None,
            )

        result = {
            "task_id": task_id, "game_id": game_id, "task_kind": TASK_KIND,
            "output_dir": str(task_dir), "glb_path": str(target),
            "points_path": None, "frames_dir": None, "num_frames": 0,
            "num_vertices": None, "num_faces": None, **result,
            "elapsed_sec": round(time.perf_counter() - started, 2),
        }
        if self.output_dir is None:
            paths.write_task_meta(task_dir, {**result, "run_id": self.run_id, **meta})
        return result

    def run_batch(self, inputs: list[dict]) -> list[dict]:
        """Run a list of input dicts sequentially and return results."""
        return [self.run(inp) for inp in inputs]

    def eval(self, result: dict, task: dict) -> dict:
        """Score an already-generated scene. Reads artifacts only."""
        from .metrics import evaluate

        return evaluate(result, task)
