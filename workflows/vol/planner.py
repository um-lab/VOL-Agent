"""Select workflow skills and compile their ordered, validated execution tables."""
from __future__ import annotations
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
import hashlib
import json
import re
from pathlib import Path
from typing import Any
from skills import list_skills

def load_skill(name):
    from . import executor
    return executor.load_skill(name)
_ROOT = Path(__file__).resolve().parents[2]

@dataclass
class Step:
    tool: str | None = None
    task: str | None = None
    skills: list[str] = field(default_factory=list)
    inputs_override: dict = field(default_factory=dict)
    material: Any = None
    material_from_context: str | None = None
    inputs_from_context: dict[str, str] = field(default_factory=dict)
    when: Any = None
    unless: Any = None
    defer_if_skipped: bool = False
    recovery_workflow: str | None = None
    cache_result: bool = True
    publish_context: list[str] = field(default_factory=list)

@dataclass
class ExecutionTable:
    workflow: str
    task: str
    steps: list[Step]
    snapshots: dict[str, str]
    review: dict | None = None
    version: int = 1

    def document(self):
        return asdict(self)

def workflow_catalog():
    """Workflow role is explicit registry metadata, never inferred from names."""
    return [skill for skill in list_skills() if skill.kind == 'workflow']

def condition(value, context):
    if value is None:
        return True
    if isinstance(value, str):
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', value):
            raise ValueError('Workflow condition must be a context key, not an expression: ' + value)
        return bool(context.get(value))
    if not isinstance(value, dict) or len(value) != 1:
        raise ValueError('A workflow condition needs a context key or one logical operation')
    op, argument = next(iter(value.items()))
    if op == 'eq':
        if not isinstance(argument, list) or len(argument) != 2 or (not isinstance(argument[0], str)):
            raise ValueError('An eq condition needs [context_key, value]')
        if argument[0] == 'stop_after' and argument[1] not in (None, 'style', 'coding', 'elaborate', 'build', 'prompt', 'assets', 'whitebox', 'whitebox-draft', 'first-frame-prompt', 'first-frame'):
            raise ValueError('Unknown stop_after boundary: ' + str(argument[1]))
        return context.get(argument[0]) == argument[1]
    if op == 'not':
        return not condition(argument, context)
    if op not in ('all', 'any') or not isinstance(argument, list):
        raise ValueError('Workflow conditions support all, any and not')
    results = [condition(item, context) for item in argument]
    return all(results) if op == 'all' else any(results)

def declared_json(body: str, name: str):
    marker = '```' + name + '\n'
    if marker not in body:
        return None
    _, _, tail = body.partition(marker)
    content, end, _ = tail.partition('\n```')
    if not end:
        raise ValueError('Unclosed workflow block: ' + name)
    return json.loads(content)

