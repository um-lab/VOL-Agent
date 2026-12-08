"""Evidence tool implementation."""
from __future__ import annotations
import bisect
import hashlib
import json
import math
import re
import statistics
import subprocess
from pathlib import Path
_VERSION = 1

class MotionEvidenceError(RuntimeError):
    """Local evidence is incomplete; retry extraction, never video generation."""

def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()

def _save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp.json')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(path)

def _probe(path: Path) -> dict:
    proc = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,time_base:frame=best_effort_timestamp_time,pts_time,pkt_duration_time', '-of', 'json', str(path)], check=True, capture_output=True, text=True)
    raw = json.loads(proc.stdout)
    stream = raw['streams'][0]
    pts = [float(frame.get('best_effort_timestamp_time', frame.get('pts_time'))) for frame in raw['frames']]
    if not pts or any((not math.isfinite(value) for value in pts)):
        raise ValueError(f'No finite decoded-frame PTS: {path}')
    if any((right <= left for left, right in zip(pts, pts[1:]))):
        raise ValueError(f'Non-increasing decoded-frame PTS unsupported: {path}')
    duration = float(raw['frames'][-1].get('pkt_duration_time') or 0)
    if duration <= 0:
        if len(pts) < 2:
            raise ValueError(f'Cannot determine single-frame coverage: {path}')
        duration = statistics.median((right - left for left, right in zip(pts, pts[1:])))
    return {'width': int(stream['width']), 'height': int(stream['height']), 'time_base': stream['time_base'], 'pts_origin_s': pts[0], 'pts_s': pts, 'relative_pts_s': [value - pts[0] for value in pts], 'coverage_end_s': pts[-1] - pts[0] + duration}

def _nearest(probe: dict, target: float) -> int:
    if target < -1e-08 or target >= probe['coverage_end_s'] - 1e-08:
        raise ValueError(f'Candidate does not cover source evidence time {target:.6f}s')
    pts = probe['relative_pts_s']
    index = bisect.bisect_left(pts, target)
    choices = [n for n in (index - 1, index) if 0 <= n < len(pts)]
    return min(choices, key=lambda n: (abs(pts[n] - target), n))

def _extract(video: Path, probe: dict, indices: list[int], folder: Path) -> dict[int, dict]:
    """Decode by presentation frame index, not rounded -ss seeks or nominal FPS."""
    indices = sorted(set(indices))
    folder.mkdir(parents=True, exist_ok=True)
    selector = '+'.join((f'eq(n\\,{index})' for index in indices))
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(video), '-map', '0:v:0', '-vf', f'select={selector}', '-vsync', '0', '-start_number', '0', str(folder / 'decoded_%04d.png')], check=True, capture_output=True)
    out = {}
    for ordinal, index in enumerate(indices):
        png = folder / f'frame_{index + 1:06d}.png'
        (folder / f'decoded_{ordinal:04d}.png').replace(png)
        jpeg = png.with_suffix('.jpg')
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(png), '-frames:v', '1', '-q:v', '2', str(jpeg)], check=True, capture_output=True)
        image_probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'json', str(jpeg)], check=True, capture_output=True, text=True)
        actual = json.loads(image_probe.stdout)['streams'][0]
        if (actual['width'], actual['height']) != (probe['width'], probe['height']):
            raise ValueError('Motion evidence image dimensions changed during encoding')
        out[index] = {'image_path': str(jpeg), 'image_sha256': _sha(jpeg), 'archive_png': str(png), 'archive_png_sha256': _sha(png), 'width': actual['width'], 'height': actual['height'], 'image_bytes': jpeg.stat().st_size, 'frame_number_1_based': index + 1, 'pts_s': probe['pts_s'][index], 'relative_pts_s': probe['relative_pts_s'][index]}
    return out

