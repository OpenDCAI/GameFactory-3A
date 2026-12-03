#!/usr/bin/env bash
set -euo pipefail

# Linux setup for the Puppeteer rigging runtime on CUDA 12.8 / PyTorch 2.11.
# Use this instead of install.sh on GPUs that the cu118 wheels cannot drive
# (NVIDIA Blackwell, RTX 50 series, sm_120). install.sh stays the reference
# for older GPUs. MoMask is not installed by this script.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PUPPETEER_ENV="${A3GF_PUPPETEER_ENV:-gamefactory3a-puppeteer}"
RETARGET_ENV="${A3GF_RETARGET_ENV:-gamefactory3a-retarget-bpy}"
PUPPETEER_COMMIT="1c0f9fc6ad209667a0ec5ceac9b59964938a8b51"
PYTHON_VERSION="3.12"
TORCH_VERSION="2.11.0"
TORCHVISION_VERSION="0.26.0"
TORCHAUDIO_VERSION="2.11.0"
CUDA_TAG="cu128"
CUDA_VERSION="12.8"
FLASH_ATTN_VERSION="2.8.3.post2"
TORCH_SCATTER_VERSION="2.1.2"
PYTORCH3D_REF="33824be3cbc87a7dd1db0f6a9a9de9ac81b2d0ba"  # v0.7.9
CONSTRAINTS="${SCRIPT_DIR}/constraints_cu128.txt"

usage() {
  cat <<'EOF'
Usage: bash scripts/asset_env_setup/gen_motion/install_cu128.sh [options]

Install the pinned Puppeteer rigging runtime (Python 3.12, PyTorch 2.11.0,
CUDA 12.8) and the Blender-retarget runtime on Linux or WSL2. flash-attn and
pytorch3d are compiled from source for the selected CUDA architectures.

Options:
  --skip-weights     do not download the Puppeteer checkpoints
  --skip-pytorch3d   do not build pytorch3d (only Puppeteer's video-guided
                     animation stage imports it; rigging does not)
  --skip-retarget    do not create the Blender-retarget environment
  -h, --help         show this help

Optional environment variables:
  A3GF_RUNTIME_ROOT    sources and weights directory
  A3GF_CACHE_ROOT      download and build cache directory
  A3GF_CONDA_BIN       Conda executable when it is not on PATH
  A3GF_CUDA_ARCH_LIST  CUDA architectures to compile for, ';'-separated, from
                       8.0, 9.0, 10.0, 12.0 (default: 12.0; e.g. "8.0;12.0")
  A3GF_PUPPETEER_ENV   Conda environment name (default: gamefactory3a-puppeteer)
  A3GF_RETARGET_ENV    Conda environment name (default: gamefactory3a-retarget-bpy)
  MAX_JOBS             extension build jobs (default: 4)

An existing Puppeteer environment is reused only if it already is a
Python 3.12 / PyTorch 2.11.0+cu128 environment. To keep a cu118 environment
built by install.sh, give this one another name with A3GF_PUPPETEER_ENV and
point A3GF_PUPPETEER_PYTHON at it.
EOF
}

DOWNLOAD_WEIGHTS=1
BUILD_PYTORCH3D=1
INSTALL_RETARGET=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-weights) DOWNLOAD_WEIGHTS=0 ;;
    --skip-pytorch3d) BUILD_PYTORCH3D=0 ;;
    --skip-retarget) INSTALL_RETARGET=0 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

[[ "$(uname -s)" == "Linux" ]] || {
  echo "This installer targets Linux. Windows users can run it in WSL2." >&2
  exit 2
}

RUNTIME_ROOT="${A3GF_RUNTIME_ROOT:-${XDG_DATA_HOME:-${HOME}/.local/share}/gamefactory3a}"
CACHE_ROOT="${A3GF_CACHE_ROOT:-${XDG_CACHE_HOME:-${HOME}/.cache}/gamefactory3a}"
CONDA_BIN="${A3GF_CONDA_BIN:-${CONDA_EXE:-$(command -v conda || true)}}"

[[ -n "${CONDA_BIN}" ]] && "${CONDA_BIN}" --version >/dev/null 2>&1 || {
  echo "Conda was not found. Install Miniforge or set A3GF_CONDA_BIN." >&2
  exit 2
}
command -v git >/dev/null 2>&1 || {
  echo "Git is required to clone Puppeteer." >&2
  exit 2
}
[[ -f "${CONSTRAINTS}" ]] || {
  echo "Missing pin file: ${CONSTRAINTS}" >&2
  exit 2
}