def validate_steps(rows, context, *, allow_tasks=False, preserve_conditions=False):
    from tools.registry import load_tool as tools_load_tool
    if not isinstance(rows, list):
        raise ValueError('An execution table must contain a JSON array of steps')
    steps = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Each execution step must be a JSON object')
        if not preserve_conditions and (not condition(row.get('when'), context)):
            continue
        if not preserve_conditions and 'unless' in row and condition(row['unless'], context):
            continue
        tool = row.get('tool')
        task = row.get('task')
        if task or not isinstance(tool, str) or (not tool):
            raise ValueError('Execution tables must be flat registered tool steps')
        from tools.registry import resolve
        tool, normalized_overrides = resolve(tool, row.get('inputs_override'))
        row = dict(row, tool=tool, inputs_override=normalized_overrides)
        specification = tools_load_tool(tool)
        when_ok = condition(row.get('when'), context)
        unless_matches = condition(row['unless'], context) if 'unless' in row and row['unless'] is not None else False
        applicable = when_ok and not unless_matches
        if applicable:
            for key in getattr(specification, 'requires_context', ()):
                if not context.get(key):
                    raise ValueError('The tool requires an explicit run context value: ' + key)
        names = row.get('skills', [])
        if not isinstance(names, list) or any((not isinstance(name, str) for name in names)):
            raise ValueError('Step skills must be an array of registered names')
        names = list(dict.fromkeys((load_skill(name).name for name in names)))
        overrides = row.get('inputs_override', {})
        bindings = row.get('inputs_from_context', {})
        material_key = row.get('material_from_context')
        if not isinstance(overrides, dict) or not isinstance(bindings, dict):
            raise ValueError('Step overrides and context bindings must be JSON objects')
        if any((not isinstance(k, str) or not isinstance(v, str) or (not v) for k, v in bindings.items())):
            raise ValueError('Context bindings require nonempty context keys')
        if set(bindings) & set(overrides):
            raise ValueError('A step input cannot have both a literal override and a context binding')
        if material_key is not None and (not isinstance(material_key, str) or not material_key):
            raise ValueError('Material bindings require a nonempty context key')
        if row.get('recovery_workflow'):
            recovery = load_skill(row['recovery_workflow'])
            if recovery.meta.kind != 'workflow':
                raise ValueError('Recovery must reference a workflow skill')
        published = row.get('publish_context', [])
        if not isinstance(published, list) or any(not isinstance(key, str) or not key for key in published) or len(set(published)) != len(published):
            raise ValueError('Published context must name unique nonempty output keys')
        steps.append(Step(tool=tool, skills=names, inputs_override=overrides, material=row.get('material'), material_from_context=material_key, inputs_from_context=bindings, when=row.get('when'), unless=row.get('unless'), defer_if_skipped=row.get('defer_if_skipped', False), recovery_workflow=row.get('recovery_workflow'), cache_result=row.get('cache_result', True), publish_context=published))
    return steps

def validate_production_branch(steps, context):
    """Reject a shot plan that crosses the configured video production lane."""
    if context.get('workflow_stage') == 'build':
        for step in steps:
            if step.tool == 'film-build' and condition(step.when, context) and (step.unless is None or not condition(step.unless, context)):
                raise ValueError('BUILD cannot call itself; select validation, grounding or photography capabilities')
    if context.get('workflow_stage') != 'shot' or type(context.get('blender_previs')) is not bool:
        return
    from tools.registry import profiles
    enabled = context['blender_previs']
    rewritten = False
    for step in steps:
        if not condition(step.when, context) or (step.unless is not None and condition(step.unless, context)):
            continue
        profile = profiles().get(step.tool, {})
        if step.tool == 'prompt-rewrite':
            rewritten = True
        if enabled and rewritten and step.tool in ('previs-plan', 'previs-render', 'previs-refine') and ('user_input' in step.inputs_override or 'user_input' in step.inputs_from_context):
            raise ValueError('Whitebox steps must receive the preceding rewritten prompt as material, not replace user_input')
        if step.tool in ('entity-previs-build', 'scene-previs-build', 'previs-sequence-review'):
            raise ValueError('A shot workflow cannot directly execute entity, scene or whole-film operations: ' + step.tool)
        if not enabled and profile.get('tool') == 'blender':
            raise ValueError('Direct video workflow cannot execute a whitebox operation: ' + step.tool)
        if enabled and step.tool == 'video-gen':
            raise ValueError('Whitebox video workflow cannot submit direct video generation')

def select_workflow(task, *, llm, model=None):
    from models.runtime import llm_call_context as llm_llm_call_context
    from models.runtime import parse_json as llm_parse_json
    catalog = workflow_catalog()
    system = (_ROOT / 'skills/workflows/planning.md').read_text()
    from tools.registry import list_tools
    user = 'TASK:\n' + task + '\n\nWORKFLOW SKILLS:\n' + '\n'.join(s.catalog_line() for s in catalog)
    user += '\n\nTOOLS:\n' + '\n'.join(t.catalog_line() for t in list_tools())
    user += '\n\nALL SKILLS:\n' + '\n'.join(s.catalog_line() for s in list_skills())
    with llm_llm_call_context(role='workflow-selection'):
        result = llm_parse_json(llm(system, user, model=model or '', max_tokens=2000))
    name = result.get('selection')
    if name not in {s.name for s in catalog}:
        raise ValueError('The planner must select a registered workflow skill: ' + repr(name))
    return name