def assemble_boundary_evidence(source: Path, candidate: Path, cuts_path: Path, work_dir: Path, *, seg_id: str, config: dict) -> dict:
    """Pair source-cut neighbors with candidate frames at matching relative times.

    Candidate sample times are NOT asserted to be the candidate's actual cuts.
    The original native videos remain necessary for whole-video observation.
    """
    source, candidate, cuts_path = map(Path, (source, candidate, cuts_path))
    safe_id = re.sub('[^A-Za-z0-9_.-]', '_', seg_id)
    base = Path(work_dir) / 'motion_boundary_frames' / safe_id
    audit = {'version': _VERSION, 'status': 'pending', 'source': str(source), 'candidate': str(candidate), 'cuts_path': str(cuts_path), 'config': config, 'frames': [], 'errors': [], 'sampling_semantics': 'source cut time / candidate sampled at matching relative PTS time; not candidate cut detection'}
    folder = base / 'unavailable'
    try:
        for path in (source, candidate, cuts_path):
            if not path.is_file():
                raise ValueError(f'Required motion evidence input missing: {path}')
        hashes = {'source_sha256': _sha(source), 'candidate_sha256': _sha(candidate), 'cuts_sha256': _sha(cuts_path)}
        audit.update(hashes)
        offsets = config.get('frame_offsets', [-2, -1, 0, 1])
        maximum = config.get('max_boundaries', 4)
        if not isinstance(offsets, list) or not offsets or len(offsets) > 8 or any((type(value) is not int or abs(value) > 12 for value in offsets)) or (len(set(offsets)) != len(offsets)) or (type(maximum) is not int) or (not 1 <= maximum <= 8):
            raise ValueError('Invalid bounded motion_boundary_review configuration')
        key = hashlib.sha256(json.dumps({'version': _VERSION, **hashes, 'config': config}, sort_keys=True).encode()).hexdigest()
        folder = base / hashes['candidate_sha256'][:16] / key[:16]
        manifest_path = folder / 'manifest.json'
        audit['manifest_path'] = str(manifest_path)
        if manifest_path.is_file():
            cached = json.loads(manifest_path.read_text())
            if cached.get('status') == 'complete' and len(cached.get('frames', [])) == cached.get('boundary_count', -1) * len(offsets) * 2 and all((cached.get(k) == value for k, value in hashes.items())) and all((Path(row['image_path']).is_file() and _sha(Path(row['image_path'])) == row['image_sha256'] and Path(row['archive_png']).is_file() and (_sha(Path(row['archive_png'])) == row['archive_png_sha256']) for row in cached.get('frames', []))):
                return cached
        _save(manifest_path, audit)
        source_probe, candidate_probe = (_probe(source), _probe(candidate))
        audit['media'] = {'source': source_probe, 'candidate': candidate_probe}
        cuts_document = json.loads(cuts_path.read_text())
        if isinstance(cuts_document, dict):
            cuts = cuts_document.get('takes', cuts_document.get('cuts'))
            audit['cuts_metadata'] = {key: value for key, value in cuts_document.items() if key not in {'takes', 'cuts'}}
        else:
            cuts = cuts_document
        if not isinstance(cuts, list) or not cuts:
            raise ValueError('cuts.json must contain a nonempty actual-source cut list')
        previous_end = 0
        for cut in cuts:
            if not isinstance(cut, dict):
                raise ValueError('Every source cut must be an object with integer frame ranges')
            start, end = (cut.get('start_frame'), cut.get('end_frame'))
            if type(start) is not int or type(end) is not int or start != previous_end + 1 or (end < start):
                raise ValueError('Source cuts must be contiguous integer frame ranges from frame1')
            previous_end = end
        if previous_end != len(source_probe['pts_s']):
            raise ValueError('Source cuts do not cover the actual decoded source frame count')
        boundaries = cuts[1:]
        audit.update(boundary_count=len(boundaries), sampled_boundary_count=min(len(boundaries), maximum), truncated_boundary_count=max(0, len(boundaries) - maximum))
        planned = []
        for number, cut in enumerate(boundaries[:maximum], 1):
            cut_index = cut['start_frame'] - 1
            cut_time = source_probe['relative_pts_s'][cut_index]
            for offset in offsets:
                index = cut_index + offset
                if not 0 <= index < len(source_probe['pts_s']):
                    raise ValueError(f'Source boundary{number} offset{offset} falls outside video')
                target = source_probe['relative_pts_s'][index]
                planned.append({'boundary': number, 'source_cut_frame_1_based': cut_index + 1, 'source_cut_time_s': cut_time, 'source_frame_offset': offset, 'target_relative_time_s': target, 'source_index': index, 'candidate_index': _nearest(candidate_probe, target)})
        if planned:
            extracted = {'source': _extract(source, source_probe, [r['source_index'] for r in planned], folder / 'source'), 'candidate': _extract(candidate, candidate_probe, [r['candidate_index'] for r in planned], folder / 'candidate')}
            for row in planned:
                for role in ('source', 'candidate'):
                    record = {k: v for k, v in row.items() if not k.endswith('_index')}
                    record.update(extracted[role][row[f'{role}_index']])
                    record.update(role=role, input_sha256=hashes[f'{role}_sha256'], sampling_label='SOURCE cut neighbor' if role == 'source' else 'CANDIDATE sampled at matching source-relative time; not an asserted candidate cut')
                    record['target_delta_s'] = record['relative_pts_s'] - row['target_relative_time_s']
                    audit['frames'].append(record)
        audit['status'] = 'truncated' if len(boundaries) > maximum else 'complete'
        if audit['status'] == 'truncated':
            audit['errors'].append('Boundary cap reached; unsampled source boundaries remain unverified')
    except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as exc:
        audit['status'] = 'failed'
        audit['errors'].append(f'{type(exc).__name__}: {exc}')
    audit.setdefault('manifest_path', str(folder / 'manifest.json'))
    _save(Path(audit['manifest_path']), audit)
    return audit

def require_boundary_evidence(audit: dict) -> None:
    if audit.get('status') != 'complete':
        raise MotionEvidenceError('Required source-cut motion evidence is unverified; retry local evidence assembly, not paid generation. ' + str(audit.get('errors')) + '; manifest=' + str(audit.get('manifest_path')))
