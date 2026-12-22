<p align="center">
  <img src="https://github.com/user-attachments/assets/104f765d-44aa-4880-8748-f6c02381e11d" alt="3AGameFactory" width="256" />
</p>

<p align="center">
  <a href="https://github.com/OpenDCAI/GameFactory-3A/stargazers"><img src="https://img.shields.io/github/stars/OpenDCAI/GameFactory-3A?style=flat-square&logo=github&color=ffca28" alt="GitHub stars" /></a>
  <a href="https://github.com/OpenDCAI/GameFactory-3A/network/members"><img src="https://img.shields.io/github/forks/OpenDCAI/GameFactory-3A?style=flat-square&logo=github&color=90a4ae" alt="GitHub forks" /></a>
  <a href="https://github.com/OpenDCAI/GameFactory-3A/issues"><img src="https://img.shields.io/github/issues/OpenDCAI/GameFactory-3A?style=flat-square&logo=github" alt="GitHub issues" /></a>
  <a href="https://github.com/OpenDCAI/GameFactory-3A/pulls"><img src="https://img.shields.io/github/issues-pr/OpenDCAI/GameFactory-3A?style=flat-square&logo=github" alt="Pull requests" /></a>
  <a href="https://github.com/OpenDCAI/GameFactory-3A/releases"><img src="https://img.shields.io/github/v/release/OpenDCAI/GameFactory-3A?include_prereleases&style=flat-square&label=Release&color=2ea44f" alt="Latest release, including pre-releases" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-blue.svg?style=flat-square" alt="License: Apache 2.0" /></a>
  <img src="https://img.shields.io/badge/Engines-UE5%20%7C%20Blender%20%7C%20Unity%20%7C%20Godot%20%7C%20three.js-6a4cff?style=flat-square" alt="Supported engines" />
  <img src="https://img.shields.io/badge/Assets-Image%20%7C%203D%20%7C%20Motion%20%7C%20Audio%20%7C%20CG%20Video-00897b?style=flat-square" alt="Asset coverage" />
</p>

