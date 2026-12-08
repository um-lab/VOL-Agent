"""Continuity tool implementation."""
from __future__ import annotations
from pathlib import Path
import hashlib
import json
from tools.registry import ToolContext as _host_ToolContext

def _shot_context(inputs: dict, ctx: _host_ToolContext):
    film = inputs.get('film')
    shot_id = str(inputs.get('node_id') or '')
    shot = next((s for s in film.all_shots() if s.id == shot_id), None) if film else None
    if shot is None:
        raise ValueError('previs requires a Film shot node_id')
    scene = film.find_scene(shot.scene_id)
    if scene is None:
        raise ValueError(f'unknown scene {shot.scene_id}')
    state = getattr(ctx, 'film_state', None)
    run_dir = Path(state.run_dir) if state else Path(inputs['work_dir']).parent
    from tools.blender.assets import scene_directory
    scene_dir = scene_directory(film, scene, run_dir, inputs.get('reference_image') or scene.anchor_image)
    work_dir = Path(inputs['work_dir'])
    work_dir.mkdir(parents=True, exist_ok=True)
    scene_dir.mkdir(parents=True, exist_ok=True)
    return (shot, scene, scene_dir, work_dir)

def _candidate_states(film, shot, scene_dir: Path) -> dict[str, dict]:
    ordered = [s.id for s in film.all_shots()]
    earlier = set(ordered[:ordered.index(shot.id)])
    candidates = {}
    paths = list((scene_dir / 'states').glob('*.json'))
    index = ordered.index(shot.id)
    if index:
        predecessor = ordered[index - 1]
        for path in scene_dir.parent.glob(f'*/states/{predecessor}.json'):
            if path not in paths:
                paths.append(path)
    source_book = scene_dir.parents[2] / 'additional_previs_state_sources.json'
    if source_book.is_file():
        requested = json.loads(source_book.read_text()).get(shot.id, [])
        for source_id in requested:
            if source_id not in earlier:
                raise ValueError('Recovered state source must be an earlier film shot')
            for path in scene_dir.parent.glob(f'*/states/{source_id}.json'):
                if path not in paths:
                    paths.append(path)
    for path in paths:
        if path.stem in earlier:
            state = json.loads(path.read_text(encoding='utf-8'))
            state['origin_scene_id'] = path.parent.parent.name
            memory_path = path.parent.parent / 'shot_memories' / f'{path.stem}.json'
            if memory_path.is_file():
                state['shot_memory'] = json.loads(memory_path.read_text(encoding='utf-8'))
            blend = Path(state.get('state_blend') or '')
            state['state_blend_sha256'] = hashlib.sha256(blend.read_bytes()).hexdigest() if blend.is_file() else None
            candidates[path.stem] = state
            shot_blend = state.get('shot_blend') or state.get('shot_memory', {}).get('shot_blend')
            if shot_blend:
                state['shot_blend'] = shot_blend
                full = Path(shot_blend)
                state['shot_blend_sha256'] = hashlib.sha256(full.read_bytes()).hexdigest() if full.is_file() else None
    return candidates

def _validate_scene_read(plan: dict) -> dict:
    """Require an image-grounded set reading before the first base is committed."""
    read = plan.get('scene_read')
    if not isinstance(read, dict):
        raise ValueError('location plate requires scene_read before whitebox geometry')
    for key in ('camera_grammar', 'layout', 'openings_and_depth', 'lighting'):
        if not isinstance(read.get(key), str) or not read[key].strip():
            raise ValueError(f'scene_read.{key} must describe visible plate evidence')
    layers = read.get('depth_layers')
    if not isinstance(layers, dict) or any((not isinstance(layers.get(key), str) or not layers[key].strip() for key in ('foreground', 'midground', 'background'))):
        raise ValueError('scene_read.depth_layers needs foreground, midground and background')
    landmarks = read.get('landmarks')
    if not isinstance(landmarks, list) or not landmarks:
        raise ValueError('scene_read.landmarks must bind visible landmarks to geometry')
    object_names = {obj['name'] for obj in plan['scene']['objects']}
    for landmark in landmarks:
        if not isinstance(landmark, dict) or any((not isinstance(landmark.get(key), str) or not landmark[key].strip() for key in ('name', 'image_evidence', 'spatial_relation'))):
            raise ValueError('each scene_read landmark needs name, image_evidence and spatial_relation')
        proxies = landmark.get('object_names')
        if not isinstance(proxies, list) or not proxies or any((name not in object_names for name in proxies)):
            raise ValueError('scene_read landmark object_names must name existing whitebox objects')
    return read

