"""Prompts tool implementation."""
from __future__ import annotations
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
from pathlib import Path as Path
import copy as copy
import hashlib as hashlib
import json as json
PROMPT_VERSION = 'shot_prompt_llm_v2'
PROVIDER_TAIL_CONTRACT = 'When provider_end_hold_s is present, content_duration_s marks the end of the authored event timing. Use the remaining time in the same Take to carry its closing action, speed and camera trend. Keep an authored still ending still. Preserve authored event times, cuts and visual target offsets. Add no story event in the extra interval.'
PROMPT_SYSTEM = 'You write ONE coherent video-model prompt from a checked VOL Shot plan.\nYou are NOT a director here. Preserve take count/order, camera, framing, movement,\nblocking, beat action/order, performance rhythm, timing, continuity and reveal order.\nJoin the already-approved decisions into natural visual prose.\nAn event_phase marks consecutive slices of ONE source event across camera cuts.\nContinue its world time and action phase; do not restart the source action or\nrepeat an earlier reveal. The first slice carries the shared event context.\nOnly assigned dialogue belongs to a slice; a continuous sound may bridge a cut.\nUse a supplied look and the visible images in visual_targets to express the\nauthored changes. Integrate them in chronological order as screen action.\nscript_context is background context for inherited music/setting and reveal order;\nrender ONLY the active shot\'s take/beat events, never other screenplay passages.\nIf optional focus/lighting/sound is absent, inherit explicit scene/script constraints\nor leave it unspecified. Do not invent shallow depth, rack focus, light changes,\nnew sound events or a different camera to make the wording more cinematic. Do not list JSON field\nnames, raw state dictionaries, beat IDs or separate explanations of character intention.\nTranslate intention/emotion/audience information into the provided visible performance\nand photography; do not invent another shot, action, reaction, cut or target reveal.\nReturn ONLY internal JSON {"shared_description":string,"takes":[\n {"id":same_take_id,"beat_ids":[same beat IDs in order],"description":string}]}.\nshared_description integrates only common environment, appearance/style and actual\nreference roles. Each take.description is a fluent paragraph integrating camera,\nsubject staging, chronological action, changes of speed, important sound and landing.\nDo not repeat the common character sheet in every take. Keep source dialogue verbatim\nwithin its take, including speaker and offscreen status; never invent lines.\nAn insert-only Take uses its own camera, blocking and purpose. Its beat_ids\nis empty. Start from the preceding Take\'s outgoing state and describe how\nthe same action continues or what the new view reveals.\nThe caller adds exact take time ranges and cut labels; do not add a second timeline,\nshot list or sections inside description. Include local pauses and performance rhythm\nnaturally. No compression that drops necessary action or continuous hand ownership.\nUse only actually supplied reference numbering; no fabricated Picture/Video tags.\nWithout a roster use textual identity/environment descriptions, not claims of attachments.\nProse uses the source script language.\nModel-writing knowledge below guides phrasing/reference roles, not new photography.\nIts example section layouts do not replace this internal JSON output contract.\n' + PROVIDER_TAIL_CONTRACT

def _sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def prompt_material(film, shot, *, roster=None, world_state_context=None):
    """Resolve IDs ONCE; never feed both full program and repeated photography blobs."""
    if not getattr(shot, 'nested', False) or not shot.cinematography:
        raise ValueError('Shot prompt requires elaborated nested takes')
    from vol.program import Follow
    scene = film.find_scene(shot.scene_id)
    entities = shot.resolved_entities if shot.resolved_entities is not None else shot.entities if shot.entities is not None else scene.entities
    packet = {'shot_id': shot.id, 'duration_s': shot.resolved_duration or shot.duration, 'video_model': shot.resolved_video_model or film.video_model, 'scene': scene.setting, 'entities': [{'id': e.id, 'description': e.description, **({'voice': e.voice} if e.voice else {}), **({'states': dict(e.states)} if e.states else {})} for e in entities], 'takes': []}
    if any((isinstance(e, Follow) for e in shot.resolved_inputs or shot.inputs or [])):
        packet['input_mode'] = 'previous_tail'
    if getattr(shot, 'emotion', None):
        packet['emotion'] = shot.emotion
    if film.global_script:
        packet['script_context'] = film.global_script
    if film.global_style_description:
        packet['style'] = film.global_style_description
    packet.update({key: shot.cinematography[key] for key in ('direction', 'look') if key in shot.cinematography})
    if roster:
        packet['reference_roster'] = roster
    if world_state_context:
        packet['prior_world_state'] = world_state_context
    hold = shot.cinematography.get('provider_end_hold_s', 0)
    if hold:
        packet['content_duration_s'] = shot.cinematography.get('content_duration_s', round(packet['duration_s'] - hold, 6))
        packet['provider_end_hold_s'] = hold
    packet['takes'] = merged_takes(shot)
    return packet

def merged_takes(shot):
    """Join narrative and photography once, shared by prompt and execution paths."""
    rows = []
    source_by_id = {beat.id: beat for beat in shot.source_beats}
    occurrences = {}
    for take in shot.takes:
        timed_ids = []
        for row in (take.design or {}).get('beats', []):
            beat_id = row.get('id') if isinstance(row, dict) else None
            if not isinstance(beat_id, str) or beat_id not in source_by_id:
                raise ValueError(f'Shot {shot.id} Take {take.id} refers to unknown source Beat {beat_id!r}')
            timed_ids.append(beat_id)
            occurrences[beat_id] = occurrences.get(beat_id, 0) + 1
        if timed_ids != [beat.id for beat in take.beats]:
            raise ValueError(f'Shot {shot.id} Take {take.id} timed Beat IDs differ from its compiled Beat bindings')
    seen = {}
    for take in shot.takes:
        d = copy.deepcopy(take.design)
        if not d:
            raise ValueError('Unelaborated take ' + take.id)
        if 'framing_start' in d['camera']:
            cam = d['camera']
            d['camera'] = {'framing': cam['framing_start'] + ' → ' + cam['framing_end'], 'viewpoint': cam['viewpoint'], 'movement': '；'.join((cam[k] for k in ('movement', 'movement_trigger', 'movement_landing'))), **{k: cam[k] for k in ('focus', 'lighting') if cam.get(k)}}
        merged = {k: d[k] for k in ('id', 'purpose', 'camera', 'blocking', 'time_range_s', 'state_in', 'state_out', 'continuity', 'sound', 'visual_targets') if d.get(k)}
        if d.get('transition_out'):
            merged['transition_out'] = d['transition_out']
        elif d.get('cut_out'):
            merged['transition_out'] = {'kind': 'end' if take is shot.takes[-1] else 'cut', 'cue': d['cut_out']}
        if 'insert' in d:
            after_beat = d['insert']['after_beat']
            if after_beat not in source_by_id:
                raise ValueError(f'Shot {shot.id} Take {take.id} inserts after unknown source Beat {after_beat!r}')
            merged['insert'] = {'after_beat': after_beat}
        merged['beats'] = []
        for timed in d.get('beats', []):
            source = source_by_id[timed['id']]
            number = seen.get(source.id, 0)
            count = occurrences[source.id]
            serialized = source.to_dict()
            row = serialized if number == 0 else {'id': source.id}
            if number:
                row.update({key: copy.deepcopy(serialized.get(key, '')) for key in ('intention', 'emotion', 'audience_information')})
            if count > 1:
                row['event_phase'] = 'start' if number == 0 else 'finish' if number == count - 1 else 'continue'
                if number < count - 1:
                    row.pop('state_out', None)
                elif source.state_out:
                    row['state_out'] = copy.deepcopy(serialized['state_out'])
            if 'dialogue_indices' in timed:
                row['dialogue'] = [copy.deepcopy(serialized['dialogue'][i]) for i in timed['dialogue_indices']]
            seen[source.id] = number + 1
            row['performance'] = timed['performance']
            row['time_range_s'] = timed['time_range_s']
            merged['beats'].append({k: v for k, v in row.items() if v not in ({}, [], None, '')})
        rows.append(merged)
    return rows

