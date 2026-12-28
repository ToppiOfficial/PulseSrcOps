import bpy, math, os, re as _re
from bpy.types import Operator, MeshLoopColorLayer, LoopColors
from bpy.props import FloatProperty, BoolProperty, IntProperty, EnumProperty, StringProperty, FloatVectorProperty
from ..utils import (get_id, get_armature, is_mesh, is_armature, vertex_maps, vertex_float_maps,
                     get_bone_exportname, getFileExt, get_valid_vertexanimation_object, sanitize_string_for_delta,
                     get_addon_prefs)
from .. import procbones_sim as _procbones_sim
from .helpers import _guess_flex_group


SMD_OT_CreateVertexMap_idname : str = "smd.vertex_map_create_"
SMD_OT_SelectVertexMap_idname : str = "smd.vertex_map_select_"
SMD_OT_RemoveVertexMap_idname : str = "smd.vertex_map_remove_"

# All bone.vs properties that define a jigglebone; shared by the copy operators.
_JIGGLE_PROPS : tuple = (
    'bone_is_jigglebone',
    'jiggle_flex_type',
    'jiggle_base_type',
    'use_bone_length_for_jigglebone_length',
    'jiggle_length',
    'jiggle_tip_mass',
    'jiggle_yaw_stiffness',
    'jiggle_yaw_damping',
    'jiggle_pitch_stiffness',
    'jiggle_pitch_damping',
    'jiggle_allow_length_flex',
    'jiggle_along_stiffness',
    'jiggle_along_damping',
    'jiggle_has_angle_constraint',
    'jiggle_has_yaw_constraint',
    'jiggle_has_pitch_constraint',
    'jiggle_angle_constraint',
    'jiggle_yaw_constraint_min',
    'jiggle_yaw_constraint_max',
    'jiggle_yaw_friction',
    'jiggle_pitch_constraint_min',
    'jiggle_pitch_constraint_max',
    'jiggle_pitch_friction',
    'jiggle_base_stiffness',
    'jiggle_base_damping',
    'jiggle_base_mass',
    'jiggle_has_left_constraint',
    'jiggle_has_up_constraint',
    'jiggle_has_forward_constraint',
    'jiggle_left_constraint_min',
    'jiggle_left_constraint_max',
    'jiggle_left_friction',
    'jiggle_up_constraint_min',
    'jiggle_up_constraint_max',
    'jiggle_up_friction',
    'jiggle_forward_constraint_min',
    'jiggle_forward_constraint_max',
    'jiggle_forward_friction',
    'jiggle_impact_speed',
    'jiggle_impact_angle',
    'jiggle_damping_rate',
    'jiggle_frequency',
    'jiggle_amplitude',
)

for map_name in vertex_maps:

    class SelectVertexColorMap(Operator):
        bl_idname = SMD_OT_SelectVertexMap_idname + map_name
        bl_label = get_id("vertmap_select")
        bl_description = get_id("vertmap_select")
        bl_options = {'INTERNAL'}
        vertex_map = map_name

        @classmethod
        def poll(cls, context) -> bool:
            if not is_mesh(context.object):
                return False
            vc_loop : MeshLoopColorLayer | None = context.object.data.vertex_colors.get(cls.vertex_map)
            return bool(vc_loop and not vc_loop.active)

        def execute(self, context) -> set:
            context.object.data.vertex_colors[self.vertex_map].active = True
            return {'FINISHED'}

    class CreateVertexColorMap(Operator):
        bl_idname = SMD_OT_CreateVertexMap_idname + map_name
        bl_label = get_id("vertmap_create")
        bl_description = get_id("vertmap_create")
        bl_options = {'INTERNAL'}
        vertex_map = map_name

        @classmethod
        def poll(cls, context) -> bool:
            return bool(is_mesh(context.object) and cls.vertex_map not in context.object.data.vertex_colors)

        def execute(self, context) -> set:
            vc : MeshLoopColorLayer = context.object.data.vertex_colors.new(name=self.vertex_map)
            vc.data.foreach_set("color", [1.0] * len(vc.data) * 4)
            SelectVertexColorMap.execute(self, context)
            return {'FINISHED'}

    class RemoveVertexColorMap(Operator):
        bl_idname = SMD_OT_RemoveVertexMap_idname + map_name
        bl_label = get_id("vertmap_remove")
        bl_description = get_id("vertmap_remove")
        bl_options = {'INTERNAL'}
        vertex_map = map_name

        @classmethod
        def poll(cls, context) -> bool:
            return bool(is_mesh(context.object) and cls.vertex_map in context.object.data.vertex_colors)

        def execute(self, context) -> set:
            vcs : LoopColors  = context.object.data.vertex_colors
            vcs.remove(vcs[self.vertex_map])
            return {'FINISHED'}

    bpy.utils.register_class(SelectVertexColorMap)
    bpy.utils.register_class(CreateVertexColorMap)
    bpy.utils.register_class(RemoveVertexColorMap)


SMD_OT_CreateVertexFloatMap_idname : str = "smd.vertex_float_map_create_"
SMD_OT_SelectVertexFloatMap_idname : str = "smd.vertex_float_map_select_"
SMD_OT_RemoveVertexFloatMap_idname : str = "smd.vertex_float_map_remove_"

for map_name in vertex_float_maps:

    class SelectVertexFloatMap(Operator):
        bl_idname = SMD_OT_SelectVertexFloatMap_idname + map_name
        bl_label = get_id("vertmap_select")
        bl_description = get_id("vertmap_select")
        bl_options = {'INTERNAL'}
        vertex_map = map_name

        @classmethod
        def poll(cls, context) -> bool:
            vg_loop = context.object.vertex_groups.get(cls.vertex_map)
            return bool(vg_loop and not context.object.vertex_groups.active == vg_loop)

        def execute(self, context) -> set:
            context.object.vertex_groups.active_index = context.object.vertex_groups[self.vertex_map].index
            return {'FINISHED'}

    class CreateVertexFloatMap(Operator):
        bl_idname = SMD_OT_CreateVertexFloatMap_idname + map_name
        bl_label = get_id("vertmap_create")
        bl_description = get_id("vertmap_create")
        bl_options = {'INTERNAL'}
        vertex_map = map_name

        @classmethod
        def poll(cls, context) -> bool:
            return bool(context.object and context.object.type == 'MESH' and cls.vertex_map not in context.object.vertex_groups)

        def execute(self, context) -> set:
            vc = context.object.vertex_groups.new(name=self.vertex_map)

            found : bool = False
            for remap in context.object.vs.vertex_map_remaps:
                if remap.group == map_name:
                    found = True
                    break

            if not found:
                remap = context.object.vs.vertex_map_remaps.add()
                remap.group = map_name
                remap.min : float = 0.0
                remap.max : float = 1.0

            SelectVertexFloatMap.execute(self, context)
            return {'FINISHED'}

    class RemoveVertexFloatMap(Operator):
        bl_idname = SMD_OT_RemoveVertexFloatMap_idname + map_name
        bl_label = get_id("vertmap_remove")
        bl_description = get_id("vertmap_remove")
        bl_options = {'INTERNAL'}
        vertex_map = map_name

        @classmethod
        def poll(cls, context) -> bool:
            return bool(context.object and context.object.type == 'MESH' and cls.vertex_map in context.object.vertex_groups)

        def execute(self, context) -> set:
            vgs = context.object.vertex_groups
            vgs.remove(vgs[self.vertex_map])
            return {'FINISHED'}

    bpy.utils.register_class(SelectVertexFloatMap)
    bpy.utils.register_class(CreateVertexFloatMap)
    bpy.utils.register_class(RemoveVertexFloatMap)


class SMD_OT_AddFlexController(Operator):
    bl_idname = "smd.add_flexcontroller"
    bl_label = "Add Flex Controller"
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        ob  = context.object

        new_item = ob.vs.dme_flexcontrollers.add()
        ob.vs.dme_flexcontrollers_index = len(ob.vs.dme_flexcontrollers) - 1

        if hasattr(ob.data, 'shape_keys') and ob.active_shape_key_index is not None and ob.active_shape_key_index > 0:
            new_item.shapekey = ob.data.shape_keys.key_blocks[ob.active_shape_key_index].name
            new_item.raw_delta_name = new_item.shapekey
            new_item.controller_name = new_item.shapekey  # sanitised by the property's update callback
            new_item.flexgroup = _guess_flex_group(new_item.shapekey)
        else:
            new_item.shapekey = ""

        return {'FINISHED'}


class SMD_OT_AddAllFlexControllers(Operator):
    bl_idname = "smd.add_all_flexcontrollers"
    bl_label = "Add All Flex Controllers"
    bl_options = {'INTERNAL', 'UNDO'}

    mode: EnumProperty(
        name="Add Mode",
        items=[
            ('ALL', "Add All", "Add all shape keys, replacing existing entries"),
            ('MISSING', "Add Missing", "Only add shape keys not already in the list"),
        ],
        default='MISSING',
    )

    auto_name: BoolProperty(
        name="Auto Name Controllers",
        description=get_id("op_flex_auto_name_tip"),
        default=True,
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context) -> set:
        ob = context.object

        if not hasattr(ob.data, 'shape_keys') or ob.data.shape_keys is None:
            self.report({'WARNING'}, "No shape keys found on active object")
            return {'CANCELLED'}

        key_blocks = ob.data.shape_keys.key_blocks
        existing = {item.shapekey for item in ob.vs.dme_flexcontrollers}

        added = 0
        for key in key_blocks[1:]:  # skip Basis
            if self.mode == 'MISSING' and key.name in existing:
                continue
            new_item = ob.vs.dme_flexcontrollers.add()
            new_item.shapekey = key.name
            new_item.raw_delta_name = key.name
            if self.auto_name:
                new_item.controller_name = key.name  # sanitised by the property's update callback
                new_item.flexgroup = _guess_flex_group(key.name)
            added += 1

        if added:
            ob.vs.dme_flexcontrollers_index = len(ob.vs.dme_flexcontrollers) - 1

        self.report({'INFO'}, f"Added {added} flex controller(s)")
        return {'FINISHED'}


class SMD_OT_ImportFlexControllersFromText(Operator):
    bl_idname = "smd.import_flex_from_text"
    bl_label = "Import from Text Block"
    bl_description = get_id("op_import_flex_text_tip")
    bl_options = {'INTERNAL', 'UNDO'}

    text_block: StringProperty(name="Text Block", description=get_id("op_import_flex_text_block_tip"))

    @classmethod
    def poll(cls, context) -> bool:
        return bool(context.object and hasattr(context.object, "vs")
                    and hasattr(context.object.vs, "dme_flexcontrollers") and len(bpy.data.texts))

    def invoke(self, context, event):
        # Prefill with the text block shown in an open Text Editor, if any.
        if not self.text_block:
            for area in context.screen.areas:
                if area.type == 'TEXT_EDITOR' and area.spaces.active.text:
                    self.text_block = area.spaces.active.text.name
                    break
            if not self.text_block and len(bpy.data.texts) == 1:
                self.text_block = bpy.data.texts[0].name
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop_search(self, "text_block", bpy.data, "texts", text="")

    def execute(self, context) -> set:
        from ..imports.flexdata import parse_flex_text, apply_flex_text_to_object

        text = bpy.data.texts.get(self.text_block)
        if not text:
            self.report({'ERROR'}, "Select a text block to import from")
            return {'CANCELLED'}

        parsed = parse_flex_text(text.as_string())
        n_controllers, n_rules = apply_flex_text_to_object(context.object, parsed)

        if context.object.vs.dme_flexcontrollers:
            context.object.vs.dme_flexcontrollers_index = len(context.object.vs.dme_flexcontrollers) - 1

        if not n_controllers and not n_rules:
            self.report({'WARNING'}, "No flex controllers or rules found in the text block")
            return {'CANCELLED'}

        self.report({'INFO'}, f"Imported {n_controllers} controller(s), {n_rules} rule(s)")
        return {'FINISHED'}


