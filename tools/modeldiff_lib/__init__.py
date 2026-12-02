"""Shared core of objdiff / daediff / fbxdiff / gltfdiff / modeldiff.

Each format's reader (obj.py, dae.py, fbx.py, gltf.py) fills a Model: a summary of the file that is
the same for every format, so that any two files can be compared, even of different formats (e.g. a
.dae rip and the .glb it was converted to). compare() lists how one Model differs from another.
Only the Python standard library is used.
"""
import argparse
import math
import os

# formats that store the same kind of data (compared in full with each other)
FAMILIES = {'.obj': 'obj', '.mtl': 'obj', '.dae': 'dae', '.fbx': 'fbx', '.gltf': 'gltf', '.glb': 'gltf'}
# mesh attributes that mean the same thing in every format
COMMON_ATTRIBUTES = ('normals', 'uv', 'uv2', 'uv3', 'uv4', 'colors', 'tangents')

FORMATS = {
    '.obj': ('obj', 'read_obj'), '.mtl': ('obj', 'read_mtl'),
    '.dae': ('dae', 'read_dae'),
    '.fbx': ('fbx', 'read_fbx'),
    '.gltf': ('gltf', 'read_gltf'), '.glb': ('gltf', 'read_gltf'),
}


class Mesh:
    """A mesh object: named after the object / node that places it in the scene."""

    def __init__(self, name):
        self.name = name
        self.vertices = 0         # vertices as the format stores them
        self.triangles = 0        # after splitting polygons into triangles
        self.polygons = 0         # faces as stored (triangles, quads, n-gons)
        self.positions = []       # vertex positions (x, y, z), in the mesh's own space
        self.attributes = set()   # 'normals', 'uv', 'uv2'..., 'colors', 'tangents'...
        self.materials = []       # material names, in slot order
        self.skinned = False
        self.morphs = 0           # morph targets / shape keys / blend shapes


class Model:
    def __init__(self, path, fmt):
        self.path = path
        self.format = fmt         # e.g. 'glTF 2.0 (.glb)'
        self.info = {}            # label -> value: generator, version, unit, up axis...
        self.meshes = {}          # object name -> Mesh
        self.nodes = {}           # node / object name -> (parent name, transform as text)
        self.bones = []           # names, in file order
        self.materials = {}       # name -> {property: value}
        self.textures = set()     # image file names (or descriptions of embedded images)
        self.animations = {}      # name -> (length in seconds or None, number of animated channels,
                                  #         keyframes: {channel: (times, values)} or None)
        self.counts = {}          # 'cameras': n, 'lights': n...
        self.warnings = []        # things the reader couldn't read

    def add_mesh(self, mesh):
        name, n = mesh.name, 2
        while name in self.meshes:
            name, n = f'{mesh.name} #{n}', n + 1
        mesh.name = name
        self.meshes[name] = mesh
        return mesh

    def add_node(self, name, parent, transform):
        key, n = name, 2
        while key in self.nodes:
            key, n = f'{name} #{n}', n + 1
        self.nodes[key] = (parent, transform)

    def positions(self):
        return [p for m in self.meshes.values() for p in m.positions]

    def bounds(self):
        pos = self.positions()
        if not pos:
            return None
        xs, ys, zs = zip(*pos)
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


# ----------------------------------------------------------------------------- formatting helpers

def num(x, digits=3):
    """1.0 -> '1', 0.5000001 -> '0.5'"""
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return str(x)
        text = f'{x:.{digits}f}'.rstrip('0').rstrip('.')
        return '0' if text in ('-0', '') else text
    return str(x)


def nums(values, digits=3):
    return ' '.join(num(float(v), digits) for v in values)


def transform_text(*parts):
    """A node transform as text, for change detection: rounded numbers."""
    return '; '.join(nums(p, 4) if isinstance(p, (list, tuple)) else str(p) for p in parts if p is not None)


