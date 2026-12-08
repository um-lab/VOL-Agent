from __future__ import annotations

from pathlib import Path

class FirstFramePromptReady(Exception):
    allow_workflow_recovery = False

    def __init__(self, path):
        self.path = Path(path)
        super().__init__(f'First-frame prompt ready, stopped before image submission: {self.path}')

class FirstFrameReady(Exception):
    allow_workflow_recovery = False

    def __init__(self, path):
        self.path = Path(path)
        super().__init__(f'First frame reviewed, stopped before video submission: {self.path}')

class WhiteboxReady(Exception):
    allow_workflow_recovery = False

    def __init__(self, work_dir):
        self.work_dir = Path(work_dir)
        self.path = self.work_dir / 'whitebox_cuts.mp4'
        required = ('whitebox_cuts.mp4', 'whitebox.blend', 'previs_final_selection.json')
        if any((not (self.work_dir / name).is_file() for name in required)):
            raise RuntimeError('Whitebox boundary requires a rendered and reviewed source')
        super().__init__(f'Whitebox reviewed, stopped before final generation: {self.path}')

class WhiteboxDraftReady(WhiteboxReady):
    allow_workflow_recovery = False
    'A rendered candidate for external review, carrying no acceptance claim.'

    def __init__(self, work_dir):
        self.work_dir = Path(work_dir)
        self.path = self.work_dir / 'whitebox_cuts.mp4'
        if any((not (self.work_dir / name).is_file() for name in ('whitebox_cuts.mp4', 'whitebox.blend'))):
            raise RuntimeError('Whitebox draft boundary requires a rendered source')
        Exception.__init__(self, f'Whitebox draft exported, awaiting review: {self.path}')


from contextlib import contextmanager
from contextvars import ContextVar
import json
from pathlib import Path
_CURRENT = ContextVar('vol_run_contract', default={})
PREPRODUCTION_FEEDBACK_MARKER = 'NATIVE UPSTREAM SOURCE FEEDBACK'

@contextmanager
def production_contract(values, *, inherit=False):
    merged = dict(_CURRENT.get()) if inherit else {}
    if inherit:
        scopes = dict(merged.get('node_contracts') or {})
        for name, row in (values.get('node_contracts') or {}).items():
            scopes[name] = {**scopes.get(name, {}), **row}
        merged.update(values)
        if scopes:
            merged['node_contracts'] = scopes
    else:
        merged.update(values)
    token = _CURRENT.set(merged)
    try:
        yield
    finally:
        _CURRENT.reset(token)

def apply_contract(context):
    result = dict(context)
    current = _CURRENT.get()
    if current:
        result.update(current)
        result.update(_node_contract(current, context))
    return result

def _node_contract(values, context):
    """Select native-authored evidence for this node, never another shot's opening."""
    scopes = values.get('node_contracts') or {}
    candidates = [context.get('shot_id'), context.get('node_id')]
    if context.get('work_dir'):
        candidates.append(Path(context['work_dir']).name.removesuffix('_work'))
    for candidate in candidates:
        if not isinstance(candidate, str):
            continue
        key = candidate.removeprefix('__review__')
        if key in scopes:
            return scopes[key]
    return {}

