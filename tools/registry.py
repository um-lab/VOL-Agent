from __future__ import annotations
import json
import os
import threading
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Callable
from typing import Optional
from vol.paths import TOOLS_ROOT as _paths_TOOLS_ROOT
_TOOL_REGISTRY_PATH = _paths_TOOLS_ROOT / 'registry.json'
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
_PROJECT_ROOT = _paths_PROJECT_ROOT
_TOOL_PROMPT_DIR = _paths_PROJECT_ROOT / 'skills/prompts' / 'tools'
from models.runtime import LLMFn as _llm_LLMFn
from models.runtime import VLMFn as _llm_VLMFn
from models.runtime import default_llm as _llm_default_llm
from models.runtime import default_vlm as _llm_default_vlm

def _prompt_model_default():
    from models.routing import configuration
    bindings = configuration()['bindings']
    return (bindings.get('prompt') or bindings.get('text') or {}).get('model')

@dataclass
class ToolContext:
    llm: _llm_LLMFn = field(default=_llm_default_llm)
    vlm: _llm_VLMFn = field(default=_llm_default_vlm)
    _gen_image: Optional[Callable[..., str]] = None
    _gen_video: Optional[Callable[..., str]] = None
    _extract_first_frame: Optional[Callable[..., object]] = None
    _extract_last_frame: Optional[Callable[..., object]] = None
    _download: Optional[Callable[..., object]] = None
    _resize_image_to: Optional[Callable[..., object]] = None
    _ffmpeg_concat: Optional[Callable[..., object]] = None
    _is_content_blocked: Optional[Callable[[BaseException], bool]] = None
    stop_after_first_frame_prompt: bool = False
    stop_after_first_frame: bool = False
    stop_after_whitebox: bool = False
    stop_after_whitebox_draft: bool = False
    prompt_rewrite_model: str | None = field(default_factory=_prompt_model_default)
    workflow_skills: dict[str, str] = field(default_factory=dict)

    def _va(self):
        import video_api as va
        return va

    def gen_image_fn(self) -> Callable[..., str]:
        return self._gen_image if self._gen_image is not None else self._va().gen_image

    def gen_video_fn(self) -> Callable[..., str]:
        return self._gen_video if self._gen_video is not None else self._va().gen_video

    def extract_last_frame_fn(self) -> Callable[..., object]:
        return self._extract_last_frame if self._extract_last_frame is not None else self._va().extract_last_frame

    def extract_first_frame_fn(self) -> Callable[..., object]:
        return self._extract_first_frame if self._extract_first_frame is not None else self._va().extract_first_frame

    def download_fn(self) -> Callable[..., object]:
        return self._download if self._download is not None else self._va().download

    def resize_image_to_fn(self) -> Callable[..., object]:
        return self._resize_image_to if self._resize_image_to is not None else self._va().resize_image_to

    def ffmpeg_concat_fn(self) -> Callable[..., object]:
        return self._ffmpeg_concat if self._ffmpeg_concat is not None else self._va().ffmpeg_concat

    def is_content_blocked_fn(self) -> Callable[[BaseException], bool]:
        if self._is_content_blocked is not None:
            return self._is_content_blocked
        from models.types import _is_content_blocked_error
        return _is_content_blocked_error

    @classmethod
    def default(cls) -> 'tools_ToolContext':
        return cls()
_DEFAULT_CTX = ToolContext.default()

@dataclass
class GroundResult:
    prompt: str
    reference_image: Optional[Path] = None
    appearance: str = ''
    grounded: bool = False

@dataclass
class VideoDelivery:
    video: Path
    last_frame: Optional[Path] = None

@dataclass
class VolProgramResult:
    film: object
    program_text: str = ''
    program_path: Optional[Path] = None

def _ready(p: Optional[Path]) -> bool:
    try:
        q = Path(p)
    except TypeError:
        return False
    return bool(p) and q.is_file() and (q.stat().st_size > 0)

