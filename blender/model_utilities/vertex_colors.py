# SPDX-License-Identifier: GPL-3.0-or-later
"""Show / Hide Vertex Colors (Maya scripts 09 ShowVertexColors, 10 HideVertexColors): multiply each
mesh's vertex colors (color attribute) into its materials, or bypass that multiply."""

from collections.abc import Iterable

import bpy

from .common import (OperatorResult, color_input, editable, link_or_set, new_node, scope_materials,
                     scope_objects, socket, socket_value, source, trace_shader)
from .shading import shading_suspended


VCOL_PREFIX = "MU_VCol"     # vertex colour nodes inserted by Show Vertex Colors


def color_attribute_names() -> set[str]:
    names: set[str] = set()
    for me in bpy.data.meshes:
        names.update(ca.name for ca in me.color_attributes)
    return names


def is_vcol_node(node: bpy.types.Node, names: Iterable[str]) -> bool:
    if node.bl_idname == 'ShaderNodeVertexColor':
        return True
    return (node.bl_idname == 'ShaderNodeAttribute' and node.attribute_type == 'GEOMETRY'
            and node.attribute_name in names)


def mix_sockets(node: bpy.types.Node) -> tuple[
    bpy.types.NodeSocket | None,
    bpy.types.NodeSocket | None,
    bpy.types.NodeSocket | None] | None:
    """(A, B, Result) colour sockets of a Multiply mix node, or None."""
    if node.bl_idname == 'ShaderNodeMix' and node.data_type == 'RGBA' and node.blend_type == 'MULTIPLY':
        return (
            socket(node.inputs, "A_Color"),
            socket(node.inputs, "B_Color"),
            socket(node.outputs, "Result_Color"))
    if node.bl_idname == 'ShaderNodeMixRGB' and node.blend_type == 'MULTIPLY':
        return (
            node.inputs["Color1"],
            node.inputs["Color2"],
            node.outputs["Color"])
    return None


def vcol_mixes(tree: bpy.types.NodeTree, names: Iterable[str]) -> list[tuple[
    bpy.types.Node,
    bpy.types.NodeSocket,
    bpy.types.NodeSocket]]:
    """Multiply nodes that multiply a vertex colour into something: [(node, other input, result)]."""
    found = []
    for node in tree.nodes:
        socks = mix_sockets(node)
        if socks is None:
            continue
        a, b, result = socks
        for side, other in ((a, b), (b, a)):
            src = source(side)
            if src is not None and is_vcol_node(src.node, names):
                found.append((node, other, result))
                break
    return found


def hide_vcol(tree: bpy.types.NodeTree, names: Iterable[str]) -> int:
    """Bypass the vertex colour multiplies, remembering where they were plugged."""
    count = 0
    for node, other, result in vcol_mixes(tree, names):
        if not result.is_linked:
            continue
        targets = [(l.to_node.name, l.to_socket.identifier) for l in result.links]
        node["mu_hidden"] = "\n".join(f"{n}\t{s}" for n, s in targets)
        value = socket_value(other)
        for link in list(result.links):
            to_sock = link.to_socket
            tree.links.remove(link)
            link_or_set(tree, value, to_sock)
        count += 1
    return count


def unhide_vcol(tree: bpy.types.NodeTree) -> int:
    count = 0
    for node in tree.nodes:
        if "mu_hidden" not in node:
            continue
        socks = mix_sockets(node)
        if socks is not None:
            for line in node["mu_hidden"].split("\n"):
                to_name, _, to_id = line.partition("\t")
                to_node = tree.nodes.get(to_name)
                to_sock = socket(to_node.inputs, to_id) if to_node else None
                if to_sock is not None:
                    tree.links.new(socks[2], to_sock)
            count += 1
        del node["mu_hidden"]
    return count


def insert_vcol(tree: bpy.types.NodeTree, shader: bpy.types.Node) -> bool:
    col_in = color_input(shader)
    if col_in is None:
        return False
    value = socket_value(col_in)
    x, y = shader.location.x - 220, shader.location.y + 60
    attr = new_node(tree,
        'ShaderNodeVertexColor',
        VCOL_PREFIX + "_Attribute",
        "MU: Vertex Colors", (x - 220, y - 160))
    attr.layer_name = ""   # empty = the mesh's active render color attribute
    mul = new_node(tree,
        'ShaderNodeMix',
        VCOL_PREFIX + "_Multiply",
        "MU: x Vertex Colors", (x, y))
    mul.data_type = 'RGBA'
    mul.blend_type = 'MULTIPLY'
    mul.inputs[0].default_value = 1.0
    link_or_set(tree, value, socket(mul.inputs, "A_Color"))
    tree.links.new(attr.outputs["Color"], socket(mul.inputs, "B_Color"))
    tree.links.new(socket(mul.outputs, "Result_Color"), col_in)
    return True


# --------------------------------------------------------------------------- operators (09, 10)

def materials_with_color_attributes(context: bpy.types.Context) -> list[bpy.types.Material]:
    mats: list[bpy.types.Material] = []
    for ob in scope_objects(context):
        if not ob.data.color_attributes:
            continue
        for slot in ob.material_slots:
            mat = slot.material
            if (editable(mat) and
                mat.node_tree is not None and
                getattr(mat, "use_nodes", True) and
                mat not in mats):
                mats.append(mat)
    return mats


class MU_OT_show_vertex_colors(bpy.types.Operator):
    bl_idname = "model_utilities.show_vertex_colors"
    bl_label = "Show Vertex Colors"
    bl_description = (
        "Multiply each mesh's vertex colors (color attribute) into its materials.\n"
        "Re-enables vertex colors hidden with Hide Vertex Colors")
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        mats = materials_with_color_attributes(context)
        if not mats:
            self.report({'WARNING'}, "No meshes with vertex colors (color attributes) found")
            return {'CANCELLED'}
        names = color_attribute_names()
        changed = 0
        for mat in mats:
            tree = mat.node_tree
            with shading_suspended(mat):
                if unhide_vcol(tree):
                    changed += 1
                elif not any(r.is_linked for _, _, r in vcol_mixes(tree, names)):
                    _, shader, _ = trace_shader(tree)
                    if shader is not None and insert_vcol(tree, shader):
                        changed += 1
        self.report({'INFO'}, f"Vertex colors shown in {changed} of {len(mats)} materials")
        return {'FINISHED'}


class MU_OT_hide_vertex_colors(bpy.types.Operator):
    bl_idname = "model_utilities.hide_vertex_colors"
    bl_label = "Hide Vertex Colors"
    bl_description = (
        "Stop multiplying vertex colors into the materials (including the ones the glTF importer wires in). "
        "Show Vertex Colors puts them back")
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        mats = scope_materials(context)
        names = color_attribute_names()
        changed = 0
        for mat in mats:
            with shading_suspended(mat):
                if hide_vcol(mat.node_tree, names):
                    changed += 1
        self.report({'INFO'}, f"Vertex colors hidden in {changed} of {len(mats)} materials")
        return {'FINISHED'}


classes = (MU_OT_show_vertex_colors, MU_OT_hide_vertex_colors)
