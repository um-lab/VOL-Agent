"""Compile task dependencies and assemble factual task inputs."""
from __future__ import annotations
import json
import os
from pathlib import Path
from typing import Optional
from vol.program import Film as _model_Film
from tools.registry import ToolContext as _host_ToolContext
import hashlib
import re
import sys as _sys
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
from vol.program import Entity as _model_Entity
from vol.program import Shot as _model_Shot
from vol.program import Scene as _model_Scene
_PROJECT_ROOT_ORCH = _paths_PROJECT_ROOT
if str(_PROJECT_ROOT_ORCH) not in _sys.path:
    _sys.path.insert(0, str(_PROJECT_ROOT_ORCH))
_REVIEW_NODE_PREFIX = '__review__'

def _has_submitted_previs_candidate(output: Path) -> bool:
    from tools.registry import _ready as _host_ready
    output = Path(output)
    intent = output.with_suffix(output.suffix + '.fal_intent.json')
    return intent.is_file() or (_host_ready(output) and output.with_suffix('.previs_generation.source.json').is_file())


def _frozen_previs_candidate_prompt(output: Path) -> str:
    output = Path(output)
    prompt_file = output.with_suffix('.prompt.txt')
    if not prompt_file.is_file() or not prompt_file.read_text(encoding='utf-8').strip():
        raise RuntimeError('Submitted candidate has no recorded prompt; recover it before rewriting')
    prompt = prompt_file.read_text(encoding='utf-8').strip()
    intent = output.with_suffix(output.suffix + '.fal_intent.json')
    if intent.is_file():
        try:
            expected = json.loads(intent.read_text(encoding='utf-8'))['prompt_sha256']
        except (OSError, KeyError, ValueError, TypeError) as exc:
            raise RuntimeError('Submitted candidate intent is unreadable; do not resubmit') from exc
        if hashlib.sha256(prompt.encode('utf-8')).hexdigest() != expected:
            raise RuntimeError('Submitted candidate prompt changed; do not resubmit')
    return prompt

def _review_node_id(shot_id: str) -> str:
    return f'{_REVIEW_NODE_PREFIX}{shot_id}'

def _is_review_node(node_id: str) -> bool:
    return isinstance(node_id, str) and node_id.startswith(_REVIEW_NODE_PREFIX)

def _review_shot_id(node_id: str) -> str:
    return node_id[len(_REVIEW_NODE_PREFIX):] if _is_review_node(node_id) else node_id

def _num(v) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None

def _score_value(v) -> Optional[float]:
    if isinstance(v, dict):
        return _num(v.get('score'))
    return _num(v)

def _action_name(action) -> str:
    if isinstance(action, dict):
        return str(action.get('name') or '')
    return str(action or '')

def candidate_aggregate(cand: dict) -> Optional[float]:
    agg = _num((cand or {}).get('aggregate'))
    if agg is not None:
        return agg
    nums = [_score_value(v) for v in ((cand or {}).get('scores') or {}).values()]
    nums = [n for n in nums if n is not None]
    return sum(nums) / len(nums) if nums else None
_FIRST_FRAME_KEYS = ('first_frame', 'first_frame_out', 'follow_from_video', 'follow_last_frame')
_REVIEW_REWRITE_MAX_TOKENS = 32000

def _review_rewrite_max_tokens(*candidates) -> int:
    nums = [_REVIEW_REWRITE_MAX_TOKENS]
    for raw in candidates:
        try:
            n = int(raw)
        except (TypeError, ValueError):
            continue
        if n > 0:
            nums.append(n)
    return max(nums)

def drop_null_first_frame_keys(override: dict, *, locks_first: bool) -> dict:
    if not locks_first:
        return override
    out = dict(override or {})
    for k in _FIRST_FRAME_KEYS:
        if out.get(k) is None:
            out.pop(k, None)
    return out

def compose_review_rewrite_material(*, original_prompt: str='', failed_prompt: str='', beat: str='', last_report: Optional[dict]=None) -> str:
    orig = (original_prompt or '').strip()
    failed = (failed_prompt or '').strip()
    beat = (beat or '').strip()
    report = last_report or {}
    parts = ['[REVIEW REWRITE · PATCH MODE]', 'Use the ORIGINAL VIDEO PROMPT as the base and patch the FAILED PROMPT according to the REVIEW FEEDBACK.', 'Do not invent a new story, characters, costumes, time period, or coverage structure.', 'Preserve all essential content not explicitly flagged for change, including characters, costumes, props, action, eyelines, dialogue, first-frame locks, shot sizes and cut count.', 'Identity references lock only faces and hairstyles; do not replace the shot costume or props specified in the original with those in a reference image.', 'Output a complete video description suitable for the current model, retaining the necessary references, action timing, cinematography, art direction, performance and sound.']
    if beat:
        parts += ['', '[SHOT BEAT · CONTENT GROUND TRUTH]', beat]
    parts += ['', '[ORIGINAL VIDEO PROMPT · FIRST RENDER BASE; PRESERVE UNFLAGGED CONTENT]', orig or '(none)']
    if failed and failed != orig:
        parts += ['', '[FAILED PROMPT · PRODUCED THE REVIEWED VIDEO]', failed]
    else:
        parts += ['', '[FAILED PROMPT · PRODUCED THE REVIEWED VIDEO]', orig or '(none)', '(same as the original: the first render failed review)']
    parts += ['', '[REVIEW FEEDBACK]', _format_review_feedback(report)]
    return '\n'.join(parts).strip() + '\n'

def _format_review_feedback(report: dict) -> str:
    if not report:
        return '(none)'
    lines: list[str] = []
    flagged = report.get('flagged') or []
    if flagged:
        if isinstance(flagged, (list, tuple)):
            lines.append('flagged: ' + ', '.join((str(x) for x in flagged)))
        else:
            lines.append(f'flagged: {flagged}')
    attr = report.get('attribution')
    if attr:
        lines.append(f'attribution: {attr}')
    action = report.get('action')
    if isinstance(action, dict):
        name = action.get('name')
        reason = action.get('reason')
        hint = action.get('rewrite_hint') or ''
        if name:
            lines.append(f'action: {name}')
        if reason:
            lines.append(f'action.reason: {reason}')
        if hint:
            lines.append('rewrite_hint:')
            lines.append(str(hint).strip())
    else:
        if action:
            lines.append(f'action: {action}')
        hint = report.get('rewrite_hint') or ''
        if hint:
            lines.append('rewrite_hint:')
            lines.append(str(hint).strip())
    scores = report.get('scores') or {}
    if isinstance(scores, dict) and scores:
        lines.append('scores:')
        for key, val in scores.items():
            if isinstance(val, dict):
                score = val.get('score')
                reason = (val.get('reason') or '').strip()
                lines.append(f'- {key} ({score}): {reason}' if reason else f'- {key} ({score})')
            else:
                lines.append(f'- {key}: {val}')
    return '\n'.join(lines) if lines else '(none)'

