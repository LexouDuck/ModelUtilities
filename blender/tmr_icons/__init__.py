# SPDX-License-Identifier: GPL-3.0-or-later
"""TMR Icons: one-click icon renders for The Models Resource submissions.

Blender equivalent of the Maya scripts 18-SmallScreenshot.mel / 19-LargeScreenshot.mel:
captures the current 3D Viewport (what you see, with its current shading mode) at the exact
icon size, showing the viewport's full height (the sides are cropped to the icon's shape),
without overlays (grid, bones, outlines, gizmos...), on a transparent background (or, optionally,
the viewport's background or a background colour of your choice), and saves it as a PNG named after
the model folder:

    <...>/Pylon/Pylon_Diffuse.png   (first texture of the model)
    -> <...>/Pylon_icon-small.png   (148 x 125)
    -> <...>/Pylon_icon-large.png   (750 x 650)

The icons are written next to the model folder (not inside it), so they don't end up in the
submission zip.

When there is no texture file and no saved .blend (e.g. an imported .glb, whose textures are inside
it), the icons are named after the scene instead, and saved next to the imported model file:

    <...>/Pylon/pylon.glb   (scene "pylon")
    -> <...>/Pylon/pylon_icon-small.png

The imported file is known when it was opened with blender/open_models (double-click), or imported
with File > Import in this session. Otherwise, a file browser asks where to save the first icon
(the next ones go to the same place).

With the "Icon File Names" preference set to "icon-small.png", the icons are instead saved inside the
model's folder (the same folder as the texture / .blend / imported model file), named simply after
the suffixes, without their leading "_":

    <...>/Pylon/Pylon_Diffuse.png
    -> <...>/Pylon/icon-small.png
    -> <...>/Pylon/icon-large.png

Buttons: 3D Viewport header (icons: camera = small icon, camera with a frame = large icon,
cube = preview.glb), the sidebar "TMR" tab (N key), the View menu, and the operator search (F3: "TMR").

"Export preview.glb" (sidebar, View menu, F3) also saves the site's 3D preview: the visible meshes
as they are in the viewport (posed, shape keys mixed, modifiers applied), frozen: no animations, no
skeleton, no cameras or lights, with the textures inside the file. It's saved as preview.glb in the
model's folder (the folder of the texture / .blend / imported model file), where zip.sh expects it.
"""

import os
import shutil
import tempfile
from collections.abc import Iterator
from typing import Any, Literal

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatVectorProperty, IntProperty, StringProperty

# what an operator's execute() / invoke() returns
OperatorResult = set[Literal['RUNNING_MODAL', 'CANCELLED', 'FINISHED', 'PASS_THROUGH', 'INTERFACE']]
Color = tuple[float, ...]   # an sRGB colour, components from 0 to 1


SIZES: dict[str, tuple[str, str]] = {   # icon size -> (button label, description)
    'SMALL': ('Small', 'Submission icon'),
    'LARGE': ('Large', 'Large preview icon'),
}


# --------------------------------------------------------------------------- preferences

