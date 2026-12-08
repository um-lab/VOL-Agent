"""Execute skill-declared critique and regeneration policies for RUN."""
from __future__ import annotations
import json
import os
from pathlib import Path
from typing import Optional
from vol.program import Film as _model_Film
from tools.registry import ToolContext as _host_ToolContext
import hashlib
import shutil
import tempfile
from typing import Any
from skills import list_skills as _list_skills
from vol.program import Shot as _model_Shot
from vol.program import Scene as _model_Scene
from workflows.vol import tasks as _tasks

def _review_policy(self):
    from workflows.vol.planner import declared_json
    body = _load_review_skill_body(self)
    policy = declared_json(body, 'vol-review-policy')
    if not isinstance(policy, dict):
        raise ValueError('The review workflow must declare vol-review-policy')
    return policy

def _load_critic_loop_cfg(self) -> tuple[bool, int, dict, str]:
    try:
        sk = self._stage_skill('critic', 'Configure VOL video clip critique dimensions and review loop')
    except Exception:
        return (True, 20, {}, '')
    if sk is None:
        return (True, 20, {}, '')
    enabled = bool(sk.config_get('review_loop.enabled', True))
    try:
        safety = int(sk.config_get('review_loop.safety_max_rounds', 20) or 20)
    except (TypeError, ValueError):
        safety = 20
    safety = max(safety, 1)
    rl = sk.config.get('review_loop') if isinstance(sk.config, dict) else None
    guidance = {}
    if isinstance(rl, dict):
        guidance = {k: v for k, v in rl.items() if k not in ('enabled', 'safety_max_rounds')}
    override_path = self.run_dir / 'review_loop_overrides.json'
    if override_path.is_file():
        overrides = json.loads(override_path.read_text(encoding='utf-8'))
        budget = overrides.get('models', {}).get(self.video_model, {})
        if 'max_prompt_rewrites' in budget:
            guidance['max_prompt_rewrites'] = max(0, int(budget['max_prompt_rewrites']))
        if 'max_prompt_rewrites' in budget and 'regular_critic_evaluations' not in budget:
            guidance['regular_critic_evaluations'] = guidance['max_prompt_rewrites'] + 1
        for key in ('regular_critic_evaluations', 'first_frame_critic_evaluations'):
            if key in budget:
                guidance[key] = max(1, int(budget[key]))
        if 'max_critic_evaluations' in budget:
            safety = max(1, int(budget['max_critic_evaluations']))
            guidance['suggested_rounds'] = safety
            guidance['max_critic_evaluations_including_initial'] = safety
            guidance['max_prompt_rewrites'] = min(int(guidance.get('max_prompt_rewrites', safety - 1)), safety - 1)
    if 'regular_critic_evaluations' in guidance:
        guidance['max_prompt_rewrites'] = max(0, int(guidance['regular_critic_evaluations']) - 1)
    return (enabled, safety, guidance, sk.body or '')

def _enqueue_review_task(self, shot: _model_Shot, shot_cursor: int) -> bool:
    from workflows.vol.tasks import _review_node_id as _local_review_node_id
    from tools.registry import _ready as _host_ready
    enabled = True
    try:
        selected = self._stage_skill('critic', 'Configure VOL video clip critique dimensions and review loop')
        enabled = bool(selected.config_get('review_loop.enabled', True)) if selected else True
    except Exception:
        enabled = True
    if not enabled:
        print(f"{'[vol][orch] 质检在 skill 里关闭（enabled=false），不追加 '}{shot.id}{' 的 review 任务'}")
        return False
    if not (shot.video and _host_ready(Path(shot.video))):
        return False
    rid = _local_review_node_id(shot.id)
    if any((it.get('node_id') == rid for it in self.state.plan_todo)):
        return False
    review_item = {'node_id': rid, 'artifacts': {'video': ''}, 'status': 'pending', 'review_of': shot.id}
    insert_at = min(shot_cursor + 1, len(self.state.plan_todo))
    self.state.plan_todo.insert(insert_at, review_item)
    self.state.save_todo()
    return True

