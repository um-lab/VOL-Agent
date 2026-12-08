"""Evidence tool implementation."""
from __future__ import annotations
import difflib as difflib
import hashlib as hashlib
import json as json
import subprocess as subprocess
from pathlib import Path as Path
import copy as copy
import math as math
import re as re
import tempfile as tempfile

def pack_timeline_boards(frames, output, *, columns=6, max_rows=3):
    """Pack every sampled moment in chronological order, independent of edits."""
    from PIL import Image
    from PIL import ImageDraw
    if not frames or not 1 <= max_rows <= 3 or columns < 1:
        raise ValueError('Invalid complete-timeline packing')
    ordered = sorted(frames, key=lambda x: x['frame'])
    if len({x['frame'] for x in ordered}) != len(ordered):
        raise ValueError('Duplicate source frame in timeline')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    boards = []
    capacity = columns * max_rows
    for start in range(0, len(ordered), capacity):
        group = ordered[start:start + capacity]
        cols = min(columns, len(group))
        rows = (len(group) + cols - 1) // cols
        sheet = Image.new('RGB', (cols * 384, rows * 320), '#eeeeee')
        draw = ImageDraw.Draw(sheet)
        for j, frame in enumerate(group):
            x, y = (j % cols * 384, j // cols * 320)
            with Image.open(frame['path']) as im:
                tile = im.convert('RGB')
                tile.thumbnail((384, 288))
                sheet.paste(tile, (x + (384 - tile.width) // 2, y + (288 - tile.height) // 2))
            draw.text((x + 6, y + 296), f"{frame['time_s']:.3f}s | frame {frame['frame']}", fill='black')
        path = output / f'T{len(boards) + 1:03d}.jpg'
        sheet.save(path, quality=95)
        boards.append({'path': str(path.resolve()), 'rows': rows, 'columns': cols, 'cells': [dict(f, cell=j + 1) for j, f in enumerate(group)], 'time_basis': 'source frame / average fps', 'boundaries': 'layout capacity only; not edit boundaries'})
    return boards

def materialize_selections(result, inputs, root, video, source_hash):
    """Extract only VLM-selected source pixels; never make artistic selections."""
    from tools.model_call.tool import sha as _local_sha
    from vol.artifacts import write_json_atomic as _state_io_write_json_atomic
    import subprocess as subprocess
    from PIL import Image
    from PIL import ImageDraw
    styles, sequences = (result['selected_style_frames'], result['selected_sequences'])
    if not styles and (not sequences):
        raise ValueError('Learning did not select both style and continuous evidence')
    selected_ids = [x['id'] for x in styles + sequences]
    if any((not isinstance(key, str) or not re.fullmatch('[SB][A-Za-z0-9_-]*', key) for key in selected_ids)):
        raise ValueError('Unsafe selected evidence ID')
    if _local_sha(video) != source_hash:
        raise ValueError('Selected evidence source changed')
    if len(set(selected_ids)) != len(selected_ids):
        raise ValueError('Duplicate selected evidence ID')
    nodes = []

    def resolve(node):
        board = inputs[node['input_board_id']]
        if type(node['cell']) is not int or not 1 <= node['cell'] <= len(board['cells']):
            raise ValueError('Selection cell outside original input')
        cell = board['cells'][node['cell'] - 1]
        if type(node['frame']) is not int or cell['frame'] != node['frame']:
            raise ValueError('Selection frame and original cell disagree')
        return cell
    for row in styles:
        if not row['id'].startswith('S'):
            raise ValueError('Style selection ID must start with S')
        nodes.append(resolve(row))
    for row in sequences:
        if not row['id'].startswith('B') or not 2 <= len(row['nodes']) <= 18:
            raise ValueError('Sequence requires 2..18 selected moments and a B ID')
        cells = [resolve(n) for n in row['nodes']]
        if any((a['frame'] >= b['frame'] for a, b in zip(cells, cells[1:]))):
            raise ValueError('Sequence is not strictly chronological')
        interval = row.get('interval_s')
        if not isinstance(interval, list) or len(interval) != 2 or any((isinstance(t, bool) or not isinstance(t, (int, float)) or (not math.isfinite(t)) for t in interval)):
            original_interval = interval
            interval = [cells[0]['time_s'], cells[-1]['time_s']]
            row['model_interval_s'] = original_interval
            row['interval_s'] = interval
            row['interval_basis'] = 'actual selected endpoint PTS; intended wider boundaries unknown'
            repairs_path = Path(root) / 'selection_interval_repairs.json'
            repairs = json.loads(repairs_path.read_text()) if repairs_path.is_file() else []
            if not any((r['id'] == row['id'] for r in repairs)):
                repairs.append({'id': row['id'], 'model_interval_s': original_interval, 'derived_interval_s': interval, 'authority': 'exact model-selected input nodes; no new selection', 'limitation': 'No evidence claimed outside selected endpoints or between samples'})
                _state_io_write_json_atomic(repairs_path, repairs)
        start, end = interval
        if not 0 <= start <= cells[0]['time_s'] <= cells[-1]['time_s'] <= end:
            raise ValueError('Selection interval does not contain its moments')
        nodes.extend(cells)
    numbers = sorted({c['frame'] for c in nodes})
    output = Path(root) / 'selected_evidence'
    output.mkdir(exist_ok=True)
    expression = '+'.join((f'eq(n,{n})' for n in numbers))
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(video), '-vf', f"select='{expression}'", '-vsync', '0', str(output / 'source_%05d.png')], check=True)
    originals = {n: output / f'source_{i + 1:05d}.png' for i, n in enumerate(numbers)}
    catalog = {}
    for row in styles:
        c = resolve(row)
        path = originals[c['frame']]
        catalog[row['id']] = {**row, 'kind': 'style', 'path': str(path), 'time_s': c['time_s'], 'time_basis': c.get('time_basis', 'source frame / average fps'), 'decoded_pts_s': c['time_s'], 'decoded_frame_index': c['frame'], 'title': row['reason'], 'sha256': _local_sha(path), 'source_sha256': source_hash}
    for row in sequences:
        cells = [resolve(n) for n in row['nodes']]
        cols = min(6, len(cells))
        rows = (len(cells) + cols - 1) // cols
        sheet = Image.new('RGB', (cols * 480, rows * 392), '#eeeeee')
        draw = ImageDraw.Draw(sheet)
        for i, (cell, node) in enumerate(zip(cells, row['nodes'])):
            x, y = (i % cols * 480, i // cols * 392)
            with Image.open(originals[cell['frame']]) as image:
                tile = image.convert('RGB')
                tile.thumbnail((480, 360))
                sheet.paste(tile, (x + (480 - tile.width) // 2, y + (360 - tile.height) // 2))
            draw.text((x + 6, y + 366), f"{cell['time_s']:.3f}s | frame {cell['frame']}", fill='black')
        path = output / (row['id'] + '.jpg')
        sheet.save(path, quality=95)
        catalog[row['id']] = {**row, 'kind': 'sequence', 'path': str(path), 'title': row['reason'], 'rows': rows, 'columns': cols, 'sha256': _local_sha(path), 'source_sha256': source_hash, 'interval_s': row['interval_s'], 'cells': [{**n, 'time_s': c['time_s'], 'original_path': str(originals[c['frame']])} for n, c in zip(row['nodes'], cells)]}
    return catalog

def audit_source_guide(root, document, package, ctx, model, instructions=None, response_name='review'):
    from tools.director.tool import DIMENSIONS as _local_DIMENSIONS
    from tools.director.tool import package_index as _local_package_index
    from tools.director.tool import validate_package as _local_validate_package
    from tools.model_call.tool import native_call as _local_native_call
    from tools.director.maintenance import _validate_document as _maintenance_validate_document
    from vol.artifacts import write_text_atomic as _state_io_write_text_atomic
    root = Path(root)
    if not isinstance(instructions, str) or not instructions.strip():
        raise ValueError('Source-guide audit requires workflow-supplied review instructions')
    guidance = instructions
    prompt = 'INITIAL_SOURCE_PUBLICATION_AUDIT\nDIMENSIONS\n' + json.dumps(_local_DIMENSIONS, ensure_ascii=False) + '\nOLD_GUIDE\n' + document + '\nPACKAGE\n' + json.dumps(_local_package_index(package), ensure_ascii=False)
    sampled = package.get('route') == 'sampled_boards'
    media = [] if sampled else [Path(s['source']) for s in package['sources']]
    for source in package['sources']:
        if sampled:
            media.extend((Path(b['path']) for b in source['boards']))
    media.extend((Path(r['path']) for r in package['catalog'].values()))
    prompt += '\nMEDIA_ROUTE\n' + ('sampled_boards; no native video, inter-sample motion/audio unknown' if sampled else 'complete native source videos followed by selected original-source evidence')
    response = _local_native_call(root / 'source_publication_audit', response_name, prompt=prompt, skill=guidance, media=media, ctx=ctx, model=model, tokens=32000, preserve_image_resolution=True)
    if response.get('approved') is not True or response.get('decision') not in ('keep', 'revise'):
        raise ValueError('Initial guide source publication review did not approve')
    if not response.get('findings'):
        raise ValueError('Source audit requires specific observations')
    guide = _maintenance_validate_document(response['director_skill'], name=package['style_name'])
    if response['decision'] == 'keep' and guide != _maintenance_validate_document(document, name=package['style_name']):
        raise ValueError('Source keep cannot silently edit guide')
    if response['decision'] == 'keep':
        guide = document
    if response['decision'] == 'keep' and response.get('rules') != package['rules']:
        raise ValueError('Source keep cannot silently change executable rule metadata')
    if response['decision'] == 'keep' and response.get('dimension_coverage') != package['dimension_coverage']:
        raise ValueError('Source keep cannot silently change knowledge coverage metadata')
    for finding in response['findings']:
        for key in ('old_quote', 'reference_time', 'source_observation', 'issue', 'change'):
            if not isinstance(finding.get(key), str) or not finding[key].strip():
                raise ValueError('Source audit requires concrete ' + key)
        if finding['old_quote'] != 'missing' and finding['old_quote'] not in document:
            raise ValueError('Source audit invented an old guide quote')
    if response['decision'] == 'revise' and guide == document:
        raise ValueError('Source revision needs a real knowledge change')
    coverage = response.get('dimension_coverage', [])
    if len(coverage) != len(_local_DIMENSIONS) or {x['dimension'] for x in coverage} != set(_local_DIMENSIONS):
        raise ValueError('Source audit lost complete director coverage')
    package = {**package, 'rules': response['rules'], 'dimension_coverage': coverage, 'source_publication_audit': str(root / 'source_publication_audit' / (response_name + '.json'))}
    _local_validate_package(package)
    if any((r['id'] not in guide for r in package['rules'])):
        raise ValueError('Audited rule ID missing from guide')
    _state_io_write_text_atomic(root / 'prepublication_draft.md', document)
    _state_io_write_text_atomic(root / 'source_publication_audit/guide.diff', ''.join(difflib.unified_diff(document.splitlines(True), guide.splitlines(True), fromfile='initial_draft', tofile='audited_initial_guide')))
    return (guide, package)

def supplemental_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def load_supplemental(path, *, candidate_sha256, reference_sha256s):
    value = json.loads(Path(path).read_text())
    if value.get('candidate_sha256') != candidate_sha256 or not set(value.get('reference_sha256s', [])) <= set(reference_sha256s) or (not value.get('reference_sha256s')):
        raise ValueError('Supplemental diagnostic evidence belongs to different films')
    for p, k in [('manifest_path', 'manifest_sha256'), ('native_observation_path', 'native_observation_sha256')]:
        if supplemental_digest(value[p]) != value[k]:
            raise ValueError('Supplemental diagnostic receipt changed')
    for media in value['media']:
        if supplemental_digest(media['path']) != media['sha256']:
            raise ValueError('Supplemental diagnostic pixels changed')
    return value

def _verified_original_window(window, output):
    """Bind source labels to decoded original pixels, never a claimed file hash."""
    from PIL import Image
    from vol.artifacts import write_json_atomic
    source = Path(window['source_path'])
    if supplemental_digest(source) != window['source_sha256']:
        raise ValueError('Supplemental original source changed')
    frames = window['frames']
    indices = [r.get('frame_index') for r in frames]
    if len(indices) < 2 or any((type(i) is not int or i < 0 for i in indices)) or indices != list(range(indices[0], indices[0] + len(indices))):
        raise ValueError('Supplemental original evidence requires consecutive decoded frame indices')
    records = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(source)], text=True))['frames']
    for row in frames:
        moment = row.get('time_s')
        if row['frame_index'] >= len(records) or type(moment) not in (int, float) or (not math.isfinite(moment)) or (abs(float(records[row['frame_index']]['best_effort_timestamp_time']) - moment) > 1e-06):
            raise ValueError('Supplemental frame index/PTS does not match the original video')
    if window['interval_s'] != [frames[0]['time_s'], frames[-1]['time_s']]:
        raise ValueError('Supplemental original window interval does not match its frames')
    if not re.fullmatch('[A-Za-z0-9_\\-]+', window['id']):
        raise ValueError('Invalid original window ID')
    output = Path(output) / window['id']
    output.mkdir(parents=True, exist_ok=True)
    verified = []
    with tempfile.TemporaryDirectory(prefix='vol_original_verify_') as temporary:
        decoded = extract_exact_frames(source, Path(temporary) / 'frames', indices)
        for row in frames:
            if supplemental_digest(row['path']) != row['sha256']:
                raise ValueError('Supplemental original frame changed')
            with Image.open(row['path']) as supplied, Image.open(decoded[row['frame_index']]) as original:
                supplied, original = (supplied.convert('RGB'), original.convert('RGB'))
                if supplied.size != original.size or supplied.tobytes() != original.tobytes():
                    raise ValueError('Supplemental pixels are not the claimed original decoded frame')
            target = output / ('frame_' + str(row['frame_index']).zfill(6) + '.png')
            content = decoded[row['frame_index']].read_bytes()
            if target.exists() and target.read_bytes() != content:
                raise ValueError('Verified original extraction changed')
            if not target.exists():
                target.write_bytes(content)
            verified.append({**row, 'path': str(target.resolve()), 'sha256': supplemental_digest(target), 'decoded_frame_index': row['frame_index'], 'decoded_pts_s': row['time_s'], 'derivation': 'mechanically redecoded and RGB-compared against the original video'})
        staged = Path(temporary) / 'board.png'
        make_board(verified, staged)
        board = output / 'verified_original_board.png'
        if board.exists() and board.read_bytes() != staged.read_bytes():
            raise ValueError('Verified original board changed')
        if not board.exists():
            board.write_bytes(staged.read_bytes())
    proof = {'source_sha256': window['source_sha256'], 'interval_s': window['interval_s'], 'frames': verified, 'board': {'path': str(board.resolve()), 'sha256': supplemental_digest(board)}, 'original_frame_pixels_verified': True, 'external_board_used_as_source': False}
    write_json_atomic(output / 'derivation.json', proof)
    return proof

def augment_source_catalog(packages, value, *, output=None):
    packages = copy.deepcopy(packages)
    manifest = json.loads(Path(value['manifest_path']).read_text())
    output = Path(output or Path(value['manifest_path']).parent / 'verified_original_windows')
    for window in manifest['windows']:
        if window['identity'] != 'original_reference':
            continue
        if window['source_sha256'] not in value['reference_sha256s']:
            raise ValueError('Supplemental window is not an admitted original reference')
        verified = None
        for package in packages.values():
            source = next((s for s in package['sources'] if s['source_sha256'] == window['source_sha256']), None)
            if not source:
                continue
            if verified is None:
                verified = _verified_original_window(window, output)
            board = verified['board']
            key = 'SUP_' + window['id']
            row = {'id': key, 'kind': 'sequence', 'path': board['path'], 'sha256': board['sha256'], 'source_id': source['id'], 'source_sha256': source['source_sha256'], 'interval_s': window['interval_s'], 'cells': verified['frames'], 'title': 'Diagnostic consecutive ORIGINAL frames: ' + window['id'], 'use_when': 'Recheck visible relations within this exact original-source window', 'transfer': 'Only source relations independently confirmed from the complete original video', 'exclude': 'No candidate pixels, original identity or architecture are automatic generation conditions', 'limits': window['limits'], 'selection_origin': 'supplemental diagnostic evidence; not initial model-selected learning evidence', 'derivation_receipt': str((output / window['id'] / 'derivation.json').resolve())}
            prior = package['catalog'].get(key)
            if prior and prior != row:
                raise ValueError('Supplemental source evidence ID changed')
            package['catalog'][key] = row
    return packages

def extract_exact_frames(source, folder, indices):
    """Decode real indexed video frames once; retain native source rasters."""
    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    needed = [i for i in sorted(set(indices)) if not (folder / f'frame_{i:06d}.png').is_file()]
    if needed:
        staged = folder / 'decode'
        staged.mkdir(exist_ok=True)
        selector = '+'.join(('eq(n\\,' + str(i) + ')' for i in needed))
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(source), '-vf', 'select=' + selector, '-vsync', '0', str(staged / 'decoded_%06d.png')], check=True)
        images = sorted(staged.glob('decoded_*.png'))
        if len(images) != len(needed):
            raise RuntimeError('Exact decoded frame count mismatch')
        for index, image in zip(needed, images):
            image.replace(folder / f'frame_{index:06d}.png')
    return {i: folder / f'frame_{i:06d}.png' for i in indices}