class TMRICONS_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    small_width: IntProperty(name="Width", default=148, min=1, max=16384, subtype='PIXEL')
    small_height: IntProperty(name="Height", default=125, min=1, max=16384, subtype='PIXEL')
    small_suffix: StringProperty(name="Suffix", default="_icon-small.png")

    large_width: IntProperty(name="Width", default=750, min=1, max=16384, subtype='PIXEL')
    large_height: IntProperty(name="Height", default=650, min=1, max=16384, subtype='PIXEL')
    large_suffix: StringProperty(name="Suffix", default="_icon-large.png")

    transparent: BoolProperty(
        name="Transparent Background", default=True,
        description="Render the background as transparent (as required by The Models Resource). "
            "When off, the viewport background (world / theme colour) is kept, or replaced by the Custom Background Color")
    custom_background: BoolProperty(
        name="Custom Background Color", default=False,
        description="When the background isn't transparent: fill it with the Background Color, instead of keeping the viewport's background")
    background_color: FloatVectorProperty(
        name="Background Color", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
        default=(1.0, 1.0, 1.0),
        description="Background colour of the icon, exactly as it will be in the PNG (when Transparent Background is off and Custom Background Color is on)")
    keep_glows: BoolProperty(
        name="Keep Glows", default=True,
        description="On a transparent (or custom colour) background, keep additive glows that aren't over the model (halos, beams...) by turning their brightness into opacity. "
            "Without this they vanish from the PNG, since they add light but have no opacity")
    antialiasing: EnumProperty(
        name="Icon Anti-Aliasing",
        items=[
            ('NONE', "None (Sharp Pixels)",
                "No anti-aliasing: each pixel is a single sample, so edges and pixel-art textures stay sharp. "
                "(For Solid / Wireframe: like 'No Anti-Aliasing' in Preferences > Viewport. "
                "For Material Preview / Rendered with EEVEE: 1 sample)"),
            ('VIEWPORT', "Same as Viewport",
                "Blender's own anti-aliasing for viewport renders: Preferences > Viewport > Anti-Aliasing for Solid / Wireframe, "
                "but the scene's EEVEE viewport samples (Render Properties > Sampling, 16 by default) for Material Preview / Rendered, which smooths out small icons a lot"),
        ],
        default='NONE')
    name_from: EnumProperty(
        name="Name Icons After",
        items=[
            ('TEXTURE', "Texture Folder",
             "Folder of the first texture used by the model, like the Maya scripts (falls back to the .blend file's folder)"),
            ('BLEND', ".blend Folder",
             "Folder of the saved .blend file (falls back to the texture folder)"),
        ],
        default='TEXTURE')
    file_names: EnumProperty(
        name="Icon File Names",
        items=[
            ('MODEL', "Named After Model",
             "'<model folder>_icon-small.png', next to the model folder (or '<scene>_icon-small.png', next to an imported model file without texture files)"),
            ('SIMPLE', "icon-small.png",
             "'icon-small.png' / 'icon-large.png' (the suffixes, without their leading '_'), inside the model's folder"),
        ],
        default='MODEL')
    fit: EnumProperty(
        name="Fit Icon To",
        items=[
            ('HEIGHT', "Viewport Height",
             "The icon shows the viewport's full height; the sides are cropped to the icon's shape"),
            ('WIDTH', "Viewport Width",
             "The icon shows the viewport's full width; space is added or cropped above and below"),
        ],
        default='HEIGHT')
    show_header_buttons: BoolProperty(
        name="Buttons in the 3D Viewport Header", default=True,
        description="Show the small icon, large icon and preview.glb buttons in the 3D Viewport header")

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        layout.use_property_split = True
        col = layout.column(heading="Small Icon")
        col.prop(self, "small_width")
        col.prop(self, "small_height")
        col.prop(self, "small_suffix")
        col = layout.column(heading="Large Icon")
        col.prop(self, "large_width")
        col.prop(self, "large_height")
        col.prop(self, "large_suffix")
        layout.separator()
        layout.prop(self, "transparent")
        row = layout.row(heading="Custom Background")
        row.active = not self.transparent
        row.prop(self, "custom_background", text="")
        sub = row.row()
        sub.active = self.custom_background and not self.transparent
        sub.prop(self, "background_color", text="")
        row = layout.row()
        row.active = self.transparent or self.custom_background
        row.prop(self, "keep_glows")
        layout.prop(self, "fit")
        layout.prop(self, "antialiasing")
        layout.prop(self, "name_from")
        layout.prop(self, "file_names")
        layout.prop(self, "show_header_buttons")


def get_prefs(context: bpy.types.Context | None = None) -> TMRICONS_Preferences | None:
    context = context or bpy.context
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def background_of(prefs: TMRICONS_Preferences) -> Color | None:
    """The custom background colour (sRGB, 0-1) the icon gets, or None (transparent, or the viewport's)"""
    if prefs.transparent or not prefs.custom_background:
        return None
    return tuple(prefs.background_color)


def size_settings(prefs: TMRICONS_Preferences, size: str) -> tuple[int, int, str]:
    """(width, height, file name suffix) of an icon size ('SMALL' / 'LARGE')"""
    if size == 'LARGE':
        return prefs.large_width, prefs.large_height, prefs.large_suffix
    return prefs.small_width, prefs.small_height, prefs.small_suffix


# --------------------------------------------------------------------------- output path

def _image_nodes(node_tree: bpy.types.NodeTree | None,
                 seen: set[bpy.types.NodeTree]) -> Iterator[bpy.types.Image | None]:
    """The images of the Image Texture nodes of a node tree, including the ones inside node groups."""
    if node_tree is None or node_tree in seen:
        return
    seen.add(node_tree)
    for node in node_tree.nodes:
        if node.type == 'TEX_IMAGE':
            yield node.image
        elif node.type == 'GROUP':
            yield from _image_nodes(node.node_tree, seen)


def _image_path(image: bpy.types.Image | None) -> str | None:
    """The absolute path of an image loaded from a file, or None."""
    if image is None or image.source not in {'FILE', 'SEQUENCE', 'TILED'} or not image.filepath:
        return None
    return os.path.normpath(bpy.path.abspath(image.filepath, library=image.library))


