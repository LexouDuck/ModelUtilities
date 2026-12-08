# SPDX-License-Identifier: GPL-3.0-or-later
"""Soften / Harden All Edges (Maya scripts 15 SoftenAllEdges, 16 HardenAllEdges): smooth or flat
shading for every mesh."""

import bpy
from bpy.props import BoolProperty

from .common import OperatorMixin, OperatorResult, object_mode, scope_meshes


def clear_custom_normals(context: bpy.types.Context, ob: bpy.types.Object) -> None:
    if not ob.data.has_custom_normals:
        return
    with context.temp_override(object=ob, active_object=ob, selected_objects=[ob],
                               selected_editable_objects=[ob]):
        bpy.ops.mesh.customdata_custom_splitnormals_clear()


class _ShadeEdgesOperator(OperatorMixin):
    """Soften / Harden All Edges: the subclasses set smooth (True: smooth shading, False: flat)."""
    bl_options = {'REGISTER', 'UNDO'}

    clear_custom: BoolProperty(
        name="Clear Custom Normals", default=True,
        description="Remove the normals imported from the file (glTF, FBX...), which otherwise "
                    "override smooth/flat shading")
    smooth = True   # set by each subclass

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        count = 0
        with object_mode(context):
            for ob, me in scope_meshes(context):
                if self.clear_custom:
                    clear_custom_normals(context, ob)
                me.polygons.foreach_set("use_smooth", [self.smooth] * len(me.polygons))
                if self.smooth:
                    me.edges.foreach_set("use_edge_sharp", [False] * len(me.edges))
                me.update()
                count += 1
        self.report({'INFO'}, f"{self.bl_label}: {count} meshes")
        return {'FINISHED'}


class MU_OT_soften_edges(_ShadeEdgesOperator, bpy.types.Operator):
    bl_idname = "model_utilities.soften_edges"
    bl_label = "Soften All Edges"
    bl_description = "Give every edge of every mesh soft (smooth) normal shading"
    smooth = True


class MU_OT_harden_edges(_ShadeEdgesOperator, bpy.types.Operator):
    bl_idname = "model_utilities.harden_edges"
    bl_label = "Harden All Edges"
    bl_description = "Give every edge of every mesh hard (flat, faceted) normal shading"
    smooth = False


classes = (MU_OT_soften_edges, MU_OT_harden_edges)
