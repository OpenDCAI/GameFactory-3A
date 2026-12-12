# Real2Sim

Build editable Three.js scenes from reference videos with a coding agent.
Choose procedural, depth-assisted or multiview-assisted construction in the
[Real2Sim skill](../../agent_skills/extensions/real2sim/SKILL.md). The agent
authors geometry, camera, materials and animation; the extension supplies
evidence, spatial tools, rendering and video comparison.

## Dependencies

Use the repository's Python environment (Python 3.10+) and Node.js 22+.
FFmpeg and ffprobe must be on `PATH`. From the repository root, install any
missing dependencies:

```bash
pip install "numpy>=1.24,<3" "Pillow>=10" "trimesh>=4" "open3d>=0.18"
npm install --prefix extensions/real2sim --no-save --package-lock=false "playwright@^1.62.0" "three@^0.182.0"
cd extensions/real2sim
npx --no-install playwright install chromium
cd ../..
```

Node packages live in `extensions/real2sim/node_modules/`, which the repository
already ignores. For GPU prediction, install the selected backend's dependencies,
including PyTorch and OpenCV, following
[Depth Anything 3](https://github.com/ByteDance-Seed/Depth-Anything-3) or
[VGGT](https://github.com/facebookresearch/vggt). DA3 uses a local checkpoint;
VGGT downloads official source and weights on first use and reuses its cache.
Keep checkpoints and generated workspaces outside tracked source directories.

## Agent tasks

Give your coding agent one of these prompts:

- [Procedural reconstruction](../../EXAMPLES/prompts/real2sim/procedural.txt)
- [Depth-assisted reconstruction](../../EXAMPLES/prompts/real2sim/depth_assisted.txt)
- [Multiview-assisted reconstruction](../../EXAMPLES/prompts/real2sim/multiview_assisted.txt)

The [skill](../../agent_skills/extensions/real2sim/SKILL.md) describes the
workflow and scene interface; the [tool reference](../../agent_skills/extensions/real2sim/references/tools.md)
lists commands. For character rigging and animation, follow the repository's
[motion skill](../../agent_skills/asset_qa/motion/SKILL.md).
Configure model credentials and reasoning settings in the agent client.