class SMD_OT_ExportFlexControllersToText(Operator):
    bl_idname = "smd.export_flex_to_text"
    bl_label = "Export to Text Block"
    bl_description = get_id("op_export_flex_text_tip")
    bl_options = {'INTERNAL', 'UNDO'}

    text_block: StringProperty(name="Text Block", description=get_id("op_export_flex_text_block_tip"))

    @classmethod
    def poll(cls, context) -> bool:
        ob = context.object
        return bool(ob and hasattr(ob, "vs")
                    and (len(ob.vs.dme_flexcontrollers) or len(ob.vs.dme_flex_rules)))

    def invoke(self, context, event):
        if not self.text_block:
            for area in context.screen.areas:
                if area.type == 'TEXT_EDITOR' and area.spaces.active.text:
                    self.text_block = area.spaces.active.text.name
                    break
            if not self.text_block:
                self.text_block = f"flex_{context.object.name}.txt"
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop_search(self, "text_block", bpy.data, "texts", text="")

    def execute(self, context) -> set:
        from ..imports.flexdata import serialize_flex_text

        ob = context.object
        name = self.text_block.strip() or f"flex_{ob.name}.txt"

        body, n_uneditable = serialize_flex_text(ob)

        text = bpy.data.texts.get(name)
        if not text:
            text = bpy.data.texts.new(name)
        text.clear()
        text.write(body)
        # Fake user so Blender keeps the block after the flex data is cleared from the UI.
        text.use_fake_user = True

        # Move the data into the text block: clear the UI collections (delta overrides stay).
        ob.vs.dme_flexcontrollers.clear()
        ob.vs.dme_flexcontrollers_index = 0
        ob.vs.dme_flex_rules.clear()
        ob.vs.dme_flex_rules_index = 0

        if n_uneditable:
            self.report({'WARNING'}, f"Exported to '{text.name}'; {n_uneditable} rule(s) written as comments and won't re-import")
        else:
            self.report({'INFO'}, f"Exported flex data to '{text.name}'")
        return {'FINISHED'}


class SMD_OT_RemoveFlexController(Operator):
    bl_idname = "smd.remove_flexcontroller"
    bl_label = "Remove Flex Controller"
    bl_options = {'INTERNAL', 'UNDO'}

    @classmethod
    def poll(cls, context) -> bool:
        return bool(len(context.object.vs.dme_flexcontrollers) > 0)

    def execute(self, context) -> set:
        context.object.vs.dme_flexcontrollers.remove(context.object.vs.dme_flexcontrollers_index)
        context.object.vs.dme_flexcontrollers_index = min(max(0, context.object.vs.dme_flexcontrollers_index - 1),
                                                 len(context.object.vs.dme_flexcontrollers) - 1)
        return {'FINISHED'}


class SMD_OT_MoveFlexController(Operator):
    bl_idname = "smd.move_flexcontroller"
    bl_label = "Move Flex Controller"
    bl_options = {'INTERNAL', 'UNDO'}

    direction: EnumProperty(items=[('UP', "Up", ""), ('DOWN', "Down", "")])

    def execute(self, context) -> set:
        ob = context.object
        controllers = ob.vs.dme_flexcontrollers
        index = ob.vs.dme_flexcontrollers_index

        if self.direction == 'UP' and index > 0:
            controllers.move(index, index - 1)
            ob.vs.dme_flexcontrollers_index -= 1
        elif self.direction == 'DOWN' and index < len(controllers) - 1:
            controllers.move(index, index + 1)
            ob.vs.dme_flexcontrollers_index += 1

        return {'FINISHED'}


class SMD_OT_CombineStereoFlexControllers(Operator):
    bl_idname = "smd.combine_stereo_flexcontrollers"
    bl_label = "Combine L/R into Stereo"
    bl_description = get_id("op_combine_stereo_tip")
    bl_options = {'INTERNAL', 'UNDO'}

    @classmethod
    def poll(cls, context) -> bool:
        return bool(context.object and hasattr(context.object, "vs")
                    and len(context.object.vs.dme_flexcontrollers) > 0)

    def execute(self, context) -> set:
        ob = context.object
        controllers = ob.vs.dme_flexcontrollers

        # Map controller_name -> index for sibling lookup. Names are already lowercased
        # and sanitized by update_sanitize_name, so prefixes are reliably "left_"/"right_".
        by_name = {fc.controller_name: i for i, fc in enumerate(controllers) if fc.controller_name}

        to_remove = []   # indices of the redundant "left_" entries
        merged = 0
        for i, fc in enumerate(controllers):
            name = fc.controller_name
            if not name or not name.startswith("right_"):
                continue
            base = name[len("right_"):]
            if not base:
                continue
            left_idx = by_name.get("left_" + base)
            if left_idx is None or left_idx == i:
                continue
            # Promote the right_ entry to the base-named stereo controller; the left_
            # entry is dropped. Shape key references are left untouched (no rename).
            fc.controller_name = base
            fc.stereo = True
            to_remove.append(left_idx)
            merged += 1

        # Remove the redundant left_ entries from the end so earlier indices stay valid.
        for idx in sorted(set(to_remove), reverse=True):
            controllers.remove(idx)

        if controllers:
            ob.vs.dme_flexcontrollers_index = min(ob.vs.dme_flexcontrollers_index, len(controllers) - 1)

        if not merged:
            self.report({'WARNING'}, "No left_/right_ controller pairs found to combine")
            return {'CANCELLED'}

        self.report({'INFO'}, f"Combined {merged} L/R pair(s) into stereo controllers")
        return {'FINISHED'}


class SMD_OT_AutoAssignFlexGroups(Operator):
    bl_idname = "smd.auto_assign_flexgroups"
    bl_label = "Auto Assign Flex Groups"
    bl_description = "Automatically categorize flex controllers based on keywords"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context) -> bool:
        return bool(context.object and
                hasattr(context.object, "vs") and
                len(context.object.vs.dme_flexcontrollers) > 0)

    def execute(self, context) -> set:
        ob = context.object
        controllers = ob.vs.dme_flexcontrollers

        mapping = [
            ('EYELID', ['lid', 'blink', 'wink']),
            ('EYES', ['eye']),
            ('BROW', ['brow']),
            ('MOUTH', ['mouth', 'phoneme', 'smile', 'frown', 'jaw', 'lip', 'tongue']),
            ('CHEEK', ['cheek', 'puff']),
        ]

        assigned_count = 0

        for item in controllers:
            search_name = ""
            if item.controller_name:
                search_name = item.controller_name.lower()
            elif hasattr(item, 'raw_delta_name') and item.raw_delta_name:
                search_name = item.raw_delta_name.lower()
            elif hasattr(item, 'shapekey') and item.shapekey:
                search_name = item.shapekey.lower()

            if not search_name:
                continue

            for group_id, keywords in mapping:
                if any(kw in search_name for kw in keywords):
                    item.flexgroup = group_id
                    assigned_count += 1
                    break

        self.report({'INFO'}, f"Categorized {assigned_count} controllers")
        return {'FINISHED'}


def _copy_flex_data(src_vs, tvs, target, controllers=True, rules=True, overrides=True) -> list:
    """Copy DME flex data between two object property groups. Returns shape keys the target lacks."""
    missing_keys = []

    if controllers:
        tvs.dme_flexcontrollers.clear()
        for src in src_vs.dme_flexcontrollers:
            dst = tvs.dme_flexcontrollers.add()
            dst.controller_name = src.controller_name
            dst.raw_delta_name  = src.raw_delta_name
            dst.shapekey        = src.shapekey
            dst.eyelid          = src.eyelid
            dst.stereo          = src.stereo
            dst.flexgroup       = src.flexgroup
            dst.flexgroup_custom = src.flexgroup_custom
            dst.flex_min        = src.flex_min
            dst.flex_max        = src.flex_max

            if src.shapekey:
                keys = getattr(getattr(target.data, "shape_keys", None), "key_blocks", None)
                if not keys or src.shapekey not in keys:
                    missing_keys.append(src.shapekey)

    if rules:
        tvs.dme_flex_rules.clear()
        for src in src_vs.dme_flex_rules:
            dst = tvs.dme_flex_rules.add()
            dst.rule_type       = src.rule_type
            dst.name            = src.name
            dst.expression      = src.expression
            dst.components      = src.components
            dst.dominator_names = src.dominator_names
            dst.suppressed_names = src.suppressed_names

    if overrides:
        tvs.dme_delta_overrides.clear()
        for src in src_vs.dme_delta_overrides:
            dst = tvs.dme_delta_overrides.add()
            dst.shapekey   = src.shapekey
            dst.delta_name = src.delta_name
            dst.split_lr   = src.split_lr

    return missing_keys


class SMD_OT_CopyFlexControllers(Operator):
    bl_idname = "smd.copy_flexcontrollers"
    bl_label = "Copy Flex Data to Selected"
    bl_description = "Copy flex controllers, rules, and delta overrides from the active object to other selected mesh objects"
    bl_options = {'REGISTER', 'UNDO'}

    copy_flexcontrollers: BoolProperty(name="Flex Controllers", default=True)
    copy_flex_rules: BoolProperty(name="Flex Rules", default=True)
    copy_delta_overrides: BoolProperty(name="Delta Overrides", default=True)

    @classmethod
    def poll(cls, context) -> bool:
        ob = context.active_object
        if not (ob and hasattr(ob, "vs") and len(context.selected_objects) > 1):
            return False
        vs = ob.vs
        return bool(vs.dme_flexcontrollers or vs.dme_flex_rules or vs.dme_delta_overrides)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context) -> set:
        active_ob = context.active_object
        targets = [ob for ob in context.selected_objects if ob != active_ob]

        for target in targets:
            missing_keys = _copy_flex_data(active_ob.vs, target.vs, target,
                                           self.copy_flexcontrollers, self.copy_flex_rules,
                                           self.copy_delta_overrides)
            if missing_keys:
                self.report({'WARNING'}, f"'{target.name}' is missing shape keys: {', '.join(missing_keys)}")

        self.report({'INFO'}, f"Copied data to {len(targets)} object(s)")
        return {'FINISHED'}


def _blend_object_names(blend_path) -> list:
    try:
        with bpy.data.libraries.load(blend_path) as (data_from, _):
            return sorted(data_from.objects)
    except Exception:
        return []


# ID collections an appended object can pull in as dependencies.
_APPEND_DEP_COLLS = ('objects', 'meshes', 'armatures', 'curves', 'materials',
                     'images', 'textures', 'node_groups', 'actions', 'shape_keys',
                     'brushes', 'palettes', 'collections', 'libraries')


def _snapshot_ids() -> set:
    ids = set()
    for name in _APPEND_DEP_COLLS:
        ids.update(id.as_pointer() for id in getattr(bpy.data, name))
    return ids


def _purge_new_orphans(before: set):
    # Remove datablocks the append introduced once they drop to zero users.
    # Loop because removing a user (the object) orphans its data in turn.
    while True:
        removed = False
        for name in _APPEND_DEP_COLLS:
            coll = getattr(bpy.data, name)
            for id in list(coll):
                if id.as_pointer() in before:
                    continue
                # Asset marking and fake users each hold a reference that would
                # otherwise keep the datablock (and its Asset Browser entry) alive.
                if id.asset_data:
                    id.asset_clear()
                id.use_fake_user = False
                if id.users == 0:
                    coll.remove(id)
                    removed = True
        if not removed:
            break


class SMD_OT_CopyFlexFromBlend(Operator):
    bl_idname = "smd.copy_flexcontrollers_from_blend"
    bl_label = "Copy Flex Data from .blend"
    bl_description = "Pick an object in another .blend file and copy its flex controllers, rules and delta overrides onto the active object"
    bl_options = {'REGISTER', 'UNDO'}

    filepath: StringProperty(subtype='FILE_PATH')
    filter_blender: BoolProperty(default=True, options={'HIDDEN'})
    filter_folder: BoolProperty(default=True, options={'HIDDEN'})
    # Set once the .blend is chosen; switches invoke() to the object picker.
    pick: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    object_name: StringProperty(name="Object",
                                search=lambda self, context, edit_text: _blend_object_names(self.filepath))
    copy_flexcontrollers: BoolProperty(name="Flex Controllers", default=True)
    copy_flex_rules: BoolProperty(name="Flex Rules", default=True)
    copy_delta_overrides: BoolProperty(name="Delta Overrides", default=True)

    @classmethod
    def poll(cls, context) -> bool:
        return bool(context.active_object and hasattr(context.active_object, "vs"))

    def invoke(self, context, event):
        if self.pick:
            return context.window_manager.invoke_props_dialog(self, width=350)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        layout = self.layout
        layout.label(text=os.path.basename(self.filepath))
        layout.prop(self, "object_name", icon='OBJECT_DATA')
        layout.prop(self, "copy_flexcontrollers")
        layout.prop(self, "copy_flex_rules")
        layout.prop(self, "copy_delta_overrides")

    def execute(self, context) -> set:
        if not self.filepath.lower().endswith(".blend"):
            self.report({'ERROR'}, "Select a .blend file")
            return {'CANCELLED'}

        if not self.pick:
            bpy.ops.smd.copy_flexcontrollers_from_blend('INVOKE_DEFAULT', filepath=self.filepath, pick=True)
            return {'FINISHED'}

        if not self.object_name:
            self.report({'ERROR'}, "No object chosen")
            return {'CANCELLED'}

        before_ids = _snapshot_ids()
        try:
            with bpy.data.libraries.load(self.filepath, link=False) as (data_from, data_to):
                if self.object_name not in data_from.objects:
                    self.report({'ERROR'}, f"'{self.object_name}' not found in {os.path.basename(self.filepath)}")
                    return {'CANCELLED'}
                data_to.objects = [self.object_name]
        except Exception as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}

        src_ob = data_to.objects[0]
        target = context.active_object
        try:
            missing_keys = _copy_flex_data(src_ob.vs, target.vs, target,
                                           self.copy_flexcontrollers, self.copy_flex_rules,
                                           self.copy_delta_overrides)
        finally:
            bpy.data.objects.remove(src_ob)
            _purge_new_orphans(before_ids)

        if missing_keys:
            self.report({'WARNING'}, f"'{target.name}' is missing shape keys: {', '.join(missing_keys)}")
        else:
            self.report({'INFO'}, f"Copied flex data from '{self.object_name}'")
        return {'FINISHED'}


