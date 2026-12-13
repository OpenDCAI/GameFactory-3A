"""Tool-side calls into Unreal's native editor."""

import json
import re
import shutil
import time
from pathlib import Path

from ..common import shared
from . import native
from .assets.client import _run_asset_script
from .project import create_project

_MAP = re.compile(r'/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\Z')


def _framework_present(root):
    return any((root / 'Plugins' / name / f'{name}.uplugin').is_file()
               for name in ('A3GameSave', 'A3GameVFX'))


def info(root):
    engine = native.ue_root()
    binary = native.editor(engine)
    project = native.project_file(root)
    description = json.loads(project.read_bytes()) if project else {}
    if not isinstance(description, dict):
        raise ValueError("Expected a .uproject descriptor object")
    version_file = engine / 'Engine/Build/Build.version' if engine else None
    version = json.loads(version_file.read_bytes()) if version_file and version_file.is_file() else {}
    plugins = sorted(path.stem for path in (root / 'Plugins').rglob('*.uplugin'))
    python_plugin_enabled = any(isinstance(item, dict) and item.get('Name') == 'PythonScriptPlugin'
                                and item.get('Enabled') is True for item in description.get('Plugins', []))
    return {'ok': True, 'operation': 'project.info', 'project': str(root), 'editor': str(binary) if binary else None,
            'engine_version': '.'.join(str(version.get(key, 0)) for key in ('MajorVersion', 'MinorVersion', 'PatchVersion')) if version else None,
            'project_engine_version': description.get('EngineAssociation'), 'plugins': plugins,
            'package_capabilities': {'python_script_plugin': python_plugin_enabled},
            'project_plugins': description.get('Plugins', []), 'framework_present': _framework_present(root),
            'recorder_present': 'A3GamePlaytest' in plugins,
            'capabilities': {'editor_available': bool(binary)}}


def _ini_section_values(text: str) -> tuple[list[str], list[tuple[str, str]]]:
    """Return GameDefaultMap values inside GameMapsSettings and any misplaced keys."""
    target_section = '/Script/EngineSettings.GameMapsSettings'
    section = ''
    maps: list[str] = []
    misplaced: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((';', '#')):
            continue
        if line.startswith('[') and line.endswith(']'):
            section = line[1:-1].strip()
            continue
        if '=' not in line:
            continue
        key, value = (part.strip() for part in line.split('=', 1))
        if key == 'GameDefaultMap':
            if section == target_section:
                maps.append(value)
            else:
                misplaced.append((key, section or '<root>'))
        elif key == 'GlobalDefaultGameMode' and section != target_section:
            misplaced.append((key, section or '<root>'))
    return maps, misplaced


def validate(root, checks, fix, dry_run, timeout):
    config = root / 'Config/DefaultEngine.ini'
    problems = {}
    text = config.read_text(encoding='utf-8-sig') if config.is_file() else ''
    maps, misplaced = _ini_section_values(text)
    package = maps[-1].strip().split('.', 1)[0] if maps else ''
    map_issues = [
        f'{key} appears under [{sec}] instead of [/Script/EngineSettings.GameMapsSettings] in Config/DefaultEngine.ini'
        for key, sec in misplaced
    ]
    if package == '/Engine/Maps/Entry':
        engine = native.ue_root()
        if not engine or not (engine / 'Engine/Content/Maps/Entry.umap').is_file():
            map_issues.append('Cannot locate Entry.umap; set A3GAME_UE_ROOT or select a /Game level')
    elif not _MAP.fullmatch(package) or not (root / 'Content' / (package.removeprefix('/Game/') + '.umap')).is_file():
        map_issues.append('Set GameDefaultMap to an existing /Game level under [/Script/EngineSettings.GameMapsSettings] in Config/DefaultEngine.ini')
    if map_issues:
        problems['default_map'] = map_issues
    try:
        descriptor = json.loads(native.project_file(root).read_bytes())
        if not isinstance(descriptor, dict) or not isinstance(descriptor.get('FileVersion'), int):
            raise ValueError('Missing .uproject FileVersion')
        if descriptor.get('Modules') and not (root / 'Source').is_dir():
            raise ValueError('The descriptor declares native modules but Source/ is missing')
    except ValueError as exc:
        problems['layout'] = [str(exc)]
    framework = _framework_present(root)
    return shared.project_checks(root, checks, problems, framework, fix, dry_run,
                                  lambda: create_project(str(root), install_framework=True),
                                  lambda refs: edit(root, 'references', {'references': refs}, timeout))


def edit(root, operation, request, timeout):
    deadline = time.monotonic() + timeout
    engine = native.ue_root()
    editor = native.editor(engine)
    if not editor:
        return native.not_verified(operation)
    evidence = shared.evidence_dir(root, 'v2-' + operation)
    script = Path(__file__).parent / 'assets' / 'v2_native.py'
    receipt = evidence / 'result.json'
    payload = evidence / 'request.json'
    payload.write_text(json.dumps({'operation': operation, **request}, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    editor_args = ()
    build_log = None
    if operation == 'create_composite_font':
        plugin_name = 'A3CompositeFont'
        platform = native.platform_name()
        uat = engine / 'Engine/Build/BatchFiles' / ('RunUAT.bat' if platform == 'Win64' else 'RunUAT.sh')
        if not uat.is_file():
            return native.not_verified(operation, 'RunUAT is required to build the Runtime UFont editor helper')
        source = evidence / 'helper-source'
        built = evidence / 'helper'
        shutil.copytree(Path(__file__).parent / 'plugin' / plugin_name, source)
        descriptor = plugin_name + '.uplugin'
        build_log = evidence / 'helper-build.log'
        build = shared.execute(
            [str(uat), 'BuildPlugin', f'-Plugin={source / descriptor}', f'-Package={built}',
             f'-HostPlatforms={platform}', '-NoTargetPlatforms', '-Unattended', '-NoP4'],
            cwd=root, log=build_log, timeout=max(0.001, deadline - time.monotonic()))
        if not build['ok'] or not (built / descriptor).is_file():
            return {**build, 'ok': False, 'error': 'Could not build the Runtime UFont editor helper; see build log'}
        editor_args = (f'-PLUGIN={built / descriptor}', f'-EnablePlugins={plugin_name}')
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {'ok': False, 'timed_out': True, 'log': str(build_log or evidence / 'editor.log'),
                'error': 'Unreal operation deadline expired before the Editor started'}
    commandlet = operation == 'list' or (
        operation == 'references' and all('::' not in ref for ref in request['references']))
    result = _run_asset_script(
        root, editor, script, receipt, evidence / 'editor.log', remaining,
        {'A3GAME_V2_REQUEST': str(payload), 'A3GAME_V2_REPORT': str(receipt)},
        commandlet=commandlet, editor_args=editor_args)
    if build_log is not None:
        result.setdefault('artifacts', []).append({'type': 'log', 'path': str(build_log)})
    return result
