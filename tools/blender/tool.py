"""Tool tool implementation."""
from __future__ import annotations
from vol.paths import TOOLS_ROOT
from vol.paths import source_path
from pathlib import Path
import hashlib
import json
import shutil
import time
import token_tracker as ct
from tools.registry import ToolContext as _host_ToolContext

def _previs_selection_key(prompt: str, reference: Path | None, model: str, candidates: dict | None=None, follow_frame: Path | None=None, character_images: list[Path] | None=None, memory_context: object=None) -> str:
    from tools.blender.validation import _digest as _local_digest
    from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
    root = _paths_PROJECT_ROOT
    relevant = [root / 'skills/knowledge/whitebox/SKILL.md', root / 'skills/prompts/tools/previs_plan.txt', root / 'skills/prompts/tools/previs_refine.txt', root / 'tools/vol_previs_scene.py', Path(source_path('tool_previs'))]
    relevant += [root / 'tools/vol_previs_runtime.py', root / 'skills/prompts/tools/scene_previs.txt', root / 'skills/prompts/tools/entity_previs.txt', root / 'skills/prompts/tools/previs_python_interact.txt']
    relevant += sorted((root / 'tools/blender').glob('*.py'))
    relevant = list(dict.fromkeys(relevant))
    return _local_digest({'prompt': prompt, 'model': model, 'reference_sha256': hashlib.sha256(reference.read_bytes()).hexdigest() if reference else None, 'source_states': candidates or {}, 'follow_frame_sha256': hashlib.sha256(follow_frame.read_bytes()).hexdigest() if follow_frame and follow_frame.is_file() else None, 'character_image_sha256': [hashlib.sha256(path.read_bytes()).hexdigest() for path in character_images or []], 'memory_context': memory_context, 'instructions': [hashlib.sha256(path.read_bytes()).hexdigest() for path in relevant]})

def _planning_character_images(inputs: dict) -> tuple[list[Path], list[str]]:
    """Expose available states of the same selected entities to the planning VLM."""
    images = [Path(path) for path in inputs.get('references') or [] if Path(path).is_file()]
    selected_ids = {item.get('entity_id') for item in inputs.get('entity_reference_bindings') or []}
    labels = {str(Path(item['image'])): f"{item.get('entity_id')} state {item.get('state') or 'base'}" for item in inputs.get('entity_reference_bindings') or [] if item.get('image')}
    for entity in inputs['film'].entities:
        if entity.id not in selected_ids:
            continue
        for state, image_path in (entity.state_references or {}).items():
            path = Path(image_path)
            if path.is_file() and path not in images:
                images.append(path)
            labels[str(path)] = f'{entity.id} state {state}'
    return (images, [labels.get(str(path), f'selected character reference {path.name}') for path in images])

def _tool_entity_previs_build(inputs: dict, ctx: _host_ToolContext) -> dict:
    from tools.blender.assets import ensure_entity_asset
    film = inputs.get('film')
    entity = film.find_entity(inputs.get('node_id')) if film else None
    if entity is None:
        raise ValueError('entity-previs-build requires a Film Entity node_id')
    state = getattr(ctx, 'film_state', None)
    run_dir = Path(state.run_dir) if state else Path(inputs['run_dir'])
    return ensure_entity_asset(entity, run_dir=run_dir, ctx=ctx, model=inputs.get('entity_previs_model') or inputs.get('blender_llm_model') or inputs.get('model') or 'gpt-6-sol', port=inputs.get('blender_mcp_port'), film=film, skill_text=inputs.get('skill_text'))

def _tool_scene_previs_build(inputs: dict, ctx: _host_ToolContext) -> dict:
    from tools.blender.assets import ensure_scene_asset
    film = inputs.get('film')
    scene = film.find_scene(inputs.get('node_id')) if film else None
    if scene is None:
        raise ValueError('scene-previs-build requires a Film Scene node_id')
    state = getattr(ctx, 'film_state', None)
    return ensure_scene_asset(film, scene, run_dir=Path(state.run_dir) if state else Path(inputs['run_dir']), ctx=ctx, reference=inputs.get('reference_image'), model=inputs.get('scene_previs_model') or inputs.get('blender_llm_model') or inputs.get('model') or 'gpt-6-sol', port=inputs.get('blender_mcp_port'), feedback=inputs.get('feedback'), skill_text=inputs.get('skill_text'))

