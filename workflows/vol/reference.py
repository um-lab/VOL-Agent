"""Internal lifecycle services. Tool exposure and task policy live outside this module."""
from __future__ import annotations
import hashlib as hashlib
import json as json
import re as re
from pathlib import Path as Path
from typing import Iterable as Iterable

def style_name_from_video(path: str) -> str:
    stem = Path(path).stem.lower()
    slug = re.sub('[^\\w]+', '-', stem, flags=re.UNICODE).replace('_', '-').strip('-')
    if not slug:
        slug = hashlib.sha256(path.encode('utf-8')).hexdigest()[:10]
    return f'style-{slug}'

def _styles() -> dict[str, object]:
    from skills import list_skills
    return {meta.name: meta for meta in list_skills() if meta.name.startswith('style-') and (not meta.name.startswith('style-craft'))}

def _resolve_tag(raw: str, available: dict[str, object]) -> str:
    tag = raw.strip().lstrip('@').replace('_', '-').lower()
    name = tag if tag.startswith('style-') else f'style-{tag}'
    if name not in available:
        raise ValueError(f"{'未知导演 skill @'}{tag}{'；已注册：'}{', '.join(sorted(available)) or '无'}")
    return name

def select_styles(story: str, *, cli_tags: Iterable[str]=(), learned: Iterable[str]=(), run_dir: Path) -> tuple[str, list[str]]:
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    available = _styles()
    tags = list(cli_tags or [])
    pattern = re.compile('(?<![\\w@])@([\\w][\\w-]*)', flags=re.UNICODE)
    for match in pattern.finditer(story):
        raw = match.group(1).replace('_', '-').lower()
        candidate = raw if raw.startswith('style-') else f'style-{raw}'
        if candidate in available:
            tags.append(raw)
        elif not story[story.rfind('\n', 0, match.start()) + 1:match.start()].strip():
            raise ValueError(f"{'未知导演标签 @'}{match.group(1)}")
    cleaned = pattern.sub(lambda m: '' if (m.group(1).replace('_', '-').lower() if m.group(1).lower().startswith('style-') else f"style-{m.group(1).replace('_', '-').lower()}") in available else m.group(0), story).strip()
    selected = []
    for raw in tags:
        name = _resolve_tag(raw, available)
        if name not in selected:
            selected.append(name)
    snapshot = run_dir / 'selected_styles.json'
    if not selected and snapshot.is_file():
        data = json.loads(snapshot.read_text(encoding='utf-8'))
        missing = [name for name in data.get('styles', []) if name not in available]
        if missing:
            raise ValueError(f"{'resume 缺少已选导演 skill：'}{missing}")
        selected = list(data.get('styles', []))
    if not selected:
        selected = [name for name in learned if name in available]
    if selected:
        from skills import load_skill
        hashes = {name: hashlib.sha256((load_skill(name).body or '').encode('utf-8')).hexdigest() for name in selected}
        _state_io_write_json_atomic(snapshot, {'styles': selected, 'body_sha256': hashes})
    return (cleaned, selected)
from contextlib import contextmanager as contextmanager
from typing import Callable as Callable
MANIFEST = 'director_adaptation.json'

def _sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()

def _document_sha(document: str) -> str:
    return hashlib.sha256(document.strip().encode('utf-8')).hexdigest()

def _read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError(f"{'预期 JSON 对象：'}{path}")
    return value

def _reference_inputs(directory: Path) -> list[dict]:
    from workflows.vol.workflow import _collect_video_files
    if not directory.is_dir():
        raise ValueError(f"{'--reference-video-dir 不是有效目录：'}{directory}")
    files = _collect_video_files(directory)
    if not files or any((Path(name).stat().st_size == 0 for name in files)):
        raise ValueError('--reference-video-dir 必须包含非空参考视频；未开始学习或生成')
    return [{'path': name, 'sha256': _sha_file(Path(name))} for name in files]

def _reference_fingerprint(references: list[dict]) -> str:
    content = sorted(((Path(item['path']).name, item['sha256']) for item in references))
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode('utf-8')).hexdigest()

def _source_path(name: str) -> Path:
    from tools.director.knowledge import publication_paths
    from tools.director.knowledge import publication_paths
    _DEFAULT_STYLES_DIR = publication_paths()[0]
    return _DEFAULT_STYLES_DIR / '.learning' / f'{name}.json'

