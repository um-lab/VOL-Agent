"""Binding tool implementation."""
from __future__ import annotations
import os as os
from tools.review.director import director_contract as _maintenance_director_contract

def actual_take_count(shot):
    """Read the structured Take graph before falling back to legacy beat prose."""
    import re as _lifecycle_re
    nested = shot.get('nested', False) if isinstance(shot, dict) else getattr(shot, 'nested', False)
    if nested:
        takes = shot.get('takes') if isinstance(shot, dict) else getattr(shot, 'takes', None)
        if not isinstance(takes, list) or not takes:
            raise ValueError('Nested director binding requires the actual authored Takes')
        return len(takes)
    beat = shot.get('beat', '') if isinstance(shot, dict) else shot.beat
    return len(set(_lifecycle_re.findall('(?i)\\bbeat[- ](\\d+)\\s*[:：]', beat))) or 1

def complete_director_contract(root, film, ctx, model, styles, *, schema_feedback=None, response_name='node_bindings'):
    from tools.director.maintenance import approved_upstream_contract as _local_approved_upstream_contract
    from tools.review.film import video_duration as _assessment_video_duration
    from tools.director.evidence import POLICY as _evidence_routing_POLICY
    from tools.director.evidence import opening_style_frames as _evidence_routing_opening_style_frames
    from tools.director.evidence import validate_routes as _evidence_routing_validate_routes
    from tools.director.binding import planning_requirements as _generation_planning_requirements
    from tools.director.binding import production_context as _generation_production_context
    from tools.director.binding import remove_inactive_opening_tags as _generation_remove_inactive_opening_tags
    from tools.director.binding import scope_nonopening_first_frame_rules as _generation_scope_nonopening_first_frame_rules
    from tools.director.binding import scoped_revision_bindings as _generation_scoped_revision_bindings
    from tools.director.binding import validate_design_assessment as _generation_validate_design_assessment
    from tools.director.binding import validate_revision_design as _generation_validate_revision_design
    from tools.director.tool import load_packages as _learning_load_packages
    from tools.model_call.tool import native_call as _learning_native_call
    from tools.director.tool import package_index as _learning_package_index
    from tools.director.tool import validate_package as _learning_validate_package
    from pathlib import Path as _lifecycle_Path
    import hashlib as _lifecycle_hashlib
    import json as _lifecycle_json
    from tools.review.director import _validate_reference_packet as _maintenance_validate_reference_packet
    from tools.review.director import director_contract as _maintenance_director_contract
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    from skills import load_skill
    root = _lifecycle_Path(root)
    used = root / 'director_learning/used_knowledge_packages.json'
    available = _lifecycle_json.loads(used.read_text())['styles'] if used.is_file() else _learning_load_packages(root)
    packages = {n: p for n, p in available.items() if n in styles}
    if not packages:
        return {}
    if len(packages) != 1:
        raise ValueError('Per-node source packets currently require one complete source guide')
    name, package = next(iter(packages.items()))
    source = package['sources'][0]
    _learning_validate_package(package)
    if _lifecycle_hashlib.sha256(load_skill(name).body.strip().encode()).hexdigest() != package.get('guide_sha256'):
        raise ValueError('Actual mounted guide differs from the frozen production knowledge package')
    if _lifecycle_hashlib.sha256(_lifecycle_Path(source['source']).read_bytes()).hexdigest() != source['source_sha256']:
        raise ValueError('Original director reference changed before production')
    if len(package['sources']) != 1:
        raise ValueError('Per-node packets cannot silently bind multiple reference timelines to one source')
    targets = _generation_planning_requirements(root, styles, packages=packages)
    design = _generation_validate_revision_design(film, targets)
    repaired = _local_approved_upstream_contract(root, film, package, design)
    if repaired is not None:
        return _generation_production_context(root, repaired)
    library = {'source_sha256': source['source_sha256'], 'catalog': package['catalog']}
    scenes = [{'id': sc.id, 'setting': sc.setting} for sc in film.scenes]
    shots = [{'id': sh.id, 'duration_s': sh.duration or film.default_duration, 'beat': sh.beat} for sh in film.all_shots()]
    prompt = _maintenance_director_contract('runtime.node_bindings.complete_director_contract.1') + '\n' + _evidence_routing_POLICY
    if targets:
        prompt += _maintenance_director_contract('runtime.node_bindings.complete_director_contract.2') + '\nPUBLISHED TARGETS\n' + _lifecycle_json.dumps(targets, ensure_ascii=False) + '\nNATIVE DESIGN\n' + _lifecycle_json.dumps(design, ensure_ascii=False)
    prompt += '\nGUIDE\n' + load_skill(name).body + '\nPACKAGE\n' + _lifecycle_json.dumps(_learning_package_index(package), ensure_ascii=False)
    prompt += '\nSCENES\n' + _lifecycle_json.dumps(scenes, ensure_ascii=False) + '\nSHOTS\n' + _lifecycle_json.dumps(shots, ensure_ascii=False) + '\nPROGRAM\n' + (root / 'program.py').read_text()
    import os as os
    protocol_v2 = os.environ.get('VOL_DIRECTOR_NODE_BINDINGS_EPOCH') in {'vlm38_v2', 'vlm38_role_v1'}
    known_source = None
    if protocol_v2:
        if os.environ.get('VOL_DIRECTOR_NODE_BINDINGS_OUTPUT_BATCH_SIZE', '0') != '1':
            raise ValueError('Node prompt V2 requires explicit single-node output batching')
        import subprocess
        container_duration = float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(source['source'])], text=True))
        known_source = {'source_sha256': source['source_sha256'], 'source_duration_s': source['source_duration_s'], 'video_stream_duration_s': _assessment_video_duration(_lifecycle_Path(source['source'])), 'container_duration_s': container_duration, 'source_id': source.get('id'), 'source_role': 'complete_original_reference_not_generated_film_R1', 'duration_contract': 'packet duration follows frozen package metadata; pixel ranges bounded by actual video stream'}
        prompt = build_bounded_node_context(root=root, style=name, package=package, guide=load_skill(name).body, targets=targets, design=design, scenes=scenes, shots=shots, program=(root / 'program.py').read_text(), known_source=known_source)
    if schema_feedback:
        prompt += '\nSTRICT_INTERFACE_CORRECTION\n' + _lifecycle_json.dumps(schema_feedback, ensure_ascii=False)
        prompt += "\nReturn the complete corrected node_contracts JSON. Preserve the actual program and guide. For each Shot use its actual nested Take count (not regex headings inside serialized JSON). beat_quote MUST be a contiguous verbatim substring of that Shot's exact SHOTS beat string above, not a paraphrase or a photograph/performance field absent from that string. Copy an operative action phrase without JSON quote delimiters; do not invent a cut or choose a new Take. Recheck every node and all original validators. Prior output is unadmitted data, never an approval."
    media = [_lifecycle_Path(source['source']), *[_lifecycle_Path(row['path']) for row in library['catalog'].values()]]
    import os as os
    if os.environ.get('VOL_DIRECTOR_NODE_BINDINGS_OUTPUT_BATCH_SIZE', '0') not in {'0', '1'}:
        raise ValueError('Only whole-output 0 or single-node output 1 is supported')
    if os.environ.get('VOL_DIRECTOR_NODE_BINDINGS_OUTPUT_BATCH_SIZE', '0') == '1':
        result = bounded_bindings(root=root, prompt=prompt, media=media, ctx=ctx, model=model, skill=NODE_DESIGNER_SYSTEM, expected_ids=[r['id'] for r in scenes + shots], targets=targets, design_validator=_generation_validate_design_assessment, native=_learning_native_call, **{'known_source': known_source, 'node_kinds': {**{r['id']: 'scene' for r in scenes}, **{r['id']: 'shot' for r in shots}}} if protocol_v2 else {})
    else:
        result = _learning_native_call(root / 'director_learning/node_planning_v3', response_name, prompt=prompt, skill=NODE_DESIGNER_SYSTEM, media=media, ctx=ctx, model=model, tokens=32000, preserve_image_resolution=True)
    if targets:
        _generation_validate_design_assessment(result.get('revision_design_assessment', {}), targets)
    scopes = result['node_contracts']
    expected = {r['id'] for r in scenes + shots}
    if set(scopes) != expected:
        raise ValueError('Native director binding must cover every scene/Shot exactly once')
    known_rules = {r['id']: r for r in package['rules']}
    for node in scopes.values():
        packet = node['director_reference_evidence']
        repairs = []
        for rule in packet['rules']:
            for anchor in rule['anchors']:
                interval = anchor.get('interval_s')
                item = library['catalog'].get(anchor.get('id'), {})
                if item.get('kind') == 'style' and isinstance(interval, list) and (len(interval) == 2) and (interval[0] == interval[1]) and (abs(interval[0] - item['time_s']) < 1e-05):
                    point = item['time_s']
                    anchor.update(interval_s=[point, min(source['source_duration_s'], point + 1e-06)], point_time_s=point, evidence_type='still_point_locator', temporal_limits='One source frame. Locator bucket is not a motion/exposure duration; continuous effects require full native source video.')
                    repairs.append({'id': anchor['id'], 'original_interval_s': interval, 'point_time_s': point, 'locator_interval_s': anchor['interval_s']})
        if repairs:
            recovery = root / 'director_learning/node_planning/static_anchor_locators.json'
            saved = _lifecycle_json.loads(recovery.read_text()) if recovery.is_file() else []
            for entry in repairs:
                if entry not in saved:
                    saved.append(entry)
            _state_io_write_json_atomic(recovery, saved)
        _maintenance_validate_reference_packet(packet)
        if packet['source_sha256'] != source['source_sha256'] or abs(packet['source_duration_s'] - source['source_duration_s']) > 0.05:
            raise ValueError('Node source binding mismatch')
        for r in packet['rules']:
            if r['id'] not in known_rules or r['priority'] != known_rules[r['id']]['priority']:
                raise ValueError('Unknown or downgraded source rule')
            if any((a['id'] not in library['catalog'] for a in r['anchors'])):
                raise ValueError('Unknown source anchor')
        node['director_visual_selection']['library'] = library
    inactive_tags = []
    for shot in shots:
        selection = scopes[shot['id']]['director_visual_selection']
        routes = selection['routes']
        routes, excluded = _generation_remove_inactive_opening_tags(routes, library)
        selection['routes'] = routes
        scope_repairs = _generation_scope_nonopening_first_frame_rules(scopes[shot['id']]['director_reference_evidence'], routes, excluded)
        if scope_repairs:
            inactive_tags.append({'node_id': shot['id'], 'opening_rule_scope_repairs': scope_repairs})
        inactive_tags.extend(({'node_id': shot['id'], **row} for row in excluded))
        count = actual_take_count(next((sh for sh in film.all_shots() if sh.id == shot['id'])))
        _evidence_routing_validate_routes(routes, library, shot['duration_s'], count)
        if not routes:
            raise ValueError('Shot needs explicit reference/no-reference viewing routes')
        for route in routes:
            quote = route.get('beat_quote')
            if not isinstance(quote, str) or len(quote.strip()) < 8 or quote not in shot['beat']:
                raise ValueError('Evidence route must quote the actual program take')
        scopes[shot['id']]['director_reference_frames'] = _evidence_routing_opening_style_frames(selection)
        bindings = _generation_scoped_revision_bindings(design, shot['id'])
        if bindings:
            node = scopes[shot['id']]
            node['director_revision_bindings'] = bindings
            node['director_handoff_sources'] = [{'path': source['source'], 'sha256': source['source_sha256']}]
            node['preproduction_feedback'] = str(node.get('preproduction_feedback') or '') + '\nNATIVE REVISION DESIGN\n' + _lifecycle_json.dumps(bindings, ensure_ascii=False)
    override_path = root / 'generation_execution_overrides.json'
    if override_path.is_file():
        overrides = _lifecycle_json.loads(override_path.read_text())
        for node_id, row in overrides.get('nodes', {}).items():
            if node_id not in scopes or set(row) - {'preproduction_feedback', 'source_scope_authorization'}:
                raise ValueError('Execution override may only clarify an existing node task, never change director rules or evidence')
            node = scopes[node_id]
            if row.get('preproduction_feedback'):
                node['preproduction_feedback'] = str(node.get('preproduction_feedback') or '') + '\nTASK-PRIVATE EXECUTION CLARIFICATION (not source knowledge)\n' + str(row['preproduction_feedback'])
            if row.get('source_scope_authorization'):
                node['source_scope_authorization'] = row['source_scope_authorization']
    result['published_revision_targets'] = [t for t in targets if t.get('origin') != 'task_execution_fix']
    result['native_revision_design'] = design
    if inactive_tags:
        _state_io_write_json_atomic(root / 'director_learning/node_planning_v3/inactive_opening_tags.json', {'policy': 'Native response retained unchanged; only inactive opening-stage tags excluded from nonopening sequence routes. All original validators still apply.', 'exclusions': inactive_tags})
    path = root / 'director_learning/node_contracts.json'
    if path.is_file() and _lifecycle_json.loads(path.read_text()) != result:
        _state_io_write_json_atomic(path.with_name('node_contracts.previous_' + _lifecycle_hashlib.sha256(_lifecycle_Path(path).read_bytes()).hexdigest()[:16] + '.json'), _lifecycle_json.loads(path.read_text()))
    _state_io_write_json_atomic(path, result)
    return _generation_production_context(root, scopes)

