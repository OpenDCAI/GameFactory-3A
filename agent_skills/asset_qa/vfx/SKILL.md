---
name: vfx
description: Author a game visual effect as an effect tree (JSON) and render it in Unreal Engine, Unity or Godot with the effect-tree executors. Use for combat, magic, environment and screen effects that should be written as data, reviewed from a rendered clip and revised by editing the tree.
---

# VFX Generation

Write the effect as an **effect tree**: a JSON list of elements (particles, meshes, ribbons, screen responses) with when each appears, how it moves and how it looks. An engine executor compiles the tree and renders a 3 s clip. Revise the tree, not the executor code. The operator is `<REPO_PATH>/operators/gen_vfx/`; the executors are in `<REPO_PATH>/engine_adapters/<engine>/vfx/effect_tree/`. To spawn or restyle an existing Niagara system or particle prefab instead, use `<REPO_PATH>/agent_skills/engine_context/create-vfx-effects/SKILL.md`.

## Workflow

1. **Read the contract, then start from a tree.** Before the first tree, read `references/authoring.md` in full: how each field behaves, the texture and flipbook classes that ship, and the extended features. Look fields up in `schemas/effect_tree_schema_4_3.json`. Four examples are in `<REPO_PATH>/test/vfx_tree_examples/`. The [Inverse-VFX dataset](https://huggingface.co/datasets/dongyu2005/Inverse-VFX) has 384 seed trees with clips (`data/seed_trees/index.jsonl`); copy one close to the request.
2. **Plan in layers.** A main form, supporting particles, light, and a screen response if something is hit. Give each element its time window with `phase.envelope` (seconds of the 3 s clip) before tuning its look.
3. **Write the tree.** One element per visual idea. Prefer the documented `bank:` texture and `flip:` flipbook classes to file paths. `effect_id` names the output and seeds the random draws: keep it while revising, change it for a new effect.
4. **Render.** From the repository root:
   ```
   python pipeline/assets_gen/gen_vfx/run.py --engine godot --godot "<Godot console binary>" --tree my_effect.json --task-id my_effect
   ```
   For the other engines use `--engine ue5 --ue-cmd "<UE_5.7>/Engine/Binaries/Win64/UnrealEditor-Cmd.exe"` or `--engine unity3d --unity "<Tuanjie>/Editor/Tuanjie.exe"`. Options: `--preset`, `--low-priority`, `--timeout <s>` (1800 per tree), `--no-download`. From Python: `GenVFXOperator(renderer).run({"task_id": ..., "tree": ..., "engine": "godot"})`. The task folder `test_data/outputs/_scratch/default/assets/vfx/<task_id>/` (`--game <id>` replaces `_scratch`) receives `tree.json`, `video.mp4` (768 x 768, 30 fps), `report.json` and `engine_work/`; a second render of the same task id replaces them.
5. **Read the report.** `degraded`: elements the executor replaced or approximated. `code_errors`: `draw:` / `gen:` code that failed. `schema_notes`: fields outside schema 4.3. `engine_notes`: fields applied only approximately or not at all; such an element can be missing from the clip. The executors write these notes in Chinese.
6. **Watch the clip.** Sample frames across the three seconds and check timing, silhouette, colour and layering against the request. A clean report does not mean the effect looks right.
7. **Revise the tree and render again.**

## Inputs

| Field | Meaning |
|---|---|
| `tree` or `tree_path` | The effect tree, inline or as a `.json` file named after its `effect_id`. Required. |
| `engine` | `ue5` (default), `unity3d` or `godot`. |
| `preset` | `extended` (default): every feature of `authoring.md` on all three engines. `seed` / `holdout`: the base executor that the dataset trees were rendered with. |
| `task_id`, `game_id`, `prompt` | Bookkeeping; `prompt` is kept in `meta.json`. |

`extended` runs the Python in `draw:` and `gen:` assets on the local machine (separate process, 20 s limit, not a sandbox). Render only trees you wrote or reviewed; use `holdout` for trees from elsewhere.

## Engines

| Engine | Needs |
|---|---|
| `ue5` | Windows, Unreal Engine 5.7, Epic's free Niagara Examples Pack added to the runtime's `executor_ue/ue_project`. The reference executor. |
| `unity3d` | Windows, Tuanjie 1.10.0 (Unity 2022.3). The first run imports the project and can need a larger `--timeout`. |
| `godot` | Godot 4.7 console binary, Pillow. |

All engines need `ffmpeg`. The first run downloads the stage projects and asset banks (about 0.3 GB for `ue5`) from the dataset revision pinned in `operators/gen_vfx/funcs/executor_catalog.json` into `.models/vfx_executor/`. Render one tree at a time per engine. The engines are close, not pixel-identical; what differs between engines and presets is in `references/engines.md`.

## Acceptance

- `report.json`: `rendered` is true, `degraded` and `code_errors` are empty, and no entry of `engine_notes` names an element that should be visible.
- The clip shows every planned element at its planned time; no square card or plain sphere stands in for a missing texture or mesh.
- The main form reads in a single frame at game distance, and the brightest moment does not white out the frame.
- `python pipeline/assets_gen/gen_vfx/eval.py --task-id <task_id>` reports `passed` (it checks `rendered`, `degraded` and `code_errors` only).

## Troubleshooting

| Symptom | Fix |
|---|---|
| `degraded` names a `bank:` or `flip:` class | Not in the shipped banks; it was replaced by the class the note names. Pick one from `authoring.md` section 5. |
| `degraded` names an `fx:` mesh | That mesh library is not distributed; use a primitive or a documented prop. |
| `code_errors` is not empty | The `draw:` / `gen:` code raised or timed out; the message is in the report (`unity3d` and `godot` list it under `degraded`). |
| A card shows square edges | Take `em` and `op` to zero toward the border (`authoring.md` section 7). |
| An element is missing and `degraded` is empty | Read `engine_notes`; on `seed` / `holdout` a strip along a spline needs exactly four control points. |
| Every frame is black (`unity3d`, `godot`) | A custom material's `hlsl` produced an invalid number; keep `pow`, `sqrt`, `log` and divisions away from negative or zero inputs. |
| `Content/NiagaraExamples is missing` | Add the Niagara Examples Pack to `executor_ue/ue_project` in the runtime folder. |
| `an Unreal Editor process is running` | Close the editor; the runner does not share the project. |
| No video and no clear error | Read `engine_work/runner.log` and `engine_work/logs/` in the task folder. |
