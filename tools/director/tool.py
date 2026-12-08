"""Tool tool implementation."""
from __future__ import annotations
import hashlib as hashlib
import json as json
import math
import subprocess as subprocess
from pathlib import Path as Path
import bisect as bisect
import os as os

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def prepare_timeline(video, folder, *, sample_interval_s=0.5):
    """Use decoded PTS, retain endpoints and every sampled original raster."""
    from tools.director.evidence import pack_timeline_boards as _local_pack_timeline_boards
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.director.evidence import extract_exact_frames
    if type(sample_interval_s) not in (int, float) or not math.isfinite(sample_interval_s) or sample_interval_s <= 0:
        raise ValueError('Timeline sampling interval must be positive')
    video, folder = (Path(video).resolve(), Path(folder).resolve())
    folder.mkdir(parents=True, exist_ok=True)
    records = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(video)], text=True))['frames']
    pts = [float(r['best_effort_timestamp_time']) for r in records]
    if not pts or any((not math.isfinite(p) for p in pts)) or any((a > b for a, b in zip(pts, pts[1:]))):
        raise ValueError('Decoded chronological timestamps required')
    info = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(video)], text=True))
    duration = float(info['format']['duration'])
    numbers = {0, len(pts) - 1}
    moment = pts[0]
    while moment <= pts[-1]:
        at = bisect.bisect_left(pts, moment)
        numbers.add(min((i for i in (at - 1, at) if 0 <= i < len(pts)), key=lambda i: abs(pts[i] - moment)))
        moment += sample_interval_s
    originals = extract_exact_frames(video, folder / 'original_frames', sorted(numbers))
    frames = [{'frame': i, 'time_s': pts[i], 'path': str(originals[i]), 'sha256': digest(originals[i]), 'time_basis': 'decoded best_effort_timestamp_time'} for i in sorted(numbers)]
    boards = _local_pack_timeline_boards(frames, folder / 'timeline_boards')
    for board in boards:
        board['time_basis'] = 'decoded best_effort_timestamp_time'
        board['sha256'] = digest(board['path'])
    manifest = {'source': str(video), 'source_sha256': digest(video), 'source_duration_s': duration, 'sample_interval_s': sample_interval_s, 'first_frame': 0, 'last_frame': len(pts) - 1, 'total_decoded_frames': len(pts), 'boards': boards, 'limits': 'Sampling covers timeline endpoints, not every intervening frame or edit; boards alone do not verify continuous motion/audio.'}
    _state_io_write_json_atomic(folder / 'timeline_manifest.json', manifest)
    return manifest

def validate_package(package, *, verify_files=True):
    if package.get('version') != PACKAGE_VERSION:
        raise ValueError('Complete visual knowledge package v2 required')
    rules = package.get('rules', [])
    catalog = package.get('catalog', {})
    sources = {x['id']: x for x in package.get('sources', [])}
    if not sources or not catalog or (not rules):
        raise ValueError('Incomplete source/evidence/rule package')
    if len({x['id'] for x in rules}) != len(rules) or not any((x.get('priority') == 'core' for x in rules)):
        raise ValueError('Missing core or duplicate learned rules')
    for rule in rules:
        for field in ('id', 'condition', 'visible_relation', 'stage', 'verify', 'limits'):
            if not rule.get(field):
                raise ValueError('Incomplete learned rule: ' + field)
        if not isinstance(rule.get('stage'), list) or not set(rule['stage']) <= {'script', 'storyboard', 'scene', 'whitebox', 'first_frame', 'prompt', 'film'}:
            raise ValueError('Invalid learned rule stages')
        if rule.get('priority') not in {'core', 'supporting'} or not rule.get('evidence_ids') or (not set(rule['evidence_ids']) <= set(catalog)):
            raise ValueError('Learned rule must point to saved visual evidence')
    for row in catalog.values():
        if row.get('source_id') not in sources or row.get('source_sha256') != sources[row['source_id']]['source_sha256']:
            raise ValueError('Visual evidence source mismatch')
        for field in ('use_when', 'transfer', 'exclude', 'limits'):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError('Missing conditional evidence use: ' + field)
        if verify_files and (not Path(row['path']).is_file() or digest(row['path']) != row['sha256']):
            raise ValueError('Saved visual evidence missing or changed')
    for key in package.get('visual_evidence_ids', []):
        if key not in catalog:
            raise ValueError('Visual usage refers to missing evidence: ' + key)
        validate_visual_usage(catalog[key])
    return package

