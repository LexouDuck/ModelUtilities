"""Wavefront .obj (and its .mtl material libraries)."""
from __future__ import annotations

import os
from typing import Iterator, Sequence

from . import Material, Mesh, Model, Point, basename, find_file, nums

# MTL texture maps -> property names
MAPS: dict[str, str] = {
    'map_kd': 'color map',
    'map_ka': 'ambient map',
    'map_ks': 'specular map',
    'map_ns': 'shininess map',
    'map_d': 'opacity map',
    'map_tr': 'transparency map',
    'map_bump': 'bump map',
    'bump': 'bump map',
    'norm': 'normal map',
    'map_kn': 'normal map',
    'map_ke': 'emissive map',
    'disp': 'displacement map',
    'decal': 'decal map',
    'refl': 'reflection map',
    'map_pr': 'roughness map',
    'map_pm': 'metallic map',
    'map_ps': 'sheen map',
    'map_aat': 'anti-aliasing map',
}
VALUES: dict[str, str] = {
    'kd': 'color',
    'ka': 'ambient',
    'ks': 'specular',
    'ke': 'emissive',
    'ns': 'shininess',
    'd': 'opacity',
    'tr': 'transparency',
    'illum': 'illumination model',
    'ni': 'refraction index',
    'tf': 'transmission filter',
    'pr': 'roughness',
    'pm': 'metallic',
    'ps': 'sheen',
    'pc': 'clearcoat',
}
# number of arguments of the texture map options
MAP_OPTIONS: dict[str, int] = {
    '-blendu': 1,
    '-blendv': 1,
    '-bm': 1,
    '-boost': 1,
    '-cc': 1,
    '-clamp': 1,
    '-imfchan': 1,
    '-mm': 2,
    '-o': 3,
    '-s': 3,
    '-t': 3,
    '-texres': 1,
    '-type': 1,
}


def _float(text: str) -> float:
    """Lenient float(): '1.5', '3.1+e2' (written by some exporters), garbage -> 0.0"""
    try:
        return float(text)
    except ValueError:
        try:
            return float(text.replace('+e', 'e+').replace('+E', 'E+'))
        except ValueError:
            return 0.0


def _number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def _map(tokens: Sequence[str]) -> tuple[str, str]:
    """'-s 2 2 1 -clamp on tex.png' -> ('tex.png', '-s 2 2 1 -clamp on')"""
    options: list[str] = []
    i = 0
    while i < len(tokens) and tokens[i].lower() in MAP_OPTIONS:
        n = MAP_OPTIONS[tokens[i].lower()]
        args: list[str] = []
        for tok in tokens[i + 1:i + 1 + n]:
            if n == 3 and not _number(tok):   # -o / -s / -t take 1 to 3 numbers
                break
            args.append(tok)
        options.append(' '.join([tokens[i]] + args))
        i += 1 + len(args)
    return ' '.join(tokens[i:]), ' '.join(options)


def _lines(path: str) -> Iterator[str]:
    """Logical lines (with '\\' continuations joined), without comments."""
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        pending = ''
        for raw in f:
            line = raw.rstrip('\r\n')
            if line.endswith('\\'):
                pending += line[:-1] + ' '
                continue
            line, pending = pending + line, ''
            yield line


def parse_mtl(path: str, model: Model) -> None:
    """Add the materials (and their textures) of a .mtl file to model."""
    mat: Material | None = None
    folder = os.path.dirname(os.path.abspath(path))
    for line in _lines(path):
        line = line.split('#', 1)[0].strip() if not line.lstrip().startswith('#') else ''
        if not line:
            continue
        key, _, rest = line.partition(' ')
        key, rest = key.lower(), rest.strip()
        if key == 'newmtl':
            mat = model.materials.setdefault(rest, {})
        elif mat is None:
            continue
        elif key in MAPS:
            name, options = _map(rest.split())
            if name:
                tex = basename(name)
                mat[MAPS[key]] = tex + (f' ({options})' if options else '')
                model.add_texture(tex, path=find_file(folder, name))
        elif key in VALUES:
            values = rest.split()
            try:
                mat[VALUES[key]] = nums(values) if key != 'illum' else str(int(float(values[0])))
            except (ValueError, IndexError):
                mat[VALUES[key]] = rest


