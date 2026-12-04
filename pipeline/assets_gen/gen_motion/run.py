"""Generate Vibe motion or retarget an existing clip."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from operators.gen_motion.operator import SUPPORTED_TASK_TYPES  # noqa: E402
from pipeline.common import paths  # noqa: E402


TASK_KIND = "motion"
DEFAULT_TASKS = paths.collect_jsonl(TASK_KIND)


def load_retarget_runtime(
    bpy_python: str,
    device: str = "cpu",
) -> str:
    """Validate and return the Python executable used by the bpy function."""
    from operators.gen_motion.funcs.retarget_motion import (
        ensure_retarget_runtime,
    )

    print(f"[run] Validating retarget bpy Python: {bpy_python}")
    return ensure_retarget_runtime(bpy_python, device=device)


def make_operator(
    bpy_python: str | None = None,
    output_dir: str | None = None,
    run_id: str = paths.DEFAULT_RUN_ID,
    default_game_id: str | None = None,
    *,
    device: str = "cpu",
    verbose: bool = False,
) -> Any:
    """Inject only the runtimes required by the requested motion tasks."""
    from operators.gen_motion.operator import GenMotionOperator

    return GenMotionOperator(
        bpy_python=bpy_python,
        output_dir=output_dir,
        run_id=run_id,
        default_game_id=default_game_id,
        device=device,
        verbose=verbose,
    )


def generate(inp: dict, operator) -> dict:
    """Run one task through the already-constructed operator."""
    return operator.run(inp)


def run_from_jsonl(
    tasks_path: str,
    operator,
    game_filter: str | None = None,
) -> list[dict]:
    """Run every task from an explicitly supplied list."""
    return _run_tasks(paths.iter_tasks(tasks_path, game_filter=game_filter), operator)


def _run_tasks(tasks, operator):
    results = []
    for task, game_id in tasks:
        task_type = task.get("task_type", "retarget")
        print(
            f"[run] game={game_id}  task_id={task.get('task_id', '?')}  "
            f"task_type={task_type}"
        )
        result = generate(task, operator)
        primary = (
            result.get("retargeted_fbx_path")
            or result.get("motion_bvh_path")
            or result.get("rig_path")
        )
        print(f"       -> artifact={primary}  ({result['elapsed_sec']}s)")
        results.append(result)
    return results


def _build_operator_for_types(
    args: argparse.Namespace,
    task_types: set[str],
    run_id: str,
):
    bpy_python = None
    if "retarget" in task_types:
        if not args.bpy_python:
            raise RuntimeError(
                "This task needs bpy. Pass --bpy-python or set "
                "A3GF_RETARGET_BPY_PYTHON."
            )
        bpy_python = load_retarget_runtime(
            args.bpy_python,
            device=args.retarget_device,
        )

    return make_operator(
        bpy_python,
        output_dir=args.out_dir,
        run_id=run_id,
        default_game_id=args.game,
        device=args.retarget_device,
        verbose=args.verbose,
    )


def _print_registries(*, mappings: bool, motion_sources: bool) -> None:
    """Answer "what mappings and libraries do you know about" without a run."""
    from operators.gen_motion.funcs.fetch_motion import list_motion_sources
    from operators.gen_motion.funcs.retarget_utils.mapping_presets import (
        registry,
    )

    payload: dict[str, Any] = {}
    if mappings:
        payload["mappings"] = registry()
    if motion_sources:
        payload["motion_sources"] = list_motion_sources()
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def _demo_task(args: argparse.Namespace, parser: argparse.ArgumentParser) -> dict:
    task_type = args.task_type
    clip = args.source_motion or args.motion_url
    if task_type == "vibe":
        if args.config is None:
            parser.error("--task-type vibe requires --config")
        return {
            "game_id": args.game, "task_id": args.task_id, "task_type": "vibe",
            "config": json.loads(args.config.read_text(encoding="utf-8")),
            "target_mesh_path": args.target_mesh,
        }
    required = [
        ("--source-motion or --motion-url", clip),
        ("--target-mesh", args.target_mesh),
        ("--target-rig", args.target_rig),
    ]
    missing = [flag for flag, value in required if not value]
    if missing:
        parser.error(
            f"--task-type {task_type} requires " + ", ".join(missing)
        )
    if args.motion_url and not args.motion_source:
        parser.error("--motion-url also needs --motion-source")
    return {
        "game_id": args.game,
        "task_id": args.task_id,
        "task_type": task_type,
        "source_motion_path": args.source_motion,
        "source_motion_url": args.motion_url,
        "source_motion_member": args.motion_member,
        "motion_source": args.motion_source,
        "target_mesh_path": args.target_mesh,
        "target_rig_path": args.target_rig,
        "mapping_path": args.mapping,
        "seed": args.seed,
        "fps": args.fps,
        "global_scale": args.global_scale,
        "root_scale": args.root_scale,
        "max_delta_deg": args.max_delta_deg,
        "bake_root_to_bone": args.bake_root_to_bone,
        "export_anim_only": not args.no_anim_only,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--task-type",
        default="retarget",
        choices=sorted(SUPPORTED_TASK_TYPES),
    )
    parser.add_argument(
        "--bpy-python",
        default=os.environ.get("A3GF_RETARGET_BPY_PYTHON"),
        help="Python 3.11 executable that can import bpy, numpy and trimesh.",
    )
    parser.add_argument(
        "--retarget-device",
        "--device",
        dest="retarget_device",
        default="cpu",
        choices=["cpu", "cuda"],
    )
    parser.add_argument(
        "--game",
        default=None,
        help=f"Game project id. Known: {paths.list_games() or '<none>'}",
    )
    parser.add_argument(
        "--tasks",
        default=None,
        help="Explicit JSONL path; overrides the --game task-list lookup.",
    )
    parser.add_argument("--run-id", default=paths.DEFAULT_RUN_ID)
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Legacy flat output directory.",
    )
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--list-mappings",
        action="store_true",
        help=(
            "Print known source-skeleton profiles (Mixamo, CMU, …) as JSON "
            "and exit. Full bone maps are derived per character."
        ),
    )
    parser.add_argument(
        "--list-motion-sources",
        action="store_true",
        help="Print the external motion library registry as JSON and exit.",
    )

    parser.add_argument(
        "--source-motion",
        default=None,
        help="Motion clip to retarget: .bvh or .fbx.",
    )
    parser.add_argument(
        "--motion-source",
        default=None,
        help=(
            "Take the clip from an external library instead. Combine with "
            "--source-motion (a downloaded file) or --motion-url. "
            "Run --list-motion-sources to see what is known."
        ),
    )
    parser.add_argument("--motion-url", default=None)
    parser.add_argument(
        "--motion-member",
        default=None,
        help="Which clip to take out of a downloaded archive.",
    )
    parser.add_argument(
        "--target-mesh",
        "--target-glb",
        dest="target_mesh",
        default=None,
        help="Character mesh: .glb, .gltf, .obj, .ply, .stl or .fbx.",
    )
    parser.add_argument("--target-rig", default=None)
    parser.add_argument(
        "--mapping",
        default=None,
        help="Bone-map JSON to use verbatim. Omit to derive one.",
    )
    parser.add_argument("--config", type=Path, help="Motion config JSON for a single vibe task.")
    parser.add_argument("--task-id", default="demo")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--global-scale", type=float, default=1.0)
    parser.add_argument("--root-scale", type=float, default=None)
    parser.add_argument("--max-delta-deg", type=float, default=0.0)
    parser.add_argument("--bake-root-to-bone", action="store_true")
    parser.add_argument(
        "--no-anim-only",
        action="store_true",
        help="Do not export the armature-only FBX.",
    )
    args = parser.parse_args()

    if args.list_mappings or args.list_motion_sources:
        _print_registries(
            mappings=args.list_mappings,
            motion_sources=args.list_motion_sources,
        )
        return

    run_id = paths.new_run_id() if args.run_id == "auto" else args.run_id
    demo_requested = any(
        (
            args.source_motion,
            args.motion_url,
            args.target_mesh,
            args.target_rig,
            args.config,
        )
    )
    if args.config and args.task_type != "vibe":
        parser.error("--config requires --task-type vibe")
    if demo_requested or (args.task_type == "vibe" and not args.tasks and not args.game):
        task = _demo_task(args, parser)
        operator = _build_operator_for_types(
            args,
            {args.task_type},
            run_id,
        )
        print(f"[run] Done: {generate(task, operator)}")
        return

    tasks_path = paths.resolve_tasks_path(TASK_KIND, args.tasks, args.game)
    tasks = []
    external_count = 0
    for task, game_id in paths.iter_tasks(tasks_path, game_filter=args.game):
        kind = str(task.get("task_type", "retarget")).lower()
        if not args.tasks and kind in {"rig", "text_to_motion", "humanoid"}:
            external_count += 1
            continue
        if kind not in SUPPORTED_TASK_TYPES:
            parser.error(f"Task {task.get('task_id')!r} uses unsupported task_type={kind!r}. "
                         "Provide a vibe config or retarget an externally generated clip.")
        tasks.append((task, game_id))
    if external_count:
        print(f"[run] Skipped {external_count} historical sample tasks requiring external models. "
              "See operators/gen_motion/repo_links.txt.")
    task_types = {str(task.get("task_type", "retarget")).lower() for task, _ in tasks}
    if not task_types:
        print("[run] No matching tasks - nothing to do.")
        return
    operator = _build_operator_for_types(args, task_types, run_id)
    print(f"[run] run_id={run_id}  tasks={paths.rel_to_repo(tasks_path)}")
    results = _run_tasks(tasks, operator)

    if args.out_dir:
        summary_path = Path(args.out_dir) / "results_summary.json"
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(results, indent=2),
            encoding="utf-8",
        )
        print(f"[run] Wrote summary -> {summary_path}")
    else:
        for summary_path in paths.write_results_summary(
            results,
            TASK_KIND,
            run_id,
        ):
            print(
                "[run] Wrote summary -> "
                f"{paths.rel_to_repo(summary_path)}"
            )


if __name__ == "__main__":
    main()