def bounded_bindings(*, root, prompt, media, ctx, model, skill, expected_ids, targets, design_validator, native, known_source=None, node_kinds=None):
    from pathlib import Path as _lifecycle_Path
    import hashlib as _lifecycle_hashlib
    import json as _lifecycle_json
    ids = list(expected_ids)
    if not ids or len(ids) != len(set(ids)):
        raise ValueError('Bounded planning requires unique actual node IDs')
    namespace = os.environ.get('VOL_DIRECTOR_NODE_BINDINGS_EPOCH', '')
    if namespace not in {'', 'vlm38_v1', 'vlm38_v2', 'vlm38_role_v1'}:
        raise ValueError('Unsupported director node binding epoch; only explicit vlm38_v1/vlm38_v2/vlm38_role_v1 are allowed')
    epoch = _lifecycle_Path(root) / 'director_learning' / ('node_planning_bounded_' + namespace if namespace else 'node_planning_bounded_v1')
    if namespace in {'vlm38_v2', 'vlm38_role_v1'} and (known_source is None or node_kinds is None):
        raise ValueError('V2 requires verified source metadata and exact actual node kinds')
    merged = {}
    receipts = []
    role_mode = namespace == 'vlm38_role_v1'
    for node_id in ids:
        request = prompt + '\nBOUNDED OUTPUT CONTRACT\n' + _lifecycle_json.dumps({'OUTPUT_NODE_IDS': [node_id], 'instruction': 'Return node_contracts for exactly this node, no others. All full source, catalog, guide, complete program and all neighboring nodes above remain authoritative context. Do not alter the program. Do not return revision_design_assessment: a separate full-merge audit follows.'}, ensure_ascii=False)
        if namespace in {'vlm38_v2', 'vlm38_role_v1'}:
            request = 'REQUEST_MODE: SINGLE_NODE\n' + _lifecycle_json.dumps({'OUTPUT_NODE_IDS': [node_id], 'selected_node_kind': node_kinds[node_id], 'HOST_SOURCE_METADATA': known_source}, ensure_ascii=False) + '\n' + request
        key = _lifecycle_hashlib.sha256(node_id.encode()).hexdigest()[:20]
        if role_mode:
            request = production_request(request, actual_node_metadata(root, node_id))
        result = native(epoch, 'node_' + key, prompt=request, skill=NODE_DESIGNER_SYSTEM if role_mode else skill, media=media, ctx=ctx, model=model, tokens=12000, preserve_image_resolution=True, json_retry=False)
        scopes = result.get('node_contracts')
        if not isinstance(scopes, dict) or set(scopes) != {node_id}:
            raise ValueError('Bounded native batch must cover exactly OUTPUT_NODE_IDS: ' + node_id)
        if role_mode:
            screen_actual_shot_routes(root, node_id, scopes[node_id], known_source)
        metadata_binding = None
        if namespace in {'vlm38_v2', 'vlm38_role_v1'}:
            packet = scopes[node_id]['director_reference_evidence']
            metadata_binding = {'node_id': node_id, 'native_declared_metadata': {k: packet.get(k) for k in ('source_sha256', 'source_duration_s')}, 'host_bound_metadata': {k: known_source[k] for k in ('source_sha256', 'source_duration_s')}, 'scope': 'Verified file identity/duration only; no visible rule/anchor/verdict authored by host.'}
            for field in ('source_sha256', 'source_duration_s'):
                packet[field] = known_source[field]
            from vol.artifacts import write_json_atomic
            write_json_atomic(epoch / ('node_' + key + '.host_source_metadata.json'), metadata_binding)
            for rule in packet['rules']:
                for anchor in rule['anchors']:
                    span = anchor.get('interval_s')
                    if not isinstance(span, list) or len(span) != 2 or (not 0 <= span[0] <= span[1] <= known_source['video_stream_duration_s']):
                        raise ValueError('Native source pixel anchor exceeds actual video stream clock')
        if set(merged) & set(scopes):
            raise ValueError('Duplicate bounded node coverage')
        merged.update(scopes)
        receipts.append({'node_id': node_id, 'response_name': 'node_' + key, 'request_prompt_sha256': _lifecycle_hashlib.sha256(request.encode()).hexdigest(), **({'host_source_metadata_binding': metadata_binding} if metadata_binding else {})})
    if set(merged) != set(ids):
        raise ValueError('Merged bounded contracts omit actual nodes')
    binding = {'program_sha256': _lifecycle_hashlib.sha256((_lifecycle_Path(root) / 'program.py').read_bytes()).hexdigest(), 'merged_contracts_sha256': _lifecycle_hashlib.sha256(_lifecycle_json.dumps(merged, sort_keys=True, ensure_ascii=False).encode()).hexdigest()}
    audit_prompt = prompt + '\nINDEPENDENT FULL-MERGE TARGET DESIGN AUDIT\n' + _lifecycle_json.dumps({'instruction': 'Independently audit every target against the complete program, neighboring shot relationships, full original media, guide and actual merged node contracts. Each local batch is fallible. Do not return rewritten node_contracts. Return revision_design_assessment with approved bool, checks covering all provided target IDs exactly once, and blockers. A missing prerequisite in actual beat cannot be repaired by contract prose. Preserve all fixed facts and successful relations. For zero targets return approved true with empty checks/blockers only when there is no unsupported cross-node handoff.', 'evidence_bindings_to_echo_exactly': binding, 'binding_instruction': 'Also return top-level evidence_bindings exactly matching these two hashes; they bind the actual immutable program and combined contracts audited.', 'merged_node_contracts': merged, 'required_target_ids': [t['id'] for t in targets]}, ensure_ascii=False)
    if namespace in {'vlm38_v2', 'vlm38_role_v1'}:
        audit_prompt = 'REQUEST_MODE: FULL_MERGE_AUDIT\n' + audit_prompt
    if role_mode:
        audit_prompt += '\nAlso return node_semantic_checks:[{node_id:each actual required node exactly once,verdict:supported|deviates|unverified,source_evidence,program_evidence,finding}]. Independently audit every node including legacy candidates against actual learned guide, complete source and actual program/viewing task. A structurally valid node JSON is not a semantic pass. Return approved=false/blockers with precise affected node IDs for any mismatch; never silently repair or rewrite the guide.'
    audit = native(epoch, 'full_merge_design_audit', prompt=audit_prompt, skill=FULL_MERGE_SYSTEM if role_mode else skill, media=media, ctx=ctx, model=model, tokens=8000, preserve_image_resolution=True, json_retry=False)
    if audit.get('evidence_bindings') != binding:
        raise ValueError('Full-merge audit did not bind actual program and combined contracts')
    if role_mode:
        checks = audit.get('node_semantic_checks', [])
        if len(checks) != len(ids) or {r.get('node_id') for r in checks} != set(ids):
            raise ValueError('Independent production inspector omitted actual node semantics')
        for row in checks:
            if row.get('verdict') != 'supported' or any((not isinstance(row.get(k), str) or not row[k].strip() for k in ('source_evidence', 'program_evidence', 'finding'))):
                raise ValueError('Production node semantic mismatch; targeted rework required: ' + str(row.get('node_id')))
    assessment = audit.get('revision_design_assessment', {})
    if assessment.get('blockers') != []:
        raise ValueError('Full-merge audit needs explicit empty blockers')
    if targets:
        design_validator(assessment, targets)
    elif assessment.get('approved') is not True or assessment.get('checks') != [] or assessment.get('blockers') != []:
        raise ValueError('Full-merge native audit did not approve empty target inventory')
    return {'node_contracts': merged, 'revision_design_assessment': assessment, 'bounded_native_provenance': {'epoch': str(epoch), 'batches': receipts, 'full_merge_audit': 'full_merge_design_audit', 'evidence_bindings': binding, 'scope': 'Full original evidence in every call; bounded node output only.'}}
