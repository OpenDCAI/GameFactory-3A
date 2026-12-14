# 3AGameFactory-VFX: Recovering Executable Effect Trees from Text and Video

<p align="center">
  <a href="https://arxiv.org/abs/2612.03822"><img src="https://img.shields.io/badge/arXiv-2612.03822-b31b1b?style=flat-square&logo=arxiv" alt="arXiv 2612.03822" /></a>
  <a href="https://huggingface.co/datasets/dongyu2005/Inverse-VFX"><img src="https://img.shields.io/badge/%F0%9F%A4%97%20Dataset-Inverse--VFX-ffd21e?style=flat-square" alt="Inverse-VFX on Hugging Face" /></a>
</p>

<table>
  <tr>
    <td width="100%"><video src="https://github.com/user-attachments/assets/d7ab9679-fb3c-497a-a248-88993f6242bc" width="100%" controls muted playsinline></video></td>
  </tr>
</table>

## Overview

A fireball that leaves a scorched crater, a shield dome that ripples when it is hit: real-time visual effects (VFX) fill games and film, and almost all of them are still built by hand. Video generators output pixels that cannot be edited or loaded into an engine, and LLMs that write engine code face a vast interface in which code that compiles may still render nothing.

**3AGameFactory-VFX** generates an effect as an **effect tree**: a compact, closed-vocabulary program that a deterministic executor compiles into a native effect in Unreal Engine, Unity, or Godot. Given a text description and, optionally, frames from a reference video, a model writes the tree and the executor does the rest.

- **Native and editable.** The result is a real engine effect built from particles, meshes, materials, timing curves and screen post-processing, not a video. Every field of the tree can be edited afterwards.
- **One tree, three engines.** The same tree file compiles in Unreal Engine, Unity and Godot. Another engine needs a new executor, with no change to the model, its training data or the prompts.
- **Efficient for frontier agents.** Agents that have never seen the representation match or even exceed their own native results when they write trees, in about a quarter of the model time, and deliver every prompt.
- **Learnable.** The tree is a supervised target. A render-in-the-loop data engine grows 384 hand-reproduced tutorial effects into 14,064 paired trees, videos and descriptions, and fine-tuning a 9B open LLM on them raises element F1 on held-out effects from 0.15 to 0.67.
- **Measured on video only.** VFX-Bench has 486 prompts with 6,001 frozen checklist items. Judges see only the rendered video, so tree writers, coding agents, native agent products and video generators are compared on the same footing.

The same frontier agent delivers the same 144 VFX-Bench prompts in three forms. Writing a tree matches the agent's own native result, or exceeds it, in about a quarter of the model time, with every prompt delivered:

| Agent · form | Checklist accuracy | Prompts delivered | Median minutes per prompt |
|---|---|---|---|
| **Opus 5.5 · effect tree** | 0.75 | **100%** | **3.5** |
| Opus 5.5 · UE code | 0.74 | 98% | about 12 |
| Opus 5.5 · native agent | **0.77** | **100%** | about 13 |
| **gpt-6.1-sol · effect tree** | **0.69** | **100%** | **2.4** |
| gpt-6.1-sol · UE code | 0.29 | 68% | about 10 |
| gpt-6.1-sol · native agent | 0.57 | 90% | about 10 |

No agent has seen the effect tree before, whereas engine code is common in pretraining data. A third agent, gpt-6-astra, shows the same pattern: 0.68 with trees against 0.50 as a native agent.

Because the tree is a supervised target, a small open model can learn its structure. On 315 held-out effects:

| System | Element F1 |
|---|---|
| Qwen3.5-9B without fine-tuning (3 in-context examples, same grammar and assembly) | 0.15 |
| Nearest training tree (retrieval) | 0.50 |
| **Qwen3.5-9B + LoRA (ours)** | **0.67** |

Every tree written by the fine-tuned model compiles and renders in Unreal Engine, and reference frames raise element F1 by a further 0.08. Its 144 trees for VFX-Bench also compile in Unity (143 of 144) and Godot (all 144), and score with no significant difference between the three engines under one judge.

