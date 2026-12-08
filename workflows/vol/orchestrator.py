from __future__ import annotations
from models.capabilities import model_features
import json
from pathlib import Path
from typing import Callable
from typing import Optional
from skills import list_skills as _list_skills
from skills import load_skill as _load_skill
from vol.program import Film as _model_Film
from vol.program import Shot as _model_Shot
from tools.registry import ToolContext as _host_ToolContext
from models.runtime import VLMFn as _llm_VLMFn
from workflows.vol import tasks as _tasks, review as _review

class Orchestrator:
    """Compile the production task list and execute its pending tasks."""

    def __init__(self, film: _model_Film, *, out_dir: Path, tool_ctx: _host_ToolContext, image_model: str, video_model: str, follow_video_model: str, llm_model: Optional[str], vlm_model: Optional[str], vlm: Optional[_llm_VLMFn], w: int, h: int, ratio: str, resolution: str, fps: int, on_shot_rendered: Optional[Callable[..., object]]=None, stop_after_n_tasks: Optional[int]=None, style_reference_videos: Optional[list[str]]=None, selected_styles: Optional[list[str]]=None, blender_previs: bool=False, previs_initial_first_frame: bool=False, assets_only: bool=False, blender_mcp_host: Optional[str]=None, blender_mcp_port: Optional[int]=None):
        from workflows.vol.state import FilmState as _local_FilmState
        from models.runtime import default_vlm as _llm_default_vlm
        self.film = film
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.ctx = tool_ctx
        self.image_model = image_model
        self.video_model = video_model
        self.follow_video_model = follow_video_model
        self.llm_model = llm_model
        self.vlm_model = vlm_model
        self.vlm = vlm or _llm_default_vlm
        self.w, self.h = (w, h)
        self.ratio, self.resolution, self.fps = (ratio, resolution, fps)
        self.on_shot_rendered = on_shot_rendered
        self.stop_after_n_tasks = stop_after_n_tasks
        self.assets_only = assets_only
        self.style_reference_videos = [str(p) for p in style_reference_videos or [] if p]
        self.selected_styles = list(selected_styles or [])
        self.blender_previs = blender_previs
        from tools.blender_remote import endpoint
        self.blender_mcp_host, self.blender_mcp_port = endpoint(host=blender_mcp_host, port=blender_mcp_port)
        self.previs_initial_first_frame = bool(previs_initial_first_frame)
        if self.previs_initial_first_frame and (not blender_previs or not model_features(video_model).get('initial_first_frame')):
            raise ValueError('initial previs first frame requires Blender previs and a whole-video reference adapter')
        self.run_dir = self.out.parent
        self.state = _local_FilmState(film=film, run_dir=self.run_dir)
        self.state.load_index()
        self.state.load_todo()
        try:
            setattr(self.ctx, 'film_state', self.state)
        except (AttributeError, TypeError):
            pass

    def _stage_skill(self, stage: str, purpose: str):
        from workflows.vol.planner import default_workflow
        name = self.ctx.workflow_skills.get(stage) or default_workflow(stage)
        return _load_skill(name) if name else None
    _NO_SUBTITLE = '[Overlay text constraint] Do not add subtitles, captions, dialogue text, speech bubbles, watermarks or extra title cards. Preserve any diegetic writing explicitly required by the beat, such as a readable sign, letter, book page or banner. Spoken dialogue is heard and performed, not overlaid as captions.'

    def _compose_video_base(self, shot: _model_Shot) -> str:
        vp = (shot.video_prompt or '').strip()
        if self._NO_SUBTITLE in vp:
            return vp
        return vp + ' ' + self._NO_SUBTITLE if vp else self._NO_SUBTITLE

    def _follow_target(self, shot: _model_Shot) -> Optional[_model_Shot]:
        from vol.program import Follow as _model_Follow
        for edge in shot.resolved_inputs or []:
            if isinstance(edge, _model_Follow):
                return edge.target
        return None
    _PLAN_PATH_KEYS = ('out_path', 'final_path', 'work_dir', 'first_frame', 'first_frame_out', 'last_frame', 'last_frame_out', 'data_path', 'source_path', 'dest_path', 'video_override', 'before_video', 'after_video')
    _PLAN_PATH_LIST_KEYS = ('images', 'image_paths', 'data_paths', 'candidates', 'references', 'memory_references', 'location_references')

    def _resolve_plan_step_paths(self, override: dict) -> dict:

        def _one(v):
            if isinstance(v, str) and v.strip():
                if Path(v).is_absolute():
                    return v
                return str(self.state.resolve_relative_path(v))
            return v
        out: dict = {}
        for k, v in override.items():
            if k in self._PLAN_PATH_KEYS:
                out[k] = _one(v)
            elif k in self._PLAN_PATH_LIST_KEYS and isinstance(v, list):
                out[k] = [_one(x) for x in v]
            else:
                out[k] = v
        return out

    def _execute_item(self, item: dict, task_text: str, context: dict):
        from workflows.vol.tasks import CONCAT_NODE_ID as _local_CONCAT_NODE_ID
        from workflows.vol.executor import resolve_and_run as _executor_resolve_and_run
        material = self.film if item['node_id'] == _local_CONCAT_NODE_ID else context.get('base_material') or task_text
        return _executor_resolve_and_run(task_text, context=context, tool_ctx=self.ctx, material=material)

    def run(self) -> None:
        from workflows.vol.tasks import CONCAT_NODE_ID as _local_CONCAT_NODE_ID
        from workflows.vol.tasks import _is_review_node as _local_is_review_node
        from workflows.vol.tasks import _review_node_id as _local_review_node_id
        from workflows.vol.tasks import _review_shot_id as _local_review_shot_id
        if not self.state.planning_done:
            raise RuntimeError('RUN requires a complete static task list; run BUILD first')
        _tasks._validate_static_plan(self)
        for index, item in enumerate(self.state.plan_todo):
            if item.get('status') != 'done' or _local_is_review_node(item['node_id']):
                continue
            ready, missing = _tasks._task_outputs_ready(self, item)
            if self.film.find_scene(item['node_id']) and (missing == ['whitebox_asset'] or (ready and getattr(self, 'blender_previs', False) and (not self.state.get(item['node_id'], 'whitebox_manifest')))):
                _tasks._ensure_scene_whitebox(self, item['node_id'])
                ready, _ = _tasks._task_outputs_ready(self, item)
            if not ready:
                for later in self.state.plan_todo[index:]:
                    later['status'] = 'pending'
                self.state.save_todo()
                break
        cursor = 0
        while cursor < len(self.state.plan_todo) and self.state.plan_todo[cursor].get('status') == 'done':
            cursor += 1
        limit = self.stop_after_n_tasks
        if limit is not None:
            print(f'[vol][orch] stop_after_n_tasks={limit} — will run only up to {limit} task(s) then stop (development mode).')
        executed = 0
        while True:
            if cursor >= len(self.state.plan_todo):
                print(f'[vol][orch] completed {executed} task(s) this session')
                break
            if limit is not None and executed >= limit:
                print(f'[vol][orch] reached stop_after_n_tasks={limit}, stopping early')
                break
            item = self.state.plan_todo[cursor]
            if getattr(self, 'assets_only', False) and (not (self.film.find_entity(item['node_id']) is not None or self.film.find_scene(item['node_id']) is not None)):
                cursor += 1
                continue
            if self.ctx.stop_after_whitebox and (item['node_id'] == _local_CONCAT_NODE_ID or _local_is_review_node(item['node_id'])):
                cursor += 1
                continue
            if item.get('status') == 'done':
                cursor += 1
                continue
            print(f"\n[vol][orch] executing task [{cursor + 1:02d}/{len(self.state.plan_todo)}] node_id={item['node_id']!r}")
            from tools.blender.assets import identity_inputs_ready
            if self.film.find_entity(item['node_id']) is not None and identity_inputs_ready(self.run_dir, item['node_id']):
                _tasks._ensure_entity_whitebox(self, item['node_id'])
                ready, missing = _tasks._task_outputs_ready(self, item)
                if not ready:
                    raise RuntimeError('Identity reuse still lacks native production assets: ' + str(missing))
                self.state.mark_done(cursor)
                executed += 1
                cursor += 1
                continue
            if _local_is_review_node(item['node_id']):
                sid = _local_review_shot_id(item['node_id'])
                shot_item = next((it for it in self.state.plan_todo if it.get('node_id') == sid), {'node_id': sid, 'artifacts': {}})
                try:
                    _tt, _abs = _tasks._compose_task_description(self, shot_item)
                    review_ctx = _tasks._shared_context_for(self, shot_item, _abs)
                except Exception as e:
                    raise RuntimeError(f"review {sid}{' could not assemble context'}") from e
                _review._execute_review_item(self, item, review_ctx)
                self.state.mark_done(cursor)
                executed += 1
                cursor += 1
                continue
            try:
                task_text, abs_artifacts = _tasks._compose_task_description(self, item)
            except ValueError as e:
                raise RuntimeError(f"{'orchestrator: could not construct task description for todo['}{cursor}{']: '}{type(e).__name__}: {e}") from e
            context = _tasks._shared_context_for(self, item, abs_artifacts)
            sh_pre = self.state._find_shot(item['node_id'])
            if sh_pre is not None:
                if abs_artifacts.get('video') is not None:
                    sh_pre.video = str(abs_artifacts['video'])
                if abs_artifacts.get('first_frame') is not None:
                    sh_pre.first_frame = str(abs_artifacts['first_frame'])
                if abs_artifacts.get('last_frame') is not None:
                    sh_pre.last_frame = str(abs_artifacts['last_frame'])
            try:
                res = self._execute_item(item, task_text, context)
            except Exception as exc:
                from vol.context import WhiteboxReady
                from vol.context import WhiteboxDraftReady
                if not self.ctx.stop_after_whitebox or not isinstance(exc, WhiteboxReady):
                    raise
                if sh_pre is None:
                    raise RuntimeError('Whitebox boundary is only valid for shot nodes') from exc
                if isinstance(exc, WhiteboxDraftReady):
                    from tools.blender.continuity import record_draft
                    record_draft(self, sh_pre, exc.work_dir)
                    sh_pre.video = sh_pre.first_frame = sh_pre.last_frame = None
                    executed += 1
                    break
                from tools.blender.continuity import record_preview
                record_preview(self, sh_pre, exc.work_dir)
                sh_pre.video = sh_pre.first_frame = sh_pre.last_frame = None
                executed += 1
                cursor += 1
                continue
            shot_reported = _tasks._record_artifacts(self, item, abs_artifacts, res, context)
            _tasks._ensure_entity_whitebox(self, item['node_id'])
            _tasks._ensure_scene_whitebox(self, item['node_id'])
            ready, missing = _tasks._task_outputs_ready(self, item)
            if not ready:
                raise RuntimeError(f"{'RUN task '}{item['node_id']}{' did not produce required files: '}{missing}{'; keeping pending for retry on resume'}")
            self.state.mark_done(cursor)
            if shot_reported is not None:
                inserted = _review._enqueue_review_task(self, shot_reported, cursor)
                if inserted:
                    print(f"{'[vol][orch] Added review task for '}{shot_reported.id}{' : '}{_local_review_node_id(shot_reported.id)!r}")
            if shot_reported is not None and self.on_shot_rendered is not None:
                sc = next((s for s in self.film.scenes if s.id == shot_reported.scene_id), None)
                if sc is not None:
                    try:
                        self.on_shot_rendered(shot_reported, sc, self.film, None)
                    except Exception as e:
                        print(f"{'[vol][orch] on_shot_rendered callback failed (non-blocking): '}{type(e).__name__}: {str(e)[:160]}")
            executed += 1
            cursor += 1
        if self.ctx.stop_after_whitebox:
            from tools.blender.continuity import assemble_preview
            assemble_preview(self)

    def compile_tasks(self):
        return _tasks.compile_tasks(self)

    def _archive_review_candidate(self, *args, **kwargs):
        return _review._archive_review_candidate(self, *args, **kwargs)

    def _failed_video_prompt_text(self, *args, **kwargs):
        return _review._failed_video_prompt_text(self, *args, **kwargs)

    def _run_review_plan(self, *args, **kwargs):
        return _review._run_review_plan(self, *args, **kwargs)
