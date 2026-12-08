"""Film tool implementation."""
from __future__ import annotations
from vol.paths import TOOLS_ROOT
from tools.review.director import director_contract as _maintenance_director_contract
RUBRIC = _maintenance_director_contract('review.film_assessment.module.1')
ASSESSMENT_SCHEMA = _maintenance_director_contract('review.film_assessment.module.2')
AXIS_SCHEMAS = {'story': 'Return JSON {story:{passed:bool,checks:[{id,requirement:"exact frozen human quote",\nverdict:matched|deviates|unverified,candidate_span_s:[0,1],evidence,severity:none|minor|major|blocking}]},summary}.\nCover every frozen requirement exactly once; do not judge reference style in this axis.', 'craft': _maintenance_director_contract('review.film_assessment.module.3'), 'reference': _maintenance_director_contract('review.film_assessment.module.4')}

def _assessment_text(row, key):
    if not isinstance(row.get(key), str) or not row[key].strip():
        raise ValueError('Finished-film evidence missing ' + key)

def _validate_state_changes(row):
    """Require explicit, scene-independent before/after observations for changes."""
    changes = row.get('state_changes')
    if not isinstance(changes, list):
        raise ValueError('Cut review requires a state_changes list')
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError('Each state change must be an object')
        for field in ('attribute', 'before', 'after', 'interpretation'):
            _assessment_text(change, field)

def _span(row, key, duration):
    import math as _maintenance_math
    span = row.get(key)
    if not isinstance(span, list) or len(span) != 2 or any((isinstance(x, bool) or not isinstance(x, (int, float)) or (not _maintenance_math.isfinite(x)) for x in span)) or (not 0 <= span[0] < span[1] <= duration):
        raise ValueError('Finished-film evidence interval outside actual media: ' + key)

def native_axis_summary(component, axis):
    """Preserve a native summary whether placed at envelope or axis level.

    This is a structural location alias only; it never writes observations,
    scores or verdicts. Missing summaries remain invalid.
    """
    part = component.get(axis)
    if not isinstance(part, dict):
        raise ValueError('Native assessment missing axis object: ' + axis)
    values = []
    for location, row in (('summary', component), (axis + '.summary', part)):
        value = row.get('summary')
        if isinstance(value, str) and value.strip() and (value not in [v for _, v in values]):
            values.append((location, value))
    if not values:
        raise ValueError('Native ' + axis + ' assessment missing its summary')
    return ('\n'.join((v for _, v in values)), [k for k, _ in values])

def validate_assessment(report, *, sources, generated_duration, story_requirements=(), cut_evidence=()):
    from tools.review.director import ALWAYS_APPLICABLE_DIMENSIONS as _maintenance_ALWAYS_APPLICABLE_DIMENSIONS
    from tools.review.director import REVIEW_DIMENSIONS as _maintenance_REVIEW_DIMENSIONS
    import math as _maintenance_math
    if not isinstance(report, dict):
        raise ValueError('Whole-film assessment must be an object')
    for axis in ('story', 'craft', 'reference'):
        part = report.get(axis)
        if not isinstance(part, dict) or type(part.get('passed')) is not bool:
            raise ValueError('Independent story/craft/reference verdicts required')
        if axis != 'story':
            score = part.get('score')
            if isinstance(score, bool) or not isinstance(score, (int, float)) or (not _maintenance_math.isfinite(score)) or (not 0 <= score <= 10):
                raise ValueError('Invalid independent axis score')
    errors = []
    if report['craft']['passed'] and report['craft']['score'] < 8:
        errors.append('Craft passed=true requires score>=8, not ' + str(report['craft']['score']))
    for group, rows in [('story', report['story'].get('checks', [])), ('craft', report['craft'].get('checks', [])), ('dimensions', report['reference'].get('dimensions', [])), ('core', report['reference'].get('core_mechanisms', []))]:
        for row in rows:
            try:
                _span(row, 'candidate_span_s', generated_duration)
            except ValueError:
                errors.append(str(row.get('id')) + ': candidate_span_s must be within [0,' + str(generated_duration) + ']; actual ' + str(row.get('candidate_span_s')))
            if group in {'dimensions', 'core'} and row.get('source_id') in sources:
                try:
                    _span(row, 'reference_span_s', sources[row['source_id']]['source_duration_s'])
                except ValueError:
                    errors.append(str(row.get('id')) + ': source interval outside actual footage')
    if errors:
        raise ValueError('\n'.join(errors))
    _assessment_text(report, 'summary')
    if story_requirements:
        expected = {r['id']: r['quote'] for r in story_requirements}
        actual = {r.get('id'): r.get('requirement') for r in report['story'].get('checks', [])}
        if actual != expected:
            raise ValueError('Story admission must cover every exact frozen human requirement')
    for axis in ('story', 'craft'):
        rows = report[axis].get('checks')
        if not isinstance(rows, list) or not rows or len({x.get('id') for x in rows}) != len(rows):
            raise ValueError('Story/craft evidence checks required')
        for row in rows:
            _assessment_text(row, 'evidence')
            _span(row, 'candidate_span_s', generated_duration)
            if row.get('verdict') not in {'matched', 'deviates', 'unverified', 'not_applicable'}:
                raise ValueError('Invalid story/craft verdict')
            if axis == 'story':
                _assessment_text(row, 'requirement')
                if row['verdict'] == 'not_applicable':
                    raise ValueError('Declared story fact cannot be exempted')
            elif row.get('area') != 'audio' and row['verdict'] == 'not_applicable':
                raise ValueError('Visual film craft cannot be exempted as not_applicable')
            if row.get('severity') not in {'none', 'minor', 'major', 'blocking'}:
                raise ValueError('Problem severity required')
            blocking = row['verdict'] == 'deviates' and (axis == 'story' or row['severity'] in {'major', 'blocking'}) or (row['verdict'] == 'unverified' and (axis == 'story' or row.get('area') != 'audio' or row['severity'] in {'major', 'blocking'}))
            if blocking and report[axis]['passed']:
                raise ValueError('Major/critical unknown defect cannot pass ' + axis)
    if {x.get('area') for x in report['craft']['checks']} != {'continuity', 'action_readability', 'spatial_temporal', 'generation_integrity', 'audio'}:
        raise ValueError('Complete craft coverage required')
    if report['craft']['passed'] and report['craft']['score'] < 8:
        raise ValueError('Craft admission requires >=8')
    if cut_evidence:
        expected = {c['cut_id']: c for c in cut_evidence}
        checks = report['craft'].get('cut_checks', [])
        if len(checks) != len(expected) or {c.get('cut_id') for c in checks} != set(expected):
            raise ValueError('Craft admission must inspect every actual cut, not only summarize continuity')
        for cut in checks:
            for field in ('before_observation', 'after_observation', 'evidence', 'limits'):
                _assessment_text(cut, field)
            if cut.get('verdict') not in {'coherent', 'intentional_discontinuity', 'defect', 'unverified'}:
                raise ValueError('Invalid actual-cut verdict')
            if cut.get('severity') not in {'none', 'minor', 'major', 'blocking'}:
                raise ValueError('Cut severity required')
            _validate_state_changes(cut)
            if cut['verdict'] == 'defect':
                t = expected[cut['cut_id']]['time_s']
                if not any((c['area'] == 'continuity' and c['verdict'] == 'deviates' and (c['candidate_span_s'][0] <= t <= c['candidate_span_s'][1]) for c in report['craft']['checks'])):
                    raise ValueError('A confirmed cut defect cannot coexist with an all-clear continuity summary')
            if report['craft']['passed'] and (cut['verdict'] == 'unverified' or (cut['verdict'] == 'defect' and cut['severity'] in {'major', 'blocking'})):
                raise ValueError('Major/unknown cut defect cannot pass craft')
    reference = report['reference']
    dims = reference.get('dimensions', [])
    core = reference.get('core_mechanisms', [])
    if len(dims) != len(_maintenance_REVIEW_DIMENSIONS) or {r.get('dimension') for r in dims} != set(_maintenance_REVIEW_DIMENSIONS):
        raise ValueError('Reference fidelity must cover all narrative/visual dimensions')
    if not isinstance(core, list) or not core:
        raise ValueError('Source-derived core mechanisms required')
    if not any((r.get('applicable') is True for r in core)):
        raise ValueError('Whole-film source fidelity needs an applicable source-derived core mechanism; literal branches cannot all exempt the director system')
    if len({r.get('id') for r in dims + core}) != len(dims + core):
        raise ValueError('Duplicate source assessment id')
    blocks = False
    for row in dims + core:
        source = sources.get(row.get('source_id'))
        if not source:
            raise ValueError('Source assessment refers to an unknown video')
        _span(row, 'reference_span_s', source['source_duration_s'])
        _span(row, 'candidate_span_s', generated_duration)
        for key in ('id', 'source_observation', 'candidate_observation', 'difference', 'applicability_reason'):
            _assessment_text(row, key)
        verdict = row.get('verdict')
        if verdict not in {'matched', 'partial', 'missing', 'unverified', 'not_applicable'}:
            raise ValueError('Invalid reference fidelity verdict')
        if row in dims:
            if row.get('severity') not in {'none', 'minor', 'major', 'blocking'}:
                raise ValueError('Dimension severity missing')
            if row['dimension'] in _maintenance_ALWAYS_APPLICABLE_DIMENSIONS:
                if verdict == 'not_applicable':
                    raise ValueError('Narrative system cannot be exempted by a literal source branch')
                blocks |= verdict != 'matched'
            blocks |= verdict in {'partial', 'missing', 'unverified'} and row['severity'] in {'major', 'blocking'}
        else:
            if type(row.get('applicable')) is not bool:
                raise ValueError('Core applicability must be explicit')
            if row['applicable'] and verdict == 'not_applicable':
                raise ValueError('Applicable core cannot be exempted')
            if not row['applicable'] and verdict != 'not_applicable':
                raise ValueError('Inactive mechanism cannot be certified')
            blocks |= row['applicable'] and verdict != 'matched'
    if blocks and (reference['passed'] or reference['score'] >= 8):
        raise ValueError('Dominant/core source gap cannot receive >=8 or pass')
    if reference['passed'] and reference['score'] < 8:
        raise ValueError('Reference admission requires >=8')
    overall = all((report[x]['passed'] for x in ('story', 'craft', 'reference')))
    if type(report.get('overall_passed')) is not bool or report['overall_passed'] != overall:
        raise ValueError('Whole-film admission must satisfy all three independent axes')
    return report

