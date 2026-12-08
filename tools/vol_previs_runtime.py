"""Blender-side lifecycle/inspection for LLM-authored code (not a geometry builder).

The caller supplies VOL_REQUEST. Scene and shot geometry/animation are authored
by the model; this module only loads, observes, checkpoints and exports them.
"""
import contextlib
import hashlib
import io
import json
import math
import traceback
from pathlib import Path
import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix
from mathutils import Vector

def _whitebox_surface_shader(owner, output_id, shader_id):
    owner.use_nodes = True
    tree = owner.node_tree
    target = {'BLENDER_EEVEE': 'EEVEE', 'CYCLES': 'CYCLES'}.get(bpy.context.scene.render.engine, 'ALL')
    output = tree.get_output_node(target)
    if output is None:
        output = tree.nodes.new(output_id)
        output.target = target
        output.is_active_output = True
    surface = output.inputs['Surface']
    if surface.is_linked and surface.links[0].from_node.bl_idname == shader_id:
        return surface.links[0].from_node
    shader = tree.nodes.new(shader_id)
    tree.links.new(shader.outputs[0], surface)
    return shader

def _set_flat_shader_input(shader, name, value):
    socket = shader.inputs[name]
    for link in list(socket.links):
        shader.id_data.links.remove(link)
    socket.default_value = value

def set_whitebox_material(material, rgb, roughness=0.8):
    """Set a flat linear RGB color on the active surface and viewport swatch."""
    shader = _whitebox_surface_shader(material, 'ShaderNodeOutputMaterial', 'ShaderNodeBsdfPrincipled')
    color = (*rgb, 1.0)
    _set_flat_shader_input(shader, 'Base Color', color)
    _set_flat_shader_input(shader, 'Roughness', roughness)
    material.diffuse_color = color

def set_whitebox_world(world, rgb, strength=1.0):
    """Set linear RGB on the background linked to the active World output."""
    shader = _whitebox_surface_shader(world, 'ShaderNodeOutputWorld', 'ShaderNodeBackground')
    _set_flat_shader_input(shader, 'Color', (*rgb, 1.0))
    _set_flat_shader_input(shader, 'Strength', strength)

def _inactive_whitebox_colors():
    """Find competing flat colors wired to inactive outputs for the same target."""

    def flat_color(output, shader_type, socket_names):
        surface = output.inputs['Surface']
        if not surface.is_linked:
            return None
        shader = surface.links[0].from_node
        if shader.type != shader_type or any((shader.inputs[name].is_linked for name in socket_names)):
            return None
        color = tuple(shader.inputs[socket_names[0]].default_value)
        return color + tuple((shader.inputs[name].default_value for name in socket_names[1:]))
    unused = set()
    for owners, output_type, shader_type, sockets in ((bpy.data.materials, 'OUTPUT_MATERIAL', 'BSDF_PRINCIPLED', ('Base Color',)), (bpy.data.worlds, 'OUTPUT_WORLD', 'BACKGROUND', ('Color', 'Strength'))):
        for owner in owners:
            if not owner.use_nodes or owner.node_tree is None:
                continue
            outputs = [node for node in owner.node_tree.nodes if node.type == output_type]
            active = {node.target: flat_color(node, shader_type, sockets) for node in outputs if node.is_active_output}
            for node in outputs:
                if node.is_active_output or active.get(node.target) is None:
                    continue
                color = flat_color(node, shader_type, sockets)
                if color is not None and color != active[node.target]:
                    unused.add((output_type, owner.name))
    return unused

def _entity_geometry(obj):
    """Rest geometry/rig identity, independent of pose, animation and world position."""
    data = {'type': obj.type}
    if obj.type == 'MESH':
        data.update(vertices=[list(v.co) for v in obj.data.vertices], faces=[list(p.vertices) for p in obj.data.polygons])
    elif obj.type == 'ARMATURE':
        data['bones'] = [{'name': b.name, 'parent': b.parent.name if b.parent else None, 'head': list(b.head_local), 'tail': list(b.tail_local), 'matrix': [list(row) for row in b.matrix_local]} for b in obj.data.bones]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

def _entity_parts(root):
    return [root, *root.children_recursive]

def _normalize_entity(asset):
    """Bake one uniform physical-size correction before a master is frozen.

    Transform mesh coordinates and rest bones together; retain object transforms
    and parenting so both skinning and rigid bone attachments remain usable.
    This is an asset construction operation, never a shot operation.
    """
    bpy.context.view_layer.update()
    root = bpy.context.scene.objects[asset['root_object']]
    parts = _entity_parts(root)
    for obj in parts:
        if obj.type == 'MESH' and obj.data.shape_keys:
            for key in obj.data.shape_keys.key_blocks[1:]:
                key.value = 0.0
            obj.active_shape_key_index = 0
    bpy.context.view_layer.update()
    matrices = {obj: obj.matrix_world.copy() for obj in parts}
    points = [obj.matrix_world @ v.co for obj in parts if obj.type == 'MESH' for v in obj.data.vertices]
    if not points:
        raise ValueError('Entity library needs visible mesh geometry')
    bottom, top = (min((v.z for v in points)), max((v.z for v in points)))
    height = float(asset['height_m'])
    if not math.isfinite(top - bottom) or top - bottom <= 0 or (not 0.001 <= height <= 100):
        raise ValueError('Entity normalization needs finite positive physical height')
    factor = height / (top - bottom)
    transform = Matrix.Translation((0, 0, -bottom * factor)) @ Matrix.Scale(factor, 4)
    for obj in parts:
        if obj.type in ('MESH', 'ARMATURE'):
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            local = matrices[obj].inverted() @ transform @ matrices[obj]
            if obj.type == 'MESH':
                obj.data.transform(local, shape_keys=True)
                obj.data.update()
            else:
                obj.data.transform(local)
    bpy.context.view_layer.update()
    for obj in parts:
        if obj.parent is not None and obj.parent_type == 'BONE':
            bone = obj.parent.pose.bones[obj.parent_bone]
            parent_world = obj.parent.matrix_world @ bone.matrix @ Matrix.Translation((0, bone.length, 0))
            obj.matrix_parent_inverse = parent_world.inverted()
            obj.matrix_basis = matrices[obj]
        else:
            obj.matrix_world = matrices[obj]
        obj.update_tag(refresh={'OBJECT'})
        bpy.context.view_layer.update()
    return {'uniform_factor': factor, 'original_height_m': top - bottom, 'original_base_z_m': bottom}