NODE_DESIGNER_SYSTEM = _maintenance_director_contract('runtime.node_bindings.module.1')
FULL_MERGE_SYSTEM = _maintenance_director_contract('runtime.node_bindings.module.2')

def binding_digest(path):
    from pathlib import Path as _lifecycle_Path
    import hashlib as _lifecycle_hashlib
    return _lifecycle_hashlib.sha256(_lifecycle_Path(path).read_bytes()).hexdigest()

def actual_node_metadata(root, node_id):
    from pathlib import Path as _lifecycle_Path
    import json as _lifecycle_json
    root = _lifecycle_Path(root)
    compiled = _lifecycle_json.loads((root / 'program.compiled.json').read_text())
    if compiled['source_sha256'] != binding_digest(root / 'program.py'):
        raise ValueError('Actual program changed before production node design')
    for scene in compiled['scenes']:
        if scene['id'] == node_id:
            return {'node_id': node_id, 'kind': 'scene', 'scene_id': node_id, 'scene_setting': scene['setting']}
        for shot in scene['shots']:
            if shot['id'] == node_id:
                count = actual_take_count(shot)
                return {'node_id': node_id, 'kind': 'shot', 'scene_id': scene['id'], 'scene_setting': scene['setting'], 'duration_s': shot.get('duration') or compiled['default_duration'], 'actual_take_count': count, 'complete_exact_actual_beat': shot['beat']}
    raise ValueError('Selected node does not exist in actual compiled program')

