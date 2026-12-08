from __future__ import annotations
from models.capabilities import model_features
from pathlib import Path
from typing import Optional
from workflows.vol.planner import Step as _Step

def _initial_first_frame_enabled(context: dict) -> bool:
    """This mode is a persisted run fact, never an LLM step override."""
    enabled = context.get('previs_initial_first_frame', False)
    if type(enabled) is not bool:
        raise ValueError('previs_initial_first_frame must be a boolean runtime setting')
    if not enabled:
        return False
    video_model = str(context.get('configured_video_model') or context.get('video_model') or '')
    if not context.get('blender_previs'):
        raise ValueError('Initial first-frame generation requires Blender previs')
    if not model_features(video_model).get('initial_first_frame'):
        raise ValueError('Initial first-frame generation requires the MiniMax-H3 route with full reference video support')
    if str(context.get('execution_strategy') or 'whole').strip().lower() != 'whole':
        raise ValueError('Initial first-frame generation does not support takewise mode; use the full whitebox reference')
    return True

def _initial_first_frame_steps(steps: list[_Step], skill_name: str, context: dict) -> list[_Step]:
    """Validate the full plan before execution; insert the opted-in image step."""
    enabled = _initial_first_frame_enabled(context)
    initial_tool = 'previs-initial-first-frame'
    if context.get('follow_tail_as_first_frame'):
        steps = [step for step in steps if step.tool != initial_tool]
    for step in steps:
        if step.tool == initial_tool and (not enabled):
            raise ValueError('Initial first-frame generation is disabled; the LLM cannot enable a paid image step on its own')
        if enabled and (step.tool in ('previs-finalize-take-prompts', 'video-gen-takewise-from-previs', 'previs-real-first-frame', 'video-gen') or str(step.inputs_override.get('execution_strategy') or 'whole').strip().lower() != 'whole'):
            raise ValueError('Initial first-frame generation only supports the full whitebox path; do not add fallback stages or takewise mode')
    return steps

def _skill_text_for(names: list[str]) -> str:
    from workflows.vol.executor import load_skill as _executor_load_skill
    parts: list[str] = []
    for name in names:
        try:
            sk = _executor_load_skill(name)
        except KeyError as exc:
            raise ValueError(f"{'Resolver referenced an unregistered skill: '}{name}") from exc
        if sk.body and sk.body.strip() not in parts:
            parts.append(sk.body.strip())
    return '\n\n'.join((p for p in parts if p))

def _model_for(tool_name: str, context: dict) -> Optional[str]:
    from tools.registry import load_tool as _host_load_tool
    try:
        spec = _host_load_tool(tool_name)
    except KeyError:
        return None
    for slot in spec.model_slot:
        v = context.get(slot)
        if v:
            return v
    return spec.default_model or None

def _material_key_for(tool_name: str) -> str:
    from tools.registry import load_tool as _host_load_tool
    try:
        return _host_load_tool(tool_name).material_key
    except KeyError:
        return 'user_input'

def _normalize_tool_context(context):
    from tools.blender.first_frame import resolve_opening_inputs
    from vol.context import apply_contract
    return resolve_opening_inputs(apply_contract(context))

def _resolved_tool_inputs(tool_name, skills, material, context, tool_ctx, inputs_override=None, *, record_dispatch=True):
    from tools.registry import load_tool as _host_load_tool
    from workflows.vol.executor import _skill_text_for as _executor_skill_text_for
    from workflows.vol.executor import load_skill as _executor_load_skill
    from vol.context import bind_tool_inputs
    specification = _host_load_tool(tool_name)
    required = getattr(specification, 'requires_context', ())
    for key in required:
        if not context.get(key):
            raise ValueError('The tool requires an explicit run context value: ' + key)
    initial_enabled = _initial_first_frame_enabled(context)
    skills = list(dict.fromkeys((_executor_load_skill(name).name for name in skills)))
    inputs = dict(context)
    key = _material_key_for(tool_name)
    if key == 'user_input':
        inputs['user_input'] = material if isinstance(material, str) else str(material or '')
    else:
        inputs[key] = material
    inputs['model'] = _model_for(tool_name, context)
    if inputs_override:
        inputs.update(inputs_override)
    inputs['skill_text'] = _executor_skill_text_for(skills) or None
    if any((name.startswith('style-') and (not name.startswith('style-craft')) for name in skills)):
        from tools.director.tool import knowledge_context
        state = getattr(tool_ctx, 'film_state', None)
        root = getattr(state, 'run_dir', None) or context.get('out_dir')
        if root:
            inputs['skill_text'] = (inputs['skill_text'] or '') + knowledge_context(root, skills)
            if tool_name == 'vol-tool':
                from tools.director.binding import planning_requirements
                from tools.director.binding import DESIGN_CONTRACT
                targets = planning_requirements(root, skills)
                inputs['director_revision_targets'] = targets
                if targets:
                    inputs['skill_text'] += '\n' + DESIGN_CONTRACT
    for key in required:
        inputs[key] = context[key]
    inputs['mounted_skills'] = list(skills)
    for endpoint_key in ('blender_mcp_host', 'blender_mcp_port'):
        if context.get(endpoint_key) is not None:
            inputs[endpoint_key] = context[endpoint_key]
    inputs['previs_initial_first_frame'] = initial_enabled
    if context.get('follow_tail_as_first_frame') and context.get('follow_last_frame'):
        inputs['follow_last_frame'] = context['follow_last_frame']
        inputs['follow_tail_as_first_frame'] = True
        inputs['finished_first_frame'] = None
        inputs['finished_first_frame_origin'] = None
    if initial_enabled:
        inputs['blender_previs'] = context['blender_previs']
        inputs['configured_video_model'] = context.get('configured_video_model') or context.get('video_model')
        inputs['execution_strategy'] = 'whole'
    # Prompt finalization uses its configured writing/vision model; the video
    # generation model belongs to the later media-generation step.
    if tool_name in ('previs-finalize-prompt', 'previs-finalize-take-prompts'):
        inputs['model'] = _model_for(tool_name, context)
    if tool_name == 'previs-initial-first-frame':
        inputs['model'] = _model_for(tool_name, context)
        for slot in ('vlm_model', 'llm_model'):
            inputs[slot] = context.get(slot)
    if tool_name in ('video-gen', 'video-gen-from-previs', 'video-gen-takewise-from-previs') and context.get('configured_video_model'):
        inputs['model'] = context['configured_video_model']
        inputs['fallback_model'] = None
    return (bind_tool_inputs(tool_name, inputs, record_dispatch=record_dispatch), skills)
