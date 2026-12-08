"""BUILD: validate, ground and elaborate the existing VOL program."""
from __future__ import annotations
import json
import os
from pathlib import Path
from typing import Optional
from vol.program import Film as _model_Film
from tools.registry import ToolContext as _host_ToolContext
from workflows.vol.state import _ready
from workflows.vol.orchestrator import Orchestrator
from workflows.vol.workflow import PLANNER_MAX_TOKENS

def _coerce_text(value, *, where: str) -> Optional[str]:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        print(f"{'[vol][workflow] 警告：'}{where}{' 在 program.compiled.json 里是 '}{type(value).__name__}{' 而不是 str（'}{value!r}{'），自动拼接还原为文本。建议检查对应 program.py 里是否有多打的逗号（trailing-comma 元组陷阱）。'}")
        return ''.join((str(v) for v in value))
    return str(value)

def _apply_compiled_prompts(film: _model_Film, compiled_json: Path) -> None:
    from tools.authoring.prompts import _fix_shot_label_newlines as _photography_fix_shot_label_newlines
    from vol.program import normalize as _validation_normalize
    data = json.loads(compiled_json.read_text(encoding='utf-8'))
    if data.get('director_revision_plan') is not None:
        if getattr(film, 'director_revision_plan', []) != data['director_revision_plan']:
            raise ValueError('Compiled director revision plan differs from the native program; rebuild upstream')
    film.global_style_description = data.get('global_style_description') or film.global_style_description
    for ej in data.get('entities', []):
        e = film.find_entity(ej.get('id'))
        if e is not None:
            e.description = _coerce_text(ej.get('description'), where=f'entity={e.id}.description') or e.description
            e.anchor_image = ej.get('anchor_image') or e.anchor_image
    for scj in data.get('scenes', []):
        sc = film.find_scene(scj.get('id'))
        if sc is not None:
            sc.setting = _coerce_text(scj.get('setting'), where=f'scene={sc.id}.setting') or sc.setting
            sc.anchor_image = scj.get('anchor_image') or sc.anchor_image
    _validation_normalize(film)
    by_id = {sh['id']: sh for sc in data.get('scenes', []) for sh in sc.get('shots', [])}
    missing = []
    for shot in film.all_shots():
        rec = by_id.get(shot.id)
        vp = _coerce_text(rec.get('video_prompt') if rec else None, where=f'shot={shot.id}.video_prompt') or ''
        if not rec or not vp.strip():
            vp = _coerce_text(rec.get('beat') if rec else None, where=f'shot={shot.id}.beat') or ''
        if not rec or not vp.strip():
            missing.append(shot.id)
            continue
        shot.first_frame_prompt = None
        shot.video_prompt = _photography_fix_shot_label_newlines(vp)
        shot.notes = rec.get('notes')
    if missing:
        raise RuntimeError(f"{'compiled json 缺少 '}{len(missing)}{' 个镜头的 video_prompt: '}{missing[:8]}")

def _compiled_needs_refresh(compiled_json: Path) -> bool:
    data = json.loads(compiled_json.read_text(encoding='utf-8'))
    source_path = compiled_json.with_name('program.py')
    expected_hash = data.get('source_sha256')
    if expected_hash and source_path.is_file():
        import hashlib
        if hashlib.sha256(source_path.read_bytes()).hexdigest() != expected_hash:
            return True
    if data.get('elaborate_kind') not in {'beat_content', 'shot_take_beat_v1', 'shot_take_beat_v2', 'shot_take_beat_v3'}:
        return True
    for sc in data.get('scenes', []):
        for sh in sc.get('shots', []):
            vp = _coerce_text(sh.get('video_prompt'), where='_compiled_needs_refresh') or ''
            beat = _coerce_text(sh.get('beat'), where='_compiled_needs_refresh') or ''
            if not (vp.strip() or beat.strip()):
                return True
    return False

def _do_build(*, demo_dir: Path, film: _model_Film, tool_ctx: _host_ToolContext, llm_model: str, vlm_model: Optional[str], reference_dir: Optional[str], skip_llm: bool) -> None:
    from vol.program import normalize as _validation_normalize
    from workflows.vol.executor import resolve_and_run as _executor_resolve_and_run
    print('\n[vol] BUILD: validate object graph structure' + (' (+ ground reference images)' if reference_dir else ''))
    compiled_json = demo_dir / 'program.compiled.json'
    if _ready(compiled_json) and (not _compiled_needs_refresh(compiled_json)):
        from vol.program import validate
        _validation_normalize(film)
        validate(film)
        _apply_compiled_prompts(film, compiled_json)
        print(f'[vol] BUILD resume: reuse validated {compiled_json}')
        return
    if skip_llm:
        raise RuntimeError('--skip-llm 要求 run 目录已有完整 program.compiled.json')
    context = {'workflow_stage': 'build', 'out_dir': str(demo_dir), 'llm_model': llm_model, 'vlm_model': vlm_model, 'reference_dir': reference_dir}
    _executor_resolve_and_run('Validate the Film and bind supplied reference images.', context=context, tool_ctx=tool_ctx, material=film)