def _whitebox_review_budget(self, context: dict, candidates: list[dict], guidance: dict, last_report: dict) -> dict:
    """Derive stage budgets from persisted successful video reviews on every resume."""
    from workflows.vol.tasks import _is_material_fallback_candidate as _local_is_material_fallback_candidate
    from tools.blender.delivery import confirmed_appearance_issues
    if not (getattr(self, 'blender_previs', False) and context.get('model', getattr(self, 'video_model', None)) == 'minimax-h3' and ('regular_critic_evaluations' in guidance)):
        return {}
    regular = sum((not _local_is_material_fallback_candidate(c) for c in candidates))
    anchored = len(candidates) - regular
    regular_limit = max(1, int(guidance['regular_critic_evaluations']))
    anchor_limit = max(1, int(guidance.get('first_frame_critic_evaluations', 2)))
    rejected = context.get('first_frame_fallback_status') == 'rejected'
    eligible = bool(confirmed_appearance_issues(last_report))
    from vol.context import apply_contract
    opening_policy = apply_contract(context)
    fixed_follow = bool(opening_policy.get('follow_tail_as_first_frame') and opening_policy.get('follow_last_frame'))
    initial = fixed_follow or bool(context.get('previs_initial_first_frame')) or any((c.get('finished_first_frame_origin') == 'initial_previs' for c in candidates))
    if initial:
        return {'review_phase': 'regular', 'regular_critic_completed': regular, 'first_frame_critic_completed': 0, 'regular_critic_limit': regular_limit, 'first_frame_critic_limit': anchor_limit, 'confirmed_appearance_defect': eligible, 'first_frame_fallback_required': False, 'review_budget_exhausted': regular >= regular_limit}
    phase = 'first_frame' if anchored or (regular >= regular_limit and eligible) else 'regular'
    return {'review_phase': phase, 'regular_critic_completed': regular, 'first_frame_critic_completed': anchored, 'regular_critic_limit': regular_limit, 'first_frame_critic_limit': anchor_limit, 'confirmed_appearance_defect': eligible, 'first_frame_fallback_required': False, 'first_frame_fallback_eligible': regular >= regular_limit and eligible and (not anchored) and (not rejected), 'review_budget_exhausted': rejected or anchored >= anchor_limit or (regular >= regular_limit and (not anchored) and (not eligible))}

def _enforce_whitebox_review_budget(self, plan, review_done, context, shot, round_idx, last_report, safety):
    """Validate limits without inserting, deleting or choosing workflow steps."""
    from workflows.vol.planner import validate_steps
    validate_steps(plan, context)
    exhausted = round_idx >= safety or context.get('review_budget_exhausted')
    if exhausted and (not review_done):
        raise RuntimeError('Review budget exhausted; the workflow must finalize the reviewed candidates')
    if exhausted:
        allowed = _review_policy(self)['closing_tools']
        if any((step.get('tool') not in allowed for step in plan)):
            raise ValueError('The closing table may not submit another candidate or assessment')
    return (plan, review_done)