def first_texture_path(context: bpy.types.Context) -> str | None:
    """Path of the first image texture used by the scene's models (visible models first)."""
    objects = sorted(context.scene.objects,
                     key=lambda ob: (not ob.visible_get(), ob.type != 'MESH', ob.name))
    seen: set[bpy.types.NodeTree] = set()
    for ob in objects:
        for slot in getattr(ob, "material_slots", ()):
            mat = slot.material
            if mat is None or not getattr(mat, "use_nodes", True):
                continue
            for image in _image_nodes(mat.node_tree, seen):
                path = _image_path(image)
                if path:
                    return path
    for image in bpy.data.images:  # textures not (or not yet) used by a material
        path = _image_path(image)
        if path:
            return path
    return None


# scene custom properties
IMPORTED_FROM = "imported_from"   # the model file the scene was imported from (set by blender/open_models)
ICON_BASE = "tmr_icon_base"       # icon path chosen in the file browser, without its suffix


def imported_model_path(context: bpy.types.Context) -> str | None:
    """The model file the scene was imported from: recorded by blender/open_models when the file was
    opened with a double-click, or else the last File > Import of this session (operator history)."""
    path = context.scene.get(IMPORTED_FROM)
    if isinstance(path, str) and os.path.isfile(path):
        return path
    for op in reversed(context.window_manager.operators):
        if "import" not in op.bl_idname.lower():
            continue
        path = getattr(op.properties, "filepath", "")
        if isinstance(path, str) and path and os.path.isfile(path):
            return path
    return None


def scene_icon_name(context: bpy.types.Context, model_path: str | None = None) -> str:
    """The scene's name, usable as a file name. If the scene still has Blender's default name,
    the imported model file's name is used instead."""
    name = context.scene.name
    if model_path and name == "Scene":
        name = os.path.splitext(os.path.basename(model_path))[0]
    name = name.strip().replace("/", "_").replace("\\", "_").replace("\0", "")
    return name or "icon"


def simple_name(suffix: str) -> str:
    """'_icon-small.png' -> 'icon-small.png'"""
    return suffix.lstrip("_-. ") or suffix


def icon_path(context: bpy.types.Context, suffix: str, name_from: str = 'TEXTURE', simple: bool = False) -> str | None:
    """'<model folder><suffix>', next to the model folder, as the Maya scripts did:
    the model folder is the folder of the first texture (or of the .blend file).
    Without either: '<scene name><suffix>', next to the imported model file (or where the user chose
    to save an icon before). None if none of these is known.
    simple: '<simple_name(suffix)>' inside that same folder instead (e.g. '<model folder>/icon-small.png')."""
    candidates: list[str | None] = []
    tex = first_texture_path(context)
    blend = bpy.data.filepath
    if name_from == 'BLEND':
        candidates = [blend, tex]
    else:
        candidates = [tex, blend]
    for path in candidates:
        if not path:
            continue
        folder = os.path.dirname(os.path.abspath(path))
        if os.path.dirname(folder) == folder:  # a filesystem root: no folder name to use
            continue
        return os.path.join(folder, simple_name(suffix)) if simple else folder + suffix
    base = context.scene.get(ICON_BASE)
    if isinstance(base, str) and base and os.path.isdir(os.path.dirname(base)):
        return os.path.join(os.path.dirname(base), simple_name(suffix)) if simple else base + suffix
    model = imported_model_path(context)
    if model:
        folder = os.path.dirname(os.path.abspath(model))
        return os.path.join(folder, simple_name(suffix) if simple else scene_icon_name(context, model) + suffix)
    return None


def icon_path_for(context: bpy.types.Context, prefs: TMRICONS_Preferences, size: str) -> str | None:
    """The icon file for a size ('SMALL' / 'LARGE'), following the preferences."""
    suffix = size_settings(prefs, size)[2]
    return icon_path(context, suffix, prefs.name_from, prefs.file_names == 'SIMPLE')


# --------------------------------------------------------------------------- rendering

def find_view3d(context: bpy.types.Context) -> tuple[bpy.types.Window | None, bpy.types.Area | None,
                                                   bpy.types.Region | None]:
    """The 3D Viewport the operator was called from, or the largest one in the window."""
    window = context.window
    area = context.area
    if area is None or area.type != 'VIEW_3D':
        screen = window.screen if window else None
        areas = [a for a in screen.areas if a.type == 'VIEW_3D'] if screen else []
        area = max(areas, key=lambda a: a.width * a.height) if areas else None
    if area is None:
        return None, None, None
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    return window, area, region


