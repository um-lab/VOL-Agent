"""Tool tool implementation."""
from __future__ import annotations
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
from tools.registry import _ready
import json
import re
from dataclasses import asdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Optional
if TYPE_CHECKING:
    pass

def _compose_system(base_system: str, skill_text: Optional[str]) -> str:
    base = (base_system or '').strip()
    extra = (skill_text or '').strip()
    if not extra:
        return base
    return base + '\n\n[ADDITIONAL USER SKILL — memory policy guidance appended below; it may refine WHAT to record / WHEN to reuse / HOW to phrase placements, but MUST NOT change the strict JSON output contract stated above]\n' + extra
from models.runtime import VLMFn as _llm_VLMFn

def _call_vlm_json(vlm: _llm_VLMFn, prompt: str, images: list, *, system_prompt: str, model: Optional[str], max_tokens: int, temperature: float, required_list_key: Optional[str]=None) -> dict:

    def parsed(raw):
        from models.runtime import parse_json as _llm_parse_json
        value = _llm_parse_json(raw)
        if required_list_key and (not isinstance(value, dict) or not isinstance(value.get(required_list_key), list)):
            raise ValueError(f'JSON requires a {required_list_key} list')
        return value
    raw = vlm(prompt, images, system_prompt=system_prompt, model=model, max_tokens=max_tokens, temperature=temperature)
    try:
        return parsed(raw)
    except ValueError as e1:
        repair_prompt = prompt + "\n\n[SYSTEM NOTICE] Your previous answer was invalid or truncated JSON. Return a COMPLETE compact JSON object (no reasoning, no explanation — output ONLY the raw JSON object described above, starting with '{' and ending with '}', nothing else before or after it). Answer again now."
        try:
            raw2 = vlm(repair_prompt, images, system_prompt=system_prompt, model=model, max_tokens=min(max_tokens * 2, 16384), temperature=0)
            return parsed(raw2)
        except ValueError as e2:
            raise ValueError(f'first attempt: {e1}; repair retry: {e2}') from e2

@dataclass
class MemoryEntry:
    id: str
    shot_id: str
    scene_id: str
    frame_path: str
    category: str
    reason: str
    world_state: Optional[dict] = None
    world_state_frames: Optional[list] = None

