"""Unreal Editor entry point for v2 asset and scene edits."""

import json
import os
import re
import sys
import traceback
from pathlib import Path
from uuid import uuid4

import unreal


class Unsupported(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ValueError(message)


def asset(path, expected=None):
    value = unreal.load_asset(path)
    require(value is not None and (expected is None or isinstance(value, expected)), f'Invalid asset: {path}')
    return value


def project_asset(path, expected=None):
    require(path.startswith('/Game/'), f'Expected a project asset: {path}')
    return asset(path, expected)


def save_asset(value):
    require(unreal.EditorAssetLibrary.save_loaded_asset(value, only_if_is_dirty=False),
            f'Could not save {value.get_path_name()}')


def level(path):
    require(re.fullmatch(r'/Game/(?:\w+/)*\w+', path), f'Invalid project map: {path}')
    subsystem = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    require(unreal.EditorAssetLibrary.does_asset_exist(path), f'Map does not exist: {path}')
    require(subsystem.load_level(path), f'Could not open {path}')
    return subsystem


def actors():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def find_actor(label):
    matches = [actor for actor in actors().get_all_level_actors() if actor.get_actor_label() == label]
    require(len(matches) == 1, f'Expected one actor labelled {label}, found {len(matches)}')
    return matches[0]


def scene_actor(target):
    path, sep, label = target.partition('::')
    require(sep and label, 'Target must be /Game/Maps/Map::ActorLabel')
    subsystem = level(path)
    return subsystem, find_actor(label)


def material(request):
    value = asset(request['material'], unreal.MaterialInterface)
    meshes = [project_asset(path, unreal.StaticMesh) for path in request['mesh_targets']]
    counts = [len(mesh.get_editor_property('static_materials')) for mesh in meshes]
    require(all(counts), 'Each mesh needs a material slot')
    for mesh, count in zip(meshes, counts):
        for i in range(count):
            mesh.set_material(i, value)
        save_asset(mesh)
        require(all(mesh.get_material(i) == value for i in range(count)), 'Material slot readback failed')
    return {'confirmed': sum(counts), 'material': value.get_path_name()}


def animation(request):
    subsystem, actor = scene_actor(request['target'])
    component = actor.get_component_by_class(unreal.SkeletalMeshComponent)
    require(component is not None, 'Target needs a SkeletalMeshComponent')
    mesh = component.get_editor_property('skeletal_mesh_asset')
    require(mesh is not None, 'SkeletalMeshComponent has no mesh')
    skeleton = mesh.get_editor_property('skeleton')
    clips = [asset(row['asset'], unreal.AnimSequence) for row in request['actions']]
    require(all(clip.get_editor_property('skeleton') == skeleton for clip in clips), 'Clips use a different skeleton')
    if len(clips) != 1:
        raise Unsupported('Multiple named states need a project-owned Animation Blueprint')
    component.set_animation_mode(unreal.AnimationMode.ANIMATION_SINGLE_NODE)
    data = component.get_editor_property('animation_data')
    data.set_editor_property('anim_to_play', clips[0])
    component.set_editor_property('animation_data', data)
    require(subsystem.save_current_level(), 'Could not save animation binding')
    stored = component.get_editor_property('animation_data').get_editor_property('anim_to_play')
    require(stored == clips[0], 'Animation assignment readback failed')
    return {'confirmed': 1, 'skeleton': skeleton.get_path_name()}


def attachment(request):
    subsystem, parent = scene_actor(request['target'])
    component = parent.get_component_by_class(unreal.SkeletalMeshComponent)
    socket = request['socket']
    require(component is not None and component.does_socket_exist(socket), f'Socket not found: {socket}')
    value = asset(request['child'])
    child = actors().spawn_actor_from_object(value, unreal.Vector(), unreal.Rotator())
    require(child is not None, 'Could not spawn attachment')
    root = child.get_editor_property('root_component')
    require(root is not None, 'Attachment actor needs a root component')
    movable = unreal.ComponentMobility.MOVABLE
    if component.get_editor_property('mobility') == movable and root.get_editor_property('mobility') != movable:
        root.set_editor_property('mobility', movable)
    rule = unreal.AttachmentRule.SNAP_TO_TARGET
    require(child.attach_to_component(component, socket, rule, rule, unreal.AttachmentRule.KEEP_WORLD, False),
            'Could not attach actor')
    require(child.get_attach_parent_actor() == parent and root.get_attach_socket_name() == unreal.Name(socket),
            'Attachment readback failed')
    require(subsystem.save_current_level(), 'Could not save attachment')
    return {'confirmed': 1, 'actor': child.get_actor_label()}


def collision(request):
    mesh = project_asset(request['target'], unreal.StaticMesh)
    if request['body'] != 'static':
        raise Unsupported('Set physics simulation or trigger behavior on a level component')
    subsystem = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    shape = getattr(unreal.ScriptingCollisionShapeType, request['shape'].upper())
    require(subsystem.add_simple_collisions(mesh, shape) >= 0, 'Unreal did not create a collision shape')
    save_asset(mesh)
    return {'confirmed': subsystem.get_simple_collision_count(mesh)}


def transform(request):
    subsystem, actor = scene_actor(request['target'])
    yaw = {'+X': 0, '-X': 180, '+Y': 90, '-Y': -90}
    axis = request.get('axis')
    if axis:
        if axis not in yaw:
            raise Unsupported('UE ground plane uses +X, -X, +Y and -Y')
        require(actor.set_actor_rotation(unreal.Rotator(yaw=yaw[axis]), False), 'Could not set rotation')
    if 'scale' in request:
        actor.set_actor_scale3d(unreal.Vector(*request['scale']))
    require(subsystem.save_current_level(), 'Could not save transform')
    return {'location': list(actor.get_actor_location().to_tuple()),
            'scale': list(actor.get_actor_scale3d().to_tuple()), 'confirmed': 1}


def scene_place(request):
    rows = []
    for row in request['instances']:
        value = asset(row['asset']) if row['asset'] else None
        if value is None and row['role'] != 'spawn':
            raise Unsupported('An asset is required except for role=spawn')
        if value is not None and not isinstance(value, (unreal.StaticMesh, unreal.SkeletalMesh, unreal.Blueprint)):
            raise Unsupported('Place a StaticMesh, SkeletalMesh or Blueprint')
        rows.append((row, value))
    subsystem = level(request['target'])
    placed = []
    for row, value in rows:
        location = unreal.Vector(*row['location'])
        pitch, yaw, roll = row['rotation']
        rotation = unreal.Rotator(roll=roll, pitch=pitch, yaw=yaw)
        actor = (actors().spawn_actor_from_object(value, location, rotation) if value is not None
                 else actors().spawn_actor_from_class(unreal.PlayerStart, location, rotation))
        require(actor is not None, f'Could not place {row}')
        actor.set_actor_scale3d(unreal.Vector(*row['scale']))
        if row['role']:
            actor.set_editor_property('tags', [unreal.Name(row['role'])])
        placed.append(actor.get_actor_label())
    require(subsystem.save_current_level(), 'Could not save placed actors')
    return {'placed': placed, 'confirmed': len(placed)}


def list_assets(request):
    classes = {'mesh': {'StaticMesh'}, 'avatar': {'SkeletalMesh'}, 'motion': {'AnimSequence', 'AnimMontage'},
               'scene': {'World', 'Level'}, 'material': {'Material', 'MaterialInstanceConstant'},
               'texture': {'Texture2D', 'TextureCube'}, 'image': {'Texture2D'}, 'audio': {'SoundWave', 'SoundCue'},
               'video': {'FileMediaSource'}, 'font': {'Font', 'FontFace'}, 'data': {'DataTable'},
               'vfx': {'NiagaraSystem', 'ParticleSystem'}}
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    registry.scan_paths_synchronous(['/Game'], force_rescan=False)
    rows = []
    for item in sorted(registry.get_assets_by_path('/Game', recursive=True), key=lambda entry: str(entry.package_name)):
        kind = str(item.asset_class_path.asset_name)
        if request['kind'] and kind not in classes[request['kind']]:
            continue
        value = item.get_asset()
        if not value:
            continue
        row = {'resource_id': value.get_path_name(), 'type': kind}
        if isinstance(value, (unreal.SkeletalMesh, unreal.AnimSequence)):
            skeleton = value.get_editor_property('skeleton')
            row['skeleton'] = skeleton.get_path_name() if skeleton else None
        if isinstance(value, unreal.StaticMesh):
            row['material_slots'] = [str(slot.material_slot_name) for slot in value.get_editor_property('static_materials')]
        rows.append(row)
        if len(rows) > request['limit']:
            break
    return {'items': rows[:request['limit']], 'truncated': len(rows) > request['limit']}


def spawn(request):
    subsystem = level(request['target'])
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'vfx' / 'editor'))
    from vfx_functions import spawn_niagara

    effect = request['effect']
    parent = find_actor(request['attach_to']) if request.get('attach_to') else None
    location = parent.get_actor_location().to_tuple() if parent else request['location']
    if request.get('style'):
        from style_presets import spawn_styled_effect

        actor = spawn_styled_effect(request['style'], location, system_path=effect,
                                    **request['params'])
    else:
        actor = spawn_niagara(effect, location, **request['params'])
    label = 'A3VFX_' + uuid4().hex
    actor.set_actor_label(label)
    if parent:
        rule = unreal.AttachmentRule.KEEP_WORLD
        actor.attach_to_actor(parent, '', rule, rule, rule, False)
        require(actor.get_attach_parent_actor() == parent, 'Effect attachment failed')
    require(subsystem.save_current_level(), 'Could not save effect')
    return {'handle': request['target'] + '::' + label, 'scope': 'editor_scene'}


