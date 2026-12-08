"""Production Blender MCP transport and local/remote media rendering."""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
BLENDER_BIN = Path('/Applications/Blender.app/Contents/MacOS/Blender')
from tools.stage_resources import resource_stage
from tools.stage_resources import operation_budget

@resource_stage('blender')
def execute_blender_mcp(code: str, *, port: int | None=None, host: str | None=None, timeout: int=90) -> dict:
    """Use the add-on's NUL-delimited bridge at the configured endpoint."""
    from tools.blender_remote import endpoint
    host, port = endpoint(host, port)
    request = json.dumps({'type': 'execute', 'strict_json': True, 'code': code}).encode() + b'\x00'
    with socket.create_connection((host, port), timeout=10) as conn:
        conn.settimeout(timeout)
        conn.sendall(request)
        response = bytearray()
        while b'\x00' not in response:
            block = conn.recv(65536)
            if not block:
                raise RuntimeError(f'Blender MCP bridge closed before responding at {host}:{port} (received {len(response)} bytes without the NUL terminator)')
            response.extend(block)
            if response.startswith(b'HTTP/') and b'\n' in response:
                status = response.split(b'\n', 1)[0].rstrip(b'\r').decode('ascii', errors='replace')[:200]
                raise RuntimeError(f'Blender MCP endpoint {host}:{port} returned {status}; expected NUL-delimited JSON. Check the network proxy, VPN route, or Blender host/port.')
    payload = json.loads(response.split(b'\x00', 1)[0])
    if payload.get('status') != 'ok':
        raise RuntimeError(f"Blender MCP failed: {payload.get('message', payload)}")
    return payload['result']

def _render_frame_sequence(command, log_path, frame_dir, *, stall_timeout=90):
    """Stop only this render if it makes no frame progress for too long."""
    with log_path.open('w') as log:
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        progress, last_progress = (None, time.monotonic())
        try:
            while True:
                try:
                    code = process.wait(timeout=2)
                    if code:
                        raise subprocess.CalledProcessError(code, command)
                    return
                except subprocess.TimeoutExpired:
                    files = list(frame_dir.glob('frame_*.png'))
                    current = (len(files), max((p.stat().st_mtime_ns for p in files), default=0))
                    if current != progress:
                        progress, last_progress = (current, time.monotonic())
                    elif time.monotonic() - last_progress >= stall_timeout:
                        raise TimeoutError(f'Blender made no frame progress for {stall_timeout}s')
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()

