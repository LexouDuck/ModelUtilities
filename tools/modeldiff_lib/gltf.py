"""glTF 2.0: .gltf (embedded or external buffers) and .glb."""
from __future__ import annotations

import base64
import json
import os
import struct
import urllib.parse
from typing import Any, Dict

from . import Channel, Material, Mesh, Model, basename, find_file, keyframes, nums, size_text, transform_text

Json = Dict[str, Any]   # a JSON object of the file

COMPONENTS: dict[int, tuple[str, int]] = {   # componentType -> (struct code, bytes)
    5120: ('b', 1),
    5121: ('B', 1),
    5122: ('h', 2),
    5123: ('H', 2),
    5125: ('I', 4),
    5126: ('f', 4),
}
SIZES: dict[str, int] = {
    'SCALAR': 1,
    'VEC2': 2,
    'VEC3': 3,
    'VEC4': 4,
    'MAT2': 4,
    'MAT3': 9,
    'MAT4': 16,
}
FILTERS: dict[int, str] = {
    9728: 'nearest',
    9729: 'linear',
    9984: 'nearest mipmap nearest',
    9985: 'linear mipmap nearest',
    9986: 'nearest mipmap linear',
    9987: 'linear mipmap linear',
}
WRAPS: dict[int, str] = {
    10497: 'repeat',
    33648: 'mirror',
    33071: 'clamp',
}
TEXTURE_SLOTS: tuple[tuple[str | None, str, str], ...] = (   # (parent object, texture key, label)
    ('pbrMetallicRoughness', 'baseColorTexture', 'color map'),
    ('pbrMetallicRoughness', 'metallicRoughnessTexture', 'metallic/roughness map'),
    (None, 'normalTexture', 'normal map'),
    (None, 'occlusionTexture', 'occlusion map'),
    (None, 'emissiveTexture', 'emissive map')
)


class _Gltf:
    def __init__(self, path: str) -> None:
        self.path = path
        self.folder = os.path.dirname(os.path.abspath(path))
        with open(path, 'rb') as f:
            data = f.read()
        self.bin: bytes | None = None
        json_data: Json | None = None
        if data[:4] == b'glTF':
            _magic, self.version, length = struct.unpack_from('<4sII', data, 0)
            pos = 12
            while pos + 8 <= min(length, len(data)):
                size, kind = struct.unpack_from('<I4s', data, pos)
                chunk = data[pos + 8:pos + 8 + size]
                if kind == b'JSON':
                    json_data = json.loads(chunk.decode('utf-8'))
                elif kind == b'BIN\x00':
                    self.bin = chunk
                pos += 8 + size + (-size % 4)
            if json_data is None:
                raise ValueError('no JSON chunk in .glb')
        else:
            json_data = json.loads(data.decode('utf-8-sig'))
        self.json: Json = json_data
        self.buffers: dict[int, bytes] = {}
        self.missing: set[str] = set()   # buffer files not found

    def buffer(self, index: int) -> bytes:
        if index not in self.buffers:
            buf = self.json.get('buffers', [])[index]
            uri = buf.get('uri')
            data = b''
            if uri is None:
                data = self.bin or b''
            elif uri.startswith('data:'):
                data = base64.b64decode(uri.split(',', 1)[1])
            else:
                p = os.path.join(self.folder, urllib.parse.unquote(uri))
                if os.path.isfile(p):
                    with open(p, 'rb') as f:
                        data = f.read()
                else:
                    self.missing.add(urllib.parse.unquote(uri))
            self.buffers[index] = data
        return self.buffers[index]

    def accessor(self, index: int) -> list[tuple[Any, ...]]:
        """The accessor's values, as a list of tuples (or [] if its data is missing)."""
        acc = self.json['accessors'][index]
        code, width = COMPONENTS[acc['componentType']]
        n = SIZES[acc['type']]
        count = acc['count']
        values: list[tuple[Any, ...]] = [(0,) * n] * count
        if 'bufferView' in acc:
            view = self.json['bufferViews'][acc['bufferView']]
            data = self.buffer(view['buffer'])
            start = view.get('byteOffset', 0) + acc.get('byteOffset', 0)
            stride = view.get('byteStride') or n * width
            if not data or start + stride * (count - 1) + n * width > len(data):
                return []
            fmt = '<' + code * n
            values = [struct.unpack_from(fmt, data, start + i * stride) for i in range(count)]
        sparse = acc.get('sparse')
        if sparse:
            iv = self.json['bufferViews'][sparse['indices']['bufferView']]
            vv = self.json['bufferViews'][sparse['values']['bufferView']]
            icode, iw = COMPONENTS[sparse['indices']['componentType']]
            idata, vdata = self.buffer(iv['buffer']), self.buffer(vv['buffer'])
            io = iv.get('byteOffset', 0) + sparse['indices'].get('byteOffset', 0)
            vo = vv.get('byteOffset', 0) + sparse['values'].get('byteOffset', 0)
            values = list(values)
            for i in range(sparse['count']):
                at = struct.unpack_from('<' + icode, idata, io + i * iw)[0]
                values[at] = struct.unpack_from('<' + code * n, vdata, vo + i * n * width)
        return values