class SMD_OT_SortFlexControllers(Operator):
    bl_idname = "smd.sort_flexcontrollers"
    bl_label = "Sort Flex Controllers"
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        ob = context.object
        controllers = ob.vs.dme_flexcontrollers

        def sort_key(fc):
            name = fc.controller_name.strip() if fc.controller_name and fc.controller_name.strip() else None
            delta = fc.raw_delta_name.strip() if fc.raw_delta_name and fc.raw_delta_name.strip() else None
            return (name or delta or fc.shapekey or "").lower()

        sorted_controllers = sorted(controllers, key=sort_key)

        temp = [(fc.controller_name, fc.shapekey, fc.raw_delta_name, fc.stereo, fc.eyelid) for fc in sorted_controllers]

        controllers.clear()
        for controller_name, shapekey, raw_delta_name, stereo, eyelid in temp:
            item = controllers.add()
            item.controller_name = controller_name
            item.shapekey = shapekey
            item.raw_delta_name = raw_delta_name
            item.stereo = stereo
            item.eyelid = eyelid

        ob.vs.dme_flexcontrollers_index = 0
        return {'FINISHED'}


class SMD_OT_PreviewFlexController(Operator):
    bl_idname= "dme.preview_flexcontroller"
    bl_label= "Preview Flex Controller"
    bl_options: set = {'INTERNAL', 'UNDO'}

    reset_others: BoolProperty(
        name="Reset Others",
        description="Reset all other shape keys to 0",
        default=True
    )

    @classmethod
    def poll(cls, context) -> bool:
        ob = context.object
        return bool(ob and ob.type == 'MESH' and ob.data.shape_keys and len(ob.vs.dme_flexcontrollers) > 0)

    def execute(self, context) -> set:
        ob = context.object
        shape_keys = ob.data.shape_keys
        current_index = ob.vs.dme_flexcontrollers_index

        if current_index >= len(ob.vs.dme_flexcontrollers):
            return {'CANCELLED'}

        current_flex = ob.vs.dme_flexcontrollers[current_index]
        target_shapekey_name = current_flex.shapekey

        for i, key_block in enumerate(shape_keys.key_blocks):
            if i == 0:
                continue
            if key_block.name == target_shapekey_name:
                ob.active_shape_key_index = i
                key_block.value = 1.0
            elif self.reset_others:
                key_block.value = 0.0

        return {'FINISHED'}


class SMD_OT_AddFlexRule(Operator):
    bl_idname = "smd.add_flex_rule"
    bl_label = "Add Flex Rule"
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        ob = context.object
        new_item = ob.vs.dme_flex_rules.add()
        ob.vs.dme_flex_rules_index = len(ob.vs.dme_flex_rules) - 1
        new_item.rule_type = 'EXPRESSION'
        if ob.data and hasattr(ob.data, 'shape_keys') and ob.data.shape_keys and ob.active_shape_key_index > 0:
            new_item.name = ob.data.shape_keys.key_blocks[ob.active_shape_key_index].name
        return {'FINISHED'}


class SMD_OT_RemoveFlexRule(Operator):
    bl_idname = "smd.remove_flex_rule"
    bl_label = "Remove Flex Rule"
    bl_options = {'INTERNAL', 'UNDO'}

    @classmethod
    def poll(cls, context) -> bool:
        return bool(context.object and len(context.object.vs.dme_flex_rules) > 0)

    def execute(self, context) -> set:
        ob = context.object
        ob.vs.dme_flex_rules.remove(ob.vs.dme_flex_rules_index)
        ob.vs.dme_flex_rules_index = min(
            max(0, ob.vs.dme_flex_rules_index - 1),
            len(ob.vs.dme_flex_rules) - 1
        )
        return {'FINISHED'}


class SMD_OT_MoveFlexRule(Operator):
    bl_idname = "smd.move_flex_rule"
    bl_label = "Move Flex Rule"
    bl_options = {'INTERNAL', 'UNDO'}

    direction: EnumProperty(items=[('UP', "Up", ""), ('DOWN', "Down", "")])

    def execute(self, context) -> set:
        ob = context.object
        rules = ob.vs.dme_flex_rules
        index = ob.vs.dme_flex_rules_index
        if self.direction == 'UP' and index > 0:
            rules.move(index, index - 1)
            ob.vs.dme_flex_rules_index -= 1
        elif self.direction == 'DOWN' and index < len(rules) - 1:
            rules.move(index, index + 1)
            ob.vs.dme_flex_rules_index += 1
        return {'FINISHED'}


# (collection, index prop, {field enum id: attribute name}) per DME list target
_DME_TARGETS = {
    'CONTROLLERS': ('dme_flexcontrollers', 'dme_flexcontrollers_index',
                    {'NAME': 'controller_name', 'SHAPEKEY': 'shapekey'}),
    'RULES':       ('dme_flex_rules', 'dme_flex_rules_index',
                    {'NAME': 'name', 'EXPRESSION': 'expression', 'COMPONENTS': 'components',
                     'DOMINATORS': 'dominator_names', 'SUPPRESSED': 'suppressed_names'}),
    'OVERRIDES':   ('dme_delta_overrides', 'dme_delta_overrides_index',
                    {'SHAPEKEY': 'shapekey', 'DELTA_NAME': 'delta_name'}),
}

_DME_TARGET_ITEMS = [
    ('CONTROLLERS', "Flex Controllers", "Flex controller entries"),
    ('RULES',       "Flex Rules",       "Flex rule entries"),
    ('OVERRIDES',   "Delta Overrides",  "Delta name override entries"),
]

_DME_FIELD_ITEMS = [
    ('NAME',       "Name",                 "Controller / rule name fields"),
    ('SHAPEKEY',   "Shape Key",            "Shape key fields"),
    ('EXPRESSION', "Expression",           "Rule expression fields"),
    ('COMPONENTS', "Corrective Components","Rule corrective component fields"),
    ('DOMINATORS', "Dominators",           "Rule dominator name fields"),
    ('SUPPRESSED', "Suppressed",           "Rule suppressed name fields"),
    ('DELTA_NAME', "Delta Name",           "Delta name override fields"),
]


class SMD_OT_DmeRegexReplace(Operator):
    bl_idname = "smd.dme_regex_replace"
    bl_label = "Regex Find/Replace"
    bl_description = "Apply a regex find/replace across flex controller, flex rule and delta override fields"
    bl_options = {'INTERNAL', 'UNDO'}

    pattern     : StringProperty(name="Pattern",     description="Regex pattern to search for")
    replacement : StringProperty(name="Replacement", description="Replacement string (supports back-references like \1)")
    targets : EnumProperty(name="Lists",  items=_DME_TARGET_ITEMS, options={'ENUM_FLAG'},
                           default={'CONTROLLERS'})
    fields  : EnumProperty(name="Fields", items=_DME_FIELD_ITEMS,  options={'ENUM_FLAG'},
                           default={'NAME', 'SHAPEKEY'})

    @classmethod
    def poll(cls, context) -> bool:
        vs = getattr(context.object, 'vs', None)
        return bool(vs and any(len(getattr(vs, c)) for c, _, _ in _DME_TARGETS.values()))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=360)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, 'pattern')
        layout.prop(self, 'replacement')
        layout.separator(factor=0.5)
        layout.label(text="Apply to lists:")
        layout.column(align=True).prop(self, 'targets', expand=True)
        layout.separator(factor=0.5)
        layout.label(text="Apply to fields:")
        # only offer fields that exist on at least one selected list
        usable = set().union(*(_DME_TARGETS[t][2] for t in self.targets)) if self.targets else set()
        col = layout.column(align=True)
        for fid, label, _ in _DME_FIELD_ITEMS:
            row = col.row(align=True)
            row.enabled = fid in usable
            row.prop_enum(self, 'fields', fid, text=label)

    def execute(self, context) -> set:
        if not self.pattern:
            self.report({'WARNING'}, "Pattern is empty")
            return {'CANCELLED'}
        try:
            compiled = _re.compile(self.pattern)
        except _re.error as e:
            self.report({'ERROR'}, f"Invalid regex: {e}")
            return {'CANCELLED'}
        if not self.targets or not self.fields:
            self.report({'WARNING'}, "No lists or fields selected")
            return {'CANCELLED'}

        vs = context.object.vs
        total = 0
        for target in self.targets:
            coll_name, _, field_map = _DME_TARGETS[target]
            attrs = [field_map[f] for f in self.fields if f in field_map]
            for item in getattr(vs, coll_name):
                for attr in attrs:
                    new_val, n = compiled.subn(self.replacement, getattr(item, attr, ''))
                    if n:
                        setattr(item, attr, new_val)
                        total += n

        self.report({'INFO'}, f"Made {total} substitution(s)" if total else "No matches found")
        return {'FINISHED'}


class SMD_OT_DmeDeleteAll(Operator):
    bl_idname = "smd.dme_delete_all"
    bl_label = "Delete All"
    bl_description = "Clear the selected flex controller, flex rule and delta override lists"
    bl_options = {'INTERNAL', 'UNDO'}

    targets : EnumProperty(name="Lists", items=_DME_TARGET_ITEMS, options={'ENUM_FLAG'},
                           default={'CONTROLLERS'})

    @classmethod
    def poll(cls, context) -> bool:
        vs = getattr(context.object, 'vs', None)
        return bool(vs and any(len(getattr(vs, c)) for c, _, _ in _DME_TARGETS.values()))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=260)

    def draw(self, context):
        self.layout.label(text="Delete all entries from:")
        self.layout.column(align=True).prop(self, 'targets', expand=True)

    def execute(self, context) -> set:
        if not self.targets:
            self.report({'WARNING'}, "No lists selected")
            return {'CANCELLED'}
        vs = context.object.vs
        for target in self.targets:
            coll_name, index_name, _ = _DME_TARGETS[target]
            getattr(vs, coll_name).clear()
            setattr(vs, index_name, 0)
        return {'FINISHED'}


class SMD_OT_AddDeltaOverride(Operator):
    bl_idname = "smd.add_delta_override"
    bl_label = "Add Delta Override"
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        ob = context.object
        new_item = ob.vs.dme_delta_overrides.add()
        ob.vs.dme_delta_overrides_index = len(ob.vs.dme_delta_overrides) - 1
        if ob.data and hasattr(ob.data, 'shape_keys') and ob.data.shape_keys and ob.active_shape_key_index > 0:
            new_item.shapekey = ob.data.shape_keys.key_blocks[ob.active_shape_key_index].name
        return {'FINISHED'}


class SMD_OT_RemoveDeltaOverride(Operator):
    bl_idname = "smd.remove_delta_override"
    bl_label = "Remove Delta Override"
    bl_options = {'INTERNAL', 'UNDO'}

    @classmethod
    def poll(cls, context) -> bool:
        return bool(context.object and len(context.object.vs.dme_delta_overrides) > 0)

    def execute(self, context) -> set:
        ob = context.object
        ob.vs.dme_delta_overrides.remove(ob.vs.dme_delta_overrides_index)
        ob.vs.dme_delta_overrides_index = min(
            max(0, ob.vs.dme_delta_overrides_index - 1),
            len(ob.vs.dme_delta_overrides) - 1
        )
        return {'FINISHED'}


class SMD_OT_AddVertexMapRemap(Operator):
    bl_idname = "smd.add_vertex_map_remap"
    bl_label = "Apply Remap Range"

    map_name: StringProperty()

    def execute(self, context) -> set:
        active_object = context.object
        if active_object and active_object.type == 'MESH':
            group = active_object.vs.vertex_map_remaps.add()
            group.group = self.map_name
            group.min = 0.0
            group.max = 1.0
        return {'FINISHED'}


class SMD_OT_AddVertexAnimation(Operator):
    bl_idname = "smd.vertexanim_add"
    bl_label = get_id("vca_add")
    bl_description = get_id("vca_add_tip")
    bl_options = {'INTERNAL', 'UNDO'}

    index: IntProperty()

    def execute(self,context) -> set:
        item = get_valid_vertexanimation_object(context.object)
        item.vs.vertex_animations.add()
        item.vs.active_vertex_animation = len(item.vs.vertex_animations) - 1
        return {'FINISHED'}