def stop(request):
    subsystem = level(request['target'])
    actor = find_actor(request['label'])
    require(isinstance(actor, unreal.NiagaraActor), 'Effect handle does not identify a Niagara actor')
    require(actors().destroy_actor(actor) and subsystem.save_current_level(), 'Could not remove effect')
    return {'stopped': True, 'scope': 'editor_scene'}


def create_composite_font(request):
    face = project_asset(request['font_face'], unreal.FontFace)
    helper = getattr(unreal, 'A3CompositeFontLibrary', None)
    require(helper is not None, 'Runtime UFont editor helper did not load; see the Editor log')
    status = helper.create_runtime_font(face, request['path'], request['size'])
    require(status in {'created', 'unchanged'}, status)
    font = project_asset(request['path'], unreal.Font)
    resource_id = font.get_path_name()
    return {'resource_id': resource_id, 'asset_type': 'font', 'type': 'Font',
            'font_face': face.get_path_name(), 'size': request['size'], 'status': status,
            'artifacts': [{'type': 'font', 'path': request['path'], 'resource_id': resource_id,
                           'state': status}]}


def theme(request):
    subsystem, actor = scene_actor(request['target'])
    changes = [(row['name'], asset(row['asset'])) for row in request['actions']]
    # Resolve every property and asset before touching the saved level.
    for name, _ in changes:
        actor.get_editor_property(name)
    with unreal.ScopedEditorTransaction('Apply UI resources'):
        for name, value in changes:
            actor.set_editor_property(name, value)
            require(actor.get_editor_property(name) == value, f'Property did not accept {name}')
        require(subsystem.save_current_level(), 'Could not save UI resource references')
    return {'confirmed': len(changes)}