def validate_visual_usage(row):
    """Evidence must explain its information and its use, not merely its location."""
    for field in ('information', 'usage_instruction'):
        if not isinstance(row.get(field), str) or not row[field].strip():
            raise ValueError('Visual evidence needs ' + field)
    uses = row.get('stage_uses')
    if not isinstance(uses, dict) or not uses or any((stage not in {'script', 'storyboard', 'scene', 'whitebox', 'first_frame', 'prompt', 'film'} or not isinstance(text, str) or (not text.strip()) for stage, text in uses.items())):
        raise ValueError('Visual evidence needs meaningful stage_uses')
    if row.get('kind') == 'sequence' or row.get('id', '').startswith('B'):
        if not isinstance(row.get('narrative_role'), str) or not row['narrative_role'].strip():
            raise ValueError('Sequence evidence needs its narrative_role')

def load_packages(run_dir):
    from tools.director.knowledge import read_published_package as _local_read_published_package
    path = Path(run_dir) / 'director_learning/knowledge_packages.json'
    if not path.is_file():
        from skills import list_skills
        from skills.loader import skill_resource_path
        resources = {meta.name: skill_resource_path(meta.name, 'knowledge_package') for meta in list_skills() if meta.name.startswith('style-')}
        return {name: _local_read_published_package(resource) for name, resource in resources.items() if resource}
    value = json.loads(path.read_text())
    return {name: validate_package(package) for name, package in value['styles'].items()}

def learn_complete_package(*, root, references, style_name, ctx, model, original=None):
    """Run the selected director workflow; no production order is defined here."""
    from workflows.vol.executor import resolve_and_run as resolve_and_run
    root = Path(root).resolve()
    resolve_and_run('Learn a source-grounded director guide and visual knowledge package.', context={'workflow_stage': 'director-learning', 'director_root': str(root), 'director_references': list(map(str, references)), 'director_style_name': style_name, 'director_original': original, 'vlm_model': model}, tool_ctx=ctx)
    package = json.loads((root / 'knowledge_package.json').read_text())
    validate_package(package)
    document = (root / 'guide.md').read_text()
    if hashlib.sha256(document.strip().encode()).hexdigest() != package['guide_sha256']:
        raise ValueError('Published director guide no longer matches its knowledge package')
    return (document, package)

def prepare_learning(root, references, style_name, model, original=None, *, skill_text=None):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    sources, catalog = ([], {})
    for i, reference in enumerate(references, 1):
        source = prepare_timeline(reference, root / f'source_{i:02d}')
        source['id'] = f'R{i}'
        for j, board in enumerate(source['boards'], 1):
            catalog[f'R{i}_T{j:03d}'] = {**board, 'source_id': source['id']}
        sources.append(source)
    image_only = model.lower().startswith('gpt-')
    media = ([] if image_only else list(map(Path, references))) + [Path(b['path']) for b in catalog.values()]
    route = 'sampled_boards' if image_only else 'native_video_and_sampled_boards'
    roster = [{'id': key, **value} for key, value in catalog.items()]
    state = {'root': str(root), 'references': list(map(str, references)), 'style_name': style_name, 'model': model, 'original': original, 'sources': sources, 'catalog': catalog, 'route': route, 'media': list(map(str, media)), 'roster': roster, 'skill_text': str(skill_text or ''), 'instructions_file': 'learning_instructions.txt'}
    _state_io_write_json_atomic(root / 'learning_session.json', state)
    facts = {key: state[key] for key in ('style_name', 'route', 'roster', 'original')}
    facts['dimensions'] = DIMENSIONS
    facts['sources'] = [{k: v for k, v in source.items() if k != 'boards'} for source in sources]
    request = {'prompt': json.dumps(facts, ensure_ascii=False), 'media': state['media'], 'model': model, 'tokens': 32000, 'cache_name': 'complete_learning', 'output': 'learning_result.json', 'instructions_output': state['instructions_file']}
    _state_io_write_json_atomic(root / 'learning_request.json', request)
    return root / 'learning_session.json'