def default_workflow(stage, context=None):
    """Read the configured stage binding from the active skill project."""
    from skills.loader import active_skill_project
    project = active_skill_project() or _ROOT
    path = project / 'skills/workflows/defaults.json'
    if not path.is_file():
        path = _ROOT / 'skills/workflows/defaults.json'
    defaults = json.loads(path.read_text())
    selected = defaults.get(stage)
    if isinstance(selected, list):
        for candidate in selected:
            if not isinstance(candidate, dict) or not isinstance(candidate.get('workflow'), str):
                raise ValueError('Conditional workflow defaults need a workflow name')
            facts = context or {}
            if condition(candidate.get('when'), facts) and ('unless' not in candidate or not condition(candidate['unless'], facts)):
                return candidate['workflow']
        return None
    if selected is not None and not isinstance(selected, str):
        raise ValueError('Workflow default must be a name or conditional choices')
    return selected

def compile_workflow(task, *, context, tool_ctx, llm=None, model=None):
    from models.runtime import llm_call_context as llm_llm_call_context
    from models.runtime import parse_json as llm_parse_json
    from tools.registry import list_tools as tools_list_tools
    chosen = getattr(tool_ctx, 'workflow_skills', {}).get(context.get('workflow_stage')) or context.get('requested_flow')
    llm = llm or tool_ctx.llm
    if not chosen:
        chosen = default_workflow(context.get('workflow_stage'), context)
    if not chosen and context.get('skip_llm'):
        raise ValueError('Offline planning requires an explicit workflow or a skill-defined default')
    name = chosen or select_workflow(task, llm=llm, model=model)
    skill = load_skill(name)
    body = skill.body or ''
    if context.get('skip_llm'):
        from skills.loader import active_skill_project
        recipe_path = (active_skill_project() or _ROOT) / 'skills/workflows/offline-recipes.json'
        recipes = json.loads(recipe_path.read_text(encoding='utf-8')) if recipe_path.is_file() else {}
        rows = recipes.get(name, {}).get('steps')
        if rows is None:
            rows = declared_json(body, 'vol-workflow')  # compatibility for external projects
        if rows is None:
            raise ValueError('This workflow needs model planning; --skip-llm cannot expand it')
    else:
        system = (_ROOT / 'skills/workflows/execution-planning.md').read_text()
        facts = {k: v for k, v in context.items() if isinstance(v, (str, bool, int, float, type(None))) or (isinstance(v, list) and all(isinstance(x, (str, bool, int, float, type(None))) for x in v))}
        # Objects such as Film are not serializable, but their presence is relevant
        # to conditional workflow steps and can be bound by name at execution.
        available = sorted(k for k, v in context.items() if v is not None)
        from tools.registry import profiles, routes
        public = {t.name for t in tools_list_tools()}
        operations = []
        stage = context.get('workflow_stage')
        scoped_operations = {
            'production': {('blender', 'configure-continuity'), ('director', 'load'), ('vol', 'author'), ('production', 'render')},
            'authoring': {('production', 'coding'), ('production', 'build'), ('production', 'prompts'), ('production', 'prompt-preview'), ('production', 'plan')},
            'build': {('vol', 'validate'), ('vol', 'ground'), ('vol', 'photography'), ('production', 'elaborate')},
        }
        if stage == 'whitebox-refinement' and context.get('whitebox_phase') in ('render', 'review', 'repair'):
            operation = {'render': 'previs-render', 'review': 'previs-inspect', 'repair': 'previs-plan'}[context['whitebox_phase']]
            scoped_operations[stage] = {('blender', operation)}
            system += '\nFor this phase the sole permitted operation is blender with operation ' + operation + '. Do not call the parent refinement operation.\n'
        for capability, choices in routes().items():
            if capability not in public:
                continue
            for operation, route in choices.items():
                if stage in scoped_operations and (capability, operation) not in scoped_operations[stage]:
                    continue
                profile = profiles().get(route['profile'], {})
                operations.append({'tool': capability, 'operation': operation, 'description': profile.get('description', ''), 'inputs': profile.get('inputs', ''), 'outputs': profile.get('outputs', '')})
        workflow = re.sub(r'```vol-(?:workflow|knowledge|node-outputs|review)\n.*?\n```', '', body, flags=re.S).strip()
        scoped_tools = {row['tool'] for row in operations}
        user = json.dumps({'task': task, 'context': facts, 'available_context_keys': available, 'workflow': workflow, 'tools': [t.catalog_line() for t in tools_list_tools() if t.name in scoped_tools], 'operations': operations, 'skills': [s.catalog_line() for s in list_skills() if s.kind != 'workflow']}, ensure_ascii=False)
        for attempt in range(3):
            with llm_llm_call_context(role='workflow-compilation', skills=[name]):
                rows = llm_parse_json(llm(system, user, model=model or '', max_tokens=8000)).get('steps')
            try:
                if not isinstance(rows, list) or not rows:
                    raise ValueError('Workflow planning must return a nonempty execution table')
                if stage in scoped_operations:
                    from tools.registry import resolve
                    allowed = {resolve(tool, {'operation': op})[0] for tool, op in scoped_operations[stage]}
                    for row in rows:
                        if resolve(row.get('tool'), row.get('inputs_override'))[0] not in allowed:
                            raise ValueError('The planned operation is outside the current workflow stage: ' + str(row.get('tool')))
                checked = validate_steps(bind_knowledge(rows, body, context), context, preserve_conditions=True)
                validate_production_branch(checked, context)
                if stage == 'authoring' and any('skip_pipeline' in json.dumps([step.when, step.unless]) for step in checked):
                    raise ValueError('skip_pipeline does not skip text authoring stages')
                if stage == 'authoring':
                    builds = [step for step in checked if step.tool == 'film-build']
                    at_elaborate = dict(context, stop_after='elaborate')
                    if len(builds) != 1 or not condition(builds[0].when, at_elaborate) or (builds[0].unless is not None and condition(builds[0].unless, at_elaborate)):
                        raise ValueError('The elaborate boundary must run film-build before stopping')
                if stage == 'production':
                    text_only = dict(context, skip_pipeline=True)
                    if any(step.tool == 'film-render' and condition(step.when, text_only) and (step.unless is None or not condition(step.unless, text_only)) for step in checked):
                        raise ValueError('skip_pipeline must prevent media production')
                break
            except (ValueError, KeyError, TypeError) as error:
                if attempt == 2:
                    raise
                user += '\n\nThe previous table was rejected: ' + str(error) + '. Return a corrected complete table.'
    rows = bind_knowledge(rows, skill.body or '', context)
    steps = validate_steps(rows, context, preserve_conditions=True)
    validate_production_branch(steps, context)
    snapshots = {name: freeze_skill(skill)}
    extra = set(context.get('selected_styles') or [])
    for step in steps:
        extra.update(step.skills)
        if step.recovery_workflow:
            extra.add(step.recovery_workflow)
    review = declared_json(skill.body or '', 'vol-review')
    if review:
        extra.add(review['planning_skill'])
        for row in review.get('repair_steps', []):
            extra.update(row.get('skills') or [])
    for name in extra:
        knowledge = load_skill(name)
        snapshots[knowledge.name] = freeze_skill(knowledge)
    return ExecutionTable(skill.name, task, steps, snapshots, review)

