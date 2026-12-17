"""Read back placed packages inside Unreal Editor; do not save or fix up assets."""

import json
import os
from pathlib import Path

import unreal


def verify(request, report):
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    registry.search_all_assets(True)
    options = unreal.AssetRegistryDependencyOptions(include_hard_package_references=True,
                                                     include_soft_package_references=True)
    packages = {package: [] for package in request["packages"]}
    project_deps, external, scripts, missing = {}, set(), set(), {}
    report.update(project_dependencies=project_deps, missing_dependencies=missing)
    pending = list(packages)
    while pending:
        package = pending.pop()
        if package in project_deps:
            continue
        assets = list(registry.get_assets_by_package_name(package, True) or [])
        if not assets:
            missing[package] = packages.get(package, [])
        dependencies = sorted(str(d) for d in registry.get_dependencies(package, options) or [])
        project_deps[package] = dependencies
        for dependency in dependencies:
            if dependency.startswith("/Game/"):
                packages.setdefault(dependency, []).append(package)
                pending.append(dependency)
            elif dependency.startswith("/Script/"):
                scripts.add(dependency)
            elif dependency not in external and dependency not in missing:
                if registry.get_assets_by_package_name(dependency, True):
                    external.add(dependency)
                else:
                    missing[dependency] = []
            if dependency in missing and package not in missing[dependency]:
                missing[dependency].append(package)
    report.update(external_packages=sorted(external), script_packages=sorted(scripts))
    if missing:
        raise ValueError("Missing or unreadable UE package(s): " + ", ".join(sorted(missing)))

    entry = request["entry"]
    object_path = entry + "." + entry.rsplit("/", 1)[-1]
    obj = unreal.load_asset(object_path)
    if obj is None or obj.get_path_name() != object_path:
        raise ValueError(f"Unreal could not load the exact entry object: {object_path}")
    asset_class = obj.get_class().get_name()
    expected = request.get("expected_classes", [])
    if expected and asset_class not in expected:
        raise ValueError(f"Expected {', '.join(expected)}; {object_path} is {asset_class}")
    report.update(ok=True, asset_path=object_path, asset_class=asset_class)


report_path = Path(os.environ["A3GAME_UE_REPORT"])
result = {"ok": False}
try:
    verify(json.loads(Path(os.environ["A3GAME_UE_REQUEST"]).read_text(encoding="utf-8")), result)
except Exception as exc:
    result["error"] = f"{type(exc).__name__}: {exc}"
report_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
