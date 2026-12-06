# Motion runtimes on NVIDIA Blackwell (RTX 50 series, CUDA 12.8)

`scripts/asset_env_setup/gen_motion/install.sh` pins PyTorch 2.1.1 + CUDA 11.8.
Those wheels contain no `sm_120` kernels, so they cannot drive Blackwell GPUs
(RTX 50 series, compute capability 12.0). `install_cu128.sh` builds the two
PyTorch runtimes (Puppeteer, MoMask) on PyTorch 2.11.0 + CUDA 12.8 instead,
plus the same Blender retarget runtime. The PyTorch and CUDA pins in
`install.sh` are unchanged and it remains the reference for older GPUs.

Scope: Puppeteer skeleton + skinning (`--task-type rig`), MoMask
(`text_to_motion`), the Blender retarget runtime, and the chain of all three
(`humanoid`).

## Install

Linux or WSL2 with a working `nvidia-smi`, Conda (Miniforge), Git and `flock`
(util-linux). No system compiler or CUDA toolkit is needed; both come from
conda-forge.

```bash
bash scripts/asset_env_setup/gen_motion/install_cu128.sh
```

Options: `--skip-weights`, `--skip-pytorch3d`, `--skip-retarget`,
`--skip-momask`. Environment variables are listed by `--help`.

- `A3GF_CUDA_ARCH_LIST` (default `12.0`) selects the architectures the source
  builds target: a `;`-separated list drawn from `8.0`, `9.0`, `10.0`, `12.0`
  (the set flash-attn 2.8.3 can build), for example `"8.0;12.0"`. Changing it
  rebuilds flash-attn and pytorch3d on the next run.
- Environment names must match `^[A-Za-z0-9][A-Za-z0-9._-]*$` and may not be
  `base` or `root`. They are looked up in conda's `envs_dirs`; each is resolved
  once to a path and that path is used for every later step. A name that
  exists in more than one `envs_dirs` entry is refused. A new environment goes
  into the first `envs_dirs` entry that is writable.
- One installer run at a time per environment: the installer holds a lock
  file `.a3gf_install_cu128.<name>.lock` beside each environment while it
  runs. The (empty) lock files stay in the envs directory afterwards.
- The installer changes an existing environment only if it created it (it
  leaves the marker file `.a3gf_install_cu128` inside), so an environment built
  by `install.sh` under the same name is refused. Set `A3GF_PUPPETEER_ENV` /
  `A3GF_MOMASK_ENV` to keep both side by side. An unmarked retarget
  environment is used as it is if its own `bin/python` is Python 3.11 and
  imports bpy 4.2.0, mathutils, numpy and trimesh. `A3GF_ADOPT_ENVS=1` takes
  over other unmarked environments that already have the expected Python
  (3.12 / 3.11 / 3.11) and, for Puppeteer and MoMask, PyTorch 2.11.0+cu128.
- An environment marked for another role, a marker that is not a regular
  file, and a partly created directory are always refused and have to be
  removed by hand; the installer deletes nothing.
- In the other direction, `install.sh` refuses any of its three target names
  that carries the marker (a retarget marker on the retarget name is fine),
  before it writes anything.
- The GPU checks run before the weights are downloaded.

`runtime_env.sh` looks up all three default environment names. Source it only
after a complete install with default names; after `--skip-momask`,
`--skip-retarget` or with other names, export the variables the installer
prints instead.

```bash
source scripts/asset_env_setup/gen_motion/runtime_env.sh
export A3GF_PUPPETEER_TRUST_CHECKPOINTS=1   # see "Checkpoint loading" first

python pipeline/assets_gen/gen_motion/run.py --task-type rig \
  --game <game_id> --task-id <task_id> --target-mesh <mesh.glb>
python pipeline/assets_gen/gen_motion/run.py --task-type humanoid \
  --game <game_id> --task-id <task_id> --target-mesh <humanoid.glb> \
  --prompt "A person walks forward and waves." --motion-length 40 --in-place
```

The controller interpreter that runs `run.py` needs `trimesh` to convert the
input mesh.

## Checkpoint loading

Since PyTorch 2.6, `torch.load` defaults to `weights_only=True`, and all four
official Puppeteer checkpoints contain pickled objects that this mode rejects:

