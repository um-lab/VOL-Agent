"""RUN: execute the declared production workflow and resumable task list."""
from __future__ import annotations
from typing import Callable
from models.runtime import VLMFn as _llm_VLMFn
import video_api as va
import json
import os
from pathlib import Path
from typing import Optional
from vol.program import Film as _model_Film
from tools.registry import ToolContext as _host_ToolContext
from workflows.vol.state import _ready
from workflows.vol.orchestrator import Orchestrator
from workflows.vol.workflow import PLANNER_MAX_TOKENS

def _do_run(*, demo_dir: Path, film: _model_Film, tool_ctx: _host_ToolContext, image_model: str, video_model: str, video_resolution: str, fps: int, llm_model: str, on_shot_rendered, stop_after_n_tasks: Optional[int]=None, style_reference_videos: Optional[list[str]]=None, selected_styles: Optional[list[str]]=None, vlm_model: Optional[str]=None, blender_previs: bool=False, previs_initial_first_frame: bool=False, stop_after_first_frame_prompt: bool=False, stop_after_first_frame: bool=False, stop_after_whitebox: bool=False, stop_after_whitebox_draft: bool=False, stop_after_assets: bool=False, blender_mcp_host: Optional[str]=None, blender_mcp_port: Optional[int]=None) -> None:
    """Prepare render facts; the selected workflow owns lanes and review order."""
    from workflows.vol.executor import resolve_and_run
    from tools.blender.continuity import prepare_policy as whitebox_sequence_prepare_policy
    facts = dict(workflow_stage='render', out_dir=str(demo_dir), run_dir=str(demo_dir), director_root=str(demo_dir), film=film, image_model=image_model, video_model=video_model, video_resolution=video_resolution, fps=fps, llm_model=llm_model, vlm_model=vlm_model, on_shot_rendered=on_shot_rendered, stop_after_n_tasks=stop_after_n_tasks, style_reference_videos=style_reference_videos, selected_styles=selected_styles or [], blender_previs=blender_previs, previs_initial_first_frame=previs_initial_first_frame, blender_mcp_host=blender_mcp_host, blender_mcp_port=blender_mcp_port, stop_after_first_frame_prompt=stop_after_first_frame_prompt, stop_after_first_frame=stop_after_first_frame, stop_after_whitebox=stop_after_whitebox, stop_after_whitebox_draft=stop_after_whitebox_draft, stop_after_assets=stop_after_assets, whole_whitebox_preflight=whitebox_sequence_prepare_policy(demo_dir))
    return resolve_and_run('Render the checked Film using its director bindings, asset lane, optional whole-whitebox preflight and finished-video lane. Honor the requested user boundaries.', context=facts, tool_ctx=tool_ctx, material=film)

def _stage_film(inputs):
    film = inputs.get('film')
    if not hasattr(film, 'all_shots'):
        raise TypeError('This production step requires the preceding Film result')
    return film

def render(inputs, ctx):
    from pathlib import Path as _lifecycle_Path
    from workflows.vol.run import _do_run as _lifecycle_do_run
    film = _stage_film(inputs)
    stop = inputs.get('stop_after')
    _lifecycle_do_run(demo_dir=_lifecycle_Path(inputs['out_dir']), film=film, tool_ctx=ctx, image_model=inputs['image_model'], video_model=inputs['video_model'], video_resolution=inputs['video_resolution'], fps=inputs['target_fps'], llm_model=inputs['llm_model'], vlm_model=inputs.get('vlm_model'), on_shot_rendered=inputs.get('on_shot_rendered'), stop_after_n_tasks=inputs.get('stop_after_n_tasks'), style_reference_videos=inputs.get('style_reference_videos'), selected_styles=inputs.get('selected_styles'), blender_previs=inputs.get('blender_previs', False), previs_initial_first_frame=inputs.get('previs_initial_first_frame', False), blender_mcp_host=inputs.get('blender_mcp_host'), blender_mcp_port=inputs.get('blender_mcp_port'), stop_after_first_frame_prompt=stop == 'first-frame-prompt', stop_after_first_frame=stop == 'first-frame', stop_after_whitebox=stop in ('whitebox', 'whitebox-draft'), stop_after_whitebox_draft=stop == 'whitebox-draft', stop_after_assets=stop == 'assets')
    from tools.registry import DeferredResult
    if stop or inputs.get('stop_after_n_tasks') is not None:
        return DeferredResult(film)
    return film

def bind_director(inputs, ctx):
    from workflows.vol.executor import resolve_and_run
    film = _stage_film(inputs)
    contract = resolve_and_run('Bind published director rules to this Film and its actual nodes.', context={**inputs, 'workflow_stage': 'director-binding'}, tool_ctx=ctx, material=film)
    film._production_contract = contract
    return film

def adopt_identities(inputs, ctx):
    from pathlib import Path as _lifecycle_Path
    from tools.blender.assets import adopt_identity_inputs as identity_inputs_adopt_identity_inputs
    film = _stage_film(inputs)
    identity_inputs_adopt_identity_inputs(_lifecycle_Path(inputs['run_dir']), film)
    return film

