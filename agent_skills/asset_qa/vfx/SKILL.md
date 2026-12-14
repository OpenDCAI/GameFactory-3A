---
name: vfx
description: Author a game visual effect as an effect tree (JSON) and render it in Unreal Engine, Unity or Godot with the effect-tree executors. Use for combat, magic, environment and screen effects that should be written as data, reviewed from a rendered clip and revised by editing the tree.
---

# VFX Generation

Describe an effect as an **effect tree** and let an engine executor build and render it. A tree lists the elements of the effect (particles, meshes, ribbons, screen responses), when each one appears, how it moves and what it looks like. You write and revise the tree; you do not write engine code. The operator is `<REPO_PATH>/operators/gen_vfx/`, and the executors are in `<REPO_PATH>/engine_adapters/<engine>/vfx/effect_tree/`.

## When to use

Use this Skill when a game plan asks for a new effect and no reviewed engine asset fits. To spawn or restyle an existing Niagara system or particle prefab, use `<REPO_PATH>/agent_skills/engine_context/create-vfx-effects/SKILL.md`.

## Inputs

| Field | Meaning |
|---|---|
| `tree` or `tree_path` | The effect tree, inline or as a `.json` file. Required. |
| `engine` | `ue5` (default), `unity3d` or `godot`. |
| `preset` | `ue5`: `extended` (default), `holdout`, `seed`. `unity3d`: `holdout` (default), `seed`. `godot` has none. |
| `task_id`, `game_id`, `prompt` | Bookkeeping; `prompt` is kept in `meta.json`. |

`effect_id` inside the tree names the output and seeds the random draws, so keep it when you revise a tree and change it for a new effect.

## Workflow