def _validate_entity(asset):
    scene = bpy.context.scene
    bpy.context.view_layer.update()
    root = scene.objects.get(asset['root_object'])
    collection = bpy.data.collections.get(asset['collection'])
    if root is None or root.type != 'EMPTY' or root.parent is not None:
        raise ValueError('Entity asset requires its own unparented EMPTY root')
    parts = _entity_parts(root)
    if collection is None or set(collection.all_objects) != set(parts):
        raise ValueError('Entity library collection must contain exactly its root hierarchy')
    if set(scene.objects) != set(parts):
        raise ValueError('Entity asset must not contain extra objects, cameras or lights')
    if root.location.length > 1e-05 or root.rotation_euler.to_matrix().to_quaternion().angle > 1e-05:
        raise ValueError('Entity root must be at the origin in its neutral orientation')
    for obj in parts:
        if obj != root and (not obj.name.startswith(root.name + '_')):
            raise ValueError('Entity part names must be prefixed by its root name: ' + obj.name)
        if any((not math.isfinite(v) or abs(v - 1) > 1e-05 for v in obj.scale)):
            raise ValueError('Entity object scale must be baked to unit: ' + obj.name)
        if obj.animation_data or (obj.data and getattr(obj.data, 'animation_data', None)):
            raise ValueError('Entity library cannot contain shot animation: ' + obj.name)
        if obj.type not in ('EMPTY', 'MESH', 'ARMATURE'):
            raise ValueError('Entity library supports EMPTY, MESH and ARMATURE objects only')
    if asset.get('articulated'):
        rig = scene.objects.get(asset.get('rig_object', ''))
        if rig not in parts or rig.type != 'ARMATURE' or (not rig.data.bones):
            raise ValueError('Articulated Entity requires a nonempty armature under its root')
    points = []
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in parts:
        if obj.type == 'MESH':
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            try:
                points.extend((evaluated.matrix_world @ v.co for v in mesh.vertices))
            finally:
                evaluated.to_mesh_clear()
    if not points:
        raise ValueError('Entity library needs visible mesh geometry')
    lower = [min((point[i] for point in points)) for i in range(3)]
    upper = [max((point[i] for point in points)) for i in range(3)]
    dimensions = [upper[i] - lower[i] for i in range(3)]
    height = float(asset['height_m'])
    if not all((math.isfinite(v) and v > 0 for v in dimensions)):
        raise ValueError('Entity geometry must have finite, nonzero dimensions')
    if abs(dimensions[2] - height) > max(0.005, height * 0.05):
        raise ValueError(f'Entity measured height {dimensions[2]:.3f}m differs from declared {height:.3f}m')
    if abs(lower[2]) > max(0.005, height * 0.02):
        raise ValueError('Entity feet/base must rest on z=0')
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 1.0
    return {'dimensions_m': dimensions, 'bounds_m': [lower, upper], 'objects': [{'name': obj.name, 'type': obj.type, 'geometry_sha256': _entity_geometry(obj), 'scale': list(obj.scale), 'bones': [b.name for b in obj.data.bones] if obj.type == 'ARMATURE' else []} for obj in parts]}

def _append_entities(plan, assets):
    scene = bpy.context.scene
    if abs(scene.unit_settings.scale_length - 1.0) > 1e-06:
        raise ValueError('Scene and Entity libraries must both use meters (scale_length=1)')
    scene.unit_settings.system = 'METRIC'
    for actor in plan.get('characters', []):
        entity_id = actor.get('entity_id')
        asset = assets.get(entity_id)
        if asset is None:
            raise ValueError('Actor requires a reusable Entity library: ' + str(entity_id))
        if actor['root_object'] != asset['root_object']:
            raise ValueError('Actor root must match the shared Entity library root')
        matches = [obj for obj in scene.objects if obj.get('vol_entity_id') == entity_id]
        root = scene.objects.get(asset['root_object'])
        if root is not None or matches:
            if root is None or len(matches) != 1 or matches[0] != root or (root.get('vol_entity_asset_fingerprint') != asset['fingerprint']):
                raise ValueError('Inherited actor has no matching Entity library; rebuild its upstream whitebox: ' + entity_id)
            continue
        if hashlib.sha256(Path(asset['blend_path']).read_bytes()).hexdigest() != asset['blend_sha256']:
            raise ValueError('Entity library bytes changed: ' + entity_id)
        with bpy.data.libraries.load(asset['blend_path'], link=False) as (source, target):
            if asset['collection'] not in source.collections:
                raise ValueError('Entity library collection missing: ' + entity_id)
            target.collections = [asset['collection']]
        collection = target.collections[0]
        scene.collection.children.link(collection)
        root = scene.objects.get(asset['root_object'])
        if root is None:
            raise ValueError('Entity library root name collided: ' + entity_id)
        root['vol_entity_id'] = entity_id
        root['vol_entity_asset_fingerprint'] = asset['fingerprint']
        root['vol_entity_asset_objects'] = json.dumps(asset['objects'])
    _validate_entity_instances(plan, assets)

