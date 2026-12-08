"""Build a reusable simple set and one cut timeline inside the Blender MCP process.

The model supplies JSON data. Only this checked-in script executes as Blender code.
VOL_PLAN_PATH, VOL_BASE_PATH, VOL_SOURCE_BLEND_PATH, VOL_OUTPUT_DIR and
VOL_FPS are set by the caller.
"""
import json
import math
from pathlib import Path
import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
plan = json.loads(Path(VOL_PLAN_PATH).read_text(encoding='utf-8'))
base_path = Path(VOL_BASE_PATH)
source_path = Path(VOL_SOURCE_BLEND_PATH) if VOL_SOURCE_BLEND_PATH else None
output_dir = Path(VOL_OUTPUT_DIR)
output_dir.mkdir(parents=True, exist_ok=True)

def color(value):
    return tuple((int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)))

def material(name, hex_color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color(hex_color), 1)
    mat.use_nodes = True
    shader = next((n for n in mat.node_tree.nodes if n.bl_idname == 'ShaderNodeBsdfPrincipled'))
    shader.inputs['Base Color'].default_value = (*color(hex_color), 1)
    shader.inputs['Roughness'].default_value = 0.85
    return mat

def add_primitive(spec):
    name = spec['name']
    xyz = spec['location']
    size = spec['size']
    if spec['shape'] == 'sphere':
        segments, rings = (12, 7)
        verts = [(math.sin(math.pi * j / rings) * math.cos(2 * math.pi * i / segments) / 2, math.sin(math.pi * j / rings) * math.sin(2 * math.pi * i / segments) / 2, math.cos(math.pi * j / rings) / 2) for j in range(rings + 1) for i in range(segments)]
        faces = [(j * segments + i, j * segments + (i + 1) % segments, (j + 1) * segments + (i + 1) % segments, (j + 1) * segments + i) for j in range(rings) for i in range(segments)]
    elif spec['shape'] == 'cylinder':
        count = 12
        verts = [(0.5 * math.cos(2 * math.pi * i / count), 0.5 * math.sin(2 * math.pi * i / count), z) for z in (-0.5, 0.5) for i in range(count)]
        faces = [tuple(range(count - 1, -1, -1)), tuple(range(count, 2 * count))]
        faces += [(i, (i + 1) % count, (i + 1) % count + count, i + count) for i in range(count)]
    else:
        verts = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
        faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    mesh = bpy.data.meshes.new('VOL_mesh_' + name)
    mesh.from_pydata([tuple((axis * extent for axis, extent in zip(vertex, size))) for vertex in verts], [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.location = xyz
    obj.data.materials.append(material('VOL_material_' + name, spec['color']))
    return obj

def aim_at(camera, target):
    camera.rotation_euler = (Vector(target) - camera.location).to_track_quat('-Z', 'Y').to_euler()
if source_path is not None and source_path.is_file():
    bpy.ops.wm.open_mainfile(filepath=str(source_path))
    scene = next((s for s in bpy.data.scenes if s.get('VOL_previs_asset')), bpy.context.scene)
elif base_path.is_file():
    bpy.ops.wm.open_mainfile(filepath=str(base_path))
    scene = next((s for s in bpy.data.scenes if s.get('VOL_previs_asset')), bpy.context.scene)
else:
    scene = bpy.data.scenes.new('VOL_BaseScene')
    if bpy.context.window is not None:
        bpy.context.window.scene = scene
    for old_scene in list(bpy.data.scenes):
        if old_scene != scene:
            bpy.data.scenes.remove(old_scene)
    for orphan in list(bpy.data.objects):
        if orphan.users == 0:
            bpy.data.objects.remove(orphan)
    scene['VOL_previs_asset'] = True
    scene.render.engine = 'BLENDER_EEVEE'
    scene.world = bpy.data.worlds.new('VOL_WhiteboxWorld')
    scene.world.use_nodes = True
    background = next((n for n in scene.world.node_tree.nodes if n.bl_idname == 'ShaderNodeBackground'))
    background.inputs[0].default_value = (*color(plan['scene']['ambient_color']), 1)
    background.inputs[1].default_value = plan['scene'].get('ambient_strength', 0.3)
    for obj in plan['scene']['objects']:
        add_primitive(obj)
    bpy.context.view_layer.update()
    for spec in plan['scene']['objects']:
        if spec.get('parent'):
            child = scene.objects[spec['name']]
            parent = scene.objects[spec['parent']]
            child.parent = parent
            child.matrix_parent_inverse = parent.matrix_world.inverted()
    key = plan['scene']['key_light']
    lamp = bpy.data.lights.new('VOL_key_light', 'AREA')
    lamp.energy = key['energy']
    lamp.color = color(key['color'])
    lamp.shape = 'DISK'
    lamp.size = key.get('size', 3)
    light_obj = bpy.data.objects.new('VOL_key_light', lamp)
    scene.collection.objects.link(light_obj)
    light_obj.location = key['location']
    light_obj.rotation_euler = (Vector(key.get('target', [0, 0, 1])) - light_obj.location).to_track_quat('-Z', 'Y').to_euler()
    for index, practical in enumerate(plan['scene'].get('practical_lights') or []):
        bulb = bpy.data.lights.new(f'VOL_practical_{index}', 'POINT')
        bulb.energy = practical['energy']
        bulb.color = color(practical['color'])
        if hasattr(bulb, 'shadow_soft_size'):
            bulb.shadow_soft_size = practical.get('radius', 0.25)
        bulb_obj = bpy.data.objects.new(f'VOL_practical_{index}', bulb)
        scene.collection.objects.link(bulb_obj)
        bulb_obj.location = practical['location']
    base_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(base_path))
scene.name = 'VOL_Whitebox_Previz'
scene.render.resolution_x = 960
scene.render.resolution_y = 540
scene.render.resolution_percentage = 100
scene.render.fps = VOL_FPS
scene.render.image_settings.file_format = 'PNG'
scene.render.filepath = str(output_dir / 'frames' / 'frame_')
actors = {}
actor_parts = {}
positions = {}
pose_states = {}
actor_offsets = {}
for obj in list(scene.objects):
    if obj.name.startswith(('VOL_actor_', 'VOL_part_')):
        bpy.data.objects.remove(obj, do_unlink=True)

def actor_part(actor_id, suffix, shape, xyz, size, hex_color, parent):
    part = add_primitive({'name': f'VOL_part_{actor_id}_{suffix}', 'shape': shape, 'location': xyz, 'size': size, 'color': hex_color})
    part.parent = parent
    return part
for spec in plan['characters']:
    actor_id = spec['id']
    xy = spec['start_xy']
    actor_name = 'VOL_actor_' + actor_id
    seated = spec.get('pose') == 'seated'
    base_z = (0.74 if seated else 0.95) + float(spec.get('height_offset', 0))
    torso = add_primitive({'name': actor_name, 'shape': 'box', 'location': [xy[0], xy[1], base_z], 'size': [0.43, 0.29, 0.66], 'color': spec['color']})
    skin = '#dec4aa'
    dark = '#303847'
    parts = [actor_part(actor_id, 'head', 'sphere', [0, 0, 0.48], [0.31, 0.31, 0.31], skin, torso)]
    for side, x in (('left', -0.32), ('right', 0.32)):
        parts.append(actor_part(actor_id, f'arm_{side}', 'box', [x, 0, -0.05], [0.17, 0.23, 0.58], spec['color'], torso))
        parts.append(actor_part(actor_id, f'leg_{side}', 'box', [x * 0.43, -0.19 if seated else 0, -0.51], [0.18, 0.52 if seated else 0.26, 0.43 if seated else 0.78], dark, torso))
    cue = spec.get('role_cue', 'none')
    if cue == 'hat':
        parts.append(actor_part(actor_id, 'hat_brim', 'cylinder', [0, 0, 0.67], [0.46, 0.46, 0.06], dark, torso))
        parts.append(actor_part(actor_id, 'hat_crown', 'cylinder', [0, 0, 0.79], [0.3, 0.3, 0.24], dark, torso))
    elif cue == 'coat':
        parts.append(actor_part(actor_id, 'coat', 'box', [0, 0.035, -0.48], [0.53, 0.34, 0.53], spec['color'], torso))
    elif cue == 'bag':
        parts.append(actor_part(actor_id, 'bag', 'box', [0.45, -0.03, -0.28], [0.31, 0.22, 0.42], '#74553d', torso))
    elif cue == 'notebook':
        parts.append(actor_part(actor_id, 'notebook', 'box', [0.31, -0.24, -0.13], [0.28, 0.35, 0.05], '#eee4c8', torso))
    actors[actor_id] = torso
    actor_parts[actor_id] = [torso, *parts]
    positions[actor_id] = list(xy)
    pose_states[actor_id] = spec.get('pose', 'standing')
    actor_offsets[actor_id] = float(spec.get('height_offset', 0))

def set_actor_pose(actor_id, pose, at):
    torso = actors[actor_id]
    torso.location.z = {'standing': 0.95, 'seated': 0.74, 'kneeling': 0.61}[pose] + actor_offsets[actor_id]
    torso.rotation_euler.x = -0.18 if pose == 'kneeling' else 0
    torso.keyframe_insert(data_path='location', frame=at)
    torso.keyframe_insert(data_path='rotation_euler', frame=at)
    for side, x in (('left', -0.32), ('right', 0.32)):
        leg = scene.objects[f'VOL_part_{actor_id}_leg_{side}']
        leg.location = (x * 0.43, (-0.2 if side == 'left' else -0.4) if pose == 'kneeling' else -0.19 if pose == 'seated' else 0, -0.36 if pose == 'kneeling' else -0.51)
        leg.scale = [1, 1.7, 0.65] if pose == 'kneeling' else [1, 1, 1]
        leg.keyframe_insert(data_path='location', frame=at)
        leg.keyframe_insert(data_path='scale', frame=at)
for change in plan.get('opening_set_changes') or []:
    obj = scene.objects[change['object']]
    if 'location' in change:
        obj.location = change['location']
    if 'scale' in change:
        obj.scale = change['scale']
    if 'visible' in change:
        obj.hide_render = not change['visible']
    if 'rotation_deg' in change:
        obj.rotation_euler = [math.radians(value) for value in change['rotation_deg']]
frame = 1
cuts = []
for shot_index, shot in enumerate(plan['shots']):
    count = VOL_SHOT_FRAMES[shot_index]
    first, last = (frame, frame + count - 1)

    def move_frames(move):
        duration = float(shot['duration_s'])
        start_s = float(move.get('start_s', 0))
        end_s = float(move.get('end_s', duration))
        return (first + round((last - first) * start_s / duration), first + round((last - first) * end_s / duration))
    visible = set(shot['visible_actors']) if 'visible_actors' in shot else set(actors)
    actor_moves = {move['actor']: move for move in shot.get('moves', [])}
    pose_moves = {move['actor']: move for move in shot.get('pose_moves', [])}
    for actor_id, obj in actors.items():
        xy = positions[actor_id]
        obj.location = (xy[0], xy[1], obj.location.z)
        obj.keyframe_insert(data_path='location', frame=first)
        set_actor_pose(actor_id, pose_states[actor_id], first)
        if actor_id in actor_moves:
            start_at, _ = move_frames(actor_moves[actor_id])
            if start_at > first:
                obj.keyframe_insert(data_path='location', frame=start_at)
        for part in actor_parts[actor_id]:
            part.hide_render = actor_id not in visible
            part.keyframe_insert(data_path='hide_render', frame=first)
    for move in actor_moves.values():
        actor_id = move['actor']
        _, end_at = move_frames(move)
        positions[actor_id] = list(move['end_xy'])
        obj = actors[actor_id]
        obj.location = (*positions[actor_id], obj.location.z)
        obj.keyframe_insert(data_path='location', frame=end_at)
    for move in pose_moves.values():
        actor_id = move['actor']
        start_at, end_at = move_frames(move)
        if start_at > first:
            set_actor_pose(actor_id, pose_states[actor_id], start_at)
        set_actor_pose(actor_id, move['end_pose'], end_at)
        pose_states[actor_id] = move['end_pose']
    for actor_id, obj in actors.items():
        xy = positions[actor_id]
        obj.location = (xy[0], xy[1], obj.location.z)
        obj.keyframe_insert(data_path='location', frame=last)
        set_actor_pose(actor_id, pose_states[actor_id], last)
        for part in actor_parts[actor_id]:
            part.hide_render = actor_id not in visible
            part.keyframe_insert(data_path='hide_render', frame=last)
    for move in shot.get('object_moves', []):
        obj = scene.objects[move['object']]
        obj.keyframe_insert(data_path='location', frame=first)
        start_at, end_at = move_frames(move)
        if start_at > first:
            obj.keyframe_insert(data_path='location', frame=start_at)
        obj.location = move['end_location']
        obj.keyframe_insert(data_path='location', frame=end_at)
        if end_at < last:
            obj.keyframe_insert(data_path='location', frame=last)
    for move in shot.get('object_rotations', []):
        obj = scene.objects[move['object']]
        obj.keyframe_insert(data_path='rotation_euler', frame=first)
        start_at, end_at = move_frames(move)
        if start_at > first:
            obj.keyframe_insert(data_path='rotation_euler', frame=start_at)
        obj.rotation_euler = [math.radians(value) for value in move['end_rotation_deg']]
        obj.keyframe_insert(data_path='rotation_euler', frame=end_at)
        if end_at < last:
            obj.keyframe_insert(data_path='rotation_euler', frame=last)
    for move in shot.get('object_oscillations', []):
        obj = scene.objects[move['object']]
        axis = {'X': 0, 'Y': 1, 'Z': 2}[move['axis']]
        rest = list(obj.rotation_euler)
        start_at, end_at = move_frames(move)
        obj.keyframe_insert(data_path='rotation_euler', frame=first)
        if start_at > first:
            obj.keyframe_insert(data_path='rotation_euler', frame=start_at)
        span = max(1, end_at - start_at)
        for at in range(start_at + 1, end_at):
            phase = (at - start_at) / span
            envelope = min(1.0, phase * 10, (1 - phase) * 10)
            angle = math.sin(2 * math.pi * float(move['cycles']) * phase + math.radians(float(move.get('phase_deg', 0)))) * math.radians(float(move['amplitude_deg'])) * envelope
            obj.rotation_euler[axis] = rest[axis] + angle
            obj.keyframe_insert(data_path='rotation_euler', frame=at)
        obj.rotation_euler = rest
        obj.keyframe_insert(data_path='rotation_euler', frame=end_at)
        if end_at < last:
            obj.keyframe_insert(data_path='rotation_euler', frame=last)
    for move in shot.get('object_scale_moves', []):
        obj = scene.objects[move['object']]
        obj.keyframe_insert(data_path='scale', frame=first)
        start_at, end_at = move_frames(move)
        if start_at > first:
            obj.keyframe_insert(data_path='scale', frame=start_at)
        obj.scale = move['end_scale']
        obj.keyframe_insert(data_path='scale', frame=end_at)
        if end_at < last:
            obj.keyframe_insert(data_path='scale', frame=last)
    data = bpy.data.cameras.new('VOL_camera_' + shot['id'])
    data.lens = float(shot['camera']['lens_mm'])
    camera = bpy.data.objects.new(data.name, data)
    scene.collection.objects.link(camera)
    camera_spec = shot['camera']
    move_start, move_end = move_frames({'start_s': camera_spec.get('motion_start_s', 0), 'end_s': camera_spec.get('motion_end_s', shot['duration_s'])})
    camera_states = [(first, camera_spec['start'], camera_spec['target_start']), (move_start, camera_spec['start'], camera_spec['target_start']), (move_end, camera_spec['end'], camera_spec['target_end']), (last, camera_spec['end'], camera_spec['target_end'])]
    for at, position, target in camera_states:
        camera.location = position
        aim_at(camera, target)
        camera.keyframe_insert(data_path='location', frame=at)
        camera.keyframe_insert(data_path='rotation_euler', frame=at)
    if scene.camera is None:
        scene.camera = camera
    marker = scene.timeline_markers.new('CUT_' + shot['id'], frame=first)
    marker.camera = camera
    cuts.append({'shot': shot['id'], 'start_frame': first, 'end_frame': last, 'purpose': shot['purpose']})
    frame = last + 1
scene.frame_start = 1
scene.frame_end = frame - 1
for shot, cut in zip(plan['shots'], cuts):
    visible = set(shot['visible_actors']) if 'visible_actors' in shot else set(actors)
    if not visible:
        continue
    camera = scene.timeline_markers.get('CUT_' + shot['id']).camera
    sample_frames = {cut['start_frame'], (cut['start_frame'] + cut['end_frame']) // 2, cut['end_frame']}
    missing = set(visible)
    observations = []
    for sample in sample_frames:
        scene.frame_set(sample)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for actor_id in list(missing):
            actor = actors[actor_id]
            if actor.hide_render:
                continue
            for target_obj in (actor, actor_parts[actor_id][1]):
                target = target_obj.matrix_world.translation
                projected = world_to_camera_view(scene, camera, target)
                if not (projected.z > 0 and 0 <= projected.x <= 1 and (0 <= projected.y <= 1)):
                    observations.append(f'frame={sample} actor={actor_id} outside screen=({projected.x:.2f},{projected.y:.2f})')
                    continue
                direction = target - camera.location
                hit, _, _, _, blocker, _ = scene.ray_cast(depsgraph, camera.location, direction.normalized(), distance=direction.length)
                if not hit or (blocker is not None and (blocker.name == actor.name or blocker.name.startswith(f'VOL_part_{actor_id}_'))):
                    missing.discard(actor_id)
                    break
                observations.append(f"frame={sample} actor={actor_id} blocked_by={(blocker.name if blocker else '?')}")
        if not missing:
            break
    if missing:
        raise ValueError('Declared actors not visible in shot ' + shot['id'] + ': ' + ', '.join(sorted(missing)) + ': ' + '; '.join(observations[:6]))
scene.frame_set(1)
blend_path = output_dir / 'whitebox.blend'
bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
(output_dir / 'cuts.json').write_text(json.dumps(cuts, indent=2), encoding='utf-8')
scene.frame_set(scene.frame_end)
render_frames = scene.frame_end
for obj in list(scene.objects):
    if obj.animation_data is not None:
        obj.animation_data_clear()
    if obj.type == 'CAMERA':
        bpy.data.objects.remove(obj, do_unlink=True)
scene.timeline_markers.clear()
scene.camera = None
scene.frame_start = 1
scene.frame_end = 1
state_path = output_dir / 'end_state.blend'
bpy.ops.wm.save_as_mainfile(filepath=str(state_path))
result = {'blend_path': str(blend_path), 'frames': render_frames, 'camera_cuts': cuts, 'end_positions': positions, 'end_poses': pose_states, 'end_scales': {obj.name: list(obj.scale) for obj in scene.objects if obj.type == 'MESH' and (not obj.name.startswith(('VOL_actor_', 'VOL_part_')))}, 'state_blend_path': str(state_path)}
