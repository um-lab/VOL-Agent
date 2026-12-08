"""Source tool implementation."""
from __future__ import annotations
from pathlib import Path
from tools.director.knowledge import register_guide
import json
import shutil


import difflib


import functools
import hashlib
import os
import re
import subprocess
import datetime

def is_quota_error(exc):
    text = str(exc).lower()
    return getattr(exc, 'status_code', None) == 429 or any((s in text for s in ('resource_exhausted', 'rate limit', 'ratelimit', 'burst limit', 'quota exceeded', 'status: 429', 'error code: 429')))

def record_rate_quota_error(exc, *, prompt, model):
    """Save the actual sanitized trigger before a slow fallback can hide it."""
    raw = re.sub('https?://\\S+', '[URL omitted]', str(exc))
    raw = re.sub('(?i)(bearer\\s+|api[_-]?key[=: ]+)[A-Za-z0-9_.-]+', '\\1[REDACTED]', raw)
    row = {'at': datetime.datetime.now().astimezone().isoformat(), 'model': str(model), 'exception_type': type(exc).__name__, 'http_status': getattr(exc, 'status_code', None), 'error': raw, 'interpretation': 'Rate/quota classifier matched; total credit exhaustion is not established.'}
    folder = Path(os.environ.get('VOL_LLM_LOG_DIR', '.')) / 'review_frame_fallback/errors'
    folder.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256((str(model) + prompt).encode()).hexdigest()[:20]
    path = folder / (key + '.json')
    path.write_text(json.dumps(row, ensure_ascii=False, indent=2))
    print(f"[vol][review] rate/quota trigger {type(exc).__name__} HTTP={row['http_status']}; sanitized error saved to {path}", flush=True)
    return row

def evidence_frames(video):
    video = Path(video).resolve()
    digest = hashlib.sha256(video.read_bytes()).hexdigest()
    root = Path(os.environ.get('VOL_LLM_LOG_DIR', str(video.parent))) / 'review_frame_fallback' / digest[:20]
    root.mkdir(parents=True, exist_ok=True)
    manifest = root / 'manifest.json'
    if manifest.exists():
        data = json.loads(manifest.read_text())
        if data.get('video_sha256') == digest and all((Path(f['path']).is_file() for f in data['frames'])):
            return data
    probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=avg_frame_rate,nb_frames,duration:format=duration', '-of', 'json', str(video)]))
    stream = probe['streams'][0]
    a, b = stream['avg_frame_rate'].split('/')
    fps = float(a) / float(b)
    duration = float(stream.get('duration') or probe['format']['duration'])
    count = int(stream.get('nb_frames') or round(duration * fps))
    cuts = []
    detected = subprocess.run(['ffmpeg', '-hide_banner', '-i', str(video), '-vf', "scale=64:36,select='gt(scene,0.25)',showinfo", '-an', '-f', 'null', '-'], capture_output=True, text=True, check=True)
    cuts.extend((float(t) for t in re.findall('pts_time:([0-9.]+)', detected.stderr)))
    name = re.sub('_cand\\d+$', '', video.stem)
    for p in [video.parent / 'cuts.json', video.parent / (name + '_work') / 'cuts.json']:
        if p.exists():
            cuts.extend(((int(x['start_frame']) - 1) / fps for x in json.loads(p.read_text())[1:]))
    indices = {0, count - 1}
    indices.update((min(count - 1, round(t * fps)) for t in [i * 0.5 for i in range(int(duration * 2) + 1)]))
    for cut in cuts:
        n = round(cut * fps)
        indices.update((min(count - 1, max(0, n + d)) for d in (-2, -1, 0, 1, 2)))
    indices = sorted(indices)
    expression = '+'.join((f'eq(n,{i})' for i in indices))
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(video), '-vf', f"select='{expression}',scale='min(1280,iw)':-2", '-vsync', '0', '-q:v', '2', str(root / 'frame_%05d.jpg')], check=True)
    frames = [{'path': str(root / f'frame_{j + 1:05d}.jpg'), 'frame': n, 'time_s': round(n / fps, 5)} for j, n in enumerate(indices)]
    if not all((Path(f['path']).is_file() for f in frames)):
        raise RuntimeError('Incomplete full-duration fallback evidence; do not regenerate video')
    data = {'video': str(video), 'video_sha256': digest, 'fps': fps, 'duration_s': duration, 'coverage_interval_s': 0.5, 'cut_times_s': sorted(set(cuts)), 'cut_neighborhood_frames': 2, 'frames': frames}
    manifest.write_text(json.dumps(data, indent=2))
    return data

def quota_review_fallback(function):
    """A frame-based quota fallback runs only when explicitly configured."""
    @functools.wraps(function)
    def wrapped(prompt, images, **kwargs):
        from models.routing import configuration
        fallback = kwargs.pop('fallback_binding', None) or configuration().get('review', {}).get('quota_fallback_binding')
        try:
            return function(prompt, images, **kwargs)
        except Exception as exc:
            if not fallback or not is_quota_error(exc):
                raise
            if kwargs.get('videos') and os.environ.get('VOL_REQUIRE_NATIVE_VIDEO_REVIEWS', '').lower() in ('1','true','yes'):
                raise
            record_rate_quota_error(exc, prompt=prompt, model=kwargs.get('model'))
            from models.client import vision
            from models.routing import resolve
            bound = resolve('vision', binding=fallback)
            stills = list(images or [])
            roster = [{'image': i+1, 'role':'original supplied image', 'path':str(path)} for i,path in enumerate(stills)]
            for i,video in enumerate(kwargs.get('videos') or []):
                frames = evidence_frames(video)
                captions = kwargs.get('video_captions') or []
                role = captions[i] if i < len(captions) else f'original VIDEO {i+1}'
                for frame in frames['frames']:
                    stills.append(frame['path'])
                    roster.append({'image':len(stills), 'role':role, 'video_index':i+1,
                                   'video':str(video), 'evidence_type':'sampled_video_frame', **frame})
            request = ('Explicitly configured frame-based review fallback. Source/candidate roles and exact sampled times follow below. '
                       'These images do not verify audio or motion between samples. Preserve unknowns and the original output schema.\n'
                       + json.dumps(roster, ensure_ascii=False) + '\nORIGINAL REQUEST\n' + prompt)
            result = vision(request, images=stills, binding=fallback,
                            system_prompt=kwargs.get('system_prompt'), max_tokens=kwargs.get('max_tokens',2048),
                            temperature=kwargs.get('temperature',0.2), preserve_image_resolution=True)
            folder = Path(os.environ.get('VOL_LLM_LOG_DIR','.')) / 'review_frame_fallback'
            folder.mkdir(parents=True, exist_ok=True)
            key = hashlib.sha256(request.encode()).hexdigest()[:20]
            (folder / (key+'.review.json')).write_text(json.dumps({'binding':bound.identity,
                'trigger_type':type(exc).__name__, 'manifest':roster, 'response':result,
                'limits':'Sampled frames only; continuous motion and audio remain unverified.'},ensure_ascii=False,indent=2))
            return result
    return wrapped


def gemini_review_model(requested=None, *, provider=None):
    """Keep the requested model; the client validates its declared capabilities."""
    if requested:
        return str(requested).strip()
    from models.routing import resolve
    return resolve('vision', channel=provider or os.environ.get('VOL_REVIEW_CHANNEL') or None).model
