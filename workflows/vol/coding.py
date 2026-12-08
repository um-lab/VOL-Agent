"""CODING: author or restore the VOL program."""
from __future__ import annotations
import json
import os
from pathlib import Path
from typing import Optional
from vol.program import Film as _model_Film
from tools.registry import ToolContext as _host_ToolContext
from workflows.vol.state import _ready
from workflows.vol.workflow import PLANNER_MAX_TOKENS

def _do_coding(*, demo_dir: Path, story: str, tool_ctx: _host_ToolContext, llm_model: str, image_model: str, video_model: str, max_tokens: int, skip_llm: bool, selected_styles: Optional[list[str]]=None) -> _model_Film:
    from vol.program import Film as _model_Film
    from vol.program import load_program as _model_load_program
    from workflows.vol.executor import resolve_and_run as _executor_resolve_and_run
    program_path = demo_dir / 'program.py'
    if _ready(program_path):
        print(f'[vol] CODING skipped, reuse {program_path}')
        film = _model_load_program(program_path)
        if not film.global_script.strip():
            film.global_script = story.strip()
        film.image_model = image_model
        film.video_model = video_model
        return film
    if skip_llm:
        raise RuntimeError('--skip-llm requires an existing program.py in the run directory; it is missing.')
    print('\n[vol] CODING: initial script → VOL program')
    context = {'workflow_stage': 'coding', 'llm_model': llm_model, 'out_dir': str(demo_dir), 'image_model': image_model, 'video_model': video_model, 'follow_video_model': os.environ.get('VOL_FOLLOW_VIDEO_MODEL') or _model_Film.DEFAULT_FOLLOW_VIDEO_MODEL, 'default_duration': 8, 'max_tokens': max_tokens or PLANNER_MAX_TOKENS, 'selected_styles': list(selected_styles or [])}
    result = _executor_resolve_and_run('Declare the script as a VOL program.\n' + story, context=context, tool_ctx=tool_ctx, material=story)
    return _text_film(result)

def _text_film(result) -> _model_Film:
    from vol.program import Film as _model_Film
    film = getattr(result, 'film', result)
    if not isinstance(film, _model_Film):
        raise TypeError(f'The text workflow must return a Film, got {type(result).__name__}')
    return film

def _do_text_assets(*, demo_dir: Path, story: str, tool_ctx: _host_ToolContext, llm_model: str, vlm_model: Optional[str], image_model: str, video_model: str, reference_dir: Optional[str], max_tokens: int, style_reference_videos: Optional[list[str]]=None, selected_styles: Optional[list[str]]=None) -> _model_Film:
    """Run the text workflow and return its Film for production."""
    from vol.program import Film as _model_Film
    from workflows.vol.executor import resolve_and_run as _executor_resolve_and_run
    print('\n[vol] TEXT ASSETS: run the selected text workflow')
    style_videos = list(style_reference_videos or [])
    context = {'workflow_stage': 'text', 'llm_model': llm_model, 'vlm_model': vlm_model, 'out_dir': str(demo_dir), 'image_model': image_model, 'video_model': video_model, 'follow_video_model': os.environ.get('VOL_FOLLOW_VIDEO_MODEL') or _model_Film.DEFAULT_FOLLOW_VIDEO_MODEL, 'default_duration': 8, 'reference_dir': reference_dir, 'style_reference_videos': style_videos, 'selected_styles': list(selected_styles or []), 'max_tokens': max_tokens or PLANNER_MAX_TOKENS}
    film = _text_film(_executor_resolve_and_run('Prepare the script through shot design.\n' + story, context=context, tool_ctx=tool_ctx, material=story))
    if not film.global_script.strip():
        film.global_script = story.strip()
    film.image_model = image_model
    film.video_model = video_model
    return film

def coding(inputs, ctx):
    from pathlib import Path as _lifecycle_Path
    from workflows.vol.coding import _do_coding as _lifecycle_do_coding
    return _lifecycle_do_coding(demo_dir=_lifecycle_Path(inputs['out_dir']), story=inputs['story'], tool_ctx=ctx, llm_model=inputs['llm_model'], image_model=inputs['image_model'], video_model=inputs['video_model'], max_tokens=inputs['max_tokens'], skip_llm=inputs.get('skip_llm', False), selected_styles=inputs.get('selected_styles'))
