"""Autodesk .fbx: binary (6.x and 7.x, including 7.5's 64-bit layout) and ASCII (6.x and 7.x)."""
from __future__ import annotations

import array
import base64
import binascii
import os
import re
import struct
import sys
import zlib
from typing import Any, Dict, List, Tuple

from . import Channel, Material, Mesh, Model, basename, find_file, keyframes, nums, size_text, transform_text

# a node property: a number, a bool, a string, raw bytes, or an array of numbers (an array.array in binary
# files, a list in ASCII files). Any, since which one depends on the file.
Prop = Any
Link = Tuple[Any, Any]   # (id of the object at the other end of a connection, connected property or None)
ObjectInfo = Tuple["Node", str, str]   # an object: (its node, its name, its sub-type, e.g. 'Mesh')
Props70 = Dict[str, List[Prop]]       # Properties70 / Properties60: name -> values

KTIME_PER_SECOND = 46186158000
AXES: dict[int, str] = {0: 'X', 1: 'Y', 2: 'Z'}
# material properties (Properties70 names) shown, and the texture slots
MATERIAL_PROPS = ('DiffuseColor', 'DiffuseFactor', 'AmbientColor', 'EmissiveColor', 'EmissiveFactor',
                  'SpecularColor', 'SpecularFactor', 'Shininess', 'ShininessExponent', 'ReflectionFactor',
                  'TransparentColor', 'TransparencyFactor', 'Opacity')
# the common material property names (the same in every format's summary); others: 'DiffuseFactor' ->
# 'diffuse factor'...
NAMES: dict[str, str] = {'DiffuseColor': 'color', 'AmbientColor': 'ambient', 'EmissiveColor': 'emissive',
         'SpecularColor': 'specular', 'ShininessExponent': 'shininess', 'Shininess': 'shininess (old)',
         'TransparentColor': 'transparent', 'Opacity': 'opacity', 'NormalMap': 'normal', 'Bump': 'bump'}


def _label(key: str) -> str:
    return NAMES.get(key) or re.sub(r'(?<!^)(?=[A-Z])', ' ', key).lower()
LAYER_ATTRS: dict[str, str] = {
    'LayerElementNormal': 'normals', 'LayerElementColor': 'colors', 'LayerElementTangent': 'tangents',
    'LayerElementBinormal': 'binormals', 'LayerElementSmoothing': 'smoothing'}


class Node:
    __slots__ = ('name', 'props', 'children')

    def __init__(self, name: str, props: list[Prop] | None = None,
                 children: list[Node] | None = None) -> None:
        self.name, self.props, self.children = name, props or [], children or []

    def find(self, name: str) -> Node | None:
        return next((c for c in self.children if c.name == name), None)

    def findall(self, name: str) -> list[Node]:
        return [c for c in self.children if c.name == name]

    def value(self, name: str, default: Any = None) -> Any:
        """The first value of the child named name, or default."""
        c = self.find(name)
        return c.props[0] if c is not None and c.props else default


# ----------------------------------------------------------------------------- binary

# ('c': byte arrays written by some exporters, like 'b')
# type code -> (array code, bytes per item)
ARRAY_TYPES: dict[str, tuple[str, int]] = {'f': ('f', 4), 'd': ('d', 8), 'l': ('q', 8), 'i': ('i', 4),
                                           'b': ('b', 1), 'c': ('B', 1)}