> **📚 New report: [3AGameFactory-VFX](docs/papers/GameFactory3A-VFX.md) — recovering executable effect trees from text and video, compiled into native real-time VFX in Unreal Engine, Unity, and Godot.**
>
> **📚 New report: [3AGameFactory-GameBench](docs/papers/GameFactory3A-GameBench.md) — evaluating LLMs' real-world game development capabilities across whitebox construction, asset generation, and integration and refinement.**
>
> **📚 New report: [3AGameFactory-Motion](docs/papers/GameFactory3A-Motion.md) — agentic rigging and reliable complex motion generation for diverse 3D assets. More reports are coming soon.**
>
> **📚 Related survey: [Coding2Anything](https://arxiv.org/abs/2612.11844)** discusses 3AGameFactory-GameBench in its review of how coding agents build and evaluate playable games. [Companion repository](https://github.com/OpenDCAI/Coding2Anything).

# 3AGameFactory

**3AGameFactory turns a game requirement into production-ready game assets and engine-ready game code with a coding agent.**

> **3AGameFactory is a comprehensive open-source 3A game-generation skill and asset framework.** It covers image, 3D asset, motion, audio, and CG-video generation, and supports game construction with **UE5, Blender, Unity, Godot 4, and three.js**.

<p align="center">
  <b><a href="#quick-start">Quick Start</a></b>
  ·
  <a href="docs/README.md">Docs</a>
  ·
  <a href="README_zh.md">中文文档</a>
</p>

---

<a id="game-demos"></a>

## Game demos

### New demos

Demos made with new models such as Astra 6.3, without the help of existing assets.

<table>
  <tr>
    <td width="33%" align="center">
      <video src="https://github.com/user-attachments/assets/c125cb51-5032-4cd7-a80b-72bc6c081e02" width="100%" controls muted playsinline></video>
      <br /><sub>New game demo</sub>
    </td>
    <td width="33%" align="center">
      <video src="https://github.com/user-attachments/assets/056232e8-8ce2-4fb7-8ef6-4548a7607d21" width="100%" controls muted playsinline></video>
      <br /><sub>Avatar combined motion</sub>
    </td>
    <td width="33%" align="center">
      <video src="https://github.com/user-attachments/assets/de2ab274-1b90-43ed-be20-40c221645682" width="100%" controls muted playsinline></video>
      <br /><sub>Avatar MV</sub>
    </td>
  </tr>
</table>

### Past videos

**With existing assets**: characters and props are generated with Meshy / Hunyuan3D, character motion comes from Mixamo, and scenes come from the Unity asset library and open-source assets. Left to right: Unity fighting, UE5 RPG, and Unity racing.

<table>
  <tr>
    <td width="33%">
      <video src="https://github.com/user-attachments/assets/5a090980-1b88-4913-a92d-1e7fb6745a91" width="100%" controls muted playsinline></video>
    </td>
    <td width="33%">
      <video src="https://github.com/user-attachments/assets/810ced06-7c0e-4e74-a0f5-588c9cad8d1e" width="100%" controls muted playsinline></video>
    </td>
    <td width="33%">
      <video src="https://github.com/user-attachments/assets/4c6b7937-2e3d-4609-b4d2-5f9109a1f9a8" width="100%" controls muted playsinline></video>
    </td>
  </tr>
</table>

**Pure Astra 6 generation**: three.js fighting, RPG exploration, and racing games, built entirely from code-composed assets. Compare with the new demos above.

<table>
  <tr>
    <td width="33%">
      <video src="https://github.com/user-attachments/assets/aa6375a2-dc32-4fb9-a74b-115b7086e3c3" width="100%" controls muted playsinline></video>
    </td>
    <td width="33%">
      <video src="https://github.com/user-attachments/assets/3660a593-d739-4faf-ae70-5b855b74ff1f" width="100%" controls muted playsinline></video>
    </td>
    <td width="33%">
      <video src="https://github.com/user-attachments/assets/9c30ceb3-dc56-4f80-b747-ea2d1daaa317" width="100%" controls muted playsinline></video>
    </td>
  </tr>
</table>

## CG-video demos

The demos below show an F1 racing-game opening, a mid-story fantasy-exploration
RPG cutscene, a promotional trailer for a counter-terrorism tactical FPS, and an
ultimate-ability cinematic for a two-player fighting game.

> Generated locally at 720P with
> [MiniMax H3](https://huggingface.co/Comfy-Org/MiniMax-H3). Optional higher
> local resolutions or cloud API models such as Seedance may provide stronger
> results at higher cost.

<table>
  <tr>
    <td width="50%"><video src="https://github.com/user-attachments/assets/02bfe9fe-f5bf-46f2-81ab-371c57120b42" width="100%" controls muted playsinline></video></td>
    <td width="50%"><video src="https://github.com/user-attachments/assets/4408ca34-016b-4291-a282-2219abd42192" width="100%" controls muted playsinline></video></td>
  </tr>
  <tr>
    <td width="50%"><video src="https://github.com/user-attachments/assets/3ea93ea3-050a-44a4-a326-868943d2950e" width="100%" controls muted playsinline></video></td>
    <td width="50%"><video src="https://github.com/user-attachments/assets/1e6d59a1-d0f2-4bf5-bfb6-70679e253760" width="100%" controls muted playsinline></video></td>
  </tr>
</table>

---

<a id="quick-start"></a>

## Quick start: generate a game with a coding agent

3AGameFactory is driven by a coding agent that reads its Skills and calls the
pipelines, for example [Codex](https://github.com/openai/codex),
[Claude Code](https://github.com/anthropics/claude-code), or
[Gemini CLI](https://github.com/google-gemini/gemini-cli).

```text
1. Open a coding agent, such as Codex, Claude Code, or another compatible agent.
2. cd GameFactory-3A
3. Give the agent your game requirements.
```

**Important:** If there’s a suitable example in [`EXAMPLES/prompts/`](EXAMPLES/prompts/), copy it and adapt it to your game before sending it to the agent.

The agent can refer to [`agent_skills/setting_overview.md`](agent_skills/setting_overview.md) for the workflow and relevant skills.

### Contributing to 3AGameFactory itself

This is a separate path from generating a game. Contributors adding or changing
model wrappers, operators, or pipeline runners should start with
[`agent_skills/develop_harness/README.md`](agent_skills/develop_harness/README.md)
and use its CPU-only smoke harness before requiring model weights or a GPU.

---

## What 3AGameFactory provides

| Capability | What it produces | Primary pipeline area |
|---|---|---|
| Image and T-pose preparation | source images and character-ready inputs | `pipeline/assets_gen/gen_tpose_image/` |
| 3D object generation | props, avatars, weapons, and reusable meshes | `pipeline/assets_gen/gen_3d_object/` |
| 3D scene generation | reconstructed interiors or assembled environments | `pipeline/assets_gen/gen_3d_scene/` |
| Motion | rigs, generated motion, retargeted animation clips | `pipeline/assets_gen/gen_motion/` |
| Audio | dialogue, sound effects, ambience, and WAV assets | `pipeline/assets_gen/gen_audio/` |
| CG video | text-, frame-, and reference-conditioned MP4 clips | `pipeline/assets_gen/gen_cg_video/` |
| Gameplay generation | engine-native mechanics and runtime behavior | `pipeline/code_gen/gen_mechanic/` |
| UI generation | HUDs, menus, screens, and interaction flows | `pipeline/code_gen/gen_ui/` |
| Full game slice | coordinated assets, gameplay, UI, and evaluation | driven by the agent through `agent_skills/setting_overview.md` |

### Supported game-construction engines

| Engine | Agent context | Reference implementation |
|---|---|---|
| UE5 | `agent_skills/engine_context/ue5_api.md` | `engine_adapters/ue5/` |
| Blender | `agent_skills/engine_context/blender_api.md` | `engine_adapters/blender/` |
| Unity | `agent_skills/engine_context/unity3d_api.md` | `engine_adapters/unity3d/` |
| Godot 4 | `agent_skills/engine_context/godot_api.md` | `engine_adapters/godot/` |
| three.js | `agent_skills/engine_context/three_js_api.md` | `engine_adapters/three_js/` |

---

## Repository layout

```text
GameFactory-3A/
├── agent_skills/               # Agent-readable workflows, QA skills, and engine API context
│   ├── setting_overview.md     # Start here for game-generation agents
│   ├── asset_qa/               # Asset generation and visual QA skills
│   ├── code_gen/               # Skills that integrate approved assets into gameplay and UI
│   ├── develop_harness/        # Contributor contracts for models → operators → pipeline
│   └── engine_context/         # UE5, Blender, Unity, Godot, three.js, and browser API context
├── engine_adapters/            # Engine reference code and public adapter APIs
├── models/                     # Local-model and cloud-model wrappers
├── operators/                  # Task logic that composes loaded models
├── pipeline/                   # Generation and evaluation entry points
│   ├── assets_gen/             # Image, 3D, scene, motion, audio, and CG-video tasks
│   ├── code_gen/               # Gameplay (gen_mechanic) and UI (gen_ui) code generation
│   └── common/                 # Shared helpers; paths.py is the single source of truth for I/O paths
├── scripts/                    # Environment setup, engine launchers, and import helpers
│   ├── asset_env_setup/        # Per-asset environment setup, including gen_motion runtime and weights
│   └── engine_install/         # UE5, Blender, Unity, Godot, and three.js launch/setup scripts
├── test/                       # Runnable current-use scripts for contract, integration, and smoke checks
├── test_data/                  # Sample requirements; generated game results live in outputs/
└── third_party/                # Externally cloned repositories, e.g. trimesh and engine material/asset packs
```

Generated artifacts are organized by game, run, task kind, and task id under
`test_data/outputs/`. Agents and contributors should use
`pipeline/common/paths.py` rather than constructing output paths manually.

---

## Join Our Community

Welcome to our WeChat group! Feel free to join us for project discussions, development support, and feedback.

<p align="center">
  <img width="396" height="396" alt="QR" src="https://github.com/user-attachments/assets/ea269ebc-9aec-48d0-8342-5268db5225c6" />
</p>

<p align="center">
  Scan the QR code to join our WeChat group.
</p>

> If the QR code has expired, please open an issue on GitHub and we will update it.

---

## Citation

```bibtex
@misc{gamefactory3a,
  title        = {3AGameFactory: Open-Source 3A Game Generation Skills and Asset Framework},
  author       = {OpenDCAI},
  year         = {2026},
  howpublished = {\url{https://github.com/OpenDCAI/GameFactory-3A}},
  note         = {Open-source software repository}
}

@article{zeng2026game3amotion,
  title   = {3AGameFactory-Motion: Agentic Rigging and Reliable Complex Motion Generation for Diverse 3D Assets},
  author  = {Zeng, Bohan and Zhu, Kaixin and Yang, Yifan and Yu, Dongge and Wu, Zihao and Dai, Yifan and Liu, Zhou and Niu, Junbo and Ma, Xiaochen and Ge, Shiran and Meng, Zimo and Liang, Junzhu and Zhang, Huanyao and Liu, Jinhang and Xiao, Tianqi and Zhang, Jinhao and Bai, Tianyi and Zeng, Zhixiong and Zhao, Penghao and Peng, Yuanbo and Zhang, Key and Zhang, Wentao},
  journal = {arXiv preprint arXiv:2611.30013},
  year    = {2026}
}

@article{yang2026gamebench,
  title   = {3AGameFactory-GameBench: A Benchmark for Evaluating LLMs' Real-World Game Development Capabilities},
  author  = {Yang, Yifan and Zeng, Bohan and Zhu, Kaixin and Xiao, Tianqi and Yan, Yuanyi and Liu, Jinhang and Yu, Dongge and Liu, Zhou and Shen, Chengyu and Su, Zeli and Chang, Mingkun and Hua, Daili and Wu, Zihao and Dai, Yifan and Wang, Yuran and Tong, Chengzhuo and Liang, Hao and Ma, Xiaochen and An, Ruichuan and Zhang, Sheng and Wong, Zhen Hao and Chen, Mingrui and Shi, Yang and Gao, Hongcheng and Chang, Heng and Zhang, Jinhao and Bai, Tianyi and Zeng, Zeno and Zhao, Penghao and Peng, Yuanbo and Zhang, Key and Zhao, Qihui and Zhang, Wentao},
  journal = {arXiv preprint arXiv:2612.01413},
  year    = {2026}
}

@article{yu2026inversevfx,
  title   = {3AGameFactory-VFX: Recovering Executable Effect Trees from Text and Video},
  author  = {Yu, Dongge and Wang, Yuran and Zeng, Bohan and Zhu, Kaixin and Zhang, Sheng and Yang, Yifan and Liu, Zhou and Hua, Daili and Dai, Yifan and Li, Bozhou and Wu, Zihao and Tong, Chengzhuo and Zeng, Kai and An, Ruichuan and Chen, Xinlong and Shi, Yang and Ding, Yue and Ji, Yiyan and Chang, Heng and Zhang, Yuanxing and Zhang, Wentao},
  journal = {arXiv preprint arXiv:2612.03822},
  year    = {2026}
}
```

---

## License

3AGameFactory is released under the [Apache License 2.0](LICENSE).

Third-party engines, models, checkpoints, and any assets fetched from external
libraries keep their own licences. Verify each provider's terms before shipping
generated content in a product build.