def _validate_entity_instances(plan, assets, *, geometry=True):
    """Shot code can pose/animate assets, but cannot replace or resize their anatomy."""
    if not assets:
        return
    scene = bpy.context.scene
    for actor in plan.get('characters', []):
        asset = assets.get(actor.get('entity_id'))
        root = scene.objects.get(actor['root_object'])
        if not asset or root is None or root.get('vol_entity_asset_fingerprint') != asset['fingerprint']:
            raise ValueError('Shot replaced or omitted its shared Entity asset: ' + actor['id'])
        parts = {obj.name: obj for obj in _entity_parts(root)}
        expected = {obj['name']: obj for obj in asset['objects']}
        if not set(expected).issubset(parts):
            raise ValueError('Shot removed or reparented Entity body parts: ' + actor['id'])
        for name, spec in expected.items():
            obj = parts[name]
            if geometry and _entity_geometry(obj) != spec['geometry_sha256']:
                raise ValueError('Shot changed Entity rest geometry or bone proportions: ' + name)
            if any((not math.isfinite(a) or abs(a - b) > 0.0001 for a, b in zip(obj.scale, spec['scale']))):
                raise ValueError('Shot resized Entity body parts: ' + name)
            if any((not math.isfinite(v) or abs(v - 1) > 0.0001 for v in obj.matrix_world.to_scale())):
                raise ValueError('Entity inherited non-unit scale from its parents: ' + name)
            if obj.type == 'ARMATURE' and any((not math.isfinite(v) or abs(v - 1) > 0.0001 for bone in obj.pose.bones for v in bone.scale)):
                raise ValueError('Shot resized Entity pose bones: ' + name)

def _validate_entity_timeline(plan, counts):
    assets = plan.get('entity_assets') or {}
    if not assets:
        return
    scene = bpy.context.scene
    frame = scene.frame_current
    try:
        _validate_entity_instances(plan, assets)
        for sample in range(1, sum(counts) + 1):
            scene.frame_set(sample)
            bpy.context.view_layer.update()
            _validate_entity_instances(plan, assets, geometry=False)
    finally:
        scene.frame_set(frame)