def _read_props(data: memoryview, pos: int, count: int) -> tuple[list[Prop], int]:
    props: list[Prop] = []
    for _ in range(count):
        t = chr(data[pos])
        pos += 1
        if t == 'Y':
            props.append(struct.unpack_from('<h', data, pos)[0]); pos += 2
        elif t == 'C':
            props.append(bool(data[pos])); pos += 1
        elif t == 'I':
            props.append(struct.unpack_from('<i', data, pos)[0]); pos += 4
        elif t == 'F':
            props.append(struct.unpack_from('<f', data, pos)[0]); pos += 4
        elif t == 'D':
            props.append(struct.unpack_from('<d', data, pos)[0]); pos += 8
        elif t == 'L':
            props.append(struct.unpack_from('<q', data, pos)[0]); pos += 8
        elif t in ('S', 'R'):
            n = struct.unpack_from('<I', data, pos)[0]; pos += 4
            raw = bytes(data[pos:pos + n]); pos += n
            props.append(raw.decode('utf-8', 'replace') if t == 'S' else raw)
        elif t in ARRAY_TYPES:
            length, encoding, size = struct.unpack_from('<III', data, pos); pos += 12
            raw = bytes(data[pos:pos + size]); pos += size
            if encoding == 1:
                raw = zlib.decompress(raw)
            code, width = ARRAY_TYPES[t]
            arr = array.array(code)
            arr.frombytes(raw[:length * width])
            if sys.byteorder != 'little':
                arr.byteswap()
            props.append(arr)
        else:
            raise ValueError(f'unknown FBX property type {t!r} at byte {pos - 1}')
    return props, pos


def _read_node(data: memoryview, pos: int, wide: bool) -> tuple[Node | None, int]:
    if wide:
        end, nprops, _plen = struct.unpack_from('<QQQ', data, pos); pos += 24
    else:
        end, nprops, _plen = struct.unpack_from('<III', data, pos); pos += 12
    name_len = data[pos]; pos += 1
    if end == 0:
        return None, pos
    name = bytes(data[pos:pos + name_len]).decode('ascii', 'replace'); pos += name_len
    props, pos = _read_props(data, pos, nprops)
    node = Node(name, props)
    null_len = 25 if wide else 13
    while pos < end:
        if end - pos == null_len:   # the null record that ends a node's children
            pos = end
            break
        child, pos = _read_node(data, pos, wide)
        if child is None:
            break
        node.children.append(child)
    return node, end


def parse_binary(data: memoryview) -> tuple[Node, int]:
    version = struct.unpack_from('<I', data, 23)[0]
    if not 2000 <= version < 100000:
        raise ValueError(f'damaged FBX file: invalid version number {version} in its header')
    wide = version >= 7500
    pos = 27
    nodes: list[Node] = []
    while pos < len(data) - (25 if wide else 13):
        node, pos = _read_node(data, pos, wide)
        if node is None:
            break
        nodes.append(node)
    return Node('', [], nodes), version


# ----------------------------------------------------------------------------- ASCII

_TOKEN = re.compile(r'''
    \s+ | ;[^\n]* |
    (?P<key>[A-Za-z_][\w|]*)\s*: |
    (?P<str>"(?:[^"\\]|\\.)*") |
    (?P<count>\*\d+) |
    (?P<num>[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?) |
    (?P<word>[A-Za-z_][\w.]*) |
    (?P<punct>[{},])
''', re.X)


def parse_ascii(text: str) -> Node:
    root = Node('')
    stack = [root]
    current: Node | None = None   # the node whose values are being read
    for m in _TOKEN.finditer(text):
        kind = m.lastgroup
        if kind is None:
            continue
        tok = m.group(kind)
        if kind == 'key':
            current = Node(tok)
            stack[-1].children.append(current)
        elif kind == 'punct':
            if tok == '{':
                if current is None:          # an anonymous block: keep the structure anyway
                    current = Node('')
                    stack[-1].children.append(current)
                stack.append(current)
                current = None
            elif tok == '}':
                if len(stack) > 1:
                    stack.pop()
                current = None
        elif current is not None:
            if kind == 'str':
                current.props.append(tok[1:-1])
            elif kind == 'num':
                current.props.append(float(tok) if any(c in tok for c in '.eE') else int(tok))
            elif kind == 'word':
                current.props.append(tok)
            # '*N' array counts are skipped: the values follow in an 'a:' child
    # 'Vertices: *N { a: 1,2,3 }' -> Vertices with the values as one array
    def fold(node: Node) -> None:
        for c in node.children:
            a = c.find('a')
            if a is not None and len(c.children) == 1 and not c.props:
                c.props = [a.props]
                c.children = []
            else:
                fold(c)
    fold(root)
    return root


