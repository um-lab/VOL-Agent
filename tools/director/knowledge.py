"""Knowledge tool implementation."""
from __future__ import annotations
import hashlib as hashlib
import json as json
import re as re
from pathlib import Path as Path
from typing import Iterable as Iterable
from contextlib import contextmanager as contextmanager
from typing import Callable as Callable
from tools.registry import ToolContext as _host_ToolContext

def _extract_skill_markdown(text: str) -> str:
    import re as tool_ext_re
    s = (text or '').strip()
    if s.startswith('```'):
        s = tool_ext_re.sub('^```(?:markdown|md)?[ \\t]*\\n', '', s, count=1, flags=tool_ext_re.I)
        if s.rstrip().endswith('```'):
            s = s.rstrip()[:s.rstrip().rfind('```')].rstrip()
    s = s.lstrip('\ufeff').strip()
    if s.startswith('---'):
        return s
    idx = s.find('\n---')
    if idx != -1:
        return s[idx + 1:].lstrip()
    return s

def _parse_skill_front_matter(text: str) -> tuple[str, str]:
    text = (text or '').lstrip('\ufeff')
    if not text.startswith('---'):
        return ('', '')
    rest = text[3:]
    end = rest.find('\n---')
    if end == -1:
        return ('', '')
    block = rest[:end]
    name = ''
    description_parts: list[str] = []
    in_desc = False
    desc_folded = False
    for raw_line in block.splitlines():
        indent = len(raw_line) - len(raw_line.lstrip(' '))
        line = raw_line.strip()
        if in_desc:
            if indent == 0 and line and (not raw_line.startswith(' ')):
                in_desc = False
            else:
                description_parts.append(line if not desc_folded else line)
                continue
        if not line or line.startswith('#') or ':' not in line:
            continue
        key, _, val = line.partition(':')
        key, val = (key.strip(), val.strip())
        if key == 'name' and val and (val not in ('>', '|', '>-', '|-', '>+', '|+')):
            if val[0] == val[-1] and val[0] in ("'", '"') and (len(val) >= 2):
                val = val[1:-1]
            name = val
        elif key == 'description':
            if val in ('>', '|', '>-', '|-', '>+', '|+'):
                in_desc = True
                desc_folded = val.lstrip().startswith('>')
            elif val:
                if val[0] == val[-1] and val[0] in ("'", '"') and (len(val) >= 2):
                    val = val[1:-1]
                description_parts = [val]
    desc = ' '.join((p for p in description_parts if p)) if desc_folded else '\n'.join(description_parts)
    if not desc_folded:
        desc = desc.strip()
    else:
        desc = ' '.join(desc.split())
    return (name.strip(), desc.strip())

def _sanitize_skill_name(name: str) -> str:
    from tools.director.knowledge import _SAFE_SKILL_NAME as tool_ext__SAFE_SKILL_NAME
    import re as tool_ext_re
    raw = (name or '').strip()
    slug = tool_ext_re.sub('[^\\w-]+', '-', raw, flags=tool_ext_re.UNICODE).strip('-')
    if not tool_ext__SAFE_SKILL_NAME.match(slug):
        return ''
    return slug

def _upsert_registry(registry_path: tool_ext_Path, *, name: str, description: str, body_rel: str, resources: dict | None=None) -> None:
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from pathlib import Path as tool_ext_Path
    import json as tool_ext_json
    data: dict | list
    if registry_path.exists() and registry_path.stat().st_size > 0:
        data = tool_ext_json.loads(registry_path.read_text(encoding='utf-8'))
    else:
        data = {'version': 1, 'skills': []}
    if isinstance(data, list):
        skills = data
        root = None
    else:
        skills = list(data.get('skills') or [])
        root = data
    entry = {'name': name, 'description': description, 'body': body_rel}
    if resources is not None:
        entry['resources'] = resources
    replaced = False
    for i, e in enumerate(skills):
        if isinstance(e, dict) and e.get('name') == name:
            skills[i] = entry
            replaced = True
            break
    if not replaced:
        skills.append(entry)
    if root is None:
        payload = skills
    else:
        root['skills'] = skills
        payload = root
    _state_io_write_json_atomic(registry_path, payload)