VERSION = 2

def short_event_frames(video, contract, folder, *, role='CANDIDATE'):
    """Attach independent decoded frames for an event, never a temporal mosaic."""
    from tools.review.evidence import _extract as _critic_motion_extract
    from tools.review.evidence import _nearest as _critic_motion_nearest
    from tools.review.evidence import _probe as _critic_motion_probe
    from tools.review.evidence import _save as _critic_motion_save
    from tools.review.evidence import _sha as _critic_motion_sha
    if role not in ('CANDIDATE', 'SOURCE WHITEBOX', 'CANDIDATE BEFORE', 'CANDIDATE AFTER'):
        raise ValueError('Event evidence requires an explicit media role')
    events = [e for e in (contract or {}).get('events', []) if isinstance(e.get('interval_s'), list) and len(e['interval_s']) == 2 and (0 < e['interval_s'][1] - e['interval_s'][0])]
    if not events:
        return ([], [])
    video, folder = (Path(video), Path(folder))
    probe = _critic_motion_probe(video)
    outputs, records = ([], [])
    for event in events:
        start = max(0, event['interval_s'][0] - 0.15)
        end = min(probe['relative_pts_s'][-1], event['interval_s'][1] + 0.15)
        count = min(18, max(2, math.ceil((end - start) * 12) + 1))
        indices = sorted({_critic_motion_nearest(probe, start + (end - start) * i / (count - 1)) for i in range(count)})
        target = folder / str(event['id'])
        extracted = _critic_motion_extract(video, probe, indices, target / 'frames')
        frames = [extracted[i] for i in indices]
        record = {'role': role + ' VIDEO independent event frames', 'event': event, 'video_sha256': _critic_motion_sha(video), 'frames': frames, 'max_sampling_gap_s': max((extracted[b]['relative_pts_s'] - extracted[a]['relative_pts_s'] for a, b in zip(indices, indices[1:])), default=0), 'limits': 'At most 18 independent original frames. Full native video remains required for continuous motion and unsampled events.'}
        _critic_motion_save(target / 'manifest.json', record)
        outputs.extend((f['archive_png'] for f in frames))
        records.append(record)
    return (list(dict.fromkeys(outputs)), records)

def uniform_video_frames(video, folder, *, label, fps=4, batch_size=30):
    """Sample original frames and PTS metadata without composing image grids."""
    from tools.review.evidence import _extract as _critic_motion_extract
    from tools.review.evidence import _nearest as _critic_motion_nearest
    from tools.review.evidence import _probe as _critic_motion_probe
    from tools.review.evidence import _save as _critic_motion_save
    from tools.review.evidence import _sha as _critic_motion_sha
    if not isinstance(label, str) or not label.strip() or len(label.splitlines()) != 1:
        raise ValueError('Uniform video evidence requires a single-line media label')
    if type(fps) not in (int, float) or not math.isfinite(fps) or fps <= 0:
        raise ValueError('Video evidence fps must be finite and positive')
    if type(batch_size) is not int or not 1 <= batch_size <= 30:
        raise ValueError('Video frame metadata batches must contain 1 to 30 frames')
    video, folder = (Path(video), Path(folder))
    source_sha = _critic_motion_sha(video)
    probe = _critic_motion_probe(video)
    pts = probe['relative_pts_s']
    indices = sorted({0, len(pts) - 1} | {_critic_motion_nearest(probe, step / fps) for step in range(math.floor(pts[-1] * fps) + 1)})
    frames = _critic_motion_extract(video, probe, indices, folder / 'frames')
    if _critic_motion_sha(video) != source_sha:
        raise ValueError('Video changed during evidence extraction')
    shared = {'label': label, 'video': str(video), 'video_sha256': source_sha, 'requested_fps': fps, 'pts_origin_s': probe['pts_origin_s'], 'coverage_end_s': probe['coverage_end_s'], 'max_sampling_gap_s': max((pts[b] - pts[a] for a, b in zip(indices, indices[1:])), default=0), 'limits': 'Independent source frames preserve actual pixels and PTS. Use the complete native video for motion, audio and unsampled events.'}
    records = [{**shared, 'batch': batch + 1, 'frames': [frames[i] for i in indices[start:start + batch_size]]} for batch, start in enumerate(range(0, len(indices), batch_size))]
    outputs = [frames[i]['archive_png'] for i in indices]
    _critic_motion_save(folder / 'uniform_video_frames.json', {'version': VERSION, 'batches': records})
    return (outputs, records)
import fcntl
from fractions import Fraction
import shutil
_prompt_repair_evidence_VERSION = 'prompt-repair-source-candidate-board-v1'

def _prompt_repair_evidence_sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def _write(path, data):
    temp = path.with_suffix(path.suffix + '.writing')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    temp.replace(path)