class _Saved:
    """Set attributes temporarily, restoring them (in reverse order) afterwards."""

    def __init__(self) -> None:
        self._stack: list[tuple[Any, str, Any]] = []   # (owner, attribute, old value)

    def set(self, owner: Any, attr: str, value: Any) -> None:
        """Set owner.attr to value, if owner has that attribute and accepts the value."""
        if not hasattr(owner, attr):
            return
        old = getattr(owner, attr)
        if old == value:
            return
        try:
            setattr(owner, attr, value)
        except (AttributeError, TypeError, ValueError):
            return
        self._stack.append((owner, attr, old))

    def restore(self) -> None:
        # second pass for values that depend on each other (e.g. a video file format can
        # only be set back once the media type is restored)
        failed: list[tuple[Any, str, Any]] = []
        for _ in range(2):
            while self._stack:
                owner, attr, old = self._stack.pop()
                try:
                    setattr(owner, attr, old)
                except (AttributeError, TypeError, ValueError):
                    failed.append((owner, attr, old))
            self._stack, failed = failed, []
        self._stack = []


def _srgb_encode(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1.0 / 2.4) - 0.055)


def _srgb_decode(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4))


def glow_to_alpha(pixels: np.ndarray) -> int:
    """Make additive light over the transparent background visible in a straight-alpha PNG.

    pixels: (N, 4) premultiplied linear RGBA. Where the light is brighter than the coverage
    (glows, which add colour but no alpha), alpha becomes the glow's displayed brightness, so the
    icon over a black background looks exactly like the render, and over other backgrounds the
    glow still shows (the same trick as the '_Additive' textures of the export)."""
    rgb, alpha = pixels[:, :3], pixels[:, 3]
    disp = _srgb_encode(rgb)                      # over black, as displayed (Standard view)
    new_alpha = disp.max(axis=1)
    sel = new_alpha > alpha + 1e-4
    if not sel.any():
        return 0
    a = new_alpha[sel, None]
    pixels[sel, :3] = _srgb_decode(disp[sel] / a) * a
    pixels[sel, 3] = a[:, 0]
    return int(sel.sum())


def fill_background(png: str, color: Color) -> None:
    """Put the 8-bit RGBA PNG over an opaque background of the colour (sRGB, 0-1), and save it as
    RGB. This is done on the PNG's displayed colours (after the colour management: AgX, Filmic...),
    so the background is exactly the chosen colour."""
    src = bpy.data.images.load(png, check_existing=False)
    try:
        w, h = src.size
        px = np.empty(w * h * 4, dtype=np.float32)
        src.pixels.foreach_get(px)   # 8-bit images: the stored values (sRGB, straight alpha) / 255
    finally:
        bpy.data.images.remove(src)
    px = px.reshape(-1, 4)
    alpha = px[:, 3:4]
    px[:, :3] = px[:, :3] * alpha + np.asarray(color, dtype=np.float32)[:3] * (1.0 - alpha)
    px[:, 3] = 1.0
    out = bpy.data.images.new("tmr_icon_background", w, h, alpha=False)
    try:
        out.pixels.foreach_set(px.ravel())   # stored as is: no colour conversion for 8-bit images
        out.filepath_raw = png
        out.file_format = 'PNG'
        out.save()
    finally:
        bpy.data.images.remove(out)


def save_icon_png(scene: bpy.types.Scene, src_exr: str, filepath: str, transparent: bool = True,
                  keep_glows: bool = True, background: Color | None = None) -> None:
    """Convert the float render src_exr to an 8-bit PNG with the scene's colour management.
    background: an sRGB colour to put the (transparent) render over, or None.
    Must be called with the scene's output settings already set to PNG."""
    image = bpy.data.images.load(src_exr, check_existing=False)
    try:
        if (transparent or background is not None) and keep_glows:
            w, h = image.size
            px = np.empty(w * h * 4, dtype=np.float32)
            image.pixels.foreach_get(px)
            px = px.reshape(-1, 4)
            if glow_to_alpha(px):
                image.pixels.foreach_set(px.ravel())
                image.update()
        fd, tmp = tempfile.mkstemp(prefix="tmr_icon_", suffix=".png")
        os.close(fd)
        try:
            image.save_render(tmp, scene=scene)
            if os.path.getsize(tmp) == 0:
                raise OSError("could not write the PNG")
            if background is not None:
                fill_background(tmp, background)
            os.makedirs(os.path.dirname(filepath), exist_ok=True)
            shutil.move(tmp, filepath)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    finally:
        bpy.data.images.remove(image)