| Checkpoint | First rejected object | SHA-256 of the file used for this port |
|---|---|---|
| `skeleton/skeleton_ckpts/puppeteer_skeleton_w_diverse_pose.pth` | `argparse.Namespace` | `2af9a75294b34adde314e20a3142e025925377f31637d232456fd09acb714b43` |
| `skinning/skinning_ckpts/puppeteer_skin_w_diverse_pose_depth1.pth` | `argparse.Namespace` | `75e36a7138b3fa859ce6e62699f3856ac231968e4a65c13810a7c45a8aacc1b2` |
| `skeleton/third_partys/Michelangelo/checkpoints/aligned_shape_latents/shapevae-256.ckpt` | `numpy.core.multiarray.scalar` | `0391b81c36240e8f766fedf4265df599884193a5ef65354525074b9a00887454` |
| `skinning/third_partys/PartField/ckpt/model_objaverse.ckpt` | `yacs.config.CfgNode` | `463efc8a3afd3913142aa025e0125c00f16ef452b8de6a132ebe32bbe7877ee4` |

Puppeteer therefore only runs on PyTorch >= 2.6 with PyTorch's
`TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1`, which lets `torch.load` execute code
stored in a checkpoint file. The wrapper does not set it on its own:
`download_weights.py` fetches whatever the Hugging Face repositories currently
serve, and `--skeleton-ckpt` / `--skinning-ckpt` accept arbitrary files.
Compare `sha256sum` output with the table, then export
`A3GF_PUPPETEER_TRUST_CHECKPOINTS=1`; `PuppeteerModel` then sets the PyTorch
variable for the Puppeteer subprocesses only. With neither variable set,
`PuppeteerModel` fails with PyTorch's "Weights only load failed" error and a
hint naming the variable. PyTorch 2.1 (the cu118 path) loads these files
without any check, as it always has.

How the wrapper treats PyTorch's own variables when they are already set in
the caller's environment:

- `TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1` alone is passed on to Puppeteer
  unchanged, so it enables unrestricted loading there without the `A3GF_`
  flag.
- `TORCH_FORCE_WEIGHTS_ONLY_LOAD=1` wins over both
  `A3GF_PUPPETEER_TRUST_CHECKPOINTS` and an inherited
  `TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD` (PyTorch 2.11 rejects both force
  variables together, so the second is not passed on). Puppeteer then fails
  and the hint says to unset it and set the trust flag.

The four MoMask checkpoints load under the default check and need no opt-in;
`MoMaskModel` removes `TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD` from its subprocess
environment. `download_weights.py` accepts the MoMask archive
(`momask_humanml3d_models.zip`, 188067025 bytes) only if its SHA-256 is
`3ed737fe352c4cdc671b0c133d6c0090690468d58832bd883686188d5f333ec7`; a completed
download that is not a ZIP file or has another digest is not kept. Checkpoint
files that already match the archive are left alone and changed ones are
replaced one file at a time, after all paths were checked for conflicts. The
checkpoint directory itself may be a symbolic link (for example to another
disk); links to entries inside it are refused. This applies to `install.sh`
users too.

## Pins

Puppeteer environment:

| Component | cu118 (`install.sh`) | cu128 (`install_cu128.sh`) | How |
|---|---|---|---|
| Python | 3.10.13 | 3.12 | conda-forge |
| PyTorch / torchvision / torchaudio | 2.1.1 / 0.16.1 / 2.1.1 | 2.11.0 / 0.26.0 / 2.11.0 (`+cu128`) | PyTorch wheel index |
| CUDA compiler | `cuda-nvcc` 11.8.89 (channel `nvidia/label/cuda-11.8.0`) | `cuda-nvcc` 12.8.93 (`cuda-version=12.8`) | conda-forge for cu128 |
| GCC | 11 | 13.4.0 | conda-forge |
| flash-attn | 2.6.3 via pip | 2.8.3.post2 | cu128: built from source (`FLASH_ATTENTION_FORCE_BUILD=TRUE`) for the selected architectures |
| torch-scatter | PyG wheel `torch-2.1.1+cu118` | 2.1.2, PyG wheel `torch-2.11.0+cu128` | prebuilt |
| pytorch3d | FB wheel `py310_cu118_pyt211` | 0.7.9 (`33824be`) | cu128: built from source |
| tetgen / cython | 0.5.2 / 0.29.36 | 0.5.2 / 0.29.36 | unchanged |
| xformers | 0.0.23 | not installed | pinned to the PyTorch 2.1 ABI; not imported by rigging |
| Puppeteer source | `1c0f9fc` | `1c0f9fc` | unchanged |

MoMask environment (no compiled add-ons):