def _write_scene_and_shot_memories(*, shot, scene_dir: Path, work_dir: Path, reference: Path | None, plan: dict, render_result: dict, video: Path, entity_reference_bindings: list | None=None) -> None:
    """Persist reusable set geometry separately from this clip's temporal state."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    scene_memory_path = scene_dir / 'scene_memory.json'
    if (scene_dir / 'scene_asset.json').is_file() and scene_memory_path.is_file():
        base_memory = json.loads(scene_memory_path.read_text())
        original = Path(base_memory.get('location_reference') or '')
        if original.is_file() and hashlib.sha256(original.read_bytes()).hexdigest() == base_memory.get('location_reference_sha256'):
            reference = original
    _state_io_write_json_atomic(scene_memory_path, {'version': 1, 'physical_scene_id': scene_dir.name, 'location_reference': str(reference) if reference else None, 'location_reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest() if reference else None, 'scene_understanding': str(scene_dir / 'scene_understanding.json'), 'scene_geometry': str(scene_dir / 'scene_base.json'), 'base_blend': str(scene_dir / 'scene_base.blend'), 'coordinate_frame': '+X right, +Y into set, +Z up; meters'})
    bindings = [{'proxy_id': actor['id'], 'entity_id': actor.get('entity_id'), 'role': actor.get('role'), 'opening_xy': actor['start_xy'], 'appearance_state_start': actor.get('appearance_state_start'), 'appearance_state_end': actor.get('appearance_state_end')} for actor in plan['characters']]
    entity_positions = {binding['entity_id']: render_result['end_positions'][binding['proxy_id']] for binding in bindings if binding['entity_id'] is not None and binding['proxy_id'] in render_result['end_positions']}
    entity_appearance = {binding['entity_id']: binding['appearance_state_end'] for binding in bindings if binding['entity_id'] is not None}
    shot_memory = {'version': 1, 'shot_id': shot.id, 'scene_memory': str(scene_memory_path), 'continuity': plan['continuity'], 'entity_bindings': bindings, 'entity_end_positions': entity_positions, 'entity_end_appearance': entity_appearance, 'entity_reference_bindings': entity_reference_bindings or [], 'entity_assets': {entity_id: {key: asset[key] for key in ('fingerprint', 'blend_path', 'manifest_path', 'root_object', 'height_m')} for entity_id, asset in (plan.get('entity_assets') or {}).items()}, 'opening_set_changes': plan.get('opening_set_changes') or [], 'takes': plan['shots'], 'end_positions': render_result['end_positions'], 'end_poses': render_result.get('end_poses') or {}, 'end_scales': render_result.get('end_scales') or {}, 'state_blend': render_result['state_blend_path'], 'shot_blend': render_result.get('blend_path') or str(work_dir / 'whitebox.blend'), 'blender_source': plan.get('blender_source'), 'execution_mode': plan.get('execution_mode', 'legacy'), 'object_manifest': render_result.get('object_manifest'), 'whitebox_video': str(video), 'final_video': None, 'final_last_frame': None, 'state_alignment': 'awaiting_final_video_review'}
    memory_path = scene_dir / 'shot_memories' / f'{shot.id}.json'
    _state_io_write_json_atomic(memory_path, shot_memory)
    _state_io_write_json_atomic(work_dir / 'shot_memory.json', shot_memory)

def mark_shot_memory_final(run_dir: Path, shot_id: str, *, final_video: str | None, final_last_frame: str | None) -> None:
    """Attach the selected deliverable without asserting pixel/state equivalence."""
    from tools.blender.validation import _safe_id as _local_safe_id
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    for memory_path in Path(run_dir).glob(f'previs_scenes/*/shot_memories/{_local_safe_id(shot_id)}.json'):
        memory = json.loads(memory_path.read_text(encoding='utf-8'))
        memory.update({'final_video': final_video, 'final_last_frame': final_last_frame, 'state_alignment': 'requires_visual_reconciliation'})
        _state_io_write_json_atomic(memory_path, memory)
        work_path = Path(run_dir) / 'shots' / f'{shot_id}_work' / 'shot_memory.json'
        if work_path.is_file():
            _state_io_write_json_atomic(work_path, memory)
import os
SKILL = 'whitebox'
POLICY = 'whitebox_sequence_policy.json'
VERSION = 'whitebox-film-rhythm-v2'

def rhythm_body(inputs, ctx=None):
    root = run_root(inputs, ctx)
    policy = root / POLICY if root else None
    if policy and policy.is_file():
        value = json.loads(policy.read_text())
        snapshot = value.get('craft_snapshot')
        if not isinstance(snapshot, dict):
            raise ValueError('Whitebox sequence policy lacks its frozen craft snapshot')
        path = Path(snapshot['path']).resolve()
        if not path.is_relative_to(root) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != snapshot['sha256']:
            raise ValueError('Frozen whitebox filmmaking craft changed')
        return path.read_text()
    return str(inputs.get('skill_text') or '')

def run_root(inputs, ctx=None):
    state = getattr(ctx, 'film_state', None)
    root = getattr(state, 'run_dir', None)
    if root:
        return Path(root).resolve()
    work = inputs.get('work_dir')
    if work:
        path = Path(work).resolve()
        if path.parent.name == 'shots':
            return path.parent.parent
    root = inputs.get('run_dir') or inputs.get('out_dir')
    if root:
        path = Path(root).resolve()
        return path.parent if path.name == 'render' else path
    return None

def enabled(inputs, ctx=None):
    root = run_root(inputs, ctx)
    policy = root / POLICY if root else None
    return bool(policy and policy.is_file()) or os.environ.get('VOL_WHITEBOX_SEQUENCE_GATE') == '1'

def mount(tool, inputs, ctx=None, *, record_dispatch=True):
    """Mount at actual dispatch, including direct calls outside Resolver plans."""
    applies = tool in {'previs-plan', 'previs-refine', 'previs-finalize-prompt', 'previs-finalize-take-prompts'}
    applies |= tool == 'vol-tool' and (enabled(inputs, ctx) or inputs.get('blender_previs') is True)
    applies |= tool == 'prompt-rewrite' and ((inputs.get('prompt_mode') or '') == 'whitebox' or (not inputs.get('prompt_mode') and inputs.get('requested_flow') == 'video-previs-flow') or (enabled(inputs, ctx) and 'cinematic-shot-breakdown' in (inputs.get('mounted_skills') or [])))
    if not applies or SKILL not in (inputs.get('mounted_skills') or []):
        return inputs
    body = rhythm_body(inputs, ctx)
    result = dict(inputs)
    text = inputs.get('skill_text') or ''
    result['skill_text'] = text if body in text else text + '\n\n' + body
    result['mounted_skills'] = list(inputs.get('mounted_skills') or [])
    result['whitebox_rhythm_skill_sha256'] = hashlib.sha256(body.encode()).hexdigest()
    root = run_root(inputs, ctx)
    if root and record_dispatch:
        path = root / 'whitebox_sequence' / 'skill_dispatch.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a') as file:
            file.write(json.dumps({'tool': tool, 'node_id': inputs.get('node_id'), 'skill': SKILL, 'body_sha256': result['whitebox_rhythm_skill_sha256'], 'scope': 'actual dispatch knowledge; not evidence of successful filmmaking'}) + '\n')
    return result

def reviewer_rhythm_text(inputs):
    """Used guide snapshots must not hide separately mounted craft knowledge."""
    if SKILL not in (inputs.get('mounted_skills') or []):
        return ''
    return '\n\n' + rhythm_body(inputs)
import math
import subprocess
DIMENSIONS = ('viewing_progression', 'economy_and_holds', 'camera_subject_dynamics', 'cut_continuity')
PAID_STAGES = {'previs-initial-first-frame', 'previs-real-first-frame', 'previs-finalize-prompt', 'previs-finalize-take-prompts', 'video-gen-from-previs', 'video-gen-takewise-from-previs', 'video-gen'}

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def prepare_policy(root, *, skill_text=None):
    """Opt in once on a new film; persist the guard across ordinary resumes."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.continuity import POLICY as _whitebox_rhythm_POLICY
    from tools.blender.continuity import SKILL as _whitebox_rhythm_SKILL
    from tools.blender.continuity import VERSION as _whitebox_rhythm_VERSION
    from tools.blender.continuity import rhythm_body as _whitebox_rhythm_rhythm_body
    root = Path(root).resolve()
    path = root / _whitebox_rhythm_POLICY
    if path.is_file():
        value = json.loads(path.read_text())
        if value.get('version') != _whitebox_rhythm_VERSION or value.get('required') is not True:
            raise ValueError('Invalid persisted whitebox sequence policy')
        _whitebox_rhythm_rhythm_body({'run_dir': str(root)})
        return True
    if os.environ.get('VOL_WHITEBOX_SEQUENCE_GATE') != '1':
        return False
    if (root / 'final.mp4').exists() or list((root / 'shots').glob('*.mp4')) or list(root.glob('shots/*_work/initial_first_frame/manifest.json')):
        raise ValueError('Whole-whitebox preflight must be enabled before finished-frame/video production; preserve existing films')
    if not isinstance(skill_text, str) or not skill_text.strip():
        raise ValueError('Whitebox sequence policy requires workflow-supplied craft instructions')
    snapshot = root / 'whitebox_sequence/used_craft/SKILL.md'
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_text(skill_text)
    _state_io_write_json_atomic(path, {'version': _whitebox_rhythm_VERSION, 'required': True, 'craft_snapshot': {'path': str(snapshot), 'sha256': sha(snapshot)}, 'purpose': 'visible whole-whitebox filmmaking only; final source-style remains independently unpassed', 'no_paid_production_before_approved': True, 'shared_shot_revision_budget': 3, 'automatic_extra_visual_budget': False})
    return True