@contextmanager
def _source_lock():
    from tools.director.knowledge import publication_paths
    import fcntl
    from tools.director.knowledge import publication_paths
    _DEFAULT_STYLES_DIR = publication_paths()[0]
    directory = _DEFAULT_STYLES_DIR / '.learning'
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'registry.lock').open('a+') as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

def _generation_config(options: dict) -> dict:
    keys = ('llm_model', 'vlm_model', 'image_model', 'video_model', 'max_tokens', 'video_resolution', 'target_w', 'target_h', 'target_fps', 'blender_previs', 'previs_initial_first_frame', 'blender_mcp_host', 'blender_mcp_port', 'use_orchestrator')
    config = {key: options.get(key) for key in keys}
    reference_dir = options.get('reference_dir')
    config['reference_dir'] = str(Path(reference_dir).expanduser().resolve()) if reference_dir else None
    return config

def _snapshot(root: Path, slot: str, styles: dict[str, str]) -> dict:
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    from skills import use_skill_snapshots
    with use_skill_snapshots(styles):
        pass
    saved = {}
    for name, document in styles.items():
        path = root / 'director_learning' / slot / f'{name}.md'
        if path.exists() and path.read_text(encoding='utf-8') != document:
            raise ValueError(f"{'不能覆盖已有导演 skill 快照：'}{path}")
        if not path.exists():
            _state_io_write_text_atomic(path, document)
        saved[name] = {'path': str(path.relative_to(root)), 'sha256': _sha_file(path)}
    return saved

def _load_snapshot(root: Path, saved: dict) -> dict[str, str]:
    styles = {}
    for name, item in saved.items():
        path = root / item['path']
        if not path.is_file() or _sha_file(path) != item['sha256']:
            raise ValueError(f"{'导演 skill 快照丢失或已改变：'}{path}")
        styles[name] = path.read_text(encoding='utf-8')
    return styles

def _finished_video(root: Path) -> Path | None:
    plan_path, index_path = (root / 'plan_todo.json', root / 'artifacts_index.json')
    if not plan_path.is_file() or not index_path.is_file():
        return None
    plan = _read_json(plan_path)
    tasks = plan.get('tasks') or []
    if not plan.get('planning_done') or not tasks or any((item.get('status') != 'done' for item in tasks)) or (not any((item.get('node_id') == '__concat__' for item in tasks))):
        return None
    raw = (_read_json(index_path).get('__concat__') or {}).get('video')
    if not raw:
        return None
    video = Path(raw)
    video = (video if video.is_absolute() else root / video).resolve()
    if not video.is_relative_to(root.resolve()):
        raise ValueError(f"{'成片必须属于当前运行：'}{video}")
    return video if video.is_file() and video.stat().st_size > 0 else None

def _collect_feedback(root: Path) -> dict:
    """Collect this run's actual critiques and delivery evidence; never read the playbook."""
    reports = []
    directory = root / 'render' / 'critic'
    if directory.is_dir():
        files = set(directory.glob('*.json'))
        for path in sorted(files):
            if not path.resolve().is_relative_to(root.resolve()):
                continue
            try:
                data = _read_json(path)
            except (ValueError, OSError):
                continue
            reports.append({'source': str(path.relative_to(root)), 'sha256': _sha_file(path), 'data': data})
    stage_reports = []
    seen_stage_reports = set()
    for pattern, stage in (('shots/*_work/previs_attempts/round_*/review.json', 'whitebox'), ('shots/*_work/initial_first_frame/image_review.json', 'first_frame'), ('shots/*_work/first_frame_attempts/rejected_*/image_review.json', 'rejected_first_frame'), ('shots/*_work/initial_first_frame/*review.json', 'first_frame'), ('shots/*_work/initial_first_frame_attempts/rejected_*/*review.json', 'rejected_first_frame')):
        for path in sorted(root.glob(pattern)):
            if path in seen_stage_reports or not path.resolve().is_relative_to(root.resolve()):
                continue
            seen_stage_reports.add(path)
            stage_reports.append({'stage': stage, 'source': str(path.relative_to(root)), 'sha256': _sha_file(path), 'data': _read_json(path)})
    production_records = []
    seen = set()
    for pattern in ('theme.txt', 'program.py', 'director_learning/node_contracts.json', 'prompts/**/*.txt', 'shots/*_work/*prompt*.txt'):
        for path in sorted(root.glob(pattern)):
            if path in seen or not path.is_file() or (not path.resolve().is_relative_to(root.resolve())):
                continue
            seen.add(path)
            production_records.append({'source': str(path.relative_to(root)), 'sha256': _sha_file(path), 'text': path.read_text(encoding='utf-8')})
    return {'run_dir': str(root), 'critic_reports': reports, 'stage_reports': stage_reports, 'production_records': production_records, 'experience_bank_used': False}