def _resume_reviewed_elaboration(demo_dir: Path, film: _model_Film, tool_ctx: _host_ToolContext) -> bool:
    """Rehydrate accepted photography from the final review archive before BUILD."""
    from vol.program import normalize as _validation_normalize
    import hashlib
    from models.runtime import parse_json
    from vol.program import validate
    from tools.authoring.photography import VERSION
    from tools.authoring.photography import _apply_design
    from tools.authoring.photography import has_narrative
    from tools.authoring.photography import validate_design
    from tools.authoring.photography import validate_narrative
    from workflows.vol.executor import _declared_json as _declared_json
    from workflows.vol.executor import _workflow_path as _workflow_path
    from workflows.vol.executor import load_skill as load_skill
    selected = tool_ctx.workflow_skills.get('elaborate')
    if not selected or not has_narrative(film):
        return False
    base = demo_dir.resolve()
    folder = _workflow_path(base, f'review_cycles/{selected}')
    if not folder.exists():
        return False
    config = _declared_json(load_skill(selected).body, 'vol-review')
    state = json.loads(_workflow_path(folder, 'state.json').read_bytes())
    if not config or state.get('status') != 'accepted':
        raise RuntimeError(f'Elaborate review is incomplete or unresolved: {folder}')
    revisions, limit, history = (state['revisions_started'], state['max_revisions'], state['history'])
    if type(revisions) is not int or type(limit) is not int or (not 0 <= revisions <= limit) or (len(history) != revisions + 1):
        raise ValueError('Elaborate review budget and history do not match')
    for i, row in enumerate(history):
        round_dir = _workflow_path(folder, f'round_{i:02d}')
        report = _workflow_path(round_dir, 'review.raw.json')
        raw = report.read_bytes()
        decision = config['accept'] if i == revisions else 'revise'
        if row['round'] != i or row['status'] != decision or row['decision'] != decision or (Path(row['raw_report']).resolve() != report) or (row['report_sha256'] != hashlib.sha256(raw).hexdigest()) or (parse_json(raw.decode('utf-8')).get('decision') != decision):
            raise ValueError(f'Elaborate review receipt changed: {report}')
    candidate = _workflow_path(folder, f'round_{revisions - 1:02d}/revision') if revisions else base
    if Path(history[-1]['candidate_dir']).resolve() != candidate or (revisions and Path(state['published_revision_dir']).resolve() != candidate):
        raise ValueError('Elaborate review does not bind the selected candidate')
    archive = _workflow_path(round_dir, 'artifacts')
    report_name = config['report_path']
    if any((_workflow_path(where, report_name).read_bytes() != raw for where in (base, archive))):
        raise ValueError('Current Elaborate review differs from its accepted report')
    for name in ('program.py', 'program.elaborated.json'):
        if len({_workflow_path(where, name).read_bytes() for where in (base, candidate, archive)}) != 1:
            raise ValueError(f'Accepted Elaborate source changed: {name}')
    approved_path = _workflow_path(archive, 'program.compiled.json')
    compiled = json.loads(approved_path.read_bytes())
    if compiled['source_sha256'] != hashlib.sha256((base / 'program.py').read_bytes()).hexdigest() or compiled['video_model'] != film.video_model or (revisions and _workflow_path(candidate, 'program.compiled.json').read_bytes() != approved_path.read_bytes()):
        raise ValueError('Accepted Elaborate compilation is incompatible with the current Program or video model')
    saved = json.loads(_workflow_path(archive, 'program.elaborated.json').read_bytes())
    scene_ids = [scene.id for scene in film.scenes if any((shot.nested for shot in scene.shots))]
    if saved['schema_version'] != VERSION or [row['id'] for row in saved['scenes']] != scene_ids:
        raise ValueError('Accepted Elaborate design does not cover the original Film')
    film.follow_video_model = compiled['follow_video_model']
    _apply_compiled_prompts(film, approved_path)
    for row in compiled['entities']:
        film.find_entity(row['id']).grounded = row['grounded']
    for row in compiled['scenes']:
        film.find_scene(row['id']).grounded = row['grounded']
    validate_narrative(film)
    for row in saved['scenes']:
        scene = film.find_scene(row['id'])
        validate_design(film, scene, row['shots'], require_directing=True)
        _apply_design(film, scene, row['shots'])
    _validation_normalize(film)
    validate(film)
    recorded = {shot['id']: shot for scene in compiled['scenes'] for shot in scene['shots']}
    for shot in film.all_shots():
        approved = recorded[shot.id]
        if (shot.cinematography, shot.resolved_duration) != (approved['cinematography'], approved['duration']):
            raise ValueError(f'Restored photography differs from accepted compilation: {shot.id}')
    print(f'[vol] ELABORATE resumed from accepted round {revisions}: {report}')
    return True

