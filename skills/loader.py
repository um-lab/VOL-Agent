"""Implementation contract."""
from __future__ import annotations
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator
from typing import Optional
_SKILLS_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _SKILLS_DIR.parent
_REGISTRY_PATH = _SKILLS_DIR / 'skill_registry.json'
_SKILL_SNAPSHOTS: ContextVar[Optional[dict[str, tuple['SkillMeta', str]]]] = ContextVar('vol_skill_snapshots', default=None)
_SAFE_SNAPSHOT_NAME = re.compile('[A-Za-z][\\w-]*', re.UNICODE)

@dataclass(frozen=True)
class SkillMeta:
    """Implementation contract."""
    name: str
    description: str = ''
    kind: str = 'knowledge'

    def catalog_line(self) -> str:
        """Implementation contract."""
        return f'- {self.name}: {self.description}'.strip()

@dataclass
class Skill:
    """Implementation contract."""
    meta: SkillMeta
    body: Optional[str] = None
    config: dict = None

    def __post_init__(self):
        if self.config is None:
            self.config = {}

    @property
    def name(self) -> str:
        return self.meta.name

    @property
    def description(self) -> str:
        return self.meta.description

    def config_get(self, path: str, default=None):
        """Implementation contract."""
        cur = self.config
        for part in path.split('.'):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

def _read_registry(registry_path: Optional[Path]=None) -> list[dict]:
    path = registry_path or (active_skill_project() / 'skills/skill_registry.json' if active_skill_project() else _REGISTRY_PATH)
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(data, dict):
        return list(data.get('skills', []))
    if isinstance(data, list):
        return data
    return []

def _read_body_file(rel_or_abs: str) -> str:
    """Implementation contract."""
    p = Path(rel_or_abs)
    if not p.is_absolute():
        p = (active_skill_project() or _PROJECT_ROOT) / rel_or_abs
    return p.read_text(encoding='utf-8').strip()

def _resource_text(relative: str) -> str:
    """Read an explicit resource from the active skill project."""
    project = (active_skill_project() or _PROJECT_ROOT).resolve()
    path = (project / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(project):
        raise ValueError('Skill resource must stay inside its project: ' + relative)
    return path.read_text(encoding='utf-8')

def _merge_document(base, override):
    result = dict(base)
    for key, value in override.items():
        result[key] = _merge_document(result[key], value) if isinstance(value, dict) and isinstance(result.get(key), dict) else value
    return result

def _materialize_body(body: str, entry: dict) -> str:
    """Resolve explicit workflow composition before freezing the complete document.

    Snapshot loads bypass this function: old runs never read current templates,
    profiles or stage contracts during resume.
    """

    # Shared workflow documents describe each registered variant in prose.
    # Present only the selected variant to the planner.
    match = re.search(r'(?ms)^## Flow variants\n\n(.*?)(?=^## |\Z)', body)
    if match:
        variants = dict(re.findall(r'(?ms)^### ([^\n]+)\n\n(.*?)(?=^### |\Z)', match.group(1)))
        selected = entry.get('workflow_variant', 'default')
        if selected not in variants:
            raise ValueError('Missing workflow variant: ' + selected)
        body = body[:match.start()] + '## Flow requirements\n\n' + variants[selected].strip() + '\n\n' + body[match.end():]

    def replace_block(name, transform):
        nonlocal body
        pattern = '```' + re.escape(name) + '\\n(.*?)\\n```'
        matches = list(re.finditer(pattern, body, re.S))
        if len(matches) > 1:
            raise ValueError('Repeated skill declaration: ' + name)
        if matches:
            match = matches[0]
            body = body[:match.start()] + transform(json.loads(match[1])) + body[match.end():]

    def declaration(name, value):
        return '```' + name + '\n' + json.dumps(value, indent=2) + '\n```'

    def stage_resources(row):
        row = dict(row)
        resources = row.pop('input_resources', {})
        inputs = dict(row.get('inputs_override') or {})
        for key, resource in resources.items():
            if key in inputs or key in row.get('inputs_from_context', {}):
                raise ValueError('Stage resource conflicts with an existing input: ' + key)
            inputs[key] = _resource_text(resource)
        if resources:
            row['inputs_override'] = inputs
        return row

    def workflow_template(document):
        variant_name = entry.get('workflow_variant', 'default')
        variant = document['variants'][variant_name]
        definitions = document['steps']
        order = variant['order']
        if len(order) != len(set(order)):
            raise ValueError('Workflow template repeats a step ID')
        overrides = variant.get('overrides', {})
        if set(overrides) - set(order):
            raise ValueError('Workflow overrides must name selected steps')
        rows = [_merge_document(definitions[key], overrides.get(key, {})) for key in order]
        result = '<!-- workflow variant: ' + variant_name + ' -->\n' + declaration('vol-workflow', rows)
        if variant.get('review'):
            result += '\n\n' + declaration('vol-review', variant['review'])
        return result

    def knowledge(value):
        if isinstance(value, dict):
            if set(value) != {'resource'}:
                raise ValueError('Knowledge reference needs one explicit resource')
            value = json.loads(_resource_text(value['resource']))
        if not isinstance(value, list):
            raise ValueError('Knowledge bindings must resolve to an array')
        return declaration('vol-knowledge', value)
    replace_block('vol-workflow-template', workflow_template)
    replace_block('vol-workflow', lambda rows: declaration('vol-workflow', [stage_resources(row) for row in rows]))
    replace_block('vol-review', lambda value: declaration('vol-review', {**value, 'repair_steps': [stage_resources(row) for row in value.get('repair_steps', [])]}))
    replace_block('vol-knowledge', knowledge)
    contracts = (active_skill_project() or _PROJECT_ROOT) / 'skills/workflows/review-contracts.json'
    if contracts.is_file() and '```vol-review\n' not in body:
        review = json.loads(contracts.read_text(encoding='utf-8')).get(entry.get('name'))
        if review:
            body += '\n\n' + declaration('vol-review', {**review, 'repair_steps': [stage_resources(row) for row in review.get('repair_steps', [])]})
    return body

def _coerce_scalar(v: str):
    """Implementation contract."""
    s = v.strip()
    if not s:
        return ''
    low = s.lower()
    if low in ('true', 'yes', 'on'):
        return True
    if low in ('false', 'no', 'off'):
        return False
    if low in ('null', 'none', '~'):
        return None
    if s[0] == s[-1] and s[0] in ("'", '"') and (len(s) >= 2):
        return s[1:-1]
    if s.startswith('[') and s.endswith(']'):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_coerce_scalar(p) for p in inner.split(',') if p.strip()]
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s