def read_mtl(path: str) -> Model:
    model = Model(path, 'Wavefront MTL')
    parse_mtl(path, model)
    return model


def read_obj(path: str) -> Model:
    model = Model(path, 'Wavefront OBJ')
    positions: list[Point] = []
    has_colors = False
    uvs = normals = 0
    lines = list(_lines(path))
    group_key = 'o' if any(l.startswith('o ') for l in lines) else 'g'
    header: list[str] = []
    mesh: Mesh | None = None
    used: dict[int, int] = {}      # index in the file -> index in the mesh
    smooth = False
    curves = lines_count = points = 0
    mtllibs: list[str] = []

    def start(name: str) -> Mesh:
        nonlocal mesh, used
        mesh = Mesh(name or '(unnamed)')
        used = {}
        return model.add_mesh(mesh)

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith('#'):
            if not positions and mesh is None and len(header) < 3 and stripped.lstrip('#').strip():
                header.append(stripped.lstrip('#').strip())
            continue
        key, _, rest = stripped.partition(' ')
        rest = rest.split('#', 1)[0].strip()
        if key == 'v':
            vals = rest.split()
            positions.append(tuple(_float(x) for x in vals[:3]))
            if len(vals) >= 6:
                has_colors = True
        elif key == 'vt':
            uvs += 1
        elif key == 'vn':
            normals += 1
        elif key == group_key:
            start(rest)
            smooth = False
        elif key in ('f', 'fo'):
            if mesh is None:
                mesh = start('(default)')
            corners = rest.split()
            if len(corners) < 3:
                continue
            mesh.polygons += 1
            mesh.triangles += len(corners) - 2
            for corner in corners:
                parts = corner.split('/')
                vi = int(parts[0])
                vi = vi - 1 if vi > 0 else len(positions) + vi
                if vi not in used:
                    used[vi] = len(used)
                    mesh.positions.append(positions[vi] if 0 <= vi < len(positions) else (0.0, 0.0, 0.0))
                    mesh.vertices += 1
                    if has_colors:
                        mesh.attributes.add('colors')
                if len(parts) > 1 and parts[1]:
                    mesh.attributes.add('uv')
                if len(parts) > 2 and parts[2]:
                    mesh.attributes.add('normals')
            if smooth:
                mesh.attributes.add('smoothing groups')
        elif key == 'usemtl':
            if mesh is None:
                mesh = start('(default)')
            if rest not in mesh.materials:
                mesh.materials.append(rest)
        elif key == 's':
            smooth = rest.lower() not in ('off', '0', '')
        elif key == 'mtllib':
            mtllibs.append(rest)
        elif key == 'l':
            lines_count += 1
        elif key == 'p':
            points += 1
        elif key in ('curv', 'curv2', 'surf'):
            curves += 1
    if header:
        model.info['header'] = header[0]
    if lines_count:
        model.counts['lines'] = lines_count
    if points:
        model.counts['points'] = points
    if curves:
        model.counts['curves / surfaces'] = curves
    model.info['material libraries'] = ', '.join(mtllibs) if mtllibs else '-'
    folder = os.path.dirname(os.path.abspath(path))
    for lib in mtllibs:
        # one file name (possibly with spaces), or several separated by spaces
        names = [lib] if os.path.isfile(os.path.join(folder, lib.replace('\\', '/'))) else lib.split()
        for name in names:
            mtl = os.path.join(folder, name.replace('\\', '/'))
            if os.path.isfile(mtl):
                parse_mtl(mtl, model)
            else:
                model.warnings.append(f'material library not found: {name}')
    return model