# flash-attn 2.8.3 only knows sm_80, sm_90, sm_100 and sm_120, so the list is
# limited to what both source builds can honour.
CUDA_ARCH_LIST="${A3GF_CUDA_ARCH_LIST:-12.0}"
ARCH_PATTERN='^(8\.0|9\.0|10\.0|12\.0)(;(8\.0|9\.0|10\.0|12\.0))*$'
[[ "${CUDA_ARCH_LIST}" =~ ${ARCH_PATTERN} ]] || {
  echo "A3GF_CUDA_ARCH_LIST must be a ';'-separated list of 8.0, 9.0, 10.0, 12.0; got: ${CUDA_ARCH_LIST}" >&2
  exit 2
}

export A3GF_RUNTIME_ROOT="${RUNTIME_ROOT}"
export A3GF_CACHE_ROOT="${CACHE_ROOT}"
export HF_HOME="${CACHE_ROOT}/huggingface"
export PIP_CACHE_DIR="${CACHE_ROOT}/pip"
export TORCH_HOME="${CACHE_ROOT}/torch"
export CONDA_PKGS_DIRS="${CACHE_ROOT}/conda-pkgs"
export CONDA_CHANNEL_PRIORITY="strict"
export MAX_JOBS="${MAX_JOBS:-4}"

mkdir -p "${RUNTIME_ROOT}/sources" "${RUNTIME_ROOT}/test_assets" \
  "${RUNTIME_ROOT}/logs" "${HF_HOME}" "${PIP_CACHE_DIR}" \
  "${TORCH_HOME}" "${CONDA_PKGS_DIRS}"

clone_pinned() {
  local url="$1" destination="$2" commit="$3"
  if [[ -d "${destination}/.git" ]] && \
     [[ "$(git -C "${destination}" rev-parse HEAD 2>/dev/null || true)" == "${commit}" ]]; then
    echo "Using pinned source already present: ${destination}"
    return
  fi
  [[ -d "${destination}/.git" ]] || git clone "${url}" "${destination}"
  git -C "${destination}" fetch origin "${commit}"
  git -C "${destination}" checkout --detach "${commit}"
}

env_exists() {
  "${CONDA_BIN}" env list | awk -v name="$1" '$1 == name { found = 1 } END { exit !found }'
}

# `conda run` does not forward stdin; pass code with -c or as a file.
env_run() {
  local environment="$1"
  shift
  "${CONDA_BIN}" run --no-capture-output -n "${environment}" "$@"
}

# Puppeteer pip installs resolve against the committed pins. The file is
# passed as an argument because pip splits PIP_CONSTRAINT on whitespace.
puppeteer_pip() {
  env_run "${PUPPETEER_ENV}" python -m pip install \
    -c "${CONSTRAINTS}" \
    --extra-index-url "https://download.pytorch.org/whl/${CUDA_TAG}" "$@"
}

PUPPETEER_SRC="${RUNTIME_ROOT}/sources/Puppeteer"
clone_pinned https://github.com/Seed3D/Puppeteer.git \
  "${PUPPETEER_SRC}" "${PUPPETEER_COMMIT}"
git -C "${PUPPETEER_SRC}" submodule update --init --recursive

if env_exists "${PUPPETEER_ENV}"; then
  # Never install cu128 packages into an environment built for something else
  # (for example the cu118 environment that install.sh creates by this name).
  A3GF_EXPECT_PYTHON="${PYTHON_VERSION}" \
  A3GF_EXPECT_TORCH="${TORCH_VERSION}+${CUDA_TAG}" \
  env_run "${PUPPETEER_ENV}" python -c '
import os, sys
want_python = os.environ["A3GF_EXPECT_PYTHON"]
have_python = "%d.%d" % sys.version_info[:2]
problems = []
if have_python != want_python:
    problems.append("Python %s (needs %s)" % (have_python, want_python))
try:
    import torch
except ImportError:
    torch = None
if torch is not None and torch.__version__ != os.environ["A3GF_EXPECT_TORCH"]:
    problems.append("torch %s (needs %s)" % (torch.__version__, os.environ["A3GF_EXPECT_TORCH"]))
if problems:
    sys.exit("existing environment has " + ", ".join(problems))
' || {
    echo "Conda environment '${PUPPETEER_ENV}' exists but is not a cu128 Puppeteer environment." >&2
    echo "Remove it, or choose another name with A3GF_PUPPETEER_ENV." >&2
    exit 2
  }
else
  "${CONDA_BIN}" create -n "${PUPPETEER_ENV}" -y --override-channels \
    -c conda-forge "python=${PYTHON_VERSION}" pip