| Component | cu118 (`install.sh`) | cu128 (`install_cu128.sh`) | Why |
|---|---|---|---|
| Python | 3.10 | 3.11 | numpy 1.23.5 has no Python 3.12 wheel |
| PyTorch / torchvision / torchaudio | 2.1.1 / 0.16.1 / 2.1.1 | 2.11.0 / 0.26.0 / 2.11.0 (`+cu128`) | `sm_120` |
| numpy | 1.23.5 | 1.23.5 | pin kept from `install.sh`; MoMask imports `numpy.core.umath_tests`, which numpy 1.26 refuses to load |
| matplotlib | `>=3.6,<3.8` | 3.7.5 | unchanged range |
| CLIP | `openai/CLIP` HEAD | commit `d05afc4` | pinned |
| gdown | 6.5.2 (was 4.7.1) | 6.5.2 | 4.7.1 can no longer download the weights archive |
| chumpy | 0.70 | not installed | no MoMask module imports it |
| MoMask source | `94a6636` | `94a6636` | unchanged |

The pip packages are pinned in
`scripts/asset_env_setup/gen_motion/constraints_cu128.txt` (Puppeteer) and
`constraints_momask_cu128.txt` (MoMask): each a `pip freeze` of the verified
environment, applied as a pip constraints file. pytorch3d and CLIP are
pinned by commit and the conda toolchain packages by version in the script.
The retarget environment keeps the loose pins of `install.sh`
(`bpy==4.2.0`, `numpy<2`, `trimesh>=4.2`) and installs neither PyTorch nor
CUDA.

## What had to change, and why

1. **Checkpoint loading (`models/gen_motion/puppeteer_model.py`,
   `momask_model.py`, `download_weights.py`).** See above: an explicit opt-in
   for Puppeteer with a hint in the error message, no opt-out reaching MoMask,
   and a digest check on the MoMask archive.
2. **`TORCH_CUDA_ARCH_LIST`.** The conda-forge `cuda-nvcc` activation script
   exports an architecture list containing `10.1`, which PyTorch 2.11's
   extension builder rejects (`Unknown CUDA arch (10.1) or GPU not supported`).
   The installer sets the list before activation for both source builds.
3. **CUDA library headers.** pytorch3d includes PyTorch headers that need
   `cusparse.h` and friends, so the `lib*-dev` conda packages are installed.
4. **`libxkbcommon`.** `install.sh` asked conda for `libxkbcommon.so.0`, which
   is a file name, not a package, and the retarget environment could not be
   created (`PackagesNotFoundInChannelsError`, conda 26.9.4). Both installers
   now request `libxkbcommon`.
5. **gdown.** With `gdown==4.7.1`, the MoMask archive download fails at once
   ("Cannot retrieve the public link of the file"); 6.5.2 downloads it. Both
   installers now pin 6.5.2. (Checked for `install.sh` only as far as pip
   resolving 6.5.2 for Python 3.10.) Items 4 and 5 and the marker check
   described under "Install" are the only changes to `install.sh`. That check
   reads `conda info --json` with conda's base interpreter and stops the
   installer if it cannot.
