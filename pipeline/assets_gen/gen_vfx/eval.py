"""Evaluate rendered effects from their artifacts, without starting an engine.

Usage:
    # Every task of a task list (a game's vfx_tasks.jsonl, or --tasks)
    python pipeline/assets_gen/gen_vfx/eval.py --game gameA_fighting_arena_ue

    # One task rendered with `run.py --tree ... --task-id my_effect`
    python pipeline/assets_gen/gen_vfx/eval.py --task-id my_effect
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from pipeline.common import paths  # noqa: E402


TASK_KIND = "vfx"


def _result_for_task(game_id: str, run_id: str, task_id: str) -> dict:
    root = paths.task_output_dir(game_id, TASK_KIND, task_id, run_id=run_id, create=False)
    return {
        "task_id": task_id,
        "tree_path": str(root / "tree.json"),
        "video_path": str(root / "video.mp4"),
        "report_path": str(root / "report.json"),
    }


def evaluate_tasks(tasks_path: str, *, game_filter: str | None, run_id: str) -> list[dict[str, Any]]:
    """Score existing artifacts; a task that was never rendered scores as not passed."""
    from operators.gen_vfx.operator import GenVFXOperator

    operator = GenVFXOperator(None, run_id=run_id)
    scores = []
    for task, inferred_game in paths.iter_tasks(tasks_path, game_filter=game_filter):
        game_id = str(task.get("game_id") or inferred_game or game_filter or "")
        task_id = str(task.get("task_id") or "")
        metrics_dir = paths.eval_output_dir(game_id, TASK_KIND, task_id, run_id=run_id)
        score = operator.eval(_result_for_task(game_id, run_id, task_id), task)
        (metrics_dir / "metrics.json").write_text(json.dumps(score, indent=2), encoding="utf-8")
        print(f"[eval] {game_id}/{task_id} -> passed={score.get('passed')}")
        scores.append({"game_id": game_id, **score})
    return scores


def evaluate_task(task_id: str, *, game_id: str, run_id: str) -> dict[str, Any]:
    """Score one rendered task by id; needs no task list."""
    from operators.gen_vfx.operator import GenVFXOperator

    score = GenVFXOperator(None, run_id=run_id).eval(_result_for_task(game_id, run_id, task_id), {})
    metrics_dir = paths.eval_output_dir(game_id, TASK_KIND, task_id, run_id=run_id)
    (metrics_dir / "metrics.json").write_text(json.dumps(score, indent=2), encoding="utf-8")
    return {"game_id": game_id, **score}


def _aggregate(scores: list[dict[str, Any]]) -> dict[str, Any]:
    count = len(scores)
    return {
        "task_kind": TASK_KIND,
        "task_count": count,
        "rendered": sum(bool(s.get("rendered")) for s in scores),
        "passed": sum(bool(s.get("passed")) for s in scores),
        "degraded_elements": sum(int(s.get("degraded_count") or 0) for s in scores),
        "code_errors": sum(int(s.get("code_error_count") or 0) for s in scores),
        "engine_notes": sum(int(s.get("engine_note_count") or 0) for s in scores),
        "tasks": scores,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", default=None)
    parser.add_argument("--run-id", default=paths.DEFAULT_RUN_ID)
    parser.add_argument("--tasks", default=None)
    parser.add_argument("--task-id", default=None,
                        help="Score this one task instead of a task list "
                             "(game defaults to the folder single-tree renders use)")
    args = parser.parse_args()

    if args.task_id:
        score = evaluate_task(args.task_id, game_id=args.game or paths.UNASSIGNED_GAME,
                              run_id=args.run_id)
        print(json.dumps(score, indent=2))
        return

    tasks_path = paths.resolve_tasks_path(TASK_KIND, args.tasks, args.game)
    scores = evaluate_tasks(str(tasks_path), game_filter=args.game, run_id=args.run_id)
    if not scores:
        print("[eval] No matching tasks - nothing to evaluate.")
        return

    by_game: dict[str, list[dict[str, Any]]] = {}
    for score in scores:
        by_game.setdefault(score["game_id"], []).append(score)
    for game_id, game_scores in by_game.items():
        summary_path = paths.run_dir(game_id, args.run_id) / "eval" / TASK_KIND / "summary.json"
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(json.dumps(_aggregate(game_scores), indent=2), encoding="utf-8")
        print(f"[eval] summary -> {paths.rel_to_repo(summary_path)}")


if __name__ == "__main__":
    main()
