# SPDX-License-Identifier: GPL-3.0-or-later
"""No Shade / Cel Shade / Restore Shading (Maya scripts 11 NoShade, 13 CelShade): replace each material's
shading with unlit or toon shading, and put the original shader back."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

import bpy

from .common import (
    MaterialOperator, 
    SocketValue, 
    color_input, 
    link_or_set, 
    new_node, 
    output_node, 
    socket,
    socket_value, 
    source, 
    trace_shader)


SHADE_PREFIX = "MU_Shade"   # nodes built by No Shade / Cel Shade (deleted by Restore Shading)

ShadingMode = Literal['NOSHADE', 'CEL']


def remove_shading(mat: bpy.types.Material) -> None:
    tree = mat.node_tree
    for node in [n for n in tree.nodes if n.name.startswith(SHADE_PREFIX)]:
        tree.nodes.remove(node)
    surface = mat.get("mu_surface")
    out = output_node(tree)
    if surface is not None and out is not None:
        node = tree.nodes.get(surface[0])
        if node is not None:
            sock = socket(node.outputs, surface[1])
            if sock is not None:
                tree.links.new(sock, out.inputs["Surface"])
    for key in ("mu_surface", "mu_shading"):
        if key in mat:
            del mat[key]


def apply_shading(mat: bpy.types.Material, mode: ShadingMode) -> bool:
    """mode: 'NOSHADE' (unlit) or 'CEL' (3-step toon ramp). Returns True if applied."""
    remove_shading(mat)
    tree = mat.node_tree
    out, shader, mix_alpha = trace_shader(tree)
    if out is None or shader is None or not out.inputs["Surface"].is_linked:
        return False
    surf_src = source(out.inputs["Surface"])
    mat["mu_surface"] = [surf_src.node.name, surf_src.identifier]
    mat["mu_shading"] = mode

    col_in = color_input(shader)
    color = socket_value(col_in) if col_in is not None else (0.8, 0.8, 0.8, 1.0)
    alpha: SocketValue = None
    if mix_alpha is not None:
        alpha = socket_value(mix_alpha)
    elif shader.inputs.get("Alpha") is not None:
        alpha = socket_value(shader.inputs["Alpha"])
    if isinstance(alpha, float) and alpha >= 1.0:
        alpha = None

    x, y = out.location.x - 260, out.location.y + 420
    label = "MU: No Shade" if mode == 'NOSHADE' else "MU: Cel Shade"
    emit = new_node(tree, 'ShaderNodeEmission', SHADE_PREFIX + "_Emission", label, (x - 200, y))
    emit.inputs["Strength"].default_value = 1.0

    if mode == 'CEL':
        diffuse = new_node(tree,
            'ShaderNodeBsdfDiffuse',
            SHADE_PREFIX + "_Diffuse",
            "MU: Cel Lighting", (x - 1000, y))
        diffuse.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        normal = shader.inputs.get("Normal")
        if normal is not None and source(normal) is not None:
            tree.links.new(source(normal), diffuse.inputs["Normal"])
        to_rgb = new_node(tree,
            'ShaderNodeShaderToRGB',
            SHADE_PREFIX + "_ToRGB",
            "MU: Cel Lighting", (x - 800, y))
        tree.links.new(diffuse.outputs["BSDF"], to_rgb.inputs["Shader"])
        ramp = new_node(tree,
            'ShaderNodeValToRGB',
            SHADE_PREFIX + "_Ramp",
            "MU: Cel Ramp", (x - 640, y))
        cr = ramp.color_ramp
        cr.interpolation = 'CONSTANT'
        steps = [(0.05, 0.1), (0.25, 0.5), (0.50, 1.0)]   # same 3 steps as the Maya rampShader
        while len(cr.elements) > 1:
            cr.elements.remove(cr.elements[-1])
        cr.elements[0].position = steps[0][0]
        cr.elements[0].color = (steps[0][1],) * 3 + (1.0,)
        for pos, val in steps[1:]:
            cr.elements.new(pos).color = (val,) * 3 + (1.0,)
        tree.links.new(to_rgb.outputs["Color"], ramp.inputs["Fac"])
        mul = new_node(tree,
            'ShaderNodeMix',
            SHADE_PREFIX + "_Multiply",
            "MU: Cel x Color", (x - 380, y))
        mul.data_type = 'RGBA'
        mul.blend_type = 'MULTIPLY'
        mul.inputs[0].default_value = 1.0
        tree.links.new(ramp.outputs["Color"], socket(mul.inputs, "A_Color"))
        link_or_set(tree, color, socket(mul.inputs, "B_Color"))
        tree.links.new(socket(mul.outputs, "Result_Color"), emit.inputs["Color"])
    else:
        link_or_set(tree, color, emit.inputs["Color"])

    final = emit.outputs["Emission"]
    if alpha is not None:
        transp = new_node(tree,
            'ShaderNodeBsdfTransparent',
            SHADE_PREFIX + "_Transparent",
            label, (x - 200, y + 140))
        mix = new_node(tree, 'ShaderNodeMixShader', SHADE_PREFIX + "_AlphaMix", label, (x, y))
        link_or_set(tree, alpha, mix.inputs[0])
        tree.links.new(transp.outputs[0], mix.inputs[1])
        tree.links.new(final, mix.inputs[2])
        final = mix.outputs[0]
    tree.links.new(final, out.inputs["Surface"])
    return True


@contextmanager
def shading_suspended(mat: bpy.types.Material) -> Iterator[None]:
    """Temporarily undo No Shade / Cel Shade so the original shader can be edited, then re-apply it
    (so it picks up the changes)."""
    mode = mat.get("mu_shading")
    if mode:
        remove_shading(mat)
    try:
        yield
    finally:
        if mode:
            apply_shading(mat, mode)


# --------------------------------------------------------------------------- operators (11, 13)

class MU_OT_no_shade(MaterialOperator, bpy.types.Operator):
    bl_idname = "model_utilities.no_shade"
    bl_label = "No Shade"
    bl_description = (
        "Make every material full-lit: shows the texture / vertex colors exactly, with no lighting (keeps transparency). "
        "Restore Shading undoes it")

    def process(self, context: bpy.types.Context, mat: bpy.types.Material) -> bool:
        return apply_shading(mat, 'NOSHADE')


class MU_OT_cel_shade(MaterialOperator, bpy.types.Operator):
    bl_idname = "model_utilities.cel_shade"
    bl_label = "Cel Shade"
    bl_description = (
        "Give every material simple 3-step toon lighting (EEVEE / Material Preview only). "
        "Restore Shading undoes it")

    def process(self, context: bpy.types.Context, mat: bpy.types.Material) -> bool:
        return apply_shading(mat, 'CEL')


class MU_OT_restore_shading(MaterialOperator, bpy.types.Operator):
    bl_idname = "model_utilities.restore_shading"
    bl_label = "Restore Shading"
    bl_description = "Undo No Shade / Cel Shade: reconnect the materials' original shaders"

    def process(self, context: bpy.types.Context, mat: bpy.types.Material) -> bool:
        if not mat.get("mu_shading"):
            return False
        remove_shading(mat)
        return True


classes = (MU_OT_no_shade, MU_OT_cel_shade, MU_OT_restore_shading)
