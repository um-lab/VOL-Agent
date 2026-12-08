"""Review tool implementation."""
from __future__ import annotations
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import time
import math
import subprocess
from tools.stage_resources import resource_stage
import token_tracker as ct
from tools.registry import ToolContext as _host_ToolContext

@resource_stage('blender')
def _tool_previs_render(inputs: dict, ctx: _host_ToolContext) -> str:
    from tools.blender.continuity import _candidate_states as _local_candidate_states
    from tools.blender.continuity import _shot_context as _local_shot_context
    from tools.blender.continuity import _write_scene_and_shot_memories as _local_write_scene_and_shot_memories
    from tools.blender.tool import _recoverable_unreviewed_renders as _local_recoverable_unreviewed_renders
    from tools.blender.tool import _verified_resume_pin as _local_verified_resume_pin
    from tools.blender.validation import _digest as _local_digest
    from tools.blender.validation import _previs_duration as _local_previs_duration
    from tools.blender.validation import _record_previs_usage as _local_record_previs_usage
    from tools.blender.validation import _shot_frame_counts as _local_shot_frame_counts
    from tools.blender.validation import validate_previs_plan as _local_validate_previs_plan
    from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    prompt = _host_require_text(inputs, 'user_input', 'previs-render')
    shot, _, scene_dir, work_dir = _local_shot_context(inputs, ctx)
    if inputs.get('recover_unreviewed_render') and _local_recoverable_unreviewed_renders(work_dir):
        return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
    if _local_verified_resume_pin(work_dir):
        return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
    duration = _local_previs_duration(inputs.get('duration') or shot.resolved_duration or 8, max_seconds=300)
    plan_path = work_dir / 'previs_plan.json'
    if not plan_path.is_file():
        raise FileNotFoundError(f'previs-render requires {plan_path}')
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    if plan.get('execution_mode') == 'python':
        from tools.blender.execution import render_python
        return render_python(inputs, ctx)
    frame_counts = _local_shot_frame_counts(plan['shots'], duration=duration)
    if abs(sum((float(s['duration_s']) for s in plan['shots'])) - duration) > 0.01:
        raise ValueError('whitebox plan duration differs from requested video duration')
    planning_prompt = work_dir / 'previs_planning_prompt.txt'
    if planning_prompt.read_text(encoding='utf-8').strip() != prompt.strip():
        raise ValueError('whitebox plan and final video prompt differ; replan first')
    scene_spec = json.loads((scene_dir / 'scene_base.json').read_text(encoding='utf-8'))
    plan['scene'] = scene_spec
    _local_validate_previs_plan(plan, duration=duration, base_scene=scene_spec, candidates=_local_candidate_states(inputs['film'], shot, scene_dir), entity_ids={e.id for e in inputs['film'].entities})
    continuity = plan['continuity']
    source_blend = None
    if continuity['mode'] != 'fresh':
        source_state = scene_dir / 'states' / f"{continuity['source_shot_id']}.json"
        if not source_state.is_file():
            raise FileNotFoundError(f'continuity source missing: {source_state}')
        source_blend = json.loads(source_state.read_text())['state_blend']
        if not Path(source_blend).is_file():
            raise FileNotFoundError(f'continuity Blender state missing: {source_blend}')
    scene_script = _paths_PROJECT_ROOT / 'tools/vol_previs_scene.py'
    fingerprint = _local_digest({'plan': plan, 'frame_counts': frame_counts, 'builder_sha256': hashlib.sha256(scene_script.read_bytes()).hexdigest(), 'source_blend_sha256': hashlib.sha256(Path(source_blend).read_bytes()).hexdigest() if source_blend else None})
    video = work_dir / 'whitebox_cuts.mp4'
    render_source = work_dir / 'previs_render.source.json'
    if _host_ready(video) and render_source.is_file():
        if json.loads(render_source.read_text()).get('fingerprint') == fingerprint:
            memory_path = scene_dir / 'shot_memories' / f'{shot.id}.json'
            state_path = scene_dir / 'states' / f'{shot.id}.json'
            if not memory_path.is_file() and state_path.is_file():
                state_snapshot = json.loads(state_path.read_text(encoding='utf-8'))
                reference = inputs.get('reference_image')
                reference = Path(reference) if reference and Path(reference).is_file() else None
                _local_write_scene_and_shot_memories(shot=shot, scene_dir=scene_dir, work_dir=work_dir, reference=reference, plan=plan, render_result={'end_positions': state_snapshot['end_positions'], 'end_poses': state_snapshot.get('end_poses') or {}, 'end_scales': state_snapshot.get('end_scales') or {}, 'state_blend_path': state_snapshot['state_blend']}, video=video, entity_reference_bindings=inputs.get('entity_reference_bindings'))
            return prompt
    from tools.blender_render import BLENDER_BIN
    from tools.blender_render import render_video
    import tools.blender_render as bridge
    code = f"VOL_PLAN_PATH = {str(plan_path)!r}\nVOL_OUTPUT_DIR = {str(work_dir)!r}\nVOL_BASE_PATH = {str(scene_dir / 'scene_base.blend')!r}\nVOL_SOURCE_BLEND_PATH = {source_blend!r}\nVOL_FPS = {12!r}\nVOL_SHOT_FRAMES = {frame_counts!r}\n" + scene_script.read_text(encoding='utf-8')
    frames = sum(frame_counts)
    from tools.blender_remote import RemoteBlender
    from tools.blender_remote import endpoint
    from tools.blender_remote import execute_remote_program
    mcp_host, mcp_port = endpoint(port=inputs.get('blender_mcp_port'))
    _state_io_write_json_atomic(work_dir / 'previs_invocation.json', {'mcp_host': mcp_host, 'mcp_port': mcp_port, 'mcp_request_type': 'execute', 'mcp_code_script': str(scene_script), 'plan_path': str(plan_path), 'output_dir': str(work_dir), 'base_blend': str(scene_dir / 'scene_base.blend'), 'source_blend': source_blend, 'fps': 12, 'shot_frames': frame_counts, 'blender_render_command': [str(BLENDER_BIN), '-b', str(work_dir / 'whitebox.blend'), '-o', str(work_dir / 'frames' / 'frame_'), '-F', 'PNG', '-a'], 'ffmpeg_command': ['ffmpeg', '-y', '-framerate', '12', '-i', str(work_dir / 'frames' / 'frame_%04d.png'), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '20', str(video)]})
    before = ct.get_summary()
    started = time.monotonic()
    try:
        if RemoteBlender(port=mcp_port).remote:
            result = execute_remote_program(code, [work_dir / 'whitebox.blend', work_dir / 'end_state.blend', work_dir / 'cuts.json', scene_dir / 'scene_base.blend'], port=mcp_port)
        else:
            result = bridge.execute_blender_mcp(code, port=mcp_port, timeout=180)
    except Exception as exc:
        _local_record_previs_usage(work_dir, stage='blender-mcp', model='local-blender', started=started, before=before, status='failed')
        if 'No declared actor is visible' in str(exc) or 'Declared actors not visible' in str(exc):
            (work_dir / 'previs_feedback.txt').write_text(str(exc)[-1200:], encoding='utf-8')
        raise
    _local_record_previs_usage(work_dir, stage='blender-mcp', model='local-blender', started=started, before=before, status='returned')
    blend = Path(result['blend_path'])
    if not blend.is_file():
        raise RuntimeError('Blender MCP did not save the whitebox .blend')
    if not Path(result['state_blend_path']).is_file():
        raise RuntimeError('Blender MCP did not save the end-state .blend')
    if int(result['frames']) != frames or len(result['camera_cuts']) != len(plan['shots']):
        raise RuntimeError('whitebox frame or cut count differs from the plan')
    for stale in (work_dir / 'frames').glob('frame_*.png'):
        stale.unlink()
    before = ct.get_summary()
    started = time.monotonic()
    try:
        rendered = render_video(blend, work_dir, fps=12, frames=frames)
    except Exception:
        _local_record_previs_usage(work_dir, stage='blender-cli-ffmpeg', model='local-render', started=started, before=before, status='failed')
        raise
    _local_record_previs_usage(work_dir, stage='blender-cli-ffmpeg', model='local-render', started=started, before=before, status='returned')
    if not _host_ready(rendered):
        raise RuntimeError('Blender render returned no whitebox MP4')
    reference = inputs.get('reference_image')
    reference = Path(reference) if reference and Path(reference).is_file() else None
    _local_write_scene_and_shot_memories(shot=shot, scene_dir=scene_dir, work_dir=work_dir, reference=reference, plan=plan, render_result=result, video=rendered, entity_reference_bindings=inputs.get('entity_reference_bindings'))
    state_dir = scene_dir / 'states'
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / f'{shot.id}.json').write_text(json.dumps({'shot_id': shot.id, 'end_positions': result['end_positions'], 'end_poses': result.get('end_poses') or {}, 'end_scales': result.get('end_scales') or {}, 'entity_positions': json.loads((work_dir / 'shot_memory.json').read_text(encoding='utf-8'))['entity_end_positions'], 'state_blend': result['state_blend_path'], 'beat': shot.beat, 'final_video_prompt': prompt, 'carried_facts': plan['continuity'].get('carried_facts') or [], 'source_shot_id': plan['continuity'].get('source_shot_id')}, ensure_ascii=False, indent=2), encoding='utf-8')
    render_source.write_text(json.dumps({'fingerprint': fingerprint}, indent=2), encoding='utf-8')
    return prompt

