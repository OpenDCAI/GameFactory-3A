"""Check the structure of a saved mesh-edit artifact without re-running it."""
from __future__ import annotations

import json
from pathlib import Path


def _has_lists(value, *keys):
    return isinstance(value, dict) and all(isinstance(value.get(key), list) for key in keys)


def evaluate(result: dict, task: dict) -> dict:
    """Return a structural validity score, not a geometric quality score."""
    filename = result.get("edit_path")
    if not filename:
        return {"artifact_valid": 0.0, "error": "Missing edit_path"}
    try:
        data = json.loads(Path(filename).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"artifact_valid": 0.0, "error": str(exc)}

    operation = result.get("operation") or task.get("operation")
    valid = False
    if isinstance(data, dict):
        if operation == "sample_sections":
            valid = _has_lists(data.get("sections", data), "axes", "spans")
        elif operation == "replace_mesh_regions":
            patches = data.get("patches")
            valid = (
                _has_lists(data, "cut_mask") and _has_lists(data.get("body"), "vertices", "faces")
                and isinstance(patches, dict) and bool(patches)
                and all(_has_lists(patch, "vertices", "faces") for patch in patches.values())
            )
        elif operation in ("reconstruct_sections", "deform_mesh", "pose_mesh_part", "skin_mesh"):
            mesh = data.get("mesh", data) if operation == "reconstruct_sections" else data
            valid = _has_lists(mesh, "vertices", "faces")
    if not valid:
        return {"artifact_valid": 0.0, "error": f"Invalid artifact structure for {operation!r}"}
    return {"artifact_valid": 1.0}
