# SPDX-License-Identifier: GPL-3.0-or-later
"""Open 3D model files directly in Blender: they are imported into a new, empty scene.

    blender --python blender_open_model.py -- model.glb [more model files...]

install_linux.sh makes this what happens when double-clicking .glb / .gltf / .dae / .obj files.

Any format Blender has an importer for works: the built-in ones (glTF, OBJ, FBX, STL, PLY, USD, Alembic,
SVG, and Collada up to Blender 4.5), and the ones added by add-ons / extensions (e.g. a Collada importer
for Blender 5.0+, which no longer has one built in).
"""

import os
import sys

import bpy


# Remove the startup file's objects (the default cube, camera and light) before importing.
CLEAR_STARTUP_SCENE = True
# Rename the scene after the (first) imported file.
NAME_SCENE_AFTER_FILE = True
# Scene custom property that records the (first) imported file, e.g. for the TMR Icons add-on, which
# saves the icons of models without texture files (like .glb) next to it, named after the scene.
IMPORTED_FROM = "imported_from"

# extension -> importer operators to try, in order (the first one that exists is used)
KNOWN_IMPORTERS = {
    ".glb": ["import_scene.gltf"],
    ".gltf": ["import_scene.gltf"],
    ".obj": ["wm.obj_import", "import_scene.obj"],
    ".fbx": ["import_scene.fbx"],
    ".dae": ["wm.collada_import"],
    ".stl": ["wm.stl_import", "import_mesh.stl"],
    ".ply": ["wm.ply_import", "import_mesh.ply"],
    ".usd": ["wm.usd_import"],
    ".usda": ["wm.usd_import"],
    ".usdc": ["wm.usd_import"],
    ".usdz": ["wm.usd_import"],
    ".abc": ["wm.alembic_import"],
    ".svg": ["import_curve.svg"],
    ".3ds": ["import_scene.max3ds"],
    ".x3d": ["import_scene.x3d"],
    ".wrl": ["import_scene.x3d"],
}
# bundled add-ons that provide an importer, enabled (for this session only) if they were turned off
BUNDLED_ADDONS = {".glb": "io_scene_gltf2", ".gltf": "io_scene_gltf2", ".fbx": "io_scene_fbx"}

HELP = {
    ".dae": "Blender 5.0 removed the built-in Collada (.dae) importer: install a Collada importer "
            "extension (for example AssetKit: github.com/recp/assetkit-blender), or use Blender 4.5.",
}


def files_from_command_line():
    argv = sys.argv
    return [os.path.abspath(a) for a in argv[argv.index("--") + 1:]] if "--" in argv else []


def operator(idname):
    """The bpy.ops operator for an idname like "import_scene.gltf", or None if it doesn't exist."""
    if "_OT_" in idname:   # "IMPORT_SCENE_OT_gltf" form
        module, _, name = idname.partition("_OT_")
        idname = module.lower() + "." + name
    module, _, name = idname.partition(".")
    op = getattr(getattr(bpy.ops, module), name)
    try:
        op.get_rna_type()
    except KeyError:
        return None
    return op


def find_importer(ext):
    """The importer operator for a file extension (".glb"), or None."""
    for idname in KNOWN_IMPORTERS.get(ext, ()):
        if operator(idname) is not None:
            return operator(idname)
    if ext in BUNDLED_ADDONS:
        import addon_utils
        addon_utils.enable(BUNDLED_ADDONS[ext], default_set=False)
        for idname in KNOWN_IMPORTERS[ext]:
            if operator(idname) is not None:
                return operator(idname)
    # add-ons that declare a file handler (drag & drop import) for the extension
    for handler in bpy.types.FileHandler.__subclasses__():
        extensions = getattr(handler, "bl_file_extensions", "").lower().split(";")
        idname = getattr(handler, "bl_import_operator", "")
        if ext in extensions and idname and operator(idname) is not None:
            return operator(idname)
    # any import operator whose file browser filter accepts the extension
    candidates = []
    for module_name in dir(bpy.ops):
        module = getattr(bpy.ops, module_name)
        for name in dir(module):
            try:
                props = getattr(module, name).get_rna_type().properties
            except (KeyError, AttributeError):
                continue
            if "filepath" in props and "filter_glob" in props:
                globs = props["filter_glob"].default.lower().replace(" ", "").split(";")
                if "*" + ext in globs:
                    candidates.append(f"{module_name}.{name}")
    candidates.sort(key=lambda idname: "import" not in idname)
    return operator(candidates[0]) if candidates else None