1. **Read the contract.** Both files are in this Skill's folder. `schemas/effect_tree_schema_4_3.json` defines every field and lists the allowed techniques. `references/authoring.md` explains how the fields behave in the Unreal executor, gives the texture and flipbook classes that ship with it, and documents the extended features. Four trees to start from are in `<REPO_PATH>/test/vfx_tree_examples/`. The [Inverse-VFX dataset](https://huggingface.co/datasets/dongyu2005/Inverse-VFX) has 384 hand-written seed trees in `data/seed_trees/`, each with a description (in Chinese) and a rendered clip; `data/seed_trees/index.jsonl` lists them, so look there for an effect close to the one you are writing. The seed trees use only the features every engine supports (see [What each engine supports](#what-each-engine-supports)).
2. **Plan the effect in layers.** Decide the elements first: a main form, supporting particles, light, and a screen response if the effect hits something. Give each element its time window with `phase.envelope` (seconds; a clip is 3 s) before tuning its look.
3. **Write the tree.** One element per visual idea. Prefer the documented `bank:` texture classes and `flip:` flipbook classes to file paths.
4. **Render.** `GenVFXOperator(renderer).run({"task_id": ..., "tree": ..., "engine": "ue5"})`, or from the shell, one of:
   ```
   python pipeline/assets_gen/gen_vfx/run.py --engine ue5 --ue-cmd "<UE_5.7>/Engine/Binaries/Win64/UnrealEditor-Cmd.exe" --tree my_effect.json --task-id my_effect
   python pipeline/assets_gen/gen_vfx/run.py --engine unity3d --unity "<Tuanjie>/Editor/Tuanjie.exe" --tree my_effect.json --task-id my_effect
   python pipeline/assets_gen/gen_vfx/run.py --engine godot --godot "<Godot console binary>" --tree my_effect.json --task-id my_effect
   ```
   Useful options: `--preset <name>`, `--no-download` (the runtime folder is already complete), `--low-priority` (run the engine below normal priority), `--timeout <seconds>` (per tree, 1800 by default).

   A single `--tree` render writes to `<REPO_PATH>/test_data/outputs/_scratch/default/assets/vfx/<task_id>/`; with `--game <id>` the `_scratch` part becomes the game id. The folder receives `tree.json`, `video.mp4` (768 x 768, 30 fps, 3 s), `report.json` and `engine_work/` (the executor's own log and reports). Rendering the same task id again replaces them, so copy a clip you want to compare against.
5. **Read the report.** `degraded` lists elements the executor replaced or approximated, `code_errors` lists `draw:` / `gen:` code that failed, and `schema_notes` lists fields outside schema 4.3. `engine_notes` lists fields the executor did not apply, or applied in an approximate way, without calling the element degraded; an element named there can be missing from the clip. Fix the tree until `degraded` and `code_errors` are empty and every entry of `engine_notes` is one you accept. The executors write their notes in Chinese.
6. **Watch the clip.** Sample frames across the three seconds and check timing, silhouette, colour and layering against the request. A clean report does not say that the effect looks right.
7. **Revise the tree and render again.** Do not edit the executor code.

## Engines

| Engine | Needs | Notes |
|---|---|---|
| `ue5` | Windows, Unreal Engine 5.7, `ffmpeg`, Epic's free Niagara Examples Pack added to the runtime's `executor_ue/ue_project` | The reference executor. Only this engine has the `extended` preset. |
| `unity3d` | Windows, Tuanjie 1.10.0 (Unity 2022.3), `ffmpeg` | Port of the Unreal executor; close to it, not pixel-identical. |
| `godot` | Godot 4.7 console binary, `ffmpeg`, Pillow | Port of the Unreal executor; opens a small window per tree. |

### What each engine supports

`references/authoring.md` was written for the Unreal executor with the `extended` preset, and it describes the standalone executor package: where it runs `run_trees.py`, use `run.py` above, and the `reports/<id>.report.json` and `summary.json` it mentions are in the task folder's `engine_work/`.

`unity3d`, `godot`, and `ue5` with `seed` or `holdout` run the **base** executor. `ue5` with `extended` adds the rest.

| Feature | Base executor (`unity3d`, `godot`, `ue5` `seed` / `holdout`) | `ue5` `extended` |
|---|---|---|
| Elements, spawn shapes, motion and appearance techniques of schema 4.3 | Yes, as the seed trees use them | Yes |
| Everything in `authoring.md` section 2 ("What the extension adds") | No | Yes |
| `draw:` textures, custom materials, `gen:` cards, decals, effects on the character's surface (sections 6 to 10) | No | Yes |
| Strips along a spline | Exactly four control points; with another count the strip is not drawn | Two or more points |
| `spawn.rates` | One entry | Every entry |
| Cards (billboards) of a one-shot element | Can stay visible after their envelope ends | Fade out with the envelope |
| Screen layer (section 12) | `godot`: always. `unity3d` and `ue5`: with `holdout`, not with `seed` | Yes |
| Hit-stop and slow motion | No | Yes |

For `unity3d` and `godot`, start from a seed tree and stay with what the seed trees do. A field the base executor does not apply is not an error: it is ignored and, at best, named in `engine_notes`.

The first run downloads the stage projects and the texture and mesh banks (about 0.3 GB for `ue5`) from the Hugging Face Dataset pinned in `operators/gen_vfx/funcs/executor_catalog.json` into `.models/vfx_executor/`. One editor can use a project at a time, so render trees one after another.

## Extended preset runs code from the tree

With `preset: "extended"` a tree may carry Python in `draw:` (textures) and `gen:` (keyframed cards, particle physics, trails). That code is executed on the local machine before the tree is compiled, in a separate process with a 20 s limit. It is not a sandbox. Render only trees you wrote or reviewed, and use `preset: "holdout"` for trees from anywhere else. Custom materials, decals, effects on a character's surface and hit-stop also need `extended`.

## Acceptance

- `report.json`: `rendered` is true, `degraded` and `code_errors` are empty, and no entry of `engine_notes` names an element that should be visible.
- The clip shows every planned element at its planned time, and nothing is a square card or a plain sphere standing in for a missing texture or mesh.
- The effect reads at game distance: the main form is clear in a single frame, and the brightest moment does not white out the frame.
- `python pipeline/assets_gen/gen_vfx/eval.py --task-id <task_id>` reports `passed` (for a task list: `--game <id>` or `--tasks <file>`). `passed` covers `rendered`, `degraded` and `code_errors` only.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `schema_version must be 4.3.x` / `effect_id must be ...` | The tree is not a schema 4.3 tree or its id cannot name a file. |
| `degraded` names a `bank:` or `flip:` class | The class is not in the shipped banks; pick one from `references/authoring.md`. |
| `degraded` names an `fx:` mesh | That mesh library is not distributed; use a primitive or a documented prop. |
| `code_errors` is not empty | The `draw:` / `gen:` code raised or timed out; the message is in the report. |
| A short flash stays until the end of the clip | Its `phase.envelope` is longer than intended, or it is a card on the base executor, where cards can outlast their envelope (see [What each engine supports](#what-each-engine-supports)). |
| An element is missing and `degraded` is empty | Read `engine_notes`; on the base executor a strip along a spline needs exactly four control points. |
| `Content/NiagaraExamples is missing` | Add the Niagara Examples Pack to `executor_ue/ue_project` in the runtime folder. |
| The first `unity3d` task times out | The first launch imports the project (about 2.3 GB in `unity_project/Library/`) and can take longer than the default 30-minute limit. Pass a larger `--timeout` for that run; later runs take under a minute. |
| `an Unreal Editor process is running` | Close the editor; the runner will not share the project. |
| No video and no clear error | Read `engine_work/runner.log` and `engine_work/logs/` in the task folder. |
