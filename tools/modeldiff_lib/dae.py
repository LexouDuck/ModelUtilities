"""COLLADA .dae (1.4 and 1.5)."""
from __future__ import annotations

import xml.etree.ElementTree as ET

import os
from typing import List, Tuple, Union

from . import Channel, Material, Mesh, Model, basename, find_file, keyframes, nums, transform_text

Element = ET.Element
# a <controller>: ('skin', geometry or controller it applies to, joint names)
#              or ('morph', geometry or controller it applies to, number of morph targets)
Controller = Tuple[str, str, Union[List[str], int]]

CHANNELS = (
    'emission',
    'ambient',
    'diffuse',
    'specular',
    'shininess',
    'reflective',
    'reflectivity',
    'transparent',
    'transparency',
    'index_of_refraction'
)
# the common material property names (the same in every format's summary)
NAMES = {
    'emission': 'emissive',
    'diffuse': 'color',
    'index_of_refraction': 'refraction index',
}
COLORS = (
    'emission',
    'ambient',
    'diffuse',
    'specular',
    'reflective',
    'transparent'
)
PRIMITIVES = (
    'triangles',
    'polylist',
    'polygons',
    'tristrips',
    'trifans',
    'lines',
    'linestrips'
)


def _strip_ns(root: Element) -> Element:
    for el in root.iter():
        if isinstance(el.tag, str) and '}' in el.tag:
            el.tag = el.tag.split('}', 1)[1]
    return root


def _ref(url: str | None) -> str:
    return (url or '').lstrip('#')


def _floats(text: str | None) -> list[float]:
    out: list[float] = []
    for tok in (text or '').split():
        try:
            out.append(float(tok))
        except ValueError:
            out.append(0.0)
    return out


def _ints(text: str | None) -> list[int]:
    return [int(t) for t in (text or '').split()]


def _name(el: Element) -> str:
    return el.get('name') or el.get('id') or el.get('sid') or '(unnamed)'


class _Doc:
    def __init__(self, root: Element) -> None:
        self.root = root
        self.ids = {el.get('id'): el for el in root.iter() if el.get('id')}

    def get(self, url: str | None) -> Element | None:
        return self.ids.get(_ref(url))


def _image_ref(image: Element | None) -> str | None:
    """The file path an <image> points to, as written."""
    if image is None:
        return None
    init = image.find('init_from')
    if init is not None:
        ref = init.find('ref')   # COLLADA 1.5
        text = (ref.text if ref is not None else init.text) or ''
        if text.strip():
            return text.strip()
    return None


def _image_path(doc: _Doc, image: Element | None) -> str | None:
    ref = _image_ref(image)
    return basename(ref) if ref else None


def _texture(doc: _Doc, effect: Element, tex_el: Element) -> str:
    """<texture texture="sampler-sid"> -> 'image.png [nearest, mirror]'"""
    sid = tex_el.get('texture')
    params = {p.get('sid'): p for p in effect.iter('newparam')}
    filters: list[str] = []
    image: Element | None = None
    sampler = params.get(sid)
    if sampler is not None:
        s2d = sampler.find('sampler2D')
        if s2d is not None:
            src = s2d.find('source')
            surface = params.get(src.text.strip()) if src is not None and src.text else None
            if surface is not None:
                init = surface.find('surface/init_from')
                image = doc.get(init.text.strip()) if init is not None and init.text else None
            inst = s2d.find('instance_image')   # COLLADA 1.5
            if inst is not None:
                image = doc.get(inst.get('url'))
            for tag in ('minfilter', 'magfilter', 'wrap_s', 'wrap_t'):
                el = s2d.find(tag)
                if el is not None and el.text and el.text.strip() not in ('NONE', 'LINEAR_MIPMAP_LINEAR', 'WRAP', 'LINEAR'):
                    filters.append(f'{tag} {el.text.strip().lower()}')
    if image is None:
        image = doc.get(sid)      # some exporters point straight at the image
    path = _image_path(doc, image) or f'(sampler {sid})'
    return path + (f' [{", ".join(filters)}]' if filters else '')