def _parse_front_matter_config(body_text: str) -> dict:
    """Implementation contract."""
    text = body_text.lstrip('\ufeff')
    if not text.startswith('---'):
        return {}
    rest = text[3:]
    end = rest.find('\n---')
    if end == -1:
        return {}
    block = rest[:end]
    config: dict = {}
    cur_parent: Optional[str] = None
    skip_scalar_block_indent: Optional[int] = None
    try:
        for raw_line in block.splitlines():
            if not raw_line.strip() or raw_line.lstrip().startswith('#'):
                continue
            indent = len(raw_line) - len(raw_line.lstrip(' '))
            line = raw_line.strip()
            if skip_scalar_block_indent is not None:
                if indent > skip_scalar_block_indent:
                    continue
                skip_scalar_block_indent = None
            if ':' not in line:
                if line.startswith('- ') and cur_parent is not None:
                    item = _coerce_scalar(line[2:].strip())
                    existing = config.get(cur_parent)
                    if isinstance(existing, dict) and (not existing):
                        config[cur_parent] = [item]
                    elif isinstance(existing, list):
                        existing.append(item)
                continue
            key, _, val = line.partition(':')
            key = key.strip()
            val = val.strip()
            if indent == 0:
                cur_parent = None
                if key in ('name', 'description'):
                    if val in ('>', '|', '>-', '|-', '>+', '|+'):
                        skip_scalar_block_indent = indent
                    continue
                if val in ('>', '|', '>-', '|-', '>+', '|+'):
                    skip_scalar_block_indent = indent
                    continue
                if val == '':
                    config[key] = {}
                    cur_parent = key
                else:
                    config[key] = _coerce_scalar(val)
            elif cur_parent is not None and isinstance(config.get(cur_parent), dict):
                if val in ('>', '|'):
                    continue
                config[cur_parent][key] = _coerce_scalar(val)
    except Exception:
        return {}
    return config

def _meta_from_entry(entry: dict) -> SkillMeta:
    return SkillMeta(name=entry['name'], description=entry.get('description', ''), kind=entry.get('kind', 'knowledge'))

