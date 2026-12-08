"""Resume tool implementation."""
from __future__ import annotations
from dataclasses import asdict
from dataclasses import is_dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
_CONTRACT_KEYS = ('selected_styles', 'style_reference_videos', 'director_reference_evidence', 'director_visual_selection', 'performance_contract', 'configured_video_model', 'director_revision_bindings', 'director_handoff_sources', 'preproduction_feedback', 'previs_initial_first_frame', 'duration', 'w', 'h', 'ratio')
REVIEW_OUTPUT_LIMIT = 32000
REVIEW_OUTPUT_TRUNCATED = 'OpenRouter response did not complete: length'
_PRE_SEND_TLS_TRACE = re.compile('File "[^"\\n]*/urllib3/connectionpool\\.py", line \\d+, in _make_request\\n\\s+self\\._validate_conn\\(conn\\)\\n\\s*File "[^"\\n]*/urllib3/connectionpool\\.py", line \\d+, in _validate_conn\\n\\s+conn\\.connect\\(\\)\\n\\s*File "[^"\\n]*/urllib3/connection\\.py", line \\d+, in connect\\n[\\s\\S]*?File "[^"\\n]*/ssl\\.py", line \\d+, in _create\\n\\s+self\\.do_handshake\\(\\)\\n\\s*File "[^"\\n]*/ssl\\.py", line \\d+, in do_handshake\\n\\s+self\\._sslobj\\.do_handshake\\(\\)\\nssl\\.SSLEOFError:')
_ALREADY_ATTEMPTED = 'The whitebox review output expansion for this round was already attempted'

def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def pending_review_source(inputs):
    """Discover the newest frozen, unreviewed source for the standard shot flow."""
    if not inputs.get('work_dir') or inputs.get('recover_unreviewed_render') is False:
        return None
    work = Path(inputs['work_dir'])
    if any(((work / name).is_file() for name in ('unreviewed_render_resume.json', 'verified_resume_pin.json', 'previs_final_selection.json'))):
        return None
    rounds = [(int(folder.name[6:]), folder) for folder in (work / 'previs_attempts').glob('round_*') if folder.name[6:].isdigit() and (folder / 'review_media.json').is_file()]
    if not rounds:
        return None
    number, directory = max(rounds)
    if (directory / 'review.json').is_file():
        return None
    from tools.blender.tool import _recoverable_unreviewed_renders
    digest = _recoverable_unreviewed_renders(work).get(number)
    if digest is None:
        raise ValueError('Pending native whitebox review source changed')
    return (number, digest)

def _archived_delivery_opening(work):
    return next((folder / 'manifest.json' for folder in sorted((work / 'first_frame_attempts').glob('rejected_*'), reverse=True) if (folder / 'manifest.json').is_file() and json.loads((folder / 'manifest.json').read_text()).get('status') == 'rejected'), None)

def retained_opening_source(inputs):
    if not inputs.get('work_dir') or inputs.get('previs_initial_first_frame') is not True:
        return False
    work = Path(inputs['work_dir'])
    path = work / 'initial_first_frame/manifest.json'
    if path.is_file():
        saved = json.loads(path.read_text())
        if saved.get('status') == 'image_prepared':
            image = path.parent / 'real_first_frame.png'
            if not image.is_file() or _sha(image) != saved.get('image_sha256'):
                raise ValueError('Prepared opening image no longer matches its recorded delivery')
            return True
        if saved.get('status') in ('submitting_image', 'image_submitted'):
            return True
    archive = _archived_delivery_opening(work)
    if archive:
        saved = json.loads(archive.read_text())
        image = archive.parent / 'real_first_frame.png'
        review = archive.parent / 'image_review.json'
        if not image.is_file() or _sha(image) != saved.get('image_sha256') or (not review.is_file()) or (json.loads(review.read_text()).get('approved') is not False):
            raise ValueError('Archived visual rejection evidence changed')
        return True
    return False

