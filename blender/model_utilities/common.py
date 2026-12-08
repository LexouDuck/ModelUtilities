# SPDX-License-Identifier: GPL-3.0-or-later
"""Helpers shared by the Model Utilities operators: which objects / materials / meshes they affect
(the "Affect" setting), shader node tree helpers, and the base classes of the operators that go
through every material or every Image Texture node."""

from collections.abc import Container, Iterable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Literal, Union

import bpy


# a socket value to copy: a linked output socket, or a plain value (float, colour, vector...)
SocketValue = Union[bpy.types.NodeSocket, float, int, bool, tuple[float, ...], None]


NODE_COLOR = (0.30, 0.42, 0.55)   # colour of the nodes the operators add

COLOR_INPUTS = ("Base Color", "Color")


# --------------------------------------------------------------------------- scope helpers

def scope_objects(context: bpy.types.Context, types: Container[str] = ('MESH',)) -> list[bpy.types.Object]:
    if context.scene.model_utilities_scope == 'SELECTED':
        objs = context.selected_objects
    else:
        objs = context.scene.objects
    return [ob for ob in objs if ob.type in types]


def editable(id_data: bpy.types.ID | None) -> bool:
    return id_data is not None and id_data.library is None


def scope_materials(context: bpy.types.Context) -> list[bpy.types.Material]:
    """Node-based materials used by the objects in scope, each listed once."""
    mats = []
    for ob in scope_objects(context, types=('MESH', 'CURVE', 'SURFACE', 'META', 'FONT')):
        for slot in ob.material_slots:
            mat = slot.material
            if (editable(mat) and mat.node_tree is not None and getattr(mat, "use_nodes", True)
                    and mat not in mats):
                mats.append(mat)
    return mats


def scope_meshes(context: bpy.types.Context) -> list[tuple[bpy.types.Object, bpy.types.Mesh]]:
    """(object, mesh) pairs in scope, each mesh listed once."""
    seen: set[str] = set()
    pairs: list[tuple[bpy.types.Object, bpy.types.Mesh]] = []
    for ob in scope_objects(context):
        me = ob.data
        if editable(me) and me.name_full not in seen:
            seen.add(me.name_full)
            pairs.append((ob, me))
    return pairs


@contextmanager
def object_mode(context: bpy.types.Context) -> Iterator[None]:
    """Leave Edit Mode (so mesh data is up to date) for the duration, then go back."""
    mode = context.object.mode if context.object else 'OBJECT'
    if mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    try:
        yield
    finally:
        if mode != 'OBJECT' and context.object is not None:
            try:
                bpy.ops.object.mode_set(mode=mode)
            except RuntimeError:
                pass


# --------------------------------------------------------------------------- node helpers

def iter_nodes(tree: bpy.types.NodeTree | None, _seen: set[str] | None = None) -> Iterator[bpy.types.Node]:
    """All nodes of a node tree, including the ones inside node groups."""
    _seen = set() if _seen is None else _seen
    if tree is None or tree.name_full in _seen:
        return
    _seen.add(tree.name_full)
    for node in tree.nodes:
        yield node
        if node.bl_idname == 'ShaderNodeGroup' and editable(node.node_tree):
            yield from iter_nodes(node.node_tree, _seen)


def image_nodes(mats: Iterable[bpy.types.Material]) -> Iterator[bpy.types.ShaderNodeTexImage]:
    seen: set[int] = set()
    for mat in mats:
        for node in iter_nodes(mat.node_tree):
            if node.bl_idname == 'ShaderNodeTexImage' and node.as_pointer() not in seen:
                seen.add(node.as_pointer())
                yield node


def socket(sockets: Iterable[bpy.types.NodeSocket], identifier: str) -> bpy.types.NodeSocket | None:
    for s in sockets:
        if s.identifier == identifier:
            return s
    return None


def source(sock: bpy.types.NodeSocket | None) -> bpy.types.NodeSocket | None:
    """The output socket linked into `sock`, or None."""
    if sock is None or not sock.is_linked:
        return None
    links = sock.links
    return links[0].from_socket if links else None


def output_node(tree: bpy.types.NodeTree) -> bpy.types.Node | None:
    outputs = [n for n in tree.nodes if n.bl_idname == 'ShaderNodeOutputMaterial']
    for n in outputs:
        if n.is_active_output:
            return n
    return outputs[0] if outputs else None


