"""Assets tool implementation."""
from __future__ import annotations
from vol.paths import source_path
import hashlib
import json
import math
from pathlib import Path
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
ROOT = _paths_PROJECT_ROOT
PROMPT = ROOT / 'skills/prompts/tools/entity_previs.txt'

def is_voice_only_entity(entity):
    """Skip geometry only when the declaration explicitly excludes screen presence.

    A voice setting or an offscreen moment alone does not exclude a visible actor.
    """
    text = str(getattr(entity, 'description', '')).lower()
    voice_only = any((word in text for word in ('仅以画外音', '仅作为画外音', '仅有画外音', 'voice-only', 'voice only', 'voice-over only', 'voiceover only')))
    never_visible = any((word in text for word in ('不出现在画面', '不出镜', 'never appears on screen', 'never appears on-screen', 'never visible')))
    return voice_only and never_visible

def _geometry_source(source):
    geometry = {k: v for k, v in source.items() if k not in ('blender_skill_sha256', 'builder_sha256')}
    coverage_only_revisions = {'8235a2eb53ba42c19e0eac42e94080d05b3986003a6efeb9df956fe024479483', 'b660c6f0a68071518add5752dadeb70502e9fb6f772e33d39913a6cfbc33c00f', 'bbbe232c1c39b8b323674f3deb8e0abcec08351b2969f7e8abdd1df6eb3fb72a'}
    coverage_only_revisions.add('53a18886d2fb5146f38979523cc97ead28df446141c5f17646d4373aaf8a714a')
    coverage_only_revisions.update({'207b6990843bad0b94c4f0b828677caf38f4c72ea30b6a159a5d5cbe7bb86854', '081beca13064718cdd34c6619a81d831408ea966162031930fb6f353c5ab1a7d', '9c1cc7f8eef5237cb1b7995c7034b1974e8ff7c32d11d518f6e454ea5567cae4', 'efc3cebd528228c3c97327f2b8ba5df41ad7d456ce54c83a9ba79f2a830c7a3d', '00a09b53219bc6a0537c83d66ceab9a24a9a7ba8620346cdce87edc2136265fa'})
    if geometry.get('runtime_sha256') in coverage_only_revisions:
        geometry['runtime_sha256'] = 'coverage-only-compatible-20261010'
    geometry['references'] = list(dict.fromkeys((ref['sha256'] for ref in geometry.get('references', []))))
    return geometry

def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def reference_images(entity):
    paths = []
    for label in entity.states:
        path = entity.state_references.get(label)
        if not path or not Path(path).is_file() or (not Path(path).stat().st_size):
            raise ValueError(f'Entity {entity.id!r} needs a ready reference for state {label!r} before whitebox construction')
        paths.append(path)
    paths += [entity.memory_image or entity.anchor_image]
    result = []
    for value in paths:
        if value and Path(value).is_file() and Path(value).stat().st_size and (str(Path(value).resolve()) not in result):
            result.append(str(Path(value).resolve()))
    if not result:
        raise ValueError(f'Entity {entity.id!r} needs a ready reference image before whitebox construction')
    return result