def verify_accepted_opening_source(inputs, ctx):
    """Check the actual refine cache before skipping authoring on opening resume."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from models.runtime import whitebox_code_model
    from tools.review.evidence import VERSION
    from tools.blender.review import require_accepted_source
    from tools.blender.review import whitebox_review_scope
    from tools.blender.assets import scene_directory
    from tools.blender.continuity import _candidate_states
    from tools.blender.validation import _generic_previs_review_contract
    from tools.blender.tool import _planning_character_images
    from tools.blender.tool import _previs_selection_key
    from tools.blender.tool import _selection_source_unchanged
    from tools.blender.review import _whitebox_review_contract
    from tools.registry import load_tool
    from tools.blender.continuity import mount
    from tools.blender.continuity import run_root
    inputs = mount('previs-refine', inputs, ctx, record_dispatch=False)
    work = Path(inputs['work_dir'])
    opening_path = work / 'initial_first_frame/manifest.json'
    if not opening_path.is_file():
        opening_path = _archived_delivery_opening(work)
    opening = json.loads(opening_path.read_text())
    selection = json.loads((work / 'previs_final_selection.json').read_text())
    source = opening.get('source_bindings') or {}
    plan_path = work / 'previs_plan.json'
    video = work / 'whitebox_cuts.mp4'

    def local_source(name):
        path = Path(name)
        return opening_path.parent / path.name if path.parent == work / 'initial_first_frame' else path
    if not all((str(work / name) in source for name in ('whitebox_cuts.mp4', 'whitebox.blend', 'previs_plan.json', 'previs_final_selection.json'))) or any((not local_source(p).is_file() or _sha(local_source(p)) != h for p, h in source.items())) or (not _selection_source_unchanged(work, selection)):
        raise ValueError('Retained opening no longer binds the accepted whitebox source')
    plan = json.loads(plan_path.read_text())
    film = inputs['film']
    shot = next((s for s in film.all_shots() if s.id == inputs['node_id']))
    scene = film.find_scene(shot.scene_id)
    require_accepted_source(selection, plan=plan, require_current=True, **whitebox_review_scope(inputs, shot))
    round_dir = work / 'previs_attempts' / ('round_' + str(selection['round']))
    review = json.loads((round_dir / 'review.json').read_text())
    if review.get('decision') != 'accept' or review.get('video_evidence', {}).get('sha256') != source[str(video)]:
        raise ValueError('Original native review did not accept the retained whitebox')
    root = run_root(inputs, ctx)
    reference = Path(inputs['reference_image']) if inputs.get('reference_image') else None
    reference = reference if reference and reference.is_file() else None
    follow = Path(inputs['follow_last_frame']) if inputs.get('follow_last_frame') else None
    follow = follow if follow and follow.is_file() else None
    if (not follow or not follow.is_file()) and inputs.get('follow_from_video'):
        follow = work / ('review_predecessor_' + _sha(inputs['follow_from_video'])[:16] + '.png')
        if not follow.is_file():
            raise ValueError('Accepted whitebox follow evidence is missing')
    characters = _planning_character_images(inputs)[0]
    prompt = inputs['user_input'].strip()
    system, _, context_key, stable_key, director_contract = _whitebox_review_contract(inputs, ctx, shot, scene, prompt, reference, follow, characters)
    if review.get('review_context_key') != context_key or review.get('stable_review_contract_key') != stable_key or hashlib.sha256(prompt.encode()).hexdigest() != opening['inputs']['prior_prompt_sha256']:
        raise ValueError('Retained opening story, guide or references changed')
    scene_dir = scene_directory(film, scene, root, reference or scene.anchor_image)
    scene_read = scene_dir / 'scene_understanding.json'
    memory = {'world_state': inputs.get('world_state_context'), 'scene_understanding': json.loads(scene_read.read_text()) if scene_read.is_file() else None, 'entity_reference_bindings': inputs.get('entity_reference_bindings'), 'generic_review_contract': _generic_previs_review_contract(inputs)}
    if 'entity_assets' in plan:
        memory['entity_assets'] = plan['entity_assets']
    if director_contract:
        memory['director_review_contract'] = director_contract
    if inputs.get('performance_contract'):
        memory['brief_event_evidence_protocol'] = VERSION
    model = whitebox_code_model(inputs.get('blender_llm_model') or inputs.get('planning_model') or plan.get('code_model') or load_tool('previs-plan').default_model)
    key = _previs_selection_key(prompt, reference, model, _candidate_states(film, shot, scene_dir), follow, characters, memory)
    cache_changed = key != selection.get('selection_key')
    review_model = inputs.get('blender_vlm_model') or inputs.get('model') or load_tool('previs-refine').default_model
    outputs = {p.read_text() for p in round_dir.glob('review_raw_*.txt')}
    with (root / 'llm_calls/llm_calls.jsonl').open() as log:
        for line in log:
            call = json.loads(line)
            if call.get('kind') != 'vlm' or call.get('system_prompt') != system or call.get('error') or (not call.get('output')) or (call['output'] not in outputs) or ((call.get('videos') or [None])[0] != str(video)):
                continue
            profile = _review_profile(review_model, call.get('max_tokens'), bool(call.get('images')), observer=ctx.vlm)
            if all((call.get(k) == v for k, v in profile.items())):
                request, _ = json.JSONDecoder().raw_decode(call['user_prompt'])
                if request.get('round') == selection['round'] and request.get('planning_prompt') == prompt and ((request.get('video_order') or [{}])[0].get('path') == str(video)):
                    if cache_changed:
                        _state_io_write_json_atomic(work / 'opening_resume_cache_verification.json', {'status': 'verified_unchanged_reviewed_source', 'stored_selection_key': selection.get('selection_key'), 'current_cache_key': key, 'video_sha256': _sha(video), 'review_sha256': _sha(round_dir / 'review.json'), 'stable_review_contract_key': stable_key, 'new_generation_calls': 0, 'selection_modified': False})
                        pinned = [work / name for name in ('whitebox_cuts.mp4', 'whitebox.blend', 'previs_plan.json', 'cuts.json', 'previs_final_selection.json', 'previs_planning_prompt.txt')]
                        pinned.append(round_dir / 'review.json')
                        _state_io_write_json_atomic(work / 'verified_resume_pin.json', {'origin': 'native_unchanged_opening_verification', 'stable_review_contract_key': stable_key, 'files': {str(path): _sha(path) for path in pinned}})
                    return
    raise ValueError('Retained opening has no native whitebox review with the configured profile')

def _review_profile(model, max_tokens, has_images, observer=None):
    """Bind the exact configured deployment used by a native video review."""
    from models.runtime import default_vlm
    if observer is not None and observer is not default_vlm:
        return {'role':'previs-refine', 'requested_model':model, 'model':model,
                'channel':'injected', 'media_route':'injected_media', 'native_stream':False,
                'max_tokens':max_tokens, 'temperature':0,
                'preserve_image_resolution':has_images, 'allow_drop_images':False}
    from models.routing import configuration, resolve
    selected = configuration()['bindings']['video_review']['model']
    bound = resolve('vision', binding='video_review', require={'native_video'})
    return {'role':'previs-refine', 'requested_model':selected, 'model':bound.model,
            'channel':bound.channel, 'media_route':bound.channel+'_native_video',
            'native_stream':False,
            'max_tokens':max_tokens, 'temperature':0, 'binding_identity':bound.identity,
            'preserve_image_resolution':has_images, 'allow_drop_images':False}


def recorded_review_truncation(inputs, ctx, *, system, request, model, max_tokens, images, videos, expansion=None):
    """Find a failed first request on this exact movie before its remaining retry."""
    from tools.blender.continuity import run_root
    root = run_root(inputs, ctx)
    if not root:
        return None
    log = root / 'llm_calls/llm_calls.jsonl'
    if not log.is_file():
        return None
    profile = _review_profile(model, max_tokens, bool(images), observer=ctx.vlm)
    if profile['channel'] != 'openrouter' or max_tokens >= REVIEW_OUTPUT_LIMIT:
        return None
    latest = None
    pre_send = []
    decoder = json.JSONDecoder()
    candidate, _ = decoder.raw_decode(request)
    with log.open() as handle:
        for line in handle:
            call = json.loads(line)
            if call.get('kind') != 'vlm' or call.get('system_prompt') != system or call.get('images') != images or (call.get('videos') != videos) or any((call.get(key) != value for key, value in profile.items() if key != 'max_tokens')):
                continue
            if call.get('max_tokens') == REVIEW_OUTPUT_LIMIT:
                recorded, _ = decoder.raw_decode(call['user_prompt'])
                if recorded == candidate:
                    from tools.blender.validation import _digest
                    trace = str(call.get('error') or '')
                    first_trace = trace.partition('\n\nDuring handling of the above exception')[0]
                    identity = {'system': system, 'user': call['user_prompt'], 'images': images, 'videos': videos, 'model': model, 'max_tokens': REVIEW_OUTPUT_LIMIT, 'temperature': profile['temperature']}
                    if not expansion or profile['native_stream'] or call.get('output') or (_digest(identity) != expansion.get('retry_request_sha256')) or (not re.match('requests\\.exceptions\\.SSLError:', trace.strip().splitlines()[-1] if trace.strip() else '')) or (not _PRE_SEND_TLS_TRACE.search(first_trace)) or re.search('\\bconn\\.request\\(|\\bin getresponse\\b|\\bin read\\b', trace) or (type(call.get('seq')) is not int):
                        raise RuntimeError(_ALREADY_ATTEMPTED + '; no proof of a pre-send TLS failure')
                    pre_send.append({'call_seq': call['seq'], 'trace_sha256': hashlib.sha256(trace.encode()).hexdigest()})
            if call.get('max_tokens') == max_tokens and call.get('user_prompt') == request:
                latest = call
    if latest and (not latest.get('output')) and (str(latest.get('error')).strip().splitlines()[-1:] == ['RuntimeError: ' + REVIEW_OUTPUT_TRUNCATED]):
        seq = latest.get('seq')
        ordered = [seq, *(row['call_seq'] for row in pre_send)]
        if type(seq) is int and (not expansion or (pre_send and expansion.get('source_call_seq', seq) == seq and (ordered == sorted(set(ordered))))):
            return (seq, pre_send)
    return None

def reserve_review_transport_retry(path, original_claim, request, failures):
    """Consume one connection slot of the already claimed logical VLM review."""
    if not failures or len(failures) > 2 or any((original_claim.get(key) != value for key, value in request.items() if key != 'source_call_seq')):
        raise RuntimeError(_ALREADY_ATTEMPTED + '; transport retry evidence or budget does not match')
    for i, failure in enumerate(failures, 1):
        sidecar = path.with_name(f'review_token_transport_retry_{i:02d}.json')
        record = {**request, 'connection_retry': i, 'pre_send_tls_failure': failure}
        if i < len(failures):
            if not sidecar.is_file() or json.loads(sidecar.read_text()) != record:
                raise RuntimeError(_ALREADY_ATTEMPTED + '; earlier connection reservation is unverified')
        else:
            try:
                with sidecar.open('x', encoding='utf-8') as claim:
                    json.dump(record, claim)
            except FileExistsError as exc:
                raise RuntimeError(_ALREADY_ATTEMPTED + '; connection reservation has no final transport evidence') from exc

def pending_review_request(inputs, ctx, directory, system, model, max_tokens, images, videos):
    """Freeze reviewed inputs before the native VLM request can be interrupted."""
    from tools.blender.continuity import run_root
    root = run_root(inputs, ctx)
    run_files = [root / name for name in ('program.py', 'program.compiled.json', 'program.elaborated.json', 'previs_config.json', 'workflow_skills.json')] if root else []
    context = {key: inputs.get(key) for key in ('source_scope_authorization', 'entity_reference_bindings', 'world_state_context', 'director_visual_selection', 'performance_contract', 'follow_from_video', 'compact_whitebox_review', 'review_auxiliary_measurements', 'duration', 'fps', 'w', 'h', 'configured_video_model', 'video_model', 'previs_initial_first_frame')}
    images, videos = ([str(value) for value in images], [str(value) for value in videos])
    bindings = [*run_files, directory / 'review_media.json', *(directory / name for name in ('previs_program.json', 'blender_observation.json')), *map(Path, images + videos)]
    return {'profile': _review_profile(model, max_tokens, bool(images), observer=ctx.vlm), 'system_sha256': hashlib.sha256(system.encode()).hexdigest(), 'context_sha256': hashlib.sha256(json.dumps(context, sort_keys=True, default=str).encode()).hexdigest(), 'video_fps': os.environ.get('VOL_VLM_VIDEO_FPS'), 'images': images, 'videos': videos, 'bindings': {str(p): _sha(p) for p in bindings if p.is_file()}}


def verify_pending_review(inputs, ctx, pending):
    """Bind the saved movie and native review request to the actual resolved step."""
    from tools.blender.continuity import mount
    from tools.blender.continuity import run_root
    from tools.blender.tool import _planning_character_images
    from tools.blender.review import _whitebox_review_contract
    from tools.registry import load_tool
    inputs = mount('previs-refine', inputs, ctx, record_dispatch=False)
    number, digest = pending
    work = Path(inputs['work_dir'])
    directory = work / 'previs_attempts' / f'round_{number}'
    video = work / 'whitebox_cuts.mp4'
    media = json.loads((directory / 'review_media.json').read_text())
    film = inputs['film']
    shot = next((s for s in film.all_shots() if s.id == inputs.get('node_id')))
    scene = film.find_scene(shot.scene_id)
    reference = Path(inputs['reference_image']) if inputs.get('reference_image') else None
    follow = Path(inputs['follow_last_frame']) if inputs.get('follow_last_frame') else None
    if (follow is None or not follow.is_file()) and inputs.get('follow_from_video'):
        follow = work / ('review_predecessor_' + _sha(inputs['follow_from_video'])[:16] + '.png')
    prompt = inputs['user_input'].strip()
    system, _, context_key, stable_key, _ = _whitebox_review_contract(inputs, ctx, shot, scene, prompt, reference if reference and reference.is_file() else None, follow if follow and follow.is_file() else None, _planning_character_images(inputs)[0])
    if context_key != media.get('review_context_key') or stable_key != media.get('stable_review_contract_key') or digest != media['videos'][0].get('sha256'):
        raise ValueError('Pending native whitebox review story, references or guide changed')
    if inputs.get('recover_unreviewed_render') is False:
        raise ValueError('The declared step disables pending native review recovery')
    model = inputs.get('blender_vlm_model') or inputs.get('model') or load_tool('previs-refine').default_model
    max_tokens = int(os.environ.get('VOL_WHITEBOX_REVIEW_MAX_TOKENS') or (6000 if inputs.get('compact_whitebox_review') else 16000))
    request_path = directory / 'review_request.json'
    if request_path.is_file():
        saved = json.loads(request_path.read_text())
        current = pending_review_request(inputs, ctx, directory, system, model, max_tokens, saved['images'], saved['videos'])
        if saved != current or saved['videos'][0] != str(video):
            changed = ', '.join((key for key in current if current[key] != saved.get(key)))
            raise ValueError('Pending native whitebox review request profile or evidence changed: ' + (changed or 'source video'))
        return
    from tools.blender.planning import model_json
    from tools.blender.planning import narrative_context
    root = run_root(inputs, ctx)
    log = root / 'llm_calls/llm_calls.jsonl'
    frames = [str(directory / f'review_frame_{i:02d}.png') for i in range(1, len(media['frames']) + 1)]
    reference_images = [p for p in [reference, *map(Path, [inputs['references']] if isinstance(inputs.get('references'),(str,Path)) else inputs.get('references') or []), follow] if p and p.is_file()]
    images = list(dict.fromkeys([*map(str, reference_images), *frames]))
    profile = _review_profile(model, max_tokens, bool(images), observer=ctx.vlm)
    facts = json.loads(model_json({'round': number, 'planning_prompt': prompt, 'narrative_context': narrative_context(film, shot), 'scene_setting': scene.setting, 'source_scope_authorization': inputs.get('source_scope_authorization'), 'entity_reference_bindings': inputs.get('entity_reference_bindings') or [], 'world_state_context': inputs.get('world_state_context'), 'follow_from_video': inputs.get('follow_from_video')}, phase='review'))
    if log.is_file() and (not any((inputs.get(key) for key in ('director_visual_selection', 'performance_contract', 'compact_whitebox_review', 'review_auxiliary_measurements', 'style_reference_videos')))) and (not os.environ.get('VOL_VLM_VIDEO_FPS')):
        with log.open() as handle:
            for line in handle:
                call = json.loads(line)
                if call.get('kind') != 'vlm' or call.get('videos') != [str(video)] or call.get('images') != images or (call.get('system_prompt') != system) or any((call.get(key) != value for key, value in profile.items())):
                    continue
                payload, _ = json.JSONDecoder().raw_decode(call['user_prompt'])
                video_record = (payload.get('video_order') or [{}])[0]
                if video_record.get('path') == str(video) and video_record.get('bytes') == video.stat().st_size and (video_record.get('role') == 'complete rendered whitebox source') and all((payload.get(key) == value for key, value in facts.items())) and all((Path(path).is_file() for path in frames)):
                    from tools.blender.review import _previs_review_frames
                    with TemporaryDirectory(prefix='vol-pending-review-') as temp:
                        decoded = _previs_review_frames(directory, Path(temp))
                        if [label for _, label in decoded] != media['frames'] or any((_sha(source) != _sha(saved) for (source, _), saved in zip(decoded, frames, strict=True))):
                            raise ValueError('Pending native whitebox review frames differ from frozen video')
                    return
    raise ValueError('Pending native whitebox review lacks a matching frozen request')

def apply_pending_review_recovery(tool_name, inputs):
    """Resume only a frozen, unreviewed render; never invent an acceptance.

    A recovery marker is an explicit task-owned checkpoint. Story, guide,
    source program, rendered evidence and production profile remain hash-bound.
    The ordinary refine tool still judges the same actual movie.
    """
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.resume import previs_run_directory as _previs_delivery_resume_previs_run_directory
    if tool_name not in {'prompt-rewrite', 'previs-plan', 'previs-render', 'previs-refine'} or not inputs.get('work_dir'):
        return inputs
    work = Path(inputs['work_dir']).resolve()
    marker = work / 'unreviewed_render_resume.json'
    if not marker.is_file():
        return inputs
    saved = json.loads(marker.read_text())
    if saved.get('completed') is True:
        return inputs
    review = work / 'previs_attempts' / ('round_' + str(saved.get('round'))) / 'review.json'
    if review.is_file():
        saved['completed'] = True
        _state_io_write_json_atomic(marker, saved)
        return inputs
    files = saved.get('bindings') or {}
    film = _previs_delivery_resume_previs_run_directory(work)
    mandatory = [film / 'program.compiled.json', work / 'whitebox_cuts.mp4', work / 'previs_plan.json', work / 'previs_planning_prompt.txt', work / 'cuts.json']
    mandatory.extend(film.glob('director_learning/used_skills/*.md'))
    mandatory.extend((p for p in (film / 'director_learning/node_contracts.json', film / 'director_learning/used_knowledge_packages.json') if p.is_file()))
    if any((str(p) not in files for p in mandatory)):
        raise ValueError('Pending whitebox review recovery lacks story/source bindings')
    if any((not Path(p).is_file() or _sha(p) != digest for p, digest in files.items())):
        raise ValueError('Pending whitebox review recovery source changed')
    from tools.blender.tool import _recoverable_unreviewed_renders
    pending = _recoverable_unreviewed_renders(work)
    if saved.get('round') not in pending or pending[saved['round']] != saved.get('video_sha256'):
        raise ValueError('No unchanged rendered candidate for pending review recovery')
    return {**inputs, 'recover_unreviewed_render': True}

def failed_execution_material(work):
    """Reuse the exact native brief while repairing its unrendered failed code."""
    work = Path(work)
    receipt = work / 'failed_shot_execution.json'
    if not receipt.is_file() or (work / 'whitebox_cuts.mp4').is_file():
        return None
    saved = json.loads(receipt.read_text())
    if saved.get('status') not in {'execution_failed', 'execution_failed_native_source_recovered'} or not saved.get('upstream_bindings') or (not saved.get('prompt_sha256')):
        return None
    for name, digest in saved['upstream_bindings'].items():
        path = Path(name)
        if not path.is_file() or _sha(path) != digest:
            raise ValueError('Failed whitebox upstream source changed; explicit new planning is required')
    program = json.loads((work / 'previs_plan.json').read_text())
    if hashlib.sha256(program['shot_python'].encode()).hexdigest() != saved['source_sha256']:
        return None
    prompt = work / 'previs_planning_prompt.txt'
    if not prompt.is_file() or _sha(prompt) != saved['prompt_sha256']:
        raise ValueError('Failed whitebox native prompt changed')
    return prompt.read_text().strip()

def _pending_native_revision(work, saved):
    """Verify the archived rejected source before resuming its native repair.

    The opening folder moves during a legitimate repair. Its former immutable
    files must still match in the recorded archive; every upstream file must
    still match in place. This only resumes the opening tool, never approves it.
    """
    work = Path(work).resolve()
    if saved.get('boundary') != 'source_rejected_opening':
        return False
    marker = work / 'native_first_frame_revision.json'
    if not marker.is_file():
        return False
    revision = json.loads(marker.read_text())
    failed = Path(revision.get('failed_candidate', '')).resolve()
    archive = failed.parent
    if archive.parent != work / 'first_frame_attempts' or not archive.name.startswith('rejected_') or (not failed.is_file()):
        return False
    previous = json.loads((archive / 'manifest.json').read_text())
    review = json.loads((archive / 'source_style_review.json').read_text())
    if previous.get('status') != 'rejected' or review.get('approved') is not False or revision.get('review', {}).get('source_style_review.json') != review:
        return False
    opening = work / 'initial_first_frame'
    for path, digest in saved['files'].items():
        path = Path(path).resolve()
        target = archive / path.relative_to(opening) if path.is_relative_to(opening) else path
        if not target.is_file() or _sha(target) != digest:
            return False
    return True

def save_prepared_flow(context, remaining_steps, material, references, *, provenance=None, source_rejected=False, opening_step=None):
    """Save the already native-authored tail, never invent a new plan or approval."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.resume import previs_run_directory as _previs_delivery_resume_previs_run_directory
    if not context.get('work_dir'):
        return
    from tools.blender.delivery import finished_first_frame
    work = Path(context['work_dir']).resolve()
    manifest_path = work / 'initial_first_frame/manifest.json'
    manifest = json.loads(manifest_path.read_text())
    if source_rejected:
        source_review = manifest_path.parent / 'source_style_review.json'
        rejected = json.loads(source_review.read_text())
        if manifest.get('status') != 'rejected' or rejected.get('approved') is not False:
            raise ValueError('Native source rejection is required before revising an opening')
    elif not finished_first_frame({'previs_initial_first_frame': True}, work):
        raise ValueError('Preparation checkpoint requires an approved native opening')
    if hashlib.sha256(str(material).encode()).hexdigest() != manifest['inputs']['prior_prompt_sha256']:
        raise ValueError('Preparation material differs from the reviewed opening source')
    rows = [asdict(step) if is_dataclass(step) else dict(step) for step in remaining_steps]
    if not rows or any((not row.get('tool') or row.get('task') for row in rows)):
        return
    files = {**manifest['source_bindings'], str(manifest_path): _sha(manifest_path)}
    files[str(work / 'previs_planning_prompt.txt')] = _sha(work / 'previs_planning_prompt.txt')
    run = _previs_delivery_resume_previs_run_directory(work)
    for name in ('program.compiled.json', 'used_director_skill.md'):
        path = run / name
        if path.is_file():
            files[str(path)] = _sha(path)
    existing = work / 'previs_preparation_checkpoint.json'
    if opening_step is None and existing.is_file():
        opening_step = json.loads(existing.read_text()).get('opening_step')
    if is_dataclass(opening_step):
        opening_step = asdict(opening_step)
    record = {'version': 1, 'steps': rows, 'material': material, 'boundary': 'source_rejected_opening' if source_rejected else 'approved_opening', 'references': list(map(str, references)), 'files': files, 'contract': {key: context[key] for key in _CONTRACT_KEYS if key in context}, 'opening_step': opening_step, 'provenance': provenance or 'native resolver after approved first frame'}
    _state_io_write_json_atomic(work / 'previs_preparation_checkpoint.json', record)