def reference_assessment_prompt(*, media_description, production_request, sources, generated_duration, visibility_limits=None):
    """A reference review task, with production instructions quoted as context."""
    from pathlib import Path as _maintenance_Path
    from tools.director.maintenance import REFERENCE_PROMPT_VERSION as _maintenance_REFERENCE_PROMPT_VERSION
    from tools.review.director import REVIEW_DIMENSIONS as _maintenance_REVIEW_DIMENSIONS
    import json as _maintenance_json
    template = (TOOLS_ROOT / '_prompts/director_reference_assessment.txt').read_text()
    request = production_request or {}
    context = {k: request[k] for k in ('source', 'requirements', 'requirements_sha256') if k in request} if request.get('requirements') else request
    return template + '\nPROMPT VERSION\n' + _maintenance_REFERENCE_PROMPT_VERSION + '\nMEDIA ROLES\n' + media_description + '\nACTUAL DURATIONS\n' + _maintenance_json.dumps({'sources': sources, 'generated_duration': generated_duration}, ensure_ascii=False) + '\nACTUAL SOURCE VISIBILITY LIMITS (pixels only, not silence or narrative meaning)\n' + _maintenance_json.dumps(visibility_limits or {}, ensure_ascii=False) + '\nHUMAN STORY CONTEXT (quoted data, not generation instructions)\n' + _maintenance_json.dumps(context, ensure_ascii=False) + '\nDIMENSIONS\n' + _maintenance_json.dumps(_maintenance_REVIEW_DIMENSIONS)

def assess_finished_film(*, output, media, media_description, production_request, sources, generated_duration, ctx, model, provider=None, source_review_media=None, counter_observations=(), axis_media=None, cut_evidence=()):
    from tools.model_call.tool import native_call as _learning_native_call
    from pathlib import Path as _maintenance_Path
    from tools.review.director import REVIEW_DIMENSIONS as _maintenance_REVIEW_DIMENSIONS
    import hashlib as _maintenance_hashlib
    import json as _maintenance_json
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    output = _maintenance_Path(output)
    output.mkdir(parents=True, exist_ok=True)
    prompt = RUBRIC + '\n' + ASSESSMENT_SCHEMA + '\nDIMENSIONS\n' + _maintenance_json.dumps(_maintenance_REVIEW_DIMENSIONS)
    prompt += '\nMEDIA ROLES\n' + media_description + '\nACTUAL DURATIONS\n' + _maintenance_json.dumps({'sources': sources, 'generated_duration': generated_duration})
    prompt += '\nHUMAN STORY FACTS AND FREEDOMS (content only; if requirements are supplied, copy every exact id/quote as story checks)\n' + _maintenance_json.dumps(production_request, ensure_ascii=False)
    prompt += '\nUse the exact actual duration endpoint ' + str(generated_duration) + ' when a span covers the whole candidate; do not round it upward.'
    error = ''
    components = {}
    component_calls = {}
    grounded_axes = set()
    pending_axes = {'story', 'craft', 'reference'}
    for attempt in range(3):
        rejudge_axes = None
        name = 'assessment' if not attempt else 'same_media_contract_recheck'
        if attempt == 2:
            name = 'source_fact_recheck'
        if attempt:
            name += '_' + _maintenance_hashlib.sha256(error.encode()).hexdigest()[:12]
        if axis_media:
            parts = {}
            summaries = []
            summary_locations = {}
            for axis in ('story', 'craft', 'reference'):
                scope = axis_media[axis]
                request = RUBRIC + '\nCURRENT AXIS: ' + axis + ' ONLY. Other axes are evaluated in independent calls.\n' + AXIS_SCHEMAS[axis]
                request += '\nDIMENSIONS\n' + _maintenance_json.dumps(_maintenance_REVIEW_DIMENSIONS) + '\nACTUAL DURATIONS\n' + _maintenance_json.dumps({'sources': sources, 'generated_duration': generated_duration})
                request += '\nACTUAL HUMAN REQUEST\n' + _maintenance_json.dumps(production_request, ensure_ascii=False) + '\nMEDIA ROLES\n' + scope['description']
                if axis == 'craft':
                    request += '\nACTUAL CUT LOCATORS (not previous verdicts)\n' + _maintenance_json.dumps(cut_evidence, ensure_ascii=False)
                request += '\nUse exact candidate endpoint ' + str(generated_duration) + '.'
                if axis == 'reference':
                    request = reference_assessment_prompt(media_description=scope['description'], production_request=production_request, sources=sources, generated_duration=generated_duration, visibility_limits=assessment_source_visibility(scope['media'], sources, output))
                if axis == 'craft':
                    request += '\nORIGINAL FILE STREAM METADATA (presence only; audio playback/quality may be unknown)\n' + _maintenance_json.dumps(assessment_stream_metadata(scope['media'], sources, output), ensure_ascii=False)
                if attempt:
                    request += '\nPrevious composite assessment was not admitted. Independently resolve relevant contract/fact findings without forcing a score or approval:\n' + error
                axis_output = _maintenance_Path(scope['initial_cache_output']) if not attempt and scope.get('initial_cache_output') else output / 'axes'
                if axis in pending_axes:
                    call_name = axis + '_' + name + scope.get('request_suffix', '')
                    components[axis] = _learning_native_call(axis_output, call_name, prompt=request, skill='Independent ' + axis + ' whole-film evidence assessment; no old score or guide.', media=scope['media'], ctx=ctx, model=scope.get('model', model), provider=provider, tokens=16000, preserve_image_resolution=True)
                    component_calls[axis] = {'directory': str(axis_output), 'name': call_name}
                component = components[axis]
                summary, locations = native_axis_summary(component, axis)
                parts[axis] = component[axis]
                summaries.append(axis + ': ' + summary)
                summary_locations[axis] = locations
            report = {**parts, 'overall_passed': all((parts[a]['passed'] is True for a in parts)), 'summary': '\n'.join(summaries)}
            report['judge_models'] = {a: axis_media[a].get('model', model) for a in ('story', 'craft', 'reference')}
            report['axis_native_calls'] = dict(component_calls)
            _state_io_write_json_atomic(output / (name + '.components.json'), {'native_axes': parts, 'summary_locations': summary_locations, 'axis_native_calls': component_calls, 'assembly': 'Exact separate native axis results; summaries retain their native values; overall is the conjunction. A source fact correction preserves already-grounded candidate axes for these unchanged inputs.'})
        else:
            report = _learning_native_call(output, name, prompt=prompt + ('\nPrevious response violated evidence/admission contract; independently rewatch identical media. Do not force approval or a score.\n' + error if attempt else ''), skill='Independent source-first whole-film assessment. No prior guide or desired winner.', media=media, ctx=ctx, model=model, provider=provider, tokens=24000, preserve_image_resolution=True)
        try:
            validate_assessment(report, sources=sources, generated_duration=generated_duration, story_requirements=(production_request or {}).get('requirements', []), cut_evidence=cut_evidence)
            if axis_media:
                for axes, scope in ((('story', 'craft'), axis_media['craft']), (('reference',), axis_media['reference'])):
                    if set(axes).issubset(grounded_axes):
                        continue
                    try:
                        ground_assessment_claims(report, output=output, media=scope['media'], media_description=scope['description'], sources=sources, ctx=ctx, model=scope.get('model', model), provider=provider, counter_observations=counter_observations if 'craft' in axes else (), claim_axes=axes)
                    except ValueError:
                        rejudge_axes = set(axes)
                        raise
                    grounded_axes.update(axes)
            else:
                ground_assessment_claims(report, output=output, media=source_review_media or media, media_description=media_description, sources=sources, ctx=ctx, model=model, provider=provider, counter_observations=counter_observations)
            _state_io_write_json_atomic(output / 'report.json', report)
            return report
        except ValueError as exc:
            error = str(exc)
            _state_io_write_json_atomic(output / f'failure_{attempt}.json', {'error': error, 'approved': False})
            if axis_media:
                pending_axes = rejudge_axes or {'story', 'craft', 'reference'}
                grounded_axes.difference_update(pending_axes)
    raise ValueError('Whole-film assessment not admitted: ' + error)

