from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

def _probe(path):
    return json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-count_frames', '-show_entries', 'stream=codec_type,duration,avg_frame_rate,nb_read_frames', '-of', 'json', str(path)], text=True))

def delivery_bytes(content, output, *, duration, fps):
    """Keep exact clips; trim only a small positive overrun before critic/tail.

    A short clip or different frame rate is an explicit delivery error, never
    padded, slowed or resubmitted here. Preserve the provider's original bytes.
    """
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    target = round(duration * fps)
    if abs(target / fps - duration) > 1e-06:
        raise ValueError('Continuous duration must fit its declared frame clock')
    source_sha = hashlib.sha256(content).hexdigest()
    with tempfile.TemporaryDirectory(prefix='continuous_clock_', dir=output.parent) as tmp:
        source = Path(tmp) / 'source.mp4'
        source.write_bytes(content)
        probe = _probe(source)
        video = next((s for s in probe['streams'] if s['codec_type'] == 'video'))
        count = int(video['nb_read_frames'])
        rate = float(Fraction(video['avg_frame_rate']))
        if abs(rate - fps) > 1e-06 or count != target:
            native = output.with_name(output.stem + '.continuous_native_' + source_sha[:12] + '.mp4')
            if native.exists() and hashlib.sha256(native.read_bytes()).hexdigest() != source_sha:
                raise ValueError('Continuous native archive changed')
            if not native.exists():
                native.write_bytes(content)
            if abs(rate - fps) > 1e-06 or count < target or (count - target) / fps > 0.25 + 1e-06:
                raise ValueError('Continuous clip frame clock mismatch; original preserved, no padding or resubmission')
            result = Path(tmp) / 'delivery.mp4'
            command = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(source), '-map', '0:v:0', '-vf', f'trim=end_frame={target},setpts=PTS-STARTPTS', '-c:v', 'libx264', '-preset', 'fast', '-crf', '16', '-threads', '4', '-pix_fmt', 'yuv420p']
            if any((s['codec_type'] == 'audio' for s in probe['streams'])):
                command += ['-map', '0:a:0', '-af', f'atrim=duration={duration},asetpts=PTS-STARTPTS', '-c:a', 'aac', '-b:a', '192k']
            command += ['-t', str(duration), '-movflags', '+faststart', str(result)]
            subprocess.run(command, check=True, capture_output=True)
            measured = next((s for s in _probe(result)['streams'] if s['codec_type'] == 'video'))
            if int(measured['nb_read_frames']) != target or abs(float(measured['duration']) - duration) > 1e-05:
                raise ValueError('Continuous delivery did not retain the declared frame clock')
            delivered = result.read_bytes()
        else:
            native = None
            delivered = content
    output.with_suffix(output.suffix + '.continuous_clock.json').write_text(json.dumps({'source_sha256': source_sha, 'delivered_sha256': hashlib.sha256(delivered).hexdigest(), 'native_archive': str(native) if native else None, 'source_frames': count, 'delivered_frames': target, 'fps': fps, 'duration_s': duration, 'trimmed_positive_tail': count > target, 'policy': 'Exact delivered frames before native critic and true-EOF tail extraction; no padding or speed change'}, indent=2))
    return delivered