def select_best_review_candidate(candidates, current_final=None, *, pass_score=8.0):
    """Compatibility validator: selection belongs to the review workflow and LLM."""
    if current_final and Path(current_final).is_file():
        return str(current_final)
    return None

def _build_roster(*, first: Optional[Path], identity: list[Path], location: list[Path], memory: list[Path], film: _model_Film) -> str:
    from vol.program import Scene as _model_Scene
    from models.capabilities import REFERENCE_ROLE_NOTES
    from models.capabilities import order_reference_images
    ordered = order_reference_images(first, None, list(identity), list(memory), list(location))
    id_by_path: dict[str, tuple] = {}
    for e in film.entities:
        if e.memory_image:
            id_by_path[str(Path(e.memory_image))] = (e, None)
        for st, p in (getattr(e, 'state_references', None) or {}).items():
            if p:
                id_by_path[str(Path(p))] = (e, st)
    loc_by_path: dict[str, _model_Scene] = {}
    for sc in film.scenes:
        if sc.anchor_image:
            loc_by_path[str(Path(sc.anchor_image))] = sc
    lines: list[str] = []
    for n, (p, role) in enumerate(ordered, start=1):
        if role == 'ref':
            hit = id_by_path.get(str(Path(p)))
            if hit is not None:
                ent, st = hit
                name_phrase = re.sub('[_\\-]+', ' ', ent.id).strip()
                if st:
                    st_phrase = re.sub('[_\\-]+', ' ', str(st)).strip()
                    st_desc = (getattr(ent, 'state_reference_desc', None) or {}).get(st, '')
                    extra = f' — appearance now: {st_desc}' if st_desc else ''
                    desc = f'identity reference for "{name_phrase}" (id `{ent.id}`) in state "{st_phrase}"{extra} — same person as the base identity, this state variant'
                else:
                    desc = f'identity reference for "{name_phrase}" (id `{ent.id}`) — appearance: {ent.description}'
            else:
                desc = REFERENCE_ROLE_NOTES.get(role, 'a strong reference image; treat it as visually authoritative.')
        elif role == 'location_ref':
            sc = loc_by_path.get(str(Path(p)))
            if sc is not None:
                name_phrase = re.sub('[_\\-]+', ' ', sc.id).strip()
                desc = f'''location reference for scene "{name_phrase}" (id `{sc.id}`) — setting: {(sc.setting or '')[:200]}'''
            else:
                desc = REFERENCE_ROLE_NOTES.get(role, 'a strong reference image; treat it as visually authoritative.')
        else:
            desc = REFERENCE_ROLE_NOTES.get(role, 'a strong reference image; treat it as visually authoritative.')
        lines.append(f'@image{n}: {desc}')
    return '\n'.join(lines)
_CJK_RUN = re.compile('[\\u4e00-\\u9fff]{2,}')
_LATIN_WORD = re.compile('[a-zA-Z]{4,}')

def _state_needles(key: str, desc: str) -> list[str]:
    needles: list[str] = []
    norm = re.sub('[_\\-]+', ' ', str(key or '')).strip().lower()
    if norm:
        needles.append(norm)
        needles.extend((t for t in norm.split() if len(t) >= 4))
    blob = (desc or '').strip().lower()
    if blob:
        needles.append(blob)
        for clause in re.split('[，。；、,;/]', blob):
            c = clause.strip()
            if len(c) >= 4:
                needles.append(c)
            c_nocolor = c.replace('色', '')
            if c_nocolor != c and len(c_nocolor) >= 3:
                needles.append(c_nocolor)
            for run in _CJK_RUN.findall(c):
                if len(run) >= 4:
                    needles.append(run)
                    needles.append(run[:4])
                elif len(run) >= 3:
                    needles.append(run)
            needles.extend((w.lower() for w in _LATIN_WORD.findall(c)))
    seen: set[str] = set()
    out: list[str] = []
    for n in needles:
        n = n.strip()
        if len(n) < 3 or n in seen:
            continue
        seen.add(n)
        out.append(n)
    return out

def _score_state_needles(key: str, desc: str, state_text: str) -> int:
    st = (state_text or '').strip().lower()
    if not st:
        return 0
    score = 0
    blob = (desc or '').strip().lower()
    if blob and len(st) >= 8 and (st in blob):
        score += len(st)
    for n in _state_needles(key, desc):
        if n in st:
            score += max(len(n), 3)
    return score

def _best_matching_state_key(*, keys, state_reference_desc: dict, states: dict, state_text: Optional[str]) -> Optional[str]:
    st = (state_text or '').strip()
    if not st:
        return None
    best_key = None
    best_score = 0
    for key in keys:
        desc = (state_reference_desc or {}).get(key) or (states or {}).get(key) or ''
        score = _score_state_needles(str(key), desc, st)
        if score > best_score:
            best_score = score
            best_key = key
    return best_key if best_score > 0 else None

def _pick_state_reference_from_stores(*, state_references: dict, base: Optional[str], state_reference_desc: dict, states: dict, state_text: Optional[str]) -> Optional[str]:
    from tools.registry import _ready as _host_ready
    refs = state_references or {}
    if not refs:
        return base
    st = (state_text or '').strip()
    if not st:
        return base
    hit_key = _best_matching_state_key(keys=list(refs.keys()), state_reference_desc=state_reference_desc or {}, states=states or {}, state_text=st)
    if hit_key is not None and _host_ready(Path(refs[hit_key])):
        return refs[hit_key]
    return base

def _pick_state_reference(entity: _model_Entity, state_text: Optional[str]) -> Optional[str]:
    return _pick_state_reference_from_stores(state_references=getattr(entity, 'state_references', None) or {}, base=entity.memory_image, state_reference_desc=getattr(entity, 'state_reference_desc', None) or {}, states=getattr(entity, 'states', None) or {}, state_text=state_text)

def _entity_state_catalog(entity: _model_Entity) -> dict[str, str]:
    catalog: dict[str, str] = {}
    for src in (getattr(entity, 'states', None) or {}, getattr(entity, 'state_reference_desc', None) or {}):
        for k, v in src.items():
            if k not in catalog or not catalog[k]:
                catalog[k] = (v or '').strip()
    for k in getattr(entity, 'state_references', None) or {}:
        catalog.setdefault(k, '')
    return catalog

def _shot_features_entity(shot: _model_Shot, entity: _model_Entity) -> bool:
    from vol.program import Entity as _model_Entity
    ents = shot.resolved_entities or shot.entities
    if not ents:
        return True
    for e in ents:
        if isinstance(e, _model_Entity) and e.id == entity.id:
            return True
        if isinstance(e, str) and e == entity.id:
            return True
    return False