def load_prepared_flow(context):
    """Invalidation is explicit; no changed guide, evidence or source is silently reused."""
    if not _has_previs_context(context) or context.get('previs_initial_first_frame') is not True or (not context.get('work_dir')):
        return None
    work = Path(context['work_dir']).resolve()
    path = work / 'previs_preparation_checkpoint.json'
    if not path.is_file():
        return None
    saved = json.loads(path.read_text())
    if saved.get('version') != 1 or not saved.get('files') or (not saved.get('steps')):
        raise ValueError('Incomplete native preparation checkpoint')
    changed = any((not Path(p).is_file() or _sha(p) != digest for p, digest in saved['files'].items()))
    pending_revision = changed and _pending_native_revision(work, saved)
    if changed and (not pending_revision):
        raise ValueError('Prepared source changed; explicit upstream revision is required')
    if any((context.get(key) != value for key, value in saved['contract'].items())):
        raise ValueError('Prepared director or production contract changed; re-review required')
    if saved.get('boundary') == 'first_frame_model_correction':
        from tools.blender.delivery import first_frame_image_model
        correction = saved.get('model_correction') or {}
        if correction.get('to') != first_frame_image_model(context) or not correction.get('archive_files') or any((not Path(p).is_file() or _sha(p) != h for p, h in correction['archive_files'].items())) or (saved['steps'][0].get('tool') != 'previs-initial-first-frame'):
            raise ValueError('Unverified first-frame model correction; no production approval')
        saved['approved_opening'] = False
    elif saved.get('boundary') == 'source_rejected_opening':
        if not pending_revision:
            manifest = json.loads((work / 'initial_first_frame/manifest.json').read_text())
            review = json.loads((work / 'initial_first_frame/source_style_review.json').read_text())
            if manifest.get('status') != 'rejected' or review.get('approved') is not False:
                raise ValueError('Native source rejection no longer matches the revision checkpoint')
        saved['approved_opening'] = False
    else:
        from tools.blender.delivery import finished_first_frame
        if not finished_first_frame({'previs_initial_first_frame': True}, work):
            raise ValueError('Prepared native opening is no longer approved')
        saved['approved_opening'] = True
    return saved

