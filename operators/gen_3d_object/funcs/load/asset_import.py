"""Load an existing GLB or hand a task output to the three.js adapter.

A generated mesh only becomes part of a game once the engine adapter has
staged it and rewritten the runtime manifest, and that handover has three
rules that are easy to get wrong:

1. **Write a task output first.** The adapter's asset API consumes
   *repository task identities* — ``(game_id, run_id, task_kind, task_id)``
   plus an artifact key — not filesystem paths. That is what makes an
   import reproducible from a run directory, and why nothing here copies a
   file into ``public/`` itself.
2. **Declare the facing axis.** glTF cannot express it and the runtime
   cannot guess it, so an import that omits it gives a character even odds
   of running backwards. See
   ``agent_skills/asset_qa/3d_object/orientation_review.md``.
3. **Declare the real-world size.** A generated mesh is normalised into a
   unit box; ``scale_hint_metres`` is how a prop ends up prop-sized.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Mapping

from common import paths

TASK_KIND = "3d_object"


def find_project_file(
    game_id: str,
    run_id: str = paths.DEFAULT_RUN_ID,
    hint: str = "",
) -> Path | None:
    """Locate the generated Vite project's ``package.json`` for one game.

    Resolved rather than concatenated, so relocating the output root does
    not break asset import. ``hint`` is a ``mechanic/<task_id>`` relative
    path, for a run that produced more than one project.
    """

    run_root = paths.run_dir(game_id, run_id)
    if hint:
        candidate = run_root / hint / "package.json"
        return candidate if candidate.is_file() else None
    matches = sorted(run_root.glob("mechanic/*/package.json"))
    return matches[0] if matches else None


def check_glb(source: Path) -> None:
    """Check a local GLB without staging it."""
    from models.common.glb_utils import is_glb

    if source.suffix.lower() != ".glb":
        raise ValueError(f"Expected a .glb file, got {source}")
    with source.open("rb") as stream:
        header = stream.read(12)
    if not is_glb(header) or int.from_bytes(header[8:12], "little") != source.stat().st_size:
        raise ValueError(f"Invalid GLB header or file length: {source}")


def copy_glb(source: Path, target: Path) -> None:
    """Check the GLB header and copy the original without remeshing."""
    check_glb(source)
    if source.resolve() != target.resolve():
        shutil.copyfile(source, target)


def load_object(inp: dict, target: Path) -> tuple[dict, dict]:
    """Stage a local or previously downloaded GLB without running a model."""
    source = paths.resolve_input_path(inp["asset_path"])
    copy_glb(source, target)
    result = {"glb_path": str(target), "source": "asset"}
    metadata = {
        "asset_path": str(source),
        "verified_by": inp.get("verified_by") or "declared",
    }
    return result, metadata


def stage_task_output(
    game_id: str,
    task_id: str,
    artifact: Path,
    *,
    run_id: str = paths.DEFAULT_RUN_ID,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Write one GLB plus ``meta.json`` as a proper task output."""

    task_dir = paths.task_output_dir(
        game_id, TASK_KIND, task_id, run_id=run_id
    )
    target = task_dir / artifact.name
    copy_glb(artifact, target)
    paths.write_task_meta(
        task_dir,
        {
            "game_id": game_id,
            "run_id": run_id,
            "task_kind": TASK_KIND,
            "task_id": task_id,
            "glb_path": target.name,
            "bytes": target.stat().st_size,
            **dict(meta or {}),
        },
    )
    return {
        "game_id": game_id,
        "run_id": run_id,
        "task_kind": TASK_KIND,
        "task_id": task_id,
        "output_dir": str(task_dir),
        "glb_path": str(target),
    }


def import_asset(
    game_id: str,
    task_id: str,
    *,
    asset_id: str,
    asset_type: str = "prop",
    run_id: str = paths.DEFAULT_RUN_ID,
    forward_axis: str = "",
    scale_hint_metres: float | None = None,
    verified_by: str = "",
    notes: str = "",
    project_hint: str = "",
    preview: bool = True,
) -> dict[str, Any]:
    """Stage one task output into a game's three.js project.

    Returns ``{imported, backend_path, orientation, preview_sheet,
    warnings, errors}``. A missing project is reported, not raised: the
    task output is still on disk and can be imported once the mechanic
    task has produced somewhere to put it.
    """

    outcome: dict[str, Any] = {
        "imported": False,
        "backend_path": "",
        "orientation": {},
        "preview_sheet": "",
        "warnings": [],
        "errors": [],
    }
    project_file = find_project_file(game_id, run_id, project_hint)
    if project_file is None:
        outcome["errors"].append(
            f"No generated project found for {game_id}; the task output was "
            "written and can be imported once one exists"
        )
        return outcome

    from engine_adapters.three_js import ThreeClient

    orientation: dict[str, Any] = {}
    if forward_axis:
        orientation["forward_axis"] = forward_axis
        orientation["verified_by"] = verified_by or "declared"
    elif verified_by:
        orientation["verified_by"] = verified_by

    metadata: dict[str, Any] = {"asset_id": asset_id}
    if orientation:
        metadata["orientation"] = orientation
    if scale_hint_metres:
        metadata["scale_hint_metres"] = float(scale_hint_metres)
    if notes:
        metadata["notes"] = notes

    descriptor = {
        "game_id": game_id,
        "run_id": run_id,
        "task_kind": TASK_KIND,
        "task_id": task_id,
        "artifact_key": "glb_path",
    }
    with ThreeClient(str(project_file)) as client:
        result = client.assets.import_assets(
            [
                {
                    "path": descriptor,
                    "kind": str(asset_type or "prop").strip().lower(),
                    "options": {"metadata": metadata},
                }
            ]
        )

    outcome["project_file"] = str(project_file)
    diagnostics = list(result.get("diagnostics") or [])
    outcome["warnings"] = [
        str(row.get("message") or row)
        for row in diagnostics
        if isinstance(row, dict) and row.get("severity") == "warning"
    ]
    if not result.get("ok"):
        outcome["errors"] = [
            str(row.get("message") or row)
            for row in diagnostics
            if not isinstance(row, dict) or row.get("severity") != "warning"
        ] or ["Three.js asset import failed"]
        return outcome

    items = (result.get("data") or {}).get("items") or []
    first = items[0] if items and isinstance(items[0], dict) else {}
    outcome["imported"] = True
    outcome["backend_path"] = str(first.get("resource_id") or first.get("path") or "")
    outcome["orientation"] = orientation

    if preview:
        outcome["warnings"].append(
            "Orientation contact-sheet preview is not provided by simplified ThreeClient; verify in browser playtest."
        )
    return outcome