from tools.registry import ToolContext as _host_ToolContext

def _initial_style(root: Path, references: list[dict], options: dict, ctx: _host_ToolContext, learn_style: Callable) -> tuple[dict[str, str], bool]:
    from tools.director.tool import load_packages as _learning_load_packages
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from skills import load_skill
    from tools.director.tool import PACKAGE_VERSION
    videos = [item['path'] for item in references]
    target = style_name_from_video(videos[0])
    fingerprint = _reference_fingerprint(references)
    with _source_lock():
        source = _source_path(target)
        metadata = _read_json(source) if source.is_file() else {}
        if metadata.get('reference_fingerprint') == fingerprint and metadata.get('package_version') == PACKAGE_VERSION and (not options.get('relearn_director_skill')):
            try:
                current = load_skill(target).body
                package_root = Path(metadata['knowledge_packages_path']).parent.parent
                packages = _learning_load_packages(package_root)
                if current and target in packages and (packages[target]['guide_sha256'] == _document_sha(current)):
                    _state_io_write_json_atomic(root / 'director_learning/knowledge_packages.json', {'version': PACKAGE_VERSION, 'styles': packages})
                    _state_io_write_json_atomic(root / 'style_learned.json', {'videos': videos, 'styles': [target], 'reused_persistent_skill': True})
                    return ({target: current}, True)
            except (KeyError, ValueError, OSError):
                pass
        if options.get('skip_llm'):
            raise ValueError('首次导演学习需要 LLM；请去掉 --skip-llm')
        names = learn_style(demo_dir=root, videos=videos, tool_ctx=ctx, llm_model=options['llm_model'], vlm_model=options['vlm_model'], image_model=options['image_model'], video_model=options['video_model'], max_tokens=options['max_tokens'], reuse_marker=False)
        if names != [target]:
            raise RuntimeError('导演学习未返回与本次参考视频对应的 skill')
        document = load_skill(target).body or ''
        _state_io_write_json_atomic(source, {'reference_fingerprint': fingerprint, 'reference_videos': references, 'learned_from_run': str(root), 'skill_sha256': _document_sha(document), 'package_version': PACKAGE_VERSION, 'knowledge_packages_path': str(root / 'director_learning/knowledge_packages.json')})
        return ({target: document}, False)

def _publish_update(root: Path, references: list[dict], used: dict[str, str], updated: dict[str, str], ctx: _host_ToolContext) -> None:
    from tools.director.tool import load_packages as _learning_load_packages
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from skills import load_skill
    fingerprint = _reference_fingerprint(references)
    with _source_lock():
        for name, document in updated.items():
            source = _source_path(name)
            metadata = _read_json(source) if source.is_file() else {}
            if metadata.get('reference_fingerprint') != fingerprint:
                raise ValueError('导演参考片归属已改变；本次修订已保留，不能覆盖其他参考片的 skill')
            current = load_skill(name).body or ''
            current_sha, used_sha, updated_sha = map(_document_sha, (current, used[name], document))
            if updated_sha != used_sha:
                if current_sha not in (used_sha, updated_sha):
                    raise ValueError('导演 skill 已被其他任务更新；本次修订草稿保留，不覆盖较新版本')
                if current_sha != updated_sha:
                    packages = _learning_load_packages(root)
                    package = packages.get(name)
                    from tools.director.knowledge import publish_guide, register_guide
                    result = publish_guide(document, package, ctx) if package else register_guide(document)
                    if not isinstance(result, dict) or not result.get('written') or result.get('name') != name:
                        raise RuntimeError('导演 skill 修订未成功保存；完整视频和草稿已保留，可续跑')
                current = document
            metadata.update(last_completed_run=str(root), reference_videos=references, skill_sha256=_document_sha(current), package_version=2, knowledge_packages_path=str(root / 'director_learning/knowledge_packages.json'))
            _state_io_write_json_atomic(source, metadata)

