# Puppeteer rigging on NVIDIA Blackwell (RTX 50 series, CUDA 12.8)

`scripts/asset_env_setup/gen_motion/install.sh` pins PyTorch 2.1.1 + CUDA 11.8.
Those wheels contain no `sm_120` kernels, so they cannot drive Blackwell GPUs
(RTX 50 series, compute capability 12.0). `install_cu128.sh` builds the same
Puppeteer rigging runtime on PyTorch 2.11.0 + CUDA 12.8 instead. The cu118
pins in `install.sh` are unchanged and it remains the reference for older GPUs.

Scope: Puppeteer skeleton + skinning (`--task-type rig`) and the Blender
retarget runtime. MoMask (`text_to_motion`, `humanoid`) is **not** ported.

## Install

Linux or WSL2 with a working `nvidia-smi`, Conda (Miniforge) and Git. No
system compiler or CUDA toolkit is needed; both come from conda-forge.

```bash
bash scripts/asset_env_setup/gen_motion/install_cu128.sh
```

Options: `--skip-weights`, `--skip-pytorch3d`, `--skip-retarget`. Environment
variables are listed by `--help`.

- `A3GF_CUDA_ARCH_LIST` (default `12.0`) selects the architectures the source
  builds target: a `;`-separated list drawn from `8.0`, `9.0`, `10.0`, `12.0`
  (the set flash-attn 2.8.3 can build), for example `"8.0;12.0"`. Changing it
  rebuilds flash-attn and pytorch3d on the next run.
- The installer refuses to touch an existing `gamefactory3a-puppeteer`
  environment that is not Python 3.12 / PyTorch 2.11.0+cu128, such as one built
  by `install.sh`. Set `A3GF_PUPPETEER_ENV` to keep both side by side.

`runtime_env.sh` resolves all three motion environments including MoMask, so
after this installer export the variables it prints instead of sourcing it:

```bash
export A3GF_PUPPETEER_MODEL_PATH="$HOME/.local/share/gamefactory3a/sources/Puppeteer"
export A3GF_PUPPETEER_PYTHON="<conda>/envs/gamefactory3a-puppeteer/bin/python"
export A3GF_RETARGET_BPY_PYTHON="<conda>/envs/gamefactory3a-retarget-bpy/bin/python"
export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1   # see "Checkpoint loading" first

python pipeline/assets_gen/gen_motion/run.py --task-type rig \
  --game <game_id> --task-id <task_id> --target-mesh <mesh.glb>
```

The controller interpreter that runs `run.py` needs `trimesh` to convert the
input mesh.

## Checkpoint loading

Since PyTorch 2.6, `torch.load` defaults to `weights_only=True`, and all four
official checkpoints contain pickled objects that this mode rejects:

| Checkpoint | First rejected object | SHA-256 of the file used for this port |
|---|---|---|
| `skeleton/skeleton_ckpts/puppeteer_skeleton_w_diverse_pose.pth` | `argparse.Namespace` | `2af9a75294b34adde314e20a3142e025925377f31637d232456fd09acb714b43` |
| `skinning/skinning_ckpts/puppeteer_skin_w_diverse_pose_depth1.pth` | `argparse.Namespace` | `75e36a7138b3fa859ce6e62699f3856ac231968e4a65c13810a7c45a8aacc1b2` |
| `skeleton/third_partys/Michelangelo/checkpoints/aligned_shape_latents/shapevae-256.ckpt` | `numpy.core.multiarray.scalar` | `0391b81c36240e8f766fedf4265df599884193a5ef65354525074b9a00887454` |
| `skinning/third_partys/PartField/ckpt/model_objaverse.ckpt` | `yacs.config.CfgNode` | `463efc8a3afd3913142aa025e0125c00f16ef452b8de6a132ebe32bbe7877ee4` |

Puppeteer therefore only runs on PyTorch >= 2.6 with
`TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1`, which lets `torch.load` execute code
stored in a checkpoint file. The wrapper does not set it: `download_weights.py`
fetches whatever the Hugging Face repositories currently serve, and
`--skeleton-ckpt` / `--skinning-ckpt` accept arbitrary files. Compare
`sha256sum` output with the table, then export the variable yourself. Without
it, `PuppeteerModel` fails with PyTorch's "Weights only load failed" error and
a hint naming the variable. PyTorch 2.1 (the cu118 path) loads these files
without any check, as it always has.

## Pins

