"""Persist and execute workflow tables without selecting production strategies."""
from __future__ import annotations
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
import fcntl
import hashlib
import json
from pathlib import Path
import pickle
import shutil
import tempfile
from skills import load_skill
from skills import use_skill_snapshots
from .planner import ExecutionTable
from .planner import Step
from .planner import compile_workflow
from .planner import declared_json
from .planner import restore_table
from .planner import table_path
from .planner import validate_steps
from .planner import validate_production_branch
from .planner import condition
_Step = Step
_declared_json = declared_json
_declared_tool_steps = validate_steps
_active_stages: ContextVar[tuple] = ContextVar('vol_active_stages', default=())

def _write(path, document):
    from vol.artifacts import write_json_atomic as state_io_write_json_atomic
    state_io_write_json_atomic(path, document)

def _step_inputs(step, material, context):

    def binding(key):
        if key not in context:
            raise ValueError('Missing workflow context binding: ' + key)
        return context[key]
    if step.material_from_context:
        material = binding(step.material_from_context)
    overrides = {**step.inputs_override, **{key: binding(value) for key, value in step.inputs_from_context.items()}}
    return (material, overrides)

def _call_tool(tool_name, skills, material, context, tool_ctx, *, inputs_override=None):
    from tools.registry import invoke_workflow_tool
    return invoke_workflow_tool(tool_name, skills, material, context, tool_ctx, inputs_override)

def _flow_forward(result, previous, references):
    from tools.common import _flow_forward as forward
    return forward(result, previous, references)

def _published_context(step, result):
    """Only a skill-declared list of result fields may update later step inputs."""
    if not step.publish_context:
        return {}
    if not isinstance(result, dict) or not isinstance(result.get('context_updates'), dict):
        raise ValueError('This step must return its declared context_updates')
    updates = result['context_updates']
    if any(key not in updates for key in step.publish_context):
        raise ValueError('The tool omitted a declared context output')
    selected = {key: updates[key] for key in step.publish_context}
    return selected

def _snapshot_documents(table):
    return table.snapshots

