#!/usr/bin/env bash
set -euo pipefail

# Linux setup for the motion runtimes (Puppeteer rigging, MoMask text-to-motion,
# Blender retarget) on CUDA 12.8 / PyTorch 2.11. Use this instead of install.sh
# on GPUs that the cu118 wheels cannot drive (NVIDIA Blackwell, RTX 50 series,
# sm_120). install.sh stays the reference for older GPUs.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PUPPETEER_ENV="${A3GF_PUPPETEER_ENV:-gamefactory3a-puppeteer}"
MOMASK_ENV="${A3GF_MOMASK_ENV:-gamefactory3a-momask}"
RETARGET_ENV="${A3GF_RETARGET_ENV:-gamefactory3a-retarget-bpy}"
PUPPETEER_COMMIT="1c0f9fc6ad209667a0ec5ceac9b59964938a8b51"
MOMASK_COMMIT="94a6636c9c463b7a9414c3401a6f1b67e6c51824"
CLIP_REF="d05afc436d78f1c48dc0dbf8e5980a9d471f35f6"
PYTHON_VERSION="3.12"
# MoMask imports numpy.core.umath_tests, which numpy >= 1.25 no longer loads,
# so it keeps upstream's numpy 1.23.5. That release has no Python 3.12 wheel.
MOMASK_PYTHON_VERSION="3.11"
TORCH_VERSION="2.11.0"
TORCHVISION_VERSION="0.26.0"
TORCHAUDIO_VERSION="2.11.0"
CUDA_TAG="cu128"
CUDA_VERSION="12.8"
FLASH_ATTN_VERSION="2.8.3.post2"
TORCH_SCATTER_VERSION="2.1.2"
PYTORCH3D_REF="33824be3cbc87a7dd1db0f6a9a9de9ac81b2d0ba"  # v0.7.9
CONSTRAINTS="${SCRIPT_DIR}/constraints_cu128.txt"
MOMASK_CONSTRAINTS="${SCRIPT_DIR}/constraints_momask_cu128.txt"

usage() {
  cat <<'EOF'
Usage: bash scripts/asset_env_setup/gen_motion/install_cu128.sh [options]

Install the pinned Puppeteer, MoMask and Blender-retarget runtimes for
PyTorch 2.11.0 + CUDA 12.8 on Linux or WSL2. flash-attn and pytorch3d are
compiled from source for the selected CUDA architectures.

Options:
  --skip-weights     do not download checkpoints
  --skip-momask      do not create the MoMask environment or fetch its weights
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
  A3GF_MOMASK_ENV      Conda environment name (default: gamefactory3a-momask)
  A3GF_RETARGET_ENV    Conda environment name (default: gamefactory3a-retarget-bpy)
  MAX_JOBS             extension build jobs (default: 4)

An existing Puppeteer or MoMask environment is reused only if this installer
created it (it leaves a marker file in the environment). To keep cu118
environments built by install.sh, give these other names with
A3GF_PUPPETEER_ENV / A3GF_MOMASK_ENV. A3GF_ADOPT_ENVS=1 lets the installer
take over unmarked environments that already have the expected Python
(3.12 / 3.11) and PyTorch 2.11.0+cu128.

The downloaded weights have their own licences; several allow non-commercial
use only. See docs/blackwell-port.md before using output outside research.
EOF
}

DOWNLOAD_WEIGHTS=1
BUILD_PYTORCH3D=1
INSTALL_RETARGET=1
INSTALL_MOMASK=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-weights) DOWNLOAD_WEIGHTS=0 ;;
    --skip-pytorch3d) BUILD_PYTORCH3D=0 ;;
    --skip-retarget) INSTALL_RETARGET=0 ;;
    --skip-momask) INSTALL_MOMASK=0 ;;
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
  echo "Git is required to clone Puppeteer and MoMask." >&2
  exit 2
}
PIN_FILES=("${CONSTRAINTS}")
[[ "${INSTALL_MOMASK}" -eq 1 ]] && PIN_FILES+=("${MOMASK_CONSTRAINTS}")
for pin_file in "${PIN_FILES[@]}"; do
  [[ -f "${pin_file}" ]] || {
    echo "Missing pin file: ${pin_file}" >&2
    exit 2
  }
done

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

# Print the path of a named conda environment, or nothing when it is absent.
# Fails when conda cannot list environments, so that a failed lookup is never
# read as "absent" (conda create -y replaces an existing environment).
env_prefix() {
  local listing
  listing="$("${CONDA_BIN}" env list --json)" || return 1
  [[ "${listing}" == *'"envs"'* ]] || return 1
  printf '%s\n' "${listing}" | awk -v name="$1" -F'"' '
    /"envs_details"/ { done = 1 }
    !done && NF >= 3 {
      n = split($2, parts, "/")
      if (n >= 2 && parts[n] == name && parts[n - 1] == "envs") { found = $2 }
    }
    END { if (found != "") print found }'
}

