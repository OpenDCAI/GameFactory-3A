"""
pipeline/assets_gen/gen_vfx/run.py

VFX runner: renders effect trees with an engine executor.

Prepares the executor runtime (first run: downloads the stage project and the
texture and mesh banks from the Hugging Face Dataset pinned in
operators/gen_vfx/funcs/executor_catalog.json), injects it into GenVFXOperator,
reads tasks from test_data/test_samples/vfx_gen_collect.jsonl (or one game's
vfx_tasks.jsonl) and writes, per task:

    test_data/outputs/<game_id>/<run_id>/assets/vfx/<task_id>/{tree.json, video.mp4, report.json}

Usage:
    # All tasks, Unreal Engine (extended preset by default)
    python pipeline/assets_gen/gen_vfx/run.py --engine ue5 \
        --ue-cmd "<UE_5.7>/Engine/Binaries/Win64/UnrealEditor-Cmd.exe"

    # Godot, one game project
    python pipeline/assets_gen/gen_vfx/run.py --engine godot \
        --godot <Godot console binary> --game gameA_fighting_arena_ue

    # A single tree file
    python pipeline/assets_gen/gen_vfx/run.py --engine godot --godot <binary> \
        --tree test/vfx_tree_examples/syn_accept_06.json --task-id demo

    # Download and lay out the runtime only
    python pipeline/assets_gen/gen_vfx/run.py --engine ue5 --prepare-only

The `extended` preset runs the Python code that a tree carries in its
`draw:` and `gen:` fields on this machine. Only render trees you trust, or pass
`--preset holdout`.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# ── Make repo root importable regardless of CWD ─────────────────────────────
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
# ──────────────────────────────────────────────

from pipeline.common import paths  # noqa: E402

#: Registered task kind — keys into paths.TASK_* tables.
TASK_KIND = "vfx"

DEFAULT_RUNTIME_DIR = _REPO_ROOT / ".models" / "vfx_executor"
DEFAULT_TASKS = paths.collect_jsonl(TASK_KIND)


def load_runtime(
    engine_bins: dict[str, str],
    runtime_dir: str | Path | None = None,
    python: str | None = None,
    timeout_sec: float = 1800.0,
    low_priority: bool = False,
    download: bool = True,
):
    """Build the executor runtime and make sure its folder is ready for these engines."""
    from operators.gen_vfx.funcs import ExecutorRuntime

    runtime = ExecutorRuntime(
        runtime_dir or DEFAULT_RUNTIME_DIR,
        engine_bins=engine_bins,
        python=python,
        timeout_sec=timeout_sec,
        low_priority=low_priority,
    )
    info = runtime.prepare(download=download)
    print(f"[run] runtime={info['runtime_dir']}  revision={info['revision'][:8]}  "
          f"engines={info['engines']}  code files updated={info['code_files_updated']}")
    return runtime


def make_operator(
    renderer,
    output_dir: str | None = None,
    run_id: str = paths.DEFAULT_RUN_ID,
    default_game_id: str | None = None,
    default_engine: str = "ue5",
):
    """
    Build the operator.

    Leave `output_dir` unset for the per-game layout. Passing it keeps the flat
    `<output_dir>/<task_id>.mp4` layout.
    """
    from operators.gen_vfx.operator import GenVFXOperator
    return GenVFXOperator(
        renderer,
        output_dir=output_dir,
        run_id=run_id,
        default_game_id=default_game_id,
        default_engine=default_engine,
    )


def generate(inp: dict, operator) -> dict:
    """Thin wrapper so eval.py and tests can import and reuse."""
    return operator.run(inp)


def run_from_jsonl(tasks_path: str, operator, game_filter: str | None = None,
                   defaults: dict | None = None) -> list[dict]:
    """Iterate a jsonl file and render each task, optionally restricted to one game.

    `defaults` fills fields a task leaves out (for example the preset).
    """
    results = []
    for task, game_id in paths.iter_tasks(tasks_path, game_filter=game_filter):
        task = {**(defaults or {}), **task}
        print(f"[run] game={game_id}  task_id={task.get('task_id', '?')}  "
              f"tree={task.get('tree_path', '<inline>')}")
        result = generate(task, operator)
        print(f"       → video={result['video_path']}  degraded={result['degraded_count']}  "
              f"({result['elapsed_sec']}s)")
        results.append(result)
    return results


def _engine_bins(args) -> dict[str, str]:
    """Collect the engine binaries from the flags, then from the environment."""
    ue_cmd = args.ue_cmd
    if not ue_cmd and os.environ.get("A3GAME_UE_ROOT"):
        ue_cmd = str(Path(os.environ["A3GAME_UE_ROOT"]) / "Engine" / "Binaries" / "Win64"
                     / "UnrealEditor-Cmd.exe")
    found = {
        "ue5": ue_cmd,
        "godot": args.godot or os.environ.get("A3GAME_GODOT_EXECUTABLE"),
        "unity3d": args.unity or os.environ.get("A3GAME_UNITY_EDITOR"),
    }
    return {engine: path for engine, path in found.items() if path}


def main():
    parser = argparse.ArgumentParser(description="Render effect trees with an engine executor.")
    parser.add_argument("--engine", default="ue5", choices=["ue5", "godot", "unity3d"],
                        help="Engine for tasks that do not name one")
    parser.add_argument("--ue-cmd", default=None,
                        help="UnrealEditor-Cmd.exe of UE 5.7 (or set A3GAME_UE_ROOT)")
    parser.add_argument("--godot", default=None,
                        help="Godot 4 console binary (or set A3GAME_GODOT_EXECUTABLE)")
    parser.add_argument("--unity", default=None,
                        help="Unity / Tuanjie editor binary (or set A3GAME_UNITY_EDITOR)")
    parser.add_argument("--runtime-dir", default=os.environ.get("A3GAME_VFX_RUNTIME"),
                        help=f"Executor runtime folder (default {paths.rel_to_repo(DEFAULT_RUNTIME_DIR)})")
    parser.add_argument("--no-download", action="store_true",
                        help="Use the runtime folder as it is; only refresh the executor code")
    parser.add_argument("--prepare-only", action="store_true",
                        help="Prepare the runtime folder for --engine and exit")
    parser.add_argument("--preset", default=None,
                        help="Executor preset for tasks that do not name one "
                             "(seed, holdout or extended on every engine; extended by default)")
    parser.add_argument("--timeout", type=float, default=1800.0, help="Seconds per tree")
    parser.add_argument("--low-priority", action="store_true",
                        help="Run the engine below normal priority (Windows)")
    parser.add_argument("--game", default=None,
                        help=f"Game project id. Known: {paths.list_games() or '<none>'}")
    parser.add_argument("--tasks", default=None,
                        help="Explicit jsonl path (overrides the --game task-list lookup)")
    parser.add_argument("--run-id", default=paths.DEFAULT_RUN_ID,
                        help="Run directory name; 'auto' for a timestamp")
    parser.add_argument("--out-dir", default=None,
                        help="Flat output dir; bypasses the per-game layout")
    # Single-demo mode
    parser.add_argument("--tree", default=None, help="Path to a single tree .json (demo mode)")
    parser.add_argument("--task-id", default="demo")
    args = parser.parse_args()

    run_id = paths.new_run_id() if args.run_id == "auto" else args.run_id
    bins = _engine_bins(args)

    if args.prepare_only:
        from operators.gen_vfx.funcs import ExecutorRuntime
        info = ExecutorRuntime(args.runtime_dir or DEFAULT_RUNTIME_DIR).prepare(
            engines=[args.engine], download=not args.no_download)
        print(f"[run] prepared {info}")
        return
    if args.engine not in bins:
        parser.error(f"no binary given for --engine {args.engine}")

    runtime = load_runtime(bins, runtime_dir=args.runtime_dir, timeout_sec=args.timeout,
                           low_priority=args.low_priority, download=not args.no_download)
    operator = make_operator(runtime, output_dir=args.out_dir, run_id=run_id,
                             default_game_id=args.game, default_engine=args.engine)

    defaults = {"preset": args.preset} if args.preset else {}

    if args.tree:
        result = generate(
            {**defaults, "tree_path": args.tree, "task_id": args.task_id, "game_id": args.game},
            operator,
        )
        print(f"[run] Done: {result}")
        return

    tasks_path = paths.resolve_tasks_path(TASK_KIND, args.tasks, args.game)
    print(f"[run] run_id={run_id}  tasks={paths.rel_to_repo(tasks_path)}")
    results = run_from_jsonl(str(tasks_path), operator, game_filter=args.game, defaults=defaults)
    if not results:
        print("[run] No matching tasks — nothing to do.")
        return

    if args.out_dir:
        summary_path = Path(args.out_dir) / "results_summary.json"
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print(f"[run] Wrote summary → {summary_path}")
    else:
        for p in paths.write_results_summary(results, TASK_KIND, run_id):
            print(f"[run] Wrote summary → {paths.rel_to_repo(p)}")


if __name__ == "__main__":
    main()