def _image_data(g: _Gltf, index: int) -> tuple[bytes | None, str | None]:
    """The image's bytes (embedded) or file path (external): (data, path)"""
    img = g.json.get('images', [])[index]
    uri = img.get('uri')
    if 'bufferView' in img:
        view = g.json['bufferViews'][img['bufferView']]
        data = g.buffer(view['buffer'])
        start = view.get('byteOffset', 0)
        return data[start:start + view['byteLength']], None
    if uri and uri.startswith('data:'):
        try:
            return base64.b64decode(uri.split(',', 1)[1]), None
        except ValueError:
            return None, None
    if uri:
        return None, find_file(g.folder, uri)
    return None, None


def _image_label(g: _Gltf, index: int) -> str:
    img = g.json.get('images', [])[index]
    uri = img.get('uri')
    if uri and not uri.startswith('data:'):
        return basename(urllib.parse.unquote(uri))
    name = img.get('name') or f'image #{index}'
    mime = img.get('mimeType') or (uri.split(';', 1)[0][5:] if uri else '')
    size = 0
    if 'bufferView' in img:
        size = g.json['bufferViews'][img['bufferView']].get('byteLength', 0)
    elif uri:
        size = len(uri.split(',', 1)[1]) * 3 // 4
    return f'{name} (embedded {mime or "image"}, {size_text(size)})'


def _texture_label(g: _Gltf, info: Json) -> str:
    tex = g.json.get('textures', [])[info['index']]
    source = tex.get('source')
    for ext in tex.get('extensions', {}).values():   # KHR_texture_basisu, EXT_texture_webp...
        if isinstance(ext, dict) and 'source' in ext:
            source = ext['source']
    label = _image_label(g, source) if source is not None else f'(texture #{info["index"]})'
    notes: list[str] = []
    if 'sampler' in tex:
        s = g.json['samplers'][tex['sampler']]
        if 'magFilter' in s:
            notes.append(FILTERS.get(s['magFilter'], str(s['magFilter'])))
        wraps = {WRAPS.get(s.get('wrapS', 10497)), WRAPS.get(s.get('wrapT', 10497))}
        if wraps != {'repeat'}:
            notes.append('/'.join(sorted(w for w in wraps if w)))
    if info.get('texCoord', 0):
        notes.append(f'uv{info["texCoord"] + 1}')
    if 'KHR_texture_transform' in info.get('extensions', {}):
        notes.append('transformed')
    return label + (f' [{", ".join(notes)}]' if notes else '')


def _material(g: _Gltf, mat: Json) -> Material:
    desc: Material = {}
    pbr = mat.get('pbrMetallicRoughness', {})
    desc['alpha mode'] = mat.get('alphaMode', 'OPAQUE').lower()
    if desc['alpha mode'] == 'mask':
        desc['alpha cutoff'] = nums([mat.get('alphaCutoff', 0.5)])
    if mat.get('doubleSided'):
        desc['double sided'] = 'yes'
    if 'baseColorFactor' in pbr:
        rgba = list(pbr['baseColorFactor']) + [1.0] * 4
        desc['color'] = nums(rgba[:3])
        if rgba[3] != 1:
            desc['opacity'] = nums(rgba[3:4])
    for key, label in (('metallicFactor', 'metallic'), ('roughnessFactor', 'roughness')):
        if key in pbr:
            desc[label] = nums([pbr[key]])
    if 'emissiveFactor' in mat and any(mat['emissiveFactor']):
        desc['emissive'] = nums(mat['emissiveFactor'])
    for parent, key, label in TEXTURE_SLOTS:
        info = (pbr if parent else mat).get(key)
        if info is not None and 'index' in info:
            desc[label] = _texture_label(g, info)
    exts = sorted(mat.get('extensions', {}))
    if exts:
        desc['extensions'] = ', '.join(exts)
    return desc


def _triangles(g: _Gltf, prim: Json, vertex_count: int) -> int:
    mode = prim.get('mode', 4)
    n = g.json['accessors'][prim['indices']]['count'] if 'indices' in prim else vertex_count
    if mode == 4:
        return n // 3
    if mode in (5, 6):
        return max(n - 2, 0)
    return 0


def read_gltf(path: str) -> Model:
    try:
        return _read(path)
    except (AttributeError, KeyError, TypeError, IndexError, ValueError) as error:
        raise ValueError(f'invalid glTF file ({type(error).__name__}: {error})') from error


