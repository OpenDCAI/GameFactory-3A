"""Build a named GLB from a part spec or an avatar composition."""

from __future__ import annotations

import json
from pathlib import Path

from .code_asset import MESH_KIND, build_code_asset


def build_object(inp: dict, target: Path) -> tuple[dict, dict]:
    """Resolve optional attachments before checking and exporting a part spec."""
    spec = inp.get("spec")
    combined = None
    if inp.get("compose") is not None:
        from .code_asset_templates.human_template.combine import (
            combine_avatar, write_report,
        )

        directory = target.parent / f"{target.stem}_compose"
        config = dict(inp["compose"])
        config.setdefault("parts_dir", directory / "parts")
        combined = combine_avatar(**config)
        spec = combined["spec"]

    report = build_code_asset(
        spec, str(target), revise=inp.get("revise"), strict=bool(inp.get("strict", True))
    )
    generated_parts = [
        {"id": part["id"], "source": part["source"], "long_axis": part.get("long_axis")}
        for part in report["spec"]["parts"] if part.get("kind") == MESH_KIND
    ]
    result = {
        "glb_path": report["glb_path"],
        "source": "code_asset+generated" if generated_parts else "code_asset",
        "spec_ok": report["ok"],
        "gates": report["gates"],
        "triangles": report["triangles"],
        "bounds": report["bounds"],
        "part_ids": report["part_ids"],
        "generated_parts": generated_parts,
        "stop_reason": report["stop_reason"],
        "attempts": report["attempts"],
    }
    warnings = list(report["warnings"]) + [f"gate: {msg}" for msg in report["failures"]]
    if warnings:
        result["warnings"] = warnings
    if combined is not None:
        report_path = write_report(combined["report"], directory / "report.json")
        sockets_path = directory / "sockets.json"
        sockets_path.write_text(json.dumps(combined["report"]["sockets"], indent=2),
                                encoding="utf-8")
        result["compose"] = {**combined["report"], "report_path": report_path,
                             "sockets_path": str(sockets_path)}

    notes = f"Built from a spec: {report['subject']}."
    if generated_parts:
        names = ", ".join(part["id"] for part in generated_parts)
        notes += f" {len(generated_parts)} generated part(s): {names}."
    metadata = {
        "model": "code_asset",
        "spec": report["spec"],
        "asset_type": inp.get("asset_type") or report["spec"].get("asset_type") or "prop",
        "forward_axis": report["forward_axis"],
        "scale_hint_metres": report["scale_hint_metres"],
        "verified_by": "spec+generated" if generated_parts else "spec",
        "notes": inp.get("notes") or notes,
    }
    return result, metadata