def _appearance_haystack(shot: _model_Shot, entity_id: str) -> str:
    parts: list[str] = []
    est = getattr(shot, 'entity_state', None) or {}
    if isinstance(est, dict):
        parts.append(str(est.get(entity_id) or '').strip())
    parts.append((getattr(shot, 'beat', None) or '').strip())
    vp = (getattr(shot, 'video_prompt', None) or '').strip()
    beat = (getattr(shot, 'beat', None) or '').strip()
    if vp and vp != beat:
        parts.append(vp)
    return '\n'.join((p for p in parts if p))

def _rolling_appearance_state(film: _model_Film, shot: _model_Shot, entity: _model_Entity, memory_appearance: str='') -> str:
    from tools.authoring.photography import topo_order_shots as _photography_topo_order_shots
    catalog = _entity_state_catalog(entity)
    haystack_now = _appearance_haystack(shot, entity.id)
    last_desc = ''
    if catalog:
        try:
            order = _photography_topo_order_shots(film)
        except Exception:
            order = list(film.all_shots())
        for s in order:
            if not _shot_features_entity(s, entity):
                if s.id == shot.id:
                    break
                continue
            haystack = _appearance_haystack(s, entity.id)
            if s.id == shot.id:
                haystack_now = haystack
            key = _best_matching_state_key(keys=list(catalog.keys()), state_reference_desc=catalog, states=catalog, state_text=haystack)
            if key:
                last_desc = catalog.get(key) or str(key)
            if s.id == shot.id:
                break
    if last_desc:
        return last_desc
    mem = (memory_appearance or '').strip()
    if mem and catalog:
        key = _best_matching_state_key(keys=list(catalog.keys()), state_reference_desc=catalog, states=catalog, state_text=mem)
        if key:
            return catalog.get(key) or mem
        return mem
    return mem or haystack_now

def _state_text_for_pick(film: _model_Film, shot: _model_Shot, entity: _model_Entity, explicit: Optional[str], memory_appearance: Optional[str]=None) -> Optional[str]:
    rolled = _rolling_appearance_state(film, shot, entity, memory_appearance=memory_appearance or '')
    parts: list[str] = []
    seen: set[str] = set()
    for p in ((explicit or '').strip(), (memory_appearance or '').strip(), (rolled or '').strip()):
        if p and p not in seen:
            seen.add(p)
            parts.append(p)
    return '\n'.join(parts) or None

def _appearances_from_run(run_dir: Path, shot: _model_Shot, scene: _model_Scene, film: Optional[_model_Film]=None) -> dict[str, str]:
    from vol.program import Entity as _model_Entity
    from tools.authoring.photography import topo_order_shots as _photography_topo_order_shots
    bank_path = Path(run_dir) / 'memory_bank.json'
    if not bank_path.exists():
        return {}
    try:
        from tools.memory.tool import MemoryBank
        from tools.memory.tool import collect_entity_appearances
        bank = MemoryBank(bank_path)
        ents = [e for e in (shot.resolved_entities if shot.resolved_entities is not None else scene.entities) if isinstance(e, _model_Entity)]
        order = None
        if film is not None:
            try:
                order = [s.id for s in _photography_topo_order_shots(film)]
            except Exception:
                order = None
        return collect_entity_appearances(bank, ents, before_shot_id=shot.id, ordered_shot_ids=order)
    except Exception:
        return {}

def _entity_identity_refs(shot: _model_Shot, scene: _model_Scene, film: _model_Film, state_by_entity: Optional[dict]=None, appearance_by_entity: Optional[dict]=None) -> list[Path]:
    from vol.program import Cut as _model_Cut
    from vol.program import Entity as _model_Entity
    cut = next((e for e in shot.resolved_inputs or [] if isinstance(e, _model_Cut)), None)
    refs: list[Path] = []
    sbe = state_by_entity or {}
    apps = appearance_by_entity or {}

    def _add(p) -> None:
        from tools.registry import _ready as _host_ready
        if p and _host_ready(Path(p)) and (Path(p) not in refs):
            refs.append(Path(p))

    def _text(ent: _model_Entity) -> Optional[str]:
        return _state_text_for_pick(film, shot, ent, sbe.get(ent.id), memory_appearance=apps.get(ent.id))
    if cut and cut.ref:
        for item in cut.ref:
            if isinstance(item, _model_Entity):
                _add(_pick_state_reference(item, _text(item)))
            elif isinstance(item, str) and film.find_scene(item) is None:
                _add(item)
    else:
        for e in shot.resolved_entities if shot.resolved_entities is not None else scene.entities:
            if isinstance(e, _model_Entity):
                _add(_pick_state_reference(e, _text(e)))
    return refs
CONCAT_NODE_ID = '__concat__'

def _entity_primary_image(entity: _model_Entity, abs_artifacts: dict[str, Path]) -> Optional[Path]:
    """Identity path used as default out_path / task save hint.

    Declared-state entities no longer require a separate `image` slot; the
    first declared `state_image:<label>` is the identity sheet.
    """
    img = abs_artifacts.get('image')
    if img is not None:
        return img
    declared = getattr(entity, 'states', None) or {}
    for key in declared:
        p = abs_artifacts.get(f'state_image:{key}')
        if p is not None:
            return p
    for slot, p in abs_artifacts.items():
        if str(slot).startswith('state_image:') and p is not None:
            return p
    return None

def _fmt_entity_task(entity: _model_Entity, abs_image_path: Optional[Path]=None, artifacts: Optional[dict[str, Path]]=None) -> str:
    from tools.registry import _ready as _host_ready
    has_anchor = bool(entity.anchor_image and _host_ready(Path(entity.anchor_image)))
    anchor_note = 'An author-provided reference image is available for this entity.' if has_anchor else 'No author-provided reference image is available for this entity.'
    desc = (entity.description or '(no description provided)').strip()
    declared = getattr(entity, 'states', None) or {}
    if declared:
        n = len(declared)
        parts = [f'{k}={v!r}' if v else k for k, v in declared.items()]
        destinations = (artifacts or {}).items()
        save_note = ' Exact state image paths: ' + '; '.join((f"{slot} -> `{path}` ({('ready' if _host_ready(path) else 'pending')})" for slot, path in destinations if slot.startswith('state_image:'))) + '.'
        return f"Produce EXACTLY {n} identity-state sheets for character / key-prop node '{entity.id}' — no extra base `image` slot. Appearance (face/body lock only): {desc}. {anchor_note} Pre-declared appearance states — use these EXACT labels as `state_image:<label>` slots, do not invent synonyms: {', '.join(parts)}. The first state in story order is the identity sheet (no references). Later independent changes (wardrobe) reference the first state; progressive changes reference the previous state.{save_note}"
    save_note = ''
    if abs_image_path is not None:
        save_note = f' Save the final image to `{abs_image_path}` (use this exact path as the image-generation out_path).'
    return f"Produce the identity reference image (memory image) for character / key-prop node '{entity.id}'. Appearance: {desc}. {anchor_note}{save_note}"