def resume_video_workflow(inputs, ctx):
    """Import verified native media checkpoints without authoring new work."""
    from pathlib import Path as _generation_Path
    from tools.blender.resume import load_previs_delivery_checkpoint as _previs_delivery_resume_load_previs_delivery_checkpoint
    from tools.registry import SavedExecution
    from vol.context import FirstFrameReady as run_boundary_FirstFrameReady
    native = dict(inputs)
    delivery = _previs_delivery_resume_load_previs_delivery_checkpoint(native)
    if delivery is not None:
        return SavedExecution([{'tool': delivery.get('delivery_tool', 'video-gen-from-previs'), 'inputs_override': delivery}], delivery['user_input'], list(delivery.get('references') or []), 'verified native delivery checkpoint')
    prepared = load_prepared_flow(native)
    if prepared:
        if getattr(ctx, 'stop_after_first_frame', False) and prepared['approved_opening']:
            raise run_boundary_FirstFrameReady(_generation_Path(inputs['work_dir']) / 'initial_first_frame/real_first_frame.png')
        return SavedExecution(prepared['steps'], prepared['material'], prepared.get('references') or [], 'verified native preparation checkpoint')
    source = pending_review_source(native)
    retained = retained_opening_source(native)
    if source or retained:
        from tools.common import _resolved_tool_inputs
        from models.runtime import llm_call_context as llm_llm_call_context
        remaining = inputs.get('execution_remaining_steps') or []
        position = next((index for index, step in enumerate(remaining) if step.get('tool') == 'previs-refine'), None)
        if position is None:
            raise ValueError('The selected workflow has no matching retained whitebox assessment step')
        row = remaining[position]
        material = (_generation_Path(inputs['work_dir']) / 'previs_planning_prompt.txt').read_text().strip()
        resolved, skills = _resolved_tool_inputs(row['tool'], row.get('skills') or [], material, native, ctx, row.get('inputs_override'), record_dispatch=False)
        with llm_llm_call_context(role=row['tool'], skills=skills):
            if source:
                verify_pending_review(resolved, ctx, source)
            else:
                verify_accepted_opening_source(resolved, ctx)
        return SavedExecution(remaining[position:], material, list(inputs.get('references') or []), 'verified retained native source', {'_native_pending_review': source} if source else {})
    return inputs.get('user_input')
