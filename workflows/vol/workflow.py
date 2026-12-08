"""VOL entry: CODING, BUILD and RUN, with optional reference learning."""
from __future__ import annotations
from models.capabilities import model_features
import json
import os
from pathlib import Path
from typing import Optional
from vol.program import Film as _model_Film
from tools.registry import ToolContext as _host_ToolContext
from workflows.vol.state import _ready
import video_api as va
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
NAME = 'vol'
DESCRIPTION = 'Automatically plan scenes and shots from an initial script and generate or execute the VOL orchestration language.'
_DEFAULT_STORY = _paths_PROJECT_ROOT / 'story_scripts' / 'wuhou.clean.txt'
try:
    DEFAULT_THEME_PROMPT = _DEFAULT_STORY.read_text(encoding='utf-8').strip()
except FileNotFoundError:
    DEFAULT_THEME_PROMPT = 'An initial script suitable for generating a short video.'
PLANNER_MAX_TOKENS = 64000
WRITER_MAX_TOKENS = 4000
_VIDEO_EXTS = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v'}
WORKFLOW_STAGES = ('authoring', 'render', 'production', 'reference-production', 'text', 'coding', 'build', 'elaborate', 'prompt', 'plan', 'entity', 'scene', 'director-learning', 'director-binding', 'director-maintenance', 'entity-whitebox', 'scene-whitebox', 'shot', 'whitebox-review', 'critic', 'review', 'concat')

def _collect_video_files(*dirs) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for d in dirs:
        if not d:
            continue
        root = Path(d).expanduser()
        if not root.is_dir():
            continue
        for f in sorted(root.rglob('*')):
            if not f.is_file() or f.suffix.lower() not in _VIDEO_EXTS:
                continue
            try:
                rel = f.relative_to(root)
            except ValueError:
                continue
            if any((part.startswith('.') for part in rel.parts)):
                continue
            s = str(f.resolve())
            if s not in seen:
                seen.add(s)
                out.append(s)
    return out

def _persist_style_refs(demo_dir: Path, videos: list[str]) -> None:
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    _state_io_write_json_atomic(demo_dir / 'style_refs.json', {'videos': videos})

def _load_style_refs(demo_dir: Path) -> list[str]:
    p = demo_dir / 'style_refs.json'
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return []
    return [str(x) for x in data.get('videos') or [] if x]

