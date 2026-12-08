"""Validation tool implementation."""
from __future__ import annotations
from pathlib import Path
import hashlib
import json
import re
import time
import math
import token_tracker as ct

def _digest(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
    return hashlib.sha256(raw).hexdigest()

def _generic_previs_review_contract(inputs: dict) -> str:
    from tools.registry import _tool_system_prompt as _host_tool_system_prompt
    from tools.blender.review import DURATION_REASONING_CONTRACT as _previs_cinema_DURATION_REASONING_CONTRACT
    from tools.blender.review import REVIEW_CONTRACT as _previs_cinema_REVIEW_CONTRACT
    from tools.blender.planning import phase_skill_text
    return _digest({'contract': _previs_cinema_REVIEW_CONTRACT, 'reasoning': _previs_cinema_DURATION_REASONING_CONTRACT, 'tool_prompt': _host_tool_system_prompt('previs-refine'), 'skills': phase_skill_text(inputs.get('skill_text'), phase='review')})

def _review_duration_reasoning(review, inputs, ctx, *, model, attempt_dir):
    from tools.blender.review import DURATION_REASONING_CONTRACT as _previs_cinema_DURATION_REASONING_CONTRACT
    from tools.blender.review import apply_duration_reasoning_review as _previs_cinema_apply_duration_reasoning_review
    from tools.blender.planning import phase_skill_text
    from vol.context import PREPRODUCTION_FEEDBACK_MARKER
    plan_path = Path(attempt_dir) / 'previs_plan.json'
    plan = json.loads(plan_path.read_text()) if plan_path.is_file() else {}
    controls = {}
    for entity_id, asset in plan.get('entity_assets', {}).items():
        controls[entity_id] = {key: asset.get(key) for key in ('articulated', 'rig_object', 'control_scope', 'scale_reason') if key in asset}
        controls[entity_id]['task_geometry_requirements'] = asset.get('source', {}).get('task_geometry_requirements')
        controls[entity_id]['registered_objects_and_bones'] = [{key: obj.get(key) for key in ('name', 'type', 'bones') if key in obj} for obj in asset.get('objects', []) if isinstance(obj, dict)]
    viewing_goal = inputs['user_input'].partition(f'\n{PREPRODUCTION_FEEDBACK_MARKER}\n')[0]
    payload = {'visual_review': review, 'current_viewing_goal': viewing_goal, 'explicit_source_scope_authorization': inputs.get('source_scope_authorization'), 'actual_source_control_capabilities': controls, 'scope': 'Logic audit only. Use the visual report as claimed evidence, not independently verified pixels.', 'world_clock': 'Continuous actor progress across camera cuts unless an ellipsis is explicitly authored; an earlier view sees the then-current position, not the future endpoint.'}
    observation_path = attempt_dir / 'blender_observation.json'
    if observation_path.is_file():
        measured = json.loads(observation_path.read_text()).get('camera_motion_facts') or []
        payload['measured_camera_transforms'] = [{'take': row['take'], 'samples': [{key: sample[key] for key in ('time_s', 'camera_world_position', 'camera_world_forward', 'horizontal_fov_deg') if key in sample} for sample in row.get('samples', [])]} for row in measured if row.get('samples')]
    system = _previs_cinema_DURATION_REASONING_CONTRACT + (phase_skill_text(inputs.get('skill_text'), phase='review') or '')
    system += '\nFINAL TEXT-AUDIT SCOPE: Use the supplied actual registered control capabilities/task requirements instead of assuming every actor has no hands. Existing coarse palm/thumb/finger-group controls do not authorize fine finger anatomy or full gait. Do not invent a visual finding or camera repair from a missing text-only default. Keep the original visual scores and factual blockers; this audit cannot approve pixels.'
    error = None
    for attempt in range(2):
        request = json.dumps(payload, ensure_ascii=False)
        if error:
            request += '\nReturn the complete concise required JSON. Previous interface error: ' + error
        before = ct.get_summary()
        started = time.monotonic()
        raw = ctx.llm(system, request, model=model, max_tokens=6000)
        _record_previs_usage(Path(inputs['work_dir']), stage='previs-duration-reasoning', model=model, started=started, before=before, status='returned')
        (attempt_dir / f'duration_reasoning_raw_{attempt + 1}.txt').write_text(raw)
        try:
            return _previs_cinema_apply_duration_reasoning_review(review, _json_response(raw), model=model)
        except (ValueError, TypeError, KeyError) as exc:
            error = str(exc)
    raise ValueError('Duration reasoning interface failed twice: ' + str(error))

def _record_previs_usage(work_dir: Path, *, stage: str, model: str, started: float, before: dict, status: str) -> None:
    """Record stage token deltas and elapsed time without monetary estimates."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    after = ct.get_summary()
    path = work_dir / 'previs_usage.json'
    data = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {'events': []}
    event = {'stage': stage, 'model': model, 'status': status, 'elapsed_sec': round(time.monotonic() - started, 3), 'api_calls': after['calls'] - before['calls'], 'input_tokens': after['prompt_tokens'] - before['prompt_tokens'], 'output_tokens': after['completion_tokens'] - before['completion_tokens']}
    for key in ('reported_prompt_tokens', 'reported_completion_tokens', 'estimated_prompt_tokens', 'estimated_completion_tokens', 'unknown_input_calls', 'unknown_output_calls'):
        event[key] = after.get(key, 0) - before.get(key, 0)
    data['events'].append(event)
    _state_io_write_json_atomic(path, data)

def _json_response(raw: str) -> dict:
    text = raw.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
        decoder = json.JSONDecoder()
        for match in re.finditer('(?m)^\\s*\\{', text):
            candidate = text[match.start():].lstrip()
            try:
                parsed, end = decoder.raw_decode(candidate)
            except json.JSONDecodeError:
                continue
            if not candidate[end:].strip():
                data = parsed
                break
        if data is None:
            fenced = re.findall('```(?:json)?\\s*(\\{[\\s\\S]*?\\})\\s*```', text, flags=re.IGNORECASE)
            for candidate in reversed(fenced):
                try:
                    data = json.loads(candidate)
                    break
                except json.JSONDecodeError:
                    continue
        if data is None:
            raise
    if not isinstance(data, dict):
        raise ValueError('previs-plan must return a JSON object')
    return data
_PREVIS_PATCH_PATH = re.compile('^/(?:scene/(?:objects(?:/\\d+(?:/(?:location|size|color|visible|parent))?)?|key_light/(?:location|target|size|energy|color)|ambient_color|ambient_strength|practical_lights)|characters/\\d+/(?:start_xy|pose|role_cue|color|entity_id|contact_objects|height_offset|appearance_state_start|appearance_state_end)|shots/\\d+/(?:visible_actors|camera/(?:start|end|target_start|target_end|lens_mm|motion_start_s|motion_end_s)|moves/\\d+(?:/(?:end_xy|start_s|end_s))?|object_moves(?:/\\d+(?:/(?:end_location|start_s|end_s))?)?|object_rotations(?:/\\d+(?:/(?:end_rotation_deg|start_s|end_s))?)?|object_oscillations(?:/\\d+(?:/(?:object|axis|amplitude_deg|cycles|phase_deg|start_s|end_s))?)?|pose_moves(?:/\\d+(?:/(?:actor|end_pose|start_s|end_s))?)?|object_scale_moves(?:/\\d+(?:/(?:end_scale|start_s|end_s))?)?)|continuity/(?:mode|source_shot_id|carried_facts)|opening_set_changes|scene_read)$')

def _apply_previs_patch(current: dict, response: dict) -> dict:
    """Apply bounded review edits while preserving take count, order and timing."""
    changes = response.get('changes')
    if not isinstance(changes, list) or not 1 <= len(changes) <= 40:
        raise ValueError('previs revision must contain 1..40 changes')
    revised = json.loads(json.dumps(current))
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError('each previs change must be an object')
        path = str(change.get('path') or '')
        if change.get('op') == 'remove':
            if not re.fullmatch('/scene/objects/\\d+', path):
                raise ValueError(f'unsupported previs removal path: {path}')
            index = int(path.rsplit('/', 1)[1])
            try:
                revised['scene']['objects'].pop(index)
            except (KeyError, IndexError, TypeError) as exc:
                raise ValueError(f'invalid previs removal path: {path}') from exc
            continue
        if 'value' not in change:
            raise ValueError('each previs replacement needs path and value')
        if not _PREVIS_PATCH_PATH.fullmatch(path):
            raise ValueError(f'unsupported previs revision path: {path}')
        parent = revised
        segments = path.lstrip('/').split('/')
        try:
            for segment in segments[:-1]:
                parent = parent[int(segment)] if isinstance(parent, list) else parent[segment]
            key = segments[-1]
            if isinstance(parent, list):
                parent[int(key)] = change['value']
            elif key in parent or key in ('object_scale_moves', 'object_rotations', 'object_oscillations', 'pose_moves', 'start_s', 'end_s', 'motion_start_s', 'motion_end_s'):
                parent[key] = change['value']
            else:
                raise KeyError(key)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ValueError(f'invalid previs revision path: {path}') from exc
    old_objects = (current.get('scene') or {}).get('objects') or []
    new_objects = (revised.get('scene') or {}).get('objects') or []
    existing = {obj.get('name') for obj in new_objects}
    renamed = {before['name']: after['name'] for before, after in zip(old_objects, new_objects) if before.get('name') != after.get('name') and before.get('name') not in existing}
    for landmark in (revised.get('scene_read') or {}).get('landmarks', []):
        landmark['object_names'] = [renamed.get(name, name) for name in landmark.get('object_names', [])]
    return revised

def _merge_previs_patches(previous: dict, correction: dict) -> dict:
    """Keep earlier valid revision changes when a repair changes one field."""
    merged = {str(change['path']): change for change in previous.get('changes', []) if _PREVIS_PATCH_PATH.fullmatch(str(change.get('path') or ''))}
    merged.update({str(change['path']): change for change in correction.get('changes', []) if _PREVIS_PATCH_PATH.fullmatch(str(change.get('path') or ''))})
    return {'changes': list(merged.values())}

def _point(value, count: int, name: str) -> list[float]:
    if not isinstance(value, list) or len(value) != count:
        raise ValueError(f'{name} must contain {count} numbers')
    result = [float(v) for v in value]
    if any((abs(v) > 50 for v in result)):
        raise ValueError(f'{name} is outside the whitebox coordinate range')
    return result

def _angles(value, name: str) -> list[float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f'{name} must contain three degree angles')
    result = [float(v) for v in value]
    if any((not math.isfinite(v) or abs(v) > 360 for v in result)):
        raise ValueError(f'{name} angles must be within -360..360 degrees')
    return result

def _color(value: str) -> str:
    if not re.fullmatch('#[0-9a-fA-F]{6}', str(value)):
        raise ValueError(f'invalid color: {value!r}')
    return value

def _safe_id(value: str) -> str:
    if not re.fullmatch('[\\w-]{1,60}', str(value), re.UNICODE):
        raise ValueError(f'invalid whitebox id: {value!r}')
    return str(value)

def _previs_duration(value: object, *, max_seconds: int=15) -> int:
    """Keep paid request limits by default; local previews can use longer timelines."""
    seconds = float(value)
    if isinstance(value, bool) or not 4 <= seconds <= max_seconds or (not seconds.is_integer()):
        raise ValueError(f'whitebox clip duration must be an integer from 4 to {max_seconds} seconds')
    return int(seconds)

def _shot_frame_counts(shots: list[dict], *, duration: int, fps: int=12) -> list[int]:
    """Allocate whole frames while preserving the exact requested clip length."""
    raw = [float(shot['duration_s']) * fps for shot in shots]
    counts = [math.floor(value) for value in raw]
    remainder = duration * fps - sum(counts)
    if not 0 <= remainder <= len(shots):
        raise ValueError('shot durations cannot be fitted to the target frame count')
    order = sorted(range(len(shots)), key=lambda i: (raw[i] - counts[i], -i), reverse=True)
    for index in order[:remainder]:
        counts[index] += 1
    return counts

def _segment_crosses_box(start, end, center, half_size) -> bool:
    """Whether a swept point intersects an axis-aligned box (2D or 3D)."""
    low, high = (0.0, 1.0)
    for a, b, c, half in zip(start, end, center, half_size):
        delta = b - a
        if abs(delta) < 1e-09:
            if abs(a - c) <= half:
                continue
            return False
        enter, leave = sorted(((c - half - a) / delta, (c + half - a) / delta))
        low, high = (max(low, enter), min(high, leave))
        if low > high:
            return False
    return True

def _actor_crosses_object(start, end, obj: dict, height_offset: float=0.0) -> bool:
    z, height = (float(obj['location'][2]), float(obj['size'][2]))
    if z + height / 2 <= height_offset + 0.08 or z - height / 2 >= height_offset + 1.8:
        return False
    cx, cy = map(float, obj['location'][:2])
    sx, sy = map(float, obj['size'][:2])
    if obj['shape'] == 'box':
        return _segment_crosses_box(start, end, (cx, cy), (sx / 2 + 0.425, sy / 2 + 0.35))
    dx, dy = (end[0] - start[0], end[1] - start[1])
    fraction = max(0.0, min(1.0, ((cx - start[0]) * dx + (cy - start[1]) * dy) / (dx * dx + dy * dy or 1.0)))
    radius = max(sx, sy) / 2 + 0.425
    return (start[0] + fraction * dx - cx) ** 2 + (start[1] + fraction * dy - cy) ** 2 <= radius ** 2

def _check_blocking(plan: dict) -> None:
    """Reject solid intersections before spending time on Blender rendering."""
    errors = []
    objects = {obj['name']: dict(obj) for obj in plan['scene']['objects']}
    for change in plan.get('opening_set_changes') or []:
        obj = objects[change['object']]
        if 'location' in change:
            obj['location'] = change['location']
        if 'scale' in change:
            obj['size'] = [float(size) * float(scale) for size, scale in zip(obj['size'], change['scale'])]
        if 'visible' in change:
            obj['visible'] = change['visible']
    positions = {actor['id']: tuple(map(float, actor['start_xy'])) for actor in plan['characters']}
    actor_heights = {actor['id']: float(actor.get('height_offset', 0)) for actor in plan['characters']}
    intended_contacts = {actor['id']: set(actor.get('contact_objects') or []) for actor in plan['characters']}

    def is_contact(aid: str, obj: dict) -> bool:
        name = obj['name']
        while name is not None:
            if name in intended_contacts[aid]:
                return True
            name = objects[name].get('parent')
        return False
    for shot in plan['shots']:
        sid = shot['id']
        endings = dict(positions)
        for move in shot.get('moves', []):
            endings[move['actor']] = tuple(map(float, move['end_xy']))
        active = [obj for obj in objects.values() if obj.get('visible', True)]
        for aid, start in positions.items():
            end = endings[aid]
            for obj in active:
                if is_contact(aid, obj):
                    continue
                if _actor_crosses_object(start, end, obj, actor_heights[aid]):
                    errors.append(f"{sid} actor {aid} intersects {obj['name']} along its straight path {start} to {end}; obstacle center={obj['location']} size={obj['size']}")
        ids = list(positions)
        for i, aid in enumerate(ids):
            for bid in ids[i + 1:]:
                relative_start = tuple((a - b for a, b in zip(positions[aid], positions[bid])))
                relative_end = tuple((a - b for a, b in zip(endings[aid], endings[bid])))
                if _segment_crosses_box(relative_start, relative_end, (0.0, 0.0), (0.7, 0.55)):
                    errors.append(f'{sid} actors {aid} and {bid} intersect')
        camera = shot['camera']
        for obj in active:
            if _segment_crosses_box(camera['start'], camera['end'], obj['location'], [float(v) / 2 + 0.1 for v in obj['size']]):
                errors.append(f"{sid} camera path intersects {obj['name']}")
        positions = endings
        for move in shot.get('object_moves', []):
            objects[move['object']]['location'] = move['end_location']
        for move in shot.get('object_scale_moves', []):
            obj = objects[move['object']]
            base = next((item for item in plan['scene']['objects'] if item['name'] == move['object']))
            obj['size'] = [float(size) * float(scale) for size, scale in zip(base['size'], move['end_scale'])]
            for aid, end in positions.items():
                if is_contact(aid, obj):
                    continue
                if _actor_crosses_object(end, end, obj, actor_heights[aid]):
                    errors.append(f"{sid} actor {aid} intersects scaled {obj['name']} at take end")
    if errors:
        detail = '; '.join(errors[:16])
        if len(errors) > 16:
            detail += f'; and {len(errors) - 16} more'
        raise ValueError('whitebox collisions: ' + detail + '; revise blocking in clear aisles')

def _check_camera_coverage(plan: dict, prompt: str) -> None:
    """Require the whitebox cut structure to be declared in the prompt."""
    lower = prompt.lower()
    one_take = any((term in lower for term in ('连续长镜', '一镜到底', '无硬切', 'single continuous take', 'one continuous take', 'unbroken take', 'no hard cuts')))
    shots = plan['shots']
    if one_take and len(shots) != 1:
        raise ValueError('prompt specifies one continuous take; whitebox must have exactly one shot')
    timed_cuts = re.findall('(?im)^\\s*\\d+(?:\\.\\d+)?s\\s*[-–]\\s*\\d+(?:\\.\\d+)?s\\s*:\\s*[^\\n]*(?:切镜|硬切|切至|切到|换机位|match cut|hard cut|jump cut|cut to)', prompt)
    numbered_takes = re.findall('(?im)^\\s*\\d+(?:\\.\\d+)?s\\s*[-–]\\s*\\d+(?:\\.\\d+)?s\\s*:\\s*\\[\\s*镜头\\s*([1-9]\\d*)\\s*\\]', prompt)
    declared_takes = max(map(int, numbered_takes)) if numbered_takes else len(timed_cuts) + 1 if timed_cuts else None
    if declared_takes and len(shots) != declared_takes:
        raise ValueError(f'prompt declares {declared_takes} timed camera shot(s); whitebox must have {declared_takes} shots, got {len(shots)}')
    if len(shots) > 1 and (not re.search('硬切|切至|切到|换机位|match cut|hard cut|jump cut|cut to|\\bshot\\s*[2-9]\\b|镜头\\s*[2-9二三四五六七八九]', prompt, flags=re.IGNORECASE)):
        raise ValueError('whitebox has multiple shots but the prompt declares no camera cut')

def validate_previs_plan(plan: dict, *, duration: float, base_scene: dict | None, candidates: dict[str, dict], entity_ids: set[str] | None=None) -> dict:
    """Validate executable structure, leaving cinematic choices to the model."""
    duration = _previs_duration(duration)
    cont = plan['continuity']
    mode = cont['mode']
    if mode not in ('fresh', 'inherit', 'ellipsis'):
        raise ValueError(f'unknown continuity mode: {mode}')
    source = cont.get('source_shot_id')
    if mode == 'fresh' and source is not None or (mode != 'fresh' and source not in candidates):
        raise ValueError('continuity source must be absent for fresh and valid otherwise')
    if not isinstance(cont.get('carried_facts'), list):
        raise ValueError('carried_facts must be a list')
    scene = plan.get('scene')
    if base_scene is not None:
        if scene is not None and scene != base_scene:
            raise ValueError('existing base scene is immutable; scene must be null')
        plan['scene'] = base_scene
    else:
        if not isinstance(scene, dict):
            raise ValueError('first use of a scene requires scene geometry')
        objects = scene['objects']
        if not isinstance(objects, list) or not 1 <= len(objects) <= 40:
            raise ValueError('scene must have 1..40 broad geometry objects')
        object_ids = set()
        for obj in objects:
            name = _safe_id(obj['name'])
            if name in object_ids:
                raise ValueError(f'duplicate scene object: {name}')
            object_ids.add(name)
            if obj['shape'] not in ('box', 'cylinder', 'sphere'):
                raise ValueError(f"unsupported shape: {obj['shape']}")
            _point(obj['location'], 3, f'{name}.location')
            size = _point(obj['size'], 3, f'{name}.size')
            if any((v <= 0 for v in size)):
                raise ValueError(f'{name} has nonpositive size')
            _color(obj['color'])
        object_by_name = {obj['name']: obj for obj in objects}
        for obj in objects:
            parent = obj.get('parent')
            seen = {obj['name']}
            while parent is not None:
                if parent not in object_by_name or parent in seen:
                    raise ValueError(f"{obj['name']} has invalid or cyclic parent")
                seen.add(parent)
                parent = object_by_name[parent].get('parent')
        _color(scene['ambient_color'])
        if not 0 <= float(scene.get('ambient_strength', 0.3)) <= 1:
            raise ValueError('ambient_strength must be 0..1')
        light = scene['key_light']
        _point(light['location'], 3, 'key_light.location')
        _point(light.get('target', [0, 0, 1]), 3, 'key_light.target')
        _color(light['color'])
        if not 0 < float(light['energy']) <= 10000:
            raise ValueError('key light energy out of range')
        if not 0.1 <= float(light.get('size', 3)) <= 20:
            raise ValueError('key light size out of range')
        practical_lights = scene.get('practical_lights') or []
        if not isinstance(practical_lights, list) or len(practical_lights) > 4:
            raise ValueError('practical_lights must contain at most 4 lights')
        for index, practical in enumerate(practical_lights):
            _point(practical['location'], 3, f'practical_lights[{index}].location')
            _color(practical['color'])
            if not 0 < float(practical['energy']) <= 3000:
                raise ValueError('practical light energy out of range')
            if not 0.01 <= float(practical.get('radius', 0.25)) <= 3:
                raise ValueError('practical light radius out of range')
    object_ids = {obj['name'] for obj in plan['scene']['objects']}
    for change in plan.get('opening_set_changes') or []:
        if change['object'] not in object_ids:
            raise ValueError(f"unknown opening set object: {change['object']}")
        if 'location' in change:
            _point(change['location'], 3, 'opening_set_changes.location')
        if 'scale' in change:
            scale = _point(change['scale'], 3, 'opening_set_changes.scale')
            if any((not 0.01 <= value <= 30 for value in scale)):
                raise ValueError('opening set scale must be 0.01..30')
        if 'rotation_deg' in change:
            _angles(change['rotation_deg'], 'opening_set_changes.rotation_deg')
        if 'visible' in change and (not isinstance(change['visible'], bool)):
            raise ValueError('opening_set_changes.visible must be boolean')
    actors = plan['characters']
    shots = plan['shots']
    if not isinstance(actors, list) or len(actors) > 8:
        raise ValueError('whitebox allows 0..8 actors')
    if not isinstance(shots, list) or not 1 <= len(shots) <= 12:
        raise ValueError('whitebox needs 1..12 camera shots')
    actor_ids = set()
    bound_entities = set()
    entity_ids = entity_ids or set()
    for actor in actors:
        aid = _safe_id(actor['id'])
        if aid in actor_ids:
            raise ValueError(f'duplicate actor: {aid}')
        actor_ids.add(aid)
        entity_id = actor.get('entity_id', aid if aid in entity_ids else None)
        if entity_id is not None:
            if entity_id not in entity_ids:
                raise ValueError(f'{aid} binds unknown Film entity {entity_id}')
            if entity_id in bound_entities:
                raise ValueError(f'Film entity {entity_id} has multiple whitebox proxies')
            bound_entities.add(entity_id)
        actor['entity_id'] = entity_id
        if entity_id is not None:
            for field in ('appearance_state_start', 'appearance_state_end'):
                if not isinstance(actor.get(field), str) or not actor[field].strip():
                    raise ValueError(f"{aid}.{field} must identify the entity's visual state")
        _color(actor['color'])
        _point(actor['start_xy'], 2, f'{aid}.start_xy')
        if not 0 <= float(actor.get('height_offset', 0)) <= 4:
            raise ValueError(f'{aid}.height_offset must be 0..4 meters')
        contacts = actor.get('contact_objects') or []
        if not isinstance(contacts, list) or len(contacts) > 6 or any((not isinstance(name, str) or name not in object_ids for name in contacts)):
            raise ValueError(f'{aid}.contact_objects must name up to six scene objects')
        if actor.get('pose', 'standing') not in ('standing', 'seated', 'kneeling'):
            raise ValueError(f'{aid} pose must be standing, seated or kneeling')
        if actor.get('role_cue', 'none') not in ('none', 'hat', 'coat', 'bag', 'notebook'):
            raise ValueError(f'{aid} has unsupported role_cue')
    if mode == 'inherit':
        inherited = candidates[source].get('end_positions') or {}
        inherited_entities = candidates[source].get('entity_positions') or {}
        source_memory = candidates[source].get('shot_memory') or {}
        inherited_appearance = source_memory.get('entity_end_appearance') or {}
        inherited_poses = candidates[source].get('end_poses') or {}
        for actor in actors:
            prior = inherited_entities.get(actor['entity_id']) if actor['entity_id'] else inherited.get(actor['id'])
            if prior and max((abs(float(a) - float(b)) for a, b in zip(actor['start_xy'], prior))) > 0.3:
                raise ValueError(f"{actor['id']} does not inherit its prior end position; use ellipsis for a deliberate jump")
            prior_state = inherited_appearance.get(actor['entity_id'])
            if prior_state and actor.get('appearance_state_start') != prior_state:
                raise ValueError(f"{actor['id']} appearance state does not inherit {prior_state}; use ellipsis for a stated change")
            prior_pose = inherited_poses.get(actor['id'])
            if prior_pose and actor.get('pose', 'standing') != prior_pose:
                raise ValueError(f"{actor['id']} pose does not inherit {prior_pose}; use ellipsis for a deliberate pose change")
    total = 0.0
    shot_ids = set()
    for shot in shots:
        sid = _safe_id(shot['id'])
        if sid in shot_ids:
            raise ValueError(f'duplicate camera shot: {sid}')
        shot_ids.add(sid)
        seconds = float(shot['duration_s'])
        if seconds <= 0.25:
            raise ValueError(f'{sid} is too short to stage')

        def check_move_window(move: dict, label: str) -> None:
            start_s = float(move.get('start_s', 0))
            end_s = float(move.get('end_s', seconds))
            if not 0 <= start_s < end_s <= seconds:
                raise ValueError(f'{sid} {label} requires 0 <= start_s < end_s <= duration_s')
            if end_s - start_s < 1 / 12:
                raise ValueError(f'{sid} {label} lasts less than one rendered frame')
        total += seconds
        camera = shot['camera']
        check_move_window({'start_s': camera.get('motion_start_s', 0), 'end_s': camera.get('motion_end_s', seconds)}, 'camera move')
        for field in ('start', 'end', 'target_start', 'target_end'):
            _point(camera[field], 3, f'{sid}.camera.{field}')
        for field in ('start', 'end'):
            xyz = camera[field]
            for obj in plan['scene']['objects']:
                if obj['shape'] != 'box':
                    continue
                if all((abs(float(x) - float(c)) < float(size) / 2 for x, c, size in zip(xyz, obj['location'], obj['size']))):
                    raise ValueError(f"{sid} camera {field} is inside {obj['name']}")
        if not 18 <= float(camera['lens_mm']) <= 100:
            raise ValueError(f'{sid} lens outside 18..100mm')
        if not set(shot.get('visible_actors') or actor_ids).issubset(actor_ids):
            raise ValueError(f'{sid} names an unknown visible actor')
        moving_actors = set()
        for move in shot.get('moves', []):
            if move['actor'] not in actor_ids:
                raise ValueError(f'{sid} moves an unknown actor')
            if move['actor'] in moving_actors:
                raise ValueError(f"{sid} moves {move['actor']} more than once")
            moving_actors.add(move['actor'])
            _point(move['end_xy'], 2, f'{sid}.move.end_xy')
            check_move_window(move, 'actor move')
        posing_actors = set()
        for move in shot.get('pose_moves', []):
            if move['actor'] not in actor_ids or move['actor'] in posing_actors:
                raise ValueError(f'{sid} pose move needs one known actor')
            posing_actors.add(move['actor'])
            if move['end_pose'] not in ('standing', 'seated', 'kneeling'):
                raise ValueError(f'{sid} pose move has unsupported end_pose')
            check_move_window(move, 'pose move')
        moving_objects = set()
        for move in shot.get('object_moves', []):
            if move['object'] not in object_ids:
                raise ValueError(f'{sid} moves an unknown set object')
            if move['object'] in moving_objects:
                raise ValueError(f"{sid} translates {move['object']} more than once")
            moving_objects.add(move['object'])
            _point(move['end_location'], 3, f'{sid}.object_move.end_location')
            check_move_window(move, 'object move')
        rotating_objects = set()
        for move in shot.get('object_rotations', []):
            if move['object'] not in object_ids or move['object'] in rotating_objects:
                raise ValueError(f'{sid} rotation needs one known set object')
            rotating_objects.add(move['object'])
            _angles(move['end_rotation_deg'], f'{sid}.object_rotation.end_rotation_deg')
            check_move_window(move, 'object rotation')
        oscillating_objects = set()
        for move in shot.get('object_oscillations', []):
            name = move['object']
            if name not in object_ids or name in oscillating_objects:
                raise ValueError(f'{sid} oscillation needs one known set object')
            oscillating_objects.add(name)
            if name in rotating_objects:
                raise ValueError(f'{sid} cannot rotate and oscillate one object at once')
            if move['axis'] not in ('X', 'Y', 'Z'):
                raise ValueError(f'{sid} oscillation axis must be X, Y or Z')
            if not 0 < float(move['amplitude_deg']) <= 60:
                raise ValueError(f'{sid} oscillation amplitude must be 0..60 degrees')
            if not 0.5 <= float(move['cycles']) <= 20:
                raise ValueError(f'{sid} oscillation cycles must be 0.5..20')
            if not 0 <= float(move.get('phase_deg', 0)) <= 360:
                raise ValueError(f'{sid} oscillation phase must be 0..360 degrees')
            check_move_window(move, 'object oscillation')
        scaling_objects = set()
        for move in shot.get('object_scale_moves', []):
            if move['object'] not in object_ids:
                raise ValueError(f'{sid} scales an unknown set object')
            if move['object'] in scaling_objects:
                raise ValueError(f"{sid} scales {move['object']} more than once")
            scaling_objects.add(move['object'])
            scale = _point(move['end_scale'], 3, f'{sid}.object_scale_move.end_scale')
            if any((not 0.01 <= value <= 30 for value in scale)):
                raise ValueError(f'{sid} object scale must be 0.01..30')
            check_move_window(move, 'object scale move')
    if abs(total - duration) > 0.01:
        raise ValueError(f'whitebox duration {total:g}s != requested {duration:g}s')
    _shot_frame_counts(shots, duration=duration)
    _check_blocking(plan)
    return plan
import ast
import copy

def code_regions(code):
    """Index nested source definitions without executing the Blender program."""
    tree = ast.parse(code or 'pass')
    regions = []

    def walk(node, scope=()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope = (*scope, node.name)
            regions.append({'name': '.'.join(scope), 'kind': 'class' if isinstance(node, ast.ClassDef) else 'function', 'start_line': min([node.lineno] + [item.lineno for item in node.decorator_list]), 'end_line': node.end_lineno})
        for child in ast.iter_child_nodes(node):
            walk(child, scope)
    walk(tree)
    return sorted(regions, key=lambda region: (region['start_line'], -region['end_line']))

def digest(value):
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()

def source_view(code):
    return {'source': code, 'sha256': digest(code), 'line_count': len(code.splitlines()), 'regions': code_regions(code)}
PATCH_CONTRACT = '\nLOCAL PATCH RESPONSE CONTRACT (supersedes the initial complete-program schema):\nLocate each issue in the supplied exact source; return ONE JSON object:\n{"base_sha256":"copy patch_base_sha256", "code_edits":[\n {"field":"shot_python", "search":"unique exact existing source", "replace":"changed Python"}],\n "metadata_updates":{}}\nSearch strings must match the ORIGINAL supplied source once, including spacing\nand newlines. Use short unique context. Return only disjoint changes. To insert,\ninclude the unchanged anchor in the replacement; to delete, use replace="".\nAllowed code fields: scene_python, shot_python. Use the supplied function index\nto locate the region responsible for camera placement, lighting, actor staging\nor trajectory, and replace only its problematic original lines. No forced\nfile splitting or unrelated refactoring. Do not echo complete source or\nunchanged metadata. metadata_updates may contain only changed top-level\nscene_read, continuity, blender_source, characters, shots; each supplied value\nreplaces that metadata field. Update camera/actor metadata only when necessary.\nThe host splices unchanged prefix/suffix locally and validates the FULL merged\nprogram before committing. Do not create a Blender-only snippet that depends on\npartial failed execution: failed calls are rolled back; merged source is rerun.\nAvoid unrelated refactoring. Address all current review issues\nin one reply. A contract-error retry uses the same original source and hash.\n'

def merge_search_replace(code, edits):
    """Resolve all edit positions in the same exact source before applying any."""
    ranges = []
    for edit in edits:
        if set(edit) != {'field', 'search', 'replace'}:
            raise ValueError('SEARCH/REPLACE edits need exactly field, search and replace')
        search, replacement = (edit['search'], edit['replace'])
        if not isinstance(search, str) or not search or (not isinstance(replacement, str)):
            raise ValueError('SEARCH/REPLACE needs nonempty search and string replace')
        start = code.find(search)
        if start < 0 or code.find(search, start + 1) >= 0:
            raise ValueError('SEARCH text must match the original source exactly once')
        ranges.append((start, start + len(search), replacement))
    ranges.sort(key=lambda item: item[0])
    if any((right[0] < left[1] for left, right in zip(ranges, ranges[1:]))):
        raise ValueError('overlapping SEARCH/REPLACE edits')
    for start, end, replacement in reversed(ranges):
        code = code[:start] + replacement + code[end:]
    if len(code.encode()) > 256 * 1024:
        raise ValueError('merged Blender Python exceeds 256 KiB')
    ast.parse(code or 'pass')
    return code

def merge_code(code, edits):
    """Apply original-coordinate ranges; reject overlap and invalid merged Python."""
    if not isinstance(code, str) or not isinstance(edits, list):
        raise ValueError('code and edits must be a string and list')
    lines = code.splitlines(keepends=True)
    ranges = []
    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError('line edit must be an object')
        start, end, replacement = (edit.get(k) for k in ('start_line', 'end_line', 'replacement'))
        if type(start) is not int or type(end) is not int or (not 1 <= start <= len(lines) + 1) or (not start - 1 <= end <= len(lines)):
            raise ValueError('invalid original-source line range')
        if not isinstance(replacement, str) or not str(edit.get('reason') or '').strip():
            raise ValueError('line edit needs replacement string and issue reason')
        ranges.append((start - 1, end, replacement))
    ranges.sort(key=lambda item: (item[0], item[1]))
    for left, right in zip(ranges, ranges[1:]):
        if right[0] < left[1] or right[0] == left[0]:
            raise ValueError('overlapping or ambiguous line edits')
    for start, end, replacement in reversed(ranges):
        if replacement and end < len(lines) and (not replacement.endswith(('\n', '\r'))):
            replacement += '\n'
        if start == len(lines) and start and (not lines[-1].endswith(('\n', '\r'))) and replacement:
            replacement = '\n' + replacement
        lines[start:end] = [replacement] if replacement else []
    merged = ''.join(lines)
    if len(merged.encode()) > 256 * 1024:
        raise ValueError('merged Blender Python exceeds 256 KiB')
    ast.parse(merged or 'pass')
    return merged

def merge_program(program, patch, *, search_replace_only=False):
    if not isinstance(patch, dict) or patch.get('base_sha256') != digest(program):
        raise ValueError('patch base_sha256 does not match current program')
    if set(patch) - {'base_sha256', 'code_edits', 'metadata_updates'}:
        raise ValueError('revision must return a local patch, not a replacement program')
    edits, updates = (patch.get('code_edits', []), patch.get('metadata_updates', {}))
    if not isinstance(edits, list) or not isinstance(updates, dict):
        raise ValueError('invalid patch edits/metadata')
    if set(updates) - {'scene_read', 'continuity', 'blender_source', 'characters', 'shots'}:
        raise ValueError('patch cannot change host-owned metadata or code via metadata_updates')
    grouped = {'scene_python': [], 'shot_python': []}
    exact = []
    for edit in edits:
        if not isinstance(edit, dict) or edit.get('field') not in grouped:
            raise ValueError('patch code field must name one of the supplied code_sources')
        grouped[edit['field']].append(edit)
        exact.append(bool({'search', 'replace'} & edit.keys()))
    if search_replace_only and (not exact or not all(exact)) or (any(exact) and (not all(exact))):
        raise ValueError('Return only SEARCH/REPLACE edits based on the current source')
    merged = copy.deepcopy(program)
    merge = merge_search_replace if any(exact) else merge_code
    for field, ranges in grouped.items():
        if ranges:
            merged[field] = merge(program.get(field, ''), ranges)
    merged.update(copy.deepcopy(updates))
    return merged

def canonical_patch(program, proposal):
    """Translate explicit native field aliases without changing authored code."""
    if not isinstance(proposal, dict):
        raise ValueError('Native patch must be an object')
    if not {'patch_base_sha256', 'patches'} & set(proposal):
        return (proposal, {})
    if set(proposal) - {'base_sha256', 'patch_base_sha256', 'code_edits', 'patches', 'metadata_updates'}:
        raise ValueError('Unknown native patch fields')
    base = proposal.get('base_sha256', proposal.get('patch_base_sha256'))
    if base != digest(program) or any((proposal[k] != base for k in ('base_sha256', 'patch_base_sha256') if k in proposal)):
        raise ValueError('Native patch base does not match actual current program')
    if 'patches' in proposal and 'code_edits' in proposal:
        raise ValueError('Ambiguous patch arrays')
    updates = proposal.get('metadata_updates', {})
    if not isinstance(updates, dict):
        raise ValueError('Invalid native patch metadata')
    reason = updates.get('revision_note', '')
    edits = []
    for edit in proposal.get('code_edits', proposal.get('patches', [])):
        if set(edit) - {'field', 'target', 'start_line', 'end_line', 'replacement', 'reason'}:
            raise ValueError('Unknown native line-edit fields')
        field = edit.get('field', edit.get('target'))
        if 'field' in edit and 'target' in edit and (edit['field'] != edit['target']):
            raise ValueError('Conflicting native code field')
        edits.append({k: v for k, v in {**edit, 'field': field, 'reason': edit.get('reason') or reason}.items() if k != 'target'})
    metadata = {}
    withheld = {}
    paths = []
    for key, value in updates.items():
        if key in {'scene_read', 'continuity', 'blender_source', 'characters', 'shots'}:
            if key in metadata:
                raise ValueError('Conflicting metadata edits')
            metadata[key] = copy.deepcopy(value)
        elif key in {'revision_note', 'verification_status', 'measured_camera_motion'}:
            withheld[key] = copy.deepcopy(value)
        else:
            match = re.fullmatch('shots\\[(\\d+)\\]\\.([A-Za-z_][A-Za-z0-9_.]*)', key)
            if not match:
                raise ValueError('Unknown or host-owned native metadata path')
            if 'shots' in updates:
                raise ValueError('Overlapping whole-shot and path edits')
            metadata.setdefault('shots', copy.deepcopy(program['shots']))
            node = metadata['shots'][int(match[1])]
            parts = match[2].split('.')
            for part in parts[:-1]:
                node = node[part]
            if parts[-1] not in node:
                raise ValueError('Native metadata path does not exist')
            node[parts[-1]] = copy.deepcopy(value)
            paths.append(key)
    patch = {'base_sha256': base, 'code_edits': edits, 'metadata_updates': metadata}
    merge_program(program, patch)
    return (patch, {'policy': 'Only explicit native field aliases and existing metadata paths compiled; replacement Python unchanged. No visual verdict or measured result inferred.', 'native_proposal_sha256': digest(proposal), 'base_sha256': base, 'metadata_paths': paths, 'withheld_non_authoritative_annotations': withheld})

def patch_facts(program):
    sources = {'scene_python': source_view(program.get('scene_python', ''))}
    sources['shot_python'] = source_view(program.get('shot_python', ''))
    return {'code_sources': sources, 'patch_base_sha256': digest(program), 'current_program': {k: v for k, v in program.items() if k not in ('scene_python', 'shot_python', 'shot_modules')}}
SOURCE_CONTRACT = '\nSINGLE-BLOCK AUTHORING: return ordinary scene_python and shot_python strings.\nOrganize camera setup/movement, actor staging and root/posture animation into\nfocused named functions or clear code regions when useful. No mandatory function\nnames, fixed file layout, shot_modules, local imports or additional MCP calls.\nThe host supplies an AST function/line index for local revisions. Locate the\nfunction responsible for each issue and supply only its changed SEARCH/REPLACE text.\nCamera issues target camera code; trajectory/posture issues target actor motion;\nlighting/base fixes target scene_python only if base revision is authorized.\nKeep unchanged code intact; do not restructure a working script just to repair it.\nReuse existing Entity/Scene geometry. Resolution/fps/output/samples are host-owned.\nVOL merges the patch locally and submits the COMPLETE Python block to MCP in\none execution transaction; failed execution leaves no partial state to rely on.\n'

def save_source_index(work, program):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    _state_io_write_json_atomic(Path(work) / 'previs_source_index.json', {'source': 'previs_plan.json', 'line_number_origin': '1-based absolute within each complete Python block, not JSON storage lines', 'execution': 'complete merged Python block through MCP', 'fields': {field: {'line_count': len(program.get(field, '').splitlines()), 'regions': code_regions(program.get(field, ''))} for field in ('scene_python', 'shot_python')}})
from PIL import Image
from PIL import ImageDraw

def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def _board(rows, path, columns):
    sizes = []
    for source, label in rows:
        with Image.open(source) as original:
            sizes.append(original.size)
    width = max((x[0] for x in sizes))
    height = max((x[1] for x in sizes))
    caption = 26
    board = Image.new('RGBA', (width * columns, (height + caption) * ((len(rows) + columns - 1) // columns)), (240, 242, 239, 255))
    draw = ImageDraw.Draw(board)
    tiles = []
    for index, ((source, label), size) in enumerate(zip(rows, sizes)):
        x = index % columns * width
        y = index // columns * (height + caption)
        draw.text((x + 6, y + 5), f'{index + 1}: {label}', fill=(20, 30, 25, 255))
        with Image.open(source) as original:
            board.paste(original.convert('RGBA'), (x, y + caption))
        tiles.append({'path': str(source), 'sha256': _sha(source), 'label': label, 'rectangle': [x, y + caption, *size]})
    path.parent.mkdir(parents=True, exist_ok=True)
    board.save(path)
    with Image.open(path) as saved:
        for row in tiles:
            x, y, w, h = row['rectangle']
            with Image.open(row['path']) as original:
                if saved.crop((x, y, x + w, y + h)).convert('RGBA').tobytes() != original.convert('RGBA').tobytes():
                    raise RuntimeError('Author evidence board changed source pixels')
    return {'path': str(path), 'sha256': _sha(path), 'tiles': tiles, 'native_pixels_preserved': True}

def pack_local_revision_images(images, labels, work):
    if len(images) <= 8 or len(images) != len(labels):
        return (list(images), list(labels), None)
    whitebox = [(str(p), label) for p, label in zip(images, labels) if label.startswith('CURRENT SOURCE WHITEBOX TO REPAIR:')]
    if len(whitebox) < 3:
        return (list(images), list(labels), None)
    keep = []
    entities = []
    for path, label in zip(images, labels):
        if label.startswith('CURRENT SOURCE WHITEBOX TO REPAIR:'):
            continue
        if label == 'location plate' or label.startswith('author-only chronological source evidence'):
            keep.append((str(path), label))
        else:
            entities.append((str(path), label))
    signature = hashlib.sha256(json.dumps([(str(p), _sha(p), label) for p, label in zip(images, labels)], ensure_ascii=False).encode()).hexdigest()
    folder = Path(work) / 'author_pixel_boards' / signature[:20]
    packed = list(keep)
    boards = []
    for index in range(0, len(entities), 4):
        rows = entities[index:index + 4]
        if len(rows) == 1:
            packed.extend(rows)
            continue
        board = _board(rows, folder / f'entity_references_{index // 4 + 1}.png', 2)
        boards.append(board)
        packed.append((board['path'], 'AUTHOR CONTEXT ONLY: original entity reference pixels in labeled cells; not a generator layout'))
    board = _board(whitebox, folder / 'current_whitebox_all_frames.png', 4)
    boards.append(board)
    packed.append((board['path'], 'CURRENT SOURCE WHITEBOX TO REPAIR: all original sampled rasters, native size, chronological labeled cells'))
    last_match = re.search('take[_ ](\\d+)', whitebox[-1][1], re.I)
    last_id = last_match.group(1) if last_match else None
    endpoint_rows = [row for row in whitebox if last_id and re.search('take[_ ]' + re.escape(last_id) + '\\b', row[1], re.I)] or whitebox
    packed.extend([endpoint_rows[0], endpoint_rows[-1]])
    if len(packed) >= len(images):
        return (list(images), list(labels), None)
    receipt = {'scope': 'Local Blender code author only. Judge/video-generation inputs are unchanged. Every original image raster is retained either directly or losslessly in a board; no resize/interpolation. Final-video @image slots retain their original roster, not these author attachment indices.', 'original_images': [{'path': str(p), 'sha256': _sha(p), 'label': label} for p, label in zip(images, labels)], 'attachments': [{'path': p, 'label': label, 'sha256': _sha(p)} for p, label in packed], 'boards': boards, 'full_resolution_endpoint_labels': [r[1] for r in [endpoint_rows[0], endpoint_rows[-1]]], 'limits': 'Stored board pixels are exact; model-internal viewing resolution is not certified. Original independent PNGs and complete video stay retained and remain judge evidence.'}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'manifest.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    return ([p for p, label in packed], [label for p, label in packed], receipt)
import os
MAX_SHOT_REVISIONS = 3

def configured_limit(name, default):
    value = os.environ.get(name, str(default))
    try:
        limit = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{name} must be an integer from 0 to 100') from exc
    if not 0 <= limit <= 100:
        raise ValueError(f'{name} must be an integer from 0 to 100')
    return limit

def revision_limit():
    return configured_limit('VOL_WHITEBOX_MAX_REVISIONS', MAX_SHOT_REVISIONS)

def visual_candidate_limit():
    return configured_limit('VOL_WHITEBOX_MAX_VISUAL_CANDIDATES', 3)

def revision_state(work):
    path = Path(work) / 'shot_revision_budget.json'
    if not path.exists():
        return {'max_revisions': MAX_SHOT_REVISIONS, 'revisions': []}
    value = json.loads(path.read_text())
    if not isinstance(value.get('revisions'), list):
        raise ValueError('Invalid shot revision budget')
    return value

def remaining_revisions(work):
    return max(0, revision_limit() - len(revision_state(work)['revisions']))

def claim_revision(work, *, stage):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    state = revision_state(work)
    if not remaining_revisions(work):
        raise ValueError(f'Shot whitebox visual revision budget exhausted ({revision_limit()} modifications)')
    state['max_revisions'] = revision_limit()
    state['revisions'].append({'number': len(state['revisions']) + 1, 'stage': stage})
    _state_io_write_json_atomic(Path(work) / 'shot_revision_budget.json', state)
    return len(state['revisions'])

def cancel_unexecuted_revision(work, *, number, reason):
    """Release a reservation when replanning failed before producing a version."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    state = revision_state(work)
    if not state['revisions'] or state['revisions'][-1]['number'] != number:
        raise ValueError('Only the latest unexecuted revision reservation can be released')
    failed = state['revisions'].pop()
    state.setdefault('failed_reservations', []).append({**failed, 'reason': reason})
    _state_io_write_json_atomic(Path(work) / 'shot_revision_budget.json', state)