def _do_elaborate(*, demo_dir: Path, film: _model_Film, tool_ctx: _host_ToolContext, llm_model: str, max_tokens: int, skip_llm: bool, style_reference_videos: Optional[list[str]]=None, selected_styles: Optional[list[str]]=None) -> None:
    from workflows.vol.executor import resolve_and_run as _executor_resolve_and_run
    compiled_json = demo_dir / 'program.compiled.json'
    compiled_ready = _ready(compiled_json) and (not _compiled_needs_refresh(compiled_json))
    from tools.authoring.photography import has_narrative
    if has_narrative(film):
        if skip_llm:
            cache_path = demo_dir / 'program.elaborated.json'
            cached = json.loads(cache_path.read_text()) if cache_path.exists() else {}
            completed = {sc['id'] for sc in cached.get('scenes', [])}
            if not {sc.id for sc in film.scenes}.issubset(completed):
                raise RuntimeError('--skip-llm requires a complete nested ELABORATE checkpoint')
        compiled_ready = False
    if compiled_ready:
        print(f'[vol] ELABORATE skipped, reuse {compiled_json}')
        _apply_compiled_prompts(film, compiled_json)
        return
    print('\n[vol] ELABORATE: nested take photography/timing, or legacy content compilation')
    return _executor_resolve_and_run('Design photography for the authored Beats.', tool_ctx=tool_ctx, material=film, context={'workflow_stage': 'elaborate', 'llm_model': llm_model, 'max_tokens': max_tokens, 'skip_llm': skip_llm, 'out_dir': str(demo_dir), 'style_reference_videos': style_reference_videos, 'selected_styles': list(selected_styles or [])})

def _do_static_plan(*, demo_dir: Path, film: _model_Film, llm_model: str, vlm_model: Optional[str], image_model: str, video_model: str, video_resolution: str, fps: int, skip_llm: bool, tool_ctx: Optional[_host_ToolContext]=None) -> None:
    from tools.registry import ToolContext as _host_ToolContext
    from workflows.vol.executor import resolve_and_run as _executor_resolve_and_run
    plan = _executor_resolve_and_run("Compile the Film's production tasks.", material=film, tool_ctx=tool_ctx or _host_ToolContext.default(), context={'workflow_stage': 'plan', 'skip_llm': skip_llm, 'out_dir': str(demo_dir / 'render'), 'llm_model': llm_model, 'vlm_model': vlm_model, 'image_model': image_model, 'video_model': video_model, 'video_resolution': video_resolution, 'fps': fps})
    print(f'[vol] production plan -> {plan}')

def _stage_film(inputs):
    film = inputs.get('film')
    if not hasattr(film, 'all_shots'):
        raise TypeError('This production step requires the preceding Film result')
    return film

def validate(inputs, ctx):
    from pathlib import Path as _lifecycle_Path
    from workflows.vol.build import _do_build as _lifecycle_do_build
    film = _stage_film(inputs)
    _lifecycle_do_build(demo_dir=_lifecycle_Path(inputs['out_dir']), film=film, tool_ctx=ctx, llm_model=inputs['llm_model'], vlm_model=inputs.get('vlm_model'), reference_dir=inputs.get('reference_dir'), skip_llm=inputs.get('skip_llm', False))
    return film

def elaborate(inputs, ctx):
    from pathlib import Path as _lifecycle_Path
    from workflows.vol.build import _do_elaborate as _lifecycle_do_elaborate
    from workflows.vol.build import _resume_reviewed_elaboration as _lifecycle_resume_reviewed_elaboration
    film = _stage_film(inputs)
    root = _lifecycle_Path(inputs['out_dir'])
    if not _lifecycle_resume_reviewed_elaboration(root, film, ctx):
        result = _lifecycle_do_elaborate(demo_dir=root, film=film, tool_ctx=ctx, llm_model=inputs['llm_model'], max_tokens=inputs['max_tokens'], skip_llm=inputs.get('skip_llm', False), style_reference_videos=inputs.get('style_reference_videos'), selected_styles=inputs.get('selected_styles'))
        if hasattr(result, 'all_shots'):
            film = result
    return film