def _render_remote_cli(client, command, log_path, output, *, extra_outputs=(), stall_timeout=90):
    """Run an isolated CLI process on the MCP host and retrieve its products.

    The interactive Blender session only starts/polls the child. Rendering never
    blocks its main thread or replaces the user's open project.
    """
    blend = Path(command[command.index('-b') + 1])
    if str(blend) == '--factory-startup':
        blend = Path(command[command.index('--factory-startup') + 1])
    remote_blend = client.upload(blend)
    destinations = [Path(output), *(Path(path) for path in extra_outputs)]
    job_id = uuid.uuid4().hex
    remote = client.call(f"import tempfile\nfrom pathlib import Path\n_vol_render_root = Path(tempfile.mkdtemp(prefix='vol_render_'))\nresult = {{'root': str(_vol_render_root), 'outputs': [str(_vol_render_root / name) for name in {[path.name for path in destinations]!r}], 'log': str(_vol_render_root / 'blender.log')}}\n")
    expression = command[command.index('--python-expr') + 1]
    for local_path, remote_path in zip(destinations, remote['outputs']):
        for local_name in {str(local_path), str(local_path.resolve())}:
            expression = expression.replace(repr(local_name), repr(remote_path))
    remote_script = None
    try:
        with tempfile.TemporaryDirectory(prefix='vol_render_expression_') as directory:
            script = Path(directory) / 'render.py'
            script.write_text(expression, encoding='utf-8')
            remote_script = client.upload(script)
        args = command[1:command.index('--python-expr')]
        args = [remote_blend if value == str(blend) else value for value in args]
        args += ['--python', remote_script, *command[command.index('--python-expr') + 2:]]
        launched = client.call(f"\nimport bpy, builtins, subprocess, os\n_vol_jobs = getattr(builtins, '_vol_remote_render_jobs', {{}})\nbuiltins._vol_remote_render_jobs = _vol_jobs\n_vol_log = open({remote['log']!r}, 'wb')\n_vol_command = [bpy.app.binary_path] + {args!r}\ntry:\n    _vol_process = subprocess.Popen(_vol_command, stdout=_vol_log, stderr=subprocess.STDOUT,\n                                    start_new_session=(os.name != 'nt'))\nexcept BaseException:\n    _vol_log.close()\n    raise\n_vol_jobs[{job_id!r}] = (_vol_process, _vol_log)\nresult = {{'pid': _vol_process.pid, 'command': _vol_command}}\n")
        progress, last_progress = (None, time.monotonic())
        while True:
            state = client.call(f"\nimport builtins\nfrom pathlib import Path\n_vol_process, _vol_log = builtins._vol_remote_render_jobs[{job_id!r}]\n_vol_files = [{remote['log']!r}] + {remote['outputs']!r}\nresult = {{'returncode': _vol_process.poll(),\n          'progress': [Path(path).stat().st_size if Path(path).is_file() else 0 for path in _vol_files]}}\n", timeout=30)
            if state['returncode'] is not None:
                if state['returncode']:
                    raise subprocess.CalledProcessError(state['returncode'], launched['command'])
                break
            current = tuple(state['progress'])
            if current != progress:
                progress, last_progress = (current, time.monotonic())
            elif time.monotonic() - last_progress >= stall_timeout:
                raise TimeoutError(f'Remote Blender made no render progress for {stall_timeout}s')
            time.sleep(2)
        for remote_path, local_path in zip(remote['outputs'], destinations):
            client.download(remote_path, local_path)
        return {'host': client.host, 'port': client.port, 'command': launched['command'], 'render_expression_sha256': hashlib.sha256(expression.encode()).hexdigest()}
    finally:
        try:
            client.call(f"\nimport builtins, os, signal\n_vol_job = getattr(builtins, '_vol_remote_render_jobs', {{}}).pop({job_id!r}, None)\nif _vol_job is not None:\n    _vol_process, _vol_log = _vol_job\n    try:\n        if _vol_process.poll() is None:\n            try:\n                if os.name == 'nt':\n                    _vol_process.kill()\n                else:\n                    os.killpg(_vol_process.pid, signal.SIGKILL)\n            except ProcessLookupError:\n                pass\n            _vol_process.wait(timeout=10)\n    finally:\n        _vol_log.close()\nresult = {{'cleaned': True}}\n", timeout=30)
        except Exception:
            pass
        finally:
            try:
                client.download(remote['log'], Path(log_path))
            except Exception:
                pass
            try:
                cleanup = 'import shutil\nfrom pathlib import Path\n'
                if remote_script:
                    cleanup += f'Path({remote_script!r}).unlink(missing_ok=True)\n'
                cleanup += f"shutil.rmtree({remote['root']!r}, ignore_errors=True)\nresult = {{'cleaned': True}}\n"
                client.call(cleanup, timeout=30)
            except Exception:
                pass

def _render_cli(command, log_path, output, *, extra_outputs=(), stall_timeout=90):
    """Select the configured Blender host without changing render validation."""
    from tools.blender_remote import RemoteBlender
    client = RemoteBlender()
    if client.remote:
        return _render_remote_cli(client, command, log_path, output, extra_outputs=extra_outputs, stall_timeout=stall_timeout)
    if stall_timeout == 90:
        return _render_direct_mp4(command, log_path, output)
    return _render_direct_mp4(command, log_path, output, stall_timeout=stall_timeout)

