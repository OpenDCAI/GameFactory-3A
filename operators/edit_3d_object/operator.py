"""Run local, renderer-neutral edits on array-backed triangle meshes."""
from __future__ import annotations

import json
import time
from pathlib import Path

from common import paths

TASK_KIND = "edit_3d_object"
EDIT_FILENAME = "edit.json"

# Each operation uses the argument names and defaults of its geometry function.
_OPERATION_FIELDS = {
    "sample_sections": (
        ("vertices", "faces", "axes"),
        ("depth_quantization", "max_hits", "return_intermediate"),
    ),
    "reconstruct_sections": (
        ("sections",),
        ("bounds", "depth_quantization", "smoothing", "max_voxels",
         "boundary_filter", "return_intermediate"),
    ),
    "replace_mesh_regions": (("mesh", "cut_mask", "patches"), ()),
    "deform_mesh": (("mesh", "offsets"), ("weight", "mask")),
    "pose_mesh_part": (("part", "anchor_transform"), ("local_transform",)),
    "skin_mesh": (("mesh", "joint_matrices"), ()),
}


def _json_default(value):
    """Serialize NumPy arrays and scalars without importing NumPy at module load."""
    if hasattr(value, "tolist"):
        return value.tolist()
    raise TypeError(f"Cannot serialize {type(value).__name__} as an edit artifact")


class Edit3DObjectOperator:
    """Run a ``recon_3d`` operation and write ``edit_path`` (JSON, not GLB).

    Pass named arguments inline or via ``input_path`` (repo-relative or absolute
    JSON); inline wins. Reconstruction also accepts a sample artifact with the
    same ``depth_quantization``. ``boundary_filter`` is a Python-only callable.
    Default output includes per-game metadata; ``output_dir`` writes flat JSON.
    """

    def __init__(
        self,
        output_dir: str | Path | None = None,
        run_id: str = paths.DEFAULT_RUN_ID,
        default_game_id: str | None = None,
    ):
        self.output_dir = Path(output_dir) if output_dir is not None else None
        self.run_id = run_id
        self.default_game_id = default_game_id
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_out_path(self, inp: dict, task_id: str) -> tuple[Path, str]:
        if self.output_dir is not None:
            return self.output_dir / f"{task_id}.json", ""
        game_id = paths.infer_game_id(inp, fallback=self.default_game_id)
        task_dir = paths.task_output_dir(game_id, TASK_KIND, task_id, run_id=self.run_id)
        return task_dir / EDIT_FILENAME, game_id

    def run(self, inp: dict) -> dict:
        """Execute an edit and return the artifact path and task metadata."""
        from .funcs import recon_3d

        operation = inp.get("operation")
        if not isinstance(operation, str) or operation not in _OPERATION_FIELDS:
            supported = ", ".join(_OPERATION_FIELDS)
            raise ValueError(f"Unknown operation {operation!r}; choose one of: {supported}")
        required, optional = _OPERATION_FIELDS[operation]
        payload = {}
        source = inp.get("input_path")
        if source is not None:
            source_path = paths.REPO_ROOT / Path(source)
            payload = json.loads(source_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("input_path must contain a JSON object of operation arguments")
            if operation == "reconstruct_sections" and {"axes", "spans"} <= payload.keys():
                payload.setdefault("sections", {"axes": payload["axes"], "spans": payload["spans"]})

        args = {key: inp.get(key, payload.get(key)) for key in required}
        missing = [key for key, value in args.items() if value is None]
        if missing:
            raise ValueError(f"{operation} requires: {', '.join(missing)}")
        args.update({key: inp.get(key, payload.get(key)) for key in optional
                     if key in inp or key in payload})
        if args.get("boundary_filter") is not None and not callable(args["boundary_filter"]):
            raise ValueError("boundary_filter must be an in-process callable")

        task_id = str(inp.get("task_id") or f"task_{int(time.time())}")
        if task_id in {".", ".."} or "/" in task_id or "\\" in task_id:
            raise ValueError("task_id must be a single path component")
        edit = getattr(recon_3d, operation)
        started = time.perf_counter()
        artifact = edit(**args)
        elapsed = round(time.perf_counter() - started, 2)

        target, game_id = self._resolve_out_path(inp, task_id)
        with target.open("w", encoding="utf-8") as stream:
            json.dump(artifact, stream, default=_json_default, ensure_ascii=False, allow_nan=False)
        result = {
            "task_id": task_id,
            "task_kind": TASK_KIND,
            "game_id": game_id,
            "operation": operation,
            "elapsed_sec": elapsed,
            "edit_path": str(target),
            "output_dir": str(target.parent),
        }
        if self.output_dir is None:
            paths.write_task_meta(target.parent, {**result, "run_id": self.run_id})
        return result

    def run_batch(self, inputs: list[dict]) -> list[dict]:
        return [self.run(inp) for inp in inputs]

    def eval(self, result: dict, task: dict) -> dict:
        """Score the saved JSON artifact; no expression or code is executed."""
        from .metrics import evaluate

        return evaluate(result, task)
