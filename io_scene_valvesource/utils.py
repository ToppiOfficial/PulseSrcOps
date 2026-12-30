#  Copyright (c) 2014 Tom Edwards contact@steamreview.org
#
# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

import bpy, struct, time, collections, contextlib, os, sys, builtins, itertools, dataclasses, typing, mathutils, re, math
from typing import Optional
# NB: `math` and `Optional` above are re-exported to every `from .utils import *`
# consumer in exports/ - they are used there without a local import.
from bpy.app.translations import pgettext
from bpy.app.handlers import depsgraph_update_post, load_post, persistent
from mathutils import Matrix, Vector
from math import radians, pi, ceil, floor
from io import TextIOWrapper
from . import datamodel
from . import keyvalues3

intsize = struct.calcsize("i")
floatsize = struct.calcsize("f")

rx90 = Matrix.Rotation(radians(90),4,'X')
ry90 = Matrix.Rotation(radians(90),4,'Y')
rz90 = Matrix.Rotation(radians(90),4,'Z')
ryz90 = ry90 @ rz90

rx90n = Matrix.Rotation(radians(-90),4,'X')
ry90n = Matrix.Rotation(radians(-90),4,'Y')
rz90n = Matrix.Rotation(radians(-90),4,'Z')

epsilon = Vector([0.0001] * 3)

implicit_bone_name = "blender_implicit"

# SMD types
REF = 0x1 # $body, $model, $bodygroup->studio (if before a $body or $model), $bodygroup, $lod->replacemodel
PHYS = 0x3 # $collisionmesh, $collisionjoints
ANIM = 0x4 # $sequence, $animation
FLEX = 0x6 # $model VTA


mesh_compatible = ('MESH', 'TEXT', 'FONT', 'SURFACE', 'META', 'CURVE')
modifier_compatible = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'LATTICE'}
shape_types = ('MESH' , 'SURFACE', 'CURVE')
MODE_MAP = {
    "OBJECT": "OBJECT",
    "EDIT_ARMATURE": "EDIT",
    "POSE": "POSE",
    "EDIT_MESH": "EDIT",
    "SCULPT": "SCULPT",
    "VERTEX_PAINT": "VERTEX_PAINT",
    "PAINT_VERTEX": "VERTEX_PAINT",
    "PAINT_WEIGHT": "WEIGHT_PAINT",
    "WEIGHT_PAINT": "WEIGHT_PAINT",
    "PAINT_TEXTURE": "TEXTURE_PAINT",
    "TEXTURE_PAINT": "TEXTURE_PAINT"
}

exportable_types = list((*mesh_compatible, 'ARMATURE'))
exportable_types = tuple(exportable_types)

axes = (('X','X',''),('Y','Y',''),('Z','Z',''))
axes_forward = (('-X','-X',''),('-Y','-Y',''),('-Z','-Z',''),('X','X',''),('Y','Y',''),('Z','Z',''))
axes_lookup = { 'X':0, 'Y':1, 'Z':2 }
axes_lookup_source2 = { 'X':1, 'Y':2, 'Z':3 }

bonename_direction_map = {
    '.L': '.R', '_L': '_R', 'Left': 'Right', '_Left': '_Right', '.Left': '.Right', 'L_': 'R_', 'L.': 'R.', 'L ': 'R ',
    '.R': '.L', '_R': '_L', 'Right': 'Left', '_Right': '_Left', '.Right': '.Left', 'R_': 'L_', 'R.': 'L.', 'R ': 'L '
}

hitbox_group = [
    ('0', 'Generic', 'the default group of hitboxes, appears White in HLMV'),
    ('1', 'Head', 'Used for human NPC heads and to define where the player sits on the vehicle.mdl, appears Red in HLMV'),
    ('2', 'Chest', 'Used for human NPC midsection and chest, appears Green in HLMV'),
    ('3', 'Stomach', 'Used for human NPC stomach and pelvis, appears Yellow in HLMV'),
    ('4', 'Left Arm', 'Used for human Left Arm, appears Deep Blue in HLMV'),
    ('5', 'Right Arm', 'Used for human Right Arm, appears Bright Violet in HLMV'),
    ('6', 'Left Leg', 'Used for human Left Leg, appears Bright Cyan in HLMV'),
    ('7', 'Right Leg', 'Used for human Right Leg, appears White like the default group in HLMV (Orange in Garry\'s Mod'),
    ('8', 'Neck', 'Used for human neck (to fix penetration to head from behind), appears Orange in HLMV (In all games since CS:GO)'),
]

class ExportFormat:
    SMD = 1
    DMX = 2

# Engine only separates GoldSrc from Source - which Source engine a DMX targets is
# carried by dmx_format's compiler suffix, not by a second engine setting.
export_formats_by_engine = {
    'GOLDSRC': ('SMD',),
    'SOURCE': ('SMD', 'DMX'),
}

class Compiler:
    UNKNOWN = 0
    STUDIOMDL = 1 # Source 1 (studiomdl / PulseModel)
    RESOURCECOMPILER = 2 # Source 2 pre-Alyx (Dota 2)
    MODELDOC = 3 # Source 2 post-Alyx (Alyx / CS2 / Deadlock)

# Model 22 is shared by all three compilers, so dmx_format carries the compiler as a
# suffix: bare '22' is Source 1 (PulseModel), '22_resourcecompiler' and '22_modeldoc'
# are Source 2. This suffix is the single source of truth for State.compiler.
compiler_suffixes = {'': Compiler.STUDIOMDL, 'resourcecompiler': Compiler.RESOURCECOMPILER, 'modeldoc': Compiler.MODELDOC}
compiler_to_suffix = {v: (f"_{k}" if k else "") for k, v in compiler_suffixes.items()}


def pulsemodel_compiler_enabled():
    vs = bpy.context.scene.vs
    return vs.engine == 'SOURCE' and vs.dmx_format == '22'


def pulsemodel_vertex_data_enabled():
    return pulsemodel_compiler_enabled() and bpy.context.scene.vs.export_format == 'DMX'

@dataclasses.dataclass(frozen = True)
class dmx_version:
    encoding : int
    format : int
    title : str = dataclasses.field(default="Unnamed", hash=False, compare=False)

    compiler : int = Compiler.STUDIOMDL

    @property
    def format_enum(self): return str(self.format) + compiler_to_suffix.get(self.compiler, "")

# Game presets: id -> (label, engine, dmx_encoding, dmx_format). Picking one just writes
# scene.vs.engine/dmx_encoding/dmx_format - there is no auto-detection. Engine is
# 'GOLDSRC' or 'SOURCE'; Source 2 games are identified by their dmx_format suffix.
game_presets = {
    'HL1':        ("Half-Life",                     'GOLDSRC', '2', '1'),
    'HL2':        ("Half-Life 2",                   'SOURCE', '2', '1'),
    'SDK2013SP':  ("Source SDK Base 2013 SP",       'SOURCE', '2', '1'),
    'SDK2013MP':  ("Source SDK Base 2013 MP",       'SOURCE', '2', '1'),
    'L4D1':       ("Left 4 Dead",                   'SOURCE', '4', '15'),
    'L4D2':       ("Left 4 Dead 2",                 'SOURCE', '4', '15'),
    'ALIENSWARM': ("Alien Swarm",                   'SOURCE', '5', '18'),
    'PORTAL2':    ("Portal 2",                      'SOURCE', '5', '18'),
    'CSGO':       ("Counter-Strike: Global Offensive", 'SOURCE', '5', '18'),
    'SFM':        ("Source Filmmaker",              'SOURCE', '5', '18'),
    'DOTA2':      ("Dota 2",                        'SOURCE', '9', '22_resourcecompiler'),
    'HLA':        ("Half-Life: Alyx",               'SOURCE', '9', '22_modeldoc'),
    'CS2':        ("Counter-Strike 2",              'SOURCE', '9', '22_modeldoc'),
    'DEADLOCK':   ("Deadlock",                      'SOURCE', '9', '22_modeldoc'),
}

def getAllDataNameTranslations(string : str) -> set[str]:
    """Read data-name translations without changing Blender's language."""
    import gettext

    if not bpy.app.translations.locales:
        return {string}

    translations = {string, bpy.app.translations.pgettext_data(string)}
    locale_dir = bpy.utils.system_resource('DATAFILES', path='locale')
    if not locale_dir:
        return translations

    for language in os.listdir(locale_dir):
        catalog_path = os.path.join(locale_dir, language, 'LC_MESSAGES', 'blender.mo')
        try:
            with open(catalog_path, 'rb') as catalog_file:
                catalog = gettext.GNUTranslations(catalog_file)
            translations.add(catalog.gettext(string))
        except (OSError, EOFError, ValueError, struct.error):
            continue

    return translations

class _StateMeta(type): # class properties are not supported below Python 3.9, so we use a metaclass instead
    def __init__(cls, *args, **kwargs):
        cls._exportableObjects = set()
        cls.last_export_refresh = 0
        cls._gamePathValid = False
        cls._legacySlotTranslations = getAllDataNameTranslations("Legacy Slot")

    @property
    def exportableObjects(cls) -> set[int]: return cls._exportableObjects

    @property
    def datamodelEncoding(cls):
        enc = bpy.context.scene.vs.dmx_encoding
        return 1 if enc == 'kv2' else int(enc)

    @property
    def use_kv2(cls): return bpy.context.scene.vs.dmx_encoding == 'kv2'

    @property
    def datamodelFormat(cls): return int(bpy.context.scene.vs.dmx_format.split("_")[0])

    @property
    def compiler(cls): return compiler_suffixes.get(bpy.context.scene.vs.dmx_format.partition("_")[2], Compiler.STUDIOMDL)

    @property
    def exportFormat(cls):
        fmt = bpy.context.scene.vs.export_format
        return ExportFormat.DMX if fmt == 'DMX' and cls.datamodelEncoding != 0 else ExportFormat.SMD

    @property
    def gamePath(cls):
        return cls._rawGamePath if cls._gamePathValid else None

    @property
    def legacySlotNames(cls): return cls._legacySlotTranslations

    @property
    def _rawGamePath(cls):
        if bpy.context.scene.vs.game_path:
            return os.path.abspath(os.path.join(bpy.path.abspath(bpy.context.scene.vs.game_path),''))
        else:
            return os.getenv('vproject')

class State(metaclass=_StateMeta):
    @classmethod
    def update_scene(cls, scene : bpy.types.Scene | None = None):
        scene = scene or bpy.context.scene
        assert(scene)
        cls._exportableObjects = set([ob.session_uid for ob in scene.objects if ob.type in exportable_types and not (ob.type == 'CURVE' and ob.data.bevel_depth == 0 and ob.data.extrude == 0)])
        make_export_list(scene)
        for arm_obj in (ob for ob in scene.objects if ob.type == 'ARMATURE'):
            avs = arm_obj.data.vs
            if _sync_object_entries(avs.arm_attachment_entries, get_attachments(arm_obj)):
                avs.arm_attachment_index = min(avs.arm_attachment_index, len(avs.arm_attachment_entries) - 1)
            if _sync_bone_entries(avs.arm_jigglebone_entries, get_jigglebones(arm_obj)):
                avs.arm_jigglebone_index = min(avs.arm_jigglebone_index, len(avs.arm_jigglebone_entries) - 1)
        for col in bpy.data.collections:
            seen = set()
            members = []
            for ob in get_collection_export_objects(col):
                if ob and ob.session_uid not in seen:
                    seen.add(ob.session_uid)
                    members.append(ob)
            members.sort(key=lambda o: o.name.lower())
            _sync_object_entries(col.vs.export_object_entries, members)
        cls.last_export_refresh = time.time()
    
    @staticmethod
    @persistent
    def _onDepsgraphUpdate(scene : bpy.types.Scene):
        if scene == bpy.context.scene:
            # Export list refresh
            if time.time() - State.last_export_refresh > 0.25:
                State.update_scene(scene)

    @staticmethod
    @persistent
    def _onLoad(_):
        State.update_scene()
        State._validateGamePath()

    @classmethod
    def hook_events(cls):
        if cls._onDepsgraphUpdate not in depsgraph_update_post:
            depsgraph_update_post.append(cls._onDepsgraphUpdate)
            load_post.append(cls._onLoad)

    @classmethod
    def unhook_events(cls):
        if cls._onDepsgraphUpdate in depsgraph_update_post:
            depsgraph_update_post.remove(cls._onDepsgraphUpdate)
            load_post.remove(cls._onLoad)

    @staticmethod
    def onGamePathChanged(props,context):
        if props == context.scene.vs:
            State._validateGamePath()

    @classmethod
    def _validateGamePath(cls):
        if cls._rawGamePath:
            for anchor in ["gameinfo.txt", "addoninfo.txt", "gameinfo.gi"]:
                if os.path.exists(os.path.join(cls._rawGamePath,anchor)):
                    cls._gamePathValid = True
                    return
        cls._gamePathValid = False