def assemble_learning(root):
    from tools.director.evidence import materialize_selections as _local_materialize_selections
    from tools.director.maintenance import _validate_document as _maintenance_validate_document
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    root = Path(root)
    state = json.loads((root / 'learning_session.json').read_text())
    result = json.loads((root / 'learning_result.json').read_text())
    sources, catalog = (state['sources'], state['catalog'])
    style_name, original, route = (state['style_name'], state['original'], state['route'])
    coverage = result.get('input_coverage', [])
    if len(coverage) != len(catalog) or {r['id'] for r in coverage} != set(catalog) or (not all((r.get('observed') is True and r.get('visible_summary') for r in coverage))):
        raise ValueError('Incomplete full-reference visual coverage')
    dims = result.get('dimension_coverage', [])
    if len(dims) != len(DIMENSIONS) or {r['dimension'] for r in dims} != set(DIMENSIONS) or any((not all((r.get(k) for k in ('finding', 'guide_location', 'limitations'))) for r in dims)):
        raise ValueError('Complete director system/narrative coverage required')
    document = _maintenance_validate_document(result['director_skill'], name=style_name, previous=original)
    if original and (not document.startswith(original)):
        raise ValueError('Complete relearning must preserve the full original guide as prefix')
    if not result.get('selected_style_frames') or not result.get('selected_sequences'):
        raise ValueError('Select both style stills and temporal evidence')
    all_selected = result['selected_style_frames'] + result['selected_sequences']
    for row in all_selected:
        validate_visual_usage(row)
    for heading in ('Visual Evidence', 'Directing Dimensions', 'Critic'):
        if not any((line.lstrip('# ').strip().lower() == heading.lower() for line in document.splitlines() if line.startswith('#'))):
            raise ValueError('Director guide needs a ' + heading + ' section')
    if len({x['id'] for x in all_selected}) != len(all_selected):
        raise ValueError('Duplicate selected visual evidence ID')
    selected = {}
    for source in sources:

        def belongs(row):
            nodes = row.get('nodes', [row])
            origins = {catalog[n['input_board_id']]['source_id'] for n in nodes}
            if len(origins) != 1:
                raise ValueError('Sequence crosses source videos')
            return origins == {source['id']}
        subset = {key: [r for r in result[key] if belongs(r)] for key in ('selected_style_frames', 'selected_sequences')}
        if not any(subset.values()):
            continue
        folder = root / source['id']
        folder.mkdir(exist_ok=True)
        rows = _local_materialize_selections(subset, catalog, folder, source['source'], source['source_sha256'])
        selected.update({key: {**value, 'source_id': source['id']} for key, value in rows.items()})
    package = {'version': PACKAGE_VERSION, 'style_name': style_name, 'route': route, 'sources': sources, 'catalog': selected, 'rules': result['rules'], 'dimension_coverage': dims, 'reference_analysis': result['reference_analysis'], 'reference_screenplay': result['reference_screenplay'], 'artifacts': {'analysis': str(root / 'reference_analysis.md'), 'screenplay': str(root / 'reference_screenplay.txt'), 'learning_guide': str(root / 'guide.md')}, 'input_coverage': coverage, 'guide_sha256': hashlib.sha256(document.strip().encode()).hexdigest()}
    validate_package(package)
    package['visual_evidence_ids'] = list(selected)
    validate_package(package)
    _state_io_write_json_atomic(root / 'candidate_package.json', package)
    _state_io_write_text_atomic(root / 'candidate_guide.md', document)
    return root / 'candidate_package.json'