def _read(path: str) -> Model:
    g = _Gltf(path)
    j = g.json
    asset = j.get('asset', {})
    binary = path.lower().endswith('.glb') or g.bin is not None
    model = Model(path, f'glTF {asset.get("version", "?")}' + (' (.glb)' if binary else ' (.gltf)'))
    if asset.get('generator'):
        model.info['generator'] = asset['generator']
    for key, label in (('extensionsUsed', 'extensions used'), ('extensionsRequired', 'extensions required')):
        if j.get(key):
            model.info[label] = ', '.join(sorted(j[key]))
    materials = j.get('materials', [])
    mat_names = [m.get('name') or f'material #{i}' for i, m in enumerate(materials)]
    for name, mat in zip(mat_names, materials):
        model.materials[name] = _material(g, mat)
    for i in range(len(j.get('images', []))):
        data, file = _image_data(g, i)
        model.add_texture(_image_label(g, i), data=data, path=file)
    nodes = j.get('nodes', [])
    node_names = [n.get('name') or f'node #{i}' for i, n in enumerate(nodes)]
    parent: dict[int, int] = {}   # node index -> its parent's
    for i, n in enumerate(nodes):
        for c in n.get('children', []):
            parent[c] = i
    for i, n in enumerate(nodes):
        trs = transform_text(n.get('matrix'), n.get('translation'), n.get('rotation'), n.get('scale'))
        model.add_node(node_names[i], node_names[parent[i]] if i in parent else None, trs)
        if 'mesh' not in n:
            continue
        gm = j['meshes'][n['mesh']]
        mesh = Mesh(node_names[i] if n.get('name') else (gm.get('name') or node_names[i]))
        mesh.skinned = 'skin' in n
        for prim in gm.get('primitives', []):
            attrs = prim.get('attributes', {})
            if 'POSITION' not in attrs:
                continue
            count = j['accessors'][attrs['POSITION']]['count']
            positions = g.accessor(attrs['POSITION'])
            mesh.positions += [tuple(float(v) for v in p) for p in positions]
            mesh.vertices += count
            tris = _triangles(g, prim, count)
            mesh.triangles += tris
            mesh.polygons += tris
            for a in attrs:
                base, _, idx = a.partition('_')
                if a == 'NORMAL':
                    mesh.attributes.add('normals')
                elif a == 'TANGENT':
                    mesh.attributes.add('tangents')
                elif base == 'TEXCOORD':
                    mesh.attributes.add('uv' if idx == '0' else f'uv{int(idx) + 1}')
                elif base == 'COLOR':
                    mesh.attributes.add('colors' if idx == '0' else f'colors{int(idx) + 1}')
                elif base == 'JOINTS':
                    mesh.skinned = mesh.skinned or 'skin' in n
            mesh.morphs = max(mesh.morphs, len(prim.get('targets', [])))
            if 'material' in prim:
                name = mat_names[prim['material']]
                if name not in mesh.materials:
                    mesh.materials.append(name)
        model.add_mesh(mesh)
    bones: list[str] = []
    for skin in j.get('skins', []):
        bones += [node_names[b] for b in skin.get('joints', []) if node_names[b] not in bones]
    model.bones = bones
    for i, anim in enumerate(j.get('animations', [])):
        start = end = None
        for s in anim.get('samplers', []):
            acc = j['accessors'][s['input']]
            lo, hi = acc.get('min'), acc.get('max')
            if lo is None or hi is None:
                times = [t[0] for t in g.accessor(s['input'])]
                lo, hi = ([min(times)], [max(times)]) if times else (None, None)
            if lo is not None:
                start = lo[0] if start is None else min(start, lo[0])
                end = hi[0] if end is None else max(end, hi[0])
        name = anim.get('name') or f'animation #{i}'
        samplers = anim.get('samplers', [])
        keys: list[Channel] = []
        for c in anim.get('channels', []):
            if c.get('sampler', -1) < len(samplers):
                target = c.get('target', {})
                label = f'{node_names[target["node"]] if "node" in target else "?"}.{target.get("path", "?")}'
                s = samplers[c['sampler']]
                keys.append((label, g.accessor(s['input']), g.accessor(s['output'])))
        model.animations[name] = ((end - start) if start is not None else None, len(anim.get('channels', [])),
                                  keyframes(keys))
    if j.get('cameras'):
        model.counts['cameras'] = len(j['cameras'])
    lights = j.get('extensions', {}).get('KHR_lights_punctual', {}).get('lights', [])
    if lights:
        model.counts['lights'] = len(lights)
    if len(j.get('scenes', [])) > 1:
        model.counts['scenes'] = len(j['scenes'])
    for uri in sorted(g.missing):
        model.warnings.append(f'buffer file not found: {uri}')
    return model
