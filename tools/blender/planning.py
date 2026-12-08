"""Planning tool implementation."""
from __future__ import annotations
from vol.paths import source_path
import hashlib
import json
import math
import time
from pathlib import Path

def _call(ctx, *, system, facts, images, model, work_dir, stage, max_tokens=20000, patch_program=None):
    from tools.blender.validation import _json_response as _cap_tool_previs__json_response
    from tools.blender.validation import _record_previs_usage as _cap_tool_previs__record_previs_usage
    import token_tracker as _cap_tool_previs_ct
    from tools.blender.execution import _read as _local_read
    from tools.blender.execution import _compact_scene_records as _local_compact_scene_records
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    if stage == 'previs-python-plan' and facts.get('patch_base_sha256') and facts.get('current_source_pixel_evidence'):
        from tools.blender.validation import pack_local_revision_images
        images, labels, media_receipt = pack_local_revision_images(images, facts.get('image_order', []), work_dir)
        if media_receipt:
            facts = {**facts, 'image_order': labels, 'author_pixel_board_mapping': {'scope': media_receipt['scope'], 'limits': media_receipt['limits'], 'boards': [{'path': b['path'], 'tiles': [{'label': t['label'], 'rectangle': t['rectangle']} for t in b['tiles']]} for b in media_receipt['boards']], 'full_resolution_endpoint_labels': media_receipt['full_resolution_endpoint_labels']}}
    diagnostics = Path(work_dir) / 'previs_execution_diagnostics.json'
    if stage in {'previs-python-plan', 'previs-code-repair'} and diagnostics.is_file():
        notes = _local_read(diagnostics)
        supplied = notes.get('actual_failed_program', {}).get('program', {}).get('shot_python')
        source_hash = facts.get('code_sources', {}).get('shot_python', {}).get('sha256')
        if isinstance(supplied, str) and source_hash == hashlib.sha256(supplied.encode()).hexdigest():
            notes.pop('actual_failed_program')
            notes['actual_failed_program_ref'] = 'The same exact current source is supplied once in top-level code_sources, with metadata in current_program.'
        facts = {**facts, 'task_private_mechanical_diagnosis': {'path': str(diagnostics), 'sha256': hashlib.sha256(diagnostics.read_bytes()).hexdigest(), 'notes': notes, 'limits': 'Diagnoses to verify against actual geometry, never a rendered/contact/style acceptance.'}}
    if stage in {'previs-python-plan', 'previs-code-repair'}:
        from tools.blender.planning import compact_author_evidence_index
        system = compact_author_evidence_index(system)
        system += '\nFINAL AUTHORING PHASE: Your deliverable NOW is executable Python or the required local source patch. The HOST will execute it in Blender afterwards. Put necessary actual-object queries, view_layer updates, surface measurements and pose solving INSIDE that Python. You do not need live Blender access before writing such code, and must not return blocked_pending_runtime_evidence merely because these future runtime measurements have not yet happened. No pre-execution contact/visual success claim is requested. Use the supplied current source as an explicitly unverified repair baseline; record its unresolved defects and fix them in executable code. A concrete proven missing upstream control can still be reported as blocked_upstream_asset_incompatibility.'
    before, started = (_cap_tool_previs_ct.get_summary(), time.monotonic())
    from tools.blender.planning import model_json
    from tools.blender.planning import failed_patch_author_view
    from tools.blender.planning import whitebox_author_view
    model_facts = failed_patch_author_view(facts)
    if stage == 'previs-python-plan' or (stage == 'previs-python-interact' and facts.get('phase') == 'shot'):
        model_facts = whitebox_author_view(model_facts, allow_coverage_replan=facts.get('allow_coverage_replan') is True)
        model_facts = {key: value if key in ('entity_assets', 'program', 'current_program', 'invalid_program') or (key == 'base_scene_manifest' and isinstance(value, dict) and value.get('inventory_note')) else _local_compact_scene_records(value) for key, value in model_facts.items()}
    else:
        model_facts = _local_compact_scene_records(model_facts)
    user = model_json(model_facts)
    if stage == 'previs-python-interact' and any((row['op'] == 'query' for row in facts.get('history', []))):
        payload = json.loads(user)
        for row, original in zip(payload['history'], facts['history']):
            if original['op'] == 'query' and 'result' in original:
                row['result'] = original['result']
        if facts['history'][-1].get('result_in') == 'last_response.result':
            payload['last_response']['result'] = facts['last_response']['result']
        user = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    if facts.get('patch_base_sha256'):
        terminal = json.loads(user)
        terminal['FINAL_NATIVE_PATCH_RESPONSE_CONTRACT'] = {'base_sha256': facts['patch_base_sha256'], 'code_edits': [{'field': 'shot_python', 'search': 'unique exact original text', 'replace': 'exact intended replacement Python'}], 'metadata_updates': 'Only changed complete scene_read/continuity/blender_source/characters/shots fields, or {}.', 'instruction': 'Return only base_sha256, code_edits, metadata_updates. No patch_base_sha256, patches, block, metadata_patch or commentary keys. This exact output contract overrides the rejected example.'}
        user = model_json(terminal)
    record = {'system': system, 'user': user, 'images': list(images), 'model': model, 'max_tokens': max_tokens}
    if facts.get('committed_preview_recovery'):
        recovery = facts['committed_preview_recovery']
        record['paused_preview_evidence'] = {'files': recovery['source_and_evidence_sha256'], 'saved_previews': recovery['saved_previews']}
    from models.runtime import llm_call_context
    if stage == 'previs-python-plan' and facts.get('patch_base_sha256') and (patch_program is not None):
        from models.runtime import default_llm, default_vlm
        from models.routing import resolve
        caller = ctx.vlm if images else ctx.llm
        if caller is (default_vlm if images else default_llm):
            bound = resolve('vision' if images else 'text', model=model)
            record.update(requested_provider=bound.channel, model_binding=bound.identity)
        else:
            record['requested_provider'] = 'injected'
    if 'requested_provider' in record and (not facts.get('contract_error')):
        from tools.blender.planning import resolve_model_record_refs
        current_facts = resolve_model_record_refs(json.loads(user))
        request_keys = ('system', 'model', 'requested_provider', 'model_binding', 'images', 'max_tokens', 'paused_preview_evidence')
        for old_path in sorted(Path(work_dir).glob(stage + '_call_*.json'), key=lambda p: p.stat().st_mtime, reverse=True):
            old = json.loads(old_path.read_text())
            if not old.get('raw_response') or any((old.get(key) != record.get(key) for key in request_keys)):
                continue
            try:
                previous = resolve_model_record_refs(json.loads(old['user']))
            except ValueError:
                continue
            previous.pop('contract_error', None)
            previous.pop('invalid_patch', None)
            if previous != current_facts:
                continue
            from tools.blender.validation import canonical_patch
            from tools.blender.validation import merge_program
            try:
                proposal = _cap_tool_previs__json_response(old['raw_response'])
                canonical, receipt = canonical_patch(patch_program, proposal)
                merge_program(patch_program, canonical)
            except (ValueError, KeyError, IndexError, TypeError, SyntaxError):
                continue
            _state_io_write_json_atomic(Path(work_dir) / 'native_patch_format_recovery.json', {'source_call': str(old_path), 'source_call_sha256': hashlib.sha256(old_path.read_bytes()).hexdigest(), **receipt})
            return canonical
    call_record = Path(work_dir) / f'{stage}_call_{time.time_ns()}.json'
    _state_io_write_json_atomic(call_record, record)
    try:
        with llm_call_context(role='previs-code-author', review_assessment=False):
            if images:
                raw = ctx.vlm(user, images, system_prompt=system, model=model, max_tokens=max_tokens, temperature=0, **{'preserve_image_resolution': True} if facts.get('director_sequence_evidence') else {})
            else:
                raw = ctx.llm(system, user, model=model, max_tokens=max_tokens)
    except Exception:
        _cap_tool_previs__record_previs_usage(work_dir, stage=stage, model=model, started=started, before=before, status='request_failed')
        raise
    _cap_tool_previs__record_previs_usage(work_dir, stage=stage, model=model, started=started, before=before, status='returned')
    record['raw_response'] = raw
    _state_io_write_json_atomic(call_record, record)
    try:
        return _cap_tool_previs__json_response(raw)
    except json.JSONDecodeError:
        (work_dir / f'{stage}_invalid_{time.time_ns()}.txt').write_text(raw)
        raise

