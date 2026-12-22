"""Generate planned scene props with Meshy or Tripo."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[4]
CACHE_DIR = REPO_ROOT / "test_data" / ".appearance_cache"

GAME_IDS: tuple[str, ...] = (
    "game_arcade_racer",
    "game_archer_explorer",
    "game_fps_pistol_arena",
    "game_sidescroll_brawler",
)

#: Face budget per role. Props are scenery seen at 10-30 m, a weapon fills
#: a third of the screen, a character is the thing the player stares at.
POLYCOUNT_BY_ROLE: dict[str, int] = {
    "prop": 30_000,
    "weapon": 40_000,
    "vehicle": 50_000,
    "avatar": 60_000,
}


# ── the plan ─────────────────────────────────────────────────────────────────
#
# Prompt-writing rules that actually changed the output, kept because they
# are the reusable part:
#
# * Name the *whole* object and say "complete" / "single object". The
#   services happily return a bust when the prompt names a character.
# * Say which way is up and how it stands. "standing upright" removes most
#   of the lying-on-its-side results.
# * Forbid what must not be in the mesh. A bow prompt without "no
#   character" returns an archer holding a bow about a third of the time.
# * For anything with moving parts, ask for the shell alone. "no wheels,
#   hollow open wheel arches" is the difference between a car that can
#   drive and a diecast model.

APPEARANCE_PLAN: dict[str, dict[str, Any]] = {
    # ── game_archer_explorer ────────────────────────────────────────────
    "explorer_bow": {
        "game": "game_archer_explorer",
        "role": "weapon",
        "subdir": "weapons",
        "asset_type": "prop",
        "height_metres": 1.05,
        "forward_axis": "+z",
        "prompt": (
            "A stylised fantasy recurve longbow standing vertically, carved "
            "dark walnut limbs with silver leaf inlay and faintly glowing "
            "teal runes along the grip, a single taut bowstring from tip to "
            "tip, one complete symmetrical object, no character, no arrow, "
            "game-ready asset on a plain background"
        ),
        "notes": (
            "Held in the left hand. Authored blade-plane in XY so the "
            "string runs along +Y; the runtime yaws it into the hand."
        ),
    },
    "explorer_sword": {
        "game": "game_archer_explorer",
        "role": "weapon",
        "subdir": "weapons",
        "asset_type": "prop",
        "height_metres": 1.0,
        "forward_axis": "+z",
        "prompt": (
            "A stylised fantasy longsword standing blade upward, straight "
            "double-edged polished steel blade with a central fuller, a "
            "swept crossguard set with a teal gem, leather-wrapped grip and "
            "a round pommel, one complete object, no hand, no scabbard, "
            "game-ready asset on a plain background"
        ),
        "notes": "New id: the orbiting sword used to be a procedural box stack.",
    },
    "explorer_pine": {
        "game": "game_archer_explorer",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 9.0,
        "forward_axis": "+z",
        "prompt": (
            "A stylised conifer pine tree, straight thick brown bark trunk "
            "rising into six layered tiers of dark blue-green needle "
            "foliage, complete unbroken conical silhouette, standing "
            "upright, low-poly game-ready environment asset"
        ),
        "notes": "Scattered by the hundreds, so the silhouette matters more than detail.",
    },
    "explorer_ruin": {
        "game": "game_archer_explorer",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 5.0,
        "forward_axis": "+z",
        "prompt": (
            "A ruined ancient stone archway, two weathered grey granite "
            "pillars carrying a cracked keystone arch, moss and ivy in the "
            "joints, rubble blocks around the base, standing upright, "
            "complete, game-ready environment asset"
        ),
        "notes": "Landmark prop; the arch has to be walk-through, not solid.",
    },
    "explorer_chest": {
        "game": "game_archer_explorer",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 0.85,
        "forward_axis": "+z",
        "prompt": (
            "A fantasy treasure chest, closed barrel-vaulted lid, dark oak "
            "planks bound with riveted brass bands, an ornate gold lock "
            "plate on the front face, complete single object, game-ready"
        ),
        "notes": "Pickup target. The lock plate identifies the front (+Z).",
    },
    "explorer_hero": {
        "game": "game_archer_explorer",
        "role": "avatar",
        "subdir": "avatars",
        "asset_type": "avatar",
        "height_metres": 1.78,
        "forward_axis": "+z",
        "prompt": (
            "A stylised fantasy ranger archer game character, full body from "
            "head to boots, standing upright in a relaxed A-pose with both "
            "arms lowered and held slightly away from the torso, empty open "
            "hands, symmetrical, hooded forest-green cloak over brown "
            "studded leather armour, belt pouches, tall laced boots, no "
            "weapons and no bow, complete closed mesh, clean topology, "
            "T-pose friendly proportions"
        ),
        "symmetry_mode": "on",
        "notes": (
            "A-pose on purpose: the runtime's autoRigHumanoid gate needs "
            "height/width >= 1.45, and the old explorer_ranger measured "
            "0.78 because it was reconstructed holding a bow."
        ),
    },
    # ── game_fps_pistol_arena ───────────────────────────────────────────
    "arena_pistol": {
        "game": "game_fps_pistol_arena",
        "role": "weapon",
        "subdir": "weapons",
        "asset_type": "prop",
        # A pistol's *height*, grip to sight rib. The FPS rescales weapons by
        # their measured barrel length anyway (see `modelLength` in
        # player.js), so this only has to be plausible rather than exact.
        "height_metres": 0.15,
        # Blank on purpose: the FPS loads weapons with `orient: false` and
        # derives facing from the vertices via `alignWeaponModel`, because a
        # quarter-turn guess whose losing side points the barrel at the
        # player's own face is not a guess worth making.
        "forward_axis": "",
        # Named, real, and *described*. The name alone carries most of the
        # weight with a text-to-3D model, but naming without describing
        # gives up control of the silhouette — and the silhouette is the
        # whole reason to pick a Desert Eagle: the slab slide and the
        # triangular shroud are recognisable at viewmodel distance where
        # fine detail is not.
        #
        # The old prompt asked for a "sci-fi handgun ... glowing cyan energy
        # cell", which is why it looked like a toy. Nothing about a made-up
        # gun constrains the generator, so it invents, and invented
        # mechanisms do not read as machined.
        "prompt": (
            "A Desert Eagle Mark XIX .50 AE semi-automatic pistol, large "
            "slab-sided rectangular slide, prominent triangular barrel "
            "shroud with a ventilated top rib, brushed stainless steel "
            "finish, black checkered grip panels, squared trigger guard, "
            "blade front sight and notched rear sight, ejection port on the "
            "right side, single complete solid object, realistic modern "
            "firearm, no hand, no holster, no ammunition, no loose "
            "magazine, hard-surface game-ready asset"
        ),
        "symmetry_mode": "off",
        "notes": (
            "Viewmodel; 20 cm from the camera for the whole match, so it "
            "gets the weapon texture budget (1536)."
        ),
    },
    "arena_rifle": {
        "game": "game_fps_pistol_arena",
        "role": "weapon",
        "subdir": "weapons",
        "asset_type": "prop",
        # Receiver to magazine floor.
        "height_metres": 0.24,
        "forward_axis": "",
        # The curved magazine is doing the work here. It is the one feature
        # that identifies an AK at a glance, so it is named first and the
        # wood furniture second; both survive being seen small, which is
        # the only test that matters for a viewmodel.
        "prompt": (
            "An AK-47 assault rifle, curved 30-round banana magazine, "
            "orange-brown wooden handguard, wooden pistol grip and fixed "
            "wooden stock, long gas tube above the barrel, slanted muzzle "
            "brake, front sight post on the gas block, stamped steel "
            "receiver with the charging handle on the right side, single "
            "complete solid object, realistic modern firearm, no hand, no "
            "sling, no bayonet, no ammunition, hard-surface game-ready asset"
        ),
        "symmetry_mode": "off",
        "notes": (
            "Fills the automatic slot. `player.js` already looked for this "
            "id, so nothing in gameplay changes when it is staged."
        ),
    },
    "arena_knife": {
        "game": "game_fps_pistol_arena",
        "role": "weapon",
        "subdir": "weapons",
        "asset_type": "prop",
        # Tip to pommel: a 7-inch blade on a 5-inch handle.
        "height_metres": 0.3,
        "forward_axis": "",
        # `alignWeaponModel` needs an elongated object to find an axis in,
        # and a knife is the most elongated thing in the game, so it passes
        # easily. What it must *not* have is a sheath: a blade inside a
        # scabbard is one fused lump with no discernible edge.
        "prompt": (
            "A US Navy SEAL fixed-blade combat knife, clip-point blade with "
            "a matte black non-reflective coating, partial saw serrations "
            "along the spine near the base, brushed steel crossguard, black "
            "textured rubber handle with deep finger grooves, lanyard hole "
            "through the pommel, single complete solid object, realistic, "
            "no sheath, no scabbard, no hand, hard-surface game-ready asset"
        ),
        "symmetry_mode": "off",
        "notes": (
            "Melee slot. No muzzle, no ammunition — see MELEE_PROFILE in "
            "player.js, which reuses the hitscan path at 2.2 m."
        ),
    },
    "arena_crate": {
        "game": "game_fps_pistol_arena",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 1.0,
        "forward_axis": "+z",
        "prompt": (
            "A military supply crate, closed cube, olive drab steel panels "
            "with reinforced corner brackets, recessed latches, a yellow "
            "and black hazard stripe across the lid, complete single "
            "object, game-ready"
        ),
        "notes": "Cover geometry — a cube box collider matches it exactly.",
    },
    "arena_pillar": {
        "game": "game_fps_pistol_arena",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 4.0,
        "forward_axis": "+z",
        "prompt": (
            "A sci-fi arena support pillar, tall octagonal brushed-metal "
            "column with vertical glowing cyan light strips, bolted base "
            "plate and a flared capital, standing upright, complete, "
            "game-ready environment asset"
        ),
        "notes": "Tall cover. Emissive strips carry the arena's colour key.",
    },
    # ── game_arcade_racer ───────────────────────────────────────────────
    "racer_car_body": {
        "game": "game_arcade_racer",
        "role": "vehicle",
        "subdir": "vehicles",
        "asset_type": "prop",
        # Not a real car's roof height: the shell is 3.8x longer than it is
        # tall, and this is the height that scales it to the 4.9 m x 2.15 m
        # footprint the game's chassis and wheelbase already assume.
        "height_metres": 1.28,
        # Deliberately blank, not "+z". A text-to-3D car arrives on an
        # arbitrary axis — this one came out lying along X — so any declared
        # forward axis is a guess, and a wrong guess is worse than none:
        # `orientModel` would apply it, `alignCarShell` would then measure
        # the already-turned mesh and apply its own correction, and the two
        # would compose into a car facing a third direction. Leaving it
        # empty makes `alignCarShell` the single owner of car orientation.
        "forward_axis": "",
        "prompt": (
            "A sleek arcade sports car body shell with no wheels, hollow "
            "open wheel arches, low wide mid-engine silhouette, glossy "
            "crimson paint with a black centre racing stripe, tinted "
            "windscreen and side glass, rear wing, front splitter, side "
            "air intakes, headlights and tail light bar, one complete "
            "object, absolutely no tyres and no rims, game-ready asset"
        ),
        "symmetry_mode": "on",
        "notes": (
            "SHELL ONLY. The wheels are racer_wheel instances parented to "
            "the vehicle's own pivots so they steer and spin; a fused car "
            "cannot do either, which is why the old racer_car looked like "
            "a diecast toy sliding across the track."
        ),
    },
    "racer_wheel": {
        "game": "game_arcade_racer",
        "role": "prop",
        "subdir": "vehicles",
        "asset_type": "prop",
        # Tyre diameter. Must equal 2 * TYRE_RADIUS in the game's
        # vehicle.js, which is also what the pivot heights and the rolling
        # rate are derived from. It was 0.9, matched to an oversized
        # placeholder torus rather than to the car.
        "height_metres": 0.68,
        # A wheel is a disc about its axle; the game applies the one
        # rotation it needs. Nothing here can be inferred from the mesh.
        "forward_axis": "",
        "prompt": (
            "A single sports car wheel, wide black racing tyre with a "
            "shallow tread pattern and a glossy sidewall, five-spoke "
            "polished silver alloy rim with a red brake caliper visible "
            "behind it, one complete object, nothing else, game-ready asset"
        ),
        "symmetry_mode": "on",
        "notes": (
            "Authored upright; the runtime rotates it onto the axle. "
            "height_metres is the tyre diameter."
        ),
    },
    "racer_palm": {
        "game": "game_arcade_racer",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 6.0,
        "forward_axis": "+z",
        "prompt": (
            "A tropical coconut palm tree, slender curved brown trunk with "
            "ringed bark, a full crown of eight long arching green fronds, "
            "two coconuts at the crown, complete unbroken silhouette, "
            "standing upright, game-ready environment asset"
        ),
        "notes": "Trackside scenery, read at speed — silhouette over detail.",
    },
    "racer_barrier": {
        "game": "game_arcade_racer",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 1.0,
        "forward_axis": "+z",
        "prompt": (
            "A race track safety barrier block, solid concrete slab with a "
            "sloped base and a flat top rail, alternating red and white "
            "chevron stripes on the front face, scuff marks, complete "
            "single object, game-ready"
        ),
        "notes": "Lines both track edges; the striped face must be the +Z face.",
    },
    "racer_gantry": {
        "game": "game_arcade_racer",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 7.0,
        "forward_axis": "+z",
        "prompt": (
            "A race circuit start and finish gantry arch, two white steel "
            "truss legs supporting a horizontal banner beam, chequered flag "
            "panel on the beam, a row of red starting lights underneath, "
            "standing upright, complete, game-ready environment asset"
        ),
        "notes": "Straddles the track at the start line; the beam clears 5 m.",
    },
    # ── game_sidescroll_brawler ─────────────────────────────────────────
    "brawler_dumpster": {
        "game": "game_sidescroll_brawler",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 1.3,
        "forward_axis": "+z",
        "prompt": (
            "An urban steel dumpster, closed flat lid, dented dark green "
            "painted panels, rust streaks, colourful graffiti tags on the "
            "long side, four small caster wheels, complete single object, "
            "game-ready"
        ),
        "notes": "Alley set dressing, seen from the side only.",
    },
    "brawler_streetlamp": {
        "game": "game_sidescroll_brawler",
        "role": "prop",
        "subdir": "props",
        "asset_type": "prop",
        "height_metres": 4.5,
        "forward_axis": "+z",
        "prompt": (
            "A city street lamp post, tall dark cast-iron pole on a fluted "
            "base, a single curved arm at the top carrying a glass "
            "cobra-head lantern housing, standing upright, complete, "
            "game-ready environment asset"
        ),
        "notes": "The lamp head is where the game parents its PointLight.",
    },
}


# ── generation ───────────────────────────────────────────────────────────────


def _build_model(provider: str, role: str, api_key: str | None):
    """Instantiate the requested backend, configured for appearance work."""

    provider = provider.lower()
    if provider == "meshy":
        from models.gen_3d_object.meshy_model import MeshyModel

        return MeshyModel(
            model_path="latest",
            device="cpu",
            api_key=api_key,
            cache_dir=str(CACHE_DIR),
            output_format="glb",
            # Standard, not lowpoly: the complaint is that the meshes look
            # cheap, and `lowpoly` is a stylisation, not a quality setting.
            low_poly=False,
            texture=True,
            enable_pbr=True,
            topology="triangle",
            should_remesh=True,
            # Text-to-3D preview geometry is untextured. Refine is what
            # separates "a grey blob of the right shape" from an asset.
            refine=True,
            timeout=1800,
            verbose=False,
        )
    if provider == "tripo":
        from models.gen_3d_object.tripo_model import TripoModel

        return TripoModel(
            model_path="v3.1",
            device="cpu",
            api_key=api_key,
            cache_dir=str(CACHE_DIR),
            texture=True,
            pbr=True,
            texture_quality="detailed",
            geometry_quality="detailed",
            low_poly=False,
            timeout=1800,
            verbose=False,
        )
    raise ValueError(
        f"provider={provider!r} is not one of 'meshy', 'tripo'. Both are "
        "appearance-grade; Tripo needs TRIPO_API_KEY, Meshy MESHY_API_KEY."
    )


def generate(
    asset_id: str,
    *,
    provider: str = "meshy",
    api_key: str | None = None,
    seed: int = 42,
    out_dir: Path | None = None,
) -> Path:
    """Generate one plan entry and return the GLB path.

    The file lands in ``out_dir`` (default ``test_data/.appearance_cache/
    generated``) and is *not* staged: generating and staging are separate
    so a bad result can be inspected and re-rolled with a new seed before
    it replaces a working asset.
    """

    spec = APPEARANCE_PLAN[asset_id]
    model = _build_model(provider, spec["role"], api_key)
    directory = Path(out_dir or CACHE_DIR / "generated")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{asset_id}.glb"

    kwargs: dict[str, Any] = {}
    if provider.lower() == "meshy" and spec.get("symmetry_mode"):
        kwargs["symmetry_mode"] = spec["symmetry_mode"]

    try:
        model.infer_and_save(
            None,
            output_path=str(target),
            seed=seed,
            decimation_target=POLYCOUNT_BY_ROLE[spec["role"]],
            prompt=spec["prompt"],
            **kwargs,
        )
        logger.info(
            "[appearance] %s via %s: %s", asset_id, provider, model.last_call_info
        )
    finally:
        model.unload()
    return target
