# Unreal Engine launchers

These commands use `python -m engine_adapters.cli ue5`. Set `A3GAME_PYTHON`
to select the interpreter and `A3GAME_UE_ROOT` to the engine installation.
The equivalent `.sh` scripts accept the same arguments on macOS and Linux.

```powershell
$env:A3GAME_UE_ROOT = "D:\UE\UE_5.4"
$project = "D:\Projects\SampleGame"
scripts\engine_install\ue5\create_project.cmd --project $project
python -m engine_adapters.cli ue5 build --project $project
scripts\engine_install\ue5\import_asset.cmd --project $project --source D:\Assets\music.wav --type audio
scripts\engine_install\ue5\run.cmd --project $project
```

Compile the Editor module before listing or importing assets. For an
existing level, pass `--map /Game/Maps/Arena` to the run command.
Use `--args-file` for additional MCP options and `--dry-run` to check a request.
See the [UE5 reference](../../../agent_skills/engine_context/ue5_api.md).