fi
"${CONDA_BIN}" install -n "${PUPPETEER_ENV}" -y --override-channels \
  -c conda-forge \
  "python=${PYTHON_VERSION}" pip "cmake=4.5.1" "ninja=1.13.2" \
  "gcc_linux-64=13.4.0" "gxx_linux-64=13.4.0" \
  "cuda-version=${CUDA_VERSION}" "cuda-nvcc=12.8.93" \
  "cuda-cudart-dev=12.8.90" "cuda-nvrtc-dev=12.8.93" \
  "cuda-cccl=12.8.90" "cuda-driver-dev=12.8.90" \
  "libcublas-dev=12.8.5.5" "libcusparse-dev=12.5.8.93" \
  "libcusolver-dev=11.7.3.90" "libcufft-dev=11.3.3.83" \
  "libcurand-dev=10.3.9.90" "libopengl=1.7.0" "numpy=1.26.4"

puppeteer_pip \
  "torch==${TORCH_VERSION}+${CUDA_TAG}" \
  "torchvision==${TORCHVISION_VERSION}+${CUDA_TAG}" \
  "torchaudio==${TORCHAUDIO_VERSION}+${CUDA_TAG}"
puppeteer_pip "cython==0.29.36" "setuptools==69.5.1" "wheel==0.43.0"
puppeteer_pip "tetgen==0.5.2" --no-build-isolation

# xformers is pinned upstream to the torch 2.1 ABI and is not imported by the
# rigging stages; cython and tetgen are installed above.
PUPPETEER_REQUIREMENTS="${CACHE_ROOT}/puppeteer-requirements-${CUDA_TAG}.txt"
tr -d '\r' < "${PUPPETEER_SRC}/requirements.txt" \
  | awk '!/^(xformers|cython|tetgen)([=<>! ]|$)/' > "${PUPPETEER_REQUIREMENTS}"
puppeteer_pip -r "${PUPPETEER_REQUIREMENTS}"

# Source builds. The conda-forge cuda-nvcc activation script exports a
# TORCH_CUDA_ARCH_LIST with entries PyTorch 2.11 rejects ("Unknown CUDA arch
# (10.1)") unless the variable is already set, so it is set here. A marker
# file records what each build targeted: a changed architecture list rebuilds
# instead of reusing an installed or cached wheel.
export TORCH_CUDA_ARCH_LIST="${CUDA_ARCH_LIST}"
export FLASH_ATTN_CUDA_ARCHS="${CUDA_ARCH_LIST//./}"
export FLASH_ATTENTION_FORCE_BUILD=TRUE
export FORCE_CUDA=1
export A3GF_CONSTRAINTS="${CONSTRAINTS}"
export A3GF_BUILD_TAG="torch==${TORCH_VERSION}+${CUDA_TAG} archs=${CUDA_ARCH_LIST}"

build_from_source() {
  # $1 importable module, $2 pip requirement
  A3GF_BUILD_MODULE="$1" A3GF_BUILD_REQUIREMENT="$2" \
  env_run "${PUPPETEER_ENV}" bash -c '
    set -euo pipefail
    export CUDA_HOME="${CONDA_PREFIX}"
    marker="${CONDA_PREFIX}/.a3gf_build_${A3GF_BUILD_MODULE}"
    want="${A3GF_BUILD_REQUIREMENT} ${A3GF_BUILD_TAG}"
    if [[ -f "${marker}" ]] && [[ "$(cat "${marker}")" == "${want}" ]] && \
       python -c "import ${A3GF_BUILD_MODULE}" >/dev/null 2>&1; then
      echo "Already built: ${want}"
      exit 0
    fi
    rm -f "${marker}"
    python -m pip install -c "${A3GF_CONSTRAINTS}" "${A3GF_BUILD_REQUIREMENT}" \
      --no-build-isolation --no-deps --no-cache-dir --force-reinstall \
      --no-binary flash-attn
    printf "%s" "${want}" > "${marker}"
  '
}

build_from_source flash_attn "flash-attn==${FLASH_ATTN_VERSION}"
puppeteer_pip "torch-scatter==${TORCH_SCATTER_VERSION}" \
  -f "https://data.pyg.org/whl/torch-${TORCH_VERSION}+${CUDA_TAG}.html"
if [[ "${BUILD_PYTORCH3D}" -eq 1 ]]; then
  build_from_source pytorch3d \
    "pytorch3d @ git+https://github.com/facebookresearch/pytorch3d.git@${PYTORCH3D_REF}"