def narrative_context(film, shot):
    """Keep graph continuity and ordered story beats visible to both planners."""
    from vol.program import Follow
    from tools.authoring.prompts import authored_beats
    ordered = list(film.all_shots())
    index = next((i for i, item in enumerate(ordered) if item.id == shot.id))
    follow = next((edge.target for edge in shot.resolved_inputs or shot.inputs or [] if isinstance(edge, Follow)), None)
    previous = follow or (ordered[index - 1] if index else None)
    from tools.authoring.prompts import is_nested_design
    from tools.authoring.prompts import execution_packet
    from tools.authoring.prompts import shot_summary
    from tools.authoring.prompts import CONTRACT
    if is_nested_design(shot):
        return {'shot_id': shot.id, 'planned_cinematography': execution_packet(film, shot), 'follow_source_shot_id': follow.id if follow else None, 'previous_shot': shot_summary(previous) if previous else None, 'next_shot': shot_summary(ordered[index + 1]) if index + 1 < len(ordered) else None, 'contract': CONTRACT}
    return {'shot_id': shot.id, 'beat': shot.beat, 'take_id': getattr(shot, 'take_id', None), 'planned_cinematography': getattr(shot, 'cinematography', None), 'authored_beats': authored_beats(shot), 'follow_source_shot_id': follow.id if follow else None, 'previous_shot': {'shot_id': previous.id, 'scene_id': previous.scene_id, 'beat': previous.beat} if previous else None, 'next_beat': ordered[index + 1].beat if index + 1 < len(ordered) else None, 'contract': "Preserve any explicit framing/camera order in the beat's merged visual descriptions; derive executable timing from that sequence. Follow continues the predecessor's action phase and world state. Do not replay completed actions or reset positions. A cut may change viewpoint without resetting time. Only explicit story time skips justify ellipsis."}

def source_handoff_context(*, preview_only, follow_source, tail):
    """Describe which real predecessor artifact this phase actually inherits."""
    return {'phase': 'whitebox_source_construction' if preview_only else 'final_production_source', 'predecessor_shot_id': follow_source, 'supplied_tail': str(tail) if tail else None, 'supplied_tail_kind': 'selected_whitebox_tail' if preview_only else 'selected_finished_video_tail', 'contract': 'Construct the executable whitebox animation now. For follow continuity, load the selected predecessor end_state.blend and inherit its actual camera, lens, poses, fitted gripping hands and nonzero velocity. The supplied preview tail is genuine WHITEBOX evidence, never a finished-film frame. Final-video and final_last_frame fields are intentionally pending at this source-only phase and are NOT prerequisites for constructing later whiteboxes. Instructions in the final video prompt about finished-tail conditioning apply later, when each finished segment has actually been generated and reviewed. Do not invent a missing-upstream guard or a placeholder instead of animation.' if preview_only else "Use the selected finished predecessor's actual tail for downstream video conditioning, while the Blender source inherits its saved end state. Do not claim pixel/state equivalence without checking the actual evidence."}

def director_camera_brief(inputs, ctx, shot):
    """Exact authored WB handoff; host locates instructions, never invents cameras."""
    bindings = [row for row in inputs.get('director_revision_bindings', []) if row.get('shot_id') == shot.id]
    if not bindings:
        return None
    from tools.blender.continuity import run_root
    from tools.authoring.prompts import authored_beats
    root = run_root(inputs, ctx)
    if not root:
        raise ValueError('Director camera handoff needs actual production root')
    package_path = Path(root) / 'director_learning/used_knowledge_packages.json'
    packages = json.loads(package_path.read_text())['styles']
    guide_bindings = []
    for name, package in packages.items():
        expected = package['guide_sha256']
        snapshots = list((Path(root) / 'director_learning/used_skills').glob('*.md'))
        matches = [path for path in snapshots if hashlib.sha256(path.read_text().strip().encode()).hexdigest() == expected]
        if not matches:
            raise ValueError('Director camera handoff guide differs from actual used snapshot')
        guide_bindings.append({'style': name, 'guide_sha256': expected, 'snapshot_path': str(matches[0]), 'snapshot_file_sha256': hashlib.sha256(matches[0].read_bytes()).hexdigest()})
    takes = authored_beats(shot) or [{'id': getattr(shot, 'take_id', None) or shot.id, 'description': shot.beat}]
    rows = []
    for row in bindings:
        quote = row.get('beat_quote')
        instruction = row.get('whitebox_instruction')
        target = row.get('target_id')
        if not isinstance(quote, str) or len(quote.strip()) < 8 or quote not in shot.beat or (not isinstance(instruction, str)) or (not instruction.strip()) or (not isinstance(target, str)) or (not target.strip()):
            raise ValueError('Camera target must bind exact current shot beat and authored WB instruction')
        qstart = shot.beat.index(quote)
        qend = qstart + len(quote)
        matching = [take['id'] for take in takes if shot.beat.index(take['description']) < qend and shot.beat.index(take['description']) + len(take['description']) > qstart]
        if not matching:
            raise ValueError('Camera target cannot be located in actual authored takes')
        rows.append({'target_id': target, 'shot_id': shot.id, 'actual_take_ids': matching, 'beat_quote': quote, 'whitebox_instruction': instruction, 'next_visible_test': row.get('next_visible_test'), 'design_change': row.get('design_change'), 'preserve': row.get('preserve')})
    return {'version': 'director-camera-handoff-v1', 'shot_id': shot.id, 'source_guides': guide_bindings, 'actual_program_camera': getattr(shot, 'camera', None) or 'unspecified', 'actual_authored_cinematography': getattr(shot, 'cinematography', None), 'actual_authored_takes': takes, 'targets': rows, 'measurement_limits': 'Camera distance/height not explicitly authored remain unspecified; choose executable values natively from actual scene geometry, never report them as source measurements. Endpoint displacement/distance/aim checks do not establish the full path or camera-subject relative motion. Inspect actual complete WB video including a middle timestamp and both sides of cuts; correlate existing camera/projection measurements. Gray proxies establish placement/crop/occlusion/coarse volume/light-zone traversal only, not real facial perspective, finished color or film texture.'}
CAMERA_BRIEF_CONTRACT = '\nDIRECTOR CAMERA HANDOFF: director_camera_brief contains exact current-shot native-authored target instructions and actual beat/take links, not host-created photography or evidence of successful execution. Preserve the complete learned guide and fixed story. Realize these applicable instructions with actual camera transforms/targets/keyframes and relative subject motion. For review, use the same target IDs and actual take IDs to locate observed placement, crop, occlusion, parallax, relative motion and light-zone traversal in the complete WB video; cite actual middle as well as start/end times. Existing endpoint/projection measurements supplement pixels and cannot prove the whole path. Report concrete differences and minimum camera/source revisions; do not transfer a failed WB camera to H3 adjectives or certify final facial/material/color appearance from proxies. Unknown dimensions remain unspecified/unverified, never invented source measurements.\n'

