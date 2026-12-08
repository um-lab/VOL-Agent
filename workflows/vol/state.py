from __future__ import annotations
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
import json
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Optional
from vol.program import Film as _model_Film
from vol.program import Shot as _model_Shot
from vol.paths import TOOLS_ROOT as _paths_TOOLS_ROOT

@dataclass
class FilmState:
    film: _model_Film
    run_dir: Path
    artifacts_index: dict[str, dict[str, str]] = field(default_factory=dict)
    plan_todo: list[dict] = field(default_factory=list)
    planning_done: bool = False
    _index_path: Optional[Path] = None
    _todo_path: Optional[Path] = None

    def load_index(self) -> None:
        p = self._resolve_index_path()
        if p.exists() and p.stat().st_size > 0:
            try:
                self.artifacts_index = json.loads(p.read_text(encoding='utf-8'))
            except (json.JSONDecodeError, OSError) as exc:
                raise RuntimeError(f"{'resume 产物索引损坏：'}{p}") from exc
        for node_id, rec in self.artifacts_index.items():
            if not isinstance(rec, dict):
                continue
            for slot, path in rec.items():
                if path:
                    self._sync_to_film(node_id, slot, str(path))

    def save_index(self) -> None:
        from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
        p = self._resolve_index_path()
        _state_io_write_json_atomic(p, self.artifacts_index)

    def _resolve_index_path(self) -> Path:
        if self._index_path is None:
            self._index_path = self.run_dir / 'artifacts_index.json'
        return self._index_path

    def register(self, node_id: str, slot: str, path: Path) -> None:
        if not node_id or not slot or (not path):
            return
        rec = self.artifacts_index.setdefault(node_id, {})
        rec[slot] = str(path)
        self.save_index()
        self._sync_to_film(node_id, slot, str(path))

    def get(self, node_id: str, slot: str) -> Optional[str]:
        return self.artifacts_index.get(node_id, {}).get(slot)

    def _sync_to_film(self, node_id: str, slot: str, path: str) -> None:
        ent = self.film.find_entity(node_id)
        if ent is not None:
            if slot in ('image', 'memory_image', 'identity_image', 'final'):
                ent.memory_image = path
            elif slot.startswith('state_image:'):
                st = slot.split(':', 1)[1].strip()
                if st:
                    ent.state_references[st] = path
                    if not (ent.state_reference_desc or {}).get(st):
                        declared = (getattr(ent, 'states', None) or {}).get(st, '')
                        if declared:
                            ent.state_reference_desc[st] = declared
                    if not ent.memory_image:
                        declared_keys = getattr(ent, 'states', None) or {}
                        first = next(iter(declared_keys), None)
                        if first and first in ent.state_references:
                            ent.memory_image = ent.state_references[first]
                        elif not declared_keys:
                            ent.memory_image = path
            return
        sc = self.film.find_scene(node_id)
        if sc is not None:
            if slot in ('image', 'location_ref', 'anchor_image', 'final'):
                sc.anchor_image = path
            return
        shot = self._find_shot(node_id)
        if shot is not None:
            if slot in ('video', 'final'):
                shot.video = path
            elif slot == 'first_frame':
                shot.first_frame = path
            elif slot == 'last_frame':
                shot.last_frame = path
            return

    def _find_shot(self, shot_id: str) -> Optional[_model_Shot]:
        for sh in self.film.all_shots():
            if sh.id == shot_id:
                return sh
        return None

    def load_todo(self) -> None:
        path = self._resolve_todo_path()
        if path.is_file():
            try:
                data = json.loads(path.read_text())
                self.plan_todo = list(data.get('tasks', []))
                self.planning_done = bool(data.get('planning_done', False))
            except (json.JSONDecodeError, OSError, TypeError, AttributeError) as exc:
                raise RuntimeError('Invalid task plan: ' + str(path)) from exc

    def save_todo(self) -> None:
        from vol.artifacts import write_json_atomic
        write_json_atomic(self._resolve_todo_path(), {'planning_done': self.planning_done, 'tasks': self.plan_todo})

    def _resolve_todo_path(self) -> Path:
        if self._todo_path is None:
            self._todo_path = self.run_dir / 'plan_todo.json'
        return self._todo_path

    def mark_done(self, index: int) -> None:
        if 0 <= index < len(self.plan_todo):
            self.plan_todo[index]['status'] = 'done'
            self.save_todo()

    def identity_refs_for_shot(self, shot_id: str) -> list[Path]:
        from workflows.vol.tasks import _appearances_from_run as _local_appearances_from_run
        from workflows.vol.tasks import _entity_identity_refs as _local_entity_identity_refs
        shot = self._find_shot(shot_id)
        if shot is None:
            return []
        scene = next((sc for sc in self.film.scenes if sc.id == shot.scene_id), None)
        if scene is None:
            return []
        apps = _local_appearances_from_run(self.run_dir, shot, scene, film=self.film)
        return _local_entity_identity_refs(shot, scene, self.film, state_by_entity=shot.entity_state or None, appearance_by_entity=apps)

    def location_ref_for_scene(self, scene_id: str) -> Optional[Path]:
        from tools.registry import _ready as _host_ready
        rec = self.artifacts_index.get(scene_id) or {}
        for slot in ('image', 'location_ref', 'anchor_image', 'final'):
            p = rec.get(slot)
            if p and _host_ready(Path(p)):
                return Path(p)
        sc = self.film.find_scene(scene_id)
        if sc is not None and sc.anchor_image and _host_ready(Path(sc.anchor_image)):
            return Path(sc.anchor_image)
        return None

    def follow_target_video(self, shot_id: str) -> Optional[Path]:
        from vol.program import Follow as _model_Follow
        from tools.registry import _ready as _host_ready
        shot = self._find_shot(shot_id)
        if shot is None:
            return None
        for edge in shot.resolved_inputs or []:
            if isinstance(edge, _model_Follow) and edge.target is not None:
                up = edge.target
                v = self.get(up.id, 'video')
                if v and _host_ready(Path(v)):
                    return Path(v)
                if up.video and _host_ready(Path(up.video)):
                    return Path(up.video)
                return None
        return None

    def resolve_relative_path(self, rel: str) -> Path:
        if not isinstance(rel, str) or not rel.strip():
            raise ValueError(f"{'artifacts 路径必须是非空字符串，实际='}{rel!r}")
        s = rel.strip()
        p_raw = Path(s)
        if p_raw.is_absolute():
            raise ValueError(f"{'artifacts 路径必须是相对路径（相对 run_dir），LLM 给出了绝对路径：'}{s!r}")
        if '..' in p_raw.parts:
            raise ValueError(f"{'artifacts 路径不允许包含 `..`（沙箱越界风险）：'}{s!r}")
        abs_p = (self.run_dir / p_raw).resolve()
        try:
            abs_p.relative_to(self.run_dir.resolve())
        except ValueError as e:
            raise ValueError(f"{'artifacts 路径解析后越出 run_dir 沙箱：'}{abs_p}{' 不在 '}{self.run_dir}{' 之内'}") from e
        return abs_p

    def within_sandbox(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.run_dir.resolve())
            return True
        except ValueError:
            return False
