"""CLI access to the same operations exposed by MCP."""

import argparse
import json
import time
from pathlib import Path

from . import __main__ as adapter


TOOLS = {
    "create-project": adapter.create_project,
    "build": adapter.build_game,
    "run": adapter.run_game,
    "import-asset": adapter.import_asset,
    "bind-asset": adapter.bind_asset,
    "playtest": adapter.playtest,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=adapter.CREATE)
    parser.add_argument("operation", choices=TOOLS)
    parser.add_argument("--project", "--project-path", required=True)
    payload = parser.add_mutually_exclusive_group()
    payload.add_argument("--args", default="{}", help="JSON object with arguments for the corresponding MCP tool")
    payload.add_argument("--args-file", type=Path, help="Read the JSON arguments from a file")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--source", help="Local asset file for import-asset")
    source.add_argument("--descriptor", type=Path, help="Pipeline asset descriptor JSON for import-asset")
    parser.add_argument("--asset-type", "--type", help="Asset type for import-asset")
    args = parser.parse_args(argv)
    try:
        options = json.loads(args.args_file.read_text(encoding="utf-8") if args.args_file else args.args)
        if not isinstance(options, dict) or "project" in options:
            raise ValueError("Tool arguments must be an object. Pass project separately via --project.")
        if args.source or args.descriptor or args.asset_type:
            if args.operation != "import-asset":
                raise ValueError("Asset flags apply only to import-asset")
            if args.source or args.descriptor:
                options["source"] = (str(Path(args.source).expanduser().resolve()) if args.source
                                     else json.loads(args.descriptor.read_text(encoding="utf-8")))
                if args.descriptor and not isinstance(options["source"], dict):
                    raise ValueError("--descriptor must contain a JSON object")
            if args.asset_type:
                options["asset_type"] = args.asset_type
        request = adapter.Project(engine=args.engine, path=args.project)
        if args.operation == "run" and options.get("action", "start") != "start":
            raise ValueError("Use MCP for status/stop by instance_id. The CLI owns the game until it exits or Ctrl-C.")
        result = TOOLS[args.operation](request, **options)
    except (OSError, ValueError, TypeError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    if args.operation == "run" and result.get("ok") and result.get("instance_id"):
        try:
            while True:
                status = adapter.run_game(request, action="status", instance_id=result["instance_id"])
                if status.get("exit_code") is not None or not status["ok"]:
                    return 0 if status["ok"] else 1
                time.sleep(0.25)
        except KeyboardInterrupt:
            adapter.run_game(request, action="stop", instance_id=result["instance_id"])
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