def _decode_frames(video, folder, digest):
    probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames', '-show_entries', 'stream=time_base:frame=best_effort_timestamp,best_effort_timestamp_time', '-of', 'json', str(video)], text=True))
    pts = [float(row['best_effort_timestamp_time']) for row in probe['frames']]
    time_base = probe['streams'][0]['time_base']
    if len(pts) < 4 or not all((math.isfinite(t) for t in pts)) or any((a >= b for a, b in zip(pts, pts[1:]))):
        raise ValueError('Repair evidence needs at least four chronological decoded frames')
    indices = [round((len(pts) - 1) * n / 3) for n in range(4)]
    folder.mkdir(parents=True, exist_ok=True)
    expression = '+'.join((f'eq(n,{i})' for i in indices))
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(video), '-vf', "select='" + expression + "'", '-vsync', '0', str(folder / 'original_%02d.png')], check=True, capture_output=True)
    return [{'sample': n, 'normalized_index_phase': n / 3, 'frame_index_zero_based': index, 'exact_pts_s': pts[index], 'exact_pts_ticks': int(probe['frames'][index]['best_effort_timestamp']), 'time_base': time_base, 'exact_pts_rational_s': str(Fraction(int(probe['frames'][index]['best_effort_timestamp'])) * Fraction(time_base)), 'path': str(folder / f'original_{n + 1:02d}.png'), 'sha256': _prompt_repair_evidence_sha(folder / f'original_{n + 1:02d}.png'), 'clip_sha256': digest} for n, index in enumerate(indices)]

