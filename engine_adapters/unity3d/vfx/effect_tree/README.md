# Effect-tree executor for Unity

Compiles effect trees (schema 4.3) in Unity and renders them to video. This folder holds the
code only. It mirrors `executor_unity/` of the
[Inverse-VFX dataset](https://huggingface.co/datasets/dongyu2005/Inverse-VFX), which also holds the
stage project and the asset banks; `operators/gen_vfx` downloads those into a runtime folder and
copies this code over it before rendering. Do not run `run_trees.py` from here.

Use it through `pipeline/assets_gen/gen_vfx/run.py`; see `agent_skills/asset_qa/vfx/SKILL.md`.
Comments and report notes in the executor are in Chinese.