def size_text(n):
    return f'{n} B' if n < 1024 else f'{n / 1024:.0f} KB' if n < 1024 * 1024 else f'{n / 1048576:.1f} MB'


def keyframes(channels):
    """An animation's keyframes, for comparison: channels = [(label, times, values), ...], the times
    and values being lists of numbers or of tuples. -> {label: (times, values)} as flat float lists"""
    out = {}
    for label, times, values in channels:
        flat = lambda seq: [float(x) for item in seq for x in (item if isinstance(item, (tuple, list)) else (item,))]
        key, n = str(label), 2
        while key in out:
            key, n = f'{label} #{n}', n + 1
        out[key] = (flat(times), flat(values))
    return out or None


def _keys_differ(ka, kb):
    """Do 2 animations' keyframes differ (beyond float precision: binary vs text files...)?"""
    if set(ka) != set(kb):
        return True
    close = lambda x, y: abs(x - y) <= 1e-4 * max(1.0, abs(x), abs(y))
    for label, (ta, va) in ka.items():
        tb, vb = kb[label]
        if len(ta) != len(tb) or len(va) != len(vb):
            return True
        if not all(close(x, y) for x, y in zip(ta, tb)) or not all(close(x, y) for x, y in zip(va, vb)):
            return True
    return False


def basename(path):
    return os.path.basename(str(path).replace('\\', '/'))


def _diag(model):
    b = model.bounds()
    return math.dist(b[0], b[1]) if b else 0.0


def _unique_positions(positions, quantum):
    q = quantum or 1e-9
    return {(round(x / q), round(y / q), round(z / q)) for x, y, z in positions}


def _list(items, limit):
    items = list(items)
    return ', '.join(items[:limit]) + (f' (+{len(items) - limit} more)' if len(items) > limit else '')


def _set_diff(label, a, b, out, limit=40):
    add, rem = sorted(set(b) - set(a)), sorted(set(a) - set(b))
    if add:
        out.append(f'  + {label}: ' + _list(add, limit))
    if rem:
        out.append(f'  - {label}: ' + _list(rem, limit))


def _moved(pa, pb, eps):
    """(number of vertices that moved, max distance, average distance of the moved ones)"""
    moved = [math.dist(p, q) for p, q in zip(pa, pb)]
    far = [d for d in moved if d > eps]
    return len(far), (max(far) if far else 0.0), (sum(far) / len(far) if far else 0.0)


def _same_shape_reordered(pa, pb, quantum):
    """Same positions (as a multiset), in a different order?"""
    q = quantum or 1e-9
    key = lambda pts: sorted((round(x / q), round(y / q), round(z / q)) for x, y, z in pts)
    return key(pa) == key(pb)


# ----------------------------------------------------------------------------- comparison

def _family(model):
    return FAMILIES.get(os.path.splitext(model.path)[1].lower())


def _stem(texture):
    """'Skin.PNG', 'skin (embedded image/png, 2 KB) [nearest]' -> 'skin': to match textures across formats"""
    name = texture.split(' [', 1)[0].split(' (', 1)[0]
    return os.path.splitext(basename(name))[0].lower()


