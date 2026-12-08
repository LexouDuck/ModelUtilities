# SPDX-License-Identifier: GPL-3.0-or-later
"""Mirror / UnMirror All Texture UVs (Maya scripts 05 MirrorAllTextureUVs, 06 UnMirrorAllTextureUVs):
textures repeating mirrored outside the 0-1 UV square, or not."""

import bpy

from .common import ImageNodeOperator


class MU_OT_mirror_uvs(ImageNodeOperator, bpy.types.Operator):
    bl_idname = "model_utilities.mirror_uvs"
    bl_label = "Mirror All Texture UVs"
    bl_description = "Make every texture repeat mirrored outside the 0-1 UV square (Extension: Mirror)"

    def process(self, node: bpy.types.ShaderNodeTexImage) -> bool:
        changed = node.extension != 'MIRROR'
        node.extension = 'MIRROR'
        return changed


class MU_OT_unmirror_uvs(ImageNodeOperator, bpy.types.Operator):
    bl_idname = "model_utilities.unmirror_uvs"
    bl_label = "UnMirror All Texture UVs"
    bl_description = "Turn off mirroring: mirrored textures go back to plain repeating (Extension: Repeat)"

    def process(self, node: bpy.types.ShaderNodeTexImage) -> bool:
        if node.extension != 'MIRROR':
            return False
        node.extension = 'REPEAT'
        return True


classes = (MU_OT_mirror_uvs, MU_OT_unmirror_uvs)