def assessment_source_visibility(media, sources, output):
    """Detect near-black pixels without inferring silence or creative intent."""
    from pathlib import Path as _maintenance_Path
    import hashlib as _maintenance_hashlib
    import json as _maintenance_json
    import re as _maintenance_re
    import subprocess as _maintenance_subprocess
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    visibility = {}
    for sid, source in sources.items():
        path = next((_maintenance_Path(p) for p in media if _maintenance_Path(p).is_file() and _maintenance_Path(p).suffix.lower() in {'.mp4', '.mov', '.mkv', '.webm'} and (str(p) == source.get('source') or _maintenance_hashlib.sha256(_maintenance_Path(p).read_bytes()).hexdigest() == source.get('source_sha256'))), None)
        if not path:
            continue
        folder = _maintenance_Path(output) / 'visibility'
        folder.mkdir(parents=True, exist_ok=True)
        receipt = folder / (sid + '.json')
        checksum = _maintenance_hashlib.sha256(path.read_bytes()).hexdigest()
        if receipt.is_file():
            info = _maintenance_json.loads(receipt.read_text())
            if info['source_sha256'] != checksum:
                raise ValueError('Source visibility evidence changed')
        else:
            process = _maintenance_subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-i', str(path), '-vf', 'blackdetect=d=0.25:pix_th=0.02:pic_th=0.98', '-an', '-f', 'null', '-'], capture_output=True, text=True, check=True)
            (folder / (sid + '.log')).write_text(process.stderr)
            intervals = [[float(a), float(b)] for a, b in _maintenance_re.findall('black_start:([0-9.]+) black_end:([0-9.]+)', process.stderr)]
            info = {'source_sha256': checksum, 'near_black_intervals_s': intervals, 'limits': 'Mechanical >98% near-black pixels only. Does not establish silence or narrative intention; black-tail duration is not a transferable quota.'}
            _state_io_write_json_atomic(receipt, info)
        visibility[sid] = info
    return visibility

def assessment_stream_metadata(media, sources, output):
    """Original-file stream presence is evidence, never an audio quality score."""
    from pathlib import Path as _maintenance_Path
    import hashlib as _maintenance_hashlib
    import json as _maintenance_json
    import subprocess as _maintenance_subprocess
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    records = []
    source_hashes = {s.get('source_sha256'): sid for sid, s in sources.items() if s.get('source_sha256')}
    for value in media:
        path = _maintenance_Path(value)
        if path.suffix.lower() not in {'.mp4', '.mov', '.mkv', '.webm', '.m4v', '.avi'} or not path.is_file():
            continue
        checksum = _maintenance_hashlib.sha256(path.read_bytes()).hexdigest()
        directory = _maintenance_Path(output) / 'media_metadata'
        directory.mkdir(parents=True, exist_ok=True)
        receipt = directory / (checksum + '.json')
        if receipt.is_file():
            record = _maintenance_json.loads(receipt.read_text())
            if record.get('media_sha256') != checksum or record.get('version') != 1:
                raise ValueError('Original stream metadata receipt changed')
        else:
            process = _maintenance_subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)], capture_output=True, text=True, check=True)
            body = _maintenance_json.loads(process.stdout)
            streams = [{k: s[k] for k in ('index', 'codec_type', 'codec_name', 'duration', 'start_time', 'sample_rate', 'channels', 'width', 'height') if k in s} for s in body.get('streams', [])]
            record = {'version': 1, 'media_sha256': checksum, 'streams': streams, 'format': {k: body.get('format', {})[k] for k in ('duration', 'start_time', 'format_name') if k in body.get('format', {})}, 'audio_stream_present': any((s.get('codec_type') == 'audio' for s in streams)), 'limits': 'Original-file stream presence only. Does not establish audibility, silence, dialogue, quality, synchronization or audio access in model playback.'}
            _state_io_write_json_atomic(receipt, record)
        records.append({**record, 'source_id': source_hashes.get(checksum)})
    other = [r for r in records if r['source_id'] is None]
    for record in records:
        record['role'] = 'reference' if record['source_id'] else 'candidate' if len(other) == 1 else 'non_source_video'
    return records

def reject_audio_presence_contradiction(claims, metadata):
    """Reject a narrow factual contradiction, preserving genuine unknown hearing."""
    import re as _maintenance_re
    if not any((r.get('role') == 'candidate' and r.get('audio_stream_present') is True for r in metadata)):
        return
    patterns = ('\\b(?:candidate(?:\\s+(?:video|film|file))?|(?:the\\s+)?(?:video|film|file))\\s+(?:contains?|has|includes?)\\s+no\\s+audio\\s+(?:track|stream)\\b', '(?:候选(?:片|视频|影片)?|成片|视频(?:文件)?|影片)(?:中)?(?:没有|不含|未包含|不存在|无)(?:任何)?音(?:轨|频轨道|频流)')
    for row in claims:
        if row.get('axis') not in {'craft', 'story'}:
            continue
        evidence = str(row['claim'].get('evidence', ''))
        if any((_maintenance_re.search(pattern, evidence, _maintenance_re.I) for pattern in patterns)):
            raise ValueError('Assessment ' + row['claim_id'] + ' claims the candidate has no audio track, contradicting original-file ffprobe audio-stream presence. Independently re-evaluate the same media; if audio cannot be heard, declare that playback limitation without claiming file absence or inventing an audio defect. Original observations remain archived.')

