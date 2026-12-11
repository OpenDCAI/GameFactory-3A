"""Fetch the *environment* half of a scene: sky, IBL, ground, and VFX sprites.

``gen_3d_scene`` used to produce geometry and nothing else, which is why
every generated world looked like grey boxes under a flat blue clear
colour. A scene reads as real for three reasons, and only one of them is
geometry:

1. **Image-based lighting.** Without an environment map a PBR material
   has nothing to reflect and every surface reads as matte plastic. This
   is the single largest quality gap in a generated three.js scene.
2. **A sky that is not a colour.** ``scene.background = 0x87ceeb`` is the
   tell-tale of a generated game. An equirectangular photograph or HDRI
   costs one texture and fixes it.
3. **Surface texture.** A 200 m ground plane with a solid albedo has no
   scale cue, so the player cannot tell they are moving.

None of the three needs a generative model — they need *files*, and
three.js already ships a curated set of them under a permissive licence.
So this module is a catalogue, a cache, and a staging function, in the
same shape as ``operators/gen_3d_object/funcs/asset_pack.py`` and for the
same reason: the reusable part is the vetting, not the download.

Licence vetting (the part worth keeping)
----------------------------------------
* The ``equirectangular/*.hdr`` files in the three.js repository come
  from Poly Haven and are **CC0** — usable with no attribution.
* ``2294472375_24a3b8ef46_o.jpg`` is the public-domain sky photograph
  three.js uses in its own equirectangular examples.
* ``terrain/grasslight-big.jpg``, ``waternormals.jpg``,
  ``brick_diffuse.jpg``, ``disturb.jpg``, ``noise.png`` and the
  ``sprites/`` set ship under the three.js MIT licence.
* ``LittlestTokyo.glb`` is **CC-BY-4.0** and therefore carries a
  mandatory attribution string, recorded in the manifest entry so the
  game can display it. Anything more restrictive was rejected:
  DamagedHelmet (CC BY-NC), Duck (SCEA), Sponza (CryEngine).

Everything is staged straight into a game project's ``public/assets``
tree and registered in ``manifest.json``, because
``A3GameAssetLibrary`` already knows how to load ``hdr``, ``jpeg`` and
``png`` representations — the only thing it was missing was entries.

Usage::

    from operators.gen_3d_scene.funcs import scene_assets

    scene_assets.fetch_scene_assets()                    # all four games
    scene_assets.fetch_scene_assets(games=["game_archer_explorer"])
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import urllib.request
from pathlib import Path
from typing import Any, Iterable

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from operators.hf_asset import asset_source_url, download_hf_asset

# ── upstreams ────────────────────────────────────────────────────────────────

#: Pinned to a tag rather than ``dev``: an environment map that silently
#: changes shape between runs is a rendering bug that looks like a code bug.
_THREE_TAG = "r180"
_THREE = (
    f"https://raw.githubusercontent.com/mrdoob/three.js/{_THREE_TAG}/examples"
)

_MIT = "MIT (three.js examples)"
_CC0 = "CC0-1.0"
_SCENE_LIBRARY_REVISION = "461112fb912429bb844a4b2d03e2513d3137bc19"

#: The four games this repository generates. Kept explicit so a typo in a
#: game id fails loudly instead of silently staging nothing.
GAME_IDS: tuple[str, ...] = (
    "game_arcade_racer",
    "game_archer_explorer",
    "game_fps_pistol_arena",
    "game_sidescroll_brawler",
)


# ── catalogue ────────────────────────────────────────────────────────────────
#
# ``kind`` decides where the file lands and what manifest ``type`` and
# ``representation`` it gets:
#
#   environment -> public/assets/environments/  type=environment
#   texture     -> public/assets/textures/      type=texture
#   scene       -> public/assets/imported/scenes/ type=scene
#   source      -> download to the cache for use in its native format
#
# ``games`` is the default staging set; ``fetch_scene_assets`` narrows it.

SCENE_ASSETS: dict[str, dict[str, Any]] = {
    # ── image-based lighting ────────────────────────────────────────────
    "env_forest_sunrise": {
        "kind": "environment",
        "url": f"{_THREE}/textures/equirectangular/spruit_sunrise_1k.hdr",
        "licence": _CC0,
        "attribution": "Spruit Sunrise HDRI, Greg Zaal / Poly Haven, CC0.",
        "notes": (
            "Low sun through conifers. The reference IBL for the archer "
            "forest: warm rim light, cool sky fill, sun near the horizon "
            "so long shadows read correctly."
        ),
        "sun": {"elevation": 6.0, "azimuth": 160.0},
        "games": ("game_archer_explorer",),
    },
    "env_golden_sunset": {
        "kind": "environment",
        "url": f"{_THREE}/textures/equirectangular/venice_sunset_1k.hdr",
        "licence": _CC0,
        "attribution": "Venice Sunset HDRI, Greg Zaal / Poly Haven, CC0.",
        "notes": (
            "Open water at sunset. Wide unobstructed horizon and strong "
            "orange key — what an arcade racer wants, because specular "
            "streaks along a car body are the whole point of car paint."
        ),
        "sun": {"elevation": 4.0, "azimuth": 250.0},
        "games": ("game_arcade_racer",),
    },
    "env_stone_hall": {
        "kind": "environment",
        "url": f"{_THREE}/textures/equirectangular/royal_esplanade_1k.hdr",
        "licence": _CC0,
        "attribution": "Royal Esplanade HDRI, Andreas Mischok / Poly Haven, CC0.",
        "notes": (
            "Enclosed stone hall with skylights. Bright but bounded, so "
            "an arena keeps metal highlights without an outdoor sky "
            "leaking in above the walls."
        ),
        "games": ("game_fps_pistol_arena",),
    },
    "env_city_overpass": {
        "kind": "environment",
        "url": f"{_THREE}/textures/equirectangular/pedestrian_overpass_1k.hdr",
        "licence": _CC0,
        "attribution": (
            "Pedestrian Overpass HDRI, Andreas Mischok / Poly Haven, CC0."
        ),
        "notes": (
            "Overcast street under concrete. Flat top light and grey "
            "bounce, which is exactly the look a night-time brawler "
            "wants once its own lamp posts supply the contrast."
        ),
        "games": ("game_sidescroll_brawler",),
    },
    "env_quarry_noon": {
        "kind": "environment",
        "url": f"{_THREE}/textures/equirectangular/quarry_01_1k.hdr",
        "licence": _CC0,
        "attribution": "Quarry 01 HDRI, Greg Zaal / Poly Haven, CC0.",
        "notes": "Hard midday sun over rock. Kept as the neutral daylight option.",
        "games": (),
    },
    # ── sky backdrops (a picture, not a colour) ─────────────────────────
    "sky_equirect_day": {
        "kind": "texture",
        "url": f"{_THREE}/textures/2294472375_24a3b8ef46_o.jpg",
        "representation": "jpeg",
        "licence": "Public domain",
        "attribution": "Sky photograph, public domain, via three.js examples.",
        "notes": (
            "Equirectangular daytime sky with cumulus. Assign as "
            "`scene.background` with EquirectangularReflectionMapping to "
            "get clouds; the Sky shader alone never produces any."
        ),
        "games": GAME_IDS,
    },
    # ── surfaces ────────────────────────────────────────────────────────
    "tex_grass_ground": {
        "kind": "texture",
        "url": f"{_THREE}/textures/terrain/grasslight-big.jpg",
        "representation": "jpeg",
        "licence": _MIT,
        "attribution": "Grass terrain texture, three.js examples (MIT).",
        "notes": "Tiling grass albedo. Repeat 40-80x over a 200 m ground plane.",
        "games": ("game_archer_explorer",),
    },
    "tex_water_normals": {
        "kind": "texture",
        "url": f"{_THREE}/textures/waternormals.jpg",
        "representation": "jpeg",
        "licence": _MIT,
        "attribution": "Water normal map, three.js examples (MIT).",
        "notes": (
            "Tiling normal map. Two copies scrolling at different speeds "
            "and angles is the cheapest convincing water in three.js, and "
            "it needs no Water addon or render target."
        ),
        "games": ("game_archer_explorer",),
    },
    "tex_brick_wall": {
        "kind": "texture",
        "url": f"{_THREE}/textures/brick_diffuse.jpg",
        "representation": "jpeg",
        "licence": _MIT,
        "attribution": "Brick diffuse texture, three.js examples (MIT).",
        "notes": "Tiling brick albedo for arena and alley walls.",
        "games": ("game_fps_pistol_arena", "game_sidescroll_brawler"),
    },
    "tex_grain_noise": {
        "kind": "texture",
        "url": f"{_THREE}/textures/disturb.jpg",
        "representation": "jpeg",
        "licence": _MIT,
        "attribution": "Grain texture, three.js examples (MIT).",
        "notes": (
            "Greyscale grain. Used as a roughness/bump break-up layer so "
            "asphalt and stone stop reading as a single flat value."
        ),
        "games": GAME_IDS,
    },
    # ── VFX sprites ─────────────────────────────────────────────────────
    "spr_glow": {
        "kind": "texture",
        "url": f"{_THREE}/textures/sprites/circle.png",
        "representation": "png",
        "licence": _MIT,
        "attribution": "Circle sprite, three.js examples (MIT).",
        "notes": "Soft round alpha. Smoke, dust, magic motes, headlight bloom.",
        "games": GAME_IDS,
    },
    "spr_spark": {
        "kind": "texture",
        "url": f"{_THREE}/textures/sprites/spark1.png",
        "representation": "png",
        "licence": _MIT,
        "attribution": "Spark sprite, three.js examples (MIT).",
        "notes": "Hot four-point star. Tyre sparks, muzzle flash, arrow trail.",
        "games": GAME_IDS,
    },
    "spr_flare": {
        "kind": "texture",
        "url": f"{_THREE}/textures/lensflare/lensflare0.png",
        "representation": "png",
        "licence": _MIT,
        "attribution": "Lens flare sprite, three.js examples (MIT).",
        "notes": "Large soft flare. Sun sprite, boost flame core, lamp haze.",
        "games": GAME_IDS,
    },
    # ── open-source scene geometry ──────────────────────────────────────
    "scene_city_diorama": {
        "kind": "scene",
        "url": f"{_THREE}/models/gltf/LittlestTokyo.glb",
        "licence": "CC-BY-4.0",
        "attribution": (
            "Littlest Tokyo by Glen Fox, CC BY 4.0 "
            "(https://artstation.com/artwork/1AGwX)."
        ),
        "notes": (
            "Animated city diorama, 4.1 MB, authored ~250 units wide with "
            "its own animation clip. Attribution is MANDATORY under "
            "CC-BY-4.0 — display `attribution` in the credits HUD of any "
            "game that stages it. Scale to taste and park it behind the "
            "fog line; it is scenery, never collision."
        ),
        "forward_axis": "+z",
        "height_metres": 26.0,
        "games": (),
    },
    # Hugging Face catalog/scenes.jsonl at _SCENE_LIBRARY_REVISION.
    "abyssal-garden": {
        "kind": "source",
        "title": "Abyssal Garden",
        "format": "html",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-001",
        "hf": {
            "directory": "scenes/water-and-coasts/abyssal-garden",
            "filename": "index.html",
            "download_path": "scenes/water-and-coasts/abyssal-garden/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "ac151ea4a84092e529b98ac21feedc7905c170a7959f6bd6d829ef1b85e56767",
        },
        "licence": "MIT",
        "attribution": "Noniv",
        "tags": ("water-and-coasts",),
    },
    "fable-demo-tidebell": {
        "kind": "source",
        "title": "Tidebell",
        "format": "html",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-002",
        "hf": {
            "directory": "scenes/water-and-coasts/fable-demo-tidebell",
            "filename": "index.html",
            "download_path": "scenes/water-and-coasts/fable-demo-tidebell/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "f144b25700ad99f1e9faf830e9e469fd900e0c5a3fd0864ca98f21044b10457f",
        },
        "licence": "Apache-2.0",
        "attribution": "hahaliu1029 and contributors",
        "tags": ("water-and-coasts",),
    },
    "fable-demo-game": {
        "kind": "source",
        "title": "御剑采灵",
        "format": "html",
        "category": "fantasy-and-abstract",
        "delivery_type": "web",
        "source_id": "source-002",
        "hf": {
            "directory": "scenes/fantasy-and-abstract/fable-demo-game",
            "filename": "index.html",
            "download_path": "scenes/fantasy-and-abstract/fable-demo-game/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "6c25ca2569fe56e0fbc5353fab3e6af611c2575696cd13e97e1f090bd21a4844",
        },
        "licence": "Apache-2.0",
        "attribution": "hahaliu1029 and contributors",
        "tags": ("fantasy-and-abstract",),
    },
    "fable-demo-mothlight": {
        "kind": "source",
        "title": "Mothlight",
        "format": "html",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-002",
        "hf": {
            "directory": "scenes/urban/fable-demo-mothlight",
            "filename": "index.html",
            "download_path": "scenes/urban/fable-demo-mothlight/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "30ebd6bd9369c49d0e1dc12264b4a7a436d6fc83e4bb67eb8a9c46f8885d0130",
        },
        "licence": "Apache-2.0",
        "attribution": "hahaliu1029 and contributors",
        "tags": ("urban",),
    },
    "astra-mini-worlds-city": {
        "kind": "source",
        "title": "Manhattan",
        "format": "html",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-011",
        "hf": {
            "directory": "scenes/urban/astra-mini-worlds-city",
            "filename": "index.html",
            "download_path": "scenes/urban/astra-mini-worlds-city/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "264b180fa9716c65e6cf08615bb85d24a2340da5aa62fc281fbae517061e7228",
        },
        "licence": "MIT",
        "attribution": "greenwoodpro and contributors",
        "tags": ("urban",),
    },
    "astra-mini-worlds-forest": {
        "kind": "source",
        "title": "Forest Cabin",
        "format": "html",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-011",
        "hf": {
            "directory": "scenes/natural-landscapes/astra-mini-worlds-forest",
            "filename": "index.html",
            "download_path": "scenes/natural-landscapes/astra-mini-worlds-forest/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "f5358e559d61ea70c2408257bb5d707471eb60166f9e80da7c4c281bdfa39fb9",
        },
        "licence": "MIT",
        "attribution": "greenwoodpro and contributors",
        "tags": ("natural-landscapes",),
    },
    "astra-mini-worlds-sakura-town": {
        "kind": "source",
        "title": "Sakura Town",
        "format": "html",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-011",
        "hf": {
            "directory": "scenes/urban/astra-mini-worlds-sakura-town",
            "filename": "index.html",
            "download_path": "scenes/urban/astra-mini-worlds-sakura-town/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "77a18db421b4d07ff2f13066826d4703302742bedba4caab72aa2b30d06cb9f7",
        },
        "licence": "MIT",
        "attribution": "greenwoodpro and contributors",
        "tags": ("urban",),
    },
    "golden-gate-bridge": {
        "kind": "source",
        "title": "Golden Gate Bridge",
        "format": "zip",
        "category": "architecture",
        "delivery_type": "web",
        "source_id": "source-012",
        "hf": {
            "directory": "scenes/architecture/golden-gate-bridge",
            "filename": "source.zip",
            "download_path": "scenes/architecture/golden-gate-bridge/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "2ec0309cb1da966e7aeeb7f4ef8600fef0539416cca4d47cab585637b0cacaad",
        },
        "licence": "ISC",
        "attribution": "Chunhua Liao and contributors",
        "tags": ("architecture",),
        "archive_entry_path": "golden-gate-bridge-cf6491504aa053a171fd176994a495ebca4cec36/index.html",
    },
    "after-the-tide": {
        "kind": "source",
        "title": "After the Tide",
        "format": "html",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-016",
        "hf": {
            "directory": "scenes/water-and-coasts/after-the-tide",
            "filename": "Play_After_The_Tide.html",
            "download_path": "scenes/water-and-coasts/after-the-tide/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "8d1266093cbf1463394e932125cfa34359e5cdcdffce852978dd76ed9da350a6",
        },
        "licence": "MIT",
        "attribution": "MichaelCao1 and contributors",
        "tags": ("water-and-coasts",),
    },
    "fable-vs-opus-block-game": {
        "kind": "source",
        "title": "Fable vs Opus Block Game",
        "format": "zip",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-017",
        "hf": {
            "directory": "scenes/natural-landscapes/fable-vs-opus-block-game",
            "filename": "source.zip",
            "download_path": "scenes/natural-landscapes/fable-vs-opus-block-game/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "f31653c0ad343057f155eba256a2639b563f66b983d64ff7b3e16a64e95b5e27",
        },
        "licence": "MIT",
        "attribution": "ModelBehaviorYT and contributors",
        "tags": ("natural-landscapes",),
        "archive_entry_path": "fable-vs-opus-block-game-dea89e3e1c699099788c90604eabc121b11776b3/index.html",
    },
    "three-worlds-astra": {
        "kind": "source",
        "title": "Three Worlds · astra",
        "format": "html",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-018",
        "hf": {
            "directory": "scenes/natural-landscapes/three-worlds-astra",
            "filename": "astra.html",
            "download_path": "scenes/natural-landscapes/three-worlds-astra/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "485afe06b5483b96ea61678afc9e8ce164847d182837aad496f99606df683422",
        },
        "licence": "Apache-2.0",
        "attribution": "gilesknap and contributors",
        "tags": ("natural-landscapes",),
    },
    "three-worlds-qwen": {
        "kind": "source",
        "title": "Three Worlds · qwen",
        "format": "html",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-018",
        "hf": {
            "directory": "scenes/natural-landscapes/three-worlds-qwen",
            "filename": "qwen.html",
            "download_path": "scenes/natural-landscapes/three-worlds-qwen/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "a5ce9750ffe33397aaa06318c19fb211fe31b613efb66e0b2eeb0798cc62ad7c",
        },
        "licence": "Apache-2.0",
        "attribution": "gilesknap and contributors",
        "tags": ("natural-landscapes",),
    },
    "three-worlds-claude": {
        "kind": "source",
        "title": "Three Worlds · claude",
        "format": "html",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-018",
        "hf": {
            "directory": "scenes/natural-landscapes/three-worlds-claude",
            "filename": "claude.html",
            "download_path": "scenes/natural-landscapes/three-worlds-claude/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "62b8e4a9fb3a629a0e270eaed2389fcdb514d6923d03b73e321941c758a31abf",
        },
        "licence": "Apache-2.0",
        "attribution": "gilesknap and contributors",
        "tags": ("natural-landscapes",),
    },
    "voxelcraft-bridgemind": {
        "kind": "source",
        "title": "Voxelcraft · BridgeMind",
        "format": "html",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-031",
        "hf": {
            "directory": "scenes/natural-landscapes/voxelcraft-bridgemind",
            "filename": "index.html",
            "download_path": "scenes/natural-landscapes/voxelcraft-bridgemind/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "4cf48c51c47d65701543ffe7a39028dd36da6a8fa3f11932bbc2ab9d7182f0e1",
        },
        "licence": "MIT",
        "attribution": "BridgeMind and contributors",
        "tags": ("natural-landscapes",),
    },
    "qwen-backrooms": {
        "kind": "source",
        "title": "Qwen Backrooms",
        "format": "zip",
        "category": "interiors",
        "delivery_type": "web",
        "source_id": "source-032",
        "hf": {
            "directory": "scenes/interiors/qwen-backrooms",
            "filename": "source.zip",
            "download_path": "scenes/interiors/qwen-backrooms/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "220f8a5576a74e92afca2e43fc83462521b49fcb2aecbbe388f24fbf3404b35c",
        },
        "licence": "MIT",
        "attribution": "Fortyseven and contributors",
        "tags": ("interiors",),
        "archive_entry_path": "qwen38-backrooms-71728fe1a88ab6ad1ec1ee4d200d1f9016023bc4/index.html",
    },
    "blender-effort-still-life": {
        "kind": "scene",
        "title": "Lamp-lit Still Life",
        "format": "glb",
        "category": "still-life-and-objects",
        "delivery_type": "mesh",
        "source_id": "source-042",
        "hf": {
            "directory": "scenes/still-life-and-objects/blender-effort-still-life",
            "filename": "s1_v2.glb",
            "download_path": "scenes/still-life-and-objects/blender-effort-still-life/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "a4925e52656ac74857dc6ae9a634e71e6b41aa4da240a1021cdf7505fd2ea36b",
        },
        "licence": "CC-BY-4.0",
        "attribution": "Code Bear",
        "tags": ("still-life-and-objects",),
    },
    "blender-effort-floating-island": {
        "kind": "scene",
        "title": "Low-poly Floating Island",
        "format": "glb",
        "category": "fantasy-and-abstract",
        "delivery_type": "mesh",
        "source_id": "source-042",
        "hf": {
            "directory": "scenes/fantasy-and-abstract/blender-effort-floating-island",
            "filename": "s2_v2.glb",
            "download_path": "scenes/fantasy-and-abstract/blender-effort-floating-island/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "1799aef2999034bdef7c25acebc5be173914b80f93fc5f3814996796491b6626",
        },
        "licence": "CC-BY-4.0",
        "attribution": "Code Bear",
        "tags": ("fantasy-and-abstract",),
    },
    "blender-effort-neon-city": {
        "kind": "scene",
        "title": "Rainy Neon City",
        "format": "glb",
        "category": "urban",
        "delivery_type": "mesh",
        "source_id": "source-042",
        "hf": {
            "directory": "scenes/urban/blender-effort-neon-city",
            "filename": "s3_v2.glb",
            "download_path": "scenes/urban/blender-effort-neon-city/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "c7f1f42766a14b9be7dba4de87221b1b202164808cb322150f68ab180786a685",
        },
        "licence": "CC-BY-4.0",
        "attribution": "Code Bear",
        "tags": ("urban",),
    },
    "ideal-livingroom-s1635430184": {
        "kind": "source",
        "title": "IDEAL Living Room · s1635430184",
        "format": "blend",
        "category": "interiors",
        "delivery_type": "authoring",
        "source_id": "source-048",
        "hf": {
            "directory": "scenes/interiors/ideal-livingroom-s1635430184",
            "filename": "scene.blend",
            "download_path": "scenes/interiors/ideal-livingroom-s1635430184/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "6ae88586fe8da9a41b43e20972c221befb488707c885fd74fe837f318210beda",
        },
        "licence": "CC-BY-4.0",
        "attribution": "IDEAL-Benchmark maintainers",
        "tags": ("interiors",),
    },
    "scenario-splat-1lmvi8": {
        "kind": "source",
        "title": "Scenario 3D Collection · SPZ sample",
        "format": "spz",
        "category": "natural-landscapes",
        "delivery_type": "gaussian-splat",
        "source_id": "source-053",
        "hf": {
            "directory": "scenes/natural-landscapes/scenario-splat-1lmvi8",
            "filename": "output.spz",
            "download_path": "scenes/natural-landscapes/scenario-splat-1lmvi8/output.spz",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "b8529cc77da3216c366505c35442540ccb3cd0774e171cc9537e9527f2639353",
        },
        "licence": "CC-BY-4.0",
        "attribution": "Scenario",
        "tags": ("natural-landscapes",),
    },
    "abyssal-ocean": {
        "kind": "source",
        "title": "ABYSSAL · Spectral FFT Ocean",
        "format": "html",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-054",
        "hf": {
            "directory": "scenes/water-and-coasts/abyssal-ocean",
            "filename": "index.html",
            "download_path": "scenes/water-and-coasts/abyssal-ocean/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "db2849045aaeb5ff92cef9742a61a1954bd94468d49fa2d84715cd897d946d4e",
        },
        "licence": "MIT",
        "attribution": "squall01337",
        "tags": ("water-and-coasts",),
    },
    "sr-platform-scene-0001": {
        "kind": "source",
        "title": "SR Platform · Scene 0001",
        "format": "zip",
        "category": "industrial-and-transport",
        "delivery_type": "simulation",
        "source_id": "source-083",
        "hf": {
            "directory": "scenes/industrial-and-transport/sr-platform-scene-0001",
            "filename": "scene_0001.zip",
            "download_path": "scenes/industrial-and-transport/sr-platform-scene-0001/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "5b83a4a87e3e373fea96a0b9ce93a4b281c5f7419199a731ef004bc39bd15725",
        },
        "licence": "CC-BY-4.0",
        "attribution": "Strike Robot",
        "tags": ("industrial-and-transport",),
        "archive_entry_path": "scene.xml",
    },
    "scenesmith-room-042": {
        "kind": "source",
        "title": "SceneSmith Room 042",
        "format": "tar",
        "category": "interiors",
        "delivery_type": "simulation",
        "source_id": "source-047",
        "hf": {
            "directory": "scenes/interiors/scenesmith-room-042",
            "filename": "scene_042.tar",
            "download_path": "scenes/interiors/scenesmith-room-042/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "ec3e0080ca40b6115245196e3fe4dfbee5cb6cb19a930766a434800e7aa225cc",
        },
        "licence": "Apache-2.0",
        "attribution": "Nicholas Pfaff, Thomas Cohn, Sergey Zakharov, Rick Cory, Russ Tedrake",
        "tags": ("interiors",),
    },
    "lanterntown": {
        "kind": "scene",
        "title": "LanternTown",
        "format": "glb",
        "category": "urban",
        "delivery_type": "mesh",
        "source_id": "source-020",
        "hf": {
            "directory": "scenes/urban/lanterntown",
            "filename": "town_lo.glb",
            "download_path": "scenes/urban/lanterntown/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "646b51718e616338e0064c85a888649b3e8fdce2bb313969155c34e4fe5b1bef",
        },
        "licence": "MIT",
        "attribution": "Johnathon Selstad (zalo)",
        "tags": ("urban",),
    },
    "3dcodeverse-alpine-lake-shore": {
        "kind": "source",
        "title": "Alpine Lake Shore · 3DCodeVerse",
        "format": "html",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-062",
        "hf": {
            "directory": "scenes/water-and-coasts/3dcodeverse-alpine-lake-shore",
            "filename": "code.html",
            "download_path": "scenes/water-and-coasts/3dcodeverse-alpine-lake-shore/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "41562736ea4115d9856dfc2565361d80eeddd512b1af5a65a6a6b93170cf8e00",
        },
        "licence": "CC-BY-NC-SA-4.0",
        "attribution": "3DCodeVerse maintainers; source metadata credits Claude Fable 5 and curator yipeng",
        "tags": ("water-and-coasts",),
    },
    "a-town-made-of-paint": {
        "kind": "source",
        "title": "A Town Made of Paint",
        "format": "html",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-079",
        "hf": {
            "directory": "scenes/urban/a-town-made-of-paint",
            "filename": "van-goghs-town.original.html",
            "download_path": "scenes/urban/a-town-made-of-paint/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "fae8f5213a56e3b14fea3f5c43860f24896f539daf12874052560b2ed2cf12cd",
        },
        "licence": "MIT",
        "attribution": "petergpt and project contributors",
        "tags": ("urban",),
    },
    "awomo-gencase-1-variant-0033": {
        "kind": "source",
        "title": "Awomo SimDataEngine · GenCase 1 variant 0033",
        "format": "zip",
        "category": "interiors",
        "delivery_type": "simulation",
        "source_id": "source-060",
        "hf": {
            "directory": "scenes/interiors/awomo-gencase-1-variant-0033",
            "filename": "source.zip",
            "download_path": "scenes/interiors/awomo-gencase-1-variant-0033/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "e111f0013f146aeed4dc8cacb6359df10acf077afffa01a3c1a0f859ffc0e504",
        },
        "licence": "mixed",
        "attribution": "Awomo-SimDataEngine contributors; HSSD and SceneSmith upstream authors",
        "tags": ("interiors",),
        "archive_entry_path": "run/variants/GenCase_1__room/variant_0033/augmented.usda",
        "status": "partial-upstream-dependencies",
    },
    "sky-islands-starknightt": {
        "kind": "source",
        "title": "Sky Islands · StarKnightt",
        "format": "html",
        "category": "fantasy-and-abstract",
        "delivery_type": "web",
        "source_id": "source-025",
        "hf": {
            "directory": "scenes/fantasy-and-abstract/sky-islands-starknightt",
            "filename": "index.html",
            "download_path": "scenes/fantasy-and-abstract/sky-islands-starknightt/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "21d79d7add1386bd198451c7964c1bad56a77cedd246e5cd8ba3de84a62a0f44",
        },
        "licence": "author-permission-by-email",
        "attribution": "StarKnightt",
        "tags": ("fantasy-and-abstract",),
    },
    "forbidden-city-central-axis": {
        "kind": "source",
        "title": "紫禁城中轴",
        "format": "html",
        "category": "architecture",
        "delivery_type": "web",
        "source_id": "source-028",
        "hf": {
            "directory": "scenes/architecture/forbidden-city-central-axis",
            "filename": "index.html",
            "download_path": "scenes/architecture/forbidden-city-central-axis/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "762faac395048186bb9a2e792f5244814b5d01efb9c691657b5ddc66b7230ec7",
        },
        "licence": "author-permission-by-email",
        "attribution": "eric-thy",
        "tags": ("architecture",),
    },
    "fable-52-flight-sim": {
        "kind": "source",
        "title": "Fable 5.2 Flight Sim",
        "format": "zip",
        "category": "industrial-and-transport",
        "delivery_type": "web",
        "source_id": "source-036",
        "hf": {
            "directory": "scenes/industrial-and-transport/fable-52-flight-sim",
            "filename": "source.zip",
            "download_path": "scenes/industrial-and-transport/fable-52-flight-sim/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "071c520d256d63f8bfd08956513aa801677dfd54f3b0bd93cbadc8a73d56dbe0",
        },
        "licence": "author-permission-by-email",
        "attribution": "Para-FR",
        "tags": ("industrial-and-transport",),
        "archive_entry_path": "claude-fable-5.2-flight-sim-245b2ea6917bfb4dbd6150923367acaf9b2c1670/fable-5.2/index.html",
    },
    "ceba": {
        "kind": "source",
        "title": "CEBA",
        "format": "zip",
        "category": "fantasy-and-abstract",
        "delivery_type": "web",
        "source_id": "source-037",
        "hf": {
            "directory": "scenes/fantasy-and-abstract/ceba",
            "filename": "source.zip",
            "download_path": "scenes/fantasy-and-abstract/ceba/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "2e91a83137ec418074249cde9ea72fc5cc76b79f2dce33c43ea7b9e7eef6806b",
        },
        "licence": "author-permission-by-email",
        "attribution": "gavilanbe",
        "tags": ("fantasy-and-abstract",),
        "archive_entry_path": "ceba-ca478397f24cb03e4e89122a94b58b2119d156d4/index.html",
    },
    "argon-games": {
        "kind": "source",
        "title": "Argon Games",
        "format": "zip",
        "category": "mixed-collections",
        "delivery_type": "web",
        "source_id": "source-038",
        "hf": {
            "directory": "scenes/mixed-collections/argon-games",
            "filename": "source.zip",
            "download_path": "scenes/mixed-collections/argon-games/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "5b5a221fe6695ae2677afc50d7389face20127328f2b9861ae2cad3e8458c20f",
        },
        "licence": "author-permission-by-email",
        "attribution": "ammaarreshi",
        "tags": ("mixed-collections",),
        "archive_entry_path": "argon-games-82adb44ab894cfd1c790e35f0db64e2c1c8378da/argon-airspace/index.html",
    },
    "astra-night-market": {
        "kind": "source",
        "title": "Astra Night Market",
        "format": "blend",
        "category": "urban",
        "delivery_type": "authoring",
        "source_id": "source-039",
        "hf": {
            "directory": "scenes/urban/astra-night-market",
            "filename": "night_market.blend",
            "download_path": "scenes/urban/astra-night-market/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "b4ee0e1e97e401bd64def68c2dc096834e0a930e1a2b323fb821e7f4fd1f5447",
        },
        "licence": "author-permission-by-email",
        "attribution": "KostiKoNeuro",
        "tags": ("urban",),
    },
    "kimi-night-market": {
        "kind": "source",
        "title": "Kimi Night Market",
        "format": "blend",
        "category": "urban",
        "delivery_type": "authoring",
        "source_id": "source-039",
        "hf": {
            "directory": "scenes/urban/kimi-night-market",
            "filename": "night_market.blend",
            "download_path": "scenes/urban/kimi-night-market/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "196c26dc5029833f960e31d7ba8534b8ed70855394d0f77f9037331239e9a455",
        },
        "licence": "author-permission-by-email",
        "attribution": "KostiKoNeuro",
        "tags": ("urban",),
    },
    "3d-style-atlas": {
        "kind": "source",
        "title": "3D Style Atlas",
        "format": "zip",
        "category": "mixed-collections",
        "delivery_type": "web",
        "source_id": "source-040",
        "hf": {
            "directory": "scenes/mixed-collections/3d-style-atlas",
            "filename": "source.zip",
            "download_path": "scenes/mixed-collections/3d-style-atlas/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "597507caa1950aed3e429f2dff59532d4cb7574c3935d118aed7b67aaba1ce86",
        },
        "licence": "author-permission-by-email",
        "attribution": "az9713",
        "tags": ("mixed-collections",),
        "archive_entry_path": "fable-5.2-3d-animations-bc04e6f06a4bbb5ceca650aa3dd0a57539885cae/atlas/index.html",
    },
    "fallingwater-blender-astra": {
        "kind": "source",
        "title": "Fallingwater · Blender",
        "format": "blend",
        "category": "architecture",
        "delivery_type": "authoring",
        "source_id": "source-043",
        "hf": {
            "directory": "scenes/architecture/fallingwater-blender-astra",
            "filename": "Fallingwater_GPT-6-Astra.blend",
            "download_path": "scenes/architecture/fallingwater-blender-astra/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "ad7c3c3da52c347b48a67c44b29488ec0c76b016698b64eae5c5ac22a63f76fe",
        },
        "licence": "author-permission-by-email",
        "attribution": "Pat Simmons / AI for Mortals",
        "tags": ("architecture",),
    },
    "pat-studio-blender-astra": {
        "kind": "source",
        "title": "Pat Studio · Blender",
        "format": "blend",
        "category": "interiors",
        "delivery_type": "authoring",
        "source_id": "source-044",
        "hf": {
            "directory": "scenes/interiors/pat-studio-blender-astra",
            "filename": "Pat-Studio_GPT-6-Astra.blend",
            "download_path": "scenes/interiors/pat-studio-blender-astra/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "556f73d28d7059fffe5890b2eae8342ff2077bc3eec4c3debf7ccfef1af1a7f7",
        },
        "licence": "author-permission-by-email",
        "attribution": "Pat Simmons / AI for Mortals",
        "tags": ("interiors",),
    },
    "astra-room-high": {
        "kind": "source",
        "title": "Astra Room Test · high",
        "format": "blend",
        "category": "interiors",
        "delivery_type": "authoring",
        "source_id": "source-045",
        "hf": {
            "directory": "scenes/interiors/astra-room-high",
            "filename": "room-high.blend",
            "download_path": "scenes/interiors/astra-room-high/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "cfde5d0cfd24c068b7ff7732c6751edff6d7e551be3afa0c0a5f4a3d09101414",
        },
        "licence": "author-permission-by-email",
        "attribution": "Sushaanth Srinivasan",
        "tags": ("interiors",),
    },
    "jetis-factory-sketchup": {
        "kind": "source",
        "title": "Jetis 海产工厂数字孪生",
        "format": "skp",
        "category": "industrial-and-transport",
        "delivery_type": "authoring",
        "source_id": "source-046",
        "hf": {
            "directory": "scenes/industrial-and-transport/jetis-factory-sketchup",
            "filename": "model.skp",
            "download_path": "scenes/industrial-and-transport/jetis-factory-sketchup/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "bae564dd307d89c44f1d7eb3e427b7f60d49f6a3a6df81bb4d5ab537e48f171d",
        },
        "licence": "author-permission-by-email",
        "attribution": "bambssquad and collaborators",
        "tags": ("industrial-and-transport",),
    },
    "chamonix-mont-blanc-freeride": {
        "kind": "source",
        "title": "Chamonix · Mont Blanc Freeride",
        "format": "html",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-063",
        "hf": {
            "directory": "scenes/natural-landscapes/chamonix-mont-blanc-freeride",
            "filename": "index.html",
            "download_path": "scenes/natural-landscapes/chamonix-mont-blanc-freeride/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "fe47cc71904608081e787c13f383f61a25562a359fdda9c582857e2937723792",
        },
        "licence": "author-permission-by-email",
        "attribution": "techkwon",
        "tags": ("natural-landscapes",),
    },
    "moonstruck": {
        "kind": "source",
        "title": "MOONSTRUCK",
        "format": "zip",
        "category": "fantasy-and-abstract",
        "delivery_type": "web",
        "source_id": "source-068",
        "hf": {
            "directory": "scenes/fantasy-and-abstract/moonstruck",
            "filename": "source.zip",
            "download_path": "scenes/fantasy-and-abstract/moonstruck/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "b727b4ed79b880bff940fc399ceb328ef20672a7872e861d06cf967d749ae3b5",
        },
        "licence": "author-permission-by-email",
        "attribution": "piyushpradhan",
        "tags": ("fantasy-and-abstract",),
        "archive_entry_path": "3d-experiment-kimi-k3-9b51ba108c2a39fc6d3c8ef13748fd61364c84e1/index.html",
    },
    "above-the-desk": {
        "kind": "source",
        "title": "书桌之上",
        "format": "zip",
        "category": "interiors",
        "delivery_type": "web",
        "source_id": "source-069",
        "hf": {
            "directory": "scenes/interiors/above-the-desk",
            "filename": "source.zip",
            "download_path": "scenes/interiors/above-the-desk/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "6f7e1b6b1e1d2ade4b01210f63618dee5a334cd84ac4cef89a79506c4214e81c",
        },
        "licence": "author-permission-by-email",
        "attribution": "wh1tzz",
        "tags": ("interiors",),
        "archive_entry_path": "above-the-desk-babd940dbe4234cfa4cba9362dbce2519d730471/index.html",
    },
    "image2world-demo-office": {
        "kind": "source",
        "title": "Image2World · Demo Office",
        "format": "spz",
        "category": "interiors",
        "delivery_type": "gaussian-splat",
        "source_id": "source-072",
        "hf": {
            "directory": "scenes/interiors/image2world-demo-office",
            "filename": "0-world-500k.spz",
            "download_path": "scenes/interiors/image2world-demo-office/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "cea4dc4efd9c5b9d8474c1597358e777f44ea1f0efd0c806b6a42821265719b5",
        },
        "licence": "author-permission-by-email",
        "attribution": "Tingde Liu and contributors",
        "tags": ("interiors",),
    },
    "pine-hollow": {
        "kind": "source",
        "title": "Pine Hollow",
        "format": "html",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-074",
        "hf": {
            "directory": "scenes/natural-landscapes/pine-hollow",
            "filename": "index.html",
            "download_path": "scenes/natural-landscapes/pine-hollow/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "775fd431364a2ec3ec8af037a619a8221244f2bb5e898128c543a9d41ee5fca4",
        },
        "licence": "author-permission-by-email",
        "attribution": "loktar00",
        "tags": ("natural-landscapes",),
    },
    "lanternfall": {
        "kind": "source",
        "title": "LANTERNFALL",
        "format": "html",
        "category": "fantasy-and-abstract",
        "delivery_type": "web",
        "source_id": "source-076",
        "hf": {
            "directory": "scenes/fantasy-and-abstract/lanternfall",
            "filename": "index.html",
            "download_path": "scenes/fantasy-and-abstract/lanternfall/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "36c45d14c286a216ff3edc98f98d71db2b9b12316fc66aacf3e953c80d08378a",
        },
        "licence": "author-permission-by-email",
        "attribution": "loktar00",
        "tags": ("fantasy-and-abstract",),
    },
    "nju-xianlin-campus": {
        "kind": "source",
        "title": "南京大学仙林校区 · Blender v5.2",
        "format": "blend",
        "category": "architecture",
        "delivery_type": "authoring",
        "source_id": "source-077",
        "hf": {
            "directory": "scenes/architecture/nju-xianlin-campus",
            "filename": "xianlin-campus-v5.2.blend",
            "download_path": "scenes/architecture/nju-xianlin-campus/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "6a5854b1040dceefdabbd6e8e491463cca1e1cf31f742c9033b322cae407efb2",
        },
        "licence": "author-permission-by-email",
        "attribution": "super-xinz; © OpenStreetMap contributors",
        "tags": ("architecture",),
    },
    "room-studio": {
        "kind": "scene",
        "title": "书桌一角 · Room Studio",
        "format": "glb",
        "category": "interiors",
        "delivery_type": "mesh",
        "source_id": "source-078",
        "hf": {
            "directory": "scenes/interiors/room-studio",
            "filename": "room.glb",
            "download_path": "scenes/interiors/room-studio/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "aa7b6566a0172abeec73c1fbe4e4e3933590eeb13e06efcf42a70eb3e9747616",
        },
        "licence": "author-permission-by-email",
        "attribution": "magicyan418 and contributors",
        "tags": ("interiors",),
    },
    "mehmets-village": {
        "kind": "source",
        "title": "Mehmet’s Village",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-080",
        "hf": {
            "directory": "scenes/urban/mehmets-village",
            "filename": "source.zip",
            "download_path": "scenes/urban/mehmets-village/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "62ae324d61aa9beaa2abcb3da641dd8bfc8ed196bbe2d01ef7d9916039d8f004",
        },
        "licence": "author-permission-by-email",
        "attribution": "xenitV1",
        "tags": ("urban",),
        "archive_entry_path": "mehmet-3d-portfolio-1374093d49f67c8890a3f4200c1e0e78dff60d4e/index.html",
    },
    "mistfall-ridge": {
        "kind": "source",
        "title": "Mistfall Ridge · Pagoda City",
        "format": "html",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-081",
        "hf": {
            "directory": "scenes/urban/mistfall-ridge",
            "filename": "index.html",
            "download_path": "scenes/urban/mistfall-ridge/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "b3e505e30c3dff5d3857a54ba1a43890d81e7d676d33013dd8465208f7feba7e",
        },
        "licence": "author-permission-by-email",
        "attribution": "Wesche",
        "tags": ("urban",),
    },
    "voxelcraft-senko": {
        "kind": "source",
        "title": "Voxelcraft · Standalone HTML",
        "format": "html",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-082",
        "hf": {
            "directory": "scenes/natural-landscapes/voxelcraft-senko",
            "filename": "index.html",
            "download_path": "scenes/natural-landscapes/voxelcraft-senko/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "9345f2d795b9d45d25a195da6183e87b55d8177e1209059c3cb824df45ddefc2",
        },
        "licence": "author-permission-by-email",
        "attribution": "senko",
        "tags": ("natural-landscapes",),
    },
    "cineboard3d-plus-bridges-of-madison-county": {
        "kind": "source",
        "title": "The Bridges of Madison County · CineBoard3D++",
        "format": "zip",
        "category": "mixed-collections",
        "delivery_type": "authoring",
        "source_id": "source-057",
        "hf": {
            "directory": "scenes/mixed-collections/cineboard3d-plus-bridges-of-madison-county",
            "filename": "The Bridges of Madison County.zip",
            "download_path": "scenes/mixed-collections/cineboard3d-plus-bridges-of-madison-county/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "7dd4f77c96df35562b0556722df91271685979bc0abd1a7f89131335cdaa66d4",
        },
        "licence": "CC-BY-NC-4.0",
        "attribution": "EngineeringAI-LAB and original asset rights holders",
        "tags": ("mixed-collections",),
        "archive_entry_path": "The Bridges of Madison County/step_9.blend",
    },
    "cineboard3d-la-la-land": {
        "kind": "source",
        "title": "La La Land · CineBoard3D",
        "format": "blend",
        "category": "mixed-collections",
        "delivery_type": "authoring",
        "source_id": "source-058",
        "hf": {
            "directory": "scenes/mixed-collections/cineboard3d-la-la-land",
            "filename": "Lalaland.blend",
            "download_path": "scenes/mixed-collections/cineboard3d-la-la-land/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "95c5d22cdb9d09099e61368381420bbeec3de959c03396d2756977a6a865ad40",
        },
        "licence": "CC-BY-NC-4.0",
        "attribution": "EngineeringAI-LAB and original asset rights holders",
        "tags": ("mixed-collections",),
    },
    "simworld-tokyo-stylized-linux": {
        "kind": "source",
        "title": "Tokyo Stylized Environment · SimWorld Linux",
        "format": "pak",
        "category": "urban",
        "delivery_type": "simulation",
        "source_id": "source-059",
        "hf": {
            "directory": "scenes/urban/simworld-tokyo-stylized-linux",
            "filename": "pakchunk2007-Linux.pak",
            "download_path": "scenes/urban/simworld-tokyo-stylized-linux/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "ea9f84223dd3f2a8930f1d0f98b589a8d9e2f2fa6fed1445765dc30fd6d18bbf",
        },
        "licence": "publisher and component terms",
        "attribution": "SimWorld-AI and the original environment rights holders",
        "tags": ("urban",),
    },
    "imaginarium-layout-native-sample": {
        "kind": "source",
        "title": "Imaginarium · representative native scene",
        "format": "blend",
        "category": "interiors",
        "delivery_type": "authoring",
        "source_id": "source-071",
        "hf": {
            "directory": "scenes/interiors/imaginarium-layout-native-sample",
            "filename": "scene.blend",
            "download_path": "scenes/interiors/imaginarium-layout-native-sample/",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "b788b0672f7142c350a1e63b3d884648ecdadd69fafc0c58320da7e8f9da044e",
        },
        "licence": "publisher and component terms",
        "attribution": "Imaginarium authors and original asset rights holders",
        "tags": ("interiors",),
    },
    "athenaion-web": {
        "kind": "source",
        "title": "Athenaion",
        "format": "zip",
        "category": "architecture",
        "delivery_type": "web",
        "source_id": "source-004",
        "hf": {
            "directory": "scenes/architecture/athenaion-web",
            "filename": "scene.zip",
            "download_path": "scenes/architecture/athenaion-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "83d99cbc439bafce530347445588923e6bcf2dd1823d932f6e9c00e03371f618",
        },
        "licence": "MIT",
        "attribution": "Leon Lin",
        "tags": ("architecture",),
        "archive_entry_path": "index.html",
    },
    "factory-yard-web": {
        "kind": "source",
        "title": "Factory Yard",
        "format": "zip",
        "category": "industrial-and-transport",
        "delivery_type": "web",
        "source_id": "source-005",
        "hf": {
            "directory": "scenes/industrial-and-transport/factory-yard-web",
            "filename": "scene.zip",
            "download_path": "scenes/industrial-and-transport/factory-yard-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "c88f9b85147bccf108f05708bc3dbcd823c4c26f53d5a1e1c1b9f3cfb93adad5",
        },
        "licence": "MIT",
        "attribution": "Khalid Abdi and Tolga Cohce",
        "tags": ("industrial-and-transport",),
        "archive_entry_path": "index.html",
    },
    "laas-web": {
        "kind": "source",
        "title": "LAAS",
        "format": "zip",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-006",
        "hf": {
            "directory": "scenes/natural-landscapes/laas-web",
            "filename": "scene.zip",
            "download_path": "scenes/natural-landscapes/laas-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "70a99c10f6c3824e7f6a4ce7ab39b3d27006aadc2cd7121659c914f0a6f9b12d",
        },
        "licence": "MIT",
        "attribution": "Remi Sebastian Kits",
        "tags": ("natural-landscapes",),
        "archive_entry_path": "index.html",
    },
    "island-web": {
        "kind": "source",
        "title": "Island",
        "format": "zip",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-007",
        "hf": {
            "directory": "scenes/water-and-coasts/island-web",
            "filename": "scene.zip",
            "download_path": "scenes/water-and-coasts/island-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "2828d1fcf135a918f4d2d86aaf1424e3bb76fc0b163ada702c83d44dcad9ab63",
        },
        "licence": "MIT + CC0-1.0 + OFL-1.1",
        "attribution": "Prasenjit and the contributors in CREDITS.md",
        "tags": ("water-and-coasts",),
        "archive_entry_path": "index.html",
    },
    "luminous-lake-web": {
        "kind": "source",
        "title": "Luminous Lake",
        "format": "zip",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-008",
        "hf": {
            "directory": "scenes/water-and-coasts/luminous-lake-web",
            "filename": "scene.zip",
            "download_path": "scenes/water-and-coasts/luminous-lake-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "ed72377644d7a8fc1e802685c9c3cdc17799df451cee2798b9f4d5bac4816a9c",
        },
        "licence": "MIT",
        "attribution": "Bles Software",
        "tags": ("water-and-coasts",),
        "archive_entry_path": "index.html",
    },
    "fable51-worlds-kyoto-web": {
        "kind": "source",
        "title": "Fable51 Worlds · Kyoto Higashiyama",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-010",
        "hf": {
            "directory": "scenes/urban/fable51-worlds-kyoto-web",
            "filename": "scene.zip",
            "download_path": "scenes/urban/fable51-worlds-kyoto-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "9460f379028f154748f989e0fcdf1a506aca4463c2e87507dec3caa0bff1c4db",
        },
        "licence": "MIT + ODbL-1.0 and source data terms",
        "attribution": "PhiloLabs and OpenStreetMap contributors",
        "tags": ("urban",),
        "archive_entry_path": "index.html",
    },
    "solar-drift-web": {
        "kind": "source",
        "title": "Solar Drift",
        "format": "zip",
        "category": "industrial-and-transport",
        "delivery_type": "web",
        "source_id": "source-013",
        "hf": {
            "directory": "scenes/industrial-and-transport/solar-drift-web",
            "filename": "scene.zip",
            "download_path": "scenes/industrial-and-transport/solar-drift-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "b635b7e3e3b6a08b367bd5030f584e9e1c2b22505e1b89ce0d49797510bb8a13",
        },
        "licence": "MIT + CC0-1.0",
        "attribution": "Sourany Phomhome; ThreeUI and Poly Haven contributors",
        "tags": ("industrial-and-transport",),
        "archive_entry_path": "index.html",
    },
    "nightshift-fable-web": {
        "kind": "source",
        "title": "NIGHTSHIFT · Fable",
        "format": "zip",
        "category": "industrial-and-transport",
        "delivery_type": "web",
        "source_id": "source-014",
        "hf": {
            "directory": "scenes/industrial-and-transport/nightshift-fable-web",
            "filename": "scene.zip",
            "download_path": "scenes/industrial-and-transport/nightshift-fable-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "a23b86cf857484f5d344280c0efd26a72b813076a9fbeddfce6e6dd2be4b0df5",
        },
        "licence": "MIT + CC0-1.0 + OFL-1.1",
        "attribution": "EddizEge; see ASSETS.md",
        "tags": ("industrial-and-transport",),
        "archive_entry_path": "index.html",
    },
    "nightshift-carbon-web": {
        "kind": "source",
        "title": "NIGHTSHIFT · Carbon",
        "format": "zip",
        "category": "industrial-and-transport",
        "delivery_type": "web",
        "source_id": "source-015",
        "hf": {
            "directory": "scenes/industrial-and-transport/nightshift-carbon-web",
            "filename": "scene.zip",
            "download_path": "scenes/industrial-and-transport/nightshift-carbon-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "25fd1b8309ae5f245f4e2c757d3b7bf2d2ad01fa334314b609e1e1acb5851dbb",
        },
        "licence": "MIT + CC0-1.0",
        "attribution": "EddizEge and the contributors in ASSETS.md",
        "tags": ("industrial-and-transport",),
        "archive_entry_path": "index.html",
    },
    "four-elements-fable-web": {
        "kind": "source",
        "title": "4 Elements · Fable",
        "format": "zip",
        "category": "fantasy-and-abstract",
        "delivery_type": "web",
        "source_id": "source-019",
        "hf": {
            "directory": "scenes/fantasy-and-abstract/four-elements-fable-web",
            "filename": "scene.zip",
            "download_path": "scenes/fantasy-and-abstract/four-elements-fable-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "c49b9a2dba40bb0bee0c4c1ca5fa5f5cdf9ba7df6e8467013b96f56a6776c5bb",
        },
        "licence": "MIT",
        "attribution": "TheOrcDev and project contributors",
        "tags": ("fantasy-and-abstract",),
        "archive_entry_path": "index.html",
    },
    "walking-block-web": {
        "kind": "source",
        "title": "Walking Block",
        "format": "zip",
        "category": "fantasy-and-abstract",
        "delivery_type": "web",
        "source_id": "source-021",
        "hf": {
            "directory": "scenes/fantasy-and-abstract/walking-block-web",
            "filename": "scene.zip",
            "download_path": "scenes/fantasy-and-abstract/walking-block-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "cd9d6569b39e39f4fe59dce83cf09150f2e712ef3dbd55e3a3d38debea7b4673",
        },
        "licence": "MIT + CC-BY-4.0 + CC0-1.0",
        "attribution": "Leonxlnx; Scott Buckley and the Freesound contributors",
        "tags": ("fantasy-and-abstract",),
        "archive_entry_path": "index.html",
    },
    "within-web": {
        "kind": "source",
        "title": "WITHIN",
        "format": "zip",
        "category": "mixed-collections",
        "delivery_type": "web",
        "source_id": "source-023",
        "hf": {
            "directory": "scenes/mixed-collections/within-web",
            "filename": "scene.zip",
            "download_path": "scenes/mixed-collections/within-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "8d11fa0e85c561781fa1b9a13f6a54334af22be31ad6a29e6bf5977e5b400d50",
        },
        "licence": "MIT + per-asset licenses",
        "attribution": "fatasia and listed asset authors",
        "tags": ("mixed-collections",),
        "archive_entry_path": "index.html",
    },
    "sage-10k-glb-sample": {
        "kind": "source",
        "title": "NVIDIA SAGE-10k · GLB sample",
        "format": "zip",
        "category": "interiors",
        "delivery_type": "simulation",
        "source_id": "source-049",
        "hf": {
            "directory": "scenes/interiors/sage-10k-glb-sample",
            "filename": "scene.zip",
            "download_path": "scenes/interiors/sage-10k-glb-sample/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "d1399f0bc74f176114001be0ed8a52bd14854ac039e69835149a397b67060e33",
        },
        "licence": "Apache-2.0",
        "attribution": "NVIDIA and SAGE authors, arXiv:2602.10116",
        "tags": ("interiors",),
        "archive_entry_path": "layout_84b703fb.glb",
    },
    "procthor-10k-validation-house": {
        "kind": "source",
        "title": "ProcTHOR-10K · Validation house",
        "format": "zip",
        "category": "interiors",
        "delivery_type": "simulation",
        "source_id": "source-051",
        "hf": {
            "directory": "scenes/interiors/procthor-10k-validation-house",
            "filename": "scene.zip",
            "download_path": "scenes/interiors/procthor-10k-validation-house/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "8a4ad68fd48e519926eda4c3fabdda17de987902c7c4f697067dcbe15a309afc",
        },
        "licence": "Apache-2.0",
        "attribution": "Allen Institute for AI and Deitke et al. (NeurIPS 2022)",
        "tags": ("interiors",),
        "archive_entry_path": "house.json",
    },
    "ccore-threejs-web": {
        "kind": "source",
        "title": "CCORE ThreeJS 3D Scenes · Sample",
        "format": "zip",
        "category": "still-life-and-objects",
        "delivery_type": "web",
        "source_id": "source-055",
        "hf": {
            "directory": "scenes/still-life-and-objects/ccore-threejs-web",
            "filename": "scene.zip",
            "download_path": "scenes/still-life-and-objects/ccore-threejs-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "50c2a8e19b1bbb131ae0e17587b8edbb7b2bbe81fffaeeb9208c407a140335b3",
        },
        "licence": "MIT",
        "attribution": "CCORE dataset authors",
        "tags": ("still-life-and-objects",),
        "archive_entry_path": "index.html",
    },
    "ccore-threejs-v2-web": {
        "kind": "source",
        "title": "CCORE ThreeJS 3D Scenes v2 · Sample",
        "format": "zip",
        "category": "still-life-and-objects",
        "delivery_type": "web",
        "source_id": "source-056",
        "hf": {
            "directory": "scenes/still-life-and-objects/ccore-threejs-v2-web",
            "filename": "scene.zip",
            "download_path": "scenes/still-life-and-objects/ccore-threejs-v2-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "9fcaa62fbd1d8bf4e9af7f97aa526570916dc9de840fa4c2ac0c1241ee235a8c",
        },
        "licence": "MIT",
        "attribution": "CCORE dataset authors",
        "tags": ("still-life-and-objects",),
        "archive_entry_path": "index.html",
    },
    "floating-island-city-web": {
        "kind": "source",
        "title": "Floating Island City",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-003",
        "hf": {
            "directory": "scenes/urban/floating-island-city-web",
            "filename": "scene.zip",
            "download_path": "scenes/urban/floating-island-city-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "a788b9a07d9d22d9693376e7b2ecd9288dbddfe6a5ca115785d6cfbf53219bd5",
        },
        "licence": "MIT",
        "attribution": "Cemalettin Durgun; see the third-party notices",
        "tags": ("urban",),
        "archive_entry_path": "scene/index.html",
    },
    "opencitymaker-web": {
        "kind": "source",
        "title": "OpenCityMaker",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-024",
        "hf": {
            "directory": "scenes/urban/opencitymaker-web",
            "filename": "scene.zip",
            "download_path": "scenes/urban/opencitymaker-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "f4b125175f11f49e4a2eeab7c708fd340da74f04d5b92e2b83f6487273e4c9dd",
        },
        "licence": "MIT",
        "attribution": "Derek Wang and project contributors",
        "tags": ("urban",),
        "archive_entry_path": "index.html",
    },
    "worldbycode-web": {
        "kind": "source",
        "title": "WorldByCode",
        "format": "zip",
        "category": "still-life-and-objects",
        "delivery_type": "web",
        "source_id": "source-027",
        "hf": {
            "directory": "scenes/still-life-and-objects/worldbycode-web",
            "filename": "scene.zip",
            "download_path": "scenes/still-life-and-objects/worldbycode-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "67fdde83af5946fa300549c15e02ec7626970021ed370997bb8d3290f468f026",
        },
        "licence": "MIT",
        "attribution": "alvin528 and project contributors",
        "tags": ("still-life-and-objects",),
        "archive_entry_path": "demo/index.html",
    },
    "autopolis-standalone-viewport": {
        "kind": "source",
        "title": "Autopolis · Standalone viewport",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-034",
        "hf": {
            "directory": "scenes/urban/autopolis-standalone-viewport",
            "filename": "scene.zip",
            "download_path": "scenes/urban/autopolis-standalone-viewport/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "92c0bbd091324a3e0117ed6bc24645edbb0b23e5be666eb6ad96e89c76d097cb",
        },
        "licence": "MIT",
        "attribution": "Steven Koehl and the Autopolis contributors",
        "tags": ("urban",),
        "archive_entry_path": "index.html",
    },
    "kiln-lagoon-sanctuary-web": {
        "kind": "source",
        "title": "Holodeck / Kiln · Lagoon Sanctuary",
        "format": "zip",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-041",
        "hf": {
            "directory": "scenes/water-and-coasts/kiln-lagoon-sanctuary-web",
            "filename": "scene.zip",
            "download_path": "scenes/water-and-coasts/kiln-lagoon-sanctuary-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "176b241143abad883325d97a98001bbc47f1f0876209a49cfb080ebe27013126",
        },
        "licence": "MIT + CC0-1.0",
        "attribution": "Instrukt Labs and the upstream Lagoon Sanctuary contributors",
        "tags": ("water-and-coasts",),
        "archive_entry_path": "index.html",
    },
    "impossible-spaces-web": {
        "kind": "source",
        "title": "Impossible Spaces",
        "format": "zip",
        "category": "fantasy-and-abstract",
        "delivery_type": "web",
        "source_id": "source-022",
        "hf": {
            "directory": "scenes/fantasy-and-abstract/impossible-spaces-web",
            "filename": "scene.zip",
            "download_path": "scenes/fantasy-and-abstract/impossible-spaces-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "2b5a5188211a676e6f58231910888d74408aeb50fd16421a563b97c868bab2a5",
        },
        "licence": "MIT + upstream component terms",
        "attribution": "Blendi and the sources credited by the project",
        "tags": ("fantasy-and-abstract",),
        "archive_entry_path": "index.html",
    },
    "painted-valley-web": {
        "kind": "source",
        "title": "Painted Valley",
        "format": "zip",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-066",
        "hf": {
            "directory": "scenes/natural-landscapes/painted-valley-web",
            "filename": "scene.zip",
            "download_path": "scenes/natural-landscapes/painted-valley-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "03767bc476ca54ccc31248c5bc59b5673fdb8b277f62119ec0cf8db9b0906743",
        },
        "licence": "MIT + component terms",
        "attribution": "Blendi and the contributors in LICENCE-NOTES.md",
        "tags": ("natural-landscapes",),
        "archive_entry_path": "index.html",
    },
    "coloured-pencil-web": {
        "kind": "source",
        "title": "Coloured Pencil",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-067",
        "hf": {
            "directory": "scenes/urban/coloured-pencil-web",
            "filename": "scene.zip",
            "download_path": "scenes/urban/coloured-pencil-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "600af778a7409a5a5ffe759a17fbe7d85d8c133bfa9a298f73ed53535a29acec",
        },
        "licence": "MIT + component terms",
        "attribution": "Blendi and the contributors in LICENCE-NOTES.md",
        "tags": ("urban",),
        "archive_entry_path": "index.html",
    },
    "infiniteworld-procedural-usd-sample": {
        "kind": "source",
        "title": "InfiniteWorld · Procedural USD sample",
        "format": "zip",
        "category": "interiors",
        "delivery_type": "simulation",
        "source_id": "source-061",
        "hf": {
            "directory": "scenes/interiors/infiniteworld-procedural-usd-sample",
            "filename": "scene.zip",
            "download_path": "scenes/interiors/infiniteworld-procedural-usd-sample/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "69cfdb747c97c9c8fb3553eb9f923a4ceaca4d6a36bbabeb742cfb26437a2220",
        },
        "licence": "CC-BY-4.0",
        "attribution": "InfiniteWorld authors and the ModelScope source dataset publishers",
        "tags": ("interiors",),
        "archive_entry_path": "60/60.usd",
    },
    "blameless-procedural-scene-web": {
        "kind": "source",
        "title": "Blameless · Procedural web scene",
        "format": "zip",
        "category": "industrial-and-transport",
        "delivery_type": "web",
        "source_id": "source-075",
        "hf": {
            "directory": "scenes/industrial-and-transport/blameless-procedural-scene-web",
            "filename": "scene.zip",
            "download_path": "scenes/industrial-and-transport/blameless-procedural-scene-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "9d3cb1ff1a607a1abf262f23b277c5b0b0e6d5f6cc59ea4eefb77c242401adda",
        },
        "licence": "MIT",
        "attribution": "Petyok and the upstream contributors",
        "tags": ("industrial-and-transport",),
        "archive_entry_path": "index.html",
    },
    "dark-strands-web": {
        "kind": "source",
        "title": "Dark Strands",
        "format": "zip",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-009",
        "hf": {
            "directory": "scenes/natural-landscapes/dark-strands-web",
            "filename": "scene.zip",
            "download_path": "scenes/natural-landscapes/dark-strands-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "d7b802c87a6c738aaa26a4d6b3ede30e0ce53ec4f686a38b612c4dab5043a169",
        },
        "licence": "MIT + Apache-2.0 + CC0-1.0 + CC-BY-4.0",
        "attribution": "Victor Zakharov and the contributors in THIRD-PARTY-NOTICES.md",
        "tags": ("natural-landscapes",),
        "archive_entry_path": "index.html",
    },
    "molmospaces-ithor-mjcf-sample": {
        "kind": "source",
        "title": "MolmoSpaces · iTHOR MuJoCo sample",
        "format": "zip",
        "category": "interiors",
        "delivery_type": "simulation",
        "source_id": "source-050",
        "hf": {
            "directory": "scenes/interiors/molmospaces-ithor-mjcf-sample",
            "filename": "scene.zip",
            "download_path": "scenes/interiors/molmospaces-ithor-mjcf-sample/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "99ba657d235a98fa4e160c9cf42575ec6128d406b56a07ed916264b16595a025",
        },
        "licence": "CC-BY-4.0",
        "attribution": "Ai2, the MolmoSpaces authors, and the iTHOR asset contributors",
        "tags": ("interiors",),
        "archive_entry_path": "scenes/ithor/FloorPlan1_physics.xml",
    },
    "temple-of-heaven-web": {
        "kind": "source",
        "title": "天坛祈年殿 · Temple of Heaven",
        "format": "zip",
        "category": "architecture",
        "delivery_type": "web",
        "source_id": "source-029",
        "hf": {
            "directory": "scenes/architecture/temple-of-heaven-web",
            "filename": "scene.zip",
            "download_path": "scenes/architecture/temple-of-heaven-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "78ea52cd33abcf624c776ee0409e96116f414b8f279b5e65b769543c66f01997",
        },
        "licence": "Author email permission; upstream component terms",
        "attribution": "Bill-666code and the upstream project authors",
        "tags": ("architecture",),
        "archive_entry_path": "index.html",
    },
    "dustfall-web": {
        "kind": "source",
        "title": "Dustfall",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-035",
        "hf": {
            "directory": "scenes/urban/dustfall-web",
            "filename": "scene.zip",
            "download_path": "scenes/urban/dustfall-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "fa06a2f67be5274347bf887a3b7dff71acfd2346407d3ae9063b589a89c7fbdc",
        },
        "licence": "Author email permission + CC0-1.0 credited art",
        "attribution": "webKing021 and the artists credited by the upstream project",
        "tags": ("urban",),
        "archive_entry_path": "index.html",
    },
    "matrix-vibe-web": {
        "kind": "source",
        "title": "Matrix Vibe",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-065",
        "hf": {
            "directory": "scenes/urban/matrix-vibe-web",
            "filename": "scene.zip",
            "download_path": "scenes/urban/matrix-vibe-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "5248fd887ff93e0c87e203672eeaec3aacf20a6bdea25cdda7f3d9857a6e8b82",
        },
        "licence": "Author email permission; upstream component terms",
        "attribution": "Tornike Gomareli and the artists credited by the upstream project",
        "tags": ("urban",),
        "archive_entry_path": "index.html",
    },
    "pixel-dioramas-night-stall-web": {
        "kind": "source",
        "title": "Pixel Dioramas · 雨夜小吃摊",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-030",
        "hf": {
            "directory": "scenes/urban/pixel-dioramas-night-stall-web",
            "filename": "scene.zip",
            "download_path": "scenes/urban/pixel-dioramas-night-stall-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "591428108cbc756b65ce152502dedb81398367d0fe21edbf61801fdc3c6f45f8",
        },
        "licence": "Author email permission; upstream component terms",
        "attribution": "cola5939 and the upstream project authors",
        "tags": ("urban",),
        "archive_entry_path": "night-stall.html",
    },
    "flappy-anna-3d-web": {
        "kind": "source",
        "title": "Flappy Anna 3D",
        "format": "zip",
        "category": "natural-landscapes",
        "delivery_type": "web",
        "source_id": "source-033",
        "hf": {
            "directory": "scenes/natural-landscapes/flappy-anna-3d-web",
            "filename": "scene.zip",
            "download_path": "scenes/natural-landscapes/flappy-anna-3d-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "c448e9719225bd157bc6359e7821c9b0ce887b426e723efb68674905dff61b85",
        },
        "licence": "Author email permission; upstream component terms",
        "attribution": "guiguan and the upstream project authors",
        "tags": ("natural-landscapes",),
        "archive_entry_path": "index.html",
    },
    "resin-island-diorama-web": {
        "kind": "source",
        "title": "Resin Island Diorama",
        "format": "zip",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-064",
        "hf": {
            "directory": "scenes/water-and-coasts/resin-island-diorama-web",
            "filename": "scene.zip",
            "download_path": "scenes/water-and-coasts/resin-island-diorama-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "511faa30d352424c56b44d8bcdc78a5f048ddebb057f805472f8654e918db2fe",
        },
        "licence": "Author email permission; upstream component terms",
        "attribution": "oscarqht; original prompt credited to @Saccc_c",
        "tags": ("water-and-coasts",),
        "archive_entry_path": "index.html",
    },
    "ai2-holodeck-house-sample": {
        "kind": "source",
        "title": "AI2 Holodeck · Official room sample",
        "format": "zip",
        "category": "interiors",
        "delivery_type": "simulation",
        "source_id": "source-052",
        "hf": {
            "directory": "scenes/interiors/ai2-holodeck-house-sample",
            "filename": "scene.zip",
            "download_path": "scenes/interiors/ai2-holodeck-house-sample/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "df7b6df141ee0e475ec16aa1319a14ee8b9ccfc18f60df325bb5b6c976c5633c",
        },
        "licence": "Author email permission; upstream Holodeck and Objathor component terms",
        "attribution": "Ai2, Yue Yang and the Holodeck authors",
        "tags": ("interiors",),
        "archive_entry_path": "house.json",
    },
    "summer-festival-web": {
        "kind": "source",
        "title": "Summer Festival",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-073",
        "hf": {
            "directory": "scenes/urban/summer-festival-web",
            "filename": "scene.zip",
            "download_path": "scenes/urban/summer-festival-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "86695b88307a3343578b51af963b62cf6dc015ab0932a60e08228fe87cd32f0f",
        },
        "licence": "MIT + embedded Mixamo animation terms",
        "attribution": "Prasenjit and the upstream contributors",
        "tags": ("urban",),
        "archive_entry_path": "index.html",
        "status": "runtime-check-pending",
    },
    "webgpu-world-island-web": {
        "kind": "source",
        "title": "WebGPU World · Island",
        "format": "zip",
        "category": "water-and-coasts",
        "delivery_type": "web",
        "source_id": "source-026",
        "hf": {
            "directory": "scenes/water-and-coasts/webgpu-world-island-web",
            "filename": "scene.zip",
            "download_path": "scenes/water-and-coasts/webgpu-world-island-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "d109551f6bfb4b1a4fc291fb0668cf86f2a7b39de741d69e1a577a5bd28847b0",
        },
        "licence": "MIT + author email permission + embedded component terms",
        "attribution": "Esteban Fuster Pozzi and the upstream asset contributors",
        "tags": ("water-and-coasts",),
        "archive_entry_path": "index.html",
    },
    "frosthollow-plow-web": {
        "kind": "source",
        "title": "Frosthollow Plow Co.",
        "format": "zip",
        "category": "urban",
        "delivery_type": "web",
        "source_id": "source-070",
        "hf": {
            "directory": "scenes/urban/frosthollow-plow-web",
            "filename": "scene.zip",
            "download_path": "scenes/urban/frosthollow-plow-web/scene.zip",
            "revision": _SCENE_LIBRARY_REVISION,
            "sha256": "05719068001a3bc62acf9124bd4bffed2eb896bedae5c1ac5bd9bf717fced41e",
        },
        "licence": "Author email permission; upstream component terms",
        "attribution": "enhen-x and the upstream project authors",
        "tags": ("urban",),
        "archive_entry_path": "index.html",
    },
}


# ── cache and download ───────────────────────────────────────────────────────

CACHE_DIR = (
    Path(__file__).resolve().parents[3] / "test_data" / ".scene_asset_cache"
)


def download(asset_id: str, cache_dir: Path | None = None) -> Path:
    """Fetch one catalogue file into the cache, or reuse what is there."""

    entry = SCENE_ASSETS[asset_id]
    directory = Path(cache_dir or CACHE_DIR)
    if "hf" in entry:
        source = entry["hf"]
        if entry["kind"] == "scene" and Path(source["filename"]).suffix.lower() != ".glb":
            raise ValueError(f"{asset_id}: the primary scene file must be a GLB")
        return download_hf_asset(asset_id, source, directory)

    directory.mkdir(parents=True, exist_ok=True)
    target = directory / entry["url"].rsplit("/", 1)[-1]
    if target.is_file() and target.stat().st_size > 0:
        return target
    request = urllib.request.Request(
        entry["url"], headers={"User-Agent": "3AGameFactory/1.0"}
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        payload = response.read()
    target.write_bytes(payload)
    return target


# ── project discovery and manifest surgery ───────────────────────────────────

OUTPUT_ROOT = Path(__file__).resolve().parents[3] / "test_data" / "outputs"

#: ``kind`` -> (public subdirectory, manifest ``type``).
_PLACEMENT: dict[str, tuple[str, str]] = {
    "environment": ("environments", "environment"),
    "texture": ("textures", "texture"),
    "scene": ("imported/scenes", "scene"),
}

_REPRESENTATION_BY_SUFFIX = {
    ".hdr": "hdr",
    ".exr": "exr",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".png": "png",
    ".webp": "webp",
    ".glb": "gltf_binary",
    ".gltf": "gltf_binary",
}


def find_projects(
    game_id: str, output_root: Path | None = None
) -> list[Path]:
    """Every generated Vite project of one game, newest run last.

    Resolved by globbing rather than concatenating, because a game may
    have several runs and each holds its own ``public/assets``.
    """

    root = Path(output_root or OUTPUT_ROOT) / game_id
    return sorted(
        manifest.parent.parent.parent
        for manifest in root.glob("*/mechanic/*/public/assets/manifest.json")
    )


def _artifact_id(asset_id: str, url_path: str) -> str:
    digest = hashlib.sha1(url_path.encode("utf-8")).hexdigest()[:6]
    return f"web_file_{asset_id}_{digest}"


def stage(
    project_dir: Path,
    asset_id: str,
    *,
    cache_dir: Path | None = None,
    replace_existing: bool = True,
) -> dict[str, Any]:
    """Copy one catalogue file into a project and register it.

    Returns ``{asset_id, artifact_id, url, path, staged}``. Registering
    is a manifest rewrite rather than an adapter call because these are
    not task outputs: they are third-party files with a licence, and the
    licence is the thing that has to survive into the project.
    """

    entry = SCENE_ASSETS[asset_id]
    kind = entry["kind"]
    if kind == "source":
        raise ValueError(f"{asset_id}: {entry['format']} is download-only. Use download(asset_id).")
    subdir, manifest_type = _PLACEMENT[kind]
    source = download(asset_id, cache_dir)
    representation = entry.get("representation") or _REPRESENTATION_BY_SUFFIX[
        source.suffix.lower()
    ]

    is_hf = "hf" in entry
    if is_hf:
        # Curated directories can each contain a file named model.glb.
        subdir = f"{subdir}/{asset_id}"

    assets_root = Path(project_dir) / "public" / "assets"
    destination = assets_root / subdir / source.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if replace_existing or not destination.is_file():
        shutil.copyfile(source, destination)

    url = "/assets/" + str(destination.relative_to(assets_root)).replace(
        "\\", "/"
    )
    artifact_id = _artifact_id(asset_id, f"/assets/{subdir}/" if is_hf else url)

    manifest_path = assets_root / "manifest.json"
    manifest = (
        json.loads(manifest_path.read_text("utf-8"))
        if manifest_path.is_file()
        else {
            "api_version": "v1",
            "assets": {},
            "backend": "web",
            "engine": "three_js",
            "manifest_version": 1,
        }
    )
    record: dict[str, Any] = {
        "animations": [],
        "artifact_id": artifact_id,
        "asset_id": asset_id,
        "attribution": entry["attribution"],
        "capabilities": {
            "animated": False,
            "collidable": False,
            "playable": False,
            "renderable": True,
            "skinned": False,
            "spawnable": kind == "scene",
        },
        "category": kind,
        "class": "Scene" if kind == "scene" else "Texture",
        "licence": entry["licence"],
        "notes": entry.get("notes", ""),
        "package_id": asset_id,
        "representation": representation,
        "source_url": asset_source_url(entry),
        "type": manifest_type,
        "url": url,
    }
    if entry.get("sun"):
        record["sun"] = dict(entry["sun"])
    if kind == "scene":
        forward_axis = entry.get("forward_axis", "" if is_hf else "+z")
        record["orientation"] = {
            "forward_axis": forward_axis,
            "runtime_forward_axis": "-z",
            "runtime_yaw_degrees": 180.0 if forward_axis else 0.0,
            "scale_hint_metres": float(entry.get("height_metres") or 0) or None,
            "up_axis": "+y",
            "verified_by": "declared" if forward_axis else "",
            "notes": record["notes"],
        }
    manifest.setdefault("assets", {})[artifact_id] = record
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", "utf-8"
    )
    return {
        "asset_id": asset_id,
        "artifact_id": artifact_id,
        "url": url,
        "path": str(destination),
        "bytes": destination.stat().st_size,
        "licence": entry["licence"],
        "staged": True,
    }


def fetch_scene_assets(
    games: Iterable[str] = (),
    assets: Iterable[str] = (),
    *,
    output_root: Path | None = None,
    cache_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Download the catalogue and stage it into every matching project.

    ``games`` and ``assets`` both narrow the work; empty means "the
    catalogue default" for URL entries. Hugging Face entries require
    explicit assets and games. Every generated project of a game is staged.
    """

    wanted_games = set(games)
    wanted_assets = set(assets)
    unknown = wanted_assets - set(SCENE_ASSETS)
    if unknown:
        raise KeyError(
            f"unknown scene assets {sorted(unknown)}; "
            f"catalogue has {sorted(SCENE_ASSETS)}"
        )
    download_only = sorted(
        asset_id for asset_id in wanted_assets if SCENE_ASSETS[asset_id]["kind"] == "source"
    )
    if download_only:
        raise ValueError(f"Download-only scene assets {download_only}. Use download(asset_id).")
    unknown_games = wanted_games - set(GAME_IDS)
    wants_hf = any("hf" in SCENE_ASSETS[asset_id] for asset_id in wanted_assets)
    if unknown_games and not wants_hf:
        raise KeyError(
            f"unknown games {sorted(unknown_games)}; expected {list(GAME_IDS)}"
        )
    if wants_hf and not wanted_games:
        raise ValueError("Specify games to stage Hugging Face scene assets")

    results: list[dict[str, Any]] = []
    for asset_id, entry in SCENE_ASSETS.items():
        if wanted_assets and asset_id not in wanted_assets:
            continue
        if wants_hf:
            targets = sorted(wanted_games)
        elif "hf" in entry:
            continue
        else:
            targets = [
                game for game in (entry["games"] or ())
                if not wanted_games or game in wanted_games
            ]
            if wanted_assets and wanted_games and not targets:
                targets = sorted(wanted_games)
        for game_id in targets:
            for project_dir in find_projects(game_id, output_root):
                record = stage(project_dir, asset_id, cache_dir=cache_dir)
                results.append(
                    {"game_id": game_id, "project": str(project_dir), **record}
                )
    return results


def attribution_lines(project_dir: Path) -> list[str]:
    """Attribution strings a staged project is required to display.

    CC-BY content is usable only while the credit travels with it, so the
    game needs a way to ask what it owes without re-reading the licence.
    """

    manifest_path = Path(project_dir) / "public" / "assets" / "manifest.json"
    if not manifest_path.is_file():
        return []
    manifest = json.loads(manifest_path.read_text("utf-8"))
    lines = []
    for entry in manifest.get("assets", {}).values():
        licence = str(entry.get("licence") or "")
        if licence.upper().startswith("CC-BY") and entry.get("attribution"):
            lines.append(str(entry["attribution"]))
    return sorted(set(lines))


if __name__ == "__main__":  # pragma: no cover - operator convenience
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", nargs="*", default=[])
    parser.add_argument("--assets", nargs="*", default=[])
    options = parser.parse_args()
    for row in fetch_scene_assets(options.games, options.assets):
        print(
            f"{row['game_id']:<24} {row['asset_id']:<20} "
            f"{row['bytes'] / 1024:>8.0f} KB  {row['url']}"
        )
