"""Generate an object with a model, load an existing GLB or build one from code."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from common import paths

TASK_KIND = "3d_object"
GLB_FILENAME = "model.glb"


class Gen3DObjectOperator:
    """Run one object task with optional three.js import.

    The model is only needed for image or text generation. Passing output_dir
    writes flat files instead of per-game task outputs and skips engine import.
    """

    def __init__(
        self,
        model: Any = None,
        output_dir: str | None = None,
        run_id: str = "default",
        default_game_id: str | None = None,
    ):
        self.model = model
        self.run_id = run_id
        self.default_game_id = default_game_id
        self.output_dir = Path(output_dir) if output_dir else None
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _validate_source(inp: dict) -> None:
        sources = sum(inp.get(key) is not None for key in ("asset_path", "spec", "compose"))
        model_input = any(inp.get(key) is not None for key in ("image", "image_path", "prompt"))
        if inp.get("spec") is not None and inp.get("compose") is not None:
            raise ValueError("provide compose or spec, not both")
        if sources + model_input > 1:
            raise ValueError("Choose one object source: a model input, asset_path, or spec/compose")

    def preflight_batch(self, inputs: list[dict]) -> int:
        """Check the selected batch before the first potentially billable call."""
        count = 0
        for inp in inputs:
            try:
                count += self._preflight(inp)
            except (ValueError, TypeError, OSError) as exc:
                raise ValueError(f"Preflight failed for {inp.get('task_id', '?')}: {exc}") from exc
        return count

    def _preflight(self, inp: dict) -> bool:
        """Validate local sources and model settings without writing or submitting."""
        self._validate_source(inp)
        if inp.get("asset_path") is not None:
            from .funcs.load.asset_import import check_glb
            check_glb(paths.resolve_input_path(inp["asset_path"]))
            return False
        if inp.get("spec") is not None or inp.get("compose") is not None:
            return False
        from .funcs.model.generate_object import model_inputs
        _, settings = model_inputs(self.model, inp)
        self.model.validate_settings(**settings)
        return True

    def run(self, inp: dict) -> dict:
        """Write one asset and return its glb_path, task identity and elapsed_sec.

        - image / image_path or prompt: use the injected model.
        - asset_path: copy a local GLB, including a catalogue download.
        - spec or compose: build named parts or combine an avatar with equipment.

        In per-game mode, asset_id also requests a three.js manifest entry.
        """
        source = inp.get("asset_path")
        spec = inp.get("spec")
        compose = inp.get("compose")
        self._validate_source(inp)
        code_input = spec is not None or compose is not None

        task_id = inp.get("task_id", f"task_{int(time.time())}")
        if self.output_dir is None:
            game_id = paths.infer_game_id(inp, fallback=self.default_game_id)
            task_dir = paths.task_output_dir(game_id, TASK_KIND, task_id, run_id=self.run_id)
            target = task_dir / GLB_FILENAME
        else:
            game_id = str(inp.get("game_id") or inp.get("game") or "")
            task_dir = self.output_dir
            target = task_dir / f"{task_id}.glb"

        started = time.perf_counter()
        if source is not None:
            from .funcs.load.asset_import import load_object

            result, metadata = load_object(inp, target)
        elif code_input:
            from .funcs.code.build_object import build_object

            result, metadata = build_object(inp, target)
        else:
            from .funcs.model.generate_object import generate_object

            result, metadata = generate_object(self.model, inp, target)

        result.update(
            task_id=task_id, game_id=game_id, task_kind=TASK_KIND,
            output_dir=str(task_dir), elapsed_sec=round(time.perf_counter() - started, 2),
        )
        if self.output_dir is not None:
            return result

        for key in ("asset_id", "asset_type", "forward_axis", "scale_hint_metres",
                    "verified_by", "notes"):
            if inp.get(key) is not None:
                metadata.setdefault(key, inp[key])
        paths.write_task_meta(task_dir, {**result, **metadata, "run_id": self.run_id})

        # Never import a failed spec, even when strict=False produced a preview.
        if inp.get("asset_id") and result.get("spec_ok", True):
            from .funcs.load.asset_import import import_asset

            imported = import_asset(
                game_id, task_id,
                asset_id=str(inp["asset_id"]),
                asset_type=str(metadata.get("asset_type") or "prop"),
                run_id=self.run_id,
                forward_axis=str(metadata.get("forward_axis") or ""),
                scale_hint_metres=metadata.get("scale_hint_metres"),
                verified_by=str(metadata.get("verified_by") or "heuristic"),
                notes=str(metadata.get("notes") or ""),
                project_hint=str(inp.get("project_hint") or ""),
                preview=bool(inp.get("preview", True)),
            )
            if result.get("warnings"):
                imported["warnings"] = result["warnings"] + imported.get("warnings", [])
            result.update(imported)
        return result

    def run_batch(self, inputs: list[dict]) -> list[dict]:
        """Run a list of input dicts sequentially and return results."""
        if callable(getattr(self.model, "validate_settings", None)):
            self.preflight_batch(inputs)
        return [self.run(inp) for inp in inputs]