def _fmt_scene_task(scene: _model_Scene, abs_image_path: Path, prior_locations: tuple[tuple[str, str, Path], ...]=(), *, blender_previs: bool=False) -> str:
    setting = (scene.setting or '(no setting provided)').strip()
    prior_note = ''
    if prior_locations:
        prior_note = ' Earlier completed location plates (use one only if this is the same physical layout): '
        prior_note += '; '.join((f'{scene_id}: {prior_setting[:180]} -> `{path}`' for scene_id, prior_setting, path in prior_locations))
        prior_note += '.'
    layout_note = 'location_reference_layout=single_overview; generate one recognizable three-quarter-view scene image with readable depth. No split panels or inset map; whitebox supplies staging and actual shot cameras.' if blender_previs else 'location_reference_layout=dual_panel; two views of the same place: left a filmable cinematic view, right a high-angle wide oblique layout view. Preserve shared landmarks and spatial relationships.'
    return f"Produce the location reference plate (an empty establishing shot, NOT a video) for scene node '{scene.id}'. Setting: {setting}. {prior_note} Save the final image to `{abs_image_path}` (use this exact path as the image-generation out_path). Location plates default to size 2048x1152 (call parameter; do not write the size into the prompt). {layout_note}"

def _fmt_shot_task(shot: _model_Shot, scene: _model_Scene, *, abs_video: Path, abs_first: Path, abs_last: Path, follow_target_id: Optional[str], blender_previs: bool=False, previs_initial_first_frame: bool=False, follow_tail_as_first_frame: bool=False) -> str:
    if follow_target_id:
        edge_note = f"This is a `follow` edge from '{follow_target_id}'. Use that selected finished video's actual last frame directly as this shot's first frame. Do not generate or edit another opening image, clear the inherited tail, or reset the camera/action. If this beat needs a new opening viewpoint or time jump, return it for an explicit cut edge instead of silently changing this follow during execution."
    else:
        edge_note = 'This is a `cut` edge shot. Visual cut: null all first-frame keys, do NOT pre-generate a still, do NOT use the previous last frame; render from identity/location refs + text.'
    if follow_target_id and follow_tail_as_first_frame:
        edge_note = f"This is an uninterrupted continuation of '{follow_target_id}'. Use its selected finished video's actual last frame directly as this segment's opening reference. Do not generate or edit another opening image, null first-frame inputs, introduce a cut, or reset camera position, direction, velocity or action phase. The reference is not a verified hard API frame lock; review the actual seam."
    duration = shot.resolved_duration or shot.duration or 8
    if blender_previs and previs_initial_first_frame and (not follow_target_id):
        edge_note = 'Use the enabled initial-previs opening strategy: after accepted whitebox, choose from the actual boundary, not scene similarity or graph-follow alone. Declare continuity.opening_transition as continue only for the same camera/time/action from the declared follow predecessor; then reuse its actual tail and skip opening image work. For a new angle/scale, time jump, fresh staging or uncertain boundary declare cut; prepare and review its native HD opening with previs-initial-first-frame, then finalize and submit the same approved anchor plus full whitebox. An image reference is not a hard API frame lock.'
    from tools.authoring.prompts import is_nested_design
    from tools.authoring.prompts import CONTRACT
    if is_nested_design(shot):
        from tools.authoring.prompts import merged_takes
        packet = {'shot_id': shot.id, 'scene': scene.setting, 'duration_s': duration, 'reference_entities': [{'id': e.id, 'description': e.description} for e in shot.resolved_entities or []], 'takes': merged_takes(shot)}
        if getattr(shot, 'generation_lead_in_s', 0):
            packet['generation_lead_in_s'] = shot.generation_lead_in_s
        return f"Render shot '{shot.id}' end-to-end and produce its final video clip. Scene: '{scene.id}'. Duration: {duration}s. {edge_note} " + ('Blender whitebox is ENABLED: choose video-previs-flow; translate the checked design, then finalize only after source review. ' if blender_previs else 'Use the checked design in the applicable registered video flow. ') + f'Save the video to `{abs_video}`, opening to `{abs_first}`, last frame to `{abs_last}`.\n' + CONTRACT + '\nELABORATE DESIGN (not a rendered video):\n' + json.dumps(packet, ensure_ascii=False)
    beat = (shot.beat or shot.video_prompt or '').strip()
    if getattr(shot, 'generation_lead_in_s', 0):
        lead = shot.generation_lead_in_s
        previs_note_lead = f' Generation-only context: 0–{lead:g}s is an authored establishing wide take; the narrative opening starts at {lead:g}s. Total generated duration={duration}s, delivered narrative duration={duration - lead:g}s. Concat removes exactly {lead:g}s with matching audio; retain the raw timeline in source and critic evidence. No indispensable action/dialogue/reveal occurs in the disposable prefix.'
        edge_note += previs_note_lead
    from tools.authoring.prompts import authored_beats
    beats = authored_beats(shot)
    content_block = ''
    if beat:
        coverage_instruction = 'RUN realizes the authored storyboard' if getattr(shot, 'cinematography', None) or beats or beat.startswith('画面描述：\n') else 'RUN writes cinematic coverage from this'
        content_block = f'\n\nShot beat (AUTHORITATIVE content — who does what, where they stand, how they move between positions; {coverage_instruction}, do not treat it as a finished video prompt):\n{beat}'
    previs_note = " Blender whitebox video reference is ENABLED for this shot. Choose video-previs-flow: write a planning prompt, plan/render the whitebox, then finalize the video prompt using the selected video model's writing skill and its reference labels before uploading the entire MP4. Reuse the location base scene; inherit an earlier state only when this shot has direct temporal or causal continuity. " if blender_previs else ''
    if getattr(shot, 'cinematography', None):
        from tools.authoring.prompts import authored_takes
        count = len(authored_takes(shot))
        count_label = 'ONE' if count == 1 else str(count)
        content_block += f'\n\nAUTHORITATIVE STORYBOARD: this segment realizes {count_label} authored camera take(s). Preserve each framing, focus, facing, movement, endpoints, sound and the declared internal cut times; do not add or collapse cuts. Blender implements and reviews these decisions.\n' + json.dumps(shot.cinematography, ensure_ascii=False)
    elif beats:
        content_block += f'\n\nThe {len(beats)} local beat labels are photographic units: map beat-1 -> Shot 1, beat-2 -> Shot 2, etc. Preserve their order and camera intent, derive compact execution timing, and keep actions within a beat continuous. Blender must realize exactly this coverage.'
    return f"Render shot '{shot.id}' end-to-end and produce its final video clip. Scene: '{scene.id}'. Duration: {duration}s. {edge_note} {previs_note}Save the final video to `{abs_video}`, its opening first frame to `{abs_first}`, and its last frame to `{abs_last}`.{content_block}"

def _fmt_concat_task(abs_video: Path, film: _model_Film) -> str:
    ids = [sh.id for sh in film.all_shots()]
    return f"Concatenate all rendered shot videos in the film's declaration order ({', '.join(ids)}) into the final complete film. Save the final film to `{abs_video}`."