def _existing_path(p, ctx: Optional['tools_ToolContext']=None) -> Optional[Path]:
    if not p:
        return None
    try:
        q = Path(p)
    except TypeError:
        return None
    if _ready(q):
        return q
    if q.is_absolute():
        return None
    fs = getattr(ctx, 'film_state', None) if ctx is not None else None
    run_dir = getattr(fs, 'run_dir', None) if fs is not None else None
    if not run_dir:
        return None
    alt = Path(run_dir) / q
    return alt if _ready(alt) else None

@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str = ''
    inputs: str = ''
    outputs: str = ''
    system_prompt: str = ''
    model_slot: tuple[str, ...] = ()
    default_model: str = ''
    material_key: str = 'user_input'
    requires_context: tuple[str, ...] = ()

    def catalog_line(self) -> str:
        return f'- {self.name}: {self.description} | in: {self.inputs} | out: {self.outputs}'.strip()

def _read_tool_registry(registry_path: Optional[Path]=None) -> list[dict]:
    path = registry_path or _TOOL_REGISTRY_PATH
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(data, dict):
        return list(data.get('tools', []))
    if isinstance(data, list):
        return data
    return []

def _resolve_system_prompt(sp) -> str:
    if sp is None:
        return ''
    if isinstance(sp, str):
        return sp
    if isinstance(sp, dict):
        if sp.get('inline') is not None:
            return str(sp['inline'])
        if sp.get('file'):
            p = Path(sp['file'])
            if not p.is_absolute():
                p = _PROJECT_ROOT / sp['file']
            try:
                return p.read_text(encoding='utf-8').strip()
            except OSError:
                return ''
    return ''

def _spec_from_entry(entry: dict) -> ToolSpec:
    slot = entry.get('model_slot') or []
    if isinstance(slot, str):
        slot = [slot]
    return ToolSpec(name=entry['name'], description=entry.get('description', ''), inputs=entry.get('inputs', ''), outputs=entry.get('outputs', ''), system_prompt=_resolve_system_prompt(entry.get('system_prompt')), model_slot=tuple((str(s) for s in slot if s)), default_model=str(entry.get('default_model') or ''), material_key=str(entry.get('material_key') or 'user_input'), requires_context=tuple(entry.get('requires_context') or ()))

def list_tools(registry_path: Optional[Path]=None) -> list[ToolSpec]:
    from tools import ensure_tools
    ensure_tools()
    return [_spec_from_entry(e) for e in _read_tool_registry(registry_path) if e.get('name') and e.get('visibility') != 'experimental']

def load_tool(name: str, registry_path: Optional[Path]=None) -> ToolSpec:
    from tools import ensure_tools
    ensure_tools()
    from tools.registry import profiles
    profile = profiles().get(name) if registry_path is None else None
    if profile is not None:
        return _spec_from_entry(profile)
    for e in _read_tool_registry(registry_path):
        if e.get('name') == name:
            return _spec_from_entry(e)
    raise KeyError(f'tool not found in registry: {name!r}')

def _tool_system_prompt(tool_name: str) -> str:
    try:
        return load_tool(tool_name).system_prompt
    except KeyError:
        return ''

def _compose_system(base_written: str, skill_text: Optional[str]) -> str:
    """Keep technical contracts; selected directors override generic aesthetic defaults."""
    base = (base_written or '').strip()
    extra = (skill_text or '').strip()
    result = f'{base}\n\n[Skill guidance — how to do this well]\n{extra}' if base and extra else base or extra
    import re
    if not re.search(r'''(?m)^name:\s*['"]?style-(?!craft)''', extra):
        return result
    from tools.director.binding import director_authority
    authority = director_authority(extra)
    return f'{authority}\n\n{result}' if authority else result

def _require_text(inputs: dict, key: str, tool_name: str) -> str:
    val = inputs.get(key, '')
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"{tool_name}{': 需要非空 '}{key!r}(str)")
    return val
Tool = Callable[[dict, 'tools_ToolContext'], object]
_TOOLS: dict[str, Tool] = {}