class MemoryBank:

    def __init__(self, path: Path):
        self.path = Path(path)
        self.entries: list[MemoryEntry] = []
        self._load()

    def _load(self) -> None:
        if self.path.exists() and self.path.stat().st_size > 0:
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
                self.entries = [MemoryEntry(**e) for e in data.get('entries', [])]
            except Exception:
                self.entries = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({'entries': [asdict(e) for e in self.entries]}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    def by_scene(self, scene_id: str) -> list[MemoryEntry]:
        return [e for e in self.entries if e.scene_id == scene_id]

def _coerce_frame_index(idx: object, n_frames: int) -> Optional[int]:
    if isinstance(idx, bool):
        return None
    if isinstance(idx, int):
        v = idx
    elif isinstance(idx, float) and idx.is_integer():
        v = int(idx)
    elif isinstance(idx, str) and idx.strip().lstrip('-').isdigit():
        v = int(idx.strip())
    else:
        return None
    return v if 0 <= v < n_frames else None

def _depends_on_hint(scene: 'memory_Scene', film: 'memory_Film') -> str:
    ids = list(scene.depends_on) + ([scene.follow_from] if scene.follow_from else [])
    if not ids:
        return ''
    parts = []
    for sid in ids:
        sc = film.find_scene(sid)
        if sc is not None:
            parts.append(f'{sid} ({sc.setting})')
    return 'Author declared this scene shares a physical location / is a time-continuation with: ' + ', '.join(parts) if parts else ''
from vol.paths import TOOLS_ROOT as _paths_TOOLS_ROOT
_WS_RETRIEVE_SYSTEM = (_paths_PROJECT_ROOT / 'skills/prompts' / 'world_state_retrieve.txt').read_text(encoding='utf-8').strip()

def _world_state_listing(entries: list[MemoryEntry], *, same_scene_ids: Optional[set]=None) -> str:
    same_scene_ids = same_scene_ids or set()
    lines: list[str] = []
    seen_anchor = False
    for e in entries:
        ws = e.world_state or {}
        layout = ws.get('layout')
        if isinstance(layout, dict):
            world_map = str(layout.get('world_map') or layout.get('summary') or '').strip()
            lm = layout.get('landmarks')
            if isinstance(lm, list) and lm:
                lm_str = '; '.join((f"{d.get('name')}: {d.get('where')}" for d in lm if isinstance(d, dict) and d.get('name') and d.get('where')))
            else:
                lm_str = ''
        elif isinstance(layout, str):
            world_map = layout.strip()
            lm_str = ''
        else:
            world_map = ''
            lm_str = ''
        estate = ws.get('entity_state') or {}
        placement = estate.get('final_placement') or {}
        ents = '; '.join((f'{k}: {v}' for k, v in placement.items() if v))
        rels = estate.get('spatial_relations')
        if isinstance(rels, list) and rels:
            rels_str = '; '.join((f"({r.get('subject')}, {r.get('relation')}, {r.get('object')})" for r in rels if isinstance(r, dict) and r.get('subject') and r.get('relation') and r.get('object')))
        else:
            rels_str = ''
        tag = ''
        if e.scene_id in same_scene_ids:
            if not seen_anchor:
                tag = '  [SCENE ANCHOR — layout ground truth for this location]'
                seen_anchor = True
            else:
                tag = '  [SAME-SCENE]'
        block = [f'- id={e.id} scene={e.scene_id} shot={e.shot_id}{tag}', f"    layout: {world_map or '(none)'}"]
        if lm_str:
            block.append(f'    landmarks: {lm_str}')
        block.append(f"    entities: {ents or '(none)'}")
        if rels_str:
            block.append(f'    entity_spatial_relations: {rels_str}')
        appearance = estate.get('appearance') if isinstance(estate, dict) else None
        if isinstance(appearance, dict) and appearance:
            app_str = '; '.join((f'{k}: {v}' for k, v in appearance.items() if v))
            if app_str:
                block.append(f'    appearance: {app_str}')
        lines.append('\n'.join(block))
    return '\n'.join(lines)

def _norm_entity_label(s: str) -> str:
    return re.sub('[^a-z0-9\\u4e00-\\u9fff]+', '', (s or '').lower())

def appearance_matches_entity(label: str, entity) -> bool:
    n = _norm_entity_label(label)
    if not n:
        return False
    eid = _norm_entity_label(getattr(entity, 'id', '') or '')
    if eid and (n == eid or (len(n) >= 2 and (n in eid or eid in n))):
        return True
    raw = (label or '').strip()
    desc = getattr(entity, 'description', None) or getattr(entity, 'authored_description', None) or ''
    if raw and raw in desc:
        return True
    if n and n in _norm_entity_label(desc):
        return True
    return False

def collect_entity_appearances(bank: MemoryBank, entities, *, before_shot_id: Optional[str]=None, ordered_shot_ids: Optional[list]=None) -> dict[str, str]:
    out: dict[str, str] = {}
    ents = [e for e in entities or [] if getattr(e, 'id', None)]
    if not ents:
        return out
    allowed = None
    if before_shot_id and ordered_shot_ids:
        try:
            allowed = set(ordered_shot_ids[:list(ordered_shot_ids).index(before_shot_id)])
        except ValueError:
            allowed = None
    for entry in bank.entries:
        if entry.category != 'world_state' or not entry.world_state:
            continue
        if allowed is not None and entry.shot_id not in allowed:
            continue
        estate = entry.world_state.get('entity_state') or {}
        if not isinstance(estate, dict):
            continue
        appearance = estate.get('appearance') if isinstance(estate.get('appearance'), dict) else {}
        placement = estate.get('final_placement') if isinstance(estate.get('final_placement'), dict) else {}
        for ent in ents:
            app = ''
            for k, v in appearance.items():
                if appearance_matches_entity(str(k), ent) and str(v or '').strip():
                    app = str(v).strip()
                    break
            if app:
                out[ent.id] = app
                continue
            if ent.id in out:
                continue
            for k, v in placement.items():
                if appearance_matches_entity(str(k), ent) and str(v or '').strip():
                    out[ent.id] = str(v).strip()
                    break
    return out

def retrieve_world_state(bank: MemoryBank, *, shot: 'memory_Shot', scene: 'memory_Scene', film: 'memory_Film', vlm: _llm_VLMFn, model: Optional[str]=None, location_ref: Optional[Path]=None, max_records: int=40, skill_text: Optional[str]=None) -> str:
    ws_entries = [e for e in bank.entries if e.category == 'world_state' and e.world_state]
    if not ws_entries:
        return ''
    same_scene_ids = _same_physical_scene_ids(bank, scene.id)
    same = [e for e in ws_entries if e.scene_id in same_scene_ids]
    others = [e for e in ws_entries if e.scene_id not in same_scene_ids]
    if len(others) > max_records:
        others = others[-max_records:]
    ws_entries = same + others
    hint = _depends_on_hint(scene, film)
    has_ref = bool(location_ref and Path(location_ref).exists())
    user = f'[Upcoming shot to generate]\nScene: {scene.id} — {scene.setting}\nShot beat (what this shot must show): {shot.beat}\n' + (f'\n[Author-declared hint]\n{hint}\n' if hint else '') + ('\n[LOCATION REFERENCE IMAGE — @image1]\nThis is the camera-independent 3D ground-truth plate of this physical location. Every anchor you cite in reference_text MUST be a fixed, distinctive object you can actually SEE in this image (window lattice / courtyard door / wall lamp / hanging scroll / side cabinet / potted plant / floor lamp, etc.). Do NOT invent landmarks that are not in this image.\n' if has_ref else '') + f'\n[World-state records]\n{_world_state_listing(ws_entries, same_scene_ids=same_scene_ids)}\n\nDecide per the system instructions.'
    imgs = [str(location_ref)] if has_ref else []
    try:
        data = _call_vlm_json(vlm, user, imgs, system_prompt=_compose_system(_WS_RETRIEVE_SYSTEM, skill_text), model=model, max_tokens=4000, temperature=0.0)
    except Exception as e:
        print(f"[vol][memory] {shot.id}{' 世界状态检索失败，本镜不参考先前世界状态：'}{type(e).__name__}: {str(e)[:300]}")
        return ''
    if not data.get('use_world_state'):
        reason = (data.get('reason') or '').strip()
        print(f"[vol][memory] {shot.id}{' VLM 判断无需参考先前世界状态'}" + (f'（{reason[:80]}）' if reason else ''))
        return ''
    text = str(data.get('reference_text') or '').strip()
    if not text:
        return ''
    ids = [str(i) for i in data.get('selected_ids') or []]
    reason = (data.get('reason') or '').strip()
    print(f"[vol][memory] {shot.id}{' 检索到先前世界状态参考（records='}{ids or '?'}）" + (f'（{reason[:80]}）' if reason else ''))
    return text

def _same_physical_scene_ids(bank: MemoryBank, scene_id: str) -> set[str]:
    ref_by_scene: dict[str, str] = {}
    for e in bank.entries:
        if e.category == 'location_ref' and e.frame_path:
            ref_by_scene[e.scene_id] = str(e.frame_path)
    my_ref = ref_by_scene.get(scene_id)
    if not my_ref:
        return {scene_id}
    return {sid for sid, ref in ref_by_scene.items() if ref == my_ref} | {scene_id}
_WORLD_STATE_SYSTEM = (_paths_PROJECT_ROOT / 'skills/prompts' / 'world_state_record.txt').read_text(encoding='utf-8').strip()

def _world_state_user_prompt(shot: 'memory_Shot', scene: 'memory_Scene', location_map_note: str, has_location_ref: bool=False) -> str:
    return f'[Just-finalized shot — you are watching the WHOLE video clip of it]\nScene: {scene.id} — {scene.setting}\nShot beat: {shot.beat}\n' + ('\n[LOCATION REFERENCE IMAGE — @image1]\nThis is the camera-independent 3D ground-truth plate of this physical location; the shot video follows it. When you record entity_state and layout, bind EVERY anchor to a fixed, distinctive object you can actually SEE in this reference image (window lattice, courtyard door, wall lamp, hanging scroll/painting, side cabinet, potted plant, floor lamp, etc.). Do NOT invent objects that are not present in this image, and do NOT rely only on whatever furniture edge the shot camera happened to frame.\n' if has_location_ref else '') + f"\n[Screen-relative LOCATION MAP note from this shot's prompt (a clue; may be empty)]\n{location_map_note or '(none)'}{'\n\nWatch the ENTIRE clip, then record the FINAL state AFTER all motion in this shot has played out — where each entity ENDS UP once its action completes, not where it was at any single instant. Give entity_state (final whereabouts + appearance/wardrobe) and layout (camera-independent world map) per the system instructions. For every key character, entity_state.appearance MUST name the clothes and carried items visible at the end (khaki jacket / dark suit shirt / canvas bag, etc.); if they did not change, repeat the same sentence. Anchor every position with MULTIPLE crossing references to NAMED, VISIBLE fixed objects, expressed ONLY as camera-independent global relations (what it faces / is adjacent to / is between / is backed by / is flanked by / is opposite). Prefer DISCRETE, quantized zone anchoring (touching X / between X and Y / flush against X / at the midpoint of X and Y) over guessed numeric distances, since a number re-estimated per shot drifts; only give a rough number when no discrete zone fits. Use NO screen/body direction words (left/right/front/back/上/下/左/右/前/后), NO compass directions (north/south/east/west) and NO weak words (near/around/beside/nearby/somewhere/in the area).'}"
_KEYFRAME_SELECT_SYSTEM = (_paths_PROJECT_ROOT / 'skills/prompts' / 'keyframe_select.txt').read_text(encoding='utf-8').strip()

def _keyframe_select_user_prompt(ws_summary: str) -> str:
    return f"[Just-finalized shot — candidate frames are provided in temporal order (frame_index 0 = earliest).]\n\n[World-state record written for this shot (entities + layout). Use it ONLY to judge which frames are worth keeping as continuity anchors — do NOT copy its wording.]\n{ws_summary or '(none)'}\n\nChoose per the system instructions: return the keyframes list (up to 3)."

def _is_file(p) -> bool:
    if not p:
        return False
    try:
        q = Path(p)
        return q.is_file() and q.stat().st_size > 0
    except (OSError, TypeError):
        return False

def _normalize_keyframes(raw) -> list[dict]:
    if isinstance(raw, list):
        out: list[dict] = []
        for k in raw:
            if isinstance(k, dict) and k.get('path'):
                out.append({'path': str(k.get('path')), 'frame_index': k.get('frame_index'), 'role': str(k.get('role') or 'keyframe'), 'reason': str(k.get('reason') or '')})
        return out
    if isinstance(raw, dict):
        out = []
        for key, p in raw.items():
            if p and _is_file(p):
                out.append({'path': str(p), 'frame_index': None, 'role': str(key), 'reason': ''})
        return out
    return []

def _select_world_state_keyframes(shot: 'memory_Shot', world_state_data: dict, video_path: Optional[Path], end_frame_path: Optional[Path], *, extract_frames, candidates_dir: Optional[Path], n_candidates: int, vlm: _llm_VLMFn, model: Optional[str]=None, skill_text: Optional[str]=None) -> list[dict]:
    cands: list[Path] = []
    if extract_frames is not None and video_path and Path(video_path).exists():
        cdir = Path(candidates_dir) if candidates_dir else Path(video_path).parent / '_world_cand' / shot.id
        cdir.mkdir(parents=True, exist_ok=True)
        try:
            pairs = extract_frames(Path(video_path), cdir, n=n_candidates, prefix=f'{shot.id}_wcand')
            cands = [p for p, _ts in pairs]
        except Exception as e:
            print(f"[vol][memory] {shot.id}{' 关键帧候选抽取失败，退化为末帧：'}{type(e).__name__}: {str(e)[:120]}")
            cands = []
    if not cands:
        if _is_file(end_frame_path):
            cands = [Path(end_frame_path)]
        else:
            return []
    ws_summary = _world_state_listing([MemoryEntry(id='x', shot_id=shot.id, scene_id=shot.scene_id, frame_path='', category='world_state', reason='', world_state=world_state_data)], same_scene_ids=set())
    audit_dir = Path(candidates_dir) if candidates_dir else cands[0].parent
    audit_dir.mkdir(parents=True, exist_ok=True)
    from vol.artifacts import write_json_atomic
    attempts = []

    def journaled_vlm(*args, **kwargs):
        raw = vlm(*args, **kwargs)
        number = len(attempts) + 1
        (audit_dir / f'keyframe_selection_response_{number}.txt').write_text(str(raw), encoding='utf-8')
        attempts.append({'attempt': number, 'max_tokens': kwargs.get('max_tokens')})
        return raw
    try:
        sel = _call_vlm_json(journaled_vlm, _keyframe_select_user_prompt(ws_summary) + '\nKeep each reason concise. Return a complete JSON object; no reasoning text.', [str(p) for p in cands], system_prompt=_compose_system(_KEYFRAME_SELECT_SYSTEM, skill_text), model=model, max_tokens=4096, temperature=0, required_list_key='keyframes')
        if not isinstance(sel, dict) or not isinstance(sel.get('keyframes'), list):
            raise ValueError('keyframe selection requires a JSON object with a keyframes list')
        write_json_atomic(audit_dir / 'keyframe_selection.json', {'status': 'selected', 'shot_id': shot.id, 'attempts': attempts, 'selection': sel, 'candidate_paths': [str(p) for p in cands]})
    except Exception as e:
        write_json_atomic(audit_dir / 'keyframe_selection.json', {'status': 'failed', 'shot_id': shot.id, 'attempts': attempts, 'error': str(e), 'retry_budget_exhausted': True})
        print(f"[vol][memory] {shot.id}{' 关键帧选择失败（有界纠错已结束，详情已落盘）：'}{type(e).__name__}: {str(e)[:200]}")
        return []
    out: list[dict] = []
    for item in sel.get('keyframes') or []:
        if not isinstance(item, dict):
            continue
        idx = _coerce_frame_index(item.get('frame_index'), len(cands))
        if idx is None:
            continue
        out.append({'path': str(cands[idx]), 'frame_index': idx, 'role': str(item.get('role') or 'keyframe').strip()[:60], 'reason': str(item.get('reason') or '').strip()[:200]})
    return out[:3]

def collect_world_state_keyframes(bank: MemoryBank, scene_id: str, *, max_images: int=6) -> list[str]:
    same = _same_physical_scene_ids(bank, scene_id)
    out: list[str] = []
    seen: set[str] = set()
    for e in bank.entries:
        if e.category != 'world_state' or e.scene_id not in same:
            continue
        for kf in _normalize_keyframes(e.world_state_frames):
            p = kf.get('path')
            if p and _is_file(p) and (p not in seen):
                seen.add(p)
                out.append(p)
    if len(out) > max_images:
        out = out[:max_images]
    return out

def write_world_state(bank: MemoryBank, *, shot: 'memory_Shot', scene: 'memory_Scene', video_path: Optional[Path], end_frame_path: Optional[Path], vlm: _llm_VLMFn, model: Optional[str]=None, location_map_note: str='', location_ref: Optional[Path]=None, enable_video_understanding: bool=True, extract_frames=None, candidates_dir: Optional[Path]=None, n_candidates: int=8, skill_text: Optional[str]=None) -> Optional[MemoryEntry]:
    from models.runtime import parse_json as _llm_parse_json
    for _i, _e in enumerate(bank.entries):
        if _e.shot_id == shot.id and _e.category == 'world_state':
            _kfs = _normalize_keyframes(_e.world_state_frames)
            if _kfs and any((_is_file(k.get('path')) for k in _kfs)):
                return None
            bank.entries.pop(_i)
            break
    prompt = _world_state_user_prompt(shot, scene, location_map_note, has_location_ref=bool(location_ref and Path(location_ref).exists()))
    system = _compose_system(_WORLD_STATE_SYSTEM, skill_text)
    _ref_imgs = [str(location_ref)] if location_ref and Path(location_ref).exists() else []
    try:
        if enable_video_understanding and video_path and Path(video_path).exists():
            import video_api as _va
            _vkw = {'model': _va.resolve_video_vlm(model)}
            raw = _va.call_vlm_video(prompt, videos=[str(video_path)], images=_ref_imgs or None, system_prompt=system, max_tokens=8192, temperature=0.2, **_vkw)
        elif end_frame_path and Path(end_frame_path).exists():
            raw = vlm(prompt, _ref_imgs + [str(end_frame_path)], system_prompt=system, model=model, max_tokens=8192, temperature=0.2)
        else:
            print(f"[vol][memory] {shot.id}{' 无视频/末帧可理解，跳过 world_state'}")
            return None
        data = _llm_parse_json(raw)
    except Exception as e:
        print(f"[vol][memory] {shot.id}{' world_state 抽取失败，跳过：'}{type(e).__name__}: {str(e)[:200]}")
        return None
    world_state_frames = _select_world_state_keyframes(shot, data, video_path, end_frame_path, extract_frames=extract_frames, candidates_dir=candidates_dir, n_candidates=n_candidates, vlm=vlm, model=model, skill_text=skill_text)
    _first_kf = (world_state_frames or [{}])[0].get('path') if world_state_frames else None
    frame = str(_first_kf) if _first_kf else str(end_frame_path) if end_frame_path else ''
    _kf_roles = [k.get('role') for k in world_state_frames or []]
    entry = MemoryEntry(id=f'm{len(bank.entries)}', shot_id=shot.id, scene_id=scene.id, frame_path=frame, category='world_state', reason='shot final-state snapshot: entity whereabouts + camera-independent layout (text) + LLM-chosen corroborating keyframes (<=3, prompt-writer only)', world_state=data, world_state_frames=world_state_frames)
    bank.entries.append(entry)
    bank._save()
    _es = (data.get('entity_state') or {}).get('final_placement') or {}
    print(f"[vol][memory] {shot.id}{' 写入 world_state（实体末态 '}{len(_es)}{' 项 + 场景布局；关键帧 '}{len(world_state_frames or [])}{' 张：'}{_kf_roles}；scene={scene.id}）")
    return entry
import os
from datetime import datetime
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
_PROJECT_ROOT = _paths_PROJECT_ROOT
_DEFAULT_PLAYBOOK = _PROJECT_ROOT / 'experience' / 'playbook.md'
_ENV_PLAYBOOK = 'VOL_EXPERIENCE_PLAYBOOK'
_SEP = '\n\n<!-- ------------- experience entry ------------- -->\n\n'
_HEADER = '<!--\nLocal prompt-repair data, not a skill. New lessons use prompt-repair-v2 blocks with problem, condition, before, after and optional boundary. Before -> after preserves the caller-verified local prompt edit verbatim; an empty endpoint denotes insertion or deletion. Only these compact blocks reach record/recall models; older notes remain archived. Provenance is local audit metadata and excluded from model input. The caller verifies actual video improvement; Python validates shape and preserves edit direction, not visual truth.\n-->\n\n# VOL Conditional Prompt Edits\n'

def playbook_path(path: Optional[Path]=None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(_ENV_PLAYBOOK, '').strip()
    if env:
        return Path(env)
    from skills.loader import active_skill_project
    project = active_skill_project()
    return project / 'experience/playbook.md' if project else _DEFAULT_PLAYBOOK

def read_playbook(path: Optional[Path]=None) -> str:
    p = playbook_path(path)
    try:
        if p.exists() and p.stat().st_size > 0:
            return p.read_text(encoding='utf-8')
    except OSError:
        pass
    return ''

def _now_stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')

def compact_entry(value) -> str:
    """Validate the small guidance schema; factual verification belongs upstream."""
    import json
    if not isinstance(value, dict) or set(value) - {'problem', 'condition', 'before', 'after', 'boundary'}:
        return ''
    if not {'problem', 'condition', 'before', 'after'} <= set(value):
        return ''
    fields = {}
    for name in ('problem', 'condition', 'before', 'after', 'boundary'):
        text = value.get(name, '')
        if not isinstance(text, str):
            return ''
        fields[name] = text.strip()
    if not fields['problem'] or not fields['condition']:
        return ''
    if fields['before'] == fields['after']:
        return ''
    if sum(map(len, fields.values())) > 800:
        return ''
    return json.dumps({k: v for k, v in fields.items() if v or k in {'before', 'after'}}, ensure_ascii=False)

def read_guidance() -> str:
    """Expose only directional v2 lessons, never local provenance or legacy claims."""
    import json
    import re
    entries = []
    for raw in re.findall('```prompt-repair-v2\\n([^\\n]+)\\n```', read_playbook()):
        try:
            entry = compact_entry(json.loads(raw))
        except (ValueError, TypeError):
            continue
        if entry and entry not in entries:
            entries.append(entry)
    return '\n'.join(entries)

def provenance_prefix(*, recorded_at: Optional[str]=None, before_video: str='', after_video: str='') -> str:
    lines = ['**出处**', f"{'- 写入时间：'}{recorded_at or _now_stamp()}"]
    before = str(before_video or '').strip()
    after = str(after_video or '').strip()
    if before:
        lines.append(f"{'- 改写前视频：`'}{before}`")
    if after:
        lines.append(f"{'- 改写后视频：`'}{after}`")
    return '\n'.join(lines) + '\n\n'

def append_block(block: str, path: Optional[Path]=None, *, before_video: str='', after_video: str='', recorded_at: Optional[str]=None) -> bool:
    text = (block or '').strip()
    if not text:
        return False
    text = provenance_prefix(recorded_at=recorded_at, before_video=before_video, after_video=after_video) + text
    p = playbook_path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        existing = read_playbook(p)
        if existing.strip():
            new_content = existing.rstrip() + _SEP + text + '\n'
        else:
            new_content = _HEADER + _SEP + text + '\n'
        p.write_text(new_content, encoding='utf-8')
        return True
    except OSError:
        return False
import hashlib
import time

def _tool_experience_retrieve(inputs: dict, ctx: 'tool_ext_ToolContext') -> str:
    from tools.registry import _compose_system as _host_compose_system
    from tools.memory.tool import read_guidance as read_playbook
    import json
    problem = inputs.get('problem_context')
    if not isinstance(problem, dict):
        return ''
    required = ('problem', 'condition', 'current_prompt')
    if any((not isinstance(problem.get(k), str) or not problem[k].strip() for k in required)):
        return ''
    playbook = read_playbook()
    if not playbook.strip():
        return ''
    entries = playbook.splitlines()
    user = '[CURRENT PROBLEM AND WORDING]\n' + json.dumps({k: problem[k].strip() for k in required}, ensure_ascii=False)
    user += '\n\n[INDEXED LESSONS — before -> after is the verified direction]\n'
    user += '\n'.join((f'{i}: {entry}' for i, entry in enumerate(entries)))
    system = _host_compose_system('', inputs.get('skill_text'))
    try:
        out = ctx.llm(system, user, model=inputs.get('model') or '', max_tokens=inputs.get('max_tokens', 400))
    except Exception as e:
        print(f"{'[vol][tool.experience-retrieve] 检索失败（本次不参考经验）：'}{type(e).__name__}: {str(e)[:120]}")
        return ''
    try:
        selection = json.loads(out or '')
    except (ValueError, TypeError):
        return ''
    if not isinstance(selection, dict) or set(selection) != {'index'}:
        return ''
    index = selection['index']
    if type(index) is not int or not 0 <= index < len(entries):
        return ''
    return entries[index]

def _tool_experience_record(inputs: dict, ctx: 'tool_ext_ToolContext') -> dict:
    from tools.memory.tool import compact_entry as _experience_bank_compact_entry
    from tools.registry import _compose_system as _host_compose_system
    import json
    from tools.memory.tool import read_guidance as read_playbook
    from tools.memory.tool import append_block
    evidence = inputs.get('repair_evidence')
    required = ('problem', 'condition', 'observed_improvement')
    if not isinstance(evidence, dict) or evidence.get('comparison_verified') is not True:
        return {'recorded': False, 'reason': 'verified_prompt_comparison_required'}
    if any((not isinstance(evidence.get(k), str) or not evidence[k].strip() for k in required)):
        return {'recorded': False, 'reason': 'incomplete_prompt_comparison'}
    if any((not isinstance(evidence.get(k), str) for k in ('before_prompt', 'after_prompt'))):
        return {'recorded': False, 'reason': 'prompt_excerpts_required'}
    before, after = (evidence[k].strip() for k in ('before_prompt', 'after_prompt'))
    if before == after:
        return {'recorded': False, 'reason': 'no_prompt_change'}
    if len(before) + len(after) > 600:
        return {'recorded': False, 'reason': 'use_local_prompt_excerpts'}
    facts = {k: evidence[k].strip() for k in required}
    facts.update(before_prompt=before, after_prompt=after)
    if isinstance(evidence.get('limits'), str) and evidence['limits'].strip():
        facts['limits'] = evidence['limits'].strip()
    before_video = str(inputs.get('before_video') or '').strip()
    after_video = str(inputs.get('after_video') or '').strip()
    existing = read_playbook()
    user = '[VERIFIED PROMPT COMPARISON]\n' + json.dumps(facts, ensure_ascii=False)
    user += '\n\n[EXISTING COMPACT EDITS — return empty for an equivalent lesson]\n' + existing
    system = _host_compose_system('', inputs.get('skill_text'))
    try:
        block = ctx.llm(system, user, model=inputs.get('model') or '', max_tokens=inputs.get('max_tokens', 600))
    except Exception as e:
        print(f"{'[vol][tool.experience-record] 归纳失败（本次不记录）：'}{type(e).__name__}: {str(e)[:120]}")
        return {'recorded': False}
    if not (block or '').strip():
        return {'recorded': False, 'reason': 'no_reusable_edit'}
    try:
        summary = json.loads(block)
        if not isinstance(summary, dict) or set(summary) - {'problem', 'condition', 'boundary'}:
            return {'recorded': False, 'reason': 'invalid_problem_summary'}
        entry = _experience_bank_compact_entry({**summary, 'before': before, 'after': after})
    except (ValueError, TypeError):
        entry = ''
    if not entry:
        return {'recorded': False, 'reason': 'invalid_compact_edit'}
    if entry in existing.splitlines():
        return {'recorded': False, 'reason': 'duplicate'}
    recorded = append_block('```prompt-repair-v2\n' + entry + '\n```', before_video=before_video, after_video=after_video)
    if recorded:
        print('[vol][tool.experience-record] 已沉淀一条跨片改写经验进 playbook')
    return {'recorded': recorded}
import threading
from dataclasses import field
from typing import Callable
from models.runtime import LLMFn as _llm_LLMFn
from models.runtime import default_llm as _llm_default_llm
from models.runtime import default_vlm as _llm_default_vlm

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
from dataclasses import dataclass as _human_stage_acceptance_dataclass
from dataclasses import field as _human_stage_acceptance_field


def _tool_world_state_retrieve(inputs, ctx):
    """Read continuity explicitly; the workflow forwards the returned context updates."""
    from pathlib import Path
    film = inputs.get('film')
    node_id = inputs.get('node_id') or inputs.get('shot_id')
    state = getattr(ctx, 'film_state', None)
    if film is None or not node_id:
        raise ValueError('memory.retrieve requires film and node_id or shot_id')
    match = next(((scene, shot) for scene in film.scenes for shot in scene.shots if shot.id == node_id), None)
    if match is None:
        raise ValueError('memory.retrieve cannot find the requested shot')
    scene, shot = match
    explicit = inputs.get('memory_bank_path')
    if not explicit and state is None:
        raise ValueError('memory.retrieve requires memory_bank_path or a film run context')
    path = Path(explicit) if explicit else Path(state.run_dir) / 'memory_bank.json'
    bank = MemoryBank(path)
    raw = inputs.get('location_references') or []
    references = [raw] if isinstance(raw, (str, Path)) else raw
    location = next((Path(p) for p in references if Path(p).is_file()), None)
    text = retrieve_world_state(bank, shot=shot, scene=scene, film=film, vlm=ctx.vlm,
                                model=inputs.get('model') or inputs.get('vlm_model'),
                                location_ref=location, skill_text=inputs.get('skill_text'))
    frames = collect_world_state_keyframes(bank, scene.id)
    return {'context_updates': {'world_state_context': text or None,
                                 'keyframe_references': frames}}
