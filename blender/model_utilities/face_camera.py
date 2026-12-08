# SPDX-License-Identifier: GPL-3.0-or-later
"""Face Camera Always (Maya script 17 FaceCameraAlways): separate the selected faces into billboard
objects that always face the scene camera."""

from typing import Literal

import bmesh
import bpy
from bpy.props import EnumProperty
from mathutils import Matrix, Vector

from .common import OperatorResult


def newell_normal(points: list[Vector]) -> Vector:
    """Area-weighted normal of a polygon (length = 2 x area)."""
    n = Vector()
    for i, a in enumerate(points):
        b = points[(i + 1) % len(points)]
        n.x += (a.y - b.y) * (a.z + b.z)
        n.y += (a.z - b.z) * (a.x + b.x)
        n.z += (a.x - b.x) * (a.y + b.y)
    return n


def make_billboard(ob: bpy.types.Object, camera: bpy.types.Object) -> None:
    """Move the object's origin to its centre, rotate it so local +Z is the faces' normal and local +Y
    points up, then add a Track To constraint aiming +Z at the camera."""
    me = ob.data
    mw = ob.matrix_world.copy()
    verts = [mw @ v.co for v in me.vertices]
    if not verts:
        return
    center = sum(verts, Vector()) / len(verts)
    normal = Vector()
    for poly in me.polygons:
        normal += newell_normal([verts[i] for i in poly.vertices])
    if normal.length < 1e-12:
        normal = camera.matrix_world.translation - center
    z = normal.normalized()
    up = Vector((0.0, 0.0, 1.0)) if abs(z.z) < 0.999 else Vector((0.0, 1.0, 0.0))
    x = up.cross(z).normalized()
    y = z.cross(x)
    frame = Matrix.Translation(center) @ Matrix((x, y, z)).transposed().to_4x4()
    me.transform(frame.inverted() @ mw, shape_keys=True)
    me.update()
    ob.matrix_world = frame
    con = ob.constraints.new('TRACK_TO')
    con.name = "Face Camera"
    con.target = camera
    con.track_axis = 'TRACK_Z'
    con.up_axis = 'UP_Y'


def separate(context: bpy.types.Context, kind: Literal['SELECTED', 'LOOSE']) -> list[bpy.types.Object]:
    """Run mesh.separate on the objects in Edit Mode; return the objects it created."""
    before = set(context.scene.objects)
    bpy.ops.mesh.separate(type=kind)
    return [ob for ob in context.scene.objects if ob not in before]


class MU_OT_face_camera(bpy.types.Operator):
    bl_idname = "model_utilities.face_camera"
    bl_label = "Face Camera Always"
    bl_description = ("Separate the selected faces into billboard objects that always face the scene "
                      "camera (Track To constraint)")
    bl_options = {'REGISTER', 'UNDO'}

    group: EnumProperty(
        name="Billboards",
        items=[('ISLAND', "Per Connected Group",
                "Each group of connected selected faces becomes one billboard (e.g. a quad made of 2 triangles)"),
               ('FACE', "Per Face", "Each selected face becomes its own billboard, like the Maya script")],
        default='ISLAND')

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        return context.mode == 'EDIT_MESH'

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        camera = context.scene.camera
        if camera is None:
            self.report({'ERROR'}, "The scene has no camera: add one (or set the scene camera) first")
            return {'CANCELLED'}
        edit_objects = [ob for ob in context.objects_in_mode if ob.type == 'MESH']
        for ob in edit_objects:
            ob.update_from_editmode()
        if not any(ob.data.total_face_sel for ob in edit_objects):
            self.report({'ERROR'}, "Select the faces to turn into billboards")
            return {'CANCELLED'}

        parts = separate(context, 'SELECTED')
        bpy.ops.object.mode_set(mode='OBJECT')
        if self.group == 'FACE':
            for ob in parts:
                bm = bmesh.new()
                bm.from_mesh(ob.data)
                bmesh.ops.split_edges(bm, edges=bm.edges[:])
                bm.to_mesh(ob.data)
                bm.free()
        view_layer = context.view_layer
        for ob in view_layer.objects:
            ob.select_set(ob in parts)
        view_layer.objects.active = parts[0]
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        parts += separate(context, 'LOOSE')
        bpy.ops.object.mode_set(mode='OBJECT')

        skinned = False
        for ob in parts:
            base = ob.name.rsplit(".", 1)[0] if ob.name[-4:-3] == "." else ob.name
            ob.name = base + "_Billboard"
            make_billboard(ob, camera)
            skinned |= any(m.type == 'ARMATURE' for m in ob.modifiers)
            ob.select_set(True)
        view_layer.objects.active = parts[0]
        msg = f"Made {len(parts)} billboard(s) facing '{camera.name}'"
        if skinned:
            self.report({'WARNING'}, msg + " (they use an Armature modifier, which may deform them oddly)")
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}


classes = (MU_OT_face_camera,)
