from __future__ import annotations
import os
import re
import base64
import shutil
import mimetypes
import subprocess
import tempfile
from pathlib import Path
import requests

def parse_wxh_size(size: str | None) -> tuple[int, int] | None:
    if not size:
        return None
    s = str(size).strip().lower()
    if 'x' not in s:
        return None
    a, b = s.split('x', 1)
    if a.strip().isdigit() and b.strip().isdigit():
        return (int(a), int(b))
    return None
_VIDEO_RES_WH_16_9 = {'480p': (854, 480), '720p': (1280, 720), '1080p': (1920, 1080)}

def resolution_to_wh(resolution: str, ratio: str='16:9') -> tuple[int, int]:
    if ratio != '16:9':
        raise ValueError(f'resolution_to_wh: only 16:9 is supported for now, got ratio={ratio!r}')
    key = resolution.lower()
    if key not in _VIDEO_RES_WH_16_9:
        raise ValueError(f'resolution_to_wh: unknown resolution {resolution!r}; supported: {list(_VIDEO_RES_WH_16_9)}')
    return _VIDEO_RES_WH_16_9[key]

def download(url: str, dst: Path):
    """Write complete media atomically so interrupted downloads are not reused."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    local = None
    if url.startswith('file://'):
        local = Path(url[7:])
    elif not url.startswith(('http://', 'https://', 'data:')):
        candidate = Path(url)
        if candidate.is_file():
            local = candidate
    if local is not None and local.resolve() == dst.resolve():
        return
    handle = tempfile.NamedTemporaryFile(dir=dst.parent, prefix='.' + dst.name + '.', suffix='.part', delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            if url.startswith('data:'):
                payload = url.split(',', 1)[1] if ',' in url else ''
                handle.write(base64.b64decode(payload, validate=True))
            elif local is not None:
                with local.open('rb') as source:
                    shutil.copyfileobj(source, handle)
            else:
                with requests.get(url, stream=True, timeout=600) as response:
                    response.raise_for_status()
                    for chunk in response.iter_content(8192):
                        if chunk:
                            handle.write(chunk)
        if temporary.stat().st_size == 0:
            raise ValueError('Downloaded media is empty')
        temporary.replace(dst)
    finally:
        temporary.unlink(missing_ok=True)

def file_b64(local_path: Path) -> tuple[str, str]:
    p = Path(local_path)
    if not p.exists():
        raise FileNotFoundError(p)
    mime, _ = mimetypes.guess_type(p.name)
    if not mime:
        mime = 'image/png'
    b64 = base64.b64encode(p.read_bytes()).decode('ascii')
    return (b64, mime)

def file_data_url(local_path: Path) -> str:
    from models.fal_storage import media_url
    return media_url(local_path)

VLM_VIDEO_MAX_FETCH_BYTES = 15 * 1024 * 1024
VLM_VIDEO_UPLOAD_BUDGET = 14 * 1024 * 1024
VLM_VIDEO_MULTI_TOTAL_BUDGET = 10 * 1024 * 1024
VLM_VIDEO_MULTI_MIN_BYTES = 800 * 1024

def _has_ffprobe() -> bool:
    return shutil.which('ffprobe') is not None

def _ffmpeg_probe(path: Path) -> dict:
    try:
        proc = subprocess.run(['ffmpeg', '-hide_banner', '-i', str(path)], capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return {}
    err = proc.stderr or ''
    info: dict = {}
    m = re.search('Duration:\\s*(\\d+):(\\d+):(\\d*\\.?\\d+)', err)
    if m:
        info['duration'] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    for line in err.splitlines():
        if 'Stream #' in line and 'Video:' in line:
            m = re.search('(\\d{2,5})x(\\d{2,5})', line)
            if m:
                info['width'], info['height'] = (int(m.group(1)), int(m.group(2)))
                break
    info['has_audio'] = any(('Stream #' in ln and 'Audio:' in ln for ln in err.splitlines()))
    return info

def _ffprobe_duration(video_path: Path) -> float | None:
    if _has_ffprobe():
        try:
            out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1', str(video_path)], check=True, capture_output=True, text=True).stdout.strip()
            return float(out) if out else None
        except (OSError, subprocess.CalledProcessError, ValueError):
            pass
    dur = _ffmpeg_probe(Path(video_path)).get('duration')
    return float(dur) if isinstance(dur, (int, float)) else None

def _ffprobe_image_size(image_path: Path) -> tuple[int, int]:
    if _has_ffprobe():
        try:
            out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'csv=s=x:p=0', str(image_path)], check=True, capture_output=True, text=True).stdout.strip()
            w, h = out.split('x')
            return (int(w), int(h))
        except (OSError, subprocess.CalledProcessError, ValueError):
            pass
    info = _ffmpeg_probe(Path(image_path))
    if info.get('width') and info.get('height'):
        return (int(info['width']), int(info['height']))
    raise RuntimeError(f'_ffprobe_image_size: cannot probe size of {image_path} (ffprobe/ffmpeg unavailable)')

def _verify_resized(path: Path, target_w: int, target_h: int, fit: str, src_wh: tuple[int, int] | None=None) -> tuple[int, int]:
    w, h = _ffprobe_image_size(path)
    if fit == 'contain':
        if w > target_w or h > target_h:
            raise RuntimeError(f"_verify_resized: {path.name} {w}x{h}{' 超出目标框 '}{target_w}x{target_h}{'（fit=contain 必须装得进）'}")
        if not (w == target_w or h == target_h):
            raise RuntimeError(f"_verify_resized: {path.name} {w}x{h}{' 没有贴合任何一边 (target '}{target_w}x{target_h}，fit=contain)")
        if src_wh is not None:
            sw, sh = src_wh
            if sw > 0 and sh > 0 and (abs(w / h - sw / sh) > 0.01 * (sw / sh)):
                raise RuntimeError(f"_verify_resized: {path.name}{' 长宽比变了 ('}{sw}x{sh} -> {w}x{h}{'，fit=contain 必须等比)'}")
    elif (w, h) != (target_w, target_h):
        raise RuntimeError(f"_verify_resized: {path.name} {w}x{h}{' 不等于目标尺寸 '}{target_w}x{target_h} (fit={fit})")
    return (w, h)

def resize_image_to(src: Path, dst: Path, target_w: int, target_h: int, force: bool=False, fit: str='stretch') -> Path:
    if fit not in ('stretch', 'cover', 'contain'):
        raise ValueError(f"resize_image_to: unknown fit={fit!r} (expected 'stretch', 'cover' or 'contain')")
    sw, sh = _ffprobe_image_size(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if sw == target_w and sh == target_h and (not force):
        if src.resolve() != dst.resolve():
            shutil.copyfile(src, dst)
        return dst
    if fit == 'contain':
        vf = f'scale={target_w}:{target_h}:force_original_aspect_ratio=decrease'
    elif fit == 'cover':
        vf = f'scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h}'
    else:
        vf = f'scale={target_w}:{target_h}'
    tmp = dst.with_suffix(dst.suffix + '.tmp.png')
    cmd = ['ffmpeg', '-y', '-i', str(src), '-vf', vf, '-frames:v', '1', str(tmp)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not tmp.exists():
        raise RuntimeError(f"resize_image_to: ffmpeg failed\ncmd: {' '.join(cmd)}\nstderr tail: {proc.stderr[-400:].strip()}")
    os.replace(tmp, dst)
    ow, oh = _verify_resized(dst, target_w, target_h, fit, src_wh=(sw, sh))
    print(f'[resize] {src.name} {sw}x{sh} -> {dst.name} {ow}x{oh} (fit={fit}, box={target_w}x{target_h})')
    return dst

def resize_for_upload(src: Path, target_w: int, target_h: int, fit: str='stretch') -> Path:
    from models.storage import _calculate_sha1 as _local_calculate_sha1
    src = Path(src)
    try:
        cache_dir = Path(tempfile.gettempdir()) / 'vol_upload_resized'
        cache_dir.mkdir(parents=True, exist_ok=True)
        digest = _local_calculate_sha1(src)[:16]
        dst = cache_dir / f'{src.stem}_{target_w}x{target_h}_{fit}_{digest}.png'
        if dst.exists() and dst.stat().st_size > 0:
            try:
                _verify_resized(dst, target_w, target_h, fit)
                return dst
            except Exception as ve:
                print(f"{'[resize] 缓存无效，重生成：'}{dst.name} ({str(ve)[:120]})")
                dst.unlink(missing_ok=True)
        return resize_image_to(src, dst, target_w, target_h, fit=fit)
    except Exception as e:
        msg = f"{'[WARN][resize] 归一化失败，改用原图上传（尺寸未缩小！）：'}{src.name} ({type(e).__name__}: {str(e)[:160]})"
        print(msg)
        return src

def crop_3x3_grid(grid_image: Path, out_dir: Path, prefix: str='panel', inner_trim_ratio: float=0.0) -> list[Path]:
    if not 0.0 <= inner_trim_ratio < 0.4:
        raise ValueError(f'inner_trim_ratio must be in [0, 0.4), got {inner_trim_ratio}')
    out_dir.mkdir(parents=True, exist_ok=True)
    W, H = _ffprobe_image_size(grid_image)
    cw = W // 3
    ch = H // 3
    if cw <= 0 or ch <= 0:
        raise RuntimeError(f'image too small for 3x3 split: {grid_image} ({W}x{H})')
    trim_x = int(cw * inner_trim_ratio)
    trim_y = int(ch * inner_trim_ratio)
    out_w = cw - 2 * trim_x
    out_h = ch - 2 * trim_y
    out_paths: list[Path] = []
    idx = 0
    for row in range(3):
        for col in range(3):
            idx += 1
            x0 = col * cw + trim_x
            y0 = row * ch + trim_y
            out_path = out_dir / f'{prefix}_{idx}.png'
            cmd = ['ffmpeg', '-y', '-i', str(grid_image), '-vf', f'crop={out_w}:{out_h}:{x0}:{y0}', '-frames:v', '1', str(out_path)]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0 or not out_path.exists():
                raise RuntimeError(f"crop_3x3_grid: ffmpeg failed at panel {idx}\ncmd: {' '.join(cmd)}\nstderr tail: {proc.stderr[-400:].strip()}")
            out_paths.append(out_path)
    print(f'[crop] {grid_image.name} ({W}x{H}) → 9 panels of {out_w}x{out_h} in {out_dir}')
    return out_paths

def extract_first_frame(video_path: Path, out_png: Path):
    """Materialize the first frame of a completed video for the shot artifact contract."""
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    cmd = ['ffmpeg', '-y', '-i', str(video_path), '-frames:v', '1', str(out_png)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out_png.is_file() or out_png.stat().st_size == 0:
        raise RuntimeError(f'failed to extract first frame from {video_path}: {proc.stderr[-500:].strip()}')

def extract_last_frame(video_path: Path, out_png: Path):
    out_png.parent.mkdir(parents=True, exist_ok=True)
    dur = _ffprobe_duration(video_path)
    if dur is not None and dur > 0.1:
        seek_to = max(0.0, dur - 0.5)
        cmd_a = ['ffmpeg', '-y', '-ss', f'{seek_to:.3f}', '-i', str(video_path), '-q:v', '1', '-update', '1', str(out_png)]
        proc = subprocess.run(cmd_a, capture_output=True, text=True)
        if proc.returncode == 0 and out_png.exists() and (out_png.stat().st_size > 0):
            print(f'  extracted last frame (seek {seek_to:.2f}s/{dur:.2f}s) -> {out_png}')
            return
        else:
            print(f'  [extract_last_frame] strategy A failed (rc={proc.returncode}); stderr tail: {proc.stderr[-300:].strip()}')
    cmd_b = ['ffmpeg', '-y', '-sseof', '-3', '-i', str(video_path), '-update', '1', '-q:v', '1', str(out_png)]
    proc = subprocess.run(cmd_b, capture_output=True, text=True)
    if proc.returncode == 0 and out_png.exists() and (out_png.stat().st_size > 0):
        print(f'  extracted last frame (sseof -3 / update) -> {out_png}')
        return
    else:
        print(f'  [extract_last_frame] strategy B failed (rc={proc.returncode}); stderr tail: {proc.stderr[-300:].strip()}')
    cmd_c = ['ffmpeg', '-y', '-i', str(video_path), '-vf', "select='eq(n\\,n_frames-1)'", '-vsync', 'vfr', '-frames:v', '1', str(out_png)]
    proc = subprocess.run(cmd_c, capture_output=True, text=True)
    if proc.returncode != 0 or not out_png.exists() or out_png.stat().st_size == 0:
        raise RuntimeError(f'failed to extract last frame from {video_path}; last stderr: {proc.stderr[-500:].strip()}')
    print(f'  extracted last frame (select n_frames-1) -> {out_png}')

def extract_frames(video_path: Path, out_dir: Path, n: int=8, prefix: str='frame') -> list[tuple[Path, float]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    dur = _ffprobe_duration(video_path)
    if not dur or dur <= 0.1:
        op = out_dir / f'{prefix}_00.png'
        extract_last_frame(video_path, op)
        return [(op, dur or 0.0)]
    if n <= 1:
        ts_list = [dur * 0.5]
    else:
        lo, hi = (0.05, 0.95)
        ts_list = [dur * (lo + (hi - lo) * i / (n - 1)) for i in range(n)]
    out: list[tuple[Path, float]] = []
    for i, ts in enumerate(ts_list):
        op = out_dir / f'{prefix}_{i:02d}.png'
        cmd = ['ffmpeg', '-y', '-ss', f'{ts:.3f}', '-i', str(video_path), '-frames:v', '1', '-q:v', '2', '-update', '1', str(op)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not op.exists() or op.stat().st_size == 0:
            print(f'  [extract_frames] frame {i} @ {ts:.2f}s failed (rc={proc.returncode}); stderr tail: {proc.stderr[-200:].strip()}')
            continue
        out.append((op, ts))
    if not out:
        raise RuntimeError(f'extract_frames: failed to sample any frame from {video_path}')
    print(f'  extracted {len(out)} candidate frames from {video_path.name} (dur={dur:.1f}s) -> {out_dir}')
    return out

def _detect_scene_cut_times(video_path: Path, threshold: float=0.3) -> list[float]:
    cmd = ['ffmpeg', '-i', str(video_path), '-filter:v', f"select='gt(scene,{threshold})',showinfo", '-an', '-f', 'null', '-']
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    except Exception as e:
        print(f'  [scene-detect] ffmpeg scene filter failed ({e})')
        return []
    times = sorted({round(float(m.group(1)), 3) for m in re.finditer('pts_time:([0-9.]+)', proc.stderr)})
    return times

def extract_shot_end_frames(video_path: Path, out_dir: Path, prefix: str='shot', max_frames: int=16, min_gap: float=0.4) -> list[tuple[Path, float]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    dur = _ffprobe_duration(video_path)
    if not dur or dur <= 0.1:
        op = out_dir / f'{prefix}_00.png'
        extract_last_frame(video_path, op)
        return [(op, dur or 0.0)]
    boundaries: list[float] = []
    detector = 'none'
    try:
        from scenedetect import detect
        from scenedetect import ContentDetector
        scene_list = detect(str(video_path), ContentDetector())
        boundaries = [sc[1].get_seconds() for sc in scene_list]
        detector = 'pyscenedetect'
    except ImportError:
        pass
    except Exception as e:
        print(f'  [shot-end] PySceneDetect failed ({type(e).__name__}: {str(e)[:120]}); falling back to ffmpeg scene filter')
    if not boundaries:
        cut_starts = _detect_scene_cut_times(video_path)
        if cut_starts:
            boundaries = [t for t in cut_starts if 0.05 < t < dur]
            detector = 'ffmpeg-scene'
    if not boundaries or dur - boundaries[-1] > 0.2:
        boundaries.append(dur)
    boundaries = sorted({round(min(max(b, 0.0), dur), 3) for b in boundaries})
    filtered: list[float] = []
    for b in boundaries:
        if not filtered or b - filtered[-1] >= min_gap:
            filtered.append(b)
        else:
            filtered[-1] = b
    if len(filtered) > max_frames:
        step = len(filtered) / max_frames
        idxs = sorted({int(i * step) for i in range(max_frames)} | {len(filtered) - 1})
        filtered = [filtered[i] for i in idxs if 0 <= i < len(filtered)]
    if detector == 'none':
        print(f'  [shot-end] no shot boundaries detected in {video_path.name}; using the single final frame')
    else:
        print(f'  [shot-end] {detector}: {len(filtered)} shot end-frame(s) in {video_path.name} (dur={dur:.1f}s)')
    out: list[tuple[Path, float]] = []
    for i, b in enumerate(filtered):
        ts = max(0.0, min(b - 0.1, dur - 0.03))
        op = out_dir / f'{prefix}_{i:02d}.png'
        cmd = ['ffmpeg', '-y', '-ss', f'{ts:.3f}', '-i', str(video_path), '-frames:v', '1', '-q:v', '2', '-update', '1', str(op)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not op.exists() or op.stat().st_size == 0:
            print(f'  [shot-end] frame {i} @ {ts:.2f}s failed (rc={proc.returncode}); stderr tail: {proc.stderr[-160:].strip()}')
            continue
        out.append((op, ts))
    if not out:
        op = out_dir / f'{prefix}_00.png'
        extract_last_frame(video_path, op)
        out = [(op, dur)]
    return out

def _ffprobe_has_audio(video_path: Path) -> bool:
    if _has_ffprobe():
        try:
            out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=codec_type', '-of', 'default=noprint_wrappers=1:nokey=1', str(video_path)], check=True, capture_output=True, text=True).stdout.strip()
            return out == 'audio'
        except (OSError, subprocess.CalledProcessError):
            pass
    return bool(_ffmpeg_probe(Path(video_path)).get('has_audio'))

def ffmpeg_concat(video_paths, out_path: Path, target_w: int=1920, target_h: int=1080, target_fps: int=30):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    norm_dir = out_path.parent / '_concat_norm'
    norm_dir.mkdir(parents=True, exist_ok=True)
    vf = f'scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=black,fps={target_fps},format=yuv420p'
    norm_files = []
    for i, p in enumerate(video_paths):
        norm = norm_dir / f'norm_{i:02d}.mp4'
        has_audio = _ffprobe_has_audio(Path(p))
        if has_audio:
            cmd = ['ffmpeg', '-y', '-i', str(p), '-filter_complex', f'[0:v:0]{vf}[v]', '-map', '[v]', '-map', '0:a:0', '-c:v', 'libx264', '-b:v', '4000k', '-r', str(target_fps), '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k', '-ar', '48000', '-ac', '2', '-movflags', '+faststart', str(norm)]
        else:
            cmd = ['ffmpeg', '-y', '-i', str(p), '-f', 'lavfi', '-i', 'anullsrc=channel_layout=stereo:sample_rate=48000', '-filter_complex', f'[0:v:0]{vf}[v]', '-map', '[v]', '-map', '1:a:0', '-c:v', 'libx264', '-b:v', '4000k', '-r', str(target_fps), '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k', '-ar', '48000', '-ac', '2', '-shortest', '-movflags', '+faststart', str(norm)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"[concat] normalize failed for {p}\ncmd: {' '.join(cmd)}\nstderr tail: {proc.stderr[-800:].strip()}")
        norm_files.append(norm)
        audio_tag = 'with-audio' if has_audio else 'silent'
        print(f'  normalized {p} ({audio_tag}) -> {norm}')
    list_file = out_path.parent / '_concat_list.txt'
    with open(list_file, 'w', encoding='utf-8') as f:
        for p in norm_files:
            ap = str(Path(p).resolve()).replace("'", "'\\''")
            f.write(f"file '{ap}'\n")
    cmd_copy = ['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', str(list_file), '-c', 'copy', '-movflags', '+faststart', str(out_path)]
    proc = subprocess.run(cmd_copy, capture_output=True, text=True)
    if proc.returncode != 0:
        print(f'[concat] -c copy failed, fallback re-encoding. stderr tail: {proc.stderr[-300:].strip()}')
        cmd_re = ['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', str(list_file), '-c:v', 'libx264', '-b:v', '4000k', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', str(out_path)]
        proc2 = subprocess.run(cmd_re, capture_output=True, text=True)
        if proc2.returncode != 0:
            raise RuntimeError(f'[concat] fallback re-encode also failed.\nstderr tail: {proc2.stderr[-800:].strip()}')
    list_file.unlink(missing_ok=True)
    print(f'[concat] -> {out_path}')
    list_file = out_path.parent / '_concat_list.txt'
    with open(list_file, 'w', encoding='utf-8') as f:
        for p in norm_files:
            ap = str(Path(p).resolve()).replace("'", "'\\''")
            f.write(f"file '{ap}'\n")
    cmd_copy = ['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', str(list_file), '-c', 'copy', '-movflags', '+faststart', str(out_path)]
    proc = subprocess.run(cmd_copy, capture_output=True, text=True)
    if proc.returncode != 0:
        print(f'[concat] -c copy failed, fallback re-encoding. stderr tail: {proc.stderr[-300:].strip()}')
        cmd_re = ['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', str(list_file), '-c:v', 'libx264', '-b:v', '4000k', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', str(out_path)]
        proc2 = subprocess.run(cmd_re, capture_output=True, text=True)
        if proc2.returncode != 0:
            raise RuntimeError(f'[concat] fallback re-encode also failed.\nstderr tail: {proc2.stderr[-800:].strip()}')
    list_file.unlink(missing_ok=True)
    print(f'[concat] -> {out_path}')

from pathlib import Path
import subprocess

def prepare_reference_video(video: Path, output_dir: Path) -> Path:
    """Meet H3's 23.976–60 fps reference-video requirement without changing cuts."""
    result = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=avg_frame_rate', '-of', 'default=noprint_wrappers=1:nokey=1', str(video)], capture_output=True, text=True, check=True)
    numerator, denominator = (int(x) for x in result.stdout.strip().split('/'))
    fps = numerator / denominator
    if 23.976 <= fps <= 60:
        return video
    if fps > 60:
        raise ValueError(f'reference video fps {fps:.3f} exceeds 60')
    prepared = output_dir / f'{video.stem}_24fps.mp4'
    if not prepared.is_file() or prepared.stat().st_mtime < video.stat().st_mtime:
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(video), '-vf', 'fps=24', '-an', '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', str(prepared)], check=True)
    return prepared

import hashlib
import json
from pathlib import Path
import subprocess

def delivery_bytes(content, output, *, model, width, height):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    output = Path(output)
    native_dir = output.parent / 'provider_native'
    native_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(content).hexdigest()
    native = native_dir / (output.stem + '.' + model + '.' + digest[:12] + '.mp4')
    if not native.exists():
        native.write_bytes(content)
    visual = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'json', str(native)], text=True))['streams'][0]
    if (visual['width'], visual['height']) == (width, height):
        return content
    normalized = output.with_suffix('.delivery.mp4')
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(native), '-vf', f'scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1', '-c:v', 'libx264', '-crf', '18', '-preset', 'fast', '-c:a', 'copy', '-movflags', '+faststart', str(normalized)], check=True)
    result = normalized.read_bytes()
    normalized.unlink()
    _state_io_write_json_atomic(output.with_suffix('.delivery_geometry.json'), {'provider_native': str(native), 'native_sha256': digest, 'native_resolution': [visual['width'], visual['height']], 'delivery_resolution': [width, height], 'delivery_sha256': hashlib.sha256(result).hexdigest(), 'model': model, 'method': 'aspect-preserving scale/pad; original and audio preserved'})
    return result