@resource_stage('blender')
@operation_budget(limit_env='VOL_WHITEBOX_RENDER_LIMIT', ledger_env='VOL_WHITEBOX_RENDER_BUDGET_PATH')
def render_video(blend: Path, output_dir: Path, *, fps: int, frames: int, width: int=960, height: int=540, render_samples: int=8, shading: str | None=None, workbench_shadows: bool=True, workbench_color: str='single') -> Path:
    """Render animation directly with Blender's MPEG4/H264 encoder."""
    if shading not in (None, 'neutral_workbench'):
        raise ValueError('Unsupported whitebox render shading: ' + repr(shading))
    if type(workbench_shadows) is not bool or (shading is None and (not workbench_shadows)):
        raise ValueError('workbench_shadows requires a boolean and neutral_workbench shading')
    if workbench_color not in ('single', 'grayscale') or (shading is None and workbench_color != 'single'):
        raise ValueError('workbench_color requires single or grayscale with neutral_workbench shading')
    shading_expression = ''
    shading_record = {'render_shading': 'source', 'render_engine': 'inherit_from_source_blend'}
    if shading == 'neutral_workbench':
        if output_dir.resolve() == blend.resolve().parent:
            raise ValueError('Neutral Workbench requires a separate output directory')
        shading_record = {'render_shading': shading, 'render_engine': 'BLENDER_WORKBENCH', 'workbench_shadows': workbench_shadows, 'workbench_color': workbench_color}
        shading_expression = f"""; s.render.engine='BLENDER_WORKBENCH'; sh=s.display.shading; sh.light='STUDIO'; sh.color_type='SINGLE'; sh.single_color=(0.55,0.55,0.55); sh.background_type='WORLD'; sh.show_shadows={workbench_shadows!r}; sh.show_cavity=True; sh.cavity_type='BOTH'; s.render.film_transparent=False; exec("if s.world is None: s.world=bpy.data.worlds.new('Neutral Workbench')"); s.world.color=(0.18,0.18,0.18); s.view_settings.view_transform='Standard'; s.view_settings.look='None'; s.view_settings.exposure=0; s.view_settings.gamma=1"""
        if workbench_color == 'grayscale':
            shading_expression += '; sh.color_type=\'MATERIAL\'; exec("for m in bpy.data.materials:\\n r,g,b,a=m.diffuse_color; v=.2126*r+.7152*g+.0722*b; m.diffuse_color=(v,v,v,a)")'
    if os.environ.get('VOL_WHITEBOX_WIDTH') or os.environ.get('VOL_WHITEBOX_HEIGHT'):
        width = int(os.environ['VOL_WHITEBOX_WIDTH'])
        height = int(os.environ['VOL_WHITEBOX_HEIGHT'])
        if width <= 0 or height <= 0 or width % 2 or height % 2:
            raise ValueError('Whitebox dimensions must be positive even integers')
    if type(render_samples) is not int or render_samples < 1:
        raise ValueError('render_samples must be a positive integer')
    output_dir.mkdir(parents=True, exist_ok=True)
    out = output_dir / 'whitebox_cuts.mp4'
    staged = output_dir / 'whitebox_rendering.mp4'
    bound = {'source_blend': str(blend.resolve()), 'source_blend_sha256': hashlib.sha256(blend.read_bytes()).hexdigest() if blend.is_file() else None}
    cuts = output_dir / 'cuts.json'
    if cuts.is_file():
        bound.update(cuts=str(cuts.resolve()), cuts_sha256=hashlib.sha256(cuts.read_bytes()).hexdigest())
    attempts = []
    sizes = [(width, height)]
    if (width, height) != (960, 540) and os.environ.get('VOL_WHITEBOX_STRICT_RESOLUTION') != '1':
        sizes.append((960, 540))
    for index, (render_w, render_h) in enumerate(sizes):
        staged.unlink(missing_ok=True)
        expression = f"""import bpy; s=bpy.context.scene; exec("if hasattr(s, 'eevee') and hasattr(s.eevee, 'taa_render_samples'): s.eevee.taa_render_samples={render_samples}"); exec("if hasattr(s, 'cycles'): s.cycles.samples={render_samples}"); s.render.resolution_x={render_w}; s.render.resolution_y={render_h}; s.render.resolution_percentage=100; s.render.fps={fps}; s.render.fps_base=1; exec("if hasattr(s.render.image_settings, 'media_type'): s.render.image_settings.media_type='VIDEO'"); s.render.image_settings.file_format='FFMPEG'; s.render.ffmpeg.format='MPEG4'; s.render.ffmpeg.codec='H264'; s.render.ffmpeg.constant_rate_factor='HIGH'; s.render.ffmpeg.audio_codec='NONE'; s.render.filepath={str(staged.resolve())!r}; s.render.use_file_extension=True""" + shading_expression
        command = [str(BLENDER_BIN), '-b', str(blend), '--python-exit-code', '1', '--python-expr', expression, '-a']
        log = output_dir / ('blender_render.log' if index == 0 else 'blender_render_fallback.log')
        try:
            execution = _render_cli(command, log, staged)
            if execution is not None:
                bound['render_execution'] = execution
            probe = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,nb_read_frames', '-of', 'json', str(staged)], capture_output=True, text=True)
            if probe.returncode:
                size = staged.stat().st_size if staged.exists() else -1
                raise RuntimeError(f'ffprobe failed for staged video (size={size}): {probe.stderr.strip()}')
            stream = json.loads(probe.stdout)['streams'][0]
            if int(stream['nb_read_frames']) != frames or (stream['width'], stream['height']) != (render_w, render_h):
                raise RuntimeError(f'Unexpected rendered video metadata: {stream}')
            if bound['source_blend_sha256'] is not None and hashlib.sha256(blend.read_bytes()).hexdigest() != bound['source_blend_sha256']:
                raise RuntimeError('Source blend changed while rendering the whitebox')
            if bound.get('cuts_sha256') and hashlib.sha256(cuts.read_bytes()).hexdigest() != bound['cuts_sha256']:
                raise RuntimeError('Source cuts changed while rendering the whitebox')
            staged.replace(out)
        except (TimeoutError, subprocess.CalledProcessError, RuntimeError, KeyError, IndexError, ValueError) as exc:
            if staged.is_file():
                staged.replace(output_dir / 'whitebox_rendering.failed.mp4')
            attempts.append({'width': render_w, 'height': render_h, 'error': str(exc)})
            (output_dir / 'whitebox_render_resolution.json').write_text(json.dumps({'requested': [width, height], 'encoder': 'blender-direct-mp4', 'eevee_render_samples': render_samples, 'attempts': attempts, **shading_record}, indent=2))
            if index + 1 == len(sizes):
                raise
            print(f'[previs] direct MP4 render failed; falling back to 960x540: {exc}', flush=True)
            continue
        attempts.append({'width': render_w, 'height': render_h, 'status': 'rendered'})
        (output_dir / 'whitebox_render_resolution.json').write_text(json.dumps({'requested': [width, height], 'actual': [render_w, render_h], 'eevee_render_samples': render_samples, 'encoder': 'blender-direct-mp4', 'fallback': index > 0, 'attempts': attempts, **shading_record, **bound, 'video': str(out.resolve()), 'video_sha256': hashlib.sha256(out.read_bytes()).hexdigest()}, indent=2))
        return out

