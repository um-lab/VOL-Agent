"""Reference tool implementation."""
from __future__ import annotations
from vol.paths import TOOLS_ROOT
from pathlib import Path
import hashlib
import json
import os
import re
import time
import importlib
import subprocess
import token_tracker as ct
from tools.registry import ToolContext as _host_ToolContext
from tools.registry import VideoDelivery as _host_VideoDelivery

def _freeze_submission_intent(path, intent):
    """Bind each paid output to its original request and account across resumes."""
    import fcntl
    from vol.artifacts import write_json_atomic
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(path.suffix + '.lock').open('a+') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if path.exists():
            if json.loads(path.read_text()) != intent:
                raise RuntimeError('Paid video submission inputs or account changed; restore the original request')
        else:
            write_json_atomic(path, intent)

class ReviewHandoffMismatch(ValueError):
    """A harness report was mistaken for a separate viewing assessment."""

def _require_independent_review(inputs: dict, work_dir: Path, whitebox: Path) -> None:
    """Bind an opted-in viewing verdict to the exact selected source."""
    declared = inputs.get('independent_review_path')
    if not declared:
        return
    report = Path(str(declared)).expanduser()
    if not report.is_absolute():
        report = work_dir / report
    report = report.resolve()
    from models.runtime import parse_json
    try:
        raw = report.read_bytes()
        verdict = parse_json(raw.decode('utf-8'))
        if isinstance(verdict, dict) and verdict.get('decision') == 'checks_passed' and verdict.get('stage') == 'whitebox':
            raise ReviewHandoffMismatch('A whitebox harness report is not an independent viewing assessment: ' + str(report))
        receipt = json.loads(report.with_suffix(report.suffix + '.inputs.json').read_text())
        source_sha = hashlib.sha256(whitebox.read_bytes()).hexdigest()
        source_bytes = whitebox.stat().st_size
        valid = isinstance(verdict, dict) and verdict.get('decision') == 'accept' and (receipt.get('saved_before_return') is True) and (Path(receipt['response_path']).resolve() == report) and (receipt.get('response_sha256') == hashlib.sha256(raw).hexdigest()) and any((row.get('type') == 'video' and row.get('sha256') == source_sha and (row.get('bytes') == source_bytes) for row in receipt.get('media_bindings', [])))
    except ReviewHandoffMismatch:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError('Independent viewing review is missing or invalid; review the selected source') from exc
    if not valid:
        raise ValueError('Independent viewing review does not accept this exact selected source')