def _verified_resume_pin(work_dir: Path) -> bool:
    """Reuse explicitly pinned, reviewed bytes after a downstream-only repair."""
    pin = work_dir / 'verified_resume_pin.json'
    if not pin.is_file():
        return False
    data = json.loads(pin.read_text())
    for name, expected in data['files'].items():
        path = Path(name)
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f'Verified resume artifact changed: {path.name}')
    selected = json.loads((work_dir / 'previs_final_selection.json').read_text())
    if selected.get('status') not in {'accepted', 'best_effort'}:
        raise ValueError('Verified resume requires a real reviewed selection')
    print('[previs] reuse hash-verified reviewed whitebox after downstream repair')
    return True

def _recoverable_unreviewed_renders(work_dir: Path) -> dict[int, str]:
    """An interrupted review must resume its exact rendered source and round."""
    result = {}
    for directory in (work_dir / 'previs_attempts').glob('round_*'):
        if (directory / 'review.json').is_file():
            continue
        try:
            media = json.loads((directory / 'review_media.json').read_text())
            digest = media['videos'][0]['sha256']
            for name in ('whitebox_cuts.mp4', 'whitebox.blend', 'previs_plan.json', 'cuts.json', 'previs_planning_prompt.txt'):
                frozen, current = (directory / name, work_dir / name)
                if not frozen.is_file() or not current.is_file() or hashlib.sha256(frozen.read_bytes()).digest() != hashlib.sha256(current.read_bytes()).digest():
                    raise ValueError('unreviewed source changed')
            if hashlib.sha256((work_dir / 'whitebox_cuts.mp4').read_bytes()).hexdigest() != digest:
                continue
            result[int(directory.name.removeprefix('round_'))] = digest
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            continue
    return result

def _visual_candidate_last_round(first_round, remaining_revisions, visual_rounds, pending_review=False, extra_slots=0):
    """Failed executions without any movie do not consume visual candidates."""
    from tools.blender.validation import visual_candidate_limit
    slots = max(0, visual_candidate_limit() + extra_slots - len(set(visual_rounds)))
    return min(first_round + remaining_revisions, first_round + slots - (0 if pending_review else 1))

def _selection_source_unchanged(work_dir, selection):
    """A cached score belongs only to its actual reviewed movie and program."""
    archive = Path(work_dir) / 'previs_attempts' / ('round_' + str(selection.get('round')))
    for name in ('whitebox_cuts.mp4', 'previs_plan.json', 'cuts.json', 'previs_planning_prompt.txt'):
        current, frozen = (Path(work_dir) / name, archive / name)
        if not current.is_file() or not frozen.is_file():
            return False
        if hashlib.sha256(current.read_bytes()).digest() != hashlib.sha256(frozen.read_bytes()).digest():
            return False
    return True

def _reselected_content_source(work_dir: Path) -> bool:
    """Keep a content-validated earlier round pinned during downstream resume."""
    from tools.blender.review import require_accepted_source as _previs_cinema_require_accepted_source
    selection_path = work_dir / 'previs_final_selection.json'
    if not selection_path.is_file():
        return False
    selected = json.loads(selection_path.read_text(encoding='utf-8'))
    recovery = selected.get('invalid_content_reselection')
    if not recovery:
        return False
    chosen_round = recovery.get('chosen_valid_round')
    chosen = work_dir / 'previs_attempts' / f'round_{chosen_round}'
    invalid = work_dir / 'previs_attempts' / f"round_{recovery.get('rejected_round')}"
    if selected.get('round') != chosen_round or len(selected.get('rounds') or []) != 3 or (not (invalid / 'review.invalid_content.json').is_file()) or (not (chosen / 'whitebox_cuts.mp4').is_file()):
        raise ValueError('invalid-content whitebox reselection evidence is incomplete')
    for name in ('whitebox_cuts.mp4', 'whitebox.blend', 'previs_plan.json', 'cuts.json', 'whitebox_render_resolution.json', 'previs_planning_prompt.txt'):
        current, archived = (work_dir / name, chosen / name)
        if not current.is_file() or not archived.is_file():
            raise ValueError(f'reselected whitebox source missing: {name}')
        if hashlib.sha256(current.read_bytes()).digest() != hashlib.sha256(archived.read_bytes()).digest():
            if name not in ('previs_plan.json', 'previs_planning_prompt.txt'):
                raise ValueError(f'reselected whitebox source changed: {name}')
            recovery_dir = work_dir / 'invalid_round_3_recovery'
            recovery_dir.mkdir(exist_ok=True)
            backup = recovery_dir / f'unselected_{name}_{hashlib.sha256(current.read_bytes()).hexdigest()[:12]}'
            if not backup.exists():
                shutil.copy2(current, backup)
            shutil.copy2(archived, current)
    _previs_cinema_require_accepted_source(selected)
    return True