def _extent(fit: str, sensor_fit: str, x: float, y: float) -> float:
    """Height (fit 'HEIGHT') or width (fit 'WIDTH') of the view seen by a frame of x * y
    pixels, relative to the sensor size, as Blender computes it (BKE_camera_params_compute_viewplane):
    the sensor spans the width (HORIZONTAL), the height (VERTICAL), or the larger one (AUTO)."""
    if sensor_fit == 'AUTO':
        sensor_fit = 'HORIZONTAL' if x >= y else 'VERTICAL'
    along = y if fit == 'HEIGHT' else x
    return along / (x if sensor_fit == 'HORIZONTAL' else y)


def fit_view(saved: _Saved, scene: bpy.types.Scene, space: bpy.types.SpaceView3D, region: bpy.types.Region,
             width: int, height: int, fit: str) -> None:
    """Zoom the view (temporarily) so that the icon shows the same height (or width) as the
    viewport. Must be called before the scene resolution is changed."""
    rv3d = region.data
    if rv3d is None or region.width <= 0 or region.height <= 0:
        return
    if rv3d.view_perspective == 'CAMERA':
        # camera view: match the camera frame, as framed with the scene's own resolution
        cam_ob = space.camera if (space.use_local_camera and space.camera) else scene.camera
        cam = cam_ob.data if cam_ob is not None and cam_ob.type == 'CAMERA' else None
        if cam is None or cam.type == 'PANO':
            return
        rd = scene.render
        frame_w = rd.resolution_x * rd.pixel_aspect_x
        frame_h = rd.resolution_y * rd.pixel_aspect_y
        ratio = (_extent(fit, cam.sensor_fit, width, height) /
                 _extent(fit, cam.sensor_fit, frame_w, frame_h))
        if cam.type == 'ORTHO':
            saved.set(cam, "ortho_scale", cam.ortho_scale / ratio)
        else:
            saved.set(cam, "lens", cam.lens * ratio)
    else:
        # free view (perspective or orthographic): the view's lens sets the zoom
        ratio = (_extent(fit, 'AUTO', width, height) /
                 _extent(fit, 'AUTO', region.width, region.height))
        saved.set(space, "lens", space.lens * ratio)


def disable_antialiasing(saved: _Saved, context: bpy.types.Context, scene: bpy.types.Scene) -> None:
    """Temporarily render without anti-aliasing, for every shading mode:
    - Solid / Wireframe (Workbench): viewport renders use the Preferences' viewport anti-aliasing,
      like the viewport itself;
    - Rendered with the Workbench engine: the scene's viewport anti-aliasing;
    - Material Preview / Rendered with EEVEE: viewport renders use the scene's viewport samples (16 by
      default), each jittered within the pixel and blended with a 1.5 px filter; with 1 sample there
      is no jitter, and EEVEE turns the filter off.
    (Cycles is left as it is: it needs its samples to converge.)"""
    saved.set(context.preferences.system, "viewport_aa", 'OFF')
    saved.set(scene.display, "viewport_aa", 'OFF')
    saved.set(scene.eevee, "taa_samples", 1)