@contextmanager
def _exclusive(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('a+b') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Execution table is already running: ' + str(path)) from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)

def _prompt_cache_needs_repair(step, result, context):
    """Rebuild an incompatible unsubmitted prompt without touching paid requests."""
    if step.tool != 'previs-finalize-prompt' or not isinstance(result, str):
        return False
    from models.capabilities import model_features
    from tools.generation.reference import is_h3_reference_prompt
    video_model = context.get('configured_video_model') or context.get('video_model')
    if not video_model or model_features(video_model).get('prompt_format') == 'h3' or not is_h3_reference_prompt(result):
        return False
    output = context.get('out_path')
    if output:
        path = Path(output)
        if path.is_file() or any(path.parent.glob(path.name + '*intent*')):
            raise RuntimeError('Cannot replace a prompt after a video request was frozen; preserve its original checkpoint')
    return True

def _replan_review_handoff(table, state, index, context, tool_ctx, llm, model, failure):
    """Let the workflow planner repair a mistaken review handoff, preserving submission inputs."""
    from dataclasses import replace
    from skills import use_skill_snapshots
    from tools.generation.reference import ReviewHandoffMismatch
    if not isinstance(failure, ReviewHandoffMismatch) or table.steps[index].tool != 'video-gen-from-previs':
        return False
    if any(row.get('kind') == 'independent_review_handoff' for row in state.get('plan_revisions', [])):
        return False
    original = table.steps[index]
    old_path = original.inputs_override.get('independent_review_path')
    if not old_path:
        return False
    review_context = dict(context, requested_flow=table.workflow,
        repair_feedback=('The selected evidence-check report is not an independent full-video viewing report. '
                         'Plan an independent viewing of the existing whitebox and save its accepted verdict with a media receipt at a distinct path. '
                         'Retain the finalized prompt, source video, image references, output, model and all frozen generation inputs. '
                         'The viewing step must be artifact-only so it does not replace the existing prompt.'))
    review_context['existing_whitebox_video'] = str(Path(context['work_dir']) / 'whitebox_cuts.mp4')
    repair_task = ('Plan only the remaining independent source viewing and the original video delivery; earlier steps are already complete. '
                   'Give the complete existing whitebox video as an explicit video input, save the independent verdict at a distinct path, '
                   'and bind that path to the delivery step. The viewing tool must receive a user request, preserve the final prompt '
                   'as artifact-only. The review tool inputs must include an explicit user_input asking for a JSON decision, videos containing the actual whitebox, and expected_json as the object {"decision": "accept"}, never a boolean. The JSON must use decision with values accept or reject. Save the response and its full-video receipt. '
                   + review_context['repair_feedback'])
    revised = compile_workflow(repair_task, context=review_context, tool_ctx=tool_ctx, llm=llm, model=model)
    rows = revised.steps
    candidates = [i for i, row in enumerate(rows) if row.tool == 'video-gen-from-previs']
    if len(candidates) != 1:
        raise ValueError('Review handoff replan must contain exactly one original delivery step')
    delivery_index = candidates[0]
    preceding = rows[:delivery_index]
    last_finalize = next((i for i in range(len(preceding) - 1, -1, -1) if preceding[i].tool == 'previs-finalize-prompt'), -1)
    reviews = preceding[last_finalize + 1:]
    if not reviews or any(row.tool != 'vlm-call' or row.inputs_override.get('artifact_only') is not True for row in reviews):
        raise ValueError('Review handoff replan must contain only artifact-only independent viewing steps before delivery')
    for row in reviews:
        contract = row.inputs_override.get('expected_json')
        if not isinstance(contract, dict) or contract.get('decision') != 'accept':
            raise ValueError('Independent review must declare expected_json as an object requiring decision accept')
        if 'repair_feedback' in row.inputs_from_context.values():
            raise ValueError('Independent review needs its own explicit viewing request')
        if not row.inputs_override.get('videos') and 'videos' not in row.inputs_from_context:
            raise ValueError('Independent review must explicitly bind the actual full video')
    new_path = rows[delivery_index].inputs_override.get('independent_review_path')
    if not new_path or str(new_path) == str(old_path):
        raise ValueError('Review handoff replan must bind a distinct independent review artifact')
    updated = replace(original, inputs_override={**original.inputs_override, 'independent_review_path': new_path})
    old_document = table.document()
    state.setdefault('plan_revisions', []).append({'kind': 'independent_review_handoff',
        'failure': str(failure), 'original_table': old_document,
        'replacement_steps': [asdict(row) for row in [*reviews, updated]]})
    table.steps[index:index + 1] = [*reviews, updated]
    for name, snapshot in revised.snapshots.items():
        table.snapshots.setdefault(name, snapshot)
    state['execution'][index:index + 1] = [{'index': index + i, 'tool': row.tool, 'status': 'pending'}
                                            for i, row in enumerate([*reviews, updated])]
    for i, record in enumerate(state['execution']):
        record['index'] = i
    state['table'] = table.document()
    return True

def _run_identity(context):
    keys = ('workflow_stage', 'node_id', 'out_path', 'work_dir', 'out_dir', 'llm_model', 'vlm_model', 'video_model', 'image_model', 'configured_video_model', 'blender_mcp_host', 'blender_mcp_port', 'blender_previs', 'previs_initial_first_frame', 'execution_strategy', 'blender_vlm_model', 'fps', 'duration', 'story', 'selected_styles', 'video_resolution', 'target_w', 'target_h', 'target_fps')
    from models.routing import selection_identity
    identity = {key: str(context[key]) if isinstance(context.get(key), Path) else context.get(key) for key in keys if key in context}
    identity['model_selection'] = selection_identity()
    return identity

def _store_result(folder, index, result):
    """Store trusted local runtime values; checksum before loading on resume."""
    payload = pickle.dumps(result, protocol=5)
    target = folder / (str(index) + '.result')
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as handle:
        handle.write(payload)
        staging = Path(handle.name)
    staging.replace(target)
    return {'path': target.name, 'sha256': hashlib.sha256(payload).hexdigest()}

def _load_result(folder, record):
    relative = record['path']
    if Path(relative).name != relative:
        raise ValueError('Result checkpoint must stay inside its execution table')
    payload = (folder / relative).read_bytes()
    if hashlib.sha256(payload).hexdigest() != record['sha256']:
        raise ValueError('Execution result checkpoint changed')
    return pickle.loads(payload)

def _execute_table(table, path, state, context, tool_ctx, material, llm, model):
    folder = path.with_suffix('')
    folder.mkdir(exist_ok=True)
    previous = material
    references = list(context.get('references') or [])
    last = None
    review = _declared_review(table.snapshots[table.workflow], table.steps, context, table.workflow)
    if review and (review[-1] / 'state.json').exists():
        lifecycle = json.loads((review[-1] / 'state.json').read_text())
        if lifecycle['status'] in ('blocked', 'budget_exhausted'):
            raise RuntimeError('Review cycle already started; preserve its original budget and evidence')
    if review and (not (review[-1] / 'state.json').exists()):
        review[-1].mkdir(parents=True, exist_ok=True)
        _write(review[-1] / 'state.json', {'status': 'preparing', 'max_revisions': review[0]['max_revisions'], 'revisions_started': 0, 'history': []})
    for index, step in enumerate(table.steps):
        record = state['execution'][index]
        applicable = condition(step.when, context) and (step.unless is None or not condition(step.unless, context))
        if not applicable:
            record['status'] = 'deferred' if step.defer_if_skipped else 'skipped'
            _write(path, state)
            continue
        validate_production_branch([step], context)
        if record['status'] == 'complete' and step.cache_result:
            cached = _load_result(folder, record['result'])
            if not _prompt_cache_needs_repair(step, cached, context):
                context.update(record.get('context_updates') or {})
                last = cached
                context.update(_published_context(step, last))
                if 'references' in record:
                    references = record['references']
                previous, references = _flow_forward(last, previous, references)
                continue
        record['status'] = 'running'
        state['status'] = 'running'
        _write(path, state)
        call_context = dict(context, active_workflow=table.workflow, references=references or context.get('references'), declared_workflow=True, execution_remaining_steps=[asdict(item) for item in table.steps[index + 1:]])
        step_material = step.material if step.material is not None else previous
        try:
            if review and step.tool == review[0]['review_tool']:
                previous, references, call_context = _run_review_cycle(review, step, previous, references, call_context, tool_ctx, llm, model)
                last = previous
            else:
                step_material, overrides = _step_inputs(step, step_material, call_context)
                try:
                    with use_skill_snapshots(table.snapshots):
                        last = _call_tool(step.tool, step.skills, step_material, call_context, tool_ctx, inputs_override=overrides or None)
                except Exception as failure:
                    if _replan_review_handoff(table, state, index, context, tool_ctx, llm, model, failure):
                        _write(path, state)
                        return _execute_table(table, path, state, context, tool_ctx, material, llm, model)
                    if not step.recovery_workflow or not getattr(failure, 'allow_workflow_recovery', True):
                        raise
                    level = int(context.get('recovery_depth', 0))
                    if level >= 4:
                        raise RuntimeError('Workflow recovery recursion limit reached') from failure
                    record['failure'] = {'type': type(failure).__name__, 'message': str(failure)}
                    record['recovery_workflow'] = step.recovery_workflow
                    _write(path, state)
                    recovery_context = dict(call_context, workflow_stage='recovery', requested_flow=step.recovery_workflow, recovery_depth=level + 1, failed_step=asdict(step), failure=record['failure'])
                    last = resolve_and_run('Recover ' + table.workflow + ' step ' + str(index), context=recovery_context, tool_ctx=tool_ctx, material=step_material, llm=llm, model=model)
                    if last is None:
                        raise failure
            from tools.registry import DeferredResult
            from tools.registry import SavedExecution
            if isinstance(last, SavedExecution):
                from .planner import freeze_skill
                restored = validate_steps(last.steps, context, preserve_conditions=True)
                state.setdefault('plan_revisions', []).append({'after_step': index, 'provenance': last.provenance, 'previous_remaining_steps': [asdict(item) for item in table.steps[index + 1:]], 'verified_remaining_steps': [asdict(item) for item in restored]})
                old_rows = list(zip(table.steps[index + 1:], state['execution'][index + 1:]))
                records = []
                for offset, item in enumerate(restored):
                    prior = next((entry for old, entry in old_rows if asdict(old) == asdict(item)), None)
                    records.append(dict(prior, index=index + 1 + offset) if prior else {'index': index + 1 + offset, 'tool': item.tool, 'status': 'pending'})
                table.steps[index + 1:] = restored
                state['execution'][index + 1:] = records
                for item in restored:
                    for name in item.skills:
                        table.snapshots.setdefault(name, freeze_skill(load_skill(name)))
                state['table'] = table.document()
                references = last.references or references
                record['references'] = [str(path) for path in references]
                record['context_updates'] = last.context_updates
                context.update(last.context_updates)
                last = last.material
            published = _published_context(step, last)
            if published:
                record['published_context_keys'] = list(published)
                try:
                    json.dumps(published)
                except (TypeError, ValueError):
                    pass
                else:
                    record.setdefault('context_updates', {}).update(published)
                context.update(published)
            deferred = isinstance(last, DeferredResult)
            if deferred:
                last = last.value
            record.update(status='deferred' if deferred else 'complete', result=_store_result(folder, index, last))
            record.pop('error', None)
            _write(path, state)
        except BaseException as exc:
            record.update(status='interrupted', error={'type': type(exc).__name__, 'message': str(exc)})
            state['status'] = 'interrupted'
            _write(path, state)
            raise
        previous, references = _flow_forward(last, previous, references)
    state['status'] = 'deferred' if any((r['status'] == 'deferred' for r in state['execution'])) else 'complete'
    _write(path, state)
    return last

def resolve_and_run(task, *, context, tool_ctx, llm=None, model=None, material=None, depth=0):
    stage = context.get('workflow_stage')
    identity = (stage, context.get('node_id')) if stage else ('unscoped', task)
    active = _active_stages.get()
    if len(active) >= 32:
        raise ValueError('Workflow nesting limit exceeded')
    if stage != 'recovery' and any(
        previous[0] == identity[0] and (previous[1] == identity[1] or (stage and (previous[1] is None or identity[1] is None)))
        for previous in active
    ):
        raise ValueError('Workflow stage is already active; recursive execution is not allowed: ' + str(stage))
    token = _active_stages.set((*active, identity))
    try:
        return _resolve_and_run(task, context=context, tool_ctx=tool_ctx, llm=llm, model=model, material=material, depth=depth)
    finally:
        _active_stages.reset(token)

def _resolve_and_run(task, *, context, tool_ctx, llm=None, model=None, material=None, depth=0):
    if depth:
        raise ValueError('Compile flat execution tables instead of recursive runtime tasks')
    context = dict(context)
    run_root = getattr(getattr(tool_ctx, 'film_state', None), 'run_dir', None)
    if run_root:
        context.setdefault('run_dir', str(run_root))
    if hasattr(material, 'all_shots'):
        context.setdefault('film', material)
        context.setdefault('review_single_shot_film', len(list(material.all_shots())) == 1)
    context.setdefault('review_run_dir', str(getattr(getattr(tool_ctx, 'film_state', None), 'run_dir', None) or context.get('run_dir') or context.get('out_dir') or context.get('work_dir') or ''))
    llm = llm or tool_ctx.llm
    model = model or context.get('llm_model')
    path = table_path(task, context)
    with _exclusive(path):
        if path.is_file():
            state = json.loads(path.read_text())
            table = restore_table(state['table'])
            if state['run_identity'] != _run_identity(context):
                raise ValueError('Frozen execution inputs/profile changed; use a new run directory')
            requested = getattr(tool_ctx, 'workflow_skills', {}).get(context.get('workflow_stage')) or context.get('requested_flow')
            if requested and requested != table.workflow:
                raise ValueError('A frozen execution table cannot switch workflow')
        else:
            table = compile_workflow(task, context=context, tool_ctx=tool_ctx, llm=llm, model=model)
            state = {'schema': 'vol_execution_table_v1', 'table': table.document(), 'run_identity': _run_identity(context), 'status': 'planned', 'execution': [{'index': i, 'tool': step.tool, 'status': 'pending'} for i, step in enumerate(table.steps)]}
            _write(path, state)
        with use_skill_snapshots(_snapshot_documents(table)):
            return _execute_table(table, path, state, context, tool_ctx, material if material is not None else task, llm, model)

def run_planned_steps(steps, *, context, tool_ctx):
    """Execute an already-authored flat table through the same persistent engine."""
    from .planner import freeze_skill
    rows = []
    for source in steps:
        row = dict(source)
        overrides = dict(row.get('inputs_override') or {})
        if row.get('material') is None and 'material' in overrides:
            row['material'] = overrides.pop('material')
        row['inputs_override'] = overrides
        row.setdefault('cache_result', bool(context.get('cache_planned_steps', False)))
        rows.append(row)
    if context.get('workflow_knowledge_body'):
        from .planner import bind_knowledge
        rows = bind_knowledge(rows, context['workflow_knowledge_body'], context)
    validated = validate_steps(rows, context, preserve_conditions=True)
    signature = hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()
    task = 'Execute prepared tool table ' + signature
    context = dict(context, workflow_stage=context.get('workflow_stage') or 'prepared-table')
    run_root = getattr(getattr(tool_ctx, 'film_state', None), 'run_dir', None)
    if run_root:
        context.setdefault('run_dir', str(run_root))
    path = table_path(task, context)
    name = 'prepared-execution-table'
    with _exclusive(path):
        if path.is_file():
            state = json.loads(path.read_text())
            table = restore_table(state['table'])
            if state['run_identity'] != _run_identity(context):
                raise ValueError('Frozen prepared-table inputs changed')
        else:
            snapshots = {name: '---\nname: prepared-execution-table\ndescription: Frozen caller-authored tool steps\nkind: knowledge\n---\nExecute the saved steps in order.'}
            for step in validated:
                for skill in step.skills:
                    snapshots[skill] = freeze_skill(load_skill(skill))
            table = ExecutionTable(name, task, validated, snapshots)
            state = {'schema': 'vol_execution_table_v1', 'table': table.document(), 'run_identity': _run_identity(context), 'status': 'planned', 'execution': [{'index': i, 'tool': step.tool, 'status': 'pending'} for i, step in enumerate(table.steps)]}
            _write(path, state)
        with use_skill_snapshots(table.snapshots):
            return _execute_table(table, path, state, context, tool_ctx, context.get('base_material') or '', getattr(tool_ctx, 'llm', None), context.get('llm_model'))
from tools.common import _skill_text_for

def _workflow_path(base, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError('Review-cycle paths must be relative to their declared scope')
    path = (base / relative).resolve()
    if path == base or not path.is_relative_to(base):
        raise ValueError(f'Review-cycle path leaves its scope: {relative}')
    return path

def _declared_review(body, steps, context, skill):
    config = _declared_json(body, 'vol-review')
    if config is None:
        return None
    if not isinstance(config, dict) or sum((step.tool == config.get('review_tool') for step in steps)) != 1:
        raise ValueError('vol-review must name exactly one declared review tool')
    maximum, accept = (config.get('max_revisions'), config.get('accept'))
    if type(maximum) is not int or maximum < 0 or (not isinstance(accept, str)) or (not accept) or (accept == 'revise') or any((step.task for step in steps)):
        raise ValueError('vol-review needs a flat workflow, an acceptance decision and a non-negative budget')
    planner = load_skill(config['planning_skill'])
    from .planner import bind_knowledge
    templates = bind_knowledge(config.get('repair_steps', []), body, context)
    if not isinstance(templates, list) or (maximum and (not templates)):
        raise ValueError('vol-review needs declared repair step templates')
    choices = {}
    active = []
    labels = set()
    for template in templates:
        label = template.get('id') if isinstance(template, dict) else None
        if not isinstance(label, str) or not label or label in labels:
            raise ValueError('Review repair template IDs must be nonempty and unique')
        labels.add(label)
        enabled = _declared_tool_steps([template], context)
        if enabled:
            choices[label], = enabled
            active.append(template)
    required = config.get('required_step_ids', [])
    if not isinstance(required, list) or any((not isinstance(label, str) or label not in choices for label in required)):
        raise ValueError('Review required_step_ids must name declared repair steps')
    base = context.get('work_dir') or context.get('out_dir')
    if not base:
        raise ValueError('vol-review requires a persistent work_dir or out_dir')
    base = Path(base).resolve()
    report = _workflow_path(base, config.get('report_path'))
    root_key = config.get('publish_root_from_context')
    if root_key is not None and (not isinstance(root_key, str) or not context.get(root_key)):
        raise ValueError('vol-review publish_root_from_context must name an available directory')
    publish_root = Path(context[root_key]).resolve() if root_key else base
    if not base.is_relative_to(publish_root):
        raise ValueError('vol-review work scope must be within its publication root')
    for key in ('preserve', 'seed_files', 'publish_files', 'candidate_files'):
        entries = config.get(key, [])
        if not isinstance(entries, list):
            raise ValueError(f'vol-review {key} must be a list of scoped paths')
        for path in entries:
            _workflow_path(publish_root if key in ('seed_files', 'publish_files') else base, path)
    checks = config.get('artifact_checks', [])
    if not isinstance(checks, list):
        raise ValueError('vol-review artifact_checks must be a list')
    for check in checks:
        if not isinstance(check, dict) or set(check) != {'path', 'empty_fields'}:
            raise ValueError('Each review artifact check needs path and empty_fields')
        names = check['empty_fields']
        if not isinstance(names, list) or not names or any((not isinstance(name, str) or not name for name in names)):
            raise ValueError('Review artifact empty_fields must name one or more JSON list fields')
        _workflow_path(base, check['path'])
    folder = _workflow_path(base, f'review_cycles/{skill}')
    return ({**config, 'repair_steps': active}, planner, choices, base, report, publish_root, folder)

def _copy_review_files(source, destination, entries, *, backup=None):
    for relative in entries:
        path = _workflow_path(source, relative)
        if not path.exists():
            raise FileNotFoundError(path)
        if path.is_dir() and destination.is_relative_to(path):
            raise ValueError(f'Review-cycle copy would recurse into its own output: {path}')
        files = sorted((p for p in path.rglob('*') if p.is_file())) if path.is_dir() else [path]
        for file in files:
            name = file.relative_to(source).as_posix()
            _workflow_path(source, name)
            target = _workflow_path(destination, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if backup is not None and target.is_file():
                original = _workflow_path(backup, name)
                original.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(target, original)
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
                staging = Path(temporary.name)
            try:
                shutil.copyfile(file, staging)
                staging.replace(target)
            finally:
                staging.unlink(missing_ok=True)

def _review_artifact_checks(base, checks):
    evidence = []
    for check in checks:
        path = _workflow_path(base, check['path'])
        raw = path.read_bytes()
        data = json.loads(raw)
        fields = {}
        for name in check['empty_fields']:
            if not isinstance(data, dict) or not isinstance(data.get(name), list):
                raise ValueError(f"Review artifact {check['path']} must contain a JSON list field {name}")
            fields[name] = data[name]
        evidence.append({'path': check['path'], 'sha256': hashlib.sha256(raw).hexdigest(), 'fields': fields, 'passed': not any(fields.values())})
    return evidence

def _run_review_cycle(review, step, previous, references, context, tool_ctx, llm, model):
    from models.runtime import llm_call_context as _llm_llm_call_context
    from models.runtime import parse_json as _llm_parse_json
    from vol.artifacts import write_json_atomic
    from vol.artifacts import write_text_atomic
    config, planner, choices, base, report, publish_root, folder = review
    state_path = folder / 'state.json'
    state = json.loads(state_path.read_text())
    context = dict(context, review_report_path=str(report), review_candidate_dir=str(base))
    if hasattr(previous, 'all_shots') and hasattr(previous, 'scenes'):
        context.setdefault('film', previous)

    def call(tool_step):
        call_context = dict(context, references=references or context.get('references'))
        material, overrides = _step_inputs(tool_step, previous, call_context)
        return _call_tool(tool_step.tool, tool_step.skills, material, call_context, tool_ctx, inputs_override=overrides or None)

    def report_write_identity():
        if report.is_file():
            file = report.stat()
            return (file.st_ino, file.st_size, file.st_mtime_ns)
        return None

    def candidate_identity():
        files = {}
        for name in config.get('candidate_files', []):
            with _workflow_path(base, name).open('rb') as candidate:
                files[name] = hashlib.file_digest(candidate, 'sha256').hexdigest()
        return files
    while True:
        number = state['revisions_started']
        round_dir = folder / f'round_{number:02d}'
        round_dir.mkdir()
        entry = {'round': number, 'status': 'reviewing', 'candidate_dir': context['review_candidate_dir']}
        state['history'].append(entry)
        state['status'] = 'reviewing'
        write_json_atomic(state_path, state)
        before = report_write_identity()
        try:
            signature = candidate_identity()
            if signature and number and (state['history'][-2]['candidate_sha256'] == signature):
                raise RuntimeError('Repair did not change the declared candidate files; repeated review was skipped')
            entry['candidate_sha256'] = signature
            checks = config.get('artifact_checks', [])
            host_checks = _review_artifact_checks(base, checks)
            if host_checks:
                write_json_atomic(round_dir / 'host_checks.json', host_checks)
                entry['host_checks'] = host_checks
            call(step)
            after = report_write_identity()
            if after is None or after == before:
                raise ValueError('Review tool did not write a new report for this candidate')
            raw = report.read_text(encoding='utf-8')
            shutil.copyfile(report, round_dir / 'review.raw.json')
            companion = report.with_name(report.name + '.inputs.json')
            if companion.is_file():
                shutil.copyfile(companion, round_dir / 'review.raw.json.inputs.json')
            if candidate_identity() != signature or _review_artifact_checks(base, checks) != host_checks:
                raise RuntimeError('Declared candidate files changed during review')
            candidate = Path(context['review_candidate_dir'])
            preserve = config.get('preserve', [])
            revised_files = [name for name in preserve if candidate != base and _workflow_path(candidate, name).exists()]
            _copy_review_files(candidate, round_dir / 'artifacts', revised_files)
            _copy_review_files(base, round_dir / 'artifacts', [name for name in preserve if name not in revised_files])
            checked = _llm_parse_json(raw)
            decision = checked.get('decision') if isinstance(checked, dict) else None
            if decision not in (config['accept'], 'revise'):
                raise ValueError('Review report has no recognized decision')
            if host_checks:
                entry['visual_decision'] = decision
                if not all((check['passed'] for check in host_checks)):
                    decision = 'revise'
            entry.update(decision=decision, raw_report=str(round_dir / 'review.raw.json'), report_sha256=hashlib.sha256(report.read_bytes()).hexdigest(), status=decision)
            if decision == config['accept']:
                files = config.get('publish_files', [])
                for row in reversed(state['history']):
                    candidate = Path(row['candidate_dir'])
                    if candidate == base or not any((_workflow_path(candidate, name).exists() for name in files)):
                        continue
                    if not all((_workflow_path(candidate, name).exists() for name in files)):
                        raise RuntimeError(f'Accepted candidate has incomplete publish_files: {candidate}')
                    _copy_review_files(candidate, publish_root, files, backup=folder / 'previous_outputs')
                    state['published_revision_dir'] = str(candidate)
                    break
                state['status'] = 'accepted'
                write_json_atomic(state_path, state)
                return (previous, references, context)
            if number >= config['max_revisions']:
                state['status'] = 'budget_exhausted'
                raise RuntimeError(f"Review repair budget exhausted; report retained at {entry['raw_report']}")
            state['status'] = 'planning_repair'
            write_json_atomic(state_path, state)
            history = [{**row, 'report': Path(row['raw_report']).read_text(encoding='utf-8')} for row in state['history']]
            feedback = {'latest_review': raw, 'candidate_history': history}
            if host_checks:
                feedback['host_checks'] = host_checks
                feedback['effective_decision'] = decision
            with _llm_llm_call_context(role='resolver-review-repair', skills=[planner.name], attempt=number + 1):
                plan = llm(planner.body + '\nReturn one JSON object with step_ids (ordered declared IDs) and reason.', json.dumps({'feedback': feedback, 'allowed_steps': config['repair_steps'], 'required_step_ids': config.get('required_step_ids', []), 'remaining_revisions': config['max_revisions'] - number}, ensure_ascii=False), model=model or '', max_tokens=4000)
            write_text_atomic(round_dir / 'repair_plan.raw.json', plan)
            planned = _llm_parse_json(plan)
            ids = planned.get('step_ids') if isinstance(planned, dict) else None
            if not isinstance(ids, list) or any((not isinstance(label, str) or label not in choices for label in ids)) or len(set(ids)) != len(ids) or (ids and (not set(config.get('required_step_ids', [])) <= set(ids))):
                raise ValueError('Review repair plan must include required declared step IDs without repetition')
            if not ids:
                raise RuntimeError(f"Review planner found no authorized repair; see {round_dir / 'repair_plan.raw.json'}")
            revision_dir = round_dir / 'revision'
            revision_dir.mkdir()
            _copy_review_files(publish_root, revision_dir, config.get('seed_files', []))
            context.update(review_round_dir=str(revision_dir), review_candidate_dir=str(revision_dir), review_feedback=feedback)
            state.update(status='repairing', revisions_started=number + 1)
            entry['repair_steps'] = ids
            write_json_atomic(state_path, state)
            for label in ids:
                result = call(choices[label])
                previous, references = _flow_forward(result, previous, references)
        except Exception as exc:
            if report.is_file() and report_write_identity() != before and (not (round_dir / 'review.raw.json').is_file()):
                shutil.copyfile(report, round_dir / 'review.raw.json')
            entry['error'] = {'type': type(exc).__name__, 'message': str(exc)}
            if state['status'] != 'budget_exhausted':
                state['status'] = 'blocked'
            write_json_atomic(state_path, state)
            raise
