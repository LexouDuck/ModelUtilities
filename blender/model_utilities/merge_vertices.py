# SPDX-License-Identifier: GPL-3.0-or-later
"""Merge All Vertices (Maya script 14 MergeAllVertices): merge the vertices of each mesh that are within
a small distance of each other."""

import bmesh
import bpy
from bpy.props import FloatProperty

from .common import OperatorResult, object_mode, scope_meshes


class MU_OT_merge_vertices(bpy.types.Operator):
    bl_idname = "model_utilities.merge_vertices"
    bl_label = "Merge All Vertices"
    bl_description = "Merge together the vertices of each mesh that are within 0.001 of each other"
    bl_options = {'REGISTER', 'UNDO'}

    distance: FloatProperty(
        name="Distance",
        default=0.001,
        min=0.0,
        soft_max=0.1,
        precision=4,
        subtype='DISTANCE')

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        removed, meshes = 0, 0
        with object_mode(context):
            for ob, me in scope_meshes(context):
                bm = bmesh.new()
                bm.from_mesh(me)
                before = len(bm.verts)
                bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=self.distance)
                if len(bm.verts) != before:
                    bm.to_mesh(me)
                    me.update()
                    removed += before - len(bm.verts)
                    meshes += 1
                bm.free()
        self.report({'INFO'}, f"Merged {removed} vertices in {meshes} meshes")
        return {'FINISHED'}


classes = (MU_OT_merge_vertices,)
