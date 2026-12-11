# operators/

Task **operators** — one per asset-generation task type.

Each operator directory has a uniform layout:

```
operators/<task>/
├── __init__.py
├── operator.py       # Top-level class, e.g. Gen3DObjectOperator
├── funcs/            # Decoupled steps (one file per logical function)
└── metrics/          # Task-specific evaluation code
```

`metrics/` is co-located with each operator on purpose — the evaluation logic
is tightly coupled to that operator's outputs (e.g., CG needs temporal-consistency
metrics; 3D-object needs Chamfer + PBR checks; motion needs foot-skate + jerk).

## Operators

| Operator | Class | Description | Steps in `funcs/` |
|---|---|---|---|
| `gen_tpose_image` | `GenTPoseImageOperator` | Character image → T-pose RGBA, ready for rigging | `gen_tpose_image` |
| `gen_3d_object` | `Gen3DObjectOperator` | Generate a single 3D asset from image / text | `art_plan`, `asset_import`, `asset_pack`, `mesh_cleanup` |
| `gen_3d_scene` | `Gen3DSceneOperator` | Reconstruct a 3D scene from a reference image, or compose ground + placed objects | `scene_mask`, `points_to_mesh`, `build_scene_mesh`, `scene_assets`, `appearance_assets` |
| `gen_motion` | `GenMotionOperator` | Rig a character, generate or fetch a clip, and retarget it | `rig_character`, `generate_motion`, `fetch_motion`, `retarget_motion` |
| `gen_audio` | `GenAudioOperator` | Generate character dialogue and game sound effects | `generate_dialogue`, `generate_sound_effect`, `prepare_reference_audio`, `resample_audio` |
| `gen_cg_video` | `GenCGVideoOperator` | Generate CG / cutscene video | — |

`gen_motion` covers rigging, text-to-motion, library downloads, and retargeting
in one operator; `task_type` on the task selects the route, so there is no
separate `retarget` operator.

Two directories are reserved but not implemented yet — `operator.py` is empty in
both, so do not import them:

| Reserved | Intended scope | Current state |
|---|---|---|
| `process_input` | Parse text, preprocess image, extract character | Placeholder |
| `gen_ui` | HUD / front-end generation, with `agent/`, `prompts/`, `skills/` | Placeholder; the runnable UI path is `pipeline/code_gen/gen_ui/` |

Code generation for gameplay and UI has no operator layer: `pipeline/code_gen/gen_mechanic/`
and `pipeline/code_gen/gen_ui/` drive an agent against the engine adapters directly.

`metrics/` exposes a single `evaluate(result, task)` entry point per task and runs
without a model, weights, or a GPU. Only `gen_3d_scene` (boundary-edge ratio,
largest-component share, stretch p99) and `gen_motion` (rig, BVH, and retarget
artifact checks) are implemented; the remaining `metrics/` packages are empty
placeholders.

## Reusable assets from Hugging Face

`ASSET_PACK` in [asset_pack.py](gen_3d_object/funcs/asset_pack.py) is the index
for object GLBs. `SCENE_ASSETS` in [scene_assets.py](gen_3d_scene/funcs/scene_assets.py)
indexes scenery and supporting assets for three.js and the published Scene
Library entries. Add each curated asset to the catalogue that handles it.

The default Hugging Face Dataset is [czkk566/scene-library](https://huggingface.co/datasets/czkk566/scene-library).
Set `hf.repo_id` on a catalogue entry to use a different Dataset. The default
Dataset's `catalog/sources.jsonl` lists candidate sources. The published entries
from `catalog/scenes.jsonl` are synchronized into `SCENE_ASSETS` at a pinned
Dataset commit. Review the format, licence, attribution and any published status
before choosing an entry.

In the Dataset, place the files under
`<category>/<type>/<asset_id>/`, for example `foreground/tree/pine_01/`.
Include the primary file and `meta.json` with the source, licence, attribution,
dimensions and tags. Record the primary file's 64-character SHA-256 in
`meta.json` or in the catalogue entry's `hf.sha256`. The download must match
every recorded digest. For example, get the digest with
`(Get-FileHash -Algorithm SHA256 model.glb).Hash` in PowerShell.

Example `ASSET_PACK` entry for an asset that has been published:

```python
"pine_01": {
    "hf": {
        "directory": "foreground/tree/pine_01",
        "filename": "model.glb",
        # "revision": "<full Hugging Face commit SHA>",
    },
    "asset_type": "prop",
    "forward_axis": "+z",
    "height_metres": 8.0,
    "licence": "CC0-1.0",
    "attribution": "Example asset author",
    "tags": ("tree", "conifer"),
}
```

Use the asset's actual licence, attribution and dimensions. `revision` defaults
to `main`. Set it to a Dataset commit SHA for repeatable downloads. Scene
catalogue entries use `kind` in place of `asset_type`. The download follows
`hf.download_path` when specified. A file path selects the primary file and
its `meta.json`. A directory path selects that asset directory and its
companions. Entries that omit `download_path` select the asset directory.

Install `huggingface_hub` in the environment used to run the operator, then
request the chosen IDs. `download()` returns a path in the Hub cache. Use
`fetch_asset_pack()` for object task outputs and optional three.js import, or
`scene_assets.stage()` to register a scene asset in a particular three.js project.
Set `HF_HUB_OFFLINE=1` to use the previously downloaded Hub snapshot offline.

```python
from operators.gen_3d_scene.funcs import scene_assets

local_glb = scene_assets.download("lanterntown")
```

Use `scene_assets.stage()` for self-contained scene GLBs, environments and
textures. Published web, authoring, splat and simulation files use `kind="source"`.
`scene_assets.download()` retrieves them for their native tools and preserves
the catalogue's `archive_entry_path` in `SCENE_ASSETS` where available.

```python
from operators.gen_3d_object.funcs import fetch_asset_pack

fetch_asset_pack(
    games=["my_game"], assets=["pine_01"], run_id="my_run",
    import_into_project=False,
)
```

## Note on `gen_3d_scene`

Its `funcs/` split exists to fix the perforated meshes the upstream
HunyuanWorldMirror code produces. Upstream answers "is this pixel valid?" and
"is this pixel on a discontinuity?" with the same deletion, which punches holes
through solid surfaces because a discontinuity belongs to the boundary *between*
two pixels, not to either one. So `scene_mask.py` only judges pixels and
`points_to_mesh.py` only judges faces, using a tangent-plane test that keeps a
ground plane receding at a grazing angle intact while still cutting where a
foreground silhouette meets the background. On real reference images that lifts
retained coverage from roughly 82% of pixels to over 99%.

Two artefacts survive that and are handled separately, because neither is a
continuity problem. Sky is predicted at a finite depth and has to be segmented
out by the operator's `sky_model`. And where the depth head blurs an occlusion
boundary into a ramp, the sheet spanning it passes every per-edge test; it is
caught instead by comparing each face's own normal against the ones it inherits.

Nothing under `operators/gen_3d_scene/` or `pipeline/assets_gen/gen_3d_scene/`
names a model: the operator takes `model`, `video_model` and `sky_model` as
injected dependencies, so swapping the Hunyuan backends for another scene
generator touches only `models/`. Three pipeline tools inspect the output
without needing weights or a GPU:

| Command | What it tells you |
|---|---|
| `eval.py --self-check` | Meshes synthetic scenes with known answers, against upstream's filtering |
| `eval.py --contract-check` | Whether `WorldPlayModel`'s calls still match the HY-WorldPlay checkout |
| `render.py scene.glb` | Rasterises the mesh offscreen, so holes and rubber sheets are visible |
