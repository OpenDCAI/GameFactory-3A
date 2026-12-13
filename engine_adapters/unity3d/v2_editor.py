"""Tool-side calls into Unity's native editor."""

import json
import re
from pathlib import Path

from ..common import shared
from . import native
from .build import _last_result
from .project import _project_packages, create_project


def info(root):
    binary = native.editor()
    settings = root / 'ProjectSettings/ProjectVersion.txt'
    match = re.search(r'^m_EditorVersion: (\S+)', settings.read_text(encoding='utf-8'), re.M) if settings.is_file() else None
    version = match.group(1) if match else None
    installed = native.editor_version(binary)
    return {'ok': True, 'operation': 'project.info', 'project': str(root), 'editor': str(binary) if binary else None,
            'project_engine_version': version, 'engine_version': installed,
            'plugins': sorted(_project_packages(root)), 'framework_present': (root / 'Assets/A3Game').is_dir(),
            'package_capabilities': {
                'input_system': 'com.unity.inputsystem' in _project_packages(root),
                'cloud_gltfast': 'com.unity.cloud.gltfast' in _project_packages(root),
            },
            'capabilities': {'editor_available': bool(binary)}}


def validate(root, checks, fix, dry_run, timeout):
    problems = {}
    try:
        settings = root / 'ProjectSettings/ProjectVersion.txt'
        if not settings.is_file() or not re.search(r'^m_EditorVersion: \S+', settings.read_text(), re.M):
            raise ValueError('ProjectSettings/ProjectVersion.txt has no m_EditorVersion')
        manifest = json.loads((root / 'Packages/manifest.json').read_bytes())
        if not isinstance(manifest, dict) or not isinstance(manifest.get('dependencies'), dict):
            raise ValueError('Packages/manifest.json needs a dependencies object')
    except (OSError, ValueError) as exc:
        problems['layout'] = [str(exc)]
    settings = root / 'ProjectSettings/EditorBuildSettings.asset'
    text = settings.read_text(encoding='utf-8') if settings.is_file() else ''
    scenes = re.findall(r'^\s*-\s*enabled:\s*1\s*\n\s*path:\s*(.+\.unity)\s*$', text, re.M)
    if not scenes and not settings.exists() and (root / 'Assets/Scenes/Main.unity').is_file():
        scenes = ['Assets/Scenes/Main.unity']
    if not scenes or any(not (root / scene).is_file() for scene in scenes):
        problems['default_map'] = ['Build Settings must contain enabled scenes with valid project paths']
    return shared.project_checks(root, checks, problems, (root / 'Assets/A3Game').is_dir(), fix, dry_run,
                                  lambda: create_project(str(root), install_framework=True),
                                  lambda refs: edit(root, 'references', {'references': refs}, timeout))


def edit(root, operation, request, timeout):
    """Run a one-shot editor helper without leaving adapter scripts in the game."""
    from uuid import uuid4

    editor = native.editor()
    if not editor:
        return native.not_verified(operation)
    evidence = shared.evidence_dir(root, 'v2-' + operation)
    log = evidence / 'editor.log'
    payload = evidence / 'request.json'
    source = Path(__file__).parent / 'assets' / 'A3GameV2Editor.cs'
    identifier = 'A3GameV2Editor_' + uuid4().hex
    transient = root / 'Assets/Editor' / f'{identifier}.cs'
    transient.parent.mkdir(parents=True, exist_ok=True)
    helper = source.read_text(encoding='utf-8').replace('A3GameV2Editor', identifier)
    transient.write_text(helper, encoding='utf-8')
    try:
        payload.write_text(json.dumps({'operation': operation, **request}, ensure_ascii=False,
                                      allow_nan=False), encoding='utf-8')
        process = native.execute([str(editor), '-batchmode', '-nographics', '-quit', '-projectPath', str(root),
                                  '-logFile', str(log), '-executeMethod', identifier + '.Run',
                                  '-a3gameV2Request', str(payload)], cwd=root, log=log, timeout=timeout)
    finally:
        transient.unlink(missing_ok=True)
        transient.with_suffix('.cs.meta').unlink(missing_ok=True)
    data = _last_result(process['output'])
    ok = process['ok'] and data.get('ok') is True
    return process | data | {'ok': ok, 'error': None if ok else data.get('error') or 'Unity produced no successful native receipt'}