from tools.generation.tool import _tool_image_gen as _generation_tool_image_gen
generate_image = _generation_tool_image_gen
from tools.generation.tool import _tool_video_gen as _generation_tool_video_gen
generate_video = _generation_tool_video_gen
from tools.blender.tool import _tool_previs_plan as _generation_tool_previs_plan
plan_whitebox = _generation_tool_previs_plan
from tools.blender.review import _tool_previs_refine as _generation_tool_previs_refine
refine_whitebox = _generation_tool_previs_refine
from tools.blender.first_frame import prepare_initial_first_frame as _previs_initial_frame_prepare_initial_first_frame
prepare_initial_first_frame = _previs_initial_frame_prepare_initial_first_frame
_FILES = ('previs_plan.json', 'previs_planning_prompt.txt', 'previs_final_selection.json', 'whitebox_cuts.mp4', 'final_video_prompt.txt', 'final_video_prompt.source.json')
_INPUTS = ('user_input', 'model', 'duration', 'w', 'h', 'ratio', 'work_dir', 'out_path', 'last_frame_out', 'first_frame_out', 'references', 'reference_image', 'location_references', 'memory_references', 'entity_reference_bindings', 'follow_last_frame', 'fallback_model', 'delivery_tool', 'takewise_work_dir', 'previs_initial_first_frame', 'finished_first_frame', 'finished_first_frame_origin', 'follow_tail_as_first_frame', 'follow_target_id')