def print(*args, newline=True, debug_only=False):
    if not debug_only or bpy.app.debug_value > 0:
        builtins.print(" ".join([str(a) for a in args]).encode(sys.getdefaultencoding()).decode(sys.stdout.encoding or sys.getdefaultencoding()), end= "\n" if newline else "", flush=True)

def get_id(str_id: str, format_string: bool = False, data: bool = False) -> str:
    from . import translations
    out = translations.ids.get(str_id, "")
    if out is None:
        return ""
    if format_string or (data and bpy.context.preferences.view.use_translate_new_dataname):
        return typing.cast(str, pgettext(out))
    else:
        return out

def get_active_exportable(context = None):
    if not context: context = bpy.context
    
    if not context.scene.vs.export_list_active < len(context.scene.vs.export_list):
        return None

    return context.scene.vs.export_list[context.scene.vs.export_list_active]

def get_material_path(scene, matdata = None) -> str:
    """Resolve the DMX material path a material exports under. Materials point at an entry
    in scene.vs.material_paths by index; anything out of range falls back to the first."""
    paths = scene.vs.material_paths
    if not len(paths):
        return ""
    index = 0
    if matdata:
        raw = matdata.vs.get("material_path_index", 0)
        if isinstance(raw, int):
            index = raw
        else:
            try:
                index = int(matdata.vs.material_path_index)
            except ValueError:
                index = 0
    if not 0 <= index < len(paths):
        index = 0
    return paths[index].path


def split_material_path(path: str) -> tuple[str, str]:
    """Split a material name or mtlName into its folder and file name."""
    folder, _, name = path.strip().replace('\\', '/').strip('/').rpartition('/')
    return folder.rstrip('/'), name


def get_material_export_path(scene, matdata, mat_name: str) -> str:
    """Full DMX path for a cleaned material name. A name that has its own folder is already
    complete, so the material's assigned path is not added to it."""
    if '/' in mat_name:
        return mat_name
    return os.path.join(get_material_path(scene, matdata), mat_name).replace("\\", "/")


def find_or_add_material_path(scene, path: str) -> int:
    """Index of path in scene.vs.material_paths, appending it if it isn't there yet."""
    path = path.strip().replace('\\', '/').strip('/')
    for i, item in enumerate(scene.vs.material_paths):
        if item.path == path:
            return i
    scene.vs.material_paths.add().path = path
    return len(scene.vs.material_paths) - 1


def export_timings_enabled() -> bool:
    prefs = get_addon_prefs()
    return bpy.app.debug_value > 0 or bool(prefs and getattr(prefs, "print_export_timings", False))

class BenchMarker:
    def __init__(self,indent = 0, prefix = None):
        self._indent = indent * 4
        self._prefix = "{}{}".format(" " * self._indent,prefix if prefix else "")
        self.quiet = not export_timings_enabled()
        self.reset()

    def reset(self):
        self._last = self._start = time.perf_counter()

    def report(self,label = None, threshold = 0.0):
        now = time.perf_counter()
        elapsed = now - self._last
        if threshold and elapsed < threshold: return

        if not self.quiet:
            prefix = "{} {}:".format(self._prefix, label if label else "")
            print("{}{:.4f}s".format(prefix.ljust(32 + self._indent), elapsed))
        self._last = now

    def current(self):
        return time.perf_counter() - self._last
    def total(self):
        return time.perf_counter() - self._start

def smdBreak(line):
    line = line.rstrip('\n')
    return line == "end" or line == ""
    
def smdContinue(line):
    return line.startswith("//")

def getDatamodelQuat(blender_quat):
    return datamodel.Quaternion([blender_quat[1], blender_quat[2], blender_quat[3], blender_quat[0]])


def getDatamodelScale(matrix, divisor=None):  # THIS IS ABSOLUTE BS!
    """Average a matrix's decomposed scale into the single uniform float DmeTransform wants.

    divisor cancels a scale that is already accounted for elsewhere - a root bone's matrix
    carries the armature object's scale, which is baked into positions and must not be
    written again as a transform scale."""
    s = matrix.to_scale()
    comps = [s.x, s.y, s.z]
    if divisor and all(divisor):
        comps = [c / d for c, d in zip(comps, divisor)]
    avg = sum(comps) / 3.0
    rounded = round(avg, 6)
    # never let a small-but-real scale round away to zero - that collapses the mesh
    return rounded if rounded != 0.0 or avg == 0.0 else avg

def getCorrectiveShapeSeparator(): return '__' if State.compiler == Compiler.MODELDOC else '_'

vertex_maps = {
    "valvesource_vertex_paint":  "VertexPaintTintColor$0",
    "valvesource_vertex_blend":  "VertexPaintBlendParams$0",
    "valvesource_vertex_blend1": "VertexPaintBlendParams1$0", # ???
}

# Per vertex Source 2 DMX maps
vertex_float_maps = [
    "cloth_enable",
    "cloth_animation_attract",
    "cloth_animation_force_attract",
    "cloth_goal_strength",
    "cloth_goal_strength_v2",
    "cloth_goal_damping",
    "cloth_drag",
    "cloth_drag_v2",
    "cloth_mass",
    "cloth_gravity",
    "cloth_gravity_z",
    "cloth_collision_radius",
    "cloth_ground_collision",
    "cloth_ground_friction",
    "cloth_use_rods",
    "cloth_make_rods",
    "cloth_anchor_free_rotate",
    "cloth_volumetric",
    "cloth_suspenders",
    "cloth_bend_stiffness",
    "cloth_stray_radius_inv",
    "cloth_stray_radius",
    "cloth_stray_radius_stretchiness",
    "cloth_antishrink",
    "cloth_shear_resistance",
    "cloth_stretch",
    "cloth_friction"

    # TODO add way to set up groups manually
    # cloth_collision_layer_%d - 0 through 15
    # cloth_vertex_set_%s - name
]

# Cloth map grouping for UI organization (based on Valve's Source 2 cloth attribute documentation)
cloth_map_groups = {
    "Enable": ["cloth_enable"],
    "Simulation Control": ["cloth_mass", "cloth_drag", "cloth_drag_v2", "cloth_gravity", "cloth_gravity_z", "cloth_friction"],
    "Physical Properties": ["cloth_bend_stiffness", "cloth_stretch", "cloth_shear_resistance", "cloth_antishrink"],
    "Constraints & Goals": ["cloth_goal_strength", "cloth_goal_strength_v2", "cloth_goal_damping"],
    "Animation": ["cloth_animation_attract", "cloth_animation_force_attract"],
    "Collision & Interaction": ["cloth_collision_radius", "cloth_ground_collision", "cloth_ground_friction"],
    "Structure": ["cloth_use_rods", "cloth_make_rods", "cloth_volumetric", "cloth_suspenders"],
    "Advanced": ["cloth_stray_radius_inv", "cloth_stray_radius", "cloth_stray_radius_stretchiness", "cloth_anchor_free_rotate"],
}

def findDmxClothVertexGroups(ob):
    groups = []
    for vgroup in ob.vertex_groups:
        if vgroup.name in vertex_float_maps:
            groups.append(vgroup)

        elif vgroup.name.startswith("cloth_collision_layer_"):
            for n in range(16):
                if vgroup.name == f"cloth_collision_layer_{n}":
                    groups.append(vgroup)
                    break

        elif vgroup.name.startswith("cloth_vertex_set_"):
            groups.append(vgroup)

    return groups

def getDmxKeywords(format_version):
    if format_version >= 22:
        return {
          'pos': "position$0", 'norm': "normal$0", 'wrinkle':"wrinkle$0",
          'balance':"balance$0", 'weight':"blendweights$0", 'weight_indices':"blendindices$0"
          }
    else:
        return { 'pos': "positions", 'norm': "normals", 'wrinkle':"wrinkle",
          'balance':"balance", 'weight':"jointWeights", 'weight_indices':"jointIndices" }

def count_exports(context):
    num = 0
    for exportable in context.scene.vs.export_list:
        if exportable.prefab_type:
            continue
        item = exportable.item
        if item and item.vs.export and (type(item) != bpy.types.Collection or (not item.vs.mute and not is_bypassed_into_parent(item))):
            num += 1
    return num

def _iter_action_keyframe_times(ad : bpy.types.AnimData):
    if not ad or not ad.action:
        return []
    try:
        channelbag = ad.action.layers[0].strips[0].channelbag(ad.action_slot)
    except (IndexError, AttributeError):
        return []
    if channelbag is None:
        return []
    return [kf.co.x for fcurve in channelbag.fcurves for kf in fcurve.keyframe_points]

def animationFrameRange(ad : bpy.types.AnimData):
    # (first_frame, length) for the current action/slot. `first_frame` is the frame the
    # action's earliest keyframe sits on; `length` is the whole-frame span from first to
    # last keyframe. Callers must sample scene frames first_frame .. first_frame+length
    # (NOT 0 .. length) so actions that don't start on frame 0 export their real motion
    # instead of a held first frame. Returns (0, 0) when there are no keyframes.
    times = _iter_action_keyframe_times(ad)
    if not times:
        return 0, 0
    first = floor(min(times))
    return first, ceil(max(times)) - first

def getFileExt(flex=False, anim=False):
    fmt = bpy.context.scene.vs.export_format
    if State.datamodelEncoding != 0 and fmt == 'DMX':
        return ".dmx"
    else:
        if flex: return ".vta"
        else: return ".smd"

# rounds to 6 decimal places, converts between "1e-5" and "0.000001", outputs str
def getSmdFloat(fval):
    return "{:.6f}".format(float(fval))

def getSmdVec(iterable):
    return " ".join([getSmdFloat(val) for val in iterable])

def appendExt(path,ext):
    if not path.lower().endswith("." + ext) and not path.lower().endswith(".dmx"):
        path += "." + ext
    return path

def printTimeMessage(start_time,name,job,type="SMD"):
    elapsedtime = int(time.time() - start_time)
    if elapsedtime == 1:
        elapsedtime = "1 second"
    elif elapsedtime > 1:
        elapsedtime = str(elapsedtime) + " seconds"
    else:
        elapsedtime = "under 1 second"

    print(type,name,"{}ed in".format(job),elapsedtime,"\n")

def getUpAxisMat(axis):
    match axis.upper():
        case 'X':
            return Matrix.Rotation(-pi/2, 4, 'Y')
        case 'Y':
            return Matrix.Rotation(pi/2, 4, 'X')
        case 'Z':
            return Matrix()
        case _:
            raise AttributeError("getUpAxisMat got invalid axis argument '{}'".format(axis))
    
def getUpAxisOffsetMat(axis, offset):
    match axis.upper():
        case 'X':
            return Matrix.Translation((0, 0, offset))
        case 'Y':
            return Matrix.Translation((0, 0, offset))
        case 'Z':
            return Matrix.Translation((0, 0, offset))
        case _:
            raise AttributeError("getUpAxisOffsetMat got invalid axis argument '{}'".format(axis))
    