def view3d_override(window):
    """Context override for the biggest 3D Viewport of a window (or just the window)."""
    areas = [a for a in window.screen.areas if a.type == 'VIEW_3D']
    if not areas:
        return {"window": window, "screen": window.screen}
    area = max(areas, key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return {"window": window, "screen": window.screen, "area": area, "region": region}


def clear_scene():
    bpy.data.batch_remove(list(bpy.data.objects))
    bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=False, do_recursive=True)
    bpy.context.view_layer.update()


def import_files(paths):
    """Import the files; returns (imported objects, imported files, error messages)."""
    errors, imported, imported_files = [], [], []
    for path in paths:
        name = os.path.basename(path)
        ext = os.path.splitext(path)[1].lower()
        if not os.path.isfile(path):
            errors.append(f"{name}: file not found")
            continue
        importer = find_importer(ext)
        if importer is None:
            errors.append(f"{name}: no importer for {ext} files. " + HELP.get(ext, "Is the importer add-on enabled?"))
            continue
        before = set(bpy.data.objects)
        try:
            result = importer('EXEC_DEFAULT', filepath=path)
        except (RuntimeError, TypeError) as error:
            errors.append(f"{name}: import failed: {error}")
            continue
        if 'FINISHED' not in result:
            errors.append(f"{name}: import was cancelled")
            continue
        imported += [ob for ob in bpy.data.objects if ob not in before]
        imported_files.append(path)
    return imported, imported_files, errors


def frame_imported(imported):
    view_layer = bpy.context.view_layer
    for ob in view_layer.objects:
        if ob is not None:
            ob.select_set(ob in imported)
    if imported:
        view_layer.objects.active = next((ob for ob in imported if ob.select_get()), None)
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            region = next(r for r in area.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(window=window, area=area, region=region):
                if imported:
                    bpy.ops.view3d.view_selected()
                else:
                    bpy.ops.view3d.view_all()


def show_errors(window, errors):
    def draw(menu, _context):
        for line in errors:
            menu.layout.label(text=line)
    with bpy.context.temp_override(window=window, screen=window.screen):
        bpy.context.window_manager.popup_menu(draw, title="Could not open some files", icon='ERROR')


def open_files(paths, window):
    if CLEAR_STARTUP_SCENE:
        clear_scene()
    imported, imported_files, errors = import_files(paths)
    if imported_files:
        bpy.context.scene[IMPORTED_FROM] = imported_files[0]
        if NAME_SCENE_AFTER_FILE:
            bpy.context.scene.name = os.path.splitext(os.path.basename(imported_files[0]))[0]
    for line in errors:
        print("blender_open_model:", line, file=sys.stderr)
    if window is not None:
        frame_imported(imported)
        if errors and not bpy.app.background:
            show_errors(window, errors)
    return imported, errors


def main(paths):
    windows = bpy.context.window_manager.windows
    if not windows:   # background mode
        return open_files(paths, None)
    # timers run without a window in the context: give them the main window (and its 3D Viewport)
    with bpy.context.temp_override(**view3d_override(windows[0])):
        return open_files(paths, windows[0])


def run_when_ready():
    main(files_from_command_line())
    return None   # don't repeat the timer


if files_from_command_line():
    if bpy.app.background:
        main(files_from_command_line())
    else:
        # wait until Blender's window is ready
        bpy.app.timers.register(run_when_ready, first_interval=0.0)