def _validate_text(value, packet):
    if not isinstance(value, dict) or set(value) != {'shared_description', 'takes'}:
        raise ValueError('Prompt writer must return shared_description and takes')
    if not isinstance(value['shared_description'], str) or not value['shared_description'].strip():
        raise ValueError('Missing coherent shared description')
    rows = value['takes']
    if not isinstance(rows, list) or any((not isinstance(r, dict) for r in rows)) or [r.get('id') for r in rows] != [t['id'] for t in packet['takes']]:
        raise ValueError('Prompt writer changed take coverage/order')
    for row, take in zip(rows, packet['takes']):
        if set(row) != {'id', 'beat_ids', 'description'} or row['beat_ids'] != [b['id'] for b in take['beats']]:
            raise ValueError('Prompt writer changed beat coverage/order')
        if not isinstance(row['description'], str) or not row['description'].strip():
            raise ValueError('Missing integrated take prose')
        for beat in take['beats']:
            for line in beat.get('dialogue', []):
                if line['text'] not in row['description']:
                    raise ValueError('Prompt writer omitted/changed verbatim dialogue: ' + line['text'])

def _render(value, packet):
    lines = ['integrated_multimodal_description:', value['shared_description'].strip()]
    if packet.get('reference_roster'):
        roster = packet['reference_roster']
        lines += ['实际参考绑定：' + (roster if isinstance(roster, str) else json.dumps(roster, ensure_ascii=False))]
    for i, (row, take) in enumerate(zip(value['takes'], packet['takes']), 1):
        a, b = take['time_range_s']
        kind = '连续承接前段' if packet.get('input_mode') == 'previous_tail' else '开场'
        if i > 1:
            prev = packet['takes'][i - 2].get('transition_out', {})
            kind = '硬切' if prev.get('kind') == 'cut' else '连续承接'
        lines += [f'[Shot {i}] {a:.3f}s—{b:.3f}s（{kind}）', row['description'].strip()]
    hold = packet.get('provider_end_hold_s', 0)
    if hold:
        lines.append(f"{'原定事件时序到 '}{packet['content_duration_s']:g}{'s。其后 '}{hold:g}{' 秒延续同一镜末端的动作、速度和运镜趋势。原定静止则保持静止。保持原定事件和切点，不新增事件。'}")
    return '\n\n'.join(lines)

def build_shot_prompt(film, shot, *, roster=None, world_state_context=None, llm=None, model='gpt-6.1-sol', max_tokens=8000, out_dir=None, retries=2, allow_llm=True, reference_fingerprint=None, extra_skill_text=None):
    from models.runtime import _current_call_ctx
    from models.runtime import default_llm
    from models.runtime import parse_json
    from models.runtime import llm_call_context
    from vol.artifacts import write_json_atomic
    from vol.artifacts import write_text_atomic
    from skills import load_skill
    packet = prompt_material(film, shot, roster=roster, world_state_context=world_state_context)
    system = PROMPT_SYSTEM
    writing_skills = list(_current_call_ctx().get('skills', []))
    if extra_skill_text:
        system += '\n' + extra_skill_text
    fingerprint = _sha({'version': PROMPT_VERSION, 'material': packet, 'system': system, 'model': model, 'reference_fingerprint': reference_fingerprint})
    folder = Path(out_dir) / 'prompt_calls' / shot.id / fingerprint if out_dir else None
    if folder and (folder / 'result.json').exists():
        value = json.loads((folder / 'result.json').read_text())
        _validate_text(value, packet)
        return _render(value, packet)
    if not allow_llm:
        raise RuntimeError('Missing matching final-prompt checkpoint; --skip-llm cannot author it')
    user = json.dumps(packet, ensure_ascii=False)
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
        write_json_atomic(folder / 'material.json', packet)
        write_text_atomic(folder / 'system.txt', system)
    for attempt in range(1, retries + 2):
        with llm_call_context(role='shot-prompt-writer', skills=writing_skills, shot_id=shot.id, attempt=attempt):
            raw = (llm or default_llm)(system_prompt=system, user_prompt=user, model=model, max_tokens=max_tokens)
        if folder:
            write_text_atomic(folder / f'attempt{attempt}.txt', raw)
        try:
            value = parse_json(raw)
            _validate_text(value, packet)
            break
        except (ValueError, TypeError, KeyError) as exc:
            if attempt == retries + 1:
                raise
            user += '\nPrevious output:\n' + raw + '\nRepair the output/coverage error:\n' + str(exc)
    prompt = _render(value, packet)
    if folder:
        write_json_atomic(folder / 'result.json', value)
        write_json_atomic(folder / 'metadata.json', {'version': PROMPT_VERSION, 'fingerprint': fingerprint, 'model': model, 'take_ids': [t.id for t in shot.takes], 'media_submitted': False})
        write_text_atomic(folder / 'prompt.txt', prompt + '\n')
    return prompt

def export_shot_prompts(film, out_dir, *, llm=None, model='gpt-6.1-sol', max_tokens=8000, allow_llm=True, skill_text=None):
    from vol.artifacts import write_json_atomic
    from vol.artifacts import write_text_atomic
    from tools.authoring.photography import _emit_compiled
    out = Path(out_dir)
    records = []
    print('[vol] SHOT PROMPTS: independent LLM integrates each checked Shot')
    for shot in film.all_shots():
        if not getattr(shot, 'nested', False):
            continue
        prompt = build_shot_prompt(film, shot, llm=llm, model=model, max_tokens=max_tokens, out_dir=out, allow_llm=allow_llm, extra_skill_text=skill_text)
        path = out / 'prompts' / f'{shot.id}.txt'
        write_text_atomic(path, prompt + '\n')
        shot.final_prompt = shot.video_prompt = prompt
        per_shot = out / 'shots' / f'{shot.id}.json'
        if per_shot.exists():
            rec = json.loads(per_shot.read_text())
            rec['final_prompt'] = rec['video_prompt'] = prompt
            write_json_atomic(per_shot, rec)
        records.append({'shot_id': shot.id, 'path': str(path.resolve()), 'sha256': hashlib.sha256(prompt.encode()).hexdigest(), 'take_ids': [t.id for t in shot.takes], 'duration_s': shot.resolved_duration, 'references': [], 'media_submitted': False})
    write_json_atomic(out / 'program.prompts.json', {'schema_version': PROMPT_VERSION, 'shots': records})
    _emit_compiled(film, out)
    return records
