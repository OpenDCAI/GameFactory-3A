"""
pipeline/assets_gen/gen_3d_object/run.py

3D object generation demo runner.

Loads Trellis2Model, injects it into Gen3DObjectOperator, reads tasks from
test_data/test_samples/3D_object_gen_collect.jsonl (or a single game's
object_tasks.jsonl), and writes GLB outputs grouped per game project:

    test_data/outputs/<game_id>/<run_id>/assets/3d_object/<task_id>/model.glb

Interchangeable backends fill the model slot (model_require.md R6):

    --backend trellis2   local TRELLIS.2 weights, needs a GPU        (default)
    --backend tripo      Tripo3D cloud API,  needs $TRIPO_API_KEY
    --backend rodin      Hyper3D cloud API, needs $RODIN_API_KEY and upload approval
    --backend meshy      Meshy cloud API,    needs $MESHY_API_KEY
    --backend hy3d       TokenHub cloud API, needs $TOKENHUB_API_KEY
    --backend hi3d       TokenHub cloud API, needs $TOKENHUB_API_KEY

Usage:
    # Run all tasks in the default jsonl
    python pipeline/assets_gen/gen_3d_object/run.py

    # Cloud API instead of local weights (no GPU required)
    export TRIPO_API_KEY=...
    python pipeline/assets_gen/gen_3d_object/run.py --backend tripo \
        --game gameA_cyberpunk_shooter --run-id auto \
        --cache-dir test_data/outputs/_api_cache

    # Only one game project (prefers that game's own object_tasks.jsonl)
    python pipeline/assets_gen/gen_3d_object/run.py --game gameA_cyberpunk_shooter

    # Fresh timestamped run dir instead of overwriting <game>/default/
    python pipeline/assets_gen/gen_3d_object/run.py --run-id auto

    # Override model checkpoint path
    python pipeline/assets_gen/gen_3d_object/run.py \
        --ckpt /path/to/TRELLIS.2-4B

    # Run from a different jsonl
    python pipeline/assets_gen/gen_3d_object/run.py \
        --tasks test_data/test_samples/3D_object_gen_collect.jsonl

    # Legacy flat output (bypasses the per-game layout; debugging only)
    python pipeline/assets_gen/gen_3d_object/run.py --out-dir outputs/3d_object

    # Single demo (image only, no jsonl)
    python pipeline/assets_gen/gen_3d_object/run.py \
        --image path/to/image.png --task-id my_test
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# ── Make repo root importable regardless of CWD ───────────────────────────────
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
# ──────────────────────────────────────────────────────────────────────────────

from common import paths  # noqa: E402

#: Registered task kind — keys into paths.TASK_* tables.
TASK_KIND = "3d_object"

# Local weight path (highest priority), falls back to HuggingFace download.
# Override via env var:  export TRELLIS2_CKPT=/your/local/path
DEFAULT_CKPT = "microsoft/TRELLIS-image-large"   # HF repo id — downloads weights on first run
DEFAULT_TASKS = paths.collect_jsonl(TASK_KIND)

#: backend -> (default "ckpt", env var holding an override).
#: For the cloud backends the "ckpt" is a model **version id**, not a weight
#: location (api_model_require.md R9.1) — the flag stays `--ckpt` so the operator
#: and every caller keep one vocabulary.
BACKENDS: dict[str, tuple[str, str]] = {
    "trellis2": (DEFAULT_CKPT, "TRELLIS2_CKPT"),
    "tripo": ("v3.1-20260211", "TRIPO_MODEL"),
    "rodin": ("Gen-2.5-Low", "RODIN_MODEL"),
    "meshy": ("latest", "MESHY_MODEL"),
    "hy3d": ("hy-3d-3.6", "HY3D_MODEL"),
    "hi3d": ("hi3d-3.0", "HI3D_MODEL"),
}


def resolve_ckpt(backend: str, cli_value: str | None) -> str:
    """Checkpoint / model-version precedence: CLI flag > env var > default (R3.1)."""
    import os

    default, env_var = BACKENDS[backend]
    return cli_value or os.environ.get(env_var) or default


def load_model(
    ckpt: str,
    device: str = "cuda",
    pipeline_type: str = "1024_cascade",
    backend: str = "trellis2",
    **backend_kwargs,
):
    """
    Load the 3D-object backend named by `backend` (R2.1).

    Args:
        ckpt: Weight path / HF repo id for `trellis2`; model version id for the
              cloud backends.
        device: Honoured by `trellis2`; accepted and ignored by the cloud
              backends (api_model_require.md R9.2).
        pipeline_type: `trellis2` only.
        backend: One of `BACKENDS`.
        **backend_kwargs: Passed to the wrapper — `cache_dir`, `low_poly`,
              `output_format`, `timeout`, … for the cloud backends.

    Returns:
        A model exposing `infer_and_save(image, output_path, seed,
        decimation_target, texture_size)`.
    """
    if backend == "trellis2":
        from models.gen_3d_object.trellis_2_model import Trellis2Model
        print(f"[run] Loading Trellis2Model from: {ckpt}")
        return Trellis2Model(model_path=ckpt, device=device,
                             pipeline_type=pipeline_type)

    if backend == "tripo":
        from models.gen_3d_object.tripo_model import TripoModel
        print(f"[run] Using TripoModel (cloud API), model={ckpt}")
        return TripoModel(model_path=ckpt, device=device, **backend_kwargs)

    if backend == "rodin":
        from models.gen_3d_object.rodin_model import RodinModel
        return RodinModel(model_path=ckpt, device=device, **backend_kwargs)

    if backend == "meshy":
        from models.gen_3d_object.meshy_model import MeshyModel
        print(f"[run] Using MeshyModel (cloud API), model={ckpt}")
        return MeshyModel(model_path=ckpt, device=device, **backend_kwargs)

    if backend == "hy3d":
        from models.gen_3d_object.hunyuan3d_model import Hunyuan3DModel
        print(f"[run] Using Hunyuan3DModel (cloud API), model={ckpt}")
        return Hunyuan3DModel(model_path=ckpt, device=device, **backend_kwargs)

    if backend == "hi3d":
        from models.gen_3d_object.hi3d_model import Hi3DModel
        print(f"[run] Using Hi3DModel (cloud API), model={ckpt}")
        return Hi3DModel(model_path=ckpt, device=device, **backend_kwargs)

    raise ValueError(f"Unknown backend {backend!r}. Known: {sorted(BACKENDS)}")


def make_operator(
    model,
    output_dir: str | None = None,
    run_id: str = paths.DEFAULT_RUN_ID,
    default_game_id: str | None = None,
):
    """
    Build the operator.

    Leave `output_dir` unset for the per-game layout. Passing it keeps the legacy
    flat `<output_dir>/<task_id>.glb` behaviour.
    """
    from operators.gen_3d_object.operator import Gen3DObjectOperator
    return Gen3DObjectOperator(
        model=model,
        output_dir=output_dir,
        run_id=run_id,
        default_game_id=default_game_id,
    )


def generate(inp: dict, operator) -> dict:
    """Thin wrapper so eval.py can import and reuse."""
    return operator.run(inp)


def _needs_model(task: dict) -> bool:
    return all(task.get(key) is None for key in ("asset_path", "spec", "compose"))


def run_from_jsonl(tasks_path: str, operator, game_filter: str | None = None) -> list[dict]:
    """Iterate a jsonl file and run each task, optionally restricted to one game."""
    results = []
    tasks = paths.iter_tasks(tasks_path, game_filter=game_filter)
    if callable(getattr(getattr(operator, "model", None), "validate_settings", None)):
        tasks = list(tasks)
        count = operator.preflight_batch([task for task, _ in tasks])
        print(f"[run] Preflight passed for {len(tasks)} tasks, up to {count} generations")
    for task, game_id in tasks:
        if task.get("spec") is not None:
            source = f"spec={task['spec'].get('subject', '?')!r}"
        elif task.get("compose") is not None:
            source = "compose"
        else:
            source = task.get("asset_path") or task.get("image_path") or "prompt"
        print(f"[run] game={game_id}  task_id={task.get('task_id', '?')}  {source}")
        result = generate(task, operator)
        if result.get("glb_path"):
            print(f"       → glb={result['glb_path']}  ({result['elapsed_sec']}s)")
        else:
            # A gate refused to write. Reported here rather than left to the
            # caller to notice a None: a task that produced nothing and said
            # nothing is the failure this whole route is shaped against.
            print(f"       → nothing written ({result.get('stop_reason', 'failed')})"
                  f"  ({result['elapsed_sec']}s)")
        for message in result.get("warnings", ()):
            print(f"       ! {message}")
        # Cloud backends record what the call cost and produced (R9.8).
        call = getattr(getattr(operator, "model", None), "last_call_info", None)
        if call and _needs_model(task):
            print(f"       → task_id={call.get('task_id')}  "
                  f"credits={call.get('credits')}  tris={call.get('triangles')}  "
                  f"cached={call.get('cached')}")
        results.append(result)
    return results


def main():
    import os

    parser = argparse.ArgumentParser(description="Run 3D object generation.")
    parser.add_argument("--backend",   default=os.environ.get("AAAGF_3D_BACKEND", "trellis2"),
                        choices=sorted(BACKENDS),
                        help="Model slot backend: local weights or a cloud API")
    parser.add_argument("--ckpt",      default=None,
                        help="Weights (trellis2) or model version id (cloud). "
                             "Precedence: this flag > env var > backend default")
    parser.add_argument("--confirm-rodin-upload", choices=("trial", "personal"),
                        help="Approve sending the selected images to Hyper3D with the public "
                             "trial or spending personal credits for this run")
    parser.add_argument("--cache-dir", default=os.environ.get("AAAGF_API_CACHE"),
                        help="Cloud backends: reuse identical requests instead of "
                             "paying for them twice")
    parser.add_argument("--low-poly",  action="store_true",
                        help="Cloud backends: ask the service for low-poly "
                             "topology (mesh-particle VFX); better than local decimation")
    parser.add_argument("--format",    default="glb", dest="output_format",
                        help="Cloud backends: output format (meshy also does fbx/obj/usdz)")
    parser.add_argument("--rodin-texture-size", type=int, choices=(512, 1024, 2048),
                        help="Rodin single image: texture short side in pixels (default: provider)")
    parser.add_argument("--timeout",   type=int, default=1800,
                        help="Cloud backends: seconds to wait for one task")
    parser.add_argument("--game",      default=None,
                        help=f"Game project id. Known: {paths.list_games() or '<none>'}")
    parser.add_argument("--tasks",     default=None,
                        help="Explicit jsonl path (overrides the --game task-list lookup)")
    parser.add_argument("--run-id",    default=paths.DEFAULT_RUN_ID,
                        help="Run directory name; 'auto' for a timestamp")
    parser.add_argument("--out-dir",   default=None,
                        help="Legacy flat output dir; bypasses the per-game layout")
    parser.add_argument("--device",    default="cuda")
    parser.add_argument("--pipeline-type", default="1024_cascade",
                        choices=["512", "1024", "1024_cascade", "1536_cascade"])
    # Single-demo mode
    demo = parser.add_mutually_exclusive_group()
    demo.add_argument("--asset-path", help="Load a local GLB without a model")
    demo.add_argument("--image", help="Path to a single image (demo mode)")
    demo.add_argument("--prompt", help="Text input for Tripo, Meshy or HY3D")
    parser.add_argument("--task-id",   default="demo")
    parser.add_argument("--seed",      type=int, default=42)
    parser.add_argument("--decimation-target", type=int, default=None,
                        help="Target face count for the single-demo run. Maps to "
                             "face_limit (Tripo), target_polycount (Meshy), face_count (HY3D), "
                             "or quality_override (Rodin); "
                             "ignored by Hi3D")
    args = parser.parse_args()
    if args.prompt is not None and args.backend not in ("tripo", "meshy", "hy3d"):
        parser.error("--prompt requires --backend tripo, meshy or hy3d")
    if args.confirm_rodin_upload and args.backend != "rodin":
        parser.error("--confirm-rodin-upload requires --backend rodin")
    if args.rodin_texture_size is not None and (args.backend != "rodin" or not args.image):
        parser.error("--rodin-texture-size requires --backend rodin and --image")
    single_demo = bool(args.image or args.asset_path) or args.prompt is not None

    run_id = paths.new_run_id() if args.run_id == "auto" else args.run_id

    tasks_path = None
    needs_model = args.asset_path is None
    if not single_demo:
        tasks_path = paths.resolve_tasks_path(TASK_KIND, args.tasks, args.game)
        needs_model = any(
            _needs_model(task) for task, _ in paths.iter_tasks(tasks_path, game_filter=args.game)
        )

    model = None
    if needs_model:
        ckpt = resolve_ckpt(args.backend, args.ckpt)
        backend_kwargs = {}
        if args.backend != "trellis2":
            backend_kwargs = {
                "cache_dir": args.cache_dir,
                "low_poly": args.low_poly,
                "output_format": args.output_format,
                "timeout": args.timeout,
                "verbose": True,
            }
        if args.backend == "rodin":
            backend_kwargs["confirm_upload"] = args.confirm_rodin_upload
        model = load_model(ckpt, device=args.device, pipeline_type=args.pipeline_type,
                           backend=args.backend, **backend_kwargs)

    operator = make_operator(model, output_dir=args.out_dir,
                             run_id=run_id, default_game_id=args.game)

    if single_demo:
        task = {"task_id": args.task_id, "seed": args.seed, "game_id": args.game}
        if args.asset_path:
            task["asset_path"] = args.asset_path
        elif args.image:
            task["image_path"] = args.image
        else:
            task["prompt"] = args.prompt
        if args.rodin_texture_size is not None:
            task["texture_size"] = args.rodin_texture_size
        if args.decimation_target or (args.backend == "rodin" and args.decimation_target is not None):
            task["decimation_target"] = args.decimation_target
        result = generate(task, operator)
        print(f"[run] Done: {result}")
        return

    # Batch from jsonl
    print(f"[run] run_id={run_id}  tasks={paths.rel_to_repo(tasks_path)}")
    results = run_from_jsonl(str(tasks_path), operator, game_filter=args.game)
    if not results:
        print("[run] No matching tasks — nothing to do.")
        return

    if args.out_dir:
        # Legacy flat mode: keep the single summary next to the artifacts.
        summary_path = Path(args.out_dir) / "results_summary.json"
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        with open(summary_path, "w") as f:
            json.dump(results, f, indent=2)
        print(f"[run] Wrote summary → {summary_path}")
    else:
        for p in paths.write_results_summary(results, TASK_KIND, run_id):
            print(f"[run] Wrote summary → {paths.rel_to_repo(p)}")


if __name__ == "__main__":
    main()