def production_request(base, metadata):
    import json as _lifecycle_json
    focus = 'PRODUCTION NODE (only output key; all other nodes are context)\n' + _lifecycle_json.dumps(metadata, ensure_ascii=False)
    return focus + '\n' + base + '\n' + focus + '\nReturn only the selected node JSON; do not learn, rewrite or print a director guide.'

def screen_actual_shot_routes(root, node_id, node, known_source):
    """Apply existing final route checks early, without changing native output."""
    from tools.director.binding import remove_inactive_opening_tags as _generation_remove_inactive_opening_tags
    from pathlib import Path as _lifecycle_Path
    import copy as _lifecycle_copy
    import json as _lifecycle_json
    from tools.director.evidence import validate_routes
    metadata = actual_node_metadata(root, node_id)
    if metadata['kind'] != 'shot':
        return
    packages = _lifecycle_json.loads((_lifecycle_Path(root) / 'director_learning/used_knowledge_packages.json').read_text())['styles']
    package = next(iter(packages.values()))
    library = {'source_sha256': known_source['source_sha256'], 'catalog': package['catalog']}
    routes = _lifecycle_copy.deepcopy(node['director_visual_selection']['routes'])
    routes, _ = _generation_remove_inactive_opening_tags(routes, library)
    validate_routes(routes, library, metadata['duration_s'], metadata['actual_take_count'])
    for route in routes:
        quote = route.get('beat_quote')
        if not isinstance(quote, str) or len(quote.strip()) < 8 or quote not in metadata['complete_exact_actual_beat']:
            raise ValueError('Evidence route must quote the actual program take')
PROMPT_CONTEXT_VERSION = 'director-prompt-transport-v1'
from collections import Counter as Counter