def prompts(inputs, ctx):
    film = _stage_film(inputs)
    from tools.authoring.photography import has_narrative as narrative_has_narrative
    if narrative_has_narrative(film):
        from workflows.vol.executor import resolve_and_run
        resolve_and_run('Write the final prompt for every admitted Shot.', material=film, tool_ctx=ctx, context={**inputs, 'workflow_stage': 'prompt'})
    return film

def prompt_preview(inputs, ctx):
    from pathlib import Path as _lifecycle_Path
    from tools.authoring.prompts import preview_first_prompt as prompt_preview_preview_first_prompt
    film = _stage_film(inputs)
    prompt_preview_preview_first_prompt(film, out_dir=_lifecycle_Path(inputs['out_dir']), ctx=ctx, model=inputs['llm_model'], max_tokens=min(inputs['max_tokens'], 12000), allow_llm=not inputs.get('skip_llm'))
    return film

def plan(inputs, ctx):
    from pathlib import Path as _lifecycle_Path
    from workflows.vol.build import _do_static_plan as _lifecycle_do_static_plan
    film = _stage_film(inputs)
    _lifecycle_do_static_plan(demo_dir=_lifecycle_Path(inputs['out_dir']), film=film, llm_model=inputs['llm_model'], vlm_model=inputs.get('vlm_model'), image_model=inputs['image_model'], video_model=inputs['video_model'], video_resolution=inputs['video_resolution'], fps=inputs['target_fps'], skip_llm=inputs.get('skip_llm', False), tool_ctx=ctx)
    return film

def compile_tasks(film: _model_Film, *, out_dir: str, tool_ctx: Optional[_host_ToolContext]=None, llm_model: Optional[str]=None, vlm_model: Optional[str]=None, image_model: Optional[str]=None, video_model: Optional[str]=None, video_resolution: str='720p', ratio: str='16:9', fps: int=30) -> Path:
    """Compile Film dependencies and output paths into program.tasks.json."""
    from tools.registry import ToolContext as _host_ToolContext
    import video_api as va
    w, h = va.resolution_to_wh(video_resolution, ratio)
    orch = Orchestrator(film, out_dir=Path(out_dir), tool_ctx=tool_ctx or _host_ToolContext.default(), image_model=image_model or film.image_model, video_model=video_model or film.video_model, follow_video_model=film.follow_video_model, llm_model=llm_model, vlm_model=vlm_model, vlm=None, w=w, h=h, ratio=ratio, resolution=video_resolution, fps=fps)
    orch.compile_tasks()
    return orch.run_dir / 'program.tasks.json'

def build(inputs, ctx):
    """Run the selected BUILD skill, which owns validation and elaboration order."""
    from workflows.vol.executor import resolve_and_run
    film = _stage_film(inputs)
    from vol.program import validate as validate_film
    result = resolve_and_run('Validate and elaborate the VOL Film without rendering media.', context=dict({key: value for key, value in inputs.items() if key not in ('requested_flow', 'active_workflow')}, workflow_stage='build', build_full_stage=True, has_reference_inputs=bool(inputs.get('reference_dir') or any(e.anchor_image for e in film.entities) or any(sc.anchor_image for sc in film.scenes))), tool_ctx=ctx, material=film)
    if hasattr(result, 'all_shots'):
        film = result
    validate_film(film)
    from tools.authoring.photography import has_narrative
    if has_narrative(film) and any((not shot.cinematography for shot in film.all_shots() if getattr(shot, 'nested', False))):
        raise ValueError('BUILD workflow did not produce required elaborated photography')
    return film

def plan_tasks(inputs: dict, ctx: 'tools_ToolContext') -> tools_Path:
    from pathlib import Path as tools_Path
    from tools.registry import register_tool as tools_register_tool
    from workflows.vol.build import compile_tasks as compile_tasks
    return compile_tasks(inputs['film'], out_dir=inputs['out_dir'], tool_ctx=ctx, llm_model=inputs.get('llm_model'), vlm_model=inputs.get('vlm_model'), image_model=inputs.get('image_model'), video_model=inputs.get('video_model'), video_resolution=inputs.get('video_resolution', '720p'), fps=inputs.get('fps', 30))