def _snapshot_meta(name: str, markdown: str) -> SkillMeta:
    """Validate snapshot identity and read the same simple metadata as skill files.

    Snapshots are complete Markdown documents with top-level name/description
    front matter. This stays independent of VOL tools and the live registry.
    """
    if not isinstance(name, str) or not _SAFE_SNAPSHOT_NAME.fullmatch(name):
        raise ValueError(f'invalid skill snapshot name: {name!r}')
    if not isinstance(markdown, str):
        raise ValueError(f'skill snapshot {name!r} must contain Markdown text')
    lines = markdown.lstrip('\ufeff').splitlines()
    if not lines or lines[0].strip() != '---':
        raise ValueError(f'skill snapshot {name!r} requires YAML front matter')
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == '---'), None)
    if end is None:
        raise ValueError(f'skill snapshot {name!r} has unclosed YAML front matter')
    metadata: dict[str, str] = {}
    block = lines[1:end]
    for i, raw in enumerate(block):
        if raw[:1].isspace() or not raw.strip() or raw.startswith('#'):
            continue
        key, sep, value = raw.partition(':')
        key, value = (key.strip(), value.strip())
        if not sep or key not in ('name', 'description', 'kind'):
            continue
        if key in metadata:
            raise ValueError(f'skill snapshot {name!r} repeats {key!r}')
        if value in ('>', '|', '>-', '|-', '>+', '|+') or not value:
            parts = []
            for continuation in block[i + 1:]:
                if continuation.strip() and (not continuation[:1].isspace()):
                    break
                parts.append(continuation.strip())
            value = ' '.join((part for part in parts if part)) if value.startswith('>') else '\n'.join(parts).strip()
        elif len(value) >= 2 and value[0] == value[-1] and (value[0] in ("'", '"')):
            value = value[1:-1]
        metadata[key] = value
    if metadata.get('name') != name:
        raise ValueError(f'skill snapshot {name!r} front-matter name must match its key')
    description = metadata.get('description', '').strip()
    if not description:
        raise ValueError(f'skill snapshot {name!r} requires a nonempty description')
    return SkillMeta(name=name, description=description, kind=metadata.get('kind', 'knowledge'))

@contextmanager
def use_skill_snapshots(styles: dict[str, str]) -> Iterator[None]:
    """Pin complete skill documents for this execution context.

    Nested scopes add/replace their own names and restore the enclosing snapshot
    on exit, including exceptions. All documents are validated before activation;
    live registry/file updates cannot change a pinned run's skill knowledge.
    """
    snapshots = {name: (_snapshot_meta(name, body), body) for name, body in styles.items()}
    merged = dict(_SKILL_SNAPSHOTS.get() or {})
    merged.update(snapshots)
    token = _SKILL_SNAPSHOTS.set(merged)
    try:
        yield
    finally:
        _SKILL_SNAPSHOTS.reset(token)

def list_skills(registry_path: Optional[Path]=None) -> list[SkillMeta]:
    """Implementation contract."""
    metas = [_meta_from_entry(e) for e in _read_registry(registry_path) if e.get('name')]
    snapshots = _SKILL_SNAPSHOTS.get() or {}
    if not snapshots:
        return metas
    names = {meta.name for meta in metas}
    return [snapshots[meta.name][0] if meta.name in snapshots else meta for meta in metas] + [meta for name, (meta, _) in snapshots.items() if name not in names]

def load_skill(name: str, registry_path: Optional[Path]=None) -> Skill:
    """Implementation contract."""
    snapshot = (_SKILL_SNAPSHOTS.get() or {}).get(name)
    if snapshot is not None:
        meta, body = snapshot
        return Skill(meta=meta, body=body, config=_parse_front_matter_config(body))
    for entry in _read_registry(registry_path):
        if entry.get('name') != name and name not in entry.get('aliases', []):
            continue
        meta = _meta_from_entry(entry)
        body = _read_body_file(entry['body']) if entry.get('body') else None
        if body:
            body = _materialize_body(body, entry)
        config = _parse_front_matter_config(body) if body else {}
        return Skill(meta=meta, body=body, config=config)
    raise KeyError(f'skill not found in registry: {name!r}')
__all__ = ['SkillMeta', 'Skill', 'list_skills', 'load_skill', 'use_skill_snapshots']

def skill_resource_path(name: str, resource: str) -> Path | None:
    """Resolve an optional registered resource within the registry project."""
    project = active_skill_project() or _PROJECT_ROOT
    data = json.loads((project / 'skills/skill_registry.json').read_text(encoding='utf-8'))
    row = next((item for item in data.get('skills', []) if item['name'] == name), None)
    value = (row or {}).get('resources', {}).get(resource)
    if not value:
        return None
    path = (project / value).resolve()
    if Path(value).is_absolute() or not path.is_relative_to(project.resolve()) or (not path.is_file()):
        raise ValueError('Registered skill resource is missing or outside its project: ' + name)
    return path
_ACTIVE_PROJECT = ContextVar('vol_active_skill_project', default=None)

def active_skill_project():
    return _ACTIVE_PROJECT.get()

@contextmanager
def use_skill_project(project):
    """Isolate a task's registry, published guides and evidence resources."""
    project = Path(project).resolve()
    if not (project / 'skills/skill_registry.json').is_file():
        raise ValueError('The isolated project needs a skill registry')
    token = _ACTIVE_PROJECT.set(project)
    try:
        yield
    finally:
        _ACTIVE_PROJECT.reset(token)