def _previs_review_frames(work_dir: Path, attempt_dir: Path) -> list[tuple[Path, str]]:
    """Decode the reviewed MP4 itself, including on resume after a prior restore."""
    from tools.registry import _ready as _host_ready
    plan = json.loads((work_dir / 'previs_plan.json').read_text()) if (work_dir / 'previs_plan.json').is_file() else {}
    fps = int(plan.get('fps', 12))
    cuts = json.loads((work_dir / 'cuts.json').read_text(encoding='utf-8'))
    base_frames: set[int] = set()
    for cut in cuts:
        first, last = (int(cut['start_frame']), int(cut['end_frame']))
        base_frames.update((first, (first + last) // 2, last))
    max_frame = max((int(cut['end_frame']) for cut in cuts))
    phase_frames: set[int] = set()
    planning_prompt = work_dir / 'previs_planning_prompt.txt'
    if planning_prompt.is_file():
        timing = re.findall('(?m)^\\s*(\\d+(?:\\.\\d+)?)s\\s*-\\s*(\\d+(?:\\.\\d+)?)s\\s*:', planning_prompt.read_text(encoding='utf-8'), flags=re.IGNORECASE)
        for _, end_s in timing[:-1]:
            boundary = max(1, min(max_frame, round(float(end_s) * fps) + 1))
            phase_frames.update((max(1, boundary - 1), boundary))
    if len(base_frames) >= 12:
        chosen = sorted(base_frames)
        if len(chosen) > 12:
            chosen = [chosen[round(i * (len(chosen) - 1) / 11)] for i in range(12)]
    else:
        extra = sorted(phase_frames - base_frames)
        room = 12 - len(base_frames)
        if len(extra) > room:
            extra = [extra[round(i * (len(extra) - 1) / (room - 1))] for i in range(room)] if room > 1 else extra[:room]
        chosen = sorted(base_frames | set(extra))
    samples = []
    for frame in chosen:
        cut = next((c for c in cuts if int(c['start_frame']) <= frame <= int(c['end_frame'])))
        samples.append((frame, f"{cut['shot']} at {(frame - 1) / fps:.2f}s"))
    result = []
    video = work_dir / 'whitebox_cuts.mp4'
    for index, (frame, label) in enumerate(samples, 1):
        target = attempt_dir / f'review_frame_{index:02d}.png'
        subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-ss', f'{(frame - 1) / fps:.6f}', '-i', str(video), '-frames:v', '1', str(target)], check=True, capture_output=True)
        if not _host_ready(target):
            raise RuntimeError(f'failed to extract whitebox review frame: {label}')
        result.append((target, label))
    return result

def _previs_camera_motion_facts(plan: dict) -> list[dict]:
    """Give the prompt writer measured camera motion, without choosing a style."""
    if plan.get('execution_mode') == 'python':
        return plan.get('measured_camera_motion', [])
    positions = {actor['id']: list(actor['start_xy']) for actor in plan.get('characters', [])}
    facts = []
    for shot in plan['shots']:
        camera = shot['camera']
        visible = [aid for aid in shot.get('visible_actors', positions) if aid in positions]
        center = [sum((positions[aid][axis] for aid in visible)) / len(visible) for axis in (0, 1)] if visible else None
        distance_start = math.dist(camera['start'][:2], center) if center else None
        distance_end = math.dist(camera['end'][:2], center) if center else None
        facts.append({'take': shot['id'], 'camera_horizontal_travel_m': round(math.dist(camera['start'][:2], camera['end'][:2]), 2), 'distance_to_opening_actor_group_start_m': round(distance_start, 2) if distance_start is not None else None, 'distance_to_opening_actor_group_end_m': round(distance_end, 2) if distance_end is not None else None, 'aim_changes': camera['target_start'] != camera['target_end'], 'motion_end_s': camera.get('motion_end_s', shot['duration_s'])})
        for move in shot.get('moves', []):
            positions[move['actor']] = list(move['end_xy'])
    return facts

def _previs_attempt_artifacts(work_dir: Path, scene_dir: Path, shot_id: str, attempt_dir: Path, *, rendered: bool) -> None:
    attempt_dir.mkdir(parents=True, exist_ok=True)
    names = ['previs_plan.json', 'previs_plan.source.json', 'previs_planning_prompt.txt', 'previs_revision_patch.json', 'previs_feedback.txt', 'previs_invocation.json', 'previs_program.json', 'scene_interaction.json', 'shot_interaction.json', 'blender_observation.json', 'scene_candidate.blend', 'scene_candidate_objects.json', 'scene_understanding_candidate.json']
    if rendered:
        names += ['whitebox_cuts.mp4', 'whitebox.blend', 'end_state.blend', 'cuts.json', 'previs_render.source.json', 'shot_memory.json', 'whitebox_render_resolution.json']
    for name in names:
        source = work_dir / name
        if source.is_file():
            shutil.copy2(source, attempt_dir / name)
    for name in ('scene_base.json', 'scene_base.blend', 'scene_asset.json', 'scene_base.owner.json', 'scene_understanding.json', 'scene_memory.json', 'scene_objects.json'):
        source = scene_dir / name
        if source.is_file():
            shutil.copy2(source, attempt_dir / name)
    state = scene_dir / 'states' / f'{shot_id}.json'
    if rendered and state.is_file():
        shutil.copy2(state, attempt_dir / 'state.json')
    memory = scene_dir / 'shot_memories' / f'{shot_id}.json'
    if rendered and memory.is_file():
        shutil.copy2(memory, attempt_dir / 'shot_memory.scene.json')

def _restore_previs_attempt(work_dir: Path, scene_dir: Path, shot_id: str, attempt_dir: Path) -> None:
    for name in ('previs_plan.json', 'previs_plan.source.json', 'previs_planning_prompt.txt', 'whitebox_cuts.mp4', 'whitebox.blend', 'end_state.blend', 'cuts.json', 'previs_render.source.json', 'whitebox_render_resolution.json', 'shot_memory.json', 'previs_program.json', 'scene_interaction.json', 'shot_interaction.json', 'blender_observation.json', 'scene_candidate.blend', 'scene_candidate_objects.json', 'scene_understanding_candidate.json'):
        source = attempt_dir / name
        if source.is_file():
            shutil.copy2(source, work_dir / name)
        elif name.startswith('scene_candidate') or name in ('scene_understanding_candidate.json', 'whitebox_render_resolution.json'):
            (work_dir / name).unlink(missing_ok=True)
    for name in ('scene_base.json', 'scene_base.blend', 'scene_asset.json', 'scene_base.owner.json', 'scene_understanding.json', 'scene_memory.json', 'scene_objects.json'):
        source = attempt_dir / name
        if source.is_file():
            shutil.copy2(source, scene_dir / name)
    state = attempt_dir / 'state.json'
    if state.is_file():
        target = scene_dir / 'states' / f'{shot_id}.json'
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(state, target)
    memory = attempt_dir / 'shot_memory.scene.json'
    if memory.is_file():
        target = scene_dir / 'shot_memories' / f'{shot_id}.json'
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(memory, target)
    from tools.blender.assets import refresh_scene_asset
    refresh_scene_asset(scene_dir)

def _promote_previs_scene_candidate(work_dir: Path, scene_dir: Path, shot_id: str) -> None:
    """Commit a reviewed scene patch; keep the previous base for recovery."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    candidate = work_dir / 'scene_candidate.blend'
    if not candidate.is_file():
        return
    if any((path.stem != shot_id for path in (scene_dir / 'states').glob('*.json'))):
        raise ValueError('a shared scene with other shots cannot be revised')
    manifest = work_dir / 'scene_candidate_objects.json'
    if not manifest.is_file():
        raise ValueError('scene candidate has no object manifest')
    backup = scene_dir / 'scene_base_before_review'
    backup.mkdir(exist_ok=True)
    for name in ('scene_base.blend', 'scene_base.json', 'scene_asset.json', 'scene_objects.json', 'scene_understanding.json'):
        source = scene_dir / name
        if source.is_file():
            shutil.copy2(source, backup / name)
    staged = scene_dir / 'scene_base.reviewed.blend'
    shutil.copy2(candidate, staged)
    staged.replace(scene_dir / 'scene_base.blend')
    observation = json.loads(manifest.read_text(encoding='utf-8'))
    _state_io_write_json_atomic(scene_dir / 'scene_objects.json', observation)
    _state_io_write_json_atomic(scene_dir / 'scene_base.json', {'execution_mode': 'python', 'objects': observation['objects']})
    scene_read = work_dir / 'scene_understanding_candidate.json'
    if scene_read.is_file():
        _state_io_write_json_atomic(scene_dir / 'scene_understanding.json', json.loads(scene_read.read_text(encoding='utf-8')))
    from tools.blender.assets import refresh_scene_asset
    refresh_scene_asset(scene_dir)

def _validate_previs_review_schema(review):
    """Validate the flat review fields before cinema assessment or retry exit."""
    if not isinstance(review, dict):
        raise ValueError('previs review must be a JSON object')
    if review.get('decision') not in ('accept', 'revise'):
        raise ValueError('previs review decision must be accept or revise')
    required = ('scene_depth', 'scene_accuracy', 'characters', 'lighting', 'memory_follow', 'shot_grammar', 'timing')
    dimensions = review.get('dimensions')
    if not isinstance(dimensions, dict) or any((key not in dimensions for key in required)):
        raise ValueError('previs review dimensions must contain all seven flat numeric fields: ' + ', '.join(required))
    for key, value in [('score', review.get('score'))] + [('dimensions.' + key, dimensions[key]) for key in required]:
        if key == 'dimensions.memory_follow' and value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (not 0 <= value <= 10) or (not math.isfinite(value)):
            raise ValueError(f'previs review {key} must be a finite number from 0 to 10' + (' or null' if key == 'dimensions.memory_follow' else ''))

def _compact_review_evidence(evidence, images, labels):
    """Retain native video and every design/tail image; bound redundant stills/text."""
    sampled = [i for i, label in enumerate(labels) if label.startswith('WHITEBOX ')]
    chosen = {sampled[i] for i in {0, len(sampled) // 2, len(sampled) - 1}} if sampled else set()
    keep = [i for i in range(len(images)) if i not in sampled or i in chosen]
    compact = {key: evidence[key] for key in ('evidence_limits', 'video_order', 'planning_prompt', 'scene_setting', 'visual_evidence_rule', 'entity_reference_bindings', 'follow_from_video', 'round', 'remaining_modifications', 'source_scope_authorization') if key in evidence}
    claimed = evidence.get('whitebox_plan_claims_to_verify') or {}
    compact['whitebox_plan_claims_to_verify'] = {'continuity': claimed.get('continuity'), 'author_execution_evidence': claimed.get('author_execution_evidence'), 'photography_measurements': claimed.get('photography_measurements'), 'shots': [{key: take.get(key) for key in ('id', 'duration_s', 'visible_actors', 'events')} for take in claimed.get('shots', [])]}
    compact['image_order'] = [labels[i] for i in keep]
    compact['review_context_note'] = 'Same complete native MP4, complete design/tail image roster and unchanged review rubric. Repeated source inventories, previous verdicts and redundant supplemental stills omitted for a rate-limited retry. Assess this actual candidate independently; the video remains authoritative.'
    return (compact, [images[i] for i in keep], [labels[i] for i in keep])

def _whitebox_review_contract(inputs, ctx, shot, scene, prompt, reference, follow_frame, character_images):
    from tools.blender.validation import _digest as _local_digest
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import _tool_system_prompt as _host_tool_system_prompt
    from tools.blender.review import DURATION_REASONING_CONTRACT as _previs_cinema_DURATION_REASONING_CONTRACT
    from tools.blender.review import REVIEW_CONTRACT as _previs_cinema_REVIEW_CONTRACT
    from tools.blender.review import whitebox_review_scope as _previs_cinema_whitebox_review_scope
    from tools.review.director import has_director_style
    from tools.review.director import STYLE_REVIEW_CONTRACT
    from tools.review.director import reference_review_context
    director_style_required = has_director_style(inputs)
    director_contract = _local_digest({'skills': inputs.get('skill_text'), 'contract': STYLE_REVIEW_CONTRACT, 'source_evidence': inputs.get('director_reference_evidence')}) if director_style_required else None
    from tools.blender.prompts import review_guide_text
    system = _host_compose_system(_host_tool_system_prompt('previs-refine'), review_guide_text(inputs)) + _previs_cinema_REVIEW_CONTRACT
    if director_style_required:
        system += STYLE_REVIEW_CONTRACT + reference_review_context(inputs, 'whitebox')
    from tools.blender.planning import director_camera_brief
    from tools.blender.planning import CAMERA_BRIEF_CONTRACT
    camera_brief = director_camera_brief(inputs, ctx, shot)
    if camera_brief:
        system += CAMERA_BRIEF_CONTRACT + '\nACTUAL CAMERA BRIEF SHA256 ' + hashlib.sha256(json.dumps(camera_brief, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    review_context_key = _local_digest({'system': system, 'viewing_goal': prompt, 'reasoning': _previs_cinema_DURATION_REASONING_CONTRACT})
    from tools.blender.planning import review_contract_key
    stable_review_key = review_contract_key(shot={key: getattr(shot, key, None) for key in ('id', 'beat', 'video_prompt', 'duration', 'on_screen', 'entities', 'cinematography')}, scene={key: getattr(scene, key, None) for key in ('id', 'setting')}, system=system, reasoning=_previs_cinema_DURATION_REASONING_CONTRACT, media={'reference': hashlib.sha256(reference.read_bytes()).hexdigest() if reference else None, 'characters': [hashlib.sha256(path.read_bytes()).hexdigest() for path in character_images], 'follow': hashlib.sha256(follow_frame.read_bytes()).hexdigest() if follow_frame else None, 'incoming_continuity': _previs_cinema_whitebox_review_scope(inputs, shot)['incoming_continuity']}, director_contract=director_contract)
    return (system, camera_brief, review_context_key, stable_review_key, director_contract)


import copy
DURATION_REASONING_CONTRACT = '\nAudit material FACT/TIME/CONTINUITY contradictions in a visual duration review,\nusing text evidence only. Do not invent pixels or re-grade visual aesthetics.\nNumeric thresholds and director-style admission are already handled by their\nown validators. Do not reconsider those gates or compare their scores.\nPrior editing instructions and faults in earlier candidates are not evidence\nof faults in the current visual report.\nUse evaluated camera samples to distinguish changes in position, aim and lens.\nSampled transforms can clarify camera terminology. They cannot establish what\nthe viewer sees between samples or whether the shot works.\nA coherent medium tracking shot, action completion, deliberate hold, deceleration\nor settling can pass without new facts at every moment. first_read_s is not a\nrequired cut point. No earlier-cut alternative or unique-optimal-shot proof is required.\nIf an alternative is actually proposed, preserve the same story events and world\nclock: an earlier view sees then-current positions, not reset or future positions.\nAnother valid camera choice does not invalidate this one. Do not block acceptance\nfor absent comparisons, sparse prose, missing proxy micro-acting/audio, or merely\nbecause duration is marked unverified. Respect the visual report\'s evidence limits.\nOnly flag a material contradiction that changes the assessment; identify the\nconflicting visual-report evidence and its consequence. No fresh visual claims.\nTiming differences are material when they change the event order, a cut handoff,\nthe viewing duration, or whether a cue can be perceived.\nUse the authored take and any explicit_source_scope_authorization to identify the\nrequired coarse controls. A consequential visible interaction needs evidence of\napproach, contact and controlled motion. Fine anatomy and facial acting belong\nto the film. Base any finding on the visual report.\nUse the mounted review skill. Return concise JSON only:\n{"decision":"coherent|revise","blocking_issues":[\n {"take_id":"actual take id","reason":"material contradiction and consequence",\n  "revision_target":"specific assessment/control requiring reconsideration"}]}\ncoherent requires an empty blocking_issues list; revise requires concrete issues.\n'

def apply_duration_reasoning_review(review: dict, reasoning: dict, *, model: str) -> dict:
    """Keep native visual scores; block acceptance on a separate logic defect."""
    if not isinstance(reasoning, dict) or reasoning.get('decision') not in ('coherent', 'revise'):
        raise ValueError('duration reasoning needs coherent|revise decision')
    issues = reasoning.get('blocking_issues')
    if not isinstance(issues, list) or bool(issues) != (reasoning['decision'] == 'revise'):
        raise ValueError('duration reasoning decision and blocking issues disagree')
    ids = {t['id'] for t in review['cinema_review']['takes']}
    for item in issues:
        if not isinstance(item, dict) or item.get('take_id') not in ids or any((not isinstance(item.get(k), str) or not item[k].strip() for k in ('reason', 'revision_target'))):
            raise ValueError('duration reasoning needs a real take and concrete reason/target')
    result = copy.deepcopy(review)
    result['duration_reasoning_review'] = {'model': model, 'evidence': 'text_only_logic_audit', **reasoning}
    if issues:
        result['decision'] = 'revise'
        findings = [f"{i['take_id']} duration reasoning: {i['reason']}" for i in issues]
        result['cinema_review']['blocking_issues'].extend(findings)
        result['findings'] = list(result.get('findings') or []) + findings
        result['revision_prompt'] = (str(result.get('revision_prompt') or '') + ' Reconsider viewing choices: ' + '; '.join((i['revision_target'] for i in issues))).strip()
    return result
SHOT_REVIEW_PRIORITIES = "\nReview the actual shot choices and viewing rhythm against the raw story AND\nthe current user's revision goals before checking execution. An authored plan\nis the execution baseline, not proof of directing quality. A mechanically useful\nroute demo can still fail the cinematic review.\nThen check execution along these TWO axes:\n1. Camera: actual camera position/angle, shot size and crop, camera movement,\n   useful start/end compositions and continuity across declared cuts.\n2. Blocking: actor count, paths, facing, posture, essential interactions and\n   readable reactions. Check who controls a prop or support at each change.\nWatch the complete rendered whitebox video when supplied. Use timestamps and measured camera/actor states to locate problems; frame\nextraction is not required when native video input is supplied.\nA single opening frame cannot verify a trajectory or camera move. World\nmeasurements aid interpretation; pixels determine visibility.\nAssess geometry and light where they affect readability. Use proxy evidence\nfor key action phases and leave fine gait, facial acting and materials to the\nfinished shot. When an essential approach, contact or reaction is missing, cite\nthe affected time and viewing consequence in cinema_review.blocking_issues.\nAn unmarked oval/column has no visually identifiable face or back. Do not label\nit a back view solely because it lacks facial features. Reconcile the actual\ncamera/actor transforms with any declared, verifiable forward axis; otherwise\nreport facing as unverified. A lower-body envelope cropped at both frame edges\ndoes not prove the whole body is in shot: locate the ground, actual crop and\nprojected body-height range. These limits do not excuse wrong camera placement,\nmissing ground/contact area or unreadable framing.\nOne batch visual review per candidate; return all concrete issues together.\nRequest the smallest repair to the relevant camera, posture, path or contact\ncontrol. State the actual evidence modality.\n"
SOURCE_MOTION_SCOPE_CONTRACT = "\nUse the authored take, declared source scope and subject_motion to identify the\ncoarse controls that carry the beat. A volume proxy can show a route and posture.\nFor a decisive local interaction, use or check the visible proxy's reach,\nattachment and support through the action. For a reaction, check that its coarse\ndirection, posture or timing registers in the crop. Preserve frozen assets and\ninherited action phase. Mark deferred fine performance unverified and assess it\nin the finished film.\n"
REVIEW_CONTRACT = SHOT_REVIEW_PRIORITIES + '\nReview cinematic effectiveness AND execution fidelity. When an authoritative\nstoryboard supplies takes, crops, moves and cuts, use it to assess realization;\nindependently assess whether those choices and their durations serve the raw\nstory and current user goals. Do not silently change frozen coverage. Request\nexplicit coverage replanning when the proposed choices are weak, even if the\nevents and route are readable and correctly executed. A motion demo may be\nmechanically correct while the viewing experience is repetitive or inert.\nReview the viewing progression across the complete supplied sequence before\nscoring individual takes. Locate where gaze, current action phase, planned sound,\nspatial relationships or a purposeful hold hands attention to the next view.\nAssess sustained travel and holds in the whole sequence, regardless of crop or\ncamera behavior. Medium tracking may preserve companionship, body state, spatial\nrelationships and action momentum; slowing, stopping and settling can supply rhythm.\nHolds may allow registration, confirmation, waiting or release. No constant stream\nof new information, mandatory earlier cut or proof of unique necessity is required.\nFlag actual attention loss, unintended dead time, repeated action or unreadable\nimportant beats with timestamps and consequences. An optional alternative must\nretain story events and the world clock; another valid view does not disqualify\nthis one. Weigh fragmentation from extra cuts as well as excessive holding.\nDo not infer unrendered acting/sound. Separate proxy evidence limits from actual\ncamera/timing defects: unverified fine acting alone is not a reason to replan.\nUse attention/cut_and_sound/findings and duration_review; no extra visual review call.\nAn intentional ellipsis or montage is not automatically broken continuity.\nFlag unrelated framing, repeated discovery, reset performance, background\ncompetition or decorative camera motion with no viewing payoff. Static takes\nand continuous shots can develop through staging or attention changes; do not\nreward close-up count, camera variety or color similarity alone. Use existing\nattention, movement, cut_and_sound, duration_review and timing fields; no new scores or review calls.\nReturn cinema_review alongside the ordinary review:\n{"score": 0, "blocking_issues": ["concrete directing defect"],\n "evidence_limits": {"audio": "use supplied evidence_limits value",\n  "fine_facial_performance": "unverified_from_proxy_stills",\n  "continuous_motion": "use supplied evidence_limits value"}, "takes": [\n {"id": "actual take id", "at_s": [0.0, 1.0],\n  "framing": "actual crop, subject scale, perspective and background competition",\n  "attention": "what viewers look at first, its change and emotional/information payoff",\n  "movement": "measured/visible camera behavior and why moving or holding serves this beat",\n  "cut_and_sound": "cut motivation, axis/eyeline and planned sound cue/bridge"}]}\nFor EVERY take return duration_review with first_read_s (numeric in-take time),\ncontinuation_basis (observed duration function or concrete defect), and\nverdict: justified|redundant|unverified. first_read_s does not imply departure.\nOnly when an alternative is actually compared supply earlier_departure_s (an\nin-take time before the end), alternative_same_events and loss_if_switching_earlier.\nOtherwise omit these three fields or use null; do not invent a cut to fill a form.\nA reasonable tracking shot or hold can be justified without this comparison.\nredundant means a supported visible defect. unverified records evidence limits\nand is not an automatic rejection; critical missing source-control evidence or\nvisible defects must separately be identified in blocking_issues with consequences.\nCover EVERY declared take with at least two evidence timestamps inside\nthat take. With a full video, timestamps may come from anywhere in that video;\nwith stills only, cite supplied sample timestamps. Cite visible evidence,\ndistinguish intended audio from rendered audio.\nSilent still frames cannot verify dialogue delivery, a sound bridge, emotional\nmicro-expression, or focus pulls. Report these as unverified intent. Do not call\nthe dialogue bridge \'smooth\' or acoustically matched as an observed fact. Every\ncut_and_sound field must explicitly mark sound as planned/intended/unverified;\nevidence_limits must exactly match the supplied evidence_limits facts. A silent\nwhitebox MP4 does not verify intended sound. Full video input permits temporal\nreview; it does not prove frame-by-frame exhaustive verification.\nDo not call\na crisp background \'blurred\' because the plan requested blur. Do not reward the\nsame invented performance with higher timing/attention scores. A blocking or\ngaze change may be judged only when the compared frames actually show it.\nAssess whether the important reaction/contact/reveal has readable scale and time;\nwhether empty space, bright geometry, incidental extras or props compete with it;\nwhether perspective, headroom, lookroom and axis support the relationship; whether\nthe hold/move/cut supports information, tension, companionship, action momentum or settling;\nknown travel and absence of new information alone are not defects.\nJudge the shot size from its actual crop and attention target, not its label.\nAt the beat that carries attention, compare the actual target scale and placement\nwith the surrounding frame. Check whether the background reinforces or displaces\nthat target as the take develops. For movement whose speed or tension matters,\ncompare subject motion in the frame with nearby and distant world landmarks.\nDescribe what makes the speed readable: passage through a stationary frame,\nbackground flow from a subject-relative camera, changing distance, or another\nvisible cue. A smooth trajectory or the correct world speed does not establish\nthat the image communicates speed.\nFor an authored visual target, check the frame at its Take-local offset and the\napproach and release in the clip. Projection measurements establish position and\nscale only. Verify the specific visible cue, attention, depth and authored light\nand palette in the rendered image. Check intended changes in scale through time\nand identify what the cut adds to the preceding view.\nAt a cut, identify the outgoing cue and the first readable incoming cue. Check\nif action phase, screen displacement, eyeline or a landmark lets viewers find\ntheir next target. Account for motivated reveals, disorientation or changes of\naxis using the sequence\'s own design. If the planned viewing choice loses the\nbeat even when executed faithfully, request coverage replanning. If the choice\nis sound but the rendered scale, relative motion or cut cues differ, identify\nthe camera or staging control to repair.\nA medium two-shot cannot substitute for a face reaction or a hand/contact detail\nthat remains too small or hidden. Intentional body crops are allowed. Compare\nsampled preparation, contact, receiving response and settling when supplied.\n' + SOURCE_MOTION_SCOPE_CONTRACT + "\nIn cinema_review.critical_checks, cover rhythm, readability and camera in each\nTake, focus where authored, and continuity at each cut under the outgoing Take.\nIn readability, check whether silhouette, the active detail and necessary\nillumination make the essential cue visible at its decisive moment.\nFor a continuing Shot, add incoming_continuity under its first Take. Compare the\nactual predecessor evidence with the opening action phase, screen direction and\nlayout. Use two times in the current video's opening window for that row and\nidentify the predecessor frame separately in evidence. Missing predecessor pixels\nmake that check unverified. Describe the visible pace changes, action detail,\ncamera viewpoint, scale and relative movement, and any required focus or light\nbehavior. Use two absolute in-Take times per check and one time on either side\nof an internal cut within half a second. Each row has take_id, kind, verdict\n(pass|fail|unverified), at_s [earlier, later], and evidence. A purposeful hold\ncan pass. Keep the review within the visible proxy's scope.\nKeep these findings in existing timing/characters/shot_grammar and movement fields.\nDo not require moving cameras, extra cuts, OTS coverage, a lens range or a shot\nquota. A deliberate static wide can pass when its story payoff is visible.\nDo not penalize low-poly faces or simplified materials. Do penalize a reaction\nclaimed as the main payoff that is unreadable, a framing repair that changes the\nintended perspective, or a demonstrably inert interval with a specific viewing consequence.\nRegistration, companionship and settling after information is read may still be valid.\nRequest a directing replan when the proposed coverage itself is the problem.\nAccept requires overall and cinema scores, shot_grammar and timing >=7, no\nblocking issue, and pass on every essential check. An ongoing Shot also needs\nmemory_follow >=7. An authored lighting requirement needs lighting >=7.\nA revised candidate remains review material at budget limits.\n"
STILL_EVIDENCE_LIMITS = {'audio': 'unverified_from_stills', 'fine_facial_performance': 'unverified_from_proxy_stills', 'continuous_motion': 'sampled_only'}
VIDEO_EVIDENCE_LIMITS = {'audio': 'unverified_silent_source', 'fine_facial_performance': 'unverified_from_proxy_stills', 'continuous_motion': 'reviewed_from_video'}
WHITEBOX_QUALITY_CONTRACT = 'camera-blocking-native-video-v5-essential-checks'
CAMERA_CONTRACT = "\nFor EVERY take, persist cinematography with these distinct fields:\nopening_frame and ending_frame: pure static snapshots of crop, body posture,\nfacing, spatial positions and light; no 'about to', 'preparing', ongoing action\nor future event. They describe a frame of continuous performance, not a pause.\ncamera_motion: locked-off / dolly / truck / pan / tilt / tracking / zoom, actual\nstart/end position and aim in the world or named moving-anchor frame, change in\nlens/focus when intended, speed and narrative motivation. Specify which degrees\nof freedom stay fixed and which follow the action. Translate these choices into\nthe actual camera transform, target and lens curves on the action clock.\nsubject_motion: independently timed actor, prop and environment changes; necessary\npreparation/support, action arc, contact, receiving response and settling or\ncontinued phase. Do not restart an action already underway at the opening/cut.\nfacing: each visible character's start/end orientation and eyeline relative to\ncamera, counterpart or world anchor; do not confuse gaze with body orientation.\nDerive front/rear/side view from actual camera-to-subject position and the\nsubject's facing, not from the camera's direction of travel. A camera ahead can\nretreat while showing an approaching subject frontally. Verify this in frames.\nattention: initial target -> triggering event -> final target/payoff, with crop,\nreadable size, foreground/background hierarchy and necessary focus behavior.\nVerify the scale, view and focus of the exact action feature during the decisive\nphase. Mark the screen region and scale the feature needs, plus any near/far\nlandmarks that make speed and space legible. Keeping a body or prop inside the\nframe only establishes visibility.\nshot_size: actual starting and ending shot size/crop; use close-ups for reactions,\ncontacts or discoveries whose meaning cannot be read at the established scale.\nvariation_type: large|medium|small describes change WITHIN this take, NOT a cut:\nlarge = major composition/attention change such as a continuous wide-to-close;\nmedium = a new actor enters or an actor turns from back to front;\nsmall = expression, pose/travel or modest pan/tilt/tracking changes.\ncamera_position: stable ID of the physical camera position/path; reuse only when\nits actual endpoint, scale, angle and focus can serve the next expressive task.\nChoose enough viewpoints and scales to realize the viewing tasks. Reuse a position\nwhen its actual crop/angle supports the next task; do not prioritize fewer cameras\nover readable reaction, contact or spatial relationships. Choose opening and later\nscales from the viewing task, with no default wide/medium/close or fixed sequence.\nFor face, gaze or upper-body information, give that region readable scale and exclude\nunrelated body/environment; retain necessary space for routes or relationships.\nClose openings need no establishing prefix. Verify reference correspondence only\nfor visible content, without widening for image editing. A declared 1s generation-only\ncontext remains an explicit last-resort technical branch, never triggered by a close\nopening alone; preserve frozen source cameras and continuous follow.\nDo not sacrifice subject readability to an excessively distant wide or empty space.\nCarry the authored scene progression into the actual cameras and target paths.\nRead a lock in the chosen coordinate frame: world lock permits subject drift or\npassage against fixed geometry, while a body-relative lock can hold subject scale\nas nearby landmarks sweep past faster than distant ones. Preserve the intended angle,\nscreen movement, crop and focus through each move; inspect intermediate frames\nfor subject recession, occlusion and aim/lens drift. Across a cut preserve\naction phase and off-screen progress, with spatial and directional cues that\nhandoff the viewer's attention to the incoming framing.\nDo not add rigs, hands or facial detail solely to represent a reaction close-up;\nverify its crop, broad facing and available time, leaving fine acting unverified.\nTranslate this contract into real Blender camera/actor keyframes and inspect the\nactual projected crop, orientation, attention-event frame and cut neighbors.\n"

def validate_camera_contract(program: dict) -> None:
    """Keep snapshot, camera and actor intent distinct through code generation."""
    for take in program['shots']:
        data = take.get('cinematography')
        if not isinstance(data, dict):
            raise ValueError('take omitted cinematography contract')
        for key in ('opening_frame', 'ending_frame', 'camera_motion', 'subject_motion', 'facing', 'attention', 'shot_size', 'camera_position'):
            if not isinstance(data.get(key), str) or not data[key].strip():
                raise ValueError(f'cinematography omitted {key}')
        if data.get('variation_type') not in ('large', 'medium', 'small'):
            raise ValueError('variation_type describes intra-take change: large|medium|small')
        for key in ('opening_frame', 'ending_frame'):
            if re.search('正在|正准备|准备(?:站|走|起|转|离)|即将|正要|about to|preparing to|in the process of', data[key], re.IGNORECASE):
                raise ValueError(f'{key} must be a static snapshot; put actions in subject_motion')

def _absolute_duration_time(duration, key, start, end, *, before_end=False):
    """Accept an unambiguous legacy take-relative timestamp, preserving evidence."""
    value = duration.get(key)
    numeric = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
    if not numeric:
        return value
    absolute_ok = start - 0.05 <= value and (value < end if before_end else value <= end + 0.05)
    if absolute_ok:
        return value
    local_ok = -0.05 <= value and (value < end - start if before_end else value <= end - start + 0.05)
    if start > 0 and local_ok:
        converted = start + value
        duration.setdefault('time_basis_recovery', {})[key] = {'original_value': value, 'source_basis': 'unambiguous_take_relative', 'take_start_s': start, 'absolute_value': converted}
        duration[key] = converted
        return converted
    return value

def whitebox_review_scope(inputs, shot=None):
    if shot is None and inputs.get('film'):
        shot = next((item for item in inputs['film'].all_shots() if item.id == inputs.get('node_id')), None)
    from vol.program import Follow
    authored = (getattr(shot, 'cinematography', None) or {}).get('takes') or []
    edges = getattr(shot, 'resolved_inputs', None) or getattr(shot, 'inputs', None) or []
    return {'focus_takes': {take['id'] for take in authored if (take.get('camera') or {}).get('focus')}, 'incoming_continuity': any((isinstance(edge, Follow) for edge in edges)) or any((inputs.get(key) for key in ('follow_target_id', 'follow_last_frame', 'follow_from_video'))), 'lighting_required': any(((take.get('camera') or {}).get('lighting') for take in authored))}

def critical_check_windows(takes, *, focus_takes=(), incoming_continuity=False, camera_checks=False):
    windows = {}
    start = 0.0
    for index, take in enumerate(takes):
        end = start + float(take['duration_s'])
        kinds = ['rhythm', 'readability']
        if camera_checks:
            kinds.append('camera')
        if take['id'] in focus_takes or (take.get('camera') or {}).get('focus'):
            kinds.append('focus')
        for kind in kinds:
            windows[take['id'], kind] = (start, end, None)
        if index == 0 and incoming_continuity:
            windows[take['id'], 'incoming_continuity'] = (start, min(end, 0.5), None)
        if index + 1 < len(takes):
            incoming_end = end + float(takes[index + 1]['duration_s'])
            windows[take['id'], 'continuity'] = (max(start, end - 0.5), min(incoming_end, end + 0.5), end)
        start = end
    return windows

def _critical_check_findings(checks, windows):
    if not isinstance(checks, list):
        raise ValueError('cinema_review omitted critical_checks')
    findings = []
    for row in checks:
        if not isinstance(row, dict):
            raise ValueError('critical_checks rows must be objects')
        key = (row.get('take_id'), row.get('kind'))
        if not all((isinstance(value, str) for value in key)) or key not in windows:
            raise ValueError('critical_checks contains an unexpected or duplicate take_id/kind')
        start, end, cut = windows.pop(key)
        times = row.get('at_s')
        if not isinstance(times, list) or len(times) != 2 or any((isinstance(t, bool) or not isinstance(t, (int, float)) or (not math.isfinite(t)) for t in times)) or (not start - 0.05 <= times[0] < times[1] <= end + 0.05) or (cut is not None and (not times[0] < cut <= times[1])):
            raise ValueError(f'{key[0]} {key[1]} needs two evidence times in scope, one on each side for cuts')
        verdict, evidence = (row.get('verdict'), row.get('evidence'))
        if verdict not in ('pass', 'fail', 'unverified') or not isinstance(evidence, str) or (not evidence.strip()):
            raise ValueError('critical_checks need a verdict and concrete visual evidence')
        if verdict != 'pass':
            findings.append(f'{key[0]} {key[1]} ({verdict}, {times[0]:g}–{times[1]:g}s): {evidence}')
    if windows:
        raise ValueError(f"critical_checks missing checks: {', '.join((' '.join(key) for key in windows))}")
    return findings

def assess_cinema_review(review: dict, plan: dict, *, sample_labels=None, video_supplied=False, require_duration_review=False, require_critical_checks=False, focus_takes=(), incoming_continuity=False, lighting_required=False) -> dict:
    """Reject missing/false evidence and downgrade an inconsistent accept."""
    cinema = review.get('cinema_review')
    if not isinstance(cinema, dict):
        raise ValueError('previs review omitted cinema_review')
    expected_limits = VIDEO_EVIDENCE_LIMITS if video_supplied else STILL_EVIDENCE_LIMITS
    if cinema.get('evidence_limits') != expected_limits:
        raise ValueError('cinema_review must acknowledge ' + ('full-video' if video_supplied else 'still-frame') + ' evidence limits')
    score = cinema.get('score')
    if isinstance(score, bool) or not isinstance(score, (int, float)) or (not math.isfinite(score)) or (not 0 <= score <= 10):
        raise ValueError('invalid cinema_review score')
    issues = cinema.get('blocking_issues')
    takes = cinema.get('takes')
    if not isinstance(issues, list) or any((not isinstance(x, str) or not x.strip() for x in issues)):
        raise ValueError('cinema_review blocking_issues must be a list of concrete strings')
    expected = plan['shots']
    if not isinstance(takes, list) or [t.get('id') for t in takes if isinstance(t, dict)] != [t['id'] for t in expected]:
        raise ValueError('cinema_review must cover every take in order')
    if require_critical_checks or 'critical_checks' in cinema:
        windows = critical_check_windows(expected, focus_takes=focus_takes, incoming_continuity=incoming_continuity, camera_checks=require_critical_checks)
        for finding in _critical_check_findings(cinema.get('critical_checks'), windows):
            if finding not in issues:
                issues.append(finding)
    start = 0.0
    for take, source in zip(takes, expected):
        end = start + float(source['duration_s'])
        times = take.get('at_s')
        if not isinstance(times, list) or len(times) < 2 or any((isinstance(t, bool) or not isinstance(t, (int, float)) or (not math.isfinite(t)) or (not start - 0.05 <= t <= end + 0.05) for t in times)) or (len(set(times)) < 2):
            raise ValueError('cinema_review needs distinct in-take sample timestamps')
        if sample_labels is not None and (not video_supplied):
            supplied = [float(label.rsplit(' at ', 1)[1].removesuffix('s')) for label in sample_labels if label.startswith(source['id'] + ' at ')]
            if any((not any((abs(t - actual) <= 0.055 for actual in supplied)) for t in times)):
                raise ValueError('cinema_review cited a timestamp that was not supplied')
        for key in ('framing', 'attention', 'movement', 'cut_and_sound'):
            if not isinstance(take.get(key), str) or not take[key].strip():
                raise ValueError(f'cinema_review omitted {key}')
        if require_duration_review:
            duration = take.get('duration_review')
            if not isinstance(duration, dict):
                raise ValueError('cinema_review take omitted duration_review; assess the observed rhythm without requiring an earlier cut')
            value = _absolute_duration_time(duration, 'first_read_s', start, end)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or (not math.isfinite(value)) or (not start - 0.05 <= value <= end + 0.05):
                raise ValueError('duration_review needs an in-take first_read_s')
            if not isinstance(duration.get('continuation_basis'), str) or not duration['continuation_basis'].strip():
                raise ValueError('duration_review omitted continuation_basis')
            departure = _absolute_duration_time(duration, 'earlier_departure_s', start, end, before_end=True) if duration.get('earlier_departure_s') is not None else None
            if departure is not None:
                if isinstance(departure, bool) or not isinstance(departure, (int, float)) or (not math.isfinite(departure)) or (not start - 0.05 <= departure < end):
                    raise ValueError('duration_review needs an in-take earlier departure before the end')
                for key in ('alternative_same_events', 'loss_if_switching_earlier'):
                    if not isinstance(duration.get(key), str) or not duration[key].strip():
                        raise ValueError(f'duration_review omitted {key}')
            if duration.get('verdict') not in ('justified', 'redundant', 'unverified'):
                raise ValueError('duration_review verdict must be justified|redundant|unverified')
            if duration['verdict'] == 'redundant':
                issues.append(f"{take['id']} sustained viewing {duration['verdict']}: " + duration['continuation_basis'])
        if not re.search('planned|intended|unverified|计划|意图|未(?:在[^；;。\\n]{0,24})?验证|未渲染', take['cut_and_sound'], re.IGNORECASE):
            raise ValueError('cut_and_sound must mark audio as planned or unverified')
        start = end
    for issue in plan.get('photography_issues') or []:
        if issue not in issues:
            issues.append(issue)
    defects = issues + _quality_floor_findings(review, incoming_continuity=incoming_continuity, lighting_required=lighting_required, require_overall=require_critical_checks)
    if defects:
        review['decision'] = 'revise'
        review['findings'] = list(review.get('findings') or []) + defects
        review['revision_prompt'] = (str(review.get('revision_prompt') or '') + ' Replan coverage to resolve: ' + '; '.join(defects)).strip()
    return review

def _quality_floor_findings(report, *, incoming_continuity=False, lighting_required=False, require_overall=False):
    dims = report.get('dimensions') or {}
    keys = ['shot_grammar', 'timing']
    if incoming_continuity:
        keys.append('memory_follow')
    if lighting_required:
        keys.append('lighting')
    values = {'cinema_review.score': (report.get('cinema_review') or {}).get('score'), **{key: dims.get(key) for key in keys}}
    if require_overall:
        values['score'] = report.get('score')
    return [f'{name} must be at least 7.' for name, value in values.items() if type(value) not in (int, float) or not math.isfinite(value) or (not 7 <= value <= 10)]

def whitebox_source_blockers(report: dict) -> list[str]:
    cinema = report.get('cinema_review') or {}
    issues = list(cinema.get('blocking_issues') or [])
    if 'critical_checks' in cinema and (not issues):
        checks = cinema['critical_checks']
        if not isinstance(checks, list) or not checks or any((not isinstance(row, dict) or row.get('verdict') != 'pass' for row in checks)):
            issues.append('An essential visual check did not pass.')
    return issues

def require_accepted_source(selection: dict, *, plan=None, require_current=False, focus_takes=(), incoming_continuity=False, lighting_required=False) -> None:
    """Require native acceptance and current essential evidence for new delivery."""
    if selection.get('status') == 'best_effort' and selection.get('fallback_policy') == 'highest_reviewed_score_after_limit_v1':
        candidates = [row for row in selection.get('rounds', []) if row.get('rendered') is True and type(row.get('score')) in (int, float) and math.isfinite(row['score']) and (0 <= row['score'] <= 10) and (row.get('decision') in ('accept', 'revise'))]
        limit = selection.get('visual_candidate_limit')
        revision_limit = selection.get('max_revisions')
        exhausted = type(limit) is int and limit > 0 and (len(candidates) >= limit) or (type(revision_limit) is int and revision_limit >= 0 and (type(selection.get('revisions_used')) is int) and (selection['revisions_used'] >= revision_limit))
        best = max(candidates, key=lambda row: (row['score'], row['round'])) if candidates else None
        if not exhausted or best is None or any((row['decision'] == 'accept' for row in candidates)) or any((selection.get(key) != best.get(key) for key in ('round', 'score', 'decision', 'cinema_review', 'director_style_review'))):
            raise RuntimeError('Whitebox best-effort delivery requires an exhausted limit and the highest reviewed rendered candidate')
        if require_current and selection.get('quality_contract') != WHITEBOX_QUALITY_CONTRACT:
            raise RuntimeError('Whitebox best-effort delivery requires the current review contract')
        return
    style = selection.get('director_style_review') or {}
    if any((name in style for name in ('reference_match', 'implementation_consistency'))):
        failed = [name for name in ('reference_match', 'implementation_consistency') if not isinstance(style.get(name), dict) or style[name].get('approved') is not True]
        if failed or style.get('blocking_issues') or (style.get('score') or 0) < 8:
            raise RuntimeError('whitebox reference review did not accept this source; repair/review the whitebox before paid generation: ' + '; '.join(failed + list(style.get('blocking_issues') or [])))
    blockers = whitebox_source_blockers(selection)
    if blockers:
        raise RuntimeError('whitebox directing review did not accept this source; repair/review the whitebox before paid generation: ' + '; '.join(blockers))
    if selection.get('status') != 'accepted':
        raise RuntimeError('whitebox directing review did not accept this source; repair/review the whitebox before paid generation: ' + '; '.join(selection.get('findings') or []))
    current = selection.get('quality_contract') == WHITEBOX_QUALITY_CONTRACT
    if require_current and (not current):
        raise RuntimeError('whitebox directing review requires its current full-video checks before paid generation')
    if current:
        cinema = selection.get('cinema_review') or {}
        checks = cinema.get('critical_checks')
        findings = _quality_floor_findings(selection, incoming_continuity=incoming_continuity, lighting_required=lighting_required, require_overall=True)
        if selection.get('decision') != 'accept' or not checks:
            findings.append('Native acceptance and essential visual checks are required.')
        if plan is not None and (not findings):
            import copy
            try:
                assessed = assess_cinema_review(copy.deepcopy(selection), plan, video_supplied=True, require_duration_review=True, require_critical_checks=True, focus_takes=focus_takes, incoming_continuity=incoming_continuity, lighting_required=lighting_required)
                if assessed['decision'] != 'accept':
                    findings.extend(whitebox_source_blockers(assessed))
            except ValueError as exc:
                findings.append(str(exc))
        if findings:
            raise RuntimeError('whitebox directing review did not accept this source; repair/review the whitebox before paid generation: ' + '; '.join(findings))


def _tool_previs_refine(inputs, ctx):
    from workflows.vol.whitebox import run_refinement
    return run_refinement(inputs, ctx)


def _tool_previs_inspect(inputs, ctx):
    """Inspect one prepared candidate; the workflow owns repetition and repair."""
    from tools.registry import _compose_system
    user = inputs.get('user_input')
    if not isinstance(user, str) or not user.strip():
        raise ValueError('Whitebox inspection requires its prepared evidence request')
    options = {key: inputs[key] for key in ('preserve_image_resolution', 'allow_drop_images') if key in inputs}
    system = inputs.get('system_prompt') or ''
    knowledge = inputs.get('skill_text') or ''
    if knowledge and knowledge not in system:
        system = _compose_system(system, knowledge)
    from pathlib import Path
    import hashlib
    work = Path(inputs.get('work_dir') or
                (Path(inputs['run_dir']) / 'shots' / f"{inputs.get('shot_id')}_work"))
    videos = [str(p) for p in (inputs.get('videos') or [])]
    if inputs.get('output_path') and not videos and not inputs.get('images'):
        candidate = work / 'whitebox_cuts.mp4'
        if candidate.is_file():
            videos = [str(candidate)]
    result = ctx.vlm(user, inputs.get('images') or [], videos=videos,
                     system_prompt=system,
                     model=inputs.get('model'), max_tokens=inputs.get('max_tokens', 16000),
                     temperature=inputs.get('temperature', 0), **options)
    if inputs.get('output_path'):
        from tools.model_call.tool import _save_vlm_result
        from tools.model_call.tool import _local_media_bindings
        media = videos + [str(p) for p in (inputs.get('images') or [])]
        receipt = {
            'media': media,
            'media_bindings': _local_media_bindings(media),
            'requested_model': inputs.get('model'),
            'system_sha256': hashlib.sha256(system.encode('utf-8')).hexdigest(),
            'response_sha256': hashlib.sha256(result.encode('utf-8')).hexdigest(),
            'saved_before_return': True,
        }
        output = Path(inputs['output_path'])
        if not output.is_absolute():
            output = work / output
        _save_vlm_result(output, result, receipt, canonical=True)
    return result