def asset_source(entity, run_dir, model, *, skill_text=None):
    from tools.blender.execution import RUNTIME
    from tools.blender.planning import phase_skill_text
    refs = reference_images(entity)
    source = {'version': 1, 'entity_id': entity.id, 'description': entity.description, 'states': entity.states, 'model': model, 'references': [{'path': p, 'sha256': _hash(p)} for p in refs], 'instructions_sha256': _hash(PROMPT), 'runtime_sha256': _hash(RUNTIME), 'blender_skill_sha256': hashlib.sha256(phase_skill_text(str(skill_text or ''), phase='entity').encode()).hexdigest(), 'builder_sha256': _hash(source_path('entity_previs')), 'interaction_sha256': _hash(ROOT / 'skills/prompts/tools/entity_previs_interact.txt')}
    migration = Path(run_dir) / 'entity_geometry_requirements.json'
    if migration.is_file():
        requirements = json.loads(migration.read_text()).get('entities', {}).get(entity.id)
        if requirements is not None:
            if not isinstance(requirements, dict) or not requirements.get('requirements') or any((not isinstance(x, str) or not x.strip() for x in requirements['requirements'])):
                raise ValueError('Invalid task-local entity geometry requirements')
            source['task_geometry_requirements'] = requirements
    fingerprint = hashlib.sha256(json.dumps(source, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    entity_key = hashlib.sha256(entity.id.encode()).hexdigest()[:16]
    directory = Path(run_dir) / 'previs_entities' / entity_key / fingerprint[:16]
    return (source, fingerprint, directory)

def read_asset(path, *, fingerprint=None):
    """Trust a completed library only while its bytes and supporting outputs exist."""
    try:
        data = json.loads(Path(path).read_text())
        if not isinstance(data, dict):
            return None
        if fingerprint and data.get('fingerprint') != fingerprint:
            return None
        if _hash(data['blend_path']) != data['blend_sha256']:
            return None
        if not data.get('objects') or not data.get('previews'):
            return None
        if any((not Path(p).is_file() or not Path(p).stat().st_size for p in data['previews'])):
            return None
        from tools.blender.assets import attach
        return attach(data)
    except (OSError, ValueError, KeyError, TypeError):
        return None

def compatible_entity_asset(entity, *, run_dir, model='gpt-6.1-sol'):
    """Use one readiness rule for builders and resumed workflow completion."""
    from models.runtime import whitebox_code_model
    model = whitebox_code_model(model)
    source, fingerprint, work = asset_source(entity, run_dir, model)
    pins_path = Path(run_dir) / 'inherited_entity_libraries.json'
    if pins_path.exists() or pins_path.is_symlink():
        if not pins_path.is_file():
            raise ValueError(f'Invalid inherited Entity library pin file {pins_path}: expected a JSON object file')
        try:
            pins = json.loads(pins_path.read_text())
        except (OSError, ValueError) as exc:
            raise ValueError(f'Invalid inherited Entity library pin file {pins_path}: cannot read JSON object') from exc
        if not isinstance(pins, dict):
            raise ValueError(f'Invalid inherited Entity library pin file {pins_path}: expected a JSON object')
        if entity.id in pins:
            pinned_path = pins[entity.id]
            if not isinstance(pinned_path, str) or not pinned_path.strip():
                raise ValueError(f'Invalid inherited Entity library pin path in {pins_path}: {entity.id} needs a non-empty file path')
            pinned = read_asset(pinned_path)
            if not pinned or pinned.get('entity_id') != entity.id:
                raise ValueError(f'Invalid inherited Entity library pin in {pins_path}: {entity.id} at {pinned_path!r}')
            old = pinned.get('source', {})
            if not isinstance(old, dict):
                raise ValueError(f'Invalid inherited Entity library source in {pins_path}: {entity.id}')
            try:
                old_geometry, new_geometry = (_geometry_source(old), _geometry_source(source))
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError(f'Invalid inherited Entity library source in {pins_path}: {entity.id}') from exc
            for key in ('version', 'runtime_sha256'):
                if type(old_geometry.get(key)) is not type(new_geometry.get(key)) or old_geometry.get(key) != new_geometry.get(key):
                    raise ValueError(f'Incompatible inherited Entity library pin in {pins_path}: {entity.id} source.{key} changed; migrate the pinned library upstream before reuse')
            for key in ('entity_id', 'description', 'states'):
                if old.get(key) != source.get(key):
                    raise ValueError(f'Inherited Entity identity changed: {entity.id} (pin file: {pins_path})')
            if old_geometry.get('references') != new_geometry.get('references'):
                raise ValueError(f'Inherited Entity references changed: {entity.id} (pin file: {pins_path})')
            if old_geometry.get('task_geometry_requirements') != new_geometry.get('task_geometry_requirements'):
                raise ValueError('Inherited Entity needs an explicit upstream geometry migration: ' + entity.id)
            return pinned
    existing = read_asset(work / 'asset.json', fingerprint=fingerprint)
    if existing:
        return existing
    index_path = Path(run_dir) / 'artifacts_index.json'
    if index_path.is_file():
        index = json.loads(index_path.read_text())
        registered = index.get(entity.id, {}).get('whitebox_manifest')
        previous = read_asset(registered) if registered else None
        if previous and _geometry_source(previous.get('source', {})) == _geometry_source(source):
            return previous
    return None

def validate_asset_program(value, *, entity_id, root_object, collection):
    from tools.blender.execution import validate_code
    if not isinstance(value, dict):
        raise ValueError('Entity whitebox program must be an object')
    spec = value.get('asset') or {}
    if spec.get('entity_id') != entity_id or spec.get('root_object') != root_object:
        raise ValueError('Entity whitebox must preserve the supplied identity and root name')
    if spec.get('collection') != collection:
        raise ValueError('Entity whitebox must use the supplied library collection')
    height = spec.get('height_m')
    if isinstance(height, bool) or not isinstance(height, (float, int)) or (not math.isfinite(height)) or (not 0.001 <= height <= 100):
        raise ValueError('Entity height_m must be a finite physical height in meters')
    if not isinstance(spec.get('articulated'), bool):
        raise ValueError('Entity articulated must be a boolean')
    if spec['articulated'] and (not spec.get('rig_object')):
        raise ValueError('Articulated entities require a reusable armature')
    if not isinstance(value.get('python'), str) or not value['python'].strip():
        raise ValueError('Entity whitebox needs executable Python')
    validate_code(value['python'])
    return value

def known_entity_uses(film, entity, *, run_dir=None):
    """Creation-time story context; never reclassifies or replaces a frozen library."""
    if film is None:
        return []
    contract_path = Path(run_dir) / 'director_learning/node_contracts.json' if run_dir else None
    contracts = json.loads(contract_path.read_text()).get('node_contracts', {}) if contract_path and contract_path.is_file() else {}
    uses = []
    for shot in film.all_shots():
        members = shot.resolved_entities
        if members is None:
            members = shot.entities if shot.entities is not None else film.find_scene(shot.scene_id).entities
        if not any((member.id == entity.id for member in members)):
            continue
        use = {'shot_id': shot.id, 'beat': shot.beat, 'duration_s': shot.resolved_duration or shot.duration}
        if shot.cinematography:
            use['cinematography'] = dict(shot.cinematography)
        bindings = contracts.get(shot.id, {}).get('director_revision_bindings')
        if bindings:
            use['admitted_generation_handoff'] = bindings
        uses.append(use)
    return uses
from tools.stage_resources import resource_stage

@resource_stage('blender')
def ensure_entity_asset(entity, *, run_dir, ctx, model='gpt-6.1-sol', port=None, film=None, skill_text=None):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from models.runtime import whitebox_code_model
    model = whitebox_code_model(model)
    from tools.blender.planning import _call
    from tools.blender.execution import invoke
    from tools.registry import _compose_system
    from tools.blender.planning import phase_skill_text
    skill_text = phase_skill_text(str(skill_text or ''), phase='entity')
    source, fingerprint, work = asset_source(entity, run_dir, model, skill_text=skill_text)
    manifest_path = work / 'asset.json'
    existing = compatible_entity_asset(entity, run_dir=run_dir, model=model)
    if existing:
        if existing.get('fingerprint') != fingerprint:
            print(f'[entity-previs] reuse verified anatomy for {entity.id}; camera skill changes are independent', flush=True)
        from tools.blender.assets import ensure
        return ensure(existing)
    work.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(entity.id.encode()).hexdigest()[:16]
    root, collection = (f'VOL_entity_{key}', f'VOL_ENTITY_{key}')
    facts = {**source, 'root_object': root, 'collection': collection, 'known_uses': known_entity_uses(film, entity, run_dir=run_dir), 'handoff_scope': "Admitted node bindings retain their exact origins. Provide the coarse geometry/controls needed for THIS entity's actual role and whitebox tests; do not replace other entities, turn source-style labels into anatomy, or certify contact from metadata. Actual shot pixels still require independent review.", 'usage_scope_note': 'Creation-time context across all known uses. Choose reusable capabilities for these beats; unknown future uses remain unknown. Existing compatible/pinned libraries are preserved; missing capabilities require upstream migration, not shot-time body replacement.', 'coordinate_frame': 'meters; +Z up; facing -Y; feet/base at z=0; root at origin with unit scale', 'scale_note': 'Infer and explicitly record a plausible physical height from the references and description; it is an estimate, not an image measurement.'}
    program_path = work / 'asset_program.json'
    if program_path.is_file():
        program = validate_asset_program(json.loads(program_path.read_text()), entity_id=entity.id, root_object=root, collection=collection)
    else:
        response, error = (None, None)
        for attempt in range(3):
            request = dict(facts)
            if error:
                request.update(contract_error=error, invalid_program=response)
            try:
                response = _call(ctx, system=_compose_system(PROMPT.read_text(), skill_text), facts=request, images=[r['path'] for r in source['references']], model=model, work_dir=work, stage='entity-whitebox-plan')
                program = validate_asset_program(response, entity_id=entity.id, root_object=root, collection=collection)
                break
            except (ValueError, SyntaxError) as exc:
                error = str(exc)
        else:
            raise ValueError(f'Entity {entity.id!r} whitebox program invalid: {error}')
        _state_io_write_json_atomic(program_path, program)
    # MCP execution may lack a selected_objects context member even though
    # selection is available through the active view layer.
    source_python = program['python']
    compatible_python = source_python.replace('bpy.context.selected_objects', '[obj for obj in bpy.context.view_layer.objects if obj.select_get()]')
    if compatible_python != source_python:
        _state_io_write_json_atomic(work / 'asset_program.before_selection_compat.json', program)
        program = validate_asset_program({**program, 'python': compatible_python}, entity_id=entity.id, root_object=root, collection=collection)
        _state_io_write_json_atomic(program_path, program)
    spec = {**program['asset'], 'fingerprint': fingerprint}
    checkpoint = work / 'entity_checkpoint.blend'
    history = []

    def run_local(op, **kwargs):
        from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
        request = {'op': op, 'checkpoint': str(checkpoint), 'context': facts, **kwargs}
        result = invoke(request, port=port)
        history.append({'request': request, 'response': result})
        _state_io_write_json_atomic(work / 'entity_interaction.json', history)
        if result.get('error'):
            raise RuntimeError(f"Entity {entity.id!r} local {op} failed: {result['error']}")
        return result
    run_local('load', source=None)
    from tools.blender.validation import PATCH_CONTRACT
    from tools.blender.validation import patch_facts
    from tools.blender.validation import merge_program
    execution_error = None
    for attempt in range(4):
        if execution_error is not None:
            base = {'scene_python': program['python']}
            repair = _call(ctx, system='Repair only the failing Entity source with local line-range edits. Execution was rolled back; the host reruns the complete merged source. Do not change geometry scope, asset metadata or add queries. ' + PATCH_CONTRACT, facts={**patch_facts(base), 'error': execution_error, 'context': facts}, images=[], model=model, work_dir=work, stage='entity-whitebox-code-repair')
            _state_io_write_json_atomic(work / f'entity_code_patch_{attempt}.json', repair)
            try:
                if repair.get('metadata_updates') or any((edit.get('field') != 'scene_python' for edit in repair.get('code_edits', []))):
                    raise ValueError('Entity execution repair may patch only its source')
                corrected = merge_program(base, repair)['scene_python']
                candidate = validate_asset_program({**program, 'python': corrected}, entity_id=entity.id, root_object=root, collection=collection)
            except (ValueError, SyntaxError) as exc:
                execution_error = f'{type(exc).__name__}: {exc}'
                continue
            if attempt == 1:
                _state_io_write_json_atomic(work / 'asset_program.before_execution_repair.json', program)
            program = candidate
            _state_io_write_json_atomic(program_path, program)
        if 'bpy.context.selected_objects' in program['python']:
            compatible = program['python'].replace('bpy.context.selected_objects', '[obj for obj in bpy.context.view_layer.objects if obj.select_get()]')
            program = validate_asset_program({**program, 'python': compatible}, entity_id=entity.id, root_object=root, collection=collection)
            _state_io_write_json_atomic(program_path, program)
        try:
            run_local('execute', python=program['python'])
            break
        except RuntimeError as exc:
            execution_error = str(exc)
            if attempt == 3:
                raise
    else:
        raise RuntimeError(f'Entity {entity.id!r} execution repair exhausted: {execution_error}')
    run_local('normalize_entity', asset=spec)
    for view in ('front', 'three_quarter'):
        run_local('preview_entity', asset=spec, path=str(work / f'entity_preview_{view}.png'), view=view)
    blend = work / 'entity.blend'
    result = run_local('save_entity', asset=spec, path=str(blend))
    if result.get('error'):
        raise RuntimeError(f"Entity {entity.id!r} whitebox export failed: {result['error']}")
    manifest = {**spec, **result['asset'], 'source': source, 'blend_path': str(blend), 'blend_sha256': _hash(blend), 'manifest_path': str(manifest_path), 'validation': 'local structural/metric checks only; no model visual acceptance', 'previews': [str(work / f'entity_preview_{view}.png') for view in ('front', 'three_quarter')]}
    _state_io_write_json_atomic(manifest_path, manifest)
    if not read_asset(manifest_path, fingerprint=fingerprint):
        raise RuntimeError(f'Entity {entity.id!r} whitebox outputs are incomplete')
    from tools.blender.assets import ensure
    return ensure(manifest)

def assets_for_shot(inputs, ctx):
    """Also supports callers resuming directly at previs-plan, outside the workflow."""
    film = inputs['film']
    shot = next((s for s in film.all_shots() if s.id == inputs['node_id']))
    scene = film.find_scene(shot.scene_id)
    entities = shot.resolved_entities if shot.resolved_entities is not None else shot.entities or scene.entities
    state = getattr(ctx, 'film_state', None)
    run_dir = Path(state.run_dir) if state else Path(inputs['work_dir']).parent
    model = inputs.get('entity_previs_model') or inputs.get('blender_llm_model') or 'gpt-6.1-sol'
    assets = {}
    for entity in entities or []:
        if is_voice_only_entity(entity):
            continue
        asset = compatible_entity_asset(entity, run_dir=run_dir, model=model)
        if asset is None:
            raise ValueError('Missing Entity whitebox dependency: ' + entity.id + '; run its declared asset task before shot planning')
        assets[entity.id] = asset
        if state and hasattr(state, 'register'):
            state.register(entity.id, 'whitebox_asset', Path(asset['blend_path']))
            state.register(entity.id, 'whitebox_manifest', Path(asset['manifest_path']))
    for entity in scene.entities or []:
        if entity.id in assets or is_voice_only_entity(entity):
            continue
        asset = compatible_entity_asset(entity, run_dir=run_dir, model=model)
        if asset is not None:
            assets[entity.id] = asset
    return assets
_scene_previs_PROMPT = ROOT / 'skills/prompts/tools/scene_previs.txt'
COORDINATES = '+X right, +Y into set, +Z up; meters; unit object scale'

def _read(path):
    try:
        value = json.loads(Path(path).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}

def physical_scene(film, scene):
    seen = set()
    while (scene.depends_on or scene.follow_from) and scene.id not in seen:
        seen.add(scene.id)
        parent = film.find_scene(scene.depends_on[0] if scene.depends_on else scene.follow_from)
        if parent is None:
            break
        scene = parent
    return scene

def scene_directory(film, scene, run_dir, reference=None):
    """One path rule for asset tasks, shot planning and continuity memories."""
    from tools.blender.validation import _safe_id
    root = Path(run_dir) / 'previs_scenes'
    physical = physical_scene(film, scene)
    directory = root / _safe_id(physical.id)
    if physical.id != scene.id and physical.anchor_image:
        reference = physical.anchor_image
    if reference and Path(reference).is_file():
        digest = _hash(reference)
        matching = sorted((p.parent for p in root.glob('*/scene_memory.json') if _read(p).get('location_reference_sha256') == digest))
        directory = next(iter(matching), directory)
    return directory

def _reference(scene, reference=None):
    path = Path(reference or scene.anchor_image or '')
    if not path.is_file() or not path.stat().st_size:
        raise ValueError(f'Scene {scene.id!r} needs a ready reference before whitebox construction')
    return path.resolve()

def _source(film, scene, reference):
    root = physical_scene(film, scene)
    reference = _reference(root, root.anchor_image or reference)
    return ({'version': 1, 'physical_scene_id': root.id, 'setting': root.setting, 'reference_sha256': _hash(reference)}, reference)

def read_scene_asset(path):
    data = _read(path)
    try:
        if not data.get('objects') or _hash(data['blend_path']) != data['blend_sha256']:
            return None
        supporting = data['support_sha256']
        if set(supporting) != {'scene_objects.json', 'scene_base.json', 'scene_understanding.json'}:
            return None
        for name, digest in supporting.items():
            if _hash(Path(path).parent / name) != digest:
                return None
        return data
    except (OSError, KeyError, TypeError):
        return None

def compatible_scene_asset(film, scene, *, run_dir, reference=None):
    try:
        reference = _reference(scene, reference)
        source, canonical = _source(film, scene, reference)
        directory = scene_directory(film, scene, run_dir, canonical)
        asset = read_scene_asset(directory / 'scene_asset.json')
        if asset and (asset['source'] == source or asset['source'].get('reference_sha256') == source['reference_sha256']):
            return asset
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None

def refresh_scene_asset(directory):
    """A reviewed base repair changes bytes, not its reference/coordinate identity."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    directory = Path(directory)
    path = directory / 'scene_asset.json'
    asset = _read(path)
    if not asset:
        return
    asset.update(blend_sha256=_hash(directory / 'scene_base.blend'), objects=_read(directory / 'scene_objects.json')['objects'], support_sha256={name: _hash(directory / name) for name in ('scene_objects.json', 'scene_base.json', 'scene_understanding.json')})
    _state_io_write_json_atomic(path, asset)

def _record_asset(directory, source, reference, *, provenance, model=None):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    base = directory / 'scene_base.blend'
    asset = {'version': 1, 'source': source, 'provenance': provenance, 'model': model, 'blend_path': str(base), 'blend_sha256': _hash(base), 'manifest_path': str(directory / 'scene_asset.json'), 'objects': _read(directory / 'scene_objects.json')['objects'], 'coordinate_frame': COORDINATES, 'validation': 'structural only; camera, staging and motion reviewed per shot', 'support_sha256': {name: _hash(directory / name) for name in ('scene_objects.json', 'scene_base.json', 'scene_understanding.json')}}
    _state_io_write_json_atomic(directory / 'scene_asset.json', asset)
    _state_io_write_json_atomic(directory / 'scene_memory.json', {'version': 1, 'physical_scene_id': directory.name, 'location_reference': str(reference), 'location_reference_sha256': _hash(reference), 'scene_understanding': str(directory / 'scene_understanding.json'), 'scene_geometry': str(directory / 'scene_base.json'), 'base_blend': str(base), 'coordinate_frame': COORDINATES})
    return asset

def _validate_program(value):
    from tools.blender.execution import validate_code
    if not isinstance(value, dict) or not str(value.get('python') or '').strip():
        raise ValueError('Scene asset needs complete Blender Python')
    validate_code(value['python'])
    read = value.get('scene_read') or {}
    for name in ('camera_grammar', 'layout', 'openings_and_depth', 'lighting'):
        if not isinstance(read.get(name), str) or not read[name].strip():
            raise ValueError(f'scene_read.{name} is required')
    if not isinstance(read.get('landmarks'), list) or not read['landmarks']:
        raise ValueError('Scene asset needs landmarks bound to actual object names')
    layers = read.get('depth_layers') or {}
    if any((not isinstance(layers.get(key), str) or not layers[key].strip() for key in ('foreground', 'midground', 'background'))):
        raise ValueError('Scene asset needs foreground, midground and background evidence')
    return value

def _validate_observation(program, observation):
    objects = observation.get('objects') or []
    if not any((obj.get('type') == 'MESH' for obj in objects)):
        raise ValueError('Scene asset contains no usable environment geometry')
    if any((obj.get('entity_id') or obj.get('type') in ('ARMATURE', 'CAMERA') or obj.get('animation') for obj in objects)) or observation.get('markers'):
        raise ValueError('Scene base must exclude actors, rigs, shot cameras and animation')
    names = {obj['name'] for obj in objects}
    if any((any((abs(value - 1) > 1e-05 for value in obj.get('scale', []))) for obj in objects)):
        raise ValueError('Scene asset object scales must remain unit scale')
    for landmark in program['scene_read']['landmarks']:
        bound = landmark.get('object_names') if isinstance(landmark, dict) else None
        if not isinstance(bound, list) or not bound or any((name not in names for name in bound)):
            raise ValueError('Scene landmark must bind to existing Blender objects')

@resource_stage('blender')
def ensure_scene_asset(film, scene, *, run_dir, ctx, reference=None, model='gpt-6.1-sol', port=None, feedback=None, skill_text=None):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from models.runtime import whitebox_code_model
    model = whitebox_code_model(model)
    from tools.blender.planning import _call
    from tools.blender.interaction import _phase
    from tools.blender.execution import invoke
    from tools.registry import _compose_system
    reference = _reference(scene, reference)
    source, canonical = _source(film, scene, reference)
    directory = scene_directory(film, scene, run_dir, canonical)
    existing = compatible_scene_asset(film, scene, run_dir=run_dir, reference=reference)
    if existing:
        return existing
    directory.mkdir(parents=True, exist_ok=True)
    base = directory / 'scene_base.blend'
    manifest = directory / 'scene_asset.json'
    memory = _read(directory / 'scene_memory.json')
    if not manifest.exists() and base.is_file() and base.stat().st_size and (memory.get('location_reference_sha256') == source['reference_sha256'] and _read(directory / 'scene_objects.json').get('objects') and _read(directory / 'scene_base.json') and _read(directory / 'scene_understanding.json')):
        return _record_asset(directory, source, canonical, provenance='reused-legacy-base')
    if any((directory / 'states').glob('*.json')):
        raise ValueError('Shared scene asset is missing, changed or corrupt; restore its verified base before reuse')
    work = directory / 'asset_build'
    work.mkdir(exist_ok=True)
    checkpoint = work / 'scene_checkpoint.blend'
    facts = {**source, 'coordinate_frame': COORDINATES, 'scene_beats': [shot.beat for member in film.scenes if physical_scene(film, member).id == physical_scene(film, scene).id for shot in member.shots], 'shot_uses': [{'shot_id': shot.id, 'duration_s': shot.resolved_duration or shot.duration, 'cinematography': dict(shot.cinematography or {})} for member in film.scenes if physical_scene(film, member).id == physical_scene(film, scene).id for shot in member.shots], 'scope': 'Fixed coarse environment only. Beats identify necessary paths, openings and contact surfaces; do not stage actors or author shot cameras.'}
    from tools.blender.planning import phase_skill_text
    skill = phase_skill_text(str(skill_text or ''), phase='scene')
    if feedback:
        facts['review_feedback'] = feedback
    program_path = work / 'scene_asset_program.json'
    cached = _read(program_path)
    error = None
    for attempt in range(3):
        try:
            value = cached['program'] if attempt == 0 and cached.get('source') == source else _call(ctx, system=_compose_system(_scene_previs_PROMPT.read_text(), skill), facts={**facts, 'contract_error': error}, images=[str(canonical)], model=model, work_dir=work, stage='scene-whitebox-plan')
            program = _validate_program(value)
            _state_io_write_json_atomic(program_path, {'source': source, 'program': program})
            loaded = invoke({'op': 'load', 'checkpoint': str(checkpoint), 'source': None}, port=port)
            if loaded.get('error'):
                raise RuntimeError(loaded['error'])
            program['python'], _ = _phase(program={'characters': []}, phase='scene', initial=program['python'], checkpoint=checkpoint, work=work, ctx=ctx, model=model, port=port, context=facts, counts=[], feedback=error, skill_text=skill, reference_images=[canonical], reference_labels=['location reference'])
            observed = invoke({'op': 'inspect', 'checkpoint': str(checkpoint)}, port=port)
            if observed.get('error'):
                raise RuntimeError(observed['error'])
            _validate_observation(program, observed['observation'])
            break
        except (ValueError, SyntaxError) as exc:
            error = str(exc)
    else:
        raise ValueError(f'Scene {scene.id!r} whitebox invalid: {error}')
    staged = directory / 'scene_base.building.blend'
    result = invoke({'op': 'save_base', 'checkpoint': str(checkpoint), 'plan': {'characters': []}, 'path': str(staged)}, port=port)
    if result.get('error'):
        raise RuntimeError(result['error'])
    _validate_observation(program, result['observation'])
    staged.replace(base)
    _state_io_write_json_atomic(program_path, {'source': source, 'program': program})
    _state_io_write_json_atomic(directory / 'scene_objects.json', result['observation'])
    _state_io_write_json_atomic(directory / 'scene_base.json', {'execution_mode': 'python', 'objects': result['observation']['objects']})
    _state_io_write_json_atomic(directory / 'scene_understanding.json', program['scene_read'])
    _state_io_write_json_atomic(directory / 'scene_base.owner.json', {'scene_id': scene.id, 'stage': 'reference-ready'})
    return _record_asset(directory, source, canonical, provenance='reference-ready-build', model=model)
import os
import subprocess

def companion_path(asset):
    return Path(asset['blend_path']).parent / ('interaction_geometry_' + asset['blend_sha256'][:16] + '.json')

def attach(asset):
    path = companion_path(asset)
    if not path.is_file():
        return asset
    data = json.loads(path.read_text())
    if data.get('blend_sha256') != asset['blend_sha256'] or not data.get('objects'):
        raise RuntimeError('Invalid measured entity companion; re-extract unchanged geometry, never regenerate the asset')
    return {**asset, 'interaction_geometry': data, 'interaction_geometry_proof': {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}}

def ensure(asset):
    from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
    if os.environ.get('VOL_ENTITY_INTERACTION_GEOMETRY') != '1' or not (asset.get('articulated') or asset.get('source', {}).get('task_geometry_requirements')):
        return asset
    path = companion_path(asset)
    blend = Path(asset['blend_path'])
    if hashlib.sha256(blend.read_bytes()).hexdigest() != asset['blend_sha256']:
        raise RuntimeError('Entity library changed before read-only geometry query')
    if not path.is_file():
        helper = _paths_PROJECT_ROOT / 'tools/export_entity_interaction_geometry.py'
        subprocess.run([os.environ.get('VOL_BLENDER_EXECUTABLE', '/Applications/Blender.app/Contents/MacOS/Blender'), '-b', str(blend), '--python', str(helper), '--', str(path)], capture_output=True, check=True)
        if hashlib.sha256(blend.read_bytes()).hexdigest() != asset['blend_sha256']:
            raise RuntimeError('Read-only geometry query changed the entity library')
    return attach(asset)



import shutil

def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def adopt_identity_inputs(root, film, manifest_path=None):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    manifest_path = manifest_path or os.environ.get('VOL_IDENTITY_INPUT_MANIFEST')
    if not manifest_path:
        return
    root = Path(root).resolve()
    path = Path(manifest_path).resolve()
    manifest = json.loads(path.read_text())
    if manifest.get('version') != 1 or manifest.get('role') != 'identity_only':
        raise ValueError('Explicit identity-only input manifest required')
    index_path = root / 'artifacts_index.json'
    index = json.loads(index_path.read_text()) if index_path.exists() else {}
    adopted = {}
    for entity_id, entry in manifest['entities'].items():
        entity = film.find_entity(entity_id)
        if entity is None or not entity.states or set(entity.states) != set(entry['states']):
            raise ValueError('New native program must declare the exact requested identity states: ' + entity_id)
        adopted[entity_id] = {}
        for state, row in entry['states'].items():
            if any((c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in entity_id + state)):
                raise ValueError('Invalid identity asset key')
            source = Path(row['path']).resolve()
            if not source.is_file() or _sha(source) != row['sha256']:
                raise ValueError('Frozen identity image changed')
            target = root / 'entities' / f'{entity_id}_{state}{source.suffix.lower()}'
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and _sha(target) != row['sha256']:
                raise ValueError('Refuse to overwrite a different produced identity image')
            existing = index.get(entity_id, {}).get('state_image:' + state)
            if existing and Path(existing).resolve() != target:
                raise ValueError('Existing identity slot points to another image')
            if not target.exists():
                shutil.copy2(source, target)
            index.setdefault(entity_id, {})['state_image:' + state] = str(target)
            adopted[entity_id][state] = {'path': str(target), 'sha256': row['sha256'], 'source': str(source)}
    _state_io_write_json_atomic(index_path, index)
    _state_io_write_json_atomic(root / 'identity_inputs.json', {'version': 1, 'role': 'identity_only', 'manifest_path': str(path), 'manifest_sha256': _sha(path), 'entities': adopted, 'reused_whitebox': False, 'reused_location': False, 'reused_shot_or_prompt': False, 'photography_authority': 'Current director guide; identity-sheet light/camera does not govern film photography.'})

def identity_inputs_ready(root, node_id):
    root = Path(root)
    record = root / 'identity_inputs.json'
    if not record.is_file():
        return False
    data = json.loads(record.read_text())
    entry = data.get('entities', {}).get(node_id)
    if not entry:
        return False
    index = json.loads((root / 'artifacts_index.json').read_text())
    for state, row in entry.items():
        if index.get(node_id, {}).get('state_image:' + state) != row['path'] or not Path(row['path']).is_file() or _sha(row['path']) != row['sha256']:
            raise ValueError('Reused identity input/slot changed before production')
    return True
from io import BytesIO
import re
