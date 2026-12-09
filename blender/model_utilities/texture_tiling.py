# SPDX-License-Identifier: GPL-3.0-or-later
"""Tile / UnTile All Texture UVs (Maya scripts 07 TileAllTextureUVs, 08 UnTileAllTextureUVs):
textures repeating outside the 0-1 UV square, or shown only once."""

import bpy
from bpy.props import EnumProperty

from .common import ImageNodeOperator


class MU_OT_tile_uvs(ImageNodeOperator, bpy.types.Operator):
    bl_idname = "model_utilities.tile_uvs"
    bl_label = "Tile All Texture UVs"
    bl_description = "Make every texture repeat outside the 0-1 UV square (Extension: Repeat; mirrored ones stay mirrored)"

    def process(self, node: bpy.types.ShaderNodeTexImage) -> bool:
        if node.extension in {'REPEAT', 'MIRROR'}:
            return False
        node.extension = 'REPEAT'
        return True


class MU_OT_untile_uvs(ImageNodeOperator, bpy.types.Operator):
    bl_idname = "model_utilities.untile_uvs"
    bl_label = "UnTile All Texture UVs"
    bl_description = "Show every texture only once, inside the 0-1 UV square"

    extension: EnumProperty(
        name="Outside",
        items=[
            ('CLIP', "Clip", "Transparent black outside the 0-1 square (like Maya's default color)"),
            ('EXTEND', "Extend", "Stretch the edge pixels outward"),
        ],
        default='CLIP')

    def process(self, node: bpy.types.ShaderNodeTexImage) -> bool:
        changed = node.extension != self.extension
        node.extension = self.extension
        return changed


classes = (MU_OT_tile_uvs, MU_OT_untile_uvs)