fi

if [[ "${INSTALL_RETARGET}" -eq 1 ]]; then
  env_exists "${RETARGET_ENV}" || \
    "${CONDA_BIN}" create -n "${RETARGET_ENV}" -y -c conda-forge \
      "python=3.11" pip
  "${CONDA_BIN}" install -n "${RETARGET_ENV}" -y -c conda-forge \
    "python=3.11" pip xorg-libsm xorg-libxext xorg-libxrender xorg-libxi \
    libxkbcommon
  env_run "${RETARGET_ENV}" python -m pip install \
    "bpy==4.2.0" "numpy<2" "trimesh>=4.2"
fi

MICHELANGELO="${PUPPETEER_SRC}/skinning/third_partys/Michelangelo"
[[ -e "${MICHELANGELO}" ]] || \
  ln -s ../../skeleton/third_partys/Michelangelo "${MICHELANGELO}"

if [[ "${DOWNLOAD_WEIGHTS}" -eq 1 ]]; then
  env_run "${PUPPETEER_ENV}" python \
    "${SCRIPT_DIR}/download_weights.py" --skip-momask
fi

# Fail here, not at the first rig, if the GPU cannot run what was built. Each
# check calls into the compiled extension and reads the result back.
A3GF_CHECK_PYTORCH3D="${BUILD_PYTORCH3D}" \
env_run "${PUPPETEER_ENV}" python -c '
import os
import torch, torch_scatter
from flash_attn import flash_attn_func
assert torch.cuda.is_available(), "CUDA is not available to PyTorch"
cap = torch.cuda.get_device_capability(0)
print("torch", torch.__version__, "device", torch.cuda.get_device_name(0), "sm_%d%d" % cap)
print("torch arch list", torch.cuda.get_arch_list())
q = torch.randn(1, 64, 4, 32, device="cuda", dtype=torch.float16)
out = flash_attn_func(q, q, q, causal=True)
assert bool(torch.isfinite(out.float()).all().item()), "flash-attn returned non-finite values"
src = torch.tensor([[1.0], [5.0], [3.0]], device="cuda")
index = torch.tensor([0, 0, 1], device="cuda")
best, _ = torch_scatter.scatter_max(src, index, dim=0)
assert best.flatten().tolist() == [5.0, 3.0], best
print("flash-attn and torch-scatter ran on the GPU")
if os.environ["A3GF_CHECK_PYTORCH3D"] == "1":
    from pytorch3d.ops import knn_points
    points = torch.tensor([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [5.0, 0.0, 0.0]]], device="cuda")
    nearest = knn_points(points, points, K=2).idx[0, :, 1].tolist()
    assert nearest == [1, 0, 1], nearest
    print("pytorch3d ran on the GPU")
'

PUPPETEER_PYTHON="$(env_run "${PUPPETEER_ENV}" python -c 'import sys; print(sys.executable)')"
echo "Puppeteer (${CUDA_TAG}) is ready under ${RUNTIME_ROOT}."
echo
echo "Before running the real pipeline:"
printf '  export A3GF_RUNTIME_ROOT=%q\n' "${RUNTIME_ROOT}"
printf '  export A3GF_CACHE_ROOT=%q\n' "${CACHE_ROOT}"
printf '  export A3GF_PUPPETEER_MODEL_PATH=%q\n' "${PUPPETEER_SRC}"
printf '  export A3GF_PUPPETEER_PYTHON=%q\n' "${PUPPETEER_PYTHON}"
if [[ "${INSTALL_RETARGET}" -eq 1 ]]; then
  RETARGET_PYTHON="$(env_run "${RETARGET_ENV}" python -c 'import sys; print(sys.executable)')"
  printf '  export A3GF_RETARGET_BPY_PYTHON=%q\n' "${RETARGET_PYTHON}"
fi
cat <<'EOF'

PyTorch >= 2.6 refuses the pickled objects inside the Puppeteer checkpoints.
After checking their SHA-256 against docs/blackwell-port.md, allow them with:
  export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1
This lets torch.load execute code contained in the checkpoint files.

MoMask is not installed by this script; runtime_env.sh expects all three
motion environments, so export the variables above instead of sourcing it.
EOF

if [[ "${DOWNLOAD_WEIGHTS}" -eq 0 ]]; then
  echo
  echo "Download weights later with:"
  printf '  %q run -n %q python %q --skip-momask\n' \
    "${CONDA_BIN}" "${PUPPETEER_ENV}" "${SCRIPT_DIR}/download_weights.py"
fi
