# SPDX-License-Identifier: GPL-3.0-or-later
"""Frame range from action: make the timeline's frame range match the length of the current animation.

- Automatically, whenever an object's action changes (picking another action in the Action Editor or
  Shape Key Editor, the glTF add-on's "glTF Animations" panel, NLA tweak mode, scripts...), and when
  animated objects are added (importing a model, appending...). When several objects' actions change
  at once (e.g. a rig made of separate objects, switched to another animation), the range covers them all.
  Can be turned off: Timeline > Playback popover, the Dope Sheet's View menu, the Model Utils sidebar,
  or the add-on's preferences.
- Manually: "Frame Range from Action" (Ctrl+Shift+P, or the View menu of the Timeline / Dope Sheet /
  Graph Editor / NLA, or the Model Utils sidebar): the active object's action; if it has none, that of
  its armature; else the current actions of all the scene's objects.

The scene's frame range is set, or the preview range if it is turned on (since that is then what
playback uses).
"""

from collections.abc import Iterable

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty

from .common import OperatorResult


# --------------------------------------------------------------------------- helpers

def addon_prefs() -> "MU_AddonPreferences | None":
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon is not None else None


def auto_enabled() -> bool:
    prefs = addon_prefs()
    return True if prefs is None else prefs.auto_frame_range


def animated_ids(ob: bpy.types.Object) -> list[bpy.types.ID]:
    """The object, and its shape keys (whose action is the one shown by the Shape Key Editor).
    (Since Blender 5.0, shape key animation is stored in the object's action, as another slot.)"""
    ids: list[bpy.types.ID] = [ob]
    shape_keys = getattr(ob.data, "shape_keys", None) if ob.data is not None else None
    if shape_keys is not None:
        ids.append(shape_keys)
    return ids


def id_action(id_data: bpy.types.ID) -> bpy.types.Action | None:
    anim = id_data.animation_data
    return anim.action if anim is not None else None


def object_action(ob: bpy.types.Object, shape_keys_first: bool = False) -> bpy.types.Action | None:
    """The action of an object or of its shape keys."""
    ids = animated_ids(ob)
    if shape_keys_first:
        ids.reverse()
    for id_data in ids:
        action = id_action(id_data)
        if action is not None:
            return action
    return None


def armature_of(ob: bpy.types.Object) -> bpy.types.Object | None:
    """The armature that deforms or carries the object (Armature modifier, or a parent), or None."""
    for mod in getattr(ob, "modifiers", ()):
        if mod.type == 'ARMATURE' and mod.object is not None:
            return mod.object
    parent = ob.parent
    while parent is not None:
        if parent.type == 'ARMATURE':
            return parent
        parent = parent.parent
    return None


def current_actions(context: bpy.types.Context) -> list[bpy.types.Action]:
    """The action shown in the Action / Shape Key Editor: that of the active object or its shape keys.
    If it has none: that of its armature (the animation of a skinned mesh is on its armature). If there
    is none either: the current actions of all the scene's objects (e.g. a rig made of separate objects)."""
    ob = context.active_object
    if ob is not None:
        space = context.space_data
        shape_keys_first = space is not None and space.type == 'DOPESHEET_EDITOR' and space.ui_mode == 'SHAPEKEY'
        for candidate in (ob, armature_of(ob)):
            action = object_action(candidate, shape_keys_first) if candidate is not None else None
            if action is not None:
                return [action]
    actions: list[bpy.types.Action] = []
    for other in context.view_layer.objects:
        for id_data in animated_ids(other):
            action = id_action(id_data)
            if action is not None and action not in actions:
                actions.append(action)
    return actions


def action_range(action: bpy.types.Action) -> tuple[int, int]:
    start, end = action.frame_range
    start, end = int(round(start)), int(round(end))
    return start, max(start, end)


def actions_range(actions: Iterable[bpy.types.Action]) -> tuple[int, int]:
    """The frames covered by all the actions: (first start, last end)."""
    ranges = [action_range(action) for action in actions]
    return min(r[0] for r in ranges), max(r[1] for r in ranges)


def set_frame_range(scene: bpy.types.Scene, start: int, end: int) -> str:
    """Set the scene range, or the preview range when it's on. Returns which one was set."""
    if scene.use_preview_range:
        attrs, which = ("frame_preview_start", "frame_preview_end"), "preview range"
    else:
        attrs, which = ("frame_start", "frame_end"), "frame range"
    # set them in an order that never has start > end (Blender would push the other one)
    if start > getattr(scene, attrs[1]):
        setattr(scene, attrs[1], end)
        setattr(scene, attrs[0], start)
    else:
        setattr(scene, attrs[0], start)
        setattr(scene, attrs[1], end)
    if not start <= scene.frame_current <= end:
        scene.frame_current = start
    return which


# --------------------------------------------------------------------------- automatic update

# session_uid of an object / its data / shape keys -> session_uid of its action (or None)
_last_actions: dict[int, int | None] = {}


def owners(id_data: bpy.types.ID) -> list[bpy.types.ID]:
    """The IDs whose action is followed, for an ID reported as updated: an object, its data (camera,
    light...) and its shape keys; or shape keys on their own."""
    if isinstance(id_data, bpy.types.Object):
        ids = animated_ids(id_data)
        data = id_data.data
        if data is not None and data not in ids and getattr(data, "animation_data", None) is not None:
            ids.append(data)
        return ids
    if isinstance(id_data, bpy.types.Key):
        return [id_data]
    return []