def _tool_previs_plan(inputs: dict, ctx: _host_ToolContext) -> str:
    from tools.registry import _ready as _host_ready
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    work_dir = Path(inputs['work_dir'])
    if not inputs.get('_actionable_source_repair_in_progress'):
        from tools.blender.first_frame import begin_native_repair
        from tools.blender.first_frame import finish_native_repair
        if begin_native_repair(work_dir):
            result = _tool_previs_plan({**inputs, 'revision_patch': True, 'allow_coverage_replan': True, '_actionable_source_repair_in_progress': True}, ctx)
            finish_native_repair(work_dir)
            return result
    if inputs.get('recover_unreviewed_render') and _recoverable_unreviewed_renders(work_dir):
        return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
    failed_patch = work_dir / 'previs_attempts/replan_failure.json'
    if inputs.get('recover_preserved_review') and (not inputs.get('revision_patch')) and failed_patch.is_file() and (work_dir / 'previs_feedback.txt').is_file() and (work_dir / 'previs_program.json').is_file():
        from tools.blender.validation import claim_revision
        from tools.blender.validation import cancel_unexecuted_revision
        number = claim_revision(work_dir, stage='resume-native-local-patch')
        try:
            result = _tool_previs_plan({**inputs, 'revision_patch': True, 'allow_coverage_replan': False}, ctx)
        except Exception as exc:
            cancel_unexecuted_revision(work_dir, number=number, reason='Local patch recovery failed: ' + str(exc))
            raise
        failed_patch.rename(failed_patch.with_name('replan_failure.recovered_' + str(time.time_ns()) + '.json'))
        return result
    from tools.blender.first_frame import approved_whitebox_reassessment
    independent = approved_whitebox_reassessment(work_dir, inputs)
    if independent is not None:
        _state_io_write_json_atomic(work_dir / 'previs_final_selection.json', independent)
        return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
    if inputs.get('recover_preserved_review'):
        for folder in (work_dir / 'previs_attempts').glob('round_*'):
            frozen = folder / 'whitebox_cuts.mp4'
            current = work_dir / 'whitebox_cuts.mp4'
            if not (folder / 'review.json').exists() and list(folder.glob('review_raw_*.txt')) and frozen.is_file() and current.is_file() and (hashlib.sha256(frozen.read_bytes()).digest() == hashlib.sha256(current.read_bytes()).digest()):
                return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
    if _verified_resume_pin(work_dir):
        return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
    if _reselected_content_source(work_dir):
        return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
    if any(work_dir.glob('minimax_h3_*.job.json')) and _host_ready(work_dir / 'whitebox_cuts.mp4') and _host_ready(work_dir / 'previs_plan.json') and (work_dir / 'previs_planning_prompt.txt').is_file() and ((work_dir / 'previs_planning_prompt.txt').read_text().strip() == str(inputs.get('user_input', '')).strip()):
        return inputs['user_input']
    if inputs.get('previs_execution_mode') == 'legacy':
        return _tool_previs_plan_legacy(inputs, ctx)
    from tools.blender.planning import plan_python
    return plan_python(inputs, ctx)

def _tool_previs_edit(inputs: dict, ctx: _host_ToolContext) -> str:
    from tools.blender.execution import edit_python
    return edit_python(inputs, ctx)

