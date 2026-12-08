# SPDX-License-Identifier: GPL-3.0-or-later
"""Incandesce (Maya script 12 Incandesce): toggle the full-lit look of the Solid viewport (Flat lighting,
showing textures)."""

from collections.abc import Iterator

import bpy

from .common import OperatorResult


def view3d_shadings(context: bpy.types.Context) -> Iterator[bpy.types.View3DShading]:
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                for space in area.spaces:
                    if space.type == 'VIEW_3D':
                        yield space.shading


def incandesce_on(context: bpy.types.Context) -> bool:
    shading = context.space_data.shading if context.space_data and context.space_data.type == 'VIEW_3D' \
        else next(view3d_shadings(context), None)
    return shading is not None and shading.light == 'FLAT'


class MU_OT_incandesce(bpy.types.Operator):
    bl_idname = "model_utilities.incandesce"
    bl_label = "Incandesce"
    bl_description = ("Toggle the full-lit look in Solid viewport mode: Flat lighting, showing textures.\n"
                      "(Maya's Incandesce faked this in the legacy viewport; for Material Preview and "
                      "renders use No Shade)")
    bl_options = {'REGISTER'}

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        turn_on = not incandesce_on(context)
        for shading in view3d_shadings(context):
            if turn_on:
                shading.light = 'FLAT'
                if shading.color_type == 'MATERIAL':
                    shading.color_type = 'TEXTURE'
            else:
                shading.light = 'STUDIO'
        self.report({'INFO'}, "Solid viewport: " + ("flat, full-lit" if turn_on else "studio lighting"))
        return {'FINISHED'}


classes = (MU_OT_incandesce,)