class SMD_OT_RemoveVertexAnimation(Operator):
    bl_idname = "smd.vertexanim_remove"
    bl_label = get_id("vca_remove")
    bl_description = get_id("vca_remove_tip")
    bl_options = {'INTERNAL', 'UNDO'}

    index : IntProperty(min=0)
    vertexindex : IntProperty(min=0)

    def execute(self, context) -> set:
        item = get_valid_vertexanimation_object(context.object)
        if len(item.vs.vertex_animations) > self.vertexindex:
            item.vs.vertex_animations.remove(self.vertexindex)
            item.vs.active_vertex_animation = max(
                0, min(self.vertexindex, len(item.vs.vertex_animations) - 1)
            )
        return {'FINISHED'}


class SMD_OT_PreviewVertexAnimation(Operator):
    bl_idname = "smd.vertexanim_preview"
    bl_label = get_id("vca_preview")
    bl_description = get_id("vca_preview_tip")
    bl_options = {'INTERNAL'}

    index: IntProperty(min=0)
    vertexindex: IntProperty(min=0)

    def execute(self, context) -> set:
        scene = context.scene

        item = get_valid_vertexanimation_object(context.object)
        if self.vertexindex >= len(item.vs.vertex_animations):
            self.report({'ERROR'}, "Invalid vertex animation index")
            return {'CANCELLED'}

        anim = item.vs.vertex_animations[self.vertexindex]

        scene.use_preview_range = True
        scene.frame_preview_start = anim.start
        scene.frame_preview_end = anim.end

        if not context.screen.is_animation_playing:
            scene.frame_set(anim.start)
        bpy.ops.screen.animation_play()

        return {'FINISHED'}


class SMD_OT_GenerateVertexAnimationQCSnippet(Operator):
    bl_idname = "smd.vertexanim_generate_qc"
    bl_label = get_id("vca_qcgen")
    bl_description = get_id("vca_qcgen_tip")
    bl_options = {'INTERNAL'}

    index: IntProperty(min=0)

    @classmethod
    def poll(cls, context) -> bool:
        return len(context.scene.vs.export_list) > 0

    def execute(self, context) -> set:
        scene = context.scene

        item = get_valid_vertexanimation_object(context.object)
        fps = scene.render.fps / scene.render.fps_base
        wm = context.window_manager

        wm.clipboard = '$model "merge_me" {0}{1}'.format(item.name, getFileExt())
        if scene.vs.export_format == 'SMD':
            wm.clipboard += ' {{\n{0}\n}}\n'.format(
                "\n".join([f"\tvcafile {vca.name}.vta" for vca in item.vs.vertex_animations])
            )
        else:
            wm.clipboard += '\n'

        wm.clipboard += "\n// vertex animation block begins\n$upaxis Y\n"
        wm.clipboard += "\n".join([
            f'''
$boneflexdriver "vcabone_{vca.name}" tx "{vca.name}" 0 1
$boneflexdriver "vcabone_{vca.name}" ty "multi_{vca.name}" 0 1
$sequence "{vca.name}" "vcaanim_{vca.name}{getFileExt()}" fps {fps}
'''.strip()
            for vca in item.vs.vertex_animations if vca.export_sequence
        ])
        wm.clipboard += "\n// vertex animation block ends\n"

        self.report({'INFO'}, "QC segment copied to clipboard.")
        return {'FINISHED'}


class SMD_OT_CopyBoneExportName(Operator):
    bl_idname = "smd.copy_bone_export_name"
    bl_label = 'Copy Name to Clipboard'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return bool(context.object and context.mode == 'POSE' and context.object.type == 'ARMATURE' and (context.selected_pose_bones or context.selected_bones))

    def execute(self, context) -> set:
        bones = context.object.data.bones
        selected = context.selected_bones or context.selected_pose_bones or []
        names = [
            get_bone_exportname(bones[b.name], for_write=True)
            for b in selected
            if b.name in bones
        ]
        bpy.context.window_manager.clipboard = " ".join(names)
        self.report({'INFO'}, "Name copied to clipboard.")
        return {'FINISHED'}


class SMD_OT_FlattenBoneExportName(Operator):
    bl_idname = "smd.flatten_bone_export_name"
    bl_label = 'Flatten Export Name'
    bl_options = {'REGISTER', 'UNDO'}
    bl_description = "Resolve shortcut tokens (e.g. !vbip! -> ValveBiped.Bip01), side (*) and counter ($) in the export name into their literal result"

    target : EnumProperty(
        name='Apply To',
        items=[
            ('EXPORT_NAME', 'Export Name', "Write the flattened name back into the export name field"),
            ('BONE_NAME', 'Native Bone Name', "Rename the actual Blender bone to the flattened name and clear its export name"),
        ], default='EXPORT_NAME'
    )

    @classmethod
    def poll(cls, context):
        return bool(context.object and context.object.type == 'ARMATURE' and context.mode == 'POSE'
                    and (context.selected_pose_bones or context.selected_bones))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, 'target', expand=True)

    def execute(self, context) -> set:
        data_bones = context.object.data.bones
        selected = context.selected_pose_bones or context.selected_bones or []

        # Resolve every name first: renaming shifts the $ counter, so read before writing.
        # Only touch bones that actually have an export name; skip ones that never had one.
        resolved = []
        for b in selected:
            db = data_bones.get(b.name)
            if db is not None and db.vs.export_name.strip():
                resolved.append((db, get_bone_exportname(db, for_write=True)))

        for db, name in resolved:
            if self.target == 'EXPORT_NAME':
                db.vs.export_name = name
            else:
                db.name = name
                db.vs.export_name = ""

        self.report({'INFO'}, "Flattened {} bone name(s).".format(len(resolved)))
        return {'FINISHED'}


class SMD_OT_AssignBoneRotExportOffset(Operator):
    bl_idname = 'smd.assign_bone_rot_export_offset'
    bl_label = 'Assign Bone Target Forward'
    bl_options: set = {'REGISTER', 'UNDO'}
    bl_description = "Target Bone Forward: Sets the bone's forward direction for export. Blender bones use Y-forward by default in edit mode (check with 'normal' gizmo). This property specifies which axis will be forward in the target engine/application. Example: Setting 'X-forward' rotates the bone +90° around Z on export, converting Y-forward → X-forward. Rotation order on export: Z→Y→X (translation: X→Y→Z)"

    export_rot_target : EnumProperty(
        name='Rotation Target',
        description="Target Bone Forward (Assuming the bone is currently on Blender's Y-forward format)",
        items=[
            ('X', '+X', ''),
            ('Y', '+Y', ''),
            ('Z', '+Z', ''),
            ('X_INVERT', '-X', ''),
            ('Y_INVERT', '-Y', ''),
            ('Z_INVERT', '-Z', ''),
        ], default='X'
    )

    only_active_bone : BoolProperty(
        name='Only Active Bone',
        default=False
    )

    @classmethod
    def poll(cls, context) -> bool:
        selected_arms = [ob for ob in context.selected_objects if is_armature(ob)]
        if not selected_arms or context.mode in {'EDIT', 'EDIT_ARMATURE', 'OBJECT'}:
            return False
        return any(pb.id_data in selected_arms and not pb.bone.hide_select
                   for pb in (context.selected_pose_bones or []))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        layout.label(text='Y to...')
        row = layout.row(align=True)
        row.prop(self,'export_rot_target',expand=True)

    def execute(self, context) -> set:
        selected_arms = [ob for ob in context.selected_objects if is_armature(ob)]

        if not selected_arms:
            return {'CANCELLED'}

        any_bones_found = False

        for arm in selected_arms:
            if self.only_active_bone:
                selected_bones = [arm.data.bones.active] if arm.data.bones.active else []
            else:
                selected_bones = [pb.bone for pb in (context.selected_pose_bones or [])
                                  if pb.id_data == arm and not pb.bone.hide_select]

            if not selected_bones:
                continue

            any_bones_found = True

            for bone in selected_bones:
                if not bone.vs:
                    continue

                bone.vs.export_rotation_offset_x = 0
                bone.vs.export_rotation_offset_y = 0
                bone.vs.export_rotation_offset_z = 0

                match self.export_rot_target:
                    case 'X':
                        bone.vs.export_rotation_offset_z = math.radians(90)
                    case 'Z':
                        bone.vs.export_rotation_offset_x = math.radians(-90)
                    case 'X_INVERT':
                        bone.vs.export_rotation_offset_z = math.radians(-90)
                    case 'Y_INVERT':
                        bone.vs.export_rotation_offset_y = math.radians(180)
                    case 'Z_INVERT':
                        bone.vs.export_rotation_offset_x = math.radians(-90)

        if not any_bones_found:
            self.report({'ERROR'}, 'No active or selected bones')
            return {'CANCELLED'}

        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()

        return {'FINISHED'}


class SMD_OT_HitboxAdd(Operator):
    bl_idname  = "smd.hitbox_add"
    bl_label   = get_id('op_hitbox_add')
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        entry = avs.hitboxes.add()
        if context.active_pose_bone:
            entry.bone_name = context.active_pose_bone.name
        avs.hitboxes_index = len(avs.hitboxes) - 1
        return {'FINISHED'}


class SMD_OT_HitboxRemove(Operator):
    bl_idname  = "smd.hitbox_remove"
    bl_label   = get_id('op_hitbox_remove')
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        idx = avs.hitboxes_index
        if 0 <= idx < len(avs.hitboxes):
            avs.hitboxes.remove(idx)
            avs.hitboxes_index = max(0, min(idx, len(avs.hitboxes) - 1))
        return {'FINISHED'}


class SMD_OT_HitboxFromBone(Operator):
    bl_idname   = "smd.hitbox_from_bone"
    bl_label    = get_id('op_hitbox_from_bone')
    bl_options  = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'POSE' and context.selected_pose_bones

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        for pb in context.selected_pose_bones:
            entry = avs.hitboxes.add()
            entry.bone_name = pb.name
        avs.hitboxes_index = len(avs.hitboxes) - 1
        return {'FINISHED'}


_PHYSSHAPE_TYPES = [('CAPSULE', 'Capsule', ''), ('BOX', 'Box', ''), ('SPHERE', 'Sphere', '')]


class SMD_OT_PhysShapeAdd(Operator):
    bl_idname  = "smd.physshape_add"
    bl_label   = get_id('op_physshape_add')
    bl_options = {'INTERNAL', 'UNDO'}

    shape_type : EnumProperty(items=_PHYSSHAPE_TYPES, default='CAPSULE')

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        entry = avs.physics_shapes.add()
        entry.shape_type = self.shape_type
        if self.shape_type == 'CAPSULE':
            entry.vec_max = (1.0, 0.0, 0.0)
        elif self.shape_type == 'BOX':
            entry.vec_min = (-1.0, -1.0, -1.0)
            entry.vec_max = (1.0, 1.0, 1.0)
        if context.active_pose_bone:
            entry.bone_name = context.active_pose_bone.name
        avs.physics_shapes_index = len(avs.physics_shapes) - 1
        return {'FINISHED'}


class SMD_OT_PhysShapeRemove(Operator):
    bl_idname  = "smd.physshape_remove"
    bl_label   = get_id('op_physshape_remove')
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        idx = avs.physics_shapes_index
        if 0 <= idx < len(avs.physics_shapes):
            avs.physics_shapes.remove(idx)
            avs.physics_shapes_index = max(0, min(idx, len(avs.physics_shapes) - 1))
        return {'FINISHED'}


class SMD_OT_PhysShapeFromBone(Operator):
    bl_idname  = "smd.physshape_from_bone"
    bl_label   = get_id('op_hitbox_from_bone')
    bl_options = {'UNDO'}

    shape_type : EnumProperty(items=_PHYSSHAPE_TYPES, default='CAPSULE')

    @classmethod
    def poll(cls, context):
        return context.mode == 'POSE' and context.selected_pose_bones

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        for pb in context.selected_pose_bones:
            entry = avs.physics_shapes.add()
            entry.bone_name = pb.name
            entry.shape_type = self.shape_type
            if self.shape_type == 'CAPSULE':
                entry.vec_max = (1.0, 0.0, 0.0)
            elif self.shape_type == 'BOX':
                entry.vec_min = (-1.0, -1.0, -1.0)
                entry.vec_max = (1.0, 1.0, 1.0)
        avs.physics_shapes_index = len(avs.physics_shapes) - 1
        return {'FINISHED'}