def register_tool(name: str) -> Callable[[Tool], Tool]:

    def deco(fn: Tool) -> Tool:
        _TOOLS[name] = fn
        return fn
    return deco

def list_registered_tools() -> list[str]:
    from tools import ensure_tools
    ensure_tools()
    return sorted((e['name'] for e in _read_tool_registry()))
_DISPATCH_LOCK = threading.Lock()
_DISPATCH_SEQ = 0
_SAFE_INPUT_KEYS = ('model', 'out_path', 'duration', 'ratio', 'resolution', 'ground_kind', 'max_tokens')

def _dispatch_log_path() -> Optional[Path]:
    raw = os.environ.get('VOL_LLM_LOG_DIR', '').strip()
    if not raw:
        return None
    d = Path(raw) / 'tool_dispatch'
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return d / 'dispatch.jsonl'

def _record_dispatch(tool_name: str, inputs: dict) -> None:
    path = _dispatch_log_path()
    if path is None:
        return
    global _DISPATCH_SEQ
    import datetime as _dt
    rec = {'seq': None, 'ts': _dt.datetime.now().isoformat(timespec='seconds'), 'tool': tool_name, 'input_keys': sorted(inputs.keys()), 'input_values': {k: str(inputs[k]) if inputs.get(k) is not None else None for k in _SAFE_INPUT_KEYS if k in inputs}, 'has_references': bool(inputs.get('references')), 'has_reference_image': bool(inputs.get('reference_image')), 'has_skill_text': bool(inputs.get('skill_text'))}
    try:
        from models.runtime import _current_call_ctx
        sem = _current_call_ctx()
        for k in ('role', 'flow', 'skills', 'call_site', 'node_id'):
            if sem.get(k) is not None:
                rec[k] = sem[k]
    except Exception:
        pass
    try:
        with _DISPATCH_LOCK:
            _DISPATCH_SEQ += 1
            rec['seq'] = _DISPATCH_SEQ
            with path.open('a', encoding='utf-8') as f:
                f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except OSError:
        pass

def execute_step(tool_name: str, inputs: Optional[dict]=None, *, ctx: Optional[ToolContext]=None):
    ctx = ctx or ToolContext.default()
    from tools import ensure_tools
    ensure_tools()
    from tools.registry import resolve
    from tools.registry import implementation
    tool_name, inputs = resolve(tool_name, inputs)
    from tools.blender.continuity import mount as mount_rhythm
    from tools.blender.continuity import guard as guard_sequence
    inputs = mount_rhythm(tool_name, inputs, ctx)
    guard_sequence(tool_name, inputs, ctx)
    from tools.blender.resume import apply_pending_review_recovery
    inputs = apply_pending_review_recovery(tool_name, inputs)
    if tool_name in {'experience-retrieve', 'experience-record'}:
        import os
        if os.environ.get('VOL_EXPERIENCE_DISABLED', '1') != '0':
            return '' if tool_name == 'experience-retrieve' else {'recorded': False, 'disabled': True}
    _record_dispatch(tool_name, inputs)
    tool = _TOOLS.get(tool_name) or implementation(tool_name)
    if tool is None:
        raise ValueError(f'unknown tool: {tool_name!r} (registered: {list_registered_tools()})')
    if inputs.get('blender_mcp_host') is not None or inputs.get('blender_mcp_port') is not None:
        from tools.blender_remote import endpoint_context
        with endpoint_context(host=inputs.get('blender_mcp_host'), port=inputs.get('blender_mcp_port')):
            result = tool(inputs, ctx)
        return result
    result = tool(inputs, ctx)
    return result

