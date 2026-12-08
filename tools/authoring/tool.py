"""Program authoring and operation adapters; workflow skills own ordering."""
from __future__ import annotations
import re as re
import os as os
from pathlib import Path as Path
from typing import Optional as Optional

def _extract_program(text: str) -> str:
    s = (text or '').strip()
    if not s:
        raise ValueError('vol-tool 输出为空')
    if '```' not in s:
        return s
    m = re.search('```(?:python|py)\\s*\\n(.*?)\\n```', s, re.DOTALL | re.IGNORECASE)
    if not m:
        m = re.search('```[^\\n]*\\n(.*?)\\n```', s, re.DOTALL)
    if not m:
        return s.replace('```', '').strip()
    return m.group(1).strip()

def _sanitize_program(program: str) -> str:
    """Repair single-line scene context syntax while preserving its bound variable."""
    return re.sub('(?m)^([ \\t]*)with\\s+([A-Za-z_]\\w*)\\s*:=\\s*(film\\.scene\\(.*\\))\\s*:\\s*$', '\\1with \\3 as \\2:', program).strip()
from vol.program import Film as _model_Film

def _hydrate_defaults(film: _model_Film, *, global_script: str, image_model: Optional[str], video_model: Optional[str], follow_video_model: Optional[str], default_duration: int) -> None:
    if not film.global_script.strip():
        film.global_script = global_script.strip()
    film.default_duration = default_duration
    if image_model:
        film.image_model = image_model
    if video_model:
        film.video_model = video_model
    if follow_video_model:
        film.follow_video_model = follow_video_model

def _build_user_prompt(script: str, *, image_model: str, video_model: str, follow_video_model: str, default_duration: int, feedback: Optional[str]) -> str:
    from vol.program import _model_allowed_durations as _validation_model_allowed_durations
    cut_allowed = list(_validation_model_allowed_durations(video_model))
    follow_allowed = list(_validation_model_allowed_durations(follow_video_model))
    parts = ['[Models and defaults for this run]', f'image_model = {image_model!r}', f'video_model = {video_model!r}', f'follow_video_model = {follow_video_model!r}', f'default_duration = {default_duration}', '', '[Shot and Beat program contract]', "Use with sc.shot(id='...') as shot: shot.add_beat(...).", 'Shot field: emotion, concise emotional and narrative framing for the passage. Beat fields: id, action, audience_information.', 'Optional state_in/state_out are dictionaries, continuity/dialogue are lists.', 'Preserve source facts, exact dialogue and information changes.', 'Shot is ONE request; each Beat is a story event or information change.', f"Keep each shot's events naturally feasible within {max(cut_allowed)}s, but do not choose durations or camera yet.", 'ELABORATE assigns Takes and cuts while preserving Shot and Beat IDs, events and order.', '', '[Initial script: input, NOT a shot list. Plan scene/shot and output a VOL program. If it carries meta instructions like clip count / total duration, obey them as output constraints, not as a picture to shoot.]', script.strip()]
    if feedback:
        parts += ['', '[The previous program failed LOAD/VALIDATE; fix it and re-output the complete program]', feedback]
    parts += ['', 'Output only the complete Python VOL program; no explanation, no Markdown.']
    return '\n'.join(parts)

def _validate_program(program: str, *, program_path: Optional[Path], global_script: str, image_model: str, video_model: str, follow_video_model: str, default_duration: int) -> _model_Film:
    from vol.program import CompileError as _errors_CompileError
    from vol.program import load_program as _model_load_program
    from vol.program import compile_film as _validation_compile
    source = program_path if program_path is not None else program
    try:
        film = _model_load_program(source)
        _hydrate_defaults(film, global_script=global_script, image_model=image_model, video_model=video_model, follow_video_model=follow_video_model, default_duration=default_duration)
        _validation_compile(film, stop_after='VALIDATE')
        return film
    except _errors_CompileError:
        raise
    except Exception as e:
        detail = f'{type(e).__name__}: {str(e)[:300]}'
        bad_line = getattr(e, 'text', None)
        lineno = getattr(e, 'lineno', None)
        if bad_line:
            detail += f"{'；出错行 '}{lineno}: {bad_line.strip()}"
        raise _errors_CompileError('CODING', 'LOAD_FAILED', 'program', f"{'生成的 VOL program 无法 LOAD（exec）：'}{detail}", '只输出受限 DSL 代码；不要 import/open/调用未暴露函数；with 语法只能写 with film.scene(...) as name:，禁止 :=。') from e
