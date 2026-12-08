from __future__ import annotations

"""Internal model services. Tool exposure and task policy live outside this module."""
import re as re
from pathlib import Path as Path
from typing import Optional as Optional
from typing import Union as Union

def normalize_entity_states(states) -> dict[str, str]:
    if not states:
        return {}
    if isinstance(states, dict):
        pairs = list(states.items())
    elif isinstance(states, (list, tuple)):
        pairs = [(item, '') for item in states]
    else:
        raise TypeError(f"{'film.entity(states=...) 应为 dict 或 list，实际是 '}{type(states).__name__}")
    out: dict[str, str] = {}
    for raw_key, raw_desc in pairs:
        if isinstance(raw_key, (dict, list, tuple)):
            raise TypeError(f"{'film.entity(states=...) 标签应为 str，实际是 '}{type(raw_key).__name__}")
        key = re.sub('[\\s\\-]+', '_', str(raw_key).strip()).strip('_').lower()
        if not key:
            continue
        if raw_desc is None:
            desc = ''
        elif isinstance(raw_desc, str):
            desc = raw_desc.strip()
        else:
            raise TypeError(f"film.entity(states=...)[{raw_key!r}{'] 描述应为 str，实际是 '}{type(raw_desc).__name__}")
        out[key] = desc
    return out

from dataclasses import dataclass, field
import copy