def _register_learned_style(document: str, *, target_name: str, videos: list[str], demo_dir: Path, tool_ctx: _host_ToolContext) -> str:
    """Repair generated registration metadata without another model request.

    Preserve the original draft and every filmmaking rule. Only the canonical
    name, references to that exact skill identifier, and a single-reference
    placeholder in front matter can change. Existing alias files stay intact.
    """
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    import difflib
    import hashlib
    import re
    from tools.director.knowledge import _extract_skill_markdown
    from tools.director.knowledge import _parse_skill_front_matter
    from tools.director.knowledge import _sanitize_skill_name
    if not isinstance(document, str) or not document.strip():
        raise ValueError('The director learning draft must not be empty')
    extracted = _extract_skill_markdown(document)
    generated_name, description = _parse_skill_front_matter(extracted)
    if not generated_name or _sanitize_skill_name(generated_name) != generated_name or (not description):
        raise ValueError('The director learning draft lacks a valid name or description')
    if _sanitize_skill_name(target_name) != target_name or not target_name.startswith('style-'):
        raise ValueError('The director learning registration name must be a valid style-* identifier')
    closing = extracted.find('\n---', 3)
    if closing < 0 or not extracted[closing + 4:].strip():
        raise ValueError('The director learning draft lacks complete knowledge content')
    front, body = (extracted[:closing + 1], extracted[closing + 1:])
    front, replacements = re.subn('(?m)^name:[^\\r\\n]*$', f'name: {target_name}', front, count=1)
    if replacements != 1:
        raise ValueError('The director learning draft must have a top-level name field')
    if generated_name != target_name:
        body = re.sub('(?<![\\w-])' + re.escape(generated_name) + '(?![\\w-])', lambda _: target_name, body)
    source_replacement = None
    if len(videos) == 1 and 'input_reference_video.mp4' in front:
        reference = Path(videos[0]).expanduser().resolve()
        source_replacement = f"{reference.name}{'（目录：'}{reference.parent}）"
        front = front.replace('input_reference_video.mp4', source_replacement)
    repaired = front + body
    actual_name, actual_description = _parse_skill_front_matter(repaired)
    if actual_name != target_name or not actual_description:
        raise ValueError('Failed to correct director learning registration metadata')
    directory = Path(demo_dir) / 'director_learning'
    raw_path = directory / 'generated_skill.raw.md'
    if raw_path.exists():
        if raw_path.read_text(encoding='utf-8') != document:
            raise ValueError(f"{'Cannot overwrite a different original director learning draft: '}{raw_path}")
    else:
        _state_io_write_text_atomic(raw_path, document)
    difference = ''.join(difflib.unified_diff(extracted.splitlines(keepends=True), repaired.splitlines(keepends=True), fromfile='generated_skill.raw.md', tofile=f'{target_name}.md'))
    _state_io_write_text_atomic(directory / 'metadata.diff', difference)
    _state_io_write_json_atomic(directory / 'registration.json', {'generated_name': generated_name, 'registered_name': target_name, 'raw_document': 'director_learning/generated_skill.raw.md', 'raw_sha256': hashlib.sha256(document.encode('utf-8')).hexdigest(), 'reference_videos': [str(Path(video).expanduser().resolve()) for video in videos], 'source_placeholder_replacement': source_replacement, 'metadata_changes_only': True})
    from tools.director.knowledge import register_guide
    result = register_guide(repaired)
    if not isinstance(result, dict) or not result.get('written') or result.get('name') != target_name:
        raise RuntimeError('Failed to save the corrected director learning registration name; the original draft was preserved')
    return target_name

def _maybe_learn_style(*, demo_dir: Path, videos: list[str], tool_ctx: _host_ToolContext, llm_model: str, vlm_model: Optional[str], image_model: str, video_model: str, max_tokens: int, reuse_marker: bool=True) -> list[str]:
    from workflows.vol.reference import style_name_from_video as _lifecycle_style_name_from_video
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    if not videos:
        return []
    marker = demo_dir / 'style_learned.json'
    if marker.is_file() and reuse_marker and (demo_dir / 'director_learning/knowledge_packages.json').is_file():
        from tools.director.tool import load_packages
        packages = load_packages(demo_dir)
        from hashlib import sha256
        requested = {sha256(Path(p).read_bytes()).hexdigest() for p in videos}
        actual = {source['source_sha256'] for package in packages.values() for source in package['sources']}
        data = json.loads(marker.read_text(encoding='utf-8'))
        if actual == requested and set(data.get('styles') or []) == set(packages):
            print(f'[vol] reuse complete director knowledge package -> {marker}')
            return list(packages)
    from tools.director.tool import learn_complete_package
    from tools.director.tool import PACKAGE_VERSION
    from skills import load_skill
    target = _lifecycle_style_name_from_video(videos[0])
    try:
        original = load_skill(target).body
    except (KeyError, FileNotFoundError):
        original = None
    document, package = learn_complete_package(root=demo_dir / 'director_learning' / 'complete', references=videos, style_name=target, ctx=tool_ctx, model=vlm_model or va.VLM_MODEL, original=original)
    from tools.director.knowledge import publish_guide
    result = publish_guide(document, package, tool_ctx)
    if not result.get('written') or result.get('name') != target:
        raise RuntimeError('Complete director knowledge publication failed')
    _state_io_write_json_atomic(demo_dir / 'director_learning/knowledge_packages.json', {'version': PACKAGE_VERSION, 'styles': {target: package}})
    _state_io_write_json_atomic(marker, {'videos': videos, 'styles': [target], 'mode': 'complete_visual_package_v2'})
    return [target]