def _json_value(value):
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _json_value(v) for k, v in value.items()}
    return value

def previs_run_directory(work: Path) -> Path:
    """Resolve the run for both flat and per-shot output directories."""
    run = work.parent.parent
    if run.name == 'shots' and (not (run / 'program.compiled.json').is_file()):
        return run.parent
    return run

def save_previs_delivery_checkpoint(inputs):
    """Persist only delivery inputs, never Film/callbacks or an invented job ID."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    if inputs.get('review_candidate'):
        return
    if inputs.get('finished_first_frame') and inputs.get('previs_initial_first_frame') is not True:
        return
    work = Path(inputs['work_dir'])
    anchor_manifest = None
    if inputs.get('previs_initial_first_frame') or inputs.get('finished_first_frame'):
        from tools.blender.delivery import resolve_first_frame_inputs
        from tools.blender.delivery import first_frame_manifest_path
        inputs = resolve_first_frame_inputs(inputs, work)
        if inputs.get('previs_initial_first_frame') is not True or inputs.get('finished_first_frame_origin') != 'initial_previs':
            return
        if inputs.get('delivery_tool') == 'video-gen-takewise-from-previs':
            raise ValueError('initial first-frame checkpoint requires the whole-shot route')
        anchor_manifest = first_frame_manifest_path(inputs, work)
    program = previs_run_directory(work) / 'program.compiled.json'
    paths = [program, *(work / name for name in _FILES)]
    if not all((p.is_file() for p in paths)):
        return
    paths.extend((work / name for name in ('shot_memory.json', 'cuts.json') if (work / name).is_file()))
    if anchor_manifest is not None:
        manifest = json.loads(anchor_manifest.read_text())
        paths.extend([anchor_manifest, Path(inputs['finished_first_frame'])])
        paths.extend((Path(path) for path in manifest['source_bindings']))
    saved = {k: _json_value(inputs[k]) for k in _INPUTS if k in inputs}
    if saved.get('delivery_tool') == 'video-gen-takewise-from-previs':
        take_work = Path(saved.get('takewise_work_dir') or work / 'h3_takewise')
        manifest = take_work / 'manifest.json'
        if not manifest.is_file():
            return
        paths.append(manifest)
        for record in json.loads(manifest.read_text())['takes']:
            paths.append(Path(record['prompt']))
            paths.extend((Path(value) for value in record['images']))
    for key in ('references', 'location_references', 'memory_references'):
        paths.extend((Path(p) for p in saved.get(key) or []))
    for key in ('reference_image', 'follow_last_frame'):
        if saved.get(key):
            paths.append(Path(saved[key]))
    if not all((p.is_file() for p in paths)):
        return
    _state_io_write_json_atomic(work / 'previs_delivery_checkpoint.json', {'version': 1, 'model': inputs['model'], 'inputs': saved, 'files': {str(p.resolve()): _sha(p) for p in paths}})

def load_previs_delivery_checkpoint(context):
    """Resume the frozen delivery only while story, source and refs are unchanged."""
    if not _has_previs_context(context) or context.get('review_candidate') or (not context.get('work_dir')):
        return None
    work = Path(context['work_dir'])
    try:
        checkpoint = json.loads((work / 'previs_delivery_checkpoint.json').read_text())
        model = context.get('configured_video_model') or context.get('video_model') or context.get('model')
        if checkpoint.get('version') != 1 or checkpoint.get('model') != model:
            return None
        saved = checkpoint['inputs']
        if bool(context.get('follow_tail_as_first_frame')) != bool(saved.get('follow_tail_as_first_frame')):
            return None
        if saved.get('follow_tail_as_first_frame') and any((context.get(key) != saved.get(key) for key in ('follow_target_id', 'follow_last_frame'))):
            return None
        if bool(context.get('previs_initial_first_frame')) != bool(saved.get('previs_initial_first_frame')):
            return None
        if saved.get('delivery_tool', 'video-gen-from-previs') not in ('video-gen-from-previs', 'video-gen-takewise-from-previs'):
            return None
        for key in ('duration', 'w', 'h', 'ratio', 'out_path', 'last_frame_out', 'first_frame_out'):
            if key in context and key in saved and (context[key] != saved[key]):
                return None
        if Path(saved['work_dir']).resolve() != work.resolve():
            return None
        if not checkpoint.get('files') or any((_sha(path) != sha for path, sha in checkpoint['files'].items() if Path(path).resolve() != (work / 'shot_memory.json').resolve())):
            return None
        if saved['user_input'].strip() != (work / 'final_video_prompt.txt').read_text().strip():
            return None
        if saved.get('previs_initial_first_frame'):
            from tools.blender.delivery import resolve_first_frame_inputs
            from tools.blender.delivery import first_frame_manifest_path
            if saved.get('delivery_tool', 'video-gen-from-previs') != 'video-gen-from-previs':
                return None
            resolved = resolve_first_frame_inputs(saved, work)
            if resolved.get('finished_first_frame_origin') != 'initial_previs':
                return None
            manifest_path = first_frame_manifest_path(resolved, work)
            manifest = json.loads(manifest_path.read_text())
            bound = {**manifest['source_bindings'], str(manifest_path): _sha(manifest_path), str(Path(resolved['finished_first_frame']).resolve()): manifest['image_sha256']}
            if any((checkpoint['files'].get(path) != sha for path, sha in bound.items())):
                return None
            saved = resolved
        elif saved.get('finished_first_frame'):
            return None
        return saved
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _has_previs_context(context):
    if context.get('blender_previs') or context.get('prompt_mode') == 'whitebox':
        return True
    work = context.get('work_dir')
    return bool(work and any((Path(work)/name).is_file() for name in
                ('previs_preparation_checkpoint.json','previs_delivery_checkpoint.json','previs_final_selection.json')))