import re as re
PREVIEW_VERSION = 2

def preview_first_prompt(film, *, out_dir, ctx, model, max_tokens=12000, allow_llm=True, skill_text=None, mounted_skills=None):
    """Model-ready TEXT prompt. No fabricated references/whitebox, no media job."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    if film.all_shots() and getattr(film.all_shots()[0], 'nested', False):
        records = export_shot_prompts(film, out_dir, llm=ctx.llm, model=ctx.prompt_rewrite_model or model, max_tokens=max_tokens, allow_llm=allow_llm, skill_text=skill_text)
        return Path(records[0]['path'])
    from skills import load_skill
    from models.capabilities import model_features
    if model_features(film.video_model).get('prompt_format') != 'h3':
        raise ValueError('Text preview requires a model declaring the H3 prompt format')
    shot = film.all_shots()[0]
    out = Path(out_dir) / 'shots' / shot.id
    out.mkdir(parents=True, exist_ok=True)
    scene = film.find_scene(shot.scene_id)
    skills = list(mounted_skills or [])
    skill_text = str(skill_text or '')
    description_language = 'zh-CN' if re.search('[\\u4e00-\\u9fff]', film.global_script) else 'source language'

    def subject_record(entity):
        states = dict(getattr(entity, 'states', None) or {})
        active = {label: text for label, text in states.items() if label in shot.beat or label.replace('_', ' ') in shot.beat or (text and text in shot.beat)}
        if states and (not active):
            label = next(iter(states))
            active = {label: states[label]}
        return {'id': entity.id, 'description': entity.description, 'states_in_this_segment': active, 'voice': entity.voice}
    material = json.dumps({'scene': scene.setting, 'beat': shot.beat, 'style': film.global_style_description, 'on_screen': [subject_record(e) for e in shot.resolved_entities], 'description_language': description_language, 'duration_s': shot.resolved_duration}, ensure_ascii=False)
    fingerprint = hashlib.sha256((str(PREVIEW_VERSION) + material + json.dumps(shot.cinematography, ensure_ascii=False) + model + skill_text).encode()).hexdigest()
    prompt_path = out / 'final_video_prompt.txt'
    meta_path = out / 'prompt_metadata.json'
    if prompt_path.exists() and meta_path.exists() and (json.loads(meta_path.read_text()).get('fingerprint') == fingerprint):
        return prompt_path
    prompt = rewrite_prompt({'user_input': material, 'film': film, 'node_id': shot.id, 'duration': shot.resolved_duration, 'model': model, 'max_tokens': max_tokens, 'description_language': description_language, 'prompt_mode': 'direct', 'mounted_skills': skills, 'skill_text': skill_text}, ctx)
    _state_io_write_text_atomic(prompt_path, prompt + '\n')
    _state_io_write_json_atomic(meta_path, {'fingerprint': fingerprint, 'shot_id': shot.id, 'video_model': film.video_model, 'duration_s': shot.resolved_duration, 'status': 'text_prompt_preview', 'media_submitted': False, 'blender_verified': False, 'references': [], 'note': '纯文本生成格式；尚无角色图、场景图或 Blender 白模。正式 RUN 会依据实际输入更新引用与经校验的机位。'})
    return prompt_path
CONTRACT = 'ELABORATE EXECUTION CONTRACT: Shot is one video request, Take is one\ncontinuous camera view, Beat is narrative/action, NOT a cut. Preserve the elaborated\nTake IDs/order/count, camera, blocking, Beat action/performance ranges and real cut\ntimes. A Beat ID shared by consecutive Takes is one continuous event. Carry its\nworld time and use the performance for the current slice without restarting the\noriginal action. Optional focus/light/state/sound omission means inherit explicit context or\nleave unspecified; it is not a request for new photography. Only references actually\nprovided may be bound. The Shot entity roster supplies identity assets, not proof\nthat every asset is visible at time zero. Derive visibility from current Beat actions\nand blocking; missing Take.on_screen is NOT an empty-shot instruction. Do not add\ntechnical lead-ins, detailed anatomical rigs, cuts or repeated actions. Translate the plan into\nexecutable geometry/timing, then review the actual result. A planning prompt or JSON\ndoes not prove any whitebox has been rendered or accepted. If execution contradicts\nthis design, repair/review upstream rather than hide the deviation in final prose.'

def is_nested_design(shot):
    return bool(getattr(shot, 'nested', False) and getattr(shot, 'cinematography', None))

def execution_packet(film, shot, *, roster=None, world_state_context=None):
    packet = prompt_material(film, shot, roster=roster, world_state_context=world_state_context)
    if getattr(shot, 'generation_lead_in_s', 0):
        packet['generation_lead_in_s'] = shot.generation_lead_in_s
    return packet

def shot_summary(shot):
    """Adjacent context is story/state only, not a second camera design to copy."""
    if getattr(shot, 'nested', False):
        beats = shot.source_beats
        result = {'shot_id': shot.id, 'scene_id': shot.scene_id, 'actions': [b.action for b in beats]}
        if getattr(shot, 'emotion', None):
            result['emotion'] = shot.emotion
        if beats:
            result['beats'] = [{key: getattr(b, key) for key in ('id', 'intention', 'emotion', 'audience_information', 'performance') if getattr(b, key)} for b in beats]
            if (shot.cinematography or {}).get('direction'):
                result['direction'] = shot.cinematography['direction']
            result['state_in'] = beats[0].state_in
            result['state_out'] = {k: v for b in beats for k, v in b.state_out.items()}
        return result
    return {'shot_id': shot.id, 'scene_id': shot.scene_id, 'beat': shot.beat}

def whitebox_planning_material(film, shot, *, roster=None, world_state_context=None):
    """Render the existing eight-block execution brief without re-storyboarding."""
    packet = execution_packet(film, shot, roster=roster, world_state_context=world_state_context)
    text = lambda value: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    context = {k: v for k, v in packet.items() if k != 'takes'}
    contract = CONTRACT + ('\n' + PROVIDER_TAIL_CONTRACT if packet.get('provider_end_hold_s') else '')
    lines = ['SCENE CONTEXT', text(context), contract, 'ACTIVE REFERENCES', text(roster) if roster else '尚未绑定参考编号；不得虚构附件。', '白模尚未生成；本稿是执行设计，不是已渲染视频的观察记录。', 'ACTION TIMING']
    dialogue, photography, performance, sound, constraints = ([], [], [], [], [])
    for index, take in enumerate(packet['takes'], 1):
        a, b = take['time_range_s']
        camera = {'take_id': take['id'], 'range_s': [a, b], 'purpose': take['purpose'], 'camera': take['camera'], 'blocking': take['blocking'], 'transition_out': take['transition_out']}
        if take.get('visual_targets'):
            camera['visual_targets'] = take['visual_targets']
        photography.append(text(camera))
        if 'insert' in take:
            lines.append(f"{a:.3f}s-{b:.3f}s: Take {index} / {take['id']}{' / 插入镜，承接 Beat '}{take['insert']['after_beat']}：{take['purpose']}")
        for beat in take['beats']:
            start, end = beat['time_range_s']
            phase = beat.get('event_phase')
            if phase == 'continue':
                action = '延续同一动作。'
            elif phase == 'finish':
                action = '完成同一动作。'
            else:
                action = beat['action']
            lines.append(f"{start:.3f}s-{end:.3f}s: Take {index} / {take['id']} / Beat {beat['id']}：{action}{' 表演：'}{beat['performance']}")
            performance.append(text({k: beat[k] for k in ('id', 'intention', 'emotion', 'audience_information', 'state_in', 'state_out') if beat.get(k)}))
            dialogue.extend(beat.get('dialogue', []))
            constraints.extend(beat.get('continuity', []))
        if take.get('sound'):
            sound.append(take['sound'])
        constraints.extend(take.get('continuity', []))
    lines += ['对白', text(dialogue) if dialogue else '原文无本段对白，不新增对白。', '摄影与美术', '\n'.join(photography), '表演与物理', '\n'.join(performance), '声音', text(sound) if sound else '沿用原剧本和场景中明确的声音要求，不另造事件。', '负面约束', CONTRACT, text(list(dict.fromkeys(constraints)))]
    return '\n'.join(lines)
import math as math

def authored_beats(shot):
    """Local beat labels denote authored photographic units, not action phases."""
    text = getattr(shot, 'beat', '') or ''
    rows = re.findall('(?ms)^[ \\t]*beat-(\\d+)[：:]\\s*(.*?)(?=^[ \\t]*beat-\\d+[：:]|\\Z)', text)
    if rows and [int(n) for n, _ in rows] != list(range(1, len(rows) + 1)):
        raise ValueError('local beat labels must be consecutive from beat-1')
    if any((not body.strip() for _, body in rows)):
        raise ValueError('authored beat must contain a photographic description')
    return [{'id': f'beat-{n}', 'description': body.strip()} for n, body in rows]

def authored_takes(shot):
    camera = getattr(shot, 'cinematography', None)
    if not camera:
        return authored_beats(shot)
    if 'takes' in camera:
        return camera['takes']
    return [{'id': getattr(shot, 'take_id', None) or shot.id, 'duration_s': shot.resolved_duration or shot.duration}]

def validate_authored_takes(program, shot):
    expected = authored_takes(shot)
    actual = program['shots']
    lead = getattr(shot, 'generation_lead_in_s', 0)
    if lead:
        if len(actual) < 2 or not math.isclose(actual[0]['duration_s'], lead, abs_tol=0.001):
            raise ValueError(f'generation-only context requires a {lead:g}s first take, then the requested opening take')
    if not expected:
        return
    if len(actual) != len(expected):
        raise ValueError(f'authored storyboard requires exactly {len(expected)} camera takes')
    if (getattr(shot, 'cinematography', None) or {}).get('schema_version', 0) >= 2:
        for planned, rendered in zip(expected, actual):
            if not math.isclose(planned['duration_s'], rendered['duration_s'], abs_tol=0.001):
                raise ValueError('Blender must preserve the authored internal cut times')
from typing import Optional
from vol.program import Film as _model_Film
import re
_SHOT_LABEL_RE = re.compile('\\bShot\\s+\\d+\\s*:')

def _fix_shot_label_newlines(text: str) -> str:
    if not text:
        return text
    positions = [m.start() for m in _SHOT_LABEL_RE.finditer(text)]
    if len(positions) < 2:
        return text
    prefix = text[:positions[0]]
    segments = [text[positions[i]:positions[i + 1]] for i in range(len(positions) - 1)]
    segments.append(text[positions[-1]:])
    return prefix + '\n'.join((seg.rstrip() for seg in segments))

def rewrite_prompt(inputs: dict, ctx: 'tools_ToolContext') -> str:
    from typing import Optional as tools_Optional
    from pathlib import Path as tools_Path
    from tools.registry import _TOOL_PROMPT_DIR as tools__TOOL_PROMPT_DIR
    from tools.registry import _compose_system as tools__compose_system
    from tools.registry import _existing_path as tools__existing_path
    from tools.registry import _require_text as tools__require_text
    from tools.registry import _tool_system_prompt as tools__tool_system_prompt
    import hashlib as tools_hashlib
    import json as tools_json
    user_input = tools__require_text(inputs, 'user_input', 'prompt-rewrite')
    prompt_mode = inputs.get('prompt_mode') or {'video-previs-flow': 'whitebox', 'video-r2v-flow': 'direct'}.get(inputs.get('requested_flow'))
    recovery = inputs.get('native_prompt_recovery')
    if recovery:
        if not inputs.get('review_candidate') or not isinstance(recovery, dict):
            raise ValueError('Frozen native prompt recovery requires its actual review candidate')
        prompt_path = tools_Path(recovery['prompt_path']).resolve()
        run_dir = getattr(getattr(ctx, 'film_state', None), 'run_dir', None)
        if not run_dir or not prompt_path.is_relative_to(tools_Path(run_dir).resolve()):
            raise ValueError('Frozen native prompt must belong to the actual film')
        for path, digest in recovery.get('bindings', {}).items():
            if not tools_Path(path).is_file() or tools_hashlib.sha256(tools_Path(path).read_bytes()).hexdigest() != digest:
                raise ValueError('Frozen native prompt recovery binding changed')
        path = tools_Path(recovery['prompt_path'])
        if not recovery.get('bindings') or str(path) not in recovery['bindings'] or recovery.get('native_author_model') != str(inputs.get('prompt_rewrite_model') or inputs.get('model') or 'gpt-6.1-sol') or (not recovery.get('actual_native_author_output_matched')):
            raise ValueError('Frozen native prompt recovery has no unchanged author provenance')
        return path.read_text().strip()
    if prompt_mode == 'whitebox' and inputs.get('work_dir') and (not inputs.get('review_candidate')):
        from tools.blender.resume import failed_execution_material
        failed_material = failed_execution_material(inputs['work_dir'])
        if failed_material is not None:
            return failed_material
        from tools.blender.tool import _recoverable_unreviewed_renders
        from tools.blender.tool import _verified_resume_pin
        source_work = tools_Path(inputs['work_dir'])
        if inputs.get('recover_unreviewed_render') and _recoverable_unreviewed_renders(source_work) or _verified_resume_pin(source_work):
            return (source_work / 'previs_planning_prompt.txt').read_text().strip()
        if inputs.get('recover_preserved_review') and (source_work / 'previs_attempts/replan_failure.json').is_file() and (source_work / 'previs_planning_prompt.txt').is_file():
            return (source_work / 'previs_planning_prompt.txt').read_text().strip()
    system = tools__compose_system(tools__tool_system_prompt('prompt-rewrite'), inputs.get('skill_text'))
    film = inputs.get('film')
    if film and film.find_scene(inputs.get('node_id')) is not None:
        layout = inputs.get('location_reference_layout') or ('single_overview' if inputs.get('blender_previs') else 'dual_panel')
        if layout not in ('single_overview', 'dual_panel'):
            raise ValueError('Unknown location_reference_layout')
        user_input = f'[LOCATION REFERENCE LAYOUT — CALL-SITE FACT]\nlocation_reference_layout={layout}. Follow this actual single/dual image contract from the image skill; do not default every location image to two panels.\n\n' + user_input
    planned_shot = next((s for s in film.all_shots() if s.id == inputs.get('node_id')), None) if film else None
    if planned_shot and 'cinematic-shot-breakdown' in (inputs.get('mounted_skills') or []):
        try:
            material_record = tools_json.loads(user_input)
        except (ValueError, TypeError):
            material_record = None
        if isinstance(material_record, dict) and material_record.get('beat') == planned_shot.beat:
            material_record.pop('beat')
            user_input = tools_json.dumps(material_record, ensure_ascii=False)
    planned_count = 0
    if planned_shot and getattr(planned_shot, 'generation_lead_in_s', 0):
        lead = planned_shot.generation_lead_in_s
        user_input = f'[EXPLICIT GENERATION-ONLY CONTEXT]\nThe authored first take is a 0–{lead:g}s establishing wide view. At exactly {lead:g}s cut to the authored narrative opening. Keep the full source timeline for native critic. No dialogue, reveal or indispensable action in the disposable context; preserve narrative start state. Concat removes exactly {lead:g}s of video and matching native-PTS audio; total generated duration already includes it and must meet the actual model limits. Do not compress story action or silently add duration.\n\n' + user_input
    if planned_shot:
        from tools.authoring.prompts import authored_beats
        beats = authored_beats(planned_shot)
        if beats and (not planned_shot.cinematography):
            planned_count = len(beats)
            user_input = f"[AUTHORITATIVE STORYBOARD — {planned_count} CAMERA TAKE(S)]\nLocal beat-1, beat-2, ... are already designed photographic units. Map them one-to-one, in order, to [Shot 1], [Shot 2], ... in the model prompt. Preserve each beat's camera, framing, motion, sound and dialogue. Derive compact cut times within the total duration; no per-beat seconds have been locked. Multiple actions inside a beat do not introduce extra cuts. Do not replay an ongoing action across cuts. The resolved visible-entity roster is authoritative; an empty roster is an environment-only image.\n\n" + user_input
    if planned_shot and planned_shot.beat.startswith('画面描述：\n'):
        user_input = '[MERGED STORYBOARD]\nThe visual descriptions in this beat are already designed, merged in playback order. Preserve their framing, camera intent, order and associated sound/dialogue. Refine execution timing within the total duration, without adding a new coverage design. This is not a fixed-count/timestamp take list. Never replay completed actions or spoken words. Scene context alone does not add visible characters. The resolved entity roster is authoritative; an empty roster is an environment-only image.\n\n' + user_input
    if planned_shot and getattr(planned_shot, 'cinematography', None):
        from tools.authoring.prompts import authored_takes
        planned_count = len(authored_takes(planned_shot))
        visibility_instruction = 'Shot.resolved_entities is the reference-asset roster, not visibility at every instant. Derive visible subjects from each Beat and blocking. Missing Take.on_screen is not an empty shot. ' if getattr(planned_shot, 'nested', False) else "Each take's explicit on_screen list controls visibility; an explicit empty list means an environment-only view. "
        user_input = f'[AUTHORITATIVE STORYBOARD — {planned_count} CAMERA TAKE(S)]\nRealize the authored camera, crop, focus, facing, motion, opening, ending, cut and sound decisions below. Preserve every declared take and its allocated duration/internal cut time. Do not invent cuts or replay adjacent shots. Adapt prose to the model and actual inputs. ' + visibility_instruction + 'Scene context describes the shared world; it does not authorize adding offscreen entities into this take. If infeasible, request a directing replan instead of silently changing the coverage.\n' + tools_json.dumps(planned_shot.cinematography, ensure_ascii=False) + '\n\n' + user_input
    if film and 'cinematic-shot-breakdown' in (inputs.get('mounted_skills') or []):
        shot = next((s for s in film.all_shots() if s.id == inputs.get('node_id')), None)
        if shot:
            from tools.blender.planning import narrative_context
            continuity = narrative_context(film, shot)
            continuity.pop('authored_beats', None)
            user_input = '[SHOT CONTINUITY]\n' + tools_json.dumps(continuity, ensure_ascii=False) + '\n\n' + user_input
    if inputs.get('description_language') == 'zh-CN':
        user_input = '[DELIVERY LANGUAGE]\nWrite all descriptive prose in Chinese. Keep required model headings and Subject/reference tags unchanged; preserve source dialogue verbatim.\n\n' + user_input
    if prompt_mode in ('whitebox', 'direct'):
        target_duration = inputs.get('duration')
        planning_contract = ''
        if prompt_mode == 'whitebox' and (not inputs.get('review_candidate')):
            planning_contract = 'stage: internal whitebox planning, not final rendering\nrequired_sections: SCENE CONTEXT / ACTIVE REFERENCES / ACTION TIMING / 对白 / 摄影与美术 / 表演与物理 / 声音 / 负面约束\nUse contiguous decimal-second action phases and intended camera takes. The whitebox has not yet been made; do not claim it is an input.\n'
        elif prompt_mode == 'direct' and _prompt_format(inputs,film) == 'h3':
            planning_contract = "stage: final H3 base-format prompt\nrequired_sections: integrated_multimodal_description / overall_soundscape / non_diegetic_music\nUse exactly these three plain headings, in this order. Keep subject definitions inside integrated_multimodal_description; do not use Ref2VA's six sections. Write contiguous decimal-second ranges directly inside the corresponding [Shot N] passages, covering the full duration. Do not repeat the actions in a separate ACTION TIMING section or another shot summary. Use the script's language for descriptive prose, keeping headings and tags unchanged.\n"
        user_input = f'[VIDEO OUTPUT CONTEXT]\nprompt_mode: {prompt_mode}\n' + planning_contract + (f'target_duration_s: {float(target_duration):.1f}\n' if target_duration is not None else '') + '[/VIDEO OUTPUT CONTEXT]\n\n' + user_input
    model = inputs.get('prompt_rewrite_model') or inputs.get('shot_breakdown_model') or ctx.prompt_rewrite_model
    vlm_model = model
    max_tokens = inputs.get('max_tokens', 32000)
    ws_ctx = inputs.get('world_state_context')
    if isinstance(ws_ctx, str) and ws_ctx.strip():
        user_input = (tools__TOOL_PROMPT_DIR / 'prior_world_state.txt').read_text(encoding='utf-8').strip() + f'\n{ws_ctx.strip()}\n\n[BASE MATERIAL — the actual prompt for THIS shot; keep it intact per the system rules]\n{user_input}'
    live_first: tools_Optional[tools_Path] = None
    ffo = inputs.get('first_frame_out')
    if ffo and tools_Path(str(ffo)).exists():
        live_first = tools_Path(str(ffo))
    else:
        flf = inputs.get('follow_last_frame')
        if flf and tools_Path(str(flf)).exists():
            live_first = tools_Path(str(flf))
    roster = inputs.get('roster')
    roster = roster.strip() if isinstance(roster, str) else ''
    film = inputs.get('film')

    def references(key):
        value = inputs.get(key) or []
        paths = [value] if isinstance(value, (str, tools_Path)) else value
        return [r for r in (tools__existing_path(p, ctx) for p in paths) if r]
    identity = references('references')
    location = references('location_references')
    memory = references('memory_references')
    if film is not None and (live_first is not None or identity or location or memory):
        from workflows.vol.tasks import _build_roster
        roster = _build_roster(first=live_first, identity=identity, location=location, memory=memory, film=film)
    if planned_shot and getattr(planned_shot, 'nested', False) and (prompt_mode == 'direct') and (not inputs.get('review_candidate')):
        from tools.authoring.prompts import build_shot_prompt
        from models.runtime import _run_dir_for_prompts
        reference_hashes = {str(p): tools_hashlib.sha256(p.read_bytes()).hexdigest() for p in ([live_first] if live_first else []) + identity + location + memory}
        return build_shot_prompt(film, planned_shot, roster=roster, world_state_context=inputs.get('world_state_context'), llm=ctx.llm, model=model, max_tokens=min(max_tokens, 12000), out_dir=_run_dir_for_prompts(ctx), reference_fingerprint=reference_hashes, extra_skill_text=inputs.get('skill_text'))
    if planned_shot and getattr(planned_shot, 'nested', False) and (prompt_mode == 'whitebox') and (not inputs.get('review_candidate')):
        from tools.authoring.prompts import whitebox_planning_material
        return whitebox_planning_material(film, planned_shot, roster=roster, world_state_context=inputs.get('world_state_context'))
    add_cinematic = inputs.get('add_cinematic')
    if roster or add_cinematic is not None:
        user_input = 'REFERENCE IMAGE ROSTER:\n' + (roster or 'none — this request has no reference images.') + '\n\n' + (f"add_cinematic = {('true' if add_cinematic else 'false')}\n\n" if add_cinematic is not None else '') + user_input
    image_list: list[str] = []
    seen_imgs: set[str] = set()

    def _add_img(p) -> None:
        if not p:
            return
        pp = tools_Path(str(p))
        if pp.exists() and str(pp) not in seen_imgs:
            seen_imgs.add(str(pp))
            image_list.append(str(pp))
    _add_img(live_first)
    for p in identity:
        _add_img(p)
    for p in location:
        _add_img(p)
    for p in memory:
        _add_img(p)
    from vol.context import author_evidence
    evidence_stage = 'prompt' if inputs.get('finished_first_frame') or inputs.get('review_candidate') else 'storyboard' if 'cinematic-shot-breakdown' in (inputs.get('mounted_skills') or []) or prompt_mode == 'whitebox' else 'scene' if film is not None and film.find_scene(inputs.get('node_id', '')) is not None else 'image_design'
    source_images, source_instruction = author_evidence(inputs, evidence_stage)
    for p in source_images:
        _add_img(p)
    user_input += source_instruction
    kf = inputs.get('keyframe_references')
    kf = [kf] if isinstance(kf, (str, tools_Path)) else kf or []
    kf_paths = [tools_Path(str(p)) for p in kf if p and tools_Path(str(p)).is_file()]
    if kf_paths:
        kb_lines = ["[KEYFRAME MEMORY — frames from a PRIOR finalized shot of what may be the SAME location; FOR PROMPT-WRITING REFERENCE ONLY. They will NOT be sent to the video model; do NOT treat them as this shot's own camera framing or copy their exact composition — use them only to keep entity placement / layout consistent.]"]
        for i, p in enumerate(kf_paths, start=len(image_list) + 1):
            kb_lines.append(f'@image{i}: prior-shot keyframe — {p.name}')
        user_input = '\n'.join(kb_lines) + '\n\n' + user_input
        for p in kf_paths:
            _add_img(p)
    if inputs.get('finished_first_frame'):
        from tools.blender.prompts import _h3_upload_roster
        upload_images, upload_roster, _ = _h3_upload_roster(inputs, ctx, tools_Path(inputs['work_dir']))
        image_list = [str(p) for p in upload_images]
        image_list.extend((p for p in source_images if p not in image_list))
        user_input = '[APPROVED OPENING REFERENCE ROSTER — replaces all old picture numbering]\n' + tools_json.dumps(upload_roster, ensure_ascii=False) + '\n<Video 1> remains the original whitebox camera/path/timing reference. Remap ALL old Picture labels by their actual roles. Use [keyframe completion + reference generation]. Define <Picture 1> separately as the finished opening frame and include its retention entry. Begin from its composition and finished appearance, then continue along the valid whitebox camera and world routes, with natural joint motion and contact. Continue those materials in later-revealed regions. No hard lock is verified.\n' + user_input
        user_input = user_input.replace('REFERENCE IMAGE ROSTER:\n' + roster, 'Original roster superseded by approved opening roster above.')
    from tools.review.evidence import prepare_prompt_repair_evidence
    from tools.review.evidence import author_diagnostic_instruction
    repair_evidence = prepare_prompt_repair_evidence(inputs)
    if repair_evidence is not None:
        _add_img(repair_evidence['board'])
        user_input += author_diagnostic_instruction(repair_evidence, image_list.index(repair_evidence['board']) + 1)
    prompt_cache = None
    prompt_cache_key = None
    state = getattr(ctx, 'film_state', None)
    shot_id = inputs.get('node_id')
    if prompt_mode == 'whitebox' and (not inputs.get('review_candidate')) and (state is not None) and isinstance(shot_id, str) and shot_id:
        prompt_cache = tools_Path(state.run_dir) / 'shots' / f'{shot_id}_work'
        prompt_cache.mkdir(parents=True, exist_ok=True)
        submitted_plan = prompt_cache / 'previs_planning_prompt.txt'
        if submitted_plan.is_file() and any(prompt_cache.glob('minimax_h3_*.job.json')):
            return submitted_plan.read_text(encoding='utf-8')
        payload = {'system': system, 'user': user_input, 'model': vlm_model, 'images': [(path, tools_hashlib.sha256(tools_Path(path).read_bytes()).hexdigest()) for path in image_list]}
        prompt_cache_key = tools_hashlib.sha256(tools_json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        source = prompt_cache / 'planning_prompt_rewrite.source.json'
        saved = prompt_cache / 'planning_prompt_rewrite.txt'
        if source.is_file() and saved.is_file():
            try:
                if tools_json.loads(source.read_text()).get('fingerprint') == prompt_cache_key:
                    return saved.read_text(encoding='utf-8')
            except (tools_json.JSONDecodeError, OSError):
                pass

    def _save_prompt(result: str) -> str:
        if prompt_cache is not None and prompt_cache_key is not None:
            from vol.artifacts import write_json_atomic
            (prompt_cache / 'planning_prompt_rewrite.txt').write_text(result, encoding='utf-8')
            write_json_atomic(prompt_cache / 'planning_prompt_rewrite.source.json', {'fingerprint': prompt_cache_key})
        return result

    def _timed_video_result(call):
        result = call(user_input)
        if prompt_mode not in ('whitebox', 'direct'):
            return result
        duration = inputs.get('duration')
        if duration is None:
            return result
        from models.capabilities import model_features
        target = inputs.get('configured_video_model') or inputs.get('video_model')
        if target and model_features(target).get('prompt_format') in ('h3','shot_labels'):
            return result
        from tools.generation.reference import validate_action_timing
        try:
            validate_action_timing(result, float(duration))
        except ValueError as exc:
            repair = user_input + '\n\n[FORMAT REPAIR]\nThe previous draft was:\n' + result + '\n\nRepair only the ' + f'ACTION TIMING structure: write contiguous decimal-second ranges from 0.0s to {float(duration):.1f}s, one event phase per line. ' + f'Do not invent cuts or divide the duration equally. Validation error: {exc}'
            result = call(repair)
            validate_action_timing(result, float(duration))
        return result
    if image_list:
        try:
            return _save_prompt(_timed_video_result(lambda prompt: ctx.vlm(prompt, image_list, system_prompt=system, model=vlm_model, max_tokens=max_tokens, temperature=0.2, **{'preserve_image_resolution': True, 'allow_drop_images': False} if repair_evidence is not None or (source_images and inputs.get('director_visual_selection')) else {})))
        except ValueError:
            raise
        except Exception as e:
            if repair_evidence is not None:
                raise RuntimeError('Failed-candidate diagnostic board could not be inspected; preserve this author request rather than dropping its evidence') from e
            if source_images and inputs.get('director_visual_selection'):
                raise RuntimeError('Selected source evidence could not be inspected; retry this author call without generating a new asset') from e
            print(f"{'[vol][tool.prompt-rewrite] 带图 VLM 失败，退回纯文本：'}{type(e).__name__}: {str(e)[:120]}")
    ref = inputs.get('reference_image')
    ref_path = str(ref) if ref else ''
    if ref_path and tools_Path(ref_path).exists():
        try:
            return _save_prompt(_timed_video_result(lambda prompt: ctx.vlm(prompt, [ref_path], system_prompt=system, model=vlm_model, max_tokens=max_tokens, temperature=0.2)))
        except ValueError:
            raise
        except Exception as e:
            print(f"{'[vol][tool.prompt-rewrite] 带图 VLM 失败，退回纯文本：'}{type(e).__name__}: {str(e)[:120]}")
    return _save_prompt(_timed_video_result(lambda prompt: ctx.llm(system, prompt, model=model, max_tokens=max_tokens)))
_IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.bmp')
_CLAIM_MIN = 0.55
_AMBIG_GAP = 0.15
from vol.paths import TOOLS_ROOT as _paths_TOOLS_ROOT
_READ_SYSTEM = (_paths_PROJECT_ROOT / 'skills/prompts' / 'grounder_read.txt').read_text(encoding='utf-8').strip()
_STYLE_SYSTEM = (_paths_PROJECT_ROOT / 'skills/prompts' / 'grounder_style.txt').read_text(encoding='utf-8').strip()
_CLAIM_SYSTEM = (_paths_PROJECT_ROOT / 'skills/prompts' / 'grounder_claim.txt').read_text(encoding='utf-8').strip()
from models.runtime import VLMFn as _llm_VLMFn

def grounder_ground(film: _model_Film, *, image_dir: Optional[str]=None, vlm: Optional[_llm_VLMFn]=None, model: Optional[str]=None) -> None:
    from models.runtime import default_vlm as _llm_default_vlm
    vlm = vlm or _llm_default_vlm
    has_explicit = any((e.anchor_image for e in film.entities)) or any((sc.anchor_image for sc in film.scenes))
    if not has_explicit and (not image_dir):
        return
    for e in film.entities:
        if e.anchor_image:
            _require_exists(e.anchor_image, f'entity={e.id}')
            _read_and_backfill(e, e.anchor_image, kind='entity', vlm=vlm, model=model)
    for sc in film.scenes:
        if sc.anchor_image:
            _require_exists(sc.anchor_image, f'scene={sc.id}')
            _read_and_backfill(sc, sc.anchor_image, kind='scene', vlm=vlm, model=model)
    if image_dir:
        _claim_scattered(film, Path(image_dir), vlm=vlm, model=model)
    style_images = _collect_user_images(film, Path(image_dir) if image_dir else None)
    if style_images and (not (film.global_style_description or '').strip()):
        film.global_style_description = _extract_global_style(style_images, vlm=vlm, model=model)
        print(f'[vol][ground] global_style_description = {film.global_style_description}')

def _require_exists(path: str, where: str) -> None:
    from vol.program import CompileError as _errors_CompileError
    if not Path(path).is_file():
        raise _errors_CompileError('GROUND', 'IMAGE_NOT_FOUND', where, f"{'种子图路径不存在：'}{path!r}。", '检查 anchor_image 路径，或先把图放到该位置。')

def _read_and_backfill(obj, image_path: str, *, kind: str, vlm: _llm_VLMFn, model: Optional[str]) -> None:
    backfill_from_image(obj, image_path, kind=kind, vlm=vlm, model=model)

def backfill_from_image(obj, image_path: str, *, kind: str, vlm: _llm_VLMFn, model: Optional[str]=None, source_label: str='reference image') -> str:
    where = f'{kind}={obj.id}'
    appearance = _vlm_read(vlm, image_path, model=model, where=where)
    _apply_backfill(obj, kind, appearance, source_label=source_label)
    obj.grounded = True
    return appearance

def _vlm_read(vlm: _llm_VLMFn, image_path: str, *, model: Optional[str], where: str) -> str:
    from vol.program import CompileError as _errors_CompileError
    try:
        txt = vlm('Following the system instructions, objectively describe the appearance of this reference image.', [image_path], system_prompt=_READ_SYSTEM, model=model, max_tokens=1024, temperature=0.2)
    except Exception as e:
        raise _errors_CompileError('GROUND', 'VLM_READ_FAILED', where, f"{'读图失败：'}{type(e).__name__}: {str(e)[:160]}。", '检查图片是否可读 / VLM 服务是否可用，然后重试。')
    txt = (txt or '').strip()
    if not txt:
        raise _errors_CompileError('GROUND', 'VLM_READ_FAILED', where, 'VLM 读图返回空描述。', '换一张更清晰的图，或提高 VLM 的 max_tokens 后重试。')
    return txt

def _apply_backfill(obj, kind: str, appearance: str, *, source_label: str='参考图') -> None:
    """Merge the appearance read by the VLM into the text memory: keep the author's original text + append the actual appearance."""
    if kind == 'entity':
        authored = obj.authored_description
        obj.description = f'{authored}; actual appearance per the {source_label}: {appearance}'
    else:
        authored = obj.authored_setting
        obj.setting = f'{authored}; actual appearance per the {source_label}: {appearance}'