def validate_source_render_metadata(blend: Path, metadata: Path, source_dimensions: tuple[int, int], *, video: Path | None=None) -> dict:
    """Bind an actual CLI render's dimensions to its source and decoded video."""
    blend, metadata = (Path(blend).resolve(), Path(metadata).resolve())
    data = json.loads(metadata.read_text())
    actual = list(source_dimensions)
    video = Path(video).resolve() if video else metadata.parent / 'whitebox_cuts.mp4'
    attempts = data.get('attempts') or []
    if len(actual) != 2 or any((type(value) is not int or value <= 0 for value in actual)) or data.get('encoder') != 'blender-direct-mp4' or (data.get('actual') != actual) or (not attempts) or (attempts[-1].get('status') != 'rendered') or ([attempts[-1].get('width'), attempts[-1].get('height')] != actual) or (Path(data.get('source_blend') or '').resolve() != blend) or (data.get('source_blend_sha256') != hashlib.sha256(blend.read_bytes()).hexdigest()) or (Path(data.get('video') or '').resolve() != video) or (data.get('video_sha256') != hashlib.sha256(video.read_bytes()).hexdigest()):
        raise ValueError('actual source render dimensions or media bindings disagree')
    if data.get('cuts_sha256'):
        cuts = metadata.parent / 'cuts.json'
        if Path(data.get('cuts') or '').resolve() != cuts or data['cuts_sha256'] != hashlib.sha256(cuts.read_bytes()).hexdigest():
            raise ValueError('actual source render cuts binding changed')
    return data

