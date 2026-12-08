from __future__ import annotations
import copy
import hashlib
import json
import math
import subprocess
import time
from fractions import Fraction
from pathlib import Path

def _sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def _check(report, name, status, detail):
    report['checks'].append({'name': name, 'status': status, 'detail': detail})
    if status == 'fail':
        report['blocking_issues'].append(f'{name}: {detail}')

def _bind(report, path):
    path = Path(path).resolve()
    report['bindings'][str(path)] = _sha(path)

def _unchanged(report):
    return all((Path(path).is_file() and _sha(path) == digest for path, digest in report['bindings'].items()))

def inspect_design(film, directory):
    """Check the actual persisted candidate and its executable timing, not aesthetics."""
    from vol.program import CompileError as _errors_CompileError
    from vol.program import load_program
    from tools.authoring.photography import validate_narrative
    from tools.authoring.photography import validate_design
    from tools.authoring.prompts import prompt_material
    directory = Path(directory).resolve()
    report = {'version': 1, 'stage': 'design', 'bindings': {}, 'checks': [], 'blocking_issues': [], 'takes': [], 'visual_validation': 'not_run'}
    try:
        paths = [directory / name for name in ('program.py', 'program.elaborated.json', 'program.compiled.json')]
        for path in paths:
            _bind(report, path)
        concept = directory / 'program.photography.md'
        if concept.is_file():
            _bind(report, concept)
        source = load_program(paths[0])
        validate_narrative(source)
        source.video_model, source.follow_video_model = (film.video_model, film.follow_video_model)
        authored = json.loads(paths[1].read_text())
        compiled = json.loads(paths[2].read_text())
        by_scene = {row['id']: row['shots'] for row in authored['scenes']}
        source_ids = [s.id for s in source.all_shots()]
        if source_ids != [s.id for s in film.all_shots()]:
            raise ValueError('Program Shot IDs differ from the current Film')
        if source_ids != [s['id'] for sc in compiled['scenes'] for s in sc['shots']]:
            raise ValueError('Compiled Shot IDs differ from Program')
        for scene in source.scenes:
            validate_design(source, scene, by_scene[scene.id], require_directing=True)
        compiled_shots = {s['id']: s for sc in compiled['scenes'] for s in sc['shots']}
        for original, shot in zip(source.all_shots(), film.all_shots()):
            if [b.to_dict() for b in original.source_beats] != [b.to_dict() for b in shot.source_beats]:
                raise ValueError(f'{shot.id}: source Beats changed during elaboration')
            if original.emotion != shot.emotion:
                raise ValueError(f'{shot.id}: source emotional framing changed')
            if compiled_shots[shot.id].get('cinematography') != shot.cinematography:
                raise ValueError(f'{shot.id}: persisted photography differs from current Film')
            packet = prompt_material(film, shot)
            cursor = 0.0
            for take in packet['takes']:
                start, end = take['time_range_s']
                if abs(start - cursor) > 1e-05 or not math.isfinite(end) or end <= start:
                    raise ValueError(f"{take['id']}: overlapping, gapped or invalid Take range")
                row = {'shot_id': shot.id, 'take_id': take['id'], 'time_range_s': [start, end], 'duration_s': round(end - start, 6), 'purpose': take['purpose'], 'camera': take['camera'], 'action_phases': [{'beat_id': b['id'], 'time_range_s': b['time_range_s'], 'performance': b['performance']} for b in take['beats']]}
                report['takes'].append(row)
                cursor = end
            if abs(cursor - shot.resolved_duration) > 1e-05:
                raise ValueError(f'{shot.id}: Take ranges do not cover the generation request')
        _check(report, 'source_and_timeline', 'pass', 'Program, authored JSON, compiled photography and Take ranges agree.')
    except (OSError, ValueError, KeyError, TypeError, StopIteration, _errors_CompileError) as exc:
        _check(report, 'source_and_timeline', 'fail', str(exc))
    _check(report, 'rendered_motion_and_geometry', 'unverified', 'Text cannot certify crop, occlusion, speed, focus, exposure or natural motion.')
    return report

def _probe(video):
    result = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-show_entries', 'stream=codec_type,avg_frame_rate,nb_read_frames,width,height', '-of', 'json', str(video)], check=True, capture_output=True, text=True, timeout=60)
    stream = next((s for s in json.loads(result.stdout)['streams'] if s['codec_type'] == 'video'))
    fps = float(Fraction(stream['avg_frame_rate']))
    frames = int(stream['nb_read_frames'])
    if fps <= 0 or frames <= 0:
        raise ValueError('Video has no positive frame clock')
    return {**stream, 'fps': fps, 'frames': frames, 'duration_s': frames / fps}