def make_board(frames, path):
    from PIL import Image
    from PIL import ImageDraw
    columns, cell_w, cell_h = (4, 416, 338)
    board = Image.new('RGB', (columns * cell_w, math.ceil(len(frames) / columns) * cell_h), '#eff1e9')
    draw = ImageDraw.Draw(board)
    for i, f in enumerate(frames):
        x, y = (i % columns * cell_w, i // columns * cell_h)
        draw.text((x + 8, y + 6), f"{i + 1:02d}  PTS {f['decoded_pts_s']:.3f}s  frame {f['decoded_frame_index']}", fill='#18251e')
        with Image.open(f['path']) as raw:
            tile = raw.convert('RGB')
            tile.thumbnail((400, 304))
            board.paste(tile, (x + (cell_w - tile.width) // 2, y + 29))
    board.save(path)
POLICY = "VISUAL EVIDENCE ROUTING: Read each reference's information,\nusage_instruction, narrative_role and stage_uses with its pixels. A still can\nsupply photographic style or lighting information; a sequence explains how\nsubject/camera staging and editorial order reveal information to the audience.\nState how that relationship helps the current viewing task, not merely which ID\nwas selected.\n Decide whether each current take benefits from\nsource pixels. Zero, one or several references are valid; repeated references are\nvalid when conditions match. No per-take selection or diversity quota. An empty\nselection needs a reason, not a substitute image. Only declared relationships\ntransfer; identity, architecture, pose, whole-board layout and source shot order\nare not automatic targets. Selected evidence is a limited implementation aid,\nnot the whole style. Critic also watches the source video, detects omissions and\nwrong selection, and may reject the guide itself. Never certify by ID presence.\nWhitebox: crop/axis/relative motion/occlusion/cut/event relations only; proxy\nmaterials and stiff joint motion do not transfer. First frame: only the opening\ntake's applicable light/tonal/color/focus relationships. Final video: approved\nfirst frame carries appearance; source stills/boards are author/reviewer-only,\nnever additional generator images. Continuous motion is verified in video. Descriptions and audit prose may be wrong: source pixels remain authoritative. Source camera height, focal length, shutter and depth numbers are unverified without source metadata; treat numerical implementations as design candidates, never as measured source facts.\n"

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def load_library(path, source):
    path, source = (Path(path), Path(source))
    data = json.loads(path.read_text())
    if data.get('status') != 'approved' or data.get('source_sha256') != digest(source):
        raise ValueError('Visual library is unapproved or belongs to different footage')
    catalog = {}
    for row in [*data.get('frames', []), *data.get('sequences', [])]:
        key = row['id']
        is_board = 'board' in row
        media = Path(row['board'] if is_board else row['path'])
        expected = row['board_sha256'] if is_board else row['sha256']
        if key in catalog or not media.is_file() or digest(media) != expected:
            raise ValueError('Duplicate or changed visual evidence: ' + key)
        catalog[key] = {**row, 'path': str(media), 'sha256': expected, 'kind': 'sequence' if is_board else 'style', 'source_sha256': data['source_sha256']}
    if not catalog:
        raise ValueError('Empty visual library')
    return {'manifest': str(path.resolve()), 'manifest_sha256': digest(path), 'source_sha256': data['source_sha256'], 'catalog': catalog}

def validate_routes(routes, library, duration, take_count):
    if not isinstance(routes, list) or len(routes) != take_count:
        raise ValueError('Visual routing must describe each intended take, including no-reference choices')
    cursor = 0.0
    for index, route in enumerate(routes, 1):
        span = route.get('target_interval_s')
        if route.get('take_index') != index or not isinstance(span, list) or len(span) != 2 or any((isinstance(v, bool) or not isinstance(v, (int, float)) or (not math.isfinite(v)) for v in span)) or (abs(span[0] - cursor) > 0.01) or (span[1] <= span[0]) or (span[1] > duration + 0.01):
            raise ValueError('Visual routing has invalid take coverage')
        cursor = span[1]
        if not route.get('viewing_task') or not route.get('selection_reason'):
            raise ValueError('Every reference/no-reference decision needs current context and rationale')
        selected = route.get('references')
        if not isinstance(selected, list):
            raise ValueError('references must be an explicit list, possibly empty')
        seen = set()
        for ref in selected:
            key = ref.get('id')
            if key not in library['catalog'] or key in seen:
                raise ValueError('Unknown/duplicate visual evidence ID')
            seen.add(key)
            if any((not isinstance(ref.get(k), str) or not ref[k].strip() for k in ('condition', 'transfer', 'exclude'))):
                raise ValueError('Selected reference needs condition, transfer and exclusions')
            stages = ref.get('stages')
            if not isinstance(stages, list) or not stages or any((s not in ('scene', 'storyboard', 'whitebox', 'first_frame', 'prompt', 'film') for s in stages)):
                raise ValueError('Invalid visual evidence stage')
            if library['catalog'][key]['kind'] == 'sequence' and 'first_frame' in stages:
                raise ValueError('A sequence board is not a first-frame style image')
            if index > 1 and 'first_frame' in stages:
                raise ValueError('Only take 1 can supply the PTS-zero first frame; later evidence needs an operative stage')
    if abs(cursor - duration) > 0.01:
        raise ValueError('Visual routing does not cover the complete target')
    return routes

def stage_evidence(inputs, stage):
    if stage not in ('scene', 'storyboard', 'whitebox', 'first_frame', 'prompt', 'film'):
        return ([], '')
    selection = inputs.get('director_visual_selection')
    if not selection:
        return ([], '')
    catalog = selection['library']['catalog']
    routes = selection['routes'][:1] if stage == 'first_frame' else selection['routes']
    images, uses = ([], [])
    for route in routes:
        refs = [{**ref, **{key: catalog[ref['id']][key] for key in ('information', 'usage_instruction', 'narrative_role', 'stage_uses') if key in catalog[ref['id']]}} for ref in route['references'] if stage in ref['stages']]
        uses.append({**route, 'references': refs})
        for ref in refs:
            item = catalog[ref['id']]
            path = item['path']
            if digest(path) != item['sha256']:
                raise ValueError('Selected visual evidence changed: ' + ref['id'])
            if path not in images:
                images.append(path)
    instruction = POLICY + '\nCURRENT STAGE ' + stage + '\nOPTIONAL TAKE ROUTES\n' + json.dumps(uses, ensure_ascii=False)
    instruction += '\nCURRENT NATIVE RULE SCOPE\n' + json.dumps(selection.get('rule_scope', {}), ensure_ascii=False)
    instruction += '\nAUTHOR/REVIEW MEDIA (not @image generator bindings)\n' + json.dumps([{'path': p, 'evidence_ids': [key for key, row in catalog.items() if row['path'] == p]} for p in images], ensure_ascii=False)
    return (images, instruction)

def opening_style_frames(selection):
    if not selection:
        return []
    catalog = selection['library']['catalog']
    return [{**catalog[ref['id']], 'source_interval_s': [catalog[ref['id']]['decoded_pts_s'], catalog[ref['id']]['decoded_pts_s'] + 0.04], 'stage': 'first_frame', 'use_in_image_model': True, 'selection_reason': ref['condition'], 'transfer': ref['transfer'], 'exclude': ref['exclude']} for ref in selection['routes'][0]['references'] if 'first_frame' in ref['stages'] and catalog[ref['id']]['kind'] == 'style']