def _tool_video_gen_from_previs(inputs: dict, ctx: _host_ToolContext) -> _host_VideoDelivery:
    from tools.blender.continuity import _shot_context as _local_shot_context
    from tools.blender.prompts import _h3_upload_roster as _local_h3_upload_roster
    from tools.blender.validation import _digest as _local_digest
    from tools.blender.validation import _previs_duration as _local_previs_duration
    from tools.registry import VideoDelivery as _host_VideoDelivery
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from tools.blender.review import require_accepted_source as _previs_cinema_require_accepted_source
    from tools.blender.review import whitebox_review_scope as _previs_cinema_whitebox_review_scope
    prompt = _host_require_text(inputs, 'user_input', 'video-gen-from-previs')
    shot, _, _, work_dir = _local_shot_context(inputs, ctx)
    from tools.blender.delivery import resolve_first_frame_inputs
    inputs = resolve_first_frame_inputs(inputs, work_dir)
    if inputs.get('previs_initial_first_frame') and inputs.get('finished_first_frame_origin') != 'initial_previs':
        raise ValueError('initial previs first frame must be approved before paid video generation')
    if inputs.get('finished_first_frame_origin') == 'initial_previs':
        if inputs.get('previs_initial_first_frame') is not True:
            raise ValueError('initial previs first frame requires explicit opt-in')
        selected_model = inputs.get('configured_video_model') or inputs.get('video_model') or inputs.get('model')
        from models.capabilities import model_features
        if not model_features(selected_model,kind='video').get('initial_first_frame') or inputs.get('model') != selected_model or inputs.get('fallback_model') or (str(inputs.get('execution_strategy') or 'whole').lower() != 'whole'):
            raise ValueError('initial previs first frame requires the selected whole-shot H3 provider')
    from tools.blender.resume import load_previs_delivery_checkpoint
    frozen = load_previs_delivery_checkpoint(inputs)
    if frozen and (not inputs.get('review_candidate')) and _host_ready(Path(frozen['out_path'])):
        print('[previs] reuse existing video with verified original delivery checkpoint')
        tail = Path(frozen['last_frame_out'])
        return _host_VideoDelivery(Path(frozen['out_path']), tail if _host_ready(tail) else None)
    selection_path = work_dir / 'previs_final_selection.json'
    if not selection_path.is_file():
        raise RuntimeError('whitebox review selection is required before paid video generation')
    selection = json.loads(selection_path.read_text(encoding='utf-8'))
    from models.capabilities import model_features
    duration_features = model_features(inputs.get('model'),kind='video')
    duration = _local_previs_duration(inputs.get('duration') or shot.resolved_duration or 8,max_seconds=int(duration_features.get('max_duration_s') or max(duration_features.get('durations',range(4,16)))))
    review_candidate = bool(inputs.get('review_candidate'))
    original_final = (work_dir / 'final_video_prompt.txt').read_text(encoding='utf-8').strip()
    if not review_candidate and original_final != prompt.strip():
        raise ValueError('finalized video prompt changed; finalize again')
    from tools.generation.reference import is_h3_reference_prompt
    from tools.generation.reference import validate_action_timing
    plan = json.loads((work_dir / 'previs_plan.json').read_text(encoding='utf-8'))
    if abs(sum((float(s['duration_s']) for s in plan['shots'])) - duration) > 0.01:
        raise ValueError('whitebox and final video durations differ')
    from models.capabilities import model_features
    h3_route = model_features(inputs.get('model')).get('prompt_format') == 'h3'
    if h3_route:
        if inputs.get('finished_first_frame') and (not review_candidate) and (inputs.get('finished_first_frame_origin') != 'initial_previs'):
            raise ValueError('finished first frame is only a reviewed fallback candidate')
    else:
        if is_h3_reference_prompt(prompt):
            raise ValueError('review candidate changed the finalized prompt format')
        if review_candidate:
            source_active = original_final.split('ACTIVE REFERENCES', 1)[-1].split('ACTION TIMING', 1)[0].strip()
            if '@video1' not in source_active or 'ACTION TIMING' not in prompt:
                raise ValueError('review candidate needs original @video1 and ACTION TIMING')
            if 'ACTIVE REFERENCES' in prompt:
                head = prompt.split('ACTIVE REFERENCES', 1)[0]
                tail = prompt.split('ACTION TIMING', 1)[1]
            else:
                head, tail = prompt.split('ACTION TIMING', 1)
            prompt = head.rstrip() + '\n\nACTIVE REFERENCES\n' + source_active + '\n\nACTION TIMING' + tail
        active = prompt.split('ACTIVE REFERENCES', 1)[-1].split('ACTION TIMING', 1)[0]
        if '@video1' not in active:
            raise ValueError('final prompt must list the whitebox as @video1 in ACTIVE REFERENCES')
        if review_candidate:
            validate_action_timing(prompt, duration)
    whitebox = work_dir / 'whitebox_cuts.mp4'
    if not _host_ready(whitebox):
        raise FileNotFoundError(f'whitebox video missing: {whitebox}')
    output = Path(inputs['out_path'])
    last = Path(inputs['last_frame_out'])
    first = Path(inputs['first_frame_out'])
    sidecar = output.with_suffix('.previs_generation.source.json') if review_candidate else work_dir / 'previs_generation.source.json'
    if review_candidate:
        candidate_prompt_path = output.with_suffix('.prompt.txt')
        candidate_prompt_path.parent.mkdir(parents=True, exist_ok=True)
        existing_intent = output.with_suffix(output.suffix + '.fal_intent.json')
        if candidate_prompt_path.exists():
            if candidate_prompt_path.read_text(encoding='utf-8').strip() != prompt.strip():
                raise RuntimeError('Frozen video candidate prompt changed; restore the original request')
        elif existing_intent.exists():
            raise RuntimeError('Frozen video candidate prompt is missing; restore the original request')
        else:
            with candidate_prompt_path.open('x', encoding='utf-8') as saved:
                saved.write(prompt + '\n')
    from models.media import prepare_reference_video
    import video_api as va
    reference = prepare_reference_video(whitebox, work_dir)
    from models.capabilities import reference_capability
    capabilities = {str(inputs.get('model')).lower(): reference_capability(inputs.get('model'))}
    image_refs, revision_upload_roster, _ = _local_h3_upload_roster(inputs, ctx, work_dir)
    routes = [inputs.get('model')]
    if inputs.get('fallback_model'):
        raise ValueError('A generation step selects one provider; use a recovery workflow for alternatives')
    from models.routing import resolve
    deployment = resolve('video',model=inputs.get('model'),channel=inputs.get('video_channel') or inputs.get('provider'),require={'video_reference'})
    signature = _local_digest({'model_binding':deployment.identity, 'prompt': prompt, 'whitebox_sha256': hashlib.sha256(whitebox.read_bytes()).hexdigest(), 'duration': duration, **({'continuous_frame_clock': {'fps': plan.get('fps', 24), 'duration': duration}} if inputs.get('continuous_take') is True else {}), 'routes': routes, 'image_sha256': [hashlib.sha256(p.read_bytes()).hexdigest() for p in image_refs], 'capabilities': capabilities})
    key = deployment.credential()
    if not key:
        raise RuntimeError('Missing video channel credential')
    intent_path = output.with_suffix(output.suffix + '.fal_intent.json')
    intent = {'version': 1, 'fingerprint': signature,
              'prompt_sha256': hashlib.sha256(prompt.strip().encode()).hexdigest(),
              'reference_video_sha256': hashlib.sha256(reference.read_bytes()).hexdigest(),
              'image_sha256': [hashlib.sha256(p.read_bytes()).hexdigest() for p in image_refs],
              'account_sha256': hashlib.sha256(key.encode()).hexdigest(),
              'resolution': str(inputs.get('video_resolution') or '720p'),
              'ratio': str(inputs.get('ratio') or '16:9'), 'duration': duration}
    if _host_ready(output) and sidecar.is_file() and (json.loads(sidecar.read_text()).get('fingerprint') == signature):
        _freeze_submission_intent(intent_path, intent)
        return _host_VideoDelivery(output, last if _host_ready(last) else None)
    _previs_cinema_require_accepted_source(selection, plan=plan, require_current=True, **_previs_cinema_whitebox_review_scope(inputs, shot))
    _require_independent_review(inputs, work_dir, whitebox)
    from tools.director.binding import review_video_submission
    review_video_submission(inputs, ctx, work_dir=work_dir, prompt=prompt, image_refs=image_refs, image_roster=revision_upload_roster)
    _freeze_submission_intent(intent_path, intent)
    if _host_ready(output):
        stale = work_dir / f'previous_{hashlib.sha256(output.read_bytes()).hexdigest()[:12]}.mp4'
        output.replace(stale)
    errors = []
    for model in routes:
        capability = capabilities.get(str(model).lower())
        if capability is None:
            errors.append(f'{model}: no full-video reference adapter registered')
            continue
        try:
            generation_started = time.monotonic()
            if not review_candidate:
                from tools.blender.resume import save_previs_delivery_checkpoint
                save_previs_delivery_checkpoint({**inputs, 'user_input': prompt, 'model': model})
            from models.client import video as configured_video
            def generate(**request):
                return configured_video(model=model,channel=inputs.get('video_channel') or inputs.get('provider'),**request)
            from models.jobs import submission_scope
            with submission_scope(str(output.resolve())):
                content, sent_images = generate(prompt=prompt, reference_video=reference, image_references=image_refs, duration=duration, width=int(inputs.get('w') or 1280), height=int(inputs.get('h') or 720), resolution=str(inputs.get('video_resolution') or '720p'), ratio=str(inputs.get('ratio') or '16:9'), capability={**capability, 'model': model, 'delivery_output': str(output.resolve())})
            if len(content) < 1000 or b'ftyp' not in content[:32]:
                raise RuntimeError(f'{model} returned invalid MP4')
            if os.environ.get('VOL_PAID_JOURNAL_DIR'):
                from models.media import delivery_bytes
                content = delivery_bytes(content, output, model=str(model), width=int(inputs.get('w') or 1280), height=int(inputs.get('h') or 720))
            if inputs.get('continuous_take') is True:
                from tools.media.delivery import delivery_bytes as continuous_delivery_bytes
                content = continuous_delivery_bytes(content, output, duration=duration, fps=int(plan.get('fps', 24)))
            output.parent.mkdir(parents=True, exist_ok=True)
            tmp = output.with_suffix(output.suffix + '.part')
            tmp.write_bytes(content)
            tmp.replace(output)
            ct.log_usage(model=model, api_type='video', elapsed=time.monotonic() - generation_started)
            break
        except Exception as exc:
            from models.jobs import UnknownPaidOutcome
            if isinstance(exc, UnknownPaidOutcome):
                raise
            errors.append(f'{model}: {type(exc).__name__}: {str(exc)[:300]}')
    else:
        raise RuntimeError('full-video reference generation failed: ' + '; '.join(errors))
    ctx.extract_last_frame_fn()(output, last)
    ctx.extract_first_frame_fn()(output, first)
    sidecar.write_text(json.dumps({'fingerprint': signature, 'model': model, 'reference_video': str(reference), 'image_references_sent': [str(p) for p in sent_images], 'finished_first_frame': inputs.get('finished_first_frame'), 'finished_first_frame_origin': inputs.get('finished_first_frame_origin'), 'native_hard_first_frame_lock_verified': False, 'route_notes': errors}, indent=2), encoding='utf-8')
    return _host_VideoDelivery(output, last if _host_ready(last) else None)



