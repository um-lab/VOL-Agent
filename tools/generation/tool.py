"""Tool tool implementation."""
from __future__ import annotations
from pathlib import Path
from typing import Callable
from typing import Optional
import hashlib
import json
import os
import re
import shutil
import time
from tools.registry import VideoDelivery as _host_VideoDelivery

def _is_ref_fetch_error(e: Exception) -> bool:
    msg = str(e).lower()
    if 'fetch images' in msg or 'image_edit' in msg:
        return True
    if 'status 403' in msg or '403 forbidden' in msg:
        return True
    if ('sign' in msg or 'signature' in msg or 'expired' in msg) and ('download' in msg or 'url' in msg or ('fetch' in msg)):
        return True
    return False

def _paths(val, ctx: 'ToolContext | None'=None) -> list[Path]:
    from tools.registry import _existing_path as _host_existing_path
    out: list[Path] = []
    dropped: list[str] = []
    values = [val] if isinstance(val,(str,Path)) else val or []
    for p in values:
        if not p:
            continue
        got = _host_existing_path(p, ctx)
        if got is not None:
            out.append(got)
        else:
            dropped.append(str(p))
    if dropped:
        print(f"{'[vol][tool] 参考图未就绪、未送入模型: '}{dropped}")
    return out

def _prompt_artifact_name(inputs: dict, out_path: Path) -> str | None:
    """Use the task ID for its final output, preserving separate prompts for shared paths."""
    final_path = inputs.get('final_path')
    node_id = inputs.get('node_id')
    if final_path and node_id and (Path(final_path) == out_path):
        return str(node_id)
    return None

def _image_canvas(inputs, provider, model):
    from math import gcd
    from models.media import parse_wxh_size
    size = str(inputs.get('size') or '1536x1024')
    dimensions = parse_wxh_size(size)
    ratio = inputs.get('aspect_ratio')
    if not ratio and dimensions:
        divisor = gcd(*dimensions)
        ratio = f'{dimensions[0] // divisor}:{dimensions[1] // divisor}'
    return (size, ratio or '16:9', dimensions)

