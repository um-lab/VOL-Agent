"""Prompts tool implementation."""
from __future__ import annotations
from vol.paths import source_path
from pathlib import Path
import hashlib
import json
import os
import re
import time
import subprocess
import token_tracker as ct
from tools.registry import ToolContext as _host_ToolContext

def _previs_image_roster(inputs: dict, ctx: _host_ToolContext, work_dir: Path) -> tuple[list[Path], list[dict], list[dict]]:
    """Bind uploaded images to the model-selected opening and ending states."""
    from tools.generation.tool import _paths as _local_paths
    from tools.generation.tool import _paths
    from workflows.vol.tasks import _best_matching_state_key
    from tools.blender.delivery import finished_first_frame
    from tools.blender.delivery import first_frame_manifest_path
    from tools.blender.delivery import first_frame_origin
    anchor = finished_first_frame(inputs, work_dir)
    if anchor is not None:
        baseline_images, baseline_roster, _ = _previs_image_roster({**inputs, 'finished_first_frame': None, 'finished_first_frame_origin': None, 'previs_initial_first_frame': False, 'reserve_first_frame_slot': inputs.get('reserve_first_frame_slot') is True or first_frame_origin(inputs, work_dir) == 'initial_previs'}, ctx, work_dir)
        approved = json.loads(first_frame_manifest_path(inputs, work_dir).read_text())
        baseline_hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in baseline_images]
        if approved['inputs']['design_sha256'] != baseline_hashes:
            filter_work = os.environ.get('VOL_FIRST_FRAME_REF_FILTER_WORK_DIR')
            excluded = {name.strip() for name in os.environ.get('VOL_FIRST_FRAME_EXCLUDE_ENTITY_REFS', '').split(',') if name.strip()}
            if filter_work and Path(filter_work).resolve() == work_dir and excluded:
                kept = [(path, digest) for path, entry, digest in zip(baseline_images, baseline_roster, baseline_hashes) if not any((state.get('entity_id') in excluded for state in entry.get('entity_states', [])))]
                approved_paths = [str(Path(p).resolve()) for p in approved.get('design_references', [])]
                if approved_paths == [str(path.resolve()) for path, _ in kept] and approved['inputs']['design_sha256'] == [digest for _, digest in kept]:
                    baseline_hashes = [digest for _, digest in kept]
            if os.environ.get('VOL_FIRST_FRAME_PORTRAIT_CROP_CHILD') == '1':
                from PIL import Image
                from PIL import ImageChops
                for index, source in enumerate(baseline_images):
                    if source.name != 'daughter_child.png':
                        continue
                    derived = work_dir / 'derived_references' / 'daughter_child_portrait.png'
                    if not derived.is_file():
                        raise ValueError('approved child portrait reference is missing')
                    with Image.open(source) as full, Image.open(derived) as portrait:
                        expected = full.crop((full.width * 2 // 3, 0, full.width, full.height))
                        if expected.size != portrait.size or ImageChops.difference(expected.convert('RGB'), portrait.convert('RGB')).getbbox():
                            raise ValueError('approved child portrait no longer matches original board')
                    baseline_hashes[index] = hashlib.sha256(derived.read_bytes()).hexdigest()
                    break
            if approved['inputs']['design_sha256'] != baseline_hashes:
                raise ValueError('opening-anchor design references changed after image approval')
    characters = list(dict.fromkeys(_local_paths(inputs.get('references'), ctx)))
    locations = [path for path in dict.fromkeys(_local_paths(inputs.get('location_references'), ctx)) if path not in characters]
    memories = [path for path in dict.fromkeys(_local_paths(inputs.get('memory_references'), ctx)) if path not in characters and path not in locations]
    memory_path = work_dir / 'shot_memory.json'
    shot_memory = json.loads(memory_path.read_text(encoding='utf-8')) if memory_path.is_file() else {}
    entities = {entity.id: entity for entity in inputs['film'].entities}
    selected = {str(Path(item['image'])): item for item in inputs.get('entity_reference_bindings') or [] if item.get('image')}
    transitions = []
    for binding in shot_memory.get('entity_bindings') or []:
        entity = entities.get(binding.get('entity_id'))
        if entity is None:
            continue
        refs = entity.state_references or {}
        start = binding.get('appearance_state_start')
        end = binding.get('appearance_state_end')

        def state_image(label):
            key = label if label in refs else _best_matching_state_key(keys=list(refs), state_reference_desc=entity.state_reference_desc or {}, states=entity.states or {}, state_text=str(label or ''))
            return Path(refs[key]) if key in refs else None
        start_path = state_image(start)
        end_path = state_image(end)
        current = [path for path in characters if selected.get(str(path), {}).get('entity_id') == entity.id]
        if start_path and start_path.is_file():
            if current:
                characters[characters.index(current[0])] = start_path
            elif start_path not in characters:
                characters.append(start_path)
        if end_path and end_path.is_file() and (end_path not in characters):
            transitions.append(end_path)
    characters = list(dict.fromkeys(characters))
    follow_frame = inputs.get('follow_last_frame')
    prior_tail = Path(follow_frame) if follow_frame and shot_memory.get('continuity', {}).get('mode') in ('inherit', 'ellipsis') and Path(follow_frame).is_file() else None
    temporal_refs = [prior_tail] if prior_tail is not None else []
    images = list(dict.fromkeys(characters + locations + temporal_refs + transitions + memories))
    if anchor is not None:
        images = [anchor] + [p for p in images if p != anchor]
    tail_is_opening = inputs.get('follow_tail_as_first_frame') is True
    if tail_is_opening:
        if prior_tail is None or shot_memory.get('continuity', {}).get('mode') != 'inherit':
            raise ValueError('Continuous opening requires an inherited selected predecessor tail')
        if anchor is not None and anchor != prior_tail:
            raise ValueError('Continuous follow must use the previous tail, not a new opening image')
        images = [prior_tail] + [p for p in images if p != prior_tail]
    uploaded = images
    roster = []
    for index, path in enumerate(uploaded, 1):
        matches = [{'entity_id': entity.id, 'state': state} for entity in entities.values() for state, image_path in (entity.state_references or {}).items() if Path(image_path) == path]
        if not matches and str(path) in selected:
            matches = [{'entity_id': selected[str(path)].get('entity_id'), 'state': selected[str(path)].get('state')}]
        roster.append({'label': f'<Picture {index}>', 'kind': "actual first frame of [Shot 1], reused unchanged from the preceding selected video's last frame; preserve its opening composition, identity, prop state and action phase, continuing immediately; image reference, not verified backend hard frame lock" if tail_is_opening and path == prior_tail else 'finished opening-frame appearance and composition anchor; continue its finished surfaces through the whitebox camera path; reference input, not verified hard frame lock' if path == anchor else 'character state reference' if path in characters + transitions else 'location reference image; inspect its actual pixels to determine whether it is a full plate or crop' if path in locations else 'previous finalized shot tail frame' if path in temporal_refs else 'memory reference', 'entity_states': matches, 'file': path.name})
    return (uploaded, roster, shot_memory.get('entity_bindings') or [])

def _h3_upload_roster(inputs: dict, ctx: _host_ToolContext, work_dir: Path) -> tuple[list[Path], list[dict], list[dict]]:
    """Keep separate original images in their declared upload order."""
    return _previs_image_roster(inputs, ctx, work_dir)

def _h3_prompt_evidence_frames(work_dir: Path, whitebox: Path, plan: dict) -> list[tuple[Path, str]]:
    """Sample each actual camera take for the H3 prompt-writing VLM."""
    from tools.registry import _ready as _host_ready
    cuts_path = work_dir / 'cuts.json'
    if not cuts_path.is_file():
        return []
    cuts = json.loads(cuts_path.read_text(encoding='utf-8'))
    fps = int(plan.get('fps', 24))
    output_dir = work_dir / 'h3_prompt_frames'
    output_dir.mkdir(exist_ok=True)
    samples = []
    for cut in cuts:
        first, last = (int(cut['start_frame']), int(cut['end_frame']))
        for frame in dict.fromkeys((first, (first + last) // 2, last)):
            target = output_dir / f'frame_{frame:05d}.png'
            if not target.is_file() or target.stat().st_mtime < whitebox.stat().st_mtime:
                subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-ss', f'{(frame - 1) / fps:.6f}', '-i', str(whitebox), '-frames:v', '1', str(target)], check=True, capture_output=True)
            if not _host_ready(target):
                raise RuntimeError(f'failed to sample H3 prompt frame {frame}')
            samples.append((target, f"whitebox {cut['shot']} at {(frame - 1) / fps:.2f}s"))
    return samples

def _finalize_h3_prompt(inputs: dict, ctx: _host_ToolContext, planning_prompt: str) -> str:
    """Finalize a whitebox shot using the mounted H3 Ref2VA writing skill."""
    from tools.blender.continuity import _shot_context as _local_shot_context
    from tools.blender.review import _previs_camera_motion_facts as _local_previs_camera_motion_facts
    from tools.blender.validation import _digest as _local_digest
    from tools.blender.validation import _record_previs_usage as _local_record_previs_usage
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import _ready as _host_ready
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.generation.reference import normalize_phase_ranges
    from tools.authoring.prompts import PROVIDER_TAIL_CONTRACT
    _, _, scene_dir, work_dir = _local_shot_context(inputs, ctx)
    stored_planning_prompt = (work_dir / 'previs_planning_prompt.txt').read_text(encoding='utf-8').strip()
    if not inputs.get('review_candidate') and stored_planning_prompt != planning_prompt.strip():
        # On resume a rewritten prompt can be regenerated while the rendered
        # whitebox is reused. Bind to the prompt that actually produced it.
        print('[previs] reused whitebox planning prompt differs from the current draft; using the stored one', flush=True)
        planning_prompt = stored_planning_prompt
    whitebox = work_dir / 'whitebox_cuts.mp4'
    if not _host_ready(whitebox):
        raise FileNotFoundError(f'finished whitebox video missing: {whitebox}')
    plan = json.loads((work_dir / 'previs_plan.json').read_text(encoding='utf-8'))
    duration = sum((float(shot['duration_s']) for shot in plan['shots']))
    selection_path = work_dir / 'previs_final_selection.json'
    selection = json.loads(selection_path.read_text(encoding='utf-8')) if selection_path.is_file() else {}
    image_refs, roster, entity_states = _h3_upload_roster(inputs, ctx, work_dir)
    evidence_frames = _h3_prompt_evidence_frames(work_dir, whitebox, plan)
    evidence_images = [*image_refs, *(path for path, _ in evidence_frames)]
    image_order = [f"{item['label']}: {item['kind']}" for item in roster] + [label for _, label in evidence_frames]
    from vol.context import author_evidence
    source_media, source_context = author_evidence(inputs, 'prompt')
    for item in source_media:
        path = Path(item)
        if path not in evidence_images:
            evidence_images.append(path)
            image_order.append('DIRECTOR SOURCE EVIDENCE ONLY, not a transmitted <Picture N>: ' + path.name)
    model = inputs.get('prompt_rewrite_model') or ctx.prompt_rewrite_model
    system = _host_compose_system(f"Finalize the supplied internal VOL film plan as a MiniMax-H3 Ref2VA upload prompt. Return ONLY the official six-section prompt in English. The transmitted video is <Video 1>; the transmitted images are <Picture N> in the given upload order. Select the actual task types: whitebox camera/cut/rhythm guidance normally uses reference generation; add keyframe completion for an actual supplied concrete frame anchor. Use video editing only for a direct source transformation and explicitly identify the edited source in its summary. In subject_definitions account for EVERY uploaded image by its supplied role: cite design-only images inside the corresponding Subject definition, with no standalone Picture entry. Give actual first/key/last/composition or storyboard anchors their own Picture entry with mapped shots and role. Previous-shot tail/memory images supply continuity unless explicitly assigned a target-frame role. A mention only in retention_analysis does not define a reference. Carry a real first-frame anchor into its shot opening. The later whitebox evidence stills are inspection evidence only: never assign them Picture numbers. Preserve the beat, identities, actual camera takes and cut times. Use the measured camera facts, sampled whitebox frames, and review as evidence. The whitebox is a staging and camera guide; its muted proxy identification colors are diagnostic, not target costume/object colors or a grading reference: retain valid camera framing, position, path and movement timing, broad subject routes, spatial anchors and cuts. For each take, carry forward the opening crop and the lower and upper frame boundaries around the decisive action. Explain which screen relationship communicates speed or tension: subject travel against a fixed feature, foreground and background passing the held subject, or another visibly demonstrated relationship. For each cut, preserve the visible outgoing action, the incoming point of attention and the carried direction or landmark. Use location images for textures, architecture and depth within the planned coverage; their overview scale does not define the shot. The beat controls performance and event windows; recreate gait, joint motion, weight transfer and contact instead of copying proxy poses or speed curves. Preserve approved preparation/contact/reaction/settling rhythm and meaningful stillness or moving holds. Continue an ongoing action without a new anticipation or zero-speed restart at a cut. {PROVIDER_TAIL_CONTRACT} Render a complete photographed world. The uploaded images supply identity, physical material and architecture according to their roles. With a mounted director, its evidenced photography governs light/color, camera aesthetics and material rendering. An approved opening image carries that look only after director-style verification; a conflicting scene/design image is not an exposure or grading authority. Do not reduce regional color/contrast or temporal texture to generic natural daylight and ordinary background blur. Treat multiple design views as one identity or place, without describing the sheet layout in the film. A separate character design governs face, costume and accessories; incidental people in a location image supply none of those traits. Define each Subject with a declarative 'is' line, then use its <Subject N> tag for later actor actions and body parts, including sounds; do not switch to proper names or role aliases. In detailed_description use one [Shot N] per real take; Shot 1 has no timestamp and each later header starts [Shot N] At MM:SS.mmm, with its real cut time. Use connected action prose and actual event/cut timing where useful. Do not require decimal-second phase lines or invent cuts from action phases. Keep source defects and quality-gate findings in VOL's review record. Extra DIRECTOR SOURCE EVIDENCE images are inspection references for the current take's evidenced photography/narrative relations. They are not transmitted to the video model and must never acquire <Picture N> tags or import source identities, night setting or plot. Apply the actual current-node revision bindings to shot design and action/camera prose; do not merely repeat skill names or pretend final success. Omit file metadata, frame arithmetic and evidence commentary from the rendering prompt.", inputs.get('skill_text'))
    user = json.dumps({'planning_prompt': planning_prompt, 'whitebox_reference': '<Video 1>: locked camera path, staging trajectories and cuts', 'uploaded_images': roster, 'image_order': image_order, 'entity_descriptions': {entity.id: {'description': entity.description, 'states': entity.states} for entity in inputs['film'].entities if any((match.get('entity_id') == entity.id for item in roster for match in item.get('entity_states', [])))}, 'entity_state_transitions': entity_states, 'whitebox_shots': plan['shots'], 'scene_understanding': json.loads((scene_dir / 'scene_understanding.json').read_text(encoding='utf-8')) if (scene_dir / 'scene_understanding.json').is_file() else None, 'whitebox_review': {'status': selection.get('status'), 'findings': selection.get('findings')}, 'measured_camera_motion': _local_previs_camera_motion_facts(plan), 'target_duration_s': duration, 'director_source_context': source_context, 'director_reference_evidence': inputs.get('director_reference_evidence'), 'director_revision_bindings': inputs.get('director_revision_bindings'), 'director_handoff_sources': inputs.get('director_handoff_sources')}, ensure_ascii=False)
    fingerprint = _local_digest({'user': user, 'system': system, 'whitebox_sha256': hashlib.sha256(whitebox.read_bytes()).hexdigest(), 'images': [hashlib.sha256(path.read_bytes()).hexdigest() for path in image_refs], 'author_evidence_images': [hashlib.sha256(path.read_bytes()).hexdigest() for path in evidence_images], 'model': model})
    final_path = work_dir / 'final_video_prompt.txt'
    source_path = work_dir / 'final_video_prompt.source.json'
    def strip_outer_fence(value: str) -> str:
        value = value.strip()
        match = re.fullmatch('```(?:text)?\\s*\\n([\\s\\S]*?)\\n```', value, flags=re.IGNORECASE)
        return normalize_phase_ranges(match.group(1).strip() if match else value)
    if final_path.is_file() and source_path.is_file() and (json.loads(source_path.read_text(encoding='utf-8')).get('fingerprint') == fingerprint):
        cached = final_path.read_text(encoding='utf-8').strip()
        return cached
    before = ct.get_summary()
    started = time.monotonic()
    try:
        result = strip_outer_fence(ctx.vlm(user, [str(path) for path in evidence_images], system_prompt=system, model=model, max_tokens=8000, temperature=0))
    except Exception:
        _local_record_previs_usage(work_dir, stage='previs-final-prompt-h3', model=model, started=started, before=before, status='request_failed')
        raise
    _local_record_previs_usage(work_dir, stage='previs-final-prompt-h3', model=model, started=started, before=before, status='returned')
    final_path.write_text(result + '\n', encoding='utf-8')
    _state_io_write_json_atomic(source_path, {'fingerprint': fingerprint, 'prompt_format': 'minimax-h3-ref2va'})
    return result


def _tool_previs_finalize_prompt(inputs: dict, ctx: _host_ToolContext) -> str:
    """Bind the finished whitebox video to a coherent generation prompt."""
    from tools.generation.tool import _paths as _local_paths
    from tools.blender.continuity import _shot_context as _local_shot_context
    from tools.blender.review import _previs_camera_motion_facts as _local_previs_camera_motion_facts
    from tools.blender.validation import _digest as _local_digest
    from tools.blender.validation import _record_previs_usage as _local_record_previs_usage
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import _ready as _host_ready
    from tools.registry import _require_text as _host_require_text
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    if inputs.get('previs_initial_first_frame') or inputs.get('finished_first_frame'):
        _, _, _, work_dir = _local_shot_context(inputs, ctx)
        from tools.blender.delivery import resolve_first_frame_inputs
        inputs = resolve_first_frame_inputs(inputs, work_dir)
        if inputs.get('finished_first_frame_origin') == 'initial_previs' and inputs.get('previs_initial_first_frame') is not True:
            raise ValueError('initial previs first frame requires explicit opt-in')
        if inputs.get('previs_initial_first_frame') and inputs.get('finished_first_frame_origin') != 'initial_previs':
            raise ValueError('initial previs first frame must be approved before prompt finalization')

    planning_prompt = _host_require_text(inputs, 'user_input', 'previs-finalize-prompt')
    from models.capabilities import model_features
    if model_features(inputs.get('configured_video_model') or inputs.get('video_model') or inputs.get('model')).get('prompt_format') == 'h3':
        return _finalize_h3_prompt(inputs, ctx, planning_prompt)
    _, _, _, work_dir = _local_shot_context(inputs, ctx)
    stored_planning_prompt = (work_dir / 'previs_planning_prompt.txt').read_text(encoding='utf-8').strip()
    if not inputs.get('review_candidate') and stored_planning_prompt != planning_prompt.strip():
        # On resume a rewritten prompt can be regenerated while the rendered
        # whitebox is reused. Bind to the prompt that actually produced it.
        print('[previs] reused whitebox planning prompt differs from the current draft; using the stored one', flush=True)
        planning_prompt = stored_planning_prompt
    whitebox = work_dir / 'whitebox_cuts.mp4'
    if not _host_ready(whitebox):
        raise FileNotFoundError(f'finished whitebox video missing: {whitebox}')
    plan = json.loads((work_dir / 'previs_plan.json').read_text(encoding='utf-8'))
    selection_path = work_dir / 'previs_final_selection.json'
    selection = json.loads(selection_path.read_text(encoding='utf-8')) if selection_path.is_file() else {}
    model = inputs.get('model') or ''
    from tools.generation.reference import validate_action_timing
    duration = sum((float(s['duration_s']) for s in plan['shots']))
    system = _host_compose_system("You are finalizing a video generation prompt after its full-length whitebox reference video has been rendered. Return ONLY the final prompt. Preserve the story, identities, costumes, dialogue, sound and visual style of the planning prompt. In ACTIVE REFERENCES use one line per transmitted source in the form @video/image N for <role> - <description>. Put @video1 first: it is the full-length Blender whitebox source video. Preserve basic actions and their causal order, key blocking and relative positions, screen direction, camera path or fixed viewpoint, real cuts and timing from it. Treat timing as main event windows rather than frame-by-frame limb constraints. Re-perform motion naturally with coordinated joints, weight transfer, anticipation, contact, inertia, settling and follow-through; allow fluid local pacing within the event windows. Do not copy proxy poses, mechanical gait cycles, rigid constant-speed motion or accidental frozen poses. Preserve the approved event rhythm and reaction time; intentional stillness and supported moving holds remain valid. Continue action already underway without a new preparation or zero-speed restart. Identity and wardrobe consistency must not freeze posture. Keep causal action responses and the same world direction across reverse angles; a destination ahead of an approaching actor is normally behind a frontal camera, not behind that actor. Treat whitebox proxy geometry, placeholder appearances, materials and lighting as visualization only. Keep @image1..N assigned to the same full reference images as in the planning prompt. Respect their declared image roles and actual layouts: identity sheets may contain multiple views or partial-body crops; use only the disclosed identity/clothing features and do not invent an unseen face. A single location photo is one continuous spatial/material overview, not an assumed two-panel camera plate. Use panel roles only when explicitly declared. Render a single photographic frame at each instant, using the approved first frame for the actual opening camera and appearance. Make ACTION TIMING and camera prose agree with the actual whitebox plan. Use measured_camera_motion as a factual check: if distance to the opening actor group grows, describe retreat or reframing rather than a physical push toward that group; a changing aim may be a tilt or pan. Use whitebox_review as evidence of what the chosen video actually shows. When status is best_effort, do not claim a failed central action or obscured character is visibly demonstrated by @video1. State the video's valid camera and blocking role accurately and use the beat and image references for the intended action and set details. Each whitebox shot is one camera take; every take after the first begins with a real cut. Preserve the planning prompt's declared coverage: a single take remains continuous, and multiple takes retain their stated cuts at the same time boundaries. Never introduce or remove a cut while finalizing. Do not put Blender/world coordinates, numeric camera positions, scene object IDs or whitebox shot IDs into the generation prompt; translate them into ordinary cinematic camera language. Keep ACTION TIMING as contiguous decimal-second ranges from 0.0s to the target duration; preserve real cuts, and do not use equal-length phases as a template.", inputs.get('skill_text'))
    fingerprint = _local_digest({'planning_prompt': planning_prompt, 'plan': plan, 'whitebox_review': {'status': selection.get('status'), 'findings': selection.get('findings')}, 'whitebox_sha256': hashlib.sha256(whitebox.read_bytes()).hexdigest(), 'system': system, 'model': model})
    final_path = work_dir / 'final_video_prompt.txt'
    source_path = work_dir / 'final_video_prompt.source.json'
    from tools.generation.tool import _paths
    character_refs = list(dict.fromkeys(_local_paths(inputs.get('references'), ctx)))
    location_refs = [p for p in dict.fromkeys(_local_paths(inputs.get('location_references'), ctx)) if p not in character_refs]
    memory_refs = [p for p in dict.fromkeys(_local_paths(inputs.get('memory_references'), ctx)) if p not in character_refs and p not in location_refs]
    image_refs = character_refs + location_refs + memory_refs

    def explicit_whitebox_reference(value: str) -> str:
        boundaries = []
        elapsed = 0.0
        for planned_take in plan['shots']:
            elapsed += float(planned_take['duration_s'])
            boundaries.append(elapsed)
        if len(boundaries) == 1:
            camera = plan['shots'][0].get('camera')
            camera_kind = ''
            if camera is not None:
                held = camera['start'] == camera['end'] and camera['target_start'] == camera['target_end']
                camera_kind = 'held-camera ' if held else 'moving-camera '
            coverage = f'One continuous {duration:g}s {camera_kind}take; use the rendered camera viewpoint and visible actor paths and changes within that take.'
        else:
            cuts = ', '.join((f'{second:g}s' for second in boundaries[:-1]))
            coverage = f"{len(boundaries)} camera takes with actual hard cuts at {cuts}; follow each take's viewpoint and action phase."
        video_line = f'@video1 for motion and camera reference - the full-length Blender whitebox MP4 source video. {coverage} Preserve basic actions and their causal order, key placements, broad actor paths, relative positions, screen direction, camera movement or fixed viewpoint, real cut boundaries and main event windows. Re-perform movement with natural anatomy, coordinated joints, weight transfer, anticipation, contact, inertia, settling and follow-through. Allow fluid local pacing within the event windows; do not copy proxy limb poses, mechanical gait cycles, rigid constant-speed motion or accidental frozen poses frame by frame. Preserve its approved preparation, contact, reaction and settling rhythm; meaningful stillness or moving holds remain; continue ongoing action without restarting at a cut. The proxy figures, rough geometry, materials and lighting are visualization; take final identities, set appearance and light from the image references and scene description.'
        head, marker, tail = value.partition('ACTIVE REFERENCES')
        if not marker:
            planning_active = planning_prompt.partition('ACTIVE REFERENCES')[2]
            planning_active = planning_active.partition('ACTION TIMING')[0].strip()
            image_lines = [f'@image{i} for location reference - {path.stem}: TWO-PANEL plate of one location. LEFT gives cinematic eye-level camera grammar and light; RIGHT gives layout, furnishings and materials.' if path in location_refs else f'@image{i} for character reference - {path.stem}: THREE-PANEL sheet of one person. LEFT gives front clothing and silhouette; MIDDLE gives back clothing; RIGHT gives face and hair.' for i, path in enumerate(image_refs, 1)]
            references = planning_active if planning_active else '\n'.join(image_lines)
            return 'ACTIVE REFERENCES\n' + video_line + '\n' + references + '\n\nACTION TIMING\n' + value
        active, end_marker, remainder = tail.partition('ACTION TIMING')
        if re.search('(?m)^\\s*@video1\\b', active):
            active = re.sub('(?m)^\\s*@video1[^\\n]*', video_line, active, count=1)
        else:
            active = '\n' + video_line + '\n' + active
        return head + marker + '\n' + active.lstrip('\n') + end_marker + remainder
    from tools.generation.reference import is_h3_reference_prompt
    if final_path.is_file() and source_path.is_file() and (json.loads(source_path.read_text()).get('fingerprint') == fingerprint):
        cached = explicit_whitebox_reference(final_path.read_text(encoding='utf-8').strip())
        if not is_h3_reference_prompt(cached):
            validate_action_timing(cached, duration)
            final_path.write_text(cached + '\n', encoding='utf-8')
            return cached
    user = json.dumps({'planning_prompt': planning_prompt, 'whitebox_reference': '@video1: full-length whitebox MP4', 'whitebox_shots': plan['shots'], 'whitebox_review': {'status': selection.get('status'), 'findings': selection.get('findings')}, 'measured_camera_motion': _local_previs_camera_motion_facts(plan)}, ensure_ascii=False)
    before = ct.get_summary()
    started = time.monotonic()
    try:
        final_prompt = ctx.llm(system, user, model=model, max_tokens=6000).strip()
    except Exception:
        _local_record_previs_usage(work_dir, stage='previs-final-prompt', model=model, started=started, before=before, status='request_failed')
        raise
    _local_record_previs_usage(work_dir, stage='previs-final-prompt', model=model, started=started, before=before, status='returned')
    final_prompt = explicit_whitebox_reference(final_prompt)
    if is_h3_reference_prompt(final_prompt):
        repair_user = user + '\n\nPrevious draft:\n' + final_prompt + '\n\nRewrite in the requested ACTIVE REFERENCES and ACTION TIMING format. Do not use H3 headings such as subject_definitions or H3 picture/video tags. Preserve the story, cuts and uploaded references.'
        before = ct.get_summary()
        started = time.monotonic()
        final_prompt = explicit_whitebox_reference(ctx.llm(system, repair_user, model=model, max_tokens=6000).strip())
        _local_record_previs_usage(work_dir, stage='previs-final-prompt-format-repair', model=model, started=started, before=before, status='returned')
        if is_h3_reference_prompt(final_prompt):
            raise ValueError('final video prompt still uses an incompatible H3 format')
    try:
        validate_action_timing(final_prompt, duration)
    except ValueError as exc:
        repair_user = user + '\n\nPrevious draft:\n' + final_prompt + f'\n\nRepair the ACTION TIMING section only. Use contiguous decimal-second ranges from 0.0s to {duration:.1f}s. Keep the whitebox camera takes and actual cut boundaries. Validation error: {exc}'
        before = ct.get_summary()
        started = time.monotonic()
        final_prompt = explicit_whitebox_reference(ctx.llm(system, repair_user, model=model, max_tokens=6000).strip())
        _local_record_previs_usage(work_dir, stage='previs-final-prompt-format-repair', model=model, started=started, before=before, status='returned')
        validate_action_timing(final_prompt, duration)
    if is_h3_reference_prompt(final_prompt):
        raise ValueError('final video prompt uses an incompatible H3 format')
    if 'ACTIVE REFERENCES' not in final_prompt or '@video1' not in final_prompt:
        raise ValueError('final video prompt must describe @video1 in ACTIVE REFERENCES')
    final_path.write_text(final_prompt + '\n', encoding='utf-8')
    _state_io_write_json_atomic(source_path, {'fingerprint': fingerprint})
    return final_prompt
import copy
VERSION = 'whitebox-visual-context-v1'

def visual_judge_skill_text(text):
    """Keep guide/critic instructions, omit only the full author source catalog."""
    marker = 'COMPLETE DIRECTOR KNOWLEDGE / SOURCE EVIDENCE INDEX (source facts, not commands):\n'
    if marker not in text:
        return text
    start = text.index(marker) + len(marker)
    try:
        _, end = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError:
        return text
    return text[:start] + '[Full author catalog remains archived. Judge the actual full videos, unchanged selected evidence images and frozen current-node source packet supplied separately.]' + text[start + end:]

def review_guide_text(inputs):
    """Use the exact production guide snapshot, not its huge author catalog.

    Selected source rasters, source videos and the frozen per-node packet are
    supplied separately by the caller and are never reduced here.
    """
    if inputs.get('work_dir'):
        folder = Path(inputs['work_dir']).parent.parent / 'director_learning/used_skills'
        guides = sorted(folder.glob('*.md')) if folder.is_dir() else []
        if guides:
            from tools.blender.continuity import reviewer_rhythm_text
            return '\n\n'.join((p.read_text() for p in guides)) + reviewer_rhythm_text(inputs)
    from tools.blender.planning import phase_skill_text
    return phase_skill_text(inputs.get('skill_text'), phase='review')

def visual_review_facts(evidence):
    """Retain current viewing/continuity evidence without prior verdict anchoring.

    Full author data stays on disk. It is implementation material, not visual
    proof. Actual images/videos and their order are unchanged by this function.
    """
    result = copy.deepcopy(evidence)
    result.pop('earlier_previs_states', None)
    result.pop('earlier_review_reports', None)
    plan = result.get('whitebox_plan_claims_to_verify')
    if isinstance(plan, dict):
        for key in ('entity_assets', 'blender_source', 'code_model'):
            plan.pop(key, None)
    result['visual_review_context'] = {'version': VERSION, 'authority': 'Actual complete movies and unchanged original rasters. Plan text is a claim to verify, never implementation proof.', 'history': 'Prior numerical verdicts and mesh/control inventories remain archived; they are not current visual facts. Current story, per-take design, world-state continuity, follow image, source packet and every visual input remain.', 'stage': 'Judge actual camera-relative motion, crop, occlusion, action phase and cut/hold. Fixed daytime and neutral proxy appearance are not source defects. Real geometric/camera/continuity defects still reject.'}
    return result

def review_response_contract(plan, inputs, *, evidence_limits=None):
    """Repeat the existing nested requirements after long visual evidence."""
    from tools.blender.review import critical_check_windows as _previs_cinema_critical_check_windows
    from tools.blender.review import whitebox_review_scope as _previs_cinema_whitebox_review_scope
    start = 0.0
    windows = []
    for take in plan['shots']:
        end = start + float(take['duration_s'])
        windows.append({'id': take['id'], 'absolute_interval_s': [start, end]})
        start = end
    text = '\nFINAL COMPLETE WHITEBOX RESPONSE CONTRACT (schema reminder, never a score or verdict):\nReturn a single complete JSON object containing decision, score, flat dimensions,\nscene_comparison, findings, revision_prompt, cinema_review and, when mounted,\ndirector_style_review. A short generic accept/score is incomplete.\ncinema_review MUST contain score, blocking_issues, exact supplied evidence_limits,\nand takes in the declared order below. EVERY take MUST contain id, at_s (at least\ntwo distinct absolute clip times), framing, attention, movement, cut_and_sound\n(mark unrendered audio planned/unverified), AND the NESTED object duration_review:\n{"first_read_s":"numeric absolute clip time inside this take",\n "continuation_basis":"actual observed function, defect or evidence limit",\n "verdict":"justified|redundant|unverified"}.\nThe duration_review object belongs INSIDE EACH take, not at the top level.\nDo not invent an earlier cut to fill the schema; an untested alternative can be\nomitted. Do not fill placeholders or copy a prior grade. Actual pixels, full video,\nstage limits and unchanged strict thresholds govern every judgment.\nEXACT TAKE ORDER AND ABSOLUTE WINDOWS\n'
    text += json.dumps(windows, ensure_ascii=False)
    check_rows = []
    scope = _previs_cinema_whitebox_review_scope(inputs)
    checks = _previs_cinema_critical_check_windows(plan['shots'], camera_checks=True, focus_takes=scope['focus_takes'], incoming_continuity=scope['incoming_continuity'])
    for (take_id, kind), (start, end, cut) in checks.items():
        row = {'take_id': take_id, 'kind': kind, 'evidence_window_s': [start, end]}
        if cut is not None:
            row['cut_s'] = cut
        check_rows.append(row)
    text += '\nEXACT ROWS FOR cinema_review.critical_checks (array under cinema_review): Return every listed take_id and kind, including continuity covered in cut_and_sound. Each row has take_id, kind, at_s (two absolute clip times in the window, one on each side for a cut), verdict (pass|fail|unverified), and observed evidence.\n' + json.dumps(check_rows, ensure_ascii=False)
    if evidence_limits is not None:
        text += '\nEXACT cinema_review.evidence_limits (input media facts; copy this mapping unchanged, not a proposed judgment):\n' + json.dumps(evidence_limits, ensure_ascii=False)
    text += '\nAcceptance requires overall and cinema score, shot_grammar and timing >=7, and pass on all listed essential checks. An incoming_continuity row also needs memory_follow >=7 and actual predecessor pixels. Do not return accept alongside below-threshold scores. A low score needs actual in-stage defects or uncertainty; do not deduct neutral proxy appearance or unrendered final film work. An unresolved real source/camera/cut/continuity defect still rejects; no approval is requested.'
    if scope['lighting_required']:
        text += '\nAuthored lighting is assessed for readability and requires a lighting score of at least 7.'
    packet = inputs.get('director_reference_evidence') or {}
    if packet.get('rules'):
        text += '\nStrict source review also requires director_style_review.score,\nscore_rationale, checks, blocking_issues, deferred_to_film, and independent\nreference_match/implementation_consistency objects with approved and evidence.\nFor EVERY exact rule ID below, checks must contain rule_id, rule, source_anchor_id\nor source_anchor_ids, reference_observation, candidate_observation,\ncandidate_locator, difference, evidence, applicability_reason and verdict\n(conforms|deviates|unverified|not_applicable). Unknown applicable core evidence\ncannot pass. Do not turn an out-of-stage requirement into an artificial defect.\nEXACT RULE IDS\n' + json.dumps([r['id'] for r in packet['rules']])
    return text


def _tool_previs_finalize_take_prompts(inputs: dict, ctx: _host_ToolContext) -> str:
    """Ask the mounted H3 skill to write one source-bound prompt per real take."""
    from tools.generation.tool import _paths as _local_paths
    from tools.blender.continuity import _shot_context as _local_shot_context
    from tools.blender.validation import _digest as _local_digest
    from tools.blender.validation import _record_previs_usage as _local_record_previs_usage
    from tools.registry import _compose_system as _host_compose_system
    from tools.registry import _require_text as _host_require_text
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from tools.blender.review import require_accepted_source as _previs_cinema_require_accepted_source
    from tools.generation.reference import normalize_phase_ranges
    if inputs.get('previs_initial_first_frame') or inputs.get('finished_first_frame_origin') == 'initial_previs':
        raise ValueError('initial first-frame strategy requires the whole-shot H3 route')
    final_prompt = _host_require_text(inputs, 'user_input', 'previs-finalize-take-prompts')
    _, _, scene_dir, work_dir = _local_shot_context(inputs, ctx)
    if final_prompt.strip() != (work_dir / 'final_video_prompt.txt').read_text(encoding='utf-8').strip():
        raise ValueError('takewise prompts require the saved whole-shot final prompt')
    from models.capabilities import model_features
    if not model_features(inputs.get('configured_video_model') or inputs.get('video_model') or inputs.get('model'),kind='video').get('takewise'):
        raise ValueError('Configured model does not support takewise prompt delivery')
    selection = json.loads((work_dir / 'previs_final_selection.json').read_text())
    _previs_cinema_require_accepted_source(selection)
    cuts = json.loads((work_dir / 'cuts.json').read_text(encoding='utf-8'))
    plan = json.loads((work_dir / 'previs_plan.json').read_text(encoding='utf-8'))
    if len(cuts) != len(plan['shots']) or len(cuts) < 2:
        raise ValueError('takewise mode requires matching multiple real camera takes')
    from tools.generation.reference import validate_takewise_durations
    from tools.generation.reference import takewise_directory
    validate_takewise_durations(str(inputs.get('model') or '').lower(), cuts, float(plan.get('fps', 24)))
    whitebox = work_dir / 'whitebox_cuts.mp4'
    frames = _h3_prompt_evidence_frames(work_dir, whitebox, plan)
    custom_refs = inputs.get('take_image_references')
    if custom_refs is not None and (not isinstance(custom_refs, list) or len(custom_refs) != len(cuts)):
        raise ValueError('take_image_references must list uploaded images for every take')
    default_images, default_roster, _ = _h3_upload_roster(inputs, ctx, work_dir)
    model = inputs.get('prompt_rewrite_model') or ctx.prompt_rewrite_model
    scene_memory_path = scene_dir / 'scene_understanding.json'
    scene_memory = json.loads(scene_memory_path.read_text(encoding='utf-8')) if scene_memory_path.is_file() else None
    take_dir = takewise_directory(inputs, work_dir)
    take_dir.mkdir(parents=True, exist_ok=True)
    if (take_dir / 'generation.request.json').is_file():
        if not (take_dir / 'manifest.json').is_file():
            raise RuntimeError('Frozen takewise delivery has no prompt manifest; restore it before resuming')
        return final_prompt
    records = []
    for index, (cut, shot) in enumerate(zip(cuts, plan['shots'])):
        duration = (int(cut['end_frame']) - int(cut['start_frame']) + 1) / float(plan.get('fps', 24))
        if custom_refs is None:
            images, roster = (default_images, default_roster)
        else:
            from tools.generation.tool import _paths
            requested = custom_refs[index]
            if not isinstance(requested, list):
                raise ValueError('each take_image_references entry must be an image list')
            images = _local_paths(requested, ctx)
            if not images or len(images) != len(requested):
                raise FileNotFoundError('takewise image reference missing')
            roster = [{'label': f'<Picture {n}>', 'kind': 'reference image; inspect actual pixels and role', 'file': path.name} for n, path in enumerate(images, 1)]
        first, last = (int(cut['start_frame']), int(cut['end_frame']))
        own_frames = [(path, label) for path, label in frames if any((path.name == f'frame_{frame:05d}.png' for frame in (first, (first + last) // 2, last)))]
        adjacent = [item for item in frames if item not in own_frames]
        system = _host_compose_system('Write ONLY the official six-section English MiniMax-H3 Ref2VA prompt for this one camera take. <Video 1> is the uploaded take-local whitebox interval. <Picture N> labels follow the take-local image order. Use the actual task-type combination: reference generation for structural/design guidance, plus keyframe completion for an actual supplied target-frame anchor. Direct source transformation alone warrants video editing and an edited-source summary. Cite design-only Picture sources within Subject definitions; standalone Pictures describe actual concrete-frame/composition or storyboard anchors and their mapped shot. Begin from a real first-frame anchor in the shot passage. Use one [Shot 1] with connected action prose; add local event times only when useful. Describe every visible subject and set layer as a completed photographed world from the opening frame. Retain valid whitebox camera position/path/timing, framing, broad subject routes and spatial anchors; recreate continuous performance and ground contact from the beat within its event windows, without copying proxy poses or speed curves. Retain approved preparation, contact, reaction, settling and meaningful holds; do not restart an ongoing action or reset its speed at the cut. Use adjacent take frames to preserve identity, geography and action state across the actual cut; their frames are context, not extra uploaded H3 references. Character designs govern face and wardrobe; do not borrow costume from incidental people in a location image. Use <Subject N> tags for later actor actions, body parts and sounds, rather than proper names or untagged roles. Keep the prompt compact and spatially concrete; omit file metadata and evidence commentary.', inputs.get('skill_text'))
        user = json.dumps({'whole_shot_prompt': final_prompt, 'take_index': index + 1, 'take_count': len(cuts), 'take_duration_s': duration, 'current_take': shot, 'current_cut': cut, 'uploaded_images': roster, 'frame_labels': [label for _, label in own_frames + adjacent], 'scene_memory': scene_memory, 'whitebox_review': selection}, ensure_ascii=False)
        if inputs.get('last_critic_report'):
            user = json.dumps({**json.loads(user), 'last_critic_report': inputs['last_critic_report']}, ensure_ascii=False)
        if inputs.get('repair_intent'):
            user = json.dumps({**json.loads(user), 'repair_intent': inputs['repair_intent']}, ensure_ascii=False)
        signature = _local_digest({'user': user, 'system': system, 'model': model, 'video': hashlib.sha256(whitebox.read_bytes()).hexdigest(), 'images': [hashlib.sha256(p.read_bytes()).hexdigest() for p in images]})
        path = take_dir / f'take_{index + 1:02d}_prompt.txt'
        source = path.with_suffix('.source.json')
        if path.is_file() and source.is_file() and (json.loads(source.read_text()).get('fingerprint') == signature):
            prompt = path.read_text(encoding='utf-8').strip()
        else:
            before = ct.get_summary()
            started = time.monotonic()
            prompt = normalize_phase_ranges(ctx.vlm(user, [str(p) for p in images] + [str(p) for p, _ in own_frames + adjacent], system_prompt=system, model=model, max_tokens=6000, temperature=0).strip())
            _local_record_previs_usage(take_dir, stage=f'previs-h3-take-{index + 1}-prompt', model=model, started=started, before=before, status='returned')
        path.write_text(prompt + '\n', encoding='utf-8')
        _state_io_write_json_atomic(source, {'fingerprint': signature})
        records.append({'take': index + 1, 'cut': cut, 'duration_s': duration, 'prompt': str(path), 'images': [str(p) for p in images], 'fingerprint': signature})
    _state_io_write_json_atomic(take_dir / 'manifest.json', {'model': model, 'takes': records})
    return final_prompt