_REVIEW_PLAN_SYSTEM = (_paths_PROJECT_ROOT / 'skills/prompts' / 'review_plan.txt').read_text(encoding='utf-8')

class RunLog:

    def __init__(self, out_dir: Path, meta: dict):
        self.out_dir = Path(out_dir)
        self.meta = meta
        self.images: list[dict] = []
        self.videos: list[dict] = []
        self._prev_images: dict[tuple, dict] = {}
        self._prev_videos: dict[str, dict] = {}
        self._load_prev()

    def _load_prev(self) -> None:
        import json
        p = self.out_dir / 'render_manifest.json'
        if not p.exists():
            return
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            return
        for r in data.get('images', []):
            self._prev_images[r.get('kind'), r.get('target')] = r
        for r in data.get('videos', []):
            if r.get('shot_id'):
                self._prev_videos[r['shot_id']] = r

    @staticmethod
    def _merge_reuse(rec: dict, prev: Optional[dict]) -> dict:
        if '复用' not in str(rec.get('action') or '') or not prev:
            return rec
        merged = dict(prev)
        if rec.get('output'):
            merged['output'] = rec['output']
        orig = str(prev.get('action') or '').split('（resume 复用）')[0].strip()
        merged['action'] = f"{orig}{'（resume 复用）'}" if orig and '复用' not in orig else str(rec.get('action') or '')
        return merged

    def add_image(self, rec: dict) -> None:
        rec = self._merge_reuse(rec, self._prev_images.get((rec.get('kind'), rec.get('target'))))
        self.images.append(rec)
        self.flush()

    def add_video(self, rec: dict) -> None:
        rec = self._merge_reuse(rec, self._prev_videos.get(rec.get('shot_id')))
        self.videos.append(rec)
        self.flush()

    def flush(self) -> None:
        import json
        self.out_dir.mkdir(parents=True, exist_ok=True)
        data = {'meta': self.meta, 'images': self.images, 'videos': self.videos}
        (self.out_dir / 'render_manifest.json').write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (self.out_dir / 'render_log.md').write_text(self._render_md(), encoding='utf-8')

    def _render_md(self) -> str:
        m = self.meta
        L: list[str] = []
        L.append(f"{'# 渲染复盘日志 — '}{m.get('title') or '(untitled)'}")
        L.append('')
        L.append(f"{'- 目标规格：'}{m.get('w')}x{m.get('h')}@{m.get('fps')}fps （resolution={m.get('resolution')}, ratio={m.get('ratio')}）")
        L.append(f"- image_model：{m.get('image_model')}")
        L.append(f"- video_model：cut→{m.get('video_model')} / follow→{m.get('follow_video_model')}")
        L.append(f"{'- 全局风格：'}{m.get('style_source')} —— {m.get('style')}")
        L.append('')
        L.append('## 一、锚定图 / 首帧（图片模型）')
        if not self.images:
            L.append('（无）')
        for r in self.images:
            L.append(f"\n### [{r.get('kind')}] {r.get('target')} — {r.get('action')}")
            if r.get('model'):
                L.append(f"{'- 模型：'}{r['model']}")
            if r.get('mode'):
                L.append(f"{'- 模式：'}{r['mode']}")
            refs = r.get('refs') or []
            if refs:
                L.append('- 参考条件：' + '；'.join(refs))
            elif r.get('action') == '生成':
                L.append('- 参考条件：无（zero-shot 纯文生图）')
            if r.get('source'):
                L.append(f"{'- 来源：'}{r['source']}")
            L.append(f"{'- 输出：'}{r.get('output')}")
            if r.get('prompt'):
                L.append(f"{'- prompt（写作产出）：'}{r['prompt']}")
            full = r.get('prompt_sent')
            if full and full != r.get('prompt'):
                L.append(f"{'- 实际下发 prompt（含 @标签绑定前缀，供debug）：'}{full}")
            tag_map = r.get('ref_tag_map') or []
            if tag_map:
                L.append('- @imageN 对照表（供 debug 核对编号，与实际发图顺序一一对应）：')
                for line in tag_map:
                    L.append(f'    - {line}')
        L.append('\n## 二、逐镜（视频模型）')
        if not self.videos:
            L.append('（无）')
        for r in self.videos:
            L.append(f"\n### [{r.get('shot_id')}] {r.get('edge')} → {r.get('model_used')}  {r.get('duration')}s — {r.get('action')}")
            if r.get('model_requested') and r.get('model_requested') != r.get('model_used'):
                L.append(f"{'- 模型：请求 '}{r['model_requested']}{' → 实际 '}{r['model_used']}（{r.get('fallback_reason') or '降级'}）")
            elif r.get('model_used'):
                L.append(f"{'- 模型：'}{r['model_used']}")
            if r.get('mode'):
                L.append(f"{'- 模式：'}{r['mode']}")
            if r.get('first_frame_source'):
                L.append(f"{'- 首帧来源：'}{r['first_frame_source']}")
            vrefs = r.get('video_refs') or []
            if vrefs:
                L.append('- 视频参考图：' + '；'.join(vrefs))
            if r.get('dialogue'):
                L.append(f"{'- 台词（走口型+配音，不出字幕）：'}{r['dialogue']}")
            if r.get('output'):
                L.append(f"{'- 输出：'}{r['output']}")
            if r.get('video_prompt_sent'):
                L.append(f"{'- video_prompt（写作产出，未含图片绑定前缀）：'}{r['video_prompt_sent']}")
            full = r.get('video_prompt_full_sent')
            if full and full != r.get('video_prompt_sent'):
                L.append(f"{'- 实际下发 video_prompt（含 @标签绑定前缀，供debug）：'}{full}")
            tag_map = r.get('ref_tag_map') or []
            if tag_map:
                L.append('- @imageN 对照表（供 debug 核对编号，与实际发图顺序一一对应）：')
                for line in tag_map:
                    L.append(f'    - {line}')
        return '\n'.join(L) + '\n'

def _ready(p: Path) -> bool:
    if not p:
        return False
    q = Path(p)
    return q.is_file() and q.stat().st_size > 0