def _is_material_fallback_candidate(candidate: dict) -> bool:
    """Legacy anchored reviews are fallback; an opt-in opening stays regular."""
    return bool(candidate.get('finished_first_frame')) and candidate.get('finished_first_frame_origin') != 'initial_previs'
from workflows.vol import review as _review
from typing import Any

def _task_rows(self):
    from workflows.vol.tasks import CONCAT_NODE_ID as _local_CONCAT_NODE_ID
    for entity in self.film.entities:
        artifacts = {f'state_image:{label}': f'entities/{entity.id}/state_{index}.png' for index, label in enumerate(entity.states or {}, start=1)}
        yield (entity.id, artifacts or {'image': f'entities/{entity.id}.png'})
    for scene in self.film.scenes:
        yield (scene.id, {'image': f'scenes/{scene.id}.png'})
    for shot in self.film.all_shots():
        base = f'shots/{shot.id}'
        yield (shot.id, {'video': f'{base}.mp4', 'first_frame': f'{base}_first.png', 'last_frame': f'{base}_last.png'})
    yield (_local_CONCAT_NODE_ID, {'video': 'film/final.mp4'})

def compile_tasks(self) -> None:
    """Use the validated Film to fill a resumable list of output paths."""
    from workflows.vol.tasks import _is_review_node as _local_is_review_node
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    source = self.run_dir / 'program.compiled.json'
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest() if source.is_file() else None
    target = self.run_dir / 'program.tasks.json'
    if target.is_file():
        previous = json.loads(target.read_text(encoding='utf-8'))
        if source_hash and previous.get('source_sha256') not in (None, source_hash):
            raise RuntimeError('The BUILD source script has changed; the old task list cannot be resumed. Start a new run.')
        if not self.state.plan_todo:
            self.state.plan_todo = [dict(row, status='pending') for row in previous.get('tasks', [])]
    for row in self.state.plan_todo:
        row.pop('plan', None)
    if not self.state.planning_done:
        existing = {row['node_id'] for row in self.state.plan_todo}
        self.state.plan_todo.extend(({'node_id': node_id, 'artifacts': artifacts, 'status': 'pending'} for node_id, artifacts in _task_rows(self) if node_id not in existing))
    _order_pending_static_plan(self)
    _validate_static_plan(self)
    self.state.planning_done = True
    self.state.save_todo()
    tasks = [{'node_id': row['node_id'], 'artifacts': row['artifacts']} for row in self.state.plan_todo if not _local_is_review_node(row['node_id'])]
    _state_io_write_json_atomic(target, {'version': 2, 'source_sha256': source_hash, 'tasks': tasks})

def _task_outputs_ready(self, item: dict) -> tuple[bool, list[str]]:
    from workflows.vol.tasks import CONCAT_NODE_ID as _local_CONCAT_NODE_ID
    from vol.program import Entity as _model_Entity
    from vol.program import Scene as _model_Scene
    from tools.registry import _ready as _host_ready
    node_id = item['node_id']
    node = self.film.find_entity(node_id) or self.film.find_scene(node_id)
    if node_id == _local_CONCAT_NODE_ID:
        required = ('video',)
    elif self.state._find_shot(node_id) is not None:
        required = ('video', 'first_frame', 'last_frame')
    elif isinstance(node, _model_Entity) and node.states:
        required = tuple((f'state_image:{label}' for label in node.states))
    else:
        required = ('image',)
    missing = [slot for slot in required if not _host_ready(Path(self.state.get(node_id, slot) or (self.state.get(node_id, 'final') if slot in ('image', 'video') else '') or ''))]
    if isinstance(node, _model_Entity) and getattr(self, 'blender_previs', False) and (not getattr(self, 'assets_only', False)) and (not missing):
        from tools.blender.assets import compatible_entity_asset
        from tools.blender.assets import is_voice_only_entity
        if not is_voice_only_entity(node) and (not compatible_entity_asset(node, run_dir=self.run_dir, model=getattr(self, 'llm_model', None) or 'gpt-6.1-sol')):
            missing.append('whitebox_asset')
    if isinstance(node, _model_Scene) and getattr(self, 'blender_previs', False) and (not getattr(self, 'assets_only', False)) and (not missing):
        from tools.blender.assets import compatible_scene_asset
        if not compatible_scene_asset(self.film, node, run_dir=self.run_dir, reference=self.state.get(node_id, 'image') or self.state.get(node_id, 'final')):
            missing.append('whitebox_asset')
    return (not missing, missing)

def _ensure_entity_whitebox(self, node_id: str) -> None:
    """A whitebox-enabled Entity task is complete only after its shared asset."""
    if getattr(self, 'assets_only', False) or not self.blender_previs or self.film.find_entity(node_id) is None:
        return
    from tools.blender.assets import is_voice_only_entity
    if is_voice_only_entity(self.film.find_entity(node_id)):
        return
    _ensure_whitebox_asset(self, node_id, 'entity')

def _ensure_scene_whitebox(self, node_id: str) -> None:
    """Finish a ready location task with a reusable actor-free Blender base."""
    if getattr(self, 'assets_only', False) or not self.blender_previs or self.film.find_scene(node_id) is None:
        return
    _ensure_whitebox_asset(self, node_id, 'scene')

def _ensure_whitebox_asset(self, node_id: str, kind: str) -> None:
    """Materialize only additional node outputs declared by its workflow skill."""
    from workflows.vol.executor import resolve_and_run
    from workflows.vol.planner import declared_json, default_workflow, condition
    from skills import load_skill
    selected = self.ctx.workflow_skills.get(kind) or default_workflow(kind)
    if not selected:
        return
    requirements = declared_json(load_skill(selected).body or '', 'vol-node-outputs') or []
    if not isinstance(requirements, list):
        raise ValueError('Node output dependencies must be an array')
    facts = {'film': self.film, 'node_id': node_id, 'run_dir': str(self.run_dir),
             'reference_image': self.state.get(node_id, 'image') or self.state.get(node_id, 'final'),
             'llm_model': self.llm_model, 'blender_previs': self.blender_previs,
             'assets_only': getattr(self, 'assets_only', False)}
    for requirement in requirements:
        if not condition(requirement.get('when'), facts) or ('unless' in requirement and condition(requirement['unless'], facts)):
            continue
        outputs = requirement.get('outputs')
        if not isinstance(outputs, dict) or not outputs or not requirement.get('workflow_stage'):
            raise ValueError('Node dependencies require a workflow stage and output mapping')
        if all(self.state.get(node_id, slot) and Path(self.state.get(node_id, slot)).is_file() for slot in outputs):
            continue
        asset = resolve_and_run('Materialize the declared outputs for ' + node_id,
                               tool_ctx=self.ctx, material=self.film,
                               context={**facts, 'workflow_stage': requirement['workflow_stage']})
        if not isinstance(asset, dict):
            raise ValueError('A node dependency must return its declared artifact paths')
        for slot, field in outputs.items():
            if field not in asset or not Path(asset[field]).is_file():
                raise ValueError('Missing declared node dependency output: ' + field)
            self.state.register(node_id, slot, Path(asset[field]))