# ----------------------------------------------------------------------------- interpretation

def _clean_name(name: object) -> str:
    """'Cube\\x00\\x01Model' (binary) or 'Model::Cube' (ASCII) -> 'Cube'"""
    if not isinstance(name, str):
        return str(name)
    if '\x00\x01' in name:
        return name.split('\x00\x01', 1)[0]
    if '::' in name:
        return name.split('::', 1)[1]
    return name


def _props70(node: Node | None) -> Props70:
    """Properties70 / Properties60 -> {name: values}"""
    out: Props70 = {}
    if node is None:
        return out
    for block in (node.find('Properties70'), node.find('Properties60')):
        if block is None:
            continue
        for p in block.children:
            if p.props:
                out[str(p.props[0])] = p.props[4:] if block.name == 'Properties70' else p.props[3:]
    return out


def _array(node: Node, name: str) -> Any:
    """A node's array of values (binary: an array, ASCII: a list), or []"""
    c = node.find(name)
    if c is None or not c.props:
        return []
    v = c.props[0]
    return v if isinstance(v, (list, array.array)) else c.props


def read_fbx(path: str) -> Model:
    with open(path, 'rb') as f:
        data = f.read()
    root: Node
    if data[:20] == b'Kaydara FBX Binary  ':
        root, version = parse_binary(memoryview(data))
        kind = 'binary'
    else:
        text = data.decode('utf-8', 'replace')
        root = parse_ascii(text)
        m = re.search(r'FBXVersion:\s*(\d+)', text)
        version = int(m.group(1)) if m else 0
        kind = 'ASCII'
    model = Model(path, f'FBX {version // 1000}.{version % 1000 // 100} {kind}' if version else f'FBX {kind}')
    header = root.find('FBXHeaderExtension')
    creator = (header.value('Creator') if header is not None else None) or root.value('Creator')
    if creator:
        model.info['generator'] = creator
    gs = _props70(root.find('GlobalSettings'))
    if 'UnitScaleFactor' in gs and gs['UnitScaleFactor']:
        scale = float(gs['UnitScaleFactor'][0])   # (cm)
        model.info['unit'] = ({1.0: '1 cm', 100.0: '1 m', 2.54: '1 inch', 30.48: '1 foot'}
                              .get(scale, f'{nums([scale])} cm'))
    if 'UpAxis' in gs and gs['UpAxis']:
        sign = int(gs.get('UpAxisSign', [1])[0])
        model.info['up axis'] = ('-' if sign < 0 else '') + AXES.get(int(gs['UpAxis'][0]), '?')
    if 'CustomFrameRate' in gs and float(gs['CustomFrameRate'][0]) > 0:
        model.info['frame rate'] = nums([float(gs['CustomFrameRate'][0])])

    folder = os.path.dirname(os.path.abspath(path))
    textures_used: list[str] = []

    # objects, by id (7.x: a number; 6.x: the 'Class::Name' string)
    objects: dict[Any, ObjectInfo] = {}
    objs = root.find('Objects')
    for o in (objs.children if objs is not None else []):
        if not o.props:
            continue
        if isinstance(o.props[0], (int, float)) and not isinstance(o.props[0], bool) and len(o.props) >= 2:
            oid, name, sub = o.props[0], o.props[1], (o.props[2] if len(o.props) > 2 else '')
        else:
            oid, name, sub = o.props[0], o.props[0], (o.props[1] if len(o.props) > 1 else '')
        objects[oid] = (o, _clean_name(name), str(sub))
    # connections: children -> parents
    parents: dict[Any, list[Link]] = {}    # object id -> what it is connected to (its parents)
    children: dict[Any, list[Link]] = {}   # object id -> what is connected to it (its children)
    conns = root.find('Connections')
    for c in (conns.children if conns is not None else []):
        if c.name not in ('C', 'Connect') or len(c.props) < 3:
            continue
        kind, src, dst = c.props[0], c.props[1], c.props[2]
        prop = c.props[3] if len(c.props) > 3 else None
        parents.setdefault(src, []).append((dst, prop))
        children.setdefault(dst, []).append((src, prop))

    def of_type(oid: Any, node_name: str, sub: str | None = None,
                links: dict[Any, list[Link]] = children) -> list[Link]:
        """The objects of a type (and sub-type) connected to object oid: [(id, connected property)]"""
        out: list[Link] = []
        for other, prop in links.get(oid, []):
            if other in objects and objects[other][0].name == node_name and (sub is None or objects[other][2] == sub):
                out.append((other, prop))
        return out

    # materials
    for oid, (o, name, _sub) in objects.items():
        if o.name != 'Material':
            continue
        desc: Material = {}
        shading = o.value('ShadingModel')
        if shading:
            desc['shading'] = str(shading).lower()
        props = _props70(o)
        # colors as they look: color x factor (e.g. Blender writes an emissive color of 1 with a factor of 0)
        for color, factor in (('DiffuseColor', 'DiffuseFactor'), ('EmissiveColor', 'EmissiveFactor'),
                              ('SpecularColor', 'SpecularFactor'), ('AmbientColor', 'AmbientFactor')):
            if props.get(color) and props.get(factor):
                value = float(props.pop(factor)[0])
                props[color] = [float(v) * value for v in props[color] if not isinstance(v, str)]
        for key in MATERIAL_PROPS:
            if key in props and props[key]:
                desc[_label(key)] = nums([float(v) for v in props[key] if not isinstance(v, str)])
        for tid, prop in of_type(oid, 'Texture'):
            tex = objects[tid][0]
            path = tex.value('RelativeFilename') or tex.value('FileName') or ''
            if not path:   # the texture's image ('Video')
                for vid, _p in of_type(tid, 'Video'):
                    path = objects[vid][0].value('RelativeFilename') or objects[vid][0].value('FileName') or ''
            label = basename(path) if path else f'({_clean_name(tex.props[1] if len(tex.props) > 1 else tid)})'
            tprops = _props70(tex)
            wraps: list[str] = []
            for axis in ('WrapModeU', 'WrapModeV'):
                if int(tprops.get(axis, [0])[0] or 0) == 1:
                    wraps.append(f'{axis[-1].lower()} clamp')
            slot = _label(str(prop or 'Texture'))
            desc[f'{slot} map'] = label + (f' [{", ".join(wraps)}]' if wraps else '')
            if path:
                textures_used.append(path)
        model.materials[name] = desc
    for oid, (o, name, _sub) in objects.items():
        if o.name == 'Video':
            content = o.find('Content')
            values = content.props if content is not None else []
            raw = next((p for p in values if isinstance(p, (bytes, bytearray))), b'')
            texts = [p.replace(' ', '') for p in values if isinstance(p, str) and p.strip()]
            if texts:   # ASCII files: base64 text, possibly split in several strings (each padded)
                try:
                    raw = b''.join(base64.b64decode(t) for t in texts)
                except (binascii.Error, ValueError):
                    raw = b'.' * (sum(len(t) for t in texts) * 3 // 4)
            vpath = o.value('RelativeFilename') or o.value('FileName') or name
            if isinstance(raw, (bytes, bytearray)) and raw:
                model.add_texture(f'{basename(vpath)} (embedded, {size_text(len(raw))})', data=bytes(raw))
            elif vpath:
                textures_used.append(vpath)
        elif o.name == 'Texture':
            tpath = o.value('RelativeFilename') or o.value('FileName')
            if tpath:
                textures_used.append(tpath)
    for tpath in textures_used:
        model.add_texture(basename(tpath), path=find_file(folder, tpath) or find_file(folder, basename(tpath)))

    # a texture embedded in the file is listed once, as embedded
    embedded = {t.split(' (embedded', 1)[0] for t in model.textures if ' (embedded' in t}
    model.textures -= embedded

    # scene: models (meshes, bones, nulls, cameras, lights)
    bones: list[str] = []
    cameras = lights = 0
    for oid, (o, name, sub) in objects.items():
        if o.name != 'Model':
            continue
        parent = next((objects[p][1] for p, _ in parents.get(oid, []) if p in objects and objects[p][0].name == 'Model'), None)
        props = _props70(o)
        model.add_node(name, parent, transform_text(*[props.get(k) for k in
                                                      ('Lcl Translation', 'Lcl Rotation', 'Lcl Scaling')]))
        if sub in ('LimbNode', 'Limb', 'Root'):
            bones.append(name)
        elif sub == 'Camera':
            cameras += 1
        elif sub == 'Light':
            lights += 1
        elif sub == 'Mesh' or o.find('Vertices') is not None:
            geoms = [g for g, _ in of_type(oid, 'Geometry')]
            geom = objects[geoms[0]][0] if geoms else (o if o.find('Vertices') is not None else None)
            mesh = Mesh(name)
            if geom is not None:
                _geometry(geom, mesh)
                gid = geoms[0] if geoms else oid
                for skin, _p in of_type(gid, 'Deformer', 'Skin'):
                    mesh.skinned = True
                for bs, _p in of_type(gid, 'Deformer', 'BlendShape'):
                    mesh.morphs += len(of_type(bs, 'Deformer', 'BlendShapeChannel'))
            mesh.materials = [objects[m][1] for m, _ in of_type(oid, 'Material')]
            model.add_mesh(mesh)
    model.bones = bones
    if cameras:
        model.counts['cameras'] = cameras
    if lights:
        model.counts['lights'] = lights

    # animations: one per animation stack ('take')
    for sid, (o, name, _sub) in objects.items():
        if o.name != 'AnimationStack':
            continue
        props = _props70(o)
        # (properties left at their default value, like a start of 0, aren't written)
        start = props.get('LocalStart') or props.get('ReferenceStart') or [0]
        stop = props.get('LocalStop') or props.get('ReferenceStop')
        length = (int(stop[0]) - int(start[0])) / KTIME_PER_SECOND if stop else None
        channels = 0
        keys: list[Channel] = []
        for layer, _ in of_type(sid, 'AnimationLayer'):
            for cn, _p in of_type(layer, 'AnimationCurveNode'):
                channels += 1
                owner = next((objects[o][1] for o, prop in parents.get(cn, []) if o in objects), '?')
                for curve, axis in of_type(cn, 'AnimationCurve'):
                    c = objects[curve][0]
                    label = f'{owner}.{objects[cn][1]}.{axis or "?"}'
                    keys.append((label, list(_array(c, 'KeyTime')), list(_array(c, 'KeyValueFloat'))))
        model.animations[name] = (length, channels, keyframes(keys))
    if not model.animations:   # FBX 6.x: Takes
        takes = root.find('Takes')
        for take in (takes.findall('Take') if takes is not None else []):
            span = take.find('LocalTime') or take.find('ReferenceTime')
            length = (int(span.props[1]) - int(span.props[0])) / KTIME_PER_SECOND if span is not None and len(span.props) >= 2 else None
            channels = sum(1 for c in take.children if c.name == 'Model')
            model.animations[_clean_name(take.props[0]) if take.props else '(take)'] = (length, channels, None)
    return model


def _geometry(geom: Node, mesh: Mesh) -> None:
    verts = _array(geom, 'Vertices')
    mesh.positions = [tuple(float(v) for v in verts[i:i + 3]) for i in range(0, len(verts) - 2, 3)]
    mesh.vertices = len(mesh.positions)
    corners = 0
    for idx in _array(geom, 'PolygonVertexIndex'):
        corners += 1
        if idx < 0:
            mesh.polygons += 1
            mesh.triangles += max(corners - 2, 0)
            corners = 0
    uv_layers = len(geom.findall('LayerElementUV'))
    for i in range(uv_layers):
        mesh.attributes.add('uv' if i == 0 else f'uv{i + 1}')
    for tag, attr in LAYER_ATTRS.items():
        if geom.find(tag) is not None:
            mesh.attributes.add(attr)