def _source_versions(candidates, assets, film, shot, scene_dir):
    """Keep incompatible predecessor state as evidence without offering its geometry."""
    from tools.blender.execution import _read as _local_read
    from vol.program import Follow
    usable, evidence = ({}, {})
    for source_id, state in candidates.items():
        objects = (state.get('object_manifest') or {}).get('objects') or []
        roots = [obj for obj in objects if obj.get('entity_id') in assets]
        conflicts = [obj for obj in roots if (obj.get('entity_asset_fingerprint'), obj.get('name')) != (assets[obj['entity_id']].get('fingerprint'), assets[obj['entity_id']].get('root_object'))]
        if not conflicts:
            usable[source_id] = state
            continue
        names = {obj['name'] for obj in roots}
        while True:
            descendants = {obj['name'] for obj in objects if obj.get('parent') in names}
            if descendants <= names:
                break
            names.update(descendants)
        memory = state.get('shot_memory') or {}
        evidence[source_id] = {'incompatible_entities': [{'entity_id': obj['entity_id'], 'embedded_fingerprint': obj.get('entity_asset_fingerprint'), 'selected_fingerprint': assets[obj['entity_id']]['fingerprint']} for obj in conflicts], 'state_blend_sha256': state.get('state_blend_sha256'), 'end_positions': state.get('end_positions'), 'end_poses': state.get('end_poses'), 'carried_facts': state.get('carried_facts'), 'observed_transforms_and_attachments': [{key: obj[key] for key in ('name', 'parent', 'type', 'position', 'rotation', 'scale', 'constraints', 'entity_id') if key in obj} for obj in objects if obj['name'] in names], 'recorded_story_state': {key: memory[key] for key in ('continuity', 'entity_bindings', 'entity_end_positions', 'entity_end_appearance', 'state_alignment') if key in memory}}
    follow = next((edge.target.id for edge in shot.resolved_inputs or shot.inputs or [] if isinstance(edge, Follow)), None)
    if follow in evidence:
        raise ValueError(f'Formal Follow source {follow} contains incompatible embedded Entity versions')
    ordered = list(film.all_shots())
    index = ordered.index(shot)
    reblock = bool(index and ordered[index - 1].id in evidence)
    if reblock:
        from tools.blender.assets import read_scene_asset
        base = read_scene_asset(scene_dir / 'scene_asset.json')
        selected_roots = {asset.get('root_object') for asset in assets.values()}
        if not base or Path(base['blend_path']).resolve() != (scene_dir / 'scene_base.blend').resolve() or base['objects'] != (_local_read(scene_dir / 'scene_objects.json').get('objects') or []) or any((obj.get('entity_id') or obj.get('entity_asset_fingerprint') or obj.get('name') in selected_roots or (obj.get('type') in ('ARMATURE', 'CAMERA')) for obj in base['objects'])):
            raise ValueError('Entity version change at a Cut requires a verified actor-free scene base')
    return (usable, evidence, reblock)

