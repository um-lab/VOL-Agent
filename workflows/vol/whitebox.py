"""Source-bound whitebox refinement orchestration with skill-selected actions."""
from __future__ import annotations
from pathlib import Path
import hashlib
import json
import os
import time
import token_tracker as ct
from tools.registry import ToolContext as _host_ToolContext
from tools.blender.review import (_whitebox_review_contract, _previs_attempt_artifacts,
    _previs_review_frames, _compact_review_evidence, _validate_previs_review_schema,
    _restore_previs_attempt, _promote_previs_scene_candidate)
from tools.blender.review import _compact_review_evidence, _previs_attempt_artifacts, _previs_review_frames, _promote_previs_scene_candidate, _restore_previs_attempt, _validate_previs_review_schema, _whitebox_review_contract

class SelectedActions:
    """The workflow declares ordered tool steps for rendering, inspection and repair."""
    def __init__(self, inputs, ctx):
        from workflows.vol.planner import default_workflow, load_skill, declared_json, bind_knowledge, compile_workflow
        stage = 'whitebox-refinement'
        requested = inputs.get('whitebox_refinement_flow')
        name = getattr(ctx, 'workflow_skills', {}).get(stage) or requested or default_workflow(stage)
        if not name:
            raise ValueError('Whitebox refinement requires a configured workflow skill')
        skill = load_skill(name)
        folder = Path(inputs['work_dir'])
        path = folder / 'whitebox_workflow.json'
        existing = json.loads(path.read_text()) if path.is_file() else None
        if existing:
            config = existing['actions']
        elif inputs.get('skip_llm') or name == 'whitebox-refinement-flow':
            from skills.loader import active_skill_project
            from workflows.vol.planner import _ROOT
            resource = (active_skill_project() or _ROOT) / 'skills/workflows/whitebox-offline-actions.json'
            config = json.loads(resource.read_text()).get(name) if resource.is_file() else None
            config = config or declared_json(skill.body or '', 'vol-whitebox')
        else:
            from dataclasses import asdict
            config = {}
            for phase in ('render', 'review', 'repair'):
                context = dict(inputs, workflow_stage=stage, requested_flow=name, whitebox_phase=phase)
                try:
                    table = compile_workflow('Plan only the whitebox ' + phase + ' phase. Do not include the other phases.', context=context, tool_ctx=ctx, model=inputs.get('llm_model') or inputs.get('blender_llm_model') or inputs.get('planning_model'))
                    config[phase] = [{key: value for key, value in asdict(step).items() if value is not None} for step in table.steps]
                except ValueError as exc:
                    from skills.loader import active_skill_project
                    from workflows.vol.planner import _ROOT
                    resource = (active_skill_project() or _ROOT) / 'skills/workflows/whitebox-offline-actions.json'
                    fallback = json.loads(resource.read_text()).get(name, {}).get(phase) if resource.is_file() else None
                    if not fallback:
                        raise
                    print(f'[vol][whitebox] {phase} planning failed ({exc}); using registered phase fallback', flush=True)
                    config[phase] = fallback
        if not isinstance(config, dict) or set(config) != {'render', 'review', 'repair'}:
            raise ValueError('Whitebox workflow must declare render, review and repair action arrays')
        self.rows = {}
        from workflows.vol.planner import validate_steps
        expected = {'render': 'previs-render', 'review': 'previs-inspect', 'repair': 'previs-plan'}
        for phase, rows in config.items():
            if not isinstance(rows, list) or not rows:
                raise ValueError('Each whitebox phase requires at least one declared action')
            checked = validate_steps(rows, inputs, preserve_conditions=True)
            if any(step.tool != expected[phase] for step in checked):
                raise ValueError('Whitebox ' + phase + ' contains an invalid or recursive operation')
            self.rows[phase] = bind_knowledge(rows, skill.body or '', inputs)
        self.skill_hashes = {}
        for rows in self.rows.values():
            for row in rows:
                for knowledge_name in row.get('skills', []):
                    knowledge = load_skill(knowledge_name)
                    self.skill_hashes[knowledge.name] = hashlib.sha256((knowledge.body or '').encode()).hexdigest()
        self.ctx = ctx
        self.name = name
        identity = {'workflow': name, 'body_sha256': hashlib.sha256((skill.body or '').encode()).hexdigest(),
                    'actions': self.rows, 'knowledge_sha256': self.skill_hashes}
        if existing and existing != identity:
            raise ValueError('Frozen whitebox workflow actions changed; preserve this run')
        from vol.artifacts import write_json_atomic
        write_json_atomic(path, identity)

    def call(self, phase, values):
        from workflows.vol.planner import validate_steps, load_skill
        for name, checksum in self.skill_hashes.items():
            if hashlib.sha256((load_skill(name).body or '').encode()).hexdigest() != checksum:
                raise ValueError('Frozen whitebox knowledge changed: ' + name)
        from workflows.vol.executor import _step_inputs, _published_context
        from tools.common import _call_tool
        context = dict(values, whitebox_phase=phase)
        previous = context.get('user_input', '')
        for step in validate_steps(self.rows[phase], context):
            material, overrides = _step_inputs(step, previous, context)
            # Preserve the source-bound request model unless the selected step overrides it.
            if 'model' in context:
                overrides.setdefault('model', context['model'])
            result = _call_tool(step.tool, step.skills, material, context, self.ctx,
                                inputs_override=overrides or None)
            context.update(_published_context(step, result))
            if not (isinstance(result, dict) and 'context_updates' in result):
                previous = result
        return previous


