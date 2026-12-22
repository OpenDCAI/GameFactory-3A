"""Re-generate a scene's props with an appearance-grade backend (Meshy / Tripo).

Why this exists
---------------
TRELLIS.2 reconstructs *a* shape from *one* view, and on a 512-pixel
synthetic reference that is exactly what it does: the silhouette is right
and everything the camera could not see is guessed. Rendered in-game the
guess reads as holes — a ranger missing the back of the hood, a pistol
whose slide dissolves into the grip, pine trees with a bite taken out of
the canopy. No amount of relighting fixes a mesh that is not closed.

Meshy and Tripo are text-to-3D services with a *multi-view* prior and a
texture pass. For "make this prop look good" they are strictly better and
cost cents, so appearance work belongs here rather than in a second
reconstruction pass.

What it does **not** do
-----------------------
It does not invent new gameplay assets and it does not rename anything.
Every entry re-generates an ``asset_id`` a game already references, so the
game code needs no change to benefit — except for the three genuinely new
ids (``explorer_sword``, ``racer_car_body``, ``racer_wheel``), which exist
because a fused vehicle mesh cannot steer or spin and the fix is to ship
the shell and the moving part as separate assets.

The two facts glTF cannot carry are declared per entry, same as
``asset_pack.py``: ``forward_axis`` and ``height_metres``. A generated
mesh arrives normalised into a unit box, so without the second one every
prop is one metre tall.

Usage::

    from operators.gen_3d_scene.funcs import appearance_assets

    appearance_assets.upgrade_appearance()                  # everything
    appearance_assets.upgrade_appearance(
        assets=["arena_pistol"], provider="meshy")

    python -m operators.gen_3d_scene.funcs.appearance_assets \
        --games game_arcade_racer --workers 4

Credentials: ``MESHY_API_KEY`` or ``TRIPO_API_KEY``, read at the first
call. Nothing here spends a credit twice — the wrappers' own response
cache is pointed at ``test_data/.appearance_cache``, so a re-run with an
unchanged prompt is free.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import shutil
import sys
from pathlib import Path
from typing import Any, Iterable

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    __package__ = "operators.gen_3d_scene.funcs"

from .generate.appearance import (
    APPEARANCE_PLAN,
    CACHE_DIR as CACHE_DIR,
    GAME_IDS,
    POLYCOUNT_BY_ROLE as POLYCOUNT_BY_ROLE,
    REPO_ROOT,
    generate,
)
from .postprocess.glb import _glb_bounds, _glb_has_skin, optimise

logger = logging.getLogger(__name__)
OUTPUT_ROOT = REPO_ROOT / "test_data" / "outputs"


# ── staging ──────────────────────────────────────────────────────────────────


def find_projects(game_id: str, output_root: Path | None = None) -> list[Path]:
    root = Path(output_root or OUTPUT_ROOT) / game_id
    return sorted(
        manifest.parent.parent.parent
        for manifest in root.glob("*/mechanic/*/public/assets/manifest.json")
    )


def _artifact_id(asset_id: str, klass: str) -> str:
    import hashlib

    digest = hashlib.sha1(f"{asset_id}:{klass}".encode()).hexdigest()[:6]
    return f"web_{klass.lower()}_{asset_id}_{digest}"


#: Embedded texture budget per role, longest edge in pixels. A viewmodel
#: weapon fills a third of the screen and earns its detail; a tree does not.
TEXTURE_BUDGET_BY_ROLE: dict[str, int] = {
    # How close does the player's eye actually get? That is the only thing
    # that decides a texture budget, and it varies by more than an order of
    # magnitude across these roles. Measured on the pistol, at quality 92:
    # 2048 costs 6.2 MB, 1536 costs 1.0 MB, 1024 costs 0.5 MB.
    "prop": 1024,
    # A first-person view model is 20 cm from the camera and fills a quarter
    # of the screen for the entire match — it is the single most closely
    # inspected asset in any of these games. 1024 at quality 88 was what
    # made it look soft; 1536 at 92 is 2.25x the pixels for 1 MB, which is
    # the right end of that curve to sit on.
    "weapon": 1536,
    # The chase camera sits a few metres behind the car and the paint is the
    # showpiece, so it is worth more than scenery but far less than a gun.
    "vehicle": 1536,
    "avatar": 1024,
}


def stage(
    project_dir: Path,
    asset_id: str,
    glb: Path,
    *,
    keep_backup: bool = True,
    optimise_textures: bool = True,
) -> dict[str, Any]:
    """Replace one asset in a project and rewrite its manifest entry.

    An existing entry is *updated in place*, keeping its ``artifact_id``,
    so gameplay that already resolved that id keeps working. Bounds are
    recomputed because the runtime's height normalisation divides by the
    authored height, and a stale one silently rescales the prop.
    """

    spec = APPEARANCE_PLAN[asset_id]
    assets_root = Path(project_dir) / "public" / "assets"
    destination = assets_root / "imported" / spec["subdir"] / f"{asset_id}.glb"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if keep_backup and destination.is_file():
        backup = destination.with_suffix(".glb.trellis.bak")
        if not backup.exists():
            shutil.copyfile(destination, backup)
    shutil.copyfile(glb, destination)
    optimisation: dict[str, Any] = {"optimised": False, "reason": "skipped"}
    if optimise_textures:
        # Done on the staged copy, never on the cached generation: the
        # cache is the billed artefact and must stay byte-identical to
        # what the service returned.
        try:
            optimisation = optimise(
                destination,
                max_texture=TEXTURE_BUDGET_BY_ROLE[spec["role"]],
            )
        except Exception as error:  # noqa: BLE001 - decoration, not correctness
            logger.warning("[appearance] %s not optimised: %s", asset_id, error)
            shutil.copyfile(glb, destination)
            optimisation = {"optimised": False, "reason": str(error)}

    url = "/assets/" + str(destination.relative_to(assets_root)).replace("\\", "/")
    manifest_path = assets_root / "manifest.json"
    manifest = json.loads(manifest_path.read_text("utf-8"))
    assets = manifest.setdefault("assets", {})

    existing_key = next(
        (k for k, v in assets.items() if v.get("asset_id") == asset_id), None
    )
    skinned = _glb_has_skin(destination)
    klass = "SkinnedMesh" if skinned else "Group"
    key = existing_key or _artifact_id(asset_id, klass)
    entry = dict(assets.get(key) or {})

    bounds = _glb_bounds(destination)
    height_units = float(bounds["size"][1]) if bounds else 0.0

    entry.update(
        {
            "animations": entry.get("animations") or [],
            "artifact_id": key,
            "asset_id": asset_id,
            "capabilities": {
                "animated": bool(entry.get("animations")),
                "collidable": False,
                "playable": False,
                "renderable": True,
                "skinned": skinned,
                "spawnable": True,
            },
            "category": entry.get("category", ""),
            "class": klass,
            "package_id": asset_id,
            "representation": "gltf_binary",
            "type": spec["asset_type"],
            "url": url,
        }
    )
    if bounds:
        entry["bounds"] = bounds
    orientation = dict(entry.get("orientation") or {})
    orientation.update(
        {
            "accessor_height_units": round(height_units, 6) or orientation.get(
                "accessor_height_units", 1.0
            ),
            "forward_axis": spec["forward_axis"],
            "runtime_forward_axis": "-z",
            "runtime_yaw_degrees": 180.0,
            "pitch_offset_degrees": 0.0,
            "roll_offset_degrees": 0.0,
            "yaw_offset_degrees": 0.0,
            "pivot": "as_authored",
            "up_axis": "+y",
            "scale_hint_metres": float(spec["height_metres"]),
            "needs_vision_check": True,
            "verified_by": "heuristic",
            "notes": (
                f"Regenerated for appearance ({spec['role']}). {spec['notes']}"
            ),
        }
    )
    entry["orientation"] = orientation
    entry["generation"] = {
        "backend": "appearance_assets",
        "prompt": spec["prompt"],
        "role": spec["role"],
    }
    # A raw generated mesh has no skeleton; drop a stale rigging claim so
    # the runtime does not look for bones that are gone.
    if not skinned:
        entry.pop("rigging", None)
    assets[key] = entry
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", "utf-8"
    )
    return {
        "asset_id": asset_id,
        "artifact_id": key,
        "url": url,
        "path": str(destination),
        "bytes": destination.stat().st_size,
        "bounds": bounds,
        "skinned": skinned,
        "optimisation": optimisation,
    }


def upgrade_appearance(
    games: Iterable[str] = (),
    assets: Iterable[str] = (),
    *,
    provider: str = "meshy",
    api_key: str | None = None,
    seed: int = 42,
    workers: int = 4,
    output_root: Path | None = None,
    generate_only: bool = False,
) -> list[dict[str, Any]]:
    """Generate and stage every matching plan entry.

    Generation runs concurrently because the backends are network-bound
    task queues: eighteen serial jobs is an hour, four at a time is a
    quarter of that, and the services rate-limit long before four hurts.
    Staging is serialised — the manifests are shared files.
    """

    wanted_games = set(games)
    wanted_assets = set(assets)
    unknown = wanted_assets - set(APPEARANCE_PLAN)
    if unknown:
        raise KeyError(
            f"unknown assets {sorted(unknown)}; plan has {sorted(APPEARANCE_PLAN)}"
        )

    selected = [
        asset_id
        for asset_id, spec in APPEARANCE_PLAN.items()
        if (not wanted_assets or asset_id in wanted_assets)
        and (not wanted_games or spec["game"] in wanted_games)
    ]

    generated: dict[str, Path] = {}
    failures: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max(1, int(workers))) as pool:
        futures = {
            pool.submit(
                generate,
                asset_id,
                provider=provider,
                api_key=api_key,
                seed=seed,
            ): asset_id
            for asset_id in selected
        }
        for future in concurrent.futures.as_completed(futures):
            asset_id = futures[future]
            try:
                generated[asset_id] = future.result()
            except Exception as error:  # noqa: BLE001 - reported, not raised
                failures.append({"asset_id": asset_id, "error": str(error)})
                logger.error("[appearance] %s failed: %s", asset_id, error)

    results: list[dict[str, Any]] = [
        {"asset_id": row["asset_id"], "error": row["error"], "staged": False}
        for row in failures
    ]
    if generate_only:
        results.extend(
            {"asset_id": asset_id, "path": str(path), "staged": False}
            for asset_id, path in sorted(generated.items())
        )
        return results

    for asset_id, path in sorted(generated.items()):
        game_id = APPEARANCE_PLAN[asset_id]["game"]
        for project_dir in find_projects(game_id, output_root):
            record = stage(project_dir, asset_id, path)
            results.append(
                {
                    "game_id": game_id,
                    "project": str(project_dir),
                    "staged": True,
                    **record,
                }
            )
    return results


if __name__ == "__main__":  # pragma: no cover - operator convenience
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", nargs="*", default=[])
    parser.add_argument("--assets", nargs="*", default=[])
    parser.add_argument("--provider", default="meshy", choices=("meshy", "tripo"))
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--generate-only", action="store_true")
    options = parser.parse_args()

    rows = upgrade_appearance(
        options.games,
        options.assets,
        provider=options.provider,
        api_key=options.api_key,
        seed=options.seed,
        workers=options.workers,
        generate_only=options.generate_only,
    )
    for row in rows:
        if row.get("error"):
            print(f"FAIL {row['asset_id']}: {row['error']}")
        else:
            size = row.get("bounds", {}).get("size") if row.get("bounds") else None
            print(
                f"ok   {row['asset_id']:<20} {row.get('bytes', 0) / 1024:>8.0f} KB "
                f"size={size} {row.get('url', row.get('path', ''))}"
            )