from models.runtime import LLMFn as _llm_LLMFn

def build_vol_program(script: str, *, llm: _llm_LLMFn, model: str, system_prompt: str, out_dir: Optional[str]=None, image_model: Optional[str]=None, video_model: Optional[str]=None, follow_video_model: Optional[str]=None, default_duration: int=8, max_tokens: int=64000, retries: int=2, director_revision_targets=None, accepted_program=None, repair_instructions=None, repair_validator=None):
    from vol.program import CompileError as _errors_CompileError
    from vol.program import Film as _model_Film
    from models.runtime import llm_call_context as _llm_llm_call_context
    from tools.registry import VolProgramResult
    script = (script or '').strip()
    if not script:
        raise _errors_CompileError('CODING', 'EMPTY_SCRIPT', 'global_script', '初始剧本为空，无法规划 VOL program。', '传入非空剧本，或用 --theme-file 指向剧本文本文件。')
    image_model = image_model or _model_Film.DEFAULT_IMAGE_MODEL
    video_model = video_model or _model_Film.DEFAULT_VIDEO_MODEL
    follow_video_model = follow_video_model or _model_Film.DEFAULT_FOLLOW_VIDEO_MODEL
    out = Path(out_dir) if out_dir else None
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / 'story.txt').write_text(script + '\n', encoding='utf-8')
    feedback: Optional[str] = repair_instructions
    previous_program = None
    last_err: Optional[BaseException] = None
    attempt_base = 0
    if out is not None and os.environ.get('VOL_PROGRAM_RESUME_ATTEMPT') == '1':
        attempts = list(out.glob('program.attempt*.py'))
        if attempts:
            latest = max(attempts, key=lambda p: p.stat().st_mtime)
            previous_program = latest.read_text()
            from vol.artifacts import write_json_atomic
            import hashlib
            write_json_atomic(out / 'program_resume_input.json', {'path': str(latest.resolve()), 'sha256': hashlib.sha256(latest.read_bytes()).hexdigest(), 'script_sha256': hashlib.sha256(script.encode()).hexdigest(), 'policy': 'Native author repairs the actual failed program; all structural and director gates remain required.'})
            feedback = 'Resume the actual unadmitted program below. Recheck all targets, retain its valid cinematic design, and fix conflicting task implementations under current fixed human facts. No prior program approval is implied.'
            attempt_base = max((int(p.stem.removeprefix('program.attempt')) for p in attempts))
    for count in range(1, retries + 2):
        attempt = attempt_base + count
        user = _build_user_prompt(script, image_model=image_model, video_model=video_model, follow_video_model=follow_video_model, default_duration=default_duration, feedback=feedback)
        if director_revision_targets:
            import json
            from tools.director.binding import DESIGN_CONTRACT
            from tools.director.binding import targets_for_author_prompt
            transported_targets = targets_for_author_prompt(director_revision_targets, output=out, mounted_system=system_prompt)
            if os.environ.get('VOL_DIRECTOR_COMPACT_PROMPT_V1') == '1':
                from tools.director.binding import INSTRUCTIONS
                design_instruction = '' if DESIGN_CONTRACT in system_prompt else DESIGN_CONTRACT
                user += '\n' + INSTRUCTIONS + '\n' + design_instruction + '\nPUBLISHED REVISION TARGETS\n' + json.dumps(transported_targets, ensure_ascii=False)
            else:
                user += '\n' + DESIGN_CONTRACT + '\nPUBLISHED REVISION TARGETS\n' + json.dumps(transported_targets, ensure_ascii=False)
        if accepted_program:
            user += '\nACTUAL ACCEPTED BASE PROGRAM — preserve every part outside the explicit repair scope. This is not an unadmitted draft and prior completed film segments remain immutable.\n' + accepted_program
        if previous_program:
            user += '\nACTUAL PREVIOUS UNADMITTED PROGRAM TO REPAIR\n' + previous_program
        with _llm_llm_call_context(role='vol-tool', attempt=attempt):
            raw = llm(system_prompt, user, model=model, max_tokens=max_tokens)
        try:
            program = _sanitize_program(_extract_program(raw))
        except ValueError as exc:
            last_err = exc
            feedback = str(exc)
            if out is not None:
                (out / f'_llm_raw_write_attempt{attempt}.txt').write_text(raw, encoding='utf-8')
            continue
        attempt_path = None
        if out is not None:
            (out / f'_llm_raw_write_attempt{attempt}.txt').write_text(raw, encoding='utf-8')
            attempt_path = out / f'program.attempt{attempt}.py'
            attempt_path.write_text(program.rstrip() + '\n', encoding='utf-8')
        try:
            film = _validate_program(program, program_path=attempt_path, global_script=script, image_model=image_model, video_model=video_model, follow_video_model=follow_video_model, default_duration=default_duration)
            if repair_validator is not None:
                repair_validator(program, film)
            from tools.director.binding import validate_revision_design
            try:
                validate_revision_design(film, director_revision_targets or [])
            except ValueError as exc:
                raise _errors_CompileError('CODING', 'DIRECTOR_REVISION_HANDOFF', 'program', str(exc), 'Apply the published revision to the actual beat and its stage bindings; return the complete program.') from exc
        except _errors_CompileError as e:
            last_err = e
            feedback = e.to_json()
            previous_program = program
            print(f"[vol][vol-tool] attempt {attempt}{' 未通过：'}{e}")
            continue
        program_path = None
        if out is not None:
            program_path = out / 'program.py'
            program_path.write_text(program.rstrip() + '\n', encoding='utf-8')
        print(f"{'[vol][vol-tool] program 通过 LOAD+VALIDATE：'}{len(film.scenes)} scenes / {len(film.all_shots())} shots")
        return VolProgramResult(film=film, program_text=program, program_path=program_path)
    raise _errors_CompileError('CODING', 'PLANNER_FAILED', 'program', f"{'vol-tool 连续 '}{retries + 1}{' 次未生成可通过 VALIDATE 的 VOL program：'}{type(last_err).__name__}: {str(last_err)[:300]}", '查看 _llm_raw_write_attempt*.txt 与 program.attempt*.py。')