def _tool_previs_plan_legacy(inputs: dict, ctx: _host_ToolContext) -> str:
    from tools.blender.continuity import _candidate_states as _local_candidate_states
    from tools.blender.continuity import _shot_context as _local_shot_context
    from tools.blender.continuity import _validate_scene_read as _local_validate_scene_read
    from tools.blender.validation import _apply_previs_patch as _local_apply_previs_patch
    from tools.blender.validation import _check_camera_coverage as _local_check_camera_coverage
    from tools.blender.validation import _json_response as _local_json_response
    from tools.blender.validation import _merge_previs_patches as _local_merge_previs_patches
    from tools.blender.validation import _previs_duration as _local_previs_duration
    from tools.blender.validation import _record_previs_usage as _local_record_previs_usage
    from tools.blender.validation import validate_previs_plan as _local_validate_previs_plan
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from tools.registry import load_tool as _host_load_tool
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    prompt = _host_require_text(inputs, 'user_input', 'previs-plan')
    shot, scene, scene_dir, work_dir = _local_shot_context(inputs, ctx)
    if any(work_dir.glob('minimax_h3_*.job.json')) and _host_ready(work_dir / 'whitebox_cuts.mp4') and _host_ready(work_dir / 'previs_plan.json') and (work_dir / 'previs_planning_prompt.txt').is_file() and ((work_dir / 'previs_planning_prompt.txt').read_text(encoding='utf-8').strip() == prompt.strip()):
        return prompt
    base_path = scene_dir / 'scene_base.json'
    base = json.loads(base_path.read_text(encoding='utf-8')) if base_path.is_file() else None
    scene_read_path = scene_dir / 'scene_understanding.json'
    existing_scene_read = json.loads(scene_read_path.read_text(encoding='utf-8')) if scene_read_path.is_file() else None
    scene_memory_path = scene_dir / 'scene_memory.json'
    scene_memory = json.loads(scene_memory_path.read_text(encoding='utf-8')) if scene_memory_path.is_file() else None
    candidates = _local_candidate_states(inputs['film'], shot, scene_dir)
    reference = inputs.get('reference_image')
    reference = Path(reference) if reference and Path(reference).is_file() else None
    follow_frame = inputs.get('follow_last_frame')
    follow_frame = Path(follow_frame) if follow_frame and Path(follow_frame).is_file() else None
    character_images, character_image_labels = _planning_character_images(inputs)
    model = inputs.get('model') or inputs.get('llm_model') or _host_load_tool('previs-plan').default_model
    system = _host_compose_system((_paths_PROJECT_ROOT / 'skills/prompts').joinpath('tools/previs_plan_legacy.txt').read_text(), inputs.get('skill_text'))
    duration = _local_previs_duration(inputs.get('duration') or shot.resolved_duration or 8)
    revision_patch = bool(inputs.get('revision_patch'))
    plan_path = work_dir / 'previs_plan.json'
    current_plan = json.loads(plan_path.read_text(encoding='utf-8')) if revision_patch and plan_path.is_file() else None
    if revision_patch and current_plan is None:
        raise FileNotFoundError('previs revision requires an existing plan')
    if revision_patch:
        system += '\n\nREVISION MODE: Return ONLY JSON {"changes":[{"path":"/shots/0/camera/lens_mm","value":32}]}. Change only fields needed to resolve ALL prior_render_feedback together. The existing plan is provided as current_plan. Use JSON pointer paths for scene objects, character positions or cues, camera position/target/lens, moves, object_scale_moves, lighting, continuity or the /scene_read image interpretation when rendered evidence disproves it. Keep shot IDs, shot count, shot durations, cut order and declared visible actors intact. For group framing, widen the lens or move back to protect both sides before panning. To remove an unwanted scene object, use {"op":"remove","path":"/scene/objects/INDEX"}; do not replace it with a duplicate or hide it as a giant wall. Do not return a full replacement plan.'
    selection_path = work_dir / 'previs_final_selection.json'
    if selection_path.is_file() and _host_ready(work_dir / 'whitebox_cuts.mp4'):
        selected = json.loads(selection_path.read_text(encoding='utf-8'))
        approved_anchor = work_dir / 'initial_first_frame' / 'manifest.json'
        if approved_anchor.is_file() and selected.get('status') in ('accepted', 'best_effort'):
            anchor_manifest = json.loads(approved_anchor.read_text(encoding='utf-8'))
            bindings = anchor_manifest.get('source_bindings') or {}
            selected_video = work_dir / 'whitebox_cuts.mp4'
            if anchor_manifest.get('status') == 'approved' and bindings.get(str(selected_video.resolve())) == hashlib.sha256(selected_video.read_bytes()).hexdigest() and all((Path(path).is_file() and hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest for path, digest in bindings.items() if Path(path) != selection_path.resolve())):
                return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
        if selected.get('selection_key') == _previs_selection_key(prompt, reference, model, candidates, follow_frame, character_images, {'world_state': inputs.get('world_state_context'), 'scene_understanding': existing_scene_read, 'entity_reference_bindings': inputs.get('entity_reference_bindings')}):
            return prompt
    facts = {'final_video_prompt': prompt, 'scene_id': scene.id, 'scene_setting': scene.setting, 'duration_s': duration, 'narrative_edge': [type(edge).__name__ for edge in shot.resolved_inputs or []], 'base_scene': base, 'base_scene_understanding': existing_scene_read, 'scene_memory': scene_memory, 'world_state_context': inputs.get('world_state_context'), 'entity_reference_bindings': inputs.get('entity_reference_bindings') or [], 'entity_state_catalog': [{'entity_id': entity.id, 'description': entity.description, 'declared_states': entity.states, 'current_shot_state': (shot.entity_state or {}).get(entity.id)} for entity in inputs['film'].entities], 'follow_from_video': inputs.get('follow_from_video'), 'follow_last_frame': str(follow_frame) if follow_frame else None, 'earlier_state_snapshots': candidates, 'prior_render_feedback': (work_dir / 'previs_feedback.txt').read_text(encoding='utf-8') if (work_dir / 'previs_feedback.txt').is_file() else None}
    if revision_patch:
        facts['current_plan'] = current_plan
    reference_hash = hashlib.sha256(reference.read_bytes()).hexdigest() if reference else None
    images = [str(path) for path in (reference, follow_frame, *character_images) if path is not None]
    facts['image_order'] = (['location plate'] if reference else []) + (['previous finalized shot last frame'] if follow_frame else []) + [f'character-state reference: {label}' for label in character_image_labels]

    def signature() -> str:
        from tools.blender.validation import _digest as _local_digest
        return _local_digest({'facts': facts, 'system': system, 'model': model, 'reference_sha256': reference_hash, 'character_image_sha256': [hashlib.sha256(path.read_bytes()).hexdigest() for path in character_images], 'follow_frame_sha256': hashlib.sha256(follow_frame.read_bytes()).hexdigest() if follow_frame else None})
    fingerprint = signature()
    source_path = work_dir / 'previs_plan.source.json'
    if plan_path.is_file() and source_path.is_file():
        if json.loads(source_path.read_text()).get('fingerprint') == fingerprint:
            try:
                cached = _local_validate_previs_plan(json.loads(plan_path.read_text()), duration=duration, base_scene=base, candidates=candidates, entity_ids={e.id for e in inputs['film'].entities})
                if reference is not None:
                    cached.setdefault('scene_read', existing_scene_read)
                    _local_validate_scene_read(cached)
                _local_check_camera_coverage(cached, prompt)
            except (KeyError, ValueError, TypeError, json.JSONDecodeError):
                pass
            else:
                if reference is not None:
                    _state_io_write_json_atomic(scene_read_path, cached['scene_read'])
                (work_dir / 'previs_planning_prompt.txt').write_text(prompt, encoding='utf-8')
                return prompt
    recovery_path = work_dir / 'previs_recovery_candidate.json'
    recovery = json.loads(recovery_path.read_text(encoding='utf-8')) if recovery_path.is_file() else {}
    if recovery.get('fingerprint') == fingerprint and isinstance(recovery.get('candidate'), dict):
        response = recovery['candidate']
    else:
        user = json.dumps(facts, ensure_ascii=False, indent=2)
        from vol.context import author_evidence
        source_images, source_instruction = author_evidence(inputs, 'whitebox')
        images = [*images, *source_images]
        user += source_instruction
        before = ct.get_summary()
        started = time.monotonic()
        try:
            if images:
                raw = ctx.vlm(user, images, system_prompt=system, model=model, max_tokens=12000, temperature=0.2)
            else:
                raw = ctx.llm(system, user, model=model, max_tokens=12000)
        except Exception:
            _local_record_previs_usage(work_dir, stage='previs-plan', model=model, started=started, before=before, status='request_failed')
            raise
        _local_record_previs_usage(work_dir, stage='previs-plan', model=model, started=started, before=before, status='returned')
        response = _local_json_response(raw)
        _state_io_write_json_atomic(recovery_path, {'fingerprint': fingerprint, 'candidate': response})
    repair_note = ''
    for repair_index in range(6):
        try:
            candidate = _local_apply_previs_patch(current_plan, response) if revision_patch else response
            plan = _local_validate_previs_plan(candidate, duration=duration, base_scene=base, candidates=candidates, entity_ids={e.id for e in inputs['film'].entities})
            if reference is not None:
                plan.setdefault('scene_read', existing_scene_read)
                _local_validate_scene_read(plan)
            _local_check_camera_coverage(plan, prompt)
            break
        except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
            _state_io_write_json_atomic(work_dir / 'previs_invalid_candidate.json', {'candidate': response, 'validation_error': str(exc), 'repair_index': repair_index})
            if repair_index == 5:
                raise ValueError(f'previs-plan failed validation after five format/blocking repairs: {exc}') from exc
            patch_repair = not revision_patch and 'whitebox collisions' in str(exc)
            repair_system = system + '\n\nVALIDATION REPAIR: Return only a small JSON patch {"changes":[{"path":"/characters/0/start_xy","value":[0,0]}]} to fix the reported validation error. Use complete JSON paths such as /shots/0/camera/start, not /camera/start. A character may name up to six intentional support or carried props in /characters/0/contact_objects; this exempts only those named objects from actor collision checks. For a seated or elevated actor, include every touching part of the seat, cushion, dais or back in that list, and set /characters/0/height_offset to the physical support height in meters. Keep the actor visibly above the support and preserve the intended scene relationship. The paths and replacement values must be grounded in the supplied previous plan. Adjust actor paths, obstructing objects, or camera clearance as needed. If an actor\'s support intersects an adjacent solid wall, move the support and actor or reshape the wall together; moving only the actor within that wall will not fix the error. Preserve story, scene depth, identities, take count, cut order and duration. Return the patch only.' if patch_repair else system + '\n\nVALIDATION REPAIR: Correct the JSON patch to pass the executable schema and blocking check. If replacing a scene object changes its name, update scene_read.landmarks.object_names in the same patch, or retain the original name while changing geometry. A valid patch can replace /scene_read as a whole. Return only a corrected changes patch.' if revision_patch else system + '\n\nVALIDATION REPAIR: Correct the supplied full JSON to pass the executable schema check. Preserve the story, scene depth, identities, takes and duration. Return the complete corrected JSON only.'
            repair_user = json.dumps({'validation_error': str(exc), 'previous_patch_error': repair_note or None, 'previous_response': response, 'original_facts': facts if revision_patch else None}, ensure_ascii=False)
            before = ct.get_summary()
            started = time.monotonic()
            raw = ctx.llm(repair_system, repair_user, model=inputs.get('llm_model') or model, max_tokens=3500 if patch_repair or revision_patch else 12000)
            _local_record_previs_usage(work_dir, stage='previs-plan-validation-repair', model=inputs.get('llm_model') or model, started=started, before=before, status='returned')
            repaired = _local_json_response(raw)
            if revision_patch:
                response = _local_merge_previs_patches(response, repaired)
            elif patch_repair:
                try:
                    response = _local_apply_previs_patch(response, repaired)
                    repair_note = ''
                except (KeyError, ValueError, TypeError, IndexError) as patch_exc:
                    repair_note = str(patch_exc)
            else:
                response = repaired
            _state_io_write_json_atomic(recovery_path, {'fingerprint': fingerprint, 'candidate': response})
    if base is None:
        base_path.write_text(json.dumps(plan['scene'], ensure_ascii=False, indent=2), encoding='utf-8')
        _state_io_write_json_atomic(scene_dir / 'scene_base.owner.json', {'shot_id': shot.id})
        facts['base_scene'] = plan['scene']
        facts['base_scene_understanding'] = plan.get('scene_read')
    if reference is not None:
        _state_io_write_json_atomic(scene_read_path, plan['scene_read'])
        facts['base_scene_understanding'] = plan['scene_read']
    fingerprint = signature()
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    if revision_patch:
        _state_io_write_json_atomic(work_dir / 'previs_revision_patch.json', response)
    source_path.write_text(json.dumps({'fingerprint': fingerprint}, indent=2), encoding='utf-8')
    (work_dir / 'previs_planning_prompt.txt').write_text(prompt, encoding='utf-8')
    return prompt


