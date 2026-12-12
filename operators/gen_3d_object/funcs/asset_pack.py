"""Download reusable GLBs from source URLs or a curated Hugging Face Dataset.

three.js ships no models. The built-in entries cover a few common cases
with small, freely licensed files. Hugging Face object samples are
registered one per line in ``object_catalog.json`` and merged in below.

Each entry declares the two facts glTF cannot carry, both established by
rendering the model and looking at it (see
``agent_skills/asset_qa/3d_object/orientation_review.md``):

* ``forward_axis`` — the built-ins face **+Z** while the runtime treats -Z as
  forward, so all three need a 180° correction;
* ``height_metres`` — the Fox is authored 79 units tall and the ToyCar at
  1/10000 scale, so "as authored" is never a usable size.

Rejected after checking, because the reasoning is the reusable part:
DamagedHelmet (CC BY-NC), Duck (SCEA), Sponza (CryEngine) and the
Mixamo-derived characters on licence; Lantern (9.2 MB) and AntiqueCamera
(17 MB) on cost, being PBR showcase pieces with 4K atlases.
"""

from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Any, Iterable

from common import paths
from operators.hf_asset import (
    asset_source_url,
    download_hf_asset,
    load_catalog,
    merge_catalog,
)

from .asset_import import import_asset, stage_task_output

_THREE = "https://raw.githubusercontent.com/mrdoob/three.js/dev/examples/models"
_KHRONOS = (
    "https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets"
    "/main/Models"
)

#: asset_id -> everything needed to fetch, place and orient one model.
ASSET_PACK: dict[str, dict[str, Any]] = {
    "robot_expressive": {
        "url": f"{_THREE}/gltf/RobotExpressive/RobotExpressive.glb",
        "asset_type": "avatar",
        "forward_axis": "+z",
        "height_metres": 1.8,
        "licence": "CC0-1.0",
        "attribution": (
            "Robot Expressive by Tomas Laulhe (quaternius), CC0 1.0; "
            "modifications by Don McCurdy."
        ),
        "notes": "Eyes and visor on the +Z side.456 KB, 14 clips.",
        "games": (
            "game_fps_pistol_arena",
            "game_sidescroll_brawler",
            "game_archer_explorer",
        ),
    },
    "fox": {
        "url": f"{_KHRONOS}/Fox/glTF-Binary/Fox.glb",
        "asset_type": "prop",
        "forward_axis": "+z",
        "height_metres": 0.5,
        "licence": "CC0-1.0 (model), CC-BY-4.0 (rig and animation)",
        "attribution": (
            "Fox by PixelMannen, CC0 1.0; rig and animation by tomkranis, "
            "CC BY 4.0; glTF conversion by @AsoboStudio and @scurest, "
            "CC BY 4.0."
        ),
        "notes": "Snout points +Z, brush -Z. Authored 79 units tall.",
        "games": ("game_archer_explorer",),
    },
    "toy_car": {
        "url": f"{_KHRONOS}/ToyCar/glTF-Binary/ToyCar.glb",
        "asset_type": "prop",
        "forward_axis": "+z",
        "height_metres": 1.4,
        "licence": "CC0-1.0",
        "attribution": "Toy Car, public domain (CC0 1.0), Khronos Group.",
        "notes": (
            "Bonnet faces +Z. Scenery, not a drivable car: body and wheels "
            "are one fused mesh, so nothing can steer or spin."
        ),
        "games": ("game_arcade_racer",),
    },
}

#: One row per Hugging Face object sample, grouped by category.
OBJECT_CATALOG_PATH = Path(__file__).with_name("object_catalog.json")

_OBJECT_ROW_REQUIRED = {
    "type": str,
    "format": str,
    "filename": str,
    "revision": str,
    "asset_type": str,
    "forward_axis": str,
    "height_metres": (int, float),
    "licence": str,
    "attribution": str,
}
_OBJECT_ROW_OPTIONAL = {
    "repo_id": str,
    "scope": str,
    "sha256": str,
    "tags": list,
    "notes": str,
    "verified_by": str,
}