def _archive_review_candidate(self, shot: _model_Shot, number: int, video: Path, report: Optional[dict]=None) -> dict:
    """Keep an independent copy of each reviewed video and bind its report to its bytes."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    with video.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    name = f'cand{number}'
    folder = self.run_dir / 'render' / 'review_versions' / shot.id / name / digest
    folder.mkdir(parents=True, exist_ok=True)
    archived_video = folder / f'{name}.mp4'
    if not archived_video.exists():
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            shutil.copyfile(video, temporary)
            with temporary.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                    raise RuntimeError(f'Video changed during review archival: {video}')
            temporary.replace(archived_video)
        finally:
            temporary.unlink(missing_ok=True)
    binding = {'candidate': name, 'archive_video': str(archived_video), 'video_sha256': digest}
    if report is not None:
        record = {**binding, 'review': report}
        review_digest = hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        report_path = folder / f'review_{review_digest}.json'
        if not report_path.exists():
            _state_io_write_json_atomic(report_path, record)
        binding['archive_review'] = str(report_path)
    return binding

def _execute_review_item(self, item: dict, context: dict):
    from workflows.vol.tasks import _is_material_fallback_candidate as _local_is_material_fallback_candidate
    from workflows.vol.tasks import _review_shot_id as _local_review_shot_id
    from tools.registry import _ready as _host_ready
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    shot_id = _local_review_shot_id(item.get('node_id', ''))
    shot = self.state._find_shot(shot_id)
    scene = next((s for s in self.film.scenes if s.id == shot.scene_id), None) if shot is not None else None
    if shot is None or scene is None:
        print(f"[vol][orch][review] {shot_id}{' 在 film 里找不到，跳过质检'}")
        return None
    if not (shot.video and _host_ready(Path(shot.video))):
        print(f"[vol][orch][review] {shot_id}{' 视频未就绪，跳过质检'}")
        return None
    _enabled, safety_max_rounds, guidance, _ = _load_critic_loop_cfg(self)
    state_path = self.run_dir / 'render' / 'critic' / f'{shot_id}_review_state.json'
    saved = json.loads(state_path.read_text(encoding='utf-8')) if state_path.is_file() else {}
    if saved.get('done'):
        return {'shot_id': shot_id, 'final_video': saved.get('current_final'), 'rounds': saved.get('round_index', 0)}
    from tools.review.acceptance import accepted_shot
    human = accepted_shot(self.run_dir, shot_id)
    if human:
        _archive_review_candidate(self, shot, int(saved.get('round_index') or 0) + 1, Path(shot.video))
        _promote_candidate(self, shot, Path(human['candidate']))
        closing = [{'tool': 'world-state-record', 'skills': ['memory-record'], 'inputs_override': {'shot_id': shot_id}}]
        _run_review_plan(self, closing, context, shot=shot, last_report=saved.get('last_report') or {})
        _state_io_write_json_atomic(state_path, {**saved, 'done': True, 'active_plan': None, 'current_final': str(shot.video), 'human_acceptance': human})
        _state_io_write_json_atomic(state_path.with_name(shot_id + '_loop.json'), {'shot_id': shot_id, 'selected_video': human['candidate'], 'deliverable_video': str(shot.video), 'selected_last_frame': shot.last_frame, 'selection_authority': 'explicit_human_acceptance', 'human_acceptance': human, 'selected_aggregate': None, 'selected_scores': {}, 'candidates': saved.get('candidates') or []})
        print(f'[vol][orch][review] {shot_id} accepted by the user; native assessments preserved')
        return {'shot_id': shot_id, 'final_video': str(shot.video), 'rounds': saved.get('round_index', 0), 'human_acceptance': human}
    candidates: list[dict] = list(saved.get('candidates') or [])
    current_final = str(saved.get('current_final') or shot.video)
    last_report: dict = dict(saved.get('last_report') or {})
    round_idx = int(saved.get('round_index') or 0)
    active_plan = saved.get('active_plan')
    if round_idx == 0:
        _archive_review_candidate(self, shot, 1, Path(shot.video))

    def _checkpoint(done: bool=False) -> None:
        from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
        _state_io_write_json_atomic(state_path, {'done': done, 'round_index': round_idx, 'candidates': candidates, 'current_final': current_final, 'last_report': last_report, 'active_plan': active_plan})

    def _close_out():
        nonlocal current_final
        current_final = _finalize_review_deliverable(self, shot, candidates, current_final, guidance)
    while round_idx <= safety_max_rounds:
        context = dict(context)
        context['completed_prompt_rewrites'] = sum((c.get('round_index', 0) > 0 and (not _local_is_material_fallback_candidate(c)) for c in candidates))
        context['prompt_rewrite_limit'] = guidance.get('max_prompt_rewrites')
        context['first_frame_fallback_attempted'] = any((_local_is_material_fallback_candidate(c) for c in candidates))
        context['active_review_route'] = ('takewise' if any(step.get('tool') == 'video-gen-takewise-from-previs' for step in (active_plan or [])) else None)
        fallback_manifest = Path(context.get('work_dir') or self.run_dir) / 'material_fallback' / 'manifest.json'
        context['first_frame_fallback_status'] = json.loads(fallback_manifest.read_text()).get('status') if fallback_manifest.is_file() else 'not_started'
        context.update(_whitebox_review_budget(self, context, candidates, guidance, last_report))
        if context.get('review_phase'):
            safety_max_rounds = min(safety_max_rounds, context['regular_critic_limit'] + context['first_frame_critic_limit'])
            context['prompt_rewrite_limit'] = context['regular_critic_limit'] - 1
            print(f"[vol][orch][review] {shot_id}{' critic 常规 '}{context['regular_critic_completed']}/{context['regular_critic_limit']}{'，首帧 '}{context['first_frame_critic_completed']}/{context['first_frame_critic_limit']}{'，下一阶段='}{context['review_phase']}")
        try:
            if active_plan:
                plan, review_done, chosen_video = (active_plan, False, None)
            else:
                plan, review_done, chosen_video = _plan_review_round(self, shot, scene, round_idx, last_report, candidates, current_final, guidance, safety_max_rounds, context)
        except Exception as e:
            _checkpoint()
            raise RuntimeError(f"review {shot_id}{' 第'}{round_idx}{'轮规划失败'}") from e
        plan, review_done = _enforce_whitebox_review_budget(self, plan, review_done, context, shot, round_idx, last_report, safety_max_rounds)
        if chosen_video:
            selected = Path(chosen_video)
            if not selected.is_absolute():
                selected = self.run_dir / selected
            allowed = {str(Path(c['video_path']).resolve()) for c in candidates if c.get('video_path')}
            allowed.add(str(Path(current_final).resolve()))
            if str(selected.resolve()) not in allowed or not selected.is_file():
                raise ValueError('The LLM may select only a recorded ready candidate')
            if selected.resolve() != Path(current_final).resolve():
                _promote_candidate(self, shot, selected)
                current_final = str(shot.video)
        if review_done:
            print(f"[vol][orch][review] {shot_id}{' 结束本镜评审（review_done=true），按工作流选择定稿并刷新尾帧后执行收手 plan'}")
            if not plan:
                _checkpoint()
                raise RuntimeError(f"review {shot_id}{' 收手计划为空，缺少记忆记录'}")
            _close_out()
            if plan:
                try:
                    _run_review_plan(self, plan, context, shot=shot, last_report=last_report)
                except Exception as e:
                    _checkpoint()
                    raise RuntimeError(f"review {shot_id}{' 收手步骤失败'}") from e
            _checkpoint(done=True)
            break
        if chosen_video and _host_ready(Path(chosen_video)) and (str(chosen_video) != str(current_final)):
            _promote_candidate(self, shot, Path(chosen_video))
            current_final = str(shot.video)
            print(f"[vol][orch][review] {shot_id}{' LLM 选中候选 '}{chosen_video}{' 覆盖真产物'}")
        if not plan:
            _checkpoint()
            raise RuntimeError(f"review {shot_id}{' 第'}{round_idx}{'轮无可执行计划'}")
        take_step = next((step for step in plan if step.get('tool') == 'video-gen-takewise-from-previs'), None)
        if take_step or any((step.get('tool') == 'video-gen-from-previs' for step in plan)):
            active_plan = plan
            _checkpoint()
        try:
            result = _run_review_plan(self, plan, context, shot=shot, last_report=last_report)
        except Exception as e:
            _checkpoint()
            if any((step.get('tool') == 'previs-real-first-frame' for step in plan)) and context.get('first_frame_fallback_status') != 'rejected' and fallback_manifest.is_file() and (json.loads(fallback_manifest.read_text()).get('status') == 'rejected'):
                print(f"[vol][orch][review] {shot_id}{' 首帧视觉检查未通过，返回规划器收尾'}")
                continue
            raise RuntimeError(f"review {shot_id}{' 第'}{round_idx}{'轮执行失败'}") from e
        report = result if isinstance(result, dict) else {}
        if take_step:
            take_options = self._resolve_plan_step_paths(dict(take_step.get('inputs_override') or {}))
            take_work = Path(take_options.get('takewise_work_dir') or Path(context['work_dir']) / 'h3_takewise')
            report.update(execution_strategy='takewise', take_prompt_manifest=str(take_work / 'manifest.json'))
        last_report = report
        cand_video = report.get('video')
        print(f"[vol][orch][review] {shot_id}{' 第'}{round_idx}{'轮 flagged='}{report.get('flagged')} action={report.get('action')} agg={report.get('aggregate')} video={cand_video}")
        archive = _archive_review_candidate(self, shot, round_idx + 1, Path(cand_video), report) if cand_video else {}
        candidates.append({**archive, 'round_index': round_idx, 'aggregate': report.get('aggregate'), 'flagged': report.get('flagged') or [], 'video_path': str(cand_video) if cand_video else None, 'action': report.get('action'), 'issues': report.get('issues') or [], 'finished_first_frame': report.get('finished_first_frame'), 'finished_first_frame_origin': report.get('finished_first_frame_origin'), 'review_phase': 'first_frame' if _local_is_material_fallback_candidate(report) else 'regular', 'scores': report.get('scores') or {}, 'execution_strategy': report.get('execution_strategy', 'whole'), 'take_prompt_manifest': report.get('take_prompt_manifest')})
        active_plan = None
        round_idx += 1
        _checkpoint()
    else:
        print(f"[vol][orch][review] {shot_id}{' 达安全阀 '}{safety_max_rounds}{' 轮仍未 review_done，强制结束（防失控）'}")
        _close_out()
        _checkpoint(done=True)
    return {'shot_id': shot_id, 'final_video': current_final, 'rounds': round_idx}

def _run_review_plan(self, plan: list[dict], context: dict, shot: Optional[_model_Shot]=None, last_report: Optional[dict]=None):
    from workflows.vol.tasks import _has_submitted_previs_candidate as _local_has_submitted_previs_candidate
    from workflows.vol.tasks import _frozen_previs_candidate_prompt as _local_frozen_previs_candidate_prompt
    from workflows.vol.tasks import _review_rewrite_max_tokens as _local_review_rewrite_max_tokens
    from workflows.vol.tasks import compose_review_rewrite_material as _local_compose_review_rewrite_material
    from workflows.vol.tasks import drop_null_first_frame_keys as _local_drop_null_first_frame_keys
    from tools.registry import _ready as _host_ready
    from workflows.vol.executor import run_planned_steps as _executor_run_planned_steps
    from tools.generation.tool import bound_last_frame_path
    from vol.context import apply_contract
    context = apply_contract(context)
    fixed_follow = bool(context.get('follow_tail_as_first_frame') and context.get('follow_last_frame'))
    initial_anchor = None
    if context.get('previs_initial_first_frame'):
        from tools.blender.delivery import resolve_first_frame_inputs
        context = resolve_first_frame_inputs(context, Path(context['work_dir']))
        if context.get('finished_first_frame_origin') != 'initial_previs':
            raise ValueError('initial previs first frame must be approved before review')
        initial_anchor = context['finished_first_frame']
    names = [step.get('tool') for step in plan]
    fallback = 'previs-real-first-frame' in names
    if fixed_follow and fallback:
        raise ValueError('An uninterrupted follow reuses its prior tail; do not repaint its opening')
    if initial_anchor and fallback:
        raise ValueError('initial previs anchor cannot acquire an extra material fallback budget')
    limit = context.get('prompt_rewrite_limit')
    count = context.get('completed_prompt_rewrites', 0)
    anchored = bool(context.get('first_frame_fallback_attempted')) and initial_anchor is None
    if context.get('review_phase') and 'critic' in names:
        completed = context.get('first_frame_critic_completed', 0) if fallback or anchored else context.get('regular_critic_completed', 0)
        cap = context['first_frame_critic_limit'] if fallback or anchored else context['regular_critic_limit']
        if completed >= cap or names.count('critic') != 1:
            raise ValueError('critic stage evaluation limit reached')
    if fallback:
        from tools.blender.delivery import confirmed_appearance_issues
        if not isinstance(limit, int) or count < limit or context.get('first_frame_fallback_attempted') or (not confirmed_appearance_issues(last_report or {})):
            raise ValueError('invalid first-frame fallback: requires exhausted repairs, confirmed appearance defect and one reviewed candidate')
    elif not anchored and any((n in names for n in ('prompt-rewrite', 'previs-finalize-take-prompts'))) and isinstance(limit, int) and (count >= limit):
        raise ValueError('ordinary critic prompt rewrite limit reached')
    if 'video-gen-takewise-from-previs' in names and (anchored or fallback or context.get('finished_first_frame')):
        raise ValueError('takewise cannot use first-frame fallback')
    orig_prompt = _original_video_prompt_text(self, shot) if shot is not None else ''
    locks_first = False
    if shot is not None:
        locks_first = not getattr(self, 'blender_previs', False) and _shot_locks_first_frame(self, shot, orig_prompt)
    steps: list[dict] = []
    submitted_prompt = None
    submitted_out = None
    frozen_takewise = False
    for candidate_step in plan:
        if candidate_step.get('tool') != 'video-gen-takewise-from-previs':
            continue
        candidate_override = self._resolve_plan_step_paths(dict(candidate_step.get('inputs_override') or {}))
        take_work = Path(candidate_override.get('takewise_work_dir') or Path(context['work_dir']) / 'h3_takewise')
        frozen_takewise = (take_work / 'generation.request.json').is_file()
        if frozen_takewise and not (take_work / 'manifest.json').is_file():
            raise RuntimeError('Frozen takewise candidate has no manifest; restore it before resuming')
    for candidate_step in plan:
        if candidate_step.get('tool') != 'video-gen-from-previs':
            continue
        candidate_override = self._resolve_plan_step_paths(dict(candidate_step.get('inputs_override') or {}))
        candidate_path = candidate_override.get('out_path') or context.get('out_path')
        if not candidate_path:
            continue
        candidate_out = Path(candidate_path)
        if _local_has_submitted_previs_candidate(candidate_out):
            submitted_prompt = _local_frozen_previs_candidate_prompt(candidate_out)
            submitted_out = candidate_out
            print(f'[vol][review] resume submitted candidate with recorded prompt: {candidate_out}', flush=True)
    review_candidate = submitted_out
    for step in plan:
        if frozen_takewise and step.get('tool') in ('previs-finalize-take-prompts', 'prompt-rewrite'):
            continue
        if submitted_prompt is not None and step.get('tool') == 'prompt-rewrite':
            continue
        if submitted_prompt is not None and step.get('tool') == 'video-gen-from-previs' and _host_ready(submitted_out) and submitted_out.with_suffix('.previs_generation.source.json').is_file():
            continue
        override = self._resolve_plan_step_paths(dict(step.get('inputs_override') or {}))
        if initial_anchor:
            override.update(previs_initial_first_frame=True, finished_first_frame=initial_anchor, finished_first_frame_origin='initial_previs', follow_last_frame=context.get('follow_last_frame'))
        if fallback or anchored:
            override.update({'finished_first_frame': str(Path(context['work_dir']) / 'material_fallback' / 'real_first_frame.png'), 'completed_prompt_rewrites': count, 'prompt_rewrite_limit': limit, 'last_critic_report': last_report or {}, 'configured_video_model': context.get('configured_video_model') or context.get('model'), 'follow_last_frame': context.get('follow_last_frame')})
        if getattr(self, 'blender_previs', False) and step.get('tool') == 'previs-finalize-prompt':
            # Repair rounds rewrite the prompt after the whitebox was rendered.
            # Finalize it as a review candidate instead of requiring equality with
            # the stored planning prompt.
            override['review_candidate'] = True
        if getattr(self, 'blender_previs', False) and step.get('tool') == 'prompt-rewrite':
            output_frame_keys = ['first_frame', 'first_frame_out', 'follow_from_video']
            if not (fallback or anchored or initial_anchor or fixed_follow):
                output_frame_keys.append('follow_last_frame')
            override.update({key: None for key in output_frame_keys})
        if fixed_follow and step.get('tool') in ('prompt-rewrite', 'video-gen-from-previs'):
            override['follow_last_frame'] = context['follow_last_frame']
        if step.get('tool') in ('prompt-rewrite', 'video-gen', 'video-gen-from-previs', 'video-gen-takewise-from-previs'):
            override = _local_drop_null_first_frame_keys(override, locks_first=locks_first)
        if step.get('tool') in ('video-gen', 'video-gen-from-previs', 'video-gen-takewise-from-previs'):
            if (context or {}).get('model'):
                override['model'] = context['model']
            out = override.get('out_path') or (context or {}).get('out_path')
            if out:
                review_candidate = Path(out)
                inherited = override.get('last_frame_out') or (context or {}).get('last_frame_out')
                override['last_frame_out'] = str(bound_last_frame_path(Path(out), inherited))
                standard_first = Path(self.run_dir) / 'shots' / f'{shot.id}_first.png' if shot is not None else None
                explicit_first = bool(shot is not None and shot.first_frame and standard_first and Path(shot.first_frame) != standard_first) or '@image1 as first frame' in orig_prompt.lower()
                if step.get('tool') == 'video-gen' and not explicit_first and not fixed_follow and not (fallback or anchored or initial_anchor):
                    # A frame extracted from the original candidate is an output,
                    # not an input lock for a newly rendered cut candidate.
                    override['first_frame_out'] = str(Path(out).with_name(Path(out).stem + '_first.png'))
                if step.get('tool') in ('video-gen-from-previs', 'video-gen-takewise-from-previs'):
                    override['first_frame_out'] = str(Path(out).with_name(Path(out).stem + '_first.png'))
                    override['review_candidate'] = True
                    override['fallback_model'] = None
        if step.get('tool') == 'critic' and shot is not None:
            override['shot_id'] = shot.id
            if review_candidate is not None:
                override['video_override'] = str(review_candidate)
        material = step.get('material')
        if submitted_prompt is not None and step.get('tool') == 'critic':
            material = submitted_prompt
        if submitted_prompt is not None and step.get('tool') == 'video-gen-from-previs':
            material = submitted_prompt
        if (getattr(self, 'blender_previs', False) and submitted_prompt is None
                and step.get('tool') == 'video-gen-from-previs'):
            # Use the finalized prompt produced by the preceding repair step.
            material = None
        if step.get('tool') == 'previs-finalize-take-prompts' and shot is not None:
            material = orig_prompt
            override.update(last_critic_report=last_report or {}, review_candidate=True)
        if step.get('tool') == 'video-gen-takewise-from-previs' and shot is not None:
            material = orig_prompt
            override.update(finished_first_frame=None, follow_last_frame=None)
        if step.get('tool') == 'prompt-rewrite' and shot is not None:
            override['review_candidate'] = True
            override['max_tokens'] = _local_review_rewrite_max_tokens(override.get('max_tokens'), (context or {}).get('max_tokens'))
            material = _local_compose_review_rewrite_material(original_prompt=orig_prompt, failed_prompt=_failed_video_prompt_text(self, shot, last_report), beat=getattr(shot, 'beat', '') or '', last_report=last_report or {})
        steps.append({'tool': step.get('tool'), 'skills': list(step.get('skills') or []), 'inputs_override': override, 'material': material})
    critic = getattr(self.ctx, 'workflow_skills', {}).get('critic')
    if critic:
        steps = [dict(step, skills=[critic]) if step['tool'] == 'critic' else step for step in steps]
    context = dict(context, workflow_knowledge_body=_load_review_skill_body(self))
    self.ctx.review_engine = self
    try:
        return _executor_run_planned_steps(steps, context=context, tool_ctx=self.ctx)
    finally:
        self.ctx.review_engine = None

def _plan_review_round(self, shot: _model_Shot, scene: _model_Scene, round_idx: int, last_report: dict, candidates: list[dict], current_final: str, guidance: dict, safety_max_rounds: int, context: dict) -> tuple[list[dict], bool, Optional[str]]:
    from workflows.vol.state import _REVIEW_PLAN_SYSTEM as _local_REVIEW_PLAN_SYSTEM
    from models.runtime import default_llm as _llm_default_llm
    from models.runtime import llm_call_context as _llm_llm_call_context
    from models.runtime import parse_json as _llm_parse_json
    fallback_plan = _review_policy(self)['planning_failure_steps']
    skill_body = _load_review_skill_body(self)
    if not skill_body or not self.llm_model:
        return (fallback_plan, False, None)
    prev = json.dumps({k: last_report.get(k) for k in ('action', 'attribution', 'rewrite_hint', 'aggregate', 'flagged', 'scores', 'issues')}, ensure_ascii=False) if last_report else '(none — this is the first review round)'
    guidance_txt = json.dumps(guidance, ensure_ascii=False) if guidance else '(none)'
    cands_txt = json.dumps(candidates, ensure_ascii=False) if candidates else '(none yet — no candidate has been evaluated)'
    orig_prompt = _original_video_prompt_text(self, shot)
    from tools.generation.reference import takewise_repair_facts
    takewise_facts = takewise_repair_facts(context, last_report)
    locks_first = not getattr(self, 'blender_previs', False) and _shot_locks_first_frame(self, shot, orig_prompt)
    facts = dict(shot_id=shot.id, round_index=round_idx, whitebox_ref2va_enabled=bool(getattr(self, 'blender_previs', False)), preferred_video_model=context.get('model'), whitebox_reference_video=str(context.get('work_dir')) + '/whitebox_cuts.mp4', takewise_repair_eligible=takewise_facts['eligible'], takewise_repair_facts=takewise_facts, stage_budget={key: context.get(key) for key in ('review_phase', 'regular_critic_completed', 'regular_critic_limit', 'first_frame_critic_completed', 'first_frame_critic_limit', 'first_frame_fallback_eligible', 'review_budget_exhausted')}, completed_prompt_rewrites=context.get('completed_prompt_rewrites', 0), prompt_rewrite_limit=context.get('prompt_rewrite_limit'), first_frame_fallback_attempted=context.get('first_frame_fallback_attempted', False), first_frame_fallback_status=context.get('first_frame_fallback_status', 'not_started'), original_locks_first_frame=locks_first, original_video_prompt=orig_prompt, current_final_video=current_final, candidates_so_far=candidates, candidate_output_dir='render/critic_act', previous_round_prescription=last_report, decision_guidance=guidance, safety_cap_rounds=safety_max_rounds, style_reference_videos=context.get('style_reference_videos') or [], selected_styles=context.get('selected_styles') or [])
    user = json.dumps({'workflow': skill_body, 'tools': _tools_catalog_text(self), 'skills': [skill.catalog_line() for skill in _list_skills()], 'facts': facts}, ensure_ascii=False, default=str)
    try:
        with _llm_llm_call_context(role='orchestrator-review-plan', shot_id=shot.id, review_round=round_idx):
            raw = _llm_default_llm(_local_REVIEW_PLAN_SYSTEM, user, model=self.llm_model or '', max_tokens=4000)
        obj = _llm_parse_json(raw)
    except Exception as e:
        print(f"[vol][orch][review] {shot.id}{' 第'}{round_idx}{'轮规划 LLM 失败，用降级评估：'}{type(e).__name__}: {str(e)[:140]}")
        return (fallback_plan, False, None)
    review_done = bool(obj.get('review_done', False))
    chosen_video = _resolve_chosen_video(self, obj.get('chosen_video'), shot.id, round_idx)
    plan = obj.get('plan') or []
    if not isinstance(plan, list):
        plan = []
    valid_names = _tool_names(self)
    cleaned: list[dict] = []
    for step in plan:
        if not isinstance(step, dict):
            continue
        from tools.registry import resolve
        try:
            tname, overrides = resolve(step.get('tool'), step.get('inputs_override'))
        except ValueError:
            continue
        if tname not in valid_names:
            print(f"[vol][orch][review] {shot.id}{' 规划出目录外工具 '}{tname!r}{'，丢弃该步'}")
            continue
        cleaned.append({'tool': tname, 'skills': list(step.get('skills') or []), 'inputs_override': overrides, 'material': step.get('material')})
    return (cleaned, review_done, chosen_video)

def _resolve_chosen_video(self, chosen: Any, shot_id: str, round_idx: int) -> Optional[str]:
    if not isinstance(chosen, str) or not chosen.strip():
        return None
    s = chosen.strip()
    try:
        p = Path(s)
        abs_p = p if p.is_absolute() else self.state.resolve_relative_path(s)
        return str(abs_p)
    except Exception as e:
        print(f"[vol][orch][review] {shot_id}{' 第'}{round_idx}{'轮 chosen_video 路径非法，忽略：'}{type(e).__name__}: {str(e)[:120]}")
        return None

def _original_video_prompt_text(self, shot: _model_Shot) -> str:
    if getattr(self, 'blender_previs', False):
        p = Path(self.run_dir) / 'shots' / f'{shot.id}_work' / 'final_video_prompt.txt'
        if p.is_file():
            return p.read_text(encoding='utf-8').strip()
    text = _video_prompt_text_for_stem(self, shot.id)
    if text:
        return text
    return (shot.video_prompt or '').strip()

def _failed_video_prompt_text(self, shot: _model_Shot, last_report: Optional[dict]) -> str:
    if last_report and last_report.get('take_prompt_manifest'):
        path = Path(last_report['take_prompt_manifest'])
        try:
            records = json.loads(path.read_text())['takes']
            return '\n\n'.join(f"Take {index}:\n{Path(record['prompt']).read_text().strip()}" for index, record in enumerate(records, 1))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise RuntimeError('Reviewed takewise candidate is missing its submitted prompts') from exc
    video = ''
    if last_report:
        video = str(last_report.get('video') or '')
    stem = Path(video).stem if video else ''
    if stem:
        actual = Path(video).with_suffix('.prompt.txt')
        if actual.is_file() and actual.read_text().strip():
            return actual.read_text().strip()
        if getattr(self, 'blender_previs', False) and stem == shot.id:
            actual = self.run_dir / 'shots' / f'{shot.id}_work' / 'final_video_prompt.txt'
            if actual.is_file() and actual.read_text().strip():
                return actual.read_text().strip()
        text = _video_prompt_text_for_stem(self, stem)
        if text:
            return text
    return _original_video_prompt_text(self, shot)

def _video_prompt_text_for_stem(self, stem: str) -> str:
    if not stem:
        return ''
    p = Path(self.run_dir) / 'prompts' / f'video_{stem}.txt'
    try:
        if p.is_file():
            return p.read_text(encoding='utf-8').strip()
    except OSError:
        pass
    return ''

def _shot_locks_first_frame(self, shot: _model_Shot, orig_prompt: str='') -> bool:
    from tools.registry import _ready as _host_ready
    text = orig_prompt or _original_video_prompt_text(self, shot)
    if '@image1 as first frame' in text.lower():
        return True
    if shot.first_frame and _host_ready(Path(shot.first_frame)):
        return True
    return _host_ready(Path(self.run_dir) / 'shots' / f'{shot.id}_first.png')

def _load_review_skill_body(self) -> str:
    body = getattr(self, '_review_skill_body_cache', None)
    if body is None:
        selected = self._stage_skill('review', 'Plan VOL video review rounds, revisions and final choice')
        body = selected.body or '' if selected else ''
        self._review_skill_body_cache = body
    return body

def _tool_names(self) -> set:
    from tools.registry import list_tools as _lt
    from tools.registry import profiles
    return {name for name, spec in profiles().items() if spec['tool'] != 'diagnostics'}

def _tools_catalog_text(self) -> str:
    from tools.registry import list_tools
    return '\n'.join((tool.catalog_line() for tool in list_tools()))

def _promote_candidate(self, shot: _model_Shot, cand: Path) -> None:
    if not shot.video:
        return
    final = Path(shot.video)
    if Path(cand).resolve() != final.resolve():
        with tempfile.TemporaryDirectory(dir=final.parent) as temporary:
            staged = Path(temporary) / final.name
            shutil.copyfile(cand, staged)
            staged.replace(final)
        print(f"[vol][orch][review] {shot.id}{' 候选 '}{Path(cand).name}{' 已覆盖真产物 '}{final.name}")
    _refresh_shot_last_frame(self, shot)

def _refresh_shot_last_frame(self, shot: _model_Shot) -> None:
    from tools.registry import _ready as _host_ready
    if not (shot.video and _host_ready(Path(shot.video))):
        return
    final = Path(shot.video)
    last = final.with_name(final.stem + '_last.png')
    with tempfile.TemporaryDirectory(dir=final.parent) as temporary:
        staged = Path(temporary) / last.name
        self.ctx.extract_last_frame_fn()(final, staged)
        if not _host_ready(staged):
            raise RuntimeError(f'{shot.id}: selected video has no extracted final frame')
        staged.replace(last)
    state = getattr(self, 'state', None)
    if state is not None:
        state.register(shot.id, 'last_frame', last)
    shot.last_frame = str(last)
    print(f"[vol][orch][review] {shot.id}{' 尾帧已按定稿视频刷新 -> '}{last.name}")

def _finalize_review_deliverable(self, shot: _model_Shot, candidates: list[dict], current_final: str, guidance: dict) -> str:
    from workflows.vol.tasks import _num as _local_num
    from tools.registry import _ready as _host_ready
    pass_score = _local_num((guidance or {}).get('pass_score')) or 8.0
    source = current_final
    source = source or current_final
    if source and _host_ready(Path(source)):
        if Path(source).resolve() != Path(current_final).resolve():
            print(f"[vol][orch][review] {shot.id}{' 按工作流选择定稿 '}{Path(source).name}{'（覆盖 '}{Path(current_final).name}）")
        _promote_candidate(self, shot, Path(source))
    else:
        _refresh_shot_last_frame(self, shot)
        source = str(shot.video) if shot.video else current_final
    _write_review_loop_record(self, shot, candidates, source)
    from tools.blender.continuity import mark_shot_memory_final
    mark_shot_memory_final(Path(self.run_dir), shot.id, final_video=shot.video, final_last_frame=shot.last_frame)
    return str(shot.video) if shot.video else source

def _write_review_loop_record(self, shot: _model_Shot, candidates: list[dict], selected: Optional[str]) -> None:
    critic_dir = Path(self.run_dir) / 'render' / 'critic'
    critic_dir.mkdir(parents=True, exist_ok=True)
    selected_cand = next((c for c in candidates if c.get('video_path') and selected and (Path(c['video_path']).resolve() == Path(selected).resolve())), None)
    payload = {'shot_id': shot.id, 'selected_video': selected, 'deliverable_video': shot.video, 'selected_last_frame': shot.last_frame, 'selected_aggregate': (selected_cand or {}).get('aggregate'), 'selected_action': (selected_cand or {}).get('action'), 'selected_scores': (selected_cand or {}).get('scores') or {}, 'candidates': candidates}
    out = critic_dir / f'{shot.id}_loop.json'
    try:
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f"[vol][orch][review] {shot.id}{' 已记录 '}{len(candidates)}{' 版 critic 分数 -> '}{out.name} selected={(Path(selected).name if selected else None)} agg={(selected_cand or {}).get('aggregate')}")
    except Exception as e:
        print(f"[vol][orch][review] {shot.id}{' 落 loop 分数失败（不阻断）：'}{type(e).__name__}: {str(e)[:120]}")