def _tool_world_state_record(inputs: dict, ctx: 'tools_ToolContext'):
    from tools.memory.tool import MemoryBank
    from tools.memory.tool import write_world_state
    from tools.registry import _ready as _ready_local
    shot_id = inputs.get('shot_id')
    if not shot_id or not isinstance(shot_id, str):
        raise ValueError("world-state-record: 需要 inputs['shot_id']（str）")
    film = inputs.get('film')
    if film is None:
        raise ValueError("world-state-record: 需要 inputs['film']（Film 对象）")
    film_state = getattr(ctx, 'film_state', None)
    if film_state is None:
        raise RuntimeError('world-state-record: ctx.film_state 未挂载，无法定位 run_dir')
    memory_bank_path = Path(film_state.run_dir) / 'memory_bank.json'
    shot = scene = None
    for sc in film.scenes:
        for sh in sc.shots:
            if sh.id == shot_id:
                shot, scene = (sh, sc)
                break
        if shot is not None:
            break
    if shot is None or scene is None:
        raise ValueError(f"world-state-record: shot_id={shot_id!r}{' 在 film 里找不到'}")
    _loc_refs = [Path(p) for p in inputs.get('location_references') or []]
    loc_ref = next((p for p in _loc_refs if p and _ready(Path(p))), None)
    try:
        bank = MemoryBank(memory_bank_path)
        final_video = Path(shot.video) if shot.video else None
        final_last = Path(shot.last_frame) if shot.last_frame else None
        entry = write_world_state(bank, shot=shot, scene=scene, video_path=final_video, end_frame_path=final_last, vlm=ctx.vlm, model=inputs.get('model') or inputs.get('vlm_model'), location_map_note=shot.video_prompt or '', location_ref=loc_ref, extract_frames=ctx._va().extract_frames, skill_text=str(inputs.get('skill_text') or '') or None)
        return {'shot_id': shot_id, 'recorded': entry is not None}
    except Exception as e:
        print(f"[vol][tool.world-state-record] {shot_id}{' 写 world_state 失败（不阻断）：'}{type(e).__name__}: {str(e)[:140]}")
        return {'shot_id': shot_id, 'recorded': False}

def invoke_workflow_tool(tool, skills, material, context, tool_ctx, overrides=None):
    from tools.common import _call_tool as _human_stage_acceptance_call_tool
    return _human_stage_acceptance_call_tool(tool, skills, material, context, tool_ctx, inputs_override=overrides)
from dataclasses import dataclass as _human_stage_acceptance_dataclass

@_human_stage_acceptance_dataclass
class DeferredResult:
    """A successful user-requested boundary whose operation can continue later."""
    value: object
from dataclasses import field as _human_stage_acceptance_field

@_human_stage_acceptance_dataclass
class SavedExecution:
    """A verified native checkpoint's remaining authored table and material."""
    steps: list[dict]
    material: object
    references: list = _human_stage_acceptance_field(default_factory=list)
    provenance: str = ''
    context_updates: dict = _human_stage_acceptance_field(default_factory=dict)



from functools import lru_cache
from importlib import import_module
import json
from vol.paths import PROJECT_ROOT
from vol.paths import TOOLS_ROOT

@lru_cache(maxsize=1)
def routes():
    return json.loads((TOOLS_ROOT / 'operations.json').read_text())

def profiles():
    from skills.loader import active_skill_project
    root = active_skill_project() or PROJECT_ROOT
    if not (root / 'skills/tasks').is_dir():
        root = PROJECT_ROOT
    return {name: row for path in sorted((root / 'skills/tasks').glob('*.json')) for name, row in json.loads(path.read_text()).items()}

def resolve(name, inputs=None):
    values = dict(inputs or {})
    entries = profiles()
    if name in entries:
        bound = {key: values[source] for key, source in entries[name].get('input_bindings', {}).items() if source in values}
        return (name, {**entries[name].get('defaults', {}), **bound, **values})
    operations = routes().get(name)
    if operations is None:
        raise ValueError('Unknown capability: ' + name)
    operation = values.pop('operation', None)
    if operation is None and len(operations) == 1:
        operation = next(iter(operations))
    if operation not in operations:
        raise ValueError('Capability ' + name + ' requires an explicit operation: ' + ', '.join(operations))
    return (operations[operation]['profile'], values)

def implementation(name):
    profile = profiles()[name]
    route = routes()[profile['tool']][profile['operation']]
    module, symbol = route['implementation'].split(':', 1)
    return getattr(import_module(module), symbol)