def probe(path):
    value = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=duration,r_frame_rate,nb_frames,width,height', '-of', 'json', str(path)], text=True))['streams'][0]
    n, d = value['r_frame_rate'].split('/')
    value['fps'] = float(n) / float(d)
    value['duration'] = float(value['duration'])
    return value

def effective_story(film):
    """Bind the resolved text actually consumed on resume, not just program.py."""
    return {'global_script': film.global_script, 'global_style_description': getattr(film, 'global_style_description', ''), 'shots': [{'id': s.id, 'scene_id': s.scene_id, 'beat': s.beat, 'video_prompt': s.video_prompt, 'duration_s': s.resolved_duration, 'cinematography': getattr(s, 'cinematography', None), 'generation_lead_in_s': getattr(s, 'generation_lead_in_s', 0), 'inputs': [{'kind': type(e).__name__, 'target': getattr(getattr(e, 'target', None), 'id', getattr(e, 'target', None)), 'refs': [getattr(r, 'id', str(r)) for r in getattr(e, 'ref', [])]} for e in s.resolved_inputs or []]} for s in film.all_shots()]}

def collect(root, film):
    """Bind every actual selected cut/plan/video; intended cuts alone are insufficient."""
    from tools.blender.continuity import POLICY as _whitebox_rhythm_POLICY
    from tools.blender.continuity import VERSION as _whitebox_rhythm_VERSION
    root = Path(root).resolve()
    timeline, files, offset, rows, frames = ([], {}, 0.0, [], 0)
    for shot in film.all_shots():
        work = root / 'shots' / (shot.id + '_work')
        paths = [work / n for n in ('whitebox_cuts.mp4', 'previs_plan.json', 'cuts.json', 'previs_final_selection.json', 'whitebox.blend')]
        if not all((p.is_file() for p in paths)):
            raise ValueError('Missing selected whitebox evidence for ' + shot.id)
        files.update({str(p): sha(p) for p in paths})
        video, plan_file, cuts_file, selection_file, _ = paths
        plan, cuts, selection = [json.loads(p.read_text()) for p in (plan_file, cuts_file, selection_file)]
        if selection.get('status') not in {'accepted', 'best_effort'}:
            raise ValueError('Unreviewed whitebox source: ' + shot.id)
        meta = probe(video)
        duration, fps = (meta['duration'], meta['fps'])
        if fps != 24 or not str(meta.get('nb_frames', '')).isdigit():
            raise ValueError('Sequence timing requires original 24fps whitebox sources with known frame counts')
        frames += int(meta['nb_frames'])
        rows.append((shot, video))
        if abs(duration - shot.resolved_duration) > 1 / fps + 0.001:
            raise ValueError('Source duration differs from storyboard; do not retime: ' + shot.id)
        if len(cuts) != len(plan['shots']) or not cuts or cuts[0]['start_frame'] != 1:
            raise ValueError('Actual whitebox cut inventory does not match takes: ' + shot.id)
        previous_end = 0
        for take, cut in zip(plan['shots'], cuts):
            if cut['shot'] != take['id'] or cut['start_frame'] != previous_end + 1 or cut['end_frame'] < cut['start_frame']:
                raise ValueError('Non-contiguous actual whitebox cuts: ' + shot.id)
            start, end = ((cut['start_frame'] - 1) / fps, cut['end_frame'] / fps)
            if abs(end - start - take['duration_s']) > 1 / fps + 0.001:
                raise ValueError('Actual take duration differs from authored take')
            timeline.append({'id': shot.id + '/' + take['id'], 'shot_id': shot.id, 'interval_s': [offset + start, offset + end], 'declared_viewing_intent_to_verify': take.get('cinematography'), 'story': shot.beat, 'source_video_sha256': files[str(video)], 'selected_status_not_sequence_approval': selection['status']})
            previous_end = cut['end_frame']
        if abs(previous_end / fps - duration) > 1 / fps + 0.001:
            raise ValueError('Unaccounted frames in selected whitebox')
        offset += duration
    if not timeline:
        raise ValueError('Empty whitebox timeline')
    preview = root / 'whitebox_preview.mp4'
    if not preview.is_file():
        raise ValueError('Complete whitebox preview missing')
    preview_meta = probe(preview)
    if abs(preview_meta['duration'] - offset) > 0.06 or preview_meta['fps'] != 24 or int(preview_meta.get('nb_frames', -1)) != frames:
        raise ValueError('Complete whitebox preview missing or duration changed')
    from tools.blender.continuity import preview_contract
    receipt_path = preview.with_suffix('.source.json')
    receipt = json.loads(receipt_path.read_text()) if receipt_path.is_file() else {}
    if receipt.get('contract') != preview_contract(rows, preview_meta['width'], preview_meta['height']) or receipt.get('output_sha256') != sha(preview):
        raise ValueError('Complete preview is not bound to the current ordered whitebox sources; reassemble without stale concat reuse')
    for path in [preview, root / 'program.py', root / _whitebox_rhythm_POLICY, receipt_path, root / 'whitebox_sequence/used_craft/SKILL.md', root / 'program.compiled.json', root / 'story_requirements.json', root / 'director_learning/node_contracts.json', root / 'director_learning/used_knowledge_packages.json', *sorted((root / 'director_learning/used_skills').glob('*.md'))]:
        if path.is_file():
            files[str(path)] = sha(path)
    junctions = [{'id': a['id'] + '->' + b['id'], 'at_s': a['interval_s'][1], 'from': a['id'], 'to': b['id']} for a, b in zip(timeline, timeline[1:])]
    return {'version': _whitebox_rhythm_VERSION, 'duration_s': offset, 'preview': str(preview), 'takes': timeline, 'junctions': junctions, 'bindings': files, 'effective_story': effective_story(film), 'scope': 'normal-speed full whitebox, including original technical lead-ins; no final-film/style certification'}

