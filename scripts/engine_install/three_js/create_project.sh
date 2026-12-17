#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
export PYTHONPATH="$repo_root${PYTHONPATH:+:$PYTHONPATH}"
python_bin="${A3GAME_PYTHON:-$(command -v python3 || command -v python)}"
exec "$python_bin" -m engine_adapters.cli three_js create-project "$@"