def _claim_scattered(film: _model_Film, image_dir: Path, *, vlm: _llm_VLMFn, model: Optional[str]) -> None:
    from vol.program import CompileError as _errors_CompileError
    if not image_dir.exists() or not image_dir.is_dir():
        raise _errors_CompileError('GROUND', 'IMAGE_NOT_FOUND', f'image_dir={image_dir}', f"{'散图目录不存在或不是目录：'}{str(image_dir)!r}。", '确认目录路径正确，或不传 image_dir。')
    images = sorted((p for p in image_dir.iterdir() if p.is_file() and p.suffix.lower() in _IMAGE_EXTS))
    bound = {str(Path(x).resolve()) for x in [e.anchor_image for e in film.entities] + [sc.anchor_image for sc in film.scenes] if x}
    images = [p for p in images if str(p.resolve()) not in bound]
    if not images:
        return
    roster = _build_roster(film)
    if not roster:
        raise _errors_CompileError('GROUND', 'UNBOUND_IMAGE', f'image_dir={image_dir}', '提供了散图，但所有 entity / scene 都已绑定，无处认领。', '移除多余的散图，或新增待绑定的 entity / scene。')
    for img in images:
        if not roster:
            raise _errors_CompileError('GROUND', 'UNBOUND_IMAGE', f'image={img.name}', 'No unbound entity or scene remains for this image.')
        _claim_one(film, img, roster, vlm=vlm, model=model)