from pathlib import Path as _handlers_Path

def _tool_vol(inputs: dict, ctx: 'tools_ToolContext') -> 'tools_VolProgramResult':
    from tools.registry import _compose_system as tools__compose_system
    from tools.registry import _require_text as tools__require_text
    from tools.registry import _tool_system_prompt as tools__tool_system_prompt
    from tools.authoring.tool import build_vol_program
    script = tools__require_text(inputs, 'user_input', 'vol-tool')
    author = ctx.llm
    identity_evidence = inputs.get('identity_evidence') or []
    if isinstance(identity_evidence, (str, _handlers_Path)):
        identity_evidence = [identity_evidence]
    if identity_evidence:

        def author(system, user, *, model, max_tokens):
            return ctx.vlm(user + '\nExisting identity images are authoritative for appearance; reuse their actual hair, wardrobe and anatomy. Source film identity is separate. Do not invent replacement design descriptions or recreate these assets.', list(map(str, identity_evidence)), system_prompt=system, model=model, max_tokens=max_tokens, temperature=0)
    return build_vol_program(script, llm=author, model=inputs.get('model') or '', system_prompt=tools__compose_system(tools__tool_system_prompt('vol-tool'), inputs.get('skill_text')), out_dir=inputs.get('out_dir'), image_model=inputs.get('image_model'), video_model=inputs.get('video_model'), follow_video_model=inputs.get('follow_video_model'), default_duration=inputs.get('default_duration', 8), max_tokens=inputs.get('max_tokens', 64000), retries=inputs.get('retries', 2), director_revision_targets=inputs.get('director_revision_targets'), accepted_program=inputs.get('accepted_program'), repair_instructions=inputs.get('repair_instructions'), repair_validator=inputs.get('repair_validator'))

def _tool_vol_validate(inputs: dict, ctx: 'tools_ToolContext'):
    film = inputs.get('film')
    if film is None:
        raise ValueError("vol-validate: 需要 inputs['film']（Film 对象图）")
    from vol.program import normalize
    from vol.program import validate
    normalize(film)
    validate(film)
    return film

