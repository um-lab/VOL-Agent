"""Interaction tool implementation."""
from __future__ import annotations
import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path

def _phase(*, program, phase, initial, checkpoint, work, ctx, model, port, context, counts, feedback, skill_text=None, reference_images=(), reference_labels=(), execution_resume=None):
    from tools.blender.validation import _record_previs_usage as _cap_tool_previs__record_previs_usage
    import token_tracker as _cap_tool_previs_ct
    from tools.blender.planning import _call as _local_call
    from tools.blender.execution import _authored_preview_frames as _local_authored_preview_frames
    from tools.blender.execution import _checkpoint_digest as _local_checkpoint_digest
    from tools.blender.execution import _preview_crop_tones as _local_preview_crop_tones
    from tools.blender.execution import _preview_evidence_indices as _local_preview_evidence_indices
    from tools.blender.execution import _preview_tone as _local_preview_tone
    from tools.blender.execution import _query_result_view as _local_query_result_view
    from tools.blender.execution import _read as _local_read
    from tools.blender.execution import EXECUTION_METADATA as _local_EXECUTION_METADATA
    from tools.blender.execution import InteractionBudgetExhausted as _local_InteractionBudgetExhausted
    from tools.blender.execution import PHOTOGRAPHY_BINDING_CONTRACT as _local_PHOTOGRAPHY_BINDING_CONTRACT
    from tools.blender.execution import ROOT as _local_ROOT
    from tools.blender.execution import ShotExecutionError as _local_ShotExecutionError
    from tools.blender.execution import _INTERACTION_BUDGET_MESSAGE as _local_INTERACTION_BUDGET_MESSAGE
    from tools.blender.execution import _QUERY_INVENTORY_HINT as _local_QUERY_INVENTORY_HINT
    from tools.blender.execution import _replace_execution_metadata as _local_replace_execution_metadata
    from tools.blender.execution import validate_code as _local_validate_code
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import _ready as _host_ready
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    from tools.blender.planning import phase_skill_text
    from tools.blender.validation import digest
    from tools.blender.validation import merge_program
    source_patches = phase == 'shot' and context.get('search_replace_updates') and (execution_resume is None or any((row['request'].get('replay_base_sha256') for row in execution_resume[0])))
    interact_prompt = 'entity_previs_interact.txt' if phase == 'entity' else 'previs_python_interact.txt'
    system = _host_compose_system((_local_ROOT / 'skills/prompts/tools' / interact_prompt).read_text(), phase_skill_text(skill_text, phase=phase))
    if source_patches:
        system += '\n\nFINAL RESPONSE CONTRACT: Return one JSON action: query, patch, preview, or finish. This supersedes any execute action instructions above. Query Python only inspects data. To edit, return {"action":"patch","base_sha256":"copy base_sha256 from the request","code_edits":[{"field":"shot_python","search":"unique exact text from active_python","replace":"local replacement text"}]}. Each search is evaluated against the same original source. Preserve its whitespace, use disjoint matches, and return only the changed text. The host replays the merged full script from the original phase baseline. Do not return standalone execute snippets or a complete script.'
    else:
        system += "\n\nFINAL RESPONSE CONTRACT: Return exactly ONE JSON object with an 'action' key equal to query, execute, preview, or finish. For execute/query include a 'python' string. Never return a previs program, scene_read, shots, scene_python, or shot_python at this stage. If initial execution failed, an execute action must contain the complete corrected Python block."
    preview_turns = context.get('camera_preview_turns', 0) if phase == 'shot' else 0
    authored_preview_frames = []
    photography_validation = {}
    if phase == 'shot':
        _local_replace_execution_metadata(program, {})
        system += _local_PHOTOGRAPHY_BINDING_CONTRACT
    if preview_turns:
        authored_preview_frames.extend(_local_authored_preview_frames(program, counts))
        system += '\nUse actual preview images and photography measurements to revise this checkpoint. A finish action requires visible preview evidence and no unresolved host photography blockers. Preview or query another frame when a needed cue remains unclear.'
    journal = work / (phase + '_interaction.json')
    resume_patches = []
    if phase == 'shot' and (not source_patches) and (not preview_turns) and initial.strip() and journal.is_file():
        previous = _local_read(journal)
        executions = [x for x in previous if x.get('request', {}).get('op') == 'execute']
        if executions and executions[0]['request'].get('python') == initial and (previous[-1].get('request', {}).get('op') == 'execute') and previous[-1].get('response', {}).get('error'):
            resume_patches = [x['request']['python'] for x in executions[1:] if not x.get('response', {}).get('error') or x is previous[-1]]
            shutil.copy2(journal, work / (phase + '_interaction_before_resume.json'))
    history = list(execution_resume[0]) if execution_resume is not None else []
    preview_paths = []
    preview_frames = []
    preview_observations = []
    replay_input = work / 'photography_input.blend'
    replay_base_sha256 = None

    def run(op, *, full_replay=False, source_patch=None, **kwargs):
        from tools.blender.execution import _checkpoint_digest as _local_checkpoint_digest
        from tools.blender.execution import invoke as _local_invoke
        from tools.blender.execution import _execution_metadata as _local_execution_metadata
        from tools.blender.execution import _replace_execution_metadata as _local_replace_execution_metadata
        from tools.registry import _ready as _host_ready
        from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
        from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
        request = {'op': op, 'checkpoint': str(checkpoint), 'context': context, **kwargs}
        if phase == 'shot' and op == 'execute':
            request.update(plan=program, frame_counts=counts)
        if 'plan' in request:
            request['plan'] = dict(request['plan'])
        before, started = (_cap_tool_previs_ct.get_summary(), time.monotonic())
        if full_replay:
            with tempfile.NamedTemporaryFile(prefix='.whitebox-replay-', suffix='.blend', dir=work, delete=False) as staged_file:
                candidate = Path(staged_file.name)
            try:
                shutil.copyfile(replay_input, candidate)
                if _local_checkpoint_digest(candidate) != replay_base_sha256:
                    raise ValueError('Whitebox replay baseline changed')
                result = _local_invoke({**request, 'checkpoint': str(candidate)}, port=port)
                request.update(replay_base_sha256=replay_base_sha256, execution_checkpoint=str(candidate))
                if not result.get('error'):
                    candidate.replace(checkpoint)
            finally:
                candidate.unlink(missing_ok=True)
                candidate.with_suffix('.blend1').unlink(missing_ok=True)
        else:
            result = _local_invoke(request, port=port)
        _cap_tool_previs__record_previs_usage(work, stage='blender-python-' + op, model='local-blender', started=started, before=before, status='failed' if result.get('error') else 'returned')
        if phase == 'shot' and op == 'execute' and (not result.get('error')):
            _local_replace_execution_metadata(program, _local_execution_metadata(result.get('result')))
            if preview_turns and _host_ready(checkpoint):
                result['checkpoint_sha256'] = _local_checkpoint_digest(checkpoint)
        if preview_turns and op == 'preview' and (not result.get('error')) and _host_ready(Path(request['path'])):
            result['preview_sha256'] = _local_checkpoint_digest(Path(request['path']))
        if source_patch is not None:
            request['source_patch'] = source_patch
        history.append({'request': request, 'response': result})
        _state_io_write_json_atomic(work / (phase + '_interaction.json'), history)
        if full_replay and (not result.get('error')):
            _state_io_write_text_atomic(work / 'whitebox.py', request['python'])
        return result
    observed = run('inspect')
    if observed.get('error'):
        raise RuntimeError(observed['error'])
    photography_input = None
    if phase == 'shot' and execution_resume is None and (source_patches or program.get('photography_targets')):
        photography_input = replay_input
        shutil.copy2(checkpoint, photography_input)
    if source_patches:
        replay_base_sha256 = _local_checkpoint_digest(replay_input)
        original_source = work / 'whitebox_initial.py'
        if execution_resume is None and (not original_source.exists()):
            _state_io_write_text_atomic(original_source, initial)
    if execution_resume is not None:
        result = observed
        replay = list(execution_resume[1])
        _local_replace_execution_metadata(program, execution_resume[2])
    else:
        result = run('execute', python=initial, full_replay=source_patches) if initial.strip() else observed
        replay = [initial] if not result.get('error') else []
    if phase == 'scene' and (not result.get('error')):
        return ('\n\n'.join(replay), history)

    def sample_previews():
        from tools.blender.execution import _preview_tone as _local_preview_tone
        from tools.registry import _ready as _host_ready
        from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
        nonlocal result
        preview_paths.clear()
        preview_frames.clear()
        preview_observations.clear()
        if phase == 'entity':
            result = run('normalize_entity', asset=program['asset'])
            if result.get('error'):
                return
            for view in ('front', 'three_quarter'):
                path = work / f'entity_preview_{view}.png'
                result = run('preview_entity', asset=program['asset'], path=str(path), view=view)
                if result.get('error'):
                    return
                if _host_ready(path):
                    preview_paths.append(path)
                    preview_frames.append(view)
                    preview_observations.append({'view': view, 'projection': result.get('projection'), 'tone': _local_preview_tone(path)})
            return
        if phase != 'shot':
            return
        start = 1
        frames = []
        for count in counts:
            end = start + count - 1
            frames.extend((start, start + (count - 1) // 2, end))
            start = end + 1
        for frame in sorted(set(frames + authored_preview_frames)):
            path = work / f'agent_preview_frame_{frame:04d}.png'
            path.unlink(missing_ok=True)
            response = run('preview', plan=program, frame_counts=counts, frame=frame, path=str(path))
            if response.get('error'):
                result = response
                return
            if _host_ready(path):
                preview_paths.append(path)
                preview_frames.append(frame)
                preview_observations.append({'frame': frame, 'projection': response.get('projection'), 'tone': _local_preview_tone(path)})
        _state_io_write_json_atomic(work / 'agent_preview_measurements.json', preview_observations)
    if phase == 'shot':

        def execute_with_repair(code, response, *, complete_program=False):
            from tools.blender.planning import _call as _local_call
            from tools.blender.execution import PHOTOGRAPHY_BINDING_CONTRACT as _local_PHOTOGRAPHY_BINDING_CONTRACT
            from tools.blender.execution import validate_code as _local_validate_code
            from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
            from tools.blender.validation import PATCH_CONTRACT
            from tools.blender.validation import patch_facts
            invalid_patch = None
            for attempt in range(3):
                if not response.get('error'):
                    break
                base = {'shot_python': code}
                facts = {**patch_facts(base), 'program_metadata': {k: v for k, v in program.items() if k not in ('scene_python', 'shot_python', 'shot_modules')}, 'error': response['error'], 'context': context, 'feedback': feedback}
                if invalid_patch is not None:
                    facts['invalid_patch'] = invalid_patch
                repair = _local_call(ctx, system='Repair the failing source using only local SEARCH/REPLACE edits. No queries or metadata updates. ' + ('The failed initial execution was rolled back. The host reruns the complete MERGED source, including unchanged actor staging and cameras. Only patch the responsible function/region.' if complete_program else 'Earlier successful blocks are already committed; retrieve objects by stable names.') + PATCH_CONTRACT + _local_PHOTOGRAPHY_BINDING_CONTRACT, facts=facts, images=[], model=model, work_dir=work, stage='previs-code-repair')
                try:
                    merged = merge_program(base, repair, search_replace_only=source_patches)
                    if repair.get('metadata_updates') or any((e.get('field') != 'shot_python' for e in repair.get('code_edits', []))):
                        raise ValueError('execution repair may patch only the failing source')
                    corrected = _local_validate_code(merged['shot_python'])
                except (SyntaxError, ValueError) as exc:
                    invalid_patch = repair
                    response = {'error': f'{type(exc).__name__}: {exc}'}
                    continue
                invalid_patch = None
                code = corrected
                _state_io_write_json_atomic(work / f'previs_code_patch_{time.time_ns()}.json', repair)
                response = run('execute', python=code, full_replay=source_patches, source_patch=repair)
            return (code, response)
        if execution_resume is None:
            initial, result = execute_with_repair(initial, result, complete_program=True)
            if result.get('error'):
                raise _local_ShotExecutionError(result['error'], initial)
            replay = [initial] if initial.strip() else []
        for pending in resume_patches:
            result = run('execute', python=pending)
            pending, result = execute_with_repair(pending, result)
            if result.get('error'):
                raise _local_ShotExecutionError(result['error'], '\n\n'.join(replay + [pending]))
            replay.append(pending)
        result = run('validate', plan=program, frame_counts=counts)
        if result.get('error'):
            raise RuntimeError(result['error'])
        photography_validation = result
        if result.get('photography_issues') and (not preview_turns):
            from tools.blender.validation import PATCH_CONTRACT
            from tools.blender.validation import merge_program
            from tools.blender.validation import patch_facts
            candidate_path = work / 'photography_candidate.blend'
            shutil.copy2(checkpoint, candidate_path)
            candidate_source = '\n\n'.join(replay)
            candidate_metadata = {key: program[key] for key in _local_EXECUTION_METADATA if key in program}
            candidate_issue_count = len(result['photography_issues'])
            patch_error = None
            executed_repairs = 0
            for _ in range(3):
                source = {'shot_python': '\n\n'.join(replay)}
                try:
                    patch = _local_call(ctx, system=_host_compose_system('Repair the measured photography mismatch with a local source edit. The host replays the whole source against the original scene and actors. Keep the Take IDs and declared timing. Use the mounted skill to resolve the reported checks and preserve unaffected content. ' + PATCH_CONTRACT + _local_PHOTOGRAPHY_BINDING_CONTRACT, skill_text), facts={**patch_facts(source), 'context': context, 'photography_targets': program['photography_targets'], 'photography_bindings': program.get('photography_bindings'), 'measurements': result.get('photography_measurements', []), 'issues': result.get('photography_issues') or [result['error']], 'previous_patch_error': patch_error}, images=[], model=model, work_dir=work, stage='previs-photography-repair')
                    if patch.get('metadata_updates') or any((edit.get('field') != 'shot_python' for edit in patch.get('code_edits', []))):
                        raise ValueError('Photography repair may patch only shot_python')
                    corrected = _local_validate_code(merge_program(source, patch, search_replace_only=source_patches)['shot_python'])
                except (ValueError, TypeError, KeyError, SyntaxError) as exc:
                    patch_error = str(exc)
                    continue
                if corrected == source['shot_python']:
                    patch_error = 'No source changes were made'
                    continue
                patch_error = None
                executed_repairs += 1
                if not source_patches:
                    shutil.copy2(photography_input, checkpoint)
                replay = [corrected]
                _state_io_write_json_atomic(work / f'previs_code_patch_{time.time_ns()}.json', patch)
                result = run('execute', python=corrected, full_replay=source_patches, source_patch=patch)
                if not result.get('error'):
                    result = run('validate', plan=program, frame_counts=counts)
                    if not result.get('error') and (not result.get('photography_issues')):
                        return (corrected, history)
                    if not result.get('error') and len(result['photography_issues']) <= candidate_issue_count:
                        candidate_issue_count = len(result['photography_issues'])
                        candidate_source = corrected
                        candidate_metadata = {key: program[key] for key in _local_EXECUTION_METADATA if key in program}
                        shutil.copy2(checkpoint, candidate_path)
                if executed_repairs == 2:
                    break
            shutil.copy2(candidate_path, checkpoint)
            if source_patches:
                _state_io_write_text_atomic(work / 'whitebox.py', candidate_source)
            _local_replace_execution_metadata(program, candidate_metadata)
            return (candidate_source, history)
        if not preview_turns:
            return ('\n\n'.join(replay), history)
    if not result.get('error'):
        sample_previews()
    max_turns = preview_turns if phase == 'shot' else 6
    for turn in range(max_turns):
        compact_history = []
        recent_history = history[-8:]
        history_start = len(history) - len(recent_history)
        earlier_query_count = sum((item['request']['op'] == 'query' for item in recent_history[:-1]))
        earlier_query_limit = 4000 // max(1, earlier_query_count)
        for index, item in enumerate(recent_history, start=history_start):
            request, response_item = (item['request'], item['response'])
            entry = {'op': request['op'], 'frame': request.get('frame'), 'error': response_item.get('error')}
            if request['op'] == 'query' and 'result' in response_item:
                if index == len(history) - 1:
                    entry['result_in'] = 'last_response.result'
                else:
                    entry['result'] = _local_query_result_view(response_item['result'], journal, index, earlier_query_limit)
            compact_history.append(entry)
        recent_op = history[-1]['request']['op'] if history else None
        last_response = result if recent_op in ('inspect', 'execute', 'query') or result.get('error') else {'preview': result.get('preview'), 'frame': result.get('frame')}
        if recent_op == 'query' and 'result' in last_response:
            last_response = {**last_response, 'result': _local_query_result_view(last_response['result'], journal, len(history) - 1, 16000)}
        if isinstance(last_response.get('observation'), dict):
            observation = last_response['observation']
            objects = observation.get('objects', [])
            observation_view = {key: value for key, value in observation.items() if key not in ('objects', 'object_names')}
            observation_view['object_count'] = len(objects)
            if recent_op == 'query':
                observation_view['detail_hint'] = _local_QUERY_INVENTORY_HINT
            else:
                observation_view['object_names'] = [obj.get('name') for obj in objects if isinstance(obj, dict)][:500]
                observation_view['detail_hint'] = 'query named bpy objects for coordinates, children, materials, or animation'
            last_response = {**last_response, 'observation': observation_view}
        active_source = '\n\n'.join(replay) or initial
        failed_source = history[-1]['request'].get('python') if result.get('error') and history else None
        evidence_indices = _local_preview_evidence_indices(preview_frames, counts, authored_frames=authored_preview_frames) if phase == 'shot' else list(range(len(preview_frames)))
        evidence_frames = [preview_frames[i] for i in evidence_indices]
        preview_measurements = [dict(preview_observations[i]) for i in evidence_indices]
        facts = {'active_python': active_source if source_patches else failed_source or active_source, 'phase': phase, 'program': {key: value for key, value in program.items() if key not in ('scene_python', 'shot_python')}, 'active_python_state': 'failed_attempt' if failed_source and (not source_patches) else 'committed_checkpoint', 'active_python_sha256': hashlib.sha256(active_source.encode()).hexdigest(), 'context': context, 'last_response': last_response, 'history': compact_history, 'review_feedback': feedback, 'remaining_turns': max_turns - turn, 'image_order': list(reference_labels) + [f'ACTUAL Blender preview frame {frame}' for frame in evidence_frames], 'preview_frames_in_image_order': evidence_frames, 'preview_measurements': preview_measurements, 'instruction': 'Inspect actual state and all preview frames, repair code/errors, then finish only when the scene, actors, lighting, cuts and timing are visibly correct. Set result for queries.'}
        if source_patches:
            facts['base_sha256'] = digest({'shot_python': active_source})
        if preview_turns:
            facts['photography_validation'] = {key: photography_validation[key] for key in ('error', 'photography_issues', 'photography_measurements') if key in photography_validation}
            measurements = photography_validation.get('photography_measurements') or []
            for i, observation in zip(evidence_indices, preview_measurements):
                if (crops := _local_preview_crop_tones(preview_paths[i], observation, measurements)):
                    observation['projected_crop_tone'] = {'regions': crops, 'scope': 'Pixel statistics cover the whole projected rectangle, including any background and occluders.'}
        try:
            response = _local_call(ctx, system=system, facts=facts, images=[str(p) for p in reference_images] + [str(preview_paths[i]) for i in evidence_indices], model=model, work_dir=work, stage='previs-python-interact')
        except json.JSONDecodeError as exc:
            result = {'error': 'Invalid interaction JSON; return exactly one JSON object: ' + str(exc)}
            history.append({'request': {'op': 'invalid_response'}, 'response': result})
            _state_io_write_json_atomic(work / (phase + '_interaction.json'), history)
            continue
        action = response.get('action')
        if action == 'finish':
            if result.get('error') and (not preview_turns):
                raise RuntimeError('model finished with unresolved MCP error: ' + result['error'])
            if phase in ('shot', 'entity') and (not preview_paths):
                raise ValueError(f'{phase} must be previewed before finish')
            if phase == 'entity':
                result = run('validate_entity', asset=program['asset'])
                if result.get('error'):
                    continue
            if phase == 'shot':
                result = run('validate', plan=program, frame_counts=counts)
                photography_validation = result
                if result.get('error') or result.get('photography_issues'):
                    continue
            return ('\n\n'.join(replay), history)
        source_patch = None
        if source_patches and action in ('patch', 'execute'):
            patch = {key: value for key, value in response.items() if key != 'action'}
            try:
                if action != 'patch' or set(patch) != {'base_sha256', 'code_edits'}:
                    raise ValueError('Return action patch with base_sha256 and code_edits only')
                base = {'shot_python': active_source}
                code = _local_validate_code(merge_program(base, patch, search_replace_only=True)['shot_python'])
                if code == active_source:
                    raise ValueError('No source changes were made')
            except (SyntaxError, ValueError) as exc:
                result = {'error': f'Invalid source patch: {exc}'}
                history.append({'request': {'op': 'invalid_patch', 'proposal': response}, 'response': result})
                _state_io_write_json_atomic(journal, history)
                continue
            _state_io_write_json_atomic(work / f'previs_code_patch_{time.time_ns()}.json', patch)
            source_patch, action = (patch, 'execute')
        if action in ('execute', 'query'):
            try:
                if source_patch is None:
                    code = _local_validate_code(response.get('python'))
            except (SyntaxError, ValueError) as exc:
                result = {'error': f'Invalid {action} Python: {exc}'}
                history.append({'request': {'op': 'invalid_code', 'action': action}, 'response': result})
                _state_io_write_json_atomic(journal, history)
                continue
            result = run(action, python=code, full_replay=source_patch is not None, source_patch=source_patch)
            if phase == 'shot' and action == 'execute' and result.get('error'):
                code, result = execute_with_repair(code, result, complete_program=source_patches)
            if action == 'execute' and (not result.get('error')):
                if source_patches:
                    replay = [code]
                else:
                    replay.append(code)
                if phase == 'scene':
                    return ('\n\n'.join(replay), history)
                photography_validation = {}
                sample_previews()
                if preview_turns and (not result.get('error')):
                    photography_validation = run('validate', plan=program, frame_counts=counts)
                    if photography_validation.get('error'):
                        result = photography_validation
        elif action == 'preview' and phase == 'shot':
            path = work / f'agent_preview_{phase}_{turn}.png'
            result = run('preview', plan=program, frame_counts=counts, frame=response.get('frame', 1), path=str(path))
            if not result.get('error') and _host_ready(path):
                frame = result.get('frame', response.get('frame', 1))
                preview_paths.append(path)
                preview_frames.append(frame)
                preview_observations.append({'frame': frame, 'projection': result.get('projection'), 'tone': _local_preview_tone(path)})
                _state_io_write_json_atomic(work / 'agent_preview_measurements.json', preview_observations)
        else:
            result = {'error': 'action must be execute/query/preview/finish; scene phase has no shot camera yet'}
    if not preview_turns and phase in ('shot', 'entity') and preview_paths and (not result.get('error')):
        if phase == 'entity':
            raise RuntimeError('Entity asset visual review did not finish within its budget')
        result = run('validate', plan=program, frame_counts=counts)
        if result.get('error'):
            raise RuntimeError(result['error'])
        return ('\n\n'.join(replay), history)
    raise _local_InteractionBudgetExhausted(_local_INTERACTION_BUDGET_MESSAGE + str(journal))