def _effect(doc: _Doc, effect: Element, model: Model) -> Material:
    desc: Material = {}
    tech = effect.find('profile_COMMON/technique')
    if tech is None:
        profiles = [c.tag for c in effect if c.tag.startswith('profile_')]
        desc['shading'] = ', '.join(profiles) or '-'
        return desc
    shader = next((c for c in tech if c.tag in ('phong', 'lambert', 'blinn', 'constant')), None)
    if shader is None:
        return desc
    desc['shading'] = shader.tag
    for ch in CHANNELS:
        el = shader.find(ch)
        if el is None:
            continue
        color, flt, tex = el.find('color'), el.find('float'), el.find('texture')
        name = NAMES.get(ch, ch)
        if tex is not None:
            path = _texture(doc, effect, tex)
            desc[f'{name} map'] = path
            model.textures.add(path.split(' [')[0])
        if color is not None:
            values = _floats(color.text)
            desc[name] = nums(values[:3] if ch in COLORS else values)   # RGB (alpha: see transparency)
        if flt is not None:
            desc[name] = nums(_floats(flt.text))
        if ch == 'transparent' and el.get('opaque'):
            desc['transparency mode'] = el.get('opaque', '')
    for el in effect.iter('double_sided'):
        desc['double sided'] = (el.text or '').strip()
    return desc


def _geometry(doc: _Doc, geom: Element) -> tuple[Mesh, list[str | None]]:
    """-> Mesh (without a name yet) and its primitives' material symbols"""
    mesh = Mesh(_name(geom))
    m = geom.find('mesh')
    if m is None:
        return mesh, []
    sources: dict[str | None, tuple[list[float], int]] = {}   # id -> (values, stride)
    for src in m.findall('source'):
        arr = src.find('float_array')
        acc = src.find('technique_common/accessor')
        stride = int(acc.get('stride', 1)) if acc is not None else 1
        sources[src.get('id')] = (_floats(arr.text) if arr is not None else [], stride)
    vert_inputs: dict[str | None, str] = {}   # semantic -> source id
    verts = m.find('vertices')
    if verts is not None:
        for inp in verts.findall('input'):
            vert_inputs[inp.get('semantic')] = _ref(inp.get('source'))
    pos_src = sources.get(vert_inputs.get('POSITION'))
    if pos_src:
        vals, stride = pos_src
        mesh.positions = [tuple(vals[i:i + 3]) for i in range(0, len(vals) - 2, max(stride, 3))]
        mesh.vertices = len(mesh.positions)
    if 'NORMAL' in vert_inputs:
        mesh.attributes.add('normals')
    if 'COLOR' in vert_inputs:
        mesh.attributes.add('colors')
    symbols: list[str | None] = []
    uv_sets: set[str] = set()
    for prim in m:
        if prim.tag not in PRIMITIVES:
            continue
        symbols.append(prim.get('material'))
        inputs = prim.findall('input')
        stride = max([int(i.get('offset', 0)) for i in inputs] + [0]) + 1
        for inp in inputs:
            sem = inp.get('semantic')
            if sem == 'NORMAL':
                mesh.attributes.add('normals')
            elif sem == 'TEXCOORD':
                uv_sets.add(inp.get('set', '0'))
            elif sem == 'COLOR':
                mesh.attributes.add('colors')
            elif sem in ('TEXTANGENT', 'TANGENT'):
                mesh.attributes.add('tangents')
        count = int(prim.get('count', 0))
        if prim.tag == 'triangles':
            mesh.polygons += count
            mesh.triangles += count
        elif prim.tag == 'polylist':
            vcount = _ints(prim.findtext('vcount'))
            mesh.polygons += len(vcount)
            mesh.triangles += sum(max(n - 2, 0) for n in vcount)
        elif prim.tag in ('polygons', 'tristrips', 'trifans'):
            for p in prim.iter('p'):
                n = len(_ints(p.text)) // stride
                if prim.tag == 'polygons':
                    mesh.polygons += 1
                else:
                    mesh.polygons += max(n - 2, 0)
                mesh.triangles += max(n - 2, 0)
    for i, s in enumerate(sorted(uv_sets)):
        mesh.attributes.add('uv' if i == 0 else f'uv{i + 1}')
    return mesh, symbols