class SMD_OT_PhysShapeDuplicate(Operator):
    bl_idname  = "smd.physshape_duplicate"
    bl_label   = get_id('op_physshape_duplicate')
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        idx = avs.physics_shapes_index
        if not 0 <= idx < len(avs.physics_shapes):
            return {'CANCELLED'}
        src = avs.physics_shapes[idx]
        dst = avs.physics_shapes.add()
        for key in ('bone_name', 'shape_type', 'vec_min', 'vec_max', 'rotation', 'radius0', 'radius1', 'merge', 'segments'):
            setattr(dst, key, getattr(src, key))
        avs.physics_shapes.move(len(avs.physics_shapes) - 1, idx + 1)
        avs.physics_shapes_index = idx + 1
        return {'FINISHED'}


_hitbox_clipboard: list[dict] | None = None


def _hitbox_entry_to_dict(entry) -> dict:
    return {
        'bone_name': entry.bone_name,
        'group':     entry.group,
        'vec_min':   tuple(entry.vec_min),
        'vec_max':   tuple(entry.vec_max),
        'rotation':  tuple(entry.rotation),
        'scale':     entry.scale,
    }


def _hitbox_entry_from_dict(entry, d: dict):
    entry.bone_name   = d['bone_name']
    entry.group       = d['group']
    entry.vec_min[:]  = d['vec_min']
    entry.vec_max[:]  = d['vec_max']
    entry.rotation[:] = d['rotation']
    entry.scale       = d['scale']