def register_guide(document, *, styles_dir=None, registry_path=None, resources=None):
    """The sole guide writer, used by registration and evidence-package publication."""
    from tools.director.knowledge import publication_paths
    from vol.artifacts import write_text_atomic
    from tools.director.maintenance import _validate_document
    text = _extract_skill_markdown(document)
    name, description = _parse_skill_front_matter(text)
    slug = _sanitize_skill_name(name)
    if slug != name or not slug.startswith('style-'):
        raise ValueError('Director guide requires a canonical style name')
    _validate_document(text, name=slug)
    default_styles, default_registry = publication_paths()
    styles = Path(styles_dir or default_styles).resolve()
    registry = Path(registry_path or default_registry).resolve()
    project = registry.parent.parent
    dest = styles / (slug + '.md')
    if not dest.is_relative_to(project):
        raise ValueError('Director guide must belong to its registry project')
    if resources is not None:
        if not isinstance(resources, dict):
            raise ValueError('Skill resources must be a named path mapping')
        for value in resources.values():
            path = (project / value).resolve()
            if Path(value).is_absolute() or not path.is_relative_to(project) or (not path.is_file()):
                raise ValueError('Skill resources must exist within the registry project')
    styles.mkdir(parents=True, exist_ok=True)
    write_text_atomic(dest, text.rstrip() + '\n')
    _upsert_registry(registry, name=slug, description=description, body_rel=str(dest.relative_to(project)), resources=resources)
    return {'written': True, 'name': slug, 'path': str(dest)}

def _tool_style_author(inputs, ctx):
    return register_guide(inputs.get('user_input') or '', styles_dir=inputs.get('styles_dir'), registry_path=inputs.get('registry_path'), resources=inputs.get('resources'))

def _package_paths(value, transform):
    if isinstance(value, list):
        return [_package_paths(row, transform) for row in value]
    if isinstance(value, dict):
        return {key: transform(item) if key in {'path', 'source', 'original_path', 'source_publication_audit'} and isinstance(item, str) else _package_paths(item, transform) for key, item in value.items()}
    return value

def read_published_package(path):
    from tools.director.tool import validate_package as _local_validate_package
    path = Path(path).resolve()
    value = json.loads(path.read_text())

    def resolve(item):
        if not item.startswith('assets/'):
            return item
        source = Path(item)
        if source.is_absolute():
            raise ValueError('Published evidence must use portable relative paths')
        result = (path.parent / source).resolve()
        if not result.is_relative_to(path.parent):
            raise ValueError('Published evidence escapes its package')
        return str(result)
    value = _package_paths(value, resolve)
    for row in value['catalog'].values():
        if not Path(row['path']).is_relative_to(path.parent):
            raise ValueError('Published catalog escapes its evidence package')
    return _local_validate_package(value)