def compare(a, b, limit=12):
    """-> list of lines describing how b differs from a (empty: nothing found).
    Files of different formats are compared on what both formats can express: the same property
    names, counts rather than vertex positions and transforms (formats differ in axes, units and
    in what they apply to vertices), and textures by name without extension."""
    out = []
    cross = _family(a) != _family(b)
    has_scene = lambda m: _family(m) != 'obj'
    if a.format != b.format:
        out.append(f'  format: {a.format} -> {b.format}')
    for key in list(a.info) + [k for k in b.info if k not in a.info]:
        va, vb = a.info.get(key, '-'), b.info.get(key, '-')
        if va != vb and (not cross or (key in a.info and key in b.info)):
            out.append(f'  ~ {key}: {va} -> {vb}')
    if cross and not (has_scene(a) and has_scene(b)):
        out.append('  (OBJ files have no scene nodes, bones, animations, cameras or lights: not compared)')

    # geometry, all meshes together
    diag = max(_diag(a), _diag(b))
    eps = max(diag * 1e-5, 1e-6)
    pa, pb = a.positions(), b.positions()
    tri_a = sum(m.triangles for m in a.meshes.values())
    tri_b = sum(m.triangles for m in b.meshes.values())
    ua, ub = len(_unique_positions(pa, eps)), len(_unique_positions(pb, eps))
    same_layout = (list(a.meshes) == list(b.meshes)
                   and all(len(a.meshes[n].positions) == len(b.meshes[n].positions) for n in a.meshes))
    if (ua, tri_a, len(a.meshes)) != (ub, tri_b, len(b.meshes)):
        out.append(f'  geometry: {ua} -> {ub} vertex positions, {tri_a} -> {tri_b} triangles, '
                   f'{len(a.meshes)} -> {len(b.meshes)} meshes')
    elif same_layout and pa and not cross:
        n, far, avg = _moved(pa, pb, eps)
        if not n:
            out.append(f'  geometry: identical shape ({ua} vertex positions, {tri_a} triangles)')
        elif n > len(pa) // 2 and _same_shape_reordered(pa, pb, eps):
            out.append(f'  geometry: same shape ({ua} vertex positions, {tri_a} triangles), vertices in a different order')
        else:
            out.append(f'  geometry: same vertex count, {n} vertices moved (by up to {num(far)}, {num(avg)} on average)')
    elif pa:
        out.append(f'  geometry: same counts ({ua} vertex positions, {tri_a} triangles), stored differently')
    ba, bb = a.bounds(), b.bounds()
    if not cross and ba and bb and any(abs(x - y) > eps * 10 for p, q in zip(ba, bb) for x, y in zip(p, q)):
        size = lambda bd: ' x '.join(num(bd[1][i] - bd[0][i]) for i in range(3))
        out.append(f'  size: {size(ba)} -> {size(bb)}')

    # meshes, one by one
    _set_diff('meshes', a.meshes, b.meshes, out, limit)
    changed = []
    for name in a.meshes:
        if name not in b.meshes:
            continue
        ma, mb = a.meshes[name], b.meshes[name]
        parts = []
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
        if ma.materials != mb.materials:
            parts.append(f'materials {", ".join(ma.materials) or "-"} -> {", ".join(mb.materials) or "-"}')
        scene = has_scene(a) and has_scene(b)
        if ma.skinned != mb.skinned and scene:
            parts.append('now skinned' if mb.skinned else 'no longer skinned')
        if ma.morphs != mb.morphs and scene:
            parts.append(f'{ma.morphs} -> {mb.morphs} morph targets')
        if parts:
            changed.append(f'  ~ mesh "{name}": ' + '; '.join(parts))
    out += changed[:limit]
    if len(changed) > limit:
        out.append(f'  ~ (+{len(changed) - limit} more meshes changed)')

    if cross and not (has_scene(a) and has_scene(b)):
        return out + _compare_materials(a, b, cross, limit)

    # scene nodes
    _set_diff('nodes', a.nodes, b.nodes, out, limit)
    moved_nodes = [n for n in a.nodes if n in b.nodes and a.nodes[n] != b.nodes[n]]
    if cross:   # axes / units / exporters' conventions differ: only the hierarchy is compared
        moved_nodes = [n for n in moved_nodes if a.nodes[n][0] != b.nodes[n][0]]
    if moved_nodes:
        reparented = [n for n in moved_nodes if a.nodes[n][0] != b.nodes[n][0]]
        transformed = [n for n in moved_nodes if a.nodes[n][1] != b.nodes[n][1] and not cross]
        if transformed:
            out.append('  ~ node transforms changed: ' + _list(transformed, limit))
        for n in reparented[:limit]:
            out.append(f'  ~ node "{n}" parent: {a.nodes[n][0] or "-"} -> {b.nodes[n][0] or "-"}')

    # skeleton
    if a.bones != b.bones:
        if sorted(a.bones) == sorted(b.bones):
            out.append(f'  bones: same {len(a.bones)} bones, in a different order')
        else:
            out.append(f'  bones: {len(a.bones)} -> {len(b.bones)}')
            _set_diff('bones', a.bones, b.bones, out, 15)

    # animations
    _set_diff('animations', a.animations, b.animations, out)
    lengths, channels, keys = [], [], []
    for n in a.animations:
        if n in b.animations:
            (la, ca, ka), (lb, cb, kb) = a.animations[n], b.animations[n]
            if la is not None and lb is not None and abs(la - lb) > 1e-3:
                lengths.append(f'{n} {num(la, 2)}s->{num(lb, 2)}s')
            if ca != cb:
                channels.append(f'{n} {ca}->{cb}')
            elif ka and kb and (la is None or lb is None or abs(la - lb) <= 1e-3) and _keys_differ(ka, kb):
                keys.append(n)
    if lengths:
        out.append('  ~ animation lengths: ' + _list(lengths, limit))
    if channels:
        out.append('  ~ animated channels: ' + _list(channels, limit))
    if keys:
        out.append('  ~ animation keys changed (same length and channels): ' + _list(keys, limit))

    out += _compare_materials(a, b, cross, limit)

    # other parts
    for key in sorted(set(a.counts) | set(b.counts)):
        if a.counts.get(key, 0) != b.counts.get(key, 0):
            out.append(f'  {key}: {a.counts.get(key, 0)} -> {b.counts.get(key, 0)}')
    return out