def _tool_accept_first_frame(inputs: dict, ctx: 'tool_ext_ToolContext'):
    from tools.review.acceptance import record_first_frame_acceptance
    return record_first_frame_acceptance(inputs['run_dir'], inputs['work_dir'], inputs['reference'], inputs['review_path'], inputs['authorization'])
import subprocess
from tools.stage_resources import resource_stage

@resource_stage('blender')
def inspect_saved_source(work):
    from tools.model_call.tool import sha as _learning_sha
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender_render import BLENDER_BIN
    work = Path(work).resolve()
    blend = work / 'whitebox.blend'
    plan_path = work / 'previs_plan.json'
    cuts_path = work / 'cuts.json'
    folder = work / 'source_measurements'
    folder.mkdir(exist_ok=True)
    output = folder / 'actual_camera_geometry.json'
    bindings = {str(p): _learning_sha(p) for p in (blend, plan_path, cuts_path, work / 'whitebox_cuts.mp4')}
    if output.exists():
        saved = json.loads(output.read_text())
        if saved.get('source_bindings') != bindings:
            raise ValueError('Measured source changed; preserve the prior measurements before observing another source')
        return saved
    script = "import bpy,json\nfrom pathlib import Path\nfrom mathutils import Vector\nfrom bpy_extras.object_utils import world_to_camera_view\nscene=bpy.context.scene\nplan=json.loads(Path(PLAN).read_text());cuts=json.loads(Path(CUTS).read_text())\nrows=[]\nfor take,cut in zip(plan['shots'],cuts):\n for frame in sorted({cut['start_frame'],cut['end_frame'],*range(cut['start_frame'],cut['end_frame']+1,4)}):\n  scene.frame_set(frame);bpy.context.view_layer.update();graph=bpy.context.evaluated_depsgraph_get()\n  camera=scene.objects[take['camera_object']].evaluated_get(graph);cm=camera.matrix_world\n  axis=cm.to_quaternion()@Vector((0,0,-1));right=cm.to_quaternion()@Vector((1,0,0))\n  rays=[]\n  if frame==cut['start_frame']:\n   frustum=camera.data.view_frame(scene=scene)\n   x0,x1=min(v.x for v in frustum),max(v.x for v in frustum)\n   y0,y1=min(v.y for v in frustum),max(v.y for v in frustum)\n   for v in (.2,.5,.8):\n    for u in (.1,.3,.5,.7,.9):\n     direction=cm.to_quaternion()@Vector((x0+u*(x1-x0),y0+v*(y1-y0),frustum[0].z))\n     hit,point,normal,index,obj,matrix=scene.ray_cast(graph,cm.translation,direction.normalized(),distance=1000)\n     rays.append({'normalized_xy_bottom_origin':[u,v],'hit_object':obj.name if hit else None,'hit_point':list(point) if hit else None})\n  actors=[]\n  for actor in plan['characters']:\n   root=scene.objects[actor['root_object']];evaluated=root.evaluated_get(graph);p=evaluated.matrix_world.translation.copy()\n   world_points=[o.evaluated_get(graph).matrix_world@Vector(corner) for o in [root,*root.children_recursive] if o.type=='MESH' for corner in o.evaluated_get(graph).bound_box]\n   projections={}\n   z0=min(v.z for v in world_points)-p.z if world_points else 0\n   z1=max(v.z for v in world_points)-p.z if world_points else 0\n   for height in sorted({z0+(z1-z0)*fraction for fraction in (0,.25,.5,.75,1)}):\n    q=world_to_camera_view(scene,camera,p+Vector((0,0,height)))\n    projections[str(height)]=[round(v,5) for v in q]\n   mesh_projected=[world_to_camera_view(scene,camera,v) for v in world_points]\n   projected_bounds={axis_name:[min(v[axis_index] for v in mesh_projected),max(v[axis_index] for v in mesh_projected)] for axis_index,axis_name in enumerate(['x','y','depth'])} if mesh_projected else None\n   front_vectors=[]\n   for o in root.children_recursive:\n    if o.type!='MESH':continue\n    normal_matrix=o.matrix_world.to_3x3().inverted().transposed()\n    for polygon in o.data.polygons:\n     if polygon.material_index>=len(o.material_slots):continue\n     material=o.material_slots[polygon.material_index].material\n     name=material.name.lower() if material else ''\n     if ('front' in name or 'face' in name) and not ('back' in name or 'rear' in name):\n      front_vectors.append((normal_matrix@polygon.normal)*polygon.area)\n   front=sum(front_vectors,Vector()) if front_vectors else None\n   if front is not None and front.length>1e-8:front.normalize()\n   else:front=None\n   toward=cm.translation-p;toward.z=0\n   if toward.length:toward.normalize()\n   scene.frame_set(min(frame+1,scene.frame_end));bpy.context.view_layer.update()\n   future=root.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.translation.copy()\n   delta=future-p\n   scene.frame_set(frame);bpy.context.view_layer.update()\n   travel=delta.normalized() if delta.length>1e-8 else None\n   actors.append({'id':actor['id'],'root_position':list(p),'root_world_matrix':[list(r) for r in evaluated.matrix_world],\n    'measured_next_frame_delta':list(delta),'travel_dot_optical_axis':travel.dot(axis) if travel else None,\n    'travel_dot_screen_right':travel.dot(right) if travel else None,\n    'semantic_material_front_world':list(front) if front else None,\n    'semantic_front_dot_camera_horizontal':front.dot(toward) if front else None,\n    'front_evidence_property':root.get('front_evidence'),'height_above_root_projections':projections,\n    'actual_mesh_projected_bounds':projected_bounds,\n    'actual_mesh_world_z_bounds':[min(v.z for v in world_points),max(v.z for v in world_points)] if world_points else None})\n  rows.append({'take':take['id'],'frame':frame,'time_s':(frame-1)/(scene.render.fps/scene.render.fps_base),'camera':camera.name,\n   'opening_screen_ray_hits':rays,\n   'camera_position':list(cm.translation),'optical_axis':list(axis),'screen_right_axis':list(right),\n   'lens_mm':camera.data.lens,'actors':actors})\nPath(OUTPUT).write_text(json.dumps({'samples':rows,'saved_source':False},indent=2))\n"
    script = script.replace('PLAN', repr(str(plan_path))).replace('CUTS', repr(str(cuts_path))).replace('OUTPUT', repr(str(output)))
    script_path = folder / 'read_only_observer.py'
    script_path.write_text(script)
    with (folder / 'observer.log').open('w') as log:
        subprocess.run([str(BLENDER_BIN), '-b', '--factory-startup', str(blend), '--python-exit-code', '1', '--python', str(script_path)], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    if any((_learning_sha(Path(p)) != digest for p, digest in bindings.items())):
        raise RuntimeError('Read-only observer changed a frozen source')
    record = json.loads(output.read_text())
    record.update(source_bindings=bindings, explanation='Actual saved-source transforms. Height marks are meters above root, not articulated anatomy. Semantic material normals indicate authored forward sectors, not visible facial performance.')
    _state_io_write_json_atomic(output, record)
    return record
import datetime
import os




import re
from typing import Optional

from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT

def _tool_previs_source_measure(inputs: dict, ctx: 'tool_ext_ToolContext'):
    """Read frozen Blender transforms/projections without authoring or saving."""
    from tools.registry import _require_text as _host_require_text
    from tools.blender.tool import inspect_saved_source
    return inspect_saved_source(_host_require_text(inputs, 'work_dir', 'previs-source-measure'))


def configure_continuity(inputs, ctx):
    from tools.blender.continuity import prepare_policy
    root = inputs.get('run_dir') or inputs.get('out_dir')
    if not root:
        raise ValueError('Continuity configuration requires a run directory')
    prepare_policy(Path(root), skill_text=inputs.get('skill_text'))
    return {'configured': True}