def publish_guide(document, package, ctx, *, styles_dir=None, registry_path=None):
    """Register the guide together with immutable, portable source evidence."""
    from tools.director.knowledge import publication_paths as _cap_publication_paths
    from tools.director.tool import validate_package as _local_validate_package
    from tools.director.maintenance import _validate_document as _maintenance_validate_document
    from tools.registry import execute_step as _host_execute_step
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    import shutil
    _local_validate_package(package)
    name = package['style_name']
    _maintenance_validate_document(document, name=name)
    if digest_text(document) != package['guide_sha256']:
        raise ValueError('Guide and visual knowledge package differ')
    styles = Path(styles_dir or _cap_publication_paths()[0]).resolve()
    registry = Path(registry_path or _cap_publication_paths()[1]).resolve()
    project = registry.parent.parent
    version = hashlib.sha256(json.dumps([document, package['sources']], sort_keys=True).encode()).hexdigest()[:20]
    folder = styles / name / version
    if not folder.is_relative_to(project):
        raise ValueError('Published guide resources must belong to their registry project')
    folder.mkdir(parents=True, exist_ok=True)

    def retain(item):
        from tools.director.tool import digest as _local_digest
        if not Path(item).is_absolute() or not Path(item).is_file():
            return item
        source = Path(item).resolve()
        fingerprint = _local_digest(source)
        target = folder / 'assets' / (fingerprint + source.suffix.lower())
        target.parent.mkdir(exist_ok=True)
        if target.exists() and _local_digest(target) != fingerprint:
            raise ValueError('Published source evidence changed')
        if not target.exists():
            shutil.copyfile(source, target)
        return str(target.relative_to(folder))
    portable = _package_paths(package, retain)
    portable['artifacts'] = {key: retain(value) for key, value in package.get('artifacts', {}).items() if Path(value).is_file()}
    manifest = folder / 'knowledge_package.json'
    _state_io_write_json_atomic(manifest, portable)
    lines = ['# Visual Evidence', '']
    for key, row in portable['catalog'].items():
        lines += ['## ' + key, '', '![' + key + '](' + row['path'] + ')', '', '**Information:** ' + row.get('information', row.get('transfer', '')), '', '**Usage Instruction:** ' + row.get('usage_instruction', row.get('use_when', '')), '']
        if row.get('narrative_role'):
            lines += ['**Narrative role:** ' + row['narrative_role'], '']
        for stage, instruction in row.get('stage_uses', {}).items():
            lines += ['- **' + stage + ':** ' + instruction]
        lines += ['', '**Limits:** ' + row['limits'], '']
    _state_io_write_text_atomic(folder / 'visual_evidence.md', '\n'.join(lines))
    resources = {'knowledge_package': str(manifest.relative_to(project)), 'visual_evidence': str((folder / 'visual_evidence.md').relative_to(project))}
    result = register_guide(document, styles_dir=styles, registry_path=registry, resources=resources)
    if not result.get('written'):
        raise RuntimeError('Director guide registration failed')
    return {**result, 'knowledge_package': str(manifest), 'visual_evidence': str(folder / 'visual_evidence.md')}

def digest_text(document):
    return hashlib.sha256(document.strip().encode()).hexdigest()

def publish(inputs, ctx):
    package = inputs.get('knowledge_package')
    if package is None:
        package = json.loads((Path(inputs['director_root']) / 'knowledge_package.json').read_text())
    return publish_guide(inputs['user_input'], package, ctx, styles_dir=inputs.get('styles_dir'), registry_path=inputs.get('registry_path'))

def load_resources(inputs, ctx):
    """Freeze selected registered evidence in the new run before its authors start."""
    from tools.director.tool import digest as _local_digest
    from tools.director.tool import load_packages as _local_load_packages
    from tools.director.tool import PACKAGE_VERSION as _local_PACKAGE_VERSION
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    root = Path(inputs['director_root'])
    selected = inputs.get('selected_styles') or []
    packages = {name: value for name, value in _local_load_packages(root).items() if name in selected}
    if not packages:
        return {'context_updates': {'style_reference_videos': inputs.get('style_reference_videos') or []}}
    target = root / 'director_learning/knowledge_packages.json'
    if not target.exists():
        _state_io_write_json_atomic(target, {'version': _local_PACKAGE_VERSION, 'styles': packages})
    videos = []
    for package in packages.values():
        for source in package['sources']:
            path = Path(source['source'])
            if _local_digest(path) != source['source_sha256']:
                raise ValueError('Registered director source changed')
            if str(path) not in videos:
                videos.append(str(path))
    return {'context_updates': {'style_reference_videos': list(dict.fromkeys([*(inputs.get('style_reference_videos') or []), *videos]))}}
import hashlib as _extensions_hashlib
import json as _extensions_json
import re as _extensions_re
from pathlib import Path as _extensions_Path
import time
from typing import Optional
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
_PROJECT_ROOT = _paths_PROJECT_ROOT
_DEFAULT_STYLES_DIR = _PROJECT_ROOT / 'skills' / 'styles'
_DEFAULT_REGISTRY = _PROJECT_ROOT / 'skills' / 'skill_registry.json'
_SAFE_SKILL_NAME = _extensions_re.compile('^style-[\\w-]{1,75}$', _extensions_re.UNICODE)

def publication_paths():
    from skills.loader import active_skill_project
    project = active_skill_project()
    if project:
        return (project / 'skills/styles', project / 'skills/skill_registry.json')
    return (_DEFAULT_STYLES_DIR, _DEFAULT_REGISTRY)