def _entity_preview(asset, path, view):
    measured = _validate_entity(asset)
    scene = bpy.context.scene
    lower, upper = measured['bounds_m']
    center = Vector([(a + b) / 2 for a, b in zip(lower, upper)])
    extent = max(measured['dimensions_m'])
    direction = Vector((0, -1, 0.12) if view == 'front' else (1, -1.5, 0.5)).normalized()
    camera_data = bpy.data.cameras.new('VOL_EntityInspectionCamera')
    camera = bpy.data.objects.new('VOL_EntityInspectionCamera', camera_data)
    scene.collection.objects.link(camera)
    camera.location = center + direction * extent * 3
    camera.rotation_euler = (center - camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera.data.type, camera.data.ortho_scale = ('ORTHO', extent * 1.35)
    scene.camera = camera
    for direction, energy in (((-1, -2, 3), 500), ((2, 1, 2), 300)):
        light_data = bpy.data.lights.new('VOL_EntityInspectionLight', 'AREA')
        light = bpy.data.objects.new('VOL_EntityInspectionLight', light_data)
        scene.collection.objects.link(light)
        light.location = center + Vector(direction) * extent
        light.rotation_euler = (center - light.location).to_track_quat('-Z', 'Y').to_euler()
        light.data.energy, light.data.shape, light.data.size = (energy * extent * extent, 'DISK', extent * 2)
    if scene.world is None:
        scene.world = bpy.data.worlds.new('Entity inspection world')
    scene.world.color = (0.15, 0.15, 0.15)
    scene.render.resolution_x = scene.render.resolution_y = 512
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return {'preview': path, 'asset': measured}

def _manifest():
    bpy.context.view_layer.update()
    scene = bpy.context.scene
    objects = []
    for obj in scene.objects:
        objects.append({'name': obj.name, 'type': obj.type, 'parent': obj.parent.name if obj.parent else None, 'position': list(obj.matrix_world.translation), 'rotation': list(obj.rotation_euler), 'scale': list(obj.scale), 'dimensions': list(obj.dimensions), 'entity_id': obj.get('vol_entity_id'), 'entity_asset_fingerprint': obj.get('vol_entity_asset_fingerprint'), 'animation': bool(obj.animation_data), 'constraints': [c.type for c in obj.constraints], 'bones': [b.name for b in obj.data.bones] if obj.type == 'ARMATURE' else []})
    return {'blender_version': bpy.app.version_string, 'render_engines': [item.identifier for item in scene.render.bl_rna.properties['engine'].enum_items], 'scene': scene.name, 'objects': objects, 'frame': scene.frame_current, 'frame_start': scene.frame_start, 'frame_end': scene.frame_end, 'fps': scene.render.fps, 'camera': scene.camera.name if scene.camera else None, 'markers': [{'name': m.name, 'frame': m.frame, 'camera': m.camera.name if m.camera else None} for m in scene.timeline_markers]}

def _timeline(plan, counts):
    scene = bpy.context.scene
    cuts, first = ([], 1)
    for marker in list(scene.timeline_markers):
        if marker.name.startswith('CUT_'):
            scene.timeline_markers.remove(marker)
    for take, count in zip(plan['shots'], counts):
        name = take['camera_object']
        camera = scene.objects.get(name)
        if camera is None or camera.type != 'CAMERA':
            raise ValueError('missing generated camera: ' + name)
        marker = scene.timeline_markers.new('CUT_' + take['id'], frame=first)
        marker.camera = camera
        if first == 1:
            scene.camera = camera
        cuts.append({'shot': take['id'], 'start_frame': first, 'end_frame': first + count - 1, 'camera': name})
        first += count
    scene.frame_start, scene.frame_end = (1, first - 1)
    scene.render.fps = int(plan.get('fps', 12))
    scene.render.fps_base = 1
    scene.render.resolution_x, scene.render.resolution_y = (960, 540)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    return cuts

def _actor_parts(root, actor_roots):
    """Keep attached entities separate while following their transform parents."""
    if root is None:
        return []
    parts = []
    for obj in (root, *root.children_recursive):
        owner = obj
        while owner != root and owner.name not in actor_roots:
            owner = owner.parent
        if owner == root:
            parts.append(obj)
    return parts

def _projected_bounds(scene, camera, objects, depsgraph):
    projection, _ = _photography_projection(scene, camera, objects, depsgraph, None, collect_samples=False)
    return projection

def _frame_projection(plan, camera, actor_ids=None):
    """Report what the active camera projects, without making a quality decision."""
    scene = bpy.context.scene
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    camera = camera.evaluated_get(depsgraph)
    actors = {}
    actor_roots = {actor.get('root_object') for actor in plan.get('characters', [])}
    for actor in plan.get('characters', []):
        if actor_ids is not None and actor['id'] not in actor_ids:
            continue
        root = scene.objects.get(actor.get('root_object', ''))
        parts = _actor_parts(root, actor_roots)
        actors[actor['id']] = _projected_bounds(scene, camera, parts, depsgraph)
        if root:
            position = root.evaluated_get(depsgraph).matrix_world.translation
            actors[actor['id']].update(world_position=[round(v, 3) for v in position], camera_distance_m=round((position - camera.matrix_world.translation).length, 3))
    landmarks = {}
    for item in plan.get('scene_read', {}).get('landmarks', []):
        names = item.get('object_names', [])
        landmarks[item.get('name', 'landmark')] = _projected_bounds(scene, camera, [scene.objects.get(name) for name in names], depsgraph)
    forward = camera.matrix_world.to_quaternion() @ Vector((0.0, 0.0, -1.0))
    return {'camera': camera.name, 'camera_world_position': [round(v, 3) for v in camera.matrix_world.translation], 'camera_world_forward': [round(v, 3) for v in forward], 'horizontal_fov_deg': round(math.degrees(camera.data.angle_x), 2), 'actors': actors, 'landmarks': landmarks}

def _camera_motion_evidence(plan, take, cut, camera):
    scene = bpy.context.scene
    first, last = (cut['start_frame'], cut['end_frame'])
    frames = sorted({round(first + i * (last - first) / 8) for i in range(9)})
    actors = set(take['visible_actors'])
    samples = []
    for frame in frames:
        scene.frame_set(frame)
        sample = _frame_projection(plan, camera, actor_ids=actors)
        landmarks = [(name, data) for name, data in sample['landmarks'].items() if data['inside_fraction'] > 0]
        landmarks.sort(key=lambda item: item[1]['depth_m'])
        sample['landmarks'] = dict(landmarks[:2] + landmarks[-2:])
        sample['frame'] = frame
        sample['time_s'] = round((frame - 1) / scene.render.fps, 3)
        samples.append(sample)
    return samples

def _visible_actor(scene, camera, root, depsgraph, actor_roots=()):
    return _visible_meshes(scene, camera, _actor_parts(root, actor_roots), depsgraph)

def _visible_meshes(scene, camera, objects, depsgraph, *, surface_hit=False):
    parts = [obj for obj in objects if obj.type == 'MESH' and (not obj.hide_render)]
    for part in parts:
        evaluated = part.evaluated_get(depsgraph)
        if evaluated.hide_render:
            continue
        corners = [evaluated.matrix_world @ Vector(c) for c in evaluated.bound_box]
        targets = [sum(corners, Vector()) / 8, sum((corners[i] for i in (1, 3, 5, 7)), Vector()) / 4]
        vertices = evaluated.data.vertices
        if vertices:
            count = min(48, len(vertices))
            indices = sorted({round(i * (len(vertices) - 1) / max(1, count - 1)) for i in range(count)})
            targets.extend((evaluated.matrix_world @ vertices[i].co for i in indices))
        for target in targets:
            projected = world_to_camera_view(scene, camera, target)
            if projected.z <= 0 or not (0 <= projected.x <= 1 and 0 <= projected.y <= 1):
                continue
            if surface_hit and (not camera.data.clip_start <= projected.z <= camera.data.clip_end):
                continue
            direction = target - camera.matrix_world.translation
            hit, _, _, _, hit_obj, _ = scene.ray_cast(depsgraph, camera.matrix_world.translation, direction.normalized(), distance=direction.length + 0.01)
            if hit and hit_obj is not None and (hit_obj.original in parts) or (not hit and (not surface_hit)):
                return True
    return False

def _photography_key(screen):
    if 'feature' in screen:
        return 'feature/' + screen['feature']
    if 'part' in screen:
        return screen['entity'] + '/' + screen['part']
    return None

def _clip_polygon(points, planes):
    for distance in planes:
        if not points:
            break
        clipped = []
        previous = points[-1]
        d_previous = distance(previous)
        for point in points:
            d_point = distance(point)
            if (d_previous < 0) != (d_point < 0):
                clipped.append(previous.lerp(point, d_previous / (d_previous - d_point)))
            if d_point >= 0:
                clipped.append(point)
            previous, d_previous = (point, d_point)
        points = clipped
    return points

def _surface_point(obj, coordinates):
    """Find a point on the evaluated mesh within 2 mm in world space."""
    transform = [tuple(row) for row in obj.matrix_world][:3]
    linear = [row[:3] for row in transform]

    def subtract(a, b):
        return tuple((x - y for x, y in zip(a, b)))

    def dot(a, b):
        return math.fsum((x * y for x, y in zip(a, b)))

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    mesh = obj.data
    mesh.calc_loop_triangles()
    relative = []
    for vertex in mesh.vertices:
        offset = subtract(vertex.co, coordinates)
        relative.append(tuple((dot(row, offset) for row in linear)))
    tolerance = 0.002
    closest, best_squared = (None, tolerance ** 2)
    for triangle in mesh.loop_triangles:
        a, b, c = (relative[i] for i in triangle.vertices)
        if any((min(x, y, z) > tolerance or max(x, y, z) < -tolerance for x, y, z in zip(a, b, c))):
            continue
        normal = cross(subtract(b, a), subtract(c, a))
        norm_squared = dot(normal, normal)
        if not norm_squared:
            continue
        plane_scale = dot(a, normal) / norm_squared
        plane = tuple((value * plane_scale for value in normal))
        if dot(plane, plane) > best_squared:
            continue
        edges = [(start, subtract(end, start)) for start, end in ((a, b), (b, c), (c, a))]
        if all((dot(cross(edge, subtract(plane, start)), normal) >= 0 for start, edge in edges)):
            candidates = [plane]
        else:
            candidates = []
            for start, edge in edges:
                fraction = max(0.0, min(1.0, -dot(start, edge) / dot(edge, edge)))
                candidates.append(tuple((x + fraction * delta for x, delta in zip(start, edge))))
        for point in candidates:
            squared = dot(point, point)
            if squared <= best_squared:
                closest, best_squared = (point, squared)
    if closest is None:
        raise ValueError(f'Photography witness must lie on the mesh surface: {obj.name} {coordinates}')
    return Vector(tuple((dot(row, coordinates) + transform[i][3] + closest[i] for i, row in enumerate(linear))))

def _photography_projection(scene, camera, objects, depsgraph, surface_points, *, collect_samples=True):
    """Project clipped faces and return actual geometric witnesses for visibility rays."""
    camera_world = camera.matrix_world.normalized()
    to_camera = camera_world.inverted()
    perspective = camera.data.type != 'ORTHO'

    def depth_scale(point):
        return -point.z if perspective else 1.0
    view = camera.data.view_frame(scene=scene)
    x0, x1 = sorted({point.x / depth_scale(point) for point in view})
    y0, y1 = sorted({point.y / depth_scale(point) for point in view})
    near = camera.data.clip_start
    depth_planes = (lambda p: -p.z - near, lambda p: camera.data.clip_end + p.z)
    image_planes = (lambda p: p.x - x0 * depth_scale(p), lambda p: x1 * depth_scale(p) - p.x, lambda p: p.y - y0 * depth_scale(p), lambda p: y1 * depth_scale(p) - p.y)

    def bounds(points):
        if not points:
            return None
        x = [(point.x / depth_scale(point) - x0) / (x1 - x0) for point in points]
        y = [(point.y / depth_scale(point) - y0) / (y1 - y0) for point in points]
        return [min(x), min(y), max(x), max(y)]
    projected, in_view, samples = ([], [], [])
    for original in objects:
        if original is None or original.type != 'MESH' or original.hide_render:
            continue
        obj = original.evaluated_get(depsgraph)
        if obj.hide_render:
            continue
        if surface_points:
            for xyz in surface_points.get(original.name, []):
                point = to_camera @ _surface_point(obj, xyz)
                if all((plane(point) >= 0 for plane in depth_planes)):
                    projected.append(point)
                    if all((plane(point) >= 0 for plane in image_planes)):
                        in_view.append(point)
                        if collect_samples:
                            samples.append((original, point))
            continue
        matrix = to_camera @ obj.matrix_world
        mesh = obj.data
        mesh.calc_loop_triangles()
        vertices = [matrix @ vertex.co for vertex in mesh.vertices]
        for triangle in mesh.loop_triangles:
            face = _clip_polygon([vertices[i] for i in triangle.vertices], depth_planes)
            projected.extend(face)
            clipped = _clip_polygon(face, image_planes)
            if clipped:
                in_view.extend(clipped)
                if collect_samples:
                    samples.append((original, sum(clipped, Vector()) / len(clipped)))
    raw_bounds = bounds(projected)
    viewport = bounds(in_view)
    if viewport is not None:
        viewport = [max(0.0, min(1.0, value)) for value in viewport]
    result = {'in_front': raw_bounds is not None, 'screen_bounds': raw_bounds, 'viewport_bounds': viewport, 'inside_fraction': 0.0, 'viewport_height': 0.0, 'viewport_width': 0.0}
    if raw_bounds is not None:
        result['depth_m'] = round(min((-point.z for point in projected)), 3)
    if viewport is not None:
        left, bottom, right, top = viewport
        area = (raw_bounds[2] - raw_bounds[0]) * (raw_bounds[3] - raw_bounds[1])
        result.update(viewport_height=round(top - bottom, 3), viewport_width=round(right - left, 3), inside_fraction=(right - left) * (top - bottom) / area if area else 1.0)
    return (result, samples)

def _photography_visibility(scene, camera, objects, depsgraph, samples, *, local_scope):
    """Check first-hit evidence; an unresolved ray does not establish occlusion."""
    perspective = camera.data.type != 'ORTHO'
    transform = camera.matrix_world.normalized()
    near = camera.data.clip_start
    occluded = tested = 0
    limit = min(48, len(samples))
    indices = {round(i * (len(samples) - 1) / max(1, limit - 1)) for i in range(limit)}
    for index in sorted(indices):
        obj, point = samples[index]
        origin = point * (near / -point.z) if perspective else Vector((point.x, point.y, -near))
        origin, target = (transform @ origin, transform @ point)
        direction = target - origin
        if direction.length <= 1e-07:
            continue
        hit, location, _, _, hit_obj, _ = scene.ray_cast(depsgraph, origin, direction.normalized(), distance=direction.length + 0.003)
        tested += 1
        if not hit or hit_obj is None or hit_obj.hide_render:
            continue
        if local_scope:
            if hit_obj.original == obj and (location - target).length <= 0.003:
                return (True, 'visible_surface_point')
        elif hit_obj.original in objects:
            return (True, 'visible_mesh_surface')
        if (location - origin).length < direction.length - 0.003:
            occluded += 1
    if tested and occluded == tested:
        return (False, 'sampled_occlusion')
    return (None, 'unverified')

def _photography_objects(plan, scene):
    """Resolve observed mesh names; mesh membership cannot certify semantic identity."""
    bindings = plan.get('photography_bindings')
    actors = {actor.get('entity_id') or actor['id']: actor['root_object'] for actor in plan['characters']}
    actor_roots = set(actors.values())
    resolved = {}
    for take_id, contract in (plan.get('photography_targets') or {}).items():
        for target in contract.get('visual_targets', []):
            screen = target.get('screen') or {}
            key = _photography_key(screen)
            if key is None:
                continue
            label = f'{take_id} photography binding {key}'
            binding = bindings.get(key) if isinstance(bindings, dict) else None
            names = binding.get('object_names') if isinstance(binding, dict) else None
            if not isinstance(names, list) or not names or any((not isinstance(name, str) or not name.strip() for name in names)):
                raise ValueError(f"{label}: set result['photography_bindings'][{key!r}] to {{'object_names': [observed MESH names]}}")
            objects = [scene.objects.get(name) for name in names]
            for name, obj in zip(names, objects):
                if obj is None or obj.type != 'MESH':
                    raise ValueError(f'{label}: {name!r} is not a MESH in the current scene')
            if 'part' in screen:
                root = scene.objects.get(actors.get(screen['entity'], ''))
                owned = _actor_parts(root, actor_roots)
                if any((obj not in owned for obj in objects)):
                    raise ValueError(f"{label}: meshes must belong to entity {screen['entity']!r}")
            points = binding.get('surface_points')
            if 'surface_points' in binding:
                if not isinstance(points, dict) or not points or set(points) - set(names):
                    raise ValueError(f'{label}: surface_points must map bound mesh names to local coordinates')
                bpy.context.view_layer.update()
                dg = bpy.context.evaluated_depsgraph_get()
                for name, coordinates in points.items():
                    if not isinstance(coordinates, list) or not coordinates or any((not isinstance(xyz, list) or len(xyz) != 3 or any((type(value) not in (int, float) or not math.isfinite(value) for value in xyz)) for xyz in coordinates)):
                        raise ValueError(f'{label}: surface_points needs finite local [x,y,z] coordinates')
                    for xyz in coordinates:
                        _surface_point(scene.objects[name].evaluated_get(dg), xyz)
            resolved[key] = (objects, points)
    return resolved

def _photography_evidence(plan, cuts):
    """Check authored direct-view targets using evaluated cameras and geometry."""
    contracts = plan.get('photography_targets') or {}
    if not contracts:
        return ([], [])
    scene = bpy.context.scene
    bindings = _photography_objects(plan, scene)
    actors = {actor.get('entity_id') or actor['id']: actor for actor in plan['characters']}
    actor_roots = {actor['root_object'] for actor in plan['characters']}
    evidence, issues = ([], [])
    for take, cut in zip(plan['shots'], cuts):
        contract = contracts.get(take['id'], {})
        camera = scene.objects[cut['camera']]
        first, last = (cut['start_frame'], cut['end_frame'])
        mode = contract.get('mount', {}).get('mode')
        if mode in ('locked', 'pivot'):
            poses = []
            for frame in sorted({round(first + i * (last - first) / 8) for i in range(9)}):
                scene.frame_set(frame)
                bpy.context.view_layer.update()
                poses.append(camera.matrix_world.copy())
            if any(((pose.translation - poses[0].translation).length > 0.02 for pose in poses)):
                issues.append(f"{take['id']}: {mode} camera moved away from its fixed position")
            if mode == 'locked' and any((pose.to_quaternion().rotation_difference(poses[0].to_quaternion()).angle > 0.01 for pose in poses)):
                issues.append(f"{take['id']}: locked camera changed aim")
        if (lens := contract.get('lens_mm')) is not None:
            values = []
            for frame in range(first, last + 1):
                scene.frame_set(frame)
                dg = bpy.context.evaluated_depsgraph_get()
                values.append(float(camera.evaluated_get(dg).data.lens))
            offending = next((first + i for i, value in enumerate(values) if not math.isclose(value, lens, rel_tol=1e-06, abs_tol=0.0001)), None)
            evidence.append({'take': take['id'], 'measurement': 'fixed_lens_mm', 'expected_mm': lens, 'min_mm': min(values), 'max_mm': max(values), 'frames': [first, last], 'first_mismatch_frame': offending})
            if offending is not None:
                issues.append(f"{take['id']} frame {offending}: fixed lens {lens:g}mm changed to {values[offending - first]:g}mm")
        for target in contract.get('visual_targets', []):
            screen = target.get('screen')
            if not screen:
                continue
            frame = min(last, first + round(target['offset_s'] * (last - first + 1) / take['duration_s']))
            key = _photography_key(screen)
            label = f"{take['id']} frame {frame} {key or screen.get('entity')}"
            row = {'take': take['id'], 'frame': frame, 'expected': screen, **{name: screen[name] for name in ('entity', 'part', 'feature') if name in screen}}
            evidence.append(row)
            surface_points = None
            if key is None:
                actor = actors.get(screen['entity'])
                root = scene.objects.get(actor['root_object']) if actor else None
                if root is None:
                    issues.append(f'{label}: required entity is missing from the shot')
                    continue
                objects = _actor_parts(root, actor_roots)
            else:
                objects, surface_points = bindings[key]
                row['object_names'] = [obj.name for obj in objects]
                row['time_s'] = round((frame - 1) / plan.get('fps', 24), 3)
                if surface_points:
                    row['surface_points'] = surface_points
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            depsgraph = bpy.context.evaluated_depsgraph_get()
            evaluated_camera = camera.evaluated_get(depsgraph)
            projection, samples = _photography_projection(scene, evaluated_camera, objects, depsgraph, surface_points)
            viewport = projection['viewport_bounds']
            if key is not None:
                row.update(screen_bounds=projection['screen_bounds'], viewport_bounds=viewport, viewport_overlap=projection['inside_fraction'])
            visible, status = (False, 'outside_camera_frustum') if viewport is None else _photography_visibility(scene, evaluated_camera, objects, depsgraph, samples, local_scope=bool(surface_points))
            row.update(visible=visible, visibility_status=status)
            if visible is not None and visible != screen.get('visible', True):
                mismatch = 'remains visible' if visible else 'is off-screen or occluded'
                issues.append(f'{label}: required subject or feature {mismatch}')
            if not visible:
                continue
            left, _, right, _ = viewport
            row.update(height=projection['viewport_height'], center_x=round((left + right) / 2, 3))
            for field in ('height', 'center_x'):
                if field in screen:
                    low, high = screen[field]
                    if not low - 0.025 <= row[field] <= high + 0.025:
                        issues.append(f'{label}: {field} {row[field]:.3f} outside [{low}, {high}]')
    return (evidence, issues)

def _coverage(plan, cuts):
    scene = bpy.context.scene
    evidence, errors = ([], [])
    actors = {actor['id']: scene.objects.get(actor['root_object']) for actor in plan['characters']}
    actor_roots = {actor['root_object'] for actor in plan['characters']}
    for actor in plan['characters']:
        root = actors[actor['id']]
        if root is None:
            errors.append('missing actor root: ' + actor['root_object'])
        else:
            root['vol_entity_id'] = actor.get('entity_id') or actor['id']
    for take, cut in zip(plan['shots'], cuts):
        camera = scene.objects[take['camera_object']]
        samples = sorted(set([cut['start_frame'], cut['end_frame']] + [round(cut['start_frame'] + i * (cut['end_frame'] - cut['start_frame']) / 8) for i in range(9)]))
        seen = set()
        for frame in samples:
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            _validate_entity_instances(plan, plan.get('entity_assets') or {})
            depsgraph = bpy.context.evaluated_depsgraph_get()
            for actor_id in take.get('visible_actors', []):
                root = actors.get(actor_id)
                if root is None or actor_id in seen:
                    continue
                if _visible_actor(scene, camera.evaluated_get(depsgraph), root, depsgraph, actor_roots):
                    seen.add(actor_id)
        missing = sorted(set(take.get('visible_actors', [])) - seen)
        evidence.append({'take': take['id'], 'sample_frames': samples, 'visible_at_least_once': sorted(seen), 'missing': missing})
    if errors:
        raise ValueError('; '.join(errors))
    return evidence

def _freeze_end_state():
    scene = bpy.context.scene
    scene.frame_set(scene.frame_end)
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    matrices = {obj.name: obj.evaluated_get(graph).matrix_world.copy() for obj in scene.objects}
    poses = {obj.name: {bone.name: bone.matrix.copy() for bone in obj.pose.bones} for obj in scene.objects if obj.type == 'ARMATURE'}
    for obj in scene.objects:
        obj.animation_data_clear()
        for constraint in list(obj.constraints):
            obj.constraints.remove(constraint)
        if obj.data is not None and hasattr(obj.data, 'animation_data_clear'):
            obj.data.animation_data_clear()
        if obj.type == 'MESH' and obj.data.shape_keys:
            obj.data.shape_keys.animation_data_clear()
        if obj.type == 'ARMATURE':
            for bone in obj.pose.bones:
                for constraint in list(bone.constraints):
                    bone.constraints.remove(constraint)
                bone.matrix = poses[obj.name][bone.name]

    def depth(obj):
        count, parent = (0, obj.parent)
        while parent:
            count, parent = (count + 1, parent.parent)
        return count
    for obj in sorted(scene.objects, key=depth):
        obj.matrix_world = matrices[obj.name]
    scene.timeline_markers.clear()
    scene.frame_start = scene.frame_end = 1
    scene.frame_set(1)
    bpy.context.view_layer.update()

def _dispatch(request):
    op = request['op']
    checkpoint = Path(request['checkpoint'])
    if op == 'load':
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        backup = checkpoint.parent / 'before_agent_session.blend'
        if not backup.is_file():
            bpy.ops.wm.save_as_mainfile(filepath=str(backup))
        source = request.get('source')
        if source:
            bpy.ops.wm.open_mainfile(filepath=source)
        else:
            bpy.ops.wm.read_homefile(use_empty=True, use_factory_startup=True)
            bpy.context.scene.name = 'VOL_Python_Previz'
        bpy.context.scene.render.engine = 'BLENDER_EEVEE'
        bpy.ops.wm.save_as_mainfile(filepath=str(checkpoint))
        return {'observation': _manifest()}
    bpy.ops.wm.open_mainfile(filepath=str(checkpoint))
    if op in ('execute', 'query'):
        namespace = {'bpy': bpy, 'VOL_CONTEXT': request.get('context', {}), 'result': None, 'set_whitebox_material': set_whitebox_material, 'set_whitebox_world': set_whitebox_world}
        try:
            previous_inactive_colors = _inactive_whitebox_colors() if op == 'execute' else set()
            exec(compile(request['python'], '<LLM Blender code>', 'exec'), namespace)
            result = namespace.get('result')
            json.dumps(result)
            observation = _manifest()
            if op == 'execute':
                unused_colors = _inactive_whitebox_colors() - previous_inactive_colors
                if unused_colors:
                    names = ', '.join((name for _, name in sorted(unused_colors)))
                    raise ValueError(f'Different colors on inactive shader outputs: {names}. Set the active output with set_whitebox_material or set_whitebox_world.')
                if request.get('plan'):
                    plan = request['plan']
                    _validate_entity_timeline(plan, request.get('frame_counts') or [])
                    if plan.get('photography_targets'):
                        supplied = result.get('photography_bindings') if isinstance(result, dict) else None
                        bindings = _photography_objects({**plan, 'photography_bindings': supplied}, bpy.context.scene)
                        if bindings:
                            result['photography_bindings'] = {key: {'object_names': [obj.name for obj in objects], **({'surface_points': points} if points else {})} for key, (objects, points) in bindings.items()}
                bpy.ops.wm.save_as_mainfile(filepath=str(checkpoint))
            else:
                bpy.ops.wm.open_mainfile(filepath=str(checkpoint))
            return {'result': result, 'observation': observation}
        except Exception:
            error = traceback.format_exc()[-6000:]
            bpy.ops.wm.open_mainfile(filepath=str(checkpoint))
            return {'error': error, 'observation': _manifest()}
    if op == 'inspect':
        return {'observation': _manifest()}
    if op == 'validate_entity':
        return {'asset': _validate_entity(request['asset']), 'observation': _manifest()}
    if op == 'normalize_entity':
        try:
            normalized = _normalize_entity(request['asset'])
            measured = _validate_entity(request['asset'])
            bpy.ops.wm.save_as_mainfile(filepath=str(checkpoint))
            return {'normalization': normalized, 'asset': measured, 'observation': _manifest()}
        except Exception:
            error = traceback.format_exc()[-6000:]
            bpy.ops.wm.open_mainfile(filepath=str(checkpoint))
            return {'error': error, 'observation': _manifest()}
    if op == 'preview_entity':
        return _entity_preview(request['asset'], request['path'], request['view'])
    if op == 'save_entity':
        asset = request['asset']
        measured = _validate_entity(asset)
        root = bpy.context.scene.objects[asset['root_object']]
        root['vol_entity_id'] = asset['entity_id']
        root['vol_entity_asset_fingerprint'] = asset['fingerprint']
        root['vol_entity_asset_objects'] = json.dumps(measured['objects'])
        target = Path(request['path'])
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(target.stem + '.pending.blend')
        bpy.data.libraries.write(str(staged), {bpy.data.collections[asset['collection']]})
        staged.replace(target)
        return {'asset': measured}
    if op == 'append_entities':
        _append_entities(request['plan'], request['assets'])
        bpy.ops.wm.save_as_mainfile(filepath=str(checkpoint))
        return {'observation': _manifest()}
    if op == 'preview':
        cuts = _timeline(request['plan'], request['frame_counts'])
        frame = max(1, min(bpy.context.scene.frame_end, int(request.get('frame', 1))))
        cut = next((cut for cut in cuts if cut['start_frame'] <= frame <= cut['end_frame']))
        scene = bpy.context.scene
        scene.frame_set(frame)
        scene.camera = scene.objects[cut['camera']]
        scene.render.resolution_percentage = 50
        scene.render.filepath = request['path']
        bpy.ops.render.render(write_still=True)
        return {'preview': request['path'], 'frame': frame, 'projection': _frame_projection(request['plan'], scene.camera), 'observation': _manifest()}
    if op == 'validate':
        cuts = _timeline(request['plan'], request['frame_counts'])
        measurements, issues = _photography_evidence(request['plan'], cuts)
        return {'coverage': _coverage(request['plan'], cuts), 'photography_measurements': measurements, 'photography_issues': issues, 'observation': _manifest()}
    if op == 'save_base':
        for actor in request['plan']['characters']:
            if bpy.context.scene.objects.get(actor['root_object']):
                raise ValueError('base scene must not include shot actors')
        bpy.ops.wm.save_as_mainfile(filepath=request['path'])
        return {'observation': _manifest()}
    if op == 'export':
        plan = request['plan']
        cuts = _timeline(plan, request['frame_counts'])
        coverage = _coverage(plan, cuts)
        measurements, issues = _photography_evidence(plan, cuts)
        scene = bpy.context.scene
        motion = []
        for take, cut in zip(plan['shots'], cuts):
            camera = scene.objects[take['camera_object']]
            samples = _camera_motion_evidence(plan, take, cut, camera)
            states = []
            for frame in (cut['start_frame'], cut['end_frame']):
                scene.frame_set(frame)
                bpy.context.view_layer.update()
                matrix = camera.matrix_world.copy()
                points = [scene.objects[a['root_object']].matrix_world.translation.copy() for a in plan['characters'] if a['id'] in take['visible_actors']]
                center = sum(points, Vector()) / len(points) if points else None
                states.append((matrix.translation.copy(), matrix.to_quaternion(), (matrix.translation - center).length if center is not None else None))
            motion.append({'take': take['id'], 'camera_endpoint_displacement_m': (states[1][0] - states[0][0]).length, 'distance_to_actor_group_start_m': states[0][2], 'distance_to_actor_group_end_m': states[1][2], 'aim_changes': states[0][1].rotation_difference(states[1][1]).angle > 0.001, 'samples': samples, 'note': 'Evaluated geometry and camera projection at sampled frames. Projected bounds do not prove visibility, feature separation or motion quality. Check cue and cut readability in real playback.'})
        scene.frame_set(1)
        bpy.ops.wm.save_as_mainfile(filepath=request['blend_path'])
        scene.frame_set(scene.frame_end)
        bpy.context.view_layer.update()
        end_positions = {a['id']: list(scene.objects[a['root_object']].matrix_world.translation)[:2] for a in plan['characters']}
        end_manifest = _manifest()
        _freeze_end_state()
        bpy.ops.wm.save_as_mainfile(filepath=request['state_path'])
        return {'blend_path': request['blend_path'], 'state_blend_path': request['state_path'], 'frames': sum(request['frame_counts']), 'camera_cuts': cuts, 'end_positions': end_positions, 'end_poses': {}, 'end_scales': {o.name: list(o.scale) for o in bpy.context.scene.objects}, 'object_manifest': end_manifest, 'coverage': coverage, 'photography_measurements': measurements, 'photography_issues': issues, 'photography_bindings': plan.get('photography_bindings') or {}, 'camera_motion_facts': motion}
    raise ValueError('unknown lifecycle operation: ' + op)
_stdout = io.StringIO()
with contextlib.redirect_stdout(_stdout):
    try:
        _result = _dispatch(VOL_REQUEST)
    except Exception:
        _result = {'error': traceback.format_exc()[-6000:]}
result = _result