def getForwardAxisMat(axis: str) -> Matrix:
    """Return a rotation matrix that orients an object to face the specified forward direction."""
    match axis.upper():
        case 'X':
            return Matrix.Rotation(-pi / 2, 4, 'Z')
        case 'Y':
            return Matrix.Rotation(pi, 4, 'Z')
        case '-Y':
            return Matrix()
        case 'Z':
            return Matrix.Rotation(-pi / 2, 4, 'X')
        case '-X':
            return Matrix.Rotation(pi / 2, 4, 'Z')
        case '-Z':
            return Matrix.Rotation(pi / 2, 4, 'X')
        case _:
            raise AttributeError(f"getForwardAxisMat got invalid axis argument '{axis}'")

def getImportAxisMat(up_axis, forward_axis='-Y', up_axis_offset=0.0) -> Matrix:
    """Undoes the axis transform the exporter applies in bake.py, world scale aside.

    Export is up^-1 @ forward^-1 @ offset, so an import needs offset^-1 @ forward @ up.
    With the default -Y forward and no offset this reduces to getUpAxisMat(up_axis).
    """
    return (getUpAxisOffsetMat(up_axis, up_axis_offset).inverted()
            @ getForwardAxisMat(forward_axis)
            @ getUpAxisMat(up_axis))

def MakeObjectIcon(object,prefix=None,suffix=None):
    if not (prefix or suffix):
        raise TypeError("A prefix or suffix is required")

    if object.type == 'TEXT':
        type = 'FONT'
    else:
        type = object.type

    out = ""
    if prefix:
        out += prefix
    out += type
    if suffix:
        out += suffix
    return out

def removeObject(obj):
    d = obj.data
    type = obj.type

    if type == "ARMATURE":
        for child in obj.children:
            if child.type == 'EMPTY':
                removeObject(child)

    for collection in obj.users_collection:
        collection.objects.unlink(obj)
    if obj.users == 0:
        if type == 'ARMATURE' and obj.animation_data:
            obj.animation_data.action = None # avoid horrible Blender bug that leads to actions being deleted

        bpy.data.objects.remove(obj)
        if d and d.users == 0:
            if type == 'MESH':
                bpy.data.meshes.remove(d)
            if type == 'ARMATURE':
                bpy.data.armatures.remove(d)

    return None if d else type
    
def select_only(ob):
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.mode_set(mode='OBJECT')
    if bpy.context.selected_objects:
        bpy.ops.object.select_all(action='DESELECT')
    ob.select_set(True)

def hasShapes(id, valid_only = True):
    def _test(id_):
        return bool(id_.type in shape_types and id_.data.shape_keys and len(id_.data.shape_keys.key_blocks))
    
    if type(id) == bpy.types.Collection:
        for _ in [ob for ob in get_collection_export_objects(id) if ob.vs.export and (not valid_only or ob.session_uid in State.exportableObjects) and _test(ob)]:
            return True
        return False
    else:
        return _test(id)

def countShapes(*objects):
    num_shapes = 0
    num_correctives = 0
    flattened_objects = []

    for ob in objects:
        if isinstance(ob, bpy.types.Collection):
            flattened_objects.extend(get_collection_export_objects(ob))
        elif hasattr(ob, '__iter__'):
            flattened_objects.extend(ob)
        else:
            flattened_objects.append(ob)

    for ob in [o for o in flattened_objects if o.vs.export and hasShapes(o)]:
        if ob.vs.flex_controller_mode == 'DME':
            num_shapes += sum(1 for fc in ob.vs.dme_flexcontrollers if fc.controller_name and fc.controller_name.strip())
            num_correctives += sum(1 for r in ob.vs.dme_flex_rules if r.rule_type == 'CORRECTIVE' and r.components.strip())
        else:
            if ob.data.shape_keys:
                for shape in ob.data.shape_keys.key_blocks[1:]:
                    if getCorrectiveShapeSeparator() in shape.name:
                        num_correctives += 1
                    else:
                        num_shapes += 1

    return num_shapes, num_correctives

def hasCurves(id):
    def _test(id_):
        return id_.type in ['CURVE','SURFACE','FONT']

    if type(id) == bpy.types.Collection:
        for _ in [ob for ob in get_collection_export_objects(id) if ob.vs.export and ob.session_uid in State.exportableObjects and _test(ob)]:
            return True
        return False
    else:
        return _test(id)

def is_mesh_compatible(ob : bpy.types.Object | None) -> bool:
    return bool(ob and hasattr(ob,'type') and ob.type in mesh_compatible)

def valvesource_vertex_maps(id) -> set[str]:
    """Returns all vertex colour maps which are recognised by the Tools."""
    def test(id_):
        if hasattr(id_.data,"vertex_colors"):
            return set(id_.data.vertex_colors.keys()).intersection(vertex_maps)
        else:
            return set()

    if type(id) == bpy.types.Collection:
        return set(itertools.chain(*(test(ob) for ob in get_collection_export_objects(id))))
    elif id.type == 'MESH':
        return test(id)
    else:
        return set()

def isConstraintDriven(ob : bpy.types.Object) -> bool:
    """True when an armature's pose comes from bone constraints rather than its own
    keyframes - a rig following another one. Such a rig has no action, so it has no frame
    range and no name to export under; SmdExporter._bake_constraint_poses bakes the
    constraint result into real actions before anything else looks at it."""
    if ob.type != 'ARMATURE':
        return False
    ad = ob.animation_data
    if ad and ad.action:
        return False
    return any(not c.mute for pb in ob.pose.bones for c in pb.constraints)

def constraintBakeSource(ob : bpy.types.Object):
    """The armature a constraint-driven rig follows, or None. The most-targeted one wins:
    such a rig usually also carries a few constraints aimed at helpers or at itself, and
    those must not outvote the rig actually supplying the motion."""
    targets = collections.Counter()
    for pb in ob.pose.bones:
        for c in pb.constraints:
            target = getattr(c, 'target', None)
            if not c.mute and target and target != ob and target.type == 'ARMATURE':
                targets[target] += 1
    return targets.most_common(1)[0][0] if targets else None

def constraintBakeAnimations(rig : bpy.types.Object, src : bpy.types.Object) -> list:
    """(action, slot, export name) for every animation a constraint-driven `rig` should
    produce, reading `rig`'s own action_selection mode against the rig that drives it."""
    ad = src.animation_data
    mode = rig.data.vs.action_selection
    if mode == 'FILTERED_ACTIONS':
        jobs = [(a, None) for a in actionsForFilter(rig.vs.action_filter)]
    elif mode == 'FILTERED' and ad and ad.action:
        jobs = [(ad.action, s) for s in actionSlotsForFilter(src)]
    elif ad and ad.action:
        jobs = [(ad.action, ad.action_slot)]
    else:
        jobs = []
    # A single-slot action's slot is just named after the rig holding it, which says nothing
    # about the animation - only fall back to slot names when one action holds several.
    return [(a, s, s.name_display if s and len(a.slots) > 1 else a.name) for a, s in jobs if a]

def actionSlotsForFilter(obj : bpy.types.Object):
    from fnmatch import fnmatch
    if not obj.animation_data:
        return list()
    return list([slot for slot in obj.animation_data.action_suitable_slots if fnmatch(slot.name_display, obj.vs.action_filter)] if obj.vs.action_filter else obj.animation_data.action_suitable_slots)

def actionsForFilter(filter):
    import fnmatch
    return list([action for action in bpy.data.actions if action.users and fnmatch.fnmatch(action.name, filter)])

def _procBoneSlotDisplayName(action, slot_name : str):
    """Mirror procbones_sim._find_action_slot, but return the slot's display name so it
    can be compared against what the exporter iterates. An entry naming no slot, or a
    slot that no longer exists, resolves to nothing - it drives no procedural bone, so
    it must not suppress any animation."""
    if not slot_name:
        return None
    for s in getattr(action, 'slots', ()):
        if slot_name in (s.identifier, s.name_display, getattr(s, 'name', '')):
            return s.name_display
    return None

def procBoneTriggerSlotNames(arm_ob : bpy.types.Object) -> set:
    """Display names of the action slots that drive one of `arm_ob`'s procedural bones.
    Only slots of the action currently assigned to `arm_ob` can collide, so entries
    pointing at another action are ignored."""
    ad = getattr(arm_ob, 'animation_data', None)
    if not ad or not ad.action or arm_ob.type != 'ARMATURE':
        return set()
    names = (_procBoneSlotDisplayName(ad.action, e.action_slot_name)
             for e in arm_ob.data.vs.proc_bones
             if e.proc_type == 'TRIGGER' and e.action == ad.action)
    return {n for n in names if n}

def procBoneTriggerActionNames(arm_ob : bpy.types.Object) -> set:
    """Names of the actions that drive one of `arm_ob`'s procedural bones."""
    if arm_ob.type != 'ARMATURE':
        return set()
    return {e.action.name for e in arm_ob.data.vs.proc_bones
            if e.proc_type == 'TRIGGER' and e.action}

def isProcBoneAnimSkipped(arm_ob : bpy.types.Object, action_name : str, slot_name : str = None) -> bool:
    """True when this animation only exists to drive a procedural bone and the armature
    is not set to export those."""
    if getattr(arm_ob, 'type', None) != 'ARMATURE' or arm_ob.data.vs.export_proc_bone_actions:
        return False
    if slot_name is not None:
        return slot_name in procBoneTriggerSlotNames(arm_ob)
    return action_name in procBoneTriggerActionNames(arm_ob)

def actionSlotExportName(animData : bpy.types.AnimData):
    """For use only when exporting a single action slot"""
    slot_name = animData.action_slot.name_display
    return animData.action.name if slot_name in State.legacySlotNames else slot_name

def shouldExportGroup(group):
    return group.vs.export and not group.vs.mute and not is_bypassed_into_parent(group)

def get_collection_parent_collection(col) -> bpy.types.Collection | None:
    """Return the collection that directly contains `col`, or None if `col` is
    only linked to the scene root (i.e. it is a top-level group)."""
    for parent in bpy.data.collections:
        if parent != col and col.name in parent.children:
            return parent
    return None

def is_bypassed_into_parent(col) -> bool:
    """True when `col` has 'bypass' enabled and there is a parent collection to
    fold it into. Top-level bypassed collections behave as normal groups."""
    return col.vs.bypass and get_collection_parent_collection(col) is not None

def _collection_own_export_objects(col) -> list[bpy.types.Object]:
    result = list(col.objects)
    for child in col.children:
        if child.vs.bypass:
            result.extend(_collection_own_export_objects(child))
    return result

def get_collection_export_objects(col) -> list[bpy.types.Object]:
    """The objects that belong to `col` for export purposes: its own objects
    plus, recursively, the objects of any child collections marked 'bypass'
    (those fold into this group instead of exporting separately)."""
    result = _collection_own_export_objects(col)
    # Embedded mode writes collision as DmePhysicsShape in the model DMX, so COLLISION
    # meshes rigged to this group's armature join it wherever they are collected.
    arms = {ob for ob in result if ob.type == 'ARMATURE'}
    if arms and prefab_mode_is_dme(bpy.context.scene):
        members = set(result)
        result.extend(ob for ob in bpy.context.scene.objects
                      if ob.type == 'MESH' and ob not in members
                      and getattr(ob.vs, 'mesh_type', 'DEFAULT') == 'COLLISION'
                      and get_armature(ob) in arms)
    return result

def hasFlexControllerSource(source):
    return bpy.data.texts.get(source) or os.path.exists(bpy.path.abspath(source))

def channelBagForNewActionSlot(obj : bpy.types.Object, name : str):
    ad = obj.animation_data_create()
    if not ad.action:
        ad.action = bpy.data.actions.new(obj.name)
    slot = ad.action.slots.new(id_type='OBJECT', name=name)
    ad.action_slot = slot

    layer = ad.action.layers.new(name) if not ad.action.layers else ad.action.layers[0]
    strip = layer.strips.new(type='KEYFRAME') if not layer.strips else layer.strips[0]
    return typing.cast(bpy.types.ActionChannelbag, strip.channelbag(slot, ensure=True))