def _tool_image_gen(inputs: dict, ctx: 'tool_gen_ToolContext'):
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from models.runtime import append_call_log_md as _llm_append_call_log_md
    from models.runtime import save_generation_prompt as _llm_save_generation_prompt
    prompt = _host_require_text(inputs, 'user_input', 'image-gen')
    out_path = inputs.get('out_path')
    if not out_path:
        raise ValueError("image-gen: 需要 inputs['out_path']（落盘路径）")
    out_png = Path(out_path)
    from models.routing import resolve
    image_binding = resolve('image',model=inputs.get('model'),channel=inputs.get('image_channel') or inputs.get('provider'))
    provider = image_binding.channel
    explicit_channel = inputs.get('image_channel') or inputs.get('provider')
    channel_options = {'channel': explicit_channel} if explicit_channel else {}
    size, aspect_ratio, native = _image_canvas(inputs, provider, inputs.get('model'))
    if _host_ready(out_png):
        print(f"{'[vol][tool.image-gen] resume 命中，复用 '}{out_png.name}")
        _llm_append_call_log_md('image-gen', note='resume 命中，复用（本次未调用生成接口）', extra={'out': out_png.name})
        _llm_save_generation_prompt('image', out_png, prompt, ctx=ctx, name=_prompt_artifact_name(inputs, out_png))
        return out_png
    refs = _paths(inputs.get('references'), ctx)
    memory_refs = _paths(inputs.get('memory_references'), ctx)
    location_refs = _paths(inputs.get('location_references'), ctx)
    fixed_image_channel = True
    if fixed_image_channel:
        for key, resolved in (('references', refs), ('memory_references', memory_refs), ('location_references', location_refs)):
            raw_paths = inputs.get(key)
            declared = [p for p in ([raw_paths] if isinstance(raw_paths,(str,Path)) else raw_paths or []) if p]
            if len(declared) != len(resolved):
                raise ValueError(f'image-gen: {key} must all exist before submitting to the selected image channel')
    raw_identity = inputs.get('references') or []
    if raw_identity and (not refs):
        print(f"[vol][tool.image-gen] {out_png.name}{'：规划了 '}{len(raw_identity)}{' 张身份参考图但全部未就绪，将按纯文生图出图（状态图会丢脸）: '}{raw_identity}")
    model = inputs.get('model') or image_binding.model
    gen_image = ctx.gen_image_fn()
    is_blocked = ctx.is_content_blocked_fn()
    sent: list[str] = []
    from models.capabilities import model_features
    quality = model_features(model).get('generation_quality',inputs.get('quality','high'))

    def _call(with_refs: bool) -> str:
        for delay in (0, 60, 120, 240):
            if delay:
                print(f'[vol][tool.image-gen] upstream image capacity exhausted; waiting {delay}s before retry', flush=True)
                time.sleep(delay)
            try:
                from models.jobs import submission_scope
                with submission_scope(str(out_png.resolve())):
                    return gen_image(prompt, model=model, aspect_ratio=aspect_ratio, size=size, quality=quality, reference_image_paths=refs or None if with_refs else None, memory_reference_image_paths=memory_refs or None if with_refs else None, location_reference_image_paths=location_refs or None if with_refs else None, on_final_prompt=sent.append,**channel_options)
            except RuntimeError as error:
                message = str(error)
                if 'RESOURCE_EXHAUSTED' not in message and 'upstream returned 429' not in message or delay == 240:
                    raise
        raise AssertionError('unreachable')
    has_ref = bool(refs or memory_refs or location_refs)
    img_log = [(f'identity[{i}]', p) for i, p in enumerate(refs)] + [(f'memory[{i}]', p) for i, p in enumerate(memory_refs)] + [(f'location[{i}]', p) for i, p in enumerate(location_refs)]
    err_for_log: Optional[str] = None
    degraded = ''
    try:
        url = _call(with_refs=True)
    except Exception as e:
        _llm_append_call_log_md('image-gen', model=str(model or ''), images=img_log, prompt=prompt, error=f'{type(e).__name__}: {e}', extra={'out': out_png.name})
        _llm_save_generation_prompt('image', out_png, prompt, ctx=ctx, name=_prompt_artifact_name(inputs, out_png))
        raise
    out_png.parent.mkdir(parents=True, exist_ok=True)
    pending = out_png.with_name(out_png.stem + '.downloading' + out_png.suffix)
    try:
        pending.unlink(missing_ok=True)
        ctx.download_fn()(url, pending)
        if not _host_ready(pending):
            raise RuntimeError('图像下载后文件未就绪')
        pending.replace(out_png)
    except Exception:
        pending.unlink(missing_ok=True)
        # Preserve the accepted task; a later retry retrieves its original result.
        raise
    ok = _host_ready(out_png)
    final_prompt = sent[-1] if sent else prompt
    _llm_append_call_log_md('image-gen', model=str(model or ''), images=img_log, prompt=final_prompt, note=degraded or None, error=None if ok else 'image-gen: 出图后产物未就绪', extra={'out': out_png.name})
    _llm_save_generation_prompt('image', out_png, final_prompt, ctx=ctx, name=_prompt_artifact_name(inputs, out_png))
    if not ok:
        raise RuntimeError(f"{'image-gen: 出图后产物未就绪 '}{out_png}")
    return out_png

def _dur_for(model: str, dur: int) -> int:
    from models.capabilities import allowed_durations, model_features
    d = dur or 8
    maximum = model_features(model).get('compat_duration_max')
    if maximum is not None and d > maximum:
        print(f'[video] configured compatibility duration limit: {d}s -> {maximum}s')
        d = maximum
    if d not in allowed_durations(model):
        raise ValueError('Requested video duration is unsupported by the configured model; replan timing explicitly')
    return d


def _cap_refs(refs: list[Path], model: str, *, reserve: int) -> list[Path]:
    from models.capabilities import max_reference_images
    if len(refs) + reserve > max_reference_images(model):
        raise ValueError('Reference roster exceeds the configured model capacity; no references were dropped')
    return refs


def bound_last_frame_path(video, last_frame_out=None) -> Path:
    video = Path(video)
    expected_stem = f'{video.stem}_last'
    if last_frame_out:
        last = Path(last_frame_out)
        if last.stem == expected_stem:
            return last
    return video.with_name(f'{expected_stem}.png')

