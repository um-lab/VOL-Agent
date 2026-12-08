from __future__ import annotations
from pathlib import Path
import copy
import datetime
import json
import re

def record_shot_acceptance(run, shot_id, candidate, authorization, native_review=None):
    """Record an explicit human decision for one immutable video, without a model verdict."""
    from tools.model_call.tool import sha as _learning_sha
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    run, candidate = (Path(run).resolve(), Path(candidate).resolve())
    if not authorization.strip() or not re.fullmatch('[A-Za-z0-9_-]+', shot_id):
        raise ValueError('A shot id and explicit human authorization are required')
    if not candidate.is_relative_to(run) or not candidate.is_file():
        raise ValueError('The accepted candidate must exist inside this run')
    paths = [candidate]
    if native_review:
        review = Path(native_review).resolve()
        if not review.is_relative_to(run) or not review.is_file():
            raise ValueError('The preserved native review must exist inside this run')
        paths.append(review)
    record = {'stage': 'shot', 'shot_id': shot_id, 'approved': True, 'authority': 'explicit_human_acceptance', 'authorization': authorization, 'recorded_at': datetime.datetime.now().astimezone().isoformat(), 'candidate': str(candidate), 'native_review': str(paths[1]) if len(paths) > 1 else None, 'bindings': {str(p): _learning_sha(p) for p in paths}, 'limits': 'This exact Shot video only. Human acceptance is not a completed model assessment. Native scores, failed checks and all other stage gates remain unchanged.'}
    target = run / 'preproduction_audit/human_shot_acceptances' / (shot_id + '.json')
    if target.exists():
        existing = json.loads(target.read_text())
        if existing.get('candidate') != record['candidate'] or existing.get('bindings') != record['bindings']:
            raise ValueError('A different human Shot acceptance is already recorded')
        return existing
    _state_io_write_json_atomic(target, record)
    return record

def accepted_shot(run, shot_id):
    from tools.model_call.tool import sha as _learning_sha
    if not re.fullmatch('[A-Za-z0-9_-]+', shot_id):
        raise ValueError('Invalid shot id')
    run = Path(run).resolve()
    path = run / 'preproduction_audit/human_shot_acceptances' / (shot_id + '.json')
    if not path.is_file():
        return None
    record = json.loads(path.read_text())
    if record.get('stage') != 'shot' or record.get('shot_id') != shot_id or record.get('authority') != 'explicit_human_acceptance' or (record.get('approved') is not True) or (not record.get('authorization', '').strip()) or (record.get('candidate') not in record.get('bindings', {})) or any((not Path(p).resolve().is_relative_to(run) or not Path(p).is_file() or _learning_sha(p) != digest for p, digest in record.get('bindings', {}).items())):
        raise ValueError('Human Shot acceptance no longer matches the accepted media and evidence')
    return record

def record_first_frame_acceptance(run, work, reference, review_path, authorization):
    from tools.model_call.tool import sha as _learning_sha
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    run, work, review_path = (Path(run).resolve(), Path(work).resolve(), Path(review_path).resolve())
    if not authorization.strip():
        raise ValueError('Explicit human authorization is required')
    first = work / 'initial_first_frame/real_first_frame.png'
    manifest = json.loads((first.parent / 'manifest.json').read_text())
    if manifest.get('status') != 'approved' or manifest.get('image_sha256') != _learning_sha(first):
        raise ValueError('Human acceptance requires the actual internally reviewed image')
    report = json.loads(review_path.read_text())
    style = report['director_style_review']
    if style.get('score') != 7 or report.get('blockers') or set(style.get('blocking_issues', [])) - {'Source-grounded director style is below 8'} or any((style.get(g, {}).get('approved') is not True for g in ('reference_match', 'implementation_consistency'))):
        raise ValueError('This acceptance is limited to the current conforming 7-point opening')
    inputs = review_path.with_name(review_path.stem.removeprefix('assessed_') + '.inputs.json')
    media = json.loads(inputs.read_text())['media']
    if not any((row['path'] == str(first) and row['sha256'] == _learning_sha(first) for row in media)) or any((not Path(row['path']).is_file() or _learning_sha(row['path']) != row['sha256'] for row in media)):
        raise ValueError('Native review is not bound to this current image and source')
    paths = [first, work / 'whitebox_cuts.mp4', Path(reference), run / 'used_director_skill.md', review_path, inputs]
    record = {'stage': 'first_frame', 'authority': 'explicit_human_acceptance', 'authorization': authorization, 'recorded_at': datetime.datetime.now().astimezone().isoformat(), 'accepted_score': 7, 'native_review': str(review_path), 'approved': True, 'bindings': {str(p): _learning_sha(p) for p in paths}, 'limits': 'This exact opening only. Native scores remain unchanged. No global threshold, whitebox, video style, performance or physics gate is relaxed.'}
    _state_io_write_json_atomic(run / 'preproduction_audit/human_first_frame_acceptance.json', record)
    return record

def accepted_first_frame(run, work, first, packet):
    from tools.model_call.tool import sha as _learning_sha
    from tools.review.director import assess_director_review as _maintenance_assess_director_review
    path = Path(run) / 'preproduction_audit/human_first_frame_acceptance.json'
    if not path.is_file():
        return None
    record = json.loads(path.read_text())
    if record.get('stage') != 'first_frame' or record.get('authority') != 'explicit_human_acceptance' or record.get('approved') is not True or (str(Path(first).resolve()) not in record.get('bindings', {})) or any((not Path(p).is_file() or _learning_sha(p) != h for p, h in record['bindings'].items())):
        return None
    native = json.loads(Path(record['native_review']).read_text())
    checked = _maintenance_assess_director_review(copy.deepcopy(native), reference_evidence=packet, stage='first_frame')
    issues = set(checked['director_style_review']['blocking_issues'])
    if issues - {'Source-grounded director style is below 8'} or checked.get('blockers'):
        return None
    return {'approved': True, 'blockers': [], 'repair_stage': 'keep', 'evidence': 'User accepted this exact Gemini opening at its preserved native score 7/10.', 'approval_authority': 'explicit_human_acceptance', 'human_acceptance': record, 'native_review': native, 'director_style_review': native['director_style_review']}