def _order_pending_static_plan(self) -> None:
    """Honor the compiled graph while preserving the suggested order when possible."""
    from workflows.vol.tasks import CONCAT_NODE_ID as _local_CONCAT_NODE_ID
    from workflows.vol.tasks import _is_review_node as _local_is_review_node
    from vol.program import Follow as _model_Follow
    rows = self.state.plan_todo
    if any((row.get('status') != 'pending' or _local_is_review_node(row.get('node_id')) for row in rows)):
        return
    prerequisites = {entity.id: set() for entity in self.film.entities}
    prerequisites.update({scene.id: {entity.id for entity in scene.entities} for scene in self.film.scenes})
    for shot in self.film.all_shots():
        prerequisites[shot.id] = {shot.scene_id, *(entity.id for entity in shot.resolved_entities or ()), *(edge.target.id for edge in shot.resolved_inputs or () if isinstance(edge, _model_Follow) and edge.target is not None)}
    prerequisites[_local_CONCAT_NODE_ID] = set(prerequisites)
    pending = {row['node_id']: row for row in rows}
    if len(rows) != len(pending) or pending.keys() != prerequisites.keys():
        return
    ordered = []
    ready = set()
    while pending:
        node_id = next((key for key in pending if prerequisites[key] <= ready), None)
        if node_id is None:
            raise RuntimeError('BUILD task graph cannot be ordered: unresolved dependencies among ' + ', '.join(pending))
        ordered.append(pending.pop(node_id))
        ready.add(node_id)
    if ordered != rows:
        self.state.plan_todo[:] = ordered
        self.state.save_todo()

def _validate_static_plan(self) -> None:
    from workflows.vol.tasks import CONCAT_NODE_ID as _local_CONCAT_NODE_ID
    from workflows.vol.tasks import _is_review_node as _local_is_review_node
    from vol.program import Entity as _model_Entity
    from vol.program import Follow as _model_Follow
    from vol.program import Scene as _model_Scene
    from vol.program import Shot as _model_Shot
    tasks = [item for item in self.state.plan_todo if not _local_is_review_node(item.get('node_id'))]
    expected = {e.id for e in self.film.entities} | {s.id for s in self.film.scenes} | {s.id for s in self.film.all_shots()} | {_local_CONCAT_NODE_ID}
    ids = [item.get('node_id') for item in tasks]
    if len(ids) != len(set(ids)) or set(ids) != expected:
        raise RuntimeError(f"{'BUILD 任务清单与对象图不符：缺少='}{sorted(expected - set(ids))}{'，多出='}{sorted(set(ids) - expected)}")
    if ids[-1] != _local_CONCAT_NODE_ID:
        raise RuntimeError('The BUILD task list must end with __concat__')
    positions = {node_id: index for index, node_id in enumerate(ids)}
    used_paths: dict[str, str] = {}
    for item in tasks:
        node_id = item['node_id']
        artifacts = item.get('artifacts') or {}
        node = self.film.find_entity(node_id) or self.film.find_scene(node_id) or self.state._find_shot(node_id)
        if node_id == _local_CONCAT_NODE_ID or isinstance(node, _model_Shot):
            required = {'video'} if node_id == _local_CONCAT_NODE_ID else {'video', 'first_frame', 'last_frame'}
        elif isinstance(node, _model_Scene):
            required = {'image'}
        elif isinstance(node, _model_Entity):
            states = getattr(node, 'states', None) or {}
            required = {f'state_image:{label}' for label in states} if states else {'image'}
        else:
            raise RuntimeError(f"{'Unknown BUILD task node: '}{node_id}")
        if not required.issubset(artifacts):
            raise RuntimeError(f"BUILD {node_id}{' 缺少产物槽：'}{required - set(artifacts)}")
        for slot, rel in artifacts.items():
            self.state.resolve_relative_path(rel)
            prev = used_paths.get(rel)
            shared_scene = isinstance(node, _model_Scene) and slot == 'image' and (self.film.find_scene(prev or '') is not None)
            if prev and (not shared_scene):
                raise RuntimeError(f"{'Duplicate BUILD artifact path: '}{rel} ({prev}, {node_id})")
            used_paths[rel] = node_id
        if isinstance(node, _model_Scene):
            for ent in node.entities:
                if positions[ent.id] > positions[node_id]:
                    raise RuntimeError(f"BUILD {node_id}{' 排在角色 '}{ent.id}{' 前面'}")
        if isinstance(node, _model_Shot):
            if positions[node.scene_id] > positions[node_id]:
                raise RuntimeError(f"BUILD {node_id}{' 排在场景 '}{node.scene_id}{' 前面'}")
            for ent in node.resolved_entities or []:
                if positions[ent.id] > positions[node_id]:
                    raise RuntimeError(f"BUILD {node_id}{' 排在角色 '}{ent.id}{' 前面'}")
            for edge in node.resolved_inputs or []:
                if isinstance(edge, _model_Follow) and edge.target is not None:
                    if positions[edge.target.id] > positions[node_id]:
                        raise RuntimeError(f"{'BUILD follow 下游 '}{node_id}{' 排在上游 '}{edge.target.id}{' 前面'}")

