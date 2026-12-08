"""Blender-only read-only library measurement; no artistic edits or rendering."""
import bpy, hashlib, json, sys
from pathlib import Path
args = sys.argv[sys.argv.index('--') + 1:]
out = Path(args[0])
blend = Path(bpy.data.filepath)
matrix = lambda m: [[float(x) for x in row] for row in m]
bpy.context.view_layer.update()
deps = bpy.context.evaluated_depsgraph_get()
objects = []
rigs = []
for obj in bpy.data.objects:
    if obj.type not in {'MESH', 'ARMATURE', 'EMPTY'}:
        continue
    row = {'name': obj.name, 'type': obj.type, 'parent': obj.parent.name if obj.parent else None, 'parent_type': obj.parent_type, 'parent_bone': obj.parent_bone, 'matrix_world': matrix(obj.matrix_world), 'matrix_parent_inverse': matrix(obj.matrix_parent_inverse), 'location_local': [float(x) for x in obj.location], 'dimensions_m': [float(x) for x in obj.dimensions]}
    if obj.type == 'MESH':
        evaluated = obj.evaluated_get(deps)
        row['evaluated_vertices_world'] = [[float(x) for x in evaluated.matrix_world @ v.co] for v in evaluated.data.vertices]
        row['vertex_groups'] = [g.name for g in obj.vertex_groups]
    objects.append(row)
    if obj.type == 'ARMATURE':
        rigs.append({'object': obj.name, 'matrix_world': matrix(obj.matrix_world), 'bones': [{'name': b.name, 'parent': b.parent.name if b.parent else None, 'head_local': [float(x) for x in b.head_local], 'tail_local': [float(x) for x in b.tail_local], 'length_m': float(b.length), 'matrix_local': matrix(b.matrix_local), 'initial_pose_matrix': matrix(obj.pose.bones[b.name].matrix)} for b in obj.data.bones]})
record = {'version': 1, 'blend_path': str(blend), 'blend_sha256': hashlib.sha256(blend.read_bytes()).hexdigest(), 'objects': objects, 'armatures': rigs, 'measurement': 'Actual loaded library rest matrices, initial poses and evaluated coarse surfaces in meters.', 'limits': 'Read-only measured capability; no animation, contact, physics, source style or film approval is certified.'}
tmp = out.with_suffix('.tmp.json')
tmp.write_text(json.dumps(record, ensure_ascii=False))
tmp.replace(out)