def prepare_prompt_repair_evidence(inputs):
    """Return None outside an actual regen with both videos; no model calls.

    A supplied critic video SHA must match actual bytes. A missing critic SHA is
    disclosed; image claims still bind the actual path/bytes, never prior prose.
    """
    if inputs.get('review_candidate') is not True:
        return None
    report = inputs.get('last_critic_report')
    if not isinstance(report, dict) or not report.get('video') or (not inputs.get('work_dir')):
        return None
    work = Path(inputs['work_dir']).resolve()
    source = work / 'whitebox_cuts.mp4'
    candidate = Path(report['video']).resolve()
    if not source.is_file() or not candidate.is_file():
        return None
    inputs_record = {'version': _prompt_repair_evidence_VERSION, 'source': {'original_path': str(source), 'sha256': _prompt_repair_evidence_sha(source)}, 'failed_candidate': {'original_path': str(candidate), 'sha256': _prompt_repair_evidence_sha(candidate)}, 'sampling': 'decoded index 0, round((N-1)/3), round(2*(N-1)/3), N-1; exact file PTS retained', 'layout': 'row1 accepted whitebox; row2 exact failed candidate; 4 columns, phase-index samples'}
    declared = report.get('video_sha256')
    if declared is not None and declared != inputs_record['failed_candidate']['sha256']:
        raise ValueError('Failed candidate differs from the critic video SHA; do not inherit prior candidate facts')
    inputs_record['critic_candidate_sha256_provided'] = declared is not None
    fingerprint = hashlib.sha256(json.dumps(inputs_record, sort_keys=True).encode()).hexdigest()
    folder = work / 'prompt_repair_evidence' / fingerprint
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / 'manifest.json'
    with (folder / 'build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if manifest_path.is_file():
            result = json.loads(manifest_path.read_text())
            if result.get('inputs') != inputs_record:
                raise ValueError('Repair evidence input identity changed')
            for path, digest in result['artifact_bindings'].items():
                if not Path(path).is_file() or _prompt_repair_evidence_sha(path) != digest:
                    raise ValueError('Saved repair evidence changed; preserve before rebuilding')
        else:
            rows = []
            bindings = {}
            for role, original in [('source', source), ('failed_candidate', candidate)]:
                digest = inputs_record[role]['sha256']
                snapshot = folder / (role + '.mp4')
                if not snapshot.exists():
                    staged = snapshot.with_suffix('.copying.mp4')
                    shutil.copyfile(original, staged)
                    staged.replace(snapshot)
                if _prompt_repair_evidence_sha(snapshot) != digest or _prompt_repair_evidence_sha(original) != digest:
                    raise ValueError('Repair source/candidate changed during local evidence capture')
                frames = _decode_frames(snapshot, folder / role, digest)
                rows.append({'role': role, 'meaning': 'accepted whitebox camera/path/timing' if role == 'source' else 'exact failed prior output, diagnostic only', 'clip_sha256': digest, 'original_path': str(original), 'retained_clip': str(snapshot), 'decoded_frame_count': frames[-1]['frame_index_zero_based'] + 1, 'frames': frames})
                bindings[str(snapshot)] = digest
                bindings.update({x['path']: x['sha256'] for x in frames})
            from PIL import Image
            from PIL import ImageDraw
            from PIL import ImageFont
            board = Image.new('RGB', (1536, 528), '#eeeeee')
            draw = ImageDraw.Draw(board)
            try:
                font = ImageFont.truetype('DejaVuSans.ttf', 13)
            except OSError:
                font = ImageFont.load_default()
            for row_index, row in enumerate(rows):
                for column, frame in enumerate(row['frames']):
                    x, y = (column * 384, row_index * 264)
                    with Image.open(frame['path']) as original:
                        tile = original.convert('RGB')
                        tile.thumbnail((384, 216))
                        board.paste(tile, (x + (384 - tile.width) // 2, y + (216 - tile.height) // 2))
                    label = ('WHITEBOX' if row_index == 0 else 'FAILED CANDIDATE') + f" | frame {frame['frame_index_zero_based']} | PTS {frame['exact_pts_s']:.6f}s"
                    draw.text((x + 4, y + 220), label, font=font, fill='black')
                    draw.text((x + 4, y + 240), 'clip SHA ' + row['clip_sha256'][:16], font=font, fill='black')
            board_path = folder / 'author_diagnostic_board.png'
            board.save(board_path)
            bindings[str(board_path)] = _prompt_repair_evidence_sha(board_path)
            for role, original in [('source', source), ('failed_candidate', candidate)]:
                if _prompt_repair_evidence_sha(original) != inputs_record[role]['sha256']:
                    raise ValueError('Repair source/candidate changed before evidence completion')
            result = {'version': _prompt_repair_evidence_VERSION, 'role': 'author_diagnostic_only', 'inputs': inputs_record, 'board': str(board_path), 'board_sha256': _prompt_repair_evidence_sha(board_path), 'rows': rows, 'artifact_bindings': bindings, 'not_generation_reference': True, 'not_finished_target': True, 'limits': ['Four samples per clip may miss brief actions/cuts; they do not certify continuous motion or quality, and supply no audio observation.', 'Normalized frame-index phases are locators, not source/candidate semantic time alignment.', 'Board thumbnails are derived analysis images only; full original PNGs and exact clip snapshots are retained.', 'Candidate depicts failed execution, never a target to copy; current whitebox/story/guide/camera remain authoritative.']}
            _write(manifest_path, result)
    return {**result, 'manifest': str(manifest_path), 'manifest_sha256': _prompt_repair_evidence_sha(manifest_path)}

def author_diagnostic_instruction(evidence, image_number):
    facts = {'author_image_number_1based': image_number, 'role': 'AUTHOR DIAGNOSTIC BOARD ONLY', 'manifest': evidence['manifest'], 'manifest_sha256': evidence['manifest_sha256'], 'board_sha256': evidence['board_sha256'], 'rows': [{'role': row['role'], 'clip_sha256': row['clip_sha256'], 'frames': [{key: frame[key] for key in ('frame_index_zero_based', 'exact_pts_s', 'exact_pts_ticks', 'time_base', 'exact_pts_rational_s', 'sha256', 'normalized_index_phase')} for frame in row['frames']]} for row in evidence['rows']], 'limits': evidence['limits']}
    return '\n[AUTHOR-ONLY FAILED-CANDIDATE DIAGNOSTIC — NOT AN UPLOAD PICTURE]\nInspect this appended two-row board independently: top is the actual accepted whitebox, bottom the exact failed candidate. Check opening, middle and late/end phases yourself, especially viewpoint/height changes, crop, subject scale, relative motion and late drift; critic prose is a fallible hypothesis, not visual truth. Do not inherit facts from another candidate or copy failed composition/materials. Preserve the current story, guide, beat and accepted camera/path; this board grants no new camera or scoring rule. It is diagnostic evidence only, not a finished target, identity/style reference, new H3 Picture, or source to mention in the generation prompt. Only the actual provider upload roster defines Picture numbers; never assign this author-only image one. ' + json.dumps(facts, ensure_ascii=False) + '\n'

def _validate_patch(patch, report):
    from tools.review.tool import _as_float as _critic_as_float
    if patch.get('verdict') not in {'confirmed', 'suspected', 'none_observed', 'insufficient_evidence'} or not isinstance(patch.get('issues'), list) or (not isinstance(patch.get('score_updates', {}), dict)):
        raise ValueError('incomplete appearance assessment')
    updates = patch.get('score_updates') or {}
    if set(updates) - set(report.required_keys):
        raise ValueError('appearance assessment introduced unmounted score keys')
    temporal = {'intent_fulfillment', 'narrative_rhythm', 'continuity_temporal', 'continuity_state', 'motion', 'motion_naturalness', 'physics'}
    if set(updates) & temporal:
        raise ValueError('appearance assessment cannot replace motion or temporal scores')
    if updates and patch['verdict'] in {'none_observed', 'insufficient_evidence'}:
        raise ValueError('clean or insufficient appearance evidence requires empty score_updates')
    if any((_critic_as_float(v) is None or not 1 <= _critic_as_float(v) <= 10 for v in updates.values())):
        raise ValueError('invalid appearance score update')
    action = patch.get('action') or report.action
    if not isinstance(action, dict) or action.get('name') not in {'accept', 'prompt_rewrite'}:
        raise ValueError('invalid appearance action')
    return (updates, action, patch.get('attribution') or report.attribution)

def review_appearance(report, context, *, cfg, vlm, model, work_dir, extract_frames, instructions, sample_pairs=4):
    from tools.review.tool import _fill_report as _critic_fill_report
    from tools.review.tool import _merge_issue_fixes_into_hint as _critic_merge_issue_fixes_into_hint
    from models.runtime import parse_json as _llm_parse_json
    audit = {'model': model, 'status': 'pending'}
    report.appearance_review = audit
    try:
        folder = Path(work_dir) / 'appearance_frames' / Path(context.video).stem
        source = extract_frames(Path(context.source_video), folder / 'source', n=sample_pairs, prefix='source')
        clip = extract_frames(Path(context.video), folder / 'clip', n=sample_pairs, prefix='clip')
        if len(source) != sample_pairs or len(clip) != sample_pairs:
            raise ValueError('appearance review requires all requested source/clip pairs')
        media, manifest = ([], [])

        def add(path, role, **fields):
            media.append(str(path))
            manifest.append({'image': len(media), 'role': role, 'path': str(path), **fields})
        for index, ((sp, st), (cp, ct)) in enumerate(zip(source, clip), 1):
            add(sp, 'source whitebox; do not score', pair=index, timestamp_s=st)
            add(cp, 'generated clip under review', pair=index, timestamp_s=ct)
        for path in context.character_refs or []:
            add(path, 'original subject appearance design')
        if context.location_ref:
            add(context.location_ref, 'original environment appearance/layout design')
        if context.finished_first_frame:
            add(context.finished_first_frame, 'edited opening reference; not a prior shot')
        user = json.dumps({'manifest': manifest, 'required_keys': report.required_keys, 'rendering_prompt': context.video_prompt, 'previous_video_review': {'scores': report.scores, 'issues': report.issues, 'action': report.action, 'attribution': report.attribution}}, ensure_ascii=False)
        audit.update(manifest=manifest, instructions=instructions, user_prompt=user)
        audit['videos'] = [str(context.video), str(context.source_video)]
        audit['attempts'] = []
        request = user
        for attempt in range(2):
            raw = vlm(request, media, system_prompt=instructions, model=model, videos=audit['videos'], video_captions=['Finished candidate under appearance review', 'Source whitebox: comparison only, never score its appearance'], max_tokens=6000, temperature=0.2)
            audit['raw_response'] = raw
            entry = {'raw_response': raw}
            audit['attempts'].append(entry)
            try:
                patch = _llm_parse_json(raw)
                audit['assessment'] = patch
                updates, action, attribution = _validate_patch(patch, report)
                break
            except (ValueError, KeyError, TypeError) as error:
                entry['validation_error'] = str(error)
                if attempt:
                    raise
                request = user + '\nResponse validation error: ' + str(error) + '\nReturn a complete corrected assessment. Keep score_updates empty for none_observed or insufficient_evidence; preserve unrelated video findings. Previous response:\n' + raw
        if report.action_name != 'accept' and action.get('name') == 'accept':
            action = report.action
            attribution = report.attribution
        obj = {**report.scores, **updates, 'issues': [*report.issues, *patch['issues']], 'action': action, 'attribution': attribution, 'reasoning': report.reasoning + '\n[Appearance review]\n' + str(patch.get('reasoning') or '')}
        _critic_fill_report(report, obj, cfg)
        _critic_merge_issue_fixes_into_hint(report)
        audit.update(status='unverified' if patch['verdict'] == 'insufficient_evidence' else 'complete', assessment=patch)
        print(f"[vol][critic] appearance review {Path(context.video).name}: {patch['verdict']}", flush=True)
    except Exception as exc:
        audit.update(status='failed', error=str(exc))
        print(f'[vol][critic] appearance review unavailable: {exc}', flush=True)
    return report

def inconsistent_positive_review(raw):
    """An optimistic narrative cannot waive the existing numerical gate."""
    style = raw.get('director_style_review') or {}
    score = style.get('score')
    return raw.get('approved') is True and isinstance(score, (int, float)) and (not isinstance(score, bool)) and (score < 8) and (not raw.get('blockers')) and (not style.get('blocking_issues')) and (raw.get('repair_stage') == 'keep')

def review_opening_against_source(run, work, first, learned, cfg, ctx):
    from tools.director.evidence import opening_style_frames as _evidence_routing_opening_style_frames
    from tools.model_call.tool import native_call as _learning_native_call
    from tools.review.director import REFERENCE_EVIDENCE_CONTRACT as _maintenance_REFERENCE_EVIDENCE_CONTRACT
    from tools.review.director import STYLE_REVIEW_CONTRACT as _maintenance_STYLE_REVIEW_CONTRACT
    from tools.review.director import assess_director_review as _maintenance_assess_director_review
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.review.acceptance import accepted_first_frame
    human = accepted_first_frame(run, work, first, learned['reference_evidence'])
    if human:
        _state_io_write_json_atomic(Path(run) / 'preproduction_audit/effective_first_frame_acceptance.json', human)
        return human
    selected = _evidence_routing_opening_style_frames(learned.get('visual_selection'))
    sources = list(dict.fromkeys((row['path'] for row in selected)))
    roles = [{'image': 1, 'role': 'actual candidate opening'}]
    roles += [{'image': index + 2, 'role': 'selected original source style frame', 'uses': [row for row in selected if row['path'] == path]} for index, path in enumerate(sources)]
    native_opening = Path(work) / 'initial_first_frame/source_first_frame_hd.png'
    if native_opening.is_file():
        roles.append({'image': len(sources) + 2, 'role': 'actual approved whitebox HD opening; camera authority, not appearance'})
    rules = learned['reference_evidence']['rules']
    prompt = '先独立看像素，再判是否符合，不读取以前分数或沿用以前通过。\nVIDEO1是完整源参考。image1是实际候选首帧，其余图片仅按角色表为已选原始风格帧。\n先分别记录源和候选的区域光向、受光覆盖、亮暗空间分配、背景天空/环境层次、主体与背景反差、局部冷暖/饱和分工、清晰/柔化区域及局部光雾。不要先用指南关键词给画面贴标签。\n随后比较这些关系在当前素材中是否保留，依据实际画面识别光照、环境层次与焦点处理的真实差距，不预设某种配色、背景或景深为缺陷。源人物外观与地点设计允许按当前故事替换；不能把合理替换误判成摄影失败，也不能据此豁免真实差距。不要推断源焦距、光圈、快门、曝光档数或光学工艺。\n画幅宽高比可以按本任务改变，具体物件不要求复制，但摄影机实际视点/观看关系错误须退回白模，不能在首帧同时声称保留与改变相机。静帧不能认证自然动作。\n返回严格JSON {approved:false,evidence:实际结论,source_observations:[{region:区域,observation:可见事实}],candidate_observations:[{region:区域,observation:可见事实}],differences:[{dimension:维度,source_locator:源时码或图中区域,candidate_locator:候选区域,visible_difference:实际差距,material:是否影响主导风格的bool,reason:证据}],blockers:[],repair_stage:keep|first_frame|whitebox|guide,repair_feedback:最小可执行修正, director_style_review:完整标准结构}。\nchecks恰好覆盖required_rule_ids，first_frame不适用项用not_applicable且解释限制。相似关键词不能通过。核心差距未解决/未验证就approved=false。规则本身若错，指出指南需修订而非强迫画面满足错规则。\n' + json.dumps({'image_roles': roles, 'required_rule_ids': [row['id'] for row in rules], 'applicable_rule_ids': [row['id'] for row in rules if 'first_frame' in row['stages']], 'source_rule_packet': learned['reference_evidence']}, ensure_ascii=False)
    from tools.model_call.tool import sha
    prompt += '\n必须返回两个独立gate，不能省略：director_style_review.reference_match={"approved":false,"evidence":"实际源对照发现"}; director_style_review.implementation_consistency={"approved":false,"evidence":"候选与实际白模机位/裁切关系，提供HD时须看像素"}。这是接口模板，bool须按实际证据填写。'
    name = 'pixel_first_opening_v3_' + sha(first)[:12]
    raw = _learning_native_call(Path(run) / 'preproduction_audit', name, prompt=prompt, skill=_maintenance_STYLE_REVIEW_CONTRACT + _maintenance_REFERENCE_EVIDENCE_CONTRACT, media=[Path(cfg['reference']), Path(first), *map(Path, sources), *([native_opening] if native_opening.is_file() else [])], ctx=ctx, tokens=16000, preserve_image_resolution=True)
    if inconsistent_positive_review(raw):
        name += '_verdict_consistency_1'
        clarification = '\n上一份原生评审存在判定矛盾：approved=true、无blockers、repair_stage=keep，却给出低于既有8分门槛的分数。不得为了过闸改高分数，也不得重复指南关键词冒充源证据。请独立重新观看同一完整参考和实际素材，返回同一完整JSON结构，并给score_rationale解释具体评分依据。若仍不足8，明确真实像素差距及最早可执行修正阶段，不可同时keep和声称已达标；若实际证据支持通过，说明先前分数与结论为什么冲突，不能只改数字。区分可见光雾/锐度与未验证工艺；不能把胶片、镜头等制作归因当事实。\nPRIOR_CONFLICTING_NATIVE_REVIEW\n' + json.dumps(raw, ensure_ascii=False)
        raw = _learning_native_call(Path(run) / 'preproduction_audit', name, prompt=prompt + clarification, skill=_maintenance_STYLE_REVIEW_CONTRACT + _maintenance_REFERENCE_EVIDENCE_CONTRACT, media=[Path(cfg['reference']), Path(first), *map(Path, sources), *([native_opening] if native_opening.is_file() else [])], ctx=ctx, tokens=16000, preserve_image_resolution=True)
    try:
        result = _maintenance_assess_director_review(raw, reference_evidence=learned['reference_evidence'], stage='first_frame')
    except ValueError as exc:
        if raw.get('approved') is not False or not raw.get('blockers') or (not str(exc).startswith('strict review requires separate ')):
            raise
        result = {**raw, 'review_contract_errors': [str(exc)]}
    _state_io_write_json_atomic(Path(run) / 'preproduction_audit' / ('assessed_' + name + '.json'), result)
    return result

def reject_opening_for_native_revision(work, review):
    """Route a real source rejection into the existing journaled image repair loop."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.delivery import finished_first_frame
    from tools.blender.resume import save_prepared_flow
    from tools.model_call.tool import sha
    work = Path(work).resolve()
    if review.get('approved') is not False or review.get('repair_stage') != 'first_frame':
        raise ValueError('Only native first-frame source rejections can revise this stage')
    finished_first_frame({'previs_initial_first_frame': True}, work)
    checkpoint_path = work / 'previs_preparation_checkpoint.json'
    checkpoint = json.loads(checkpoint_path.read_text())
    step = checkpoint.get('opening_step')
    if not step or step.get('tool') != 'previs-initial-first-frame':
        raise ValueError('Native opening step was not preserved; never invent an artistic plan')
    manifest_path = work / 'initial_first_frame/manifest.json'
    manifest = json.loads(manifest_path.read_text())
    history = work / 'source_review_history'
    history.mkdir(exist_ok=True)
    (history / ('approved_manifest_' + sha(manifest_path)[:12] + '.json')).write_bytes(manifest_path.read_bytes())
    review_path = manifest_path.parent / 'source_style_review.json'
    _state_io_write_json_atomic(review_path, review)
    manifest['status'] = 'rejected'
    manifest['source_bindings'][str(review_path)] = sha(review_path)
    manifest['external_source_rejection'] = str(review_path)
    _state_io_write_json_atomic(manifest_path, manifest)
    context = dict(checkpoint['contract'], work_dir=str(work))
    save_prepared_flow(context, [step, *checkpoint['steps']], checkpoint['material'], checkpoint['references'], provenance='native external-reference rejection; preserve original image and reviews', source_rejected=True, opening_step=step)

def review_instruction(contract):
    return '\nPER-EVENT PERFORMANCE EVIDENCE: ' + json.dumps(contract, ensure_ascii=False) + '\nReturn performance_review.checks, exactly one per event: {event_id, interval_s:[start,end], target, observation, preserved_controls, verdict: conforms|deviates|unverified, dimension, local_replacement}. Observe the native candidate video. Joint poses/materials from the proxy are not performance targets. Use supported camera/routes/events as controls. Unseen or blurred contact/rotation remains unverified. A static frame cannot certify gait or wheel rotation. Do not invent activity to defeat intended stillness.'

def validate_performance(review, contract):
    events = {row['id']: row for row in contract['events']}
    checks = review.get('checks') if isinstance(review, dict) else None
    if not isinstance(checks, list):
        raise ValueError('Missing per-event performance evidence')
    seen, blockers = (set(), [])
    for row in checks:
        key = row.get('event_id')
        if key not in events or key in seen:
            raise ValueError('Unknown or duplicate performance event')
        seen.add(key)
        for field in ('target', 'observation', 'preserved_controls', 'dimension'):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError('Missing performance evidence: ' + field)
        times = row.get('interval_s')
        if not isinstance(times, list) or len(times) != 2 or (not 0 <= times[0] < times[1] <= contract['duration_s']):
            raise ValueError('Invalid performance evidence interval')
        if row.get('verdict') not in ('conforms', 'deviates', 'unverified'):
            raise ValueError('Invalid performance verdict')
        if row['verdict'] != 'conforms' and events[key].get('required', True):
            blockers.append(row)
    if seen != set(events):
        raise ValueError('Performance event coverage incomplete')
    return blockers

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def load_observations(work, candidate):
    pointer = Path(work) / 'critic_independent_observations.json'
    if not pointer.is_file():
        return {}
    data = json.loads(pointer.read_text())
    if sha(candidate) != data['candidate_sha256']:
        return {}
    bindings = data['bindings']
    required = [Path(candidate), Path(data['native_request']), Path(data['native_report'])]
    if any((str(p.resolve()) not in bindings for p in required)):
        raise ValueError('Independent critic observations lack native source bindings')
    aliases = data.get('retained_media_aliases') or {}
    if any((key not in bindings or value not in bindings or bindings[key] != bindings[value] for key, value in aliases.items())):
        raise ValueError('Independent critic observation archive alias is not byte-identical')
    if any((not Path(aliases.get(p, p)).is_file() or sha(aliases.get(p, p)) != h for p, h in bindings.items())):
        raise ValueError('Independent critic observation evidence changed')
    request = json.loads(Path(data['native_request']).read_text())
    signature = request.pop('signature')
    if hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest() != signature:
        raise ValueError('Independent critic observation native request changed')
    for media in request['media']:
        if bindings.get(str(Path(media['path']).resolve())) != media['sha256']:
            raise ValueError('Independent critic observation media binding missing')
    return {'native_observations_to_reverify': data['observations'], 'limits': data['limits'], 'native_report_sha256': sha(data['native_report']), 'quality_scores_replaced': False}