def _interval(value, lower, upper, *, tolerance=0.001):
    if not isinstance(value, list) or len(value) != 2 or any((isinstance(v, bool) or not isinstance(v, (int, float)) or (not math.isfinite(v)) for v in value)) or (not lower - tolerance <= value[0] < value[1] <= upper + tolerance):
        raise ValueError('Evidence must be a local numeric interval inside the actual video window')

def validate_report(report, manifest):
    """Completeness is mechanical; aesthetic judgments remain the native judge's."""
    if report.get('decision') not in {'pass', 'revise', 'unverified'}:
        raise ValueError('Missing whole-whitebox decision')
    expected = {'dimensions': list(DIMENSIONS), 'takes': [t['id'] for t in manifest['takes']], 'junctions': [j['id'] for j in manifest['junctions']]}
    takes = {t['id']: t for t in manifest['takes']}
    junctions = {j['id']: j for j in manifest['junctions']}
    for group, ids in expected.items():
        rows = report.get(group)
        if not isinstance(rows, list) or len(rows) != len(ids) or [r.get('id') for r in rows] != ids:
            raise ValueError('Incomplete or reordered ' + group + ' coverage')
        for row in rows:
            if row.get('verdict') not in {'supported', 'defect', 'unverified'}:
                raise ValueError('Unsupported verdict')
            if not all((isinstance(row.get(k), str) and row[k].strip() for k in ('observation', 'viewing_consequence'))):
                raise ValueError('Missing visible fact / viewing consequence')
            if group == 'takes':
                low, high = takes[row['id']]['interval_s']
                if not all((isinstance(row.get(k), str) and row[k].strip() for k in ('development_or_hold_basis', 'outgoing_handoff'))):
                    raise ValueError('Take lacks development/intentional hold or outgoing handoff')
            elif group == 'junctions':
                at = junctions[row['id']]['at_s']
                low, high = (max(0, at - 1), min(manifest['duration_s'], at + 1))
            else:
                low, high = (0, manifest['duration_s'])
            _interval(row.get('interval_s'), low, high)
            if group == 'junctions' and (not row['interval_s'][0] < at < row['interval_s'][1]):
                raise ValueError('Junction evidence must inspect both sides')
            if group == 'dimensions' and row['interval_s'][1] - row['interval_s'][0] > 12:
                raise ValueError('Whole-film time range is not local evidence')
    issues = report.get('issues')
    if not isinstance(issues, list):
        raise ValueError('Missing structured revision feedback')
    claim_keys = {g + ':' + r['id'] for g in expected for r in report[g]}
    defective = {g + ':' + r['id'] for g in expected for r in report[g] if r['verdict'] == 'defect'}
    linked = set()
    for issue in issues:
        if issue.get('claim_id') not in claim_keys:
            raise ValueError('Revision issue is not tied to observed evidence')
        linked.add(issue['claim_id'])
        if issue.get('earliest_stage') not in {'storyboard', 'whitebox_execution', 'film_only'}:
            raise ValueError('Missing earliest responsible stage')
        if not isinstance(issue.get('shot_ids'), list) or not issue['shot_ids'] or (not set(issue['shot_ids']) <= {t['shot_id'] for t in manifest['takes']}):
            raise ValueError('Unknown repair shot')
        for key in ('minimum_change', 'preserve', 'expected_visible_result'):
            if not isinstance(issue.get(key), str) or not issue[key].strip():
                raise ValueError('Vague revision feedback: ' + key)
    if not defective <= linked:
        raise ValueError('Observed defects lack actionable revision feedback')
    passed = all((r['verdict'] == 'supported' for g in expected for r in report[g])) and (not issues)
    if (report['decision'] == 'pass') != passed:
        raise ValueError('Decision contradicts coverage, defects or uncertainty')
    return ([{'id': g + ':' + r['id'], 'claim': r} for g in expected for r in report[g]], passed)