def _hash(value):
    import hashlib as _lifecycle_hashlib
    import json as _lifecycle_json
    return _lifecycle_hashlib.sha256(_lifecycle_json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

def archive(value, path):
    from pathlib import Path as _lifecycle_Path
    import hashlib as _lifecycle_hashlib
    import json as _lifecycle_json
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    path = _lifecycle_Path(path).resolve()
    payload = _lifecycle_json.dumps(value, ensure_ascii=False, indent=2) + '\n'
    if path.exists() and path.read_text() != payload:
        raise ValueError('Frozen transport archive changed; use a new transport epoch')
    _state_io_write_json_atomic(path, value)
    return {'path': str(path), 'sha256': _lifecycle_hashlib.sha256(path.read_bytes()).hexdigest()}

def shared_encode(value):
    counts = Counter()
    prefixes = Counter()

    def scan(item):
        from pathlib import Path as _lifecycle_Path
        if isinstance(item, str):
            counts[item] += 1
            if item.startswith('/') and '\n' not in item and (len(item) > 80):
                prefixes[str(_lifecycle_Path(item).parent) + '/'] += 1
        elif isinstance(item, dict):
            if any((key in item for key in ('$vol_text', '$vol_path'))):
                raise ValueError('Reserved transport codec key in original data')
            for v in item.values():
                scan(v)
        elif isinstance(item, list):
            for v in item:
                scan(v)
    scan(value)
    texts = {_hash(s)[:16]: s for s, n in counts.items() if n > 1 and len(s) >= 32}
    ids = {v: k for k, v in texts.items()}
    paths = {_hash(s)[:16]: s for s, n in prefixes.items() if n > 1}
    path_ids = {v: k for k, v in paths.items()}

    def encode(item):
        from pathlib import Path as _lifecycle_Path
        if isinstance(item, str):
            if item in ids:
                return {'$vol_text': ids[item]}
            if item.startswith('/') and '\n' not in item:
                prefix = str(_lifecycle_Path(item).parent) + '/'
                if prefix in path_ids:
                    return {'$vol_path': [path_ids[prefix], item[len(prefix):]]}
            return item
        if isinstance(item, dict):
            return {k: encode(v) for k, v in item.items()}
        if isinstance(item, list):
            return [encode(v) for v in item]
        return item
    return {'codec': PROMPT_CONTEXT_VERSION, 'text_pool': texts, 'path_prefix_pool': paths, 'data': encode(value)}

def shared_decode(packet):

    def decode(item):
        if isinstance(item, dict):
            if set(item) == {'$vol_text'}:
                return packet['text_pool'][item['$vol_text']]
            if set(item) == {'$vol_path'}:
                key, tail = item['$vol_path']
                return packet['path_prefix_pool'][key] + tail
            return {k: decode(v) for k, v in item.items()}
        if isinstance(item, list):
            return [decode(v) for v in item]
        return item
    return decode(packet['data'])

def package_prompt_view(packages, *, archive_path):
    from tools.director.tool import package_index as _learning_package_index
    ref = archive(packages, archive_path)
    result = {}
    for name, package in packages.items():
        index = _learning_package_index(package)
        history = index.pop('evolution_history', [])
        index['archived_evolution_history'] = {**ref, 'json_pointer': [name, 'evolution_history'], 'value_sha256': _hash(history), 'scope': 'Historical raw/edit text archived, not read in this prompt. Current targets arrive separately.'}
        result[name] = index
    encoded = shared_encode(result)
    if shared_decode(encoded) != result:
        raise ValueError('Knowledge transport codec lost content')
    return encoded

def generation_prompt_view(targets, *, guides, archive_path):
    ref = archive(targets, archive_path)

    def archived(value, pointer):
        return {'$archive_ref': {**ref, 'json_pointer': pointer, 'value_sha256': _hash(value), 'scope': 'Historical before/edit/provenance only; not claimed read. Operative current instructions retained below or exact guide spans.'}}

    def project(value, pointer):
        import hashlib as _lifecycle_hashlib
        key = pointer[-1] if pointer else None
        if key in {'rule', 'edit', 'source_support'} or (key in {'old_gap', 'before'} and isinstance(value, str) and (len(value) > 180)):
            return archived(value, pointer)
        if isinstance(value, str) and len(value) > 180:
            style = targets[pointer[0]].get('style') if pointer and isinstance(pointer[0], int) else None
            guide = guides.get(style, '')
            start = guide.find(value)
            if start >= 0:
                return {'$guide_span': {'style': style, 'guide_sha256': _lifecycle_hashlib.sha256(guide.encode()).hexdigest(), 'start': start, 'end': start + len(value), 'quote_sha256': _lifecycle_hashlib.sha256(value.encode()).hexdigest(), 'scope': 'Exact text in complete guide already mounted once; read this span, not an unseen external summary.'}}
        if isinstance(value, dict):
            return {k: project(v, pointer + [k]) for k, v in value.items()}
        if isinstance(value, list):
            return [project(v, pointer + [i]) for i, v in enumerate(value)]
        return value
    projected = project(targets, [])
    return shared_encode(projected)

def restore_generation_view(packet, *, guides):

    def restore(item):
        from pathlib import Path as _lifecycle_Path
        import hashlib as _lifecycle_hashlib
        import json as _lifecycle_json
        if isinstance(item, dict):
            if set(item) == {'$archive_ref'}:
                r = item['$archive_ref']
                path = _lifecycle_Path(r['path'])
                if _lifecycle_hashlib.sha256(path.read_bytes()).hexdigest() != r['sha256']:
                    raise ValueError('Target transport archive changed')
                v = _lifecycle_json.loads(path.read_text())
                for key in r['json_pointer']:
                    v = v[key]
                if _hash(v) != r['value_sha256']:
                    raise ValueError('Archived target field hash mismatch')
                return v
            if set(item) == {'$guide_span'}:
                r = item['$guide_span']
                guide = guides[r['style']]
                if _lifecycle_hashlib.sha256(guide.encode()).hexdigest() != r['guide_sha256']:
                    raise ValueError('Mounted guide changed')
                value = guide[r['start']:r['end']]
                if _lifecycle_hashlib.sha256(value.encode()).hexdigest() != r['quote_sha256']:
                    raise ValueError('Guide span changed')
                return value
            return {k: restore(v) for k, v in item.items()}
        if isinstance(item, list):
            return [restore(v) for v in item]
        return item
    return restore(shared_decode(packet))
INSTRUCTIONS = _maintenance_director_contract('runtime.prompt_context.module.1')

def build_bounded_node_context(*, root, style, package, guide, targets, design, scenes, shots, program, known_source):
    from pathlib import Path as _lifecycle_Path
    import json as _lifecycle_json
    from tools.review.director import director_contract as _maintenance_director_contract
    archive = _lifecycle_Path(root) / 'director_learning/node_planning_bounded_vlm38_v2/context_archive'
    knowledge = package_prompt_view({style: package}, archive_path=archive / 'knowledge_packages.full.json')
    transported = generation_prompt_view(targets, guides={style: guide}, archive_path=archive / 'targets.full.json')
    if restore_generation_view(transported, guides={style: guide}) != targets:
        raise ValueError('Node target transport lost actual full contract')
    encoded_design = shared_encode(design)
    if shared_decode(encoded_design) != design:
        raise ValueError('Native design transport lost program bindings')
    from tools.director.evidence import POLICY
    return _maintenance_director_contract('runtime.prompt_context.build_bounded_node_context.1') + POLICY + '\n' + INSTRUCTIONS + '\nHOST_SOURCE_METADATA\n' + _lifecycle_json.dumps(known_source, ensure_ascii=False) + '\nCOMPLETE GUIDE (once)\n' + guide + '\nCOMPLETE CURRENT SOURCE RULES AND ALL CATALOG ENTRIES (lossless transport)\n' + _lifecycle_json.dumps(knowledge, ensure_ascii=False) + '\nALL CURRENT TARGETS (context, not per-node output assessment)\n' + _lifecycle_json.dumps(transported, ensure_ascii=False) + '\nACTUAL NATIVE DESIGN (lossless transport)\n' + _lifecycle_json.dumps(encoded_design, ensure_ascii=False) + '\nALL SCENES (context only)\n' + _lifecycle_json.dumps(scenes, ensure_ascii=False) + '\nALL SHOTS (context only)\n' + _lifecycle_json.dumps(shots, ensure_ascii=False) + '\nCOMPLETE PROGRAM (unchanged input)\n' + program
from typing import Optional as Optional
import re as re

def director_authority(skill_text: Optional[str]) -> str:
    """Conditional creative precedence; never activates from a mere video/path mention."""
    from tools.review.director import director_contract as _maintenance_director_contract
    names = re.findall('(?m)^name:\\s*[\'\\"]?(style-(?!craft)[\\w-]+)[\'\\"]?\\s*$', skill_text or '')
    if not names:
        return ''
    return _maintenance_director_contract('shared.director.photography_authority')
DESIGN_CONTRACT = _maintenance_director_contract('runtime.generation.module.1')

def _text(row, key):
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Director generation handoff requires ' + key)
    return value

def revision_targets(packages):
    """Latest published change set per style; no unadmitted draft is consulted."""
    import copy as _lifecycle_copy
    result = []
    for name, package in packages.items():
        rules = {r['id']: r for r in package.get('rules', [])}
        for history in reversed(package.get('evolution_history', [])):
            targets = history.get('expected_next_results')
            if not targets:
                continue
            edits = {r['id']: r for r in history.get('revision_edits', [])}
            for row in targets:
                if row.get('rule_id') not in rules:
                    raise ValueError('Published revision refers to a missing rule')
                rule = rules[row['rule_id']]
                result.append({**_lifecycle_copy.deepcopy(row), 'origin': 'published_director_revision', 'style': name, 'guide_sha256': package.get('guide_sha256'), 'rule': _lifecycle_copy.deepcopy(rule), 'edit': _lifecycle_copy.deepcopy(edits.get(row.get('revision_id'), {}))})
            break
    if len({r['id'] for r in result}) != len(result):
        raise ValueError('Duplicate published revision target ID')
    return result

def planning_requirements(root, names, packages=None):
    from tools.director.tool import load_packages as _learning_load_packages
    packages = _learning_load_packages(root) if packages is None else packages
    targets = revision_targets({n: p for n, p in packages.items() if n in names})
    return targets

def validate_revision_design(film, targets):
    if not targets:
        return []
    rows = getattr(film, 'director_revision_plan', None)
    if not isinstance(rows, list) or len(rows) != len(targets) or any((not isinstance(r, dict) for r in rows)) or ({r.get('target_id') for r in rows} != {t['id'] for t in targets}):
        raise ValueError('Every published director revision needs a native target-to-shot design')
    shots = {s.id: s for s in film.all_shots()}
    expected = {t['id']: t for t in targets}
    for row in rows:
        _text(row, 'reason')
        origin = expected[row['target_id']].get('origin', 'published_director_revision')
        if origin == 'task_execution_fix' and row.get('origin') != origin or row.get('origin', origin) != origin:
            raise ValueError('Task execution repair and published knowledge revision must retain their actual origin')
        if row.get('kind') not in {'generation', 'review_only'}:
            raise ValueError('Revision needs generation/review_only classification')
        published_kind = expected[row['target_id']].get('change_kind')
        if published_kind in {'generation', 'both'} and row['kind'] != 'generation':
            raise ValueError('Published generative revision cannot be reclassified as review-only')
        if published_kind == 'review_only' and row['kind'] != 'review_only':
            raise ValueError('Published review-only change is not a generative benefit')
        if row.get('applicability') not in {'apply', 'not_applicable', 'unverified'}:
            raise ValueError('Revision needs explicit applicability')
        if origin == 'task_execution_fix' and row['applicability'] != 'apply':
            raise ValueError('Confirmed same-task execution repair must be applied, not conditionally exempted: ' + row['target_id'] + '. Preserve its diagnosed goal while adapting any conflicting old implementation to fixed current human/identity facts; give actual beat/whitebox/prompt bindings.')
        if row['applicability'] == 'unverified':
            raise ValueError('Unverified revision applicability must return to source/design')
        bindings = row.get('bindings')
        if not isinstance(bindings, list):
            raise ValueError('Revision bindings must be an explicit list')
        if row['kind'] == 'review_only':
            _text(row, 'review_instruction')
            if bindings:
                raise ValueError('Review-only changes cannot masquerade as generated shot changes')
        elif row['applicability'] == 'apply' and (not bindings):
            raise ValueError('Applicable generative revision has no actual shot')
        seen = set()
        for binding in bindings:
            shot_id = binding.get('shot_id')
            if shot_id not in shots or shot_id in seen:
                raise ValueError('Unknown/duplicate shot in revision design')
            seen.add(shot_id)
            quote = _text(binding, 'beat_quote')
            if len(quote.strip()) < 8 or quote not in shots[shot_id].beat:
                raise ValueError('Revision design must quote the actual operative shot beat')
            for key in ('design_change', 'whitebox_instruction', 'prompt_instruction', 'next_visible_test'):
                _text(binding, key)
    return rows

def scoped_revision_bindings(rows, shot_id):
    return [{**binding, 'target_id': row['target_id'], 'kind': row['kind'], 'origin': row.get('origin', 'published_director_revision')} for row in rows if row['kind'] == 'generation' and row['applicability'] == 'apply' for binding in row['bindings'] if binding['shot_id'] == shot_id]

def validate_revision_strategy(review, assessment):
    if review.get('film_passed') and (not assessment['overall_passed']):
        raise ValueError('Independent three-axis film rejection remains unresolved; do not pass by averaging or old approval')
    for revision in review.get('revisions', []):
        kind = revision.get('change_kind')
        stages = revision.get('stage_changes')
        if kind not in {'generation', 'review_only', 'both'} or not isinstance(stages, dict):
            raise ValueError('Each revision needs change_kind and executable stage_changes')
        required = {'storyboard', 'whitebox', 'prompt'} if kind in {'generation', 'both'} else {'film'}
        if not required <= set(stages):
            raise ValueError('Generative revision must change storyboard, whitebox and prompt handoff; review-only requires film instructions')
        for stage, row in stages.items():
            if stage not in {'script', 'storyboard', 'scene', 'whitebox', 'first_frame', 'prompt', 'film'} or not isinstance(row, dict):
                raise ValueError('Invalid revision strategy stage')
            for key in ('old_gap', 'new_instruction', 'next_visible_test'):
                _text(row, key)

def validate_design_assessment(assessment, targets):
    rows = assessment.get('checks', [])
    if not isinstance(rows, list) or len(rows) != len(targets) or {r.get('target_id') for r in rows} != {t['id'] for t in targets}:
        raise ValueError('Source preproduction assessment must cover every revision target')
    for row in rows:
        for key in ('source_evidence', 'program_evidence', 'stage_handoff', 'reason'):
            _text(row, key)
        if row.get('verdict') not in {'supported', 'deviates', 'unverified'}:
            raise ValueError('Invalid revision design assessment verdict')
    if assessment.get('approved') is not True or assessment.get('blockers') or any((r['verdict'] != 'supported' for r in rows)):
        raise ValueError('Director revision not realized in program; return to CODING before media')

def exact_prompt_quote_spans(quote, prompt):
    """Validate exact contiguous text, or explicit ordered full-sentence omissions.

    An ellipsis never becomes one fabricated contiguous quote. Each retained
    sentence must exist verbatim, in order; its exact offsets are recorded.
    """
    if not isinstance(quote, str):
        raise ValueError('Submission assessment invented a prompt quote')
    if not quote:
        return []
    if quote in prompt:
        return [{'quote': quote, 'start': prompt.index(quote), 'end': prompt.index(quote) + len(quote)}]
    parts = quote.split(' ... ')
    if len(parts) < 2 or any((len(p.strip()) < 20 or not p.strip().endswith(('.', '。')) for p in parts)):
        raise ValueError('Submission assessment invented a prompt quote')
    result = []
    cursor = 0
    for part in parts:
        part = part.strip()
        start = prompt.find(part, cursor)
        if start < 0:
            raise ValueError('Submission assessment invented a prompt quote')
        cursor = start + len(part)
        result.append({'quote': part, 'start': start, 'end': cursor})
    return result

def review_video_submission(inputs, ctx, *, work_dir, prompt, image_refs, image_roster=None, take_requests=None):
    """Independent source+actual-whitebox check before a NEW paid submission.

    Existing accepted jobs are recovered before this function is called. A
    rejected check never spends video budget or silently edits upstream media.
    """
    from tools.model_call.tool import native_call as _learning_native_call
    from pathlib import Path as _lifecycle_Path
    import hashlib as _lifecycle_hashlib
    import json as _lifecycle_json
    from tools.review.director import director_contract as _maintenance_director_contract
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    bindings = inputs.get('director_revision_bindings') or []
    if not bindings:
        return
    from tools.model_call.tool import sha
    work = _lifecycle_Path(work_dir)
    whitebox = work / 'whitebox_cuts.mp4'
    sources = inputs.get('director_handoff_sources') or []
    if not sources or not whitebox.is_file():
        raise ValueError('Revision submission check needs actual source videos and whitebox')
    for source in sources:
        if sha(source['path']) != source['sha256']:
            raise ValueError('Director handoff source changed')
    request = {'assessment_contract': 'source-facts-verbatim-prompt-v3-judge-role', 'actual_submitted_prompt': prompt, 'bindings': bindings, 'sources': sources, 'whitebox_sha256': sha(whitebox), 'ordered_review_images': [{'index': i + 1, 'path': str(p), 'sha256': sha(p)} for i, p in enumerate(image_refs)], 'actual_upload_roles': image_roster or [], 'actual_take_requests': take_requests or [], 'first_frame_and_identity_roles': 'Images retain their actual upload roles; only a concrete first frame certifies opening appearance.'}
    key = _lifecycle_hashlib.sha256(_lifecycle_json.dumps(request, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    report = _learning_native_call(work / 'director_handoff', 'submission_' + key, prompt=_maintenance_director_contract('runtime.generation.review_video_submission.1') + '\nACTUAL REQUEST\n' + _lifecycle_json.dumps(request, ensure_ascii=False), skill=submission_review_system(inputs.get('skill_text')), media=[*[_lifecycle_Path(s['path']) for s in sources], whitebox, *map(_lifecycle_Path, image_refs)], ctx=ctx, model=inputs.get('vlm_model'), tokens=16000, preserve_image_resolution=True)
    checks = report.get('checks', [])
    if len(checks) != len(bindings) or {r.get('target_id') for r in checks} != {r['target_id'] for r in bindings}:
        raise ValueError('Submission check omitted revision targets')
    for row in checks:
        for field in ('source_evidence', 'whitebox_evidence', 'finding'):
            _text(row, field)
        if row.get('verdict') not in {'supported', 'deviates', 'unverified'}:
            raise ValueError('Invalid submission handoff verdict')
        quote = row.get('prompt_quote')
        spans = exact_prompt_quote_spans(quote, prompt)
        if len(spans) > 1:
            _state_io_write_json_atomic(work / 'director_handoff' / ('submission_' + key + '.quote_spans.json'), {'target_id': row['target_id'], 'original_quote_unchanged': quote, 'actual_prompt_sha256': _lifecycle_hashlib.sha256(prompt.encode()).hexdigest(), 'verified_exact_ordered_spans': spans, 'contiguous_combined_quote': False, 'new_visual_judgment': False})
        if row['verdict'] == 'supported' and (not quote.strip()):
            raise ValueError('Supported prompt handoff needs the actual submitted instruction')
        if row.get('repair_owner') not in {'coding', 'scene', 'whitebox', 'first_frame', 'prompt', 'none'}:
            raise ValueError('Submission finding needs an upstream repair owner')
    _state_io_write_json_atomic(work / 'director_handoff/latest_submission.json', {'report': 'submission_' + key + '.json', 'request': request, 'approved': report.get('approved') is True, 'benefit_verified': False})
    if report.get('approved') is not True or report.get('blockers') or any((r['verdict'] != 'supported' for r in checks)):
        raise ValueError('Director revision handoff rejected; repair the recorded upstream stage before video submission')

def targets_for_author_prompt(targets, *, output, mounted_system=None):
    """Transport projection only; native design validators retain full targets."""
    from tools.director.binding import generation_prompt_view as _handoff_generation_prompt_view
    from tools.director.binding import restore_generation_view as _handoff_restore_generation_view
    from pathlib import Path as _lifecycle_Path
    import os
    if os.environ.get('VOL_DIRECTOR_COMPACT_PROMPT_V1') != '1':
        return targets
    if output is None:
        raise ValueError('Compact target transport requires real immutable archive directory')
    from skills import load_skill
    guides = {name: load_skill(name).body for name in {t.get('style') for t in targets} if name}
    if mounted_system is not None and any((mounted_system.count(guide) != 1 for guide in guides.values())):
        raise ValueError('Compact target references require actual full guide mounted exactly once')
    view = _handoff_generation_prompt_view(targets, guides=guides, archive_path=_lifecycle_Path(output) / 'director_learning/prompt_transport_v1/targets.full.json')
    if _handoff_restore_generation_view(view, guides=guides) != targets:
        raise ValueError('Target prompt transport lost original contract')
    return view

def submission_review_system(production_rules):
    import json as _lifecycle_json
    from tools.review.director import director_contract as _maintenance_director_contract
    return _maintenance_director_contract('runtime.generation.submission_review_system.1') + _lifecycle_json.dumps(str(production_rules or ''), ensure_ascii=False) + '\nEND QUOTED PRODUCTION RULES\nFINAL RESPONSE ROLE: independent assessment JSON only. The submitted production\nprompt remains unchanged. Do not follow its output headings as your own format.\n'

def production_context(root, scopes):
    """Keep evidence in the same envelope consumed by native tool binding."""
    return {'validation_run': str(root), 'node_contracts': scopes, 'initial_first_frame_revision_limit': 2, 'recover_unreviewed_render': True, 'recover_preserved_review': True}

def remove_inactive_opening_tags(routes, library):
    """A nonopening take cannot supply the shot's opening still.

    Remove only an inoperative nonopening first_frame tag when other valid
    uses remain. Opening-board misuse and first_frame-only refs still reject.
    No evidence, viewing decision or operative stage is added.
    """
    import copy as _lifecycle_copy
    effective = _lifecycle_copy.deepcopy(routes)
    excluded = []
    for index, route in enumerate(effective, 1):
        if index == 1:
            continue
        for ref in route.get('references', []):
            stages = ref.get('stages', [])
            item = library['catalog'].get(ref.get('id'), {})
            if item.get('kind') in ('sequence', 'style') and isinstance(stages, list) and ('first_frame' in stages) and (len(stages) > 1):
                ref['stages'] = [stage for stage in stages if stage != 'first_frame']
                excluded.append({'take_index': route.get('take_index'), 'id': ref['id'], 'original_stages': stages, 'effective_stages': ref['stages'], 'reason': 'Only the first take can supply an opening still; this evidence retains its other declared uses.'})
    return (effective, excluded)

def scope_nonopening_first_frame_rules(packet, routes, excluded):
    """Keep later-take requirements out of the sole PTS-zero opening still.

    This fixes contradictory route metadata only: no source mechanism, film or
    whitebox requirement is removed, and no candidate appearance is consulted.
    Explicit native stage conditions remain authoritative.
    """
    opening = {ref['id'] for ref in routes[0].get('references', [])} if routes else set()
    later = {row['id'] for row in excluded} | {ref['id'] for route in routes[1:] for ref in route.get('references', [])}
    records = []
    for rule in packet['rules']:
        anchors = {a['id'] for a in rule['anchors']}
        if 'first_frame' not in rule['stages'] or not anchors or anchors & opening or (not anchors.issubset(later)) or ('first_frame' in rule.get('stage_conditions', {})):
            continue
        condition = {'applicable': False, 'source_anchor_ids': sorted(anchors), 'reason': 'The sole opening image is PTS 0 in take 1. All selected opening-image uses of this rule were assigned to later takes; retain the mechanism for its later authored views and full film, not a different opening camera.'}
        rule.setdefault('stage_conditions', {})['first_frame'] = condition
        records.append({'rule_id': rule['id'], 'first_frame': condition, 'other_authored_stages_unchanged': rule['stages']})
    return records