@resource_stage('blender')
def render_first_frame_hd(blend: Path, output: Path, *, camera: str, width: int, height: int, samples: int=16, source_dimensions: tuple[int, int] | None=None, source_render_metadata: Path | None=None, include_entity_projection: bool=True) -> dict:
    """Render frame 1; optional mesh-envelope projections never certify visible pixels."""
    from PIL import Image
    blend, output = (Path(blend).resolve(), Path(output).resolve())
    if not blend.is_file():
        raise FileNotFoundError(blend)
    if not camera or min(width, height, samples) <= 0:
        raise ValueError('HD frame needs an actual camera, positive dimensions and samples')
    if output.suffix.lower() != '.png' or output == blend:
        raise ValueError('HD frame output must be a separate PNG')
    if type(include_entity_projection) is not bool:
        raise ValueError('include_entity_projection must be an explicit boolean')
    accepted_render = None
    if source_dimensions is not None or source_render_metadata is not None:
        if source_dimensions is None or source_render_metadata is None:
            raise ValueError('actual video render dimensions require their bound render metadata')
        accepted_render = validate_source_render_metadata(blend, source_render_metadata, source_dimensions)
        probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'json', accepted_render['video']], check=True, capture_output=True, text=True)
        stream = json.loads(probe.stdout)['streams'][0]
        if (stream['width'], stream['height']) != tuple(source_dimensions):
            raise ValueError('decoded accepted video disagrees with its render dimensions')
        if width * source_dimensions[1] != height * source_dimensions[0]:
            raise ValueError('HD dimensions must preserve the actual accepted video render aspect')
    output.parent.mkdir(parents=True, exist_ok=True)
    source_sha = hashlib.sha256(blend.read_bytes()).hexdigest()
    staged = output.with_name(output.stem + '.rendering.png')
    metadata = output.with_suffix('.render.json')
    staged_metadata = metadata.with_name(metadata.stem + '.rendering.json')
    staged.unlink(missing_ok=True)
    staged_metadata.unlink(missing_ok=True)
    projection_code = "\nfrom mathutils import Vector\nfrom bpy_extras.object_utils import world_to_camera_view\nimport math\nrender_collection_objects = set()\ndef collect_render_objects(collection):\n    if collection.hide_render:\n        return\n    render_collection_objects.update(obj.name for obj in collection.objects)\n    for child in collection.children:\n        collect_render_objects(child)\ncollect_render_objects(scene.collection)\ngroups = {}\nprojection_supported = camera.data.type in ('PERSP', 'ORTHO')\ndepsgraph = bpy.context.evaluated_depsgraph_get()\nfor obj in sorted(bpy.context.view_layer.objects, key=lambda x: x.name):\n    if not projection_supported or obj.type != 'MESH' or obj.hide_render or obj.name not in render_collection_objects:\n        continue\n    roots, parent = [], obj\n    while parent is not None:\n        if parent.name.startswith('VOL_entity_'):\n            roots.append(parent)\n        parent = parent.parent\n    if roots:\n        root = roots[0]\n        key = 'object:' + root.name\n        definition = {'kind': 'ancestor_root', 'object': root.name,\n                      'membership': 'actual mesh beneath its nearest native entity root; nested entity roots stay separate'}\n        declared = {k: root.get(k) for k in ('entity_id', 'vol_entity_id', 'VOL_entity_id')\n                    if isinstance(root.get(k), str) and root.get(k)}\n        if declared:\n            definition['declared_properties'] = declared\n    else:\n        collections = sorted(c.name for c in obj.users_collection\n                             if c.name.startswith('VOL_ENTITY_'))\n        if not collections:\n            continue\n        key = 'collection:' + collections[0]\n        definition = {'kind': 'entity_collection', 'collection': collections[0],\n                      'membership': 'actual mesh members; first sorted entity collection if multiply linked'}\n    group = groups.setdefault(key, {'group_id': key, 'definition': definition,\n                                    'mesh_objects': [], '_corners': []})\n    evaluated = obj.evaluated_get(depsgraph)\n    if len(evaluated.bound_box) != 8:\n        continue\n    corners = [world_to_camera_view(scene, camera,\n                evaluated.matrix_world @ Vector(corner)) for corner in evaluated.bound_box]\n    group['mesh_objects'].append(obj.name)\n    group['_corners'].extend((float(c.x), float(1.0-c.y), float(c.z)) for c in corners)\nentities = []\nfor key in sorted(groups):\n    group = groups[key]\n    corners = group.pop('_corners')\n    if not corners:\n        continue\n    group.update(corner_count=len(corners), bbox_xyxy=None,\n                 clipped_bbox_xyxy=None, intersects_frame_bbox=None)\n    if not all(math.isfinite(v) for corner in corners for v in corner):\n        group['projection_status'] = 'nonfinite_projection_unverified'\n    elif all(c[2] <= 0 for c in corners):\n        group['projection_status'] = 'outside_camera_halfspace'\n        group['intersects_frame_bbox'] = False\n    elif any(c[2] <= camera.data.clip_start for c in corners):\n        group['projection_status'] = 'crosses_near_camera_plane_unverified'\n    elif all(c[2] >= camera.data.clip_end for c in corners):\n        group['projection_status'] = 'beyond_far_clip'\n        group['intersects_frame_bbox'] = False\n    else:\n        bounds = [min(c[0] for c in corners), min(c[1] for c in corners),\n                  max(c[0] for c in corners), max(c[1] for c in corners)]\n        intersects = (bounds[2] > 0 and bounds[3] > 0\n                      and bounds[0] < 1 and bounds[1] < 1)\n        group.update(bbox_xyxy=bounds, intersects_frame_bbox=intersects,\n                     projection_status='projected_bbox_only' if intersects else 'offscreen_bbox')\n        if intersects:\n            group['clipped_bbox_xyxy'] = [max(0.,bounds[0]),max(0.,bounds[1]),\n                                         min(1.,bounds[2]),min(1.,bounds[3])]\n    entities.append(group)\nrecord['entity_projection_support'] = {\n    'version': 'frame1-entity-mesh-bbox-v1', 'frame': 1, 'camera': camera.name,\n    'projection_status': 'supported' if projection_supported else 'unsupported_camera_type',\n    'coordinate_system': 'top-left normalized xyxy; x right, y down; image rectangle [0,0,1,1]',\n    'method': 'union of projected eight local bound_box corners per evaluated mesh, transformed by its evaluated matrix_world',\n    'entity_groups': entities,\n    'not_occlusion_segmentation': True, 'pixel_authority': 'the actual rendered source PNG',\n    'image_approved': False,\n    'limits': ['Coarse mesh envelopes, not exact silhouettes, anatomy landmarks, visible-pixel masks or image-quality admission.',\n               'Bounds may extend outside [0,1]; clipping is bookkeeping, never permission to reframe or bring offscreen objects into view.',\n               'Positive frame intersection does not prove visibility through other objects; actual PNG governs occlusion and crop.',\n               'Only directly evaluated scene mesh objects in recognized native entity roots/collections are included; unexpanded instances are not enumerated.',\n               'Render/collection hide flags and active view-layer membership are considered; no camera-ray visibility or depth-buffer test is performed.']}\n" if include_entity_projection else ''
    expression = f"\nimport bpy, json\nfrom pathlib import Path\nscene = bpy.context.scene\ncamera = scene.objects.get({camera!r})\nif camera is None or camera.type != 'CAMERA':\n    raise ValueError('Selected opening camera is missing')\nscene.frame_set(1)\nbpy.context.view_layer.update()\nscene.camera = camera\nbefore = {{'resolution': [scene.render.resolution_x, scene.render.resolution_y],\n          'resolution_percentage': scene.render.resolution_percentage,\n          'pixel_aspect': [scene.render.pixel_aspect_x, scene.render.pixel_aspect_y]}}\nif {accepted_render is None!r} and scene.render.resolution_x * {int(height)} != scene.render.resolution_y * {int(width)}:\n    raise ValueError('HD dimensions must preserve the saved source render aspect')\nif scene.render.use_border or scene.render.use_crop_to_border:\n    raise ValueError('Border-rendered sources need an explicit supported HD render policy')\nscene.render.resolution_x = {int(width)}\nscene.render.resolution_y = {int(height)}\nscene.render.resolution_percentage = 100\nif hasattr(scene, 'eevee') and hasattr(scene.eevee, 'taa_render_samples'):\n    scene.eevee.taa_render_samples = {int(samples)}\nif hasattr(scene, 'cycles'):\n    scene.cycles.samples = {int(samples)}\nif hasattr(scene.render.image_settings, 'media_type'):\n    scene.render.image_settings.media_type = 'IMAGE'\nscene.render.image_settings.file_format = 'PNG'\nscene.render.filepath = {str(staged)!r}\nscene.render.use_file_extension = True\nbpy.ops.render.render(write_still=True)\nrecord = {{'frame': 1, 'camera': camera.name, 'width': {int(width)}, 'height': {int(height)},\n          'samples': {int(samples)}, 'engine': scene.render.engine, 'source_render_settings': before,\n          'camera_matrix_world': [list(row) for row in camera.matrix_world],\n          'lens_mm': camera.data.lens, 'sensor_fit': camera.data.sensor_fit,\n          'sensor_width': camera.data.sensor_width, 'sensor_height': camera.data.sensor_height,\n          'camera_type': camera.data.type, 'camera_shift': [camera.data.shift_x, camera.data.shift_y],\n          'saved_source': False, 'quality_only': True}}\n{projection_code}\nPath({str(staged_metadata)!r}).write_text(json.dumps(record, indent=2) + '\\n')\n"
    command = [str(BLENDER_BIN), '-b', '--factory-startup', str(blend), '--python-exit-code', '1', '--python-expr', expression]
    try:
        execution = _render_cli(command, output.with_suffix('.render.log'), staged, extra_outputs=(staged_metadata,))
        if hashlib.sha256(blend.read_bytes()).hexdigest() != source_sha:
            raise RuntimeError('HD render changed the accepted source blend')
        with Image.open(staged) as image:
            if image.size != (width, height):
                raise RuntimeError('HD renderer returned incorrect dimensions')
            image.verify()
        record = json.loads(staged_metadata.read_text())
        record.update(source_blend=str(blend), source_blend_sha256=source_sha, image_sha256=hashlib.sha256(staged.read_bytes()).hexdigest(), output=str(output), command=command[:7] + ['<quality-only still expression>'], render_aspect_basis='accepted_video_render' if accepted_render else 'saved_source', render_expression_sha256=hashlib.sha256(expression.encode()).hexdigest())
        if execution is not None:
            record.update(render_execution=execution, command=execution['command'], render_expression_sha256=execution['render_expression_sha256'])
        if accepted_render is not None:
            record.update(source_dimensions=list(source_dimensions), source_render_metadata=str(Path(source_render_metadata).resolve()), source_render_metadata_sha256=hashlib.sha256(Path(source_render_metadata).read_bytes()).hexdigest(), accepted_video_render=accepted_render)
        staged.replace(output)
        metadata.write_text(json.dumps(record, indent=2) + '\n')
        return record
    finally:
        staged.unlink(missing_ok=True)
        staged_metadata.unlink(missing_ok=True)

def _render_direct_mp4(command, log_path, output, *, stall_timeout=90):
    """Track Blender log/output growth without producing a PNG sequence."""
    with log_path.open('w') as log:
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        progress, last_progress = (None, time.monotonic())
        try:
            while True:
                try:
                    code = process.wait(timeout=2)
                    if code:
                        raise subprocess.CalledProcessError(code, command)
                    return
                except subprocess.TimeoutExpired:
                    current = (log_path.stat().st_size, output.stat().st_size if output.exists() else 0)
                    if current != progress:
                        progress, last_progress = (current, time.monotonic())
                    elif time.monotonic() - last_progress >= stall_timeout:
                        raise TimeoutError(f'Blender made no render progress for {stall_timeout}s')
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