def _object_entry(category: str, row: dict[str, Any]) -> dict[str, Any]:
    """Expand one catalogue row; the Hub path is <category>/<type>/<id>."""

    asset_id = row["id"]
    if row["format"] != "glb" or Path(row["filename"]).suffix.lower() != ".glb":
        raise ValueError(f"{asset_id}: the primary object file must be a GLB")
    if row["forward_axis"] not in ("+x", "-x", "+y", "-y", "+z", "-z"):
        raise ValueError(f"{asset_id}: forward_axis must be a signed axis such as '+z'")
    if row["height_metres"] <= 0:
        raise ValueError(f"{asset_id}: height_metres must be positive")
    if not all(isinstance(tag, str) for tag in row.get("tags", [])):
        raise ValueError(f"{asset_id}: tags must be strings")
    scope = row.get("scope", "directory")
    if scope not in ("directory", "file"):
        raise ValueError(f"{asset_id}: scope must be 'directory' or 'file'")
    directory = f"{category}/{row['type']}/{asset_id}"
    source = {
        "directory": directory,
        "filename": row["filename"],
        "download_path": f"{directory}/{row['filename']}" if scope == "file" else f"{directory}/",
        "revision": row["revision"],
    }
    for key in ("sha256", "repo_id"):
        if key in row:
            source[key] = row[key]
    entry = {
        "hf": source,
        "category": category,
        "type": row["type"],
        "format": row["format"],
        "asset_type": row["asset_type"],
        "forward_axis": row["forward_axis"],
        "height_metres": row["height_metres"],
        "licence": row["licence"],
        "attribution": row["attribution"],
        "tags": tuple(row.get("tags", ())),
    }
    for key in ("notes", "verified_by"):
        if key in row:
            entry[key] = row[key]
    return entry


merge_catalog(
    ASSET_PACK,
    load_catalog(OBJECT_CATALOG_PATH, _OBJECT_ROW_REQUIRED, _OBJECT_ROW_OPTIONAL, _object_entry),
    OBJECT_CATALOG_PATH.name,
)

CACHE_DIR = paths.OUTPUT_ROOT.parent / ".asset_cache"


def download(asset_id: str, cache_dir: Path | None = None) -> Path:
    """Fetch one pack file into the cache, or reuse what is there."""

    entry = ASSET_PACK[asset_id]
    directory = Path(cache_dir or CACHE_DIR)
    if "hf" in entry:
        if Path(entry["hf"]["filename"]).suffix.lower() != ".glb":
            raise ValueError(f"{asset_id}: the primary object file must be a GLB")
        return download_hf_asset(asset_id, entry["hf"], directory)

    directory.mkdir(parents=True, exist_ok=True)
    target = directory / entry["url"].rsplit("/", 1)[-1]
    if target.is_file() and target.stat().st_size > 0:
        return target
    request = urllib.request.Request(
        entry["url"], headers={"User-Agent": "3AGameFactory/1.0"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        payload = response.read()
    target.write_bytes(payload)
    return target


def fetch_asset_pack(
    games: Iterable[str] = (),
    assets: Iterable[str] = (),
    *,
    run_id: str = paths.DEFAULT_RUN_ID,
    import_into_project: bool = True,
) -> list[dict[str, Any]]:
    """Stage legacy defaults, or explicitly selected HF assets in named games."""

    wanted_games = set(games)
    wanted_assets = set(assets)
    wants_hf = any("hf" in ASSET_PACK.get(asset_id, {}) for asset_id in wanted_assets)
    if wants_hf and not wanted_games:
        raise ValueError("Specify games to stage Hugging Face object assets")

    results: list[dict[str, Any]] = []
    for asset_id, entry in ASSET_PACK.items():
        if wanted_assets and asset_id not in wanted_assets:
            continue
        is_hf = "hf" in entry
        if wants_hf:
            targets = sorted(wanted_games)
        elif is_hf:
            continue
        else:
            targets = [
                game for game in entry["games"] if not wanted_games or game in wanted_games
            ]
        if not targets:
            continue
        source = download(asset_id)
        task_id = f"hf-asset-{asset_id}" if is_hf else f"asset-{asset_id.replace('_', '-')}"
        notes = entry.get("notes", "")
        verified_by = entry.get("verified_by", "declared" if is_hf else "agent_vision")
        for game_id in targets:
            staged = stage_task_output(
                game_id,
                task_id,
                source,
                run_id=run_id,
                meta={
                    "asset_id": asset_id,
                    "asset_type": entry["asset_type"],
                    "source_url": asset_source_url(entry),
                    "licence": entry["licence"],
                    "attribution": entry["attribution"],
                    "forward_axis": entry["forward_axis"],
                    "scale_hint_metres": entry["height_metres"],
                    "notes": notes,
                },
            )
            record = {"asset_id": asset_id, **staged}
            if import_into_project:
                record.update(
                    import_asset(
                        game_id,
                        task_id,
                        asset_id=asset_id,
                        asset_type=entry["asset_type"],
                        run_id=run_id,
                        forward_axis=entry["forward_axis"],
                        scale_hint_metres=entry["height_metres"],
                        verified_by=verified_by,
                        notes=notes,
                        preview=False,
                    )
                )
            results.append(record)
    return results
