# Unity launchers

These scripts forward to `python -m engine_adapters.cli unity3d`. Run the
examples from the checkout root. The scripts also work from other directories
when invoked by absolute path. Use the matching `.cmd` on Windows.

Set `A3GAME_PYTHON` to override the interpreter. Set `A3GAME_UNITY_EXECUTABLE`
or pass `--unity-root` with the path to the Editor executable. Use the project
directory containing `Assets/`, `Packages/` and `ProjectSettings/` for every call.

## Native project

```bash
project=/absolute/path/MyGame
scripts/engine_install/unity/create_project.sh --project "$project"
python -m engine_adapters.cli unity3d build --project "$project"
scripts/engine_install/unity/run.sh --project "$project"
```

New projects include a default scene in Build Settings. Reopening an
existing project preserves its settings. To include glTFast on creation,
pass `--args '{"install_dependencies":true}'`. The run process stays attached
until the Editor exits or you press Ctrl-C.

## Import

```bash
scripts/engine_install/unity/import_asset.sh --project "$project" \
  --source /absolute/path/avatar.fbx --type avatar --dry-run
scripts/engine_install/unity/import_asset.sh --project "$project" \
  --game-id gameA --run-id run_001 --task-kind motion --task-id walk \
  --artifact-key retargeted_fbx_path --type motion
scripts/engine_install/unity/import_asset.sh import-batch \
  --project "$project" --batch-file /absolute/path/assets.json
```

The batch accepts an ordered array of `{"path": ..., "kind": ...}` entries.
A path may be an absolute file or a pipeline descriptor. Each entry may include
`options`. The client preflights the batch before importing and stops at the
first failure. Earlier successful imports remain in the project.

## Project jobs

```bash
scripts/engine_install/unity/generate_game.sh --project "$project" \
  --job-file /absolute/path/job.json
```

A V2 job runs project creation or adoption, optional ordered imports, then
a build. For example, use this job for a compile check with one audio asset.

```json
{
  "create": {"install_framework": false},
  "assets": [{"path": "/absolute/path/music.wav", "kind": "audio"}],
  "build": {"mode": "check"}
}
```

`create` and `build` take their respective MCP options. The launcher owns
`project` and `dry_run`. With `--dry-run`, later stages are listed as planned.
The old scene-composition job format and single-Editor execution are retired.
Author scenes and gameplay with Unity and launch separately with `run.sh`.