def _compare_materials(a, b, cross, limit):
    out = []
    _set_diff('materials', a.materials, b.materials, out)
    for name in a.materials:
        if name not in b.materials or a.materials[name] == b.materials[name]:
            continue
        ma, mb = a.materials[name], b.materials[name]
        keys = list(ma) + [k for k in mb if k not in ma]
        if cross:   # only what both formats have; textures by name
            keys = [k for k in keys if k in ma and k in mb]
            same = lambda k: (_stem(ma[k]) == _stem(mb[k])) if k.endswith(' map') else ma[k] == mb[k]
        else:
            same = lambda k: ma.get(k) == mb.get(k)
        parts = [f'{k}: {ma.get(k, "-")} -> {mb.get(k, "-")}' for k in keys if not same(k)]
        if parts:
            out.append(f'  ~ material "{name}": ' + '; '.join(parts))
    if cross:
        ta, tb = {_stem(t): t for t in a.textures}, {_stem(t): t for t in b.textures}
        add = [tb[s] for s in sorted(set(tb) - set(ta))]
        rem = [ta[s] for s in sorted(set(ta) - set(tb))]
        if add:
            out.append('  + textures: ' + _list(add, 40))
        if rem:
            out.append('  - textures: ' + _list(rem, 40))
    else:
        _set_diff('textures', a.textures, b.textures, out)
    return out


# ----------------------------------------------------------------------------- loading & command line

def load(path):
    ext = os.path.splitext(path)[1].lower()
    if ext not in FORMATS:
        raise ValueError(f'unsupported file type: {ext or "(no extension)"}')
    module_name, func = FORMATS[ext]
    module = __import__(f'{__name__}.{module_name}', fromlist=[func])
    return getattr(module, func)(path)


def pair_dirs(old, new, exts):
    """Pair the model files of two folders by relative path; files without a counterpart are paired
    with the file of the same name with another (supported) extension, if there is one.
    -> (pairs, only in old, only in new)"""
    def collect(root):
        found = {}
        for dp, _dn, fns in os.walk(root):
            for fn in sorted(fns):
                if os.path.splitext(fn)[1].lower() in exts:
                    rel = os.path.relpath(os.path.join(dp, fn), root)
                    found[rel.lower()] = rel
        return found
    fa, fb = collect(old), collect(new)
    pairs = [(fa[k], fb[k]) for k in sorted(fa) if k in fb]
    stems = {}
    for k in fa:
        if k not in fb:
            stems.setdefault(os.path.splitext(k)[0], []).append(k)
    only_new = []
    for k in sorted(fb):
        if k in fa:
            continue
        cands = stems.get(os.path.splitext(k)[0])
        if cands:
            pairs.append((fa[cands.pop(0)], fb[k]))
        else:
            only_new.append(fb[k])
    only_old = sorted(fa[k] for ks in stems.values() for k in ks)
    return [(os.path.join(old, x), os.path.join(new, y)) for x, y in pairs], only_old, only_new