def _transform(node: Element) -> str:
    parts: list[str] = []
    for c in node:
        if c.tag in ('matrix', 'translate', 'rotate', 'scale', 'lookat', 'skew'):
            parts.append(f'{c.tag} ' + nums(_floats(c.text), 4))
    return transform_text(*parts)


def _times(doc: _Doc, anim_el: Element) -> tuple[float | None, float | None, int, list[Channel]]:
    """(start, end, channels, [(times, values) of each channel]) of an <animation> and its children"""
    start: float | None = None
    end: float | None = None
    channels = 0
    keys: list[Channel] = []
    for anim in anim_el.iter('animation'):
        samplers = {s.get('id'): s for s in anim.findall('sampler')}
        for ch in anim.findall('channel'):
            channels += 1
            sampler = samplers.get(_ref(ch.get('source')))
            if sampler is None:
                continue
            arrays: dict[str | None, list[float]] = {}
            for inp in sampler.findall('input'):
                src = doc.get(inp.get('source'))
                arrays[inp.get('semantic')] = _floats(src.findtext('float_array')) if src is not None else []
            times = arrays.get('INPUT', [])
            if times:
                start = min(times) if start is None else min(start, min(times))
                end = max(times) if end is None else max(end, max(times))
            keys.append((ch.get('target'), times, arrays.get('OUTPUT', [])))
    return start, end, channels, keys