@dataclass
class Beat:
    id: str
    action: str
    intention: str = ''
    emotion: str = ''
    audience_information: str = ''
    performance: str = ''
    state_in: dict = field(default_factory=dict)
    state_out: dict = field(default_factory=dict)
    continuity: list = field(default_factory=list)
    dialogue: list = field(default_factory=list)

    def to_dict(self):
        def serialize(value):
            if isinstance(value, Entity):
                return value.id
            if isinstance(value, dict):
                return {key: serialize(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [serialize(item) for item in value]
            return copy.deepcopy(value)
        result = serialize(vars(self))
        for key in ('intention', 'emotion', 'performance'):
            if not result[key]:
                result.pop(key)
        return result


@dataclass
class Take:
    id: str
    beats: list = field(default_factory=list)
    design: dict | None = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def beat(self, id: str, *, action: str, intention: str='', emotion: str='', audience_information: str, performance: str='', state_in=None, state_out=None, continuity=None, dialogue=None):
        node = Beat(id, action, intention, emotion, audience_information, performance, dict(state_in or {}), dict(state_out or {}), list(continuity or []), list(dialogue or []))
        self.beats.append(node)
        return node

    def to_dict(self):
        return {'id': self.id, 'beats': [b.to_dict() for b in self.beats]}


class Follow:

    def __init__(self, target, ref: Optional[list]=None):
        self.target = target
        self.ref = list(ref) if ref else []

    def __repr__(self) -> str:
        tid = getattr(self.target, 'id', self.target)
        if self.ref:
            return f'follow({tid!r}, ref={self.ref!r})'
        return f'follow({tid!r})'

class Cut:

    def __init__(self, ref: Optional[list]=None):
        self.ref = list(ref) if ref else []

    def __repr__(self) -> str:
        return f'cut(ref={self.ref!r})' if self.ref else 'cut()'

def follow(target, ref: Optional[list]=None) -> Follow:
    return Follow(target, ref)

def cut(ref: Optional[list]=None) -> Cut:
    return Cut(ref)

class Entity:
    role: str = 'entity'

    def __init__(self, id: str, description: str, anchor_image: Optional[str]=None, voice: Optional[str]=None, states=None):
        self.id = id
        self.description = description
        self.authored_description = description
        self.anchor_image = anchor_image
        self.grounded = False
        self.voice: Optional[str] = voice
        self.states: dict[str, str] = normalize_entity_states(states)
        self.memory_image: Optional[str] = None
        self.state_references: dict[str, str] = {}
        self.state_reference_desc: dict[str, str] = {k: v for k, v in self.states.items() if v}

    def __repr__(self) -> str:
        return f'Entity({self.id!r})'

class Shot:
    """One model request: nested Takes/Beats, or legacy merged beat prose."""

    def __init__(self, id: str, beat: Optional[str]=None, duration: Optional[int]=None, entities: Optional[list]=None, inputs: Optional[list]=None, cinematography: Optional[dict]=None, take_id: Optional[str]=None, generation_lead_in_s: float=0, emotion: Optional[str]=None):
        self.id = id
        self.beat = beat or ''
        self.emotion = emotion
        self.story_beats: list = []
        self.authored_takes: list = []
        self.takes = self.authored_takes
        self.nested = beat is None
        self.final_prompt = None
        self.duration = duration
        self.entities = list(entities) if entities is not None else None
        self.inputs = list(inputs) if inputs else None
        self.cinematography = dict(cinematography) if cinematography else None
        self.take_id = take_id
        self.generation_lead_in_s = generation_lead_in_s
        self.resolved_inputs: Optional[list] = None
        self.resolved_duration: Optional[int] = None
        self.resolved_entities: Optional[list] = None
        self.resolved_video_model: Optional[str] = None
        self.scene_id: Optional[str] = None
        self.first_frame_prompt: Optional[str] = None
        self.video_prompt: Optional[str] = None
        self.dialogue: Optional[list] = None
        self.shot_breakdown: Optional[list] = None
        self.camera: Optional[str] = None
        self.notes: Optional[str] = None
        self.staging: Optional[str] = None
        self.entity_state: Optional[dict] = None
        self.end_frame_mode: Optional[str] = None
        self.end_frame_prompt: Optional[str] = None
        self.first_frame: Optional[str] = None
        self.last_frame: Optional[str] = None
        self.video: Optional[str] = None

    def __enter__(self):
        if not self.nested:
            self.id, self.beat = (self.beat, '')
            self.nested = True
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def take(self, id: str):
        if not self.nested or self.story_beats:
            raise ValueError('take() requires a structured shot with take-based beats')
        take = Take(id=id)
        self.authored_takes.append(take)
        return take

    def add_beat(self, id: str, **fields):
        """Declare a story beat without choosing its camera coverage."""
        if not self.nested or self.authored_takes:
            raise ValueError('add_beat() requires a structured shot with shot-level beats')
        for key, expected in (('state_in', dict), ('state_out', dict), ('continuity', list), ('dialogue', list)):
            if key in fields and (not isinstance(fields[key], expected)):
                raise ValueError(f'add_beat {id!r}: {key} must be a {expected.__name__}')
        beat = Beat(id=id, **fields)
        self.story_beats.append(beat)
        return beat

    @property
    def source_beats(self):
        return self.story_beats or [beat for take in self.authored_takes for beat in take.beats]

    def __repr__(self) -> str:
        return f'Shot({self.id!r})'

class Scene:
    role: str = 'location'

    def __init__(self, id: str, setting: str, entities: Optional[list]=None, depends_on: Optional[list]=None, anchor_image: Optional[str]=None):
        self.id = id
        self.setting = setting
        self.authored_setting = setting
        self.entities = list(entities) if entities else []
        self.depends_on: list[str] = []
        self.follow_from: Optional[str] = None
        for dep in depends_on or []:
            if isinstance(dep, Follow):
                tgt = dep.target if isinstance(dep.target, str) else getattr(dep.target, 'id', None)
                if tgt and self.follow_from is None:
                    self.follow_from = tgt
            elif isinstance(dep, str):
                self.depends_on.append(dep)
        self.anchor_image = anchor_image
        self.grounded = False
        self.shots: list[Shot] = []

    def shot(self, beat: Optional[str]=None, *, id: Optional[str]=None, duration: Optional[int]=None, entities: Optional[list]=None, inputs: Optional[list]=None, cinematography: Optional[dict]=None, take_id: Optional[str]=None, generation_lead_in_s: float=0, emotion: Optional[str]=None) -> Shot:
        idx = len(self.shots) + 1
        shot_id = id or f'{self.id}_{idx}'
        s = Shot(shot_id, beat, duration=duration, entities=entities, inputs=inputs, cinematography=cinematography, take_id=take_id, generation_lead_in_s=generation_lead_in_s, emotion=emotion)
        s.scene_id = self.id
        self.shots.append(s)
        return s

    def __enter__(self) -> 'Scene':
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def __repr__(self) -> str:
        return f'Scene({self.id!r}, shots={len(self.shots)})'

class Film:
    DEFAULT_IMAGE_MODEL = 'gpt-image-2'
    DEFAULT_VIDEO_MODEL = 'minimax-h3'
    DEFAULT_FOLLOW_VIDEO_MODEL = 'minimax-h3'

    def __init__(self):
        self.title: str = ''
        self.global_script: str = ''
        self.global_style_description: str = ''
        self.director_revision_plan: list[dict] = []
        self.default_duration: int = 8
        self.image_model: str = self.DEFAULT_IMAGE_MODEL
        self.video_model: str = self.DEFAULT_VIDEO_MODEL
        self.follow_video_model: str = self.DEFAULT_FOLLOW_VIDEO_MODEL
        self.entities: list[Entity] = []
        self.scenes: list[Scene] = []

    def entity(self, id: str, description: str, anchor_image: Optional[str]=None, voice: Optional[str]=None, states=None) -> Entity:
        e = Entity(id, description, anchor_image=anchor_image, voice=voice, states=states)
        self.entities.append(e)
        return e

    def scene(self, id: str, *, setting: str, entities: Optional[list]=None, depends_on: Optional[list]=None, anchor_image: Optional[str]=None) -> Scene:
        sc = Scene(id, setting, entities=entities, depends_on=depends_on, anchor_image=anchor_image)
        self.scenes.append(sc)
        return sc

    def compile(self, **kwargs) -> 'Film':
        from vol.program import compile_film as _compile
        return _compile(self, **kwargs)

    def render(self, **kwargs) -> 'Film':
        from workflows.vol.run import render_film as _render
        return _render(self, **kwargs)

    def all_shots(self) -> list[Shot]:
        return [s for sc in self.scenes for s in sc.shots]

    def find_entity(self, id: str) -> Optional[Entity]:
        return next((e for e in self.entities if e.id == id), None)

    def find_scene(self, id: str) -> Optional[Scene]:
        return next((sc for sc in self.scenes if sc.id == id), None)

    def __repr__(self) -> str:
        return f'Film(title={self.title!r}, scenes={len(self.scenes)}, entities={len(self.entities)})'

def build_namespace(film: Film) -> dict:
    return {'film': film, 'follow': follow, 'cut': cut}

def load_program(source: Union[str, Path]) -> Film:
    if isinstance(source, Path):
        code = source.read_text(encoding='utf-8')
        filename = str(source)
    else:
        s = str(source)
        try:
            p = Path(s)
            is_file = '\n' not in s and p.is_file()
        except OSError:
            is_file = False
        if is_file:
            code = p.read_text(encoding='utf-8')
            filename = str(p)
        else:
            code = s
            filename = '<vol-program>'
    film = Film()
    ns = build_namespace(film)
    exec(compile(code, filename, 'exec'), ns)
    return film
import json as json

class CompileError(Exception):

    def __init__(self, phase: str, code: str, where: str, message: str, hint: str=''):
        self.phase = phase
        self.code = code
        self.where = where
        self.message = message
        self.hint = hint
        super().__init__(self._render())

    def _render(self) -> str:
        base = f'[{self.phase}:{self.code}] {self.where} — {self.message}'
        return f'{base}\n  hint: {self.hint}' if self.hint else base

    def to_dict(self) -> dict:
        return {'phase': self.phase, 'code': self.code, 'where': self.where, 'message': self.message, 'hint': self.hint}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


"""Internal validation services. Tool exposure and task policy live outside this module."""
import json as json
from pathlib import Path as Path
from typing import Optional as Optional

def _is_known_image_model(model: str) -> bool:
    from models.capabilities import supports
    try:
        return supports(model, 'image', kind='image')
    except ValueError:
        return False

def _is_known_video_model(model: str) -> bool:
    from models.capabilities import supports
    try:
        return supports(model, 'video', kind='video')
    except ValueError:
        return False
ALLOWED_DURATIONS = tuple(range(4, 16))
_VEO_DURATIONS = (4, 6, 8)
_LEGACY_DURATIONS = (4, 8, 12)

def _model_allowed_durations(model: str) -> tuple[int, ...]:
    from models.capabilities import allowed_durations
    return allowed_durations(model)
from vol.program import CompileError as _errors_CompileError

def _err(code: str, where: str, message: str, hint: str='') -> _errors_CompileError:
    from vol.program import CompileError as _errors_CompileError
    return _errors_CompileError('VALIDATE', code, where, message, hint)
from vol.program import Film as _model_Film

def normalize(film: _model_Film) -> None:
    from vol.program import Cut as _model_Cut
    from vol.program import Follow as _model_Follow
    from vol.program import Shot as _model_Shot
    for scene in film.scenes:
        prev: Optional[_model_Shot] = None
        for i, shot in enumerate(scene.shots):
            shot.resolved_duration = shot.duration if shot.duration is not None else film.default_duration
            shot.resolved_entities = list(shot.entities) if shot.entities is not None else list(scene.entities)
            if shot.inputs is not None:
                shot.resolved_inputs = list(shot.inputs)
            elif i == 0:
                dep_last: Optional[_model_Shot] = None
                if scene.follow_from:
                    dep_sc = film.find_scene(scene.follow_from)
                    if dep_sc is not None and dep_sc.shots:
                        dep_last = dep_sc.shots[-1]
                shot.resolved_inputs = [_model_Follow(dep_last)] if dep_last else [_model_Cut()]
            else:
                shot.resolved_inputs = [_model_Follow(prev)]
            has_follow = any((isinstance(e, _model_Follow) for e in shot.resolved_inputs))
            shot.resolved_video_model = film.follow_video_model if has_follow else film.video_model
            prev = shot

def validate(film: _model_Film) -> None:
    from tools.authoring.photography import validate_narrative
    validate_narrative(film)
    _check_text_fields(film)
    _check_non_empty(film)
    _check_unique_ids(film)
    _check_models(film)
    _check_references(film)
    _check_edges(film)
    _check_durations(film)
    _check_acyclic(film)

def _check_text_fields(film: _model_Film) -> None:
    for e in film.entities:
        if not isinstance(e.description, str):
            raise _err('BAD_TEXT_TYPE', f'entity={e.id}', f"{'entity.description 应为 str，实际是 '}{type(e.description).__name__}：{e.description!r}", '十有八九是 program.py 里 description=("...""...",) 多打了个逗号，把隐式字符串拼接变成了 1 元素 tuple——去掉最后一个字面量后的逗号。')
    for sc in film.scenes:
        if not isinstance(sc.setting, str):
            raise _err('BAD_TEXT_TYPE', f'scene={sc.id}', f"{'scene.setting 应为 str，实际是 '}{type(sc.setting).__name__}：{sc.setting!r}", '十有八九是 program.py 里 setting=("...""...",) 多打了个逗号，把隐式字符串拼接变成了 1 元素 tuple——去掉最后一个字面量后的逗号。')
        for sh in sc.shots:
            if not isinstance(sh.beat, str):
                raise _err('BAD_TEXT_TYPE', f'shot={sh.id}', f"{'shot.beat 应为 str，实际是 '}{type(sh.beat).__name__}：{sh.beat!r}", '同上：检查 program.py 里这个 shot 的 beat 文本是否被多打的逗号拼成了 tuple。')

def _check_non_empty(film: _model_Film) -> None:
    if not film.scenes:
        raise _err('EMPTY', 'film', '整片没有任何 scene。', '至少声明一个 with film.scene(...) 场景。')
    for sc in film.scenes:
        if not sc.shots:
            raise _err('EMPTY', f'scene={sc.id}', '该场景没有任何 shot。', '在场景里至少写一个 scene.shot(...)。')

def _check_unique_ids(film: _model_Film) -> None:

    def _dup(kind: str, ids: list[str]) -> None:
        seen: set[str] = set()
        for i in ids:
            if i in seen:
                raise _err('DUP_ID', f'{kind}={i}', f"{kind}{' id 重复：'}{i!r}。", f"{'给重复的 '}{kind}{' 换一个唯一 id。'}")
            seen.add(i)
    _dup('entity', [e.id for e in film.entities])
    _dup('scene', [sc.id for sc in film.scenes])
    _dup('shot', [s.id for s in film.all_shots()])

def _check_models(film: _model_Film) -> None:
    if not _is_known_image_model(film.image_model):
        raise _err('UNKNOWN_MODEL', f'image_model={film.image_model}', f"{'未注册的图像模型：'}{film.image_model!r}。", '请使用 config/models.json 中配置的图像模型。')
    if not _is_known_video_model(film.video_model):
        raise _err('UNKNOWN_MODEL', f'video_model={film.video_model}', f"{'未注册的 cut 段视频模型：'}{film.video_model!r}。", '请使用 config/models.json 中配置的视频模型。')
    if not _is_known_video_model(film.follow_video_model):
        raise _err('UNKNOWN_MODEL', f'follow_video_model={film.follow_video_model}', f"{'未注册的 follow 段视频模型：'}{film.follow_video_model!r}。", '请使用 config/models.json 中配置的视频模型。')

def _check_references(film: _model_Film) -> None:
    from vol.program import Cut as _model_Cut
    from vol.program import Follow as _model_Follow
    from vol.program import Shot as _model_Shot
    entity_ids = {e.id for e in film.entities}
    scene_ids = {sc.id for sc in film.scenes}
    shot_ids = {s.id for s in film.all_shots()}

    def _assert_entity(e, where: str) -> None:
        from vol.program import Entity as _model_Entity
        if not isinstance(e, _model_Entity) or e.id not in entity_ids:
            eid = getattr(e, 'id', e)
            raise _err('UNKNOWN_REF', where, f"{'引用了未声明的 entity：'}{eid!r}。", '先用 film.entity(id, ...) 声明它，再引用。')
    for sc in film.scenes:
        for e in sc.entities:
            _assert_entity(e, f'scene={sc.id}')
        for dep in sc.depends_on:
            if dep not in scene_ids:
                raise _err('UNKNOWN_REF', f'scene={sc.id}', f"{'depends_on 指向未声明的 scene：'}{dep!r}。", 'depends_on 只能引用已声明的 scene id。')
        if sc.follow_from is not None and sc.follow_from not in scene_ids:
            raise _err('UNKNOWN_REF', f'scene={sc.id}', f"{'depends_on 的 follow 依赖指向未声明的 scene：'}{sc.follow_from!r}。", 'depends_on=[follow("scene_id")] 只能引用已声明的 scene id。')
        for shot in sc.shots:
            for e in shot.entities or []:
                _assert_entity(e, f'shot={shot.id}')
            for edge in shot.resolved_inputs or []:
                if isinstance(edge, _model_Follow):
                    tid = getattr(edge.target, 'id', edge.target)
                    if not isinstance(edge.target, _model_Shot) or tid not in shot_ids:
                        raise _err('UNKNOWN_REF', f'shot={shot.id}', f"{'follow 指向未声明的 shot：'}{tid!r}。", 'follow() 只能接住已声明的 shot 变量。')
                elif isinstance(edge, _model_Cut):
                    for item in edge.ref:
                        _assert_cut_ref(item, entity_ids, scene_ids, where=f'shot={shot.id}')

def _assert_cut_ref(item, entity_ids: set[str], scene_ids: set[str], where: str) -> None:
    from vol.program import Entity as _model_Entity
    if isinstance(item, _model_Entity):
        if item.id not in entity_ids:
            raise _err('UNKNOWN_REF', where, f"{'cut(ref=...) 引用了未声明的 entity：'}{item.id!r}。", '先声明该 entity 再放进 ref。')
        return
    if isinstance(item, str):
        if item in scene_ids:
            return
        if Path(item).is_file():
            return
        raise _err('UNKNOWN_REF', where, f"{'cut(ref=...) 的 '}{item!r}{' 既不是已声明 scene id、也不是存在的图片路径。'}", 'ref 里的字符串要么是 scene id，要么是能找到的图片文件路径。')
    raise _err('UNKNOWN_REF', where, f"{'cut(ref=...) 含不支持的元素类型：'}{type(item).__name__}。", 'ref 元素只能是 entity 对象、scene id 或图片路径字符串。')

def _check_edges(film: _model_Film) -> None:
    from vol.program import Cut as _model_Cut
    from vol.program import Follow as _model_Follow
    for shot in film.all_shots():
        edges = shot.resolved_inputs or []
        n_follow = sum((1 for e in edges if isinstance(e, _model_Follow)))
        n_cut = sum((1 for e in edges if isinstance(e, _model_Cut)))
        if n_follow > 1:
            raise _err('MULTI_FOLLOW', f'shot={shot.id}', f"{'一个 shot 有 '}{n_follow}{' 条 follow 入边（首帧只能有一个连续来源）。'}", '一个 shot 最多写一条 follow(...)。')
        if n_follow and n_cut:
            raise _err('MULTI_FOLLOW', f'shot={shot.id}', '同一个 shot 上 follow 与 cut 同时出现。', 'follow（续）与 cut（切）二选一。')

def _check_durations(film: _model_Film) -> None:
    from vol.program import Follow as _model_Follow
    for shot in film.all_shots():
        if getattr(shot, 'nested', False) and (not shot.cinematography):
            continue
        d = shot.resolved_duration
        lead = getattr(shot, 'generation_lead_in_s', 0)
        if isinstance(lead, bool) or not isinstance(lead, (int, float)) or lead not in (0, 0.5, 1):
            raise _err('BAD_GENERATION_LEAD_IN', f'shot={shot.id}', 'generation_lead_in_s 只允许 0（正常交付）、0.5 或 1（可裁的技术全景前导）。')
        if lead and any((isinstance(e, _model_Follow) for e in shot.resolved_inputs or [])):
            raise _err('BAD_GENERATION_LEAD_IN', f'shot={shot.id}', '生成用大全景需要新的 cut 机位，不能同时要求 follow 尾帧续接。')
        model = shot.resolved_video_model or film.video_model
        if not isinstance(d, int) or isinstance(d, bool) or d <= 0:
            raise _err('BAD_DURATION', f'shot={shot.id}', f"{'时长非法：'}{d!r}{'（须为正整数）。'}", '给 shot 一个正整数 duration，或设置 film.default_duration。')
        if d not in ALLOWED_DURATIONS:
            raise _err('BAD_DURATION', f'shot={shot.id}', f"{'时长 '}{d}{'s 不在允许的 4–15 秒整数范围内。'}", '每段时长应根据动作与台词选一个 4–15 秒整数。')
        allowed = _model_allowed_durations(model)
        if d not in allowed:
            raise _err('BAD_DURATION', f'shot={shot.id}', f"{'本镜由 '}{model}{' 生成，只支持 '}{allowed}{'s，不能用 '}{d}s。", f"{'请选 '}{allowed}{' 中能容纳本镜内容的时长，或调整模型路由。'}")

def _check_acyclic(film: _model_Film) -> None:
    from vol.program import Follow as _model_Follow
    follow_edge: dict[str, str] = {}
    for shot in film.all_shots():
        for edge in shot.resolved_inputs or []:
            if isinstance(edge, _model_Follow):
                follow_edge[shot.id] = edge.target.id
    _detect_cycle(follow_edge, kind='follow')
    dep_edges: dict[str, list[str]] = {sc.id: list(sc.depends_on) + ([sc.follow_from] if sc.follow_from else []) for sc in film.scenes}
    _detect_cycle_multi(dep_edges, kind='depends_on')

def _detect_cycle(edge: dict[str, str], kind: str) -> None:
    WHITE, GRAY, BLACK = (0, 1, 2)
    color: dict[str, int] = {}

    def visit(node: str) -> None:
        color[node] = GRAY
        nxt = edge.get(node)
        if nxt is not None:
            c = color.get(nxt, WHITE)
            if c == GRAY:
                raise _err('CYCLE', f'shot={node}', f"{kind}{' 边构成环（'}{node} → {nxt} → …）。", '去掉造成回环的 follow 边。')
            if c == WHITE:
                visit(nxt)
        color[node] = BLACK
    for n in edge:
        if color.get(n, WHITE) == WHITE:
            visit(n)

def _detect_cycle_multi(edges: dict[str, list[str]], kind: str) -> None:
    WHITE, GRAY, BLACK = (0, 1, 2)
    color: dict[str, int] = {}

    def visit(node: str) -> None:
        color[node] = GRAY
        for nxt in edges.get(node, []):
            c = color.get(nxt, WHITE)
            if c == GRAY:
                raise _err('CYCLE', f'scene={node}', f"{kind}{' 构成环（'}{node} → {nxt} → …）。", '去掉造成回环的 depends_on。')
            if c == WHITE:
                visit(nxt)
        color[node] = BLACK
    for n in edges:
        if color.get(n, WHITE) == WHITE:
            visit(n)

def ground(film: _model_Film, *, image_dir: Optional[str]=None, vlm=None, vlm_model: Optional[str]=None) -> None:
    from tools.authoring.prompts import grounder_ground
    grounder_ground(film, image_dir=image_dir, vlm=vlm, model=vlm_model)

def elaborate_film(film: _model_Film, *, llm=None, model: str='claude-opus-4-7', max_tokens: int=4000, out_dir: Optional[str]=None, retries: int=2) -> None:
    """Design nested photography and timing or compile legacy shot content."""
    from workflows.vol.executor import resolve_and_run as resolve_and_run
    from tools.registry import ToolContext
    ctx = ToolContext(llm=llm) if llm else ToolContext.default()
    style_path = Path(out_dir) / 'selected_styles.json' if out_dir else None
    styles = json.loads(style_path.read_text()).get('styles', []) if style_path and style_path.is_file() else []
    resolve_and_run('Design photography for the authored Beats.', material=film, tool_ctx=ctx, context={'workflow_stage': 'elaborate', 'selected_styles': styles, 'llm_model': model, 'max_tokens': max_tokens, 'out_dir': out_dir, 'retries': retries})
_PHASES = ['VALIDATE', 'GROUND', 'ELABORATE']

def compile_film(film: _model_Film, *, stop_after: Optional[str]=None, image_dir: Optional[str]=None, out_dir: Optional[str]=None, llm=None, vlm=None, writer_model: str='gpt-6.1-sol', vlm_model: Optional[str]=None, max_tokens: int=4000, retries: int=2) -> _model_Film:
    """Preserve the public API while workflow skills own model-backed BUILD steps."""
    if stop_after is not None and stop_after not in _PHASES:
        raise ValueError('Unknown compile stop phase: ' + str(stop_after))
    if stop_after == 'VALIDATE':
        normalize(film)
        validate(film)
        return film
    from contextlib import ExitStack
    from tempfile import TemporaryDirectory
    from tools.registry import ToolContext
    from workflows.vol.executor import resolve_and_run
    options = {}
    if llm is not None:
        options['llm'] = llm
    if vlm is not None:
        options['vlm'] = vlm
    ctx = ToolContext(**options)
    with ExitStack() as scope:
        directory = str(out_dir) if out_dir else scope.enter_context(TemporaryDirectory(prefix='vol_compile_'))
        resolve_and_run('Validate and elaborate the VOL Film without rendering media.',
                        material=film, tool_ctx=ctx, context={
                            'workflow_stage': 'build', 'film': film,
                            'out_dir': directory, 'reference_dir': image_dir,
                            'has_reference_inputs': bool(image_dir or any(e.anchor_image for e in film.entities) or any(sc.anchor_image for sc in film.scenes)),
                            'compile_stop_after': stop_after,
                            'llm_model': writer_model, 'vlm_model': vlm_model,
                            'max_tokens': max_tokens, 'retries': retries})
    return film

def _edge_desc(edges: Optional[list]) -> str:
    from vol.program import Cut as _model_Cut
    from vol.program import Follow as _model_Follow
    if not edges:
        return '—'
    parts = []
    for e in edges:
        if isinstance(e, _model_Follow):
            parts.append(f'follow({e.target.id})')
        elif isinstance(e, _model_Cut):
            parts.append(f"cut(ref=[{', '.join((_ref_id(r) for r in e.ref))}])" if e.ref else 'cut(默认)')
    return ' + '.join(parts)

def _ref_id(item) -> str:
    from vol.program import Entity as _model_Entity
    return item.id if isinstance(item, _model_Entity) else str(item)

def _dialogue_desc(dialogue: Optional[list]) -> str:
    if not dialogue:
        return ''
    parts = []
    for d in dialogue:
        spk = (d.get('speaker') or '').strip()
        line = (d.get('line') or '').strip()
        if not line:
            continue
        parts.append(f'{spk}「{line}」' if spk else f'「{line}」')
    return ' / '.join(parts)

def _shot_breakdown_desc(breakdown: Optional[list]) -> list[str]:
    if not breakdown:
        return []
    out: list[str] = []
    for i, sb in enumerate(breakdown, 1):
        tr = (sb.get('time_range') or '').strip()
        on = ', '.join(sb.get('on_screen') or []) or '—'
        fr = (sb.get('framing') or '').strip()
        cam = (sb.get('camera') or '').strip()
        desc = (sb.get('description') or '').strip()
        tag = ' · '.join((x for x in (tr, fr, cam) if x))
        out.append(f'    shot{i} [{tag}]  on_screen=[{on}]  {desc}')
    return out

def render_overview(film: _model_Film) -> str:
    head = f"# {film.title or '(untitled)'}   (image={film.image_model}, video: cut→{film.video_model} / follow→{film.follow_video_model}, default_duration={film.default_duration}s)"
    lines = [head]
    for sc in film.scenes:
        ents = ', '.join((e.id for e in sc.entities)) or '—'
        dep = ', '.join(sc.depends_on) or '—'
        foll = f'  follow_from: {sc.follow_from}' if sc.follow_from else ''
        lines.append(f'\n## Scene: {sc.id} — {sc.setting}   [entities: {ents}]  depends_on: {dep}{foll}')
        for s in sc.shots:
            edge = _edge_desc(s.resolved_inputs)
            model = (s.resolved_video_model or '').split('-')[0] or '?'
            body = (s.beat or s.video_prompt or '').strip() or '(empty beat)'
            lines.append(f'- [{s.id}]  {edge}  {s.resolved_duration}s  [{model}]   beat: {body}')
            dlg = _dialogue_desc(s.dialogue)
            if dlg:
                lines.append(f"{'    台词：'}{dlg}")
            lines.extend(_shot_breakdown_desc(s.shot_breakdown))
    return '\n'.join(lines)


def follow_target(shot):
    return next((edge.target for edge in shot.resolved_inputs or [] if isinstance(edge, Follow)), None)