class SMD_OT_HitboxDuplicate(Operator):
    bl_idname  = "smd.hitbox_duplicate"
    bl_label   = get_id('op_hitbox_duplicate')
    bl_options = {'INTERNAL', 'UNDO'}

    @classmethod
    def poll(cls, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        avs = arm_ob.data.vs
        return 0 <= avs.hitboxes_index < len(avs.hitboxes)

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        idx = avs.hitboxes_index
        if not (0 <= idx < len(avs.hitboxes)):
            return {'CANCELLED'}
        _hitbox_entry_from_dict(avs.hitboxes.add(), _hitbox_entry_to_dict(avs.hitboxes[idx]))
        avs.hitboxes_index = len(avs.hitboxes) - 1
        return {'FINISHED'}


class SMD_OT_HitboxCopyEntry(Operator):
    bl_idname      = "smd.hitbox_copy_entry"
    bl_label       = get_id('op_hitbox_copy_entry')
    bl_description = get_id('op_hitbox_copy_entry_tip')
    bl_options     = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        avs = arm_ob.data.vs
        return 0 <= avs.hitboxes_index < len(avs.hitboxes)

    def execute(self, context):
        global _hitbox_clipboard
        arm_ob = get_armature(context.object)
        avs    = arm_ob.data.vs
        _hitbox_clipboard = [_hitbox_entry_to_dict(avs.hitboxes[avs.hitboxes_index])]
        self.report({'INFO'}, "Copied 1 hitbox entry")
        return {'FINISHED'}


class SMD_OT_HitboxCopyAll(Operator):
    bl_idname      = "smd.hitbox_copy_all"
    bl_label       = get_id('op_hitbox_copy_all')
    bl_description = get_id('op_hitbox_copy_all_tip')
    bl_options     = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        return len(arm_ob.data.vs.hitboxes) > 0

    def execute(self, context):
        global _hitbox_clipboard
        arm_ob = get_armature(context.object)
        avs    = arm_ob.data.vs
        _hitbox_clipboard = [_hitbox_entry_to_dict(e) for e in avs.hitboxes]
        n = len(_hitbox_clipboard)
        self.report({'INFO'}, f"Copied {n} hitbox entr{'y' if n == 1 else 'ies'}")
        return {'FINISHED'}


class SMD_OT_HitboxPasteEntries(Operator):
    bl_idname      = "smd.hitbox_paste_entries"
    bl_label       = get_id('op_hitbox_paste_entries')
    bl_description = get_id('op_hitbox_paste_entries_tip')
    bl_options     = {'REGISTER', 'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return bool(_hitbox_clipboard) and bool(get_armature(context.object))

    def execute(self, context):
        arm_ob = get_armature(context.object)
        avs    = arm_ob.data.vs
        for d in _hitbox_clipboard:
            _hitbox_entry_from_dict(avs.hitboxes.add(), d)
        avs.hitboxes_index = len(avs.hitboxes) - 1
        n = len(_hitbox_clipboard)
        self.report({'INFO'}, f"Pasted {n} hitbox entr{'y' if n == 1 else 'ies'}")
        return {'FINISHED'}


class SMD_OT_HitboxPasteValues(Operator):
    bl_idname      = "smd.hitbox_paste_values"
    bl_label       = get_id('op_hitbox_paste_values')
    bl_description = get_id('op_hitbox_paste_values_tip')
    bl_options     = {'REGISTER', 'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        if not _hitbox_clipboard:
            return False
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        avs = arm_ob.data.vs
        return 0 <= avs.hitboxes_index < len(avs.hitboxes)

    def execute(self, context):
        arm_ob = get_armature(context.object)
        avs    = arm_ob.data.vs
        entry  = avs.hitboxes[avs.hitboxes_index]
        d = _hitbox_clipboard[0]
        entry.group       = d['group']
        entry.vec_min[:]  = d['vec_min']
        entry.vec_max[:]  = d['vec_max']
        entry.rotation[:] = d['rotation']
        entry.scale       = d['scale']
        return {'FINISHED'}


class SMD_OT_HitboxCopyToArmature(Operator):
    bl_idname      = "smd.hitbox_copy_to_armature"
    bl_label       = get_id('op_hitbox_copy_to_armature')
    bl_description = get_id('op_hitbox_copy_to_armature_tip')
    bl_options     = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        active_arm = get_armature(context.object)
        if not active_arm or len(active_arm.data.vs.hitboxes) == 0:
            return False
        return any(is_armature(ob) and ob != active_arm for ob in context.selected_objects)

    def execute(self, context):
        active_arm = get_armature(context.object)
        if not active_arm:
            return {'CANCELLED'}
        src_dicts  = [_hitbox_entry_to_dict(e) for e in active_arm.data.vs.hitboxes]
        if not src_dicts:
            return {'CANCELLED'}
        targets = [ob for ob in context.selected_objects if is_armature(ob) and ob != active_arm]
        if not targets:
            return {'CANCELLED'}
        for target in targets:
            target.data.vs.hitboxes.clear()
            for d in src_dicts:
                _hitbox_entry_from_dict(target.data.vs.hitboxes.add(), d)
        n = len(src_dicts)
        self.report({'INFO'}, f"Copied {n} hitbox entr{'y' if n == 1 else 'ies'} to {len(targets)} armature(s)")
        return {'FINISHED'}


class SMD_OT_HitboxMirror(Operator):
    bl_idname      = "smd.hitbox_mirror"
    bl_label       = "Mirror Hitbox"
    bl_description = "Mirror the active hitbox along an axis"
    bl_options     = {'REGISTER', 'UNDO'}

    axis: bpy.props.EnumProperty(
        items=[('X', "X", ""), ('Y', "Y", ""), ('Z', "Z", "")],
        default='X',
    )

    @classmethod
    def poll(cls, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        avs = arm_ob.data.vs
        return 0 <= avs.hitboxes_index < len(avs.hitboxes)

    def execute(self, context):
        arm_ob = get_armature(context.object)
        avs    = arm_ob.data.vs
        entry  = avs.hitboxes[avs.hitboxes_index]
        mn = list(entry.vec_min)
        mx = list(entry.vec_max)
        i  = 'XYZ'.index(self.axis)
        if entry.scale <= 0:
            # Box: swap negated extents on the chosen axis to preserve min/max convention
            mn[i], mx[i] = -mx[i], -mn[i]
        else:
            # Capsule: negate each endpoint independently on the chosen axis
            mn[i] = -mn[i]
            mx[i] = -mx[i]
        entry.vec_min = mn
        entry.vec_max = mx
        return {'FINISHED'}


# Keep old idname as a thin shim so any existing keymap/operator calls still work
SMD_OT_HitboxMirrorX = SMD_OT_HitboxMirror


class SMD_OT_ProcBoneAdd(Operator):
    bl_idname  = "smd.proc_bone_add"
    bl_label   = "Add Procedural Bone"
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        avs.proc_bones.add()
        avs.proc_bones_index = len(avs.proc_bones) - 1
        return {'FINISHED'}


class SMD_OT_ProcBoneAddFromSelected(Operator):
    bl_idname       = "smd.proc_bone_add_from_selected"
    bl_label        = get_id('op_proc_bone_add_from_selected')
    bl_description  = get_id('op_proc_bone_add_from_selected_tip')
    bl_options      = {'UNDO'}

    driver_bone      : StringProperty(name=get_id('prop_proc_bone_driver'),
                                      description=get_id('prop_proc_bone_driver_tip'))
    reference_armature : StringProperty(name=get_id('prop_proc_bone_reference_armature'),
                                        description=get_id('prop_proc_bone_reference_armature_tip'))
    action_name      : StringProperty(name=get_id('prop_proc_bone_action'),
                                      description=get_id('prop_proc_bone_action_tip'))
    action_slot_name : StringProperty(name=get_id('prop_proc_bone_slot'),
                                      description=get_id('prop_proc_bone_slot_tip'))

    @classmethod
    def poll(cls, context):
        return (context.mode == 'POSE'
                and bool(get_armature(context.object))
                and bool(context.selected_pose_bones))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=340)

    def draw(self, context):
        layout = self.layout
        arm_ob  = get_armature(context.object)
        arm_data = arm_ob.data if arm_ob else None
        n = len(context.selected_pose_bones)

        layout.label(
            text=f"{n} bone{'s' if n != 1 else ''} will be added as helper{'s' if n != 1 else ''}",
            icon='BONE_DATA')

        col = layout.column(align=True)
        col.label(text=get_id('op_proc_bone_add_optional_hint'), icon='INFO')

        if arm_data:
            col.prop_search(self, 'driver_bone', arm_data, 'bones')
        else:
            col.prop(self, 'driver_bone')

        col.prop_search(self, 'reference_armature', bpy.data, 'objects',
                        text=get_id('prop_proc_bone_reference_armature'))

        col.prop_search(self, 'action_name', bpy.data, 'actions')

        action = bpy.data.actions.get(self.action_name)
        if action and not getattr(action, 'is_action_legacy', True):
            col.prop_search(self, 'action_slot_name', action, 'slots',
                            text=get_id('prop_proc_bone_slot'))

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs    = arm_ob.data.vs
        bones  = context.selected_pose_bones
        if not bones:
            return {'CANCELLED'}

        action = bpy.data.actions.get(self.action_name) if self.action_name else None

        if action and not getattr(action, 'is_action_legacy', True) \
                and _procbones_sim._find_action_slot(action, self.action_slot_name) is None:
            self.report({'ERROR'}, f"Action '{action.name}' needs a slot - pick one, or leave the action unset")
            return {'CANCELLED'}

        ref_arm = bpy.data.objects.get(self.reference_armature) if self.reference_armature else None
        if self.reference_armature and (ref_arm is None or ref_arm.type != 'ARMATURE'):
            self.report({'ERROR'}, "Reference armature must be an armature object")
            return {'CANCELLED'}

        if any(pb.name == self.driver_bone for pb in bones):
            self.report({'WARNING'}, get_id('warn_proc_bone_driver_selected', True).format(self.driver_bone))
            bones = [pb for pb in bones if pb.name != self.driver_bone]
            if not bones:
                return {'CANCELLED'}

        for pb in bones:
            entry                  = avs.proc_bones.add()
            entry.helper_bone      = pb.name
            entry.driver_bone      = self.driver_bone
            if ref_arm:
                entry.reference_armature = ref_arm
            if action:
                entry.action       = action
            entry.action_slot_name = self.action_slot_name

        avs.proc_bones_index = len(avs.proc_bones) - 1
        self.report({'INFO'},
                    f"Added {len(bones)} proc bone entr{'y' if len(bones) == 1 else 'ies'}")
        return {'FINISHED'}


_lookat_axis_items = [
    ('+X', "+X", "Positive X",  1),
    ('+Y', "+Y", "Positive Y",  2),
    ('+Z', "+Z", "Positive Z",  4),
    ('-X', "-X", "Negative X",  8),
    ('-Y', "-Y", "Negative Y", 16),
    ('-Z', "-Z", "Negative Z", 32),
]


class SMD_OT_ProcBoneAddLookAt(Operator):
    bl_idname       = "smd.proc_bone_add_lookat"
    bl_label        = get_id('op_proc_bone_add_lookat')
    bl_description  = get_id('op_proc_bone_add_lookat_tip')
    bl_options      = {'UNDO'}

    target_type : EnumProperty(
        name=get_id('prop_proc_bone_lookat_target_type'),
        description=get_id('prop_proc_bone_lookat_target_type_tip'),
        items=[
            ('BONE',       "Bone",       "Aim at another bone",          'BONE_DATA',    0),
            ('ATTACHMENT', "Attachment", "Aim at an attachment (Empty)", 'EMPTY_ARROWS', 1),
            ('POINT',      "Point",      "Aim at an XYZ point relative to a bone, exported as an attachment", 'ORIENTATION_GLOBAL', 2),
        ],
        default='BONE',
    )
    target_bone       : StringProperty(name=get_id('prop_proc_bone_lookat_target'))
    target_attachment : StringProperty(name=get_id('prop_proc_bone_lookat_target_attachment'),
                                       description=get_id('prop_proc_bone_lookat_target_attachment_tip'))
    target_point : FloatVectorProperty(name=get_id('prop_proc_bone_lookat_point'),
                                       description=get_id('prop_proc_bone_lookat_point_tip'),
                                       size=3, subtype='XYZ')
    point_from_helper : BoolProperty(name=get_id('prop_proc_bone_lookat_point_from_helper'),
                                     description=get_id('prop_proc_bone_lookat_point_from_helper_tip'))
    aim_axis : EnumProperty(
        name=get_id('prop_proc_bone_lookat_aim_axis'),
        description=get_id('prop_proc_bone_lookat_aim_axis_tip'),
        items=_lookat_axis_items, default={'+X'}, options={'ENUM_FLAG'},
    )
    up_axis : EnumProperty(
        name=get_id('prop_proc_bone_lookat_up_axis'),
        description=get_id('prop_proc_bone_lookat_up_axis_tip'),
        items=_lookat_axis_items, default={'+Z'}, options={'ENUM_FLAG'},
    )

    @classmethod
    def poll(cls, context):
        return (context.mode == 'POSE'
                and bool(get_armature(context.object))
                and bool(context.selected_pose_bones))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=340)

    def _attachment_object(self, arm_ob) -> bpy.types.Object | None:
        ob = bpy.data.objects.get(self.target_attachment)
        if (ob and ob.type == 'EMPTY' and ob.parent == arm_ob
                and ob.parent_type == 'BONE' and ob.parent_bone.strip()
                and ob.parent_bone in arm_ob.data.bones):
            return ob
        return None

    def draw(self, context):
        layout = self.layout
        arm_ob   = get_armature(context.object)
        arm_data = arm_ob.data if arm_ob else None
        n = len(context.selected_pose_bones)

        layout.label(
            text=f"{n} bone{'s' if n != 1 else ''} will be added as LookAt helper{'s' if n != 1 else ''}",
            icon='CON_TRACKTO')

        col = layout.column(align=True)
        col.prop(self, 'target_type', expand=True)

        if self.target_type in {'BONE', 'POINT'}:
            label = get_id('prop_proc_bone_lookat_target' if self.target_type != 'POINT' or self.point_from_helper
                           else 'prop_proc_bone_lookat_relative_bone')
            if arm_data:
                col.prop_search(self, 'target_bone', arm_data, 'bones', text=label)
            else:
                col.prop(self, 'target_bone', text=label)
            if self.target_type == 'POINT':
                col.prop(self, 'point_from_helper')
                col.prop(self, 'target_point', text='')
        else:
            col.prop_search(self, 'target_attachment', bpy.data, 'objects',
                            text=get_id('prop_proc_bone_lookat_target_attachment'))
            if self.target_attachment and arm_ob and not self._attachment_object(arm_ob):
                col.label(text=get_id('warn_lookat_attachment_invalid'), icon='ERROR')

        col.separator()

        split = col.split(factor=0.22)
        split.label(text=get_id('prop_proc_bone_lookat_aim_axis'))
        split.row().prop(self, 'aim_axis', expand=True)

        split = col.split(factor=0.22)
        split.label(text=get_id('prop_proc_bone_lookat_up_axis'))
        split.row().prop(self, 'up_axis', expand=True)

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        bones = context.selected_pose_bones
        if not bones:
            return {'CANCELLED'}
        avs = arm_ob.data.vs

        att_ob = None
        if self.target_type in {'BONE', 'POINT'}:
            target_bone_name = self.target_bone
            if not target_bone_name or target_bone_name not in arm_ob.data.bones:
                self.report({'ERROR'}, "Pick a valid target bone")
                return {'CANCELLED'}
        else:
            att_ob = self._attachment_object(arm_ob)
            if not att_ob:
                self.report({'ERROR'}, get_id('warn_lookat_attachment_invalid'))
                return {'CANCELLED'}
            target_bone_name = att_ob.parent_bone

        added = 0
        for pb in bones:
            if pb.name == target_bone_name:
                continue
            entry             = avs.proc_bones.add()
            entry.proc_type   = 'LOOKAT'
            entry.helper_bone = pb.name
            entry.lookat_aim_axis = self.aim_axis
            entry.lookat_up_axis  = self.up_axis
            if self.target_type == 'POINT':
                entry.lookat_target_type = 'POINT'
                entry.lookat_point_bone  = target_bone_name
                entry.lookat_point       = self.target_point
                entry.lookat_point_from_helper = self.point_from_helper
            elif att_ob:
                entry.lookat_target_type = 'ATTACHMENT'
                entry.lookat_attachment  = att_ob
            else:
                entry.driver_bone = target_bone_name
            added += 1

        if added == 0:
            self.report({'WARNING'}, "No entries added, target bone can't look at itself")
            return {'CANCELLED'}

        avs.proc_bones_index = len(avs.proc_bones) - 1
        self.report({'INFO'},
                    f"Added {added} LookAt proc bone entr{'y' if added == 1 else 'ies'}")
        return {'FINISHED'}


class SMD_OT_ProcBoneDuplicate(Operator):
    bl_idname  = "smd.proc_bone_duplicate"
    bl_label   = "Duplicate Procedural Bone"
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        idx = avs.proc_bones_index
        if not (0 <= idx < len(avs.proc_bones)):
            return {'CANCELLED'}
        src = avs.proc_bones[idx]
        dst = avs.proc_bones.add()
        dst.proc_type          = src.proc_type
        dst.helper_bone        = src.helper_bone
        dst.driver_bone        = src.driver_bone
        dst.reference_armature = src.reference_armature
        dst.action             = src.action
        dst.action_slot_name   = src.action_slot_name
        dst.use_manual_frame_range = src.use_manual_frame_range
        dst.trigger_frame_start = src.trigger_frame_start
        dst.trigger_frame_end = src.trigger_frame_end
        dst.influence_angle = src.influence_angle
        for trigger in src.trigger_influences:
            item = dst.trigger_influences.add()
            item.frame = trigger.frame
            item.angle = trigger.angle
            item.use_override = trigger.use_override
        dst.lookat_aim_axis  = src.lookat_aim_axis
        dst.lookat_up_axis   = src.lookat_up_axis
        dst.lookat_offset[:] = src.lookat_offset[:]
        dst.lookat_target_type = src.lookat_target_type
        dst.lookat_point_bone  = src.lookat_point_bone
        dst.lookat_point[:]    = src.lookat_point[:]
        dst.lookat_point_from_helper = src.lookat_point_from_helper
        dst.lookat_attachment  = src.lookat_attachment
        avs.proc_bones_index = len(avs.proc_bones) - 1
        return {'FINISHED'}


class SMD_OT_ProcBoneRemove(Operator):
    bl_idname  = "smd.proc_bone_remove"
    bl_label   = "Remove Procedural Bone"
    bl_options = {'INTERNAL', 'UNDO'}

    def execute(self, context) -> set:
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        idx = avs.proc_bones_index
        if 0 <= idx < len(avs.proc_bones):
            _procbones_sim.invalidate_proc_cache(arm_ob.name)
            avs.proc_bones.remove(idx)
            avs.proc_bones_index = max(0, min(idx, len(avs.proc_bones) - 1))
        return {'FINISHED'}


def _refresh_proc_influences(entry, arm_ob):
    sample_arm = entry.reference_armature or arm_ob
    fs, fe, valid = _procbones_sim._get_proc_trigger_frame_range(entry, sample_arm)
    if not valid:
        return False
    saved = {t.frame: (t.angle, t.use_override, t.selected) for t in entry.trigger_influences}
    entry.trigger_influences.clear()
    for frame in range(fs, fe + 1):
        item = entry.trigger_influences.add()
        item.frame = frame
        item.angle, item.use_override, item.selected = saved.get(frame, (entry.influence_angle, False, False))
    entry.trigger_influence_index = max(0, min(entry.trigger_influence_index, fe - fs))
    _procbones_sim.invalidate_proc_cache(arm_ob.name)
    return True


class SMD_OT_ProcBoneRefreshInfluences(Operator):
    bl_idname = "smd.proc_bone_refresh_influences"
    bl_label = "Refresh Trigger List"
    bl_description = "List every trigger frame in the action range, keeping overrides for matching frames"
    bl_options = {'UNDO'}

    def execute(self, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        if not (0 <= avs.proc_bones_index < len(avs.proc_bones)):
            return {'CANCELLED'}
        entry = avs.proc_bones[avs.proc_bones_index]
        if not entry.action or not _refresh_proc_influences(entry, arm_ob):
            self.report({'WARNING'}, "No valid trigger frame range")
            return {'CANCELLED'}
        return {'FINISHED'}


class SMD_OT_ProcBoneSetTolerance(Operator):
    bl_idname  = "smd.proc_bone_set_tolerance"
    bl_label   = "Edit Trigger Influence"
    bl_options = {'REGISTER', 'UNDO'}

    value: FloatProperty(
        name="Influence Angle",
        description="Angular distance at which a trigger stops contributing",
        default=math.pi / 2, min=math.radians(0.01), max=math.pi, subtype='ANGLE', precision=2,
    )
    scope: EnumProperty(name="Triggers", items=[
        ('SELECTED', "Selected", "Apply to checked trigger rows"),
        ('ALL', "All", "Apply to every trigger in the current range"),
    ], default='SELECTED')
    reset: BoolProperty(name="Use Default", description="Remove overrides and use the default influence angle")

    def invoke(self, context, event):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        idx = avs.proc_bones_index
        if not (0 <= idx < len(avs.proc_bones)):
            return {'CANCELLED'}
        entry = avs.proc_bones[idx]
        self.value = entry.influence_angle
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, 'scope')
        self.layout.prop(self, 'reset')
        row = self.layout.row()
        row.enabled = not self.reset
        row.prop(self, 'value')

    def execute(self, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return {'CANCELLED'}
        avs = arm_ob.data.vs
        idx = avs.proc_bones_index
        if not (0 <= idx < len(avs.proc_bones)):
            return {'CANCELLED'}
        entry = avs.proc_bones[idx]
        if not entry.action or not entry.driver_bone:
            return {'CANCELLED'}

        if self.scope == 'SELECTED' and not any(t.selected for t in entry.trigger_influences):
            self.report({'WARNING'}, "Check the trigger rows to edit")
            return {'CANCELLED'}
        if not _refresh_proc_influences(entry, arm_ob):
            return {'CANCELLED'}
        targets = [t for t in entry.trigger_influences if self.scope == 'ALL' or t.selected]
        if not targets:
            self.report({'WARNING'}, "Check the trigger rows to edit")
            return {'CANCELLED'}
        for trigger in targets:
            if not self.reset:
                trigger.angle = self.value
            trigger.use_override = not self.reset
        _procbones_sim.invalidate_proc_cache(arm_ob.name)
        return {'FINISHED'}


_tolerance_clipboard: tuple[float, list[tuple[int, float, bool]]] | None = None


class SMD_OT_ProcBoneCopyTolerance(Operator):
    bl_idname   = "smd.proc_bone_copy_tolerance"
    bl_label    = get_id('op_proc_bone_copy_tolerance')
    bl_description = get_id('op_proc_bone_copy_tolerance_tip')
    bl_options  = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        avs = arm_ob.data.vs
        idx = avs.proc_bones_index
        if not (0 <= idx < len(avs.proc_bones)):
            return False
        e = avs.proc_bones[idx]
        return (getattr(e, 'proc_type', 'TRIGGER') == 'TRIGGER'
                and bool(e.action) and bool(e.driver_bone))

    def execute(self, context):
        global _tolerance_clipboard
        arm_ob = get_armature(context.object)
        avs = arm_ob.data.vs
        entry = avs.proc_bones[avs.proc_bones_index]
        _tolerance_clipboard = (entry.influence_angle,
                                [(t.frame, t.angle, t.use_override) for t in entry.trigger_influences])
        self.report({'INFO'}, "Copied trigger influence settings")
        return {'FINISHED'}


class SMD_OT_ProcBonePasteTolerance(Operator):
    bl_idname   = "smd.proc_bone_paste_tolerance"
    bl_label    = get_id('op_proc_bone_paste_tolerance')
    bl_description = get_id('op_proc_bone_paste_tolerance_tip')
    bl_options  = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if not _tolerance_clipboard:
            return False
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        avs = arm_ob.data.vs
        idx = avs.proc_bones_index
        if not (0 <= idx < len(avs.proc_bones)):
            return False
        e = avs.proc_bones[idx]
        return (getattr(e, 'proc_type', 'TRIGGER') == 'TRIGGER'
                and bool(e.action) and bool(e.driver_bone))

    def execute(self, context):
        arm_ob = get_armature(context.object)
        avs = arm_ob.data.vs
        entry = avs.proc_bones[avs.proc_bones_index]
        if not _refresh_proc_influences(entry, arm_ob):
            return {'CANCELLED'}
        default, overrides = _tolerance_clipboard
        entry.influence_angle = default
        by_frame = {frame: (angle, enabled) for frame, angle, enabled in overrides}
        for trigger in entry.trigger_influences:
            trigger.angle, trigger.use_override = by_frame.get(trigger.frame, (default, False))
        _procbones_sim.invalidate_proc_cache(arm_ob.name)
        self.report({'INFO'}, "Pasted trigger influence settings for matching frames")
        return {'FINISHED'}


_proc_bone_clipboard: list[dict] | None = None


def _proc_entry_to_dict(entry) -> dict:
    return {
        'proc_type':          entry.proc_type,
        'helper_bone':        entry.helper_bone,
        'driver_bone':        entry.driver_bone,
        'reference_armature': entry.reference_armature.name if entry.reference_armature else '',
        'action':             entry.action.name if entry.action else '',
        'action_slot_name':   entry.action_slot_name,
        'use_manual_frame_range': entry.use_manual_frame_range,
        'trigger_frame_start': entry.trigger_frame_start,
        'trigger_frame_end': entry.trigger_frame_end,
        'influence_angle': entry.influence_angle,
        'trigger_influences': [(t.frame, t.angle, t.use_override) for t in entry.trigger_influences],
        'lookat_aim_axis':  set(entry.lookat_aim_axis),
        'lookat_up_axis':   set(entry.lookat_up_axis),
        'lookat_offset':    tuple(entry.lookat_offset),
        'lookat_target_type': entry.lookat_target_type,
        'lookat_point_bone':  entry.lookat_point_bone,
        'lookat_point':       tuple(entry.lookat_point),
        'lookat_point_from_helper': entry.lookat_point_from_helper,
        'lookat_attachment':  entry.lookat_attachment.name if entry.lookat_attachment else '',
    }


def _proc_entry_from_dict(entry, d: dict):
    entry.proc_type        = d['proc_type']
    entry.helper_bone      = d['helper_bone']
    entry.driver_bone      = d['driver_bone']
    ref_name = d.get('reference_armature', '')
    if ref_name and ref_name in bpy.data.objects:
        entry.reference_armature = bpy.data.objects[ref_name]
    action_name = d['action']
    if action_name and action_name in bpy.data.actions:
        entry.action = bpy.data.actions[action_name]
    entry.action_slot_name = d['action_slot_name']
    entry.use_manual_frame_range = d.get('use_manual_frame_range', False)
    entry.trigger_frame_start = d.get('trigger_frame_start', 1)
    entry.trigger_frame_end = d.get('trigger_frame_end', 1)
    entry.influence_angle = d.get('influence_angle', math.pi / 2)
    entry.trigger_influences.clear()
    for frame, angle, enabled in d.get('trigger_influences', []):
        trigger = entry.trigger_influences.add()
        trigger.frame = frame
        trigger.angle = angle
        trigger.use_override = enabled
    entry.lookat_aim_axis  = d['lookat_aim_axis']
    entry.lookat_up_axis   = d['lookat_up_axis']
    entry.lookat_offset[:] = d['lookat_offset']
    entry.lookat_target_type = d['lookat_target_type']
    entry.lookat_point_bone  = d['lookat_point_bone']
    entry.lookat_point[:]    = d['lookat_point']
    entry.lookat_point_from_helper = d.get('lookat_point_from_helper', False)
    entry.lookat_attachment  = bpy.data.objects.get(d['lookat_attachment'])


class SMD_OT_ProcBoneCopyActive(Operator):
    bl_idname      = "smd.proc_bone_copy_active"
    bl_label       = get_id('op_proc_bone_copy_active')
    bl_description = get_id('op_proc_bone_copy_active_tip')
    bl_options     = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        avs = arm_ob.data.vs
        return 0 <= avs.proc_bones_index < len(avs.proc_bones)

    def execute(self, context):
        global _proc_bone_clipboard
        arm_ob = get_armature(context.object)
        avs    = arm_ob.data.vs
        entry  = avs.proc_bones[avs.proc_bones_index]
        _proc_bone_clipboard = [_proc_entry_to_dict(entry)]
        self.report({'INFO'}, "Copied 1 proc bone entry")
        return {'FINISHED'}
    

class SMD_OT_ProcBoneCopyByDriverBone(Operator):
    bl_idname      = "smd.proc_bone_copy_by_driver_bone"
    bl_label       = get_id('op_proc_bone_copy_by_driver_bone')
    bl_description = get_id('op_proc_bone_copy_by_driver_bone_tip')
    bl_options     = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        avs = arm_ob.data.vs
        return 0 <= avs.proc_bones_index < len(avs.proc_bones)

    def execute(self, context):
        global _proc_bone_clipboard
        arm_ob      = get_armature(context.object)
        avs         = arm_ob.data.vs
        driver_bone = avs.proc_bones[avs.proc_bones_index].driver_bone
        _proc_bone_clipboard = [
            _proc_entry_to_dict(e)
            for e in avs.proc_bones
            if e.driver_bone == driver_bone
        ]
        n = len(_proc_bone_clipboard)
        self.report({'INFO'}, f"Copied {n} proc bone entr{'y' if n == 1 else 'ies'} for driver bone '{driver_bone}'")
        return {'FINISHED'}


class SMD_OT_ProcBoneCopyAll(Operator):
    bl_idname      = "smd.proc_bone_copy_all"
    bl_label       = get_id('op_proc_bone_copy_all')
    bl_description = get_id('op_proc_bone_copy_all_tip')
    bl_options     = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        arm_ob = get_armature(context.object)
        if not arm_ob:
            return False
        return len(arm_ob.data.vs.proc_bones) > 0

    def execute(self, context):
        global _proc_bone_clipboard
        arm_ob = get_armature(context.object)
        avs    = arm_ob.data.vs
        _proc_bone_clipboard = [_proc_entry_to_dict(e) for e in avs.proc_bones]
        n = len(_proc_bone_clipboard)
        self.report({'INFO'}, f"Copied {n} proc bone entr{'y' if n == 1 else 'ies'}")
        return {'FINISHED'}


class SMD_OT_ProcBonePasteEntries(Operator):
    bl_idname      = "smd.proc_bone_paste_entries"
    bl_label       = get_id('op_proc_bone_paste_entries')
    bl_description = get_id('op_proc_bone_paste_entries_tip')
    bl_options     = {'REGISTER', 'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return bool(_proc_bone_clipboard) and bool(get_armature(context.object))

    def execute(self, context):
        arm_ob = get_armature(context.object)
        avs    = arm_ob.data.vs
        for d in _proc_bone_clipboard:
            _proc_entry_from_dict(avs.proc_bones.add(), d)
        avs.proc_bones_index = len(avs.proc_bones) - 1
        n = len(_proc_bone_clipboard)
        self.report({'INFO'}, f"Pasted {n} proc bone entr{'y' if n == 1 else 'ies'}")
        return {'FINISHED'}


def _copy_rotation_offset(src, pb, arm_ob):
    """Copy rotation-offset settings from bone.vs `src` onto pose bone pb.

    rotation_copy_target and the offset values are rest-pose dependent, so when the
    source follows a copy target we recompute the offset for pb's own rest matrix
    instead of copying the source's numbers verbatim. The target is looked up in
    arm_ob, so a cross-armature copy resolves against the destination skeleton. Uses
    dict-style assignment to bypass the update callbacks (which would recompute
    against the active bone)."""
    from ..props.armature import _compute_rotation_sync
    bvs = pb.bone.vs
    bvs.ignore_rotation_offset = src.ignore_rotation_offset
    tgt_name = src.rotation_copy_target
    target_pb = arm_ob.pose.bones.get(tgt_name) if (tgt_name and arm_ob) else None
    if target_pb is not None and target_pb != pb:
        bvs['rotation_copy_target'] = tgt_name
        euler = _compute_rotation_sync(pb, target_pb)
        bvs['export_rotation_offset_x'] = euler.x
        bvs['export_rotation_offset_y'] = euler.y
        bvs['export_rotation_offset_z'] = euler.z
    else:
        bvs['rotation_copy_target'] = ""
        bvs['export_rotation_offset_x'] = src.export_rotation_offset_x
        bvs['export_rotation_offset_y'] = src.export_rotation_offset_y
        bvs['export_rotation_offset_z'] = src.export_rotation_offset_z


def _copy_location_offset(src, pb):
    """Copy location-offset settings from bone.vs `src` onto pose bone pb.

    When the source uses armature space, the same armature-space offset is applied to
    each target and its local-space equivalent is recomputed from the target's own rest
    matrix. Local and armature-space values are kept in sync. Dict-style assignment
    bypasses the _sync_* update callbacks so we control the conversion explicitly."""
    from mathutils import Vector
    bvs = pb.bone.vs
    rot = pb.bone.matrix_local.to_3x3()
    bvs.ignore_location_offset = src.ignore_location_offset
    bvs['location_offset_in_armature_space'] = src.location_offset_in_armature_space
    if src.location_offset_in_armature_space:
        arm_vec = Vector((src.export_location_offset_arm_x,
                          src.export_location_offset_arm_y,
                          src.export_location_offset_arm_z))
        local_vec = rot.inverted() @ arm_vec
    else:
        local_vec = Vector((src.export_location_offset_x,
                            src.export_location_offset_y,
                            src.export_location_offset_z))
        arm_vec = rot @ local_vec
    bvs['export_location_offset_x'] = local_vec.x
    bvs['export_location_offset_y'] = local_vec.y
    bvs['export_location_offset_z'] = local_vec.z
    bvs['export_location_offset_arm_x'] = arm_vec.x
    bvs['export_location_offset_arm_y'] = arm_vec.y
    bvs['export_location_offset_arm_z'] = arm_vec.z


class SMD_OT_CopySourceBoneProps(Operator):
    bl_idname = "smd.copy_bone_props"
    bl_label = "Copy Source Bone Properties"
    bl_options = {"REGISTER", "UNDO"}

    copy_name: BoolProperty(name="Export Name", default=False, options={'SKIP_SAVE'})
    copy_rotation: BoolProperty(name="Export Rotation Offset", default=True, options={'SKIP_SAVE'})
    copy_location: BoolProperty(name="Export Location Offset", default=True, options={'SKIP_SAVE'})
    copy_jigglebone: BoolProperty(name="Jigglebone", default=False, options={'SKIP_SAVE'})
    to_invoke : BoolProperty(default=True, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return (
            context.mode == 'POSE'
            and context.active_pose_bone is not None
            and len(context.selected_pose_bones) > 1
        )

    def invoke(self, context, event):
        if self.to_invoke:
            self.copy_jigglebone = context.active_pose_bone.bone.vs.bone_is_jigglebone
            return context.window_manager.invoke_props_dialog(self)
        else:
            return self.execute(context)

    def draw(self, context):
        layout = self.layout
        layout.label(text="Properties to copy:")
        layout.prop(self, "copy_name")
        layout.prop(self, "copy_rotation")
        layout.prop(self, "copy_location")
        row = layout.row()
        row.prop(self, "copy_jigglebone")
        row.enabled = context.active_pose_bone.bone.vs.bone_is_jigglebone

    def execute(self, context) -> set:
        src = context.active_pose_bone.bone.vs

        props = []
        if self.copy_name:
            props.append('export_name')
        if self.copy_jigglebone:
            if not src.bone_is_jigglebone:
                self.report({'WARNING'}, "Active bone is not a jigglebone")
                return {'CANCELLED'}
            props += list(_JIGGLE_PROPS)

        if not props and not self.copy_rotation and not self.copy_location:
            self.report({'WARNING'}, "Nothing selected to copy")
            return {'CANCELLED'}

        targets = [pb for pb in context.selected_pose_bones if pb != context.active_pose_bone]
        for pb in targets:
            for prop in props:
                try:
                    setattr(pb.bone.vs, prop, getattr(src, prop))
                except AttributeError:
                    continue
            if self.copy_rotation:
                # pb.id_data is the target's own armature object, which may differ
                # from the active one when several armatures are in pose mode.
                _copy_rotation_offset(src, pb, pb.id_data)
            if self.copy_location:
                _copy_location_offset(src, pb)

        # Values are set dict-style above, so nothing dirties the viewport on its own.
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()

        self.report({'INFO'}, f"Copied bone properties to {len(targets)} bone(s)")
        return {'FINISHED'}


class SMD_OT_CopyJigglebonesFromArmature(Operator):
    bl_idname = "smd.copy_jigglebones_from_armature"
    bl_label = get_id("op_copy_jigglebones_from_armature")
    bl_description = get_id("op_copy_jigglebones_from_armature_tip")
    bl_options = {"REGISTER", "UNDO"}

    source_armature: StringProperty(
        name=get_id("op_copy_jigglebones_source_armature"),
        options={'SKIP_SAVE'})
    only_selected: BoolProperty(
        name=get_id("op_copy_jigglebones_only_selected"),
        description=get_id("op_copy_jigglebones_only_selected_tip"),
        default=False, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        # Object/Pose only; data bones aren't reliable in Edit mode.
        return context.mode in {'OBJECT', 'POSE'} and get_armature(context.object) is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        layout.prop_search(self, 'source_armature', bpy.data, 'objects')
        row = layout.row()
        row.prop(self, 'only_selected')
        # Selected-bones only makes sense in Pose mode.
        row.enabled = context.mode == 'POSE'

    def execute(self, context) -> set:
        tgt_arm = get_armature(context.object)
        if tgt_arm is None:
            self.report({'WARNING'}, "No target armature")
            return {'CANCELLED'}

        src_arm = bpy.data.objects.get(self.source_armature) if self.source_armature else None
        if src_arm is None or src_arm.type != 'ARMATURE':
            self.report({'WARNING'}, "Select a source armature to copy from")
            return {'CANCELLED'}
        if src_arm == tgt_arm:
            self.report({'WARNING'}, "Source and target armature are the same")
            return {'CANCELLED'}

        # Index source jigglebones by export name and by bone name.
        src_by_export = {}
        src_by_name = {}
        for sb in src_arm.data.bones:
            if not sb.vs.bone_is_jigglebone:
                continue
            src_by_name[sb.name] = sb
            exp = get_bone_exportname(sb)
            if exp:
                src_by_export.setdefault(exp, sb)

        if not src_by_name:
            self.report({'WARNING'}, "Source armature has no jigglebones")
            return {'CANCELLED'}

        if self.only_selected and context.mode == 'POSE':
            targets = [pb.bone for pb in (context.selected_pose_bones or [])]
        else:
            targets = list(tgt_arm.data.bones)

        count = 0
        for tbone in targets:
            # Export name takes priority, fall back to the regular bone name.
            match = src_by_export.get(get_bone_exportname(tbone)) or src_by_name.get(tbone.name)
            if match is None:
                continue
            for prop in _JIGGLE_PROPS:
                try:
                    setattr(tbone.vs, prop, getattr(match.vs, prop))
                except AttributeError:
                    continue
            count += 1

        if count == 0:
            self.report({'WARNING'}, "No matching bones found")
            return {'CANCELLED'}

        self.report({'INFO'}, f"Copied jigglebones to {count} bone(s)")
        return {'FINISHED'}


class SMD_OT_CopyBonePropsFromArmature(Operator):
    bl_idname = "smd.copy_bone_props_from_armature"
    bl_label = get_id("op_copy_bone_props_from_armature")
    bl_description = get_id("op_copy_bone_props_from_armature_tip")
    bl_options = {"REGISTER", "UNDO"}

    source_armature: StringProperty(
        name=get_id("op_copy_jigglebones_source_armature"),
        options={'SKIP_SAVE'})
    only_selected: BoolProperty(
        name=get_id("op_copy_jigglebones_only_selected"),
        description=get_id("op_copy_jigglebones_only_selected_tip"),
        default=False, options={'SKIP_SAVE'})
    copy_name: BoolProperty(name="Export Name", default=False, options={'SKIP_SAVE'})
    copy_rotation: BoolProperty(name="Export Rotation Offset", default=True, options={'SKIP_SAVE'})
    copy_location: BoolProperty(name="Export Location Offset", default=True, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        # Object/Pose only; data bones aren't reliable in Edit mode.
        return context.mode in {'OBJECT', 'POSE'} and get_armature(context.object) is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        layout.prop_search(self, 'source_armature', bpy.data, 'objects')
        row = layout.row()
        row.prop(self, 'only_selected')
        # Selected-bones only makes sense in Pose mode.
        row.enabled = context.mode == 'POSE'
        layout.separator()
        layout.label(text="Properties to copy:")
        layout.prop(self, "copy_name")
        layout.prop(self, "copy_rotation")
        layout.prop(self, "copy_location")

    def execute(self, context) -> set:
        tgt_arm = get_armature(context.object)
        if tgt_arm is None:
            self.report({'WARNING'}, "No target armature")
            return {'CANCELLED'}

        src_arm = bpy.data.objects.get(self.source_armature) if self.source_armature else None
        if src_arm is None or src_arm.type != 'ARMATURE':
            self.report({'WARNING'}, "Select a source armature to copy from")
            return {'CANCELLED'}
        if src_arm == tgt_arm:
            self.report({'WARNING'}, "Source and target armature are the same")
            return {'CANCELLED'}
        if not (self.copy_name or self.copy_rotation or self.copy_location):
            self.report({'WARNING'}, "Nothing selected to copy")
            return {'CANCELLED'}

        # Index source bones by export name and by bone name.
        src_by_export = {}
        src_by_name = {}
        for sb in src_arm.data.bones:
            src_by_name[sb.name] = sb
            exp = get_bone_exportname(sb)
            if exp:
                src_by_export.setdefault(exp, sb)

        if self.only_selected and context.mode == 'POSE':
            selected = {pb.name for pb in (context.selected_pose_bones or [])}
            targets = [pb for pb in tgt_arm.pose.bones if pb.name in selected]
        else:
            targets = list(tgt_arm.pose.bones)

        count = 0
        for pb in targets:
            # Export name takes priority, fall back to the regular bone name.
            match = src_by_export.get(get_bone_exportname(pb.bone)) or src_by_name.get(pb.name)
            if match is None:
                continue
            if self.copy_name:
                pb.bone.vs.export_name = match.vs.export_name
            if self.copy_rotation:
                # Resolve rotation_copy_target against the destination armature.
                _copy_rotation_offset(match.vs, pb, tgt_arm)
            if self.copy_location:
                _copy_location_offset(match.vs, pb)
            count += 1

        if count == 0:
            self.report({'WARNING'}, "No matching bones found")
            return {'CANCELLED'}

        # Values are set dict-style above, so nothing dirties the viewport on its own.
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()

        self.report({'INFO'}, f"Copied bone properties to {count} bone(s)")
        return {'FINISHED'}


class SMD_OT_ResetJiggleSimulation(Operator):
    bl_idname  = "smd.reset_simulation"
    bl_label   = get_id("op_reset_jiggle_simulation")
    bl_description = get_id('op_reset_jiggle_simulation_tip')

    def execute(self, context) -> set:
        _procbones_sim._states.clear()
        _procbones_sim._proc_trigger_cache.clear()
        _procbones_sim._restore_jiggle_bones()
        return {'FINISHED'}


class SMD_OT_AddAttachmentDisplayMesh(Operator):
    bl_idname = 'smd.add_attachment_display_mesh'
    bl_label = "Add Display Mesh Slot"
    bl_description = "Add an empty display mesh slot to this attachment"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob is not None and ob.type == 'EMPTY' and ob.vs.dmx_attachment

    def execute(self, context):
        vs = context.object.vs
        was_empty = len(vs.attachment_display_meshes) == 0
        vs.attachment_display_meshes.add()
        new_idx = len(vs.attachment_display_meshes) - 1
        vs.attachment_display_meshes_index = new_idx
        if was_empty:
            vs.attachment_display_mesh_render_index = new_idx
        return {'FINISHED'}


class SMD_OT_RemoveAttachmentDisplayMesh(Operator):
    bl_idname = 'smd.remove_attachment_display_mesh'
    bl_label = "Remove Display Mesh Slot"
    bl_description = "Remove the selected display mesh slot from this attachment"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        if ob is None or ob.type != 'EMPTY' or not ob.vs.dmx_attachment:
            return False
        vs = ob.vs
        return 0 <= vs.attachment_display_meshes_index < len(vs.attachment_display_meshes)

    def execute(self, context):
        vs = context.object.vs
        idx = vs.attachment_display_meshes_index
        vs.attachment_display_meshes.remove(idx)
        new_len = len(vs.attachment_display_meshes)
        vs.attachment_display_meshes_index = min(idx, new_len - 1)
        if vs.attachment_display_mesh_render_index == idx:
            vs.attachment_display_mesh_render_index = -1
        elif vs.attachment_display_mesh_render_index > idx:
            vs.attachment_display_mesh_render_index -= 1
        return {'FINISHED'}


class SMD_OT_SetAttachmentMeshRender(Operator):
    bl_idname = 'smd.set_attachment_mesh_render'
    bl_label = "Toggle Render"
    bl_description = "Set this mesh as the one rendered in the viewport (click again to disable)"
    bl_options = {'REGISTER', 'UNDO'}

    index : IntProperty(options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob is not None and ob.type == 'EMPTY' and ob.vs.dmx_attachment

    def execute(self, context):
        vs = context.object.vs
        if vs.attachment_display_mesh_render_index == self.index:
            vs.attachment_display_mesh_render_index = -1
        else:
            vs.attachment_display_mesh_render_index = self.index
        return {'FINISHED'}


class SMD_OT_RefreshAttachmentMesh(Operator):
    bl_idname = 'smd.refresh_attachment_mesh'
    bl_label = "Refresh Preview"
    bl_description = "Rebuild the attachment display mesh preview after editing the source mesh"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob is not None and ob.type == 'EMPTY' and ob.vs.dmx_attachment

    def execute(self, context):
        from .. import viewport_draw
        viewport_draw._attachment_mesh_cache.clear()
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()
        return {'FINISHED'}


class SMD_OT_MaterialPathAdd(Operator):
    bl_idname = 'smd.material_path_add'
    bl_label = "Add Material Path"
    bl_description = get_id("dmx_mat_path_add_tip")
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    def execute(self, context):
        vs = context.scene.vs
        vs.material_paths.add()
        vs.material_paths_index = len(vs.material_paths) - 1
        return {'FINISHED'}


class SMD_OT_MaterialPathRemove(Operator):
    bl_idname = 'smd.material_path_remove'
    bl_label = "Remove Material Path"
    bl_description = get_id("dmx_mat_path_remove_tip")
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        vs = context.scene.vs
        return 0 <= vs.material_paths_index < len(vs.material_paths)

    def execute(self, context):
        vs = context.scene.vs
        idx = vs.material_paths_index

        # Materials index into this collection, so shift every assignment that sits past
        # the removed entry. Anything pointing at the entry itself falls back to 0.
        for mat in bpy.data.materials:
            raw = mat.vs.get("material_path_index", 0)
            if isinstance(raw, int):
                assigned = raw
            else:
                try:
                    assigned = int(mat.vs.material_path_index)
                except ValueError:
                    assigned = 0
            if assigned > idx:
                mat.vs.material_path_index = str(assigned - 1)
            elif assigned == idx:
                mat.vs.material_path_index = '0'

        vs.material_paths.remove(idx)
        vs.material_paths_index = min(idx, len(vs.material_paths) - 1)
        return {'FINISHED'}


class SMD_OT_BoneNamePrefixAdd(Operator):
    bl_idname = 'smd.bone_name_prefix_add'
    bl_label = "Add Prefix"
    bl_description = "Add a bone name prefix preserved during Source 2 name sanitization"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    def execute(self, context):
        prefs = get_addon_prefs()
        if prefs is None:
            return {'CANCELLED'}
        prefs.bone_name_prefixes.add()
        prefs.bone_name_prefixes_index = len(prefs.bone_name_prefixes) - 1
        return {'FINISHED'}


class SMD_OT_BoneNamePrefixRemove(Operator):
    bl_idname = 'smd.bone_name_prefix_remove'
    bl_label = "Remove Prefix"
    bl_description = "Remove the selected bone name prefix"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        prefs = get_addon_prefs()
        return prefs is not None and 0 <= prefs.bone_name_prefixes_index < len(prefs.bone_name_prefixes)

    def execute(self, context):
        prefs = get_addon_prefs()
        idx = prefs.bone_name_prefixes_index
        prefs.bone_name_prefixes.remove(idx)
        prefs.bone_name_prefixes_index = min(idx, len(prefs.bone_name_prefixes) - 1)
        return {'FINISHED'}