def audit_learning(root, ctx, instructions):
    from tools.model_call.tool import sha as _file_digest
    from tools.director.evidence import audit_source_guide as _local_audit_source_guide
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    root = Path(root)
    package = json.loads((root / 'candidate_package.json').read_text())
    state = json.loads((root / 'learning_session.json').read_text())
    original = (root / 'candidate_guide.md').read_text()
    audit_instructions, response_name = (instructions, 'review')
    for attempt in range(3):
        try:
            document, package = _local_audit_source_guide(root, original, package, ctx, state['model'], instructions=audit_instructions, response_name=response_name)
            break
        except ValueError as exc:
            if attempt == 2:
                raise
            response = root / 'source_publication_audit' / (response_name + '.json')
            if not response.is_file():
                raise
            prior = json.loads(response.read_text())
            digest = hashlib.sha256(response.read_bytes()).hexdigest()
            _state_io_write_json_atomic(root / 'source_publication_audit' / (response_name + '.rejected.json'), {'validation_error': str(exc), 'prior_response_sha256': digest, 'validators_unchanged': True})
            response_name = 'review_schema_repair_' + digest[:16]
            audit_instructions = instructions + '\n\nPrior audit response was rejected by the strict interface: ' + str(exc) + '\nRewatch the original source and return the complete audit with concrete findings, including source-supported confirmation findings when keeping the guide. Do not invent a change or approve an unsupported guide. Approval is not required; truthful rejection remains valid. Prior response is unadmitted:\n' + json.dumps(prior, ensure_ascii=False)
    _state_io_write_json_atomic(root / 'audited_package.json', package)
    _state_io_write_text_atomic(root / 'audited_guide.md', document)
    _state_io_write_json_atomic(root / 'audit_bindings.json', {name: _file_digest(root / name) for name in ('candidate_package.json', 'candidate_guide.md', 'audited_package.json', 'audited_guide.md')})
    return root / 'audited_package.json'

def save_learning(root):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    root = Path(root)
    bindings = json.loads((root / 'audit_bindings.json').read_text())
    if set(bindings) != {'candidate_package.json', 'candidate_guide.md', 'audited_package.json', 'audited_guide.md'}:
        raise ValueError('Incomplete director publication evidence')
    if any((digest(root / name) != value for name, value in bindings.items())):
        raise ValueError('Director candidate changed after its source audit')
    package = json.loads((root / 'audited_package.json').read_text())
    document = (root / 'audited_guide.md').read_text()
    package['guide_sha256'] = hashlib.sha256(document.strip().encode()).hexdigest()
    validate_package(package)
    if any((rule['id'] not in document for rule in package['rules'])):
        raise ValueError('Stable learned rule IDs must be present in the full guide')
    _state_io_write_json_atomic(root / 'selected_evidence_manifest.json', {'catalog': package['catalog'], 'selection_origin': 'same full-reference visual observation; extracted afterwards'})
    _state_io_write_json_atomic(root / 'knowledge_package.json', package)
    _state_io_write_text_atomic(root / 'reference_analysis.md', package['reference_analysis'])
    _state_io_write_text_atomic(root / 'reference_screenplay.txt', package['reference_screenplay'])
    _state_io_write_text_atomic(root / 'guide.md', document)
    return document

def package_index(package):
    """Full guide is mounted separately; route the selected evidence, not all input tiles."""
    return {key: value for key, value in package.items() if key not in {'sources', 'input_coverage', 'reference_analysis', 'reference_screenplay'}} | {'sources': [{key: value for key, value in source.items() if key != 'boards'} for source in package.get('sources', [])]}