See the [paper](https://arxiv.org/abs/2612.03822) for the full tables, the reference-video condition, ablations, cross-engine details and limitations.

## What an effect tree looks like

A tree lists elements. Each element has a role, a temporal envelope, a spawn pattern, a motion and an appearance carrier, and its leaves are engine primitives and asset references. One element of a released seed tree (`data/seed_trees/trees/tree_gap_particle_cloud.json`, reformatted):

```json
{
  "id": "cloud", "role": "main_form", "kind": "particle", "space": "local",
  "phase": {"trigger": "loop",
            "envelope": {"start": 0.0, "appearance": 0.8, "climax": 0.4, "sustain": 3.0,
                         "dissipation": 0.4, "curve": "ease_out", "cycle": 0.0}},
  "spawn": {"rates": [{"technique": "constant", "per_second": 260, "lifetime": 2.6}],
            "topology": [{"technique": "sphere", "params": {"radius": 0.5, "center": [0, 1.2, 0]}}]},
  "motion": [{"technique": "velocity_direction", "params": {"radial": 0.25}},
             {"technique": "drag", "params": {"strength": 0.7}},
             {"technique": "turbulence", "params": {"strength": 0.25}}],
  "carriers": [{"topology": "billboard",
                "appearance": {"lighting": "unlit", "blend": "additive",
                               "techniques": [{"technique": "noise_mask",
                                               "params": {"texture": "bank:glow_point{edge:soft}#07"}}],
                               "params": {"color": "#72C9FF", "color_to": "#182D55", "intensity": 1.6}},
                "params": {"size": 0.14}}],
  "anchor": "none"
}
```

The executor resolves references such as `bank:glow_point{edge:soft}#07` against the asset bank, compiles the tree, and reports every field it could not realize.

## Data and benchmark

The benchmark, the schema and the trees are in the **[Inverse-VFX dataset](https://huggingface.co/datasets/dongyu2005/Inverse-VFX)** on Hugging Face. This page introduces the report; the dataset card describes every file and field.

| Resource | Location in the dataset |
| --- | --- |
| VFX-Bench: 486 prompts with frozen checklists, and the ids of the 144-prompt small set | `bench/` |
| Effect-tree schema 4.3, the contract between models and executors | `schema/` |
| 384 seed trees with descriptions and rendered videos | `data/seed_trees/` |
| 727 parameter variants of the seeds with descriptions, rendered videos and the list of edits | `data/variants/` |
| 315 held-out trees with descriptions and rendered videos | `data/holdout/` |
| 148 openly licensed textures, the public part of the asset bank | `assets/textures/` |
| Effect-tree executors for Unreal Engine, Unity and Godot, with their stage projects and asset banks | `executor_ue/`, `executor_unity/`, `executor_godot/` |

The benchmark stage is not part of this release yet. Textures, meshes and effect packs obtained from third parties are used only for rendering and are not redistributed.

## Related code in this repository

Effect trees are an asset type of this repository. The [VFX skill](../../agent_skills/asset_qa/vfx/SKILL.md) tells an agent how to write a tree, render it and read the report. [`operators/gen_vfx`](../../operators/gen_vfx/operator.py) renders one tree per task, and [`pipeline/assets_gen/gen_vfx/run.py`](../../pipeline/assets_gen/gen_vfx/run.py) runs a task list. The executor code is in `engine_adapters/<engine>/vfx/effect_tree/` for [Unreal Engine](../../engine_adapters/ue5/vfx/effect_tree/), [Unity](../../engine_adapters/unity3d/vfx/effect_tree/) and [Godot](../../engine_adapters/godot/vfx/effect_tree/); the stage projects and asset banks are downloaded from the dataset on first use.

For spawning existing effect assets in a game, this repository also provides a [template VFX skill](../../agent_skills/engine_context/create-vfx-effects/SKILL.md) and interfaces for [Unreal Engine](../../engine_adapters/ue5/vfx/vfx_functions.py) and [Unity](../../engine_adapters/unity3d/vfx/Runtime/A3Game_VFX.cs). These are separate from the effect-tree executors.

## Getting started

1. Download the dataset:

   ```bash
   hf download dongyu2005/Inverse-VFX --type dataset --local-dir Inverse-VFX
   ```

2. Read a tree next to its description and video, and check it against the schema:

   ```python
   import json, jsonschema

   schema = json.load(open("Inverse-VFX/schema/effect_tree_schema_4_3.json", encoding="utf-8"))
   row = json.loads(open("Inverse-VFX/data/seed_trees/index.jsonl", encoding="utf-8").readline())
   tree = json.load(open("Inverse-VFX/data/seed_trees/" + row["file"], encoding="utf-8"))
   jsonschema.validate(tree, schema)
   print(row["description"], row["video"])
   ```

3. To score a system on VFX-Bench, render one 3 s video per prompt of `bench/vfx_bench.jsonl` and judge it against the checklist of that prompt. The main comparison in the paper uses the prompts with `eval144 = true`.

## Evaluation

Each VFX-Bench prompt has a frozen checklist of about twelve atomic items. A system delivers a 3 s video under a shared stage and camera. Two judges from different vendors (qwen3.6-plus and MiniMax-M3) first describe the frames without the prompt, then mark each checklist item, and the two scores are averaged. Checklist accuracy counts undelivered prompts as zero. Held-out structure is measured by element F1 against ground-truth trees. The definitions are in the paper and its supplementary material.

## Citation

```bibtex
@article{yu2026inversevfx,
  title   = {3AGameFactory-VFX: Recovering Executable Effect Trees from Text and Video},
  author  = {Yu, Dongge and Wang, Yuran and Zeng, Bohan and Zhu, Kaixin and Zhang, Sheng and Yang, Yifan and Liu, Zhou and Hua, Daili and Dai, Yifan and Li, Bozhou and Wu, Zihao and Tong, Chengzhuo and Zeng, Kai and An, Ruichuan and Chen, Xinlong and Shi, Yang and Ding, Yue and Ji, Yiyan and Chang, Heng and Zhang, Yuanxing and Zhang, Wentao},
  journal = {arXiv preprint arXiv:2612.03822},
  year    = {2026}
}
```

## License

For the terms of the data, see the dataset card on Hugging Face. Third-party assets used for rendering are not covered and are not redistributed.