def plan_python(inputs, ctx):
    from tools.blender.continuity import _candidate_states as _cap_tool_previs__candidate_states
    from tools.blender.validation import _digest as _cap_tool_previs__digest
    from tools.blender.tool import _planning_character_images as _cap_tool_previs__planning_character_images
    from tools.blender.validation import _previs_duration as _cap_tool_previs__previs_duration
    from tools.blender.review import _previs_review_frames as _cap_tool_previs__previs_review_frames
    from tools.blender.tool import _previs_selection_key as _cap_tool_previs__previs_selection_key
    from tools.blender.continuity import _shot_context as _cap_tool_previs__shot_context
    from tools.blender.execution import _apply_photography_targets as _local_apply_photography_targets
    from tools.blender.execution import _archive_entity_version_attempt as _local_archive_entity_version_attempt
    from tools.blender.execution import _archive_paused_patch_base as _local_archive_paused_patch_base
    from tools.blender.execution import _committed_preview_patch_base as _local_committed_preview_patch_base
    from tools.blender.execution import _read as _local_read
    from tools.blender.execution import _verify_paused_entity_versions as _local_verify_paused_entity_versions
    from tools.blender.execution import existing_environment_library as _local_existing_environment_library
    from tools.blender.execution import FPS as _local_FPS
    from tools.blender.execution import PHOTOGRAPHY_BINDING_CONTRACT as _local_PHOTOGRAPHY_BINDING_CONTRACT
    from tools.blender.execution import _replace_execution_metadata as _local_replace_execution_metadata
    from tools.blender.execution import validate_program as _local_validate_program
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from tools.registry import _tool_system_prompt as _host_tool_system_prompt
    from tools.registry import load_tool as _host_load_tool
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from models.runtime import whitebox_code_model
    prompt = _host_require_text(inputs, 'user_input', 'previs-plan')
    shot, scene, scene_dir, work = _cap_tool_previs__shot_context(inputs, ctx)
    duration = _cap_tool_previs__previs_duration(inputs.get('duration') or shot.resolved_duration or 8, max_seconds=300)
    model = whitebox_code_model(inputs.get('blender_llm_model') or inputs.get('planning_model') or inputs.get('model') or _host_load_tool('previs-plan').default_model)
    candidates = _cap_tool_previs__candidate_states(inputs['film'], shot, scene_dir)
    narrative = narrative_context(inputs['film'], shot)
    continuous_take = inputs.get('continuous_take') is True
    if continuous_take:
        narrative['contract'] += ' This is one uninterrupted camera take across production segments. Use exactly one camera take. The predecessor tail is this segment opening: preserve its exact camera world transform, lens and visible object states at frame 1, continue its nonzero velocity and action phase, then develop the next action smoothly. No cut, camera reset, ellipsis, dissolve or blackout.'
        narrative['continuous_take_contract'] = narrative['contract']
    coverage_replan = bool(inputs.get('revision_patch') and inputs.get('allow_coverage_replan'))
    if coverage_replan:
        narrative['contract'] = 'Independent directing review rejected the previous coverage. The proposed camera order and internal cuts may change; preserve the raw story, total duration, identity, causal order and world-state continuity. Follow still continues the predecessor without replaying or resetting its action.'
    follow_source = narrative['follow_source_shot_id']
    if follow_source and follow_source not in candidates:
        raise ValueError(f'continuous shot requires predecessor whitebox memory: {follow_source}')
    base = scene_dir / 'scene_base.blend'
    current_path = work / 'previs_plan.json'
    current = json.loads(current_path.read_text()) if current_path.is_file() else None
    recovery = None
    resumed_previews = []
    if inputs.get('revision_patch') and current and (work / 'shot_execution_resume.json').is_file() and (not _host_ready(work / 'whitebox_cuts.mp4')):
        _local_verify_paused_entity_versions(current, inputs, ctx)
        current, recovery, resumed_previews = _local_committed_preview_patch_base(work, scene_dir, current, candidates)
    reference = inputs.get('reference_image') or scene.anchor_image
    if reference and recovery is None:
        from tools.blender.assets import compatible_scene_asset
        state = getattr(ctx, 'film_state', None)
        asset = compatible_scene_asset(inputs['film'], scene, run_dir=Path(state.run_dir) if state else Path(inputs['work_dir']).parent, reference=reference)
        if asset is None:
            raise ValueError('Missing Scene whitebox dependency: ' + scene.id + '; run its declared asset task before shot planning')
        if state and hasattr(state, 'register'):
            state.register(scene.id, 'whitebox_asset', Path(asset['blend_path']))
            state.register(scene.id, 'whitebox_manifest', Path(asset['manifest_path']))
    from tools.blender.assets import assets_for_shot
    entity_assets = current.get('entity_assets') or {} if recovery else assets_for_shot(inputs, ctx)
    candidates, reblocking_evidence, reblock = _source_versions(candidates, entity_assets, inputs['film'], shot, scene_dir)
    if continuous_take and follow_source:
        from tools.blender.planning import measure_handoff
        candidates[follow_source]['measured_terminal_motion'] = measure_handoff(candidates[follow_source], work)
    old_assets = (current or {}).get('entity_assets') or {}
    changed_assets = {entity: {'from': old_assets[entity].get('fingerprint'), 'to': asset.get('fingerprint')} for entity, asset in entity_assets.items() if entity in old_assets and old_assets[entity].get('fingerprint') != asset.get('fingerprint')}
    if changed_assets and _host_ready(work / 'whitebox_cuts.mp4'):
        raise ValueError('A rendered shot retains its original Entity versions; use a new shot attempt')
    reference = Path(inputs['reference_image']) if inputs.get('reference_image') else None
    characters, labels = _cap_tool_previs__planning_character_images(inputs)
    images = [str(path) for path in (reference, *characters) if path and path.is_file()]
    previous_memory = candidates.get(follow_source, {}).get('shot_memory', {})
    tail = inputs.get('follow_last_frame') or (previous_memory.get('whitebox_last_frame') if ctx.stop_after_whitebox else None) or previous_memory.get('final_last_frame')
    if tail and Path(tail).is_file():
        images.append(str(tail))
    recovered_labels = []
    source_book = scene_dir.parents[2] / 'additional_previs_state_sources.json'
    if source_book.is_file():
        for source_id in json.loads(source_book.read_text()).get(shot.id, []):
            frame = candidates.get(source_id, {}).get('shot_memory', {}).get('final_last_frame')
            if frame and Path(frame).is_file() and (str(frame) not in images):
                images.append(str(frame))
                recovered_labels.append('Actual final frame of earlier referenced narrative state: ' + source_id)
    failed_execution = _local_read(work / 'failed_shot_execution.json')
    failed_source_repair = bool(current and (not inputs.get('revision_patch')) and (failed_execution.get('status') in {'execution_failed', 'execution_failed_native_source_recovered'}) and (failed_execution.get('source_sha256') == hashlib.sha256(current.get('shot_python', '').encode()).hexdigest()) and (current.get('entity_assets', {}) == entity_assets) and (work / 'previs_planning_prompt.txt').is_file() and ((work / 'previs_planning_prompt.txt').read_text().strip() == prompt.strip()) and math.isclose(sum((float(t['duration_s']) for t in current.get('shots', []))), duration, abs_tol=1e-06) and (not _host_ready(work / 'whitebox_cuts.mp4')))
    if failed_source_repair:
        inputs = {**inputs, 'revision_patch': True, 'allow_coverage_replan': False}
        coverage_replan = False
    storyboard_key = _cap_tool_previs__digest({'beat': shot.beat, 'cinematography': getattr(shot, 'cinematography', None), 'take_id': getattr(shot, 'take_id', None)})
    approved_coverage = bool(current and (current.get('coverage_revision') or {}).get('source_storyboard_key') == storyboard_key and ((current.get('coverage_revision') or {}).get('reason') == 'independent_directing_review'))
    if approved_coverage and (not coverage_replan):
        narrative['contract'] = 'The current selected coverage supersedes the original camera proposal. Preserve current_approved_coverage take IDs, order and durations during ordinary repairs. Preserve raw story, total duration and world-state continuity; never replay completed actions or reset inherited positions.'
    owner_path = scene_dir / 'scene_base.owner.json'
    owner = json.loads(owner_path.read_text()) if owner_path.is_file() else {}
    other_scene_states = [path for path in (scene_dir / 'states').glob('*.json') if path.stem != shot.id]
    allow_base_revision = base.is_file() and (not other_scene_states)
    facts = {'final_video_prompt': prompt, 'scene_id': scene.id, 'explicit_source_scope_authorization': inputs.get('source_scope_authorization'), 'scene_setting': scene.setting, 'duration_s': duration, 'fps': _local_FPS, 'base_scene_available': base.is_file(), 'existing_environment_library': _local_existing_environment_library(scene_dir), 'base_scene_revision_allowed': allow_base_revision, 'base_scene_manifest': _local_read(scene_dir / 'scene_objects.json'), 'base_scene_understanding': _local_read(scene_dir / 'scene_understanding.json'), 'earlier_state_snapshots': candidates, 'narrative_context': narrative, 'entity_state_catalog': [{'entity_id': e.id, 'description': e.description, 'states': e.states} for e in inputs['film'].entities], 'entity_reference_bindings': inputs.get('entity_reference_bindings') or [], 'entity_assets': entity_assets, 'scene_support_entity_ids': [name for name in entity_assets if name not in {e.id for e in (shot.resolved_entities if shot.resolved_entities is not None else shot.entities or scene.entities or [])}], 'scene_support_asset_scope': 'Already-built libraries declared in this scene may support off-screen physical continuity (for example a cropped-out ridden vehicle). Availability does not add on-screen subjects or authorize new events. Bind only needed dependencies in characters; keep the original visible roster and framing.', 'world_state_context': inputs.get('world_state_context'), 'source_handoff': source_handoff_context(preview_only=ctx.stop_after_whitebox, follow_source=follow_source, tail=tail), 'image_order': (['location plate'] if reference and reference.is_file() else []) + labels + (['selected predecessor WHITEBOX tail' if ctx.stop_after_whitebox else 'selected predecessor finished tail'] if tail and Path(tail).is_file() else []), 'feedback': inputs.get('feedback') or ((work / 'previs_feedback.txt').read_text() if (work / 'previs_feedback.txt').is_file() else None)}
    if reblocking_evidence:
        facts['earlier_state_reblocking_evidence'] = {'states': reblocking_evidence, 'scope': 'These native transforms and story facts describe prior proxy state. The mismatched checkpoints cannot be loaded. Preserve the same world time and action phase, position, heading and contacts across a cut. Solve new controls on the selected Entity geometry. Verify the handoff against actual pixels.'}
        if reblock:
            facts['earlier_state_reblocking_evidence']['required_source'] = 'scene_base'
    facts['image_order'].extend(recovered_labels)
    if recovery:
        images.extend((row['path'] for row in resumed_previews))
        facts['image_order'].extend((f"SAVED CURRENT CANDIDATE BLENDER PREVIEW: frame {row['frame']} at {row['time_s']:.3f}s" for row in resumed_previews))
        facts['committed_preview_recovery'] = {'status': 'paused_before_export', 'visual_or_contact_acceptance': False, 'source_and_evidence_sha256': recovery, 'saved_previews': resumed_previews, 'scope': 'The patch base contains only executed blocks committed to the checkpoint. Any attached stills are saved actual previews after that commit. Missing or unverified images are omitted. These stills carry no approval. Validate the patched source.'}
    if failed_source_repair:
        facts['failed_execution_recovery'] = {'source_sha256': failed_execution['source_sha256'], 'error': failed_execution.get('error') or failed_execution.get('reason'), 'status': 'unrendered_failed_draft_for_native_local_repair', 'visual_or_contact_acceptance': False}
    if approved_coverage:
        facts['current_approved_coverage'] = [{k: take[k] for k in ('id', 'duration_s', 'cinematography') if k in take} for take in current['shots']]
    from vol.context import author_evidence
    sequence_images, sequence_instruction = author_evidence(inputs, 'whitebox')
    if sequence_images:
        images.extend(sequence_images)
        facts['image_order'].extend(['author-only chronological source evidence'] * len(sequence_images))
        facts['director_sequence_evidence'] = sequence_instruction
    if inputs.get('revision_patch') and _host_ready(work / 'whitebox_cuts.mp4'):
        source_video = work / 'whitebox_cuts.mp4'
        source_sha = hashlib.sha256(source_video.read_bytes()).hexdigest()
        feedback_dir = work / 'previs_revision_evidence' / source_sha[:16]
        feedback_dir.mkdir(parents=True, exist_ok=True)
        rejected_frames = _cap_tool_previs__previs_review_frames(work, feedback_dir)
        images.extend((str(path) for path, _ in rejected_frames))
        facts['image_order'].extend(('CURRENT SOURCE WHITEBOX TO REPAIR: ' + label for _, label in rejected_frames))
        facts['current_source_pixel_evidence'] = {'video_sha256': source_sha, 'scope': 'Actual current camera/staging pixels, not an approval; verify prose feedback against these views.', 'frames': [{'path': str(path), 'locator': label, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()} for path, label in rejected_frames]}
    if inputs.get('revision_patch'):
        from tools.blender.validation import patch_facts
        if not current:
            raise ValueError('local revision requires an existing previs program')
        facts = {**patch_facts(current), **facts}
        if coverage_replan:
            facts['allow_coverage_replan'] = True
        facts['revision_contract'] = 'Return local SEARCH/REPLACE patches. The independent directing review found the coverage itself inadequate: replan take boundaries, sizes and positions if needed, overriding the previous proposed coverage but preserving the raw story, continuity and total duration. Update visible actors and cinematography.' if coverage_replan else 'Return local SEARCH/REPLACE patches; preserve take IDs, order and durations. Update visible actors when the corrected framing changes visibility.'
    if current and (not inputs.get('revision_patch')) and _host_ready(work / 'whitebox_cuts.mp4'):
        follow = Path(tail) if tail and Path(tail).is_file() else None
        key = _cap_tool_previs__previs_selection_key(prompt, reference if reference and reference.is_file() else None, model, candidates, follow, characters, {'world_state': inputs.get('world_state_context'), 'scene_understanding': facts['base_scene_understanding'] or None, 'entity_reference_bindings': inputs.get('entity_reference_bindings'), 'entity_assets': entity_assets})
        if _local_read(work / 'previs_final_selection.json').get('selection_key') == key:
            return prompt
    camera_brief = director_camera_brief(inputs, ctx, shot)
    if camera_brief:
        facts['director_camera_brief'] = camera_brief
    from tools.blender.review import CAMERA_CONTRACT
    from tools.blender.review import validate_camera_contract
    from tools.blender.planning import phase_skill_text
    system = _host_compose_system(_host_tool_system_prompt('previs-plan'), phase_skill_text(inputs.get('skill_text'), phase='plan')) + CAMERA_CONTRACT
    if camera_brief:
        system += CAMERA_BRIEF_CONTRACT + '\nACTUAL CAMERA BRIEF SHA256 ' + hashlib.sha256(json.dumps(camera_brief, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    system += '\nWHITEBOX EXECUTION: implement the mounted skill and authored action, performance, camera and spatial relationships throughout every Take. Reuse entity libraries and the existing base scene. Generate executable code in one response; contract-error retries remain allowed.'
    system += "\nCANDIDATE EXECUTION: produce executable source for the host's observed checks and render. Follow the mounted skill for primary viewing requirements, repair scope and unresolved conflicts. Report limitations honestly; execution does not establish visual approval."
    system += _local_PHOTOGRAPHY_BINDING_CONTRACT
    from tools.blender.validation import SOURCE_CONTRACT
    system += SOURCE_CONTRACT
    system += "\nAUTHORING VS VALIDATION PHASE: This code-writing call has no live project access. Write executable code that reads actual bpy object/bone rest matrices, lengths, bounds and registered controls after the libraries load; it may solve poses from those measured values at runtime. Missing serialized rest matrices do not authorize invented measurements; companion interaction_geometry describes measured capability. Host execution, queries, previews and independent review must verify the resulting pose, support and contact. Use the host's actual FPS/frame allocation for decimal Take durations. Preserve authored Take count, order and total duration. Return an executable candidate for observed validation, not a pre-execution certification.\n"
    system += '\nAUTHORITATIVE CURRENT TOOL PHASE:\n' + facts['source_handoff']['contract']
    if inputs.get('revision_patch'):
        from tools.blender.validation import PATCH_CONTRACT
        system += PATCH_CONTRACT
    from tools.authoring.prompts import authored_beats
    beats = authored_beats(shot)
    if beats and (not getattr(shot, 'cinematography', None)) and (not (coverage_replan or approved_coverage)):
        system += f"\nAUTHORITATIVE BEATS: output exactly {len(beats)} camera takes, one per labelled photographic beat, in order. Preserve each beat's framing, focus, facing, motion and sound. Allocate compact durations within the total segment time; no per-beat duration is prescribed. Do not turn action phases inside one beat into extra cuts or replay completed actions across beats."
    if getattr(shot, 'cinematography', None) and (not (coverage_replan or approved_coverage)):
        from tools.authoring.prompts import authored_takes
        planned = authored_takes(shot)
        if any((take.get('visual_targets') for take in planned)):
            system += '\nSolve the authored visual_targets against evaluated meshes. Place the decisive action at its offset_s on the Take clock, then solve camera position, aim and focal length for the screen ranges. Check actual lines of sight against near geometry. Carry the shared light and palette through cuts. In a fixed view, use distance through the approach and release to produce the intended size change.'
        system += f"\nAUTHORITATIVE STORYBOARD: planned_cinematography is the authored coverage for this generation task's {len(planned)} camera take(s). Realize each opening, crop, focus, facing, motion and ending with actual Blender keyframes. Preserve its opening scale even if another general rule suggests an establishing view. Output exactly {len(planned)} items in shots, in their planned order; preserve their durations and internal cut times. Do not add, remove or collapse cuts. Additional coverage requires an upstream storyboard/grouping revision."
    fingerprint_facts = dict(facts)
    if (not base.is_file() or owner.get('shot_id') == shot.id) and (not inputs.get('revision_patch')):
        for key in ('base_scene_available', 'base_scene_revision_allowed', 'base_scene_manifest', 'base_scene_understanding'):
            fingerprint_facts.pop(key, None)
    fingerprint = _cap_tool_previs__digest({'facts': fingerprint_facts, 'system': system, 'model': model, 'images': [hashlib.sha256(Path(i).read_bytes()).hexdigest() for i in images]})
    source_path = work / 'previs_plan.source.json'
    if current and (not inputs.get('revision_patch')) and (_local_read(source_path).get('fingerprint') == fingerprint):
        return prompt
    response = None
    error = None
    for attempt in range(3):
        request = dict(facts)
        if error:
            request.update({'invalid_patch' if inputs.get('revision_patch') else 'invalid_program': response, 'contract_error': error})
        try:
            response = _call(ctx, system=system, facts=request, images=images, model=model, work_dir=work, stage='previs-python-plan', patch_program=current if inputs.get('revision_patch') else None)
            if isinstance(response, dict) and response.get('status') in {'blocked_upstream_asset_incompatibility', 'blocked_upstream_asset_binding'}:
                _state_io_write_json_atomic(work / 'upstream_asset_blocker.json', response)
                raise RuntimeError('Native whitebox author identified missing upstream asset/continuity capacity; preserve its blocker and repair upstream, not JSON coordinates')
            if isinstance(response, dict) and response.get('status') == 'blocked' and (response.get('blocking_stage') == 'asset_interaction_preflight'):
                raise ValueError('Authoring is not completed validation: use measured interaction_geometry or executable bpy rest/bounds queries after asset load, then pose and render for actual review. Do not require live project access in this text-writing phase, fine buckle geometry or integral duration*FPS before emitting the source program. Real missing controls must be identified specifically; do not fake already-verified contact.')
            if inputs.get('revision_patch'):
                from tools.blender.validation import merge_program
                from tools.blender.validation import canonical_patch
                response, shape_receipt = canonical_patch(current, response)
                if shape_receipt:
                    _state_io_write_json_atomic(work / 'native_patch_shape_admission.json', shape_receipt)
                proposed = merge_program(current, response)
            else:
                proposed = response
            program = _local_validate_program(proposed, duration=duration, candidates=candidates, entity_ids={e.id for e in inputs['film'].entities}, has_base=base.is_file(), allow_base_revision=allow_base_revision, follow_source=follow_source, entity_assets=entity_assets, continuous_take=continuous_take)
            if reblock and (program['blender_source']['kind'] != 'scene_base' or program['continuity']['mode'] != 'fresh'):
                raise ValueError('Entity version change at a Cut must stage the new assets on scene_base')
            validate_camera_contract(program)
            from tools.authoring.prompts import validate_authored_takes
            if not (coverage_replan or approved_coverage):
                validate_authored_takes(program, shot)
            program['code_model'] = model
            _local_replace_execution_metadata(program, {})
            if current and (not coverage_replan) and (inputs.get('revision_patch') or approved_coverage):
                contract = lambda plan: [(t['id'], t['duration_s']) for t in plan['shots']]
                if contract(program) != contract(current):
                    raise ValueError('review edits cannot change declared camera cuts or durations')
            program.pop('coverage_revision', None)
            if coverage_replan or approved_coverage:
                program['coverage_revision'] = {'reason': 'independent_directing_review', 'source_storyboard_key': storyboard_key}
            break
        except (ValueError, SyntaxError) as exc:
            error = str(exc)
    else:
        raise ValueError('invalid generated Blender program: ' + str(error))
    paused_archive = None
    if recovery:
        _local_apply_photography_targets(program, shot)
        paused_archive = _local_archive_paused_patch_base(work, recovery)
    if changed_assets:
        _local_archive_entity_version_attempt(work, changed_assets)
    _state_io_write_json_atomic(current_path, program)
    if paused_archive:
        (work / 'shot_execution_resume.json').unlink()
    from tools.blender.validation import save_source_index
    save_source_index(work, program)
    if inputs.get('revision_patch'):
        from tools.blender.validation import digest
        receipt = {'patch': response, 'merged_sha256': digest(program)}
        if paused_archive:
            receipt['paused_preview_base'] = {'path': str(paused_archive), 'sha256': recovery, 'saved_previews': resumed_previews}
        _state_io_write_json_atomic(work / f'previs_revision_patch_{time.time_ns()}.json', receipt)
    _state_io_write_json_atomic(source_path, {'fingerprint': fingerprint, 'execution_mode': 'python'})
    (work / 'previs_planning_prompt.txt').write_text(prompt)
    for name in ('scene_candidate.blend', 'scene_candidate_objects.json', 'scene_understanding_candidate.json'):
        (work / name).unlink(missing_ok=True)
    if program.get('scene_read'):
        _state_io_write_json_atomic(work / 'scene_understanding_candidate.json' if base.is_file() else scene_dir / 'scene_understanding.json', program['scene_read'])
    return prompt
import copy
import re
import subprocess
_ASSET_AUDIT_KEYS = {'fingerprint', 'blend_sha256', 'manifest_path', 'previews'}
_SOURCE_AUDIT_KEYS = {'version', 'model', 'references'}
_REVIEW_ASSET_KEYS = {'entity_id', 'root_object', 'collection', 'height_m', 'dimensions_m', 'bounds_m', 'articulated', 'rig_object', 'scale_reason', 'control_scope', 'anchors', 'forward_axis'}
_ASSET_INDEX_KEYS = {'entity_id', 'root_object', 'collection', 'height_m', 'dimensions_m', 'bounds_m', 'articulated', 'rig_object', 'forward_axis'}

def _whitebox_dependencies(value, entities, objects):
    if isinstance(value, list):
        for row in value:
            _whitebox_dependencies(row, entities, objects)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in ('entity', 'entity_id', 'contact_entity', 'receiver_entity', 'target_entity', 'source_entity_id', 'visible_actors'):
                entities.update((x for x in (item if isinstance(item, list) else [item]) if isinstance(x, str)))
            if key in ('object_names', 'root_object', 'parent', 'target', 'camera_object', 'contact_object', 'receiver_object', 'source_object', 'occluding_object'):
                objects.update((x for x in (item if isinstance(item, list) else [item]) if isinstance(x, str)))
            if key not in ('entity_assets', 'source', 'objects'):
                _whitebox_dependencies(item, entities, objects)

def _brief_without_exact_repeats(text, packet, contract):
    if not isinstance(text, str) or not packet.get('takes') or (not text.startswith('SCENE CONTEXT\n')):
        return text
    encoded = lambda value: json.dumps(value, ensure_ascii=False, sort_keys=True)
    duplicates = set()
    for take in packet['takes']:
        if all((key in take for key in ('id', 'time_range_s', 'purpose', 'camera', 'blocking', 'transition_out'))):
            row = {key: take[key] for key in ('purpose', 'camera', 'blocking', 'transition_out')}
            row.update(take_id=take['id'], range_s=take['time_range_s'])
            if take.get('visual_targets'):
                row['visual_targets'] = take['visual_targets']
            duplicates.add(encoded(row))
        for beat in take.get('beats', []):
            row = {key: beat[key] for key in ('id', 'intention', 'emotion', 'audience_information', 'state_in', 'state_out') if beat.get(key)}
            duplicates.add(encoded(row))
    if contract:
        text = text.replace(contract, 'See narrative_context.contract.')
    lines = text.split('\n')
    for index, line in enumerate(lines):
        if not line.startswith('{'):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if index == 1 and row.get('shot_id') == packet.get('shot_id'):
            extra = {k: v for k, v in row.items() if k not in packet or encoded(v) != encoded(packet[k])}
            lines[index] = 'See narrative_context.planned_cinematography.' + ('\n' + json.dumps(extra, ensure_ascii=False) if extra else '')
        elif encoded(row) in duplicates:
            lines[index] = 'See the corresponding exact Take or Beat in narrative_context.planned_cinematography.'
    return '\n'.join(lines)

def _local_camera_samples(program, packet):
    """Keep real boundary and cue neighbors in the author view only."""
    clock = {take['id']: take for take in packet.get('takes', []) if isinstance(take, dict) and 'id' in take}
    measured = program.get('photography_measurements') or []
    motion = program.get('measured_camera_motion') or []
    for row in motion:
        samples = row.get('samples') or []
        if len(samples) <= 3 or not all(('frame' in sample and 'time_s' in sample for sample in samples)):
            continue
        indices = {0, len(samples) - 1}
        take = clock.get(row.get('take'), {})
        for measurement in measured:
            if measurement.get('take') == row.get('take'):
                for value in (measurement.get('frame'), measurement.get('first_mismatch_frame')):
                    if isinstance(value, int):
                        indices.update(_sample_neighbors(samples, 'frame', value))
                        for index, sample in enumerate(samples):
                            if sample['frame'] == value:
                                indices.update(range(max(0, index - 1), min(len(samples), index + 2)))
        for beat in take.get('beats', []):
            for seconds in beat.get('time_range_s', []):
                indices.update(_sample_neighbors(samples, 'time_s', seconds))
        if len(indices) == 2:
            indices.add(len(samples) // 2)
        if row is motion[-1]:
            indices.add(len(samples) - 2)
        if len(indices) < len(samples):
            row['samples'] = [sample for i, sample in enumerate(samples) if i in indices]
            row['sample_scope'] = 'Actual boundary and cue neighbors. Full ordered samples remain in the native plan.'
            row['omitted_sample_frames'] = [sample['frame'] for i, sample in enumerate(samples) if i not in indices]

def _sample_neighbors(samples, key, value):
    previous = max((i for i, sample in enumerate(samples) if sample[key] <= value), default=0)
    following = min((i for i, sample in enumerate(samples) if sample[key] >= value), default=len(samples) - 1)
    return {previous, following}

def whitebox_author_view(facts, *, allow_coverage_replan=False):
    """Select evidence for authors without mutating canonical or runtime data."""
    result = copy.deepcopy(facts)
    program = result.get('current_program') or result.get('program') or {}
    narrative = result.get('narrative_context') or {}
    packet = narrative.get('planned_cinematography') or {}
    assets = result.get('entity_assets') or program.get('entity_assets') or {}
    entities = {x['id'] for x in packet.get('entities', []) if isinstance(x, dict) and 'id' in x}
    objects = set()
    for value in (program.get('characters'), program.get('shots'), program.get('photography_targets'), program.get('photography_bindings'), program.get('photography_measurements'), packet.get('takes'), result.get('entity_reference_bindings')):
        _whitebox_dependencies(value, entities, objects)
    inherited_id = (program.get('blender_source') or {}).get('shot_id') or narrative.get('follow_source_shot_id')
    inherited = (result.get('earlier_state_snapshots') or {}).get(inherited_id, {})
    _whitebox_dependencies(inherited.get('shot_memory', {}).get('entity_bindings', []), entities, objects)
    if inherited:
        entities.update(inherited.get('shot_memory', {}).get('entity_end_positions', {}))
        for row in inherited.get('object_manifest', {}).get('objects', []):
            if isinstance(row, dict) and row.get('entity_id'):
                entities.add(row['entity_id'])
    active = entities & assets.keys()
    if active or objects:
        owned = {}
        for name, asset in assets.items():
            if isinstance(asset, dict):
                for row in [asset, *(asset.get('objects') or [])]:
                    if not isinstance(row, dict):
                        continue
                    for key in ('name', 'root_object', 'rig_object'):
                        if row.get(key):
                            owned.setdefault(row[key], set()).add(name)
        active |= {owner for obj in objects for owner in owned.get(obj, ())}
        checked = set()
        while active - checked:
            name = (active - checked).pop()
            checked.add(name)
            asset = assets[name]
            if isinstance(asset, dict):
                for row in asset.get('objects') or []:
                    _whitebox_dependencies(row, entities, objects)
            active |= entities & assets.keys() | {owner for obj in objects for owner in owned.get(obj, ())}
    if 0 < len(active) < len(assets):
        listed = {name: asset if name in active or not isinstance(asset, dict) else {**{key: value for key, value in asset.items() if key in _ASSET_INDEX_KEYS}, 'availability': 'Existing library available. Full measurements remain in the retained asset manifest.'} for name, asset in assets.items()}
        for key in ('program', 'current_program', 'invalid_program'):
            row = result.get(key)
            if isinstance(row, dict) and row.get('entity_assets') == assets:
                row['entity_assets'] = listed
        assets = listed
    if assets:
        result['entity_assets'] = assets
    manifest = result.get('base_scene_manifest')
    if isinstance(manifest, dict) and isinstance(manifest.get('objects'), list):
        _whitebox_dependencies(program.get('scene_read'), entities, objects)
        _whitebox_dependencies(result.get('base_scene_understanding'), entities, objects)
        catalog = {row['name']: row for row in manifest['objects'] if isinstance(row, dict) and 'name' in row}
        selected = objects & catalog.keys()
        while selected:
            parents = {catalog[name].get('parent') for name in selected} & catalog.keys()
            if parents <= selected:
                break
            selected.update(parents)
        if selected:
            manifest['object_count'] = manifest.get('object_count', len(manifest['objects']))
            manifest['objects'] = [row for row in manifest['objects'] if isinstance(row, dict) and row.get('name') in selected]
            manifest['inventory_note'] = 'Exact bound objects, declared landmark neighbors and their parents. The full scene is available in Blender; this subset does not identify occluders.'
    if 'patch_base_sha256' in result and (not allow_coverage_replan):
        _local_camera_samples(program, packet)
    if packet.get('takes') and 'final_video_prompt' in result:
        result['final_video_prompt'] = _brief_without_exact_repeats(result['final_video_prompt'], packet, narrative.get('contract'))
    leading = ('entity_assets', 'scene_id', 'scene_setting', 'base_scene_manifest', 'base_scene_understanding', 'narrative_context')
    sources = ('code_sources', 'active_python')
    dynamic = {'active_python_sha256', 'patch_base_sha256', 'base_sha256', 'active_python_state', 'program', 'current_program', 'invalid_program', 'contract_error', 'invalid_patch', 'feedback', 'review_feedback', 'last_response', 'history', 'remaining_turns', 'photography_validation', 'preview_measurements', 'preview_frames_in_image_order', 'image_order', 'current_source_pixel_evidence', 'author_pixel_board_mapping'}
    reserved = set(leading) | set(sources) | dynamic
    return {key: result[key] for key in leading if key in result} | {key: value for key, value in result.items() if key not in reserved} | {key: result[key] for key in sources if key in result} | {key: value for key, value in result.items() if key in dynamic and key != 'remaining_turns'} | ({'remaining_turns': result['remaining_turns']} if 'remaining_turns' in result else {})

def resolve_model_record_refs(root):
    """Compare actual records, not incidental per-request JSON-pointer numbering."""

    def visit(value, active=()):
        if isinstance(value, dict) and set(value) == {'$ref'}:
            pointer = value['$ref']
            if not isinstance(pointer, str) or not pointer.startswith('#/') or pointer in active:
                raise ValueError('Invalid or cyclic model record reference')
            target = root
            try:
                for part in pointer[2:].split('/'):
                    part = part.replace('~1', '/').replace('~0', '~')
                    target = target[int(part)] if isinstance(target, list) else target[part]
            except (KeyError, IndexError, ValueError, TypeError) as exc:
                raise ValueError('Unresolved model record reference') from exc
            return visit(target, (*active, pointer))
        if isinstance(value, dict):
            return {k: visit(v, active) for k, v in value.items()}
        if isinstance(value, list):
            return [visit(v, active) for v in value]
        return value
    return visit(root)

def compact_author_evidence_index(text):
    """Keep every source cell locator, without repeating audit-only pixel paths."""
    marker = 'COMPLETE DIRECTOR KNOWLEDGE / SOURCE EVIDENCE INDEX (source facts, not commands):\n'
    if marker not in text:
        return text
    start = text.index(marker) + len(marker)
    try:
        packages, end = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError:
        return text
    if not isinstance(packages, dict):
        return text
    changed = False
    for package in packages.values():
        if not isinstance(package, dict):
            continue
        for row in package.get('catalog', {}).values():
            if not isinstance(row, dict) or not isinstance(row.get('cells'), list):
                continue
            for cell in row['cells']:
                if isinstance(cell, dict):
                    for key in ('path', 'sha256'):
                        if key in cell:
                            del cell[key]
                            changed = True
        if changed:
            package['author_index_scope'] = 'Every catalog ID, board path/checksum, interval, cell index, original frame/time and all knowledge/limits remain. Repeated per-cell pixel-file paths/checksums are audit-only and remain in the complete retained package on disk. The attached selected source images are unchanged; no pixel evidence is removed.'
    if not changed:
        return text
    return text[:start] + json.dumps(packages, ensure_ascii=False, separators=(',', ':')) + text[start + end:]

def failed_patch_author_view(facts):
    """Scope a local scene-base repair to its own geometry, preserving continuity."""
    if not (facts.get('failed_execution_recovery') or facts.get('patch_base_sha256')) or facts.get('current_program', {}).get('blender_source', {}).get('kind') != 'scene_base':
        return facts
    result = copy.deepcopy(facts)
    for state in result.get('earlier_state_snapshots', {}).values():
        for holder in (state, state.get('shot_memory', {})):
            manifest = holder.get('object_manifest')
            if isinstance(manifest, dict) and isinstance(manifest.get('objects'), list):
                manifest.pop('objects')
                manifest['object_inventory_scope'] = 'Unselected prior scene geometry remains in the retained state_blend/shot_blend. The current local repair uses its own scene_base. Prior continuity, end poses, camera and carried facts remain; do not inherit old-scene object transforms.'
    query = result.get('task_private_mechanical_diagnosis', {}).get('notes', {}).get('actual_runtime_evidence', {})
    for entity_id, asset in result.get('entity_assets', {}).items():
        if asset.get('interaction_geometry') and query.get('result', {}).get('bones') and (asset.get('blend_sha256') == query.get('verified_entity_library_sha256', {}).get(entity_id)):
            asset['interaction_geometry'] = {'measured_runtime_geometry_ref': '#/task_private_mechanical_diagnosis/notes/actual_runtime_evidence/result', 'full_rest_library_proof': asset.get('interaction_geometry_proof'), 'scope': 'The same hash-verified library was actually queried. Full evaluated contact surfaces, bone rest endpoints/lengths and current pose matrices are supplied in the runtime record. The duplicate static library vertex inventory remains in its original proof file. Read actual matrix_local/weights/vertices in executable code whenever needed; no contact is certified.'}
    for key in ('current_program', 'invalid_program'):
        original = facts.get(key)
        if isinstance(original, dict) and original.get('entity_assets') == facts.get('entity_assets'):
            result[key]['entity_assets'] = result.get('entity_assets')
    surfaces = query.get('result', {}).get('evaluated_surfaces', {})
    for name, original in list(surfaces.items()):
        if name.endswith(('_FrontTire', '_RearTire', '_Tank')):
            surface = {k: v for k, v in original.items() if k not in ('vertices_world', 'polygons')}
            surface['tessellation_scope'] = 'Full tessellation remains in the hash-bound native query record. Exact evaluated matrix, bounds and center are supplied here; code may query actual vertices at runtime. All seat/grip/hand/foot contact surfaces remain complete.'
            surfaces[name] = surface
    return result

def phase_skill_text(text: str | None, *, phase: str) -> str | None:
    """Consume the exact mounted instructions; workflow skills select their scope."""
    return text


def _without_hashes(value):
    if isinstance(value, list):
        return [_without_hashes(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {key: copy.deepcopy(item) if key == 'director_camera_brief' else _without_hashes(item) for key, item in value.items() if key in {'patch_base_sha256', 'base_sha256'} or (not key.endswith('_sha256') and key != 'sha256')}

def _asset_view(asset, *, review=False):
    if not isinstance(asset, dict):
        return asset
    if review:
        return {key: copy.deepcopy(value) for key, value in asset.items() if key in _REVIEW_ASSET_KEYS}
    result = _without_hashes({key: value for key, value in asset.items() if key not in _ASSET_AUDIT_KEYS})
    source = result.get('source')
    if isinstance(source, dict):
        result['source'] = {key: value for key, value in source.items() if key not in _SOURCE_AUDIT_KEYS}
    return result

def compact_model_facts(facts: dict, *, phase='plan') -> dict:
    """Deduplicate equal asset libraries and omit audit-only data from model input.

    Names, transforms, hierarchy, constraints, bones, anchors, dimensions,
    source-control scope, story, feedback and complete executable code remain.
    No numerical rounding, reference-image removal or on-disk mutation occurs.
    """
    result = copy.deepcopy(facts)
    assets = facts.get('entity_assets')
    if isinstance(assets, dict):
        for key in ('program', 'current_program', 'invalid_program'):
            program = result.get(key)
            original = facts.get(key)
            if isinstance(program, dict) and isinstance(original, dict) and (original.get('entity_assets') == assets):
                program.pop('entity_assets', None)
                program['entity_assets_ref'] = '$.entity_assets'
        result['entity_assets'] = {key: _asset_view(value) for key, value in assets.items()}
    for key in ('program', 'current_program', 'invalid_program', 'whitebox_plan_claims_to_verify'):
        program = result.get(key)
        if isinstance(program, dict) and isinstance(program.get('entity_assets'), dict):
            program['entity_assets'] = {name: _asset_view(asset, review=phase == 'review') for name, asset in program['entity_assets'].items()}
    return _without_hashes(result)

def shared_record_view(value):
    """Intern exactly equal records; preserve every distinct transform and field."""
    first = {}

    def visit(item, pointer):
        if not isinstance(item, (dict, list)):
            return item
        raw = json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        if len(raw) >= 200:
            key = hashlib.sha256(raw.encode()).hexdigest()
            if key in first and len(raw) > len(first[key]) + 20:
                return {'$ref': first[key]}
            first[key] = pointer
        if isinstance(item, list):
            return [visit(v, pointer + '/' + str(i)) for i, v in enumerate(item)]
        return {k: visit(v, pointer + '/' + str(k).replace('~', '~0').replace('/', '~1')) for k, v in item.items()}
    return visit(value, '#')

def numeric_record_view(value):
    """Share repeated numeric matrices with short pointers, without rounding."""
    if '_numeric_records' in value:
        return value
    counts = {}
    originals = {}

    def numeric(v):
        return isinstance(v, list) and bool(v) and all((isinstance(x, (int, float)) and (not isinstance(x, bool)) or numeric(x) for x in v))

    def collect(v):
        if numeric(v):
            key = json.dumps(v, separators=(',', ':'))
            if len(key) >= 64:
                counts[key] = counts.get(key, 0) + 1
                originals[key] = v
            return
        if isinstance(v, dict):
            for child in v.values():
                collect(child)
        elif isinstance(v, list):
            for child in v:
                collect(child)
    collect(value)
    chosen = {}
    for key, count in counts.items():
        index = str(len(chosen))
        ref = {'$ref': '#/_numeric_records/' + index}
        if count > 1 and count * len(key) > count * len(json.dumps(ref, separators=(',', ':'))) + len(key) + len(index) + 4:
            chosen[key] = (index, ref)

    def encode(v):
        if numeric(v):
            key = json.dumps(v, separators=(',', ':'))
            return chosen[key][1] if key in chosen else v
        if isinstance(v, dict):
            return {k: encode(child) for k, child in v.items()}
        if isinstance(v, list):
            return [encode(child) for child in v]
        return v
    result = encode(value)
    if chosen:
        result['_numeric_records'] = {index: originals[key] for key, (index, ref) in chosen.items()}
    return result

def model_json(facts: dict, *, phase='plan') -> str:
    result = compact_model_facts(facts, phase=phase)
    if phase == 'plan' and result.get('earlier_state_snapshots'):
        result = numeric_record_view(shared_record_view(result))
        result['context_record_encoding'] = 'Internal $ref values are JSON pointers within this same document, pointing to a stored full record or a numeric matrix in _numeric_records. Resolve them recursively to the complete original record. No transforms, orientations, hierarchy, anchors, camera values, local poses, source controls or reference images have been removed or rounded. Full independent original records remain on disk.'
    return json.dumps(result, ensure_ascii=False, separators=(',', ':'))

def review_contract_key(*, shot, scene, system, reasoning, media, director_contract=None):
    payload = {'version': 1, 'shot': shot, 'scene': scene, 'system': system, 'reasoning': reasoning, 'media': media, 'director_contract': director_contract}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()

def measure_handoff(candidate, work):
    from tools.blender_render import BLENDER_BIN
    project = Path(candidate['shot_blend'])
    plan_path = project.parent / 'previs_plan.json'
    if not BLENDER_BIN.is_file() or not project.is_file() or (not plan_path.is_file()):
        raise RuntimeError('Continuous source handoff requires the actual animated predecessor project')
    folder = Path(work) / 'predecessor_motion'
    folder.mkdir(exist_ok=True)
    signature = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (project, plan_path)}
    output = folder / 'measured.json'
    if output.is_file():
        saved = json.loads(output.read_text())
        if saved.get('source_bindings') == signature:
            return saved
    plan = json.loads(plan_path.read_text())
    objects = {a['id']: a['root_object'] for a in plan['characters']}
    objects['camera'] = plan['shots'][-1]['camera_object']
    script = folder / 'observe.py'
    script.write_text("import bpy,json,math\nfrom pathlib import Path\nS=bpy.context.scene\nobjects=OBJECTS\ndef capture(frame):\n S.frame_set(frame);bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get()\n return {role:S.objects[name].evaluated_get(dg).matrix_world.copy() for role,name in objects.items()}\nbefore=capture(S.frame_end-1);end=capture(S.frame_end);fps=S.render.fps/S.render.fps_base\nmotion={}\nfor role,matrix in end.items():\n delta=matrix.to_quaternion()@before[role].to_quaternion().conjugated()\n if delta.w<0:delta.negate()\n angular=delta.axis*(delta.angle*fps) if delta.angle>1e-7 else delta.axis*0\n motion[role]=dict(object=objects[role],position_world_m=list(matrix.translation),quaternion_world=list(matrix.to_quaternion()),linear_velocity_m_s=list((matrix.translation-before[role].translation)*fps),angular_velocity_world_rad_s=list(angular))\nPath(OUTPUT).write_text(json.dumps(dict(source_bindings=BINDINGS,frame=S.frame_end,fps=fps,objects=motion,source_saved=False,contract='The frozen end_state.blend intentionally has no animation. Zero finite differences there do NOT mean stopped flight. Inherit these measured terminal world velocities from the actual animated predecessor; maintain the exact frozen opening transforms and local gripping poses, then continue motion smoothly. These measurements do not certify rendered visibility or final-video seams.'),indent=2))\n".replace('OBJECTS', repr(objects)).replace('OUTPUT', repr(str(output))).replace('BINDINGS', repr(signature)))
    with (folder / 'observe.log').open('w') as log:
        subprocess.run([str(BLENDER_BIN), '-b', '--factory-startup', str(project), '--python-exit-code', '1', '--python', str(script)], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    return json.loads(output.read_text())