import math
TAKEWISE_RECIPE = ('previs-finalize-take-prompts', 'video-gen-takewise-from-previs', 'critic')

def validate_takewise_durations(model: str, cuts: list[dict], fps: float) -> dict:
    """Validate individual provider requests, never internal cuts in whole delivery."""
    from models.capabilities import reference_capability
    capability = reference_capability(model)
    if not capability.get('takewise'):
        raise ValueError('Configured model deployment does not support takewise rendering')
    lower, upper = (capability.get('reference_min_duration_s', 2), capability['max_duration_s'])
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError('takewise requires a positive source FPS')
    for index, cut in enumerate(cuts, 1):
        seconds = (int(cut['end_frame']) - int(cut['start_frame']) + 1) / fps
        if not lower <= seconds <= upper:
            raise ValueError(f'Take {index} request duration {seconds:.9g}s is outside {model} [{lower},{upper}]s. Replan source coverage/timing upstream and obtain an accepted source; do not pad, slow, merge or move approved cuts silently. Whole-video internal short takes remain allowed.')
    return capability

def takewise_directory(inputs: dict, work_dir: Path) -> Path:
    """Candidate-local delivery namespace; approved source work stays immutable."""
    return Path(inputs.get('takewise_work_dir') or work_dir / 'h3_takewise')

def confirmed_timing_issues(report: dict) -> list[dict]:
    """Require an explicit diagnosis with actual source comparison, not prose words."""
    return [issue for issue in report.get('issues', []) if isinstance(issue, dict) and issue.get('defect_type') in ('cut_timing_drift', 'action_phase_replay') and (issue.get('confirmed') is True) and all((issue.get(key) for key in ('evidence', 'source_comparison', 'target'))) and isinstance(issue.get('interval_s'), list) and (len(issue['interval_s']) == 2)]