def _compose_task_description(self, item: dict) -> tuple[str, dict]:
    from workflows.vol.tasks import CONCAT_NODE_ID as _local_CONCAT_NODE_ID
    from workflows.vol.tasks import _entity_primary_image as _local_entity_primary_image
    from workflows.vol.tasks import _fmt_concat_task as _local_fmt_concat_task
    from workflows.vol.tasks import _fmt_entity_task as _local_fmt_entity_task
    from workflows.vol.tasks import _fmt_scene_task as _local_fmt_scene_task
    from workflows.vol.tasks import _fmt_shot_task as _local_fmt_shot_task
    from vol.program import Follow as _model_Follow
    node_id = item['node_id']
    artifacts = item.get('artifacts') or {}
    abs_artifacts: dict[str, Path] = {slot: self.state.resolve_relative_path(rel) for slot, rel in artifacts.items()}
    if node_id == _local_CONCAT_NODE_ID:
        v = abs_artifacts.get('video')
        if v is None:
            raise ValueError(f"__concat__ item missing 'video' slot: {item!r}")
        return (_local_fmt_concat_task(v, self.film), abs_artifacts)
    ent = self.film.find_entity(node_id)
    if ent is not None:
        img = _local_entity_primary_image(ent, abs_artifacts)
        if img is None:
            raise ValueError(f"entity '{node_id}' item missing identity slot (`image` or `state_image:<label>`): {item!r}")
        return (_local_fmt_entity_task(ent, img, abs_artifacts), abs_artifacts)
    sc = self.film.find_scene(node_id)
    if sc is not None:
        img = abs_artifacts.get('image')
        if img is None:
            raise ValueError(f"scene '{node_id}' item missing 'image' slot: {item!r}")
        prior_locations = []
        for previous in self.film.scenes:
            if previous.id == sc.id:
                break
            prior_image = self.state.location_ref_for_scene(previous.id)
            if prior_image is not None and prior_image != img:
                prior_locations.append((previous.id, previous.setting or '', prior_image))
        return (_local_fmt_scene_task(sc, img, tuple(prior_locations), blender_previs=self.blender_previs), abs_artifacts)
    sh = self.state._find_shot(node_id)
    if sh is not None:
        scene = next((s for s in self.film.scenes if s.id == sh.scene_id), None)
        if scene is None:
            raise ValueError(f"""shot '{node_id}{"' 的 scene 找不到: scene_id="}{sh.scene_id!r}""")
        v = abs_artifacts.get('video')
        f = abs_artifacts.get('first_frame')
        lp = abs_artifacts.get('last_frame')
        if v is None or f is None or lp is None:
            raise ValueError(f"shot '{node_id}' item missing required slots (video/first_frame/last_frame), got: {list(artifacts.keys())}")
        tgt_id = None
        for edge in sh.resolved_inputs or []:
            if isinstance(edge, _model_Follow) and edge.target is not None:
                tgt_id = edge.target.id
                break
        return (_local_fmt_shot_task(sh, scene, abs_video=v, abs_first=f, abs_last=lp, follow_target_id=tgt_id, blender_previs=self.blender_previs, previs_initial_first_frame=_initial_first_frame_for(self, sh), follow_tail_as_first_frame=_shot_opening_policy(self, sh).get('follow_tail_as_first_frame', False)), abs_artifacts)
    raise ValueError(f"{'todo 里的 node_id='}{node_id!r}{' 在对象图里找不到对应节点（既不是 entity/scene/shot，也不是保留字 '}{_local_CONCAT_NODE_ID!r}）")

def _shot_opening_policy(self, shot: _model_Shot) -> dict:
    from vol.context import apply_contract
    policy = apply_contract({'node_id': shot.id, 'previs_initial_first_frame': getattr(self, 'previs_initial_first_frame', False)})
    if self._follow_target(shot) is not None:
        policy.update(follow_tail_as_first_frame=True, previs_initial_first_frame=False)
    return policy

def _initial_first_frame_for(self, shot: _model_Shot) -> bool:
    """An explicitly continued take inherits its opening instead of repainting it."""
    policy = _shot_opening_policy(self, shot)
    return bool(policy.get('previs_initial_first_frame') and (not (policy.get('follow_tail_as_first_frame') and self._follow_target(shot) is not None)))

def _shared_context_for(self, item: dict, abs_artifacts: dict[str, Path]) -> dict:
    from workflows.vol.tasks import CONCAT_NODE_ID as _local_CONCAT_NODE_ID
    from workflows.vol.tasks import _entity_primary_image as _local_entity_primary_image
    from vol.artifacts import FINAL_KEY as _artifact_store_FINAL_KEY
    from tools.registry import _ready as _host_ready
    from tools.blender.delivery import first_frame_image_model
    base = {'w': self.w, 'h': self.h, 'ratio': self.ratio, 'resolution': self.resolution, 'fps': self.fps, 'image_model': self.image_model, 'video_model': self.video_model, 'llm_model': self.llm_model, 'vlm_model': self.vlm_model, 'final_artifact_key': _artifact_store_FINAL_KEY, 'candidate_key_prefix': 'candidate', 'film': self.film, 'style_reference_videos': list(self.style_reference_videos), 'selected_styles': list(self.selected_styles), 'blender_previs': self.blender_previs, 'blender_mcp_host': self.blender_mcp_host, 'blender_mcp_port': self.blender_mcp_port, 'previs_initial_first_frame': getattr(self, 'previs_initial_first_frame', False), 'blender_llm_model': self.llm_model, 'planning_model': self.llm_model, 'entity_previs_model': self.llm_model, 'blender_vlm_model': self.vlm_model, 'first_frame_image_model': first_frame_image_model({})}
    node_id = item['node_id']
    base['node_id'] = node_id
    if node_id == _local_CONCAT_NODE_ID:
        base['out_path'] = str(abs_artifacts['video'])
        base['final_path'] = str(abs_artifacts['video'])
        base.update(workflow_stage='concat')
        return base
    ent = self.film.find_entity(node_id)
    if ent is not None:
        base['workflow_stage'] = 'entity'
        img = _local_entity_primary_image(ent, abs_artifacts)
        if img is None:
            raise ValueError(f"entity '{node_id}' item missing identity slot (`image` or `state_image:<label>`): {item!r}")
        base['out_path'] = str(img)
        base['final_path'] = str(img)
        base['work_dir'] = str(img.parent / f'{img.stem}_work')
        base['base_material'] = f"Identity reference image for {ent.id}. Appearance: {ent.description or '(no description provided)'}."
        if ent.states:
            base['base_material'] += ' Declared appearance states: ' + '; '.join((f'{label}: {description}' for label, description in ent.states.items()))
        if ent.anchor_image and _host_ready(Path(ent.anchor_image)):
            base['reference_image'] = Path(ent.anchor_image)
        return base
    sc = self.film.find_scene(node_id)
    if sc is not None:
        base['workflow_stage'] = 'scene'
        img = abs_artifacts['image']
        base['out_path'] = str(img)
        base['final_path'] = str(img)
        base['work_dir'] = str(img.parent / f'{img.stem}_work')
        base['base_material'] = f"Location reference plate for scene {sc.id}. Setting: {sc.setting or '(no setting provided)'}. Keep the location empty of people. " + ('location_reference_layout=single_overview; one three-quarter-view scene image with readable depth; whitebox supplies spatial structure. No split panels or inset map.' if self.blender_previs else 'location_reference_layout=dual_panel; left cinematic view and right high-angle wide oblique layout of the same place.')
        base['location_reference_layout'] = 'single_overview' if self.blender_previs else 'dual_panel'
        from models.settings import LOCATION_IMAGE_SIZE
        base['size'] = LOCATION_IMAGE_SIZE
        if sc.anchor_image and _host_ready(Path(sc.anchor_image)):
            base['reference_image'] = Path(sc.anchor_image)
        return base
    sh = self.state._find_shot(node_id)
    if sh is not None:
        base['workflow_stage'] = 'shot'
        base['dedicated_shot_review'] = True
        scene = next((s for s in self.film.scenes if s.id == sh.scene_id), None)
        if scene is not None:
            base.update(_shot_shared_inputs(self, sh, scene, abs_artifacts))
        from tools.blender.first_frame import resolve_opening_inputs
        return resolve_opening_inputs(base)
    return base

