"""Photography tool implementation."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Optional
from vol.program import Film as _model_Film, Shot as _model_Shot, Take
from models.runtime import LLMFn as _llm_LLMFn
_DEFAULT_MODEL = 'claude-opus-4-7'
ELABORATE_KIND = 'beat_content'

def topo_order_shots(film: _model_Film) -> list[_model_Shot]:
    from vol.program import Follow as _model_Follow
    from vol.program import Shot as _model_Shot
    shots = film.all_shots()
    by_id = {s.id: s for s in shots}
    follow_target: dict[str, Optional[str]] = {}
    for s in shots:
        tgt = None
        for edge in s.resolved_inputs or []:
            if isinstance(edge, _model_Follow):
                tgt = edge.target.id
        follow_target[s.id] = tgt
    ordered: list[_model_Shot] = []
    done: set[str] = set()
    active: set[str] = set()

    def emit(s: _model_Shot) -> None:
        if s.id in done:
            return
        if s.id in active:
            from vol.program import CompileError
            raise CompileError('VALIDATE', 'CYCLE', f'shot={s.id}', 'Follow dependencies form a cycle.')
        active.add(s.id)
        tgt = follow_target.get(s.id)
        if tgt and tgt in by_id and (tgt not in done):
            emit(by_id[tgt])
        ordered.append(s)
        done.add(s.id)
        active.remove(s.id)
    for s in shots:
        emit(s)
    return ordered

def _edge_kind(shot: _model_Shot) -> str:
    from vol.program import Cut as _model_Cut
    from vol.program import Follow as _model_Follow
    for edge in shot.resolved_inputs or []:
        if isinstance(edge, _model_Follow):
            return 'follow'
        if isinstance(edge, _model_Cut):
            return 'cut'
    return 'cut'

def elaborate(film: _model_Film, *, llm: Optional[_llm_LLMFn]=None, model: str=_DEFAULT_MODEL, max_tokens: int=4000, out_dir: Optional[str]=None, retries: int=2, extra_skill_text: Optional[str]=None, mounted_skills: Optional[list[str]]=None, style_reference_videos: Optional[list]=None, feedback=None) -> None:
    """Nested takes: compact photography JSON only. A later LLM writes final prompts."""
    from vol.program import CompileError as _errors_CompileError
    from vol.program import Entity as _model_Entity
    if has_narrative(film):
        elaborate_narrative(film, llm=llm, model=model, max_tokens=max_tokens, out_dir=out_dir, retries=retries, extra_skill_text=extra_skill_text, mounted_skills=mounted_skills, feedback=feedback)
    from vol.program import normalize as _normalize
    from vol.artifacts import write_json_atomic
    _normalize(film)
    out = Path(out_dir) if out_dir else None
    if out is not None:
        (out / 'shots').mkdir(parents=True, exist_ok=True)
    order = topo_order_shots(film)
    print(f'[vol][elaborate] persist {len(order)} shots (nested photography / legacy content)')
    for shot in order:
        beat = (shot.beat or '').strip()
        if not beat:
            raise _errors_CompileError('ELABORATE', 'EMPTY_BEAT', f'shot={shot.id}', '这一镜 beat 为空，program.py 没有可拍的内容。', '回到 vol-tool，把这一镜要发生的动作、站位和过渡写进 beat。')
        ents = [e.id for e in shot.resolved_entities or [] if isinstance(e, _model_Entity)]
        shot.video_prompt = beat
        if getattr(shot, 'nested', False):
            shot.final_prompt = None
        shot.first_frame_prompt = None
        shot.shot_breakdown = None
        shot.dialogue = None
        shot.staging = None
        shot.entity_state = None
        shot.camera = None
        shot.notes = f"content-only; on_screen=[{', '.join(ents) or '—'}]; RUN prompt-rewrite writes the cinematic coverage from this beat."
        if shot.cinematography:
            shot.notes = 'compact-photography; separate prompt LLM realizes checked takes' if getattr(shot, 'nested', False) else f'storyboard-first; take_id={shot.take_id}; RUN realizes authored cinematography.'
        elif beat.startswith(('画面描述：\n', 'beat-1：', 'beat-1:')):
            shot.notes = 'authored-photography; RUN preserves visual descriptions and refines execution timing.'
        shot.end_frame_mode = 'A'
        shot.end_frame_prompt = None
        if out is not None:
            rec = {'shot_id': shot.id, 'edge': _edge_kind(shot), 'duration': shot.resolved_duration, 'generation_lead_in_s': getattr(shot, 'generation_lead_in_s', 0), 'delivery_duration_s': shot.resolved_duration - getattr(shot, 'generation_lead_in_s', 0), 'beat': beat, 'on_screen': ents, 'video_prompt': shot.video_prompt, 'first_frame_prompt': None, 'shot_breakdown': None, 'elaborate_kind': VERSION if getattr(shot, 'nested', False) else ELABORATE_KIND, 'takes': [{**t.to_dict(), 'photography': t.design} for t in shot.takes], 'final_prompt': shot.final_prompt, 'take_id': shot.take_id, 'cinematography': shot.cinematography}
            write_json_atomic(out / 'shots' / f'{shot.id}.json', rec)
    if out is not None:
        _emit_compiled(film, out)

def _emit_compiled(film: _model_Film, out_dir: Path) -> None:
    from vol.program import Entity as _model_Entity
    out_dir.mkdir(parents=True, exist_ok=True)
    from vol.program import render_overview
    md = render_overview(film)
    from vol.artifacts import write_json_atomic
    from vol.artifacts import write_text_atomic
    write_text_atomic(out_dir / 'program.compiled.md', md + '\n')
    program_path = out_dir / 'program.py'
    import hashlib
    source_sha256 = hashlib.sha256(program_path.read_bytes()).hexdigest() if program_path.is_file() else None
    data = {'elaborate_kind': VERSION if any((getattr(s, 'nested', False) for s in film.all_shots())) else ELABORATE_KIND, 'source_sha256': source_sha256, 'title': film.title, 'global_style_description': film.global_style_description, 'image_model': film.image_model, 'video_model': film.video_model, 'follow_video_model': film.follow_video_model, 'default_duration': film.default_duration, 'entities': [{'id': e.id, 'description': e.description, 'authored_description': e.authored_description, 'voice': e.voice, 'states': dict(getattr(e, 'states', None) or {}), 'anchor_image': e.anchor_image, 'grounded': e.grounded} for e in film.entities], 'director_revision_plan': getattr(film, 'director_revision_plan', []), 'scenes': [{'id': sc.id, 'setting': sc.setting, 'authored_setting': sc.authored_setting, 'entities': [e.id for e in sc.entities], 'depends_on': list(sc.depends_on), 'follow_from': sc.follow_from, 'anchor_image': sc.anchor_image, 'grounded': sc.grounded, 'shots': [{'id': s.id, 'beat': s.beat, 'edge': _edge_kind(s), 'nested': getattr(s, 'nested', False), 'takes': [{**t.to_dict(), 'photography': t.design} for t in s.takes], 'final_prompt': s.final_prompt, 'duration': s.resolved_duration, 'generation_lead_in_s': getattr(s, 'generation_lead_in_s', 0), 'delivery_duration_s': s.resolved_duration - getattr(s, 'generation_lead_in_s', 0), 'video_model': s.resolved_video_model, 'on_screen': [e.id for e in s.resolved_entities or [] if isinstance(e, _model_Entity)], 'entities': [e.id for e in s.resolved_entities or [] if isinstance(e, _model_Entity)], 'video_prompt': s.video_prompt, 'notes': s.notes, 'take_id': s.take_id, 'cinematography': s.cinematography} for s in sc.shots]} for sc in film.scenes]}
    write_json_atomic(out_dir / 'program.compiled.json', data)
    print(f"{'[vol][elaborate] 已落盘 '}{out_dir / 'program.compiled.md'} + .json")
import copy as copy
import hashlib as hashlib
import math as math
VERSION = 'shot_take_beat_v3'
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
FIELD_CONTRACT = _paths_PROJECT_ROOT / 'skills/references/elaborate-schema-v2.md'

def fail(message):
    from vol.program import CompileError as _errors_CompileError
    raise _errors_CompileError('ELABORATE', 'SHOT_TAKE_BEAT', 'program/photography', message, 'Preserve each Shot and its original Beat order and story facts.')

def has_narrative(film):
    return any((getattr(s, 'nested', False) for s in film.all_shots()))

def validate_narrative(film):
    ids = set()
    state = {}
    for scene in film.scenes:
        if getattr(scene, 'beats', []):
            fail('Unfinished Scene->Beat prototype is not Shot->Take->Beat; use a separate legacy snapshot')
        for shot in scene.shots:
            if not getattr(shot, 'nested', False):
                continue
            if not shot.source_beats or (shot.beat and (not shot.cinematography)):
                fail(f'{shot.id}: structured shot needs source beats')
            if getattr(shot, 'emotion', None) is not None and (not _nonempty(shot.emotion)):
                fail(f'{shot.id}: emotion must be nonempty emotional and narrative framing')
            for take in shot.authored_takes:
                if not isinstance(take.id, str) or not take.id or take.id in ids or (not take.beats):
                    fail(f'{shot.id}: take IDs must be globally unique; each take needs beats')
                ids.add(take.id)
            for beat in shot.source_beats:
                if not isinstance(beat.id, str) or not beat.id or beat.id in ids:
                    fail(f'{shot.id}: beat IDs must be globally unique')
                ids.add(beat.id)
                for key in ('action', 'audience_information'):
                    if not isinstance(getattr(beat, key), str) or not getattr(beat, key).strip():
                        fail(f'{beat.id}: missing {key}')
                for key, value in beat.state_in.items():
                    if key in state and state[key] != value:
                        fail(f'{beat.id}: contradictory incoming state: {key}')
                state.update(beat.state_in)
                state.update(beat.state_out)
                for line in beat.dialogue:
                    if not isinstance(line, dict) or not line.get('speaker') or (not line.get('text')):
                        fail(f'{beat.id}: dialogue requires speaker and exact text')

def _authored_shot_constraints(shot):
    saved = getattr(shot, '_elaboration_source_constraints', None)
    if saved is not None:
        return saved
    return (shot.duration, tuple(shot.inputs) if shot.inputs is not None else None)

def _narrative_shot(shot, scene):
    from vol.program import Follow
    duration, inputs = _authored_shot_constraints(shot)
    source = {'id': shot.id, 'entities': [e.id for e in (shot.entities if shot.entities is not None else scene.entities)], 'beats': [beat.to_dict() for beat in shot.source_beats]}
    if getattr(shot, 'emotion', None):
        source['emotion'] = shot.emotion
    if shot.authored_takes:
        source['take_outline'] = [{'id': take.id, 'beat_ids': [beat.id for beat in take.beats]} for take in shot.authored_takes]
    if duration is not None:
        source['authored_duration_s'] = duration
    if inputs is not None:
        source['authored_inputs'] = []
        for edge in inputs:
            reference = {'kind': 'follow' if isinstance(edge, Follow) else 'cut'}
            if isinstance(edge, Follow):
                reference['target_shot_id'] = getattr(edge.target, 'id', edge.target)
            if edge.ref:
                reference['references'] = [getattr(item, 'id', str(item)) for item in edge.ref]
            source['authored_inputs'].append(reference)
    return source

def narrative_document(film):
    return {'schema_version': VERSION, 'title': film.title, 'script': film.global_script, 'style': film.global_style_description, 'entities': [{'id': e.id, 'description': e.description, 'voice': e.voice, 'states': dict(e.states)} for e in film.entities], 'scenes': [{'id': sc.id, 'setting': sc.setting, 'shots': [_narrative_shot(s, sc) for s in sc.shots if getattr(s, 'nested', False)]} for sc in film.scenes]}

def _positive(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and (value > 0)

def _keys(value, required, optional, where):
    if not isinstance(value, dict):
        fail(f'{where}: must be an object')
    missing, extra = (set(required) - value.keys(), value.keys() - set(required) - set(optional))
    if missing or extra:
        fail(f'{where}: missing {sorted(missing)}, unsupported {sorted(extra)}')

def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())

def _take_seconds(take):
    if 'insert' in take:
        return take['insert']['duration_s']
    return sum((beat['duration_s'] for beat in take['beats']))

def _fraction(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and (0 <= value <= 1)

def _validate_camera_targets(take, entity_ids, where):
    lens = take['camera'].get('lens_mm')
    if 'lens_mm' in take['camera'] and (isinstance(lens, bool) or not isinstance(lens, (int, float)) or (not math.isfinite(lens)) or (lens <= 0)):
        fail(f'{where}: camera.lens_mm needs a positive finite fixed focal length')
    mount = take['camera'].get('mount')
    if 'mount' in take['camera']:
        _keys(mount, ('mode',), ('entity',), where + '.camera.mount')
        if mount['mode'] not in ('locked', 'pivot', 'moving', 'subject'):
            fail(f'{where}: unknown camera mount mode')
        if mount['mode'] == 'subject':
            if not _nonempty(mount.get('entity')) or mount['entity'] not in entity_ids:
                fail(f'{where}: subject mount needs a source entity ID')
        elif 'entity' in mount:
            fail(f'{where}: only a subject mount takes an entity ID')
    if 'visual_targets' not in take:
        return
    targets = take['visual_targets']
    if not isinstance(targets, list) or not targets:
        fail(f'{where}: visual_targets must be a nonempty list')
    previous = -1
    selectors = set()
    for target in targets:
        _keys(target, ('at', 'image'), ('screen',), where + '.visual_targets')
        at = target['at']
        if not _fraction(at) or at < previous or (not _nonempty(target['image'])):
            fail(f'{where}: visual_targets need ordered time fractions and a visible image')
        if at != previous:
            selectors.clear()
        previous = at
        if 'screen' not in target:
            if selectors:
                fail(f'{where}: visual_targets at the same time need distinct screen selectors')
            selectors.add(None)
            continue
        screen = target['screen']
        _keys(screen, (), ('entity', 'part', 'feature', 'height', 'center_x', 'visible'), where + '.visual_targets.screen')
        if ('entity' in screen) == ('feature' in screen):
            fail(f'{where}: screen selects an entity or a feature')
        if 'entity' in screen and (not _nonempty(screen['entity']) or screen['entity'] not in entity_ids):
            fail(f'{where}: screen needs a source entity ID')
        if 'part' in screen and ('entity' not in screen or not _nonempty(screen['part'])):
            fail(f'{where}: part needs an entity and a nonempty semantic region')
        if 'feature' in screen and (not _nonempty(screen['feature'])):
            fail(f'{where}: feature needs a nonempty semantic landmark')
        if 'visible' in screen and type(screen['visible']) is not bool:
            fail(f'{where}: visible must be a boolean')
        if not any((name in screen for name in ('height', 'center_x', 'part', 'feature', 'visible'))):
            fail(f'{where}: screen needs a measurable range or visibility cue')
        selector = ('feature', screen['feature'].strip()) if 'feature' in screen else ('entity', screen['entity'], screen.get('part', '').strip())
        if None in selectors or selector in selectors:
            fail(f'{where}: visual_targets at the same time need distinct screen selectors')
        selectors.add(selector)
        for name in screen.keys() & {'height', 'center_x'}:
            interval = screen[name]
            if not isinstance(interval, list) or len(interval) != 2 or (not all((_fraction(v) for v in interval))) or (interval[0] >= interval[1]):
                fail(f'{where}: screen.{name} needs an increasing range within [0,1]')

def _boundary_kind(take, following_shot):
    """Derive runtime seams from Take order and explicit Program dependencies."""
    if 'transition_out' in take:
        return take['transition_out']['kind']
    if following_shot is None:
        return 'end'
    from vol.program import Follow
    _, inputs = _authored_shot_constraints(following_shot)
    return 'continuous' if any((isinstance(edge, Follow) for edge in inputs or ())) else 'cut'

def validate_design(film, scene, designs, *, require_directing=False):
    source = [s for s in scene.shots if getattr(s, 'nested', False)]
    if not isinstance(designs, list) or any((not isinstance(d, dict) for d in designs)) or [d.get('id') for d in designs] != [s.id for s in source]:
        fail(f'{scene.id}: shot containment/order changed')
    state = {}
    for si, (shot, design) in enumerate(zip(source, designs)):
        _keys(design, ('id', 'takes'), ('direction', 'look'), shot.id)
        if require_directing and any((key not in design for key in ('direction', 'look'))):
            fail(f'{shot.id}: new elaboration requires direction and look')
        if 'direction' in design and (not _nonempty(design['direction'])):
            fail(f'{shot.id}: direction needs a concrete viewing progression')
        if 'look' in design:
            _keys(design['look'], ('light', 'palette'), (), shot.id + '.look')
            if any((not _nonempty(value) for value in design['look'].values())):
                fail(f'{shot.id}: look needs light and palette')
        entities = shot.entities if shot.entities is not None else scene.entities
        entity_ids = {entity.id for entity in entities}
        takes = design['takes']
        if not isinstance(takes, list) or not takes or any((not isinstance(t, dict) for t in takes)):
            fail(f'{shot.id}: at least one camera Take required')
        take_ids = set()
        covered = []
        source_by_id = {beat.id: beat for beat in shot.source_beats}
        occurrences = {}
        inserted_after = set()
        for ti, planned in enumerate(takes):
            tid = planned.get('id')
            if not _nonempty(tid) or tid in take_ids:
                fail(f'{shot.id}: Take IDs must be unique and nonempty')
            take_ids.add(tid)
            coverage = 'insert' if 'insert' in planned else 'beats'
            _keys(planned, ('id', 'purpose', 'camera', 'blocking', coverage), ('transition_out', 'state_in', 'state_out', 'continuity', 'sound', 'visual_targets'), tid)
            if not _nonempty(planned['purpose']) or not _nonempty(planned['blocking']):
                fail(f'{tid}: concrete purpose and blocking required')
            cam = planned['camera']
            _keys(cam, ('framing', 'viewpoint', 'movement'), ('focus', 'lighting', 'mount', 'lens_mm'), tid + '.camera')
            if any((not _nonempty(v) for k, v in cam.items() if k not in ('mount', 'lens_mm'))):
                fail(f'{tid}: empty camera field')
            _validate_camera_targets(planned, entity_ids, tid)
            if coverage == 'insert':
                insert = planned['insert']
                _keys(insert, ('after_beat', 'duration_s'), (), tid + '.insert')
                if not covered or insert['after_beat'] != covered[-1] or (not _positive(insert['duration_s'])):
                    fail(f'{tid}: insert needs the preceding Beat in this Shot and a positive duration')
                inserted_after.add(insert['after_beat'])
            else:
                beats = planned['beats']
                if not isinstance(beats, list) or not beats:
                    fail(f'{tid}: Take needs source Beats or an insert')
                local_ids = set()
                for beat in beats:
                    _keys(beat, ('id', 'duration_s', 'performance'), ('dialogue_indices',), tid + '.beat')
                    if not _positive(beat['duration_s']) or not _nonempty(beat['performance']):
                        fail(f'{tid}: positive duration and concrete performance required')
                    bid = beat['id']
                    if bid not in source_by_id or bid in local_ids:
                        fail(f'{tid}: source Beat IDs must be known and unique within a Take')
                    if bid in inserted_after:
                        fail(f'{tid}: an insert follows a completed Beat, not an unfinished event slice')
                    local_ids.add(bid)
                    if 'dialogue_indices' in beat:
                        indices = beat['dialogue_indices']
                        if not isinstance(indices, list) or any((type(i) is not int or i < 0 or i >= len(source_by_id[bid].dialogue) for i in indices)) or indices != sorted(set(indices)):
                            fail(f'{tid}: dialogue_indices must select ordered original dialogue lines')
                    occurrences.setdefault(bid, []).append(beat)
                    covered.append(beat['id'])
            if 'transition_out' in planned:
                transition = planned['transition_out']
                _keys(transition, ('kind', 'cue'), (), tid + '.transition_out')
                allowed = {'cut'} if ti < len(takes) - 1 else {'end'} if si == len(source) - 1 else {'cut', 'continuous'}
                if transition['kind'] not in allowed or not _nonempty(transition['cue']):
                    fail(f'{tid}: transition_out must be {sorted(allowed)} with a concrete cue')
            for key in ('state_in', 'state_out'):
                if key in planned and (not isinstance(planned[key], dict) or not planned[key]):
                    fail(f'{tid}: omit unused {key}; otherwise provide sparse nonempty state')
            for key, value in planned.get('state_in', {}).items():
                if key in state and state[key] != value:
                    fail(f'{tid}: incoming state contradicts predecessor: {key}')
            state.update(planned.get('state_in', {}))
            state.update(planned.get('state_out', {}))
            if 'continuity' in planned and (not isinstance(planned['continuity'], list) or not planned['continuity'] or any((not _nonempty(c) for c in planned['continuity']))):
                fail(f'{tid}: omit unused continuity; otherwise concrete nonempty constraints')
            if 'sound' in planned and (not (_nonempty(planned['sound']) or (isinstance(planned['sound'], dict) and bool(planned['sound'])))):
                fail(f'{tid}: omit unused sound; otherwise provide a meaningful cue')
        compressed = [bid for i, bid in enumerate(covered) if i == 0 or bid != covered[i - 1]]
        if compressed != [b.id for b in shot.source_beats]:
            fail(f'{shot.id}: Beat coverage must be exact and ordered; only adjacent Take continuations may repeat')
        for bid, parts in occurrences.items():
            lines = source_by_id[bid].dialogue
            if lines and len(parts) > 1 and any(('dialogue_indices' not in row for row in parts)):
                fail(f'{bid}: split spoken Beats need dialogue_indices on every slice')
            assigned = [index for row in parts for index in row.get('dialogue_indices', list(range(len(lines))))]
            if assigned != list(range(len(lines))):
                fail(f'{bid}: original dialogue must be assigned exactly once in order')
        from vol.program import _model_allowed_durations
        previous = _boundary_kind(designs[si - 1]['takes'][-1], shot) if si else 'opening'
        model = film.follow_video_model if previous == 'continuous' else film.video_model
        total = sum((_take_seconds(take) for take in takes))
        if require_directing and (not 4 <= total <= 15):
            fail(f'{shot.id}: directed Shot must last 4–15 seconds')
        if total > max(_model_allowed_durations(model)) + 0.001:
            fail(f'{shot.id}: {total}s exceeds one-call budget; repartition program, not silent packing')

def _sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def _apply_design(film, scene, designs):
    from vol.program import cut
    from vol.program import follow
    from vol.program import Follow
    from vol.program import _model_allowed_durations
    nested = [s for s in scene.shots if getattr(s, 'nested', False)]
    staged = []
    for index, (shot, design) in enumerate(zip(nested, designs)):
        takes = copy.deepcopy(design['takes'])
        previous = nested[index - 1] if index else None
        continuous = index > 0 and _boundary_kind(designs[index - 1]['takes'][-1], shot) == 'continuous'
        if index == 0 and scene.follow_from:
            dep = film.find_scene(scene.follow_from)
            previous = dep.shots[-1] if dep and dep.shots else None
            continuous = previous is not None
        authored = _authored_shot_constraints(shot)
        authored_duration, authored_inputs = authored
        if authored_inputs is not None:
            supplied = any((isinstance(e, Follow) for e in authored_inputs))
            if supplied != bool(continuous):
                fail(f'{shot.id}: design contradicts authored dependency')
        inputs = list(authored_inputs) if authored_inputs is not None else [follow(previous) if continuous else cut()]
        model = film.follow_video_model if continuous else film.video_model
        allowed = _model_allowed_durations(model)
        content = sum((_take_seconds(take) for take in takes))
        request_duration = authored_duration if authored_duration is not None else next((d for d in allowed if d >= content - 0.001), None)
        if request_duration not in allowed or content > request_duration + 0.001:
            fail(f'{shot.id}: natural content does not fit legal request duration')
        hold = max(0.0, round(request_duration - content, 6))
        cursor = 0.0
        source_by_id = {beat.id: beat for beat in shot.source_beats}
        camera_takes = []
        for ti, planned in enumerate(takes):
            following = nested[index + 1] if index + 1 < len(nested) else None
            kind = 'cut' if ti < len(takes) - 1 else _boundary_kind(planned, following)
            planned.setdefault('transition_out', {'kind': kind, 'cue': 'Take boundary.'})
            planned['duration_s'] = _take_seconds(planned)
            for target in planned.get('visual_targets', []):
                target['offset_s'] = round(target['at'] * planned['duration_s'], 6)
            if ti == len(takes) - 1 and hold:
                planned['duration_s'] += hold
                tail = planned['insert'] if 'insert' in planned else planned['beats'][-1]
                tail['duration_s'] += hold
            planned['time_range_s'] = [round(cursor, 6), round(cursor + planned['duration_s'], 6)]
            at = cursor
            for beat in planned.get('beats', []):
                beat['time_range_s'] = [round(at, 6), round(at + beat['duration_s'], 6)]
                at += beat['duration_s']
            cursor += planned['duration_s']
            camera_takes.append(Take(planned['id'], [source_by_id[row['id']] for row in planned.get('beats', [])], planned))
        cinematography = {'schema_version': 4, 'narrative_schema': VERSION, **{k: design[k] for k in ('direction', 'look') if k in design}, 'content_duration_s': content, 'provider_end_hold_s': hold, 'takes': takes}
        combined = json.dumps({'schema_version': VERSION, 'shot_id': shot.id, 'takes': [{'narrative': t.to_dict(), 'photography': t.design} for t in camera_takes]}, ensure_ascii=False, indent=2)
        staged.append((shot, authored, inputs, request_duration, camera_takes, cinematography, combined))
    for shot, authored, inputs, duration, takes, cinematography, combined in staged:
        shot._elaboration_source_constraints = authored
        shot.inputs = inputs
        shot.duration = duration
        shot.takes = takes
        shot.cinematography = cinematography
        shot.beat = combined

def _parse_director_response(raw):
    """Read the declared final JSON block separately from the photography plan."""
    import re
    from models.runtime import parse_json
    blocks = list(re.finditer('^```json[^\\S\\n]*\\n(.*?)^```[^\\S\\n]*(?:\\n|$)', raw, re.MULTILINE | re.DOTALL | re.IGNORECASE))
    if blocks:
        block = blocks[-1]
        return (raw[:block.start()].strip(), parse_json(block.group(1)))
    return ('', parse_json(raw))

def export_photography_plan(directory, scene_ids):
    """Join unchanged authored concepts into one publishable artifact."""
    from vol.artifacts import write_text_atomic
    directory = Path(directory)
    sections = []
    for scene_id in scene_ids:
        source = directory / f'elaborate_{scene_id}.photography_plan.md'
        if source.is_file():
            sections.append(f'## Scene {scene_id}\n\n' + source.read_text().strip())
    if sections:
        output = directory / 'program.photography.md'
        write_text_atomic(output, '\n\n'.join(sections) + '\n')
        return output
    return None

def elaborate_narrative(film, *, llm=None, model, max_tokens=16000, out_dir=None, retries=2, extra_skill_text=None, mounted_skills=None, feedback=None):
    from vol.program import CompileError as _errors_CompileError
    from models.runtime import default_llm
    from models.runtime import parse_json
    from models.runtime import llm_call_context
    from vol.artifacts import write_json_atomic
    from vol.artifacts import write_text_atomic
    validate_narrative(film)
    document = narrative_document(film)
    current_photography = {}
    if feedback:
        for scene in film.scenes:
            current_shots = [{'id': shot.id, **copy.deepcopy(shot.cinematography)} for shot in scene.shots if shot.nested and (shot.cinematography or {}).get('narrative_schema') == VERSION]
            if current_shots:
                for current in current_shots:
                    for take in current.get('takes', []):
                        take.pop('transition_out', None)
                current_photography[scene.id] = current_shots
    out = Path(out_dir) if out_dir else None
    from skills import load_skill
    from tools.registry import _tool_system_prompt
    tool_prompt = _tool_system_prompt('vol-elaborate')
    field_contract = FIELD_CONTRACT.read_text(encoding='utf-8').partition('\n## Downstream independent prompt LLM')[0]
    mounted_skills = list(mounted_skills or [])
    system = '\n\n'.join((text.strip() for text in (tool_prompt, field_contract, extra_skill_text) if text))
    from vol.program import _model_allowed_durations
    duration_options = {name: [duration for duration in _model_allowed_durations(name) if 4 <= duration <= 15] for name in dict.fromkeys((film.video_model, film.follow_video_model))}
    system += '\n\nSupported generation durations in seconds by video model: ' + json.dumps(duration_options) + '. Choose a supported total for each Shot; individual Take and Beat durations may be fractional. Account for the entire chosen interval in the directed action and viewing progression. Do not rely on automatic end padding to complete the Shot.'
    if current_photography:
        system += '\n\nUse current_scene_photography and review_feedback to develop the revised photography plan, then provide its matching JSON. When carrying forward compiled durations, subtract provider_end_hold_s from the final Beat or Insert of its Shot.'
    fingerprint_inputs = {'document': document, 'system': system, 'model': model}
    if feedback:
        fingerprint_inputs['review_feedback'] = feedback
    if current_photography:
        fingerprint_inputs['current_scene_photography'] = current_photography
    fingerprint = _sha(fingerprint_inputs)
    cache_path = out / 'program.elaborated.json' if out else None
    cache = json.loads(cache_path.read_text()) if cache_path and cache_path.exists() else {}
    if cache and (cache.get('fingerprint') != fingerprint or cache.get('schema_version') != VERSION):
        fail('Cached elaboration inputs changed: preserve this run and use a new directory')
    if out:
        out.mkdir(parents=True, exist_ok=True)
        write_json_atomic(out / 'program.narrative.json', document)
        write_json_atomic(out / 'program.built.json', document)
    saved = {s['id']: s['shots'] for s in cache.get('scenes', [])}
    for scene in film.scenes:
        nested = [s for s in scene.shots if getattr(s, 'nested', False)]
        if not nested:
            continue
        if scene.id in saved:
            validate_design(film, scene, saved[scene.id])
            _apply_design(film, scene, saved[scene.id])
            continue
        packet = {'film_context': document, 'active_scene': scene.id, 'active_scene_shot_ids': [shot.id for shot in nested], 'previous_scene_photography': saved}
        if feedback:
            packet['review_feedback'] = feedback
        if scene.id in current_photography:
            packet['current_scene_photography'] = current_photography[scene.id]
        user = json.dumps(packet, ensure_ascii=False)
        if out:
            write_text_atomic(out / f'elaborate_{scene.id}.request.txt', system + '\n\n' + user)
        for attempt in range(1, retries + 2):
            with llm_call_context(role='elaborate-cinematography', skills=mounted_skills, scene=scene.id, attempt=attempt):
                raw = (llm or default_llm)(system_prompt=system, user_prompt=user, model=model, max_tokens=max_tokens)
            if out:
                write_text_atomic(out / f'elaborate_{scene.id}.attempt{attempt}.txt', raw)
            try:
                photography_plan, response = _parse_director_response(raw)
                if response.get('error'):
                    fail(str(response))
                designs = response['shots']
                validate_design(film, scene, designs, require_directing=True)
                _apply_design(film, scene, designs)
                if out and photography_plan:
                    write_text_atomic(out / f'elaborate_{scene.id}.photography_plan.md', photography_plan + '\n')
                break
            except (ValueError, TypeError, KeyError, _errors_CompileError) as exc:
                if attempt == retries + 1:
                    raise
                user += '\nInvalid previous result:\n' + raw + '\nRepair:\n' + str(exc)
        saved[scene.id] = designs
        if cache_path:
            write_json_atomic(cache_path, {'schema_version': VERSION, 'fingerprint': fingerprint, 'model': model, 'scenes': [{'id': k, 'shots': v} for k, v in saved.items()]})
    from vol.program import normalize
    from vol.program import validate
    normalize(film)
    validate(film)
    if out:
        export_photography_plan(out, [scene.id for scene in film.scenes])
        write_text_atomic(out / 'program.storyboard.md', storyboard_markdown(film))

def storyboard_markdown(film):
    lines = [f"# {film.title}{'：elaborate 摄影结果'}", '']
    for sc in film.scenes:
        lines += [f'## Scene {sc.id}', sc.setting, '']
        for shot in sc.shots:
            if not shot.nested:
                continue
            lines += [f'### Shot {shot.id} · {shot.resolved_duration}s', '']
            for key, label in (('direction', '导演意图'), ('look', '光色')):
                if (value := shot.cinematography.get(key)):
                    lines.append(f'{label}：{(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))}')
            for take in shot.takes:
                d = take.design
                lines += [f"Take {take.id} · {d['time_range_s']}s", f"{'观看目的：'}{d['purpose']}", '摄影：' + json.dumps(d['camera'], ensure_ascii=False), '调度：' + d['blocking'], '结束/衔接：' + json.dumps(d['transition_out'], ensure_ascii=False), '连续性：' + '；'.join(d.get('continuity', [])), '']
                if 'insert' in d:
                    lines.append(f"{'- 插入镜：承接 Beat '}{d['insert']['after_beat']}")
                for target in d.get('visual_targets', []):
                    lines.append(f"{'- 关键画面 +'}{target['offset_s']:g}s：{target['image']}")
                for b, p in zip(take.beats, d.get('beats', [])):
                    lines += [f"- Beat {b.id} {p['time_range_s']}s：{b.action}", *([f"{'  意图（Program）：'}{b.intention}"] if b.intention else []), *([f"{'  情绪与发展（Program）：'}{b.emotion}"] if b.emotion else []), f"{'  观众信息（Program）：'}{b.audience_information}", f"{'  本段表演（Elaborate）：'}{p['performance']}"]
                lines += ['']
    return '\n'.join(lines) + '\n'
