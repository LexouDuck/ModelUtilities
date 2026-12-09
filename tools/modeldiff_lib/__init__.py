"""Shared core of objdiff / daediff / fbxdiff / gltfdiff / modeldiff.

Each format's reader (obj.py, dae.py, fbx.py, gltf.py) fills a Model: a summary of the file that is
the same for every format, so that any two files can be compared, even of different formats (e.g. a
.dae rip and the .glb it was converted to). compare() lists how one Model differs from another.
Only the Python standard library is used.
"""
from __future__ import annotations

import argparse
import hashlib
import math
import os
import re
import struct
import sys
from typing import IO, Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, TypeVar, Union

from .matching import Rename

Point = Tuple[float, ...]                             # a vertex position: (x, y, z)
Bounds = Tuple[Point, Point]                          # (min corner, max corner)
Keyframes = Dict[str, Tuple[List[float], List[float]]]  # channel label -> (times, values), as flat lists
Animation = Tuple[Optional[float], int, Optional[Keyframes]]  # (length in s or None, channels, keyframes)
TextureData = Tuple[str, int, Optional[Tuple[int, int]]]    # (MD5 of the content, bytes, (width, height))
Material = Dict[str, str]                             # property -> value, as text
NodeInfo = Tuple[Optional[str], str]                  # (parent name or None, transform as text)
KeySamples = Sequence[Union[float, Sequence[float]]]  # keyframe times or values: numbers or tuples of numbers
Channel = Tuple[Any, KeySamples, KeySamples]          # (label, times, values) of an animated channel
T = TypeVar('T')

# formats that store the same kind of data (compared in full with each other)
FAMILIES: dict[str, str] = {
    '.obj': 'obj',
    '.mtl': 'obj',
    '.dae': 'dae',
    '.fbx': 'fbx',
    '.glb': 'gltf',
    '.gltf': 'gltf',
}
# mesh attributes that mean the same thing in every format
COMMON_ATTRIBUTES = ('normals', 'uv', 'uv2', 'uv3', 'uv4', 'colors', 'tangents')

FORMATS: dict[str, tuple[str, str]] = {   # extension -> (reader module, reader function)
    '.obj': ('obj', 'read_obj'),
    '.mtl': ('obj', 'read_mtl'),
    '.dae': ('dae', 'read_dae'),
    '.fbx': ('fbx', 'read_fbx'),
    '.glb': ('gltf', 'read_gltf'),
    '.gltf': ('gltf', 'read_gltf'),
}


class Mesh:
    """A mesh object: named after the object / node that places it in the scene."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.vertices = 0         # vertices as the format stores them
        self.triangles = 0        # after splitting polygons into triangles
        self.polygons = 0         # faces as stored (triangles, quads, n-gons)
        self.positions: list[Point] = []    # vertex positions (x, y, z), in the mesh's own space
        self.attributes: set[str] = set()   # 'normals', 'uv', 'uv2'..., 'colors', 'tangents'...
        self.materials: list[str] = []      # material names, in slot order
        self.skinned = False
        self.morphs = 0           # morph targets / shape keys / blend shapes


class Model:
    def __init__(self, path: str, fmt: str) -> None:
        self.path = path
        self.format = fmt         # e.g. 'glTF 2.0 (.glb)'
        self.info: dict[str, str] = {}              # label -> value: generator, version, unit, up axis...
        self.meshes: dict[str, Mesh] = {}           # object name -> Mesh
        self.nodes: dict[str, NodeInfo] = {}        # node / object name -> (parent name, transform as text)
        self.bones: list[str] = []                  # names, in file order
        self.materials: dict[str, Material] = {}    # name -> {property: value}
        self.textures: set[str] = set()             # image file names (or descriptions of embedded images)
        self.texture_data: dict[str, TextureData] = {}  # texture -> (content hash, size in bytes, (w, h) or None)
        self.animations: dict[str, Animation] = {}  # name -> (length in seconds or None, number of animated channels, keyframes: {channel: (times, values)} or None)
        self.counts: dict[str, int] = {}            # 'cameras': n, 'lights': n...
        self.warnings: list[str] = []               # things the reader couldn't read

    def add_mesh(self, mesh: Mesh) -> Mesh:
        name, n = mesh.name, 2
        while name in self.meshes:
            name, n = f'{mesh.name} #{n}', n + 1
        mesh.name = name
        self.meshes[name] = mesh
        return mesh

    def add_node(self, name: str, parent: str | None, transform: str) -> None:
        key, n = name, 2
        while key in self.nodes:
            key, n = f'{name} #{n}', n + 1
        self.nodes[key] = (parent, transform)

    def add_texture(self, label: str, data: bytes | None = None, path: str | None = None) -> None:
        """A texture (label: as shown), with its content if it's available: data (bytes), or the file at path."""
        self.textures.add(label)
        if data is None and path:
            try:
                with open(path, 'rb') as f:
                    data = f.read()
            except OSError:
                data = None
        if data:
            self.texture_data[label] = (hashlib.md5(data).hexdigest(), len(data), image_size(data, label))

    def positions(self) -> list[Point]:
        return [p for m in self.meshes.values() for p in m.positions]

    def bounds(self) -> Bounds | None:
        pos = self.positions()
        if not pos:
            return None
        xs, ys, zs = zip(*pos)
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