def takewise_repair_facts(context: dict, report: dict) -> dict:
    """Expose mechanical eligibility to the planner; quality stays with reviews."""
    facts = {'eligible': False, 'confirmed_timing_issues': confirmed_timing_issues(report), 'same_regular_budget': True, 'source_replan_required': False}
    from models.capabilities import model_features
    if not model_features(context.get('model')).get('takewise') or context.get('first_frame_fallback_attempted') or context.get('first_frame_fallback_required') or context.get('review_budget_exhausted') or (context.get('review_phase') != 'regular'):
        facts['reason'] = 'Only the remaining regular H3 repair budget supports this route'
        return facts
    try:
        work = Path(context['work_dir'])
        selection = json.loads((work / 'previs_final_selection.json').read_text())
        facts['source_status'] = selection.get('status')
        if selection.get('status') != 'accepted':
            raise ValueError('Source must be accepted before takewise delivery')
        cuts = json.loads((work / 'cuts.json').read_text())
        plan = json.loads((work / 'previs_plan.json').read_text())
        if len(cuts) < 2 or len(cuts) != len(plan['shots']):
            raise ValueError('Source must have matching multiple actual takes')
        try:
            capability = validate_takewise_durations(context['model'], cuts, float(plan.get('fps', 24)))
        except ValueError:
            facts['source_replan_required'] = True
            raise
        facts.update(min_duration_s=capability['min_duration_s'], max_duration_s=capability['max_duration_s'], take_count=len(cuts))
        if not facts['confirmed_timing_issues']:
            raise ValueError('Confirmed cut/phase source comparison is required')
        facts['eligible'] = True
    except (OSError, ValueError, KeyError, TypeError) as exc:
        facts['reason'] = str(exc)
    return facts
_RANGE = re.compile('^\\s*(\\d+\\.\\d+)s\\s*[-–—]\\s*(\\d+\\.\\d+)s\\s*[:：]', re.M)
_H3_SECTIONS = ('subject_definitions', 'summary', 'retention_analysis', 'detailed_description', 'overall_soundscape', 'non_diegetic_music')
_H3_BASE_SECTIONS = ('integrated_multimodal_description', 'overall_soundscape', 'non_diegetic_music')

def normalize_phase_ranges(prompt: str) -> str:
    """Canonicalize equivalent decimal-second phase headings without changing time."""
    return re.sub('(?m)^(\\s*)(\\d+\\.\\d+)\\s*s\\s*[-–—]\\s*(\\d+\\.\\d+)\\s*s\\s*[:：]', lambda match: f'{match.group(1)}{match.group(2)}s-{match.group(3)}s:', prompt)

def _validate_spans(spans: list[tuple[float, float]], duration: float, label: str) -> None:
    if not spans or (duration >= 6 and len(spans) < 2):
        raise ValueError(f'{label} needs decimal-second ranges for distinct events')
    if abs(spans[0][0]) > 0.01 or abs(spans[-1][1] - duration) > 0.01:
        raise ValueError(f'{label} must cover 0.0s through the target duration')
    for (start, end), next_span in zip(spans, spans[1:] + [(duration, duration)]):
        if end <= start or abs(end - next_span[0]) > 0.01:
            raise ValueError(f'{label} ranges must be positive and contiguous')

def validate_action_timing(prompt: str, duration: float) -> None:
    """Reject prose-only, gapped, or truncated ACTION TIMING sections."""
    if 'ACTION TIMING' not in prompt:
        raise ValueError('video prompt is missing ACTION TIMING')
    timing = prompt.split('ACTION TIMING', 1)[1]
    timing = re.split('(?m)^\\s*(?:对白|摄影与美术|表演与物理|声音|负面约束)\\s*$', timing, maxsplit=1)[0]
    spans = [(float(a), float(b)) for a, b in _RANGE.findall(timing)]
    _validate_spans(spans, duration, 'ACTION TIMING')

def is_h3_reference_prompt(prompt: str) -> bool:
    return bool(re.search('(?m)^subject_definitions:\\s*$', prompt))

def is_h3_base_prompt(prompt: str) -> bool:
    return bool(re.search('(?m)^integrated_multimodal_description:\\s*$', prompt))

def h3_sections(prompt: str) -> dict[str, str]:
    """Return official Ref2VA sections, rejecting missing or reordered headings."""
    matches = list(re.finditer('(?m)^(subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|non_diegetic_music):\\s*$', prompt))
    names = [match.group(1) for match in matches]
    if names != list(_H3_SECTIONS):
        raise ValueError('H3 Ref2VA prompt needs six sections in official order')
    return {name: prompt[match.end():matches[i + 1].start() if i + 1 < len(matches) else len(prompt)].strip() for i, (name, match) in enumerate(zip(names, matches))}