def remember_all() -> None:
    """Record the current actions of everything, so that only later changes count."""
    _last_actions.clear()
    objects = getattr(bpy.data, "objects", None)   # not available while Blender starts (then load_post does it)
    for ob in objects if objects is not None else ():
        for id_data in owners(ob):
            action = id_action(id_data)
            _last_actions[id_data.session_uid] = action.session_uid if action is not None else None


@persistent
def on_depsgraph_update(scene: bpy.types.Scene, depsgraph: bpy.types.Depsgraph) -> None:
    """Set the frame range when actions changed: only the updated IDs are looked at (an action change
    updates its owner), so that this stays cheap with many objects."""
    if not auto_enabled():
        return
    changed: list[bpy.types.Action] = []
    done: set[int] = set()
    for update in depsgraph.updates:
        for id_data in owners(update.id.original):
            key = id_data.session_uid
            if key in done:
                continue
            done.add(key)
            action = id_action(id_data)
            current = action.session_uid if action is not None else None
            # not seen before: an object added since the file was loaded (imported, appended...)
            previous = _last_actions.get(key)
            _last_actions[key] = current
            if current != previous and action is not None and action not in changed:
                changed.append(action)
    if changed:
        start, end = actions_range(changed)
        # a 1-frame action is most likely one that was just created by inserting a first keyframe
        # (and an empty action has no range): don't collapse the frame range to it
        if end > start:
            set_frame_range(scene, start, end)


@persistent
def on_load_post(*_args: object) -> None:
    remember_all()


# --------------------------------------------------------------------------- operator, preferences, UI

class MU_OT_frame_range_from_action(bpy.types.Operator):
    bl_idname = "model_utilities.frame_range_from_action"
    bl_label = "Frame Range from Action"
    bl_description = ("Set the frame range (or the preview range, when it's on) to the length of the active "
                      "object's current action (or its armature's; or else of all the scene's current actions)")
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        if not current_actions(context):
            cls.poll_message_set("No object has an action")
            return False
        return True

    def execute(self, context: bpy.types.Context) -> OperatorResult:
        actions = current_actions(context)
        start, end = actions_range(actions)
        which = set_frame_range(context.scene, start, end)
        what = f"'{actions[0].name}'" if len(actions) == 1 else f"{len(actions)} actions"
        self.report({'INFO'}, f"{which.capitalize()}: {start} - {end} ({what})")
        return {'FINISHED'}


class MU_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    auto_frame_range: BoolProperty(
        name="Auto Frame Range from Action",
        description="When an object's action changes (e.g. picking another one in the Action Editor, or in the "
                    "glTF Animations panel), or animated objects are imported, set the frame range (or the preview "
                    "range, when it's on) to the length of that action",
        default=True)

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        layout.prop(self, "auto_frame_range")
        layout.label(text="Frame Range from Action, manually: Ctrl+Shift+P, or the View menu of the animation editors")


def draw_toggle(layout: bpy.types.UILayout) -> None:
    prefs = addon_prefs()
    if prefs is not None:
        layout.prop(prefs, "auto_frame_range", text="Auto Frame Range from Action")


def draw_view_menu(self: bpy.types.Menu, context: bpy.types.Context) -> None:
    layout = self.layout
    layout.separator()
    layout.operator(MU_OT_frame_range_from_action.bl_idname, icon='ACTION')
    if self.bl_idname in ("TIME_MT_view", "DOPESHEET_MT_view"):
        draw_toggle(layout)


def draw_playback_popover(self: bpy.types.Panel, context: bpy.types.Context) -> None:
    layout = self.layout
    layout.separator()
    draw_toggle(layout)


def draw_sidebar(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    col = layout.column(align=True)
    col.label(text="Animation")
    col.operator(MU_OT_frame_range_from_action.bl_idname, text="Frame Range from Action", icon='ACTION')
    draw_toggle(col)


VIEW_MENUS = ("TIME_MT_view", "DOPESHEET_MT_view", "GRAPH_MT_view", "NLA_MT_view")
classes = (MU_OT_frame_range_from_action, MU_AddonPreferences)
addon_keymaps: list[tuple[bpy.types.KeyMap, bpy.types.KeyMapItem]] = []


def register() -> None:
    for cls in classes:
        bpy.utils.register_class(cls)
    for name in VIEW_MENUS:
        menu = getattr(bpy.types, name, None)
        if menu is not None:
            menu.append(draw_view_menu)
    if hasattr(bpy.types, "TIME_PT_playback"):
        bpy.types.TIME_PT_playback.append(draw_playback_popover)
    remember_all()
    bpy.app.handlers.depsgraph_update_post.append(on_depsgraph_update)
    bpy.app.handlers.load_post.append(on_load_post)
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig is not None:
        # "Frames" is active in every editor (like Shift+Left/Right to jump to the start/end frame)
        keymap = keyconfig.keymaps.new(name="Frames", space_type='EMPTY', region_type='WINDOW')
        item = keymap.keymap_items.new(MU_OT_frame_range_from_action.bl_idname, 'P', 'PRESS', ctrl=True, shift=True)
        addon_keymaps.append((keymap, item))


def unregister() -> None:
    for keymap, item in addon_keymaps:
        keymap.keymap_items.remove(item)
    addon_keymaps.clear()
    for handlers, func in ((bpy.app.handlers.depsgraph_update_post, on_depsgraph_update),
                           (bpy.app.handlers.load_post, on_load_post)):
        if func in handlers:
            handlers.remove(func)
    if hasattr(bpy.types, "TIME_PT_playback"):
        bpy.types.TIME_PT_playback.remove(draw_playback_popover)
    for name in VIEW_MENUS:
        menu = getattr(bpy.types, name, None)
        if menu is not None:
            menu.remove(draw_view_menu)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    _last_actions.clear()