# ----------------------------------------------------------------------------- formatting helpers

def num(x: object, digits: int = 3) -> str:
    """1.0 -> '1', 0.5000001 -> '0.5'"""
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return str(x)
        text = f'{x:.{digits}f}'.rstrip('0').rstrip('.')
        return '0' if text in ('-0', '') else text
    return str(x)


def nums(values: Iterable[Any], digits: int = 3) -> str:
    """Numbers (or numeric text) as text, separated by spaces: [1.0, 0.25] -> '1 0.25'"""
    return ' '.join(num(float(v), digits) for v in values)


def transform_text(*parts: Sequence[float] | str | None) -> str:
    """A node transform as text, for change detection: rounded numbers."""
    return '; '.join(nums(p, 4) if isinstance(p, (list, tuple)) else str(p) for p in parts if p is not None)


def image_size(data: bytes, name: str = '') -> tuple[int, int] | None:
    """(width, height) of a PNG / JPEG / BMP / GIF / DDS / TGA image, or None"""
    try:
        if '.tga' in name.lower() and len(data) >= 18 and data[2] in (1, 2, 3, 9, 10, 11):
            return struct.unpack('<HH', data[12:16])
        if data[:8] == b'\x89PNG\r\n\x1a\n':
            return struct.unpack('>II', data[16:24])
        if data[:2] == b'BM':
            w, h = struct.unpack('<ii', data[18:26])
            return w, abs(h)
        if data[:6] in (b'GIF87a', b'GIF89a'):
            return struct.unpack('<HH', data[6:10])
        if data[:4] == b'DDS ':
            h, w = struct.unpack('<II', data[12:20])
            return w, h
        if data[:2] == b'\xff\xd8':
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker, length = data[i + 1], struct.unpack('>H', data[i + 2:i + 4])[0]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack('>HH', data[i + 5:i + 9])
                    return w, h
                i += 2 + length
    except struct.error:
        pass
    return None


def find_file(folder: str, path: object) -> str | None:
    """A file referenced by a model: as given (absolute, or relative to the model's folder), else by
    its name in the model's folder. None if it isn't found."""
    import urllib.parse
    p = urllib.parse.unquote(str(path)).replace('\\', '/')
    if p.lower().startswith('file://'):
        p = p[7:]
        if len(p) > 2 and p[0] == '/' and p[2] == ':':   # file:///C:/...
            p = p[1:]
    for candidate in (p, os.path.join(folder, p), os.path.join(folder, basename(p))):
        if os.path.isfile(candidate):
            return candidate
    return None


def size_text(n: int) -> str:
    return f'{n} B' if n < 1024 else f'{n / 1024:.0f} KB' if n < 1024 * 1024 else f'{n / 1048576:.1f} MB'


def keyframes(channels: Iterable[Channel]) -> Keyframes | None:
    """An animation's keyframes, for comparison: channels = [(label, times, values), ...], the times
    and values being lists of numbers or of tuples. -> {label: (times, values)} as flat float lists"""
    out: Keyframes = {}

    def flat(seq: KeySamples) -> list[float]:
        return [float(x) for item in seq for x in (item if isinstance(item, (tuple, list)) else (item,))]

    for label, times, values in channels:
        key, n = str(label), 2
        while key in out:
            key, n = f'{label} #{n}', n + 1
        out[key] = (flat(times), flat(values))
    return out or None


def basename(path: object) -> str:
    return os.path.basename(str(path).replace('\\', '/'))


def _diag(model: Model) -> float:
    """The model's size: the diagonal of the box around its (finite) vertex positions"""
    pos = [p for p in model.positions() if all(math.isfinite(v) for v in p)]
    if not pos:
        return 0.0
    xs, ys, zs = zip(*pos)
    return math.dist((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))


def _grid(p: Point, q: float) -> tuple[float, ...]:
    """A position snapped to a grid of step q (positions closer than q compare equal). Coordinates that
    are infinite or NaN (in damaged files) can't be rounded: they are kept as they are."""
    return tuple(round(v / q) if math.isfinite(v / q) else v for v in p[:3])


def _unique_positions(positions: Iterable[Point], quantum: float) -> set[tuple[float, ...]]:
    q = quantum or 1e-9
    return {_grid(p, q) for p in positions}