def concat_continuous(videos, output, *, durations, width, height, fps):
    filters = []
    inputs = []
    frames = []
    for i, (path, duration) in enumerate(zip(videos, durations)):
        probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(path)]))
        video = next((s for s in probe['streams'] if s['codec_type'] == 'video'))
        if float(video.get('duration', duration)) + 1 / fps < duration:
            raise ValueError('Continuous source is shorter than its declared duration; no padding or speed change')
        count = round(duration * fps)
        if abs(count / fps - duration) > 1e-06:
            raise ValueError('Segment duration must fit the declared frame clock')
        frames.append(count)
        inputs += ['-i', str(path)]
        filters.append(f'[{i}:v:0]fps={fps}:start_time=0,scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,trim=end_frame={count},setpts=N/({fps}*TB)[v{i}]')
        if any((s['codec_type'] == 'audio' for s in probe['streams'])):
            filters.append(f'[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={duration},apad=whole_dur={duration},asetpts=PTS-STARTPTS[a{i}]')
        else:
            filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={duration},asetpts=PTS-STARTPTS[a{i}]')
    total = sum(durations)
    order = ''.join((f'[v{i}][a{i}]' for i in range(len(videos))))
    filters.append(order + f'concat=n={len(videos)}:v=1:a=1[vjoined][ajoined]')
    filters.append(f'[vjoined]setpts=N/({fps}*TB)[v]')
    filters.append(f'[ajoined]atrim=duration={total},asetpts=PTS-STARTPTS[a]')
    output = Path(output)
    temporary = output.with_name(output.stem + '.continuous.part.mp4')
    command = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', *inputs, '-filter_complex_threads', '1', '-filter_complex', ';'.join(filters), '-map', '[v]', '-map', '[a]', '-c:v', 'libx264', '-preset', 'fast', '-crf', '18', '-threads', '4', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k', '-t', str(total), '-movflags', '+faststart', str(temporary)]
    subprocess.run(command, check=True, capture_output=True, text=True)
    result = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-count_frames', '-show_entries', 'stream=codec_type,duration,nb_read_frames,avg_frame_rate:format=duration', '-of', 'json', str(temporary)]))
    stream = next((s for s in result['streams'] if s['codec_type'] == 'video'))
    if int(stream['nb_read_frames']) != sum(frames) or abs(float(stream['duration']) - total) > 1e-05:
        raise ValueError('Continuous assembly failed frame-count or timestamp verification')
    temporary.replace(output)
    output.with_suffix('.continuous_concat.json').write_text(json.dumps(dict(inputs=list(map(str, videos)), segment_durations_s=durations, frames=sum(frames), fps=fps, expected_duration_s=total, probe=result, source_media_modified=False, clock_policy='Per-input video frames and decoded audio aligned before one continuous encode; no visual padding or speed change'), indent=2))


import hashlib
import json
import os
import subprocess
from pathlib import Path

