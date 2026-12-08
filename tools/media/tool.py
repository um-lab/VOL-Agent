"""Tool tool implementation."""
from __future__ import annotations
import hashlib
import json
import re
from pathlib import Path
import time
from typing import Optional
from vol.paths import PROJECT_ROOT as _paths_PROJECT_ROOT
_LIST_DIR_CAP = 200

def _as_path(raw) -> Optional[Path]:
    if not raw:
        return None
    try:
        p = Path(str(raw).strip().strip('"\''))
    except (TypeError, ValueError):
        return None
    return p if str(p).strip() else None

def _tool_list_dir(inputs: dict, ctx: 'tool_ext_ToolContext') -> str:
    raw = inputs.get('path') or inputs.get('user_input') or ''
    root = _as_path(raw)
    if root is None or not root.is_dir():
        print(f"{'[vol][tool.list-dir] 不是目录，返回空：'}{raw!r}")
        return ''
    pattern = str(inputs.get('glob') or '').strip() or '*'
    recursive = bool(inputs.get('recursive', True))
    it = root.rglob(pattern) if recursive else root.glob(pattern)
    out: list[str] = []
    try:
        for p in it:
            if p.is_file() and (not any((part.startswith('.') for part in p.parts))):
                out.append(str(p.resolve()))
            if len(out) >= _LIST_DIR_CAP:
                break
    except OSError as e:
        print(f"{'[vol][tool.list-dir] 列举失败：'}{type(e).__name__}: {str(e)[:120]}")
        return ''
    out.sort()
    print(f'[vol][tool.list-dir] {root} → {len(out)} files')
    return '\n'.join(out)

def _tool_extract_frames(inputs: dict, ctx: 'tool_ext_ToolContext') -> str:
    raw = inputs.get('video_path') or inputs.get('user_input') or ''
    video = _as_path(raw)
    if video is None or not video.is_file():
        print(f"{'[vol][tool.extract-frames] 视频不存在：'}{raw!r}")
        return ''
    try:
        n = int(inputs.get('n') or 10)
    except (TypeError, ValueError):
        n = 10
    n = max(1, min(n, 40))
    out_raw = inputs.get('out_dir')
    if out_raw:
        out_dir = Path(str(out_raw))
    else:
        work = inputs.get('work_dir')
        base = Path(str(work)) if work else video.parent
        out_dir = Path(base) / '_frames' / video.stem
    prefix = str(inputs.get('prefix') or video.stem).strip() or 'frame'
    try:
        pairs = ctx._va().extract_frames(video, out_dir, n=n, prefix=prefix)
    except Exception as e:
        print(f"{'[vol][tool.extract-frames] 抽帧失败：'}{type(e).__name__}: {str(e)[:160]}")
        return ''
    paths = [str(p) for p, _ts in pairs or [] if p]
    print(f'[vol][tool.extract-frames] {video.name} → {len(paths)} frames')
    return '\n'.join(paths)

def _tool_concat(inputs: dict, ctx: 'tools_ToolContext'):
    from pathlib import Path as tools_Path
    from tools.registry import _ready as tools__ready
    import json as tools_json
    import os as tools_os
    from tools.registry import register_tool as tools_register_tool
    from vol.context import apply_contract
    inputs = apply_contract(inputs)
    film = inputs.get('film')
    out_path = inputs.get('out_path')
    if film is None or not out_path:
        raise ValueError("concat: 需要 inputs['film'] 与 inputs['out_path']")
    if not hasattr(film, 'all_shots'):
        raise ValueError(f"""{"concat: inputs['film'] 必须是 Film 对象（需有 all_shots 方法），实际类型="}{type(film).__name__}{"。通常是 material 覆盖了 context 里的 Film 对象——检查 concat 工具的 material_key 不应为 'film'。"}""")
    out_path = tools_Path(out_path)
    shots = film.all_shots()
    has_delivery_edit = any((getattr(s, 'generation_lead_in_s', 0) for s in shots)) or tools_os.environ.get('VOL_FINAL_TRIM_GENERATED_EXCESS_TAIL') == '1'
    delivery_manifest = out_path.with_suffix('.delivery.json')
    if tools__ready(out_path):
        if has_delivery_edit:
            from tools.media.delivery import delivery_contract
            expected = delivery_contract(shots)
            recorded = tools_json.loads(delivery_manifest.read_text()) if delivery_manifest.exists() else {}
            if recorded.get('contract') != expected:
                raise ValueError('Existing film has a different delivery edit contract; preserve it and use a fresh output path')
        print(f"{'[vol][tool.concat] 成片已存在，复用 '}{out_path.name}")
        return out_path
    videos = [tools_Path(s.video) for s in film.all_shots() if s.video and tools__ready(tools_Path(s.video))]
    missing = [s.id for s in film.all_shots() if not tools__ready(tools_Path(s.video) if s.video else None)]
    if missing:
        print(f"{'[vol][tool.concat] 仍有未渲染镜，跳过拼片：'}{missing}")
        return None
    if not videos:
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    edits = []
    if has_delivery_edit:
        from tools.media.delivery import delivery_contract
        from tools.media.delivery import prepare_delivery_clip
        contract = delivery_contract(shots)
        prepared = [prepare_delivery_clip(row, out_path.parent / 'delivery_edits') for row in contract['shots']]
        videos = [p for p, record in prepared]
        edits = [record for p, record in prepared]
    if inputs.get('whitebox_preview'):
        if out_path.name != 'whitebox_preview.mp4' or has_delivery_edit:
            raise ValueError('Video-only whitebox concat is not a final-film delivery path')
        from tools.blender.continuity import concat_preview_clips
        concat_preview_clips(videos, out_path, inputs.get('w', 848), inputs.get('h', 480))
    elif inputs.get('continuous_take'):
        from tools.media.delivery import concat_continuous
        concat_continuous(videos, out_path, durations=[s.resolved_duration for s in shots], width=inputs.get('w', 1280), height=inputs.get('h', 720), fps=inputs.get('fps', 30))
    else:
        ctx.ffmpeg_concat_fn()([str(v) for v in videos], out_path, target_w=inputs.get('w', 1280), target_h=inputs.get('h', 720), target_fps=inputs.get('fps', 30))
    if has_delivery_edit and tools__ready(out_path):
        from vol.artifacts import write_json_atomic
        write_json_atomic(delivery_manifest, {'contract': contract, 'edits': edits, 'raw_media_preserved': True, 'final_visual_review_required': True})
    return out_path if tools__ready(out_path) else None
