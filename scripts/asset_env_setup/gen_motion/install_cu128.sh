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
# MoMask imports numpy.core.umath_tests, which numpy 1.26 no longer loads,
# so it keeps the numpy 1.23.5 pin of install.sh. That release has no
# Python 3.12 wheel.
MOMASK_PYTHON_VERSION="3.11"
RETARGET_PYTHON_VERSION="3.11"
BPY_VERSION="4.2.0"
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
ENV_MARKER=".a3gf_install_cu128"

usage() {
  cat <<'EOF'
Usage: bash scripts/asset_env_setup/gen_motion/install_cu128.sh [options]

Install the pinned Puppeteer and MoMask runtimes for PyTorch 2.11.0 +
CUDA 12.8, and the Blender-retarget runtime, on Linux or WSL2. flash-attn and
pytorch3d are compiled from source for the selected CUDA architectures.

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
  A3GF_ADOPT_ENVS      set to 1 to take over existing unmarked environments
  MAX_JOBS             extension build jobs (default: 4)

Environment names must match ^[A-Za-z0-9][A-Za-z0-9._-]*$, must differ from
each other, and cannot be base or root. They are looked up in conda's
envs_dirs; a new environment goes into the first entry that is (or can be
created as) a writable directory. Each target is locked for the whole run
with flock (lock file .a3gf_install_cu128.<name>.lock beside it), so a second
run on the same environment stops at once.

The installer changes an existing environment only if it created it for the
same role (it leaves the marker file .a3gf_install_cu128 inside). An
environment whose marker belongs to another role or is not a regular file is
always refused, as is a directory left half-created by an interrupted run;
nothing is deleted. An unmarked retarget environment whose own bin/python is
Python 3.11 and imports bpy 4.2.0, mathutils, numpy and trimesh is used as it
is. Any other unmarked environment is refused: remove it, choose another name,
or set A3GF_ADOPT_ENVS=1 if its bin/python already has the expected Python
(and, for Puppeteer and MoMask, PyTorch 2.11.0+cu128).
install.sh refuses the environments created here (except retarget).

The downloaded weights have their own licences; several allow non-commercial
use only. See docs/vibe_recovery/blackwell-port.md before using output outside research.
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

# Conda expands $VAR and ~ in -p paths and reserves base and root, so the
# names are restricted before anything else happens.
NAME_PATTERN='^[A-Za-z0-9][A-Za-z0-9._-]*$'
check_env_name() {
  if [[ ! "$1" =~ ${NAME_PATTERN} ]] || [[ "$1" == "base" ]] || [[ "$1" == "root" ]]; then
    echo "$2 must match ${NAME_PATTERN} and must not be base or root; got: '$1'" >&2
    exit 2
  fi
}
ROLES=(puppeteer)
[[ "${INSTALL_MOMASK}" -eq 1 ]] && ROLES+=(momask)
[[ "${INSTALL_RETARGET}" -eq 1 ]] && ROLES+=(retarget)
SELECTED_NAMES=("${PUPPETEER_ENV}")
check_env_name "${PUPPETEER_ENV}" A3GF_PUPPETEER_ENV
if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  check_env_name "${MOMASK_ENV}" A3GF_MOMASK_ENV
  SELECTED_NAMES+=("${MOMASK_ENV}")
fi
if [[ "${INSTALL_RETARGET}" -eq 1 ]]; then
  check_env_name "${RETARGET_ENV}" A3GF_RETARGET_ENV
  SELECTED_NAMES+=("${RETARGET_ENV}")
fi
if [[ -n "$(printf '%s\n' "${SELECTED_NAMES[@]}" | sort | uniq -d)" ]]; then
  echo "The Puppeteer, MoMask and retarget environments need distinct names." >&2
  exit 2
fi

[[ "$(uname -s)" == "Linux" ]] || {
  echo "This installer targets Linux. Windows users can run it in WSL2." >&2
  exit 2
}

RUNTIME_ROOT="${A3GF_RUNTIME_ROOT:-${XDG_DATA_HOME:-${HOME}/.local/share}/gamefactory3a}"
CACHE_ROOT="${A3GF_CACHE_ROOT:-${XDG_CACHE_HOME:-${HOME}/.cache}/gamefactory3a}"
# Absolute, so the exports printed at the end work from any directory.
[[ "${RUNTIME_ROOT}" == /* ]] || RUNTIME_ROOT="${PWD}/${RUNTIME_ROOT}"
[[ "${CACHE_ROOT}" == /* ]] || CACHE_ROOT="${PWD}/${CACHE_ROOT}"
CONDA_BIN="${A3GF_CONDA_BIN:-${CONDA_EXE:-$(command -v conda || true)}}"

[[ -n "${CONDA_BIN}" ]] && "${CONDA_BIN}" --version >/dev/null 2>&1 || {
  echo "Conda was not found. Install Miniforge or set A3GF_CONDA_BIN." >&2
  exit 2
}
# Conda's own interpreter parses conda's JSON output below.
CONDA_PYTHON="$("${CONDA_BIN}" info --base)/bin/python"
[[ -x "${CONDA_PYTHON}" ]] || {
  echo "Conda's base interpreter was not found: ${CONDA_PYTHON}" >&2
  exit 2
}
command -v git >/dev/null 2>&1 || {
  echo "Git is required to clone Puppeteer and MoMask." >&2
  exit 2
}
command -v flock >/dev/null 2>&1 || {
  echo "flock (util-linux) is required to lock the target environments." >&2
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

# --- Environment ownership --------------------------------------------------
# Every environment is resolved once to an absolute path, and that path is
# used (with -p) for each later check and write. Each role ends up with one of
# these actions:
#   create  path is free, or holds only our marker from an interrupted run
#   own     environment carries our marker for this role
#   adopt   unmarked, matching stack, and A3GF_ADOPT_ENVS=1
#   reuse   unmarked compatible retarget environment; used without changes
declare -A ENV_NAME ENV_PREFIX ENV_STATE ENV_ACTION ENV_PYTHON ENV_VARIABLE

marker_value() {
  case "$1" in
    retarget) printf 'retarget python==%s bpy==%s' "${RETARGET_PYTHON_VERSION}" "${BPY_VERSION}" ;;
    *) printf '%s python==%s torch==%s+%s' "$1" "${ENV_PYTHON[$1]}" "${TORCH_VERSION}" "${CUDA_TAG}" ;;
  esac
}

# Print "<state><TAB><path>" for the environment `conda ... -n <name>` would
# use: the envs_dirs entry holding it, else the first envs_dirs entry that is,
# or can be created as, a writable directory (conda's own choice). $2 is
# "locate" (state is always "path"; nothing is classified) or "classify"
# (state is absent, env, or claimed: a directory holding only our marker).
# Fails when conda cannot be queried, when the name exists in more than one
# envs_dirs entry, when no entry is usable, when the path holds $ or ~ (which
# conda would expand), or when the path is something else, such as a
# directory left half-created by an interrupted run.
resolve_env() {
  "${CONDA_BIN}" info --json | \
    A3GF_ENV_NAME="$1" A3GF_RESOLVE_MODE="$2" A3GF_ENV_MARKER="${ENV_MARKER}" "${CONDA_PYTHON}" -c '
import json, os, sys

name = os.environ["A3GF_ENV_NAME"]
marker = os.environ["A3GF_ENV_MARKER"]
if not name or name in (".", "..") or name.startswith("-") or any(c in name for c in "/\\\t\n"):
    sys.exit("invalid conda environment name: %r" % name)
directories = list(dict.fromkeys(
    os.path.realpath(os.path.expanduser(d)) for d in json.load(sys.stdin).get("envs_dirs") or []
))
if not directories:
    sys.exit("conda reports no envs_dirs")
candidates = [os.path.join(d, name) for d in directories]
existing = [c for c in candidates if os.path.lexists(c)]
if len(existing) > 1:
    sys.exit("environment name %r exists in more than one envs_dirs entry: %s" % (name, ", ".join(existing)))

def usable(directory):
    # conda creates a missing envs directory when its nearest existing
    # parent is writable.
    while not os.path.lexists(directory):
        parent = os.path.dirname(directory)
        if parent == directory:
            return False
        directory = parent
    return os.path.isdir(directory) and os.access(directory, os.W_OK | os.X_OK)

if existing:
    path = existing[0]
else:
    writable = [d for d in directories if usable(d)]
    if not writable:
        sys.exit("no envs_dirs entry is a writable directory: %s" % ", ".join(directories))
    path = os.path.join(writable[0], name)
if "$" in path or "~" in path:
    sys.exit("%s contains $ or ~, which conda would expand" % path)
if os.environ["A3GF_RESOLVE_MODE"] == "locate":
    print("path\t" + path)
    sys.exit(0)
if not existing:
    print("absent\t" + path)
    sys.exit(0)
if os.path.islink(path) or not os.path.isdir(path):
    sys.exit("%s exists but is not a directory" % path)
marker_path = os.path.join(path, marker)
if os.listdir(path) == [marker] and not os.path.islink(marker_path) and os.path.isfile(marker_path):
    print("claimed\t" + path)
elif os.path.isfile(os.path.join(path, "conda-meta", "history")):
    print("env\t" + path)
else:
    sys.exit("%s is neither a conda environment (no conda-meta/history) nor a directory "
             "holding only %s; it may be left from an interrupted run. Nothing was "
             "changed: remove it or choose another name" % (path, marker))
'
}

# Hold an exclusive lock on one target prefix until the installer exits. The
# lock file sits beside the prefix, in the envs directory resolve_env chose.
lock_env() {
  local prefix="$1" lock fd
  lock="$(dirname "${prefix}")/${ENV_MARKER}.$(basename "${prefix}").lock"
  mkdir -p "$(dirname "${prefix}")"
  if [[ -L "${lock}" ]]; then
    echo "The lock file ${lock} is a symlink; refusing to use it." >&2
    exit 2
  fi
  exec {fd}>>"${lock}"
  flock -n "${fd}" || {
    echo "Another installer run is using the environment ${prefix} (${lock} is locked)." >&2
    exit 2
  }
}

# `conda run` does not forward stdin; pass code with -c or as a file.
env_run() {
  local role="$1"
  shift
  "${CONDA_BIN}" run --no-capture-output -p "${ENV_PREFIX[${role}]}" "$@"
}

# Print none (no marker), match (marker for this role) or foreign (any other
# content, or a marker that is a symlink or not a regular file).
marker_state() {
  local file="${ENV_PREFIX[$1]}/${ENV_MARKER}"
  if [[ ! -e "${file}" ]] && [[ ! -L "${file}" ]]; then
    echo none
  elif [[ ! -L "${file}" ]] && [[ -f "${file}" ]] && \
       [[ "$(cat "${file}")" == "$(marker_value "$1")" ]]; then
    echo match
  else
    echo foreign
  fi
}

# Does the existing environment already hold the stack this role needs? The
# probe runs the prefix's own interpreter, as the pipeline does, and prints
# the reason on failure.
stack_matches() {
  local role="$1" need_bpy="${2:-0}" library_path="${LD_LIBRARY_PATH:-}"
  local python="${ENV_PREFIX[$1]}/bin/python"
  if [[ ! -x "${python}" ]] || [[ -d "${python}" ]]; then
    echo "no Python interpreter at ${python}" >&2
    return 1
  fi
  # The bpy wheel needs the environment's own lib directory to import, as the
  # retarget pipeline sets it.
  [[ "${role}" != "retarget" ]] || \
    library_path="${ENV_PREFIX[${role}]}/lib${library_path:+:${library_path}}"
  LD_LIBRARY_PATH="${library_path}" \
  A3GF_ROLE="${role}" A3GF_NEED_BPY="${need_bpy}" \
  A3GF_EXPECT_PYTHON="${ENV_PYTHON[${role}]}" \
  A3GF_EXPECT_TORCH="${TORCH_VERSION}+${CUDA_TAG}" \
  A3GF_EXPECT_BPY="${BPY_VERSION}" \
  "${python}" -c '
import os, sys
have_python = "%d.%d" % sys.version_info[:2]
if have_python != os.environ["A3GF_EXPECT_PYTHON"]:
    sys.exit("Python %s (needs %s)" % (have_python, os.environ["A3GF_EXPECT_PYTHON"]))
if os.environ["A3GF_ROLE"] == "retarget":
    if os.environ["A3GF_NEED_BPY"] == "1":
        try:
            import bpy, mathutils, numpy, trimesh
        except Exception as exc:
            sys.exit("bpy, mathutils, numpy or trimesh cannot be imported: %s" % exc)
        if bpy.app.version_string.split()[0] != os.environ["A3GF_EXPECT_BPY"]:
            sys.exit("bpy %s (needs %s)" % (bpy.app.version_string, os.environ["A3GF_EXPECT_BPY"]))
    sys.exit(0)
try:
    import torch
except Exception as exc:
    sys.exit("torch cannot be imported: %s" % exc)
if torch.__version__ != os.environ["A3GF_EXPECT_TORCH"]:
    sys.exit("torch %s (needs %s)" % (torch.__version__, os.environ["A3GF_EXPECT_TORCH"]))
'
}

# Locks the target, then decides the action for one role or exits. Writes
# nothing but the lock file (and the envs directory resolve_env chose for it).
preflight_env() {
  local role="$1" location resolved marker reasons=""
  ENV_NAME[${role}]="$2"
  ENV_PYTHON[${role}]="$3"
  ENV_VARIABLE[${role}]="$4"
  location="$(resolve_env "$2" locate)" || {
    echo "Could not resolve conda environment '$2' (${4}) with ${CONDA_BIN}." >&2
    exit 2
  }
  location="${location#*$'\t'}"
  lock_env "${location}"
  # Classify only while the lock is held.
  resolved="$(resolve_env "$2" classify)" || {
    echo "Could not resolve conda environment '$2' (${4}) with ${CONDA_BIN}." >&2
    exit 2
  }
  ENV_STATE[${role}]="${resolved%%$'\t'*}"
  ENV_PREFIX[${role}]="${resolved#*$'\t'}"
  if [[ "${ENV_PREFIX[${role}]}" != "${location}" ]]; then
    echo "Conda environment '$2' moved from ${location} to ${ENV_PREFIX[${role}]} while it was being locked." >&2
    exit 2
  fi
  [[ "${ENV_STATE[${role}]}" != "absent" ]] || { ENV_ACTION[${role}]=create; return; }
  marker="$(marker_state "${role}")"
  if [[ "${marker}" == "foreign" ]]; then
    echo "Conda environment '$2' (${ENV_PREFIX[${role}]}) has a marker" >&2
    echo "${ENV_PREFIX[${role}]}/${ENV_MARKER} that is not this installer's marker for ${role}" >&2
    echo "(other content, or not a regular file). Nothing was changed; remove the" >&2
    echo "environment or choose another name with $4." >&2
    exit 2
  fi
  case "${ENV_STATE[${role}]}" in
    claimed)
      if [[ "${marker}" == "match" ]]; then ENV_ACTION[${role}]=create; return; fi ;;
    env)
      if [[ "${marker}" == "match" ]]; then ENV_ACTION[${role}]=own; return; fi
      if [[ "${role}" == "retarget" ]]; then
        if reasons="$(stack_matches retarget 1 2>&1)"; then
          ENV_ACTION[${role}]=reuse; return
        fi
      fi
      if [[ "${A3GF_ADOPT_ENVS:-0}" == "1" ]]; then
        local adopt_reason
        if adopt_reason="$(stack_matches "${role}" 2>&1)"; then
          ENV_ACTION[${role}]=adopt; return
        fi
        reasons="${reasons:+${reasons}$'\n'}${adopt_reason}"
      fi ;;
  esac
  echo "Conda environment '$2' (${ENV_PREFIX[${role}]}) exists but was not created by this installer for ${role}." >&2
  [[ -z "${reasons}" ]] || printf 'Check result: %s\n' "${reasons}" >&2
  echo "Remove it, choose another name with $4, or set A3GF_ADOPT_ENVS=1 if it already" >&2
  echo "has the Python (and PyTorch) version this installer uses for ${role}." >&2
  exit 2
}

# First write to an environment. A new path is claimed with a plain mkdir,
# which fails if anything appeared there since the preflight; conda create -y
# would replace an environment that it finds.
claim_env() {
  local role="$1" prefix="${ENV_PREFIX[$1]}"
  case "${ENV_ACTION[${role}]}" in
    create)
      if [[ "${ENV_STATE[${role}]}" == "absent" ]]; then
        mkdir -p "$(dirname "${prefix}")"
        mkdir "${prefix}" || {
          echo "${prefix} appeared while the installer was running; nothing was changed there." >&2
          exit 2
        }
        marker_value "${role}" > "${prefix}/${ENV_MARKER}"
      fi
      "${CONDA_BIN}" create -p "${prefix}" -y --override-channels \
        -c conda-forge "python=${ENV_PYTHON[${role}]}" pip
      ;;
    adopt)
      # noclobber plus the checks keep the write from following a symlink
      # or overwriting a marker that appeared since the preflight.
      if [[ -e "${prefix}/${ENV_MARKER}" ]] || [[ -L "${prefix}/${ENV_MARKER}" ]] || \
         ! ( set -C; marker_value "${role}" > "${prefix}/${ENV_MARKER}" ); then
        echo "Could not write a new marker ${prefix}/${ENV_MARKER}; nothing was changed there." >&2
        exit 2
      fi ;;
  esac
}

# Validate every target before the first change to anything (ROLES is set
# with the name checks at the top).
preflight_env puppeteer "${PUPPETEER_ENV}" "${PYTHON_VERSION}" A3GF_PUPPETEER_ENV
if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  preflight_env momask "${MOMASK_ENV}" "${MOMASK_PYTHON_VERSION}" A3GF_MOMASK_ENV
fi
if [[ "${INSTALL_RETARGET}" -eq 1 ]]; then
  preflight_env retarget "${RETARGET_ENV}" "${RETARGET_PYTHON_VERSION}" A3GF_RETARGET_ENV
fi
if [[ "$(for role in "${ROLES[@]}"; do printf '%s\n' "${ENV_PREFIX[${role}]}"; done | sort | uniq -d | wc -l)" -ne 0 ]]; then
  echo "The Puppeteer, MoMask and retarget environments need distinct names." >&2
  exit 2
fi
for role in "${ROLES[@]}"; do
  echo "Environment for ${role}: ${ENV_PREFIX[${role}]} (${ENV_ACTION[${role}]})"
done

mkdir -p "${RUNTIME_ROOT}/sources" "${RUNTIME_ROOT}/test_assets" \
  "${RUNTIME_ROOT}/logs" "${HF_HOME}" "${PIP_CACHE_DIR}" \
  "${TORCH_HOME}" "${CONDA_PKGS_DIRS}"
for role in "${ROLES[@]}"; do
  claim_env "${role}"
done

# --- Puppeteer --------------------------------------------------------------
PUPPETEER_SRC="${RUNTIME_ROOT}/sources/Puppeteer"
clone_pinned https://github.com/Seed3D/Puppeteer.git \
  "${PUPPETEER_SRC}" "${PUPPETEER_COMMIT}"
git -C "${PUPPETEER_SRC}" submodule update --init --recursive

# Puppeteer pip installs resolve against the committed pins. The file is
# passed as an argument because pip splits PIP_CONSTRAINT on whitespace.
puppeteer_pip() {
  env_run puppeteer python -m pip install \
    -c "${CONSTRAINTS}" \
    --extra-index-url "https://download.pytorch.org/whl/${CUDA_TAG}" "$@"
}

"${CONDA_BIN}" install -p "${ENV_PREFIX[puppeteer]}" -y --override-channels \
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
# instead of reusing an installed or cached wheel. The marker is removed
# again if the GPU check at the end fails.
export TORCH_CUDA_ARCH_LIST="${CUDA_ARCH_LIST}"
export FLASH_ATTN_CUDA_ARCHS="${CUDA_ARCH_LIST//./}"
export FLASH_ATTENTION_FORCE_BUILD=TRUE
export FORCE_CUDA=1
export A3GF_CONSTRAINTS="${CONSTRAINTS}"
export A3GF_BUILD_TAG="torch==${TORCH_VERSION}+${CUDA_TAG} archs=${CUDA_ARCH_LIST}"

build_from_source() {
  # $1 marker name, $2 pip requirement, $3 statement that loads the compiled
  # extension, $4 optional package to keep pip from taking as a wheel
  A3GF_BUILD_NAME="$1" A3GF_BUILD_REQUIREMENT="$2" A3GF_BUILD_PROBE="$3" \
  A3GF_BUILD_NO_BINARY="${4:-}" \
  env_run puppeteer bash -c '
    set -euo pipefail
    export CUDA_HOME="${CONDA_PREFIX}"
    marker="${CONDA_PREFIX}/.a3gf_build_${A3GF_BUILD_NAME}"
    want="${A3GF_BUILD_REQUIREMENT} ${A3GF_BUILD_TAG}"
    if [[ -f "${marker}" ]] && [[ "$(cat "${marker}")" == "${want}" ]] && \
       python -c "${A3GF_BUILD_PROBE}" >/dev/null 2>&1; then
      echo "Already built: ${want}"
      exit 0
    fi
    rm -f "${marker}"
    extra=()
    [[ -z "${A3GF_BUILD_NO_BINARY}" ]] || extra=(--no-binary "${A3GF_BUILD_NO_BINARY}")
    python -m pip install -c "${A3GF_CONSTRAINTS}" "${A3GF_BUILD_REQUIREMENT}" \
      --no-build-isolation --no-deps --no-cache-dir --force-reinstall \
      ${extra[@]+"${extra[@]}"}
    python -c "${A3GF_BUILD_PROBE}"
    printf "%s" "${want}" > "${marker}"
  '
}

build_from_source flash_attn "flash-attn==${FLASH_ATTN_VERSION}" \
  "from flash_attn import flash_attn_func" flash-attn
puppeteer_pip "torch-scatter==${TORCH_SCATTER_VERSION}" \
  -f "https://data.pyg.org/whl/torch-${TORCH_VERSION}+${CUDA_TAG}.html"
if [[ "${BUILD_PYTORCH3D}" -eq 1 ]]; then
  build_from_source pytorch3d \
    "pytorch3d @ git+https://github.com/facebookresearch/pytorch3d.git@${PYTORCH3D_REF}" \
    "import torch; from pytorch3d import _C"
fi

MICHELANGELO="${PUPPETEER_SRC}/skinning/third_partys/Michelangelo"
[[ -e "${MICHELANGELO}" ]] || \
  ln -s ../../skeleton/third_partys/Michelangelo "${MICHELANGELO}"

# --- Retarget ---------------------------------------------------------------
if [[ "${INSTALL_RETARGET}" -eq 1 ]]; then
  if [[ "${ENV_ACTION[retarget]}" == "reuse" ]]; then
    echo "Using the existing retarget environment unchanged: ${ENV_PREFIX[retarget]}"
  else
    "${CONDA_BIN}" install -p "${ENV_PREFIX[retarget]}" -y -c conda-forge \
      "python=${RETARGET_PYTHON_VERSION}" pip \
      xorg-libsm xorg-libxext xorg-libxrender xorg-libxi libxkbcommon
    env_run retarget python -m pip install \
      "bpy==${BPY_VERSION}" "numpy<2" "trimesh>=4.2"
  fi
fi

# --- MoMask -----------------------------------------------------------------
MOMASK_SRC="${RUNTIME_ROOT}/sources/momask-codes"
if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  clone_pinned https://github.com/EricGuo5513/momask-codes.git \
    "${MOMASK_SRC}" "${MOMASK_COMMIT}"
  "${CONDA_BIN}" install -p "${ENV_PREFIX[momask]}" -y --override-channels \
    -c conda-forge "python=${MOMASK_PYTHON_VERSION}" pip ffmpeg "numpy=1.23.5"
  momask_pip() {
    env_run momask python -m pip install \
      -c "${MOMASK_CONSTRAINTS}" \
      --extra-index-url "https://download.pytorch.org/whl/${CUDA_TAG}" "$@"
  }
  momask_pip \
    "torch==${TORCH_VERSION}+${CUDA_TAG}" \
    "torchvision==${TORCHVISION_VERSION}+${CUDA_TAG}" \
    "torchaudio==${TORCHAUDIO_VERSION}+${CUDA_TAG}"
  momask_pip "setuptools==69.5.1" "wheel==0.43.0"
  # Same list as install.sh except chumpy, which no MoMask module imports.
  # regex and packaging are CLIP requirements, installed here because CLIP
  # itself may be installed with --no-deps below.
  momask_pip \
    "numpy==1.23.5" "einops==0.6.1" "ffmpy==0.3.1" "ftfy==6.1.1" \
    "gdown==6.5.2" "Pillow>=9.2,<11" "PyYAML>=6" scipy scikit-learn \
    scikit-image "matplotlib>=3.6,<3.8" tqdm trimesh \
    "vector-quantize-pytorch==1.6.30" smplx huggingface_hub \
    "requests>=2.32,<3" "urllib3>=2.2,<3" "certifi>=2024" regex packaging
  # CLIP always reports version 1.0, so pip would keep whatever CLIP is
  # already installed. Compare the commit pip recorded instead; an unreadable
  # record counts as unknown provenance and is replaced.
  clip_commit() {
    env_run momask python -c '
import json
from importlib import metadata
try:
    distribution = metadata.distribution("clip")
except metadata.PackageNotFoundError:
    print("missing")
else:
    try:
        record = json.loads(distribution.read_text("direct_url.json") or "{}")
        commit = record["vcs_info"]["commit_id"] if isinstance(record, dict) else None
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError):
        commit = None
    print(commit if isinstance(commit, str) and commit else "unknown")
'
  }
  CLIP_REQUIREMENT="clip @ git+https://github.com/openai/CLIP.git@${CLIP_REF}"
  CLIP_INSTALLED="$(clip_commit)"
  if [[ "${CLIP_INSTALLED}" == "missing" ]]; then
    momask_pip --no-build-isolation "${CLIP_REQUIREMENT}"
  elif [[ "${CLIP_INSTALLED}" != "${CLIP_REF}" ]]; then
    momask_pip --no-build-isolation --no-deps --force-reinstall "${CLIP_REQUIREMENT}"
  fi
  [[ "$(clip_commit)" == "${CLIP_REF}" ]] || {
    echo "CLIP is not installed at the pinned commit ${CLIP_REF}." >&2
    exit 1
  }
  env_run momask python -c 'import clip' || {
    echo "CLIP ${CLIP_REF} is installed but cannot be imported." >&2
    exit 1
  }
fi

# --- GPU checks -------------------------------------------------------------
# Fail here, before the weights download, if the GPU cannot run what was
# built. Each check calls into the compiled extension and reads the result
# back; neither check needs weights.
if ! A3GF_CHECK_PYTORCH3D="${BUILD_PYTORCH3D}" \
  env_run puppeteer python -c '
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
'; then
  rm -f "${ENV_PREFIX[puppeteer]}/.a3gf_build_flash_attn"
  # Leave a pytorch3d build from an earlier run alone when this run skipped it.
  [[ "${BUILD_PYTORCH3D}" -ne 1 ]] || rm -f "${ENV_PREFIX[puppeteer]}/.a3gf_build_pytorch3d"
  echo "The Puppeteer GPU check failed. The extensions built by this run will be rebuilt on the next run." >&2
  exit 1
fi

if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  env_run momask python -c '
import numpy.core.umath_tests  # imported by MoMask; fails on numpy 1.26
import clip, torch
assert torch.cuda.is_available(), "CUDA is not available to PyTorch"
layer = torch.nn.TransformerEncoderLayer(64, 4, 128, batch_first=True).cuda().eval()
with torch.no_grad():
    out = layer(torch.randn(2, 16, 64, device="cuda"))
assert bool(torch.isfinite(out).all().item()), "transformer returned non-finite values"
print("MoMask environment: torch", torch.__version__, "ran a transformer layer on the GPU")
'
fi

# --- Weights ----------------------------------------------------------------
if [[ "${DOWNLOAD_WEIGHTS}" -eq 1 ]]; then
  env_run puppeteer python "${SCRIPT_DIR}/download_weights.py" --skip-momask
  if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
    env_run momask python "${SCRIPT_DIR}/download_weights.py" --skip-puppeteer
  fi
fi

# --- Summary ----------------------------------------------------------------
echo "Motion runtimes (${CUDA_TAG}) are ready under ${RUNTIME_ROOT}."
echo
echo "Before running the real pipeline:"
printf '  export A3GF_RUNTIME_ROOT=%q\n' "${RUNTIME_ROOT}"
printf '  export A3GF_CACHE_ROOT=%q\n' "${CACHE_ROOT}"
printf '  export A3GF_PUPPETEER_MODEL_PATH=%q\n' "${PUPPETEER_SRC}"
printf '  export A3GF_PUPPETEER_PYTHON=%q\n' "${ENV_PREFIX[puppeteer]}/bin/python"
if [[ "${INSTALL_RETARGET}" -eq 1 ]]; then
  printf '  export A3GF_RETARGET_BPY_PYTHON=%q\n' "${ENV_PREFIX[retarget]}/bin/python"
fi
if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
  printf '  export A3GF_MOMASK_MODEL_PATH=%q\n' "${MOMASK_SRC}"
  printf '  export A3GF_MOMASK_PYTHON=%q\n' "${ENV_PREFIX[momask]}/bin/python"
fi
cat <<'EOF'

PyTorch >= 2.6 refuses the pickled objects inside the Puppeteer checkpoints.
After checking their SHA-256 against docs/vibe_recovery/blackwell-port.md, allow them with:
  export A3GF_PUPPETEER_TRUST_CHECKPOINTS=1
This lets torch.load execute code contained in the Puppeteer checkpoint files.
It does not apply to MoMask, whose checkpoints load without it.
EOF

if [[ "${DOWNLOAD_WEIGHTS}" -eq 0 ]]; then
  echo
  echo "Download weights later with:"
  printf '  %q run -p %q python %q --skip-momask\n' \
    "${CONDA_BIN}" "${ENV_PREFIX[puppeteer]}" "${SCRIPT_DIR}/download_weights.py"
  if [[ "${INSTALL_MOMASK}" -eq 1 ]]; then
    printf '  %q run -p %q python %q --skip-puppeteer\n' \
      "${CONDA_BIN}" "${ENV_PREFIX[momask]}" "${SCRIPT_DIR}/download_weights.py"
  fi
fi
