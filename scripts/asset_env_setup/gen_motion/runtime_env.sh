#!/usr/bin/env bash

# Source this file to select the Python used for motion retargeting.
if [[ -z "${A3GF_RETARGET_BPY_PYTHON:-}" ]]; then
  _A3GF_CONDA_BIN="${A3GF_CONDA_BIN:-${CONDA_EXE:-$(command -v conda || true)}}"
  if [[ -z "${_A3GF_CONDA_BIN}" ]]; then
    echo "Set A3GF_CONDA_BIN or A3GF_RETARGET_BPY_PYTHON." >&2
    return 2 2>/dev/null || exit 2
  fi
  A3GF_RETARGET_BPY_PYTHON="$("${_A3GF_CONDA_BIN}" run -n gamefactory3a-retarget-bpy python -c 'import sys; print(sys.executable)')" || { return 2 2>/dev/null || exit 2; }
  export A3GF_RETARGET_BPY_PYTHON
  unset _A3GF_CONDA_BIN
fi
