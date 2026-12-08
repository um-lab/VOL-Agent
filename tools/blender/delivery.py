"""Delivery tool implementation."""
from __future__ import annotations
import hashlib
import json
import math
import re
from pathlib import Path

class FirstFrameRejected(RuntimeError):
    """A completed, journaled image failed a first-frame gate; safe to revise."""

def confirmed_appearance_issues(report: dict) -> list[dict]:
    """Use confirmed, localized residue/material evidence, never scores or keywords."""
    return [i for i in report.get('issues', []) if isinstance(i, dict) and i.get('defect_type') in ('whitebox_residue', 'material_mismatch') and (i.get('confirmed') is True) and all((i.get(k) for k in ('target', 'region', 'evidence', 'source_comparison'))) and isinstance(i.get('interval_s'), list) and (len(i['interval_s']) == 2)]
confirmed_residue_issues = confirmed_appearance_issues

def _sha(path: Path) -> str:
    for read_attempt in range(3):
        data = path.read_bytes()
        if data:
            return hashlib.sha256(data).hexdigest()
        if read_attempt < 2:
            __import__('time').sleep(0.1)
    raise ValueError('Cannot hash empty evidence file: ' + str(path))

def aligned_edit_size(width: int, height: int) -> str:
    """Keep the canvas aspect ratio at a valid 16-aligned image-edit size."""
    divisor = math.gcd(width, height)
    rw, rh = (width // divisor, height // divisor)
    multiplier = math.lcm(16 // math.gcd(rw, 16), 16 // math.gcd(rh, 16))
    uw, uh = (rw * multiplier, rh * multiplier)
    scale = max(1, math.ceil(math.sqrt(1024 * 1024 / (uw * uh))))
    if uw * uh * scale * scale > 8294400:
        raise ValueError('source aspect ratio has no supported exact 16-aligned edit canvas')
    return f'{uw * scale}x{uh * scale}'
from tools.registry import ToolContext as _host_ToolContext

def video_canvas_size(inputs: dict, ctx: _host_ToolContext) -> tuple[int, int] | None:
    """Prefer the actual reviewed output dimensions over nominal generation settings."""
    video = (inputs.get('last_critic_report') or {}).get('video')
    if video and Path(video).is_file():
        return ctx._va()._ffprobe_image_size(Path(video))
    w, h = (inputs.get('w'), inputs.get('h'))
    return (int(w), int(h)) if w and h else None

def edit_canvas_size(width: int, height: int) -> str:
    if width % 16 == 0 and height % 16 == 0 and (max(width, height) <= 3840) and (655360 <= width * height <= 8294400) and (max(width, height) <= 3 * min(width, height)):
        return f'{width}x{height}'
    return aligned_edit_size(width, height)

def _verified_first_frame(inputs: dict, work: Path):
    """Resolve only approved anchors in the two shot-owned namespaces."""
    work = Path(work).resolve()
    repair_path = work / 'approved_first_frame_repair.json'
    if repair_path.is_file():
        repair = json.loads(repair_path.read_text())
        image = Path(repair['image']).resolve()
        requested = inputs.get('finished_first_frame')
        canonical_initial = work / 'initial_first_frame' / 'real_first_frame.png'
        if image != canonical_initial and (not requested and inputs.get('previs_initial_first_frame') is True or (requested and Path(requested).resolve() == image)):
            if image.parent.parent != work or not image.parent.name.startswith('locked_relight_'):
                raise ValueError('repaired anchor is outside shot-owned repair namespace')
            bindings = repair.get('bindings') or {}
            for required in [image, Path(repair['review']), work / 'whitebox_cuts.mp4', work / 'whitebox.blend']:
                if str(required.resolve()) not in bindings:
                    raise ValueError('repaired anchor missing mandatory source binding')
            if any((not Path(p).is_file() or _sha(Path(p)) != h for p, h in bindings.items())):
                raise ValueError('repaired anchor or source changed')
            review = json.loads(Path(repair['review']).read_text())
            from tools.review.director import assess_director_review
            from tools.review.director import has_director_style
            manifest = image.parent / 'manifest.json'
            data = json.loads(manifest.read_text())
            reference_evidence = repair.get('reference_evidence')
            if has_director_style(inputs) or has_director_style(data.get('inputs') or {}) or reference_evidence:
                assess_director_review(review, reference_evidence=reference_evidence, stage='first_frame')
            if review.get('approved') is not True or review.get('camera_review', {}).get('approved') is not True:
                raise ValueError('repaired anchor has not passed source and camera gates')
            manifest = image.parent / 'manifest.json'
            data = json.loads(manifest.read_text())
            if data.get('status') != 'approved' or data.get('image_sha256') != _sha(image) or data.get('review') != review:
                raise ValueError('repaired anchor manifest disagrees with approved evidence')
            return (image, 'initial_previs', manifest)
    value = inputs.get('finished_first_frame')
    if not value and inputs.get('previs_initial_first_frame') is True:
        candidate = work / 'initial_first_frame' / 'manifest.json'
        if candidate.is_file():
            data = json.loads(candidate.read_text(encoding='utf-8'))
            if data.get('status') == 'approved':
                value = candidate.parent / 'real_first_frame.png'
    if not value:
        return None
    image = Path(value).resolve()
    folders = {'initial_previs': work / 'initial_first_frame', 'material_fallback': work / 'material_fallback'}
    origin = next((kind for kind, folder in folders.items() if image == folder / 'real_first_frame.png'), None)
    if origin is None:
        raise ValueError('finished first frame is not a shot-owned reviewed anchor')
    manifest = folders[origin] / 'manifest.json'
    data = json.loads(manifest.read_text(encoding='utf-8'))
    if data.get('origin', 'material_fallback') != origin or inputs.get('finished_first_frame_origin') not in (None, origin) or data.get('status') != 'approved' or (data.get('whitebox_sha256') != _sha(work / 'whitebox_cuts.mp4')) or (data.get('image_sha256') != _sha(image)):
        raise ValueError('finished first frame is not the reviewed anchor for this whitebox')
    if origin == 'initial_previs':
        from tools.blender.review import require_accepted_source
        selection = json.loads((work / 'previs_final_selection.json').read_text())
        require_accepted_source(selection)
        required = [work / name for name in ('whitebox_cuts.mp4', 'whitebox.blend', 'previs_plan.json', 'cuts.json', 'previs_final_selection.json', 'whitebox_render_resolution.json')]
        required += [manifest.parent / name for name in ('source_first_frame_hd.png', 'source_first_frame_hd.render.json', 'edit_canvas.png', 'edit_prompt.txt', 'authored_edit_prompt.txt', 'submitted_edit_prompt.txt', 'actual_edit_prompt.txt', 'image_review.json')]
        required += [Path(p).resolve() for p in data.get('design_references', [])]
        bindings = data.get('source_bindings') or {}
        if data.get('frame') != 1 or not data.get('camera') or (not data.get('design_references')) or (not isinstance(bindings, dict)) or any((str(p) not in bindings for p in required)) or any((not Path(p).is_file() or _sha(Path(p)) != sha for p, sha in bindings.items())):
            raise ValueError('initial first-frame source or evidence bindings changed')
        review = json.loads((manifest.parent / 'image_review.json').read_text())
        if review.get('approved') is not True or not review.get('evidence') or data.get('review') != review:
            raise ValueError('initial first frame has no matching approved image review')
        from tools.blender.first_frame import CONTRACT
        from tools.blender.first_frame import assess_camera_review
        if data.get('inputs', {}).get('authority_contract') == CONTRACT:
            camera_path = manifest.parent / 'camera_review.json'
            for name in ('opening_content.txt', 'opening_content_derivation.json'):
                path = manifest.parent / name
                if str(path) not in bindings or not path.is_file():
                    raise ValueError('initial first frame has no bound native opening description')
            if str(camera_path) not in bindings or review.get('review_contract') != CONTRACT or (not camera_path.is_file()):
                raise ValueError('initial first frame has no bound independent camera review')
            camera = assess_camera_review(json.loads(camera_path.read_text()))
            if camera.get('approved') is not True or camera != review.get('camera_review'):
                raise ValueError('initial first-frame camera review did not pass')
    return (Path(value), origin, manifest)

def resolve_first_frame_inputs(inputs: dict, work: Path) -> dict:
    """Fill an approved opt-in anchor; payment callers must reject an unready opt-in."""
    resolved = dict(inputs)
    anchor = _verified_first_frame(inputs, work)
    if anchor:
        image, origin, _ = anchor
        resolved.update(finished_first_frame=str(image), finished_first_frame_origin=origin)
    return resolved

def finished_first_frame(inputs: dict, work: Path) -> Path | None:
    anchor = _verified_first_frame(inputs, work)
    return anchor[0] if anchor else None

def first_frame_origin(inputs: dict, work: Path) -> str | None:
    anchor = _verified_first_frame(inputs, work)
    return anchor[1] if anchor else None

def first_frame_manifest_path(inputs: dict, work: Path) -> Path | None:
    anchor = _verified_first_frame(inputs, work)
    return anchor[2] if anchor else None

def prepare_real_first_frame(inputs: dict, ctx: _host_ToolContext) -> str:
    """Save one strict-reference image edit and assess it before video submission."""
    from tools.registry import _ready as _host_ready
    from tools.blender.delivery import first_frame_image_model as _first_frame_model_first_frame_image_model
    from tools.blender.prompts import _previs_image_roster
    from tools.blender.validation import _json_response
    if inputs.get('previs_initial_first_frame') is True or inputs.get('finished_first_frame_origin') == 'initial_previs':
        raise ValueError('initial first-frame strategy cannot start an extra material fallback edit')
    count = inputs.get('completed_prompt_rewrites')
    limit = inputs.get('prompt_rewrite_limit')
    if not isinstance(count, int) or not isinstance(limit, int) or limit < 0 or (count < limit) or (not confirmed_appearance_issues(inputs.get('last_critic_report') or {})):
        raise ValueError('first-frame fallback requires exhausted rewrites and confirmed residue or material mismatch')
    model = inputs.get('configured_video_model') or inputs.get('video_model')
    from models.capabilities import model_features
    if not model_features(model,kind='video').get('first_frame_fallback'):
        raise ValueError('first-frame fallback currently supports configured MiniMax-H3 routes only')
    image_model = _first_frame_model_first_frame_image_model(inputs)
    work = Path(inputs['work_dir'])
    whitebox = work / 'whitebox_cuts.mp4'
    if not _host_ready(whitebox):
        raise FileNotFoundError(whitebox)
    folder = work / 'material_fallback'
    folder.mkdir(parents=True, exist_ok=True)
    images, roster, _ = _previs_image_roster({**inputs, 'finished_first_frame': None, 'finished_first_frame_origin': None, 'previs_initial_first_frame': False}, ctx, work)
    if not images:
        raise ValueError('first-frame edit needs original design references')
    dimensions = video_canvas_size(inputs, ctx)
    video_canvas = list(dimensions) if dimensions else None
    fingerprint = {'whitebox_sha256': _sha(whitebox), 'design_sha256': [_sha(p) for p in images], 'image_model': image_model, 'skill_text': inputs.get('skill_text'), 'video_canvas': video_canvas, 'composition_constraints': inputs.get('composition_constraints'), 'resize_policy': 'stretch_no_crop'}
    if inputs.get('first_frame_image_size') is not None:
        fingerprint['first_frame_image_size'] = inputs['first_frame_image_size']
    manifest_path = folder / 'manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
    if manifest and manifest.get('inputs') != fingerprint:
        raise ValueError('fallback inputs changed; preserve this attempt instead of reusing its image')
    anchor = folder / 'real_first_frame.png'
    if manifest.get('status') == 'approved':
        finished_first_frame({'finished_first_frame': str(anchor)}, work)
        return str(inputs.get('user_input') or '')
    if manifest.get('status') == 'rejected':
        raise RuntimeError('first-frame fallback image was rejected; no automatic image reroll')
    source = folder / 'source_first_frame.png'
    if not _host_ready(source):
        ctx.extract_first_frame_fn()(whitebox, source)
    from PIL import Image
    with Image.open(source) as im:
        width, height = im.size
    edit_size = edit_canvas_size(*(video_canvas or (width, height)))
    request_size = str(inputs.get('first_frame_image_size') or edit_size)
    canvas = folder / 'edit_canvas.png'
    canvas_dimensions = tuple(map(int, edit_size.split('x')))
    with Image.open(source) as im:
        im.convert('RGB').resize(canvas_dimensions, Image.Resampling.LANCZOS).save(canvas)
    prompt_path = folder / 'edit_prompt.txt'
    evidence = [str(canvas), *(str(p) for p in images)]
    vlm_model = inputs.get('vlm_model') or inputs.get('llm_model')
    if not prompt_path.is_file():
        from models.runtime import llm_call_context
        from tools.registry import _compose_system
        with llm_call_context(role='first-frame-prompt-author', review_assessment=False):
            prompt = ctx.vlm(json.dumps({'task': "Write one concise photographic shot description. Start with the shot size, crop and viewpoint, followed by the subject's opening posture, gaze or expression in the actual location. Describe shared light on the subject and nearby surfaces, plus the falloff to the background. Use @image1 for placement, crop, perspective, opening pose and focus, and bind the other references to their visible roles. Keep production, compositing and image-processing vocabulary out of the prompt. Use critic findings to target only the observed issues.", 'design_roster': roster, 'canvas_size': canvas_dimensions, 'composition_constraints': inputs.get('composition_constraints'), 'critic_issues': confirmed_appearance_issues(inputs['last_critic_report'])}, ensure_ascii=False), evidence, system_prompt=_compose_system('', inputs.get('skill_text')), model=inputs.get('prompt_rewrite_model') or ctx.prompt_rewrite_model, max_tokens=5000, temperature=0)
        if not prompt.strip():
            raise ValueError('empty first-frame image edit prompt')
        prompt_path.write_text(prompt.strip() + '\n', encoding='utf-8')
    edit_prompt = prompt_path.read_text(encoding='utf-8')
    authored_path = folder / 'authored_edit_prompt.txt'
    if not authored_path.is_file():
        authored_path.write_text(edit_prompt, encoding='utf-8')
    edit_prompt = re.sub('\\bImage\\s+(\\d+)\\b', '@image\\1', edit_prompt, flags=re.I)
    if not all((f'@image{i}' in edit_prompt for i in range(1, len(evidence) + 1))):
        designs = ', '.join((f'@image{i}' for i in range(2, len(evidence) + 1)))
        edit_prompt = f'Use @image1 for the camera and positions. Use {designs} for the appearance of the subjects and setting.\n\n' + edit_prompt
    prompt_path.write_text(edit_prompt, encoding='utf-8')
    manifest.update({'inputs': fingerprint, 'whitebox_sha256': fingerprint['whitebox_sha256'], 'source_frame': str(source), 'design_references': [str(p) for p in images], 'source_native_size': [width, height], 'edit_canvas': str(canvas), 'edit_canvas_sha256': _sha(canvas), 'video_canvas': video_canvas, 'resize_policy': 'stretch_no_crop', 'trigger_issues': confirmed_appearance_issues(inputs['last_critic_report']), 'completed_prompt_rewrites': count, 'prompt_rewrite_limit': limit, 'image_request_size': request_size, 'edit_canvas_size': edit_size, 'native_hard_first_frame_lock_verified': False})
    manifest['origin'] = 'material_fallback'
    _submit_and_review_frame(inputs, ctx, folder=folder, manifest=manifest, evidence=evidence, image_model=image_model, request_size=request_size, vlm_model=vlm_model)
    return str(inputs.get('user_input') or '')



def _submit_and_review_frame(inputs, ctx, *, folder, manifest, evidence, image_model, request_size, vlm_model):
    """Shared paid-edit recovery and image review; callers own their admission gates."""
    from tools.registry import _ready as _host_ready
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.delivery import first_frame_image_model as _first_frame_model_first_frame_image_model
    from tools.blender.validation import _json_response
    from PIL import Image
    if image_model != _first_frame_model_first_frame_image_model(inputs):
        raise ValueError('First-frame submission differs from the explicitly configured editor')
    folder = Path(folder)
    anchor = folder / 'real_first_frame.png'
    manifest_path = folder / 'manifest.json'
    prompt_path = folder / 'edit_prompt.txt'
    if not _host_ready(anchor):
        if not manifest.get('image_url'):
            if manifest.get('status') == 'submitting_image' and manifest.get('image_provider') != 'fal':
                raise RuntimeError('Unknown earlier image submission; recover its outcome before continuing')
        if not manifest.get('image_url'):
            from tools.blender.delivery import check_first_frame_editor_channel
            from tools.blender.delivery import request_image
            provider = check_first_frame_editor_channel(image_model)
            submitted = prompt_path.read_text()
            key = os.environ.get('FAL_KEY')
            if not key:
                raise RuntimeError('Missing FAL_KEY')
            submission = {'model': image_model, 'provider': provider, 'prompt_sha256': hashlib.sha256(submitted.encode()).hexdigest(),
                          'size': request_size, 'aspect_ratio': str(inputs.get('ratio') or '16:9'),
                          'account_sha256': hashlib.sha256(key.encode()).hexdigest(),
                          'evidence': {str(Path(p).resolve()): _sha(Path(p)) for p in evidence}}
            previous = manifest.get('submission_contract')
            if previous is not None and previous != submission:
                raise RuntimeError('Image submission inputs or account changed; recover the original request first')
            if manifest.get('status') == 'submitting_image' and previous is None:
                raise RuntimeError('Original image submission is missing its frozen contract')
            manifest.update(status='submitting_image', image_provider=provider, submission_contract=submission)
            for name in ('submitted_edit_prompt.txt', 'actual_edit_prompt.txt'):
                target = folder / name
                if not target.exists():
                    target.write_text(submitted, encoding='utf-8')
            manifest.setdefault('actual_prompt_capture', 'submitted_argument')
            _state_io_write_json_atomic(manifest_path, manifest)

            def save_actual_prompt(value):
                from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
                digest = hashlib.sha256(value.encode()).hexdigest()
                if digest in inputs.get('first_frame_failed_prompt_sha256', ()):
                    manifest.update(status='request_rejected', request_error='First-frame editor prompt repeats a completed rejected edit')
                    _state_io_write_json_atomic(manifest_path, manifest)
                    raise ValueError(manifest['request_error'])
                actual_path = folder / 'actual_edit_prompt.txt'
                if manifest.get('actual_prompt_capture') == 'provider_callback' and actual_path.read_text(encoding='utf-8') != value:
                    raise RuntimeError('Image provider prompt changed after submission')
                actual_path.write_text(value, encoding='utf-8')
                manifest['actual_prompt_capture'] = 'provider_callback'
                _state_io_write_json_atomic(manifest_path, manifest)
            try:
                location_refs = manifest.get('editor_location_references') or []
                style_refs = manifest.get('editor_style_references') or []
                identity_refs = [evidence[0], *(manifest.get('editor_identity_references') or [])] if location_refs else evidence
                if style_refs and (not location_refs):
                    identity_refs = [p for p in evidence if p not in style_refs]
                if manifest.get('generation_reference_images'):
                    identity_refs = manifest['generation_reference_images']
                    for path in identity_refs:
                        if _sha(Path(path)) != manifest['source_bindings'].get(str(Path(path).resolve())):
                            raise ValueError('locked edit reference changed')
                from models.jobs import submission_scope
                with submission_scope(str(anchor.resolve())):
                    url = request_image(ctx.gen_image_fn(), primary_model=image_model, manifest=manifest, save_manifest=lambda: _state_io_write_json_atomic(manifest_path, manifest), prompt=prompt_path.read_text(), aspect_ratio=str(inputs.get('ratio') or '16:9'), size=request_size, reference_image_paths=identity_refs, on_final_prompt=save_actual_prompt, **{'location_reference_image_paths': location_refs} if location_refs else {}, **{'style_reference_image_paths': style_refs} if style_refs else {})
            except Exception:
                # The fal journal records accepted and unknown outcomes; never bypass it.
                raise
            manifest.update({'image_url': str(url), 'status': 'image_submitted'})
            _state_io_write_json_atomic(manifest_path, manifest)
        downloaded = folder / 'real_first_frame.downloading.png'
        ctx.download_fn()(manifest['image_url'], downloaded)
        with Image.open(downloaded) as im:
            im.verify()
        downloaded.replace(anchor)
    with Image.open(anchor) as im:
        im.verify()
    if manifest.get('image_sha256') and manifest['image_sha256'] != _sha(anchor):
        raise ValueError('prepared first-frame image changed before its review')
    manifest.update(image_sha256=_sha(anchor), status='image_prepared')
    if manifest.get('origin') == 'initial_previs':
        bound = {str(Path(p).resolve()): _sha(Path(p)) for p in [*evidence, folder / 'edit_prompt.txt', folder / 'authored_edit_prompt.txt', folder / 'submitted_edit_prompt.txt', folder / 'actual_edit_prompt.txt']}
        old = manifest.get('prepared_bindings')
        if manifest.get('inputs', {}).get('authority_contract'):
            for name in ('opening_content.txt', 'opening_content_derivation.json'):
                bound[str((folder / name).resolve())] = _sha(folder / name)
        if old is not None and old != bound:
            raise ValueError('prepared first-frame editing inputs changed before review')
        manifest['prepared_bindings'] = bound
    _state_io_write_json_atomic(manifest_path, manifest)
    review_path = folder / 'image_review.json'
    from tools.registry import _compose_system
    from tools.review.director import has_director_style
    from tools.review.director import STYLE_REVIEW_CONTRACT
    from tools.review.director import assess_director_review
    from tools.review.director import reference_review_context
    from tools.review.director import rule_applies
    from tools.blender.first_frame import CONTRACT
    from tools.blender.first_frame import assess_camera_review
    from tools.blender.first_frame import review_camera_preservation
    strict_camera = manifest.get('inputs', {}).get('authority_contract') == CONTRACT
    camera_review = None
    if strict_camera:
        camera_path = folder / 'camera_review.json'
        camera_review = assess_camera_review(json.loads(camera_path.read_text())) if camera_path.is_file() else review_camera_preservation(ctx, anchor, evidence[0], vlm_model, raw_path=camera_path)
        _state_io_write_json_atomic(camera_path, camera_review)
        if camera_review['approved'] is False:
            review = {'approved': False, 'evidence': 'Independent camera gate failed: ' + camera_review['evidence'], 'camera_review': camera_review, 'review_contract': CONTRACT, 'style_not_assessed': True, 'style_assessment_status': 'not_assessed_camera_rejected'}
            if review_path.is_file():
                previous_bytes = review_path.read_bytes()
                try:
                    previous_review = json.loads(previous_bytes)
                except (ValueError, UnicodeDecodeError):
                    previous_review = None
                if previous_review != review:
                    archived = folder / ('image_review.before_camera_rejection_' + hashlib.sha256(previous_bytes).hexdigest() + '.json')
                    if not archived.exists():
                        archived.write_bytes(previous_bytes)
            _state_io_write_json_atomic(review_path, review)
            if manifest.get('origin') == 'initial_previs':
                manifest['source_bindings'].update(manifest['prepared_bindings'])
                manifest['source_bindings'].update({str(path.resolve()): _sha(path) for path in (anchor, review_path, camera_path)})
            manifest.update(status='rejected', image_sha256=_sha(anchor), review=review, style_not_assessed=True)
            _state_io_write_json_atomic(manifest_path, manifest)
            raise FirstFrameRejected('first-frame fallback rejected: ' + review['evidence'])
    director_style_required = has_director_style(inputs)
    cached_review = json.loads(review_path.read_text()) if review_path.is_file() else None
    if cached_review is not None and cached_review.get('style_not_assessed') is not True:
        review = cached_review
    else:
        from tools.blender.first_frame import call_opening_review
        from tools.review.source import gemini_review_model
        videos = [str(p) for p in inputs.get('style_reference_videos', []) if Path(p).is_file()] if director_style_required else []
        from tools.blender.prompts import visual_judge_skill_text
        description = next((path.read_text() for path in (folder / 'authored_edit_prompt.txt', folder / 'opening_content.txt') if path.is_file()), '')
        raw, _ = call_opening_review(ctx, 'Compare Image 1 (edited result) with Image 2 (whitebox opening) and remaining references in their recorded roles. Whitebox governs camera, crop and attention/focus target; its coarse materials and render softness do not define the photographic look. Identity sheets govern physical identity. A mounted director governs light, exposure, regional hue/saturation and material rendering. Assess actual source colors and light coverage, not matching style adjectives or an earlier approval. For live action, compare light direction, softness and shadow across the subject and a nearby surface. Check whether surface texture and highlights agree with that light. Follow edges, occlusion and focus across the near, middle and far scene. A visible light, edge or focus mismatch that makes the subject look pasted in fails this review even when the camera checks pass. Locate the mismatch and state the targeted photographic change in the evidence. ' + (' REVIEW CONSISTENCY AUDIT: ' + str(inputs.get('review_consistency_feedback')) if inputs.get('review_consistency_feedback') else '') + "If a reference VIDEO is attached, compare its applicable opening/shot-type photography directly; do not require different story objects to have identical colors, and do not reduce all its color regions to a two-color recipe. Describe visible source direction, lit vs dark subject coverage, tonal separation and background color/focus regions. First independently describe actual source and candidate regions, then compare; do not start by matching the guide's labels. This image is only PTS 0 of the FIRST authored take. Later close-ups, motion and edits remain for their actual later views and full-film review. Do not replace the approved opening camera to satisfy a mechanism assigned to a later take. Preserve the fixed story, daylight and character facts; night-versus-day alone is not a defect. Compare transferable light direction, lit/dark coverage, regional color separation and visible contrast, and report genuine differences. " + ' OPENING SHOT DESCRIPTION (planned framing and photography, judge the actual pixels): ' + description + ' ' + "Keep sky/openings versus foliage layers, local color-temperature regions and environment visibility distinct. Shared rim light, backlight or bokeh labels never establish a match. A beautiful realistic image or faithful design-sheet grade is not sufficient. Apply the mounted skill's first-frame checks. Return JSON only: " + (" REQUIRED CHECK COVERAGE (include every supplied rule, including stage-excluded rules with not_applicable; do not omit excluded rules, and never borrow another rule's anchor): " + json.dumps([{'rule_id': rule['id'], 'allowed_source_anchor_ids': [a['id'] for a in rule['anchors']], 'stage_condition': rule.get('stage_conditions', {}).get('first_frame')} for rule in inputs['director_reference_evidence']['rules']], ensure_ascii=False) if inputs.get('director_reference_evidence') else '') + '{"approved": true|false, "evidence": "specific visible findings and limitations", "source_observations": [], "candidate_observations": [], "regional_differences": []}.' + (' Also return director_style_review as specified in the system instructions.' if director_style_required else '') + (' Reference roster: ' + json.dumps([{'image': i + 3, 'role': item['kind'], 'entity_states': item.get('entity_states', [])} for i, item in enumerate(manifest.get('editor_roster', manifest['design_roster']))], ensure_ascii=False) if manifest.get('design_roster') else '') + (' Selected ORIGINAL SOURCE STYLE frames (not identity or scene-design targets): ' + json.dumps([{**row, 'review_image': row['editor_image'] + 1} for row in manifest.get('style_evidence_roster', []) if row.get('editor_image')], ensure_ascii=False)), [str(anchor), *evidence], system_prompt=_compose_system('', visual_judge_skill_text(str(inputs.get('skill_text') or ''))) + (STYLE_REVIEW_CONTRACT + reference_review_context(inputs, 'first_frame') if director_style_required else ''), role='first-frame-photography-review', receipt_base=folder / 'image_review.raw.txt', model=gemini_review_model(vlm_model), max_tokens=24000 if inputs.get('director_reference_evidence') else 4000, **{'videos': videos} if videos else {}, **{'preserve_image_resolution': True} if manifest.get('style_evidence_roster') else {})
        (folder / 'image_review.raw.txt').write_text(str(raw))
        review = _json_response(raw)
        if not isinstance(review.get('approved'), bool) or not review.get('evidence'):
            raise ValueError('incomplete first-frame review')
    if not isinstance(review.get('approved'), bool) or not review.get('evidence'):
        raise ValueError('incomplete first-frame review')
    if director_style_required:
        from tools.director.maintenance import recheck_stage_scope
        videos = [str(p) for p in inputs.get('style_reference_videos', []) if Path(p).is_file()]
        from tools.review.source import gemini_review_model
        review = recheck_stage_scope(review, inputs=inputs, ctx=ctx, folder=folder, media=[str(anchor), *evidence, *videos], model=gemini_review_model(vlm_model), stage='first_frame', roster={'editor_roster': manifest.get('editor_roster'), 'style_evidence_roster': manifest.get('style_evidence_roster'), 'design_roster': manifest.get('design_roster')})
        review = assess_director_review(review, reference_evidence=inputs.get('director_reference_evidence'), stage='first_frame')
    if strict_camera:
        review['camera_review'] = camera_review
        review['review_contract'] = CONTRACT
        if camera_review['approved'] is not True:
            review['approved'] = False
            review['evidence'] += '; Independent camera gate failed: ' + camera_review['evidence']
    _state_io_write_json_atomic(review_path, review)
    if manifest.get('origin') == 'initial_previs':
        manifest['source_bindings'].update(manifest['prepared_bindings'])
        manifest['source_bindings'][str(anchor.resolve())] = _sha(anchor)
        manifest['source_bindings'][str(review_path.resolve())] = _sha(review_path)
        if strict_camera:
            manifest['source_bindings'][str((folder / 'camera_review.json').resolve())] = _sha(folder / 'camera_review.json')
    manifest.pop('style_not_assessed', None)
    manifest.update({'status': 'approved' if review.get('approved') is True else 'rejected', 'image_sha256': _sha(anchor), 'review': review})
    _state_io_write_json_atomic(manifest_path, manifest)
    if manifest['status'] != 'approved':
        raise FirstFrameRejected('first-frame fallback rejected: ' + str(review.get('evidence')))
    return manifest
import datetime
import os
import shutil
from tempfile import gettempdir
FIRST_FRAME_IMAGE_MODEL = 'nano-banana-2'
DEFAULT_FIRST_FRAME_IMAGE_MODEL = FIRST_FRAME_IMAGE_MODEL
SUPPORTED_FIRST_FRAME_EDITORS = {FIRST_FRAME_IMAGE_MODEL, 'gpt-image-2'}

def first_frame_image_model(inputs: dict) -> str:
    from models.routing import configuration, resolve
    supplied = [value for value in (inputs.get('first_frame_image_model'),os.environ.get('VOL_FIRST_FRAME_IMAGE_MODEL')) if value]
    if len(set(supplied)) > 1:
        raise ValueError('Conflicting explicit first-frame image models')
    selected = supplied[0] if supplied else configuration()['bindings'].get('first_frame',{}).get('model',FIRST_FRAME_IMAGE_MODEL)
    resolve('image',model=selected,require={'references'})
    return selected


def check_first_frame_editor_channel(model):
    from models.routing import resolve
    return resolve('image',model=model,require={'references'}).channel


def with_opening_reference_roles(prompt, identity_roster, location_count):
    from tools.blender.first_frame import EDIT_AUTHORITY
    if EDIT_AUTHORITY in prompt or '@image1 is the edit target and sole camera/composition/focus authority.' in prompt:
        return prompt
    notes = ['subject or prop appearance and current state' if entry['kind'] == 'character state reference' else entry['kind'] for entry in identity_roster]
    notes.extend(("location layout and visible materials within @image1's camera and depth of field" for _ in range(location_count)))
    lines = [EDIT_AUTHORITY, *(f'@image{i + 2} supplies {note}.' for i, note in enumerate(notes))]
    return prompt.rstrip() + '\n\n' + '\n'.join(lines) + '\n'


def request_image(generate, *, primary_model, manifest, save_manifest, **kwargs):
    manifest['requested_image_model'] = primary_model
    save_manifest()
    result = generate(model=primary_model, **kwargs)
    manifest['actual_image_model'] = primary_model
    save_manifest()
    return result

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