def bind_tool_inputs(tool_name, inputs, *, record_dispatch=True):
    values = _CURRENT.get()
    if not values:
        return inputs
    values = {**values, **_node_contract(values, inputs)}
    result = dict(inputs)
    for key in ('director_reference_evidence', 'director_reference_frames', 'director_visual_selection', 'performance_contract', 'initial_first_frame_revision_limit', 'identity_evidence', 'director_revision_bindings', 'director_handoff_sources', 'recover_preserved_review', 'recover_unreviewed_render', 'continuous_take', 'follow_tail_as_first_frame', 'compact_whitebox_review', 'review_auxiliary_measurements', 'source_scope_authorization'):
        if key in values:
            result[key] = values[key]
    feedback = values.get('preproduction_feedback')
    if feedback and tool_name in ('prompt-rewrite', 'previs-plan', 'previs-refine', 'previs-initial-first-frame', 'previs-real-first-frame', 'previs-finalize-prompt', 'previs-finalize-take-prompts'):
        material = str(result.get('user_input') or '')
        if PREPRODUCTION_FEEDBACK_MARKER not in material:
            result['user_input'] = material + '\n' + PREPRODUCTION_FEEDBACK_MARKER + '\n' + (feedback if isinstance(feedback, str) else json.dumps(feedback, ensure_ascii=False))
    if tool_name == 'image-gen':
        result['size'] = '2048x1152'
    if tool_name == 'vlm-call' and 'critic-location-base' in (inputs.get('mounted_skills') or []):
        videos = list(result.get('videos') or [])
        result['videos'] = list(dict.fromkeys([*videos, *inputs.get('style_reference_videos', [])]))
        from tools.review.director import reference_review_context
        from tools.review.director import STYLE_REVIEW_CONTRACT
        result['skill_text'] = str(result.get('skill_text') or '') + STYLE_REVIEW_CONTRACT + reference_review_context(result, 'scene')
        result['reference_evidence_stage'] = 'scene'
        from tools.director.evidence import stage_evidence
        media, instruction = stage_evidence(result, 'scene')
        result['images'] = list(dict.fromkeys([*(result.get('images') or []), *media]))
        result['skill_text'] += instruction
        if media:
            result['preserve_image_resolution'] = True
    root = values.get('validation_run')
    if root and record_dispatch:
        p = Path(root) / 'evidence_dispatch.jsonl'
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open('a') as f:
            f.write(json.dumps({'tool': tool_name, 'rules': [r['id'] for r in result.get('director_reference_evidence', {}).get('rules', [])], 'frames': result.get('director_reference_frames', []), 'visual_routes': result.get('director_visual_selection', {}).get('routes', []), 'performance_contract': result.get('performance_contract'), 'revision_bindings': result.get('director_revision_bindings', []), 'style_images_are_not_final_video_uploads': tool_name in ('video-gen-from-previs', 'video-gen')}, ensure_ascii=False) + '\n')
    return result

def author_evidence(inputs, stage):
    """Append after the actual uploaded roster; never turn these into @image bindings."""
    if inputs.get('director_visual_selection'):
        from tools.director.evidence import stage_evidence
        media, instruction = stage_evidence(inputs, stage)
        if stage in ('storyboard', 'whitebox', 'prompt'):
            target_media, target_context = stage_evidence(inputs, 'film')
            if target_media:
                media = list(dict.fromkeys([*media, *target_media]))
                instruction += '\nREAD-ONLY TARGET-FILM EXAMPLES FOR THE AUTHOR: these exact examples were already selected by the native planner for the SAME authored takes. Inspect them so the source/prerequisite and final prompt express the intended photographic/narrative relations. This dispatch does not change their frozen rule applicability, selected reference IDs, conditions, exclusions or review stages. Film-only appearance, grain, fine acting and optical finish remain deferred in whitebox. Do not add anatomy or source people/plot/architecture. These images are author inspection evidence, never extra H3 <Picture N> upload bindings.\nACTUAL CURRENT AUTHORING STAGE: ' + stage + '\n' + target_context.replace('CURRENT STAGE film', 'TARGET RELATIONS EVENTUALLY JUDGED IN FILM')
        return (media, instruction)
    entries = [row for row in inputs.get('director_reference_frames', []) if row.get('kind') == 'arrangement' and stage in ('storyboard', 'whitebox')]
    if not entries:
        return ([], '')
    board = _CURRENT.get().get('director_arrangement_board')
    images = [board] if board and Path(board).is_file() else [row['path'] for row in entries]
    instruction = '\nAUTHOR-ONLY CHRONOLOGICAL SOURCE EVIDENCE (not generator images): ' + json.dumps(entries, ensure_ascii=False) + '\nUse actual shot sequence, attention/crop changes and event relations only where applicable. Do not infer continuous motion or unseen topology from the board. Do not assign these appended images @image labels in the final generation prompt. Original native video establishes timing; identity/location images retain their roles.'
    return (images, instruction)