def inspect_whitebox(directory, inputs):
    """Reuse native full-video acceptance; bind it to the actual MP4 and cut clock."""
    from tools.blender.review import require_accepted_source
    from tools.blender.review import whitebox_review_scope
    directory = Path(directory).resolve()
    report = {'version': 1, 'stage': 'whitebox', 'bindings': {}, 'checks': [], 'blocking_issues': [], 'visual_validation': 'unverified'}
    try:
        video = directory / 'whitebox_cuts.mp4'
        for name in ('whitebox_cuts.mp4', 'whitebox.blend', 'previs_plan.json', 'cuts.json', 'previs_final_selection.json'):
            _bind(report, directory / name)
        probe = _probe(video)
        report['video'] = probe
        plan = json.loads((directory / 'previs_plan.json').read_text())
        cuts = json.loads((directory / 'cuts.json').read_text())
        if abs(probe['fps'] - float(plan['fps'])) > 1e-05:
            raise ValueError('Video FPS differs from the source plan')
        cursor = 1
        for cut in cuts:
            if cut['start_frame'] != cursor or cut['end_frame'] < cursor:
                raise ValueError('Cut clock contains a gap or overlap')
            cursor = cut['end_frame'] + 1
        if not cuts or cursor - 1 != probe['frames']:
            raise ValueError('Cuts do not cover the actual video frame count')
        expected = sum((float(row['duration_s']) for row in plan['shots']))
        if abs(expected - probe['duration_s']) > 1 / probe['fps'] + 1e-05:
            raise ValueError('Rendered duration differs from the source plan')
        selection = json.loads((directory / 'previs_final_selection.json').read_text())
        attempt = directory / 'previs_attempts' / f"round_{selection['round']}"
        receipt = attempt / 'review_media.json'
        _bind(report, receipt)
        media = json.loads(receipt.read_text())
        digest = report['bindings'][str(video.resolve())]
        if not any((row.get('sha256') == digest for row in media.get('videos', []))):
            raise ValueError('Native visual review did not receive this exact video')
        if media.get('review_context_key') != selection.get('review_context_key'):
            raise ValueError('Native review context differs from selected review')
        require_accepted_source(selection, plan=plan, require_current=True, **whitebox_review_scope(inputs))
        _check(report, 'video_and_native_review', 'pass', 'Actual MP4 frame clock and exact-video native visual acceptance verified.')
        report['visual_validation'] = 'native_review_verified'
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, StopIteration, ZeroDivisionError, subprocess.SubprocessError) as exc:
        _check(report, 'video_and_native_review', 'fail', str(exc))
    return report

def _assess_review(raw, report):
    """Preserve model score and raw verdict; enforce coverage and known blockers."""
    from models.runtime import parse_json
    review = parse_json(raw)
    if review.get('decision') not in ('ready', 'revise'):
        raise ValueError('Harness reviewer must return ready or revise')
    score = review.get('score')
    if isinstance(score, bool) or not isinstance(score, (float, int)) or (not math.isfinite(score)) or (not 0 <= score <= 10):
        raise ValueError('Harness reviewer score must be finite and within 0–10')
    issues = review.get('blocking_issues')
    if not isinstance(issues, list):
        raise ValueError('Harness reviewer must return blocking_issues')
    expected = [(t['shot_id'], t['take_id']) for t in report['takes']]
    assessments = review.get('take_assessments', [])
    if not isinstance(assessments, list):
        assessments = []
    actual = [(r.get('shot_id'), r.get('take_id')) for r in assessments if isinstance(r, dict)]
    if actual != expected:
        _check(report, 'take_review_coverage', 'fail', 'Duration review must cover each actual Take once in order.')
    else:
        for row in assessments:
            if row.get('duration_judgment') not in ('earned', 'needs_preview', 'revise') or not isinstance(row.get('evidence'), str) or (not row['evidence'].strip()):
                _check(report, 'take_review_coverage', 'fail', 'Every Take needs a duration judgment and specific evidence.')
                break
            if row['duration_judgment'] == 'revise':
                _check(report, 'take_duration', 'fail', f"{row['take_id']}: {row['evidence']}")
        else:
            _check(report, 'take_review_coverage', 'pass', 'Every Take has an explicit duration assessment.')
    effective = copy.deepcopy(review)
    effective['model_decision'] = review['decision']
    if issues or report['blocking_issues']:
        effective['decision'] = 'revise'
    effective['blocking_issues'] = issues + report['blocking_issues']
    return effective

def run_harness(inputs, ctx):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    directory = Path(inputs.get('work_dir') or inputs['out_dir']).resolve()
    stage = inputs.get('stage', 'design')
    folder = directory / 'harness'
    folder.mkdir(parents=True, exist_ok=True)
    if stage == 'design':
        report = inspect_design(inputs['film'], directory)
    elif stage == 'whitebox':
        report = inspect_whitebox(directory, inputs)
    else:
        raise ValueError('Harness stage must be design or whitebox')
    path = folder / f'{stage}.json'
    if path.exists():
        shutil_path = folder / 'history' / f'{stage}.{time.time_ns()}.json'
        shutil_path.parent.mkdir(exist_ok=True)
        shutil_path.write_bytes(path.read_bytes())
    _state_io_write_json_atomic(path, report)
    if inputs.get('review'):
        if stage != 'design' or not inputs.get('skill_text'):
            raise ValueError('Design model review requires a mounted review skill')
        from tools.model_call.tool import _tool_llm_call
        output = Path(inputs['output_path'])
        if not output.is_absolute():
            output = directory / output
        call = {**inputs, 'artifact_only': True, 'output_path': str(output), 'user_input': inputs['user_input'] + '\n\nDeterministic harness evidence:\n' + json.dumps({'checks': report['checks'], 'blocking_issues': report['blocking_issues'], 'takes': [{k: t[k] for k in ('shot_id', 'take_id', 'time_range_s', 'duration_s')} for t in report['takes']]}, ensure_ascii=False)}
        _tool_llm_call(call, ctx)
        raw = output.read_text()
        raw_path = folder / f'model_review.{time.time_ns()}.json'
        raw_path.write_text(raw)
        effective = _assess_review(raw, report)
        if not _unchanged(report):
            _check(report, 'candidate_identity', 'fail', 'Candidate files changed during review.')
            effective['decision'] = 'revise'
            effective['blocking_issues'].append(report['blocking_issues'][-1])
        effective['harness_report'] = str(path)
        effective['raw_model_report'] = str(raw_path)
        report['decision'] = effective['decision']
        _state_io_write_json_atomic(output, effective)
    else:
        report['decision'] = 'revise' if report['blocking_issues'] else 'checks_passed'
    _state_io_write_json_atomic(path, report)
    if not inputs.get('review') and report['blocking_issues']:
        raise RuntimeError(f'Harness blocked {stage}; see {path}')
    return None
