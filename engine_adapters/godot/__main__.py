"""Godot command line using the same operations as MCP."""

import argparse
import json
import os
import sys
from pathlib import Path

from .assembly import assemble_modules
from .assets.client import bind_asset, import_asset
from .build import build_game
from .native import project_path
from .playtest.client import playtest
from .project import create_project
from .runtime import GameSessions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=os.environ.get("A3GAME_GODOT_PROJECT") or os.environ.get("AAAGF_GODOT_PROJECT"))
    parser.add_argument("--executable", help="Override A3GAME_GODOT_EXECUTABLE")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-project")
    create.add_argument("--name", default="")
    create.add_argument("--framework", dest="install_framework", action=argparse.BooleanOptionalAction, default=False)
    commands.add_parser("install-framework")
    assembly = commands.add_parser("assemble-modules", help="Compose separate Mechanic and UI artifacts into --project")
    assembly.add_argument("--mechanic-artifact", required=True)
    assembly.add_argument("--ui-artifact", required=True)
    assembly.add_argument("--dry-run", action="store_true")
    build = commands.add_parser("build")
    build.add_argument("--mode", choices=("check", "debug", "release"))
    build.add_argument("--preset", default="")
    build.add_argument("--output", default="")
    asset = commands.add_parser("import-asset")
    source = asset.add_mutually_exclusive_group(required=True)
    source.add_argument("--source")
    source.add_argument("--source-json", type=Path)
    asset.add_argument("--asset-type", default="model")
    asset.add_argument("--entrypoint", help="Bundle-relative .tscn for a scene directory")
    bind = commands.add_parser("bind-asset")
    bind.add_argument("resource_id")
    bind.add_argument("target")
    bind.add_argument("--kind", choices=("pbr", "motion", "audio", "cg_video"), default="")
    bind.add_argument("--options", type=json.loads)
    record = commands.add_parser("playtest")
    record.add_argument("--scenario", type=Path)
    record.add_argument("--output-dir", default="")
    record.add_argument("--main-scene", default="")
    record.add_argument("--duration", type=float, default=12)
    record.add_argument("--fps", type=int, default=20)
    record.add_argument("--width", type=int, default=640)
    record.add_argument("--height", type=int, default=360)
    record.add_argument("--dry-run", action="store_true")
    run = commands.add_parser("launch-game", help="Run until the game exits or Ctrl+C")
    run.add_argument("--web-entry", default="")
    run.add_argument("--build-path", default="")
    run.add_argument("--main-scene", default="")
    run.add_argument("--open-browser", action="store_true")
    run.add_argument("--headless", action="store_true")
    run.add_argument("--ready-signal", default="")
    args = vars(parser.parse_args())
    command = args.pop("command")
    project = args.pop("project")
    executable = args.pop("executable")
    if not project:
        parser.error("Provide --project or set A3GAME_GODOT_PROJECT")
    if executable:
        os.environ["A3GAME_GODOT_EXECUTABLE"] = executable
    operations = {"create-project": create_project, "install-framework": create_project, "assemble-modules": assemble_modules,
                  "build": build_game, "import-asset": import_asset, "bind-asset": bind_asset, "playtest": playtest}
    try:
        if command == "install-framework":
            args["install_framework"] = True
        if command == "build" and args["mode"] is None:
            args["mode"] = "release" if args["preset"] else "check"
        elif command == "import-asset":
            descriptor = args.pop("source_json")
            entrypoint = args.pop("entrypoint")
            if entrypoint is not None:
                args["options"] = {"entrypoint": entrypoint}
            if descriptor:
                args["source"] = json.loads(descriptor.read_text(encoding="utf-8"))
        elif command == "playtest" and args["scenario"]:
            args["scenario"] = json.loads(args["scenario"].read_text(encoding="utf-8"))
        elif command == "launch-game":
            sessions = GameSessions()
            try:
                mode = "web" if args["web_entry"] else "player" if args["build_path"] else "native"
                result = sessions.run_game(project, mode=mode, **args)
                print(json.dumps(result, ensure_ascii=False), flush=True)
                instance = sessions.instances[result["instance_id"]]
                instance.process.wait()
                result = instance.status(result["instance_id"])
            except KeyboardInterrupt:
                return 130
            finally:
                sessions.close()
        if command != "launch-game":
            if command == "install-framework":
                project_path(project)
            result = operations[command](project, **args)
    except (OSError, ValueError, TypeError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2), file=sys.stdout)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