def _build_roster(film: _model_Film) -> list[dict]:
    roster: list[dict] = []
    for e in film.entities:
        if not e.anchor_image:
            roster.append({'id': e.id, 'kind': 'entity', 'desc': e.authored_description, 'obj': e})
    for sc in film.scenes:
        if not sc.anchor_image:
            roster.append({'id': sc.id, 'kind': 'scene', 'desc': sc.authored_setting, 'obj': sc})
    return roster

def _claim_one(film: _model_Film, img: Path, roster: list[dict], *, vlm: _llm_VLMFn, model: Optional[str]) -> None:
    from vol.program import CompileError as _errors_CompileError
    from models.runtime import parse_json as _llm_parse_json
    where = f'image={img.name}'
    listing = '\n'.join((f"- {r['id']} ({r['kind']}): {r['desc']}" for r in roster))
    user = '[Candidate list]\n' + listing + '\n\nJudge which candidate this reference image best matches, and output JSON per the system instructions.'
    try:
        raw = vlm(user, [str(img)], system_prompt=_CLAIM_SYSTEM, model=model, max_tokens=1024, temperature=0.2)
        out = _llm_parse_json(raw)
    except Exception as e:
        raise _errors_CompileError('GROUND', 'VLM_READ_FAILED', where, f"{'散图认领读图 / 解析失败：'}{type(e).__name__}: {str(e)[:160]}。", '检查图片是否可读 / VLM 输出是否为合法 JSON，然后重试。')
    by_id = {r['id']: r for r in roster}
    cid = out.get('id')
    conf = _as_float(out.get('confidence'))
    appearance = (out.get('appearance') or '').strip()
    if not cid or cid not in by_id or conf < _CLAIM_MIN:
        raise _errors_CompileError('GROUND', 'UNBOUND_IMAGE', where, f"{'散图 '}{img.name!r}{' 匹配不到任何已声明的 entity / scene（best='}{cid!r}, confidence={conf:.2f}）。", '在 program 里显式写 anchor_image= 指定归属，或从散图目录里移除这张无关图。')
    for alt in out.get('alternatives') or []:
        aid = alt.get('id')
        aconf = _as_float(alt.get('confidence'))
        if aid and aid != cid and (aid in by_id) and (aconf >= _CLAIM_MIN) and (conf - aconf < _AMBIG_GAP):
            raise _errors_CompileError('GROUND', 'AMBIGUOUS_BINDING', where, f"{'散图 '}{img.name!r}{' 同时像 '}{cid!r}({conf:.2f}{') 与 '}{aid!r}({aconf:.2f}{')，无法确定归属。'}", '在 program 里用 anchor_image= 显式指定这张图归谁。')
    slot = by_id[cid]
    obj = slot['obj']
    obj.anchor_image = str(img)
    if appearance:
        _apply_backfill(obj, slot['kind'], appearance)
    else:
        appearance = _vlm_read(vlm, str(img), model=model, where=where)
        _apply_backfill(obj, slot['kind'], appearance)
    obj.grounded = True
    roster.remove(slot)
    print(f"{'[vol][ground] 认领散图 '}{img.name} → {slot['kind']}={cid} (confidence={conf:.2f})")