def reference_exists(ref):
    path, sep, label = ref.partition('::')
    if not unreal.EditorAssetLibrary.does_asset_exist(path):
        return False
    if not sep:
        return True
    level(path)
    return sum(actor.get_actor_label() == label for actor in actors().get_all_level_actors()) == 1


def run(request):
    operation = request['operation']
    if operation == 'exec':
        scope = {'unreal': unreal}
        exec(compile(request['code'], '<a3game-editor>', 'exec'), scope)
        return {'result': scope.get('result')}
    if operation == 'references':
        return {'missing': [path for path in request['references']
                            if not reference_exists(path)]}
    return {'bind_material': material, 'bind_animation_set': animation, 'bind_attachment': attachment,
            'bind_collision': collision, 'bind_transform': transform, 'scene_place': scene_place,
            'list': list_assets, 'spawn': spawn, 'stop': stop, 'bind_ui_resources': theme,
            'create_composite_font': create_composite_font}[operation](request)


try:
    payload = json.loads(Path(os.environ['A3GAME_V2_REQUEST']).read_bytes())
    result = {'ok': True, **run(payload)}
    text = json.dumps(result, allow_nan=False)
except Exception as exc:
    result = {'ok': False, 'error': str(exc), 'traceback': traceback.format_exc()}
    if isinstance(exc, Unsupported):
        result['not_verified'] = True
    text = json.dumps(result)
Path(os.environ['A3GAME_V2_REPORT']).write_text(text, encoding='utf-8')