def _tool_vol_elaborate(inputs: dict, ctx: 'tools_ToolContext'):
    from pathlib import Path as tools_Path
    'ELABORATE creates compact take photography JSON only.\n    A separate prompt-author step later joins source/design and writes final prose.\n    '
    film = inputs.get('film')
    if film is None:
        raise ValueError("vol-elaborate: 需要 inputs['film']（Film 对象图）")
    feedback = inputs.get('feedback')
    text_paths = inputs.get('input_text_paths') or []
    if isinstance(text_paths, (str, tools_Path)):
        text_paths = [text_paths]
    evidence = []
    for raw in text_paths:
        path = tools_Path(raw).expanduser()
        if not path.is_absolute():
            path = tools_Path(inputs.get('work_dir') or inputs.get('out_dir') or '.') / path
        evidence.append({'path': str(path.resolve()), 'text': path.read_text(encoding='utf-8')})
    if evidence:
        feedback = {'user_feedback': feedback, 'declared_source_evidence': evidence}
    from tools.authoring.photography import elaborate as _elaborate
    _elaborate(film, llm=ctx.llm, model=inputs.get('model') or '', max_tokens=inputs.get('max_tokens', 32000), out_dir=inputs.get('out_dir'), retries=inputs.get('retries', 2), extra_skill_text=inputs.get('skill_text'), mounted_skills=inputs.get('mounted_skills'), style_reference_videos=inputs.get('style_reference_videos'), feedback=feedback)
    return film

def _tool_vol_shot_prompts(inputs: dict, ctx: 'tools_ToolContext'):
    from tools.authoring.photography import has_narrative
    from tools.authoring.prompts import export_shot_prompts
    film = inputs['film']
    if has_narrative(film):
        export_shot_prompts(film, inputs['out_dir'], llm=ctx.llm, model=inputs.get('model') or ctx.prompt_rewrite_model, max_tokens=min(inputs.get('max_tokens') or 12000, 12000), allow_llm=not inputs.get('skip_llm'), skill_text=inputs.get('skill_text'))
    return film

def _tool_prompt_rewrite(inputs, ctx):
    from tools.authoring.prompts import rewrite_prompt
    return rewrite_prompt(inputs, ctx)

def _tool_ground_film(inputs: dict, ctx: 'tools_ToolContext'):
    film = inputs.get('film')
    if film is None:
        raise ValueError("ground-film: 需要 inputs['film']（Film 对象图）")
    from tools.authoring.prompts import grounder_ground as _ground
    _ground(film, image_dir=inputs.get('reference_dir'), vlm=ctx.vlm, model=inputs.get('model'))
    return film

def _tool_ground_reference(inputs: dict, ctx: 'tools_ToolContext') -> 'tools_GroundResult':
    from tools.registry import GroundResult as tools_GroundResult
    from pathlib import Path as tools_Path
    from tools.registry import _compose_system as tools__compose_system
    from tools.registry import _tool_system_prompt as tools__tool_system_prompt
    prompt = inputs.get('user_input', '') or ''
    reference_image = inputs.get('reference_image')
    if not reference_image:
        return tools_GroundResult(prompt=prompt, reference_image=None, grounded=False)
    ref = tools_Path(reference_image)
    if not ref.exists():
        return tools_GroundResult(prompt=prompt, reference_image=None, grounded=False)
    system = tools__compose_system(tools__tool_system_prompt('ground-reference'), inputs.get('skill_text'))
    kind = inputs.get('ground_kind', 'entity')
    model = inputs.get('model')
    try:
        aligned = ctx.vlm(prompt or f'Describe this {kind} reference image and align it.', [str(ref)], system_prompt=system, model=model or None, max_tokens=inputs.get('max_tokens', 2048), temperature=0.2)
        aligned = (aligned or '').strip() or prompt
    except Exception as e:
        print(f"{'[vol][tool.ground] 读参考图失败，仅作强参考不改 prompt：'}{type(e).__name__}: {str(e)[:120]}")
        return tools_GroundResult(prompt=prompt, reference_image=ref, grounded=True)
    return tools_GroundResult(prompt=aligned, reference_image=ref, grounded=True)

def author(inputs, ctx):
    """Run the selected script-to-plan skill; media execution is a separate stage."""
    from workflows.vol.executor import resolve_and_run
    from tools.registry import DeferredResult
    context = dict(inputs, workflow_stage='authoring')
    context['story'] = inputs.get('story') or inputs.get('user_input') or ''
    result = resolve_and_run('Author one executable VOL film plan.', context=context, tool_ctx=ctx, material=context['story'], model=inputs.get('llm_model'))
    if inputs.get('stop_after') in ('coding', 'build', 'elaborate', 'prompt'):
        return DeferredResult(result)
    return result
