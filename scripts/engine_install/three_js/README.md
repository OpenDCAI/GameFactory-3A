# Three.js launchers

These scripts use `python -m engine_adapters.cli three_js`. The CLI owns the Vite process until it exits or you press Ctrl-C. Windows users can use the matching `.cmd` launchers.

## Toolchain

Unlike Unreal, the three.js adapter has no engine installation. Its only
external requirement is a **Node 20+** toolchain on `PATH`, because the
adapter drives `vite`, `vitest`, and the package manager through its
private Node transport.

`setup_env.sh` provisions that toolchain as a conda environment, so a
machine with no system Node still works:

```bash
scripts/engine_install/three_js/setup_env.sh                # create or verify the env
scripts/engine_install/three_js/setup_env.sh --force # recreate from scratch
scripts/engine_install/three_js/setup_env.sh --print-activate # just show the two commands
```

Activate it in any shell before using the other scripts:

```bash
source <conda_root>/etc/profile.d/conda.sh
conda activate threejs
```

| Variable | Meaning | Default |
|---|---|---|
| `A3GAME_CONDA_ROOT` | conda installation prefix | `$CONDA_EXE` prefix, then `~/miniconda3`, `~/anaconda3`, `/opt/conda` |
| `A3GAME_THREE_CONDA_ENV` | environment name | `threejs` |
| `A3GAME_NODE_VERSION` | Node spec passed to conda | `20.*` |
| `A3GAME_PYTHON` | interpreter used to import the adapter | `python3` |

## Create, import and run

```bash
project=/absolute/path/Example
scripts/engine_install/three_js/create_project.sh --project "$project"
scripts/engine_install/three_js/import_asset.sh --project "$project" --type model --source /absolute/path/prop.glb
scripts/engine_install/three_js/run.sh --project "$project" --port 5173
```

Project creation installs dependencies by default. Pass `--skip-install` to install them later. For a generated asset, replace `--source` with `--descriptor /absolute/path/task.json`. The project loads imported URLs from `public/assets`.

## Preview a build

```bash
python -m engine_adapters.cli three_js build --project "$project" --args '{"mode":"package","smoke_test":true}'
scripts/engine_install/three_js/run.sh --project "$project" --args '{"mode":"preview","open_browser":true}'
```

A compile check writes isolated evidence. Package the project before starting a CLI preview. Browser Serving can automatically package a missing or rebuilt preview in a private directory for the session.