def run_with_director_learning(root: Path, *, options: dict, run_single: Callable, learn_style: Callable, phase=None) -> None:
    from tools.director.tool import load_packages as _learning_load_packages
    from tools.director.evidence import load_supplemental as _learning_load_supplemental
    from tools.registry import ToolContext as _host_ToolContext
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    from skills import use_skill_snapshots
    import video_api as va
    from workflows.vol.workflow import _resolve_blender_endpoint_config
    from workflows.vol.workflow import _resolve_previs_config
    if phase not in {'learn', 'produce', 'maintain'}:
        raise ValueError('Reference production requires an explicit skill-declared phase')
    root = Path(root).resolve()
    manifest_path = root / MANIFEST
    state = _read_json(manifest_path) if manifest_path.is_file() else None
    if state and (state.get('version') != 1 or state.get('enabled') is not True):
        raise ValueError('导演学习配置无效；旧风格参考记录不能自动开启修订')
    explicit = options.get('reference_video_dir')
    if explicit is None and (not state):
        raise ValueError('片后导演学习必须显式指定 --reference-video-dir')
    directory = Path(explicit if explicit is not None else state['reference_video_dir']).expanduser().resolve()
    references = _reference_inputs(directory)
    options = dict(options)
    options['vlm_model'] = (options.get('vlm_model') or '').strip() or va.VLM_MODEL
    if state and options.get('reference_dir') is None:
        options['reference_dir'] = state['generation_config'].get('reference_dir')
    options['blender_previs'], options['previs_initial_first_frame'] = _resolve_previs_config(root, blender_previs=options.get('blender_previs', False), previs_initial_first_frame=options.get('previs_initial_first_frame', False), video_model=options['video_model'], persist=False)
    options['blender_mcp_host'], options['blender_mcp_port'] = _resolve_blender_endpoint_config(root, blender_mcp_host=options.get('blender_mcp_host'), blender_mcp_port=options.get('blender_mcp_port'), persist=False)
    config, story = (_generation_config(options), options['theme_prompt'])
    if state:
        if story == state.get('cleaned_story'):
            story = state['input_story']
            options['theme_prompt'] = story
        if state['reference_video_dir'] != str(directory) or state['reference_videos'] != references or state['input_story'] != story or (state['generation_config'] != config):
            raise ValueError('本次输入、参考视频或生成配置已改变；请启动新的输出目录')
        if options.get('director_tags') and options['director_tags'] != state['director_tags']:
            raise ValueError('不能在同一影片的续跑中改变 --director')
    else:
        if (root / 'program.py').exists():
            raise ValueError('已有影片缺少实际使用的 skill 快照；请使用新输出目录启动片后学习')
        state = {'version': 1, 'enabled': True, 'status': 'preparing', 'reference_video_dir': str(directory), 'reference_videos': references, 'input_story': story, 'director_tags': list(options.get('director_tags') or []), 'generation_config': config, 'used_skills': {}}
        root.mkdir(parents=True, exist_ok=True)
        _state_io_write_text_atomic(root / 'theme.txt', story + '\n')
        _state_io_write_json_atomic(root / 'style_refs.json', {'videos': [item['path'] for item in references]})
        _state_io_write_json_atomic(manifest_path, state)
    used = _load_snapshot(root, state['used_skills'])
    if state.get('final_video'):
        final = root / state['final_video']
        if not final.is_file() or _sha_file(final) != state['final_video_sha256']:
            raise ValueError(f"{'已记录的完整视频丢失或被修改：'}{final}")
    if state.get('updated_skills'):
        _load_snapshot(root, state['updated_skills'])
    if state['status'] == 'complete':
        if state.get('knowledge_review_version') == 2:
            print(f'[vol] film and strict director maintenance already complete -> {root}')
        else:
            print(f'[vol] historical film retained; its old maintenance was not a strict v2 audit -> {root}')
        return
    _resolve_previs_config(root, blender_previs=options['blender_previs'], previs_initial_first_frame=options['previs_initial_first_frame'], video_model=options['video_model'])
    _resolve_blender_endpoint_config(root, blender_mcp_host=options['blender_mcp_host'], blender_mcp_port=options['blender_mcp_port'])
    ctx = _host_ToolContext.default()
    from workflows.vol.workflow import _workflow_selection
    ctx.workflow_skills = _workflow_selection(root, options.get('workflow_skills'))
    videos = [item['path'] for item in references]
    if not used:
        if phase != 'learn':
            raise RuntimeError('The declared reference-learning phase must complete before production')
        available, reused = _initial_style(root, references, options, ctx, learn_style)
        with use_skill_snapshots(available):
            cleaned, selected = select_styles(story, cli_tags=state['director_tags'], learned=list(available), run_dir=root)
        if not selected or any((name not in available for name in selected)):
            raise ValueError('片后修订的 --director 必须对应本次显式参考视频')
        used = {name: available[name] for name in selected}
        state.update(styles=selected, cleaned_story=cleaned, reused_persistent_skill=reused, used_skills=_snapshot(root, 'used_skills', used), status='generating')
        _state_io_write_json_atomic(manifest_path, state)
    knowledge_snapshot = root / 'director_learning/used_knowledge_packages.json'
    if not knowledge_snapshot.is_file():
        packages = _learning_load_packages(root)
        if packages:
            _state_io_write_json_atomic(knowledge_snapshot, {'version': 2, 'styles': packages})
    if options.get('stop_after') == 'style':
        print('[vol] director skill ready; stopped before story planning or media generation')
        return
    if phase == 'learn':
        return state
    if phase == 'maintain' and state['status'] == 'generating':
        raise RuntimeError('Director maintenance requires a completed film')
    if state['status'] == 'generating':
        try:
            production_options = dict(options)
            production_options.pop('relearn_director_skill', None)
            with use_skill_snapshots(used):
                run_single(root, **dict(production_options, theme_prompt=state['cleaned_story'], reference_video_dir=None, director_tags=[], _style_names=state['styles'], _style_videos=videos))
        finally:
            _state_io_write_text_atomic(root / 'theme.txt', state['input_story'] + '\n')
        if options.get('skip_pipeline') or options.get('stop_after') or options.get('stop_after_n_tasks') is not None:
            print('[vol] stopped at requested boundary; director learning deferred')
            return
        final = _finished_video(root)
        if final is None:
            raise RuntimeError('尚无完整成片；不会修订导演 skill')
        state.update(status='generated', final_video=str(final.relative_to(root)), final_video_sha256=_sha_file(final))
        _state_io_write_json_atomic(manifest_path, state)
    if phase == 'produce':
        return state
    if options.get('skip_llm') or options.get('skip_pipeline') or options.get('stop_after') or (options.get('stop_after_n_tasks') is not None):
        print('[vol] complete film retained; director learning deferred at requested boundary')
        return
    if state['status'] == 'generated':
        review_dir = root / 'director_learning/review_v3'
        state['knowledge_review_directory'] = str(review_dir.relative_to(root))
        _state_io_write_json_atomic(manifest_path, state)
        feedback_path = root / 'director_learning' / 'feedback.json'
        if not feedback_path.is_file():
            _state_io_write_json_atomic(feedback_path, _collect_feedback(root))
        feedback = _read_json(feedback_path)
        supplementary = root / 'director_learning/review_v2/additional_source_evidence.json'
        supplementary_media = []
        if supplementary.is_file():
            extra = _learning_load_supplemental(supplementary, candidate_sha256=state['final_video_sha256'], reference_sha256s=[r['sha256'] for r in references])
            feedback = {**feedback, 'supplemental_diagnostic_evidence': extra}
            supplementary_media = [Path(r['path']) for r in extra['media']]
        print('[vol] complete film → reference comparison + feedback → persistent director skill')
        import os
        from models.routing import configuration
        review_model = configuration()['bindings']['video_review']['model']
        state['knowledge_review_model'] = review_model
        state['film_candidate_review_model'] = review_model
        _state_io_write_json_atomic(manifest_path, state)
        try:
            with use_skill_snapshots(used):
                updated = _maintain_with_tools(ctx, dict(styles=used, final_video=root / state['final_video'], reference_videos=videos, feedback=feedback, out_dir=review_dir, assessment_v3=True, supplemental_media=supplementary_media, knowledge_packages=_learning_load_packages(root), llm_model=options['llm_model'], vlm_model=review_model))
        except Exception as exc:
            state.update(film_complete=True, knowledge_review_complete=False, knowledge_status='needs_attention', knowledge_error=str(exc))
            _state_io_write_json_atomic(manifest_path, state)
            raise
        if set(updated) != set(used):
            raise RuntimeError('导演修订不能新增或删除本次选中的风格')
        snapshot_slot = 'updated_skills'
        if review_dir.name == 'review_v3' and (root / 'director_learning/updated_skills').exists():
            snapshot_slot = 'review_v3/updated_skills'
        state.update(status='publishing', updated_skills=_snapshot(root, snapshot_slot, updated), skill_changed=any((_document_sha(updated[name]) != _document_sha(used[name]) for name in used)))
        _state_io_write_json_atomic(manifest_path, state)
    updated = _load_snapshot(root, state['updated_skills'])
    review_dir = root / state.get('knowledge_review_directory', 'director_learning/review_v2')
    if not review_dir.resolve().is_relative_to(root.resolve()):
        raise ValueError('Knowledge review directory escapes this film')
    package_update = review_dir / 'updated_packages.json'
    if package_update.is_file():
        _state_io_write_json_atomic(root / 'director_learning/knowledge_packages.json', {'version': 2, 'styles': _read_json(package_update)})
    _publish_update(root, references, used, updated, ctx)
    review_path = review_dir / 'review.json'
    review = _read_json(review_path) if review_path.is_file() else {}
    state.update(film_complete=True, knowledge_review_complete=True, knowledge_review_version=2, knowledge_decision=review.get('decision'), film_passed=review.get('film_passed'), revision_benefit_verified=False, feedback_path=str(review_path.parent / 'feedback.md'))
    state['knowledge_status'] = 'complete'
    state['knowledge_maintenance_protocol'] = 3 if state.get('knowledge_review_directory') == 'director_learning/review_v3' else 2
    if (review_dir / 'film_assessment/report.json').is_file():
        assessment = _read_json(review_dir / 'film_assessment/report.json')
        state['film_assessment_version'] = 3
        state['film_assessment'] = {k: assessment[k] for k in ('story', 'craft', 'reference', 'overall_passed')}
        state['issue_ledger_path'] = str((review_dir / 'film_assessment/issue_ledger.json').relative_to(root))
    state.pop('knowledge_error', None)
    state['status'] = 'complete'
    _state_io_write_json_atomic(manifest_path, state)
    print(f'[vol] film complete; director skill saved for your next launch -> {root}')