def validate_h3_reference_prompt(prompt: str, duration: float, *, take_count: int | None=None, require_video: bool=True) -> None:
    """Check native Ref2VA structure and bindings, without VOL phase ranges."""
    sections = h3_sections(prompt)
    if require_video and ('<Video 1>' not in sections['subject_definitions'] or '<Video 1>' not in sections['retention_analysis']):
        raise ValueError('H3 Ref2VA prompt must define and analyze <Video 1>')
    if not require_video and re.search('<Video\\s+\\d+>', prompt):
        raise ValueError('H3 image-only reference prompt must not cite an unuploaded video')
    prefix = re.match('\\[([^\\]\\n]+)\\]', sections['summary'])
    task_types = prefix.group(1).split(' + ') if prefix else []
    allowed_types = {'reference generation', 'keyframe completion', 'video editing', 'video continuation', 'audio reference', 'audio reuse'}
    if 'reference generation' not in task_types or len(task_types) != len(set(task_types)) or (not set(task_types).issubset(allowed_types)):
        raise ValueError('H3 reference prompt summary needs a valid task-type prefix including reference generation')
    detail = sections['detailed_description']
    if take_count is not None:
        shots = [int(n) for n in re.findall('(?m)^\\s*\\[Shot\\s+(\\d+)\\]', detail)]
        if shots != list(range(1, take_count + 1)):
            raise ValueError('H3 shot labels must match whitebox camera takes')
    headers = list(re.finditer('(?m)^\\s*\\[Shot\\s+(\\d+)\\]', detail))
    for i, header in enumerate(headers):
        block = detail[header.end():headers[i + 1].start() if i + 1 < len(headers) else len(detail)]
        timestamp = re.match('\\s*At\\s+(\\d+):(\\d{2})\\.(\\d{3})\\b', block)
        if timestamp:
            minutes, seconds, millis = map(int, timestamp.groups())
            cut = minutes * 60 + seconds + millis / 1000
            if seconds >= 60 or not 0 < cut < duration:
                raise ValueError('H3 cut timestamp must fall within the video duration')

def validate_h3_base_prompt(prompt: str, duration: float) -> None:
    matches = list(re.finditer('(?m)^(integrated_multimodal_description|overall_soundscape|non_diegetic_music):\\s*$', prompt))
    if [match.group(1) for match in matches] != list(_H3_BASE_SECTIONS):
        raise ValueError('H3 base prompt needs three sections in official order')
    detail = prompt[matches[0].end():matches[1].start()]
    spans = [(float(a), float(b)) for a, b in _RANGE.findall(detail)]
    _validate_spans(spans, duration, 'integrated_multimodal_description')

def validate_h3_subject_references(prompt: str, *, aliases=()) -> None:
    """Check declared Subject tags and recognizable name/role aliases.

    This is a lexical guard, not a semantic proof of reference binding. Dialogue
    and visible-text payloads are exempt because their supplied words are exact.
    Keep it separate from timeline validation so frozen legacy jobs can resume.
    """
    sections = h3_sections(prompt)
    definitions = sections['subject_definitions']
    declared = re.findall('(?m)^\\s*(<Subject [1-9]\\d*>)(?=\\s|:)', definitions)
    if not declared or len(declared) != len(set(declared)):
        raise ValueError('H3 needs unique Subject definitions')
    used = set(re.findall('<Subject\\s+\\d+>', prompt))
    if used - set(declared):
        raise ValueError(f'H3 undefined Subject tags: {sorted(used - set(declared))}')
    names = {str(alias).strip() for alias in aliases if str(alias).strip()}
    for match in re.finditer('(?m)^\\s*<Subject [1-9]\\d*>\\s*(?::|is)\\s+([A-Z][a-z]+)(?=,|\\s+the\\b)', definitions):
        names.add(match.group(1))
    roles = {f'the {role}' for role in ('knight', 'dragon', 'rider', 'horse', 'man', 'woman', 'guard') if re.search(f'\\b{role}\\b', definitions, re.I)}
    prose = '\n'.join((value for key, value in sections.items() if key != 'subject_definitions'))
    prose = re.sub('<(d|text)\\b[^>]*>.*?</\\1>', '', prose, flags=re.S)
    hits = sorted((alias for alias in names | roles if re.search(f'(?<!\\w){re.escape(alias)}(?!\\w)', prose, re.I)))
    if hits:
        raise ValueError(f'Use defined Subject tags instead of name/role aliases: {hits}')

def validate_video_prompt_timing(prompt: str, duration: float, *, take_count: int | None=None) -> None:
    if is_h3_reference_prompt(prompt):
        validate_h3_reference_prompt(prompt, duration, take_count=take_count)
    elif is_h3_base_prompt(prompt):
        validate_h3_base_prompt(prompt, duration)
    else:
        validate_action_timing(prompt, duration)


def _takewise_probe(path: Path) -> dict:
    result = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-show_entries', 'stream=codec_type,width,height,avg_frame_rate,nb_read_frames', '-of', 'json', str(path)], check=True, capture_output=True, text=True)
    streams = json.loads(result.stdout)['streams']
    video = next((stream for stream in streams if stream['codec_type'] == 'video'))
    return {**video, 'has_audio': any((s['codec_type'] == 'audio' for s in streams))}