6. **MoMask on Python 3.12.** Not possible without patching MoMask: numpy
   1.26 fails `import numpy.core.umath_tests` ("cannot load _umath_tests
   module"). The MoMask environment therefore stays on numpy 1.23.5 and uses
   Python 3.11.

No Puppeteer or MoMask source file is patched.

## Measurements

RTX 5080 (16303 MiB, driver 621.47), WSL2 Ubuntu 24.04, 32 threads, 30 GB RAM,
`MAX_JOBS=4`, `A3GF_CUDA_ARCH_LIST=12.0`. An Unreal Editor was using
6600-7500 MiB of the same GPU throughout.

The step times are from the first build, which was done one step at a time
with cold download caches. They are not parts of the total in the last row,
which is a later single run of the whole installer with warm pip and conda
caches and the Puppeteer weights already present, measured with an earlier
revision of this installer (before the ownership checks were added).

| Install step | Time |
|---|---|
| Conda environment with CUDA 12.8 compiler | 13 s |
| PyTorch wheels | 112 s |
| cython, tetgen (source), Puppeteer requirements | 115 s |
| flash-attn 2.8.3.post2 from source, `sm_120` only | 1388 s |
| torch-scatter wheel | 3 s |
| pytorch3d 0.7.9 from source | 240 s |
| Retarget environment (bpy 4.2.0) | 21 s |
| Puppeteer weights download (network dependent) | 99 s |
| MoMask weights archive (188 MB, network dependent) | 5 s |
| Whole installer in one run, all three environments, caches warm | 1764 s |

| Disk | Size |
|---|---|
| `gamefactory3a-puppeteer` environment | 14 GB |
| `gamefactory3a-momask` environment | 7.4 GB |
| `gamefactory3a-retarget-bpy` environment | 1.7 GB |
| Puppeteer weights (5 files) | 10.5 GiB |
| MoMask checkpoints / CLIP ViT-B/32 (`~/.cache/clip`, fetched on first run) | 194 MB / 338 MB |
| Puppeteer sources incl. submodules | 0.3 GB |
| pip + conda download caches | 4.0 GB |

The humanoid is the fixture written by `create_humanoid_glb.py`. The horse is
a provider-generated mesh decimated to 49k triangles; it is not part of this
repository, so its rows are indicative and cannot be reproduced from here.

| Rig run (`run.py --task-type rig`, seed 42) | Mesh | Joints | Wall time | Peak GPU memory above baseline |
|---|---|---|---|---|
| Humanoid fixture, first run | 13.7k verts | 13 | 87 s | 7816 MiB |
| Humanoid fixture rotated upright | 13.7k verts | 22 | 55 s | 8110 MiB |
| Horse, 49k triangles | 36.8k verts | 42 | 77 s | 8312 MiB |
| Horse, repeated | 36.8k verts | 42 | 62 s | 4971 MiB |

| MoMask run (seed 42, prompt "A person walks forward and waves.", 40 frames) | Wall time | Peak GPU memory above baseline |
|---|---|---|
| `--task-type text_to_motion` | 19 s | 1491 MiB |
| `--task-type humanoid` (rig + motion + retarget, upright humanoid fixture) | 91 s | 7333 MiB |

GPU memory was sampled with `nvidia-smi` every 0.5 s and includes whatever the
other applications on the GPU did in that window, so read the rigging peak as
a range of roughly 5000-8300 MiB. Total use reached 15300 of 16303 MiB while the editor
was open. Two seconds after each run, used memory was within 20 MiB of, or
below, the value before the run: both stages are subprocesses and release
their memory on exit.

Repeating the horse rig gave a byte-identical skeleton and skin weights that
differ by at most 1e-4.

## Verification performed

- `torch.cuda.get_arch_list()` contains `sm_120`; flash-attn, torch-scatter and
  pytorch3d each ran an operation on the GPU.
- Both meshes were rigged through `run.py --task-type rig` and the results
  rendered (skeleton overlay, dominant-weight colours, posed deformation).
- `test.test_gen_motion.TestGenMotionRealIntegration` passed with the
  Puppeteer-rigged humanoid as target (synthetic Mixamo walk, 13 mapped bones).
- `test.test_gen_motion.TestGenMotionRealHumanoidIntegration` (rig, MoMask
  motion, retarget, FBX re-import) passed with environments built by a fresh
  run of the installer. The MoMask preview and the retargeted FBX were
  rendered and looked at: the figure walks and raises an arm.
- CPU suites unchanged: `test.test_vibe_rigging test.test_vibe_motion` 75/75
  with scipy 1.15.3 and 1.16.3 (scipy 1.17.1 fails 19 of them, as before the
  port); `test.test_gen_motion` 52 run, 2 skipped (with
  `A3GF_RETARGET_BPY_PYTHON` set and no real-chain variables);
  `test/harness/smoke.py` 6 kinds.

Not verified: the cu118 path on an older GPU (including `install.sh` with
gdown 6.5.2), architecture lists other than `12.0`, and Puppeteer's
video-guided animation stage.

## Licences of the downloaded weights

GameFactory's Apache-2.0 licence does not cover what the installer downloads.
Check each before using output outside research:

| Weights | Licence |
|---|---|
| `Seed3D/Puppeteer` skeleton and skinning checkpoints | Apache-2.0 |
| `Maikou/Michelangelo` ShapeVAE | LGPL-3.0 |
| `mikaelaangel/partfield-ckpt` (PartField, used by the skinning network) | NVIDIA License: non-commercial research and educational use only (section 3.3) |
| `facebook/opt-350m` (`config.json` only) | model card: `license: other`, `commercial: false` |
| MoMask HumanML3D checkpoints (Google Drive archive) | code MIT; no licence file in the archive. Trained on HumanML3D, which is built from AMASS (licence: non-commercial scientific research, education or artistic projects only). MoMask's README: SMPL, SMPL-X and the datasets "each have their own respective licenses that must also be followed" |
| CLIP ViT-B/32 (downloaded by MoMask on first run to `~/.cache/clip`) | the `openai/CLIP` repository code is MIT; no separate licence statement for the weights was found |

## Notes

- The humanoid fixture from `create_humanoid_glb.py` stores height along Z in a
  glTF file (glTF is Y-up), so glTF-compliant importers show it lying on its
  back, and Puppeteer finds 13 joints on it instead of the 22 it finds on the
  same mesh rotated upright.
- `conda run` does not forward stdin; pass Python code with `-c` or as a file.