def getExportablesForObject(ob):
    # objects can be reallocated between yields, so capture the ID locally
    ob_session_uid = ob.session_uid
    seen = set()

    # Prefab rows are synthetic and share their armature's session_uid, so they are
    # excluded from both the iteration and the termination count.
    def _real_count():
        return sum(1 for e in bpy.context.scene.vs.export_list if not e.prefab_type)

    while len(seen) < _real_count():
        # Handle the exportables list changing between yields by re-evaluating the whole thing
        for exportable in bpy.context.scene.vs.export_list:
            if exportable.prefab_type:
                continue
            if not exportable.item:
                continue # Observed only in Blender release builds without a debugger attached

            if exportable.session_uid in seen:
                continue
            seen.add(exportable.session_uid)

            if exportable.ob_type == 'COLLECTION' and not exportable.item.vs.mute and not is_bypassed_into_parent(exportable.item) and any(collection_item.session_uid == ob_session_uid for collection_item in get_collection_export_objects(exportable.item)):
                yield exportable
                break

            if exportable.session_uid == ob_session_uid:
                yield exportable
                break

# How to handle the selected object appearing in multiple collections?
# How to handle an armature with animation only appearing within a collection?
def getSelectedExportables():
    seen = set()
    for ob in bpy.context.selected_objects:
        for exportable in getExportablesForObject(ob):
            if not exportable.name in seen:
                seen.add(exportable.name)
                yield exportable

    if len(seen) == 0 and bpy.context.active_object:
        for exportable in getExportablesForObject(bpy.context.active_object):
            yield exportable

def _sync_object_entries(coll, objects) -> bool:
    current = {ob.session_uid for ob in objects if ob}
    stored  = {e.obj.session_uid for e in coll if e.obj}
    has_stale = any(not e.obj for e in coll)
    if current != stored or has_stale:
        coll.clear()
        for ob in objects:
            coll.add().obj = ob
        return True
    return False

def _sync_bone_entries(coll, bones) -> bool:
    current = {b.name for b in bones}
    stored  = {e.bone_name for e in coll}
    if current != stored:
        coll.clear()
        for b in bones:
            coll.add().bone_name = b.name
        return True
    return False

def make_export_list(scene: bpy.types.Scene):
    scene.vs.export_list.clear()

    def makeDisplayName(item, name=None):
        base = name if name else item.name
        anim = isinstance(item, bpy.types.Object) and item.type == 'ARMATURE'
        return sanitize_string(base, allow_unicode=True) + getFileExt(anim=anim)

    if not State.exportableObjects:
        return

    pending = []

    # Collections
    ungrouped_object_ids = State.exportableObjects.copy()

    group_members = {}
    absorbed = set()  # collision meshes another group pulls in (Embedded mode)
    for group in sorted(bpy.data.collections, key=lambda g: g.name.lower()):
        members = [obj for obj in get_collection_export_objects(group) if obj.session_uid in State.exportableObjects]
        group_members[group] = members
        if shouldExportGroup(group):
            own = set(_collection_own_export_objects(group))
            absorbed.update(obj.session_uid for obj in members if obj not in own)

    scene_groups = []
    for group, members in group_members.items():
        for obj in members:
            if not group.vs.mute and obj.type != 'ARMATURE' and obj.session_uid in ungrouped_object_ids:
                ungrouped_object_ids.remove(obj.session_uid)
        meshes = [obj for obj in members if obj.type != 'ARMATURE']
        if members and not (meshes and all(obj.session_uid in absorbed for obj in meshes)):
            scene_groups.append(group)

    for g in scene_groups:
        san_name = sanitize_string(g.name, allow_unicode=True)
        if g.vs.mute:
            label = "{} {}".format(san_name, pgettext(get_id("exportables_group_mute_suffix", True)))
        elif is_bypassed_into_parent(g):
            label = "{} {}".format(san_name, pgettext(get_id("exportables_group_bypass_suffix", True)))
        else:
            label = makeDisplayName(g)
        pending.append((0, label, "COLLECTION", "GROUP", None, g))

    # Ungrouped objects
    ungrouped_objects = sorted(
        (ob for ob in scene.objects if ob.session_uid in ungrouped_object_ids),
        key=lambda ob: ob.name.lower()
    )

    TYPE_BUCKET = {"ACTION_SLOT": 1, "ACTION": 2, "OBJECT": 3}

    for ob in ungrouped_objects:
        if ob.type == 'FONT':
            ob.vs.triangulate = True

        i_name = i_type = i_icon = None
        if ob.type == 'ARMATURE':
            ad = ob.animation_data
            # No assigned action means nothing to export - keep it off the list.
            if ad and ad.action:
                i_icon = i_type = "ACTION_SLOT"
                if ob.data.vs.action_selection != 'CURRENT':
                    export_slots = ob.data.vs.action_selection == 'FILTERED'
                    if export_slots:
                        exportables_count = len([s for s in actionSlotsForFilter(ob)
                                                 if not isProcBoneAnimSkipped(ob, None, s.name_display)])
                    else:
                        exportables_count = len([a for a in actionsForFilter(ob.vs.action_filter)
                                                 if not isProcBoneAnimSkipped(ob, a.name)])
                    # Keep the row even when the filter matches nothing, otherwise the
                    # armature vanishes from the list and the filter can't be recovered.
                    if not export_slots or (ob.vs.action_filter and ob.vs.action_filter != "*"):
                        i_name = get_id("exportables_arm_filter_result", True).format(ob.name, ob.vs.action_filter, exportables_count)
                    else:
                        i_name = get_id("exportables_arm_no_slot_filter", True).format(ob.name, exportables_count)
                elif ad.action_slot:
                    i_name = makeDisplayName(ob, actionSlotExportName(ad))
                else:
                    # CURRENT mode with no active slot: keep the row so its action
                    # settings stay reachable instead of the row disappearing.
                    i_name = makeDisplayName(ob)
            else:
                # No action of its own, but its bone constraints follow a rig that has them.
                # Export bakes those out, so label the row the same way a keyframed armature
                # is labelled - the mode and count - and name where the motion comes from.
                bake_src = constraintBakeSource(ob) if isConstraintDriven(ob) else None
                if bake_src:
                    i_icon = i_type = "ACTION_SLOT"
                    jobs = constraintBakeAnimations(ob, bake_src)
                    label = get_id("exportables_arm_bake_source", True).format(ob.name, bake_src.name)
                    if ob.data.vs.action_selection == 'CURRENT':
                        i_name = makeDisplayName(ob, jobs[0][2]) if jobs else label
                    elif ob.data.vs.action_selection == 'FILTERED' and ob.vs.action_filter in ("", "*"):
                        i_name = get_id("exportables_arm_no_slot_filter", True).format(label, len(jobs))
                    else:
                        i_name = get_id("exportables_arm_filter_result", True).format(
                            label, ob.vs.action_filter, len(jobs))
        else:
            i_name = makeDisplayName(ob)
            i_icon = MakeObjectIcon(ob, prefix="OUTLINER_OB_")
            i_type = "OBJECT"

        if i_name:
            pending.append((TYPE_BUCKET[i_type], i_name, i_type, i_icon, ob, None))

    # Sort: type bucket first, then display name
    pending.sort(key=lambda p: (p[0], p[1].lower()))

    for _, name, ob_type, icon, obj, collection in pending:
        i = scene.vs.export_list.add()
        i.name = name
        i.ob_type = ob_type
        i.icon = icon
        if obj:
            i.obj = obj
        if collection:
            i.collection = collection

    # Prefab rows: one per available prefab type, for every armature in the scene
    # that has matching content. The persistent settings live on the armature data;
    # these rows are rebuilt every refresh.
    for arm in sorted((ob for ob in scene.objects if ob.type == 'ARMATURE'),
                      key=lambda a: a.name.lower()):
        avs = getattr(arm.data, 'vs', None)
        if avs is None:
            continue
        available = prefab_available_types(arm, scene)
        sync_prefab_items(avs, [t for t, _ in available])
        for ptype, count in available:
            icon, label = prefab_type_info[ptype]
            row = scene.vs.export_list.add()
            row.name = get_id("exportables_prefab_row", True).format(label, arm.name)
            row.ob_type = 'PREFAB'
            row.icon = icon
            row.obj = arm
            row.prefab_type = ptype
            row.prefab_count = count

def update_vmdl_container(container_class: str, nodes: list[keyvalues3.KVNode] | keyvalues3.KVNode, export_path: str | None = None,
                          to_clipboard: bool = False) -> keyvalues3.KVDocument | bool:
    """
    Insert or update node(s) into a container inside a KV3 RootNode.
    A node with the same name and class is updated, and its children are replaced only when the
    new node has some. Other nodes are appended.

    Args:
        container_class: _class of container (e.g., "JiggleBoneList" or "AnimConstraintList"/"ScratchArea").
        nodes: Single KVNode or list of KVNodes to insert.
        export_path: Filepath to load existing KV3 document if not clipboard.
        to_clipboard: If True, uses ScratchArea container instead of a file.

    Returns:
        KVDocument ready for writing or clipboard.
    """

    def open_and_parse_vmdl(filepath: str) -> keyvalues3.KVNode | None:
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError:
            return None
        
        try:
            parser = keyvalues3.KVParser(text)
            doc = parser.parse()

            root_node = doc.roots.get("rootNode")
            if not root_node or root_node.properties.get("_class") != "RootNode":
                return None
            return root_node

        except Exception:
            return None

    if not isinstance(nodes, list):
        nodes = [nodes]

    root = None
    if to_clipboard:
        root = keyvalues3.KVNode(_class="RootNode")
    else:
        if export_path and os.path.exists(export_path):
            root = open_and_parse_vmdl(export_path)

            if root is None:
                return False
        else:
            root = keyvalues3.KVNode(_class="RootNode")

    container = root.get(_class=container_class)
    if not container:
        container = keyvalues3.KVNode(_class=container_class)
        root.add_child(container)

    for node in nodes:
        node_name = node.properties.get("name")
        if node_name:
            node_class = node.properties.get("_class")
            # Attachments can be sorted into folders in ModelDoc.
            existing = container.get(recursive=node_class == "Attachment", _class=node_class, name=node_name)
            if existing:
                # These two have no Blender setting, so values set in ModelDoc stay.
                existing.properties.update({k: v for k, v in node.properties.items()
                                            if k not in ("weight", "ignore_rotation")})
                if node.children:
                    existing.children = list(node.children)
                continue

        container.add_child(node)

    kv_doc = keyvalues3.KVDocument()
    kv_doc.add_root("rootNode", root)
    return kv_doc

class Logger:
    def __init__(self):
        self.log_warnings = []
        self.log_errors = []
        self.startTime = time.time()

    def warning(self, *string):
        message = " ".join(str(s) for s in string)
        print(" WARNING:",message)
        self.log_warnings.append(message)

    def error(self, *string):
        message = " ".join(str(s) for s in string)
        print(" ERROR:",message)
        self.log_errors.append(message)
    
    def list_errors(self, menu, context):
        l = menu.layout
        if len(self.log_errors):
            for msg in self.log_errors:
                l.label(text="{}: {}".format(pgettext("Error").upper(), msg))
            l.separator()
        if len(self.log_warnings):
            for msg in self.log_warnings:
                l.label(text="{}: {}".format(pgettext("Warning").upper(), msg))

    def elapsed_time(self):
        return round(time.time() - self.startTime, 1)

    def errorReport(self,message):
        if len(self.log_errors) or len(self.log_warnings):
            message += get_id("exporter_report_suffix",True).format(len(self.log_errors),len(self.log_warnings))
            if not bpy.app.background:
                bpy.context.window_manager.popup_menu(self.list_errors,title=get_id("exporter_report_menu"))
            
            print("{} Errors and {} Warnings".format(len(self.log_errors),len(self.log_warnings)))
            for msg in self.log_errors: print("Error:",msg)
            for msg in self.log_warnings: print("Warning:",msg)
        
        self.report({'INFO'},message)
        print(message)

