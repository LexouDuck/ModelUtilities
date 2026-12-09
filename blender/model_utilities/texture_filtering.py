# SPDX-License-Identifier: GPL-3.0-or-later
"""Unfilter / Filter All Textures (Maya scripts 03 UnfilterAllTextures, 04 FilterAllTextures):
the interpolation of every Image Texture node."""

import bpy
from bpy.props import EnumProperty

from .common import ImageNodeOperator


class MU_OT_unfilter_textures(ImageNodeOperator, bpy.types.Operator):
    bl_idname = "model_utilities.unfilter_textures"
    bl_label = "Unfilter All Textures"
    bl_description = "Make every texture unfiltered (Closest: pixelated, like the original console)"

    def process(self, node: bpy.types.ShaderNodeTexImage) -> bool:
        changed = node.interpolation != 'Closest'
        node.interpolation = 'Closest'
        return changed


class MU_OT_filter_textures(ImageNodeOperator, bpy.types.Operator):
    bl_idname = "model_utilities.filter_textures"
    bl_label = "Filter All Textures"
    bl_description = "Make every texture filtered (smooth)"

    interpolation: EnumProperty(
        name="Interpolation",
        items=[
            ('Linear', "Linear", "Bilinear filtering"),
            ('Cubic', "Cubic", "Smoother, blurrier filtering"),
            ('Smart', "Smart", "Bicubic when magnifying, otherwise bilinear (EEVEE: linear)"),
        ],
        default='Linear')

    def process(self, node: bpy.types.ShaderNodeTexImage) -> bool:
        changed = node.interpolation != self.interpolation
        node.interpolation = self.interpolation
        return changed


classes = (MU_OT_unfilter_textures, MU_OT_filter_textures)