def _resolve_previs_config(demo_dir: Path, *, blender_previs: bool, previs_initial_first_frame: bool, video_model: str, persist: bool=True) -> tuple[bool, bool]:
    """Merge opt-in facts before clients; omitted flags preserve resumed settings."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    if type(blender_previs) is not bool or type(previs_initial_first_frame) is not bool:
        raise ValueError('The whitebox and initial first-frame flags must be booleans')
    path = demo_dir / 'previs_config.json'
    saved = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    if not isinstance(saved, dict):
        raise ValueError('previs_config.json must be an object')
    for key in ('enabled', 'previs_initial_first_frame'):
        if key in saved and type(saved[key]) is not bool:
            raise ValueError(f"{'previs_config.json 的 '}{key}{' 必须为 boolean'}")
    enabled = blender_previs or saved.get('enabled', False)
    initial = previs_initial_first_frame or saved.get('previs_initial_first_frame', False)
    if initial and (not enabled):
        raise ValueError('Initial first-frame generation requires --blender-previs')
    if initial and not model_features(video_model).get('initial_first_frame'):
        raise ValueError('Initial first-frame generation requires a configured model supporting full reference videos; resuming requires a compatible model')
    if persist and (enabled or path.is_file()):
        updated = dict(saved, enabled=enabled, previs_initial_first_frame=initial)
        if updated != saved:
            _state_io_write_json_atomic(path, updated)
    return (enabled, initial)

def _resolve_blender_endpoint_config(demo_dir: Path, *, blender_mcp_host: Optional[str]=None, blender_mcp_port: Optional[int]=None, persist: bool=True) -> tuple[str, int]:
    """Resolve CLI → resumed endpoint → environment/defaults, retaining custom fields.

    Supplying a new host without a port chooses that host's default port, rather
    than accidentally reusing the previous machine's custom port.
    """
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender_remote import endpoint
    path = demo_dir / 'previs_config.json'
    saved = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    if not isinstance(saved, dict):
        raise ValueError('previs_config.json must be an object')
    saved_host = saved.get('blender_mcp_host')
    saved_port = saved.get('blender_mcp_port')
    if saved_host is not None and (not isinstance(saved_host, str)):
        raise ValueError('previs_config.json blender_mcp_host must be a string')
    if saved_port is not None and type(saved_port) is not int:
        raise ValueError('previs_config.json blender_mcp_port must be an integer')
    if blender_mcp_host is not None and (not isinstance(blender_mcp_host, str)):
        raise ValueError('blender_mcp_host must be a string')
    if blender_mcp_port is not None and type(blender_mcp_port) is not int:
        raise ValueError('blender_mcp_port must be an integer')
    host = blender_mcp_host if blender_mcp_host is not None else saved_host
    port = blender_mcp_port
    if port is None and blender_mcp_host is None:
        port = saved_port
    host, port = endpoint(host=host, port=port)
    if persist:
        updated = dict(saved, blender_mcp_host=host, blender_mcp_port=port)
        if updated != saved:
            _state_io_write_json_atomic(path, updated)
    return (host, port)

def _workflow_selection(run_dir: Path, overrides: Optional[dict[str, str]]) -> dict[str, str]:
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from skills import load_skill
    path = run_dir / 'workflow_skills.json'
    saved = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    selected = dict(saved, **overrides or {})
    from skills.loader import active_skill_project
    project = active_skill_project() or Path(__file__).resolve().parents[2]
    defaults = project / 'skills/workflows/defaults.json'
    if not defaults.is_file():
        defaults = Path(__file__).resolve().parents[2] / 'skills/workflows/defaults.json'
    allowed = set(WORKFLOW_STAGES) | set(json.loads(defaults.read_text()))
    for stage, name in selected.items():
        if stage not in allowed:
            raise ValueError(f"Unknown VOL workflow stage: {stage}. Choose from {', '.join(sorted(allowed))}")
        selected[stage] = load_skill(name).name
    if selected != saved:
        _state_io_write_json_atomic(path, selected)
    return selected

def _run_single(demo_dir: Path, *, theme_prompt: str, llm_model: str, image_model: str, video_model: str, max_tokens: int=PLANNER_MAX_TOKENS, skip_llm: bool=False, skip_pipeline: bool=False, video_resolution: str=va.VIDEO_RESOLUTION, target_w: int=1280, target_h: int=720, target_fps: int=30, reference_dir: Optional[Path | str]=None, reference_video_dir: Optional[Path | str]=None, director_tags: Optional[list[str]]=None, stop_after: Optional[str]=None, use_orchestrator: bool=True, vlm_model: Optional[str]=None, on_shot_rendered=None, stop_after_n_tasks: Optional[int]=None, blender_previs: bool=False, previs_initial_first_frame: bool=False, blender_mcp_host: Optional[str]=None, blender_mcp_port: Optional[int]=None, workflow_skills: Optional[dict[str, str]]=None, _style_names: Optional[list[str]]=None, _style_videos: Optional[list[str]]=None) -> None:
    from workflows.vol.reference import select_styles as _lifecycle_select_styles
    from tools.registry import ToolContext as _host_ToolContext
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    from workflows.vol.executor import resolve_and_run as _executor_resolve_and_run
    from models.routing import configuration
    vlm_model = (vlm_model or '').strip() or configuration()['bindings']['vision']['model']
    demo_dir = Path(demo_dir)
    demo_dir.mkdir(parents=True, exist_ok=True)
    endpoint_explicit = blender_mcp_host is not None or blender_mcp_port is not None
    blender_mcp_host, blender_mcp_port = _resolve_blender_endpoint_config(demo_dir, blender_mcp_host=blender_mcp_host, blender_mcp_port=blender_mcp_port, persist=False)
    blender_previs, previs_initial_first_frame = _resolve_previs_config(demo_dir, blender_previs=blender_previs, previs_initial_first_frame=previs_initial_first_frame, video_model=video_model)
    if stop_after in ('first-frame-prompt', 'first-frame') and (not previs_initial_first_frame):
        raise ValueError(f'--stop-after {stop_after} requires --previs-initial-first-frame')
    if stop_after in ('whitebox', 'whitebox-draft') and (not blender_previs):
        raise ValueError('--stop-after whitebox requires --blender-previs')
    if blender_previs or endpoint_explicit or (demo_dir / 'previs_config.json').is_file():
        _resolve_blender_endpoint_config(demo_dir, blender_mcp_host=blender_mcp_host, blender_mcp_port=blender_mcp_port)
    if blender_previs:
        print(f'[vol] Blender MCP: {blender_mcp_host}:{blender_mcp_port}')
    story = (theme_prompt or '').strip() or DEFAULT_THEME_PROMPT
    tool_ctx = _host_ToolContext.default()
    tool_ctx.workflow_skills = _workflow_selection(demo_dir, workflow_skills)
    from tools.blender.continuity import prepare_policy
    prepare_policy(demo_dir)
    style_videos = list(_style_videos) if _style_videos is not None else _collect_video_files(reference_video_dir, reference_dir)
    if not style_videos:
        style_videos = _load_style_refs(demo_dir)
    if style_videos:
        _persist_style_refs(demo_dir, style_videos)
    story, selected_styles = _lifecycle_select_styles(story, cli_tags=_style_names if _style_names is not None else director_tags or [], learned=[], run_dir=demo_dir)
    _state_io_write_text_atomic(demo_dir / 'theme.txt', story + '\n')
    context = dict(workflow_stage='production', out_dir=str(demo_dir), run_dir=str(demo_dir), director_root=str(demo_dir), story=story, llm_model=llm_model, vlm_model=vlm_model, image_model=image_model, video_model=video_model, max_tokens=max_tokens, reference_dir=str(reference_dir) if reference_dir else None, style_reference_videos=style_videos, selected_styles=selected_styles, skip_llm=skip_llm, skip_pipeline=skip_pipeline, stop_after=stop_after, video_resolution=video_resolution, target_w=target_w, target_h=target_h, target_fps=target_fps, on_shot_rendered=on_shot_rendered, stop_after_n_tasks=stop_after_n_tasks, blender_previs=blender_previs, previs_initial_first_frame=previs_initial_first_frame, blender_mcp_host=blender_mcp_host, blender_mcp_port=blender_mcp_port)
    _executor_resolve_and_run('Produce one VOL film from the supplied story, honoring the requested stop boundary. Use the complete production lifecycle workflow, including coding, build, photography, prompt writing, task compilation and rendering as applicable.', context=context, tool_ctx=tool_ctx, material=story)

def run(demo_dir: Path, *, theme_prompt: str, llm_model: str, image_model: str, video_model: str, max_tokens: int=PLANNER_MAX_TOKENS, skip_llm: bool=False, skip_pipeline: bool=False, video_resolution: str=va.VIDEO_RESOLUTION, target_w: int=1280, target_h: int=720, target_fps: int=30, reference_dir: Optional[Path | str]=None, reference_video_dir: Optional[Path | str]=None, director_tags: Optional[list[str]]=None, relearn_director_skill: bool=False, stop_after: Optional[str]=None, use_orchestrator: bool=True, vlm_model: Optional[str]=None, on_shot_rendered=None, stop_after_n_tasks: Optional[int]=None, blender_previs: bool=False, previs_initial_first_frame: bool=False, blender_mcp_host: Optional[str]=None, blender_mcp_port: Optional[int]=None, workflow_skills: Optional[dict[str, str]]=None) -> None:
    """Generate one film, then learn from it when references were explicit.

    A generic reference directory, a director tag, or legacy style_refs.json
    alone never enables skill maintenance. Resume retains explicit reference
    selection and the exact skill used for this film. Only a new user launch
    starts another film with the subsequently updated persistent skill.
    """
    from tools.registry import ToolContext as _host_ToolContext
    options = dict(locals())
    options.pop('_host_ToolContext', None)
    options.pop('demo_dir')
    root = Path(demo_dir).expanduser().resolve()
    if (root / 'director_iterations.json').is_file():
        raise ValueError('Legacy automatic multi-round configurations are no longer supported; use a new output directory or resume a specific film subdirectory')
    if reference_video_dir is None and reference_dir and _collect_video_files(reference_dir):
        reference_video_dir = reference_dir
        options['reference_video_dir'] = reference_video_dir
    if reference_video_dir is not None or (root / 'director_adaptation.json').is_file():
        from workflows.vol.reference import run_with_director_learning
        options['theme_prompt'] = (theme_prompt or '').strip() or DEFAULT_THEME_PROMPT
        from workflows.vol.executor import resolve_and_run
        ctx = _host_ToolContext.default()
        ctx.workflow_skills = _workflow_selection(root, options.get('workflow_skills'))
        boundary = bool(options.get('skip_pipeline') or options.get('stop_after') or options.get('stop_after_n_tasks') is not None)
        resolve_and_run('Run full reference-video film production: learn the reference, produce the film with critic and regeneration, compare the complete film to its sources and maintain a private director skill for the next film.', context=dict(workflow_stage='reference-production', director_root=str(root), out_dir=str(root), production_options=options, skip_llm=options.get('skip_llm'), stop_after=options.get('stop_after'), requested_boundary=boundary, llm_model=options.get('llm_model'), vlm_model=options.get('vlm_model')), tool_ctx=ctx)
        return
    if stop_after == 'style':
        raise ValueError('--stop-after style requires an explicit --reference-video-dir or a saved director learning run to resume')
    if relearn_director_skill:
        raise ValueError('Relearning a director skill requires an explicit reference video')
    options.pop('relearn_director_skill', None)
    _run_single(demo_dir, **options)
    print(f'[vol] all done -> {demo_dir}')