def _shot_shared_inputs(self, shot: _model_Shot, scene: _model_Scene, abs_artifacts: dict[str, Path]) -> dict:
    from workflows.vol.tasks import _appearances_from_run as _local_appearances_from_run
    from workflows.vol.tasks import _build_roster as _local_build_roster
    from workflows.vol.tasks import _entity_identity_refs as _local_entity_identity_refs
    tgt = self._follow_target(shot)
    shot_model = self.video_model if self.blender_previs else shot.resolved_video_model or (self.follow_video_model if tgt is not None else self.video_model)
    from models.capabilities import supports_reference_image
    follow_can_use_refs = tgt is not None and supports_reference_image(shot_model) and (not shot_model.startswith('veo'))
    if tgt is not None and (not follow_can_use_refs) and (not self.blender_previs):
        identity, location, memory = ([], [], [])
    else:
        apps = _local_appearances_from_run(self.run_dir, shot, scene, film=self.film)
        identity = _local_entity_identity_refs(shot, scene, self.film, state_by_entity=shot.entity_state or None, appearance_by_entity=apps)
        loc_ref = self.state.location_ref_for_scene(scene.id)
        location = [loc_ref] if loc_ref is not None else []
        memory = []
    roster = _local_build_roster(first=None, identity=identity, location=location, memory=memory, film=self.film)
    selected_refs = {str(Path(path)) for path in identity}
    entity_reference_bindings = [{'entity_id': entity.id, 'state': state, 'image': str(Path(path))} for entity in self.film.entities for state, path in [(None, entity.memory_image), *((name, image) for name, image in (entity.state_references or {}).items())] if path and str(Path(path)) in selected_refs]
    follow_from_video = None
    if tgt is not None:
        v = self.state.follow_target_video(shot.id)
        follow_from_video = str(v) if v is not None else None
    from models.capabilities import model_features
    features = model_features(shot_model)
    base_prompt = self._compose_video_base(shot)
    video_abs = abs_artifacts['video']
    first_abs = abs_artifacts['first_frame']
    last_abs = abs_artifacts['last_frame']
    from tools.blender.continuity import follow_preview_inputs
    preview_follow = follow_preview_inputs(self, tgt)
    initial_opening = _initial_first_frame_for(self, shot)
    return {'video_prompt_format': features.get('prompt_format'), 'out_path': str(video_abs), 'last_frame_out': str(last_abs), 'final_path': str(video_abs), 'work_dir': str(video_abs.parent / f'{shot.id}_work'), 'first_frame_out': str(first_abs), 'follow_last_frame': str(tgt.last_frame) if tgt is not None and tgt.last_frame else None, 'duration': shot.resolved_duration or 8, 'generation_lead_in_s': getattr(shot, 'generation_lead_in_s', 0), 'model': shot_model, 'fallback_model': None, 'configured_video_model': self.video_model if self.blender_previs else None, 'references': identity, 'location_references': location, 'entity_reference_bindings': entity_reference_bindings, 'memory_references': memory, 'keyframe_references': [], 'film': self.film, 'roster': roster, 'reference_image': location[0] if location else None, 'world_state_context': None, 'memory_bank_path': str(self.run_dir / 'memory_bank.json'), 'follow_from_video': follow_from_video, 'follow_target_id': tgt.id if tgt is not None else None, 'base_material': base_prompt, 'previs_initial_first_frame': initial_opening, 'h3_video_prompt': features.get('prompt_format') == 'h3' or initial_opening, 'follow_tail_as_first_frame': _shot_opening_policy(self, shot).get('follow_tail_as_first_frame', False), **preview_follow}

def _record_artifacts(self, item: dict, abs_artifacts: dict[str, Path], res: Any, context: Optional[dict]=None) -> Optional[_model_Shot]:
    from workflows.vol.tasks import CONCAT_NODE_ID as _local_CONCAT_NODE_ID
    from vol.program import Shot as _model_Shot
    from tools.registry import VideoDelivery as _host_VideoDelivery
    from tools.registry import _ready as _host_ready
    node_id = item['node_id']
    if node_id == _local_CONCAT_NODE_ID:
        v = abs_artifacts.get('video')
        if v is not None and _host_ready(v):
            self.state.register(node_id, 'video', v)
        return None
    final_reported = _adopt_store_final(self, node_id, context)
    if final_reported is not None:
        return final_reported
    produced: dict[str, Path] = {}
    if isinstance(res, _host_VideoDelivery):
        if res.video and _host_ready(Path(res.video)):
            produced['video'] = Path(res.video)
        if res.last_frame and _host_ready(Path(res.last_frame)):
            produced['last_frame'] = Path(res.last_frame)
    elif isinstance(res, Path) and _host_ready(res):
        produced['final'] = res
    elif isinstance(res, str) and res.strip():
        p = Path(res.strip())
        if _host_ready(p):
            produced['final'] = p
    elif hasattr(res, 'reference_image'):
        ref = getattr(res, 'reference_image', None)
        if isinstance(ref, Path) and _host_ready(ref):
            produced['final'] = ref
    for _, p in produced.items():
        if not self.state.within_sandbox(p):
            raise RuntimeError(f"{'orchestrator: tool 落盘路径越出 run_dir 沙箱：'}{p}{' 不在 '}{self.run_dir}{' 之内'}")
    shot_reported: Optional[_model_Shot] = None
    for slot, abs_p in abs_artifacts.items():
        if _host_ready(abs_p):
            self.state.register(node_id, slot, abs_p)
            if slot == 'video':
                sh = self.state._find_shot(node_id)
                if sh is not None:
                    shot_reported = sh
    if not any((_host_ready(p) for p in abs_artifacts.values())):
        for slot, p in produced.items():
            self.state.register(node_id, slot, p)
            if slot == 'video':
                sh = self.state._find_shot(node_id)
                if sh is not None:
                    shot_reported = sh
    return shot_reported

def _adopt_store_final(self, node_id: str, context: Optional[dict]) -> Optional[_model_Shot]:
    from vol.artifacts import ArtifactStore as _artifact_store_ArtifactStore
    from tools.registry import _ready as _host_ready
    if not context:
        return None
    scope = context.get('work_dir')
    if not scope:
        return None
    try:
        store = _artifact_store_ArtifactStore(Path(scope))
    except Exception:
        return None
    rec = store.final()
    if rec is None or not rec.data_path:
        return None
    p = Path(rec.data_path)
    if not _host_ready(p):
        return None
    if not self.state.within_sandbox(p):
        raise RuntimeError(f"{'orchestrator: artifact store final 落盘路径越出 run_dir 沙箱：'}{p}{' 不在 '}{self.run_dir}{' 之内'}")
    self.state.register(node_id, 'final', p)
    print(f"{'[vol][orch] 采信 artifact store final: node='}{node_id!r} -> {p}")
    sh = self.state._find_shot(node_id)
    return sh