def delivery_contract(shots):
    rows = []
    for shot in shots:
        lead = getattr(shot, 'generation_lead_in_s', 0)
        if isinstance(lead, bool) or not isinstance(lead, (int, float)) or lead not in (0, 0.5, 1):
            raise ValueError('generation_lead_in_s must be explicitly 0, 0.5 or 1')
        path = Path(shot.video).resolve()
        rows.append({'shot_id': shot.id, 'raw_video': str(path), 'raw_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'generation_lead_in_s': lead})
        if os.environ.get('VOL_FINAL_TRIM_GENERATED_EXCESS_TAIL') == '1':
            rows[-1]['requested_raw_duration_s'] = float(shot.resolved_duration)
        review_path = path.parent.parent / 'render/critic/generated_prefix_delivery_review.json'
        if lead and review_path.is_file():
            check = json.loads(review_path.read_text()).get('checks', {}).get(shot.id)
            if check and check.get('approved_for_delivery_adjustment') is True:
                from models.routing import configuration, resolve
                review_model = configuration()['bindings']['video_review']['model']
                accepted_models = {review_model, resolve('vision', binding='video_review').model}
                if check.get('raw_sha256') != rows[-1]['raw_sha256'] or check.get('declared_lead_in_s') != lead or check.get('model') not in accepted_models or (check.get('native_full_video_input') is not True) or (check.get('essential_action_would_be_removed') is not False) or (check.get('discarded_frames_are_technical_context_only') is not True) or (type(check.get('raw_first_formal_frame_0_based')) is not int):
                    raise ValueError('Native generated-context review is not bound to this raw video')
                rows[-1]['verified_generated_context_frame_0_based'] = check['raw_first_formal_frame_0_based']
                rows[-1]['prefix_review_sha256'] = hashlib.sha256(json.dumps(check, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {'version': 1, 'shots': rows}

def prepare_delivery_clip(row: dict, directory: Path) -> tuple[Path, dict]:
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    raw = Path(row['raw_video'])
    if not row['generation_lead_in_s'] and 'requested_raw_duration_s' not in row:
        return (raw, {**row, 'delivery_video': str(raw), 'removed_frames': 0})
    directory = Path(directory) / row['shot_id']
    directory.mkdir(parents=True, exist_ok=True)
    suffix = f"_raw_end_{row['requested_raw_duration_s']:g}s" if 'requested_raw_duration_s' in row else ''
    if 'verified_generated_context_frame_0_based' in row:
        suffix += f"_verified_context_{row['verified_generated_context_frame_0_based']}"
    video = directory / f"{row['raw_sha256'][:16]}_lead_{row['generation_lead_in_s']:g}s_without_context{suffix}.mp4"
    journal = video.with_suffix('.json')
    if journal.exists() and video.is_file():
        record = json.loads(journal.read_text())
        if all((record.get(k) == v for k, v in row.items())) and record.get('delivery_sha256') == hashlib.sha256(video.read_bytes()).hexdigest():
            return (video, record)
        raise ValueError('delivery edit cache changed; preserve it and use a fresh output directory')
    probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(raw)]))
    times = [float(f['best_effort_timestamp_time']) for f in probe['frames']]
    if not times:
        raise ValueError('generation-only context has no decodable source video')
    boundary = times[0] + row['generation_lead_in_s']
    keep = next((i for i, t in enumerate(times) if t >= boundary - 1e-07), None)
    if keep is None or (keep == 0 and row['generation_lead_in_s']):
        raise ValueError('generation-only context would remove all video content')
    if 'verified_generated_context_frame_0_based' in row:
        verified = row['verified_generated_context_frame_0_based']
        if not row['generation_lead_in_s'] or not row.get('prefix_review_sha256') or type(verified) is not int or (not 0 <= verified < len(times)) or (abs(verified - keep) > 2):
            raise ValueError('Native context-boundary correction exceeds the two-frame limit')
        keep = verified
    end = len(times)
    if 'requested_raw_duration_s' in row:
        requested = row['requested_raw_duration_s']
        if isinstance(requested, bool) or not isinstance(requested, (int, float)) or requested <= row['generation_lead_in_s']:
            raise ValueError('Invalid generated-video delivery end')
        end = next((i for i, t in enumerate(times) if t >= times[0] + requested - 1e-07), len(times))
        if end <= keep:
            raise ValueError('Generated-video delivery end would remove all content')
        step = times[-1] - times[-2] if len(times) > 1 else 1 / 24
        overrun = times[-1] + step - times[0] - requested
        if overrun > min(1.0, requested * 0.1) + 1e-06 or overrun < -step - 1e-06:
            raise ValueError('Generated duration is outside the bounded final tail-edit contract')
    audio = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_streams', '-of', 'json', str(raw)]))['streams']
    end_filter = f':end_frame={end}' if end < len(times) else ''
    filters = f'[0:v:0]trim=start_frame={keep}{end_filter},setpts=PTS-STARTPTS[v]'
    if audio:
        audio_end = f':end={times[end]:.9f}' if end < len(times) else ''
        filters += f';[0:a:0]atrim=start={times[keep]:.9f}{audio_end},asetpts=PTS-STARTPTS[a]'
    temporary = video.with_suffix('.partial.mp4')
    cmd = ['ffmpeg', '-y', '-nostdin', '-v', 'error', '-i', str(raw), '-filter_complex', filters, '-map', '[v]']
    cmd += ['-map', '[a]', '-c:a', 'aac', '-b:a', '128k'] if audio else ['-an']
    cmd += ['-vsync', '0', '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(temporary)]
    subprocess.run(cmd, check=True, capture_output=True)
    temporary.replace(video)
    record = {**row, 'delivery_video': str(video), 'removed_frames': keep, 'removed_prefix_duration_s': times[keep] - times[0], 'raw_first_retained_frame_1_based': keep + 1, 'raw_first_retained_pts_s': times[keep], 'raw_frame_count': len(times), 'retained_frame_count': end - keep, 'removed_tail_frames': len(times) - end, 'raw_end_exclusive_frame_1_based': end + 1, 'audio_trimmed': bool(audio), 'delivery_sha256': hashlib.sha256(video.read_bytes()).hexdigest(), 'method': 'Frame-exact final generated-video prefix/end removal, audio trimmed at the same native PTS; no time stretching or internal cut relocation.', 'visual_validation': 'The edit does not certify that the generated cut landed at the declared lead-in boundary. Native critic and final direct review must check the actual opening; retain drift as a failure.'}
    _state_io_write_json_atomic(journal, record)
    return (video, record)