def _list(items: Iterable[str], limit: int) -> str:
    items = list(items)
    indent = "      "
    return f'\n{indent}' + f'\n{indent}'.join(items[:limit]) + (f'\n{indent}(+{len(items) - limit} more)' if len(items) > limit else '')


def _set_diff(
    label: str,
    a: Iterable[str],
    b: Iterable[str],
    out: list[str],
    limit: int = 40,
) -> None:
    add, rem = sorted(set(b) - set(a)), sorted(set(a) - set(b))
    if add:
        out.append(f'  + {label}: ' + _list(add, limit))
    if rem:
        out.append(f'  - {label}: ' + _list(rem, limit))


def _moved(pa: Sequence[Point], pb: Sequence[Point], eps: float) -> tuple[int, float, float]:
    """(number of vertices that moved, max distance, average distance of the moved ones)"""
    moved = [math.dist(p, q) for p, q in zip(pa, pb)]
    far = [d for d in moved if d > eps]
    return len(far), (max(far) if far else 0.0), (sum(far) / len(far) if far else 0.0)


def _same_shape_reordered(pa: Sequence[Point], pb: Sequence[Point], quantum: float) -> bool:
    """Same positions (as a multiset), in a different order?"""
    q = quantum or 1e-9

    def key(pts: Iterable[Point]) -> list[tuple[float, ...]]:
        return sorted(_grid(p, q) for p in pts)

    return key(pa) == key(pb)


# ----------------------------------------------------------------------------- comparison

def _family(model: Model) -> str | None:
    return FAMILIES.get(os.path.splitext(model.path)[1].lower())


def _stem(texture: str) -> str:
    """'Skin.PNG', 'skin (embedded image/png, 2 KB) [nearest]' -> 'skin': to match textures across formats"""
    name = texture.split(' [', 1)[0].split(' (', 1)[0]
    return os.path.splitext(basename(name))[0].lower()


def _file_stem(model: Model) -> str:
    return os.path.splitext(basename(model.path))[0]


def _position_key(positions: Iterable[Point], quantum: float) -> int:
    q = quantum or 1e-9
    return hash(tuple(sorted(_grid(p, q) for p in positions)))


def _channel_key(times: Sequence[float], values: Sequence[float]) -> int:
    return hash(tuple(round(v, 3) for v in times) + (None,) + tuple(round(v, 3) for v in values))


def _channel_keys(keys: Keyframes) -> tuple[list[int], list[int]]:
    """(all channels' keys, the keys of the channels that move): sorted hashes, to compare animations
    whatever the names of their nodes. Channels that don't move (e.g. a scale of 1 all along) are the
    same in many unrelated animations, so they're left out of the similarity."""
    every = sorted(_channel_key(t, v) for t, v in keys.values())
    moving = sorted(_channel_key(t, v) for t, v in keys.values() if v and max(v) - min(v) > 1e-6)
    return every, moving


