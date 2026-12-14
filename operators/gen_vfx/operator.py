"""
operators/gen_vfx/operator.py

GenVFXOperator — turns one effect tree into a rendered effect video.

An effect tree is a JSON description of a visual effect (schema 4.3, see
``agent_skills/asset_qa/vfx/SKILL.md``). The author writes the tree; an engine
executor compiles it in Unreal Engine, Unity or Godot and renders a three-second
clip. The operator does not write trees and holds no generative model: the injected
``renderer`` is the executor runtime (``funcs.ExecutorRuntime``) or a test stub with
the same ``render(tree_path, work_dir, engine, preset) -> dict`` method.

Output layout — two modes, chosen by whether ``output_dir`` is supplied:

* per-game (default):
  ``test_data/outputs/<game>/<run>/assets/vfx/<task>/{tree.json, video.mp4, report.json}``
* legacy flat mode: ``<output_dir>/<task_id>.json``, ``.mp4`` and ``.report.json``
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Optional

from common import paths

TASK_KIND = "vfx"
TREE_FILENAME = "tree.json"
VIDEO_FILENAME = "video.mp4"
REPORT_FILENAME = "report.json"
WORK_DIRNAME = "engine_work"
DEFAULT_ENGINE = "ue5"


class GenVFXOperator:
    """Compile and render one effect tree with an injected executor runtime."""

    def __init__(
        self,
        renderer: Any,
        output_dir: Optional[str] = None,
        run_id: str = "default",
        default_game_id: Optional[str] = None,
        default_engine: str = DEFAULT_ENGINE,
    ):
        self.renderer = renderer
        self.run_id = run_id
        self.default_game_id = default_game_id
        self.default_engine = default_engine
        self.output_dir = Path(output_dir) if output_dir else None
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_out_paths(self, inp: dict, task_id: str) -> tuple[str, Path, dict[str, Path]]:
        if self.output_dir is not None:
            game_id = str(inp.get("game_id") or inp.get("game") or "")
            base = self.output_dir
            return game_id, base, {
                "tree": base / f"{task_id}.json",
                "video": base / f"{task_id}.mp4",
                "report": base / f"{task_id}.report.json",
                "work": base / f"{task_id}_{WORK_DIRNAME}",
            }
        game_id = paths.infer_game_id(inp, fallback=self.default_game_id)
        task_dir = paths.task_output_dir(game_id, TASK_KIND, task_id, run_id=self.run_id)
        return game_id, task_dir, {
            "tree": task_dir / TREE_FILENAME,
            "video": task_dir / VIDEO_FILENAME,
            "report": task_dir / REPORT_FILENAME,
            "work": task_dir / WORK_DIRNAME,
        }

    def run(self, inp: dict) -> dict:
        """Render the tree of one task and return artifact metadata."""
        from .funcs import tree_io

        if not isinstance(inp, dict):
            raise TypeError(f"inp must be a dict, not {type(inp).__name__}")

        task_id = str(inp.get("task_id", f"task_{int(time.time())}"))
        engine = str(inp.get("engine") or self.default_engine)
        preset = inp.get("preset")
        tree = tree_io.load_tree(inp.get("tree"), inp.get("tree_path"),
                                 resolve=paths.resolve_input_path)
        tree.setdefault("effect_id", task_id)
        tree_io.check_structure(tree)
        schema_notes = tree_io.schema_errors(tree)

        game_id, task_dir, out = self._resolve_out_paths(inp, task_id)
        _write_json(out["tree"], tree)
        if out["work"].exists():
            shutil.rmtree(out["work"])                 # reports of an earlier render must not survive
        out["work"].mkdir(parents=True)
        for stale in (out["video"], out["report"]):
            if stale.exists():
                stale.unlink()
        # The executors name their outputs after the effect id, which also seeds the
        # random draws, so the working copy keeps it as the file name.
        work_tree = out["work"] / f"{tree['effect_id']}.json"
        _write_json(work_tree, tree)

        t0 = time.time()
        rendered = self.renderer.render(
            tree_path=str(work_tree), work_dir=str(out["work"]), engine=engine, preset=preset,
        )
        elapsed = time.time() - t0

        report = {
            "effect_id": tree["effect_id"],
            "engine": rendered.get("engine", engine),
            "preset": rendered.get("preset", preset),
            "rendered": bool(rendered.get("video_path")),
            "degraded": rendered.get("degraded") or [],
            "code_errors": rendered.get("code_errors") or [],
            "engine_notes": rendered.get("notes") or [],
            "schema_notes": schema_notes,
            "engine_report": rendered.get("engine_report") or {},
            "returncode": rendered.get("returncode"),
            "log_path": rendered.get("log_path"),
        }
        _write_json(out["report"], report)
        if not rendered.get("video_path"):
            raise RuntimeError(
                f"{engine} produced no video for {tree['effect_id']!r}; "
                f"see {out['report']} and {rendered.get('log_path')}"
            )
        shutil.copyfile(rendered["video_path"], out["video"])

        result = {
            "task_id": task_id,
            "tree_path": str(out["tree"]),
            "video_path": str(out["video"]),
            "report_path": str(out["report"]),
            "elapsed_sec": round(elapsed, 2),
            "game_id": game_id,
            "task_kind": TASK_KIND,
            "output_dir": str(task_dir),
            "engine": report["engine"],
            "preset": report["preset"],
            "degraded_count": len(report["degraded"]),
            "engine_note_count": len(report["engine_notes"]),
        }

        if self.output_dir is None:
            paths.write_task_meta(task_dir, {
                **result,
                "run_id": self.run_id,
                "effect_id": tree["effect_id"],
                "prompt": inp.get("prompt"),
                "tree_source": inp.get("tree_path"),
                "element_count": len(tree["elements"]),
                "code_error_count": len(report["code_errors"]),
                "renderer": type(self.renderer).__name__,
            })

        return result

    def run_batch(self, inputs: list[dict]) -> list[dict]:
        """Render tasks one after another; an engine project takes one editor at a time."""
        return [self.run(inp) for inp in inputs]

    def eval(self, result: dict, task: dict) -> dict:
        """Score an existing result from its artifacts (no engine needed)."""
        from .metrics import evaluate

        return evaluate(result, task)


def _write_json(path: Path, data: dict) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
