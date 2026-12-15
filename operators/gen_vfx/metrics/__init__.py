"""Read-only checks on a rendered effect: did every part of the tree take effect?"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

#: A three-second 768 x 768 clip that shows anything is far above this size.
MIN_VIDEO_BYTES = 2048


def _read_json(path_like: str | None) -> dict[str, Any] | None:
    if not path_like or not Path(path_like).is_file():
        return None
    try:
        value = json.loads(Path(path_like).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def evaluate(result: dict, task: dict) -> dict[str, Any]:
    """
    Score the artifacts of `GenVFXOperator`.

    Args:
        result: The operator's return dict. `video_path`, `report_path` and
            `tree_path` are read.
        task: The original task dict. Unused today, accepted for interface
            consistency.

    Returns:
        Flat, JSON-serializable metrics. `passed` means the engine rendered a
        video, no element was degraded and no code in the tree failed. It does
        not judge how the effect looks: review the video for that.
        `engine_note_count` counts fields the executor reported as not applied
        or approximated without calling the element degraded; read them in
        `report.json` (`engine_notes`).
    """
    video = result.get("video_path")
    video_bytes = Path(video).stat().st_size if video and Path(video).is_file() else 0
    report = _read_json(result.get("report_path"))
    tree = _read_json(result.get("tree_path"))
    if report is None:
        return {
            "task_id": result.get("task_id"),
            "rendered": video_bytes >= MIN_VIDEO_BYTES,
            "video_bytes": video_bytes,
            "passed": False,
            "error": f"report_path missing or unreadable: {result.get('report_path')!r}",
        }
    degraded = report.get("degraded") or []
    code_errors = report.get("code_errors") or []
    schema_notes = report.get("schema_notes")
    rendered = video_bytes >= MIN_VIDEO_BYTES
    return {
        "task_id": result.get("task_id"),
        "engine": report.get("engine"),
        "preset": report.get("preset"),
        "rendered": rendered,
        "video_bytes": video_bytes,
        "element_count": len(tree.get("elements", [])) if tree else 0,
        "degraded_count": len(degraded),
        "code_error_count": len(code_errors),
        "engine_note_count": len(report.get("engine_notes") or []),
        "schema_note_count": len(schema_notes) if schema_notes is not None else None,
        "passed": rendered and not degraded and not code_errors,
    }