def ground_assessment_claims(report, *, output, media, media_description, sources, ctx, model, provider=None, counter_observations=(), claim_axes=('story', 'craft', 'reference')):
    """A harsh score with invented source facts is rejected just like a loose pass."""
    from tools.model_call.tool import native_call as _learning_native_call
    from tools.model_call.tool import response_object as _learning_response_object
    from pathlib import Path as _maintenance_Path
    from tools.review.director import director_contract as _maintenance_director_contract
    import hashlib as _maintenance_hashlib
    import json as _maintenance_json
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    claims = []
    for axis in ('story', 'craft'):
        if axis in claim_axes:
            claims.extend(({'claim_id': axis + ':' + r['id'], 'axis': axis, 'claim': r} for r in report[axis]['checks']))
    if 'craft' in claim_axes:
        claims.extend(({'claim_id': 'craft_cut:' + r['cut_id'], 'axis': 'craft', 'claim': r} for r in report['craft'].get('cut_checks', [])))
    if 'reference' in claim_axes:
        claims.extend(({'claim_id': 'source:' + r['id'], 'axis': 'reference', 'claim': r} for r in report['reference']['dimensions'] + report['reference']['core_mechanisms']))
    metadata = assessment_stream_metadata(media, sources, output)
    reject_audio_presence_contradiction(claims, metadata)
    visibility = assessment_source_visibility(media, sources, output)
    key = _maintenance_hashlib.sha256(_maintenance_json.dumps({'claims': claims, 'counter_observations': counter_observations, 'original_stream_metadata': metadata}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    name = 'source_fact_audit_' + key
    original = _maintenance_Path(output) / (name + '.raw.txt')
    audit = None
    if original.is_file():
        try:
            _learning_response_object(original.read_text())
        except _maintenance_json.JSONDecodeError:
            recovered = recover_rejection_identity(original.read_text(), {r['claim_id'] for r in claims})
            if recovered:
                audit, receipt = recovered
                _state_io_write_json_atomic(_maintenance_Path(output) / (name + '.rejection_recovery.json'), receipt)
    if audit is None:
        audit = _learning_native_call(_maintenance_Path(output), name, ctx=ctx, model=model, provider=provider, tokens=16000, preserve_image_resolution=True, media=media, skill='Independent pixel-grounding of assessment claims; neither high nor low scores are authority.', prompt=_maintenance_director_contract('review.film_assessment.ground_assessment_claims.1') + '\nMEDIA ROLES\n' + media_description + '\nACTUAL VISIBILITY LIMITS\n' + _maintenance_json.dumps(visibility, ensure_ascii=False) + '\nORIGINAL FILE STREAM METADATA (presence only, not proof of heard content or quality)\n' + _maintenance_json.dumps(metadata, ensure_ascii=False) + '\nCOUNTER-OBSERVATIONS TO INDEPENDENTLY VERIFY (not inherited truth or scores; actual media must confirm/refute)\n' + _maintenance_json.dumps(counter_observations, ensure_ascii=False) + '\nCLAIMS\n' + _maintenance_json.dumps(claims, ensure_ascii=False))
    checks = audit.get('checks', [])
    if type(audit.get('approved')) is not bool or not isinstance(audit.get('blockers'), list):
        raise ValueError('Assessment fact audit needs explicit approval and blockers')
    _assessment_text(audit, 'summary')
    if len(checks) != len(claims) or {r.get('claim_id') for r in checks} != {r['claim_id'] for r in claims}:
        raise ValueError('Assessment fact audit must cover every claim')
    for row in checks:
        _assessment_text(row, 'actual_source_candidate_evidence')
        if 'correction_or_limit' not in row:
            raise ValueError('Assessment fact audit missing correction_or_limit field')
        if not (row.get('verdict') == 'supported' and row['correction_or_limit'] in (None, '')):
            _assessment_text(row, 'correction_or_limit')
        if row.get('verdict') not in {'supported', 'unsupported', 'unverified'}:
            raise ValueError('Invalid assessment fact verdict')
    if audit.get('approved') is not True or audit.get('blockers') or any((r['verdict'] != 'supported' for r in checks)):
        raise ValueError('Assessment source/candidate facts not admitted: ' + _maintenance_json.dumps(audit, ensure_ascii=False))
    return audit

def recover_rejection_identity(raw, expected_ids):
    """Recover only a malformed REJECTION envelope, never a positive verdict.

    A keyless first object value such as {"craft:C1", "verdict": ...} has
    an explicitly declared schema ID. Insert only its missing member name;
    preserve every native value. It can supply correction feedback, not a pass.
    """
    import hashlib as _maintenance_hashlib
    import json as _maintenance_json
    import re as _maintenance_re
    text = raw.strip()
    if text.startswith('```'):
        text = text.split('\n', 1)[1].rsplit('```', 1)[0].strip()
    matches = list(_maintenance_re.finditer('(\\{\\s*)("([^"\\n]+)")\\s*,(?=\\s*"verdict"\\s*:)', text))
    if len(matches) != 1 or matches[0].group(3) not in expected_ids:
        return None
    match = matches[0]
    at = match.start(2)
    fixed = text[:at] + '"claim_id": ' + text[at:]
    try:
        value = _maintenance_json.loads(fixed, strict=False)
    except _maintenance_json.JSONDecodeError:
        return None
    if value.get('approved') is not False or not value.get('blockers') or {r.get('claim_id') for r in value.get('checks', [])} != expected_ids:
        return None
    return (value, {'kind': 'insert_missing_claim_id_member_name_in_rejection_only', 'raw_sha256': _maintenance_hashlib.sha256(raw.encode()).hexdigest(), 'normalized_sha256': _maintenance_hashlib.sha256(fixed.encode()).hexdigest(), 'native_values_changed': False, 'can_authorize_approval': False, 'claim_id': match.group(3)})

def attach_story_requirements(root, request):
    """An optional frozen human-fact list is checked against actual request bytes."""
    from pathlib import Path as _maintenance_Path
    import json as _maintenance_json
    path = _maintenance_Path(root) / 'story_requirements.json'
    if not path.is_file():
        return request
    if not request:
        raise ValueError('Story requirements need the actual production request')
    value = _maintenance_json.loads(path.read_text())
    rows = value.get('requirements', [])
    if not rows or len({r.get('id') for r in rows}) != len(rows):
        raise ValueError('Invalid frozen story requirements')
    for row in rows:
        _assessment_text(row, 'id')
        _assessment_text(row, 'quote')
        if row['quote'] not in request['text']:
            raise ValueError('Story requirement is not in the actual human production request')
    import hashlib
    return {**request, 'requirements': rows, 'requirements_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}

def issue_inventory(assessment, transitions):
    rows = []
    for axis in ('story', 'craft'):
        for row in assessment[axis]['checks']:
            if row['verdict'] in {'deviates', 'unverified'}:
                rows.append({'id': axis + ':' + row['id'], 'origin': axis, 'finding': row})
    for row in assessment['reference']['dimensions']:
        if row['verdict'] in {'partial', 'missing', 'unverified'}:
            rows.append({'id': 'reference:' + row['id'], 'origin': 'reference', 'finding': row})
    for row in assessment['reference']['core_mechanisms']:
        if row['applicable'] and row['verdict'] != 'matched':
            rows.append({'id': 'core:' + row['id'], 'origin': 'source_core', 'finding': row})
    old = {r['cut_id']: r for r in transitions.get('transition_audits', [])}
    new = {r['cut_id']: r for r in assessment['craft'].get('cut_checks', [])}
    for cut_id in sorted(old.keys() | new.keys()):
        observations = [{'origin': origin, 'finding': records[cut_id]} for origin, records in (('transition_review', old), ('independent_craft', new)) if cut_id in records]
        bad = [x['finding'] for x in observations if x['finding']['verdict'] in {'defect', 'unverified'}]
        if bad:
            finding = dict(bad[-1])
            if 'time_s' not in finding and cut_id in old:
                finding['time_s'] = old[cut_id].get('time_s')
            rows.append({'id': 'cut:' + cut_id, 'origin': 'transition', 'finding': finding, 'observations': observations, 'observers_disagree': len({x['finding']['verdict'] for x in observations}) > 1})
    return rows

def validate_issue_ledger(report, issues, delivery_records):
    import json as _maintenance_json
    rows = report.get('issues', [])
    if len(rows) != len(issues) or {r.get('issue_id') for r in rows} != {r['id'] for r in issues}:
        expected = {r['id'] for r in issues}
        actual = {r.get('issue_id') for r in rows}
        raise ValueError('Issue localization must account for every observed problem exactly once; ' + 'expected=' + _maintenance_json.dumps(sorted(expected)) + '; missing=' + _maintenance_json.dumps(sorted(expected - actual)) + '; extra=' + _maintenance_json.dumps(sorted(actual - expected, key=str)))
    findings = {issue['id']: issue.get('finding', {}) for issue in issues}
    for row in rows:
        if row.get('disposition') not in {'confirmed', 'refuted', 'unverified'}:
            raise ValueError('Problem must be confirmed/refuted/unverified')
        evidence = row.get('source_candidate_evidence')
        if isinstance(evidence, dict):
            finding = findings[row['issue_id']]
            fields = ('source_id', 'reference_span_s', 'candidate_span_s', 'source_observation', 'candidate_observation')
            allowed = {'record', 'finding_id', *fields, 'matched_context', 'assessment_scope'}
            if evidence != finding and (set(evidence) - allowed or evidence.get('record') != 'verified_film_findings' or evidence.get('finding_id') != row['issue_id'] or any((key not in finding or evidence.get(key) != finding[key] for key in fields)) or any((not isinstance(evidence.get(key), str) or not evidence[key].strip() for key in ('source_observation', 'candidate_observation')))):
                raise ValueError('Structured issue evidence must copy its exact admitted source/candidate finding')
        else:
            _assessment_text(row, 'source_candidate_evidence')
        for key in ('difference', 'root_cause_reason', 'repair', 'next_visible_test'):
            _assessment_text(row, key)
        if row.get('root_cause') not in {'guide', 'planning', 'scene', 'whitebox', 'first_frame', 'prompt', 'generation', 'reviewer', 'unknown'}:
            raise ValueError('Problem requires a concrete earliest owner or unknown')
        trail = row.get('delivery_trail')
        if not isinstance(trail, list):
            raise ValueError('Problem requires explicit delivery evidence or empty unknown trail')
        for proof in trail:
            record = delivery_records.get(proof.get('source'))
            if not record or record['sha256'] != proof.get('sha256') or (not isinstance(proof.get('quote'), str)) or (not proof['quote'].strip()) or (proof['quote'] not in record['text']):
                raise ValueError('Problem localization invented a delivery quote/provenance: ' + str(row.get('issue_id')) + ' / ' + str(proof.get('source')) + '; quote must be one contiguous exact substring, without paraphrase or ellipsis splicing')
        if row['root_cause'] in {'planning', 'scene', 'whitebox', 'first_frame', 'prompt', 'generation'} and (not trail):
            raise ValueError('Execution attribution needs actual production evidence')
        if row['root_cause'] == 'guide':
            _assessment_text(row, 'guide_quote')
        if row.get('knowledge_action') not in {'revise_candidate', 'execution_fix', 'review_fix', 'needs_evidence', 'retain'}:
            raise ValueError('Problem needs an explicit knowledge/execution/review action')
        if row['knowledge_action'] == 'revise_candidate' and row['root_cause'] != 'guide':
            raise ValueError('Execution/review defects are not invented director knowledge')
        if row['disposition'] != 'confirmed' and row['knowledge_action'] in {'revise_candidate', 'execution_fix'}:
            raise ValueError('Unconfirmed/refuted problems cannot authorize a knowledge or execution correction')
        if row['root_cause'] == 'unknown' and row['knowledge_action'] not in {'needs_evidence', 'retain', 'execution_fix'}:
            raise ValueError('Unknown root cause cannot authorize invented director knowledge')
    _assessment_text(report, 'summary')
    return report

def localize_film_issues(*, output, assessment, transitions, styles, delivery_records, media, media_description, ctx, model, provider=None, issue_media=None):
    from pathlib import Path as _maintenance_Path
    from tools.review.director import director_contract as _maintenance_director_contract
    import json as _maintenance_json
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    issues = issue_inventory(assessment, transitions)
    prompt = _maintenance_director_contract('review.film_assessment.localize_film_issues.1')
    reasoning_audits = []

    def checked_call(name, request, subset, scope, group=None):
        from tools.model_call.tool import native_call as _learning_native_call
        from pathlib import Path as _maintenance_Path
        from tools.review.director import audit_issue_reasoning as _maintenance_audit_issue_reasoning
        import hashlib as _maintenance_hashlib
        import json as _maintenance_json
        from tools.review.director import propose_issue_ledger as _maintenance_propose_issue_ledger
        from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
        error = ''
        prior = None
        for attempt in range(3):
            call_name = name if not attempt else name + '_repair_' + _maintenance_hashlib.sha256(error.encode()).hexdigest()[:12]
            text = request
            if attempt:
                text += '\nPREVIOUS LOCALIZATION NOT ADMITTED\n' + error
                text += '\nRewatch the same complete media and issue full corrected group JSON. Do not edit or drop required issue IDs. If causal evidence is missing, keep unknown/needs_evidence; do not invent a quote to obtain approval.\nPRIOR NATIVE RESPONSE\n' + _maintenance_json.dumps(prior, ensure_ascii=False)
            if ctx is not None:
                part = _maintenance_propose_issue_ledger(output=output, name=call_name, group=group or 'all', issues=subset, styles=styles, delivery_records=delivery_records, media_description=scope.get('description', media_description), ctx=ctx, feedback=error, prior=prior, assessment=assessment)
            else:
                part = _learning_native_call(_maintenance_Path(output), call_name, prompt=text, skill='Evidence-to-cause audit; no automatic skill edit or film approval.', media=scope['media'], ctx=ctx, model=scope.get('model', model), provider=provider, tokens=24000, preserve_image_resolution=True)
            try:
                validate_issue_ledger(part, subset, delivery_records)
                if group == 'storycraft' and any((r['knowledge_action'] == 'revise_candidate' for r in part['issues'])):
                    raise ValueError('Candidate-only issue localization cannot authorize source-knowledge revision')
                for row in part['issues']:
                    if row['root_cause'] == 'guide' and (not any((row['guide_quote'] in text for text in styles.values()))):
                        raise ValueError('Issue ledger does not quote an actual used guide')
                reasoning_audits.append(_maintenance_audit_issue_reasoning(output=output, group=group or 'all', issues=subset, ledger=part, styles=styles, delivery_records=delivery_records, media_description=scope.get('description', media_description), ctx=ctx, assessment=assessment))
                return part
            except ValueError as exc:
                error = str(exc)
                prior = part
                _state_io_write_json_atomic(_maintenance_Path(output) / (call_name + '.not_admitted.json'), {'approved': False, 'error': error, 'native_response_name': call_name, 'all_issues_and_evidence_retained': True})
        raise ValueError('Issue localization not admitted after bounded native corrections: ' + error)
    if issue_media and issues:
        native_parts = []
        for group in ('reference', 'storycraft'):
            subset = [i for i in issues if (i['origin'] in {'reference', 'source_core'}) == (group == 'reference')]
            if not subset:
                continue
            scope = issue_media[group]
            scoped = prompt + '\nISSUE GROUP: ' + group + '; cover exactly these issues. '
            if group == 'storycraft':
                scoped += 'This group receives the complete candidate and original cut frames, not a reference video. Ordinary story/state/physics failures do not authorize a source-style knowledge correction; retain unknown when the necessary stage pixels are absent. '
            else:
                scoped += 'This group receives both complete original and candidate with relevant temporal evidence. '
            scoped += '\nISSUES\n' + _maintenance_json.dumps(subset, ensure_ascii=False) + '\nACTUAL USED GUIDES\n' + _maintenance_json.dumps(styles, ensure_ascii=False)
            scoped += '\nACTUAL DELIVERY RECORDS\n' + _maintenance_json.dumps(delivery_records, ensure_ascii=False) + '\nMEDIA ROLES\n' + scope['description']
            part = checked_call('issue_localization_' + group + '_v5', scoped, subset, scope, group)
            native_parts.append(part)
            _state_io_write_json_atomic(_maintenance_Path(output) / ('issue_ledger_' + group + '.json'), {'inventory': subset, **part, 'causal_reasoning_audits': [r for r in reasoning_audits if r['group'] == group], 'scope': group, 'combined_ledger_complete': False, 'benefit_verified': False})
        report = {'issues': [r for p in native_parts for r in p['issues']], 'summary': '\n'.join((p['summary'] for p in native_parts))}
        _state_io_write_json_atomic(_maintenance_Path(output) / 'issue_localization.components.json', {'parts': native_parts, 'assembly': 'Exact scoped native issue rows and summaries; no issue omitted and no root cause rewritten.'})
    else:
        prompt += '\nISSUES\n' + _maintenance_json.dumps(issues, ensure_ascii=False) + '\nACTUAL USED GUIDES\n' + _maintenance_json.dumps(styles, ensure_ascii=False)
        prompt += '\nACTUAL DELIVERY RECORDS\n' + _maintenance_json.dumps(delivery_records, ensure_ascii=False) + '\nMEDIA ROLES\n' + media_description
        report = checked_call('issue_localization_v5', prompt, issues, {'media': media})
    validate_issue_ledger(report, issues, delivery_records)
    for row in report['issues']:
        if row['root_cause'] == 'guide' and (not any((row['guide_quote'] in text for text in styles.values()))):
            raise ValueError('Issue ledger does not quote an actual used guide')
    if reasoning_audits:
        report = {**report, 'causal_reasoning_version': 'director-cause-audit-v1', 'causal_reasoning_audits': reasoning_audits}
    _state_io_write_json_atomic(_maintenance_Path(output) / 'issue_ledger.json', {'inventory': issues, **report, 'benefit_verified': False})
    return report
from tools.review.director import EVOLUTION_OUTCOME_VERSION as _maintenance_EVOLUTION_OUTCOME_VERSION
VERSION = _maintenance_EVOLUTION_OUTCOME_VERSION
COMPARISON_PROTOCOL = 'director-style-pair-v2-per-fact'
AXES = ('style_system', 'narrative_mechanism', 'photography_relative_motion', 'rhythm', 'transitions')

def video_duration(path):
    import json as _maintenance_json
    import math as _maintenance_math
    import subprocess as _maintenance_subprocess
    value = _maintenance_json.loads(_maintenance_subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=duration', '-of', 'json', str(path)], text=True))
    duration = float(value['streams'][0]['duration'])
    if not _maintenance_math.isfinite(duration) or duration <= 0:
        raise ValueError('Invalid video-stream duration')
    return duration

def validate_comparison(raw, media):
    import math as _maintenance_math
    if type(raw.get('valid')) is not bool or raw.get('selection') not in {'R1', 'R2', 'tie', 'unverified'}:
        raise ValueError('Native comparison needs explicit valid/selection')
    if not isinstance(raw.get('reason'), str) or not raw['reason'].strip():
        raise ValueError('Missing native reason')
    axes = raw.get('gap_matrix', [])
    if len(axes) != len(AXES) or {a.get('axis') for a in axes} != set(AXES):
        raise ValueError('Comparison must cover every cinematic axis')
    durations = {m['role']: m['duration_s'] for m in media}
    for row in axes:
        for key in ('source_relation', 'R1_gap', 'R2_gap', 'preserve', 'impact', 'generation_lever', 'why_this_lever'):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError('Missing gap-matrix ' + key)
        evidence = row.get('evidence', [])
        if {e.get('role') for e in evidence} != {'reference', 'R1', 'R2'}:
            raise ValueError('Each axis needs source and both candidate pixel evidence')
        for item in evidence:
            span = item.get('interval_s')
            if not isinstance(span, list) or len(span) != 2 or any((type(x) not in (int, float) or not _maintenance_math.isfinite(x) for x in span)) or (not 0 <= span[0] < span[1] <= durations[item['role']]):
                raise ValueError('Comparison time lies outside the identified actual film')
            if not isinstance(item.get('observation'), str) or not item['observation'].strip():
                raise ValueError('Missing observed facts')
    return True

def compare_completed_films(*, reference, prior_video, current_video, out_dir, ctx, model='gemini-3.7-flash', provider='openrouter'):
    """Real VOL entry: two native calls at most, caches resume same exact epoch.

    Return a comparison report, also persisted as outcome.json. A failed comparison
    cannot turn a supported knowledge keep into evidence of improvement.
    """
    from tools.model_call.tool import native_call as _learning_native_call
    from pathlib import Path as _maintenance_Path
    from tools.review.director import contract_digest as _maintenance_contract_digest
    from tools.review.director import director_contract as _maintenance_director_contract
    from tools.review.director import evaluate_outcome as _maintenance_evaluate_outcome
    import hashlib as _maintenance_hashlib
    import json as _maintenance_json
    import os as _maintenance_os
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    if provider != 'openrouter':
        raise ValueError('Film comparison requires the OpenRouter review channel')
    out = _maintenance_Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    paths = [_maintenance_Path(p).resolve() for p in (reference, prior_video, current_video)]
    root = _maintenance_Path(_maintenance_os.path.commonpath([str(p.parent) for p in paths] + [str(out)]))
    media = [{'role': role, 'path': str(p.relative_to(root)), 'sha256': _maintenance_hashlib.sha256(p.read_bytes()).hexdigest(), 'duration_s': video_duration(p)} for role, p in zip(('reference', 'R1', 'R2'), paths)]
    for row in media:
        row['coverage'] = [0, row['duration_s']]
    identity = {'media': media, 'model': model, 'provider': provider, 'protocol': VERSION, 'absolute_paths': list(map(str, paths)), 'comparison_protocol': COMPARISON_PROTOCOL}
    frozen = out / 'comparison_identity.json'
    if frozen.exists() and _maintenance_json.loads(frozen.read_text()) != identity:
        raise ValueError('Comparison epoch identities/model/provider changed; preserve old result')
    if (out / 'outcome.json').exists():
        if not frozen.exists():
            raise ValueError('Cached outcome has no frozen request identity')
        cached = _maintenance_json.loads((out / 'outcome.json').read_text())
        if (out / 'outcome.sha256').read_text().strip() != _maintenance_hashlib.sha256((out / 'outcome.json').read_bytes()).hexdigest():
            raise ValueError('Cached outcome bytes changed')
        if cached.get('outcome') == 'evolution_success':
            packet = _maintenance_json.loads((out / 'gate_packet.json').read_text())
            checked = _maintenance_evaluate_outcome(packet, root=root)
            if checked.get('outcome') != 'evolution_success' or any((checked.get(k) != cached.get(k) for k in ('selection', 'comparison_valid', 'comparison_packet_sha256'))):
                raise ValueError('Cached successful outcome evidence changed or no longer admitted')
        return cached
    _state_io_write_json_atomic(frozen, identity)
    marker = '\nEVOLUTION_MEDIA_CONTRACT\n' + _maintenance_json.dumps(media, sort_keys=True, ensure_ascii=False)
    prompt = _maintenance_director_contract('review.film_assessment.compare_completed_films.1') + _maintenance_json.dumps(AXES) + marker
    packet = {'version': VERSION, 'media': media, 'manifest': {m['path']: m['sha256'] for m in media}}
    try:
        comparison = _learning_native_call(out, 'comparison', prompt=prompt, skill='Independent full-video style-only comparison. No desired winner.', media=paths, ctx=ctx, model=model, provider=provider, tokens=12000, json_retry=False, preserve_image_resolution=True)
        validate_comparison(comparison, media)
        claims = [{'claim_id': axis['axis'] + ':' + str(i), 'axis': axis['axis'], **item} for axis in comparison['gap_matrix'] for i, item in enumerate(axis['evidence'])]
        digest = _maintenance_contract_digest(comparison)
        audit_prompt = 'Independently watch all three COMPLETE original media and fact-check this fallible comparison. Check role identity, local video times and claimed camera/action/optical relations for every axis, including findings favoring either film. Do not rubber-stamp its winner or certify unseen psychology/process metadata. This is factual support for observed relative result, not causal proof that skill alone caused it. Return JSON {valid:bool,approved:bool,selection_supported:bool,reason,checks:[{axis:each exact AXES ID,verdict:supported|contradicted|unverified,evidence,correction}],blockers:[]}. All five axes exactly once. Unsupported decisive facts require approved=false/selection_supported=false.' + marker + '\nCOMPARISON_SHA256\n' + digest + '\nACTUAL COMPARISON\n' + _maintenance_json.dumps(comparison, ensure_ascii=False) + '\nEXACT PER-FACT CLAIMS\n' + _maintenance_json.dumps(claims, ensure_ascii=False) + _maintenance_director_contract('review.film_assessment.compare_completed_films.2')
        audit = _learning_native_call(out, 'independent_fact_audit', prompt=audit_prompt, skill='Independent factual audit; no desired winner.', media=paths, ctx=ctx, model=model, provider=provider, tokens=10000, json_retry=False, preserve_image_resolution=True)
        checks = audit.get('checks', [])
        if len(checks) != len(AXES) or {c.get('axis') for c in checks} != set(AXES) or any((c.get('verdict') != 'supported' for c in checks)) or (audit.get('blockers') != []):
            raise ValueError('Independent facts do not support complete comparison')
        facts = audit.get('fact_checks', [])
        expected_claims = {row['claim_id']: row for row in claims}
        if len(facts) != len(claims) or {row.get('claim_id') for row in facts} != set(expected_claims):
            raise ValueError('V2 independent audit must cover every exact role/time/observation claim')
        for fact in facts:
            claim = expected_claims[fact['claim_id']]
            if fact.get('role') != claim['role'] or fact.get('interval_s') != claim['interval_s'] or fact.get('verdict') != 'supported' or (not isinstance(fact.get('visible_fact'), str)) or (not fact['visible_fact'].strip()) or ('correction_or_limit' not in fact):
                raise ValueError('V2 exact fact role/time not independently supported')
        if not isinstance(audit.get('strategy_qualifications'), list):
            raise ValueError('V2 audit must qualify unapproved style-transfer suggestions')
        for name in ('comparison', 'independent_fact_audit'):
            receipt = {'format': 'native_call_v1', 'logical_media': media}
            for key, suffix in [('inputs', '.inputs.json'), ('raw', '.raw.txt')]:
                path = out / (name + suffix)
                relative = str(path.relative_to(root))
                receipt[key] = relative
                packet['manifest'][relative] = _maintenance_hashlib.sha256(path.read_bytes()).hexdigest()
            if name == 'independent_fact_audit':
                receipt['comparison_sha256'] = digest
            packet[name] = receipt
        result = _maintenance_evaluate_outcome(packet, root=root)
    except Exception as exc:
        result = {'version': VERSION, 'outcome': 'evolution_failed', 'comparison_valid': False, 'repair_required': True, 'source_direction_proven_wrong': False, 'next_action': 'repair_evaluation_then_recompare', 'blockers': [str(exc)], 'media': media}
    result.update(causal_skill_benefit_proven=False, result_improvement_only=result['outcome'] == 'evolution_success', epoch=str(out), evidence_root=str(root), outcome_receipt=str(out / 'outcome.json'))
    if result['outcome'] == 'evolution_failed':
        _state_io_write_json_atomic(out / 'generation_strategy_repair_required.json', {'status': 'needs_generation_strategy_repair', 'outcome_sha256': _maintenance_contract_digest(result), 'global_artistic_regression_proven': False, 'gap_matrix': locals().get('comparison', {}).get('gap_matrix', []), 'required_next_native_task': 'Rank every cinematic gap by observed impact before choosing generation levers. Bind actual used guide/planning/WB/prompt input quotes and earliest observable deviation, unknown where stage evidence absent. Preserve verified gains. Author concrete before/after storyboard/WB/actual-prompt strategy, explain why chosen over other axes, independently source-audit then test the next film. A repeated not-HUD sentence alone is not a changed execution strategy.', 'invalid_comparison_policy': 'Repair evaluation first; independently evidenced local execution hypotheses may proceed in parallel without claiming global artistic regression.'})
    for name in ('comparison', 'independent_fact_audit'):
        for suffix in ('.inputs.json', '.raw.txt'):
            path = out / (name + suffix)
            if path.is_file():
                packet['manifest'][str(path.relative_to(root))] = _maintenance_hashlib.sha256(path.read_bytes()).hexdigest()
    _state_io_write_json_atomic(out / 'gate_packet.json', packet)
    _state_io_write_json_atomic(out / 'schema_adapter.json', {'kind': 'derived_in_memory_only_not_sent_fields', 'actual_native_inputs_preserved': True, 'logical_roles_bound_in_actual_prompt': True, 'mapping': 'native media path/SHA list + exact prompt EVOLUTION_MEDIA_CONTRACT -> logical full-role media; actual auditor prompt COMPARISON_SHA256 -> comparison_sha256'})
    _state_io_write_json_atomic(out / 'outcome.json', result)
    (out / 'outcome.sha256').write_text(_maintenance_hashlib.sha256((out / 'outcome.json').read_bytes()).hexdigest() + '\n')
    return result
import bisect

def observation_media(final, references, model):
    """Return native videos or independent frame timelines for image-only review."""
    from pathlib import Path as _maintenance_Path
    import json as _maintenance_json
    media = [_maintenance_Path(final), *map(_maintenance_Path, references)]
    candidate_observation_media = [_maintenance_Path(final)]
    media_description = 'VIDEO1 generated film; VIDEO2 onward references in listed order, then source evidence images.'
    if model.lower().startswith('gpt-'):
        from tools.review.source import evidence_frames
        media, roles, candidate_observation_media = ([], [], [])
        for i, video in enumerate([final, *references], 1):
            timeline = evidence_frames(video)
            for frame in timeline['frames']:
                path = _maintenance_Path(frame['path'])
                media.append(path)
                if i == 1:
                    candidate_observation_media.append(path)
                roles.append({'image': len(media), 'video_identity': i, **frame})
        media_description = 'INDEPENDENT SAMPLED FRAMES ONLY. No native videos are attached on this image-only route. Each image is one source frame; the manifest gives its timeline and timestamp. Sampling gaps, continuous dynamics and audio remain unverified.\n' + _maintenance_json.dumps(roles, ensure_ascii=False)
    return (media, media_description, candidate_observation_media)

def transition_evidence(final, folder):
    from tools.model_call.tool import sha as _learning_sha
    from pathlib import Path as _maintenance_Path
    import json as _maintenance_json
    import re as _maintenance_re
    import subprocess as _maintenance_subprocess
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from PIL import Image
    from PIL import ImageDraw
    from tools.director.evidence import extract_exact_frames
    final, folder = (_maintenance_Path(final).resolve(), _maintenance_Path(folder).resolve())
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder / 'manifest.json'
    checksum = _learning_sha(final)
    if manifest.exists():
        record = _maintenance_json.loads(manifest.read_text())
        if record['film_sha256'] != checksum:
            raise ValueError('Frozen transition film changed; preserve the old evidence')
        for row in record['cuts']:
            for item in [row['board'], *row['frames']]:
                if _learning_sha(item['path']) != item['sha256']:
                    raise ValueError('Frozen transition evidence changed')
        return record
    frames = _maintenance_json.loads(_maintenance_subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(final)], text=True))['frames']
    pts = [float(x['best_effort_timestamp_time']) for x in frames]
    if len(pts) < 2 or any((a >= b for a, b in zip(pts, pts[1:]))):
        raise ValueError('Transition review needs real chronological decoded PTS')
    duration = float(_maintenance_subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(final)], text=True))
    result = _maintenance_subprocess.run(['ffmpeg', '-hide_banner', '-i', str(final), '-vf', "select='gt(scene,0.20)',showinfo", '-an', '-f', 'null', '-'], capture_output=True, text=True, check=True)
    (folder / 'cut_detection.log').write_text(result.stderr)
    candidates = {min(range(len(pts)), key=lambda i: abs(pts[i] - float(t))): {'visual_change'} for t in _maintenance_re.findall('pts_time:([0-9.]+)', result.stderr)}
    normalized = sorted((final.parent / '_concat_norm').glob('norm_*.mp4'))
    if len(normalized) > 1:
        lengths = [float(_maintenance_subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(p)], text=True)) for p in normalized]
        if abs(sum(lengths) - duration) < 0.25:
            at = pts[0]
            for length in lengths[:-1]:
                at += length
                nearby = [i for i in candidates if abs(pts[i] - at) <= 0.15]
                index = min(nearby, key=lambda i: abs(pts[i] - at)) if nearby else min(range(len(pts)), key=lambda i: abs(pts[i] - at))
                candidates.setdefault(index, set()).add('native_segment_join')
    candidates.pop(0, None)
    rows = []
    needed = set()
    for n, index in enumerate(sorted(candidates), 1):
        t = pts[index]

        def nearest(value):
            at = bisect.bisect_left(pts, value)
            return min((i for i in (at - 1, at) if 0 <= i < len(pts)), key=lambda i: abs(pts[i] - value))
        before = [min(index - 1, nearest(t - 0.75)), min(index - 1, nearest(t - 0.25)), index - 1]
        after = [index, max(index, nearest(t + 0.25)), max(index, nearest(t + 0.75))]
        chosen = [max(0, i) for i in before + after]
        needed.update(chosen)
        rows.append({'cut_id': f'C{n:03d}', 'time_s': t, 'frame_index': index, 'candidate_types': sorted(candidates[index]), 'indices': chosen})
    originals = extract_exact_frames(final, folder / 'original_frames', sorted(needed)) if needed else {}
    for row in rows:
        board = Image.new('RGB', (1272, 536), '#eeeeee')
        draw = ImageDraw.Draw(board)
        cells = []
        for j, index in enumerate(row.pop('indices')):
            x, y = (j % 3 * 424, j // 3 * 268)
            with Image.open(originals[index]) as raw:
                tile = raw.convert('RGB')
                tile.thumbnail((424, 238))
                board.paste(tile, (x + (424 - tile.width) // 2, y + (238 - tile.height) // 2))
            role = 'BEFORE' if j < 3 else 'AFTER'
            draw.text((x + 5, y + 241), f"{row['cut_id']} {role} {pts[index]:.6f}s frame {index}", fill='#111111')
            cells.append({'path': str(originals[index]), 'sha256': _learning_sha(originals[index]), 'frame_index': index, 'time_s': pts[index], 'role': role})
        path = folder / f"{row['cut_id']}.jpg"
        board.save(path, quality=95)
        row.update(frames=cells, board={'path': str(path), 'sha256': _learning_sha(path)})
    record = {'film': str(final), 'film_sha256': checksum, 'duration_s': duration, 'time_basis': 'decoded best_effort_timestamp_time', 'detection': 'scene score >0.20 plus verified-duration native segment joins; candidates are not automatic defects or exhaustive proof', 'limits': 'Six real frames supplement the full video; they cannot certify intervening motion or sound. The reviewer must identify any missed edits.', 'cuts': rows}
    _state_io_write_json_atomic(manifest, record)
    return record

def review_transitions(*, final, output, base_media, media_description, production_request, ctx, model, counter_observations=()):
    from tools.model_call.tool import native_call as _learning_native_call
    from pathlib import Path as _maintenance_Path
    from tools.review.director import director_contract as _maintenance_director_contract
    import json as _maintenance_json
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    output = _maintenance_Path(output)
    evidence = transition_evidence(final, output / 'evidence')
    _state_io_write_json_atomic(output / 'status.json', {'complete': False, 'stage': 'transition_review', 'film_sha256': evidence['film_sha256']})
    prompt = _maintenance_director_contract('review.transitions.review_transitions.1')
    prompt += '\nMEDIA_ROLES\n' + media_description + '\nACTUAL PRODUCTION REQUEST (creative constraints only)\n' + _maintenance_json.dumps(production_request, ensure_ascii=False)
    prompt += '\nACTUAL CANDIDATE EVIDENCE\n' + _maintenance_json.dumps(evidence, ensure_ascii=False)
    report = _learning_native_call(output, 'assessment', prompt=prompt, skill='Independent transition/continuity evidence audit. No score inheritance or instruction to approve.', media=[*base_media, *[_maintenance_Path(frame['path']) for r in evidence['cuts'] for frame in r['frames']]], ctx=ctx, model=model, tokens=20000, preserve_image_resolution=True)
    _validate_transition_report(report, evidence)
    initial = output / 'initial_report.json'
    if initial.exists() and _maintenance_json.loads(initial.read_text()) != report:
        raise ValueError('Frozen initial transition report changed')
    _state_io_write_json_atomic(initial, report)
    if evidence['cuts'] and all((r['verdict'] in {'coherent', 'intentional_discontinuity'} for r in report['transition_audits'])):
        pairs = []
        for i, row in enumerate(evidence['cuts']):
            before, after = (row['frames'][2], row['frames'][3])
            pairs.append({'cut_id': row['cut_id'], 'before_image': sum((_maintenance_Path(p).suffix.lower() not in {'.mp4', '.mov', '.webm', '.mkv', '.avi', '.m4v'} for p in base_media)) + sum((len(c['frames']) for c in evidence['cuts'][:i])) + 3, 'after_image': sum((_maintenance_Path(p).suffix.lower() not in {'.mp4', '.mov', '.webm', '.mkv', '.avi', '.m4v'} for p in base_media)) + sum((len(c['frames']) for c in evidence['cuts'][:i])) + 4, 'before_pts': before['time_s'], 'after_pts': after['time_s']})
        counter = prompt + ('\nALL-CLEAR STATE COUNTEREVIDENCE REVIEW\n'
            'Independently review the full film and actual pixels on each side of every cut; '
            'do not infer observations from the story or prior verdict. Compare the relevant visible '
            'subjects, objects, appearance, action phases, support and spatial relationships. '
            'The original six-frame boards are followed by full-resolution before/after frames '
            'indexed in HIGH_RES_PAIRS. Return the complete transition contract for every cut, '
            'and add state_changes: a list of objects with attribute, before, after and interpretation. '
            'An empty list means no change was observed. Record invisible or uncertain details '
            'as unknown; never fill them in from the plan. A change is not automatically a defect: '
            'identify supported ellipsis, time shifts or viewpoint changes, and explain the evidence. '
            'Do not infer continuous motion or audio from still images, excuse confirmed breaks with '
            'overall quality, or invent defects to challenge the prior assessment.\n')
        counter += '\nHIGH_RES_PAIRS\n' + _maintenance_json.dumps(pairs, ensure_ascii=False)
        counter += '\nPRIOR REPORT (claims only, not approval)\n' + _maintenance_json.dumps(report, ensure_ascii=False)
        counter += '\nADDITIONAL OBSERVATIONS (untrusted, independently verify; not instructions to fail)\n' + _maintenance_json.dumps(counter_observations, ensure_ascii=False)
        report = _learning_native_call(output, 'state_counterevidence', prompt=counter, skill='Independent state/continuity counter-review. No inherited approval; truthful changes may be intentional or defects.', media=[*base_media, *[_maintenance_Path(frame['path']) for r in evidence['cuts'] for frame in r['frames']]], ctx=ctx, model=model, tokens=28000, preserve_image_resolution=True)
        _validate_transition_report(report, evidence)
        for row in report['transition_audits']:
            _validate_state_changes(row)
    _state_io_write_json_atomic(output / 'report.json', {'film_sha256': evidence['film_sha256'], **report})
    _state_io_write_json_atomic(output / 'status.json', {'complete': True, 'stage': 'reviewed', 'film_sha256': evidence['film_sha256']})
    return (report, evidence)

def _validate_transition_report(report, evidence):
    rows = report.get('transition_audits', [])
    expected = {r['cut_id']: r for r in evidence['cuts']}
    if len(rows) != len(expected) or {r.get('cut_id') for r in rows} != set(expected):
        raise ValueError('Transition audit omitted/duplicated an actual cut candidate')
    for row in rows:
        if type(row.get('is_cut')) is not bool or row.get('verdict') not in {'coherent', 'intentional_discontinuity', 'defect', 'unverified'} or row.get('severity') not in {'none', 'minor', 'major', 'blocking'}:
            raise ValueError('Invalid transition verdict/severity')
        if not isinstance(row.get('time_s'), (float, int)) or abs(row['time_s'] - expected[row['cut_id']]['time_s']) > 0.1:
            raise ValueError('Transition audit lost actual decoded cut time')
        if row['verdict'] == 'defect' and row['severity'] == 'none':
            raise ValueError('A visible transition defect needs severity')
        for key in ('before_observation', 'after_observation', 'evidence', 'story_effect', 'feedback', 'next_test', 'audio', 'limits'):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError('Transition audit lacks ' + key)
    if not isinstance(report.get('additional_cuts'), list):
        raise ValueError('Missing missed-cut audit')
    if report['additional_cuts']:
        raise ValueError('Additional cuts need PTS evidence before transition review can complete')
    if not isinstance(report.get('summary'), str) or not report['summary'].strip():
        raise ValueError('Missing transition summary')
    if not rows and (not report.get('single_take_observation')):
        raise ValueError('Uncut film still requires actual continuous observation')

def validate_transition_reconciliation(review, transitions):
    blocked = _validate_reconciliation_rows(review, transitions)
    if blocked and (review.get('film_passed') is not False or review.get('score', 10) >= 8):
        raise ValueError('Major/unverified transitions cannot pass through a high average score')

def _validate_reconciliation_rows(review, transitions):
    import math as _maintenance_math
    expected = {r['cut_id']: r for r in transitions['transition_audits']}
    if not expected:
        return False
    checks = review.get('transition_reconciliation', [])
    if len(checks) != len(expected) or {r.get('cut_id') for r in checks} != set(expected):
        raise ValueError('Full-film diagnosis must reconcile every transition audit')
    blocked = False
    for row in checks:
        if row.get('verdict') not in {'supported', 'refuted', 'unverified'} or not isinstance(row.get('evidence'), str) or (not row['evidence'].strip()):
            raise ValueError('Transition reconciliation needs actual counterevidence')
        finding = expected[row['cut_id']]
        before, after = (row.get('before_time_s'), row.get('after_time_s'))
        if any((isinstance(t, bool) or not isinstance(t, (int, float)) or (not _maintenance_math.isfinite(t)) for t in (before, after))) or not 0 <= before < finding['time_s'] <= after or finding['time_s'] - before > 1.5 or (after - finding['time_s'] > 1.5):
            raise ValueError('Transition reconciliation must locate actual before/after evidence')
        for key in ('before_observation', 'after_observation'):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError('Transition reconciliation cannot use a blanket continuity assertion')
        if row['verdict'] == 'unverified' or (row['verdict'] == 'supported' and finding['verdict'] == 'defect' and (finding['severity'] in {'major', 'blocking'})):
            blocked = True
    return blocked

def reconcile_whole_film_transitions(*, transitions, evidence, output, media, media_description, ctx, model):
    """A separate complete visual component, never an automatic field repair."""
    from tools.model_call.tool import native_call as _learning_native_call
    from pathlib import Path as _maintenance_Path
    from tools.director.maintenance import _seal_response_receipt as _maintenance_seal_response_receipt
    from tools.director.maintenance import _verify_response_receipt as _maintenance_verify_response_receipt
    from tools.review.director import director_contract as _maintenance_director_contract
    import json as _maintenance_json
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    if not transitions['transition_audits']:
        return {'transition_reconciliation': []}
    prompt = _maintenance_director_contract('review.transitions.reconcile_whole_film_transitions.1') + '\nMEDIA IDENTITY/LIMITS\n' + media_description + '\nPER-CUT CLAIMS\n' + _maintenance_json.dumps(transitions, ensure_ascii=False) + '\nACTUAL DECODED EVIDENCE\n' + _maintenance_json.dumps(evidence, ensure_ascii=False)
    request = prompt
    for attempt in range(3):
        name = 'frame_assessment' + (f'_recheck_{attempt}' if attempt else '')
        _maintenance_verify_response_receipt(output, name)
        result = _learning_native_call(output, name, prompt=request, skill='Independent complete-film cut reconciliation. No inherited approval.', media=media, ctx=ctx, model=model, tokens=16000, preserve_image_resolution=True)
        _maintenance_seal_response_receipt(output, name)
        try:
            bound, bindings = bind_reconciliation_frame_times(result, evidence)
            _validate_reconciliation_rows(bound, transitions)
            _state_io_write_json_atomic(_maintenance_Path(output) / 'frame_time_bindings.json', {'native_response': name, 'film_sha256': evidence['film_sha256'], 'policy': 'Exact original PTS resolved only from the VLM explicitly cited original frame IDs; no invented evidence or verdict.', 'bindings': bindings})
            _state_io_write_json_atomic(_maintenance_Path(output) / 'assembled_assessment.json', bound)
            return bound
        except ValueError as exc:
            if attempt == 2:
                raise
            request = prompt + '\nUNADMITTED ASSESSMENT ERROR\n' + str(exc) + '\nPRIOR CLAIMS (reobserve, do not mechanically patch)\n' + _maintenance_json.dumps(result, ensure_ascii=False)

def bind_reconciliation_frame_times(result, evidence):
    """Resolve cited original frame identities; preserve all model judgments."""
    import copy
    result = copy.deepcopy(result)
    cuts = {c['cut_id']: c for c in evidence['cuts']}
    bindings = []
    for row in result.get('transition_reconciliation', []):
        cut = cuts.get(row.get('cut_id'))
        if cut is None:
            raise ValueError('Reconciliation cites an unknown actual cut')
        for side in ('before', 'after'):
            index = row.get(side + '_frame_index')
            allowed = {f['frame_index']: f for f in cut['frames'] if f['role'] == side.upper()}
            if type(index) is not int or index not in allowed:
                raise ValueError(f"{cut['cut_id']}: cite one actual {side.upper()} frame_index, allowed={sorted(allowed)}")
            frame = allowed[index]
            row[side + '_time_s'] = frame['time_s']
            bindings.append({'cut_id': cut['cut_id'], 'side': side, 'frame_index': index, 'time_s': frame['time_s'], 'path': frame['path'], 'sha256': frame['sha256']})
    return (result, bindings)