class SmdInfo:
    isDMX = 0 # version number, or 0 for SMD
    a : bpy.types.Object | None = None
    m : bpy.types.Object | None = None
    shapes = None
    g : bpy.types.Collection | None = None # Group being exported
    file : TextIOWrapper
    jobType = None
    startTime = 0.0
    in_block_comment = False
    rotMode = 'EULER' # for creating keyframes during import
    shapeNames : dict | None = None
    
    def __init__(self, jobName : str):
        self.jobName = jobName
        self.upAxis = bpy.context.scene.vs.up_axis
        self.forwardAxis = bpy.context.scene.vs.forward_axis
        self.upAxisOffset = bpy.context.scene.vs.up_axis_offset
        self.materials_used = set() # printed to the console for users' benefit

        # DMX stuff
        self.attachments = []
        self.meshes = []
        self.boneTransformIDs = {}

        # boneIDs contains the ID-to-name mapping of *this* SMD's bones.
        # - Key: integer ID
        # - Value: bone name (storing object itself is not safe)
        self.boneIDs = {}
        self.phantomParentIDs = {} # for bones in animation SMDs but not the ref skeleton

    @property
    def axisMat(self) -> Matrix:
        """Axis correction an import applies. A property rather than a cached value:
        a DMX file's own axisSystem can overwrite upAxis after the reader has started."""
        return getImportAxisMat(self.upAxis, self.forwardAxis, self.upAxisOffset)

class QcInfo:
    startTime = 0
    ref_mesh = None # for VTA import
    a = None
    origin = None
    upAxis = 'Z'
    upAxisMat = None
    numSMDs = 0
    makeCamera = False
    in_block_comment = False
    jobName = ""
    root_filedir = ""
    pending_combo_op = None  # deferred DmeCombinationOperator from a DMX $model import
    no_auto_dmx_rules = False  # $model noautodmxrules: ignore DMX flex, QC is sole source
    hboxset_name: str = ''  # first $hboxset encountered; '' means none seen yet
    # Flex accumulation  shared across all recursive readQC calls; applied once by outer call
    flex_target_mesh = None
    flex_target_combo_op = None
    flex_controllers_pending: list = None
    localvars_pending: list = None
    expressions_pending: list = None
    stereo_flex_names_pending: set = None

    def __init__(self):
        self.imported_smds = []
        self.vars = {}
        self.dir_stack = []
        self.search_dirs = []  # $addsearchdir, relative to the root QC folder
        self.rendermeshes = {}  # $rendermesh alias -> source file word
        # Every imported mesh with shape keys; global flex data is applied to all of them.
        self.flex_meshes = []
        # Every imported reference mesh, in import order. A decompiled VTA is indexed
        # against the whole model, so shape matching has to span all of them, not just
        # the ref_mesh that happened to be imported last.
        self.ref_meshes = []

    def cd(self):
        return os.path.join(self.root_filedir,*self.dir_stack)
        
class KeyFrame:
    def __init__(self):
        self.frame = None
        self.pos = self.rot = self.scale = False
        self.matrix = Matrix()

#
#   SCENE
#

def unhide_all(layer_col: bpy.types.LayerCollection):
    if layer_col is None:
        return

    layer_col.exclude = False
    layer_col.hide_viewport = False

    col = layer_col.collection
    col.hide_viewport = False
    col.hide_render = False

    for obj in col.objects:
        obj.hide_viewport = False
        obj.hide_render = False
        obj.hide_select = False
        
        if obj.hide_get():
            obj.hide_set(False)

    for child in layer_col.children:
        unhide_all(child)

#
#   VERTEX GROUPS
#

class VertexGroupNormalizer:
    def __init__(self, ob: bpy.types.Object, vgroup_limit: int = 4, clean_tolerance: float = 0.001):
        self.ob = ob
        self.vgroup_limit = vgroup_limit
        self.clean_tolerance = clean_tolerance
        self.arm = get_armature(ob)
        self.bone_names = {b.name for b in self.arm.data.bones if b.use_deform} if self.arm else set()

    def run(self):
        if not self.arm:
            return
        self.deform_idx = {i for i, vg in enumerate(self.ob.vertex_groups) if vg.name in self.bone_names}
        if not self.deform_idx:
            return
        self._clean_weights()
        self._limit_influence()
        self._normalize_weights()

    def _remove(self, to_remove: dict[int, list[int]]):
        # One C-API call per group instead of one per vertex.
        for group_idx, vert_indices in to_remove.items():
            self.ob.vertex_groups[group_idx].remove(vert_indices)

    def _clean_weights(self):
        deform_idx, tol = self.deform_idx, self.clean_tolerance
        to_remove: dict[int, list[int]] = collections.defaultdict(list)
        for v in self.ob.data.vertices:
            for g in v.groups:
                if g.group in deform_idx and g.weight < tol:
                    to_remove[g.group].append(v.index)
        self._remove(to_remove)

    def _limit_influence(self):
        deform_idx, limit = self.deform_idx, self.vgroup_limit
        to_remove: dict[int, list[int]] = collections.defaultdict(list)
        for v in self.ob.data.vertices:
            groups = [(g.group, g.weight) for g in v.groups if g.group in deform_idx]
            if len(groups) <= limit:
                continue
            groups.sort(key=lambda gw: -gw[1])
            for group_idx, _ in groups[limit:]:
                to_remove[group_idx].append(v.index)
        self._remove(to_remove)

    def _normalize_weights(self):
        deform_idx = self.deform_idx
        for v in self.ob.data.vertices:
            groups = [g for g in v.groups if g.group in deform_idx]
            total = sum(g.weight for g in groups)
            if total > 0 and total != 1.0:
                for g in groups:
                    g.weight = g.weight / total

#
#   GET
#

def get_hitboxes(ob):
    armature = get_armature(ob) if ob is not None else get_armature()
    if armature is None:
        return []
    avs = getattr(armature.data, 'vs', None)
    if avs is None:
        return []
    return list(avs.hitboxes)

def get_jigglebones(ob : bpy.types.Object | None) -> list[bpy.types.Bone | None]:
    armature = None
    if ob is None:
        armature = get_armature()
    else:
        armature = get_armature(ob)
        
    if armature is None: return []
    
    return [b for b in armature.data.bones if b.vs.bone_is_jigglebone]

def get_attachments(ob : bpy.types.Object | None) -> list[bpy.types.Object | None]:
    armature = None
    if ob is None:
        armature = get_armature()
    else:
        if ob.type == 'ARMATURE':
            armature = ob
        else:
            armature = get_armature(ob)
        
    if armature is None: return []
    
    attchs = []
    for ob in bpy.data.objects:
        if ob.type != 'EMPTY' or ob.parent is None or ob.parent != armature: continue
        if ob.parent_type == 'BONE' and not ob.parent_bone.strip(): continue
        if ob.parent_type not in {'BONE', 'OBJECT'}: continue
        if not ob.vs.dmx_attachment: continue
        
        attchs.append(ob)
        
    return attchs


# Display metadata for each prefab type: (icon, singular label). The default
# output filename suffix and file extension are resolved in export/prefab.py.
prefab_type_info = {
    'JIGGLEBONES':   ('BONE_DATA',        'Jigglebones'),
    'ATTACHMENTS':   ('EMPTY_ARROWS',     'Attachments'),
    'HITBOXES':      ('MESH_CUBE',        'Hitboxes'),
    'PROCEDURAL':    ('CON_TRACKTO',      'Procedural'),
}


def prefab_mode_is_dme(scene) -> bool:
    """True when prefabs are encoded into the model file rather than written to
    .qci/.vmdl files. Embedding is a PulseModel feature, so it needs Source 1 Model 22;
    DMX honours prefab_export_mode; other formats use file mode."""
    if (getattr(scene.vs, 'engine', 'SOURCE') != 'SOURCE' or State.compiler != Compiler.STUDIOMDL
            or State.datamodelFormat != 22):
        return False
    return (State.exportFormat == ExportFormat.DMX
            and getattr(scene.vs, 'prefab_export_mode', 'QCI') == 'DME')


def embedded_anim_allowed(scene) -> bool:
    """True when model DMXs carry their armature's animations: EMBEDDED prefab mode, DMX only."""
    return prefab_mode_is_dme(scene) and State.exportFormat == ExportFormat.DMX


def embeds_animations(scene, arm) -> bool:
    return (getattr(arm, 'type', None) == 'ARMATURE' and not arm.data.vs.export_anims_separately
            and embedded_anim_allowed(scene))


def prefab_available_types(arm: bpy.types.Object, scene=None) -> list[tuple[str, int]]:
    """Prefab types that the given armature currently has content for.

    Returns a list of (prefab_type, count) in display order. PROCEDURAL needs either
    Source 1 (.vrd) or DME mode; there is no Source 2 file-mode procedural writer.
    """
    if arm is None or arm.type != 'ARMATURE':
        return []

    if scene is None:
        scene = bpy.context.scene

    avs = getattr(arm.data, 'vs', None)
    proc_entries = list(getattr(avs, 'proc_bones', [])) if avs else []

    result: list[tuple[str, int]] = []
    dme = prefab_mode_is_dme(scene)

    jiggles = get_jigglebones(arm)
    if jiggles:
        result.append(('JIGGLEBONES', len(jiggles)))

    # LOOKAT proc bones surface as attachments only where the exporter writes one:
    # Source 2 file mode never does; DME mode only for a Point or non-zero offset; QCI mode once
    # per unique (driver, offset). Mirrors DmxWriter._write_procedural_bones /
    # PrefabExporter._collect_lookat_attachments.
    attachments = get_attachments(arm)
    lookat_pairs: set[tuple[str, tuple]] = set()
    if dme or State.compiler == Compiler.STUDIOMDL:
        for e in proc_entries:
            if getattr(e, 'proc_type', 'TRIGGER') != 'LOOKAT':
                continue
            dn = e.aim_bone
            if not dn or not arm.data.bones.get(dn):
                continue
            if dme and not e.aim_needs_attachment:
                continue
            lookat_pairs.add((dn, e.aim_offset))
    if attachments or lookat_pairs:
        result.append(('ATTACHMENTS', len(attachments) + len(lookat_pairs)))

    hitboxes = get_hitboxes(arm)
    if hitboxes:
        result.append(('HITBOXES', len(hitboxes)))

    if dme or State.compiler == Compiler.STUDIOMDL:
        valid_proc = [e for e in proc_entries if e.helper_bone and arm.data.bones.get(e.helper_bone)]
        if valid_proc:
            result.append(('PROCEDURAL', len(valid_proc)))

    return result


def sync_prefab_items(arm_vs, types: list[str]) -> None:
    """Sync an armature's prefab_items collection to exactly `types`,
    preserving each entry's export toggle and filepath across syncs."""
    want = set(types)
    for i in range(len(arm_vs.prefab_items) - 1, -1, -1):
        if arm_vs.prefab_items[i].prefab_type not in want:
            arm_vs.prefab_items.remove(i)
    have = {p.prefab_type for p in arm_vs.prefab_items}
    for t in types:
        if t not in have:
            arm_vs.prefab_items.add().prefab_type = t


def get_armature(ob: bpy.types.Object | bpy.types.Bone | bpy.types.EditBone | bpy.types.PoseBone | None = None) -> bpy.types.Object | None:
    if isinstance(ob, bpy.types.Object):
        if ob.type == 'ARMATURE':
            return ob
        
        arm = ob.find_armature()
        if arm:
            return arm
        
        parent = ob.parent
        while parent:
            if parent.type == 'ARMATURE':
                return parent
            parent = parent.parent
        
        return None

    elif isinstance(ob, bpy.types.Bone):
        for o in bpy.data.objects:
            if o.type == 'ARMATURE' and o.data.bones.get(ob.name) == ob:
                return o

    elif isinstance(ob, bpy.types.EditBone):
        for o in bpy.data.objects:
            if o.type == 'ARMATURE' and o.data.edit_bones.get(ob.name) == ob:
                return o

    elif isinstance(ob, bpy.types.PoseBone):
        for o in bpy.data.objects:
            if o.type == 'ARMATURE' and o.pose.bones.get(ob.name) == ob:
                return o

    else:
        ctx_obj = bpy.context.active_object
        if ctx_obj:
            return get_armature(ctx_obj)
        return None