def validate_facts(audit, claims):
    checks = audit.get('checks')
    if not isinstance(checks, list) or len(checks) != len(claims) or {r.get('id') for r in checks} != {c['id'] for c in claims}:
        raise ValueError('Incomplete independent whitebox fact audit')
    by_id = {c['id']: c['claim'] for c in claims}
    for row in checks:
        if row.get('verdict') not in {'supported', 'contradicted', 'unverified'} or not isinstance(row.get('evidence'), str) or (not row['evidence'].strip()):
            raise ValueError('Fact verdict lacks observed evidence')
        _interval(row.get('interval_s'), *by_id[row['id']]['interval_s'], tolerance=1 / 24)
    return all((r['verdict'] == 'supported' for r in checks))

def review(inputs, ctx):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.continuity import POLICY as _whitebox_rhythm_POLICY
    from tools.blender.continuity import rhythm_body as _whitebox_rhythm_rhythm_body
    from tools.model_call.tool import native_call
    root, film = (Path(inputs['run_dir']).resolve(), inputs['film'])
    diagnostic_only = inputs.get('diagnostic_only') is True
    if diagnostic_only and (root / _whitebox_rhythm_POLICY).exists():
        raise ValueError('A production gate cannot be relabelled as a diagnostic to bypass it')
    manifest = collect(root, film)
    references = [Path(p).resolve() for p in inputs.get('style_reference_videos', [])]
    manifest['bindings'].update({str(p): sha(p) for p in references})
    body = _whitebox_rhythm_rhythm_body({'run_dir': str(root)}, ctx)
    manifest['craft_skill_sha256'] = hashlib.sha256(body.encode()).hexdigest()
    signature = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    folder = root / 'whitebox_sequence' / (('diagnostic_' if diagnostic_only else '') + signature[:20])
    folder.mkdir(parents=True, exist_ok=True)
    _state_io_write_json_atomic(folder / 'manifest.json', manifest)
    prompt = 'VIDEO1是完整白模。后续VIDEO是原始导演参考；本片实际故事、人物、场景和用户要求见下方effective_story，不照搬参考片剧情或人物。先按正常速度通看VIDEO1，再按下方真实take及相邻边界审核。当前计划是待证主张，旧单段通过不是整条通过。\n仅评白模可见的电影分镜：观看重点与发展、时长经济性/有作用的停留、相机/主体/背景相对运动、跨切注意力与动作相位。固定镜/有作用的长停留可成立，不设切镜/特写/运镜配额；没有细五官、步态和未渲声音不单独扣分，也不得借想象这些效果认证节奏。技术前导原样在此视频中，标明其非剧情作用；不要删除必要事件或用倍速压缩。\n完整返回JSON。dimensions按DIMENSIONS顺序，takes和junctions按真实清单顺序，缺证填unverified，严禁漏项。每行{id,verdict:supported|defect|unverified,interval_s:[局部起秒,止秒],observation:实际画面事实,viewing_consequence:观看影响}。takes行另外给development_or_hold_basis、outgoing_handoff。junctions引用切点前后各不超过1秒、包含两侧；它是生成段接合或内部边界，不强称每个接合都是硬切。\ndimensions仅给代表性局部证据不超过12秒，不能用0到整片作为定位。issues每项{claim_id:dimensions:ID或takes:ID或junctions:ID,shot_ids:[真实shotID],earliest_stage:storyboard|whitebox_execution|film_only,minimum_change:最小具体修改,preserve:必须保留的因果/有效摄影,expected_visible_result:复验应看到什么}；所有defect都要有对应issue。不能把取景/镜序失败全部交给H3形容词。decision:pass|revise|unverified，仅全覆盖且全部supported且issues空才pass。此pass不认证成片或参考风格。'
    view = {k: manifest[k] for k in ('duration_s', 'junctions', 'scope')}
    view['takes'] = [{k: take[k] for k in ('id', 'shot_id', 'interval_s')} for take in manifest['takes']]
    requirements = root / 'story_requirements.json'
    view['effective_story'] = json.loads(requirements.read_text()) if requirements.is_file() else {'global_script': getattr(film, 'global_script', '')}
    prompt += '\nDIMENSIONS\n' + json.dumps(DIMENSIONS) + '\nACTUAL TIMELINE\n' + json.dumps(view, ensure_ascii=False)
    prompt += '\nFINAL JSON SHAPE — complete observations, no approval requested:\n{"decision":"pass|revise|unverified","dimensions":[{"id":"one exact DIMENSIONS ID","verdict":"supported|defect|unverified","interval_s":[0,1],"observation":"visible local facts","viewing_consequence":"their consequence"}],"takes":[{"id":"one exact take ID","verdict":"supported|defect|unverified","interval_s":[0,1],"observation":"visible local facts","viewing_consequence":"their consequence","development_or_hold_basis":"observed development/hold or limit; not invented emotional performance","outgoing_handoff":"what the next view receives"}],"junctions":[{"id":"one exact junction ID","verdict":"supported|defect|unverified","interval_s":[0,1],"observation":"actual before AND after facts","viewing_consequence":"attention/action continuity or break"}],"issues":[{"claim_id":"takes:exact ID or dimensions:exact ID or junctions:exact ID","shot_ids":["exact shot ID"],"earliest_stage":"storyboard|whitebox_execution|film_only","minimum_change":"specific repair","preserve":"required causal events and effective photography","expected_visible_result":"what re-review should see"}]}\nThese are arrays of complete objects. Include ALL four dimensions, ALL supplied takes and ALL supplied junctions in order. Dimensions cannot be a string map; a junction cannot be only id/at_s. Replace example times with actual local observations. Missing/uncertain evidence stays unverified. The proxy does not prove natural anatomy, psychological necessity or completed sound. Do not certify a hold with generic \'emotional resonance\' alone. Do not add arbitrary animation or prescribe fast cuts to fill a checklist. Use pass only for complete supported observations with no issues.'
    record = {'approved': False, 'signature': signature, 'manifest': str(folder / 'manifest.json'), 'final_film_or_source_style_certified': False, 'diagnostic_only': diagnostic_only}
    current = root / 'whitebox_sequence' / ('diagnostic_current.json' if diagnostic_only else 'current.json')
    try:
        first_observations = {}
        for attempt in range(2):
            name = 'assessment' if not attempt else 'assessment_contract_recovery_1'
            request_prompt = prompt
            if attempt:
                request_prompt += '\nSAME-MEDIA CONTRACT RECOVERY ONLY: previous response was incomplete: ' + str(schema_error) + '. Rewatch the same video under the unchanged criteria. Return complete field coverage; do not erase any earlier explicit defect or uncertainty. No higher grade or pass is requested.\nPREVIOUS INCOMPLETE RESPONSE\n' + json.dumps(report, ensure_ascii=False)
            report = native_call(folder, name, prompt=request_prompt, skill=body, media=[Path(manifest['preview']), *references], ctx=ctx, model=inputs.get('model') or inputs.get('vlm_model') or 'gpt-6.1-sol', tokens=24000, json_retry=False)
            try:
                claims, artistic_pass = validate_report(report, manifest)
                for claim in claims:
                    if first_observations.get(claim['id']) in {'defect', 'unverified'} and claim['claim']['verdict'] == 'supported':
                        raise ValueError('A field-contract recovery erased an earlier explicit defect or uncertainty')
                break
            except ValueError as exc:
                if attempt:
                    raise
                schema_error = exc
                for group in ('dimensions', 'takes', 'junctions'):
                    rows = report.get(group)
                    if isinstance(rows, list):
                        first_observations.update({group + ':' + r['id']: r.get('verdict') for r in rows if isinstance(r, dict) and isinstance(r.get('id'), str)})
        selected_name = name
        audit_prompt = 'VIDEO1是完整白模，其余为原参考。独立核对下列逐项事实，不重打艺术分，不根据文字补造画面。核查是否真的出现在所引局部时间；对运动须看视频，灰模不证明细表演、声音、材质。缺证unverified。每个ID完整返回一个check：{id,verdict:supported|contradicted|unverified,interval_s:[原claim局部范围内实际起秒,止秒],evidence:具体所见与时刻}。仅返回JSON {checks:[...]}。\nCLAIMS\n' + json.dumps(claims, ensure_ascii=False)
        audit = native_call(folder, 'fact_audit', prompt=audit_prompt, skill=body, media=[Path(manifest['preview']), *references], ctx=ctx, model=inputs.get('model') or inputs.get('vlm_model') or 'gpt-6.1-sol', tokens=16000, json_retry=False)
        facts_pass = validate_facts(audit, claims)
        record.update(approved=artistic_pass and facts_pass, artistic_pass=artistic_pass, facts_pass=facts_pass, status='approved' if artistic_pass and facts_pass else 'needs_revision')
        record['selected_assessment'] = selected_name + '.json'
        record['review_bindings'] = {str(folder / filename): sha(folder / filename) for filename in (selected_name + '.json', selected_name + '.inputs.json', selected_name + '.raw.txt', 'fact_audit.json', 'fact_audit.inputs.json', 'fact_audit.raw.txt')}
        _state_io_write_json_atomic(folder / 'revision_feedback.json', {'issues': report['issues'], 'facts_admitted': facts_pass, 'budget_reset': False, 'instruction': 'Route admitted defects to the earliest responsible native author; preserve story and all old artifacts. No new paid film until a complete re-review passes.'})
    except Exception as exc:
        record.update(status='unverified', error_type=type(exc).__name__, error=str(exc))
        _state_io_write_json_atomic(folder / 'admission.json', record)
        _state_io_write_json_atomic(current, record)
        raise
    if diagnostic_only:
        record.update(approved=False, diagnostic_assessment_and_audit_returned=True, status='diagnostic_complete', production_approval=False)
    _state_io_write_json_atomic(folder / 'admission.json', record)
    _state_io_write_json_atomic(current, record)
    if diagnostic_only:
        return record
    if not record['approved']:
        raise RuntimeError('Whole whitebox has not passed; use exact timestamped revision feedback before finished-frame/video generation: ' + str(folder))
    for shot in film.all_shots():
        work = root / 'shots' / (shot.id + '_work')
        paths = [p for p in manifest['bindings'] if Path(p).parent == work]
        _state_io_write_json_atomic(work / 'verified_resume_pin.json', {'files': {p: manifest['bindings'][p] for p in paths}, 'reason': 'Exact whole-sequence reviewed source; full film remains independently unpassed'})
    return record

