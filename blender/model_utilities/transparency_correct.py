# SPDX-License-Identifier: GPL-3.0-or-later
"""Transparency Correct (Maya script 02 TransparencyCorrect): take the transparency from the textures'
alpha channel instead of their colour."""

import bpy

from .common import MaterialOperator, set_dithered, source, trace_shader
from .shading import shading_suspended


class MU_OT_transparency_correct(MaterialOperator, bpy.types.Operator):
    bl_idname = "model_utilities.transparency_correct"
    bl_label = "Transparency Correct"
    bl_description = ("Take transparency from the textures' alpha channel instead of their color "
                      "(Maya's 'alpha is luminance' off), and use dithered transparency so faces sort "
                      "correctly.\nUse this when the whole model looks more or less see-through")

    def process(self, context: bpy.types.Context, mat: bpy.types.Material) -> bool:
        tree = mat.node_tree
        changed = False
        with shading_suspended(mat):
            out, shader, mix_alpha = trace_shader(tree)
            alpha_inputs = [mix_alpha] + ([shader.inputs.get("Alpha")] if shader is not None else [])
            for sock in alpha_inputs:
                src = source(sock)
                if src is not None and src.node.bl_idname == 'ShaderNodeTexImage' and src.identifier == "Color":
                    tree.links.new(src.node.outputs["Alpha"], sock)
                    changed = True
        if getattr(mat, "surface_render_method", 'DITHERED') != 'DITHERED':
            changed = True
        set_dithered(mat)
        return changed


classes = (MU_OT_transparency_correct,)