def get_valid_vertexanimation_object(ob : bpy.types.Object | None) -> bpy.types.Object | bpy.types.Collection | None:
    if not is_mesh_compatible(ob): return None

    for group in bpy.data.collections:
        if group.vs.mute or is_bypassed_into_parent(group):
            continue
        if ob in get_collection_export_objects(group):
            return group
    return ob

#
#   DATA
#

def get_addon_prefs():
    """Return this add-on's AddonPreferences, or None if it can't be resolved."""
    try:
        return bpy.context.preferences.addons[__package__].preferences
    except (KeyError, AttributeError):
        return None

def get_preserved_bone_prefixes() -> list:
    """Bone-name prefixes (with trailing '.') kept verbatim during Source 2 sanitization.
    'ValveBiped' is always present; users add more in the add-on preferences."""
    prefixes = ["ValveBiped."]
    prefs = get_addon_prefs()
    if prefs:
        for item in prefs.bone_name_prefixes:
            p = item.prefix.strip().rstrip('.').strip()
            if not p:
                continue
            # Preserve only the namespace (up to the first dot), so a prefix with a
            # root like "VRDBiped.Bip1" still guards names like "VRDBiped.Bip1_Spine1".
            namespace = p.split('.', 1)[0] + "."
            if namespace not in prefixes:
                prefixes.append(namespace)
    return prefixes

def get_prefix_shortcut_map() -> dict:
    """Map of shortcut token -> 'Prefix.' expansion for the !shortcut! export-name syntax.
    ValveBiped is always available; its shortcut and any custom prefixes come from prefs."""
    result = {}
    prefs = get_addon_prefs()
    vb_sc = re.sub(r'\W', '', (prefs.valvebiped_shortcut if prefs else 'vbip').strip())
    if vb_sc:
        result[vb_sc] = "ValveBiped.Bip01"
    if prefs:
        for item in prefs.bone_name_prefixes:
            p = item.prefix.strip().rstrip('.').strip()
            sc = re.sub(r'\W', '', item.shortcut.strip())
            if p and sc and sc not in result:
                # A prefix with an internal dot (e.g. "VRDBiped.Bip1") expands verbatim;
                # a bare namespace (e.g. "MyRig") gets the trailing dot added.
                result[sc] = p if '.' in p else p + "."
    return result

def clean_source2_name(name: str) -> str:
    """Source 2's own rule for bones and morphs: each UTF-8 byte outside A-Z, a-z, 0-9, _ and @
    becomes an underscore, so one Japanese or Chinese character becomes three."""
    return re.sub(rb'[^A-Za-z0-9_@]', b'_', name.encode('utf-8', 'replace')).decode('ascii')

def get_source2_bone_name(export_name: str) -> str:
    """Name a bone has once compiled. Prefabs need it because references are matched as written."""
    name = clean_source2_name(export_name)
    # ValveBiped is the only prefix the compiler removes, in any letter case.
    prefix = 'valvebiped_'
    return name[len(prefix):] or name if name.lower().startswith(prefix) else name

def sanitize_bone_name(name: str, mode: str) -> str:
    """Clean a bone name for export. mode is the scene's Bone Naming setting; Source 2 exports
    always use the Source 2 rule."""
    if State.compiler > Compiler.STUDIOMDL or mode == 'FORCE_S2':
        prefix = next((p for p in get_preserved_bone_prefixes() if name.startswith(p)), '')
        return prefix + clean_source2_name(name[len(prefix):]) or 'unnamed'
    if mode == 'NONE':
        return name.strip() or 'unnamed'
    return sanitize_string(name)

def sanitize_string(data: typing.Union[str, list], allow_unicode: bool = False) -> typing.Union[str, list]:
    if isinstance(data, list):
        return [sanitize_string(item, allow_unicode) for item in data]

    _data = data.strip()

    strict = State.compiler > Compiler.STUDIOMDL and not allow_unicode

    pattern = r'[^a-zA-Z0-9_]+' if strict else r'[^\w.]+'

    # Registered prefixes ("ValveBiped." and friends) pass through verbatim.
    matched = next((p for p in get_preserved_bone_prefixes() if _data.startswith(p)), None)
    if matched:
        _data = matched + re.sub(pattern, '_', _data[len(matched):])
    else:
        _data = re.sub(pattern, '_', _data)

    _data = re.sub(r'_+', '_', _data)
    _data = _data.strip('_')

    if not _data:
        return 'unnamed'

    return _data

def sanitize_material_name(name: str) -> str:
    """Clean a material's file name. A folder in front of it is a path, so it stays as typed."""
    folder, base = split_material_path(name)
    if State.compiler > Compiler.STUDIOMDL:
        # Source 2 looks the file up as named. It reserves +, the rest cannot be in a file name.
        base = re.sub(r'["*+:<>?|]', '_', base) or 'unnamed'
    else:
        base = sanitize_string(base, allow_unicode=True)
    return f"{folder}/{base}" if folder else base

def sanitize_string_for_delta(name: str) -> str:
    return ''.join(c for c in name if c.isalnum())


def get_dme_corrective_components(ob) -> dict[str, list[str]]:
    """Map each explicit CORRECTIVE delta name to its raw component shape key list."""
    sep = getCorrectiveShapeSeparator()
    result = {}
    for rule in ob.vs.dme_flex_rules:
        if rule.rule_type == 'CORRECTIVE' and rule.components.strip():
            components = [c.strip() for c in rule.components.split('+') if c.strip()]
            if components:
                result[sep.join(components)] = components
    return result


def get_dme_corrective_delta_names(ob) -> set:
    """Return the set of corrective delta names derived from an object's DME CORRECTIVE rules."""
    return set(get_dme_corrective_components(ob))


def get_dme_combinations(ob) -> dict[str, list[str]]:
    """Map combination shape keys (parts joined by the corrective separator) to component keys.
    Keys with their own input, rule, split, corrective, or '+' alias are excluded."""
    sk = ob.data.shape_keys if ob.data and hasattr(ob.data, 'shape_keys') else None
    if not sk:
        return {}
    sep = getCorrectiveShapeSeparator()
    shape_names = {kb.name for kb in sk.key_blocks[1:]}
    if not shape_names:
        return {}
    vs = ob.vs
    names = {name: name for name in shape_names}
    separate = {name for name in shape_names if '+' in name}
    if hasattr(vs, "dme_delta_overrides"):
        for ov in vs.dme_delta_overrides:
            if ov.shapekey in names:
                names[ov.shapekey] = ov.delta_name.strip() or ov.shapekey
                if getattr(ov, "split_lr", False):
                    separate.add(ov.shapekey)
    ruled = set()
    if hasattr(vs, "dme_flex_rules"):
        for rule in vs.dme_flex_rules:
            if rule.rule_type == 'CORRECTIVE':
                comps = [c.strip() for c in rule.components.split('+') if c.strip()]
                if comps:
                    separate.add(sep.join(comps))
            elif rule.name:
                ruled.add(sanitize_string_for_delta(rule.name).casefold())
    controlled = get_dme_controller_shapekeys(ob)
    result = {}
    for key, eff_name in names.items():
        parts = eff_name.split(sep)
        if (len(parts) > 1 and len(set(parts)) == len(parts) and shape_names.issuperset(parts)
                and key not in parts and key not in separate and key not in controlled
                and separate.isdisjoint(parts)
                and ruled.isdisjoint(sanitize_string_for_delta(v).casefold() for v in (key, eff_name))):
            result[key] = parts
    return result


def sanitize_flex_expression_deltas(expr: str, delta_map: dict | None = None) -> str:
    """Sanitize %name delta tokens inside a DME flex expression string.
    If delta_map is provided, shapekey names are remapped to their export delta names first."""
    def _replace(m):
        name = m.group(1)
        if delta_map and name in delta_map:
            return '%' + delta_map[name]
        return '%' + sanitize_string_for_delta(name)
    return re.sub(r'%(\w+)', _replace, expr)


def get_dme_delta_name_map(ob) -> dict:
    """Return a mapping of shapekey_name -> sanitized export delta name.
    Standalone dme_delta_overrides take precedence over per-controller raw_delta_name."""
    if not hasattr(ob, "vs"):
        return {}
    result = {}
    vs = ob.vs
    if hasattr(vs, "dme_flexcontrollers"):
        for fc in vs.dme_flexcontrollers:
            if not fc.shapekey:
                continue
            raw = fc.raw_delta_name.strip() if fc.raw_delta_name and fc.raw_delta_name.strip() else fc.shapekey
            result[fc.shapekey] = sanitize_string_for_delta(raw)
    if hasattr(vs, "dme_delta_overrides"):
        for ov in vs.dme_delta_overrides:
            if ov.shapekey and ov.delta_name and ov.delta_name.strip():
                result[ov.shapekey] = sanitize_string_for_delta(ov.delta_name.strip())
    sep = getCorrectiveShapeSeparator()
    for key, parts in get_dme_combinations(ob).items():
        if key not in result:
            result[key] = sep.join(result.get(p, sanitize_string_for_delta(p)) for p in parts)
    return result


def get_dme_controller_shapekeys(ob) -> set:
    """Return the set of shape key names referenced directly by a DME flex controller.
    A controller cannot take a split (L/R) delta, so split overrides on these are invalid."""
    if not hasattr(ob, "vs") or not hasattr(ob.vs, "dme_flexcontrollers"):
        return set()
    return {fc.shapekey for fc in ob.vs.dme_flexcontrollers if fc.shapekey}


def get_dme_split_delta_map(ob) -> dict:
    """Return {shapekey: sanitized base delta name} for delta overrides that request an
    L/R split AND are eligible (the shape key is not assigned to a flex controller).

    The exporter splits each such shape key into '<base>L' and '<base>R' deltas using the
    mesh stereo balance, doing ahead of time what the compiler would do."""
    if not hasattr(ob, "vs") or not hasattr(ob.vs, "dme_delta_overrides"):
        return {}
    controller_keys = get_dme_controller_shapekeys(ob)
    result = {}
    for ov in ob.vs.dme_delta_overrides:
        if not (getattr(ov, "split_lr", False) and ov.shapekey):
            continue
        if ov.shapekey in controller_keys:
            continue  # ineligible: controllers can't take split deltas (exporter warns + falls back)
        
        raw = ov.delta_name.strip() if ov.delta_name and ov.delta_name.strip() else ov.shapekey
        base = sanitize_string_for_delta(raw)
        if base:
            result[ov.shapekey] = base
    return result


def resolve_dme_delta_names(shape_name: str, corrective_names, delta_map: dict, split_map: dict):
    """Resolve a shape key name to the delta names DME export emits for it.

    Returns (primary, extras, split_base). When split_base is set the exporter emits
    '<base>L' (the primary) and '<base>R'. Sole source of truth for DME delta naming:
    used by the DMX writer and by export validation, so the two cannot drift."""
    if shape_name in corrective_names:
        return shape_name, [], None
    if shape_name in split_map:
        base = split_map[shape_name]
        return base + "L", [], base
    if '+' in shape_name:
        parts = [delta_map.get(c.strip(), sanitize_string_for_delta(c.strip())) for c in shape_name.split('+') if c.strip()]
        if parts:
            return parts[0], parts[1:], None
    return delta_map.get(shape_name, sanitize_string_for_delta(shape_name)), [], None


def get_dme_delta_name_collisions(ob) -> dict:
    """Return {delta_name: [shapekey, ...]} for delta names claimed by more than one shape key.

    Sanitization and delta overrides can merge distinct shape keys onto one delta name,
    which would otherwise surface as an opaque ID collision inside the DMX writer."""
    sk = ob.data.shape_keys if ob.data and hasattr(ob.data, 'shape_keys') else None
    if not sk:
        return {}

    corrective_names = get_dme_corrective_delta_names(ob)
    delta_map = get_dme_delta_name_map(ob)
    split_map = get_dme_split_delta_map(ob)

    owners = {}
    for kb in sk.key_blocks[1:]:
        primary, extras, split_base = resolve_dme_delta_names(kb.name, corrective_names, delta_map, split_map)
        names = [primary] + extras
        if split_base:
            names.append(split_base + "R")
        for name in names:
            owners.setdefault(name, []).append(kb.name)

    return {name: keys for name, keys in owners.items() if len(keys) > 1}