def render_viewport_png(context: bpy.types.Context, filepath: str, width: int, height: int,
                        transparent: bool = True, keep_glows: bool = True, fit: str = 'HEIGHT',
                        antialiasing: str = 'VIEWPORT', background: Color | None = None) -> str | None:
    """Viewport-render the 3D View at width x height and save a PNG to filepath.
    background: when not transparent, an sRGB colour (0-1) to use instead of the viewport's background.
    Returns None on success, or an error message."""
    if transparent:
        background = None
    # a custom background is put behind a transparent render
    see_through = transparent or background is not None
    window, area, region = find_view3d(context)
    if area is None or region is None:
        return "No 3D Viewport found"

    scene = context.scene
    rd = scene.render
    im = rd.image_settings
    space = area.spaces.active

    # float intermediate (keeps the light of additive glows, which have no alpha); no '#' in
    # the name, which Blender would replace with the frame number
    fd, tmp = tempfile.mkstemp(prefix="tmr_icon_", suffix=".exr")
    os.close(fd)
    os.remove(tmp)

    saved = _Saved()
    prefs_were_dirty = context.preferences.is_dirty
    try:
        if antialiasing == 'NONE':
            disable_antialiasing(saved, context, scene)
        # same height (or width) as the viewport
        fit_view(saved, scene, space, region, width, height, fit)
        # exact size, no scaling / cropping / stamping
        saved.set(rd, "resolution_x", width)
        saved.set(rd, "resolution_y", height)
        saved.set(rd, "resolution_percentage", 100)
        saved.set(rd, "pixel_aspect_x", 1.0)
        saved.set(rd, "pixel_aspect_y", 1.0)
        saved.set(rd, "use_border", False)
        saved.set(rd, "use_stamp", False)
        saved.set(rd, "use_multiview", False)
        saved.set(rd, "film_transparent", see_through)
        saved.set(rd, "filepath", tmp)
        saved.set(rd, "use_file_extension", False)
        saved.set(im, "media_type", 'IMAGE')  # Blender 5.0+
        saved.set(im, "file_format", 'OPEN_EXR')
        saved.set(im, "color_mode", 'RGBA')
        saved.set(im, "color_depth", '32')
        # no grid, bones, outlines, origins, ... (viewport renders include overlays)
        saved.set(space.overlay, "show_overlays", False)

        with context.temp_override(window=window, area=area, region=region):
            bpy.ops.render.opengl(write_still=True, view_context=True)
        if not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
            return "The viewport render did not produce an image"

        # final file: 8-bit PNG
        saved.set(im, "file_format", 'PNG')
        saved.set(im, "color_mode", 'RGBA' if see_through else 'RGB')
        saved.set(im, "color_depth", '8')
        saved.set(im, "compression", 15)
        save_icon_png(scene, tmp, filepath, transparent, keep_glows, background)
        return None
    except (RuntimeError, OSError) as ex:
        return str(ex).strip() or ex.__class__.__name__
    finally:
        saved.restore()
        # the preferences were only changed temporarily: don't mark them as needing to be saved
        if not prefs_were_dirty and context.preferences.is_dirty:
            try:
                context.preferences.is_dirty = False
            except (AttributeError, TypeError):
                pass
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# --------------------------------------------------------------------------- operator

