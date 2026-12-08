"""Execution tool implementation."""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from tools.stage_resources import resource_stage

def _apply_photography_targets(program, shot):
    planned = (getattr(shot, 'cinematography', None) or {}).get('takes', [])
    targets = {}
    for take in planned:
        camera = take.get('camera') or {}
        mount = camera.get('mount')
        lens = camera.get('lens_mm')
        if mount or lens is not None or take.get('visual_targets'):
            targets[take['id']] = {'mount': mount or {}, 'visual_targets': take.get('visual_targets', [])}
            if lens is not None:
                targets[take['id']]['lens_mm'] = lens
    if targets:
        program['photography_targets'] = targets
    else:
        program.pop('photography_targets', None)

@resource_stage('blender')
def render_python(inputs, ctx):
    from tools.blender.continuity import _candidate_states as _cap_tool_previs__candidate_states
    from tools.blender.validation import _digest as _cap_tool_previs__digest
    from tools.blender.tool import _planning_character_images as _cap_tool_previs__planning_character_images
    from tools.blender.validation import _previs_duration as _cap_tool_previs__previs_duration
    from tools.blender.validation import _record_previs_usage as _cap_tool_previs__record_previs_usage
    from tools.blender.continuity import _shot_context as _cap_tool_previs__shot_context
    from tools.blender.validation import _shot_frame_counts as _cap_tool_previs__shot_frame_counts
    from tools.blender.continuity import _write_scene_and_shot_memories as _cap_tool_previs__write_scene_and_shot_memories
    import token_tracker as _cap_tool_previs_ct
    from tools.blender.planning import _source_versions as _local_source_versions
    from tools.blender.execution import _checkpoint_digest as _local_checkpoint_digest
    from tools.blender.execution import _committed_shot_resume as _local_committed_shot_resume
    from tools.blender.execution import _frozen_shot_assets as _local_frozen_shot_assets
    from tools.blender.execution import _read as _local_read
    from tools.blender.execution import _terminal_preview_pause as _local_terminal_preview_pause
    from tools.blender.execution import _verify_paused_entity_versions as _local_verify_paused_entity_versions
    from tools.blender.execution import existing_environment_library as _local_existing_environment_library
    from tools.blender.execution import invoke as _local_invoke
    from tools.blender.execution import source_path as _local_source_path
    from tools.blender.interaction import _phase as _local_phase
    from tools.blender.execution import FPS as _local_FPS
    from tools.blender.execution import InteractionBudgetExhausted as _local_InteractionBudgetExhausted
    from tools.blender.execution import RUNTIME as _local_RUNTIME
    from tools.blender.execution import ShotExecutionError as _local_ShotExecutionError
    from tools.blender.execution import _replace_execution_metadata as _local_replace_execution_metadata
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from tools.registry import load_tool as _host_load_tool
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    from models.runtime import whitebox_code_model
    from tools.blender_render import render_video
    prompt = _host_require_text(inputs, 'user_input', 'previs-render')
    shot, _, scene_dir, work = _cap_tool_previs__shot_context(inputs, ctx)
    program_path = work / 'previs_plan.json'
    program = _local_read(program_path)
    _apply_photography_targets(program, shot)
    if (work / 'previs_planning_prompt.txt').read_text().strip() != prompt.strip():
        raise ValueError('whitebox program and final video prompt differ')
    preview_turns = inputs.get('camera_preview_turns', 0)
    if type(preview_turns) is not int or not 0 <= preview_turns <= 16:
        raise ValueError('camera_preview_turns must be an integer from 0 to 16')
    resume_path = work / 'shot_execution_resume.json'
    resume_binding = inputs.get('shot_execution_resume')
    export_final = inputs.get('_export_final_visual_candidate') is True
    initial_sha256 = hashlib.sha256(program['shot_python'].encode()).hexdigest()
    prompt_sha256 = _local_checkpoint_digest(work / 'previs_planning_prompt.txt')
    if resume_binding is None and preview_turns and (not inputs.get('_edit_source')) and (not _host_ready(work / 'whitebox_cuts.mp4')):
        saved = _local_read(resume_path)
        if export_final and _local_terminal_preview_pause(saved):
            resume_binding = saved
        elif saved.get('initial_source_sha256') == initial_sha256 and saved.get('planning_prompt_sha256') == prompt_sha256:
            resume_binding = saved
    if resume_binding is not None and (inputs.get('_edit_source') or not preview_turns):
        raise ValueError('Shot execution resume requires the original preview workflow')
    exhausted_preview = resume_binding if export_final and _local_terminal_preview_pause(resume_binding) else None
    if exhausted_preview and (exhausted_preview.get('initial_source_sha256') != initial_sha256 or exhausted_preview.get('planning_prompt_sha256') != prompt_sha256):
        raise ValueError('Terminal whitebox draft plan or planning prompt hash mismatch')
    duration = _cap_tool_previs__previs_duration(inputs.get('duration') or shot.resolved_duration or 8, max_seconds=300)
    candidates = _cap_tool_previs__candidate_states(inputs['film'], shot, scene_dir)
    base = scene_dir / 'scene_base.blend'
    if resume_binding is None:
        from tools.blender.assets import assets_for_shot
        assets = assets_for_shot(inputs, ctx)
        if (program.get('entity_assets') or {}) != assets:
            raise ValueError('Entity libraries changed or are missing from the plan; rerun previs-plan before rendering')
    else:
        _local_verify_paused_entity_versions(program, inputs, ctx)
        assets = _local_frozen_shot_assets(program)
    candidates, _, reblock = _local_source_versions(candidates, assets, inputs['film'], shot, scene_dir)
    if reblock and (program['blender_source']['kind'] != 'scene_base' or program['continuity']['mode'] != 'fresh' or inputs.get('_edit_source')):
        raise ValueError('Entity version change at a Cut must stage the new assets on scene_base')
    if program['blender_source']['kind'] != 'scene_base' and program['blender_source'].get('shot_id') not in candidates:
        raise ValueError('The planned Blender source is no longer a compatible predecessor')
    source = Path(inputs['_edit_source']) if inputs.get('_edit_source') else _local_source_path(program, scene_dir, candidates)
    counts = _cap_tool_previs__shot_frame_counts(program['shots'], duration=duration, fps=program.get('fps', _local_FPS))
    model = whitebox_code_model(inputs.get('blender_llm_model') or inputs.get('planning_model') or program.get('code_model') or _host_load_tool('previs-plan').default_model)
    from tools.blender_remote import endpoint
    mcp_host, port = endpoint(port=inputs.get('blender_mcp_port'))
    checkpoint = work / 'agent_checkpoint.blend'

    def fingerprint():
        from tools.blender.execution import source_path as _local_source_path
        from tools.blender.execution import ROOT as _local_ROOT
        from tools.blender.execution import RUNTIME as _local_RUNTIME
        actual_source = _local_source_path(program, scene_dir, candidates)
        return _cap_tool_previs__digest({'program': program, 'source_hash': hashlib.sha256(actual_source.read_bytes()).hexdigest() if actual_source else None, 'runtime': _local_RUNTIME.read_text(), 'render_contract': {'requested': [int(os.environ.get('VOL_WHITEBOX_WIDTH', 960)), int(os.environ.get('VOL_WHITEBOX_HEIGHT', 540))], 'fallback': None if os.environ.get('VOL_WHITEBOX_STRICT_RESOLUTION') == '1' else [960, 540], 'eevee_render_samples': 8, 'renderer_sha256': hashlib.sha256((_local_ROOT / 'tools/blender_render.py').read_bytes()).hexdigest()}, 'skill_text': inputs.get('skill_text'), 'interaction_prompt': (_local_ROOT / 'skills/prompts/tools/previs_python_interact.txt').read_text(), 'model': model, 'camera_preview_turns': preview_turns})
    render_source = work / 'previs_render.source.json'
    if not inputs.get('_edit_source') and inputs.get('shot_execution_resume') is None and _host_ready(work / 'whitebox_cuts.mp4') and (_local_read(render_source).get('fingerprint') == fingerprint()):
        return prompt
    context = {'fps': program.get('fps', _local_FPS), 'duration_s': duration, 'frame_start': 1, 'frame_end': sum(counts), 'frame_counts': counts, 'blender_source': program['blender_source'], 'output_dir': str(work), 'loaded_source_path': str(source) if source else None, 'camera_preview_turns': preview_turns, 'search_replace_updates': not inputs.get('_edit_source'), 'existing_environment_library': _local_existing_environment_library(scene_dir)}
    execution_resume = None
    if resume_binding is not None:
        execution_resume = _local_committed_shot_resume(work, checkpoint, program, context, counts, resume_binding, allow_legacy_binding=inputs.get('shot_execution_resume') is not None)
    else:
        loaded = _local_invoke({'op': 'load', 'checkpoint': str(checkpoint), 'source': str(source) if source else None}, port=port)
        if loaded.get('error'):
            raise RuntimeError(loaded['error'])
    feedback_path = work / 'previs_feedback.txt'
    feedback = inputs.get('feedback') or (feedback_path.read_text() if feedback_path.is_file() else None)
    if not exhausted_preview:
        for stale_preview in work.glob('agent_preview_frame_*.png'):
            stale_preview.unlink()
        (work / 'agent_preview_measurements.json').unlink(missing_ok=True)
    reference_images = []
    reference_labels = []
    reference = Path(inputs['reference_image']) if inputs.get('reference_image') else None
    if reference and reference.is_file():
        reference_images.append(reference)
        reference_labels.append('original location reference (inspect actual single/legacy-panel layout)')
    character_images, character_labels = _cap_tool_previs__planning_character_images(inputs)
    reference_images.extend(character_images)
    reference_labels.extend(character_labels)
    from vol.context import author_evidence
    sequence_images, sequence_instruction = author_evidence(inputs, 'whitebox')
    reference_images.extend((Path(path) for path in sequence_images))
    reference_labels.extend([sequence_instruction] * len(sequence_images))
    if execution_resume is None and (not base.is_file()):
        if source is not None:
            raise ValueError('reused shot requires its existing base scene')
        if not program.get('scene_python', '').strip():
            raise ValueError('new location needs scene_python')
        program['scene_python'], _ = _local_phase(program=program, phase='scene', initial=program['scene_python'], checkpoint=checkpoint, work=work, ctx=ctx, model=model, port=port, context=context, counts=counts, feedback=feedback, skill_text=inputs.get('skill_text'), reference_images=reference_images, reference_labels=reference_labels)
        result = _local_invoke({'op': 'save_base', 'checkpoint': str(checkpoint), 'plan': program, 'path': str(base)}, port=port)
        if result.get('error'):
            raise RuntimeError(result['error'])
        _state_io_write_json_atomic(scene_dir / 'scene_objects.json', result['observation'])
        _state_io_write_json_atomic(scene_dir / 'scene_base.json', {'execution_mode': 'python', 'objects': result['observation']['objects']})
        _state_io_write_json_atomic(scene_dir / 'scene_base.owner.json', {'shot_id': shot.id})
    elif execution_resume is None and program.get('scene_python', '').strip():
        if program['blender_source']['kind'] != 'scene_base':
            raise ValueError('scene repair requires the reusable scene_base source')
        program['scene_python'], _ = _local_phase(program=program, phase='scene', initial=program['scene_python'], checkpoint=checkpoint, work=work, ctx=ctx, model=model, port=port, context=context, counts=counts, feedback=feedback, skill_text=inputs.get('skill_text'), reference_images=reference_images, reference_labels=reference_labels)
        candidate = work / 'scene_candidate.blend'
        result = _local_invoke({'op': 'save_base', 'checkpoint': str(checkpoint), 'plan': program, 'path': str(candidate)}, port=port)
        if result.get('error'):
            raise RuntimeError(result['error'])
        _state_io_write_json_atomic(work / 'scene_candidate_objects.json', result['observation'])
    if assets and execution_resume is None:
        result = _local_invoke({'op': 'append_entities', 'checkpoint': str(checkpoint), 'plan': program, 'assets': assets}, port=port)
        if result.get('error'):
            raise RuntimeError(result['error'])
    old_shot_code = program['shot_python']
    try:
        if not exhausted_preview:
            authored, history = _local_phase(program=program, phase='shot', initial='' if inputs.get('_edit_source') else old_shot_code, checkpoint=checkpoint, work=work, ctx=ctx, model=model, port=port, context=context, counts=counts, feedback=feedback, skill_text=inputs.get('skill_text'), reference_images=reference_images, reference_labels=reference_labels, execution_resume=execution_resume)
    except Exception as exc:
        journal = work / 'shot_interaction.json'
        if preview_turns and (not inputs.get('_edit_source')) and _host_ready(journal) and _host_ready(checkpoint):
            binding = {'checkpoint_sha256': _local_checkpoint_digest(checkpoint), 'journal_sha256': _local_checkpoint_digest(journal)}
            try:
                committed = _local_committed_shot_resume(work, checkpoint, program, context, counts, binding)
            except (ValueError, OSError, KeyError, TypeError):
                pass
            else:
                source_text = '\n\n'.join(committed[1])
                source_copy = work / 'committed_shot_source.py'
                _state_io_write_text_atomic(source_copy, source_text)
                saved = {**binding, 'status': 'paused_before_export', 'error': str(exc), 'initial_source_sha256': initial_sha256, 'planning_prompt_sha256': prompt_sha256, 'committed_source': str(source_copy), 'committed_source_sha256': _local_checkpoint_digest(source_copy), 'visually_accepted': False}
                _state_io_write_json_atomic(resume_path, saved)
                if not export_final or not isinstance(exc, _local_InteractionBudgetExhausted):
                    raise
                exhausted_preview, execution_resume = (saved, committed)
        if exhausted_preview:
            pass
        elif isinstance(exc, _local_ShotExecutionError):
            program['shot_python'] = '\n\n'.join([old_shot_code, exc.source]) if inputs.get('_edit_source') else exc.source
            _local_replace_execution_metadata(program, {})
            from tools.blender.validation import save_source_index
            save_source_index(work, program)
            _state_io_write_json_atomic(program_path, program)
            _state_io_write_json_atomic(work / 'failed_shot_execution.json', {'status': 'execution_failed', 'error': str(exc), 'source_sha256': hashlib.sha256(program['shot_python'].encode()).hexdigest(), 'prompt_sha256': hashlib.sha256((work / 'previs_planning_prompt.txt').read_bytes()).hexdigest(), 'upstream_bindings': {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (Path(ctx.film_state.run_dir) / 'program.compiled.json', Path(ctx.film_state.run_dir) / 'director_learning/node_contracts.json') if path.is_file()}, 'native_journal': str(work / 'shot_interaction.json'), 'rendered': False, 'visually_accepted': False})
            raise
        elif preview_turns or not export_final or (not isinstance(exc, _local_InteractionBudgetExhausted)):
            raise
        else:
            history = json.loads((work / 'shot_interaction.json').read_text())
            patches = [item['request']['python'] for item in history if item.get('request', {}).get('op') == 'execute' and (not item.get('response', {}).get('error'))]
            authored = '\n\n'.join(([old_shot_code] if not inputs.get('_edit_source') else []) + patches)
            _state_io_write_json_atomic(work / 'interaction_budget_fallback.json', {'status': 'best_effort', 'reason': str(exc), 'checkpoint': str(checkpoint), 'successful_patches': len(patches)})
    draft = None
    if exhausted_preview:
        history, blocks, metadata = execution_resume
        authored = '\n\n'.join(blocks)
        source_copy = work / 'committed_shot_source.py'
        expected = exhausted_preview.get('committed_source_sha256')
        if Path(exhausted_preview.get('committed_source') or '').resolve() != source_copy.resolve() or hashlib.sha256(authored.encode()).hexdigest() != expected or _local_checkpoint_digest(source_copy) != expected:
            raise ValueError('Terminal whitebox draft committed source hash mismatch')
        _local_replace_execution_metadata(program, metadata)
        draft = {**exhausted_preview, 'status': 'unreviewed_draft', 'rendered': False, 'additional_author_turns': 0}
        _state_io_write_json_atomic(work / 'interaction_budget_fallback.json', draft)
    program['shot_python'] = '\n\n'.join([old_shot_code, authored]) if inputs.get('_edit_source') else authored
    _state_io_write_text_atomic(work / 'whitebox.py', program['shot_python'])
    if program.get('author_execution_evidence'):
        program['author_execution_evidence'] = {**program['author_execution_evidence'], 'source_sha256': hashlib.sha256(program['shot_python'].encode()).hexdigest()}
    from tools.blender.validation import save_source_index
    save_source_index(work, program)
    if draft is None:
        _state_io_write_json_atomic(program_path, program)
    _state_io_write_json_atomic(work / 'previs_program.json', program)
    exported = _local_invoke({'op': 'export', 'checkpoint': str(checkpoint), 'plan': program, 'frame_counts': counts, 'blend_path': str(work / 'whitebox.blend'), 'state_path': str(work / 'end_state.blend')}, port=port)
    if exported.get('error'):
        raise RuntimeError(exported['error'])
    if exported.get('frames') != sum(counts) or len(exported.get('camera_cuts', [])) != len(counts):
        raise ValueError('generated project has incorrect frame/cut count')
    for key in ('blend_path', 'state_blend_path'):
        if not _host_ready(Path(exported[key])):
            raise RuntimeError('generated Blender file missing: ' + exported[key])
    program['measured_camera_motion'] = exported.get('camera_motion_facts', [])
    if program.get('photography_targets'):
        program['photography_measurements'] = exported['photography_measurements']
        program['photography_issues'] = exported['photography_issues']
        if exported.get('photography_bindings'):
            program['photography_bindings'] = exported['photography_bindings']
    if draft is None:
        _state_io_write_json_atomic(program_path, program)
    _state_io_write_json_atomic(work / 'previs_program.json', program)
    _state_io_write_json_atomic(work / 'blender_observation.json', exported)
    _state_io_write_json_atomic(work / 'cuts.json', exported['camera_cuts'])
    _state_io_write_json_atomic(work / 'previs_invocation.json', {'execution_mode': 'python', 'mcp_host': mcp_host, 'mcp_port': port, 'runtime': str(_local_RUNTIME), 'generated_program': str(work / 'previs_program.json'), 'source_blend': str(source) if source else None, 'interaction_log': str(work / 'shot_interaction.json')})
    for stale in (work / 'frames').glob('frame_*.png'):
        stale.unlink()
    before, started = (_cap_tool_previs_ct.get_summary(), time.monotonic())
    video = render_video(Path(exported['blend_path']), work, fps=program.get('fps', _local_FPS), frames=sum(counts))
    _cap_tool_previs__record_previs_usage(work, stage='blender-cli-ffmpeg', model='local-render', started=started, before=before, status='returned')
    if draft is not None:
        _state_io_write_json_atomic(program_path, program)
        _state_io_write_json_atomic(work / 'interaction_budget_fallback.json', {**draft, 'rendered': True, 'video': str(video), 'video_sha256': _local_checkpoint_digest(video), 'photography_issues': exported['photography_issues']})
    reference = Path(inputs['reference_image']) if inputs.get('reference_image') else None
    _cap_tool_previs__write_scene_and_shot_memories(shot=shot, scene_dir=scene_dir, work_dir=work, reference=reference if reference and reference.is_file() else None, plan=program, render_result=exported, video=video, entity_reference_bindings=inputs.get('entity_reference_bindings'))
    _state_io_write_json_atomic(scene_dir / 'states' / (shot.id + '.json'), {'shot_id': shot.id, 'state_blend': exported['state_blend_path'], 'shot_blend': exported['blend_path'], 'end_positions': exported['end_positions'], 'end_poses': exported.get('end_poses', {}), 'object_manifest': exported['object_manifest'], 'source_shot_id': program['continuity'].get('source_shot_id'), 'carried_facts': program['continuity'].get('carried_facts', [])})
    _state_io_write_json_atomic(render_source, {'fingerprint': fingerprint()})
    return prompt

