"""Implementation contract."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Optional
from . import prompts as P
from . import parse_json
from . import numeric_scores
from . import aggregate
from . import SegmentTriplet
from . import SegmentContext
from . import RefineResult
from . import RefineConfig
from .mapo import MAPO

class RefineEngine:

    def __init__(self, ops, config: Optional[RefineConfig]=None, work_dir: 'str | Path'='.', mapo_db_path: 'str | Path | None'=None):
        self.ops = ops
        self.cfg = config or RefineConfig()
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        db = Path(mapo_db_path) if mapo_db_path else self.work_dir / 'mapo_db.json'
        self.mapo = MAPO(ops, self.cfg, db)

    def _log(self, msg: str) -> None:
        if self.cfg.verbose:
            print(f'[refine] {msg}')

    def _wh(self, ctx: SegmentContext) -> 'tuple[int, int] | None':
        """Implementation contract."""
        try:
            return self.ops.resolution_to_wh(ctx.resolution, ctx.ratio)
        except Exception as e:
            self._log(f"{'解析目标分辨率失败（跳过归一）：'}{type(e).__name__}: {str(e)[:100]}")
            return None

    def _norm_inplace(self, frame: Optional[Path], ctx: SegmentContext) -> Optional[Path]:
        """Implementation contract."""
        wh = self._wh(ctx)
        if frame is None or not wh:
            return frame
        try:
            self.ops.resize_image_to(Path(frame), Path(frame), wh[0], wh[1])
        except Exception as e:
            self._log(f"{'帧归一失败（保留原尺寸）：'}{type(e).__name__}: {str(e)[:100]}")
        return frame

    def _norm_copy(self, frame: Optional[Path], ctx: SegmentContext, dst: Path) -> Optional[Path]:
        """Implementation contract."""
        wh = self._wh(ctx)
        if frame is None or not wh:
            return frame
        try:
            return Path(self.ops.resize_image_to(Path(frame), dst, wh[0], wh[1]))
        except Exception as e:
            self._log(f"{'帧归一失败（用原图）：'}{type(e).__name__}: {str(e)[:100]}")
            return frame

    def _ask(self, prompt: str, *, images: 'list | None'=None, videos: 'list | None'=None, video_understanding: bool=False) -> str:
        """Implementation contract."""
        kw: dict = {}
        if self.cfg.vlm_model:
            kw['model'] = self.cfg.vlm_model
        try:
            if videos and video_understanding and self.cfg.enable_video_understanding:
                return self.ops.vlm_video(prompt, videos=videos, images=images or None, **kw)
            return self.ops.vlm(prompt, images=images or None, **kw)
        except Exception as e:
            self._log(f"{'VLM 调用失败：'}{type(e).__name__}: {str(e)[:120]}")
            return ''

    def _gen_image(self, prompt: str, *, ctx: SegmentContext, model: str, aspect_ratio: str, refs: 'list | None', out: Path) -> Optional[Path]:
        try:
            url = self.ops.gen_image(prompt, model=model, aspect_ratio=aspect_ratio, reference_image_paths=list(refs) if refs else None)
            self.ops.download(url, out)
            if not out.exists():
                return None
            return self._norm_inplace(out, ctx)
        except Exception as e:
            if self.ops.is_content_blocked(e):
                self._log(f"{'出图被内容审核拦截，跳过：'}{str(e)[:120]}")
            else:
                self._log(f"{'出图失败：'}{type(e).__name__}: {str(e)[:120]}")
            return None

    def _resynth(self, video_prompt: str, begin: Path, end: Optional[Path], ctx: SegmentContext, out: Path) -> Optional[Path]:
        """Implementation contract."""
        try:
            begin = self._norm_copy(begin, ctx, out.with_name(out.stem + '_beginN.png')) or begin
            if end is not None:
                end = self._norm_copy(end, ctx, out.with_name(out.stem + '_endN.png')) or end
                url = self.ops.gen_video(video_prompt, first_frame_path=begin, last_frame_path=end, duration=ctx.duration, ratio=ctx.ratio, resolution=ctx.resolution, model=ctx.video_model)
            else:
                url = self.ops.gen_video(video_prompt, first_frame_path=begin, duration=ctx.duration, ratio=ctx.ratio, resolution=ctx.resolution, model=ctx.video_model)
            self.ops.download(url, out)
            return out if out.exists() else None
        except Exception as e:
            if self.ops.is_content_blocked(e):
                self._log(f"{'重合成被内容审核拦截，跳过：'}{str(e)[:120]}")
            else:
                self._log(f"{'重合成失败：'}{type(e).__name__}: {str(e)[:120]}")
            return None

    @staticmethod
    def _image_mapping(refs: 'list[Path]') -> str:
        if not refs:
            return 'Image 1 is the generated candidate frame. No reference images.'
        lines = ['Image 1 is the generated candidate frame (the one being judged).']
        for i, r in enumerate(refs, start=2):
            lines.append(f'Image {i} is a reference: {Path(r).stem}')
        return '\n'.join(lines)

    def _extract_frame_states(self, scene: str, frame_prompt: str, frame: Path) -> dict:
        out = self._ask(P.extract_frame_states(scene, frame_prompt), images=[frame])
        try:
            return parse_json(out)
        except Exception:
            return {}

    def _judge_frame(self, ctx: SegmentContext, frame_prompt: str, frame: Path, frame_states: dict) -> dict:
        refs = list(ctx.reference_images)
        out = self._ask(P.judge_frame(ctx.scene_description, ctx.relevant_scenes_text, frame_prompt, self._image_mapping(refs), json.dumps(frame_states, ensure_ascii=False), ctx.prior_states_text), images=[frame] + refs)
        try:
            return parse_json(out)
        except Exception:
            return {}

    def _extract_video_states(self, video: Path, ctx: SegmentContext, begin_states: dict) -> dict:
        out = self._ask(P.extract_video_states(ctx.scene_description, json.dumps(begin_states, ensure_ascii=False)), videos=[video], video_understanding=True)
        try:
            return parse_json(out)
        except Exception:
            return {}

    def _judge_video(self, ctx: SegmentContext, video_prompt: str, video: Path, video_states: dict, has_end: bool) -> dict:
        videos: list = []
        if ctx.prev_video is not None:
            videos.append(ctx.prev_video)
        videos.append(video)
        out = self._ask(P.judge_video(ctx.scene_description, video_prompt, json.dumps(video_states, ensure_ascii=False), ctx.prev_scene_description, ctx.prev_states_text, has_prev_video=ctx.prev_video is not None, has_end_frame=has_end), videos=videos, video_understanding=True)
        try:
            return parse_json(out)
        except Exception:
            return {}

    def boundary_frame_self_improve(self, frame: Path, *, ctx: SegmentContext, frame_prompt: str, iters: Optional[int]=None, edit_only: bool=False, tag: str='frame') -> 'tuple[Path, dict, dict, int]':
        """Implementation contract."""
        iters = self.cfg.frame_iters if iters is None else iters
        best_frame = frame
        best_prompt = frame_prompt
        best_states = self._extract_frame_states(ctx.scene_description, best_prompt, frame)
        best_scores = self._judge_frame(ctx, best_prompt, frame, best_states)
        best_agg = aggregate(best_scores)
        n = 1
        if not numeric_scores(best_scores):
            self._log(f"[{tag}{'] 无法评估帧（judge 返回空），跳过帧级改进'}")
            return (best_frame, best_states, best_scores, n)
        self._log(f"[{tag}{'] 初始帧 Agg='}{best_agg:.2f}")
        for it in range(iters):
            if best_agg >= self.cfg.early_stop:
                break
            if n >= self.cfg.max_frame_candidates:
                break
            feedback = str(best_scores.get('reasoning', ''))
            mode, edit_prompt, refined = self.mapo.optimize_frame(ctx.scene_description, best_prompt, best_scores, feedback)
            if edit_only and (mode != 'edit' or not edit_prompt):
                mode, edit_prompt = ('edit', f'Edit the image to fix ONLY the following issues while preserving everything else exactly: {feedback[:500]}')
            for b in range(self.cfg.batch):
                if n >= self.cfg.max_frame_candidates:
                    break
                out = self.work_dir / f'{tag}_it{it}_c{b}.png'
                if mode == 'edit':
                    cand = self._gen_image(edit_prompt, ctx=ctx, model=ctx.image_model, aspect_ratio=ctx.ratio, refs=[best_frame] + list(ctx.reference_images), out=out)
                    cand_prompt = best_prompt
                else:
                    cand = self._gen_image(refined, ctx=ctx, model=ctx.image_model, aspect_ratio=ctx.ratio, refs=list(ctx.reference_images), out=out)
                    cand_prompt = refined
                if cand is None:
                    continue
                n += 1
                cs = self._extract_frame_states(ctx.scene_description, cand_prompt, cand)
                cq = self._judge_frame(ctx, cand_prompt, cand, cs)
                ca = aggregate(cq)
                if mode != 'edit':
                    self.mapo.record('frame', best_prompt, refined, best_scores, cq)
                self._log(f"[{tag}] it{it} {mode}{' 候选 Agg='}{ca:.2f}（best={best_agg:.2f}）")
                if ca > best_agg:
                    best_frame, best_states, best_scores, best_agg = (cand, cs, cq, ca)
                    if mode != 'edit':
                        best_prompt = refined
        self._log(f"[{tag}{'] 帧级完成 best Agg='}{best_agg:.2f}{'，候选数='}{n}")
        return (best_frame, best_states, best_scores, n)

    def video_segment_self_improve(self, triplet: SegmentTriplet, ctx: SegmentContext, begin_states: dict) -> RefineResult:
        tag = ctx.seg_id
        begin_frame = triplet.begin_frame
        best_video = triplet.video
        best_prompt = ctx.video_prompt
        best_end = triplet.end_frame
        has_end = triplet.end_frame is not None
        best_states = self._extract_video_states(best_video, ctx, begin_states)
        best_scores = self._judge_video(ctx, best_prompt, best_video, best_states, has_end=best_end is not None)
        best_agg = aggregate(best_scores)
        n_video = 1
        n_frame = 0
        changed = False
        result = RefineResult(video=best_video, begin_frame=begin_frame, end_frame=best_end, video_prompt=best_prompt, video_states=best_states, video_scores=best_scores, n_video_candidates=n_video, n_frame_candidates=0, changed=False)
        if not numeric_scores(best_scores):
            self._log(f"[{tag}{'] 无法评估视频（judge 返回空），跳过视频级改进'}")
            return result
        self._log(f"[{tag}{'] 初始视频 Agg='}{best_agg:.2f}")
        for it in range(self.cfg.video_iters):
            if best_agg >= self.cfg.early_stop:
                break
            if n_video >= self.cfg.max_video_candidates:
                break
            feedback = str(best_scores.get('reasoning', ''))
            if it == 0 and (ctx.external_feedback or '').strip():
                feedback = (feedback + '\n[External critic feedback]\n' + ctx.external_feedback.strip()).strip()
            refined_prompt = self.mapo.optimize_video(ctx.scene_description, best_prompt, best_scores, feedback, video_model=ctx.video_model)
            resynth_end = best_end
            if not has_end:
                cur_end = self.work_dir / f'{tag}_curend_it{it}.png'
                try:
                    self.ops.extract_last_frame(best_video, cur_end)
                except Exception as e:
                    self._log(f"[{tag}{'] 抽末帧失败：'}{type(e).__name__}: {str(e)[:100]}")
                    cur_end = None
                if cur_end is not None and cur_end.exists():
                    imp_end, _, _, nfc = self.boundary_frame_self_improve(cur_end, ctx=ctx, frame_prompt=best_prompt, edit_only=True, tag=f'{tag}_endimp_it{it}')
                    n_frame += nfc
                    resynth_end = imp_end
            out = self.work_dir / f'{tag}_v_it{it}.mp4'
            cand_video = self._resynth(refined_prompt, begin_frame, resynth_end, ctx, out)
            if cand_video is None:
                continue
            n_video += 1
            cs = self._extract_video_states(cand_video, ctx, begin_states)
            cq = self._judge_video(ctx, refined_prompt, cand_video, cs, has_end=resynth_end is not None)
            ca = aggregate(cq)
            self.mapo.record('video', best_prompt, refined_prompt, best_scores, cq)
            self._log(f"[{tag}] it{it}{' 视频候选 Agg='}{ca:.2f}（best={best_agg:.2f}）")
            if ca > best_agg:
                best_video, best_states, best_scores, best_agg = (cand_video, cs, cq, ca)
                best_prompt = refined_prompt
                best_end = resynth_end
                changed = True
        if best_end is None:
            ef = self.work_dir / f'{tag}_end_final.png'
            try:
                self.ops.extract_last_frame(best_video, ef)
                best_end = ef if ef.exists() else None
            except Exception as e:
                self._log(f"[{tag}{'] 末帧兜底抽取失败：'}{type(e).__name__}: {str(e)[:100]}")
                best_end = None
        self._log(f"[{tag}{'] 视频级完成 best Agg='}{best_agg:.2f}{'，视频候选='}{n_video}{'，帧候选='}{n_frame}，changed={changed}")
        result.video = best_video
        result.end_frame = best_end
        result.video_prompt = best_prompt
        result.video_states = best_states
        result.video_scores = best_scores
        result.n_video_candidates = n_video
        result.n_frame_candidates = n_frame
        result.changed = changed
        return result

    def refine_segment(self, triplet: SegmentTriplet, ctx: SegmentContext) -> RefineResult:
        """Implementation contract."""
        begin_frame = triplet.begin_frame
        begin_states = self._extract_frame_states(ctx.scene_description, ctx.begin_frame_prompt, begin_frame)
        n_begin = 0
        if self.cfg.improve_begin_frame:
            begin_frame, begin_states, begin_scores, n_begin = self.boundary_frame_self_improve(begin_frame, ctx=ctx, frame_prompt=ctx.begin_frame_prompt, tag=f'{ctx.seg_id}_begin')
        else:
            begin_scores = {}
        triplet = SegmentTriplet(video=triplet.video, begin_frame=begin_frame, end_frame=triplet.end_frame)
        result = self.video_segment_self_improve(triplet, ctx, begin_states)
        result.begin_frame = begin_frame
        result.frame_states = begin_states
        result.frame_scores = begin_scores
        result.n_frame_candidates += n_begin
        return result