def table_path(task, context):
    base = context.get('work_dir') or context.get('out_dir') or context.get('director_root') or context.get('run_dir')
    if not base and context.get('out_path'):
        base = Path(context['out_path']).parent
    if not base:
        raise ValueError('Workflow execution requires a persistent work_dir, out_dir, director_root or run_dir')
    identity = json.dumps([context.get('workflow_stage'), context.get('node_id'), task], ensure_ascii=True)
    key = hashlib.sha256(identity.encode()).hexdigest()[:24]
    return Path(base).resolve() / 'execution_tables' / (key + '.json')

def restore_table(document):
    if document.get('version') != 1:
        raise ValueError('Unsupported execution table version')
    return ExecutionTable(document['workflow'], document['task'], [Step(**row) for row in document['steps']], document['snapshots'], document.get('review'))

def _declared_steps(body, context):
    rows = declared_json(body, 'vol-workflow')
    return None if rows is None else validate_steps(rows, context)

def _parse_execution_steps(raw):
    from models.runtime import parse_json as llm_parse_json
    return validate_steps(llm_parse_json(raw).get('steps'), {})

def _execute_breakdown(task, skill_name, skill_body, *, llm, model=None, context=None):
    from models.runtime import parse_json as llm_parse_json
    from tools.registry import list_tools as tools_list_tools
    user = json.dumps({'task': task, 'workflow': skill_body, 'context': context or {}, 'tools': [t.catalog_line() for t in tools_list_tools()]}, default=str)
    rows = llm_parse_json(llm((_ROOT / 'skills/workflows/execution-planning.md').read_text(), user, model=model or '', max_tokens=8000)).get('steps')
    return validate_steps(rows, context or {})