def _takewise_available_frames(path: Path, probe: dict, fps: int) -> int:
    from fractions import Fraction
    if Fraction(probe['avg_frame_rate']) == fps:
        return int(probe['nb_read_frames'])
    result = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror', '-i', str(path), '-vf', f'fps={fps}', '-an', '-f', 'null', '-progress', 'pipe:1', '-'], check=True, capture_output=True, text=True)
    values = re.findall('(?m)^frame=(\\d+)$', result.stdout)
    if not values:
        raise RuntimeError('Cannot count normalized take frames')
    return int(values[-1])

def _tool_video_gen_takewise_from_previs(inputs: dict, ctx: _host_ToolContext) -> _host_VideoDelivery:
    """Generate accepted source takes and join exact frames; audio is independent."""
    from tools.blender.continuity import _shot_context as _local_shot_context
    from tools.blender.validation import _digest as _local_digest
    from tools.blender.validation import _previs_duration as _local_previs_duration
    from tools.registry import VideoDelivery as _host_VideoDelivery
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.review import require_accepted_source as _previs_cinema_require_accepted_source
    from tools.blender.review import whitebox_review_scope as _previs_cinema_whitebox_review_scope
    import os
    from models.client import video as configured_video
    def generate(**request):
        return configured_video(model=inputs.get('model'),channel=inputs.get('video_channel') or inputs.get('provider'),**request)
    if inputs.get('previs_initial_first_frame') or inputs.get('finished_first_frame_origin') == 'initial_previs':
        raise ValueError('initial first-frame strategy requires the whole-shot H3 route')
    prompt = _host_require_text(inputs, 'user_input', 'video-gen-takewise-from-previs')
    shot, _, _, work_dir = _local_shot_context(inputs, ctx)
    if prompt.strip() != (work_dir / 'final_video_prompt.txt').read_text().strip():
        raise ValueError('takewise generation requires the saved whole-shot prompt')
    selection = json.loads((work_dir / 'previs_final_selection.json').read_text())
    from tools.generation.reference import validate_takewise_durations
    from tools.generation.reference import takewise_directory
    take_dir = takewise_directory(inputs, work_dir)
    manifest_path = take_dir / 'manifest.json'
    if not manifest_path.is_file():
        raise FileNotFoundError('run previs-finalize-take-prompts first')
    records = json.loads(manifest_path.read_text())['takes']
    cuts = json.loads((work_dir / 'cuts.json').read_text())
    plan = json.loads((work_dir / 'previs_plan.json').read_text())
    validate_takewise_durations(str(inputs.get('model') or '').lower(), cuts, float(plan.get('fps', 24)))
    if len(records) != len(cuts) or len(cuts) != len(plan['shots']) or len(cuts) < 2:
        raise ValueError('takewise prompt count and actual cuts differ')
    fps = int(plan.get('fps', 24))
    if fps <= 0 or fps != float(plan.get('fps', 24)):
        raise ValueError('takewise requires a positive integer source FPS')
    model = str(inputs.get('model') or '').lower()
    from models.capabilities import reference_capability
    capabilities = {model: reference_capability(model)}
    if not capabilities[model].get('takewise'):
        raise ValueError('Configured model deployment does not support takewise rendering')
    whitebox = work_dir / 'whitebox_cuts.mp4'
    output = Path(inputs['out_path'])
    first_out, last_out = (Path(inputs['first_frame_out']), Path(inputs['last_frame_out']))
    from models.capabilities import model_features
    duration_features = model_features(inputs.get('model'),kind='video')
    duration = _local_previs_duration(inputs.get('duration') or shot.resolved_duration or 8,max_seconds=int(duration_features.get('max_duration_s') or max(duration_features.get('durations',range(4,16)))))
    source_probe = _takewise_probe(whitebox)
    from fractions import Fraction
    if Fraction(source_probe['avg_frame_rate']) != fps:
        raise ValueError('source FPS differs from the cut timeline')
    frame_counts = []
    next_frame = 1
    for record, cut, planned in zip(records, cuts, plan['shots']):
        first, last = (int(cut['start_frame']), int(cut['end_frame']))
        if first != next_frame or last < first or cut.get('shot') != planned['id']:
            raise ValueError('source cuts must be contiguous and match take IDs')
        count = last - first + 1
        if record.get('cut') != cut or abs(float(record['duration_s']) - count / fps) > 1e-06:
            raise ValueError('take prompt manifest differs from exact source cuts; finalize again')
        frame_counts.append(count)
        next_frame = last + 1
    if sum(frame_counts) != int(source_probe['nb_read_frames']) or abs(sum(frame_counts) / fps - duration) > 1e-06:
        raise ValueError('source cuts must cover the complete requested frame timeline')
    from models.routing import resolve
    from math import ceil
    deployment = resolve('video', model=model, channel=inputs.get('video_channel') or inputs.get('provider'), require={'video_reference'})
    requests = []
    for record, cut, count in zip(records, cuts, frame_counts):
        take_prompt = Path(record['prompt']).read_text().strip()
        images = [Path(value) for value in record['images']]
        if not images or any((not image.is_file() for image in images)):
            raise FileNotFoundError('takewise image reference missing')
        limit = capabilities[model].get('max_image_references')
        if limit is not None and len(images) > int(limit):
            raise ValueError('takewise image references exceed the provider capacity')
        source_duration = count / fps
        if source_duration < 2 or source_duration > 15:
            raise ValueError('Each reference-video take must be between 2 and 15 seconds')
        generation_duration = max(5, ceil(source_duration))
        requests.append({'cut': cut, 'frame_count': count, 'duration_s': count / fps, 'prompt_sha256': hashlib.sha256(take_prompt.encode()).hexdigest(), 'images': [str(image.resolve()) for image in images], 'image_sha256': [hashlib.sha256(image.read_bytes()).hexdigest() for image in images], 'transmitted_parameters': {'duration': generation_duration, 'ratio': str(inputs.get('ratio') or '16:9'), 'resolution': str(inputs.get('video_resolution') or '720p')}, 'model': model, 'endpoint': deployment.base_url})
    key = deployment.credential()
    if not key:
        raise RuntimeError('Missing video channel credential')
    full_signature = _local_digest({'version':2, 'model_binding':deployment.identity, 'account_sha256':hashlib.sha256(key.encode()).hexdigest(), 'source': hashlib.sha256(whitebox.read_bytes()).hexdigest(), 'fps': fps, 'requests': requests, 'capability': capabilities[model]})
    sidecar = take_dir / 'generation.source.json'
    request_path = take_dir / 'generation.request.json'
    if request_path.is_file():
        if json.loads(request_path.read_text()).get('fingerprint') != full_signature:
            raise ValueError('Takewise request changed; restore recorded inputs or use a new round')
    elif any(take_dir.glob('take_*/generation.request.json')) or any(take_dir.glob('take_*/final.mp4*')):
        raise RuntimeError('Existing takewise delivery has no frozen request; recover it before continuing')
    if _host_ready(output) and sidecar.is_file() and (json.loads(sidecar.read_text()).get('fingerprint') == full_signature):
        saved = json.loads(sidecar.read_text())
        if saved.get('output_sha256') != hashlib.sha256(output.read_bytes()).hexdigest():
            raise RuntimeError('Takewise output changed since verified assembly')
        if not _host_ready(first_out):
            ctx.extract_first_frame_fn()(output, first_out)
        if not _host_ready(last_out):
            ctx.extract_last_frame_fn()(output, last_out)
        return _host_VideoDelivery(output, last_out if _host_ready(last_out) else None)
    _previs_cinema_require_accepted_source(selection, plan=plan, require_current=True, **_previs_cinema_whitebox_review_scope(inputs, shot))
    _state_io_write_json_atomic(request_path, {'fingerprint': full_signature, 'route': 'takewise', 'fps': fps, 'source_sha256': hashlib.sha256(whitebox.read_bytes()).hexdigest(), 'takes': requests, 'audio_policy': 'independently_generated_take_audio', 'audio_continuity': 'unverified; cross-cut dialogue, voice and ambience may restart'})
    from tools.blender.resume import save_previs_delivery_checkpoint
    save_previs_delivery_checkpoint({**inputs, 'delivery_tool': 'video-gen-takewise-from-previs', 'takewise_work_dir': str(take_dir)})
    from tools.director.binding import review_video_submission
    actual_prompts = '\n\n'.join(('[ACTUAL TAKE ' + str(i + 1) + ']\n' + Path(r['prompt']).read_text().strip() for i, r in enumerate(records)))
    actual_images = list(dict.fromkeys((Path(p) for r in records for p in r['images'])))
    actual_take_requests = [{'take_index': i + 1, 'cut': request['cut'], 'fps': fps, 'duration_s': request['duration_s'], 'prompt': Path(record['prompt']).read_text().strip(), 'ordered_images': [{'index': n + 1, 'path': p, 'sha256': request['image_sha256'][n]} for n, p in enumerate(request['images'])]} for i, (record, request) in enumerate(zip(records, requests))]
    review_video_submission(inputs, ctx, work_dir=work_dir, prompt=actual_prompts, image_refs=actual_images, take_requests=actual_take_requests)
    generated, probes = ([], [])
    for index, (record, request, count) in enumerate(zip(records, requests, frame_counts)):
        segment_dir = take_dir / f'take_{index + 1:02d}'
        segment_dir.mkdir(exist_ok=True)
        source = segment_dir / 'whitebox_cuts.mp4'
        source_sidecar = segment_dir / 'source.json'
        source_signature = _local_digest({'whitebox': hashlib.sha256(whitebox.read_bytes()).hexdigest(), 'cut': request['cut'], 'fps': fps})
        if not (_host_ready(source) and source_sidecar.is_file() and (json.loads(source_sidecar.read_text()).get('fingerprint') == source_signature)):
            subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(whitebox), '-vf', f"trim=start_frame={request['cut']['start_frame'] - 1}:end_frame={request['cut']['end_frame']},setpts=PTS-STARTPTS", '-an', '-r', str(fps), '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(source)], check=True)
            _state_io_write_json_atomic(source_sidecar, {'fingerprint': source_signature})
        images = [Path(value) for value in request['images']]
        take_prompt = Path(record['prompt']).read_text().strip()
        take_output = segment_dir / 'final.mp4'
        take_sidecar = segment_dir / 'generation.source.json'
        upload_video = source
        upload_sha = hashlib.sha256(upload_video.read_bytes()).hexdigest()
        signature = _local_digest({**request, 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'upload_video_sha256': upload_sha})
        take_request_path = segment_dir / 'generation.request.json'
        if take_request_path.is_file() and json.loads(take_request_path.read_text()).get('fingerprint') != signature:
            raise ValueError('Frozen take request changed; recover its recorded inputs before continuing')
        _state_io_write_json_atomic(take_request_path, {**request, 'fingerprint': signature, 'source': str(source), 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'upload_video': str(upload_video), 'upload_video_sha256': upload_sha, 'delivery_output': str(take_output.resolve())})
        temporary = take_output.with_suffix('.part.mp4')
        if not _host_ready(take_output) and take_sidecar.is_file() and _host_ready(temporary):
            receipt = json.loads(take_sidecar.read_text())
            if receipt.get('fingerprint') == signature and receipt.get('output_sha256') == hashlib.sha256(temporary.read_bytes()).hexdigest():
                temporary.replace(take_output)
        if (_host_ready(take_output) or _host_ready(temporary)) and (not take_sidecar.is_file()):
            raise RuntimeError('Downloaded take exists without its delivery receipt; recover the recorded result before any paid retry')
        if not (_host_ready(take_output) and take_sidecar.is_file() and (json.loads(take_sidecar.read_text()).get('fingerprint') == signature)):
            if take_sidecar.is_file():
                raise RuntimeError('Recorded take delivery is missing or changed; restore it before any paid retry')
            started = time.monotonic()
            from models.jobs import submission_scope
            with submission_scope(str(take_output.resolve())):
                body, sent = generate(prompt=take_prompt, reference_video=upload_video, image_references=images, duration=request['transmitted_parameters']['duration'], resolution=request['transmitted_parameters']['resolution'], ratio=str(inputs.get('ratio') or '16:9'), capability={**capabilities[model], 'model': model, 'delivery_output': str(take_output.resolve())})
            if sent != images or len(body) < 1000 or b'ftyp' not in body[:32]:
                raise RuntimeError('takewise H3 returned invalid media or image order')
            temporary.write_bytes(body)
            _state_io_write_json_atomic(take_sidecar, {'fingerprint': signature, 'request': str(take_request_path), 'output_sha256': hashlib.sha256(body).hexdigest()})
            temporary.replace(take_output)
            ct.log_usage(model=model, api_type='video', elapsed=time.monotonic() - started)
        elif json.loads(take_sidecar.read_text()).get('output_sha256') != hashlib.sha256(take_output.read_bytes()).hexdigest():
            raise RuntimeError('Downloaded take changed since delivery')
        probe = _takewise_probe(take_output)
        available = _takewise_available_frames(take_output, probe, fps)
        _state_io_write_json_atomic(segment_dir / 'frame_validation.json', {'required': count, 'available_at_target_fps': available, 'fps': fps, 'probe': probe, 'status': 'sufficient' if available >= count else 'short'})
        if available < count:
            raise RuntimeError(f'Take {index + 1} is short: {available} < {count} frames; no motion padding or automatic paid retry')
        if probes and (probe['width'], probe['height']) != (probes[0]['width'], probes[0]['height']):
            raise RuntimeError('Take output dimensions differ; revise explicitly before assembly')
        generated.append(take_output)
        probes.append(probe)
    video_filters = [f'[{i}:v]fps={fps},trim=end_frame={count},setpts=N/({fps}*TB)[v{i}]' for i, count in enumerate(frame_counts)]
    audio_present = all((probe['has_audio'] for probe in probes))
    if audio_present:
        audio_filters = [f'[{i}:a]atrim=duration={count / fps:.12f},asetpts=PTS-STARTPTS[a{i}]' for i, count in enumerate(frame_counts)]
        links = ''.join((f'[v{i}][a{i}]' for i in range(len(generated))))
        graph = ';'.join(video_filters + audio_filters + [f'{links}concat=n={len(generated)}:v=1:a=1[v][a]'])
        maps = ['-map', '[v]', '-map', '[a]', '-c:a', 'aac', '-b:a', '192k']
    else:
        links = ''.join((f'[v{i}]' for i in range(len(generated))))
        graph = ';'.join(video_filters + [f'{links}concat=n={len(generated)}:v=1:a=0[v]'])
        maps = ['-map', '[v]', '-an']
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix('.takewise.part.mp4')
    subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', *[item for path in generated for item in ('-i', str(path))], '-filter_complex', graph, *maps, '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(temporary)], check=True)
    assembled = _takewise_probe(temporary)
    if int(assembled['nb_read_frames']) != sum(frame_counts) or Fraction(assembled['avg_frame_rate']) != fps:
        raise RuntimeError('Takewise assembly changed the exact frame timeline; output not promoted')
    temporary.replace(output)
    ctx.extract_first_frame_fn()(output, first_out)
    ctx.extract_last_frame_fn()(output, last_out)
    _state_io_write_json_atomic(sidecar, {'fingerprint': full_signature, 'model': model, 'route': 'takewise', 'takes': [str(path) for path in generated], 'cuts': cuts, 'frame_counts': frame_counts, 'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'request': str(request_path), 'audio_policy': 'independently_generated_take_audio', 'audio_retained': audio_present, 'audio_continuity': 'unverified; dialogue/voice/ambience may restart', 'missing_audio_policy': 'omit_all_audio_if_any_take_has_no_track'})
    return _host_VideoDelivery(output, last_out if _host_ready(last_out) else None)