def get_dme_split_delta_conflicts(ob) -> set:
    """Return indices of dme_delta_overrides that request split_lr but whose shape key is
    assigned to a flex controller (so the split cannot be performed)."""
    conflicts = set()
    if not hasattr(ob, "vs") or not hasattr(ob.vs, "dme_delta_overrides"):
        return conflicts
    controller_keys = get_dme_controller_shapekeys(ob)
    for i, ov in enumerate(ob.vs.dme_delta_overrides):
        if getattr(ov, "split_lr", False) and ov.shapekey and ov.shapekey in controller_keys:
            conflicts.add(i)
    return conflicts


def get_dme_renamed_delta_names(ob) -> set:
    """Return the set of sanitized export delta names produced by renaming (per-controller
    raw_delta_name and dme_delta_overrides). These are valid %delta references in expressions
    even though they don't match a raw shape key name.

    For overrides flagged to split into L/R, the base name is replaced by its '<base>L' and
    '<base>R' variants (the names the split actually produces on export)."""
    split_map = get_dme_split_delta_map(ob)
    names = set()
    delta_map = get_dme_delta_name_map(ob)
    for shapekey, delta in delta_map.items():
        if shapekey not in split_map:
            names.add(delta)
    # Splits (including empty-name splits absent from the delta map) produce L/R variants.
    for base in split_map.values():
        names.add(f"{base}L")
        names.add(f"{base}R")
    return names


def get_dme_delta_override_conflicts(ob) -> set:
    """Return the set of dme_delta_overrides indices that conflict.

    An override conflicts when its (sanitized) exported name(s) either:
      - collide with a shape key name still exported as-is (not itself overridden), or
      - is shared as a rename target by another override (two overrides -> same name).
    """
    conflicts = set()
    if not hasattr(ob, "vs") or not hasattr(ob.vs, "dme_delta_overrides"):
        return conflicts

    sk = ob.data.shape_keys if (ob.data and hasattr(ob.data, 'shape_keys')) else None
    sk_names = set(sk.key_blocks.keys()) if sk else set()

    # Collect (index, source shapekey, sanitized target) for valid override entries.
    entries = []
    target_counts = collections.Counter()
    shapekey_counts = collections.Counter()
    for i, ov in enumerate(ob.vs.dme_delta_overrides):
        if not (ov.shapekey and ov.delta_name and ov.delta_name.strip()):
            continue
        target = sanitize_string_for_delta(ov.delta_name.strip())
        if not target:
            continue
        # Engine folds case, so collisions are detected on the lowercased target.
        entries.append((i, ov.shapekey.lower(), target.lower(), getattr(ov, "split_lr", False)))
        target_counts[target.lower()] += 1
        shapekey_counts[ov.shapekey.lower()] += 1

    # Shape keys renamed away by an override no longer occupy their original name.
    occupied = {n.lower() for n in sk_names} - {src for _, src, _, _ in entries}
    for i, src, target, split in entries:
        exported = (target + "l", target + "r") if split else (target,)
        if any(n in occupied for n in exported):
            conflicts.add(i)
        # Two or more overrides resolving to the same delta name.
        if target_counts[target] > 1:
            conflicts.add(i)
        # Two or more overrides on the same shape key - the delta name map keeps only
        # one, so the others silently vanish from the exported deltas.
        if shapekey_counts[src] > 1:
            conflicts.add(i)

    return conflicts

def on_delta_override_index_changed(self, context):
    """Sync the mesh's active shape key to the selected Delta Map entry's source shapekey."""
    ob = context.active_object
    if not ob:
        return

    mesh : bpy.types.Object = ob if ob.type == 'MESH' else next(
        (child for child in ob.children if child.type == 'MESH'), None
    )
    if not mesh or not mesh.data.shape_keys:
        return

    items = ob.vs.dme_delta_overrides
    idx = ob.vs.dme_delta_overrides_index
    if idx < 0 or idx >= len(items):
        return

    shapekey_name = items[idx].shapekey
    if not shapekey_name:
        return

    sk_idx = mesh.data.shape_keys.key_blocks.find(shapekey_name)
    if sk_idx != -1:
        mesh.active_shape_key_index = sk_idx

_FLEX_MATH_KEYWORDS = frozenset({
    'min', 'max', 'sqrt', 'abs', 'pow', 'clamp', 'atan2', 'log', 'sin', 'cos',
})


def validate_corrective_components(components_str: str, sk_names: set) -> list:
    """Return unknown component names from a '+'-separated components string."""
    if not components_str.strip():
        return []
    sk_lc = {n.lower() for n in sk_names}
    return [c for c in (t.strip() for t in components_str.split('+')) if c and c.lower() not in sk_lc]


def validate_flex_expression(expr: str, sk_names: set, ctrl_names: set, localvar_names: set = frozenset(), stereo_delta_names: set = frozenset(), renamed_delta_names: set = frozenset()) -> tuple:
    """Parse a DME flex expression and return (delta_errors, controller_errors).

    %name  -> must match a shape key, a component of a compound "L+R" shape key, a local var,
              a stereo-generated delta name, or a renamed (override) delta name
    name   -> must match a flex controller, ignoring math keywords
    """
    # Engine matches delta/controller names case-insensitively, so compare on lowercase.
    expanded_sk = {n.lower() for n in (sk_names | {part for name in sk_names for part in name.split('+')} | stereo_delta_names | renamed_delta_names)}
    localvar_lc = {n.lower() for n in localvar_names}
    ctrl_lc = {n.lower() for n in ctrl_names}
    delta_errors = []
    controller_errors = []
    # $name$ is a compiler definevariable reference - always valid, strip before parsing
    expr_no_defvar = re.sub(r'\$\w+\$', '', expr)
    for m in re.finditer(r'%(\w+)', expr_no_defvar):
        name = m.group(1)
        if name.lower() not in expanded_sk and name.lower() not in localvar_lc:
            delta_errors.append(name)
    stripped = re.sub(r'%\w+', '', expr_no_defvar)
    for m in re.finditer(r'\b([a-zA-Z_]\w*)\b', stripped):
        name = m.group(1)
        if name.lower() not in _FLEX_MATH_KEYWORDS and name.lower() not in ctrl_lc:
            controller_errors.append(name)
    return delta_errors, controller_errors


def _build_dme_ctrl_names(vs) -> set:
    """Build the full set of valid controller name variants (including stereo) for an object's vs."""
    ctrl_names = set()
    for fc in vs.dme_flexcontrollers:
        if not fc.controller_name or not fc.controller_name.strip():
            continue
        name = fc.controller_name.strip()
        ctrl_names.add(name)
        if fc.stereo:
            ctrl_names |= {f"left_{name}", f"right_{name}", f"{name}L", f"{name}R"}
    return ctrl_names


def _build_stereo_delta_names(vs) -> set:
    """Return stereo-generated delta name variants for all stereo flex controllers.

    Uses the sanitized shapekey/raw_delta_name as the base (same as the exporter),
    so eye_shrink controller with eyeshrink shapekey produces eyeshrinkL/eyeshrinkR.
    """
    names = set()
    for fc in vs.dme_flexcontrollers:
        if not fc.stereo or not fc.shapekey:
            continue
        raw = fc.raw_delta_name.strip() if fc.raw_delta_name and fc.raw_delta_name.strip() else fc.shapekey
        base = sanitize_string_for_delta(raw)
        names |= {f"{base}L", f"{base}R", f"left_{base}", f"right_{base}"}
    return names


def validate_dme_flex_for_export(ob) -> list:
    """Return a list of error strings for DME flex data on *ob*. Empty list = valid."""
    errors = []
    vs = ob.vs
    sk = ob.data.shape_keys if ob.data and hasattr(ob.data, 'shape_keys') else None
    sk_names = set(sk.key_blocks.keys()) if sk else set()

    ctrl_names = set()
    for fc in vs.dme_flexcontrollers:
        if not fc.controller_name or not fc.controller_name.strip():
            errors.append(get_id('exporter_err_dme_no_ctrl_name', True).format(ob.name))
            continue
        name = fc.controller_name.strip()
        ctrl_names.add(name)
        if fc.stereo:
            ctrl_names |= {f"left_{name}", f"right_{name}", f"{name}L", f"{name}R"}

    localvar_names = {r.name for r in vs.dme_flex_rules if r.rule_type == 'LOCALVAR' and r.name}
    stereo_delta_names = _build_stereo_delta_names(vs)
    renamed_delta_names = get_dme_renamed_delta_names(ob)
    stereo_keys = {fc.shapekey for fc in vs.dme_flexcontrollers if fc.stereo and fc.shapekey}
    if stereo_keys:
        delta_map = get_dme_delta_name_map(ob)
        sep = getCorrectiveShapeSeparator()
        for comb_key, parts in get_dme_combinations(ob).items():
            if not stereo_keys.isdisjoint(parts):
                comb_delta = delta_map.get(comb_key, sanitize_string_for_delta(comb_key))
                stereo_delta_names |= {f"{comb_delta}L", f"{comb_delta}R"}
        for corr_name, comps in get_dme_corrective_components(ob).items():
            if not stereo_keys.isdisjoint(comps):
                corr_delta = sep.join(delta_map.get(c, sanitize_string_for_delta(c)) for c in comps)
                stereo_delta_names |= {f"{corr_delta}L", f"{corr_delta}R"}
                if corr_name != corr_delta:
                    stereo_delta_names |= {f"{corr_name}L", f"{corr_name}R"}

    # Engine matches names case-insensitively.
    ctrl_lc = {n.lower() for n in ctrl_names}
    expr_target_lc = {n.lower() for n in (sk_names | localvar_names | stereo_delta_names | renamed_delta_names)}

    for rule in vs.dme_flex_rules:
        if rule.rule_type == 'PASSTHROUGH':
            if not rule.name:
                errors.append(get_id('exporter_err_dme_passthrough_no_name', True).format(ob.name))
            elif rule.name.lower() not in ctrl_lc:
                errors.append(get_id('exporter_err_dme_passthrough_unknown', True).format(ob.name, rule.name))

        elif rule.rule_type == 'EXPRESSION':
            if not rule.name:
                errors.append(get_id('exporter_err_dme_expression_no_name', True).format(ob.name))
            elif rule.name.lower() not in expr_target_lc:
                errors.append(get_id('exporter_err_dme_expression_unknown_target', True).format(ob.name, rule.name))
            expr = rule.expression.strip()
            if expr:
                delta_errs, ctrl_errs = validate_flex_expression(expr, sk_names, ctrl_names, localvar_names, stereo_delta_names, renamed_delta_names)
                for n in delta_errs:
                    errors.append(get_id('exporter_err_dme_expression_unknown_delta', True).format(ob.name, n))
                for n in ctrl_errs:
                    errors.append(get_id('exporter_err_dme_expression_unknown_ctrl', True).format(ob.name, n))

        elif rule.rule_type == 'LOCALVAR':
            if not rule.name:
                errors.append(get_id('exporter_err_dme_localvar_no_name', True).format(ob.name))

        elif rule.rule_type == 'CORRECTIVE':
            comp_errs = validate_corrective_components(rule.components, sk_names)
            if not rule.components.strip():
                errors.append(get_id('exporter_err_dme_corrective_no_components', True).format(ob.name))
            else:
                for comp in comp_errs:
                    errors.append(get_id('exporter_err_dme_corrective_unknown_component', True).format(ob.name, comp))

        elif rule.rule_type == 'DOMINATION':
            if not rule.dominator_names.strip():
                errors.append(get_id('exporter_err_dme_domination_no_dominators', True).format(ob.name))
            if not rule.suppressed_names.strip():
                errors.append(get_id('exporter_err_dme_domination_no_suppressed', True).format(ob.name))

    for delta_name, keys in get_dme_delta_name_collisions(ob).items():
        errors.append(get_id('exporter_err_dme_delta_collision', True).format(
            ob.name, delta_name, ", ".join("'{}'".format(k) for k in keys)))

    return errors