def _plan(task, *, llm, model=None):
    from types import SimpleNamespace
    return SimpleNamespace(selection=select_workflow(task, llm=llm, model=model), skills=[])

def freeze_skill(skill):
    body = skill.body or ''
    if body.lstrip('\ufeff').startswith('---'):
        return body
    meta = getattr(skill, 'meta', None)
    return '---\nname: ' + skill.name + '\ndescription: ' + json.dumps(getattr(skill, 'description', '') or 'Frozen workflow knowledge') + '\nkind: ' + getattr(meta, 'kind', 'workflow') + '\n---\n' + body

def bind_knowledge(rows, body, context):
    if not isinstance(rows, list):
        raise ValueError('Workflow steps must be an array')
    rules = declared_json(body, 'vol-knowledge') or []
    if not isinstance(rules, list):
        raise ValueError('vol-knowledge must contain a list of binding rules')
    result = []
    for source in rows:
        if not isinstance(source, dict):
            raise ValueError('Workflow steps must be objects')
        row = dict(source)
        names = row.get('skills') or []
        if not isinstance(names, list) or any((not isinstance(name, str) for name in names)):
            raise ValueError('Step skills must be an array of names')
        names = list(names)
        from tools.registry import resolve
        effective_tool, _ = resolve(row.get('tool'), row.get('inputs_override'))
        for rule in rules:
            if effective_tool not in rule.get('tools', []):
                continue
            if not condition(rule.get('when'), context) or ('unless' in rule and condition(rule['unless'], context)):
                continue
            if any((name.startswith(prefix) for name in names for prefix in rule.get('unless_skill_prefixes', []))):
                continue
            fixed = rule.get('skills', [])
            if not isinstance(fixed, list) or any(not isinstance(name, str) for name in fixed):
                raise ValueError('Knowledge bindings must declare skill names as a list')
            selected = context.get(rule.get('from_context')) or []
            if isinstance(selected, str):
                selected = [selected]
            if not isinstance(selected, list) or any(not isinstance(name, str) for name in selected):
                raise ValueError('Selected knowledge must be a skill name or list of names')
            names.extend(name for name in [*fixed, *selected] if name not in names)
        row['skills'] = names
        result.append(row)
    return result