class _Pairing:
    """Which parts of model a are which parts of model b, even when their names differ."""

    def __init__(self, a: Model, b: Model, eps: float) -> None:
        from .matching import match
        self.a, self.b = a, b
        stem_a, stem_b = _file_stem(a), _file_stem(b)
        self.stems = stem_a, stem_b
        cache: dict[tuple[str, int, str], Any] = {}

        def cached(kind: str, model: Model, name: str, compute: Callable[[], T]) -> T:
            k = (kind, id(model), name)
            if k not in cache:
                cache[k] = compute()
            value: T = cache[k]
            return value

        # textures first: materials refer to them, meshes to materials
        def texture_content(x: str, y: str) -> float:
            da, db = a.texture_data.get(x), b.texture_data.get(y)
            if not da or not db:
                return 0
            # identical images only: a model's textures often all have the same size
            return 1.0 if da[0] == db[0] else 0
        self.textures = match(sorted(a.textures), sorted(b.textures), stem_a, stem_b, key=_stem,
                              content=texture_content)

        def material_content(x: str, y: str) -> float:
            ma, mb = a.materials[x], b.materials[y]
            keys = set(ma) | set(mb)
            same = sum(1 for k in keys if self.same_value(k, ma.get(k), mb.get(k)))
            return same / len(keys) if keys else 0.5
        self.materials = match(list(a.materials), list(b.materials), stem_a, stem_b, content=material_content)

        def mesh_content(x: str, y: str) -> float:
            ma, mb = a.meshes[x], b.meshes[y]
            if (ma.vertices, ma.triangles) == (mb.vertices, mb.triangles):
                ka = cached('mesh', a, x, lambda: _position_key(ma.positions, eps))
                kb = cached('mesh', b, y, lambda: _position_key(mb.positions, eps))
                return 1.0 if ka == kb else 0.7
            def ratio(p: int, q: int) -> float:
                return min(p, q) / max(p, q) if max(p, q) else 1.0
            return 0.6 * ratio(ma.triangles, mb.triangles) * ratio(ma.vertices, mb.vertices)
        self.meshes = match(list(a.meshes), list(b.meshes), stem_a, stem_b, content=mesh_content)

        # nodes: by name only (many nodes have the same transform), starting from the meshes' nodes
        self.nodes = match(list(a.nodes), list(b.nodes), stem_a, stem_b, seed=self.meshes)

        def animation_content(x: str, y: str) -> float:
            """1: identical keys; else the share of the (moving) channels whose keys are identical"""
            ka, kb = a.animations[x][2] or {}, b.animations[y][2] or {}
            fa = cached('anim', a, x, lambda: _channel_keys(ka))
            fb = cached('anim', b, y, lambda: _channel_keys(kb))
            if not fa[0] or not fb[0]:
                return 0
            if fa == fb:
                return 1.0
            common = sum(min(fa[1].count(k), fb[1].count(k)) for k in set(fa[1]))
            return 0.9 * common / max(len(fa[1]), len(fb[1]), 1)
        self.animations = match(list(a.animations), list(b.animations), stem_a, stem_b,
                                content=animation_content)

    def node(self, name: str) -> str:
        """a's node name -> b's"""
        return self.nodes.get(name, name)

    def texture_value(self, value: str) -> str:
        """a material's texture slot value, with a's texture name changed to b's"""
        label, sep, rest = value.partition(' [')
        return self.textures.get(label, label) + sep + rest

    def same_value(self, key: str, va: str | None, vb: str | None, cross: bool = False) -> bool:
        if va is None or vb is None:
            return va == vb
        if key.endswith(' map'):
            if cross:
                return _stem(self.texture_value(va)) == _stem(vb)
            return self.texture_value(va) == vb
        return va == vb

    def channel(self, label: str) -> str:
        """an animated channel's label ('bone.rotation', 'node/transform'), with a's node name changed to b's"""
        m = re.match(r'([^./]*)([./].*)?$', label)
        if m is None:   # (can't happen: the pattern matches any label)
            return label
        return self.node(m.group(1)) + (m.group(2) or '')

    def renames(self, cross: bool) -> list[Rename]:
        """[(kind, old, new)] of the parts paired despite different names"""
        out: list[Rename] = []
        names_of: dict[str, Iterable[str]] = {
            'mesh': self.a.meshes,
            'node': self.a.nodes,
            'material': self.a.materials,
            'texture': sorted(self.a.textures),
            'animation': self.a.animations,
        }
        for kind, mapping in (
            ('mesh', self.meshes),
            ('node', self.nodes),
            ('material', self.materials),
            ('texture', self.textures),
            ('animation', self.animations)
        ):
            for old, new in _in_order(mapping, names_of[kind]):
                if old == new or (kind == 'texture' and _stem(old) == _stem(new)):
                    continue   # (a texture's label changes when it gets embedded: not a rename)
                if kind == 'node' and old in self.meshes and self.meshes[old] == new:
                    continue   # already listed as a mesh
                out.append((kind, old, new))
        return out


def _keys_differ(ka: Keyframes, kb: Keyframes, channel: Callable[[str], str] | None = None) -> bool:
    """Do 2 animations' keyframes differ (beyond float precision: binary vs text files...)?
    channel: renames a's channel labels to b's (when nodes were renamed)."""
    if channel is not None:
        ka = {channel(k): v for k, v in ka.items()}
    if set(ka) != set(kb):
        return True
    def close(x: float, y: float) -> bool:
        return abs(x - y) <= 1e-4 * max(1.0, abs(x), abs(y))

    for label, (ta, va) in ka.items():
        tb, vb = kb[label]
        if len(ta) != len(tb) or len(va) != len(vb):
            return True
        if not all(close(x, y) for x, y in zip(ta, tb)) or not all(close(x, y) for x, y in zip(va, vb)):
            return True
    return False


PLURALS: dict[str, str] = {'mesh': 'meshes'}


def _count(n: int, kind: str) -> str:
    return f'{n} {kind}' if n == 1 else f'{n} {PLURALS.get(kind, kind + "s")}'


