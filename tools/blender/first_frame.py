"""First frame tool implementation."""
from __future__ import annotations
import json
import hashlib
import math
import os
import shutil
from pathlib import Path
from tools.blender_render import render_first_frame_hd
from tools.blender_render import validate_source_render_metadata

def _hd_size(width: int, height: int) -> tuple[int, int]:
    """Keep the actual source aspect; 16:9 sources become native 1920x1080."""
    divisor = math.gcd(width, height)
    rw, rh = (width // divisor, height // divisor)
    scale = max(1, math.ceil(1080 / min(rw, rh)))
    return (rw * scale, rh * scale)

from tools.registry import ToolContext as _host_ToolContext

def prepare_initial_first_frame(inputs: dict, ctx: _host_ToolContext) -> str:
    """Revise known delivery and visual failures within one persisted budget."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.delivery import FirstFrameRejected as _fallback_FirstFrameRejected
    from tools.blender.delivery import _sha as _fallback_sha
    from tools.blender.delivery import finished_first_frame as _fallback_finished_first_frame
    from tools.blender.validation import configured_limit
    limit = inputs.get('initial_first_frame_revision_limit', configured_limit('VOL_FIRST_FRAME_MAX_REVISIONS', 2))
    if type(limit) is not int or not 0 <= limit <= 100:
        raise ValueError('initial first-frame revision limit must be an integer from 0 to 100')
    work = Path(inputs['work_dir']).resolve()
    approved_repair = work / 'approved_first_frame_repair.json'
    if approved_repair.is_file():
        repair = json.loads(approved_repair.read_text())
        for path, digest in repair['bindings'].items():
            if not Path(path).is_file() or _fallback_sha(Path(path)) != digest:
                raise ValueError('approved first-frame repair binding changed: ' + path)
        review = json.loads(Path(repair['review']).read_text())
        if review.get('approved') is not True or review.get('camera_review', {}).get('approved') is not True:
            raise ValueError('first-frame repair did not pass independent source and camera gates')
        from tools.review.director import assess_director_review
        from tools.review.director import has_director_style
        reference_evidence = repair.get('reference_evidence')
        if has_director_style(inputs) or reference_evidence:
            assess_director_review(review, reference_evidence=reference_evidence, stage='first_frame')
        if review.get('approved') is not True:
            raise ValueError('first-frame repair source gate failed')
        _fallback_finished_first_frame({**inputs, 'finished_first_frame': repair['image']}, work)
        return str(inputs.get('user_input') or '')
    folder = work / 'initial_first_frame'
    attempts = work / 'first_frame_attempts'
    revision_path = work / 'native_first_frame_revision.json'
    ratio = str(inputs.get('ratio') or '16:9')
    current = dict(inputs)
    while True:
        completed = sorted(attempts.glob('rejected_*'))
        revision = json.loads(revision_path.read_text()) if revision_path.is_file() else None
        current['first_frame_failed_prompt_sha256'] = [_fallback_sha(archive / 'actual_edit_prompt.txt') for archive in completed if (archive / 'actual_edit_prompt.txt').is_file()]
        if revision:
            current.update(failed_first_frame_for_author=revision['failed_candidate'], first_frame_revision_feedback=revision['review'])
        try:
            existing_path = folder / 'manifest.json'
            if limit and existing_path.is_file():
                existing = json.loads(existing_path.read_text())
                if existing.get('status') == 'rejected':
                    bindings = existing.get('source_bindings') or {}
                    if not bindings or any((not Path(p).is_file() or _fallback_sha(Path(p)) != digest for p, digest in bindings.items())):
                        raise ValueError('rejected first-frame source or evidence bindings changed')
                    raise _fallback_FirstFrameRejected('resume completed visual rejection')
            return _prepare_initial_first_frame_once(current, ctx)
        except _fallback_FirstFrameRejected:
            manifest_path = folder / 'manifest.json'
            manifest = json.loads(manifest_path.read_text())
            if manifest.get('status') != 'rejected':
                raise
            if limit == 0:
                raise
            if len(completed) >= limit:
                _state_io_write_json_atomic(work / 'initial_first_frame_repair_status.json', {'status': 'exhausted', 'revisions': len(completed), 'limit': limit, 'failed_manifest': str(manifest_path)})
                raise _fallback_FirstFrameRejected('initial first-frame revisions exhausted; all failed images and evidence preserved')
            attempts.mkdir(parents=True, exist_ok=True)
            number = max([int(p.name.split('_')[-1]) for p in completed] or [0]) + 1
            archive = attempts / f'rejected_{number:02d}'
            shutil.move(str(folder), archive)
            feedback = {name: json.loads((archive / name).read_text()) for name in ('camera_review.json', 'image_review.json', 'source_style_review.json') if (archive / name).is_file()}
            prompt = archive / 'authored_edit_prompt.txt'
            if prompt.is_file():
                feedback['previous_edit_prompt'] = prompt.read_text()
            revision = {'failed_candidate': str(archive / 'real_first_frame.png'), 'review': feedback}
            _state_io_write_json_atomic(revision_path, revision)
            _state_io_write_json_atomic(work / 'initial_first_frame_repair_status.json', {'status': 'revising', 'revision': number, 'limit': limit, 'failed_manifest': str(archive / 'manifest.json')})
            gate = 'visual'
            print(f'[vol][first-frame] {gate} rejection archived; native evidence-backed revision {number}/{limit}', flush=True)

def _prepare_initial_first_frame_once(inputs: dict, ctx: _host_ToolContext) -> str:
    """Prepare one journaled edit and validate its immutable source bindings."""
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import _ready as _host_ready
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.delivery import FirstFrameRejected as _fallback_FirstFrameRejected
    from tools.blender.delivery import _sha as _fallback_sha
    from tools.blender.delivery import _submit_and_review_frame as _fallback_submit_and_review_frame
    from tools.blender.delivery import edit_canvas_size as _fallback_edit_canvas_size
    from tools.blender.delivery import finished_first_frame as _fallback_finished_first_frame
    from tools.blender.first_frame import CONTRACT as _first_frame_authority_CONTRACT
    from tools.blender.first_frame import EDIT_AUTHORITY as _first_frame_authority_EDIT_AUTHORITY
    from tools.blender.first_frame import camera_rejection_prompt_handoff as _first_frame_authority_camera_rejection_prompt_handoff
    from tools.blender.first_frame import parse_opening_author as _first_frame_authority_parse_opening_author
    from tools.blender.first_frame import partition_designs as _first_frame_authority_partition_designs
    from tools.blender.delivery import first_frame_image_model as _first_frame_model_first_frame_image_model
    from tools.blender.review import require_accepted_source as _previs_cinema_require_accepted_source
    from PIL import Image
    from tools.blender.prompts import _previs_image_roster
    if inputs.get('previs_initial_first_frame') is not True:
        raise ValueError('initial first-frame preparation requires explicit opt-in')
    route = inputs.get('configured_video_model') or inputs.get('video_model')
    from models.capabilities import model_features
    if not model_features(route,kind='video').get('initial_first_frame'):
        raise ValueError('initial first-frame preparation supports configured H3 routes only')
    work = Path(inputs['work_dir']).resolve()
    prepared_folder = work / 'initial_first_frame'
    prepared_path = prepared_folder / 'manifest.json'
    if inputs.get('recover_preserved_review') and prepared_path.is_file():
        prepared = json.loads(prepared_path.read_text())
        if prepared.get('status') == 'image_prepared':
            anchor = prepared_folder / 'real_first_frame.png'
            if not anchor.is_file() or _fallback_sha(anchor) != prepared.get('image_sha256'):
                raise ValueError('prepared image changed before review recovery')
            selection_path = work / 'previs_final_selection.json'
            selected = json.loads(selection_path.read_text())
            _previs_cinema_require_accepted_source(selected)
            accepted_review = json.loads((work / 'previs_attempts' / ('round_' + str(selected['round'])) / 'review.json').read_text())
            if accepted_review.get('decision') != 'accept' or accepted_review.get('video_evidence', {}).get('sha256') != prepared.get('whitebox_sha256'):
                raise ValueError('prepared image has no unchanged accepted whitebox review')
            for path, digest in prepared.get('source_bindings', {}).items():
                if Path(path).resolve() != selection_path.resolve() and (not Path(path).is_file() or _fallback_sha(Path(path)) != digest):
                    raise ValueError('prepared image substantive source changed: ' + path)
            for path, digest in prepared.get('prepared_bindings', {}).items():
                if not Path(path).is_file() or _fallback_sha(Path(path)) != digest:
                    raise ValueError('prepared image editing input changed: ' + path)
            if not prepared.get('prepared_bindings') or not prepared.get('source_bindings'):
                raise ValueError('prepared review recovery requires frozen source bindings')
            old_digest = prepared['source_bindings'][str(selection_path)]
            new_digest = _fallback_sha(selection_path)
            if old_digest != new_digest:
                prepared.setdefault('verified_resume_rebindings', []).append({'path': str(selection_path), 'old_sha256': old_digest, 'new_sha256': new_digest, 'reason': 'selection bookkeeping refreshed; actual accepted whitebox, image and all editing bindings unchanged'})
                prepared['source_bindings'][str(selection_path)] = new_digest
                prepared['inputs']['source_bindings'][str(selection_path)] = new_digest
                _state_io_write_json_atomic(prepared_path, prepared)
            frozen_inputs = {**inputs, **prepared['inputs']}
            _fallback_submit_and_review_frame(frozen_inputs, ctx, folder=prepared_folder, manifest=prepared, evidence=prepared['editor_references'], image_model=prepared['inputs']['image_model'], request_size=prepared['image_request_size'], vlm_model=prepared['inputs']['vlm_model'])
            _fallback_finished_first_frame({'finished_first_frame': str(anchor)}, work)
            _stop_at_first_frame(inputs, ctx, prepared_folder)
            return str(inputs.get('user_input') or '')
    paths = {name: work / name for name in ('whitebox_cuts.mp4', 'whitebox.blend', 'previs_plan.json', 'cuts.json', 'previs_final_selection.json', 'whitebox_render_resolution.json')}
    for path in paths.values():
        if not _host_ready(path):
            raise FileNotFoundError(path)
    selection = json.loads(paths['previs_final_selection.json'].read_text())
    _previs_cinema_require_accepted_source(selection)
    plan = json.loads(paths['previs_plan.json'].read_text())
    cuts = json.loads(paths['cuts.json'].read_text())
    if isinstance(cuts, dict):
        cuts = cuts.get('cuts') or cuts.get('camera_cuts')
    if not isinstance(cuts, list) or not cuts or cuts[0].get('start_frame') != 1:
        raise ValueError('accepted source has no opening camera cut at frame 1')
    camera = cuts[0].get('camera')
    first_take = (plan.get('shots') or [{}])[0]
    if not isinstance(camera, str) or not camera:
        raise ValueError('accepted source has no named opening camera')
    if first_take.get('camera_object') and first_take['camera_object'] != camera:
        raise ValueError('accepted plan and actual opening camera disagree')
    baseline = {**inputs, 'previs_initial_first_frame': False, 'finished_first_frame': None, 'finished_first_frame_origin': None, 'reserve_first_frame_slot': True, 'model': route}
    images, roster, _ = _previs_image_roster(baseline, ctx, work)
    filter_work = os.environ.get('VOL_FIRST_FRAME_REF_FILTER_WORK_DIR')
    excluded = {name.strip() for name in os.environ.get('VOL_FIRST_FRAME_EXCLUDE_ENTITY_REFS', '').split(',') if name.strip()}
    if filter_work and Path(filter_work).resolve() == work and excluded:
        kept = [(image, entry) for image, entry in zip(images, roster) if not any((state.get('entity_id') in excluded for state in entry.get('entity_states', [])))]
        images = [image for image, _ in kept]
        roster = [entry for _, entry in kept]
    if not images:
        raise ValueError('initial first-frame edit needs existing appearance references')
    if os.environ.get('VOL_FIRST_FRAME_PORTRAIT_CROP_CHILD') == '1':
        for index, source in enumerate(images):
            if Path(source).name != 'daughter_child.png':
                continue
            crop = work / 'derived_references' / 'daughter_child_portrait.png'
            crop.parent.mkdir(parents=True, exist_ok=True)
            if not crop.is_file():
                with Image.open(source) as image:
                    image.crop((image.width * 2 // 3, 0, image.width, image.height)).save(crop)
            images[index] = crop
            break
    identities, locations = _first_frame_authority_partition_designs(images, roster)
    author_designs = [*identities, *locations]
    source_w, source_h = ctx._va()._ffprobe_image_size(paths['whitebox_cuts.mp4'])
    if min(source_w, source_h) <= 0:
        raise ValueError('invalid actual source video dimensions')
    actual_render = validate_source_render_metadata(paths['whitebox.blend'], paths['whitebox_render_resolution.json'], (source_w, source_h), video=paths['whitebox_cuts.mp4'])
    if actual_render.get('cuts_sha256') != _fallback_sha(paths['cuts.json']):
        raise ValueError('actual source render is not bound to the accepted cuts')
    width, height = _hd_size(source_w, source_h)
    samples = 16
    image_model = _first_frame_model_first_frame_image_model(inputs)
    image_request_size = os.environ.get('VOL_FIRST_FRAME_IMAGE_SIZE') or inputs.get('first_frame_image_size')
    vlm_model = inputs.get('vlm_model') or inputs.get('llm_model') or inputs.get('model')
    source_bindings = {str(path): _fallback_sha(path) for path in paths.values()}
    source_bindings.update({str(Path(path).resolve()): _fallback_sha(path) for path in images})
    failed_reference = inputs.get('failed_first_frame_for_author')
    if failed_reference:
        failed_reference = Path(failed_reference).resolve()
        if not failed_reference.is_file():
            raise FileNotFoundError(failed_reference)
        source_bindings[str(failed_reference)] = _fallback_sha(failed_reference)
    style_frames = []
    style_source_hashes = {_fallback_sha(Path(p)) for p in inputs.get('style_reference_videos') or [] if Path(p).is_file()}
    from tools.director.evidence import opening_style_frames
    selected_frames = opening_style_frames(inputs['director_visual_selection']) if inputs.get('director_visual_selection') else inputs.get('director_reference_frames') or []
    for entry in selected_frames:
        if not isinstance(entry, dict) or not entry.get('path'):
            raise ValueError('director reference frame requires provenance')
        path = Path(entry['path']).resolve()
        if not path.is_file() or not entry.get('source_interval_s') or (not entry.get('source_sha256')):
            raise ValueError('director reference frame is missing source evidence')
        if entry['source_sha256'] not in style_source_hashes:
            raise ValueError('director reference frame does not bind the mounted source footage')
        source_bindings[str(path)] = _fallback_sha(path)
        style_frames.append({**entry, 'path': str(path), 'sha256': _fallback_sha(path)})
    fingerprint = {'origin': 'initial_previs', 'whitebox_sha256': _fallback_sha(paths['whitebox_cuts.mp4']), 'source_bindings': source_bindings, 'design_sha256': [_fallback_sha(p) for p in images], 'provided_design_sha256': inputs.get('design_sha256'), 'image_model': image_model, 'vlm_model': vlm_model, 'skill_text': inputs.get('skill_text'), 'frame': 1, 'camera': camera, 'native_hd_size': [width, height], 'samples': samples, 'source_video_size': [source_w, source_h], 'composition_constraints': inputs.get('composition_constraints'), 'image_request_size': image_request_size, 'authority_contract': _first_frame_authority_CONTRACT, 'prior_prompt_sha256': hashlib.sha256(str(inputs.get('user_input') or '').strip().encode()).hexdigest(), 'revision_feedback': inputs.get('first_frame_revision_feedback')}
    if style_frames:
        fingerprint['director_reference_frames'] = style_frames
        fingerprint['director_reference_evidence'] = inputs.get('director_reference_evidence')
    folder = work / 'initial_first_frame'
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / 'manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
    original_prompt = work / 'previs_planning_prompt.txt'
    if manifest.get('status') == 'approved' and original_prompt.is_file():
        text = original_prompt.read_text()
        old_hash = manifest.get('inputs', {}).get('prior_prompt_sha256')
        canonical = hashlib.sha256(text.strip().encode()).hexdigest()
        if old_hash != canonical and old_hash == hashlib.sha256(text.encode()).hexdigest() and (fingerprint['prior_prompt_sha256'] == canonical):
            manifest['inputs']['prior_prompt_sha256'] = canonical
            manifest.setdefault('verified_resume_rebindings', []).append({'field': 'prior_prompt_sha256', 'old_sha256': old_hash, 'new_sha256': canonical, 'reason': 'Only leading/trailing whitespace normalized against unchanged frozen planning file'})
            _state_io_write_json_atomic(manifest_path, manifest)
    pin = manifest.get('verified_selection_pin') if manifest else None
    if manifest.get('status') == 'approved' and pin and (manifest.get('inputs') != fingerprint):
        selection_file = str(paths['previs_final_selection.json'])
        old_inputs = json.loads(json.dumps(manifest['inputs']))
        new_inputs = json.loads(json.dumps(fingerprint))
        old_inputs['source_bindings'].pop(selection_file, None)
        new_inputs['source_bindings'].pop(selection_file, None)
        selected = json.loads(paths['previs_final_selection.json'].read_text())
        stable_sources = all((Path(path).is_file() and _fallback_sha(Path(path)) == digest for path, digest in (manifest.get('source_bindings') or {}).items() if path != selection_file))
        anchor = folder / 'real_first_frame.png'
        if old_inputs == new_inputs and stable_sources and anchor.is_file() and (_fallback_sha(anchor) == manifest.get('image_sha256')) and (selected.get('status') == pin.get('status')) and (selected.get('round') == pin.get('round')) and (selected.get('score') == pin.get('score')) and (fingerprint['whitebox_sha256'] == pin.get('whitebox_sha256')):
            old_sha = manifest['inputs']['source_bindings'][selection_file]
            new_sha = fingerprint['source_bindings'][selection_file]
            manifest['inputs'] = fingerprint
            manifest['source_bindings'][selection_file] = new_sha
            manifest.setdefault('verified_resume_rebindings', []).append({'path': selection_file, 'old_sha256': old_sha, 'new_sha256': new_sha, 'reason': 'approved image and all substantive source bindings unchanged'})
            _state_io_write_json_atomic(manifest_path, manifest)
    if manifest and manifest.get('inputs') != fingerprint:
        raise ValueError('Retained first-frame inputs changed')
    if any((not Path(path).is_file() or _fallback_sha(Path(path)) != digest for path, digest in (manifest.get('source_bindings') or {}).items())):
        raise ValueError('initial first-frame source or evidence bindings changed')
    if manifest.get('status') == 'approved':
        _fallback_finished_first_frame({'finished_first_frame': str(folder / 'real_first_frame.png')}, work)
        _stop_at_first_frame(inputs, ctx, folder)
        return str(inputs.get('user_input') or '')
    if manifest.get('status') == 'rejected':
        raise _fallback_FirstFrameRejected('initial first-frame image was rejected; no automatic image reroll without native revision budget')
    if not ctx.stop_after_first_frame_prompt and (not manifest.get('image_url')) and (manifest.get('status') in (None, 'prepared', 'prompt_ready', 'request_rejected')) and (not _host_ready(folder / 'real_first_frame.png')):
        from tools.blender.delivery import check_first_frame_editor_channel
        check_first_frame_editor_channel(image_model)
    hd = folder / 'source_first_frame_hd.png'
    hd_metadata = hd.with_suffix('.render.json')
    if not hd.is_file():
        rendered = render_first_frame_hd(paths['whitebox.blend'], hd, camera=camera, width=width, height=height, samples=samples, source_dimensions=(source_w, source_h), source_render_metadata=paths['whitebox_render_resolution.json'])
    else:
        if not hd_metadata.is_file():
            raise ValueError('existing HD frame has no native render provenance')
        rendered = json.loads(hd_metadata.read_text())
    if rendered.get('frame') != 1 or rendered.get('camera') != camera or rendered.get('source_blend_sha256') != _fallback_sha(paths['whitebox.blend']) or (rendered.get('image_sha256') != _fallback_sha(hd)) or (rendered.get('source_dimensions') != [source_w, source_h]) or (rendered.get('source_render_metadata_sha256') != _fallback_sha(paths['whitebox_render_resolution.json'])) or (rendered.get('accepted_video_render') != actual_render) or ((rendered.get('width'), rendered.get('height')) != (width, height)) or any((_fallback_sha(Path(path)) != sha for path, sha in source_bindings.items())):
        raise ValueError('native HD frame does not match the accepted source')
    with Image.open(hd) as image:
        if image.size != (width, height):
            raise ValueError('native HD frame dimensions do not match its provenance')
        image.verify()
    canvas = folder / 'edit_canvas.png'
    edit_size = _fallback_edit_canvas_size(width, height)
    canvas_size = tuple(map(int, edit_size.split('x')))
    if not canvas.is_file():
        with Image.open(hd) as image:
            image.convert('RGB').resize(canvas_size, Image.Resampling.LANCZOS).save(canvas)
    if manifest.get('edit_canvas_sha256') and _fallback_sha(canvas) != manifest['edit_canvas_sha256']:
        raise ValueError('initial first-frame edit canvas changed')
    evidence = [str(canvas), *(str(p) for p, _ in author_designs)]
    author_evidence = list(evidence)
    style_roster = []
    editor_style_frames = [entry for entry in style_frames if entry.get('use_in_image_model') is True]
    for entry in editor_style_frames:
        evidence.append(entry['path'])
        author_evidence.append(entry['path'])
        style_roster.append({**entry, 'author_image': len(author_evidence), 'editor_image': len(evidence), 'role': 'photographic_style_only'})
    for entry in style_frames:
        if entry in editor_style_frames:
            continue
        author_evidence.append(entry['path'])
        style_roster.append({**entry, 'author_image': len(author_evidence), 'role': 'source_style_analysis_only_not_editor_reference'})
    if failed_reference:
        author_evidence.append(str(failed_reference))
    editor_roster = [entry for _, entry in author_designs]
    author_roster = [{**entry, 'author_image': i + 2, 'editor_image': i + 2, 'role': 'identity' if i < len(identities) else 'spatial_material_texture_only'} for i, (_, entry) in enumerate(author_designs)]
    manifest.update({'origin': 'initial_previs', 'status': manifest.get('status', 'prepared'), 'inputs': fingerprint, 'whitebox_sha256': fingerprint['whitebox_sha256'], 'source_bindings': {**source_bindings, str(hd): _fallback_sha(hd), str(hd_metadata): _fallback_sha(hd_metadata)}, 'frame': 1, 'camera': camera, 'source_blend': str(paths['whitebox.blend']), 'source_frame': str(hd), 'source_native_size': [width, height], 'source_video_size': [source_w, source_h], 'hd_render': rendered, 'edit_canvas': str(canvas), 'edit_canvas_sha256': _fallback_sha(canvas), 'edit_canvas_size': edit_size, 'resize_policy': 'same_aspect_no_crop', 'image_request_size': str(image_request_size or edit_size), 'design_references': [str(Path(p).resolve()) for p in images], 'design_roster': roster, 'native_hard_first_frame_lock_verified': False, 'editor_roster': editor_roster, 'editor_references': evidence, 'author_references': author_evidence, 'author_reference_roles': author_roster, 'style_evidence_roster': style_roster, 'editor_identity_references': [str(p) for p, _ in identities], 'editor_location_references': [str(p) for p, _ in locations], 'editor_style_references': [entry['path'] for entry in editor_style_frames], 'scene_reference_policy': 'separate location reference channel; spatial/material identity and texture only; never source camera, focus, exposure, grade or panel layout', 'prompt_author_model': inputs.get('prompt_rewrite_model') or ctx.prompt_rewrite_model})
    _state_io_write_json_atomic(manifest_path, manifest)
    prompt_path = folder / 'edit_prompt.txt'
    if not prompt_path.is_file():
        from models.runtime import llm_call_context
        with llm_call_context(role='first-frame-prompt-author', review_assessment=False):
            prompt = ctx.vlm(json.dumps({'task': "Inspect the accepted opening frame, camera plan and prior prompt. Return JSON only with two nonempty strings in Chinese. opening_content starts with the shot size, visible crop and viewpoint, then describes the subject's visible action phase, gaze or expression and their position relative to a concrete location landmark. Bind visible subjects, props and location to their actual @imageN. edit_instructions completes the same photograph with a motivated light source affecting the subject and nearby setting, the chosen focal feature and the falloff across the visible depths. Use a local reflection, cast shadow or occlusion when it helps establish their spatial relationship. Both strings describe the photograph directly. Omit production, compositing and image-processing vocabulary and keep later actions at their planned times. An optional derivation object may record how the source supports framing and visibility.", 'reference_authority': '@image1 sets the opening viewpoint, projection, crop, visible body extent, occlusion, pose and focus. Describe those choices once. Identity images supply appearance. Follow the applicable director guide and scene lighting plan for the finished light. Use the setting to motivate any unspecified light.', 'proxy_semantics': 'Keep the visible body extent, crop and ground anchor. Express coarse limb shapes as anatomically connected posture and contact at this action phase. A standing figure supported at ground level shows full height even if its geometry has no articulated knees or feet.', 'editor_images': evidence, 'location_role_instruction': 'Bind the location @imageN to spatial relationships and recognizable materials in the view established by @image1. Keep the source focus, background softness and frame edges.', 'design_roster': author_roster, 'canvas_size': canvas_size, **({'source_entity_projection_support': rendered['entity_projection_support'], 'projection_support_instruction': 'Use actual frame-1 entity mesh-envelope screen positions and scales as optional geometric support. Preserve both location and total envelope in both directions; do not enlarge, shrink, recenter or reveal offscreen anatomy to match a design sheet. Raw bounds outside [0,1] remain offscreen. These are projected mesh bounding corners, not occlusion segmentation or proof an entity is visible; the actual source PNG governs crop, occlusion and focus and overrides a coarse bbox. Do not invent shoulder/keypoint coordinates, production facts, or an image approval from this metadata.'} if isinstance(rendered.get('entity_projection_support'), dict) else {}), 'style_evidence_roster': style_roster, 'director_reference_evidence': inputs.get('director_reference_evidence'), 'style_evidence_instruction': 'Inspect applicable viewing task, subject/background light coverage, regional color and focus. Only frames whose roster explicitly has editor_image are submitted photographic-style evidence; all others are author-only. Use declared editor_image numbers only. Transfer selected photographic relations, never source identity, pose or architecture. Actual accepted source camera remains fixed. Single frames cannot certify motion or editing.', 'opening_state': first_take.get('frame_intent', {}).get('opening'), 'subject_motion': first_take.get('cinematography', {}).get('subject_motion'), 'accepted_camera_plan': {k: v for k, v in first_take.get('cinematography', {}).items() if k in ('opening_frame', 'attention', 'camera_motion', 'subject_motion', 'facing', 'shot_size', 'camera_position')}, 'scene_spatial_read': {k: v for k, v in plan.get('scene_read', {}).items() if k in ('layout', 'openings_and_depth', 'depth_layers', 'landmarks')}, 'scene_lighting_plan': plan.get('scene_read', {}).get('lighting'), 'prior_prompt': inputs.get('user_input'), 'prior_prompt_authority': 'Infer story facts, initial state and current take content from this prior prompt. Later take actions remain later; proposed lighting words in it cannot override the mounted director. Resolve visible camera/crop/focus from the actual whitebox image.', 'revision_feedback': inputs.get('first_frame_revision_feedback'), 'failed_candidate_author_image': len(author_evidence) if failed_reference else None, 'failed_candidate_instruction': 'If a failed candidate is attached last, use it only to diagnose the observed issue. Compare it with the source and opening brief. Revise the affected photographic detail while preserving the correct framing, opening state and existing reference roles. Keep the failed image out of the output reference bindings.', 'composition_constraints': inputs.get('composition_constraints')}, ensure_ascii=False), author_evidence, system_prompt=_host_compose_system(_first_frame_authority_EDIT_AUTHORITY, inputs.get('skill_text')), model=inputs.get('prompt_rewrite_model') or ctx.prompt_rewrite_model, max_tokens=5000, temperature=0, **{'preserve_image_resolution': True, 'allow_drop_images': False} if style_frames else {})
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError('empty initial first-frame edit prompt')
        content = _first_frame_authority_parse_opening_author(prompt)
        _state_io_write_json_atomic(folder / 'opening_content_derivation.json', content)
        (folder / 'opening_content.txt').write_text(content['opening_content'].strip() + '\n', encoding='utf-8')
        prompt_path.write_text(content['opening_content'].strip() + '\n\n' + content['edit_instructions'].strip() + '\n', encoding='utf-8')
    authored = folder / 'authored_edit_prompt.txt'
    if not authored.is_file():
        authored.write_text(prompt_path.read_text(), encoding='utf-8')
    submission_frozen = any(((folder / name).is_file() for name in ('actual_edit_prompt.txt', 'submitted_edit_prompt.txt', 'real_first_frame.png'))) or bool(manifest.get('image_url')) or manifest.get('status') in ('submitting_image', 'image_prepared', 'approved', 'rejected')
    prompt = prompt_path.read_text()
    import re
    if any((int(n) > len(evidence) for n in re.findall('@image(\\d+)\\b', prompt))):
        raise ValueError('first-frame prompt refers to an analysis-only/unsubmitted scene image')
    if not submission_frozen:
        from tools.blender.delivery import with_opening_reference_roles
        resolved_prompt = with_opening_reference_roles(prompt, [entry for _, entry in identities], len(locations))
        if resolved_prompt != prompt:
            prompt_path.write_text(resolved_prompt, encoding='utf-8')
        handoff = _first_frame_authority_camera_rejection_prompt_handoff(inputs.get('first_frame_revision_feedback'))
        if handoff is not None:
            section_path = folder / 'camera_rejection_handoff.txt'
            receipt_path = folder / 'camera_rejection_handoff.json'
            current_prompt = prompt_path.read_text()
            suffix = '\n\n' + handoff['section'] + '\n'
            if receipt_path.is_file():
                receipt = json.loads(receipt_path.read_text())
                if receipt.get('camera_review_sha256') != handoff['camera_review_sha256'] or not section_path.is_file() or _fallback_sha(section_path) != handoff['section_sha256'] or (receipt.get('expected_submission_prompt_sha256') != _fallback_sha(prompt_path)):
                    raise ValueError('camera rejection handoff changed; preserve this attempt before revising')
            else:
                if handoff['section'] in current_prompt:
                    if not current_prompt.endswith(suffix):
                        raise ValueError('camera rejection observations are not a distinct terminal handoff')
                    before_prompt = current_prompt[:-len(suffix)]
                else:
                    before_prompt = current_prompt
                    prompt_path.write_text(current_prompt + suffix, encoding='utf-8')
                section_path.write_text(handoff['section'], encoding='utf-8')
                _state_io_write_json_atomic(receipt_path, {**{k: v for k, v in handoff.items() if k != 'section'}, 'section_path': str(section_path), 'author_body_path': str(authored), 'author_body_sha256': _fallback_sha(authored), 'before_mechanical_handoff_sha256': hashlib.sha256(before_prompt.encode()).hexdigest(), 'expected_submission_prompt_path': str(prompt_path), 'expected_submission_prompt_sha256': _fallback_sha(prompt_path), 'actual_provider_prompt_not_claimed': True, 'new_model_calls': 0})
    if ctx.stop_after_first_frame_prompt:
        from vol.context import FirstFramePromptReady
        manifest.update(status='prompt_ready', prompt_path=str(prompt_path), stopped_before_image_submission=True)
        _state_io_write_json_atomic(manifest_path, manifest)
        root = Path(getattr(getattr(ctx, 'film_state', None), 'run_dir', work.parent.parent))
        _state_io_write_json_atomic(root / 'first_frame_prompt_boundary.json', {'status': 'stopped', 'boundary': 'first-frame-prompt', 'shot': inputs.get('node_id'), 'prompt': str(prompt_path), 'source_canvas': str(canvas), 'image_submitted': False, 'video_submitted': False})
        raise FirstFramePromptReady(prompt_path)
    _fallback_submit_and_review_frame(inputs, ctx, folder=folder, manifest=manifest, evidence=evidence, image_model=image_model, request_size=manifest['image_request_size'], vlm_model=vlm_model)
    _fallback_finished_first_frame({'finished_first_frame': str(folder / 'real_first_frame.png')}, work)
    _stop_at_first_frame(inputs, ctx, folder)
    return str(inputs.get('user_input') or '')

def _stop_at_first_frame(inputs, ctx, folder):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    if not ctx.stop_after_first_frame:
        return
    from vol.context import FirstFrameReady
    root = Path(getattr(getattr(ctx, 'film_state', None), 'run_dir', folder.parent.parent.parent))
    frame = folder / 'real_first_frame.png'
    _state_io_write_json_atomic(root / 'first_frame_boundary.json', {'status': 'stopped', 'boundary': 'first-frame', 'shot': inputs.get('node_id'), 'image': str(frame), 'manifest': str(folder / 'manifest.json'), 'image_review': str(folder / 'image_review.json'), 'video_submitted': False})
    raise FirstFrameReady(frame)
from datetime import datetime
CONTRACT = 'whitebox-camera-director-light-v3-content-scene'
CAMERA_CHECKS = ('viewpoint', 'crop_and_subject_scale', 'occlusion_and_spatial_projection', 'focus_and_depth_of_field', 'single_view_not_sheet', 'opening_pose_and_count')
EDIT_AUTHORITY = 'Use @image1 for the camera, perspective, subject placement and scale, frame edges, opening pose, occlusion and depth-of-field separation. Preserve the visible body extent and its relationship to the ground. The subject and location belong to one camera view and share the light, exposure and color described for this shot.'

def parse_opening_author(raw):
    from tools.blender.validation import _json_response
    data = _json_response(raw)
    if any((not isinstance(data.get(k), str) or not data[k].strip() for k in ('opening_content', 'edit_instructions'))):
        raise ValueError('first-frame author must derive visible opening content and edit instructions')
    return data

def partition_designs(images, roster):
    if len(images) != len(roster):
        raise ValueError('first-frame reference roster mismatch')
    identities, locations = ([], [])
    for path, entry in zip(images, roster):
        kind = str(entry.get('kind', '')).lower()
        (locations if 'location' in kind or 'scene' in kind else identities).append((path, entry))
    return (identities, locations)

def assess_camera_review(review):
    if not isinstance(review, dict) or not isinstance(review.get('approved'), bool):
        raise ValueError('camera review requires approved boolean')
    if not isinstance(review.get('evidence'), str) or not review['evidence'].strip():
        raise ValueError('camera review requires visible evidence')
    checks = review.get('checks')
    if not isinstance(checks, dict) or set(checks) != set(CAMERA_CHECKS):
        raise ValueError('camera review requires all independent camera checks')
    for key, check in checks.items():
        if not isinstance(check, dict) or check.get('verdict') not in ('pass', 'fail', 'unverified') or any((not isinstance(check.get(k), str) or not check[k].strip() for k in ('source', 'result'))):
            raise ValueError('invalid camera evidence: ' + key)
    review['approved'] = review['approved'] and all((check['verdict'] == 'pass' for check in checks.values()))
    return review

def call_opening_review(ctx, prompt, images, *, role, receipt_base, model, max_tokens, system_prompt, expandable=True, **options):
    """Review the prepared media once, allowing one recorded output-limit expansion."""
    from models.runtime import llm_call_context
    from tools.blender.resume import REVIEW_OUTPUT_LIMIT, REVIEW_OUTPUT_TRUNCATED
    receipt = Path(str(receipt_base) + '.token_retry.json') if receipt_base else None
    def call(limit):
        return ctx.vlm(prompt, images, system_prompt=system_prompt, model=model,
                       max_tokens=limit, temperature=0, **options)
    with llm_call_context(role=role, review_assessment=True):
        if receipt and receipt.exists():
            raise RuntimeError('The opening review output expansion was already attempted')
        try:
            return call(max_tokens), False
        except RuntimeError as error:
            if not expandable or not receipt or max_tokens >= REVIEW_OUTPUT_LIMIT or str(error) != REVIEW_OUTPUT_TRUNCATED:
                raise
            expansion = min(REVIEW_OUTPUT_LIMIT, max(16000, max_tokens * 2))
            inputs = [str(p) for p in [*images, *(options.get('videos') or [])]]
            digest = hashlib.sha256(json.dumps({'prompt': prompt, 'system_prompt': system_prompt,
                'inputs': inputs, 'model': model, 'initial_tokens': max_tokens}, sort_keys=True).encode()).hexdigest()
            receipt.parent.mkdir(parents=True, exist_ok=True)
            try:
                with receipt.open('x', encoding='utf-8') as handle:
                    json.dump({'request_sha256': digest, 'max_tokens': expansion}, handle)
            except FileExistsError as exc:
                raise RuntimeError('The opening review output expansion was already attempted') from exc
            return call(expansion), True

def review_camera_preservation(ctx, candidate, source, model, raw_path=None):
    from tools.review.source import gemini_review_model
    from tools.blender.validation import _json_response
    fields = {key: {'source': 'what is visibly present in Image 2', 'result': 'what is visibly present in Image 1', 'verdict': 'pass|fail|unverified'} for key in CAMERA_CHECKS}
    prompt = 'CAMERA-ONLY FIRST-FRAME COMPARISON. Image 1 is the finished candidate; Image 2 is the accepted whitebox opening, the sole geometric/optical authority. No location plate or identity sheet is supplied: do not judge a match to them. Inspect the two actual images independently before comparing. Check viewing side, perspective/vanishing directions, frame-edge crop (including clipped vs complete head), normalized subject scale, visible floor/torso extent, foreground occlusion, and focus separation. A sharp reconstructed street where the source background is blurred fails depth of field. A wider/back-shifted camera, two background viewpoints hidden behind a subject, or copied sheet layout is a blocking failure. Normal identity/material refinement of coarse proxy silhouettes is allowed; do not demand identical proxy colors, polygon outlines or pixel equality. Before declaring tighter/wider or larger/smaller, compare normalized source/candidate subject bounding boxes and stable landmark locations (for example wheel bases, head/hand extrema, column bases and canopy/curb endpoints). State approximate coordinates and uncertainty in the corresponding source/result evidence. New windows, texture or surface articulation within the same coarse building envelope are material reconstruction, not by themselves evidence of a wider camera. A real changed projection or ground relationship still fails. Never infer a camera change only from more semantic detail. Do not infer camera preservation from prose, visual attractiveness or identity. If an essential relationship cannot be verified, mark unverified; never pass it by assumption. Do not score color, grain or finished texture here. Return JSON only, with approved boolean, evidence string, and checks exactly as follows: ' + json.dumps({'approved': False, 'evidence': 'observed comparison', 'checks': fields})
    for attempt in range(2):
        raw, expanded = call_opening_review(ctx, prompt, [str(candidate), str(source)], role='first-frame-camera-review', receipt_base=raw_path, expandable=attempt == 0, system_prompt='Judge source-camera preservation independently. A failed or unverified essential check blocks approval.', model=gemini_review_model(model), max_tokens=3200)
        if raw_path:
            Path(str(raw_path) + f'.raw_{attempt + 1 + expanded}.txt').write_text(raw)
        try:
            return assess_camera_review(_json_response(raw))
        except (ValueError, KeyError, TypeError):
            if attempt or expanded:
                raise
            prompt += '\nYour prior response had an invalid schema. Inspect the same two images, preserve your honest findings, and return the complete wrapped JSON object above, including all six checks. Prior response:\n' + raw

def camera_rejection_prompt_handoff(feedback):
    """Preserve validated independent camera-failure observations, never style data.

    This is a mechanical editor handoff, not another assessment. Explicit named
    camera reports only; malformed/approved/ambiguous feedback supplies nothing.
    Original source/result/evidence strings remain verbatim, including numbers.
    """
    import hashlib
    if not isinstance(feedback, dict):
        return None
    candidates = []
    for key in ('camera_review.json', 'camera_review'):
        raw = feedback.get(key)
        if not isinstance(raw, dict) or raw.get('approved') is not False:
            continue
        checks = raw.get('checks')
        if not isinstance(checks, dict) or set(checks) != set(CAMERA_CHECKS):
            continue
        camera_only = {'approved': False, 'evidence': raw.get('evidence'), 'checks': {name: {field: checks[name].get(field) for field in ('source', 'result', 'verdict')} for name in CAMERA_CHECKS if isinstance(checks[name], dict)}}
        try:
            camera_only = assess_camera_review(camera_only)
        except (ValueError, KeyError, TypeError):
            continue
        candidates.append((key, camera_only))
    if not candidates or any((value != candidates[0][1] for _, value in candidates[1:])):
        return None
    key, camera_only = candidates[0]
    lines = ['[READ-ONLY INDEPENDENT SOURCE-CAMERA REJECTION OBSERVATIONS]', 'Mechanical source-constraint handoff, separate from the author body; no style score or approval is supplied.', 'These past reviewer observations may be wrong or approximate. The actual @image1 source pixels ALWAYS take priority over their words/numbers. SOURCE below is the target camera projection; OLD FAILED RESULT is a counterexample, never a target to copy. Preserve the source view/crop/scale in both directions; do not change the camera, recenter, enlarge, shrink, or reveal offscreen anatomy to reproduce a prior failed result.', 'Any image numbering inside the verbatim quotations is local to the old camera review, NOT editor reference numbering. This editor still uses @image1 as the sole source-camera canvas. No failed image is added to the editor. Numbers are observations, not exact calibration or proof of image approval.', 'Independent camera evidence (verbatim):', camera_only['evidence']]
    for name in CAMERA_CHECKS:
        check = camera_only['checks'][name]
        lines.extend(['Camera check: ' + name, 'SOURCE observation (verbatim; target, subject to source pixels):', check['source'], 'OLD FAILED RESULT observation (verbatim; counterexample only):', check['result'], 'Independent check verdict (verbatim):', check['verdict']])
    lines.append('[END READ-ONLY SOURCE-CAMERA REJECTION OBSERVATIONS]')
    section = '\n'.join(lines)
    return {'version': 'verbatim-camera-rejection-handoff-v1', 'feedback_key': key, 'camera_review': camera_only, 'camera_review_sha256': hashlib.sha256(json.dumps(camera_only, sort_keys=True, ensure_ascii=False).encode()).hexdigest(), 'section': section, 'section_sha256': hashlib.sha256(section.encode()).hexdigest(), 'not_a_style_assessment': True, 'not_an_image_approval': True, 'failed_editor_image_added': False}

def resolve_opening_inputs(context: dict) -> dict:
    """Retain legacy render behavior unless the boundary is explicitly continuous.

    World-state inheritance alone also permits a reverse angle or a time skip.
    New whitebox plans therefore declare opening_transition independently. The
    selected plan is consulted after refinement, before any paid opening edit.
    """
    result = dict(context)
    fixed = result.get('follow_tail_as_first_frame') is True
    if not result.get('blender_previs') and (not fixed):
        return result
    work = Path(result['work_dir']) if result.get('work_dir') else None
    if fixed and work and (work / 'previs_final_selection.json').is_file():
        plan = json.loads((work / 'previs_plan.json').read_text())
        continuity = plan.get('continuity') or {}
        if continuity.get('opening_transition') != 'continue' or continuity.get('mode') != 'inherit' or continuity.get('source_shot_id') != result.get('follow_target_id'):
            raise ValueError('Declared follow requires a continuous opening from its actual predecessor; repair the plan or author an explicit cut')
    if not fixed and work and (work / 'previs_final_selection.json').is_file():
        plan = json.loads((work / 'previs_plan.json').read_text())
        continuity = plan.get('continuity') or {}
        if continuity.get('opening_transition') == 'continue':
            source = result.get('follow_target_id')
            if not source or continuity.get('mode') != 'inherit' or continuity.get('source_shot_id') != source:
                raise ValueError('continuous opening must inherit its declared follow predecessor')
            fixed = True
    if fixed:
        if result.get('generation_lead_in_s'):
            raise ValueError('continuous opening cannot insert a new establishing lead-in')
        tail = result.get('follow_last_frame')
        if not tail or not Path(tail).is_file() or (not Path(tail).stat().st_size):
            raise ValueError("continuous opening requires the selected predecessor's actual last frame")
        result.update(follow_tail_as_first_frame=True, previs_initial_first_frame=False)
    return result

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def approved_whitebox_reassessment(work_dir, inputs):
    from tools.review.director import assess_director_review as _maintenance_assess_director_review
    from tools.blender.review import WHITEBOX_QUALITY_CONTRACT as _previs_cinema_WHITEBOX_QUALITY_CONTRACT
    from tools.blender.review import assess_cinema_review as _previs_cinema_assess_cinema_review
    from tools.blender.review import require_accepted_source as _previs_cinema_require_accepted_source
    from tools.blender.review import whitebox_review_scope as _previs_cinema_whitebox_review_scope
    pointer = Path(work_dir) / 'approved_whitebox_reassessment.json'
    if not pointer.is_file():
        return None
    record = json.loads(pointer.read_text())
    bindings = record['bindings']
    required = [Path(work_dir) / n for n in ('whitebox_cuts.mp4', 'whitebox.blend', 'previs_plan.json', 'cuts.json', 'shot_revision_budget.json')]
    required += [Path(record[k]) for k in ('review', 'review_inputs', 'assessment', 'packet')]
    if any((str(p.resolve()) not in bindings for p in required)):
        raise ValueError('Independent whitebox review omitted required source bindings')
    if not all((Path(p).is_file() and sha(p) == h for p, h in bindings.items())):
        raise ValueError('Independent whitebox review binding changed; preserve and reassess scope')
    packet = json.loads(Path(record['packet']).read_text())
    if packet != inputs.get('director_reference_evidence'):
        raise ValueError('Independent whitebox review node rules changed')
    frozen = json.loads(Path(record['review_inputs']).read_text())
    signature = frozen.pop('signature')
    if hashlib.sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest() != signature:
        raise ValueError('Independent whitebox review request signature mismatch')
    media_hashes = {item['sha256'] for item in frozen['media']}
    if sha(Path(work_dir) / 'whitebox_cuts.mp4') not in media_hashes:
        raise ValueError('Independent whitebox review omitted the actual source video')
    for item in frozen['media']:
        if bindings.get(str(Path(item['path']).resolve())) != item['sha256']:
            raise ValueError('Independent whitebox review media omitted from authority bindings')
    from tools.blender.review import _validate_previs_review_schema
    review = json.loads(Path(record['review']).read_text())
    _validate_previs_review_schema(review)
    plan = json.loads((Path(work_dir) / 'previs_plan.json').read_text())
    scope = _previs_cinema_whitebox_review_scope(inputs)
    if scope['incoming_continuity'] and (not any((sha(inputs[key]) in media_hashes for key in ('follow_last_frame', 'follow_from_video') if inputs.get(key) and Path(inputs[key]).is_file()))):
        raise ValueError('Independent whitebox review omitted predecessor pixels')
    review = _previs_cinema_assess_cinema_review(review, plan, video_supplied=True, require_duration_review=True, require_critical_checks=True, **scope)
    review = _maintenance_assess_director_review(review, reference_evidence=packet, stage='whitebox')
    if review['decision'] != 'accept' or review['score'] < 8 or any((value is not None and value < 8 for value in review['dimensions'].values())):
        raise ValueError('Independent whitebox native strict review rejected')
    selection = json.loads(Path(record['assessment']).read_text())['selection']
    for key in ('score', 'findings', 'cinema_review', 'director_style_review'):
        if selection[key] != review[key]:
            raise ValueError('Independent whitebox selection differs from native judgment')
    selection = {**selection, 'decision': review['decision'], 'dimensions': review['dimensions'], 'quality_contract': _previs_cinema_WHITEBOX_QUALITY_CONTRACT}
    _previs_cinema_require_accepted_source(selection, plan=plan, **scope)
    return selection

def _actionable_whitebox_repair_sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def repair_record(work):
    path = Path(work) / 'actionable_source_repair.json'
    if not path.is_file():
        return None
    record = json.loads(path.read_text())
    if record.get('extra_visual_slots') != 1 or not record.get('bindings'):
        raise ValueError('Invalid bounded source execution repair')
    for name, digest in record['bindings'].items():
        if not Path(name).is_file() or _actionable_whitebox_repair_sha(name) != digest:
            raise ValueError('Bound source execution repair evidence changed')
    review = json.loads(Path(record['rejection']).read_text())
    style = review.get('director_style_review') or {}
    if review.get('decision') != 'revise' or not style.get('blocking_issues') or (not any((c.get('verdict') == 'deviates' for c in style.get('checks', [])))):
        raise ValueError('Execution repair requires a concrete native source deviation')
    return record

def begin_native_repair(work):
    """Claim the existing last revision exactly once, before native authoring."""
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    work = Path(work)
    record = repair_record(work)
    if not record or record.get('status') != 'pending':
        return False
    from tools.blender.validation import claim_revision
    from tools.blender.validation import remaining_revisions
    if remaining_revisions(work) != 1:
        raise ValueError('Source repair must spend the single existing remaining revision')
    record['revision_number'] = claim_revision(work, stage='actionable-source-camera-repair')
    record['status'] = 'authoring'
    _state_io_write_json_atomic(work / 'actionable_source_repair.json', record)
    return True

def finish_native_repair(work):
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    work = Path(work)
    record = repair_record(work)
    if not record or record.get('status') != 'authoring':
        raise ValueError('No claimed source repair to finish')
    record.update(status='authored', authored_plan_sha256=_actionable_whitebox_repair_sha(work / 'previs_plan.json'))
    _state_io_write_json_atomic(work / 'actionable_source_repair.json', record)

def extra_visual_slots(work):
    record = repair_record(work)
    if not record or record.get('status') != 'authored':
        return 0
    return 1