def _tool_video_gen(inputs: dict, ctx: 'tool_gen_ToolContext') -> 'tool_gen_VideoDelivery':
    from tools.registry import VideoDelivery as _host_VideoDelivery
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from models.runtime import append_call_log_md as _llm_append_call_log_md
    from models.runtime import save_generation_prompt as _llm_save_generation_prompt
    prompt = _host_require_text(inputs, 'user_input', 'video-gen')
    out_path = inputs.get('out_path')
    if not out_path:
        raise ValueError("video-gen: 需要 inputs['out_path']（视频落点）")
    video = Path(out_path)
    last = bound_last_frame_path(video, inputs.get('last_frame_out'))
    first_out = inputs.get('first_frame_out') or inputs.get('first_frame')
    first = Path(first_out) if first_out else video.with_name(video.stem + '_first.png')
    w = inputs.get('w', 1280)
    h = inputs.get('h', 720)
    extract_last = ctx.extract_last_frame_fn()
    extract_first = ctx.extract_first_frame_fn()
    if _host_ready(video):
        if not _host_ready(last):
            extract_last(video, last)
        if first is not None and (not _host_ready(first)):
            extract_first(video, first)
        print(f"{'[vol][tool.video-gen] resume 命中，复用 '}{video.name}")
        _llm_append_call_log_md('video-gen', note='resume 命中，复用（本次未调用生成接口）', extra={'out': video.name})
        _llm_save_generation_prompt('video', video, prompt, ctx=ctx, name=_prompt_artifact_name(inputs, video))
        return _host_VideoDelivery(video=video, last_frame=last if _host_ready(last) else None)
    follow_from_video = inputs.get('follow_from_video')
    if follow_from_video and (not (first and _host_ready(first))):
        up = Path(follow_from_video)
        if not _host_ready(up):
            raise RuntimeError(f"{'video-gen: follow 上游视频缺失，无法抽首帧：'}{up}")
        if first is None:
            first = video.with_name(video.stem + '_first.png')
        if not _host_ready(first):
            up_last = up.with_name(up.stem + '_last.png')
            if not _host_ready(up_last):
                extract_last(up, up_last)
            ctx.resize_image_to_fn()(up_last, first, w, h)
    refs = _paths(inputs.get('references'), ctx)
    memory_refs = _paths(inputs.get('memory_references'), ctx)
    location_refs = _paths(inputs.get('location_references'), ctx)
    if not (first and _host_ready(first)):
        if not (refs or location_refs or memory_refs or (isinstance(prompt, str) and prompt.strip())):
            raise RuntimeError('video-gen: 无法生成视频——既没有首帧，也没有任何参考图（identity/location/memory），也没有非空文字 prompt。R2V/T2V 模式至少需要参考图或文字 prompt 之一。')
    from models.routing import resolve
    primary = inputs.get('model') or resolve('video',channel=inputs.get('video_channel') or inputs.get('provider')).model
    fallback = inputs.get('fallback_model')
    duration = inputs.get('duration', 8)
    ratio = inputs.get('ratio', '16:9')
    resolution = inputs.get('resolution') or '720p'
    is_blocked = ctx.is_content_blocked_fn()
    safety_rewrite: Optional[Callable[[str, BaseException], Optional[str]]] = inputs.get('safety_rewrite')
    gen_video = ctx.gen_video_fn()
    explicit_channel = inputs.get('video_channel') or inputs.get('provider')
    channel_options = {'channel':explicit_channel} if explicit_channel else {}
    input_first = first if _host_ready(first) else None
    sent: list[str] = []
    mode_used = {'v': 'none'}
    from models.capabilities import supports_reference_image
    from models.capabilities import supports_native_first_with_reference

    def _call(model: str, vp: str, dur: int) -> str:
        from models.capabilities import model_features
        if model_features(model).get('strict_first_frame_mode'):
            mode_used['v'] = 'strict(A)' if input_first else 'none'
            return gen_video(vp, first_frame_path=input_first, duration=dur, ratio=ratio, resolution=resolution, model=model, on_final_prompt=sent.append,**channel_options)
        native_first = supports_native_first_with_reference(model)
        can_ref = supports_reference_image(model)
        use_refs = can_ref and bool(refs or location_refs or memory_refs)
        if not use_refs:
            mode_used['v'] = 'strict(A)' if input_first else 'none(R2V/T2V)'
            return gen_video(vp, first_frame_path=input_first, duration=dur, ratio=ratio, resolution=resolution, model=model, on_final_prompt=sent.append,**channel_options)
        reserve = int(input_first is not None) + len(location_refs)
        combined = list(dict.fromkeys([*refs,*memory_refs]))
        capped = _cap_refs(combined, model, reserve=reserve)
        capped_identity = [p for p in capped if p not in memory_refs]
        capped_memory = [p for p in capped if p in memory_refs]
        if input_first and (not native_first):
            raise ValueError('Selected video model cannot combine a locked first frame with reference images; select one mode explicitly')
        elif input_first and native_first:
            mode_used['v'] = 'strict(C+，模型原生支持首帧+参考图共存)'
        else:
            mode_used['v'] = 'none(C，纯参考图)'
        return gen_video(vp, first_frame_path=input_first, reference_image_paths=capped_identity or None, memory_reference_image_paths=capped_memory or None, location_reference_image_paths=location_refs or None, duration=dur, ratio=ratio, resolution=resolution, model=model, on_final_prompt=sent.append,**channel_options)

    def _blocked(e: BaseException) -> bool:
        try:
            return bool(is_blocked(e))
        except Exception:
            return False

    def _fetch(model: str, vp: str, dur: int) -> str:
        from tools.registry import _ready as _host_ready
        from models.jobs import submission_scope
        with submission_scope(str(video.resolve())):
            url = _call(model, vp, dur)
        video.parent.mkdir(parents=True, exist_ok=True)
        pending = video.with_name(video.stem + '.downloading' + video.suffix)
        try:
            pending.unlink(missing_ok=True)
            ctx.download_fn()(url, pending)
            if not _host_ready(pending):
                raise RuntimeError(f'video-gen: {model} returned an empty video: {video}')
            pending.replace(video)
        except Exception:
            pending.unlink(missing_ok=True)
            raise
        return url
    img_log = ([('first_frame', input_first)] if input_first else []) + [(f'identity[{i}]', p) for i, p in enumerate(refs)] + [(f'location[{i}]', p) for i, p in enumerate(location_refs)] + [(f'memory[{i}]', p) for i, p in enumerate(memory_refs)]
    vid_log = [('follow_from_video', Path(follow_from_video))] if follow_from_video else []
    url = None
    used_model = primary
    used_prompt = prompt
    log_note = ''
    if fallback:
        raise ValueError('Select one provider per workflow step; recovery belongs to a workflow skill')
    try:
        url = _fetch(primary, prompt, _dur_for(primary, duration))
    except Exception as e:
        _llm_append_call_log_md('video-gen', model=primary, images=img_log, videos=vid_log, prompt=prompt, error=f'{type(e).__name__}: {e}', extra={'out': video.name, 'has_first_frame': bool(first and _host_ready(first)), 'first_frame_mode': mode_used['v']})
        _llm_save_generation_prompt('video', video, prompt, ctx=ctx, name=_prompt_artifact_name(inputs, video))
        raise
    ok = _host_ready(video)
    final_prompt = sent[-1] if sent else used_prompt
    _llm_append_call_log_md('video-gen', model=used_model, images=img_log, videos=vid_log, prompt=final_prompt, note=log_note or None, error=None if ok else 'video-gen: 出视频后产物未就绪', extra={'out': video.name, 'has_first_frame': bool(first and _host_ready(first)), 'first_frame_mode': mode_used['v']})
    _llm_save_generation_prompt('video', video, final_prompt, ctx=ctx, name=_prompt_artifact_name(inputs, video))
    if not ok:
        raise RuntimeError(f"{'video-gen: 出视频后产物未就绪 '}{video}")
    extract_last(video, last)
    if first is not None and (not _host_ready(first)):
        extract_first(video, first)
    return _host_VideoDelivery(video=video, last_frame=last if _host_ready(last) else None)

def confirmed_quality_issues(report: dict) -> list[dict]:
    """Use the final critic's explicit findings, never historical keywords/scores."""
    return [issue for issue in report.get('issues') or [] if isinstance(issue, dict) and issue.get('confirmed') is True and (issue.get('defect_type') in {'render_artifact', 'visual_quality', 'whitebox_residue'}) and str(issue.get('evidence') or '').strip()]

def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.writing')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    temp.replace(path)

def _hash(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