from tools.registry import ToolContext as _host_ToolContext

def _call_tool(tool_name: str, skills: list[str], material, context: dict, tool_ctx: _host_ToolContext, *, inputs_override: Optional[dict]=None):
    from tools.registry import resolve
    tool_name, inputs_override = resolve(tool_name, inputs_override)
    from tools.registry import execute_step as _host_execute_step
    from models.runtime import llm_call_context as _llm_llm_call_context
    if (tool_ctx.stop_after_whitebox or getattr(tool_ctx, 'stop_after_whitebox_draft', False)) and tool_name in ('previs-initial-first-frame', 'previs-real-first-frame', 'previs-finalize-prompt', 'previs-finalize-take-prompts', 'video-gen', 'video-gen-from-previs', 'video-gen-takewise-from-previs'):
        from vol.context import WhiteboxReady
        from vol.context import WhiteboxDraftReady
        if getattr(tool_ctx, 'stop_after_whitebox_draft', False):
            raise WhiteboxDraftReady(context['work_dir'])
        raise WhiteboxReady(context['work_dir'])
    context = _normalize_tool_context(context)
    if context.get('follow_tail_as_first_frame'):
        if tool_name == 'previs-initial-first-frame':
            return material
        if tool_name in ('previs-real-first-frame', 'image-gen', 'ground-reference'):
            raise ValueError('A follow reuses its prior tail; do not repaint or generate its opening')
    inputs, skills = _resolved_tool_inputs(tool_name, skills, material, context, tool_ctx, inputs_override)
    with _llm_llm_call_context(role=tool_name, skills=skills or None):
        result = _host_execute_step(tool_name, inputs, ctx=tool_ctx)
        if tool_ctx.stop_after_whitebox and tool_name == 'previs-refine' and (inputs.get('defer_whitebox_stop') is not True):
            from vol.context import WhiteboxReady
            raise WhiteboxReady(context['work_dir'])
        return result

def _flow_forward(res, prev, references: list[Path]) -> tuple[object, list[Path]]:
    refs = list(references)
    film_like = getattr(res, 'film', None)
    if film_like is not None and hasattr(film_like, 'all_shots'):
        return (film_like, refs)
    if hasattr(res, 'all_shots') and hasattr(res, 'scenes'):
        return (res, refs)
    if hasattr(res, 'prompt') and hasattr(res, 'reference_image'):
        new_prev = getattr(res, 'prompt', prev) or prev
        ref = getattr(res, 'reference_image', None)
        if ref is not None and ref not in refs:
            refs.append(ref)
        return (new_prev, refs)
    if hasattr(res, 'video'):
        return (str(getattr(res, 'video', '') or '') or prev, refs)
    if isinstance(res, Path):
        return (str(res), refs)
    if isinstance(res, str) and res.strip():
        return (res.strip(), refs)
    return (prev, refs)

def _splice_retrieve_into_rewrite(material, prev, last_tool: Optional[str], tool: str):
    if tool != 'prompt-rewrite' or last_tool != 'experience-retrieve':
        return material
    if not isinstance(material, str) or not material.strip():
        return material
    snippet = prev.strip() if isinstance(prev, str) else ''
    if not snippet:
        return material
    if snippet in material:
        return material
    return material.rstrip() + '\n\n[Previous successful revision examples (retrieved from the experience library)]\n' + snippet + '\n'