def read_dae(path: str) -> Model:
    root = _strip_ns(ET.parse(path).getroot())
    doc = _Doc(root)
    model = Model(path, f'COLLADA {root.get("version", "?")}')
    asset = root.find('asset')
    if asset is not None:
        tool = asset.findtext('contributor/authoring_tool')
        if tool:
            model.info['generator'] = tool.strip()
        unit = asset.find('unit')
        if unit is not None:
            model.info['unit'] = f'{unit.get("meter", "1")} m' + (f' ({unit.get("name")})' if unit.get('name') else '')
        up = asset.findtext('up_axis')
        if up:
            model.info['up axis'] = up.strip().replace('_UP', '')
    # materials
    mat_names: dict[str | None, str] = {}   # material id -> name
    for mat in root.iter('material'):
        name = _name(mat)
        mat_names[mat.get('id')] = name
        inst = mat.find('instance_effect')
        effect = doc.get(inst.get('url')) if inst is not None else None
        model.materials[name] = _effect(doc, effect, model) if effect is not None else {}
    folder = os.path.dirname(os.path.abspath(path))
    for image in root.iter('image'):
        ref = _image_ref(image)
        if ref:
            model.add_texture(basename(ref), path=find_file(folder, ref))
    # controllers: skins and morphs
    controllers: dict[str | None, Controller] = {}
    for ctrl in root.iter('controller'):
        skin, morph = ctrl.find('skin'), ctrl.find('morph')
        if skin is not None:
            joints: list[str] = []
            for src in skin.findall('source'):
                arr: Element | None = src.find('Name_array')
                if arr is None:
                    arr = src.find('IDREF_array')
                if arr is not None and not joints:
                    joints = (arr.text or '').split()
            controllers[ctrl.get('id')] = ('skin', _ref(skin.get('source')), joints)
        elif morph is not None:
            targets = morph.find('targets')
            n = 0
            for inp in (targets.findall('input') if targets is not None else []):
                if inp.get('semantic') == 'MORPH_TARGET':
                    target_src = doc.get(inp.get('source'))
                    arr = target_src.find('IDREF_array') if target_src is not None else None
                    n = int(arr.get('count', len((arr.text or '').split()))) if arr is not None else n
            controllers[ctrl.get('id')] = ('morph', _ref(morph.get('source')), n)

    def resolve(ctrl_id: str) -> tuple[str, bool, int]:
        """controller -> (geometry id, skinned, morphs)"""
        skinned, morphs, seen = False, 0, set()
        while ctrl_id in controllers and ctrl_id not in seen:
            seen.add(ctrl_id)
            kind, source, extra = controllers[ctrl_id]
            if kind == 'skin':
                skinned = True
            elif isinstance(extra, int):
                morphs += extra
            ctrl_id = source
        return ctrl_id, skinned, morphs

    # the visual scene
    scene: Element | None = None
    inst = root.find('scene/instance_visual_scene')
    if inst is not None:
        scene = doc.get(inst.get('url'))
    if scene is None:
        scene = next(root.iter('visual_scene'), None)
    bones: list[str] = []
    cameras = lights = 0

    def walk(node: Element, parent: str | None) -> None:
        nonlocal cameras, lights
        name = _name(node)
        model.add_node(name, parent, _transform(node))
        if node.get('type') == 'JOINT':
            bones.append(name)
        for inst in node:
            if inst.tag in ('instance_geometry', 'instance_controller'):
                geom_id, skinned, morphs = (_ref(inst.get('url')), False, 0) if inst.tag == 'instance_geometry' \
                    else resolve(_ref(inst.get('url')))
                geom = doc.ids.get(geom_id)
                if geom is None or geom.tag != 'geometry':
                    model.warnings.append(f'node "{name}": geometry {geom_id} not found')
                    continue
                mesh, symbols = _geometry(doc, geom)
                mesh.name = name
                mesh.skinned, mesh.morphs = skinned, morphs
                bind = {im.get('symbol'): mat_names.get(_ref(im.get('target')), _ref(im.get('target')))
                        for im in inst.iter('instance_material')}
                for sym in symbols:
                    mat = bind.get(sym, sym)
                    if mat and mat not in mesh.materials:
                        mesh.materials.append(mat)
                model.add_mesh(mesh)
            elif inst.tag == 'instance_camera':
                cameras += 1
            elif inst.tag == 'instance_light':
                lights += 1
            elif inst.tag == 'instance_node':
                target = doc.get(inst.get('url'))
                if target is not None and target.tag == 'node':
                    walk(target, name)
        for child in node.findall('node'):
            walk(child, name)

    if scene is not None:
        for node in scene.findall('node'):
            walk(node, None)
    # bones: JOINT nodes, else the joints that skins name
    if not bones:
        for kind, _src, extra in controllers.values():
            if kind == 'skin' and isinstance(extra, list):
                bones += [j for j in extra if j not in bones]
    model.bones = bones
    if cameras:
        model.counts['cameras'] = cameras
    if lights:
        model.counts['lights'] = lights
    # animations: clips if there are some, else everything as one
    clips = list(root.iter('animation_clip'))
    if clips:
        for clip in clips:
            channels = 0
            keys: list[Channel] = []
            for ia in clip.findall('instance_animation'):
                a = doc.get(ia.get('url'))
                if a is not None:
                    _s, _e, n, k = _times(doc, a)
                    channels += n
                    keys += k
            clip_start, clip_end = clip.get('start'), clip.get('end')
            length = float(clip_end) - float(clip_start or 0) if clip_end is not None else None
            model.animations[_name(clip)] = (length, channels, keyframes(keys))
    else:
        lib = root.find('library_animations')
        if lib is not None and len(lib):
            start, end, channels, keys = _times(doc, lib)
            model.animations['(scene animation)'] = (
                (end - start) if start is not None and end is not None else None,
                channels,
                keyframes(keys))
    return model