| Component | cu118 (`install.sh`) | cu128 (`install_cu128.sh`) | How |
|---|---|---|---|
| Python | 3.10.13 | 3.12 | conda-forge |
| PyTorch / torchvision / torchaudio | 2.1.1 / 0.16.1 / 2.1.1 | 2.11.0 / 0.26.0 / 2.11.0 (`+cu128`) | PyTorch wheel index |
| CUDA compiler | `cuda-nvcc` 11.8.89 | `cuda-nvcc` 12.8.93 (`cuda-version=12.8`) | conda-forge |
| GCC | 11 | 13.4.0 | conda-forge |
| flash-attn | 2.6.3, source | 2.8.3.post2, source | no prebuilt wheel exists for PyTorch 2.11 |
| torch-scatter | PyG wheel `torch-2.1.1+cu118` | 2.1.2, PyG wheel `torch-2.11.0+cu128` | prebuilt |
| pytorch3d | FB wheel `py310_cu118_pyt211` | 0.7.9 (`33824be`), source | no prebuilt wheel exists |
| tetgen / cython | 0.5.2 / 0.29.36 | 0.5.2 / 0.29.36 | source, unchanged |
| xformers | 0.0.23 | not installed | pinned to the PyTorch 2.1 ABI; not imported by rigging |
| Puppeteer source | `1c0f9fc` | `1c0f9fc` | unchanged |

The Puppeteer environment's pip packages are pinned in
`scripts/asset_env_setup/gen_motion/constraints_cu128.txt` (a `pip freeze` of
the verified environment, applied as a pip constraints file). pytorch3d is
pinned by commit and the conda toolchain packages by version in the script.
The retarget environment keeps the loose pins of `install.sh`
(`bpy==4.2.0`, `numpy<2`, `trimesh>=4.2`).

## What had to change, and why

1. **Checkpoint loading (`models/gen_motion/puppeteer_model.py`).** See above.
   The only code change is the hint appended to the error message.
2. **`TORCH_CUDA_ARCH_LIST`.** The conda-forge `cuda-nvcc` activation script
   exports an architecture list containing `10.1`, which PyTorch 2.11's
   extension builder rejects (`Unknown CUDA arch (10.1) or GPU not supported`).
   The installer sets the list before activation for both source builds.
3. **CUDA library headers.** pytorch3d includes PyTorch headers that need
   `cusparse.h` and friends, so the `lib*-dev` conda packages are installed.
4. **`libxkbcommon`.** `install.sh` asked conda for `libxkbcommon.so.0`, which
   is a file name, not a package, and the retarget environment could not be
   created (`PackagesNotFoundInChannelsError`, conda 26.9.4). Both installers
   now request `libxkbcommon`. This is the only change to `install.sh`.

No Puppeteer source file is patched.

## Measurements

RTX 5080 (16303 MiB, driver 621.47), WSL2 Ubuntu 24.04, 32 threads, 30 GB RAM,
`MAX_JOBS=4`, `A3GF_CUDA_ARCH_LIST=12.0`. An Unreal Editor was using
6600-7500 MiB of the same GPU throughout.

| Install step | Time |
|---|---|
| Conda environment with CUDA 12.8 compiler | 13 s |
| PyTorch wheels | 112 s |
| cython, tetgen (source), Puppeteer requirements | 115 s |
| flash-attn 2.8.3.post2 from source, `sm_120` only | 1388 s |
| torch-scatter wheel | 3 s |
| pytorch3d 0.7.9 from source | 240 s |
| Retarget environment (bpy 4.2.0) | 21 s |
| Weights download (network dependent) | 99 s |

| Disk | Size |
|---|---|
| `gamefactory3a-puppeteer` environment | 14 GB |
| `gamefactory3a-retarget-bpy` environment | 1.7 GB |
| Puppeteer weights (5 files) | 10.5 GiB |
| Puppeteer sources incl. submodules | 0.3 GB |
| pip + conda download caches | 4.0 GB |

| Rig run (`run.py --task-type rig`, seed 42) | Mesh | Joints | Wall time | Peak GPU memory above baseline |
|---|---|---|---|---|
| Humanoid fixture, first run | 13.7k verts | 13 | 87 s | 7816 MiB |
| Humanoid fixture rotated upright | 13.7k verts | 22 | 55 s | 8110 MiB |
| Horse, 49k triangles | 36.8k verts | 42 | 77 s | 8312 MiB |
| Horse, repeated | 36.8k verts | 42 | 62 s | 4971 MiB |

GPU memory was sampled with `nvidia-smi` every 0.5 s and includes whatever the
other applications on the GPU did in that window, so read the peak as a range
of roughly 5000-8300 MiB. Total use reached 15300 of 16303 MiB while the editor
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
- CPU suites unchanged: `test.test_vibe_rigging test.test_vibe_motion` 75/75
  with scipy 1.15.3 and 1.16.3 (scipy 1.17.1 fails 19 of them, as before the
  port); `test.test_gen_motion` 41 run, 2 skipped; `test/harness/smoke.py` 6
  kinds.

Not verified: `TestGenMotionRealHumanoidIntegration` (needs MoMask), the cu118
path on an older GPU, architecture lists other than `12.0`, and Puppeteer's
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

## Notes

- The humanoid fixture from `create_humanoid_glb.py` stores height along Z in a
  glTF file (glTF is Y-up), so glTF-compliant importers show it lying on its
  back, and Puppeteer finds 13 joints on it instead of the 22 it finds on the
  same mesh rotated upright.
- `conda run` does not forward stdin; pass Python code with `-c` or as a file.