class TMRICONS_OT_render_icon(bpy.types.Operator):
    bl_idname = "tmr_icons.render_icon"
    bl_label = "Render TMR Icon"
    bl_description = "Save the current 3D Viewport as a Models Resource icon PNG"
    bl_options = {'REGISTER'}

    size: EnumProperty(
        name="Size",
        items=[(k, v[0], v[1]) for k, v in SIZES.items()],
        default='SMALL')
    # set by the file browser, when the icon's location can't be worked out
    filepath: StringProperty(subtype='FILE_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    filter_glob: StringProperty(default="*.png", options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        return context.window is not None

    @classmethod
    def description(cls, context: bpy.types.Context, properties: Any) -> str:
        prefs = get_prefs(context)
        if prefs is None:
            return cls.bl_description
        w, h, suffix = size_settings(prefs, properties.size)
        path = icon_path_for(context, prefs, properties.size)
        where = path if path else "(asks where to save it)"
        return (f"Save the current 3D Viewport as a {w}x{h} PNG "
                f"({SIZES[properties.size][1].lower()}).\nSaves to: {where}")

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> OperatorResult:
        prefs = get_prefs(context)
        if prefs is not None and not self.filepath:
            w, h, suffix = size_settings(prefs, self.size)
            if icon_path_for(context, prefs, self.size) is None:
                # nothing to name the icon after nor to put it next to: ask where to save it
                if prefs.file_names == 'SIMPLE':
                    self.filepath = simple_name(suffix)
                else:
                    self.filepath = scene_icon_name(context) + suffix
                context.window_manager.fileselect_add(self)
                return {'RUNNING_MODAL'}
        return self.execute(context)

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        prefs = get_prefs(context)
        if prefs is None:
            self.report({'ERROR'}, "TMR Icons add-on preferences not found")
            return {'CANCELLED'}
        w, h, suffix = size_settings(prefs, self.size)
        if self.filepath:
            path = bpy.path.abspath(self.filepath)
            if not path.lower().endswith(".png"):
                path += ".png"
            # remember it, so that the other icon size goes to the same place without asking
            if path.endswith(suffix):
                base = path[:-len(suffix)]
            elif os.path.basename(path) == simple_name(suffix):   # 'icon-small.png': keep the folder
                base = os.path.join(os.path.dirname(path), scene_icon_name(context))
            else:
                base = os.path.splitext(path)[0]
            context.scene[ICON_BASE] = base
        else:
            path = icon_path_for(context, prefs, self.size)
        if path is None:
            self.report({'ERROR'}, "Can't name the icon: the model has no texture files, "
                                   "the .blend file is not saved, and the imported file is unknown")
            return {'CANCELLED'}
        err = render_viewport_png(context, path, w, h, prefs.transparent, prefs.keep_glows,
                                  prefs.fit, prefs.antialiasing, background_of(prefs))
        if err:
            self.report({'ERROR'}, f"Icon not saved: {err}")
            return {'CANCELLED'}
        print(f"Saved image as {path}")
        self.report({'INFO'}, f"Saved image as {path}")
        return {'FINISHED'}


# --------------------------------------------------------------------------- preview.glb

PREVIEW = "preview.glb"
PREVIEW_TYPES = {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT'}   # what gets exported (as meshes)


def preview_path(context: bpy.types.Context, prefs: TMRICONS_Preferences) -> str | None:
    """preview.glb in the model's folder (the folder of the icons named "icon-small.png"), or None."""
    return icon_path(context, "_" + PREVIEW, prefs.name_from, simple=True)


def export_preview_glb(context: bpy.types.Context, path: str) -> str | None:
    """Export the visible meshes, frozen in their current state, as a standalone .glb.
    Returns None on success, or an error message."""
    view_layer = context.view_layer
    objects = [ob for ob in view_layer.objects if ob.type in PREVIEW_TYPES and ob.visible_get()]
    if not objects:
        return "no visible mesh to export"
    model = imported_model_path(context)
    if model and os.path.abspath(model) == os.path.abspath(path):
        return f"{path} is the model file itself: not overwriting it"
    selected = [ob for ob in view_layer.objects if ob.select_get()]
    active = view_layer.objects.active
    mode = context.object.mode if context.object else 'OBJECT'
    options: dict[str, Any] = dict(
        filepath=path, export_format='GLB',        # one file, with the textures inside
        use_selection=True,                          # only the visible meshes (no armatures, cameras...)
        export_apply=True,                           # modifiers applied: the current pose, frozen
        export_current_frame=True,                   # (not the first frame of the animation)
        export_animations=False, export_skins=False, export_morph=False,
        export_cameras=False, export_lights=False, export_extras=False,
        export_yup=True, export_image_format='AUTO', export_materials='EXPORT',
        will_save_settings=False)
    known = bpy.ops.export_scene.gltf.get_rna_type().properties.keys()
    try:
        if mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for ob in selected:
            ob.select_set(False)
        for ob in objects:
            ob.select_set(True)
        view_layer.objects.active = objects[0]
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        result = bpy.ops.export_scene.gltf(**{k: v for k, v in options.items() if k in known})
        if 'FINISHED' not in result:
            return "the glTF exporter didn't finish"
    except (RuntimeError, OSError) as e:
        return str(e).strip().splitlines()[-1] if str(e).strip() else type(e).__name__
    finally:
        for ob in objects:
            ob.select_set(False)
        for ob in selected:
            ob.select_set(True)
        view_layer.objects.active = active
        if mode != 'OBJECT' and active is not None:
            bpy.ops.object.mode_set(mode=mode)
    return None


class TMRICONS_OT_export_preview(bpy.types.Operator):
    bl_idname = "tmr_icons.export_preview"
    bl_label = "Export preview.glb"
    bl_description = ("Save the visible meshes as preview.glb, for the site's 3D preview: frozen as they are "
                      "in the viewport (no animations, no skeleton), with the textures inside the file")
    bl_options = {'REGISTER'}

    filepath: StringProperty(subtype='FILE_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    filter_glob: StringProperty(default="*.glb", options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        return context.view_layer is not None

    @classmethod
    def description(cls, context: bpy.types.Context, properties: Any) -> str:
        prefs = get_prefs(context)
        path = preview_path(context, prefs) if prefs is not None else None
        return cls.bl_description + ".\nSaves to: " + (path or "(asks where to save it)")

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> OperatorResult:
        prefs = get_prefs(context)
        if not self.filepath and (prefs is None or preview_path(context, prefs) is None):
            self.filepath = PREVIEW
            context.window_manager.fileselect_add(self)
            return {'RUNNING_MODAL'}
        return self.execute(context)

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        prefs = get_prefs(context)
        path = bpy.path.abspath(self.filepath) if self.filepath else (
            preview_path(context, prefs) if prefs is not None else None)
        if path is None:
            self.report({'ERROR'}, "Can't tell where to save preview.glb: the model has no texture files, "
                                   "the .blend file is not saved, and the imported file is unknown")
            return {'CANCELLED'}
        if not path.lower().endswith(".glb"):
            path += ".glb"
        err = export_preview_glb(context, path)
        if err:
            self.report({'ERROR'}, f"preview.glb not saved: {err}")
            return {'CANCELLED'}
        print(f"Saved preview as {path}")
        self.report({'INFO'}, f"Saved preview as {path}")
        return {'FINISHED'}


# --------------------------------------------------------------------------- UI

# the viewport header's icon buttons: small icon, large icon, preview.glb
HEADER_ICONS = ('CAMERA_DATA', 'VIEW_CAMERA', 'MESH_CUBE')


def draw_buttons(layout: bpy.types.UILayout, compact: bool = False) -> None:
    """The buttons: "Small Icon" / "Large Icon", or in the header (compact), icons only for both and
    for preview.glb (their tooltips say what they do and which file they write)."""
    row = layout.row(align=True)
    if compact:
        for size, icon in (('SMALL', HEADER_ICONS[0]), ('LARGE', HEADER_ICONS[1])):
            row.operator(TMRICONS_OT_render_icon.bl_idname, text="", icon=icon).size = size
        row.operator(TMRICONS_OT_export_preview.bl_idname, text="", icon=HEADER_ICONS[2])
        return
    op = row.operator(TMRICONS_OT_render_icon.bl_idname, text="Small Icon", icon='RESTRICT_RENDER_OFF')
    op.size = 'SMALL'
    op = row.operator(TMRICONS_OT_render_icon.bl_idname, text="Large Icon")
    op.size = 'LARGE'


def draw_header(self: bpy.types.Header, context: bpy.types.Context) -> None:
    prefs = get_prefs(context)
    if prefs is None or not prefs.show_header_buttons:
        return
    self.layout.separator()
    draw_buttons(self.layout, compact=True)


def draw_view_menu(self: bpy.types.Menu, context: bpy.types.Context) -> None:
    layout = self.layout
    layout.separator()
    op = layout.operator(TMRICONS_OT_render_icon.bl_idname, text="TMR Small Icon", icon=HEADER_ICONS[0])
    op.size = 'SMALL'
    op = layout.operator(TMRICONS_OT_render_icon.bl_idname, text="TMR Large Icon", icon=HEADER_ICONS[1])
    op.size = 'LARGE'
    layout.operator(TMRICONS_OT_export_preview.bl_idname, text="TMR preview.glb", icon=HEADER_ICONS[2])


class TMRICONS_PT_panel(bpy.types.Panel):
    bl_label = "TMR Icons"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "TMR"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        prefs = get_prefs(context)
        col = layout.column()
        col.scale_y = 1.4
        draw_buttons(col)
        col.operator(TMRICONS_OT_export_preview.bl_idname, icon=HEADER_ICONS[2])
        if prefs is None:
            return
        paths = [icon_path_for(context, prefs, size) for size in ('SMALL', 'LARGE')]
        box = layout.box()
        col = box.column(align=True)
        col.label(text="Saves in:")
        if paths[0]:
            col.label(text=os.path.dirname(paths[0]), icon='FILE_FOLDER')
            for path in paths:
                col.label(text=os.path.basename(path), icon='FILE_IMAGE')
            preview = preview_path(context, prefs)
            if preview and os.path.dirname(preview) != os.path.dirname(paths[0]):
                col.label(text=os.path.dirname(preview), icon='FILE_FOLDER')
            if preview:
                col.label(text=os.path.basename(preview), icon='FILE_3D')
        else:
            col.label(text="(asks where to save: no texture,", icon='QUESTION')
            col.label(text=" unsaved .blend, unknown imported file)")
        col = layout.column(align=True)
        col.prop(prefs, "transparent")
        row = col.row(align=True)
        row.active = not prefs.transparent
        row.prop(prefs, "custom_background", text="Background")
        sub = row.row(align=True)
        sub.active = prefs.custom_background and not prefs.transparent
        sub.prop(prefs, "background_color", text="")
        sub = col.row()
        sub.active = prefs.transparent or prefs.custom_background
        sub.prop(prefs, "keep_glows")
        col.prop(prefs, "fit", text="Fit")
        col.prop(prefs, "antialiasing", text="Anti-Aliasing")
        col.prop(prefs, "file_names", text="Names")
        col.prop(prefs, "show_header_buttons", text="Header Buttons")
        layout.label(text=f"Small {prefs.small_width}x{prefs.small_height}, "
                          f"Large {prefs.large_width}x{prefs.large_height}")


classes = (
    TMRICONS_Preferences,
    TMRICONS_OT_render_icon,
    TMRICONS_OT_export_preview,
    TMRICONS_PT_panel,
)


def register() -> None:
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_HT_header.append(draw_header)
    bpy.types.VIEW3D_MT_view.append(draw_view_menu)


def unregister() -> None:
    bpy.types.VIEW3D_MT_view.remove(draw_view_menu)
    bpy.types.VIEW3D_HT_header.remove(draw_header)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