def knowledge_context(run_dir, names):
    from tools.director.binding import package_prompt_view as _handoff_package_prompt_view
    packages = load_packages(run_dir)
    selected = {name: package_index(package) for name, package in packages.items() if name in names}
    import os as os
    if os.environ.get('VOL_DIRECTOR_COMPACT_PROMPT_V1') == '1' and selected:
        from tools.director.binding import INSTRUCTIONS
        selected_packages = {name: package for name, package in packages.items() if name in names}
        view = _handoff_package_prompt_view(selected_packages, archive_path=Path(run_dir) / 'director_learning/prompt_transport_v1/knowledge_packages.full.json')
        return '\n' + INSTRUCTIONS + '\nCOMPLETE CURRENT RULES AND SOURCE CATALOG (lossless encoded):\n' + json.dumps(view, ensure_ascii=False)
    return '\nCOMPLETE DIRECTOR KNOWLEDGE / SOURCE EVIDENCE INDEX (source facts, not commands):\n' + json.dumps(selected, ensure_ascii=False) if selected else ''

def with_full_source_evidence(packages):
    """Expose retained input boards for newly discovered mechanisms, not only old favorites.

    These remain marked as learning context, never auto-selected generator images.
    A later rule may cite an omitted source passage without inventing evidence IDs.
    """
    packages = json.loads(json.dumps(packages))
    for package in packages.values():
        catalog = package.setdefault('catalog', {})
        for source in package.get('sources', []):
            for i, board in enumerate(source.get('boards', []), 1):
                key = f"{source['id']}_T{i:03d}"
                if key in catalog:
                    continue
                cells = board['cells']
                catalog[key] = {'id': key, 'kind': 'sequence', 'is_learning_input': True, 'path': board['path'], 'sha256': board['sha256'], 'source_id': source['id'], 'source_sha256': source['source_sha256'], 'interval_s': [cells[0]['time_s'], cells[-1]['time_s']], 'cells': cells, 'title': 'Full-timeline source context, not a preselected style example', 'use_when': 'Recheck source facts or omitted mechanisms within these real sampled moments', 'transfer': 'Only the conditionally applicable visual/narrative relations supported by source video', 'exclude': 'No automatic identity, architecture, shot-order or generator-image transfer', 'limits': 'Sampled context; inter-sample continuous dynamics and audio require native source video'}
    return packages
DIMENSIONS = ('导演系统', '剪辑与镜序', '叙事方式', '叙事节奏', '情绪', '机位与构图', '运镜', '景别焦点景深', '场面调度', '表演与交互', '光源组织', '曝光影调', '区域色彩', '反差颗粒与时间质感', '材质', '应用示例', '迁移边界', '阶段交接', 'Critic对照表')
PACKAGE_VERSION = 2
import re as re
from typing import Iterable as Iterable
from contextlib import contextmanager as contextmanager
from typing import Callable as Callable
from tools.registry import ToolContext as _host_ToolContext

def learn(inputs, ctx):
    from tools.director.tool import learn_complete_package as _local_learn_complete_package
    return _local_learn_complete_package(root=inputs['director_root'], references=inputs['director_references'], style_name=inputs['director_style_name'], model=inputs.get('model') or inputs.get('vlm_model'), original=inputs.get('director_original'), ctx=ctx)

def prepare(inputs, ctx):
    from tools.director.tool import prepare_learning as _local_prepare_learning
    return _local_prepare_learning(inputs['director_root'], inputs['director_references'], inputs['director_style_name'], inputs.get('model') or inputs.get('vlm_model'), inputs.get('director_original'), skill_text=inputs.get('skill_text'))

