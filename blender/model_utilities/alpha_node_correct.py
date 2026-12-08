# SPDX-License-Identifier: GPL-3.0-or-later
"""Alpha Node Correct (Maya script 01 AlphaNodeCorrect): plug each material's texture alpha into its
shader's Alpha."""

import bpy

from .common import (MaterialOperator, color_input, find_upstream, new_node, set_dithered, source,
                     trace_shader)
from .shading import shading_suspended


ALPHA_PREFIX = "MU_Alpha"   # transparency mix inserted for shaders without an Alpha input


class MU_OT_alpha_node_correct(MaterialOperator, bpy.types.Operator):
    bl_idname = "model_utilities.alpha_node_correct"
    bl_label = "Alpha Node Correct"
    bl_description = ("Plug each material's texture alpha into its shader's Alpha, and use dithered "
                      "transparency.\nUse this if parts of the model that should be transparent "
                      "appear opaque")

    def process(self, context: bpy.types.Context, mat: bpy.types.Material) -> bool:
        tree = mat.node_tree
        with shading_suspended(mat):
            out, shader, mix_alpha = trace_shader(tree)
            if shader is None:
                return False
            col_in = color_input(shader)
            img = find_upstream(col_in, 'ShaderNodeTexImage') if col_in is not None else None
            if img is None:
                img = next((n for n in tree.nodes if n.bl_idname == 'ShaderNodeTexImage'
                            and n.image is not None), None)
            if img is None:
                return False
            if img.image is not None and img.image.alpha_mode == 'NONE':
                img.image.alpha_mode = 'STRAIGHT'
            alpha_out = img.outputs["Alpha"]
            if shader.inputs.get("Alpha") is not None:
                tree.links.new(alpha_out, shader.inputs["Alpha"])
            elif mix_alpha is not None:
                tree.links.new(alpha_out, mix_alpha)
            else:
                # shader without an Alpha input (Diffuse, Emission...): mix it with Transparent
                surface = out.inputs["Surface"]
                shader_out = source(surface)
                transp = new_node(tree, 'ShaderNodeBsdfTransparent', ALPHA_PREFIX + "_Transparent",
                                  "MU: Alpha", (out.location.x - 200, out.location.y - 160))
                mix = new_node(tree, 'ShaderNodeMixShader', ALPHA_PREFIX + "_Mix", "MU: Alpha",
                               (out.location.x - 20, out.location.y - 160))
                out.location.x += 180
                tree.links.new(alpha_out, mix.inputs[0])
                tree.links.new(transp.outputs[0], mix.inputs[1])
                tree.links.new(shader_out, mix.inputs[2])
                tree.links.new(mix.outputs[0], surface)
            set_dithered(mat)
        return True


classes = (MU_OT_alpha_node_correct,)
