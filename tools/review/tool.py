"""Tool tool implementation."""
from __future__ import annotations
import json
import re
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any
from typing import Optional
import sys as _sys
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
_PROJECT_ROOT = _paths_PROJECT_ROOT
if str(_PROJECT_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_PROJECT_ROOT))
_NON_SCORE_KEYS = frozenset({'issues', 'reasoning', 'action', 'attribution', 'director_style_review', 'performance_review'})
_VALID_ACTIONS = frozenset({'accept', 're_gen', 'prompt_rewrite'})
_VALID_ATTRIBUTIONS = frozenset({'acceptable', 'generation', 'prompt'})
DEFAULT_ASSESSMENT_MAX_TOKENS = 8196
_SUMMARY_SCORE_KEYS = frozenset({'overall'})
_MAX_STYLE_REF_VIDEOS = 3
_MAX_STYLE_REF_FRAMES = 8
_STYLE_SKILL_NAME_RE = re.compile('^name:\\s*(style-(?!craft)[A-Za-z0-9_-]+)\\s*$', re.M)
_SKILL_NAME_IN_BODY_RE = re.compile('^name:\\s*([A-Za-z0-9_-]+)\\s*$', re.M)

def _mounted_style_names(system_prompt: str, skill_names: Optional[list[str]]=None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def _add(name: str) -> None:
        n = (name or '').strip()
        if not n or n in seen:
            return
        if n.startswith('style-') and (not n.startswith('style-craft')):
            seen.add(n)
            out.append(n)
    for n in skill_names or []:
        _add(n)
    for m in _STYLE_SKILL_NAME_RE.finditer(system_prompt or ''):
        _add(m.group(1))
    return out

def _as_str_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        s = str(raw).strip()
        if s.startswith('[') and s.endswith(']'):
            s = s[1:-1]
        items = s.split(',')
    out: list[str] = []
    for x in items:
        n = str(x).strip().strip('"\'')
        if n:
            out.append(n)
    return out

def skill_names_from_text(system_prompt: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for m in _SKILL_NAME_IN_BODY_RE.finditer(system_prompt or ''):
        n = m.group(1)
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out

def collect_critic_dimensions(skill_names: Optional[list[str]]=None, system_prompt: str='') -> list[tuple[str, str]]:
    from skills import load_skill as load_skill
    names = [n for n in skill_names or [] if n]
    if not names:
        names = skill_names_from_text(system_prompt)
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    from skills import load_skill
    for name in names:
        dims: list[str] = []
        try:
            sk = load_skill(name)
            dims = _as_str_list((sk.config or {}).get('critic_dimensions'))
        except KeyError:
            pass
        if not dims and name.startswith('style-') and (not name.startswith('style-craft')):
            dims = ['director_style']
        for dim in dims:
            if dim and dim not in seen:
                seen.add(dim)
                out.append((dim, name))
    return out

def _union_preamble(skill_names: list[str], dims: list[tuple[str, str]]) -> str:
    skills = ', '.join(skill_names) or '(none)'
    lines = ['[MOUNTED SKILL UNION — dimensions ADD; they do not replace each other]', f'Mounted skills: {skills}', 'Skill A scoring ABC + skill B scoring DEF = this review MUST score ABCDEF. Keys add; they never replace.', "Each mounted skill contributes the score keys it declares. You MUST score EVERY key listed below with an integer 1–10. Do not omit a listed key. Do not set a listed key to null (null is allowed ONLY when that key's owning skill text explicitly permits it for missing evidence on THIS clip, e.g. continuity_temporal when no previous clip is in the media list).", 'Diagnose every owned key: if a key is weak, add an issues[] row with dimension=<that key>, evidence, and a concrete suggestion (what to change in the video_prompt).', "rewrite_hint MUST include a prompt fix for EVERY dimension that has an issue — do not drop one skill's findings because another skill found a bigger problem. Write one short paragraph (or bullet) per issued key."]
    if not dims:
        lines.append("No critic_dimensions declared on mounted skills; follow each skill body's own output contract.")
        return '\n'.join(lines)
    lines.append('Required keys:')
    for dim, owner in dims:
        extra = ''
        if dim == 'director_style':
            extra = " — compare the CLIP UNDER REVIEW against the style reference video + this skill's guide; never null."
        lines.append(f'  - {dim}  (from {owner}){extra}')
    lines.append('Also output overall (1–10), attribution, and action.')
    return '\n'.join(lines)
from vol.paths import TOOLS_ROOT as _paths_TOOLS_ROOT
_FALLBACK_SYSTEM = (_paths_PROJECT_ROOT / 'skills/prompts' / 'critic_fallback.txt').read_text(encoding='utf-8').strip()

@dataclass
class CriticConfig:
    skill_names: tuple[str, ...] = ()
    n_sample_frames: int = 6
    max_history_refs: int = 4
    flag_threshold: float = 6.0
    verbose: bool = True

@dataclass
class CriticContext:
    seg_id: str
    scene_description: str
    shot_beat: str
    video_prompt: str
    video: Optional[Path] = None
    begin_frame: Optional[Path] = None
    end_frame: Optional[Path] = None
    prev_video: Optional[Path] = None
    prev_end_frame: Optional[Path] = None
    prev_scene_description: str = ''
    history_frames: list[Path] = field(default_factory=list)
    history_notes: str = ''
    location_ref: Optional[Path] = None
    source_video: Optional[Path] = None
    character_refs: list[Path] = field(default_factory=list)
    finished_first_frame: Optional[Path] = None
    scene_understanding_text: str = ''
    motion_boundary_evidence: dict = field(default_factory=dict)
    candidate_transition_evidence: dict = field(default_factory=dict)
    assessment_feedback: str = ''
    director_reference_evidence: dict = field(default_factory=dict)
    director_visual_selection: dict = field(default_factory=dict)
    brief_event_evidence: list = field(default_factory=list)
    performance_contract: dict = field(default_factory=dict)
    review_observations: dict = field(default_factory=dict)
    prior_states_text: str = ''
    current_states_text: str = ''
    style_ref_videos: list[Path] = field(default_factory=list)
    style_ref_frames: list[Path] = field(default_factory=list)

@dataclass
class CriticReport:
    seg_id: str
    scores: dict[str, Any] = field(default_factory=dict)
    issues: list[dict] = field(default_factory=list)
    reasoning: str = ''
    flagged: list[str] = field(default_factory=list)
    aggregate: Optional[float] = None
    attribution: str = ''
    action: dict = field(default_factory=dict)
    context_used: dict = field(default_factory=dict)
    skills_used: list[str] = field(default_factory=list)
    required_keys: list[str] = field(default_factory=list)
    current_states_text: str = ''
    system_prompt_used: str = ''
    user_prompt: str = ''
    raw_response: str = ''
    appearance_review: dict = field(default_factory=dict)

    @property
    def action_name(self) -> str:
        schema = self.context_used.get('response_schema')
        if isinstance(schema, dict) and schema.get('complete') is not True:
            return 'unverified'
        return str((self.action or {}).get('name') or 'accept')

    @property
    def rewrite_hint(self) -> str:
        return str((self.action or {}).get('rewrite_hint') or '')

    def to_dict(self) -> dict:
        return asdict(self)

def _history_listing(entries) -> str:
    return '\n'.join((f'- scene={e.scene_id} shot={e.shot_id} category={e.category}: {e.reason}' for e in entries))

def _resolved(p) -> str:
    return str(Path(p).resolve()) if p else ''

def _motion_image_caption(ctx: CriticContext, path) -> str:
    for cut in ctx.candidate_transition_evidence.get('cuts', []):
        own_frames = [f for f in cut['frames'] if _resolved(f['path']) == _resolved(path)]
        if own_frames:
            return 'CANDIDATE native decoded frame at actual visual-change boundary ' + cut['cut_id'] + '; ' + ', '.join((f"{f['role']} PTS={f['time_s']:.6f}s frame={f['frame_index']}" for f in own_frames)) + '; candidate_SHA256=' + ctx.candidate_transition_evidence['film_sha256'] + '; one state sample, not certification of intervening motion or a defect.'
        if _resolved(cut['board']['path']) == _resolved(path):
            return 'CANDIDATE actual visual-change boundary ' + cut['cut_id'] + f" at decoded PTS {cut['time_s']:.6f}s; " + 'BEFORE/AFTER frame PTS=' + ','.join((f"{f['time_s']:.6f}" for f in cut['frames'])) + '; candidate_SHA256=' + ctx.candidate_transition_evidence['film_sha256'] + '; detector candidate, not automatic defect or exhaustive cut proof. ' + 'Observe the full native clip to distinguish cut/motion and action continuity.'
    for record in ctx.brief_event_evidence:
        for frame in record['frames']:
            if _resolved(frame.get('archive_png') or frame.get('image_path')) == _resolved(path):
                return record['role'] + '; event=' + str(record['event']['id']) + f"; actual relative PTS={frame['relative_pts_s']:.6f}s; frame={frame['frame_number_1_based']}" + '; video_SHA256=' + record['video_sha256'] + '; ' + record['limits']
    rows = [row for row in ctx.motion_boundary_evidence.get('frames', []) if _resolved(row['image_path']) == _resolved(path)]
    labels = []
    for row in rows:
        labels.append(f"{row['sampling_label']}; boundary={row['boundary']}, source_cut_time={row['source_cut_time_s']:.6f}s, source_offset={row['source_frame_offset']}, decoded_frame={row['frame_number_1_based']} (1-based), PTS={row['pts_s']:.6f}s, relative_PTS={row['relative_pts_s']:.6f}s, target_delta={row['target_delta_s']:+.6f}s, dimensions={row['width']}x{row['height']}, input_SHA256={row['input_sha256']}, image_SHA256={row['image_sha256']}")
    return ' | '.join(labels)

def _ready_style_videos(paths) -> list[Path]:
    from tools.registry import _ready as _renderer_ready
    out: list[Path] = []
    seen: set[str] = set()
    for p in paths or []:
        if not p:
            continue
        q = Path(p)
        if not _renderer_ready(q):
            continue
        s = _resolved(q)
        if s in seen:
            continue
        seen.add(s)
        out.append(q)
        if len(out) >= _MAX_STYLE_REF_VIDEOS:
            break
    return out

def _classify_video(ctx: CriticContext, v) -> str:
    rp = _resolved(v)
    if ctx.prev_video and rp == _resolved(ctx.prev_video):
        return 'prev'
    if ctx.video and rp == _resolved(ctx.video):
        return 'clip'
    if ctx.source_video and rp == _resolved(ctx.source_video):
        return 'source'
    for s in ctx.style_ref_videos or []:
        if rp == _resolved(s):
            return 'style'
    return 'other'
from vol.program import Film as _model_Film
from vol.program import Scene as _model_Scene
from vol.program import Shot as _model_Shot
from tools.memory.tool import MemoryBank as _memory_MemoryBank

def gather_context(shot: _model_Shot, scene: _model_Scene, film: _model_Film, work_dir: Path, *, bank: Optional[_memory_MemoryBank]=None, location_ref: Optional[Path]=None, cfg: Optional[CriticConfig]=None, style_reference_videos: Optional[list]=None) -> CriticContext:
    from tools.authoring.prompts import _compose_video_prompt as _renderer_compose_video_prompt
    from vol.program import follow_target as _renderer_follow_target
    from tools.registry import _ready as _renderer_ready
    cfg = cfg or CriticConfig()
    wd = Path(work_dir)

    def _pick(field_val, fallback: Path) -> Optional[Path]:
        from tools.registry import _ready as _renderer_ready
        if field_val:
            p = Path(field_val)
            if _renderer_ready(p):
                return p
        return fallback if _renderer_ready(fallback) else None
    video = _pick(shot.video, wd / f'{shot.id}.mp4')
    begin = _pick(shot.first_frame, wd / f'{shot.id}_first.png')
    end = _pick(shot.last_frame, wd / f'{shot.id}_last.png')
    ctx = CriticContext(seg_id=shot.id, scene_description=scene.setting or '', shot_beat=shot.beat or '', video_prompt=_renderer_compose_video_prompt(shot), video=video, begin_frame=begin, end_frame=end)
    tgt = _renderer_follow_target(shot)
    if tgt is not None:
        pv = _pick(tgt.video, wd / f'{tgt.id}.mp4')
        pe = _pick(tgt.last_frame, wd / f'{tgt.id}_last.png')
        ctx.prev_video = pv
        ctx.prev_end_frame = pe
        tsc = next((sc for sc in film.scenes if sc.id == tgt.scene_id), None)
        ctx.prev_scene_description = (tsc.setting if tsc else '') or ''
    if bank is not None:
        related_ids = [scene.id]
        related_ids += list(getattr(scene, 'depends_on', []) or [])
        ff = getattr(scene, 'follow_from', None)
        if ff:
            related_ids.append(ff)
        seen: set[str] = set()
        picked = []
        for sid in related_ids:
            for e in bank.by_scene(sid):
                if e.shot_id == shot.id or e.category == 'location_ref':
                    continue
                if e.id in seen or not _renderer_ready(Path(e.frame_path)):
                    continue
                seen.add(e.id)
                picked.append(e)
        picked = picked[-cfg.max_history_refs:]
        ctx.history_frames = [Path(e.frame_path) for e in picked]
        ctx.history_notes = _history_listing(picked)
    if location_ref is not None and _renderer_ready(Path(location_ref)):
        ctx.location_ref = Path(location_ref)
    ctx.style_ref_videos = _ready_style_videos(style_reference_videos)
    return ctx

def _build_user_prompt(ctx: CriticContext, videos=None, images=None, dim_union: Optional[list[tuple[str, str]]]=None) -> str:
    videos = list(videos or [])
    images = list(images or [])
    _cur_name = Path(ctx.video).name if ctx.video else '(见下方抽帧)'
    manifest = ['[Media manifest — READ FIRST: 输入严格按此顺序到达]', '']
    if videos:
        for i, v in enumerate(videos):
            n = i + 1
            role = _classify_video(ctx, v)
            name = Path(v).name
            if role == 'prev':
                manifest.append(f"""  VIDEO {n}{'（第 '}{n}{' 个视频）: 上一连续 shot —— 时间锚，【不要评它的画质/构图】， filename='}{name}{"。 但你必须先为它建立【逐主体末态快照】：①站位(世界坐标，如'王座前方高台台阶区'，严禁'画面左/右侧'等画面相对表述) ②姿态(跪/站/蹲) ③朝向(面朝哪个地标) ④最终动作(结尾正做/刚完成的动作)，并核对「被审镜」的起始是否逐主体、逐项一致：任何差异（例如某主体上镜结尾面朝王座、本镜开头却侧对王座/身体转约90° 且无画面内转身过渡；或站位在世界坐标层面真实瞬移）都是 continuity_temporal HIGH 缺陷，必须点名指出——这是最易漏判的项，务必逐主体比对。注意：仅因机位变化导致的画面左右翻转不算跳变。"}""")
            elif role == 'clip':
                manifest.append(f"  VIDEO {n}{'（第 '}{n}{' 个视频）: 【被审镜 / THE CLIP UNDER REVIEW】。 filename='}{name}, seg_id={ctx.seg_id}{'。 这一条才是你打分、诊断、开处方的主要对象。'}")
            elif role == 'source':
                manifest.append(f"  VIDEO {n}{'（第 '}{n}{' 个视频）: 【本镜 Ref2VA 白模源视频 / SOURCE】。 filename='}{name}{'。逐 take 比较机位、真实切点、主体路径和动作顺序；它的简化外观不是成片画质目标，也不是被审镜。'}")
            elif role == 'style':
                manifest.append(f"  VIDEO {n}{'（第 '}{n}{' 个视频）: 【风格参考视频 / DIRECTOR STYLE REFERENCE】。 filename='}{name}{'。 用来对照导演风格（配色/打光/运镜/颗粒/切镜密度），【不要给这段打分、不要当被审镜、不要当时间锚】。'}")
            else:
                manifest.append(f"  VIDEO {n}{'（第 '}{n}{' 个视频）: filename='}{name}。")
        if not any((_classify_video(ctx, v) == 'clip' for v in videos)):
            manifest.append(f"{'  （清单里未单独标出被审镜文件名时，被审镜是 '}{_cur_name}，seg_id={ctx.seg_id}）")
    else:
        manifest.append('  （未提供视频 —— 评审依赖下方抽帧序列）')
    if images:
        manifest.append('')
        pe = str(ctx.prev_end_frame) if ctx.prev_video and ctx.prev_end_frame else None
        character_paths = {_resolved(p) for p in ctx.character_refs or []}
        for ii, im in enumerate(images, 1):
            motion_caption = _motion_image_caption(ctx, im)
            if motion_caption:
                manifest.append(f'  IMAGE {ii}: {Path(im).name} —— {motion_caption}')
            elif ctx.finished_first_frame and _resolved(im) == _resolved(ctx.finished_first_frame):
                manifest.append(f"  IMAGE {ii}: {Path(im).name}{' —— 本轮已编辑的开场外观/构图参考，检查成片开场及后续材质保持；不是硬锁证据或上一镜尾帧。'}")
            elif ctx.location_ref and _resolved(im) == _resolved(ctx.location_ref):
                manifest.append(f"  IMAGE {ii}: {Path(im).name}{' —— 本场景【空间 GT / location reference】。'}")
            elif _resolved(im) in character_paths:
                manifest.append(f"  IMAGE {ii}: {Path(im).name}{' —— 人物身份与服装参考，将多视角设计图读作同一个活人。'}")
            elif pe and _resolved(im) == _resolved(pe):
                manifest.append(f"  IMAGE {ii}: {Path(im).name}{' —— 上一镜【末帧】(时间锚静态参照)，用于逐主体站位(世界坐标)/姿态/朝向/最终动作对照。'}")
            elif Path(im).parent.name == 'critic_source_frames':
                manifest.append(f"  IMAGE {ii}: {Path(im).name}{' —— 白模源视频的抽帧，用于核对机位、调度和切点附近的方向。'}")
            else:
                style_names = {_resolved(p) for p in ctx.style_ref_frames or []}
                if _resolved(im) in style_names:
                    manifest.append(f"  IMAGE {ii}: {Path(im).name}{' —— 风格参考帧（对照导演风格，不是被审镜）。'}")
                else:
                    manifest.append(f"  IMAGE {ii}: {Path(im).name}{' —— 历史/参考帧（空间或身份锚）。'}")
    manifest.append('')
    manifest_text = '\n'.join(manifest)
    parts = [manifest_text, f'[Clip under review] seg_id={ctx.seg_id}', '', '[Intent GROUND TRUTH — Shot beat from the planner]', f"{ctx.shot_beat or '(none)'}", 'This beat is the authoritative statement of WHAT this shot must convey. Judge whether the clip fulfills THIS, not whether it matches the video_prompt.', '', f"[Scene setting] {ctx.scene_description or '(none)'}", '', '[video_prompt — a downstream ATTEMPT, itself under review, NOT ground truth]', f"{ctx.video_prompt or '(none)'}", "This is what an LLM translated the beat into and sent to the video generator. It may have dropped/distorted/hallucinated the beat. Compare beat ↔ video_prompt ↔ clip to attribute any failure to the 'prompt' step or the 'generation' step."]
    if ctx.prev_video or ctx.prev_scene_description:
        parts.append(f"\n[Time anchor — the contiguous PREVIOUS shot (given as the FIRST video, or its ending frame)]\nPrevious scene: {ctx.prev_scene_description or '(same/unknown)'}\nIf this clip continues from the previous shot, verify it FAITHFULLY carries over the previous shot's ending (boundary flow, entity positions, and any completed interaction/ownership change). Any reversion of a completed handover/state change is a continuity defect — cite it explicitly.")
    if ctx.history_notes:
        parts.append('\n[Space anchor — history frames of the SAME/related location (possibly many shots earlier)]\n' + ctx.history_notes + '\nUse these to judge spatial continuity: is this the SAME physical place, did the room layout / landmarks change without reason?')
    if ctx.location_ref:
        parts.append('\n[Location reference — SPATIAL GROUND TRUTH of this place]\nOne of the provided images is the location reference: the authoritative layout of THIS scene. Use it to check that, as the CAMERA changes angle, the geometry stays self-consistent and is NOT mirrored/flipped: landmarks must not be swapped, duplicated, mirrored, or relocated relative to the reference layout. Flag any spatial confusion explicitly (which landmark, which camera angle, what the correct side should have been).')
    if ctx.source_video:
        parts.append("\n[Ref2VA source whitebox — CAMERA / BLOCKING evidence]\nCompare the clip under review with this source take by take: physical camera side and viewing direction, fixed or moving path, true cut boundaries, subject screen direction, path and action order. Judge the generated video's finished anatomy, materials and light from the appearance references and scene, not from the source's temporary geometry or colors. Cite a timestamp and a visible landmark when motion or camera transfer fails. SOURCE FIDELITY IS A SCORING REQUIREMENT: missing, replaced, repeated or reordered beat-required actions, wrong valid source paths or start/end blocking must score narrative_rhythm <= 5; missing, reversed or replaced source camera motion, wrong camera side, lost/added cuts or materially wrong cut timing must score cinematic_aesthetics <= 5. If the main action or camera choreography is largely ignored, the affected dimension must score <= 3. A smaller but clearly visible mismatch must still score below 8. Do not compensate with attractive materials, lighting or a plausible story. List each affected dimension in issues and require prompt_rewrite, never accept. In reason and rewrite_hint pair source vs output timestamps, expected vs observed action/camera, and the specific correction. Compare motion relative to fixed landmarks, not screen displacement alone. Do not penalize finished anatomy/materials replacing proxies, minor natural performance variation, or invent mismatches when source evidence is insufficient; state the evidence limitation. The beat remains the content authority if the whitebox itself contradicts the story. Lock camera trajectories and staging routes while rebuilding natural joint motion and contact; a faulty proxy flip is not a ground-roll target. For each verified residue or performance issue include interval_s, target, region, source_comparison and reference_support inside the existing issue; suggestion must name a positive local replacement and successful features to preserve. Distinguish incomplete surface from retained proxy anatomy. Sparse images cannot certify continuous motion or absence of ghosts.")
    if ctx.motion_boundary_evidence:
        parts.append(f"\n[Required SOURCE-cut neighbor evidence]\nEvidence status: {ctx.motion_boundary_evidence.get('status')}; manifest={ctx.motion_boundary_evidence.get('manifest_path')}\nThese images supplement, never replace, the full native videos. SOURCE images are decoded neighbors of the reviewed source's recorded cuts. CANDIDATE images are sampled at matching relative PTS times, NOT asserted actual candidate cuts. Compare visible action states on both sides; do not infer contact from the plan or a prompt prohibition. Use the native candidate video to locate any real cut drift or motion outside these samples. Sparse cut images cannot certify whole motion, audio, or the absence of defects. State uncertainty when a contact surface or action phase is not visibly established.")
    if ctx.candidate_transition_evidence:
        parts.append('\n[Actual CANDIDATE visual-change boundaries, independently detected]\n' + json.dumps({k: v for k, v in ctx.candidate_transition_evidence.items() if k != 'cuts'}, ensure_ascii=False) + '\n' + json.dumps([{'cut_id': r['cut_id'], 'time_s': r['time_s'], 'frame_pts_s': [f['time_s'] for f in r['frames']]} for r in ctx.candidate_transition_evidence['cuts']], ensure_ascii=False) + '\nThese are actual candidate PTS neighbors, separate from source-cut matching-time samples. Check action state on both sides of the actual edit, including completed contact followed by an unnecessary restart. An internally coherent final take cannot erase a discontinuity at its entrance. A detector boundary may be motion or exposure instead of an edit; a detection is not an automatic defect, and absence from the list does not prove no other cut. Use the complete native video and preserve uncertainty.')
    if ctx.character_refs:
        parts.append("\n[Character appearance references]\nThe provided character sheets define each named person's recognizable face, hair, outfit layers, color value, material finish and state. Compare the generated person against them from the first visible frame.")
    if ctx.scene_understanding_text:
        parts.append('\n[Previs Scene Memory — physical topology]\n' + ctx.scene_understanding_text + '\nUse this to check which landmarks can appear beyond each camera and which belong behind it. Compare with the source and generated views; report any wrong-side landmark even if its material looks correct.')
    if ctx.prior_states_text:
        parts.append('\n[Prior states (memory)]\n' + ctx.prior_states_text)
    if ctx.current_states_text:
        parts.append('\n[Current clip states (extracted)]\n' + ctx.current_states_text + '\nCompare prior vs current: any unjustified state regression/mutation is a continuity_state defect.')
    if ctx.style_ref_videos or ctx.style_ref_frames:
        n_v = len(ctx.style_ref_videos or [])
        n_f = len(ctx.style_ref_frames or [])
        style_line = f'\n[Director style references — NOT the clip under review]\nstyle_ref_videos={n_v}, style_ref_frames={n_f}. '
        union = list(dim_union or [])
        if any((d == 'director_style' for d, _ in union)):
            style_line += "director_style is in the mounted-skill union: score it 1–10 by comparing the CLIP UNDER REVIEW against these references and the style skill's guide (form/aesthetics/rhythm only). Do NOT set director_style to null."
        else:
            style_line += 'No mounted skill declared director_style — do not invent that key.'
        parts.append(style_line)
    union = list(dim_union or [])
    if union:
        keys = ', '.join((d for d, _ in union))
        parts.append(f'\n[Required score keys — union of mounted skills]\nYou MUST include integer 1–10 scores for: {keys}. Do not omit a listed key. Do not use null except where the owning skill allows it for missing evidence on THIS clip. issues[] and rewrite_hint must cover every weak key in this list (including director_style when listed).')
    if ctx.assessment_feedback:
        parts.append('\n[Critic response interface retry]\n' + ctx.assessment_feedback)
    if ctx.review_observations:
        parts.append('\n[Independent observations to verify, not scores or authority]\n' + json.dumps(ctx.review_observations, ensure_ascii=False) + '\nRecheck every claim against the role-labelled videos and actual PTS frames. Correct unsupported claims in either direction; keep all mounted acceptance criteria.')
    parts.append("\nReview this clip per the dimensions, diagnosis and prescription rules given in the system instructions (the union of mounted skills). Reply with ONE JSON object and NOTHING ELSE: the first character MUST be '{' and the last MUST be '}'. Put ALL explanation inside the 'reasoning' field. The object MUST include the 'attribution' and 'action' fields.")
    return '\n'.join(parts)

def review_media_reference_images(inputs, stage):
    from tools.director.evidence import stage_evidence
    selection = inputs.get('director_visual_selection')
    if not selection:
        return stage_evidence(inputs, stage)
    catalog = selection['library']['catalog']
    temporal = {key for key, row in catalog.items() if row.get('kind') in {'sequence', 'arrangement'}}
    routes = [{**route, 'references': [ref for ref in route['references'] if ref['id'] not in temporal]} for route in selection['routes']]
    images, instruction = stage_evidence({**inputs, 'director_visual_selection': {**selection, 'routes': routes}}, stage)
    sequences = [{'id': key, **{field: catalog[key][field] for field in ('source_id', 'interval_s', 'information', 'usage_instruction', 'narrative_role') if field in catalog[key]}} for key in sorted(temporal) if any((ref['id'] == key and stage in ref['stages'] for route in selection['routes'] for ref in route['references']))]
    instruction += '\nREVIEW TEMPORAL REFERENCES: observe these intervals in the complete source videos, without mosaic images.\n' + json.dumps(sequences, ensure_ascii=False)
    return (images, instruction)

def _visual_inputs(ctx: CriticContext, cfg: CriticConfig, work_dir: Path, *, extract_frames=None, enable_video_understanding: bool=True, verbose: bool=True) -> tuple[list[str], list[str], bool]:
    from tools.registry import _ready as _renderer_ready
    loc = [str(ctx.location_ref)] if ctx.location_ref and _renderer_ready(ctx.location_ref) else []
    history = [str(p) for p in ctx.history_frames if _renderer_ready(p)]
    style_vids = [str(p) for p in ctx.style_ref_videos or [] if _renderer_ready(p)]
    source_vid = str(ctx.source_video) if ctx.source_video and _renderer_ready(ctx.source_video) else None
    character_images = [str(p) for p in ctx.character_refs or [] if _renderer_ready(p)]
    from tools.director.evidence import stage_evidence
    visual_images, _ = review_media_reference_images({'director_visual_selection': ctx.director_visual_selection}, 'film')
    candidate_cut_images = [p for row in ctx.candidate_transition_evidence.get('cuts', []) for p in (row['frames'][2]['path'], row['frames'][3]['path'])]
    boundary_images = [*visual_images, *candidate_cut_images, *[f['archive_png'] for row in ctx.brief_event_evidence for f in row['frames']], *[row['image_path'] for row in ctx.motion_boundary_evidence.get('frames', [])]]
    if ctx.finished_first_frame and _renderer_ready(ctx.finished_first_frame):
        character_images = [str(ctx.finished_first_frame), *character_images]
    if ctx.video and enable_video_understanding:
        videos = [str(ctx.video)]
        if ctx.prev_video:
            videos.insert(0, str(ctx.prev_video))
        if source_vid and source_vid not in videos:
            videos.append(source_vid)
        videos += style_vids
        imgs = list(dict.fromkeys(loc + character_images))
        if ctx.prev_video and ctx.prev_end_frame and _renderer_ready(ctx.prev_end_frame):
            imgs.append(str(ctx.prev_end_frame))
        imgs = list(dict.fromkeys(imgs + history + boundary_images))
        return (videos, imgs, True)
    images: list[str] = []
    if ctx.video and extract_frames is not None:
        try:
            frames_dir = Path(work_dir) / 'critic_frames'
            frames_dir.mkdir(parents=True, exist_ok=True)
            pairs = extract_frames(Path(ctx.video), frames_dir, n=cfg.n_sample_frames, prefix=f'{ctx.seg_id}_critic')
            images += [str(p) for p, _ts in pairs]
        except Exception as e:
            if verbose:
                print(f"[vol][critic] {ctx.seg_id}{' 抽帧失败（用首尾帧兜底）：'}{type(e).__name__}: {str(e)[:120]}")
    if not images:
        for f in (ctx.begin_frame, ctx.end_frame):
            if f and _renderer_ready(f):
                images.append(str(f))
    if source_vid and extract_frames is not None:
        try:
            frames_dir = Path(work_dir) / 'critic_source_frames'
            frames_dir.mkdir(parents=True, exist_ok=True)
            pairs = extract_frames(Path(source_vid), frames_dir, n=cfg.n_sample_frames, prefix=f'{ctx.seg_id}_source')
            images += [str(p) for p, _ts in pairs]
        except Exception as e:
            if verbose:
                print(f"[vol][critic] {ctx.seg_id}{' 白模源视频抽帧失败：'}{type(e).__name__}: {str(e)[:120]}")
    if ctx.prev_video and ctx.prev_end_frame and _renderer_ready(ctx.prev_end_frame):
        images.insert(0, str(ctx.prev_end_frame))
    images = list(dict.fromkeys(loc + character_images + images + history + boundary_images))
    style_frames: list[str] = []
    if style_vids and extract_frames is not None:
        try:
            frames_dir = Path(work_dir) / 'critic_style_frames'
            frames_dir.mkdir(parents=True, exist_ok=True)
            per = max(2, _MAX_STYLE_REF_FRAMES // max(1, len(style_vids)))
            for sv in style_vids:
                pairs = extract_frames(Path(sv), frames_dir, n=per, prefix=f'style_{Path(sv).stem}')
                style_frames += [str(p) for p, _ts in pairs]
                if len(style_frames) >= _MAX_STYLE_REF_FRAMES:
                    break
        except Exception as e:
            if verbose:
                print(f"[vol][critic] {ctx.seg_id}{' 风格参考抽帧失败（跳过）：'}{type(e).__name__}: {str(e)[:120]}")
        style_frames = style_frames[:_MAX_STYLE_REF_FRAMES]
        ctx.style_ref_frames = [Path(p) for p in style_frames]
        images += style_frames
    return ([], images, False)
from models.runtime import VLMFn as _llm_VLMFn

def evaluate_clip(ctx: CriticContext, *, vlm: _llm_VLMFn, system_prompt: str, skill_names: Optional[list[str]]=None, cfg: Optional[CriticConfig]=None, model: Optional[str]=None, work_dir: Optional[Path]=None, extract_frames=None, enable_video_understanding: bool=True, max_tokens: int=DEFAULT_ASSESSMENT_MAX_TOKENS, temperature: float=0.2) -> CriticReport:
    from models.runtime import parse_json as _llm_parse_json
    cfg = cfg or CriticConfig()
    wd = Path(work_dir) if work_dir is not None else Path('.')
    report = CriticReport(seg_id=ctx.seg_id)
    names = [n for n in skill_names or [] if n]
    if not names:
        names = skill_names_from_text(system_prompt or '')
    report.skills_used = names
    dim_union = collect_critic_dimensions(names, system_prompt or '')
    report.required_keys = [d for d, _ in dim_union]
    report.current_states_text = ctx.current_states_text
    videos, images, vu = _visual_inputs(ctx, cfg, wd, extract_frames=extract_frames, enable_video_understanding=enable_video_understanding, verbose=cfg.verbose)
    user = _build_user_prompt(ctx, videos, images, dim_union=dim_union)
    report.user_prompt = user
    if cfg.verbose:
        _mv = [Path(v).name for v in videos]
        _mi = [Path(i).name for i in images]
        roles = [_classify_video(ctx, v) for v in videos]
        print(f"{'[vol][critic] 媒体清单 → videos='}{list(zip(_mv, roles))} | images={_mi}")
    report.context_used = {'video_understanding': vu, 'has_prev_video': bool(ctx.prev_video), 'n_history_frames': len(ctx.history_frames), 'has_location_ref': bool(ctx.location_ref), 'has_source_video': bool(ctx.source_video), 'n_character_refs': len(ctx.character_refs), 'has_scene_understanding': bool(ctx.scene_understanding_text), 'has_prior_states': bool(ctx.prior_states_text), 'n_videos': len(videos), 'n_images': len(images), 'n_style_ref_videos': len(ctx.style_ref_videos or []), 'required_keys': list(report.required_keys), 'response_schema': {'complete': False, 'errors': ['VLM response not parsed']}, 'assessment_call': {'max_tokens': max_tokens, 'temperature': temperature, 'interface_retry_feedback': ctx.assessment_feedback}}
    if ctx.motion_boundary_evidence:
        report.context_used['motion_boundary_review'] = {key: value for key, value in ctx.motion_boundary_evidence.items() if key != 'media'}
    if ctx.review_observations:
        report.context_used['independent_review_observations'] = ctx.review_observations
    if ctx.candidate_transition_evidence:
        report.context_used['candidate_transition_evidence'] = ctx.candidate_transition_evidence
    preamble = _union_preamble(names, dim_union)
    if ctx.director_reference_evidence:
        from tools.review.director import reference_review_context
        from tools.review.director import STYLE_REVIEW_CONTRACT
        preamble += STYLE_REVIEW_CONTRACT + reference_review_context({'director_reference_evidence': ctx.director_reference_evidence, 'director_visual_selection': ctx.director_visual_selection}, 'film')
    if ctx.brief_event_evidence:
        preamble += '\nROLE-LABELLED INDEPENDENT EVENT FRAMES supplement full native videos, not source styles. CANDIDATE is the generated clip; SOURCE WHITEBOX is only camera/blocking control. Inspect the full event window before claiming an actor/action is absent. Distinguish camera displacement, actor translation, joint articulation and repeated support/swing phases. A rigid object can move without walking; visible movement cannot be called entirely static. Do not replace observation with the expected contract.\n' + json.dumps([{k: v for k, v in row.items() if k != 'frames'} for row in ctx.brief_event_evidence], ensure_ascii=False)
    if ctx.performance_contract:
        from tools.review.evidence import review_instruction
        preamble += review_instruction(ctx.performance_contract)
    from tools.blender.prompts import visual_judge_skill_text
    body = visual_judge_skill_text((system_prompt or '').strip())
    system = preamble + '\n\n' + body if body else preamble + '\n\n' + _FALLBACK_SYSTEM
    if ctx.director_reference_evidence:
        system += '\nFINAL SOURCE-REVIEW INTERFACE AND EVIDENCE AUTHORITY (overrides compact legacy examples):\nReturn director_style_review.score, score_rationale, blocking_issues, deferred_to_film,\nreference_match and implementation_consistency separately, each gate with approved:boolean/evidence.\nEach exact current rule needs rule_id, source_anchor_ids, reference_observation, candidate_observation,\ncandidate_locator, difference, applicability_reason, evidence and verdict. candidate_locator is a nonempty\nactual time/region string or [start_seconds,end_seconds] in the actual candidate video. Never omit it.\nObserve source, whitebox and candidate separately. Prompt numbers, camera labels, a prior source approval\nand the generated plan are not visible camera evidence. A moving tracking view may still have the wrong\nviewing height/angle/crop. Cite actual perspective, surface visibility and relative-motion evidence.\nPreserve actual source-stage limits; fixed daytime/identity/story differences alone are not defects.\nIndependent observations are claims to verify, with counterevidence, never an instruction to prefer a score.\n'
    report.system_prompt_used = system
    media = list(videos) + list(images)
    _nv = len(videos)
    _caps = []
    for _i, _v in enumerate(videos):
        _n = _i + 1
        _role = _classify_video(ctx, _v)
        _name = Path(_v).name
        if _role == 'prev':
            _caps.append(f"[VIDEO {_n} of {_nv}{'] 上一连续 shot（时间锚，不评分）: '}{_name}")
        elif _role == 'clip':
            _caps.append(f"[VIDEO {_n} of {_nv}{'] 被审镜 THE CLIP UNDER REVIEW: '}{_name}")
        elif _role == 'source':
            _caps.append(f"[VIDEO {_n} of {_nv}{'] 本镜白模源视频 SOURCE CAMERA AND BLOCKING REFERENCE（不评分）: '}{_name}")
        elif _role == 'style':
            _caps.append(f"[VIDEO {_n} of {_nv}{'] 风格参考视频 DIRECTOR STYLE REFERENCE（对照风格，不要给这段打分）: '}{_name}")
        else:
            _caps.append(f'[VIDEO {_n} of {_nv}]: {_name}')
    evidence_options = {}
    if ctx.motion_boundary_evidence:
        from tools.review.evidence import MotionEvidenceError
        from tools.review.evidence import require_boundary_evidence
        require_boundary_evidence(ctx.motion_boundary_evidence)
        evidence_options = {'image_captions': [_motion_image_caption(ctx, path) for path in images], 'preserve_image_resolution': True, 'allow_drop_images': False}
    if ctx.director_visual_selection or ctx.brief_event_evidence or ctx.candidate_transition_evidence:
        evidence_options.update(preserve_image_resolution=True, allow_drop_images=False)
    try:
        raw = vlm(user, media, system_prompt=system, model=model or None, max_tokens=max_tokens, temperature=temperature, video_captions=_caps if _caps else None, **evidence_options)
        report.raw_response = raw if isinstance(raw, str) else str(raw)
    except Exception as e:
        if ctx.motion_boundary_evidence:
            raise MotionEvidenceError(f'Required source-cut evidence evaluation failed; motion remains unverified. Retry this critic assessment only, not paid video generation. {type(e).__name__}: {e}; manifest=' + str(ctx.motion_boundary_evidence.get('manifest_path'))) from e
        if cfg.verbose:
            print(f"[vol][critic] {ctx.seg_id}{' 评审调用失败（跳过评估）：'}{type(e).__name__}: {str(e)[:160]}")
        return report
    try:
        try:
            obj = _llm_parse_json(raw)
        except ValueError:
            obj = json.loads(str(raw).strip(), strict=False)
    except Exception as e:
        report.context_used['response_schema'] = {'complete': False, 'errors': [f'Response is not a JSON object: {type(e).__name__}']}
        if cfg.verbose:
            print(f"[vol][critic] {ctx.seg_id}{' 评审输出非 JSON（跳过）：'}{type(e).__name__}: {str(e)[:160]}")
        return report
    _fill_report(report, obj, cfg)
    try:
        blockers = []
        if ctx.director_reference_evidence:
            from tools.review.director import assess_director_review
            assessed = assess_director_review(obj, reference_evidence=ctx.director_reference_evidence, stage='film', candidate_duration_s=ctx.candidate_transition_evidence.get('duration_s'))
            style = assessed['director_style_review']
            report.context_used['director_style_review'] = style
            blockers.extend(({'dimension': 'director_style', 'target': 'reference mechanism', 'observation': item, 'local_replacement': item} for item in style['blocking_issues']))
        if ctx.performance_contract:
            from tools.review.evidence import validate_performance
            blockers.extend(validate_performance(obj.get('performance_review'), ctx.performance_contract))
            report.context_used['performance_review'] = obj['performance_review']
        if blockers:
            for row in blockers:
                dim = row['dimension']
                if dim not in report.required_keys:
                    raise ValueError('Performance evidence uses an unmounted dimension')
                old = report.scores.get(dim, {})
                score = old.get('score') if isinstance(old, dict) else old
                report.scores[dim] = {'score': min(float(score or 0), 7), 'reason': row['observation']}
                if dim not in report.flagged:
                    report.flagged.append(dim)
                report.issues.append({'dimension': dim, 'severity': 'high', 'target': row['target'], 'evidence': row['observation'], 'interval_s': row.get('interval_s'), 'suggestion': row.get('local_replacement') or row['observation']})
            report.action = {'name': 'prompt_rewrite', 'reason': 'Required visual evidence did not pass', 'rewrite_hint': '\n'.join((row.get('local_replacement') or row['observation'] for row in blockers))}
            report.attribution = 'prompt'
    except (ValueError, TypeError, KeyError) as exc:
        report.context_used['response_schema'] = {'complete': False, 'errors': [str(exc)]}
        report.action = {'name': 'unverified'}
    _merge_issue_fixes_into_hint(report)
    report.context_used['required_keys'] = list(report.required_keys)
    report.context_used['missing_required_keys'] = [k for k in report.required_keys if k not in report.scores]
    if cfg.verbose:
        agg = f'{report.aggregate:.2f}' if report.aggregate is not None else 'n/a'
        flags = '，需关注: ' + ', '.join(report.flagged) if report.flagged else ''
        print(f"[vol][critic] {ctx.seg_id}{' 评审完成 Agg='}{agg} → action={report.action_name} (attribution={report.attribution or '-'}{')（问题 '}{len(report.issues)}{' 条'}{flags}）")
    return report

def _fill_report(report: CriticReport, obj: dict, cfg: CriticConfig) -> None:
    schema = _prescription_schema(obj)
    report.context_used['response_schema'] = schema
    if not isinstance(obj, dict):
        obj = {}
    scores: dict[str, Any] = {}
    numeric: dict[str, float] = {}
    for k, v in (obj or {}).items():
        if k in _NON_SCORE_KEYS:
            continue
        fv = _as_float(v)
        if fv is None:
            continue
        scores[k] = v
        numeric[k] = fv
    report.scores = scores
    report.issues = obj.get('issues') if isinstance(obj.get('issues'), list) else []
    report.reasoning = str(obj.get('reasoning', '') or '')
    report.attribution, report.action = _normalize_prescription(obj)
    if not schema['complete']:
        report.action = {'name': 'unverified'}
    dim_items = {d: val for d, val in numeric.items() if d not in _SUMMARY_SCORE_KEYS}
    report.flagged = sorted((d for d, val in dim_items.items() if val < cfg.flag_threshold))
    report.aggregate = sum(dim_items.values()) / len(dim_items) if dim_items else None

def _merge_issue_fixes_into_hint(report: CriticReport) -> None:
    action = report.action if isinstance(report.action, dict) else {}
    if str(action.get('name') or '') != 'prompt_rewrite':
        return
    hint = str(action.get('rewrite_hint') or '')
    style = report.context_used.get('director_style_review') or {}
    score = style.get('score')
    marker = '[Native source relation observations — retain uncertainty]'
    if isinstance(score, (int, float)) and (not isinstance(score, bool)) and (score < 8) and (style.get('score_used_for_admission') is not False) and (marker not in hint):
        fields = ('rule_id', 'source_anchor_ids', 'reference_observation', 'candidate_observation', 'candidate_locator', 'difference', 'applicability_reason', 'verdict')
        context = {'native_score': score, 'native_score_rationale': style.get('score_rationale'), 'checks': [{k: c[k] for k in fields if k in c} for c in style.get('checks', [])], 'limits': 'These are the original visual reviewer observations, not new findings. Resolve the described source/candidate relation; do not replace geometric or timing concerns with generic tonal adjectives. Preserve effective choices, fixed story and accepted whitebox. Verify apparent contradictions; this does not authorize changing scores or inventing a cause.'}
        hint += '\n\n' + marker + '\n' + json.dumps(context, ensure_ascii=False)
    observed = report.context_used.get('independent_review_observations')
    if observed and '[Independent observations to verify]' not in hint:
        hint += '\n\n[Independent observations to verify]\n' + json.dumps(observed, ensure_ascii=False)
    included = hint.lower()
    extra: list[str] = []
    for iss in report.issues or []:
        if not isinstance(iss, dict):
            continue
        dim = str(iss.get('dimension') or '').strip()
        suggestion = str(iss.get('suggestion') or '').strip()
        if not dim or not suggestion:
            continue
        if suggestion.lower() in included:
            continue
        extra.append(f'{dim}: {suggestion}')
        included += '\n' + suggestion.lower()
    if not extra:
        action['rewrite_hint'] = hint
        report.action = action
        return
    block = '\n'.join((f'- {line}' for line in extra))
    if hint.strip():
        action['rewrite_hint'] = hint.rstrip() + '\n\n[also cover these dimensions]\n' + block
    else:
        action['rewrite_hint'] = block
    report.action = action

def _prescription_schema(obj: object) -> dict:
    """Check the response interface only; do not infer assessment or defects."""
    if not isinstance(obj, dict):
        return {'complete': False, 'errors': ['Response must be a JSON object']}
    raw = obj.get('action')
    name = raw if isinstance(raw, str) else raw.get('name') if isinstance(raw, dict) else None
    attribution = obj.get('attribution')
    errors = []
    if not isinstance(name, str) or name.strip() not in _VALID_ACTIONS:
        errors.append('Missing or unsupported action.name')
    if not isinstance(attribution, str) or attribution.strip().lower() not in _VALID_ATTRIBUTIONS:
        errors.append('Missing or unsupported attribution')
    if not isinstance(obj.get('issues'), list):
        errors.append('Missing or invalid issues array')
    return {'complete': not errors, 'errors': errors, 'raw_action': raw, 'raw_attribution': attribution}

def _normalize_prescription(obj: dict) -> tuple[str, dict]:
    raw_action = obj.get('action')
    if isinstance(raw_action, str):
        raw_action = {'name': raw_action}
    if not isinstance(raw_action, dict):
        raw_action = {}
    name = str(raw_action.get('name') or '').strip()
    if name not in _VALID_ACTIONS:
        name = 'unverified'
    attribution = str(obj.get('attribution') or '').strip().lower()
    if attribution not in _VALID_ATTRIBUTIONS:
        attribution = ''
    action: dict = {'name': name}
    reason = raw_action.get('reason')
    if reason:
        action['reason'] = str(reason)
    if name == 'prompt_rewrite':
        hint = raw_action.get('rewrite_hint') or obj.get('rewrite_hint')
        if hint:
            action['rewrite_hint'] = str(hint)
    return (attribution, action)

def _as_float(v: object) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip())
        except ValueError:
            return None
    if isinstance(v, dict) and 'score' in v:
        return _as_float(v.get('score'))
    return None

def save_report(report: CriticReport, critic_dir: Path, filename: Optional[str]=None) -> Path:
    critic_dir = Path(critic_dir)
    critic_dir.mkdir(parents=True, exist_ok=True)
    out = critic_dir / (filename or f'seg_{report.seg_id}.json')
    out.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return out

def write_summary(critic_dir: Path) -> Optional[Path]:
    critic_dir = Path(critic_dir)
    files = sorted(critic_dir.glob('seg_*.json'))
    if not files:
        return None
    rows: list[dict] = []
    for f in files:
        try:
            rows.append(json.loads(f.read_text(encoding='utf-8')))
        except Exception:
            continue
    lines = ['# Critic 评审汇总', '']
    aggs = [r.get('aggregate') for r in rows if isinstance(r.get('aggregate'), (int, float))]
    if aggs:
        lines.append(f"{'全片平均分（各镜 Agg 均值）：**'}{sum(aggs) / len(aggs):.2f} / 10**  （{len(rows)}{' 段）'}")
        lines.append('')
    lines.append('| 段 | Agg | 需关注维度 | 高严重问题数 | 处方 action |')
    lines.append('|---|---|---|---|---|')
    for r in rows:
        agg = r.get('aggregate')
        agg_s = f'{agg:.2f}' if isinstance(agg, (int, float)) else 'n/a'
        flags = ', '.join(r.get('flagged') or []) or '-'
        high = sum((1 for i in r.get('issues') or [] if isinstance(i, dict) and str(i.get('severity', '')).lower() == 'high'))
        act = (r.get('action') or {}).get('name') or '-'
        attr = r.get('attribution') or '-'
        lines.append(f"| {r.get('seg_id')} | {agg_s} | {flags} | {high} | {act} ({attr}) |")
    lines.append('')
    for r in rows:
        issues = r.get('issues') or []
        if not issues and (not (r.get('reasoning') or '').strip()):
            continue
        lines.append(f"## seg {r.get('seg_id')}")
        act = r.get('action') or {}
        if act.get('name'):
            reason = f"（{act['reason']}）" if act.get('reason') else ''
            lines.append(f"{'- **处方：`'}{act['name']}`** [{r.get('attribution', '?')}]{reason}")
        if r.get('reasoning'):
            lines.append(f"> {r['reasoning']}")
        for i in issues:
            if not isinstance(i, dict):
                continue
            lines.append(f"- **[{i.get('dimension', '?')}/{i.get('severity', '?')}]** {i.get('evidence', '')}{' — 建议：'}{i.get('suggestion', '')}")
        lines.append('')
    out = critic_dir / 'critic_summary.md'
    out.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return out

def _tool_vol_harness(inputs: dict, ctx: 'tools_ToolContext'):
    from tools.registry import register_tool as tools_register_tool
    'Run workflow-selected source/timing checks and evidence-bound review.'
    from tools.review.harness import run_harness
    return run_harness(inputs, ctx)

def _critic_assessment_budget(inputs: dict) -> dict:
    from skills import load_skill as load_skill
    'Resolve request budget only; no scoring, model routing or retry escalation.'
    from tools.review.tool import DEFAULT_ASSESSMENT_MAX_TOKENS
    from tools.review.tool import skill_names_from_text
    from skills import load_skill

    def valid(value, origin):
        if type(value) is not int or value <= 0:
            raise ValueError(f'critic {origin} must be a positive integer')
        return value
    if 'max_tokens' in inputs:
        return {'max_tokens': valid(inputs['max_tokens'], 'inputs.max_tokens'), 'budget_source': 'input_override', 'configured_skills': {}}
    configured = {}
    names = inputs.get('mounted_skills') or skill_names_from_text(str(inputs.get('skill_text') or ''))
    for name in names:
        config = load_skill(name).config or {}
        if 'assessment_max_tokens' in config:
            configured[name] = valid(config['assessment_max_tokens'], f'{name}.assessment_max_tokens')
    return {'max_tokens': max(configured.values()) if configured else DEFAULT_ASSESSMENT_MAX_TOKENS, 'budget_source': 'mounted_skills' if configured else 'legacy_default', 'configured_skills': configured}

def _video_capable_vlm(ctx: 'tools_ToolContext'):
    from models.runtime import default_vlm
    video_exts = ('.mp4','.mov','.webm','.mkv','.avi','.m4v')

    def call(prompt, media, *, system_prompt=None, model=None, max_tokens=8196,
             temperature=0.2, video_captions=None, image_captions=None,
             preserve_image_resolution=False, allow_drop_images=None, provider=None,
             channel=None, binding=None):
        options = {'system_prompt':system_prompt, 'model':model,
                   'max_tokens':max_tokens, 'temperature':temperature}
        if channel or provider:
            options['channel' if channel else 'provider'] = channel or provider
        if binding:
            options['binding'] = binding
        if ctx.vlm is not default_vlm:
            # Injected observers retain the historical single ordered media argument.
            if preserve_image_resolution:
                options.update(video_captions=video_captions, image_captions=image_captions,
                               preserve_image_resolution=True, allow_drop_images=False)
            return ctx.vlm(prompt, list(media or []), **options)
        videos, images = [], []
        for path in media or []:
            (videos if str(path).lower().endswith(video_exts) else images).append(str(path))
        options.update(videos=videos, video_captions=video_captions,
                       image_captions=image_captions, preserve_image_resolution=preserve_image_resolution,
                       allow_drop_images=False)
        # default_vlm delegates to models.client, which checks native/multi-video
        # capability on this exact model/channel before submitting any request.
        return ctx.vlm(prompt, images, **options)
    return call

def _tool_critic(inputs: dict, ctx: 'tools_ToolContext'):
    from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
    from vol.paths import source_path as _source_path
    from skills import load_skill as load_skill
    from pathlib import Path as tools_Path
    from tools.registry import _ready as tools__ready
    import json as tools_json
    from tools.registry import register_tool as tools_register_tool
    from tools.review.tool import CriticConfig
    from tools.review.tool import gather_context
    from tools.review.tool import evaluate_clip
    from tools.review.tool import save_report
    from tools.review.tool import write_summary
    from tools.memory.tool import MemoryBank
    from tools.registry import _ready as _ready_local
    from models.routing import configuration
    inputs = dict(inputs)
    review_model = configuration()['bindings']['video_review']['model']
    inputs.update(model=review_model, vlm_model=review_model)
    shot_id = inputs.get('shot_id')
    if not shot_id or not isinstance(shot_id, str):
        raise ValueError("critic: 需要 inputs['shot_id']（str）")
    film = inputs.get('film')
    if film is None:
        raise ValueError("critic: 需要 inputs['film']（Film 对象）")
    film_state = getattr(ctx, 'film_state', None)
    if film_state is None:
        raise RuntimeError('critic: ctx.film_state 未挂载，无法定位 run_dir')
    run_dir = tools_Path(film_state.run_dir)
    critic_dir = run_dir / 'render' / 'critic'
    critic_dir.mkdir(parents=True, exist_ok=True)
    memory_bank_path = run_dir / 'memory_bank.json'
    shot = scene = None
    for sc in film.scenes:
        for sh in sc.shots:
            if sh.id == shot_id:
                shot, scene = (sh, sc)
                break
        if shot is not None:
            break
    if shot is None or scene is None:
        raise ValueError(f"critic: shot_id={shot_id!r}{' 在 film 里找不到'}")
    review_video = inputs.get('video_override') or shot.video
    if not (review_video and _ready_local(tools_Path(review_video))):
        print(f"[vol][tool.critic] {shot_id}{' 被评审视频未就绪，跳过评审'}")
        raise RuntimeError(f'critic {shot_id}: review video is unavailable; cannot accept')
    assessment_budget = _critic_assessment_budget(inputs)
    _loc_refs = [tools_Path(p) for p in inputs.get('location_references') or []]
    loc_ref = next((p for p in _loc_refs if p and tools__ready(tools_Path(p))), None)
    prior_states_text = inputs.get('prior_states_text') or ''
    cfg = CriticConfig(verbose=True)
    bank = MemoryBank(memory_bank_path) if memory_bank_path.exists() else None
    cctx = gather_context(shot, scene, film, critic_dir, bank=bank, location_ref=loc_ref, cfg=cfg, style_reference_videos=inputs.get('style_reference_videos'))
    cctx.assessment_feedback = ''
    cctx.director_reference_evidence = inputs.get('director_reference_evidence') or {}
    cctx.director_visual_selection = inputs.get('director_visual_selection') or {}
    cctx.performance_contract = inputs.get('performance_contract') or {}
    cctx.review_observations = inputs.get('review_observations') or {}
    cctx.prior_states_text = prior_states_text
    source_work_dir = inputs.get('work_dir')
    if source_work_dir:
        source_video = tools_Path(source_work_dir) / 'whitebox_cuts.mp4'
        if _ready_local(source_video):
            cctx.source_video = source_video
        scene_plan = tools_Path(source_work_dir) / 'previs_plan.json'
        if scene_plan.is_file():
            try:
                scene_read = tools_json.loads(scene_plan.read_text(encoding='utf-8')).get('scene_read')
                if scene_read:
                    cctx.scene_understanding_text = tools_json.dumps(scene_read, ensure_ascii=False)
            except (OSError, ValueError):
                pass
    from tools.generation.tool import _paths
    cctx.character_refs = [tools_Path(p) for p in _paths(inputs.get('references'), ctx) if _ready_local(tools_Path(p))]
    anchor_origin = None
    if inputs.get('finished_first_frame') or inputs.get('previs_initial_first_frame'):
        from tools.blender.delivery import finished_first_frame
        from tools.blender.delivery import first_frame_origin
        cctx.finished_first_frame = finished_first_frame(inputs, tools_Path(inputs['work_dir']))
        anchor_origin = first_frame_origin(inputs, tools_Path(inputs['work_dir']))
    if inputs.get('video_override'):
        cctx.video = tools_Path(inputs['video_override'])
    if source_work_dir and cctx.video:
        from tools.review.evidence import load_observations
        independent = load_observations(source_work_dir, cctx.video)
        if independent:
            cctx.review_observations = {**cctx.review_observations, **independent}
    if cctx.performance_contract and cctx.video:
        from tools.review.evidence import short_event_frames
        _, cctx.brief_event_evidence = short_event_frames(cctx.video, cctx.performance_contract, critic_dir / 'brief_events' / shot_id / __import__('hashlib').sha256(cctx.video.read_bytes()).hexdigest()[:16])
        if cctx.source_video:
            _, source_events = short_event_frames(cctx.source_video, cctx.performance_contract, critic_dir / 'source_events' / shot_id / __import__('hashlib').sha256(cctx.source_video.read_bytes()).hexdigest()[:16], role='SOURCE WHITEBOX')
            cctx.brief_event_evidence.extend(source_events)
    submitted_prompt_path = tools_Path(review_video).with_suffix('.prompt.txt')
    if not submitted_prompt_path.is_file() and cctx.source_video and source_work_dir:
        submitted_prompt_path = tools_Path(source_work_dir) / 'final_video_prompt.txt'
    if submitted_prompt_path.is_file():
        cctx.video_prompt = submitted_prompt_path.read_text(encoding='utf-8')
    if cctx.source_video and cctx.video:
        from tools.review.film import transition_evidence
        digest = __import__('hashlib').sha256(cctx.video.read_bytes()).hexdigest()
        cctx.candidate_transition_evidence = transition_evidence(cctx.video, critic_dir / 'candidate_transitions' / shot_id / digest[:16])
    if cctx.source_video:
        from skills import load_skill
        from tools.review.tool import skill_names_from_text
        from tools.review.evidence import assemble_boundary_evidence
        from tools.review.evidence import require_boundary_evidence
        names = inputs.get('mounted_skills') or skill_names_from_text(str(inputs.get('skill_text') or ''))
        for name in names:
            motion = (load_skill(name).config or {}).get('motion_boundary_review')
            if isinstance(motion, dict) and motion.get('enabled', True):
                cctx.motion_boundary_evidence = assemble_boundary_evidence(cctx.source_video, cctx.video, tools_Path(source_work_dir) / 'cuts.json', critic_dir, seg_id=shot_id, config=motion)
                require_boundary_evidence(cctx.motion_boundary_evidence)
                break
    for assessment_attempt in range(1, 4):
        from tools.review.evidence import MotionEvidenceError
        try:
            report = evaluate_clip(cctx, vlm=_video_capable_vlm(ctx), system_prompt=str(inputs.get('skill_text') or ''), skill_names=list(inputs.get('mounted_skills') or []), cfg=cfg, model=inputs.get('model') or inputs.get('vlm_model'), max_tokens=assessment_budget['max_tokens'], work_dir=critic_dir, extract_frames=ctx._va().extract_frames)
            report.context_used.setdefault('assessment_call', {}).update(assessment_budget)
        except MotionEvidenceError as exc:
            candidate_hash = cctx.motion_boundary_evidence.get('candidate_sha256', 'unknown')[:16]
            error_path = critic_dir / f'unverified_{shot_id}_{candidate_hash}.json'
            error_path.write_text(tools_json.dumps({'status': 'unverified', 'phase': 'critic_required_evidence', 'video': str(review_video), 'error': str(exc), 'motion_boundary_review': cctx.motion_boundary_evidence, 'assessment_call': assessment_budget, 'recovery': 'Retry critic evaluation only; no paid video regeneration.'}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            raise MotionEvidenceError(f'{exc}; assessment_error={error_path}') from exc
        missing = [key for key in report.required_keys if key not in report.scores and (not (key == 'continuity_temporal' and (not cctx.prev_video)))]
        schema = report.context_used.get('response_schema')
        schema_errors = schema.get('errors') or ['Response schema incomplete'] if isinstance(schema, dict) and schema.get('complete') is not True else []
        if report.aggregate is not None and (not missing) and (not schema_errors):
            break
        save_report(report, critic_dir, filename=f'invalid_{shot_id}_{tools_Path(review_video).stem}_{assessment_attempt}.json')
        cctx.assessment_feedback = 'The previous critic response did not satisfy the response interface. ' + tools_json.dumps({'missing_required_keys': missing, 'response_schema_errors': schema_errors}, ensure_ascii=False) + '. Reassess the same media using the same mounted skills and return complete JSON, including all required keys, attribution, action and an issues array (empty if none). This feedback contains no scores or film diagnosis; do not infer either from it.'
        print(f'[vol][critic] {shot_id} incomplete assessment attempt={assessment_attempt}; schema_errors={schema_errors}; retrying evaluation only')
    else:
        raise RuntimeError(f'critic {shot_id}: no complete assessment after 3 attempts; missing={missing}; schema_errors={schema_errors}. Retry critic evaluation only; no paid video regeneration.')
    if submitted_prompt_path.is_file():
        report.context_used['video_prompt_path'] = str(submitted_prompt_path)
    if cctx.source_video:
        from skills import load_skill
        from tools.review.evidence import review_appearance
        for name in inputs.get('mounted_skills') or []:
            appearance = (load_skill(name).config or {}).get('appearance_review')
            if isinstance(appearance, dict) and appearance.get('prompt'):
                review_appearance(report, cctx, cfg=cfg, vlm=ctx.vlm, model=inputs.get('vlm_model') or inputs.get('model'), work_dir=critic_dir, extract_frames=ctx._va().extract_frames, instructions=(_paths_PROJECT_ROOT / appearance['prompt']).read_text(encoding='utf-8'), sample_pairs=int(appearance.get('sample_pairs', 4)))
                break
    from tools.review.tool import _merge_issue_fixes_into_hint
    _merge_issue_fixes_into_hint(report)
    report_path = ''
    try:
        override = inputs.get('video_override')
        if override:
            stem = tools_Path(override).stem or shot_id
            filename = f'seg_{shot_id}__{stem}.json'
        else:
            filename = f'seg_{shot_id}.json'
        should_save = bool(override) or bool(inputs.get('save', True))
        if should_save:
            report_path = str(save_report(report, critic_dir, filename=filename))
            write_summary(critic_dir)
    except Exception as e:
        print(f"[vol][tool.critic] {shot_id}{' 落评审报告失败（不阻断）：'}{type(e).__name__}: {str(e)[:120]}")
    if report.appearance_review and report.appearance_review.get('status') != 'complete':
        raise RuntimeError('Appearance review incomplete; report retained at ' + report_path + '. Retry critic evaluation only; no paid video regeneration.')
    return {'shot_id': shot_id, 'action': report.action_name, 'attribution': report.attribution, 'rewrite_hint': report.rewrite_hint, 'aggregate': report.aggregate, 'flagged': report.flagged, 'scores': report.scores, 'issues': report.issues, 'video': str(review_video or ''), 'report_path': report_path, 'finished_first_frame': str(cctx.finished_first_frame) if cctx.finished_first_frame else None, 'finished_first_frame_origin': anchor_origin}
review_shot = _tool_critic