def _maintain_with_tools(ctx, request):
    from workflows.vol.executor import resolve_and_run as resolve_and_run
    return resolve_and_run('Review the finished film and maintain its director knowledge.', context={'workflow_stage': 'director-maintenance', 'maintenance_request': request, 'out_dir': str(request['out_dir']), 'vlm_model': request['vlm_model']}, tool_ctx=ctx)

def director_session(inputs, ctx, phase):
    from workflows.vol.workflow import _run_single as workflow__run_single
    from workflows.vol.workflow import _maybe_learn_style as workflow__maybe_learn_style
    from skills.loader import use_skill_project
    import shutil
    options = dict(inputs['production_options'])
    root = Path(inputs['director_root']).resolve()
    project = root / 'director_learning/private_project'
    registry = project / 'skills/skill_registry.json'
    if not registry.is_file():
        from skills import loader as skill_loader
        source = (skill_loader.active_skill_project() or skill_loader._PROJECT_ROOT) / 'skills'
        project.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, project / 'skills', dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__'))
    with use_skill_project(project):
        result = run_with_director_learning(root, options=options, run_single=workflow__run_single, learn_style=workflow__maybe_learn_style, phase=phase)
    if phase == 'produce' and (options.get('skip_pipeline') or options.get('stop_after') or options.get('stop_after_n_tasks') is not None):
        from tools.registry import DeferredResult
        return DeferredResult(result)
    return result

def director_session_learn(inputs, ctx):
    return director_session(inputs, ctx, 'learn')

def director_session_produce(inputs, ctx):
    return director_session(inputs, ctx, 'produce')

def director_session_maintain(inputs, ctx):
    return director_session(inputs, ctx, 'maintain')