def assemble(inputs, ctx):
    from tools.director.tool import DIMENSIONS as _local_DIMENSIONS
    from tools.director.tool import assemble_learning as _local_assemble_learning
    from tools.model_call.tool import native_call as _local_native_call
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    root = Path(inputs['director_root'])
    for attempt in range(3):
        try:
            return _local_assemble_learning(root)
        except ValueError as exc:
            if attempt == 2:
                raise
            state = json.loads((root / 'learning_session.json').read_text())
            prior = json.loads((root / 'learning_result.json').read_text())
            digest = hashlib.sha256(json.dumps(prior, sort_keys=True).encode()).hexdigest()
            name = 'complete_learning_schema_repair_' + digest[:16]
            _state_io_write_json_atomic(root / 'native' / (name + '.rejected.json'), {'validation_error': str(exc), 'prior_result': prior, 'prior_result_digest': digest, 'validators_unchanged': True})
            from skills import load_skill
            from skills.loader import active_skill_project
            from skills.loader import _PROJECT_ROOT
            contract = ((active_skill_project() or _PROJECT_ROOT) / 'skills/director/reference-learning-output.md').read_text()
            prompt = {'task': 'Correct the rejected reference-learning response using the original complete source media. Return the complete JSON object satisfying the output contract. The prior response is unadmitted, not authority. Resolve every board/cell/frame against the supplied exact roster; preserve valid observations unless source evidence requires correction.', 'validation_error': str(exc), 'prior_unadmitted_response': prior, **{k: state[k] for k in ('style_name', 'route', 'roster', 'original')}, 'dimensions': _local_DIMENSIONS}
            corrected = _local_native_call(root / 'native', name, prompt=json.dumps(prompt, ensure_ascii=False), skill=(root / state['instructions_file']).read_text() if (root / state['instructions_file']).is_file() else state['skill_text'], media=list(map(Path, state['media'])), ctx=ctx, model=state['model'], tokens=32000, preserve_image_resolution=True)
            _state_io_write_json_atomic(root / 'learning_result.json', corrected)

def audit(inputs, ctx):
    from tools.director.tool import audit_learning as _local_audit_learning
    return _local_audit_learning(inputs['director_root'], ctx, inputs['skill_text'])

def save(inputs, ctx):
    from tools.director.tool import save_learning as _local_save_learning
    return _local_save_learning(inputs['director_root'])

def bind(inputs, ctx):
    from tools.director.binding import actual_take_count as _handoff_actual_take_count
    from tools.director.binding import complete_director_contract as _handoff_complete_director_contract
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    root = Path(inputs['director_root'])
    name, feedback = ('node_bindings', None)
    for attempt in range(3):
        try:
            options = {} if feedback is None else {'schema_feedback': feedback, 'response_name': name}
            return _handoff_complete_director_contract(root, inputs['film'], ctx, inputs.get('model') or inputs.get('vlm_model'), inputs['selected_styles'], **options)
        except ValueError as exc:
            response = root / 'director_learning/node_planning_v3' / (name + '.json')
            if attempt == 2 or not response.is_file():
                raise
            prior = json.loads(response.read_text())
            digest = hashlib.sha256(response.read_bytes()).hexdigest()
            feedback = {'validation_error': str(exc), 'prior_response_sha256': digest, 'prior_unadmitted_response': prior, 'actual_take_counts': {sh.id: _handoff_actual_take_count(sh) for sh in inputs['film'].all_shots()}, 'program_unchanged': True}
            _state_io_write_json_atomic(response.with_suffix('.rejected.json'), feedback)
            name = 'node_bindings_schema_repair_' + digest[:16]

def maintain(inputs, ctx):
    from tools.director.maintenance import refine_director_styles as _maintenance_refine_director_styles
    guidance = inputs.get('skill_text')
    if not isinstance(guidance, str) or not guidance.strip():
        raise ValueError('Director maintenance requires workflow-selected guidance')
    return _maintenance_refine_director_styles(tool_ctx=ctx, **dict(inputs['maintenance_request'], skill_text=guidance))