def main(exts=tuple(FORMATS), tool='modeldiff', what='model files'):
    doc = f"""\
{tool}: what differs between {what}.

    python {tool}.py base{exts[0]} variant{exts[0]} [variant2 ...]   compare each variant with base
    python {tool}.py --dirs OLD_FOLDER NEW_FOLDER [--out report.txt] compare the files of 2 folders

Supported: {' '.join(exts)}. Compared: file format / generator / unit / up axis; geometry (vertex
positions, triangles, meshes; how many vertices moved and by how much; size); each mesh (counts,
normals / UVs / vertex colors, materials, skinning, morph targets); scene nodes (added / removed,
transforms, parents); bones; animations (added / removed / changed length); materials (shading,
colors, transparency, textures of each slot and their filtering / wrapping); textures; cameras and
lights. --dirs pairs files by relative path, or else by name with another extension (e.g. a .dae
and the .glb it was converted to).
"""
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='*', help='base file, then the files to compare with it')
    ap.add_argument('--dirs', nargs=2, metavar=('OLD', 'NEW'), help='compare the files of 2 folders')
    ap.add_argument('--out', metavar='FILE', help='write the report to FILE (default: print it)')
    ap.add_argument('--limit', type=int, default=12, metavar='N',
                    help='list at most N changed meshes / nodes per comparison (default: 12)')
    args = ap.parse_args()
    lines = []
    if args.dirs:
        pairs, only_old, only_new = pair_dirs(args.dirs[0], args.dirs[1], exts)
        rel_old = lambda p: os.path.relpath(p, args.dirs[0])
        rel_new = lambda p: os.path.relpath(p, args.dirs[1])
    elif len(args.files) >= 2:
        pairs = [(args.files[0], v) for v in args.files[1:]]
        only_old = only_new = []
        rel_old = rel_new = lambda p: p
    else:
        ap.error('give a base file and the files to compare with it, or --dirs OLD NEW')
    for p in args.files:
        if os.path.splitext(p)[1].lower() not in exts:
            ap.error(f'{p}: {tool} reads {" ".join(exts)} files' + ('' if tool == 'modeldiff' else ' (modeldiff reads them all)'))
    cache = {}

    def get(p):
        if p not in cache:
            try:
                cache[p] = load(p)
            except Exception as e:  # report and go on with the other files
                cache[p] = e
        return cache[p]

    for base, var in pairs:
        lines.append(f'{rel_new(var)}  vs  {rel_old(base)}')
        a, b = get(base), get(var)
        for m, p, shown in ((a, base, rel_old(base)), (b, var, rel_new(var))):
            if isinstance(m, Exception):
                lines.append(f'  ! cannot read {shown}: {type(m).__name__}: {m}')
            else:
                lines += [f'  ! {shown}: {w}' for w in m.warnings]
        if not isinstance(a, Exception) and not isinstance(b, Exception):
            lines += compare(a, b, args.limit) or ['  no difference found']
        lines.append('')
    if only_old:
        lines.append(f'only in {args.dirs[0]}: ' + ', '.join(only_old))
    if only_new:
        lines.append(f'only in {args.dirs[1]}: ' + ', '.join(only_new))
    if not pairs:
        lines.append('no files to compare')
    text = '\n'.join(lines).rstrip('\n')
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
        print(f'{len(pairs)} pairs compared: {args.out}')
    else:
        print(text)
