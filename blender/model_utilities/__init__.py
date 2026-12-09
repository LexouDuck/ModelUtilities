# SPDX-License-Identifier: GPL-3.0-or-later
"""Model Utilities: one-click fixes for imported / ripped / low-poly models.

Blender port of the Maya shelf scripts in maya/scripts/ (01 to 17).
The two screenshot scripts (18, 19) are covered by the separate "TMR Icons" add-on.

    Maya script                  Blender operator (model_utilities.*), its file, what it does
    01 AlphaNodeCorrect      -> alpha_node_correct    alpha_node_correct.py    texture Alpha -> shader Alpha
    02 TransparencyCorrect   -> transparency_correct  transparency_correct.py  Alpha from a texture's Color -> its Alpha
    03 UnfilterAllTextures   -> unfilter_textures     texture_filtering.py     interpolation: Closest
    04 FilterAllTextures     -> filter_textures       texture_filtering.py     interpolation: Linear
    05 MirrorAllTextureUVs   -> mirror_uvs            texture_mirroring.py     extension: Mirror
    06 UnMirrorAllTextureUVs -> unmirror_uvs          texture_mirroring.py     extension: Mirror -> Repeat
    07 TileAllTextureUVs     -> tile_uvs              texture_tiling.py        extension: Repeat (keeps Mirror)
    08 UnTileAllTextureUVs   -> untile_uvs            texture_tiling.py        extension: Clip
    09 ShowVertexColors      -> show_vertex_colors    vertex_colors.py         multiply color attribute into material
    10 HideVertexColors      -> hide_vertex_colors    vertex_colors.py         bypass that multiply
    11 NoShade               -> no_shade              shading.py               unlit (emission) shading
    12 Incandesce            -> incandesce            incandesce.py            Solid viewport: Flat lighting + Texture
    13 CelShade              -> cel_shade             shading.py               3-step toon ramp (EEVEE)
       (new)                 -> restore_shading       shading.py               undo No Shade / Cel Shade
    14 MergeAllVertices      -> merge_vertices        merge_vertices.py        merge by distance (0.001)
    15 SoftenAllEdges        -> soften_edges          edge_shading.py          smooth shading, no sharp edges
    16 HardenAllEdges        -> harden_edges          edge_shading.py          flat shading
    17 FaceCameraAlways      -> face_camera           face_camera.py           faces -> camera-facing billboards

Shared helpers (scope, shader nodes, operator base classes) are in common.py, the sidebar tab and
menu in ui.py.

Also (frame_range.py): the frame range follows the current action's length, automatically when an action
changes, or with "Frame Range from Action" (Ctrl+Shift+P).

By default the operators affect the whole scene, like the Maya scripts. Set "Affect" to
"Selected" in the sidebar to limit them to the selected objects (and their materials).

UI: 3D Viewport sidebar (N) > "Model Utils" tab, the Object menu > Model Utilities,
and the operator search (F3).
"""

import bpy
from bpy.props import EnumProperty

from . import (
    alpha_node_correct,
    edge_shading,
    face_camera,
    frame_range,
    incandesce,
    merge_vertices,
    shading,
    texture_filtering,
    texture_mirroring,
    texture_tiling,
    transparency_correct,
    ui,
    vertex_colors)


# modules with operators / UI classes to register (frame_range registers its own, with its handlers)
modules = (
    alpha_node_correct,
    transparency_correct,
    texture_filtering,
    texture_mirroring,
    texture_tiling,
    vertex_colors,
    shading,
    incandesce,
    merge_vertices,
    edge_shading,
    face_camera,
    ui)
classes = tuple(cls for module in modules for cls in module.classes)


def register() -> None:
    bpy.types.Scene.model_utilities_scope = EnumProperty(
        name="Affect",
        description="Which objects (and their materials) the Model Utilities buttons change",
        items=[
            ('ALL', "Whole Scene", "Every object in the scene, like the Maya scripts"),
            ('SELECTED', "Selected", "Only the selected objects"),
        ],
        default='ALL')
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_object.append(ui.draw_menu)
    bpy.types.VIEW3D_MT_edit_mesh_faces.append(ui.draw_menu)
    frame_range.register()


def unregister() -> None:
    frame_range.unregister()
    bpy.types.VIEW3D_MT_edit_mesh_faces.remove(ui.draw_menu)
    bpy.types.VIEW3D_MT_object.remove(ui.draw_menu)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.Scene.model_utilities_scope
