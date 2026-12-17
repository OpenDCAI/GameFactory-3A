"""CLI access to the same operations exposed by MCP."""

import argparse
import inspect
import json
import os
import sys
import time
import webbrowser
from pathlib import Path

from . import __main__ as adapter


def _unity_job(project, *, create=None, assets=None, build=None, dry_run=False):
    """Run a native scaffold, ordered imports and build, stopping at the first failure."""
    if project.engine != "unity3d":
        raise ValueError("generate-game is only available for Unity")
    if not isinstance(create, (dict, type(None))) or not isinstance(build, (dict, type(None))):
        raise ValueError("create and build must be objects")
    if assets is not None and not isinstance(assets, list):
        raise ValueError("assets must be a list of import sources")
    steps = [(adapter.create_project, create or {})]
    if assets:
        steps.append((adapter.import_asset, {"source": assets}))
    steps.append((adapter.build_game, build or {}))
    # Check every stage before making any changes to the project.
    for operation, options in steps:
        inspect.signature(operation).bind(project, **options, dry_run=dry_run)
    results = []
    for operation, options in steps:
        if dry_run and results:
            # A new project has no marker until create executes.
            results.append({"operation": operation.__name__, "planned": True})
            continue
        result = operation(project, **options, dry_run=dry_run)
        results.append(result)
        if not result["ok"]:
            break
    return {"operation": "generate-game", "ok": all(step.get("ok", True) for step in results), "data": {"steps": results},
            "artifacts": [a for step in results for a in step.get("artifacts", [])],
            "diagnostics": [d for step in results for d in step.get("diagnostics", [])]}


TOOLS = {
    "create-project": adapter.create_project,
    "project-info": adapter.project_info,
    "validate-project": adapter.validate_project,
    "build": adapter.build_game,
    "run": adapter.run_game,
    "import-asset": adapter.import_asset,
    "bind-asset": adapter.bind_asset,
    "list-assets": adapter.list_assets,
    "playtest": adapter.playtest,
    "generate-game": _unity_job,
}


def _options(args):
    options = json.loads(args.args_file.read_text(encoding="utf-8") if args.args_file else args.args)
    if not isinstance(options, dict) or "project" in options:
        raise ValueError("Tool arguments must be an object. Pass project separately via --project.")
    if args.operation == "generate-game" and not args.args_file and not options:
        raise ValueError("Provide a Unity job using --job-file or --args")
    if args.dry_run:
        options["dry_run"] = True
    if args.source or args.descriptor or args.asset_type or args.batch_file or args.game_id or args.task_id:
        if args.operation != "import-asset":
            raise ValueError("Asset flags apply only to import-asset")
        if args.source:
            options["source"] = str(Path(args.source).expanduser().resolve())
        elif args.descriptor or args.batch_file:
            source = json.loads((args.descriptor or args.batch_file).read_text(encoding="utf-8"))
            if args.batch_file:
                if not isinstance(source, list) or not all(isinstance(item, dict) for item in source):
                    raise ValueError("--batch-file must contain a JSON array of objects")
                source = [_batch_source(item) for item in source]
            elif not isinstance(source, dict):
                raise ValueError("--descriptor must contain a JSON object")
            options["source"] = source
        elif args.game_id or args.task_id:
            if not args.game_id or not args.task_id:
                raise ValueError("Provide both --game-id and --task-id")
            options["source"] = {k: v for k, v in vars(args).items()
                                 if k in {"game_id", "task_id", "task_kind", "run_id", "artifact_key"} and v}
        if args.asset_type:
            options["asset_type"] = args.asset_type
    if args.operation == "run":
        if options.get("action", "start") not in {"start", "launch"}:
            raise ValueError("Use the same MCP session for status/stop by instance_id.")
        if args.main_scene:
            options["main_scene"] = args.main_scene
        if args.port:
            options["port"] = args.port
    if args.operation == "create-project" and args.skip_install:
        options["install_dependencies"] = False
    return options


def _batch_source(item):
    if "game_id" not in item:
        return item
    descriptor = dict(item)
    kind = descriptor.pop("asset_type", "model")
    options = descriptor.pop("options", {})
    if "skeleton" in descriptor:
        raise ValueError("Use options.avatar with the imported avatar FBX instead of skeleton")
    return {"path": descriptor, "kind": kind, "options": options}


def _wait_for_exit(request, handle):
    try:
        while True:
            status = adapter.run_game(request, action="status", instance_id=handle)
            if not status["ok"]:
                print(json.dumps(status, ensure_ascii=False), file=sys.stderr)
                return 1
            data = status["data"]
            if data.get("exit_code") is not None or data.get("status") in {"stopped", "exited"}:
                return int(bool(data.get("exit_code")))
            time.sleep(0.25)
    except KeyboardInterrupt:
        stopped = adapter.run_game(request, action="stop", instance_id=handle)
        return 0 if stopped["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=adapter.CLIENTS)
    parser.add_argument("operation", choices=TOOLS)
    parser.add_argument("--project", "--project-path", required=True)
    payload = parser.add_mutually_exclusive_group()
    payload.add_argument("--args", default="{}", help="JSON object with arguments for the corresponding MCP tool")
    payload.add_argument("--args-file", "--job-file", type=Path, help="Read the JSON arguments from a file")
    parser.add_argument("--dry-run", action="store_true")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--source", help="Local asset file for import-asset")
    source.add_argument("--descriptor", type=Path, help="Pipeline asset descriptor JSON")
    source.add_argument("--batch-file", type=Path, help="Ordered JSON array of import sources")
    source.add_argument("--game-id")
    for flag in ("task-id", "run-id", "task-kind", "artifact-key"):
        parser.add_argument("--" + flag)
    parser.add_argument("--asset-type", "--type")
    parser.add_argument("--map", dest="main_scene")
    parser.add_argument("--port", "--dev-port", type=int)
    parser.add_argument("--skip-install", action="store_true")
    parser.add_argument("--unity-root", "--ue-root", dest="engine_root")
    argv = list(sys.argv[1:] if argv is None else argv)
    # Both shell wrappers pass through the historical import-batch subcommand.
    if argv[1:3] == ["import-asset", "import-batch"]:
        del argv[2]
    args = parser.parse_args(argv)
    try:
        if args.engine_root:
            key = {"unity3d": "A3GAME_UNITY_EXECUTABLE", "ue5": "A3GAME_UE_ROOT"}.get(args.engine)
            if not key:
                raise ValueError("An editor override requires Unity or UE5")
            os.environ[key] = args.engine_root
        options = _options(args)
        request = adapter.Project(engine=args.engine, path=args.project)
        open_browser = args.operation == "run" and options.pop("open_browser", False)
        result = TOOLS[args.operation](request, **options)
    except (OSError, ValueError, TypeError) as exc:
        result = adapter._error(args.operation, str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    if not result["ok"]:
        return 1
    data = result["data"]
    if args.operation == "run":
        handle = data.get("handle") or data.get("instance_id")
        if handle:
            if open_browser and data.get("url"):
                webbrowser.open(data["url"])
            return _wait_for_exit(request, handle)
    return int(args.operation == "playtest" and data.get("verdict") == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
