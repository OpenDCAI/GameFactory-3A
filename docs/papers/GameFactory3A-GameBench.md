# 3AGameFactory-GameBench: A Benchmark for Evaluating LLMs' Real-World Game Development Capabilities

<p align="center">
  <a href="https://arxiv.org/abs/2612.01413"><img src="https://img.shields.io/badge/arXiv-2612.01413-b31b1b?style=flat-square&logo=arxiv" alt="arXiv 2612.01413" /></a>
  <a href="https://huggingface.co/datasets/YY222/bench"><img src="https://img.shields.io/badge/%F0%9F%A4%97%20Benchmark-3AGameFactory--GameBench-ffd21e?style=flat-square" alt="3AGameFactory-GameBench on Hugging Face" /></a>
  <a href="https://github.com/YF0224/GameFactory-3A-game-bench"><img src="https://img.shields.io/badge/GitHub-Code-181717?style=flat-square&logo=github" alt="Benchmark code" /></a>
</p>

<table>
  <tr>
    <td width="100%"><video src="https://github.com/user-attachments/assets/047fc639-d2dc-493d-b307-c9b636bfaa1b" width="100%" controls muted playsinline></video></td>
  </tr>
</table>

## Overview

Building a playable game requires more than generating code or isolated assets. A development agent must implement requirements, produce suitable assets, integrate them into an engine, and preserve working gameplay as the project changes.

**3AGameFactory-GameBench** evaluates these capabilities across three stages of game production. It builds on the [3AGameFactory framework](https://github.com/OpenDCAI/GameFactory-3A), with benchmark tasks, frozen rubrics, generation prompts, and engine-based evaluation maintained in a [dedicated repository](https://github.com/YF0224/GameFactory-3A-game-bench).

| Stage | Task | Evaluation focus |
| --- | --- | --- |
| 1 — Whitebox construction | Build an initial playable game from requirements and references | Requirement fulfillment, mechanics, reference consistency, whitebox quality, gameness, playability, and code quality |
| 2 — Standalone asset generation | Generate 3D objects, 3D scenes, CG videos, audio, and motion | Requirement consistency, applicable reference and game-style consistency, and modality-specific quality |
| 3 — Integration and refinement | Improve an existing game and integrate companion assets | Mechanics, gamefeel, VFX, asset import, texturing, and playability |

The evaluation workflow supports Godot, Unity, Unreal Engine, and Three.js. Native engine execution, gameplay recordings, and rubric-based judgments provide evidence beyond source-code inspection. See the [paper](https://arxiv.org/abs/2612.01413) for the experimental setup, results, and limitations.

## Code and benchmark data

GameBench evaluates the workflow supported by this repository, from [whitebox mechanics](../../pipeline/code_gen/gen_mechanic/run.py) and [asset generation](../../pipeline/assets_gen/) to integration via [engine adapters](../../engine_adapters/).

The benchmark implementation lives in **[GameFactory-3A-game-bench](https://github.com/YF0224/GameFactory-3A-game-bench)**. Run the benchmark from that repository.

| Resource | Location |
| --- | --- |
| Installation, engine paths, judge configuration, and usage | [Benchmark README](https://github.com/YF0224/GameFactory-3A-game-bench#readme) |
| Requirements and refinement tasks | `test_data/eval_data/` in the benchmark repository |
| Frozen scoring rubrics | `test_data/rubric/` in the benchmark repository |
| Generation entry point | `scripts/eval/generate.py` in the benchmark repository |
| Evaluation entry point | `scripts/eval/evaluate.py` in the benchmark repository |
| Public generation prompts | `scripts/eval/prompts/` in the benchmark repository |
| Assets, source games, and runnable examples | [Hugging Face dataset](https://huggingface.co/datasets/YY222/bench) |

## Getting started

1. Clone the [benchmark repository](https://github.com/YF0224/GameFactory-3A-game-bench) and follow its README to install dependencies and configure the engines and judges needed for your task.
2. Download the desired assets or refinement source games with `scripts/eval/download/download_bench_data.py`. The downloader places them in the expected benchmark directories.
3. Generate a new game, supply your own project, or download a runnable Stage 1 example. Public prompts are available for use with other coding agents.
4. Run `scripts/eval/evaluate.py` with the desired stage. Evaluation outputs and score summaries are written under `test_data/outputs/eval_result/`.

For a first run without game generation, follow [Download and evaluate a Stage 1 example](https://github.com/YF0224/GameFactory-3A-game-bench#download-and-evaluate-a-stage-1-example). Examples cover all four supported engines and use anonymous model labels.

## Citation

```bibtex
@article{yang2026gamebench,
  title   = {3AGameFactory-GameBench: A Benchmark for Evaluating LLMs' Real-World Game Development Capabilities},
  author  = {Yang, Yifan and Zeng, Bohan and Zhu, Kaixin and Xiao, Tianqi and Yan, Yuanyi and Liu, Jinhang and Yu, Dongge and Liu, Zhou and Shen, Chengyu and Su, Zeli and Chang, Mingkun and Hua, Daili and Wu, Zihao and Dai, Yifan and Wang, Yuran and Tong, Chengzhuo and Liang, Hao and Ma, Xiaochen and An, Ruichuan and Zhang, Sheng and Wong, Zhen Hao and Chen, Mingrui and Shi, Yang and Gao, Hongcheng and Chang, Heng and Zhang, Jinhao and Bai, Tianyi and Zeng, Zeno and Zhao, Penghao and Peng, Yuanbo and Zhang, Key and Zhao, Qihui and Zhang, Wentao},
  journal = {arXiv preprint arXiv:2612.01413},
  year    = {2026}
}
```

## License

See the [benchmark repository LICENSE](https://github.com/YF0224/GameFactory-3A-game-bench/blob/main/LICENSE) for code licensing. Engines, third-party models, and dataset assets retain their respective terms; consult the dataset card and provider licenses before redistribution.