def sort_bone_by_hierarchy(bones: typing.Iterable[bpy.types.Bone]) -> list[bpy.types.Bone]:
    bone_set = set(bones)
    sorted_bones = []
    visited = set()
    
    def dfs(bone):
        if bone in visited or bone not in bone_set:
            return
        visited.add(bone)
        sorted_bones.append(bone)
        
        for child in sorted(bone.children, key=lambda b: b.name):
            if child in bone_set:
                dfs(child)
    
    roots = [b for b in bone_set if b.parent is None or b.parent not in bone_set]
    
    for root in sorted(roots, key=lambda b: b.name):
        dfs(root)
    
    return sorted_bones

def get_bone_exportname(bone: bpy.types.Bone | bpy.types.PoseBone | None, for_write = False) -> str:
    """Generate the export name for a bone or posebone, respecting custom naming rules."""
    
    if bone is None: 
        return "None"
    elif not isinstance(bone, (bpy.types.Bone, bpy.types.PoseBone)):
        return bone.name if hasattr(bone, "name") else str(bone)

    data_bone = bone.bone if isinstance(bone, bpy.types.PoseBone) else bone
    armature = get_armature(data_bone)
    
    if armature is None: 
        return bone.name
    
    arm_prop = armature.data.vs
    
    scene = bpy.context.scene
    mode = scene.vs.force_source2_bone_sanitize if scene else 'NONE'

    if arm_prop.ignore_bone_exportnames and not for_write:
        return sanitize_bone_name(data_bone.name, mode)

    def get_bone_side(b: bpy.types.Bone) -> str:
        bone_x = b.matrix_local.to_translation().x
        return (arm_prop.bone_direction_naming_right if bone_x < 0
                else arm_prop.bone_direction_naming_left)
    cache_key = None
    if _bone_exportname_cache is not None:
        cache_key = (armature.data.as_pointer(), mode, tuple(armature.data.bones.keys()))
        cached = _bone_exportname_cache.get(cache_key)
        if cached is not None:
            return cached[data_bone.name]

    prefix_shortcuts = get_prefix_shortcut_map()

    ordered_bones = sort_bone_by_hierarchy(armature.data.bones)
    name_count = collections.defaultdict(lambda: arm_prop.bone_name_startcount)
    export_names = {}

    for b in ordered_bones:
        b_side = get_bone_side(b)
        raw_name = b.vs.export_name.strip() or b.name
        raw_name = raw_name.replace("*", b_side)

        # Prefix shortcuts: !name! expands to the assigned prefix (e.g. !vbip! -> ValveBiped.Bip01)
        raw_name = re.sub(r'!(\w+)!', lambda m: prefix_shortcuts.get(m.group(1), m.group(0)), raw_name)

        if "$" in raw_name:
            key = (raw_name, b_side)
            final_name = raw_name.replace("$", str(name_count[key])).strip()
            name_count[key] += 1
        else:
            final_name = raw_name

        final_name = sanitize_bone_name(final_name, mode)
        export_names[b.name] = final_name

    if cache_key is not None:
        _bone_exportname_cache[cache_key] = export_names
    return export_names[data_bone.name]

# Set only while an export or a prefab import runs; bone props can't change during
# either, so the per-armature name map is safe to reuse there but not in the UI.
_bone_exportname_cache: dict | None = None

def begin_bone_exportname_cache() -> None:
    global _bone_exportname_cache
    _bone_exportname_cache = {}

def end_bone_exportname_cache() -> None:
    global _bone_exportname_cache
    _bone_exportname_cache = None

@contextlib.contextmanager
def bone_exportname_cache_scope():
    if _bone_exportname_cache is not None:
        yield
        return
    begin_bone_exportname_cache()
    try:
        yield
    finally:
        end_bone_exportname_cache()

def get_bone_offset_matrix(bone: bpy.types.PoseBone) -> mathutils.Matrix:
    """Return the bone-space export location and rotation offset matrix."""
    b_props = bone.bone.vs

    rot_x = 0.0 if b_props.ignore_rotation_offset else b_props.export_rotation_offset_x
    rot_y = 0.0 if b_props.ignore_rotation_offset else b_props.export_rotation_offset_y
    rot_z = 0.0 if b_props.ignore_rotation_offset else b_props.export_rotation_offset_z

    rot_offset_matrix = (
        mathutils.Matrix.Rotation(rot_z, 4, 'Z') @ # type: ignore
        mathutils.Matrix.Rotation(rot_y, 4, 'Y') @ # type: ignore
        mathutils.Matrix.Rotation(rot_x, 4, 'X')  # type: ignore
    )

    loc_x = 0.0 if b_props.ignore_location_offset else b_props.export_location_offset_x
    loc_y = 0.0 if b_props.ignore_location_offset else b_props.export_location_offset_y
    loc_z = 0.0 if b_props.ignore_location_offset else b_props.export_location_offset_z

    loc_offset_matrix = mathutils.Matrix.Translation((loc_x, loc_y, loc_z))
    return loc_offset_matrix @ rot_offset_matrix


def get_bone_matrix(data: bpy.types.PoseBone | mathutils.Matrix, bone: bpy.types.PoseBone | None = None,
                    rest_space : bool = False) -> mathutils.Matrix:
    """
    Returns the effective matrix of a PoseBone or matrix with applied export offsets.

    Args:
        data: PoseBone or a 4x4 Matrix.
        bone: Optional PoseBone reference (required for offset properties).
              If not provided and `data` is a PoseBone, it's automatically used.

    Returns:
        Matrix: The final transform matrix with translation and rotation offsets applied.
    """
    if isinstance(data, bpy.types.PoseBone):
        matrix = data.matrix if not rest_space else data.bone.matrix_local
        bone = data
    elif isinstance(data, mathutils.Matrix):
        matrix = data

    if bone is None:
        return matrix

    return matrix @ get_bone_offset_matrix(bone)


_SCENE_WIDE_MODIFIERS = {'COLLISION', 'DYNAMIC_PAINT', 'FLUID'}


def _referenced_ids(owners):
    uses = {}
    for item, users in bpy.data.user_map().items():
        for user in users:
            uses.setdefault(user, []).append(item)
    found = set(owners)
    pending = list(owners)
    while pending:
        for item in uses.get(pending.pop(), ()):
            if item not in found and not isinstance(item, bpy.types.Scene):
                found.add(item)
                pending.append(item)
    return found


def _affects_physics(obj):
    return (obj.rigid_body is not None or (obj.field is not None and obj.field.type != 'NONE')
            or any(modifier.type in _SCENE_WIDE_MODIFIERS for modifier in obj.modifiers))


@contextlib.contextmanager
def unused_meshes_hidden(context, armatures):
    """Hide meshes that cannot affect the given armatures while sampling animation frames.
    Restores both viewport visibility and per-view-layer selection afterwards."""
    owners = [a for a in armatures if a is not None]
    needed = _referenced_ids(owners) if owners else set()
    hidden = {obj for obj in context.view_layer.objects if obj.type == 'MESH' and not obj.hide_viewport
              and obj not in needed and not _affects_physics(obj)}
    selected = [(obj, layer) for scene in bpy.data.scenes for layer in scene.view_layers
                for obj in layer.objects if obj in hidden and obj.select_get(view_layer=layer)]
    try:
        for obj in hidden:
            obj.hide_viewport = True
        yield
    finally:
        for obj in hidden:
            obj.hide_viewport = False
        for obj, layer in selected:
            obj.select_set(True, view_layer=layer)


def retarget_rest_pose(arm, bone_names, mutate, post=None) -> None:
    """Change an armature's rest pose without moving what its action does.

    ``mutate`` receives ``edit_bones``. A bone's local space moves with its rest, so poses for
    ``bone_names`` are sampled first and re-keyed after, optionally times ``post[name]``.
    Pass no names to skip the animation work.
    """
    scene = bpy.context.scene
    names = list(bone_names)
    action = arm.animation_data.action if arm.animation_data else None

    sampled = {}
    saved_frame = scene.frame_current
    if action and names:
        start, end = (int(round(f)) for f in action.frame_range)
        for f in range(start, max(end, start) + 1):
            scene.frame_set(f)
            sampled[f] = {n: arm.pose.bones[n].matrix.copy() for n in names}

    prev_active = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        mutate(arm.data.edit_bones)
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')

    if sampled:
        # pose_bone.matrix resolves against the parent's current evaluated state, so children
        # follow parents with a flush between. Bones at one depth can't affect each other, so
        # flush per depth, not per bone - thousands of updates saved on a big rig.
        by_depth = collections.defaultdict(list)
        for pb in arm.pose.bones:
            if pb.name in names:
                by_depth[len(pb.parent_recursive)].append(pb)
        levels = [by_depth[d] for d in sorted(by_depth)]
        ordered = [pb for level in levels for pb in level]
        identity = Matrix.Identity(4)

        for f, mats in sorted(sampled.items()):
            scene.frame_set(f)
            for level in levels:
                for pb in level:
                    pb.matrix = mats[pb.name] @ (post.get(pb.name, identity) if post else identity)
                bpy.context.view_layer.update()
            for pb in ordered:
                pb.keyframe_insert("location", frame=f)
                pb.keyframe_insert(
                    "rotation_quaternion" if pb.rotation_mode == 'QUATERNION' else "rotation_euler",
                    frame=f)

    scene.frame_set(saved_frame)
    bpy.context.view_layer.objects.active = prev_active

#
#   BOOL
#

def is_mesh(ob : bpy.types.Object | None) -> bool:
    return ob is not None and ob.type == 'MESH'

def is_armature(ob : bpy.types.Object | None) -> bool:
    return ob is not None and ob.type == 'ARMATURE'

def is_empty(ob : bpy.types.Object | None) -> bool:
    return ob is not None and ob.type == 'EMPTY'

def is_curve(ob : bpy.types.Object | None) -> bool:
    return ob is not None and ob.type == 'CURVE'


PULSE_ATTACHMENT_COLL = "Pulse Attachment References"


def _find_layer_collection(layer_coll, name: str):
    if layer_coll.name == name:
        return layer_coll
    for child in layer_coll.children:
        found = _find_layer_collection(child, name)
        if found:
            return found
    return None


def ensure_pulse_collection_at_top(scene, view_layer):
    """Get (or create) the hidden Pulse attachment collection and move it to the
    very top of the outliner, above all other scene children."""
    scene_coll = scene.collection
    coll = bpy.data.collections.get(PULSE_ATTACHMENT_COLL)
    if coll is None:
        coll = bpy.data.collections.new(PULSE_ATTACHMENT_COLL)

    children = list(scene_coll.children)
    if not (children and children[0] == coll):
        if coll in children:
            scene_coll.children.unlink(coll)
            children.remove(coll)
        for c in children:
            scene_coll.children.unlink(c)
        scene_coll.children.link(coll)
        for c in children:
            scene_coll.children.link(c)

    coll.hide_render = True
    lc = _find_layer_collection(view_layer.layer_collection, PULSE_ATTACHMENT_COLL)
    if lc:
        lc.exclude = True

    return coll


# Jigglebone / hitbox serialization lives in the prefab_io subpackage (both import
# and export, co-located per format). Re-exported here so existing
# `from ..utils import *` call sites in the imports package keep working unchanged.
from .prefab_io import (
    import_jigglebones_from_dmx_elements,
    import_jigglebones_from_content,
    import_jigglebones_from_kv3,
    import_hitboxes_from_dmx_root,
    import_hitboxes_from_content,
    import_hitboxes_from_kv3,
    import_proc_bones_from_dmx_elements,
    import_proc_bones_from_vrd_content,
)