def trace_shader(tree: bpy.types.NodeTree) -> tuple[bpy.types.Node | None, bpy.types.Node | None,
                                                bpy.types.NodeSocket | None]:
    """Find the material's main shader, walking down from the output through Mix/Add shaders.

    Returns (output node, shader node, alpha socket). The alpha socket is the Fac input of a
    "Mix Shader(Transparent BSDF, shader)" on the way (the usual way importers do transparency),
    or None.
    """
    out = output_node(tree)
    if out is None:
        return None, None, None
    src = source(out.inputs.get("Surface"))
    node = src.node if src else None
    alpha = None
    visited: set[int] = set()
    while node is not None and node.bl_idname in ('ShaderNodeMixShader', 'ShaderNodeAddShader') \
            and node.as_pointer() not in visited:
        visited.add(node.as_pointer())
        shader_ins = [s for s in node.inputs if s.type == 'SHADER']
        nodes = [source(s).node if source(s) else None for s in shader_ins]
        if (node.bl_idname == 'ShaderNodeMixShader' and len(nodes) == 2 and nodes[0] is not None
                and nodes[0].bl_idname == 'ShaderNodeBsdfTransparent'):
            alpha = node.inputs[0]
            node = nodes[1]
            continue
        candidates = [n for n in nodes if n is not None and n.bl_idname != 'ShaderNodeBsdfTransparent']
        node = candidates[0] if candidates else None
    return out, node, alpha


def color_input(shader: bpy.types.Node | None) -> bpy.types.NodeSocket | None:
    if shader is None:
        return None
    for name in COLOR_INPUTS:
        s = shader.inputs.get(name)
        if s is not None:
            return s
    return None


def find_upstream(sock: bpy.types.NodeSocket, idname: str, depth: int = 12) -> Any:
    """First node of type `idname` found walking upstream from an input socket, or None.
    (Any: its type depends on idname.)"""
    stack: list[tuple[bpy.types.NodeSocket, int]] = [(sock, 0)]
    seen: set[int] = set()
    while stack:
        s, d = stack.pop(0)
        src = source(s)
        if src is None or d > depth:
            continue
        node = src.node
        if node.as_pointer() in seen:
            continue
        seen.add(node.as_pointer())
        if node.bl_idname == idname:
            return node
        stack.extend((i, d + 1) for i in node.inputs)
    return None


def new_node(tree: bpy.types.NodeTree, idname: str, name: str, label: str,
             location: tuple[float, float]) -> Any:
    """A new node of type idname (returned as Any: its type depends on idname)."""
    node = tree.nodes.new(idname)
    node.name = name
    node.label = label
    node.location = location
    node.use_custom_color = True
    node.color = NODE_COLOR
    return node


def link_or_set(tree: bpy.types.NodeTree, value: SocketValue, to_sock: bpy.types.NodeSocket) -> None:
    """`value` is either an output socket (linked) or a plain value (copied)."""
    if value is None:
        return
    if isinstance(value, bpy.types.NodeSocket):
        tree.links.new(value, to_sock)
    else:
        try:
            to_sock.default_value = value
        except (TypeError, ValueError, AttributeError):
            pass


def socket_value(sock: bpy.types.NodeSocket) -> SocketValue:
    """Linked source socket if any, else a copy of the socket's own value."""
    src = source(sock)
    if src is not None:
        return src
    v = sock.default_value
    try:
        return tuple(v)
    except TypeError:
        return v


def set_dithered(mat: bpy.types.Material) -> None:
    """Order-independent transparency (Maya's 'depth peeling' equivalent)."""
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = 'DITHERED'
    elif hasattr(mat, "blend_method"):
        mat.blend_method = 'HASHED'


# --------------------------------------------------------------------------- operator bases

# what an operator's execute() returns
OperatorResult = set[Literal['RUNNING_MODAL', 'CANCELLED', 'FINISHED', 'PASS_THROUGH', 'INTERFACE']]

# The operator base classes are mixins, used with bpy.types.Operator; type checkers see them as operators.
if TYPE_CHECKING:
    OperatorMixin = bpy.types.Operator
else:
    OperatorMixin = object

class MaterialOperator(OperatorMixin):
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        mats = scope_materials(context)
        if not mats:
            self.report({'WARNING'}, "No node materials found" +
                        (" on the selected objects" if context.scene.model_utilities_scope == 'SELECTED' else ""))
            return {'CANCELLED'}
        changed = sum(1 for mat in mats if self.process(context, mat))
        self.report({'INFO'}, f"{self.bl_label}: {changed} of {len(mats)} materials changed")
        return {'FINISHED'}

    def process(self, context: bpy.types.Context, mat: bpy.types.Material) -> bool:
        """Change one material; returns whether it changed."""
        raise NotImplementedError


class ImageNodeOperator(OperatorMixin):
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        nodes = list(image_nodes(scope_materials(context)))
        if not nodes:
            self.report({'WARNING'}, "No Image Texture nodes found")
            return {'CANCELLED'}
        changed = sum(1 for node in nodes if self.process(node))
        self.report({'INFO'}, f"{self.bl_label}: {changed} of {len(nodes)} texture nodes changed")
        return {'FINISHED'}

    def process(self, node: bpy.types.ShaderNodeTexImage) -> bool:
        """Change one Image Texture node; returns whether it changed."""
        raise NotImplementedError