def guard(tool, inputs, ctx=None):
    from tools.blender.continuity import POLICY as _whitebox_rhythm_POLICY
    from tools.blender.continuity import rhythm_body as _whitebox_rhythm_rhythm_body
    from tools.blender.continuity import run_root as _whitebox_rhythm_run_root
    if tool not in PAID_STAGES:
        return
    if getattr(ctx, 'stop_after_whitebox', False):
        if inputs.get('work_dir'):
            from vol.context import WhiteboxReady
            raise WhiteboxReady(inputs['work_dir'])
        raise RuntimeError('Finished-frame/video tools cannot run in the whitebox-only lane')
    root = _whitebox_rhythm_run_root(inputs, ctx)
    if not root or not (root / _whitebox_rhythm_POLICY).is_file():
        return
    current = root / 'whitebox_sequence/current.json'
    if not current.is_file():
        raise RuntimeError('Finished-frame/video production requires whole-whitebox rhythm preflight')
    record = json.loads(current.read_text())
    if record.get('approved') is not True:
        raise RuntimeError('Whole-whitebox rhythm is failed or unverified; paid production remains blocked')
    manifest_path = Path(record['manifest']).resolve()
    if not manifest_path.is_relative_to(root) or not manifest_path.is_file():
        raise ValueError('Missing local sequence manifest')
    manifest = json.loads(manifest_path.read_text())
    film = inputs.get('film') or getattr(getattr(ctx, 'film_state', None), 'film', None)
    if film is None or effective_story(film) != manifest.get('effective_story'):
        raise ValueError('Effective story/beat/timing changed or unavailable after whole-whitebox review')
    if hashlib.sha256(_whitebox_rhythm_rhythm_body({'run_dir': str(root)}, ctx).encode()).hexdigest() != manifest.get('craft_skill_sha256'):
        raise ValueError('Whole-whitebox approval used different craft knowledge')
    signature = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    if signature != record.get('signature'):
        raise ValueError('Whole-whitebox manifest changed after review')
    reviews = record.get('review_bindings') or {}
    if len(reviews) != 6:
        raise ValueError('Sequence approval lacks complete native assessment and fact-audit provenance')
    for path, expected in {**manifest['bindings'], **reviews}.items():
        if not Path(path).is_file() or sha(path) != expected:
            raise ValueError('Whole-whitebox input changed after review: ' + Path(path).name)
    selected = record.get('selected_assessment', 'assessment.json')
    if selected not in {'assessment.json', 'assessment_contract_recovery_1.json'}:
        raise ValueError('Invalid selected native sequence assessment')
    claims, passed = validate_report(json.loads((manifest_path.parent / selected).read_text()), manifest)
    if not passed or not validate_facts(json.loads((manifest_path.parent / 'fact_audit.json').read_text()), claims):
        raise ValueError('Sequence approval conflicts with its native evidence')
    if inputs.get('work_dir') and Path(inputs['work_dir']).resolve() not in {Path(p).parent for p in manifest['bindings']}:
        raise ValueError('Current generation source was not part of the reviewed sequence')