env_exists() {
  local prefix
  prefix="$(env_prefix "$1")" || {
    echo "Could not list conda environments with ${CONDA_BIN}." >&2
    exit 2
  }
  [[ -n "${prefix}" ]]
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

# The installer only writes into GPU environments it created itself. Each one
# carries a marker file naming its role, so an interrupted install can resume
# while an environment built for something else (for example the cu118
# environments that install.sh creates by the same names) is refused.
ENV_MARKER=".a3gf_install_cu128"

env_marker_value() {
  printf '%s python==%s torch==%s+%s' "$1" "$2" "${TORCH_VERSION}" "${CUDA_TAG}"
}

# Read-only: exits unless <environment> is absent, marked for <role>, or
# explicitly adopted with A3GF_ADOPT_ENVS=1 and already a matching stack.
check_gpu_env() {
  local environment="$1" role="$2" python_version="$3" variable="$4" prefix
  prefix="$(env_prefix "${environment}")" || {
    echo "Could not list conda environments with ${CONDA_BIN}." >&2
    exit 2
  }
  if [[ -z "${prefix}" ]]; then
    if "${CONDA_BIN}" run -n "${environment}" python -c pass >/dev/null 2>&1; then
      echo "Conda can run '${environment}' but does not list it; refusing to create over it." >&2
      exit 2
    fi
    return 0
  fi
  if [[ -f "${prefix}/${ENV_MARKER}" ]] && \
     [[ "$(cat "${prefix}/${ENV_MARKER}")" == "$(env_marker_value "${role}" "${python_version}")" ]]; then
    return 0
  fi
  if [[ "${A3GF_ADOPT_ENVS:-0}" == "1" ]] && \
     A3GF_EXPECT_PYTHON="${python_version}" \
     A3GF_EXPECT_TORCH="${TORCH_VERSION}+${CUDA_TAG}" \
     env_run "${environment}" python -c '
import os, sys
have_python = "%d.%d" % sys.version_info[:2]
if have_python != os.environ["A3GF_EXPECT_PYTHON"]:
    sys.exit("Python %s (needs %s)" % (have_python, os.environ["A3GF_EXPECT_PYTHON"]))
try:
    import torch
except Exception as exc:
    sys.exit("torch cannot be imported: %s" % exc)
if torch.__version__ != os.environ["A3GF_EXPECT_TORCH"]:
    sys.exit("torch %s (needs %s)" % (torch.__version__, os.environ["A3GF_EXPECT_TORCH"]))
'; then
    return 0
  fi
  echo "Conda environment '${environment}' exists but was not created by this installer for ${role}." >&2
  echo "Remove it, choose another name with ${variable}, or set A3GF_ADOPT_ENVS=1 if it" >&2
  echo "already is a Python ${python_version} / PyTorch ${TORCH_VERSION}+${CUDA_TAG} environment for ${role}." >&2
  exit 2
}

# Create <environment> if absent and mark it. Call only after check_gpu_env.
prepare_gpu_env() {
  local environment="$1" role="$2" python_version="$3" prefix
  if ! env_exists "${environment}"; then
    "${CONDA_BIN}" create -n "${environment}" -y --override-channels \
      -c conda-forge "python=${python_version}" pip
  fi
  prefix="$(env_prefix "${environment}")"
  [[ -n "${prefix}" ]] || {
    echo "Conda environment '${environment}' was not found after creation." >&2
    exit 2
  }
  env_marker_value "${role}" "${python_version}" > "${prefix}/${ENV_MARKER}"
}

# Validate every target before the first change to any of them.
ENV_NAMES=("${PUPPETEER_ENV}")
[[ "${INSTALL_MOMASK}" -eq 1 ]] && ENV_NAMES+=("${MOMASK_ENV}")
[[ "${INSTALL_RETARGET}" -eq 1 ]] && ENV_NAMES+=("${RETARGET_ENV}")
if [[ "$(printf '%s\n' "${ENV_NAMES[@]}" | sort | uniq -d | wc -l)" -ne 0 ]]; then
  echo "The Puppeteer, MoMask and retarget environments need distinct names: ${ENV_NAMES[*]}" >&2
  exit 2
fi
check_gpu_env "${PUPPETEER_ENV}" puppeteer "${PYTHON_VERSION}" A3GF_PUPPETEER_ENV
if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  check_gpu_env "${MOMASK_ENV}" momask "${MOMASK_PYTHON_VERSION}" A3GF_MOMASK_ENV
fi

prepare_gpu_env "${PUPPETEER_ENV}" puppeteer "${PYTHON_VERSION}"
if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  prepare_gpu_env "${MOMASK_ENV}" momask "${MOMASK_PYTHON_VERSION}"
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

MOMASK_SRC="${RUNTIME_ROOT}/sources/momask-codes"
if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  clone_pinned https://github.com/EricGuo5513/momask-codes.git \
    "${MOMASK_SRC}" "${MOMASK_COMMIT}"
  "${CONDA_BIN}" install -n "${MOMASK_ENV}" -y --override-channels \
    -c conda-forge "python=${MOMASK_PYTHON_VERSION}" pip ffmpeg "numpy=1.23.5"
  momask_pip() {
    env_run "${MOMASK_ENV}" python -m pip install \
      -c "${MOMASK_CONSTRAINTS}" \
      --extra-index-url "https://download.pytorch.org/whl/${CUDA_TAG}" "$@"
  }
  momask_pip \
    "torch==${TORCH_VERSION}+${CUDA_TAG}" \
    "torchvision==${TORCHVISION_VERSION}+${CUDA_TAG}" \
    "torchaudio==${TORCHAUDIO_VERSION}+${CUDA_TAG}"
  momask_pip "setuptools==69.5.1" "wheel==0.43.0"
  # Same list as install.sh except: chumpy (not imported by any MoMask module)
  # and gdown (4.7.1 can no longer fetch the weights archive from Google
  # Drive).
  momask_pip \
    "numpy==1.23.5" "einops==0.6.1" "ffmpy==0.3.1" "ftfy==6.1.1" \
    "gdown==6.5.2" "Pillow>=9.2,<11" "PyYAML>=6" scipy scikit-learn \
    scikit-image "matplotlib>=3.6,<3.8" tqdm trimesh \
    "vector-quantize-pytorch==1.6.30" smplx huggingface_hub \
    "requests>=2.32,<3" "urllib3>=2.2,<3" "certifi>=2024"
  # CLIP always reports version 1.0, so pip would keep another commit that
  # is already installed. Compare the recorded commit instead.
  CLIP_INSTALLED="$(env_run "${MOMASK_ENV}" python -c '
import json
from importlib import metadata
try:
    record = json.loads(metadata.distribution("clip").read_text("direct_url.json") or "{}")
except metadata.PackageNotFoundError:
    record = {}
print(record.get("vcs_info", {}).get("commit_id", "none"))
')"
  if [[ "${CLIP_INSTALLED}" != "${CLIP_REF}" ]]; then
    [[ "${CLIP_INSTALLED}" == "none" ]] || \
      env_run "${MOMASK_ENV}" python -m pip uninstall -y clip
    momask_pip --no-build-isolation \
      "clip @ git+https://github.com/openai/CLIP.git@${CLIP_REF}"
  fi
fi

MICHELANGELO="${PUPPETEER_SRC}/skinning/third_partys/Michelangelo"
[[ -e "${MICHELANGELO}" ]] || \
  ln -s ../../skeleton/third_partys/Michelangelo "${MICHELANGELO}"

if [[ "${DOWNLOAD_WEIGHTS}" -eq 1 ]]; then
  env_run "${PUPPETEER_ENV}" python \
    "${SCRIPT_DIR}/download_weights.py" --skip-momask
  if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
    env_run "${MOMASK_ENV}" python \
      "${SCRIPT_DIR}/download_weights.py" --skip-puppeteer
  fi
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

if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  env_run "${MOMASK_ENV}" python -c '
import numpy.core.umath_tests  # imported by MoMask; fails on numpy >= 1.25
import clip, torch
assert torch.cuda.is_available(), "CUDA is not available to PyTorch"
layer = torch.nn.TransformerEncoderLayer(64, 4, 128, batch_first=True).cuda().eval()
with torch.no_grad():
    out = layer(torch.randn(2, 16, 64, device="cuda"))
assert bool(torch.isfinite(out).all().item()), "transformer returned non-finite values"
print("MoMask environment: torch", torch.__version__, "ran a transformer layer on the GPU")
'
fi

PUPPETEER_PYTHON="$(env_run "${PUPPETEER_ENV}" python -c 'import sys; print(sys.executable)')"
echo "Motion runtimes (${CUDA_TAG}) are ready under ${RUNTIME_ROOT}."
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
if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  MOMASK_PYTHON="$(env_run "${MOMASK_ENV}" python -c 'import sys; print(sys.executable)')"
  printf '  export A3GF_MOMASK_MODEL_PATH=%q\n' "${MOMASK_SRC}"
  printf '  export A3GF_MOMASK_PYTHON=%q\n' "${MOMASK_PYTHON}"
fi
cat <<'EOF'

PyTorch >= 2.6 refuses the pickled objects inside the Puppeteer checkpoints.
After checking their SHA-256 against docs/blackwell-port.md, allow them with:
  export A3GF_PUPPETEER_TRUST_CHECKPOINTS=1
This lets torch.load execute code contained in the Puppeteer checkpoint files.
It does not apply to MoMask, whose checkpoints load without it.
EOF

if [[ "${DOWNLOAD_WEIGHTS}" -eq 0 ]]; then
  echo
  echo "Download weights later with:"
  printf '  %q run -n %q python %q --skip-momask\n' \
    "${CONDA_BIN}" "${PUPPETEER_ENV}" "${SCRIPT_DIR}/download_weights.py"
  if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
    printf '  %q run -n %q python %q --skip-puppeteer\n' \
      "${CONDA_BIN}" "${MOMASK_ENV}" "${SCRIPT_DIR}/download_weights.py"
  fi
fi