def _collect_user_images(film: _model_Film, image_dir: Optional[Path]) -> list[str]:
    paths: list[str] = []

    def add(p: str | None) -> None:
        if p and Path(p).exists():
            s = str(Path(p))
            if s not in paths:
                paths.append(s)
    for e in film.entities:
        add(e.anchor_image)
    for sc in film.scenes:
        add(sc.anchor_image)
    if image_dir and image_dir.exists() and image_dir.is_dir():
        for p in sorted(image_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in _IMAGE_EXTS:
                add(str(p))
    return paths[:4]

def _extract_global_style(images: list[str], *, vlm: _llm_VLMFn, model: Optional[str]) -> str:
    from vol.program import CompileError as _errors_CompileError
    where = 'global_style'
    try:
        txt = vlm('Extract the whole-film visual style of these reference images; output only the style description.', images, system_prompt=_STYLE_SYSTEM, model=model, max_tokens=512, temperature=0.2)
    except Exception as e:
        raise _errors_CompileError('GROUND', 'VLM_READ_FAILED', where, f"{'提取全局画风失败：'}{type(e).__name__}: {str(e)[:160]}。", '检查图片是否可读 / VLM 服务是否可用，然后重试。')
    style = (txt or '').strip()
    if not style:
        raise _errors_CompileError('GROUND', 'VLM_READ_FAILED', where, 'VLM 未返回可用的全局画风描述。', '换一张画风更清晰的参考图，或不传 reference_dir。')
    return style

def _as_float(v) -> float:
    try:
        import math
        number = float(v)
        return number if math.isfinite(number) and 0 <= number <= 1 else 0.0
    except (TypeError, ValueError):
        return 0.0

_NO_SUBTITLE_CLAUSE = '[On-screen text constraint] Throughout, do not show any subtitles, dialogue text, speech bubbles, titles, letters, digits, watermarks, or any on-screen readable text; character dialogue is expressed only through lip movement and dubbing, never displayed as text on screen.'

def _compose_video_prompt(shot: _model_Shot) -> str:
    vp = (shot.video_prompt or '').strip()
    if _NO_SUBTITLE_CLAUSE in vp:
        return vp
    return vp + ' ' + _NO_SUBTITLE_CLAUSE if vp else _NO_SUBTITLE_CLAUSE


def _prompt_format(inputs,film=None):
    from models.capabilities import model_features
    target = inputs.get('configured_video_model') or inputs.get('video_model') or getattr(film,'video_model',None)
    return model_features(target).get('prompt_format') if target else None