@resource_stage('blender')
def edit_project(inputs, ctx):
    """Edit a copied project through the same observed Blender/model tools."""
    from tools.blender.planning import _call as _local_call
    from tools.blender.execution import invoke as _local_invoke
    from tools.blender.execution import validate_code as _local_validate_code
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import _require_text as _host_require_text
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    source = Path(_host_require_text(inputs, 'project_path', 'previs-edit')).resolve()
    work = Path(_host_require_text(inputs, 'work_dir', 'previs-edit')).resolve()
    feedback = _host_require_text(inputs, 'user_input', 'previs-edit')
    checkpoint, output = (work / 'edit_checkpoint.blend', work / 'edited_project.blend')
    if not source.is_file() or source in (checkpoint, output):
        raise ValueError('Project editing needs an existing, separate source file')
    work.mkdir(parents=True, exist_ok=True)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    model = inputs.get('model') or inputs.get('planning_model') or 'gpt-6.1-sol'
    port = inputs.get('blender_mcp_port')
    system = _host_compose_system('Edit the existing Blender project in its copied checkpoint according to the request. Preserve other project content. Use the observed state and query unknown properties. Return one JSON object: {action: query|execute|finish, python: string}. For a query, assign JSON-serializable data to result; printing is not a query result. Use bpy and computation only; no file, network or shell access. Finish after successful execution and inspection of the result.', inputs.get('skill_text'))
    result = _local_invoke({'op': 'load', 'checkpoint': str(checkpoint), 'source': str(source)}, port=port)
    history, executed = ([], False)
    for turn in range(6):
        if result.get('error') and (not history):
            raise RuntimeError(result['error'])
        action = _local_call(ctx, system=system, facts={'request': feedback, 'observed': result, 'history': history[-4:], 'remaining_turns': 6 - turn, 'image_scope': 'Original starting-project previews, unchanged by subsequent edits.'}, images=list(inputs.get('preview_images') or []), model=model, work_dir=work, stage='previs-project-edit', max_tokens=6000)
        operation = action.get('action')
        if operation == 'finish':
            if not executed or result.get('error'):
                raise ValueError('Project edit cannot finish without successful execution')
            shutil.copy2(checkpoint, output)
            _state_io_write_json_atomic(work / 'previs_edit_status.json', {'status': 'edited_unreviewed', 'source_project': str(source), 'source_sha256': source_hash, 'project': str(output), 'project_sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'feedback': feedback, 'model': model})
            return str(output)
        if operation not in ('query', 'execute'):
            raise ValueError('Project edit must query, execute or finish')
        code = _local_validate_code(action.get('python'))
        request = {'op': operation, 'checkpoint': str(checkpoint), 'python': code}
        result = _local_invoke(request, port=port)
        executed = executed or (operation == 'execute' and (not result.get('error')))
        history.append({'request': request, 'response': result})
        _state_io_write_json_atomic(work / 'project_edit_interaction.json', history)
    raise RuntimeError('Project edit exhausted its observed interaction budget')

def edit_python(inputs, ctx):
    """Apply user feedback to this shot's full project without rebuilding it."""
    from tools.blender.review import _previs_attempt_artifacts as _cap_tool_previs__previs_attempt_artifacts
    from tools.blender.review import _restore_previs_attempt as _cap_tool_previs__restore_previs_attempt
    from tools.blender.continuity import _shot_context as _cap_tool_previs__shot_context
    from tools.blender.planning import plan_python as _local_plan_python
    from tools.blender.execution import _read as _local_read
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    if inputs.get('project_path'):
        return edit_project(inputs, ctx)
    import shutil
    feedback = _host_require_text(inputs, 'user_input', 'previs-edit')
    shot, _, scene_dir, work = _cap_tool_previs__shot_context(inputs, ctx)
    program = _local_read(work / 'previs_plan.json')
    if program.get('execution_mode') != 'python' or not _host_ready(work / 'whitebox.blend'):
        raise ValueError('previs-edit requires an existing Python-authored shot project')
    edits = work / 'previs_edits'
    edits.mkdir(exist_ok=True)
    edit = edits / str(time.time_ns())
    _cap_tool_previs__previs_attempt_artifacts(work, scene_dir, shot.id, edit, rendered=True)
    _state_io_write_json_atomic(edit / 'request.json', {'feedback': feedback})
    prompt = (work / 'previs_planning_prompt.txt').read_text()
    try:
        planning_model = inputs.get('model') or inputs.get('planning_model') or inputs.get('blender_llm_model') or program.get('code_model')
        _local_plan_python({**inputs, 'user_input': prompt, 'feedback': feedback, 'revision_patch': True, 'allow_coverage_replan': False, 'planning_model': planning_model}, ctx)
        render_python({**inputs, 'user_input': prompt, 'feedback': feedback, 'planning_model': planning_model}, ctx)
    except Exception:
        _cap_tool_previs__restore_previs_attempt(work, scene_dir, shot.id, edit)
        raise
    selection = work / 'previs_final_selection.json'
    if selection.is_file():
        shutil.copy2(selection, edit / selection.name)
        selection.unlink()
    _state_io_write_json_atomic(work / 'previs_edit_status.json', {'status': 'edited_unreviewed', 'feedback': feedback, 'source_project': str(edit / 'whitebox.blend'), 'whitebox': str(work / 'whitebox.blend'), 'video': str(work / 'whitebox_cuts.mp4'), 'note': 'Run previs-refine and previs-finalize-prompt before generating a new final video.'})
    return prompt
from vol.paths import source_path
import math
import tempfile

def _read(path):
    return json.loads(path.read_text()) if path.is_file() else {}

def existing_environment_library(scene_dir):
    """Expose an existing destination environment without silently loading it.

    An inherited predecessor checkpoint can belong to another location. Native
    authors need the actual destination library path, not merely its object list,
    to mount it while preserving inherited entity state and frozen geometry.
    """
    base = Path(scene_dir) / 'scene_base.blend'
    if not base.is_file():
        return None
    return {'blend_path': str(base.resolve()), 'blend_sha256': hashlib.sha256(base.read_bytes()).hexdigest(), 'role': 'already-built destination environment library; existing geometry only', 'automatically_mounted_with_inherited_source': False, 'contract': 'Choosing shot_end/shot_project loads that predecessor project only, which may still contain a different location. The destination environment is available at this exact existing library path. When needed, author an explicit library append/mount using its actual objects/collections; retain inherited actors, poses, attachments and action phase. Inspect and reconcile the actual source/destination coordinate relation. Do not duplicate actors, rebuild missing-looking terrain, modify the shared library or reset the camera/timing contract. A scene-base choice also does not automatically transfer predecessor actor state. This record grants no visual approval.'}

def source_path(program, scene_dir, candidates):
    source = program['blender_source']
    if source['kind'] == 'scene_base':
        base = scene_dir / 'scene_base.blend'
        return base if base.is_file() else None
    candidate = candidates[source['shot_id']]
    path = Path(candidate['shot_blend' if source['kind'] == 'shot_project' else 'state_blend'])
    if not path.is_file():
        raise FileNotFoundError('Blender reuse source is missing: ' + str(path))
    return path

def _preview_tone(path, bounds=None):
    """Small exposure clue for the agent; visual approval remains with the VLM."""
    from PIL import Image
    from PIL import UnidentifiedImageError
    try:
        with Image.open(path) as source:
            pixels = source.convert('RGB')
            if bounds is not None:
                if not isinstance(bounds, (list, tuple)) or len(bounds) != 4 or any((type(value) not in (int, float) for value in bounds)):
                    return None
                left, bottom, right, top = bounds
                if not (0 <= left < right <= 1 and 0 <= bottom < top <= 1):
                    return None
                w, h = pixels.size
                pixels = pixels.crop((math.floor(left * w), math.floor((1 - top) * h), math.ceil(right * w), math.ceil((1 - bottom) * h)))
                crop_size = list(pixels.size)
            pixels.thumbnail((160, 90))
            values = list(pixels.getdata())
    except (OSError, UnidentifiedImageError):
        return None
    if not values:
        return None
    stats = {'near_white_fraction': round(sum((min(rgb) >= 245 for rgb in values)) / len(values), 3), 'near_black_fraction': round(sum((max(rgb) <= 12 for rgb in values)) / len(values), 3)}
    if bounds is not None:
        from statistics import median
        stats.update(crop_pixel_size=crop_size, median_rgb_8bit=[median(channel) for channel in zip(*values)])
    return stats

def _preview_crop_tones(path, observation, measurements):
    actors = (observation.get('projection') or {}).get('actors', {})
    boxes = {f'actor/{name}': info.get('viewport_bounds') for name, info in actors.items()}
    for row in measurements:
        if row.get('frame') != observation['frame'] or row.get('visible') is not True:
            continue
        if row.get('part') and row.get('entity'):
            boxes[f"{row['entity']}/{row['part']}"] = row.get('viewport_bounds')
        elif row.get('feature'):
            boxes[f"feature/{row['feature']}"] = row.get('viewport_bounds')
    return {name: stats for name, bounds in boxes.items() if bounds is not None and (stats := _preview_tone(path, bounds)) is not None}

def _preflight_preview(inputs, ctx, *, work, program):
    """Ask the selected vision model to reject visibly wrong shots before full render."""
    from tools.blender.tool import _planning_character_images as _cap_tool_previs__planning_character_images
    from tools.blender.planning import _call as _local_call
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import load_tool as _host_load_tool
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.review import SOURCE_MOTION_SCOPE_CONTRACT
    reference = Path(inputs['reference_image']) if inputs.get('reference_image') else None
    previews = sorted(work.glob('agent_preview_frame_*.png'))
    if not reference or not reference.is_file() or (not previews):
        return
    images = [str(reference)]
    labels = ['original complete location reference']
    character_images, character_labels = _cap_tool_previs__planning_character_images(inputs) if inputs.get('film') else ([], [])
    for path, label in zip(character_images, character_labels):
        images.append(str(path))
        labels.append(label)
    for path in previews:
        images.append(str(path))
        labels.append('actual original Blender preview ' + path.stem)
    system = _host_compose_system('Review ACTUAL Blender preview frames against the location reference and planned story. Return one short JSON object: {decision: accept|revise, scope: scene|shot|both, findings: [visual facts with frame names], revision_prompt: string}. Judge both blocking and cinematic directing. Reject unreadable attention/reaction, unmotivated holds or cuts, competing backgrounds, perspective/crop mismatch, broken eyelines/axis, as well as unusable action, geography or timing. Judge the proposed plan against the raw beat; matching a weak plan is not acceptance. Simplified architecture, distant landmarks, lighting and materials are acceptable; record cosmetic differences without using them alone to reject. The program is a claim; visible pixels are the evidence. Low-poly proxies and flat materials are expected: do not demand photorealistic textures, and count a distant silhouette as visible when it is actually inside the open passage. A scene-level flaw needs a scene rebuild, not repeated camera adjustments.' + SOURCE_MOTION_SCOPE_CONTRACT, inputs.get('skill_text')) + '\n\nFINAL RESPONSE: one short JSON review object only; do not return Blender code.'
    facts = {'planning_prompt': (work / 'previs_planning_prompt.txt').read_text(), 'takes': [{key: take.get(key) for key in ('id', 'duration_s', 'purpose', 'cinematography', 'events')} for take in program['shots']], 'preview_measurements': _read(work / 'agent_preview_measurements.json'), 'image_order': labels}
    result = None
    for attempt in range(2):
        request = dict(facts)
        if attempt:
            request['retry_instruction'] = 'Prior response was truncated or invalid. Return only a complete JSON object with decision, scope, at most two short findings, and one short revision_prompt.'
        try:
            result = _local_call(ctx, system=system, facts=request, images=images, model=inputs.get('blender_vlm_model') or _host_load_tool('previs-refine').default_model, work_dir=work, stage='previs-python-preflight', max_tokens=2500)
            if result.get('decision') not in ('accept', 'revise'):
                raise ValueError('preflight omitted decision')
            break
        except (ValueError, json.JSONDecodeError):
            if attempt:
                raise RuntimeError('Preflight visual review did not return valid JSON twice')
    assert result is not None
    _state_io_write_json_atomic(work / 'preflight_review.json', result)
    if result.get('decision') != 'accept' and (not inputs.get('_export_final_visual_candidate')):
        feedback = result.get('revision_prompt') or '; '.join((str(x) for x in result.get('findings', [])))
        raise RuntimeError('Preflight preview rejected: ' + str(feedback)[:2000])

def invoke(request, *, port=None):
    try:
        from checkpoint_transport import invoke_local_checkpoint
    except ImportError:
        return _invoke_native(request, port=port)
    return invoke_local_checkpoint(request, _invoke_native, port=port)

def _invoke_native(request, *, port=None):
    from tools.blender.execution import RUNTIME as _local_RUNTIME
    from tools.blender_remote import RemoteBlender
    from tools.blender_remote import invoke_remote
    if RemoteBlender(port=port).remote:
        return invoke_remote(request, _local_RUNTIME, port=port)
    from tools.blender_render import execute_blender_mcp
    code = 'VOL_REQUEST = ' + repr(request) + '\n' + _local_RUNTIME.read_text()
    with tempfile.TemporaryDirectory(prefix='vol_blender_request_') as directory:
        script = Path(directory) / 'request.py'
        script.write_text(code, encoding='utf-8')
        loader = f"from pathlib import Path\n_vol_script = Path({str(script)!r})\nexec(compile(_vol_script.read_text(encoding='utf-8'), str(_vol_script), 'exec'), globals())"
        return execute_blender_mcp(loader, port=port, timeout=180)

def _preview_evidence_indices(frames, counts, budget=12, *, authored_frames=()):
    """Keep available take boundaries, then requested events and midpoints."""
    latest = {frame: index for index, frame in enumerate(frames)}
    boundaries, middles = ([], [])
    start = 1
    for count in counts:
        end = start + count - 1
        boundaries.extend((start, end))
        middles.append(start + (count - 1) // 2)
        start = end + 1
    selected = {frame for frame in (*boundaries, *authored_frames) if frame in latest}
    limit = max(budget, len(selected))
    baseline = set(boundaries + middles + list(authored_frames))
    requested = sorted((frame for frame in latest if frame not in baseline), key=latest.get, reverse=True)
    if requested:
        limit = max(limit, len(selected) + 1)
    for frame in requested + middles:
        if len(selected) >= limit:
            break
        if frame in latest:
            selected.add(frame)
    return [latest[frame] for frame in sorted(selected)]

def _authored_preview_frames(program, counts):
    start = 1
    for take, count in zip(program['shots'], counts):
        for target in program.get('photography_targets', {}).get(take['id'], {}).get('visual_targets', []):
            yield min(start + count - 1, start + round(target['offset_s'] * count / take['duration_s']))
        start += count

def _checkpoint_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def _query_result_view(result, journal, index, limit):
    """Bound model-facing query data while retaining the original journal entry."""
    omitted = object()

    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(',', ':'))

    def detail_order(entry):
        value = entry[1]
        if isinstance(value, str) and len(value) > 120:
            return 2
        if isinstance(value, (dict, list)) and len(encode(value)) > 96:
            return 1
        return 0

    def sample(value, budget):
        if len(encode(value)) <= budget:
            return value
        if isinstance(value, str):
            view = {'json_type': 'string', 'characters': len(value), 'prefix': value[:min(192, budget // 12)]}
            return view if view['prefix'] and len(encode(view)) <= budget else omitted
        if isinstance(value, list):
            positions = sorted({0, len(value) // 2, len(value) - 1}) if value else []
            fields = [(str(position), value[position]) for position in positions]
            kind = 'array'
        elif isinstance(value, dict):
            fields = sorted(value.items(), key=detail_order)[:32]
            kind = 'object'
        else:
            return omitted
        view = {'json_type': kind, 'count': len(value), 'sample': {}}
        remaining = budget - len(encode(view))
        item_budget = min(2200, max(256, remaining // max(1, min(len(fields), 8))))
        for key, child in fields:
            overhead = len(encode(key)) + 1 + bool(view['sample'])
            available = min(item_budget, remaining - overhead)
            if available <= 0:
                continue
            candidate = sample(child, available)
            if candidate is not omitted:
                view['sample'][key] = candidate
                remaining -= overhead + len(encode(candidate))
        return view if view['sample'] else omitted
    encoded = encode(result)
    if len(encoded) <= limit:
        return result
    view = {'query_result_sampled': True, 'original_json_characters': len(encoded), 'journal': str(journal), 'result_pointer': f'/{index}/response/result', 'result_digest': 'sha256:' + hashlib.sha256(encoded.encode()).hexdigest(), 'detail_hint': 'Run a narrower Blender query for specific objects, frames, or measurements.', 'data': None}
    if len(encode(view)) > limit // 3:
        view['journal'] = journal.name
    data = sample(result, limit - len(encode(view)) + len(encode(None)))
    if data is not omitted:
        view['data'] = data
    return view

def _committed_shot_resume(work, checkpoint, program, context, counts, binding, *, allow_legacy_binding=False, use_recorded_targets=False):
    """Recover the exact linear preview session without reexecuting its code."""
    from tools.blender.execution import _execution_metadata as _local_execution_metadata
    from tools.blender.execution import validate_code as _local_validate_code
    journal = work / 'shot_interaction.json'
    if not isinstance(binding, dict) or not journal.is_file() or (not checkpoint.is_file()):
        raise ValueError('Shot execution resume needs its journal and checkpoint')
    journal_bytes = journal.read_bytes()
    if hashlib.sha256(journal_bytes).hexdigest() != binding.get('journal_sha256'):
        raise ValueError('Shot execution resume journal hash mismatch')
    if _checkpoint_digest(checkpoint) != binding.get('checkpoint_sha256'):
        raise ValueError('Shot execution resume checkpoint hash mismatch')
    history = json.loads(journal_bytes)
    executions = [item for item in history if item['request']['op'] == 'execute']
    if not executions or executions[0]['request'].get('python') != program['shot_python']:
        raise ValueError('Shot execution resume initial source does not match the current plan')
    if use_recorded_targets and 'photography_targets' not in program:
        program = {**program, 'photography_targets': executions[0]['request']['plan'].get('photography_targets')}
    plan_keys = ('fps', 'blender_source', 'scene_python', 'scene_read', 'characters', 'shots', 'entity_assets', 'continuity', 'photography_targets')
    context_keys = ('fps', 'duration_s', 'frame_start', 'frame_end', 'output_dir', 'blender_source', 'loaded_source_path')
    replay_base_sha256 = executions[0]['request'].get('replay_base_sha256')
    if replay_base_sha256 is not None and (not (work / 'photography_input.blend').is_file() or _checkpoint_digest(work / 'photography_input.blend') != replay_base_sha256):
        raise ValueError('Shot execution resume replay baseline hash mismatch')
    blocks, committed = ([], None)
    for item in executions:
        request, response = (item['request'], item['response'])
        original = request['context']
        if not original.get('camera_preview_turns') or Path(request['checkpoint']).resolve() != checkpoint.resolve() or (request.get('replay_base_sha256') != replay_base_sha256 or request['frame_counts'] != counts or any((request['plan'].get(key) != program.get(key) for key in plan_keys)) or any((original.get(key) != context.get(key) for key in context_keys)) or (use_recorded_targets and 'existing_environment_library' in original and (original['existing_environment_library'] != context.get('existing_environment_library')))):
            raise ValueError('Shot execution resume has a different checkpoint, asset scope or timeline')
        if not response.get('error'):
            code = _local_validate_code(request['python'])
            if replay_base_sha256 is not None:
                blocks = [code]
            else:
                blocks.append(code)
            committed = response
    if not blocks:
        raise ValueError('Shot execution resume has no committed source')
    if committed.get('checkpoint_sha256') is None and allow_legacy_binding:
        committed['checkpoint_sha256'] = binding['checkpoint_sha256']
    if committed.get('checkpoint_sha256') != binding['checkpoint_sha256']:
        raise ValueError('Shot execution resume checkpoint differs from the last recorded commit')
    return (history, blocks, _local_execution_metadata(committed.get('result')))

def _frozen_shot_assets(program):
    from tools.blender.assets import read_asset
    assets = program.get('entity_assets') or {}
    for entity_id, asset in assets.items():
        if read_asset(asset['manifest_path'], fingerprint=asset['fingerprint']) != asset:
            raise ValueError(f'Shot execution resume frozen entity library changed: {entity_id}')
    return assets

def _terminal_preview_pause(binding):
    from tools.blender.execution import _INTERACTION_BUDGET_MESSAGE as _local_INTERACTION_BUDGET_MESSAGE
    return isinstance(binding, dict) and binding.get('status') == 'paused_before_export' and (binding.get('visually_accepted') is False) and str(binding.get('error', '')).startswith(_local_INTERACTION_BUDGET_MESSAGE)

def _committed_preview_patch_base(work, scene_dir, original, candidates):
    """Verify both the paused source and its original execution contract before patching."""
    from tools.blender.validation import _previs_duration as _cap_tool_previs__previs_duration
    from tools.blender.validation import _shot_frame_counts as _cap_tool_previs__shot_frame_counts
    from tools.blender.execution import FPS as _local_FPS
    from tools.blender.execution import _replace_execution_metadata as _local_replace_execution_metadata
    from tools.registry import _ready as _host_ready
    receipt_name = 'shot_execution_resume.json'
    prompt_name = 'previs_planning_prompt.txt'
    code_name = 'committed_shot_source.py'
    checkpoint_name = 'agent_checkpoint.blend'
    journal_name = 'shot_interaction.json'
    receipt_path = work / receipt_name
    receipt_bytes = receipt_path.read_bytes()
    binding = json.loads(receipt_bytes)
    initial_sha = hashlib.sha256(original['shot_python'].encode()).hexdigest()
    if not isinstance(binding, dict) or binding.get('status') != 'paused_before_export' or binding.get('visually_accepted') is not False or (binding.get('initial_source_sha256') != initial_sha) or (Path(binding.get('committed_source') or '').resolve() != (work / code_name).resolve()):
        raise ValueError('Shot execution resume receipt does not pin the paused plan and source')
    if _checkpoint_digest(work / prompt_name) != binding.get('planning_prompt_sha256'):
        raise ValueError('Shot execution resume planning prompt hash mismatch')
    _frozen_shot_assets(original)
    fps = original.get('fps', _local_FPS)
    duration = _cap_tool_previs__previs_duration(round(sum((take['duration_s'] for take in original['shots']))), max_seconds=300)
    counts = _cap_tool_previs__shot_frame_counts(original['shots'], duration=duration, fps=fps)
    source = source_path(original, scene_dir, candidates)
    context = {'fps': fps, 'duration_s': duration, 'frame_start': 1, 'frame_end': sum(counts), 'output_dir': str(work), 'blender_source': original['blender_source'], 'loaded_source_path': str(source) if source else None, 'existing_environment_library': existing_environment_library(scene_dir)}
    history, blocks, metadata = _committed_shot_resume(work, work / checkpoint_name, original, context, counts, binding, use_recorded_targets=True)
    code = '\n\n'.join(blocks)
    code_sha = hashlib.sha256(code.encode()).hexdigest()
    if code_sha != binding.get('committed_source_sha256') or _checkpoint_digest(work / code_name) != code_sha:
        raise ValueError('Shot execution resume committed source hash mismatch')
    plan_name = 'previs_plan.json'
    plan_bytes = (work / plan_name).read_bytes()
    if json.loads(plan_bytes) != original:
        raise ValueError('Shot execution resume original plan changed during recovery')
    current = {**original, 'shot_python': code}
    first_execution = next((row['request'] for row in history if row['request']['op'] == 'execute'))
    initial_plan = first_execution['plan']
    if initial_plan.get('photography_targets'):
        current['photography_targets'] = initial_plan['photography_targets']
    _local_replace_execution_metadata(current, metadata)
    hashes = {receipt_name: hashlib.sha256(receipt_bytes).hexdigest(), plan_name: hashlib.sha256(plan_bytes).hexdigest(), prompt_name: binding['planning_prompt_sha256'], code_name: code_sha, checkpoint_name: binding['checkpoint_sha256'], journal_name: binding['journal_sha256']}
    if first_execution.get('replay_base_sha256'):
        hashes['photography_input.blend'] = first_execution['replay_base_sha256']
    from PIL import Image
    last_commit = max((i for i, row in enumerate(history) if row['request']['op'] == 'execute' and (not row['response'].get('error'))))
    previews, seen = ([], set())
    work = work.resolve()
    for index in range(len(history) - 1, last_commit, -1):
        request, response = (history[index]['request'], history[index]['response'])
        if request['op'] != 'preview' or not request.get('path'):
            continue
        path = Path(request['path']).resolve()
        if not path.is_relative_to(work) or path in seen:
            continue
        seen.add(path)
        frame = response.get('frame')
        if response.get('error') or type(frame) is not int or (not 1 <= frame <= sum(counts)) or (request.get('frame') != frame) or (request.get('frame_counts') != counts) or (Path(request.get('checkpoint') or '').resolve() != work / checkpoint_name) or (Path(response.get('preview') or '').resolve() != path) or (not _host_ready(path)):
            continue
        try:
            with Image.open(path) as image:
                if image.format != 'PNG':
                    continue
                image.verify()
            digest = _checkpoint_digest(path)
        except (OSError, SyntaxError):
            continue
        if response.get('preview_sha256', digest) != digest:
            continue
        previews.append({'path': str(path), 'frame': frame, 'fps': fps, 'time_s': (frame - 1) / fps, 'journal_index': index, 'commit_journal_index': last_commit, 'content_digest': 'sha256:' + digest})
    previews.reverse()
    indices = _preview_evidence_indices([row['frame'] for row in previews], counts, authored_frames=list(_authored_preview_frames(current, counts)))
    selected = []
    archive = work / 'previs_revision_evidence' / f"paused_{binding['checkpoint_sha256']}"
    for i in indices:
        row = previews[i]
        original = Path(row['path'])
        digest = row['content_digest'].removeprefix('sha256:')
        saved = archive / f"{row['frame']:04d}_{digest}.png"
        if not saved.resolve().is_relative_to(work) or saved.is_symlink():
            continue
        try:
            image_bytes = original.read_bytes()
            if hashlib.sha256(image_bytes).hexdigest() != digest:
                continue
            archive.mkdir(parents=True, exist_ok=True)
            if not saved.is_file():
                with tempfile.NamedTemporaryFile(dir=archive) as temporary:
                    temporary.write(image_bytes)
                    temporary.flush()
                    try:
                        os.link(temporary.name, saved)
                    except FileExistsError:
                        pass
            if _checkpoint_digest(saved) != digest:
                continue
        except OSError:
            continue
        selected.append({**row, 'path': str(saved), 'original_path': str(original)})
    return (current, hashes, selected)

def _archive_paused_patch_base(work, hashes):
    """Keep the old native session verifiable when fresh replay supersedes it."""
    archive = work / 'previs_revision_evidence' / f'paused_{time.time_ns()}'
    archive.mkdir(parents=True)
    for name, expected in hashes.items():
        copy = archive / name
        shutil.copyfile(work / name, copy)
        if _checkpoint_digest(copy) != expected:
            raise ValueError(f'Shot execution resume evidence changed during revision: {name}')
    return archive

def _archive_entity_version_attempt(work, changed_assets):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    names = ('previs_plan.json', 'previs_plan.source.json', 'previs_planning_prompt.txt', 'previs_source_index.json', 'agent_checkpoint.blend', 'photography_input.blend', 'shot_interaction.json', 'shot_execution_resume.json', 'committed_shot_source.py', 'whitebox_initial.py', 'whitebox.py', 'agent_preview_measurements.json')
    hashes = {name: _checkpoint_digest(work / name) for name in names if (work / name).is_file()}
    archive = _archive_paused_patch_base(work, hashes)
    _state_io_write_json_atomic(archive / 'entity_version_handoff.json', {'status': 'archived_before_new_native_plan', 'asset_versions': changed_assets, 'files': hashes})
    for name in ('shot_execution_resume.json', 'whitebox_initial.py', 'whitebox.py'):
        (work / name).unlink(missing_ok=True)

def _verify_paused_entity_versions(program, inputs, ctx):
    from tools.blender.continuity import run_root
    root = run_root(inputs, ctx)
    request = root / 'entity_geometry_requirements.json' if root else None
    if not request or not request.is_file():
        return
    requirements = _read(request).get('entities') or {}
    assets = program.get('entity_assets') or {}
    for actor in program.get('characters') or []:
        entity = actor.get('entity_id')
        if entity in requirements and (assets.get(entity, {}).get('source') or {}).get('task_geometry_requirements') != requirements[entity]:
            raise ValueError(f'Paused shot binds an older Entity version; rerun native previs-plan: {entity}')
import ast
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
ROOT = _paths_PROJECT_ROOT
RUNTIME = ROOT / 'tools/vol_previs_runtime.py'
FPS = 24
PHOTOGRAPHY_BINDING_CONTRACT = "\nFor a screen target naming a part or feature, return the complete resolved mapping in result['photography_bindings'] from the executed shot_python. Keys are '<entity>/<part>' for an entity part and 'feature/<feature>' for a scene cue. Each value is {'object_names': [actual MESH names]}. Resolve against the loaded geometry and keep entity parts under their declared entity root. A whole-entity screen target needs no binding. For a localized entity part or scene feature on a larger mesh, add surface_points as {mesh_name: [[x, y, z], ...]} in that object's local coordinates. Use real mesh surface points across the intended region and preserve the frozen meshes. Do not use the whole actor to represent a named part. Surface points locate geometry; confirm appearance in the rendered pixels. An authored camera.lens_mm is fixed on every frame of the Take. Fit framing with the authored camera placement and motion while holding that focal length. Preserve the final mapping when editing or replaying the source. Report unresolved physical or framing issues in result['runtime_conflicts'] as records with take_id, at_s, feature or part when known, and an issue description. Names and execution reports guide verification; actual pixels establish the cue."
EXECUTION_METADATA = ('photography_bindings', 'author_execution_evidence')
_INTERACTION_BUDGET_MESSAGE = 'Blender agent interaction budget exhausted; see '
_QUERY_INVENTORY_HINT = 'Full scene inventory omitted from query observations. Use named Blender objects from the program or query selected names, a collection, or a name prefix.'

class InteractionBudgetExhausted(RuntimeError):
    """A bounded Blender authoring loop ended without a finish action."""

class ShotExecutionError(RuntimeError):
    """Carry the latest native-authored source even when execution still fails."""

    def __init__(self, error, source):
        super().__init__(error)
        self.source = source

def _execution_metadata(result):
    """Extract the latest successful author claims for independent review."""
    if not isinstance(result, dict):
        return {}
    metadata = {}
    if isinstance(result.get('photography_bindings'), dict) and result['photography_bindings']:
        metadata['photography_bindings'] = result['photography_bindings']
    reports = {}
    for key in ('runtime_conflicts', 'limitations'):
        entries = result.get(key)
        if isinstance(entries, (str, dict)):
            entries = [entries]
        if isinstance(entries, list):
            clean = [item for item in entries if isinstance(item, (str, dict)) and item]
            if clean:
                reports[key] = clean[:12]
    if reports:
        metadata['author_execution_evidence'] = {'status': 'author-reported/unverified', **reports}
    return metadata

def _replace_execution_metadata(program, metadata):
    for key in EXECUTION_METADATA:
        program.pop(key, None)
    program.update(metadata)

def validate_code(code: str) -> str:
    if not isinstance(code, str) or len(code.encode()) > 256 * 1024:
        raise ValueError('Blender Python must be a string of at most 256 KiB')
    ast.parse(code or 'pass')
    return code

def validate_program(plan, *, duration, candidates, entity_ids, has_base, allow_base_revision=False, follow_source=None, entity_assets=None, continuous_take=False):
    if not isinstance(plan, dict):
        raise ValueError('Blender program must be an object')
    plan['execution_mode'] = 'python'
    plan['fps'] = FPS
    continuity = plan.get('continuity', {})
    if continuity.get('mode') not in ('fresh', 'inherit', 'ellipsis'):
        raise ValueError('continuity requires fresh/inherit/ellipsis')
    opening = continuity.get('opening_transition')
    if opening is not None and opening not in ('continue', 'cut'):
        raise ValueError('opening_transition requires continue/cut')
    if opening == 'continue' and (not follow_source or continuity['mode'] != 'inherit' or continuity.get('source_shot_id') != follow_source):
        raise ValueError('continuous opening must inherit its declared follow predecessor')
    if continuous_take and opening == 'cut':
        raise ValueError('an uninterrupted take cannot cut at its opening')
    if continuity['mode'] != 'fresh' and continuity.get('source_shot_id') not in candidates:
        raise ValueError('continuity source must be an available earlier shot')
    if follow_source:
        if continuity.get('source_shot_id') != follow_source or continuity['mode'] == 'fresh':
            raise ValueError('follow shot must inherit its declared predecessor; fresh restaging is forbidden')
        if continuity['mode'] == 'ellipsis' and (not str(continuity.get('reason') or '').strip()):
            raise ValueError('ellipsis requires a story-grounded reason for skipped time')
        if continuous_take and continuity['mode'] != 'inherit':
            raise ValueError('an uninterrupted take cannot skip time at a production boundary')
    source = plan.setdefault('blender_source', {'kind': 'shot_end' if continuity['mode'] != 'fresh' else 'scene_base', 'shot_id': continuity.get('source_shot_id')})
    if source.get('kind') not in ('scene_base', 'shot_end', 'shot_project'):
        raise ValueError('blender_source requires scene_base/shot_end/shot_project')
    if source['kind'] != 'scene_base':
        candidate = candidates.get(source.get('shot_id'))
        if not candidate:
            raise ValueError('Blender source must be an available earlier shot')
        if source['kind'] == 'shot_project' and (not candidate.get('shot_blend')):
            raise ValueError('earlier shot has no reusable full Blender project')
    if continuity['mode'] == 'inherit' and (source['kind'] != 'shot_end' or source.get('shot_id') != continuity.get('source_shot_id')):
        raise ValueError('direct continuity must load its declared shot end state')
    for key in ('scene_python', 'shot_python'):
        validate_code(plan.get(key, ''))
    if not plan.get('shot_python', '').strip():
        raise ValueError('shot_python is required')
    if has_base and plan.get('scene_python', '').strip() and (not allow_base_revision or source['kind'] != 'scene_base'):
        raise ValueError('shared base revision requires an isolated scene_base source')
    actors = plan.get('characters', [])
    if not isinstance(actors, list):
        raise ValueError('characters must be a list')
    ids, roots, bound = (set(), set(), set())
    for actor in actors:
        for key, seen in (('id', ids), ('root_object', roots)):
            value = actor.get(key)
            if not isinstance(value, str) or not value or value in seen:
                raise ValueError('actor IDs and root objects must be nonempty and unique')
            seen.add(value)
        entity = actor.get('entity_id')
        if entity_assets:
            asset = entity_assets.get(entity)
            if asset is None or actor['root_object'] != asset['root_object']:
                raise ValueError('actors must bind their shared Entity asset and use its root_object')
        if entity is not None:
            if entity not in entity_ids or entity in bound:
                raise ValueError('invalid or duplicate Film Entity binding')
            bound.add(entity)
        xy = actor.get('start_xy')
        if not isinstance(xy, list) or len(xy) != 2 or (not all((isinstance(v, (int, float)) and math.isfinite(v) for v in xy))):
            raise ValueError('actor start_xy requires finite coordinates')
        actor.setdefault('appearance_state_start', 'base')
        actor.setdefault('appearance_state_end', actor['appearance_state_start'])
    if entity_assets is not None:
        plan['entity_assets'] = entity_assets
    takes = plan.get('shots')
    if not isinstance(takes, list) or not takes:
        raise ValueError('program needs at least one camera take')
    if continuous_take and len(takes) != 1:
        raise ValueError('continuous production segments must each contain one uncut camera take')
    take_ids = set()
    for take in takes:
        sid = take.get('id')
        if not isinstance(sid, str) or not sid or sid in take_ids:
            raise ValueError('take IDs must be unique')
        take_ids.add(sid)
        seconds = take.get('duration_s')
        if not isinstance(seconds, (float, int)) or not math.isfinite(seconds) or seconds < 1 / FPS:
            raise ValueError('take duration must be finite and at least one frame')
        if not isinstance(take.get('camera_object'), str) or not take['camera_object']:
            raise ValueError('each take needs a generated camera object name')
        visible = take.get('visible_actors')
        if not isinstance(visible, list) or any((a not in ids for a in visible)):
            raise ValueError('visible_actors must reference declared actors')
    if abs(sum((t['duration_s'] for t in takes)) - duration) > 0.01:
        raise ValueError('program duration differs from the final video')
    return plan

def _compact_scene_records(value):
    """Bound repeated mesh inventories in model input; retain full disk records."""
    if isinstance(value, list):
        return [_compact_scene_records(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {key: _compact_scene_records(item) for key, item in value.items() if key != 'objects'}
    objects = value.get('objects')
    if isinstance(objects, list) and len(objects) > 160:
        details = ('cobble', 'brick', 'tile', 'chain_link', 'paving')
        main, repeated = ([], [])
        for obj in objects:
            name = obj.get('name', '') if isinstance(obj, dict) else obj
            group = repeated if any((word in str(name).lower() for word in details)) else main
            group.append(obj)
        result['objects'] = (main + repeated)[:160]
        result['object_count'] = len(objects)
        result['inventory_note'] = 'Repeated geometry inventory abbreviated. Full records remain on disk; query stable object names in Blender for details.'
    elif 'objects' in value:
        result['objects'] = _compact_scene_records(objects)
    return result