def compare(a: Model, b: Model, limit: int = 12) -> list[str]:
    """-> list of lines describing how b differs from a (empty: nothing found).
    Parts are paired by name, and else by how their names changed and by content (see matching.py).
    Files of different formats are compared on what both formats can express: the same property
    names, counts rather than vertex positions and transforms (formats differ in axes, units and
    in what they apply to vertices), and textures by name without extension."""
    from .matching import rename_groups
    out: list[str] = []
    cross = _family(a) != _family(b)
    scene = _family(a) != 'obj' and _family(b) != 'obj'   # (OBJ files have no scene)
    stem_a, stem_b = _file_stem(a), _file_stem(b)

    def same_text(va: str, vb: str) -> bool:
        return va == vb or (len(stem_a) >= 4 and va.replace(stem_a, stem_b) == vb)
    if a.format != b.format:
        out.append(f'  format: {a.format} -> {b.format}')
    for key in list(a.info) + [k for k in b.info if k not in a.info]:
        va, vb = a.info.get(key, '-'), b.info.get(key, '-')
        if not same_text(va, vb) and (not cross or (key in a.info and key in b.info)):
            out.append(f'  ~ {key}: {va} -> {vb}')
    if cross and not scene:
        out.append('  (OBJ files have no scene nodes, bones, animations, cameras or lights: not compared)')

    diag = max(_diag(a), _diag(b))
    eps = max(diag * 1e-5, 1e-6)
    pairs = _Pairing(a, b, eps)

    # renamed parts, grouped by how their names changed
    renames = pairs.renames(cross)
    if not scene:
        renames = [r for r in renames if r[0] in ('mesh', 'material', 'texture')]
    for how, items in rename_groups(renames, stem_a, stem_b)[:limit]:
        if len(items) == 1:
            kind, old, new = items[0]
            out.append(f'  ~ renamed {kind}: {old} -> {new}')
        else:
            kinds: dict[str, int] = {}
            for kind, _o, _n in items:
                kinds[kind] = kinds.get(kind, 0) + 1
            example = '' if how.startswith(f"'{stem_a}'") else f' (e.g. {items[0][1]} -> {items[0][2]})'
            out.append(f'  ~ renamed ({how}): ' + ', '.join(_count(n, k) for k, n in kinds.items()) + example)

    # geometry, all meshes together
    pa, pb = a.positions(), b.positions()
    tri_a = sum(m.triangles for m in a.meshes.values())
    tri_b = sum(m.triangles for m in b.meshes.values())
    ua, ub = len(_unique_positions(pa, eps)), len(_unique_positions(pb, eps))
    same_layout = (len(pairs.meshes) == len(a.meshes) == len(b.meshes)
                   and all(len(a.meshes[n].positions) == len(b.meshes[pairs.meshes[n]].positions) for n in a.meshes))
    if (ua, tri_a, len(a.meshes)) != (ub, tri_b, len(b.meshes)):
        out.append(f'  geometry: {ua} -> {ub} vertex positions, {tri_a} -> {tri_b} triangles, '
                   f'{len(a.meshes)} -> {len(b.meshes)} meshes')
    elif same_layout and pa and not cross:
        pb_paired = [p for n in a.meshes for p in b.meshes[pairs.meshes[n]].positions]
        n, far, avg = _moved(pa, pb_paired, eps)
        if not n:
            out.append(f'  geometry: identical shape ({ua} vertex positions, {tri_a} triangles)')
        elif n > len(pa) // 2 and _same_shape_reordered(pa, pb_paired, eps):
            out.append(f'  geometry: same shape ({ua} vertex positions, {tri_a} triangles), vertices in a different order')
        else:
            out.append(f'  geometry: same vertex count, {n} vertices moved (by up to {num(far)}, {num(avg)} on average)')
    elif pa:
        out.append(f'  geometry: same counts ({ua} vertex positions, {tri_a} triangles), stored differently')
    ba, bb = a.bounds(), b.bounds()
    if not cross and ba and bb and any(abs(x - y) > eps * 10 for p, q in zip(ba, bb) for x, y in zip(p, q)):
        def size(bd: Bounds) -> str:
            return ' x '.join(num(bd[1][i] - bd[0][i]) for i in range(3))

        out.append(f'  size: {size(ba)} -> {size(bb)}')

    # meshes, one by one
    _added_removed('meshes', a.meshes, b.meshes, pairs.meshes, out, limit)
    changed: list[str] = []
    for name, name_b in _in_order(pairs.meshes, a.meshes):
        ma, mb = a.meshes[name], b.meshes[name_b]
        parts: list[str] = []
        if cross:
            na, nb = len(_unique_positions(ma.positions, eps)), len(_unique_positions(mb.positions, eps))
            if (na, ma.triangles) != (nb, mb.triangles):
                parts.append(f'{na} -> {nb} vertex positions, {ma.triangles} -> {mb.triangles} triangles')
        elif (ma.vertices, ma.triangles) != (mb.vertices, mb.triangles):
            parts.append(f'{ma.vertices} -> {mb.vertices} vertices, {ma.triangles} -> {mb.triangles} triangles')
        elif ma.positions and len(ma.positions) == len(mb.positions):
            n, far, _avg = _moved(ma.positions, mb.positions, eps)
            if n and not (n > len(ma.positions) // 2 and _same_shape_reordered(ma.positions, mb.positions, eps)):
                parts.append(f'{n} vertices moved (up to {num(far)})')
        if ma.polygons != mb.polygons and ma.triangles == mb.triangles and not cross:
            parts.append(f'{ma.polygons} -> {mb.polygons} faces')
        attrs_a, attrs_b = ma.attributes, mb.attributes
        if cross:
            attrs_a = {x for x in attrs_a if x in COMMON_ATTRIBUTES}
            attrs_b = {x for x in attrs_b if x in COMMON_ATTRIBUTES}
        for attr in sorted(attrs_b - attrs_a):
            parts.append(f'+{attr}')
        for attr in sorted(attrs_a - attrs_b):
            parts.append(f'-{attr}')
        mats_a = [pairs.materials.get(m, m) for m in ma.materials]
        if mats_a != mb.materials:
            parts.append(f'materials {", ".join(ma.materials) or "-"} -> {", ".join(mb.materials) or "-"}')
        if ma.skinned != mb.skinned and scene:
            parts.append('now skinned' if mb.skinned else 'no longer skinned')
        if ma.morphs != mb.morphs and scene:
            parts.append(f'{ma.morphs} -> {mb.morphs} morph targets')
        if parts:
            changed.append(f'  ~ mesh "{name_b}": ' + '; '.join(parts))
    out += changed[:limit]
    if len(changed) > limit:
        out.append(f'  ~ (+{len(changed) - limit} more meshes changed)')

    if cross and not scene:
        return out + _compare_materials(a, b, pairs, cross, limit)

    # scene nodes
    _added_removed('nodes', a.nodes, b.nodes, pairs.nodes, out, limit)
    reparented: list[tuple[str, str | None, str | None]] = []
    transformed: list[str] = []
    for name, name_b in _in_order(pairs.nodes, a.nodes):
        (pa_, ta), (pb_, tb) = a.nodes[name], b.nodes[name_b]
        if (pairs.node(pa_) if pa_ else None) != pb_:
            reparented.append((name_b, pa_, pb_))
        elif ta != tb and not cross:   # (axes / units / exporters' conventions differ between formats)
            transformed.append(name_b)
    if transformed:
        out.append('  ~ node transforms changed: ' + _list(transformed, limit))
    for node, p_a, p_b in reparented[:limit]:
        out.append(f'  ~ node "{node}" parent: {p_a or "-"} -> {p_b or "-"}')

    # skeleton
    bones_a = [pairs.node(bone) for bone in a.bones]
    if bones_a != b.bones:
        if sorted(bones_a) == sorted(b.bones):
            out.append(f'  bones: same {len(a.bones)} bones, in a different order')
        else:
            out.append(f'  bones: {len(a.bones)} -> {len(b.bones)}')
            _set_diff('bones', bones_a, b.bones, out, 15)

    # animations
    _added_removed('animations', a.animations, b.animations, pairs.animations, out, limit=40)
    lengths: list[str] = []
    channels: list[str] = []
    keys: list[str] = []
    for anim, n_b in _in_order(pairs.animations, a.animations):
        (la, ca, ka), (lb, cb, kb) = a.animations[anim], b.animations[n_b]
        if la is not None and lb is not None and abs(la - lb) > 1e-3:
            lengths.append(f'{n_b} {num(la, 2)}s->{num(lb, 2)}s')
        if ca != cb:
            channels.append(f'{n_b} {ca}->{cb}')
        elif ka and kb and (la is None or lb is None or abs(la - lb) <= 1e-3) and _keys_differ(ka, kb, pairs.channel):
            keys.append(n_b)
    if lengths:
        out.append('  ~ animation lengths: ' + _list(lengths, limit))
    if channels:
        out.append('  ~ animated channels: ' + _list(channels, limit))
    if keys:
        out.append(f'  ~ animation keys changed (same length and channels), {len(keys)}: ' + _list(keys, limit))

    out += _compare_materials(a, b, pairs, cross, limit)

    # other parts
    for key in sorted(set(a.counts) | set(b.counts)):
        if a.counts.get(key, 0) != b.counts.get(key, 0):
            out.append(f'  {key}: {a.counts.get(key, 0)} -> {b.counts.get(key, 0)}')
    return out


def _in_order(mapping: Mapping[str, str], names: Iterable[str]) -> list[tuple[str, str]]:
    """the pairs of a mapping, in the order of a's names (the file's order)"""
    return [(n, mapping[n]) for n in names if n in mapping]


def _added_removed(
    label: str,
    names_a: Iterable[str],
    names_b: Iterable[str],
    mapping: Mapping[str, str],
    out: list[str],
    limit: int = 40,
) -> None:
    """'+'/'-' lines for the parts that aren't paired"""
    paired_b = set(mapping.values())
    add = sorted(n for n in names_b if n not in paired_b)
    rem = sorted(n for n in names_a if n not in mapping)
    if add:
        out.append(f'  + {label}: ' + _list(add, limit))
    if rem:
        out.append(f'  - {label}: ' + _list(rem, limit))


def _compare_materials(a: Model, b: Model, pairs: _Pairing, cross: bool, limit: int) -> list[str]:
    out: list[str] = []
    _added_removed('materials', a.materials, b.materials, pairs.materials, out)
    for name, name_b in _in_order(pairs.materials, a.materials):
        ma, mb = a.materials[name], b.materials[name_b]
        keys = list(ma) + [k for k in mb if k not in ma]
        if cross:   # only what both formats have
            keys = [k for k in keys if k in ma and k in mb]
        parts = [f'{k}: {ma.get(k, "-")} -> {mb.get(k, "-")}' for k in keys
                 if not pairs.same_value(k, ma.get(k), mb.get(k), cross)]
        if parts:
            out.append(f'  ~ material "{name_b}": ' + '; '.join(parts))
    _added_removed('textures', a.textures, b.textures, pairs.textures, out)
    for t, t_b in _in_order(pairs.textures, sorted(a.textures)):
        da, db = a.texture_data.get(t), b.texture_data.get(t_b)
        if da and db and da[0] != db[0]:
            def dims(d: TextureData) -> str:
                return 'x'.join(map(str, d[2])) if d[2] else '?'

            what = f'{dims(da)} -> {dims(db)}' if da[2] != db[2] else f'same size ({dims(da)})'
            out.append(f'  ~ texture "{t_b}": different image, {what}, {size_text(da[1])} -> {size_text(db[1])}')
    return out


# ----------------------------------------------------------------------------- loading & command line

def load(path: str) -> Model:
    """Read a model file with the reader of its format."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in FORMATS:
        raise ValueError(f'unsupported file type: {ext or "(no extension)"}')
    module_name, func = FORMATS[ext]
    module = __import__(f'{__name__}.{module_name}', fromlist=[func])
    model: Model = getattr(module, func)(path)
    return model


def pair_dirs(old: str, new: str, exts: Iterable[str]) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """Pair the model files of two folders: by relative path; else with the file of the same name with
    another (supported) extension; else by name similarity (e.g. '0281_PylonA.glb' with '0283_PylonB.glb').
    A .mtl next to the .obj of the same name is left out: it's compared with the .obj.
    -> (pairs, only in old, only in new)"""
    from difflib import SequenceMatcher

    def collect(root: str) -> dict[str, str]:
        found: dict[str, str] = {}
        for dp, _dn, fns in os.walk(root):
            stems = {os.path.splitext(f)[0].lower() for f in fns if f.lower().endswith('.obj')}
            for fn in sorted(fns):
                stem, ext = os.path.splitext(fn)
                if ext.lower() not in exts or (ext.lower() == '.mtl' and stem.lower() in stems):
                    continue
                rel = os.path.relpath(os.path.join(dp, fn), root)
                found[rel.lower()] = rel
        return found
    fa, fb = collect(old), collect(new)
    pairs = [(k, k) for k in sorted(fa) if k in fb]
    left_a = [k for k in sorted(fa) if k not in fb]
    left_b = [k for k in sorted(fb) if k not in fa]
    # same name, another extension
    for k in list(left_b):
        same = [x for x in left_a if os.path.splitext(x)[0] == os.path.splitext(k)[0]]
        if same:
            pairs.append((same[0], k))
            left_a.remove(same[0])
            left_b.remove(k)
    # similar names: the most similar pairs first, the same extension preferred
    candidates: list[tuple[float, str, str]] = []
    sm = SequenceMatcher(autojunk=False)
    for k in left_b:
        sm.set_seq2(k)
        for x in left_a:
            sm.set_seq1(x)
            if sm.real_quick_ratio() < 0.6 or sm.quick_ratio() < 0.6:
                continue
            r = sm.ratio()
            if r >= 0.6:
                same_ext = os.path.splitext(x)[1] == os.path.splitext(k)[1]
                candidates.append((r + (0.5 if same_ext else 0), x, k))
    for _r, x, k in sorted(candidates, reverse=True):
        if x in left_a and k in left_b:
            pairs.append((x, k))
            left_a.remove(x)
            left_b.remove(k)
    return ([(os.path.join(old, fa[x]), os.path.join(new, fb[y])) for x, y in pairs],
            [fa[x] for x in left_a], [fb[y] for y in left_b])


# ANSI colors of the report's lines: added, removed, changed
COLORS: dict[str, str] = {'+': '\033[32m', '-': '\033[31m', '~': '\033[33m'}
RESET = '\033[0m'


def colorize(entry: str) -> str:
    """Color a report entry ('  + meshes: ...', possibly followed by indented lines) by its first sign;
    each line separately, so that pagers (less -R) and copy-paste keep working."""
    if entry.startswith(('--- ', '+++ ')):    # header: the base file, then the file compared with it
        return COLORS[entry[0]] + entry + RESET
    sign = entry[2:3]
    if entry.startswith('  ') and sign in COLORS and entry[3:4] == ' ':
        return '\n'.join(COLORS[sign] + line + RESET if line else line for line in entry.split('\n'))
    return entry


def use_colors(when: str, stream: IO[str]) -> bool:
    """--color: 'always', 'never', or 'auto' (when writing to a terminal, unless NO_COLOR is set)"""
    if when == 'never' or (when == 'auto' and (os.environ.get('NO_COLOR') or not stream.isatty())):
        return False
    if os.name == 'nt':
        os.system('')   # turns on ANSI colors in the Windows console
    return True


def main(exts: Sequence[str] = tuple(FORMATS), tool: str = 'modeldiff', what: str = 'model files') -> None:
    doc = f"""\
{tool}: what differs between {what}.

    python {tool}.py base{exts[0]} variant{exts[0]} [variant2 ...]   compare each variant with base
    python {tool}.py --dirs OLD_FOLDER NEW_FOLDER [--out report.txt] compare the files of 2 folders

Supported: {' '.join(exts)}. Compared: file format / generator / unit / up axis; geometry (vertex
positions, triangles, meshes; how many vertices moved and by how much; size); each mesh (counts,
normals / UVs / vertex colors, materials, skinning, morph targets); scene nodes (added / removed,
transforms, parents); bones; animations (added / removed / changed length); materials (shading,
colors, transparency, textures of each slot and their filtering / wrapping); textures (and their
images); cameras and lights. Renamed parts are recognized (by how their names changed, or by their
content) and compared as such. --dirs pairs files by relative path, else by name with another
extension (e.g. a .dae and the .glb it was converted to), else by similar names.

Each report starts with the base file (---) and the file compared with it (+++); then '+' is what
was added in the latter, '-' what it lacks, '~' what changed (shown as base -> other).
"""
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='*',
        help='base file, then the files to compare with it')
    ap.add_argument('--dirs', nargs=2, metavar=('OLD', 'NEW'),
        help='compare the files of 2 folders')
    ap.add_argument('--out', metavar='FILE',
        help='write the report to FILE (default: print it)')
    ap.add_argument('--limit', type=int, default=12, metavar='N',
        help='list at most N changed meshes / nodes per comparison (default: 12)')
    ap.add_argument('--color', choices=('auto', 'always', 'never'), default='auto',
        help="color the lines: '+' added in green, '-' removed in red, '~' changed in yellow "
            "(default: auto, when printing to a terminal and NO_COLOR isn't set)")
    args = ap.parse_args()
    lines: list[str] = []
    pairs: list[tuple[str, str]]
    only_old: list[str]
    only_new: list[str]
    if args.dirs:
        pairs, only_old, only_new = pair_dirs(args.dirs[0], args.dirs[1], exts)
    elif len(args.files) >= 2:
        pairs = [(args.files[0], v) for v in args.files[1:]]
        only_old = only_new = []
    else:
        ap.error('give a base file and the files to compare with it, or --dirs OLD NEW')
    for p in args.files:
        if os.path.splitext(p)[1].lower() not in exts:
            ap.error(f'{p}: {tool} reads {" ".join(exts)} files' + ('' if tool == 'modeldiff' else ' (modeldiff reads them all)'))
    cache: dict[str, Model | Exception] = {}

    def get(p: str) -> Model | Exception:
        if p not in cache:
            try:
                cache[p] = load(p)
            except Exception as e:  # report and go on with the other files
                cache[p] = e
        return cache[p]

    for base, var in pairs:
        lines += [f'--- {base}', f'+++ {var}']
        a, b = get(base), get(var)
        for m, shown in ((a, base), (b, var)):
            if isinstance(m, Exception):
                lines.append(f'  ! cannot read {shown}: {type(m).__name__}: {m}')
            else:
                lines += [f'  ! {shown}: {w}' for w in m.warnings]
        if not isinstance(a, Exception) and not isinstance(b, Exception):
            try:
                lines += compare(a, b, args.limit) or ['  no difference found']
            except Exception as e:  # report and go on with the other files
                lines.append(f'  ! cannot compare them: {type(e).__name__}: {e}')
        lines.append('')
    if only_old:
        lines.append(f'only in {args.dirs[0]}: ' + ', '.join(only_old))
    if only_new:
        lines.append(f'only in {args.dirs[1]}: ' + ', '.join(only_new))
    if not pairs:
        lines.append('no files to compare')
    out = open(args.out, 'w', encoding='utf-8') if args.out else sys.stdout
    if use_colors(args.color, out):
        lines = [colorize(line) for line in lines]
    text = '\n'.join(lines).rstrip('\n')
    if args.out:
        with out:
            out.write(text + '\n')
        print(f'{len(pairs)} pairs compared: {args.out}')
    else:
        print(text)
