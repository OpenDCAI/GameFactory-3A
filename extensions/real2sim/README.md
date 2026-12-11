# Real2Sim

Build editable Three.js scenes from reference videos with a coding agent.
The extension provides video evidence preparation, spatial prediction adapters,
geometry utilities, scene rendering and video comparison.

| Construction method | Spatial input |
|---|---|
| `procedural` | Video observations and measurements |
| `depth-assisted` | Video plus depth and camera predictions |
| `multiview-assisted` | Video plus multiview geometry and camera predictions |

The coding agent authors and refines geometry, camera, materials, lighting and
animation. Depth and multiview predictions provide supporting spatial evidence.

## Installation

Requirements: Python 3.10+, Node.js 22+, FFmpeg and ffprobe on `PATH`.
Run these commands from the repository root:

```bash
python -m venv extensions/real2sim/.venv
source extensions/real2sim/.venv/bin/activate
pip install -r extensions/real2sim/requirements.txt
npm install --prefix extensions/real2sim
cd extensions/real2sim
npx playwright install chromium
cd ../..
```

For GPU prediction, install the selected backend's Python dependencies,
including PyTorch and OpenCV, following
[Depth Anything 3](https://github.com/ByteDance-Seed/Depth-Anything-3) or
[VGGT](https://github.com/facebookresearch/vggt). DA3 uses a local checkpoint;
the VGGT prediction command downloads official source and weights on first use
and reuses its cache. Model files remain outside the tracked extension.

## Use with a coding agent

Start with the [Real2Sim skill](../../agent_skills/extensions/real2sim/SKILL.md).
It describes method selection, operations, scene interfaces and deliverables.
Detailed commands are in the [tool reference](../../agent_skills/extensions/real2sim/references/tools.md).

Copy an example prompt and give it to your coding agent:

- [Procedural video reconstruction](../../EXAMPLES/prompts/real2sim/procedural.txt)
- [Depth-assisted video reconstruction](../../EXAMPLES/prompts/real2sim/depth_assisted.txt)
- [Multiview-assisted video reconstruction](../../EXAMPLES/prompts/real2sim/multiview_assisted.txt)

Configure model credentials and reasoning settings in the agent client. The
agent uses its file, shell and image tools to operate the pipeline locally or
over SSH. Generated scenes and videos belong in a separate task workspace.