def _tool_sequence_review(inputs, ctx):
    return review(inputs, ctx)
import copy
import shutil

def preview_contract(rows, width, height):
    return {'version': 'ordered-whitebox-preview-v2-video-only-cfr', 'sources': [{'shot_id': shot.id, 'path': str(video.resolve()), 'sha256': hashlib.sha256(video.read_bytes()).hexdigest(), 'duration_s': shot.resolved_duration} for shot, video in rows], 'output_settings': {'width': width, 'height': height, 'fps': 24, 'technical_lead_ins': 'preserved', 'cuts_added': False, 'audio': 'none', 'frame_clock': 'original ordered frames at 24fps'}}

def concat_preview_clips(videos, output, width, height):
    """A whitebox frame clock must not inherit audio-padding gaps from films."""
    command = ['ffmpeg', '-v', 'error', '-y']
    for video in videos:
        command.extend(['-i', str(video)])
    filters = [f'[{i}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,setpts=PTS-STARTPTS[v{i}]' for i in range(len(videos))]
    filters.append(''.join((f'[v{i}]' for i in range(len(videos)))) + f'concat=n={len(videos)}:v=1:a=0,setpts=N/(24*TB),format=yuv420p[out]')
    command.extend(['-filter_complex', ';'.join(filters), '-map', '[out]', '-an', '-r', '24', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', str(output)])
    subprocess.run(command, check=True, capture_output=True)

def follow_preview_inputs(orch, target):
    """Use the selected preview's actual tail while final-film slots stay empty."""
    if not orch.ctx.stop_after_whitebox or target is None:
        return {}
    video = orch.state.get(target.id, 'whitebox')
    tail = orch.state.get(target.id, 'whitebox_last_frame')
    if not video or not tail or (not Path(video).is_file()) or (not Path(tail).is_file()):
        return {}
    return dict(follow_from_video=str(video), follow_last_frame=str(tail))

def record_preview(orch, shot, work):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    work = Path(work)
    selection = json.loads((work / 'previs_final_selection.json').read_text())
    video = work / 'whitebox_cuts.mp4'
    tail = work / 'whitebox_last_frame.png'
    orch.ctx.extract_last_frame_fn()(video, tail)
    if not tail.is_file():
        raise RuntimeError('Selected whitebox has no extracted handoff tail')
    orch.state.register(shot.id, 'whitebox', video)
    orch.state.register(shot.id, 'whitebox_project', work / 'whitebox.blend')
    orch.state.register(shot.id, 'whitebox_last_frame', tail)
    memories = list(orch.run_dir.glob(f'previs_scenes/*/shot_memories/{shot.id}.json'))
    memories.append(work / 'shot_memory.json')
    for memory_path in memories:
        if memory_path.is_file():
            memory = json.loads(memory_path.read_text())
            memory['whitebox_last_frame'] = str(tail)
            _state_io_write_json_atomic(memory_path, memory)
    path = orch.run_dir / 'whitebox_progress.json'
    value = json.loads(path.read_text()) if path.is_file() else {'shots': {}}
    value['shots'][shot.id] = dict(video=str(video), project=str(work / 'whitebox.blend'), duration_s=shot.resolved_duration, selection=selection, last_frame=str(tail))
    value['completed_shots'] = len(value['shots'])
    value['total_shots'] = len(orch.film.all_shots())
    value['stage'] = 'whitebox_only'
    _state_io_write_json_atomic(path, value)
    print(f"[vol][whitebox] {value['completed_shots']}/{value['total_shots']} reviewed: {shot.id}", flush=True)

def record_draft(orch, shot, work):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    work = Path(work)
    video, project = (work / 'whitebox_cuts.mp4', work / 'whitebox.blend')
    record = {'stage': 'whitebox_draft', 'status': 'unreviewed', 'shot_id': shot.id, 'video': str(video), 'project': str(project), 'duration_s': shot.resolved_duration, 'video_sha256': hashlib.sha256(video.read_bytes()).hexdigest(), 'project_sha256': hashlib.sha256(project.read_bytes()).hexdigest(), 'final_video_generated': False, 'final_tasks_remain_pending': True}
    orch.state.register(shot.id, 'whitebox_draft', video)
    _state_io_write_json_atomic(orch.run_dir / 'whitebox_draft.json', record)
    print(f'[vol][whitebox] unreviewed draft -> {video}', flush=True)

def assemble_preview(orch):
    from tools.media.tool import _tool_concat
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    rows = []
    for shot in orch.film.all_shots():
        video = orch.state.get(shot.id, 'whitebox')
        if not video or not Path(video).is_file():
            return None
        rows.append((shot, Path(video)))
    if not rows:
        return None
    preview_film = copy.deepcopy(orch.film)
    for shot, (_, video) in zip(preview_film.all_shots(), rows):
        shot.video = str(video)
        shot.generation_lead_in_s = 0
    output = orch.run_dir / 'whitebox_preview.mp4'
    width = int(__import__('os').environ.get('VOL_WHITEBOX_WIDTH', orch.w))
    height = int(__import__('os').environ.get('VOL_WHITEBOX_HEIGHT', orch.h))
    contract = preview_contract(rows, width, height)
    receipt_path = output.with_suffix('.source.json')
    old = json.loads(receipt_path.read_text()) if receipt_path.is_file() else {}
    if output.is_file() and (old.get('contract') != contract or old.get('output_sha256') != hashlib.sha256(output.read_bytes()).hexdigest()):
        history = orch.run_dir / 'whitebox_preview_history'
        history.mkdir(exist_ok=True)
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        destination = history / (digest + '.mp4')
        if not destination.exists():
            shutil.copy2(output, destination)
        if receipt_path.is_file():
            shutil.copy2(receipt_path, history / (digest + '.source.json'))
        output.unlink()
    _tool_concat(dict(film=preview_film, out_path=str(output), w=width, h=height, fps=24, whitebox_preview=True), orch.ctx)
    if not output.is_file():
        raise RuntimeError('Whitebox preview concat produced no output')
    _state_io_write_json_atomic(receipt_path, {'contract': contract, 'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'final_film_generated': False})
    _state_io_write_json_atomic(orch.run_dir / 'whitebox_complete.json', dict(stage='whitebox_only', preview=str(output), total_duration_s=sum((s.resolved_duration for s, _ in rows)), shots=[dict(id=s.id, duration_s=s.resolved_duration, video=str(v)) for s, v in rows], final_video_generated=False, final_tasks_remain_pending=True))
    print(f'[vol][whitebox] complete preview -> {output}', flush=True)
    return output