def render_lane(inputs, ctx):
    from pathlib import Path as _lifecycle_Path
    from workflows.vol.run import run_film as _scheduler_run
    from vol.context import production_contract as run_contract_production_contract
    from vol.context import FirstFrameReady as run_boundary_FirstFrameReady
    from vol.context import FirstFramePromptReady as run_boundary_FirstFramePromptReady
    film = _stage_film(inputs)
    lane = inputs.get('lane')
    if lane not in ('assets', 'whitebox', 'final'):
        raise ValueError('A render lane must be explicitly selected in the workflow')
    if lane == 'whitebox' and (not inputs.get('blender_previs')):
        raise ValueError('A whitebox render lane requires Blender whitebox capabilities')
    boundary_keys = ('stop_after_first_frame_prompt', 'stop_after_first_frame', 'stop_after_whitebox', 'stop_after_whitebox_draft')
    previous = {key: getattr(ctx, key) for key in boundary_keys}
    for key in boundary_keys:
        setattr(ctx, key, bool(inputs.get(key)))
    if lane == 'whitebox':
        ctx.stop_after_whitebox = True
    try:
        with run_contract_production_contract(getattr(film, '_production_contract', None), inherit=True):
            _scheduler_run(film, out_dir=str(_lifecycle_Path(inputs['run_dir']) / 'render'), tool_ctx=ctx, image_model=inputs['image_model'], video_model=inputs['video_model'], video_resolution=inputs['video_resolution'], fps=inputs['fps'], llm_model=inputs['llm_model'], vlm_model=inputs.get('vlm_model'), on_shot_rendered=inputs.get('on_shot_rendered'), stop_after_n_tasks=inputs.get('stop_after_n_tasks'), style_reference_videos=inputs.get('style_reference_videos') or [], selected_styles=inputs.get('selected_styles') or [], blender_previs=inputs.get('blender_previs', False), previs_initial_first_frame=inputs.get('previs_initial_first_frame', False), blender_mcp_host=inputs.get('blender_mcp_host'), blender_mcp_port=inputs.get('blender_mcp_port'), assets_only=lane == 'assets')
    except (run_boundary_FirstFrameReady, run_boundary_FirstFramePromptReady):
        from tools.registry import DeferredResult
        return DeferredResult(film)
    finally:
        for key, value in previous.items():
            setattr(ctx, key, value)
    return film

def run_film(film: _model_Film, *, out_dir: str, tool_ctx: Optional[_host_ToolContext]=None, image_model: Optional[str]=None, video_model: Optional[str]=None, video_resolution: str='720p', ratio: str='16:9', fps: int=30, llm_model: Optional[str]=None, vlm: Optional[_llm_VLMFn]=None, vlm_model: Optional[str]=None, ground_image_dir: Optional[str]=None, on_shot_rendered: Optional[Callable[..., object]]=None, stop_after_n_tasks: Optional[int]=None, style_reference_videos: Optional[list[str]]=None, selected_styles: Optional[list[str]]=None, blender_previs: bool=False, previs_initial_first_frame: bool=False, assets_only: bool=False, blender_mcp_host: Optional[str]=None, blender_mcp_port: Optional[int]=None) -> _model_Film:
    from tools.registry import ToolContext as _host_ToolContext
    from vol.program import CompileError
    tool_ctx = tool_ctx or _host_ToolContext.default()
    image_model = image_model or film.image_model
    video_model = video_model or film.video_model
    missing = [s.id for s in film.all_shots() if not (s.video_prompt or '').strip()]
    if missing:
        raise CompileError('RUN', 'PROMPT_MISSING', f'shots={missing[:5]}', f"{'有 '}{len(missing)}{' 个镜头缺 video_prompt，未编译或编译未完成。'}", '先跑 ELABORATE（BUILD），再 run。')
    import video_api as va
    out = Path(out_dir)
    w, h = va.resolution_to_wh(video_resolution, ratio)
    print(f"{'[vol][orch] RUN 目标规格 '}{w}x{h}@{fps}fps，image={image_model}，video: cut→{video_model} / follow→{(video_model if blender_previs else film.follow_video_model)}")
    orch = Orchestrator(film, out_dir=out, tool_ctx=tool_ctx, image_model=image_model, video_model=video_model, follow_video_model=film.follow_video_model, llm_model=llm_model, vlm_model=vlm_model, vlm=vlm, w=w, h=h, ratio=ratio, resolution=video_resolution, fps=fps, on_shot_rendered=on_shot_rendered, stop_after_n_tasks=stop_after_n_tasks, style_reference_videos=list(style_reference_videos or []), selected_styles=list(selected_styles or []), blender_previs=blender_previs, previs_initial_first_frame=previs_initial_first_frame, assets_only=assets_only, blender_mcp_host=blender_mcp_host, blender_mcp_port=blender_mcp_port)
    if not orch.state.planning_done:
        orch.compile_tasks()
    orch.run()
    print(f"[vol][orch] {('whitebox stage complete' if tool_ctx.stop_after_whitebox else 'all done')} -> {out}")
    return film

def render_film(film: _model_Film, *, out_dir: str, image_model: Optional[str]=None, video_model: Optional[str]=None, video_resolution: str='720p', ratio: str='16:9', fps: int=30, llm_model: Optional[str]=None, vlm_model: Optional[str]=None, ground_image_dir: Optional[str]=None, blender_mcp_host: Optional[str]=None, blender_mcp_port: Optional[int]=None, on_shot_rendered=None, **_ignored) -> _model_Film:
    from workflows.vol.run import run_film as _cap_orchestrator_run
    return _cap_orchestrator_run(film, out_dir=out_dir, image_model=image_model, video_model=video_model, video_resolution=video_resolution, ratio=ratio, fps=fps, llm_model=llm_model, vlm_model=vlm_model, blender_mcp_host=blender_mcp_host, blender_mcp_port=blender_mcp_port, ground_image_dir=ground_image_dir, on_shot_rendered=on_shot_rendered)
