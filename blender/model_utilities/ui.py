# SPDX-License-Identifier: GPL-3.0-or-later
"""Model Utilities UI: the 3D Viewport sidebar's "Model Utils" tab, and the Object menu (and Edit Mode
Face menu) > Model Utilities."""

import bpy

from . import frame_range
from .alpha_node_correct import MU_OT_alpha_node_correct
from .edge_shading import MU_OT_harden_edges, MU_OT_soften_edges
from .face_camera import MU_OT_face_camera
from .incandesce import MU_OT_incandesce, incandesce_on
from .merge_vertices import MU_OT_merge_vertices
from .shading import MU_OT_cel_shade, MU_OT_no_shade, MU_OT_restore_shading
from .texture_filtering import MU_OT_filter_textures, MU_OT_unfilter_textures
from .texture_mirroring import MU_OT_mirror_uvs, MU_OT_unmirror_uvs
from .texture_tiling import MU_OT_tile_uvs, MU_OT_untile_uvs
from .transparency_correct import MU_OT_transparency_correct
from .vertex_colors import MU_OT_hide_vertex_colors, MU_OT_show_vertex_colors


# the operators, in the order of the Maya scripts (the order of the Model Utilities menu)
operator_classes = (
    MU_OT_alpha_node_correct,
    MU_OT_transparency_correct,
    MU_OT_unfilter_textures,
    MU_OT_filter_textures,
    MU_OT_mirror_uvs,
    MU_OT_unmirror_uvs,
    MU_OT_tile_uvs,
    MU_OT_untile_uvs,
    MU_OT_show_vertex_colors,
    MU_OT_hide_vertex_colors,
    MU_OT_no_shade,
    MU_OT_incandesce,
    MU_OT_cel_shade,
    MU_OT_restore_shading,
    MU_OT_merge_vertices,
    MU_OT_soften_edges,
    MU_OT_harden_edges,
    MU_OT_face_camera,
)


def draw_buttons(layout: bpy.types.UILayout, context: bpy.types.Context, compact: bool = False) -> None:
    col = layout.column(align=True)
    col.label(text="Transparency")
    col.operator(MU_OT_alpha_node_correct.bl_idname, text="Alpha Node Correct", icon='IMAGE_ALPHA')
    col.operator(MU_OT_transparency_correct.bl_idname, text="Transparency Correct", icon='IMAGE_RGB_ALPHA')

    col = layout.column(align=True)
    col.label(text="Textures")
    row = col.row(align=True)
    row.operator(MU_OT_unfilter_textures.bl_idname, text="Unfilter", icon='TEXTURE')
    row.operator(MU_OT_filter_textures.bl_idname, text="Filter")
    row = col.row(align=True)
    row.operator(MU_OT_mirror_uvs.bl_idname, text="Mirror", icon='MOD_MIRROR')
    row.operator(MU_OT_unmirror_uvs.bl_idname, text="UnMirror")
    row = col.row(align=True)
    row.operator(MU_OT_tile_uvs.bl_idname, text="Tile", icon='TEXTURE_DATA')
    row.operator(MU_OT_untile_uvs.bl_idname, text="UnTile")

    col = layout.column(align=True)
    col.label(text="Vertex Colors")
    row = col.row(align=True)
    row.operator(MU_OT_show_vertex_colors.bl_idname, text="Show", icon='GROUP_VCOL')
    row.operator(MU_OT_hide_vertex_colors.bl_idname, text="Hide")

    col = layout.column(align=True)
    col.label(text="Shading")
    row = col.row(align=True)
    row.operator(MU_OT_no_shade.bl_idname, text="No Shade", icon='LIGHT_SUN')
    row.operator(MU_OT_cel_shade.bl_idname, text="Cel Shade", icon='SHADING_RENDERED')
    col.operator(MU_OT_restore_shading.bl_idname, text="Restore Shading", icon='LOOP_BACK')
    col.operator(MU_OT_incandesce.bl_idname, text="Incandesce (Solid View)", icon='SHADING_SOLID',
                 depress=incandesce_on(context))

    col = layout.column(align=True)
    col.label(text="Mesh")
    col.operator(MU_OT_merge_vertices.bl_idname, text="Merge All Vertices", icon='AUTOMERGE_ON')
    row = col.row(align=True)
    row.operator(MU_OT_soften_edges.bl_idname, text="Soften Edges", icon='MOD_SMOOTH')
    row.operator(MU_OT_harden_edges.bl_idname, text="Harden Edges", icon='MESH_CUBE')

    col = layout.column(align=True)
    col.label(text="Billboards")
    col.operator(MU_OT_face_camera.bl_idname, text="Face Camera Always", icon='CAMERA_DATA')
    if not compact:
        cam = context.scene.camera
        sub = col.row()
        sub.active = False
        if context.mode != 'EDIT_MESH':
            sub.label(text="Edit Mode: select faces first")
        else:
            sub.label(text=f"Camera: {cam.name}" if cam else "No scene camera", icon='NONE' if cam else 'ERROR')


class MU_PT_panel(bpy.types.Panel):
    bl_label = "Model Utilities"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Model Utils"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        row = layout.row()
        row.prop(context.scene, "model_utilities_scope", expand=True)
        draw_buttons(layout, context)
        frame_range.draw_sidebar(layout, context)


class MU_MT_menu(bpy.types.Menu):
    bl_label = "Model Utilities"
    bl_idname = "MU_MT_menu"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        layout.prop(context.scene, "model_utilities_scope", expand=True)
        layout.separator()
        for cls in operator_classes:
            layout.operator(cls.bl_idname)


def draw_menu(self: bpy.types.Menu, context: bpy.types.Context) -> None:
    self.layout.separator()
    self.layout.menu(MU_MT_menu.bl_idname)


classes = (MU_PT_panel, MU_MT_menu)
