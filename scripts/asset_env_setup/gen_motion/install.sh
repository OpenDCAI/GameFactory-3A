#!/usr/bin/env bash
set -euo pipefail

# Install Blender for motion retargeting.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RETARGET_ENV="gamefactory3a-retarget-bpy"

case "${1:-}" in
  ""|--skip-weights) ;;  # Accepted for compatibility with older setup commands.
  -h|--help) echo "Install the Linux Blender retargeting runtime with Conda."; exit 0 ;;
  *) echo "Unknown option: $1" >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || { echo "Too many arguments." >&2; exit 2; }

[[ "$(uname -s)" == "Linux" ]] || {
  echo "This installer targets Linux. Windows users can run it in WSL2." >&2
  exit 2
}

CACHE_ROOT="${A3GF_CACHE_ROOT:-${XDG_CACHE_HOME:-${HOME}/.cache}/gamefactory3a}"
CONDA_BIN="${A3GF_CONDA_BIN:-${CONDA_EXE:-$(command -v conda || true)}}"

[[ -n "${CONDA_BIN}" ]] && "${CONDA_BIN}" --version >/dev/null 2>&1 || {
  echo "Conda was not found. Install Miniforge or set A3GF_CONDA_BIN." >&2
  exit 2
}
export PIP_CACHE_DIR="${PIP_CACHE_DIR:-${CACHE_ROOT}/pip}"
export CONDA_PKGS_DIRS="${CONDA_PKGS_DIRS:-${CACHE_ROOT}/conda-pkgs}"
if ! "${CONDA_BIN}" env list | awk '{print $1}' | grep -Fxq "${RETARGET_ENV}"; then
  "${CONDA_BIN}" create -n "${RETARGET_ENV}" -y -c conda-forge "python=3.11" pip
fi
"${CONDA_BIN}" install -n "${RETARGET_ENV}" -y -c conda-forge \
  "python=3.11" pip xorg-libsm xorg-libxext xorg-libxrender xorg-libxi \
  libxkbcommon.so.0
"${CONDA_BIN}" run -n "${RETARGET_ENV}" python -m pip install "bpy==4.2.0" "numpy<2" "trimesh>=4.2"
printf 'To use the runtime, source "%s/runtime_env.sh".\n' "${SCRIPT_DIR}"