def _revise_retained_rejection(inputs, ctx, work_dir, reports, planning_model, actions):
    from tools.blender.validation import claim_revision
    from tools.blender.validation import cancel_unexecuted_revision
    previous = max(reports, key=lambda report: report['round'])
    rejected = json.loads((Path(previous['attempt_dir']) / 'review.json').read_text())
    (work_dir / 'previs_feedback.txt').write_text(json.dumps({'current_revision_request': rejected.get('revision_prompt') or rejected.get('findings'), 'native_review': rejected, 'instruction': 'Repair the retained candidate from this native review. Verify reference indices against the supplied image_order and actual pixels. Preserve correct action and continuity.'}, ensure_ascii=False, indent=2))
    reservation = claim_revision(work_dir, stage='previs-resume-rejected')
    try:
        actions.call('repair', {**inputs, 'model': planning_model, 'revision_patch': True, 'allow_coverage_replan': False})
    except Exception as exc:
        cancel_unexecuted_revision(work_dir, number=reservation, reason=f'resumed replanning failed: {type(exc).__name__}: {exc}')
        raise

def run_refinement(inputs: dict, ctx: _host_ToolContext) -> str:
    """Resume source-bound candidate review using actions declared by the selected skill."""
    from tools.blender.continuity import _candidate_states as _local_candidate_states
    from tools.blender.continuity import _shot_context as _local_shot_context
    from tools.blender.tool import _planning_character_images as _local_planning_character_images
    from tools.blender.tool import _previs_selection_key as _local_previs_selection_key
    from tools.blender.tool import _recoverable_unreviewed_renders as _local_recoverable_unreviewed_renders
    from tools.blender.tool import _reselected_content_source as _local_reselected_content_source
    from tools.blender.tool import _selection_source_unchanged as _local_selection_source_unchanged
    from tools.blender.tool import _verified_resume_pin as _local_verified_resume_pin
    from tools.blender.tool import _visual_candidate_last_round as _local_visual_candidate_last_round
    from tools.blender.validation import _digest as _local_digest
    from tools.blender.validation import _generic_previs_review_contract as _local_generic_previs_review_contract
    from tools.blender.validation import _json_response as _local_json_response
    from tools.blender.validation import _record_previs_usage as _local_record_previs_usage
    from tools.blender.validation import _review_duration_reasoning as _local_review_duration_reasoning
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from tools.registry import load_tool as _host_load_tool
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.review import VIDEO_EVIDENCE_LIMITS as _previs_cinema_VIDEO_EVIDENCE_LIMITS
    from tools.blender.review import WHITEBOX_QUALITY_CONTRACT as _previs_cinema_WHITEBOX_QUALITY_CONTRACT
    from tools.blender.review import assess_cinema_review as _previs_cinema_assess_cinema_review
    from tools.blender.review import require_accepted_source as _previs_cinema_require_accepted_source
    from tools.blender.review import whitebox_review_scope as _previs_cinema_whitebox_review_scope
    from tools.blender.review import whitebox_source_blockers as _previs_cinema_whitebox_source_blockers
    prompt = _host_require_text(inputs, 'user_input', 'previs-refine')
    shot, scene, scene_dir, work_dir = _local_shot_context(inputs, ctx)
    review_scope = _previs_cinema_whitebox_review_scope(inputs, shot)
    from tools.blender.first_frame import approved_whitebox_reassessment
    independent = approved_whitebox_reassessment(work_dir, inputs)
    if independent is not None:
        _state_io_write_json_atomic(work_dir / 'previs_final_selection.json', independent)
        _previs_cinema_require_accepted_source(independent)
        return prompt
    if _local_verified_resume_pin(work_dir):
        _previs_cinema_require_accepted_source(json.loads((work_dir / 'previs_final_selection.json').read_text()))
        return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
    if any(work_dir.glob('minimax_h3_*.job.json')) and _host_ready(work_dir / 'whitebox_cuts.mp4') and (work_dir / 'previs_final_selection.json').is_file():
        _previs_cinema_require_accepted_source(json.loads((work_dir / 'previs_final_selection.json').read_text()))
        return prompt
    reference = inputs.get('reference_image')
    reference = Path(reference) if reference and Path(reference).is_file() else None
    current_program_path = work_dir / 'previs_plan.json'
    current_program = json.loads(current_program_path.read_text()) if current_program_path.is_file() else {}
    planning_model = inputs.get('blender_llm_model') or inputs.get('planning_model') or current_program.get('code_model') or _host_load_tool('previs-plan').default_model
    from models.runtime import whitebox_code_model
    planning_model = whitebox_code_model(planning_model)
    candidates = _local_candidate_states(inputs['film'], shot, scene_dir)
    follow_frame = inputs.get('follow_last_frame')
    follow_frame = Path(follow_frame) if follow_frame and Path(follow_frame).is_file() else None
    if follow_frame is None and inputs.get('follow_from_video'):
        follow_video = Path(inputs['follow_from_video'])
        if _host_ready(follow_video):
            follow_frame = work_dir / ('review_predecessor_' + hashlib.sha256(follow_video.read_bytes()).hexdigest()[:16] + '.png')
            if not _host_ready(follow_frame):
                ctx.extract_last_frame_fn()(follow_video, follow_frame)
            follow_frame = follow_frame if _host_ready(follow_frame) else None
    if follow_frame is not None:
        inputs = {**inputs, 'follow_last_frame': str(follow_frame)}
    character_images, _ = _local_planning_character_images(inputs)
    scene_read_path = scene_dir / 'scene_understanding.json'
    memory_context = {'world_state': inputs.get('world_state_context'), 'scene_understanding': json.loads(scene_read_path.read_text(encoding='utf-8')) if scene_read_path.is_file() else None, 'entity_reference_bindings': inputs.get('entity_reference_bindings')}
    from tools.blender.planning import phase_skill_text
    memory_context['generic_review_contract'] = _local_generic_previs_review_contract(inputs)
    if 'entity_assets' in current_program:
        memory_context['entity_assets'] = current_program['entity_assets']
    from tools.review.director import has_director_style
    from tools.review.director import STYLE_REVIEW_CONTRACT
    from tools.review.director import assess_or_retain_explicit_rejection
    director_style_required = has_director_style(inputs)
    if director_style_required:
        memory_context['director_review_contract'] = _local_digest({'skills': inputs.get('skill_text'), 'contract': STYLE_REVIEW_CONTRACT, 'source_evidence': inputs.get('director_reference_evidence')})
    from tools.review.evidence import VERSION as event_protocol
    if inputs.get('performance_contract'):
        memory_context['brief_event_evidence_protocol'] = event_protocol
    selection_path = work_dir / 'previs_final_selection.json'
    selection_key = _local_previs_selection_key(prompt, reference, planning_model, candidates, follow_frame, character_images, memory_context)
    if selection_path.is_file() and _host_ready(work_dir / 'whitebox_cuts.mp4'):
        saved_selection = json.loads(selection_path.read_text(encoding='utf-8'))
        if _local_reselected_content_source(work_dir):
            return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
        approved_anchor = work_dir / 'initial_first_frame' / 'manifest.json'
        if approved_anchor.is_file() and saved_selection.get('status') == 'accepted' and (saved_selection.get('quality_contract') == _previs_cinema_WHITEBOX_QUALITY_CONTRACT):
            anchor_manifest = json.loads(approved_anchor.read_text(encoding='utf-8'))
            bindings = anchor_manifest.get('source_bindings') or {}
            selected_video = work_dir / 'whitebox_cuts.mp4'
            if anchor_manifest.get('status') == 'approved' and bindings.get(str(selected_video.resolve())) == hashlib.sha256(selected_video.read_bytes()).hexdigest() and all((Path(path).is_file() and hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest for path, digest in bindings.items() if Path(path) != selection_path.resolve())):
                _previs_cinema_require_accepted_source(saved_selection)
                return (work_dir / 'previs_planning_prompt.txt').read_text().strip()
        if saved_selection.get('quality_contract') == _previs_cinema_WHITEBOX_QUALITY_CONTRACT and saved_selection.get('selection_key') == selection_key and _local_selection_source_unchanged(work_dir, saved_selection):
            if saved_selection.get('status') in ('accepted', 'best_effort'):
                _previs_cinema_require_accepted_source(saved_selection)
                return prompt
    attempts_dir = work_dir / 'previs_attempts'
    attempts_dir.mkdir(parents=True, exist_ok=True)
    from models.routing import configuration
    review_model = configuration()['bindings']['video_review']['model']
    from tools.blender.planning import narrative_context
    from tools.blender.planning import phase_skill_text
    from tools.blender.planning import model_json
    from tools.blender.resume import REVIEW_OUTPUT_LIMIT
    from tools.blender.resume import REVIEW_OUTPUT_TRUNCATED
    from tools.blender.resume import pending_review_request
    from tools.blender.resume import recorded_review_truncation
    from tools.blender.resume import reserve_review_transport_retry
    from tools.blender.prompts import visual_review_facts
    system, camera_brief, review_context_key, stable_review_key, _ = _whitebox_review_contract(inputs, ctx, shot, scene, prompt, reference, follow_frame, character_images)
    from tools.blender.validation import remaining_revisions
    from tools.blender.validation import claim_revision
    from tools.blender.validation import revision_state
    from tools.blender.validation import cancel_unexecuted_revision
    from tools.blender.validation import revision_limit
    reports = []
    ignored_review_rounds = []
    previous_numbers = []
    visual_numbers = set()
    pending_reviews = []
    pending_review_bindings = {}
    native_pending = inputs.get('_native_pending_review')
    if inputs.get('recover_unreviewed_render', True):
        recoverable = _local_recoverable_unreviewed_renders(work_dir)
        if native_pending:
            number, digest = native_pending
            if recoverable.get(number) != digest:
                raise ValueError('Native pending whitebox source changed before review')
            recoverable = {number: digest}
        if recoverable:
            number = max(recoverable)
            pending_review_bindings[number] = recoverable[number]
            pending_reviews.append(number)
    for directory in attempts_dir.glob('round_*'):
        frozen = directory / 'whitebox_cuts.mp4'
        if _host_ready(frozen):
            visual_numbers.add(hashlib.sha256(frozen.read_bytes()).hexdigest())
        current_video = work_dir / 'whitebox_cuts.mp4'
        if inputs.get('recover_preserved_review') and (not (directory / 'review.json').is_file()) and list(directory.glob('review_raw_*.txt')) and frozen.is_file() and current_video.is_file() and (hashlib.sha256(frozen.read_bytes()).digest() == hashlib.sha256(current_video.read_bytes()).digest()):
            pending_reviews.append(int(directory.name.removeprefix('round_')))
            pending_review_bindings[int(directory.name.removeprefix('round_'))] = hashlib.sha256(frozen.read_bytes()).hexdigest()
        try:
            previous_numbers.append(int(directory.name.removeprefix('round_')))
            old = json.loads((directory / 'review.json').read_text())
            if old.get('rendered') is True and (not _host_ready(frozen)):
                visual_numbers.add('missing-archive:' + directory.name)
            if old.get('stable_review_contract_key') != stable_review_key if old.get('stable_review_contract_key') else old.get('review_context_key') != review_context_key and (not ((work_dir / 'user_choose_best_whitebox.json').is_file() and (not director_style_required))):
                ignored_review_rounds.append(int(directory.name.removeprefix('round_')))
                continue
            archived_video = directory / 'whitebox_cuts.mp4'
            if old.get('rendered') is True and old.get('video_evidence') and (old.get('decision') in ('accept', 'revise')) and (not director_style_required or old.get('director_review_contract') == memory_context['director_review_contract']) and _host_ready(archived_video) and (hashlib.sha256(archived_video.read_bytes()).hexdigest() == old['video_evidence']['sha256']):
                reports.append({key: old.get(key) for key in ('round', 'score', 'rendered', 'findings', 'dimensions', 'decision', 'cinema_review', 'director_style_review', 'duration_reasoning_review')} | {'attempt_dir': str(directory)})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    reports = sorted(reports, key=lambda report: report['round'])
    first_round = min(pending_reviews) if pending_reviews else max(previous_numbers, default=0) + 1
    from tools.blender.first_frame import extra_visual_slots
    last_round = first_round - 1 if any((report.get('decision') == 'accept' for report in reports)) else _local_visual_candidate_last_round(first_round, remaining_revisions(work_dir), visual_numbers, bool(pending_reviews), extra_visual_slots(work_dir))
    actions = SelectedActions(inputs, ctx)
    if reports and first_round <= last_round and (not pending_reviews) and (not any((report.get('decision') == 'accept' for report in reports))) and remaining_revisions(work_dir):
        _revise_retained_rejection(inputs, ctx, work_dir, reports, planning_model, actions)
    for round_no in range(first_round, last_round + 1):
        attempt_dir = attempts_dir / f'round_{round_no}'
        rendered = False
        allow_coverage_replan = False
        try:
            if round_no in pending_review_bindings:
                if hashlib.sha256((work_dir / 'whitebox_cuts.mp4').read_bytes()).hexdigest() != pending_review_bindings[round_no]:
                    raise ValueError('Unreviewed frozen source changed; preserve it before another render')
            else:
                actions.call('render', {**inputs, 'planning_model': planning_model, '_export_final_visual_candidate': True})
            rendered = True
        except Exception as exc:
            preflight_path = work_dir / 'preflight_review.json'
            preflight = json.loads(preflight_path.read_text(encoding='utf-8')) if str(exc).startswith('Preflight preview rejected:') and preflight_path.is_file() else None
            error = str(preflight.get('revision_prompt') or '; '.join((str(x) for x in preflight.get('findings', [])))) if preflight else f'Blender mechanical validation/render failed: {type(exc).__name__}: {exc}'
            _state_io_write_json_atomic(attempt_dir / 'review.json', {'round': round_no, 'decision': 'revise', 'score': 0, 'scope': preflight.get('scope') if preflight else None, 'findings': preflight.get('findings', [error]) if preflight else [error], 'revision_prompt': error, 'rendered': False, 'preflight_rejected': bool(preflight)})
            _previs_attempt_artifacts(work_dir, scene_dir, shot.id, attempt_dir, rendered=False)
            reports.append({'round': round_no, 'score': 0, 'rendered': False, 'attempt_dir': str(attempt_dir), 'findings': [error]})
            if not remaining_revisions(work_dir):
                break
            feedback = error
        if rendered:
            if native_pending and round_no == native_pending[0]:
                frozen_media = json.loads((attempt_dir / 'review_media.json').read_text())
                frames = [(attempt_dir / f'review_frame_{i:02d}.png', label) for i, label in enumerate(frozen_media['frames'], 1)]
            else:
                _previs_attempt_artifacts(work_dir, scene_dir, shot.id, attempt_dir, rendered=True)
                frames = _previs_review_frames(work_dir, attempt_dir)
            video = work_dir / 'whitebox_cuts.mp4'
            if not _host_ready(video):
                raise RuntimeError('Full whitebox video is required for previs-refine review')
            video_evidence = {'path': str(video), 'sha256': hashlib.sha256(video.read_bytes()).hexdigest(), 'bytes': video.stat().st_size, 'role': 'complete rendered whitebox source'}
            media_path = attempt_dir / 'review_media.json'
            if not media_path.is_file():
                _state_io_write_json_atomic(media_path, {'videos': [video_evidence], 'frames': [label for _, label in frames], 'review_context_key': review_context_key, 'stable_review_contract_key': stable_review_key})
            plan = json.loads((work_dir / 'previs_plan.json').read_text(encoding='utf-8'))
            images: list[str] = []
            labels = []
            if reference:
                images.append(str(reference))
                labels.append('location plate')
            for path in inputs.get('references') or []:
                if Path(path).is_file():
                    images.append(str(path))
                    labels.append(f'character sheet: {Path(path).name}')
            previous_frame = inputs.get('follow_last_frame')
            if previous_frame and Path(previous_frame).is_file():
                images.append(str(previous_frame))
                labels.append('selected predecessor WHITEBOX tail for source follow' if ctx.stop_after_whitebox else "previous final video's last frame for follow")
            for frame, label in frames:
                images.append(str(frame))
                labels.append('WHITEBOX ' + label)
            review_plan = {key: value for key, value in plan.items() if key not in ('scene_python', 'shot_python', 'scene_read')}
            evidence = {'evidence_limits': _previs_cinema_VIDEO_EVIDENCE_LIMITS, 'source_scope_authorization': inputs.get('source_scope_authorization'), 'video_order': [video_evidence], 'planning_prompt': prompt, 'narrative_context': narrative_context(inputs['film'], shot), 'scene_setting': scene.setting, 'whitebox_plan_claims_to_verify': review_plan, 'visual_evidence_rule': "Describe only what appears in the supplied pixels. Timestamped frames supplement the complete video with position evidence. Use the full video to assess continuous motion; still frames alone do not establish natural gait or fluid movement. Use measured camera samples to locate crop, camera drift, scale or proximity changes. Compare the decisive subject region with moving foreground and background features at playback speed. Projected bounds are geometry evidence, independent of occlusion, focus and visual weight. At a cut, check that the audience can find the intended subject or cue in the incoming frame. Object names and the plan are claims, not proof that a landmark or action is visible. Respect each image's declared layout and role. A single location photograph is one continuous overview, not an assumed LEFT/RIGHT plate. Use a split-panel interpretation only when explicitly declared. Compare actual source evidence for camera grammar; a location overview establishes spatial/material capacity.", 'entity_reference_bindings': inputs.get('entity_reference_bindings') or [], 'world_state_context': inputs.get('world_state_context'), 'earlier_previs_states': candidates, 'follow_from_video': inputs.get('follow_from_video'), 'image_order': labels, 'round': round_no, 'remaining_modifications': remaining_revisions(work_dir), 'earlier_review_reports': [r for r in reports if r['rendered']]}
            if camera_brief:
                evidence['director_camera_brief'] = camera_brief
            if inputs.get('compact_whitebox_review'):
                evidence, images, labels = _compact_review_evidence(evidence, images, labels)
                if inputs.get('review_auxiliary_measurements'):
                    evidence['auxiliary_source_measurements'] = inputs['review_auxiliary_measurements']
            review = None
            review_error = None
            craft_baseline = None
            token_retry_path = attempt_dir / 'review_token_retry.json'
            pinned_review = bool(native_pending and round_no == native_pending[0])
            original_expansion = None
            if token_retry_path.is_file():
                original_expansion = json.loads(token_retry_path.read_text())
                if not pinned_review or not isinstance(original_expansion, dict) or (not original_expansion):
                    raise RuntimeError('The whitebox review output expansion for this round was already attempted')
            token_retry = None
            pre_send_failures = []
            for review_try in range(2):
                before = ct.get_summary()
                started = time.monotonic()
                from tools.blender.execution import _compact_scene_records
                review_user = model_json(_compact_scene_records(visual_review_facts(evidence)), phase='review')
                review_user += '\nTIME COORDINATES: duration_review.first_read_s and earlier_departure_s must use absolute seconds on the complete clip timeline, just like at_s; do not reset time to zero at each take. Preserve your visual judgments and verdicts.'
                concise_review = os.environ.get('VOL_WHITEBOX_REVIEW_MAX_TOKENS')
                if concise_review:
                    review_limit = int(concise_review)
                    if not 6000 <= review_limit <= REVIEW_OUTPUT_LIMIT:
                        raise ValueError('Whitebox review output limit must be 6000..32000')
                    review_user += '\nReturn concise COMPLETE JSON. Retain every required field, all observed blockers, source-stage boundaries and duration evidence; shorten wording rather than omitting checks. All supplied media and original thresholds remain binding.'
                else:
                    review_limit = 6000 if inputs.get('compact_whitebox_review') else 16000 if not review_try else 20000
                if token_retry:
                    review_limit = REVIEW_OUTPUT_LIMIT
                if review_try:
                    review_user += f'\nReturn a SHORT, COMPLETE JSON object. The previous response failed validation: {review_error}. Use decision=accept|revise, numeric score=0..10, and seven flat numeric dimensions (memory_follow may be null); do not nest score/evidence objects inside dimensions. Include scene_comparison when a location plate is supplied. Keep every required field, observed blocker and supporting check. Shorten wording without dropping findings or evidence.'
                try:
                    from tools.review.tool import review_media_reference_images as stage_evidence
                    selected_media, selected_instruction = stage_evidence(inputs, 'whitebox')
                    from tools.review.evidence import short_event_frames
                    event_images, event_records = short_event_frames(video, inputs.get('performance_contract'), attempt_dir / 'brief_event_evidence')
                    if event_records:
                        review_user += '\nBRIEF EVENT CANDIDATE INDEPENDENT FRAMES (not source reference)\n' + json.dumps(event_records, ensure_ascii=False)
                        review_user += '\nThese PTS-bound frames supplement the complete video: brief actors may be missed by provider temporal sampling. Inspect actual pixels, not planning positions. Verify duration and readability too; presence alone does not imply acceptance.'
                    from tools.blender.prompts import review_response_contract
                    review_user += review_response_contract(plan, inputs, evidence_limits=evidence['evidence_limits'])
                    review_images = list(dict.fromkeys([*images, *selected_media, *event_images]))
                    event_positions = {str(f['archive_png']): {'event': row['event']['id'], 'relative_pts_s': f['relative_pts_s'], 'frame_number_1_based': f['frame_number_1_based']} for row in event_records for f in row['frames']}
                    review_user += '\nINDEPENDENT EVENT IMAGE ORDER\n' + json.dumps([{'image': i, **event_positions[path]} for i, path in enumerate(review_images, 1) if path in event_positions])
                    style_videos = [str(p) for p in inputs.get('style_reference_videos', []) if Path(p).is_file()] if director_style_required else []
                    if inputs.get('director_reference_evidence') and (not style_videos):
                        raise ValueError('source-grounded whitebox review requires actual reference footage')
                    saved_raw = attempt_dir / f'review_raw_{review_try + 1}.txt'
                    if inputs.get('recover_preserved_review') and round_no in pending_reviews and saved_raw.is_file():
                        if hashlib.sha256(video.read_bytes()).hexdigest() != pending_review_bindings[round_no]:
                            raise ValueError('Preserved review no longer matches the current video')
                        raw = saved_raw.read_text()
                        _state_io_write_json_atomic(attempt_dir / 'interface_recovery.json', {'raw': str(saved_raw), 'raw_sha256': hashlib.sha256(raw.encode()).hexdigest(), 'video_sha256': hashlib.sha256(video.read_bytes()).hexdigest(), 'reason': 'reparse preserved assessment after interface-only repair; verdict unchanged'})
                    else:
                        request_path = attempt_dir / 'review_request.json'
                        review_videos = [str(video), *style_videos]
                        request_identity = {'system': system, 'user': review_user, 'images': review_images, 'videos': review_videos, 'model': review_model, 'max_tokens': review_limit, 'temperature': 0}
                        if not review_try and pinned_review:
                            recorded = recorded_review_truncation(inputs, ctx, system=system, request=review_user, model=review_model, max_tokens=review_limit, images=review_images, videos=review_videos, expansion=original_expansion)
                            if recorded:
                                previous_seq, pre_send_failures = recorded
                                review_error = REVIEW_OUTPUT_TRUNCATED
                                token_retry = {'initial_request_sha256': _local_digest(request_identity), 'source_call_seq': previous_seq}
                                continue
                            if original_expansion is not None:
                                raise RuntimeError('The whitebox review output expansion for this round was already attempted; native evidence is incomplete')
                        if not request_path.is_file() and round_no not in pending_reviews:
                            pending_request = pending_review_request(inputs, ctx, attempt_dir, system, review_model, review_limit, review_images, review_videos)
                            _state_io_write_json_atomic(request_path, pending_request)
                        if token_retry:
                            expansion = {**token_retry, 'round': round_no, 'video_sha256': video_evidence['sha256'], 'retry_request_sha256': _local_digest(request_identity), 'max_tokens': review_limit}
                            if original_expansion is not None:
                                reserve_review_transport_retry(token_retry_path, original_expansion, expansion, pre_send_failures)
                            else:
                                with token_retry_path.open('x', encoding='utf-8') as claim:
                                    json.dump(expansion, claim)
                        try:
                            raw = actions.call('review', {**inputs, 'user_input': review_user, 'images': review_images, 'videos': review_videos, 'system_prompt': system, 'model': review_model, 'max_tokens': review_limit, 'temperature': 0, **({'preserve_image_resolution': True, 'allow_drop_images': False} if frames or selected_media or event_images else {})})
                        except RuntimeError as exc:
                            if review_try or review_limit >= REVIEW_OUTPUT_LIMIT or str(exc) != REVIEW_OUTPUT_TRUNCATED:
                                raise
                            _local_record_previs_usage(work_dir, stage='previs-review', model=review_model, started=started, before=before, status='request_failed')
                            review_error = REVIEW_OUTPUT_TRUNCATED
                            token_retry = {'initial_request_sha256': _local_digest(request_identity)}
                            continue
                except Exception:
                    _local_record_previs_usage(work_dir, stage='previs-review', model=review_model, started=started, before=before, status='request_failed')
                    raise
                _local_record_previs_usage(work_dir, stage='previs-review', model=review_model, started=started, before=before, status='returned')
                (attempt_dir / f'review_raw_{review_try + 1}.txt').write_text(raw, encoding='utf-8')
                try:
                    candidate_review = _local_json_response(raw)
                    _validate_previs_review_schema(candidate_review)
                    if craft_baseline is None:
                        import copy
                        ordinary = copy.deepcopy(candidate_review)
                        _previs_cinema_assess_cinema_review(ordinary, plan, sample_labels=[label for _, label in frames], video_supplied=True, require_duration_review=True, require_critical_checks=True, **review_scope)
                        craft_baseline = copy.deepcopy(candidate_review)
                        _state_io_write_json_atomic(attempt_dir / 'ordinary_craft_observation.json', {'video_sha256': hashlib.sha256(video.read_bytes()).hexdigest(), 'raw_sha256': hashlib.sha256(raw.encode()).hexdigest(), 'review': craft_baseline, 'scope': 'Ordinary cinema evidence retained across same-pixel interface/style-scope corrections; no new approval.'})
                    if reference is not None:
                        comparison = candidate_review.get('scene_comparison')
                        if not isinstance(comparison, dict) or any((key not in comparison for key in ('visible_landmarks', 'missing_landmarks', 'depth_and_openings', 'camera_grammar', 'lighting'))):
                            raise ValueError('previs review omitted scene_comparison')
                    if director_style_required:
                        from tools.director.maintenance import recheck_stage_scope
                        candidate_review = recheck_stage_scope(candidate_review, inputs=inputs, ctx=ctx, folder=attempt_dir, media=[str(video), *style_videos, *review_images], model=review_model, stage='whitebox', roster=labels, original_prompt=review_user, original_system=system)
                        from tools.director.maintenance import preserve_whitebox_craft
                        candidate_review = preserve_whitebox_craft(craft_baseline, candidate_review)
                    review = _previs_cinema_assess_cinema_review(candidate_review, plan, sample_labels=[label for _, label in frames], video_supplied=True, require_duration_review=True, require_critical_checks=True, **review_scope)
                    if director_style_required:
                        review = assess_or_retain_explicit_rejection(review, reference_evidence=inputs.get('director_reference_evidence'), stage='whitebox')
                    from tools.director.maintenance import sync_scope_composition_final_gate
                    review = sync_scope_composition_final_gate(review)
                    break
                except (ValueError, json.JSONDecodeError) as exc:
                    review_error = str(exc)[:1000]
                    if review_try:
                        raise ValueError('previs VLM review returned truncated or invalid JSON twice: ' + review_error) from exc
            assert review is not None
            review = _local_review_duration_reasoning(review, inputs, ctx, model=inputs.get('planning_model') or inputs.get('llm_model') or _host_load_tool('previs-plan').default_model, attempt_dir=attempt_dir)
            review = sync_scope_composition_final_gate(review)
            if review_scope['incoming_continuity'] and follow_frame is None:
                issue = 'The required incoming continuity has no predecessor frame evidence.'
                review['decision'] = 'revise'
                review['findings'] = [*(review.get('findings') or []), issue]
                review['cinema_review']['blocking_issues'].append(issue)
                review['revision_prompt'] = '\n'.join([str(review.get('revision_prompt') or ''), issue]).strip()
            dimensions = review['dimensions']
            score = max(0, min(10, int(review['score'])))
            findings = [str(x) for x in review.get('findings') or []]
            feedback = str(review.get('revision_prompt') or '').strip()
            cinema = review['cinema_review']
            allow_coverage_replan = not getattr(shot, 'nested', False) and (cinema['score'] < 7 or bool(cinema['blocking_issues']) or dimensions['shot_grammar'] < 7 or (dimensions['timing'] < 7) or (director_style_required and (dimensions['director_style'] < 7 or bool(review['director_style_review']['blocking_issues']))))
            review.update({'round': round_no, 'score': score, 'findings': findings, 'rendered': True, 'image_order': labels, 'video_evidence': video_evidence, 'review_context_key': review_context_key, 'stable_review_contract_key': stable_review_key})
            if director_style_required:
                review['director_review_contract'] = memory_context['director_review_contract']
            _state_io_write_json_atomic(attempt_dir / 'review.json', review)
            reports.append({'round': round_no, 'score': score, 'rendered': True, 'attempt_dir': str(attempt_dir), 'findings': findings, 'dimensions': dimensions, 'decision': review['decision'], 'cinema_review': review['cinema_review'], 'duration_reasoning_review': review.get('duration_reasoning_review'), 'director_style_review': review.get('director_style_review')})
            if review['decision'] == 'accept':
                break
            if inputs.get('stop_on_revision'):
                raise RuntimeError('Whitebox review requires repair; no new render was requested: ' + str(review.get('revision_prompt') or review.get('findings')))
            if not remaining_revisions(work_dir):
                break
        if round_no >= last_round or not remaining_revisions(work_dir):
            break
        cumulative_feedback = {'current_revision_request': feedback, 'all_attempts_so_far': [{'round': report['round'], 'rendered': report['rendered'], 'score': report['score'], 'findings': [finding[:600] for finding in report['findings']]} for report in reports], 'instruction': 'Resolve all still relevant findings together. Preserve actors and set relationships that were already correct; recheck both frame edges and every declared visible actor after changing camera.'}
        (work_dir / 'previs_feedback.txt').write_text(json.dumps(cumulative_feedback, ensure_ascii=False, indent=2), encoding='utf-8')
        claimed_revision = None
        try:
            current = json.loads((work_dir / 'previs_plan.json').read_text())
            if rendered:
                claimed_revision = claim_revision(work_dir, stage='previs-refine-replan')
            actions.call('repair', {**inputs, 'model': planning_model, 'previs_execution_mode': current.get('execution_mode', 'legacy'), 'allow_coverage_replan': allow_coverage_replan, 'revision_patch': True})
        except Exception as exc:
            if claimed_revision is not None:
                cancel_unexecuted_revision(work_dir, number=claimed_revision, reason=f'replanning failed: {type(exc).__name__}: {exc}')
            _state_io_write_json_atomic(attempts_dir / 'replan_failure.json', {'after_round': round_no, 'error': f'{type(exc).__name__}: {exc}'})
            break
    valid = [report for report in reports if report['rendered']]
    if not valid:
        raise RuntimeError('No reusable reviewed whitebox candidate: inspect per-round render errors and review-contract mismatches in previs_attempts; archived videos are preserved')
    eligible = [report for report in valid if not _previs_cinema_whitebox_source_blockers(report)]
    accepted = next((report for report in eligible if report.get('decision') == 'accept'), None)
    chosen = accepted or max(valid, key=lambda report: (report.get('score') or 0, report['round']))
    _restore_previs_attempt(work_dir, scene_dir, shot.id, Path(chosen['attempt_dir']))
    prompt = (work_dir / 'previs_planning_prompt.txt').read_text().strip()
    if accepted:
        _promote_previs_scene_candidate(work_dir, scene_dir, shot.id)
    memory_context['scene_understanding'] = json.loads(scene_read_path.read_text()) if scene_read_path.is_file() else None
    chosen_program = json.loads((work_dir / 'previs_plan.json').read_text())
    if 'entity_assets' in chosen_program:
        memory_context['entity_assets'] = chosen_program['entity_assets']
    selection_key = _local_previs_selection_key(prompt, reference, planning_model, candidates, follow_frame, character_images, memory_context)
    selection = {'selection_key': selection_key, 'round': chosen['round'], 'status': 'accepted' if accepted else 'blocked', 'decision': chosen['decision'], 'dimensions': chosen['dimensions'], 'score': chosen['score'], 'findings': chosen['findings'], 'rounds': reports, 'quality_contract': _previs_cinema_WHITEBOX_QUALITY_CONTRACT, 'review_context_key': review_context_key, 'stable_review_contract_key': stable_review_key, 'prior_review_rounds_outside_current_scope': ignored_review_rounds, 'max_revisions': revision_limit(), 'revisions_used': len(revision_state(work_dir)['revisions']), 'cinema_review': chosen.get('cinema_review'), 'duration_reasoning_review': chosen.get('duration_reasoning_review'), 'director_style_review': chosen.get('director_style_review')}
    from tools.blender.validation import visual_candidate_limit
    selection['visual_candidate_limit'] = visual_candidate_limit() + extra_visual_slots(work_dir)
    if not accepted and (selection['revisions_used'] >= selection['max_revisions'] or len(valid) >= selection['visual_candidate_limit']):
        selection.update(status='best_effort', fallback_policy='highest_reviewed_score_after_limit_v1', quality_target_met=False)
        print(f"[vol][whitebox] Limit reached; retaining highest reviewed candidate: round={chosen['round']} score={chosen['score']}/10; review findings retained")
    _state_io_write_json_atomic(selection_path, selection)
    if accepted:
        (work_dir / 'previs_feedback.txt').unlink(missing_ok=True)
    _previs_cinema_require_accepted_source(selection, plan=chosen_program, **review_scope)
    return prompt
