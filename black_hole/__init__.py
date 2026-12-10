"""Camera-ray emission, single-pass Cycles deflection, per-hole deterministic variation (变化 / 换一个),
camera-aware disc clearance, smooth noise-free outline halo shells & FX, rainbow rim accent (彩边强度),
per-seed nebula variation & swappable nebula image (星云图), balanced 360° halo & copper J accretion,
analytic metaball merging with shape-following outer optics (融合), array/mirror copies (阵列/镜像),
and collection management for 黑洞能源 0.8.18."""
bl_info = {
    "name": "黑洞能源 · Black Hole",
    "author": "Codex",
    "version": (0, 8, 18),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 > 黑洞",
    "description": "多预设黑洞、贴球分色细弧、全圆光丝、融球融合、物体消散与任意物体轮廓光环",
    "category": "Add Mesh",
}

import importlib
import json
import math
import random
import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, PointerProperty, StringProperty

# 0.8.18: reload the sub-modules only when this package is re-executed (F8 / addon re-enable).
# "bpy" is always in locals() here, so the old check reloaded every module on the first import too.
_RELOADING = "DIS" in locals()

from . import presets as P
from . import shaders as S
from . import fx as FX
from . import collections as COL
from . import groups as GRP
from . import dissolve as DIS

if _RELOADING:
    importlib.reload(P)
    importlib.reload(S)
    importlib.reload(FX)
    importlib.reload(COL)
    importlib.reload(GRP)
    importlib.reload(DIS)

# Re-export constants and Graph for compatibility with existing test scripts.
DEFAULT_DIAMETER = P.DEFAULT_DIAMETER
BAND_WIDTH, WIDTH_VARIATION = P.BAND_WIDTH, P.WIDTH_VARIATION
CREST, HALO, VISIBLE = P.CREST, P.HALO, P.VISIBLE
CORE_SHELL, LENS, LENS_RADIAL, K, TAPER_START = P.CORE_SHELL, P.LENS, P.LENS_RADIAL, P.K, P.TAPER_START
CARRIER = P.CARRIER
DEFAULT_GRAVITY, DEFAULT_CLEAR = P.DEFAULT_GRAVITY, P.DEFAULT_CLEAR
DEFAULT_RING_ANGLE, DEFAULT_RING_THICKNESS = P.DEFAULT_RING_ANGLE, P.DEFAULT_RING_THICKNESS
CONTACT_B, LAMP_B, IOR, BASE_WATTS = P.CONTACT_B, P.LAMP_B, P.IOR, P.BASE_WATTS
TAG, ROLE, VERSION_TAG, MATERIAL_TAG = P.TAG, P.ROLE, P.VERSION_TAG, P.MATERIAL_TAG
BRIGHT, CLEAR, LIGHT, GRAVITY = P.BRIGHT, P.CLEAR, P.LIGHT, P.GRAVITY
RING_ANGLE, RING_THICKNESS = P.RING_ANGLE, P.RING_THICKNESS
Graph = S.Graph

_APPLYING_PRESET = False
_RECONCILING_COLS = False
_SYNCING_GROUPS = False
_SYS_RNG = random.SystemRandom()

_OUTLINE_ALLOWED_TYPES = {"MESH", "FONT", "CURVE", "SURFACE", "META"}


def diameter(obj):
    return abs(obj.scale.x) * 2 * P.RIM_RADIUS


def set_diameter(obj, value):
    obj.scale = (value / (2 * P.RIM_RADIUS),) * 3


def _get_gravity_ui(obj):
    return float(obj.get(GRAVITY, DEFAULT_GRAVITY))


def _set_gravity_ui(obj, value):
    prev = float(obj.get(GRAVITY, DEFAULT_GRAVITY))
    val = max(0.0, min(1.0, float(value)))
    obj[GRAVITY] = val
    if (prev <= 1e-6) != (val <= 1e-6) and (is_v077(obj) or is_outline_v077(obj)):
        sync_black_hole(obj)
    else:
        obj.update_tag()


def _get_light_ui(obj):
    return bool(obj.get(LIGHT, True))


def _set_light_ui(obj, value):
    prev = bool(obj.get(LIGHT, True))
    val = bool(value)
    obj[LIGHT] = val
    if prev != val:
        if is_outline_v073(obj):
            sync_outline_object(obj)
        elif is_v073(obj):
            sync_black_hole(obj)
        else:
            obj.update_tag()
    else:
        obj.update_tag()


def is_outline_v080(obj):
    return bool(obj and obj.get(P.OUTLINE_TAG))


def is_v080(obj):
    return bool(obj and obj.get(VERSION_TAG) and not obj.get(P.OUTLINE_TAG))


def ctrl_for(obj):
    """Return active Array or Mirror controller if obj is one (or a copy/particle child of one)."""
    cur = obj
    for _ in range(3):
        if cur is None:
            return None
        if GRP.is_array_or_mirror(cur):
            return cur
        cur = cur.parent
    return None


def sphere_for(obj):
    if obj and (obj.get(ROLE) or obj.get("bh_role_079") or obj.get("bh_role_078") or obj.get("bh_role_077")
                or obj.get("bh_role_076") or obj.get("bh_role_075") or obj.get("bh_role_074")
                or obj.get("bh_role_073") or obj.get("bh_role_072") or obj.get("bh_role_071")
                or obj.get("bh_role_070") or obj.get("bh_role_060") or obj.get("bh_role_050")
                or obj.get("bh_role_040") or obj.get("bh_role_030")
                or (obj.type == "LIGHT" and obj.get(TAG))):
        obj = obj.parent
    if obj and is_outline_v080(obj):
        return obj
    return obj if obj and obj.type == "MESH" and obj.get(TAG) else None


# Aliases for script compatibility
is_outline_v079 = is_outline_v080
is_outline_v078 = is_outline_v080
is_outline_v077 = is_outline_v080
is_outline_v076 = is_outline_v080
is_outline_v075 = is_outline_v080
is_outline_v074 = is_outline_v080
is_outline_v073 = is_outline_v080
is_v079 = is_v080
is_v078 = is_v080
is_v077 = is_v080
is_v076 = is_v080
is_v075 = is_v080
is_v074 = is_v080
is_v073 = is_v080
is_v072 = is_v080
is_v071 = is_v080
is_v070 = is_v080


def _pick_fresh_variation(scene=None, exclude=None):
    """Pick a fresh random integer seed in [1, 9999] distinct from existing holes in scene."""
    used = set()
    if exclude is not None:
        used.add(int(exclude))
    if scene is not None:
        for o in scene.objects:
            if is_v075(o) or is_outline_v075(o):
                used.add(int(getattr(o, "bh_variation", 0)))
    for _ in range(16):
        cand = _SYS_RNG.randint(1, 9999)
        if cand not in used:
            return cand
    return _SYS_RNG.randint(1, 99999)


def _sync_variation_attrs(obj, allow_auto_angle=True):
    """Push deterministic variation attributes from obj.bh_variation (zero shader rebuild!)."""
    vp = P.variation_params(int(getattr(obj, "bh_variation", 0)))
    dirty = False
    dirty |= _set_attr_if_changed(obj, P.VAR_A_ATTR, vp["var_a"])
    dirty |= _set_attr_if_changed(obj, P.VAR_B_ATTR, vp["var_b"])
    dirty |= _set_attr_if_changed(obj, P.VAR_C_ATTR, vp["var_c"])
    dirty |= _set_attr_if_changed(obj, P.VAR_D_ATTR, vp["var_d"])
    dirty |= _set_attr_if_changed(obj, P.VAR_E_ATTR, vp["var_e"])
    # Update 光环位置 ONLY if the user has NOT manually moved it away from the last auto value!
    if allow_auto_angle and (is_v077(obj) or is_outline_v077(obj)) and (RING_ANGLE in obj):
        last_auto = obj.get(P.ANGLE_AUTO_VAL_TAG)
        if last_auto is not None and abs(float(obj[RING_ANGLE]) - float(last_auto)) < 1e-2:
            new_ang = float(vp["auto_angle"])
            if abs(float(obj[RING_ANGLE]) - new_ang) > 1e-4:
                obj[RING_ANGLE] = new_ang
                dirty = True
            obj[P.ANGLE_AUTO_VAL_TAG] = new_ang
    return dirty


def _set_attr_if_changed(obj, key, val):
    cur = obj.get(key)
    if isinstance(val, tuple):
        if cur is not None and len(cur) == len(val) and all(abs(float(a) - float(b)) < 1e-5 for a, b in zip(cur, val)):
            return False
        obj[key] = val
        return True
    if cur is not None and abs(float(cur) - float(val)) < 1e-5:
        return False
    obj[key] = val
    return True


def _sync_shader_values(obj):
    motion = (obj.bh_crystal_activity, float(obj.bh_crystal_anim), obj.bh_crystal_time)
    dirty = _set_attr_if_changed(obj, P.CRYSTAL_MOTION_ATTR, motion)
    dirty |= _set_attr_if_changed(obj, P.CRYSTAL_DIRECTION, tuple(obj.bh_crystal_direction))
    for key in P.SHADER_VALUE_PROPS:
        dirty |= _set_attr_if_changed(obj, key, getattr(obj, key))
    return dirty


def _sync_common_shader_attrs(obj):
    dirty = _sync_shader_values(obj)
    dirty |= _set_attr_if_changed(obj, P.SCHEME_ATTR, P.SCHEME_TO_INDEX.get(obj.bh_color_scheme, 0.0))
    mc = obj.bh_main_color
    gc = obj.bh_glow_color
    ic = obj.bh_inner_color
    dirty |= _set_attr_if_changed(obj, P.MAIN_COL_ATTR, (float(mc[0]), float(mc[1]), float(mc[2]), 1.0))
    dirty |= _set_attr_if_changed(obj, P.GLOW_COL_ATTR, (float(gc[0]), float(gc[1]), float(gc[2]), 1.0))
    dirty |= _set_attr_if_changed(obj, P.INNER_COL_ATTR, (float(ic[0]), float(ic[1]), float(ic[2]), 1.0))
    dirty |= _set_attr_if_changed(obj, P.CRYSTAL_ATTR, 1.0 if obj.bh_crystal else 0.0)
    dirty |= _set_attr_if_changed(obj, P.SPLIT_ARCS_ATTR, 1.0 if obj.bh_split_arcs else 0.0)
    dirty |= _set_attr_if_changed(obj, P.RAINBOW_RIM_ATTR, float(obj.bh_rainbow_rim))
    dirty |= _set_attr_if_changed(obj, P.SURF_TYPE_ATTR, P.SURFACE_TO_INDEX.get(obj.bh_surface_type, 0.0))
    dirty |= _set_attr_if_changed(obj, P.SURF_STRENGTH_ATTR, float(obj.bh_surface_strength))
    sc = obj.bh_surface_color
    dirty |= _set_attr_if_changed(obj, P.SURF_COLOR_ATTR, (float(sc[0]), float(sc[1]), float(sc[2]), 1.0))
    dirty |= _set_attr_if_changed(obj, P.SURF_WIDTH_ATTR, float(obj.bh_contour_width))
    dirty |= _set_attr_if_changed(obj, P.SURF_SCALE_ATTR, float(obj.bh_surface_scale))
    dirty |= _set_attr_if_changed(obj, P.SURF_BUMP_ATTR, float(obj.bh_surface_bump))
    dirty |= _set_attr_if_changed(obj, P.SURF_INVERT_ATTR, 1.0 if obj.bh_surface_invert else 0.0)
    dirty |= _sync_variation_attrs(obj, allow_auto_angle=False)
    return dirty


def _valid_nebula_image(obj):
    neb_img = getattr(obj, "bh_nebula_image", None)
    if neb_img is not None and neb_img.name not in bpy.data.images:
        return None
    return neb_img


def sync_outline_object(obj, force_full=False):
    """Push RNA properties into an outline-mode arbitrary mesh/text object, its outer halo shell & all FX."""
    if not is_outline_v077(obj):
        return
    dirty = _sync_common_shader_attrs(obj)
    dirty |= _set_attr_if_changed(obj, P.ARC_GAP_LEN_ATTR, float(obj.bh_arc_gap_len))
    dirty |= _set_attr_if_changed(obj, P.ARC_GAP_POS_ATTR, float(obj.bh_arc_gap_pos))

    surf_img = getattr(obj, "bh_surface_image", None)
    if surf_img is not None and surf_img.name not in bpy.data.images:
        surf_img = None
    active_img = surf_img if obj.bh_surface_type in ("TEXTURE", "LASER") else None
    neb_img = _valid_nebula_image(obj)

    # Core object surface keeps dark core, crisp edge, surface effects & crystal
    # (outer arcs/halo now live on the shape-driven outer halo shell when style != THIN_EDGE!)
    is_merge = GRP.is_merge_group(obj)
    material_settings = dict(
        style_id=obj.bh_ring_style,
        scheme_mode=obj.bh_color_scheme,
        split_arcs=(bool(obj.bh_split_arcs) and obj.bh_ring_style == "THIN_EDGE"),
        crystal=bool(obj.bh_crystal),
        crystal_images=S.crystal_images_for_object(obj),
        crystal_flow=S.crystal_flow_for_object(obj),
        surf_type=obj.bh_surface_type,
        surface_image=active_img,
        use_smooth_attr=is_merge,
        starfield_on=obj.bh_starfield > 0.0,
        nebula_image=neb_img,
    )
    mat = S.shared_outline_material(**material_settings)
    if obj.material_slots:
        for slot in obj.material_slots:
            if slot.link != "OBJECT":
                slot.link = "OBJECT"
                dirty = True
            if slot.material != mat:
                slot.material = mat
                dirty = True
    elif obj.data and hasattr(obj.data, "materials"):
        obj.data.materials.append(None)
        obj.material_slots[0].link = "OBJECT"
        obj.material_slots[0].material = mat
        dirty = True

    if is_merge:
        dirty |= FX._set_gn_material(obj, "材质", mat)
        preview = ()
        if obj.bh_viewport_preview and GRP.merge_active(obj):
            material_settings.update(crystal_flow="STATIC_FLAT", starfield_on=False, preview=True)
            preview = (S.shared_outline_material(**material_settings),)
        FX.sync_viewport_materials(obj, preview)
    COL.remember_outline_material(COL.get_owned_collection(bpy.context.scene, obj), mat)

    S.sync_light_colors(obj)
    # Gravity refraction is intentionally disabled on outline objects (single-layer low-poly shell
    # produces visible outer seams & concave discontinuities on Torus/Cube/Text).
    FX.sync_outline_halo(obj, gravity_on=False)
    if GRP.is_merge_group(obj):
        GRP.sync_merge_fx(obj, force_full=force_full)
    else:
        FX.sync_fx_children(obj, force_full=force_full)
    if dirty:
        obj.update_tag()


def sync_black_hole(obj, force_full=False):
    """Sync full materials and optional viewport overrides with the object's FX settings."""
    if is_outline_v074(obj):
        sync_outline_object(obj, force_full=force_full)
        return
    if not is_v074(obj):
        return
    dirty = _sync_common_shader_attrs(obj)
    dirty |= _set_attr_if_changed(obj, P.DISTURB_ATTR, P.DISTURB_TO_INDEX.get(obj.bh_disturbance, 0.0))
    dirty |= _set_attr_if_changed(obj, P.ARC_GAP_LEN_ATTR, float(obj.bh_arc_gap_len))
    dirty |= _set_attr_if_changed(obj, P.ARC_GAP_POS_ATTR, float(obj.bh_arc_gap_pos))

    mat_car, mat_con = S.sphere_materials_for_object(obj)
    if obj.data:
        mats = obj.data.materials
        if len(mats) == 0:
            mats.append(mat_car)
            mats.append(mat_con)
            dirty = True
        elif len(mats) == 1:
            if mats[0] != mat_car:
                mats[0] = mat_car
                dirty = True
            mats.append(mat_con)
            dirty = True
        else:
            if mats[0] != mat_car:
                mats[0] = mat_car
                dirty = True
            if mats[1] != mat_con:
                mats[1] = mat_con
                dirty = True
    preview = S.sphere_materials_for_object(obj, preview=True) if obj.bh_viewport_preview else ()
    FX.sync_viewport_materials(obj, preview)

    S.sync_light_colors(obj)
    FX.sync_fx_children(obj, force_full=force_full)
    sc = getattr(bpy.context, "scene", None)
    if sc:
        for controller in DIS.controllers_for(obj, sc):
            DIS.sync(controller, sc)

    # Keep any live Array / Mirror controllers sourcing this sphere synchronized immediately!
    global _SYNCING_GROUPS
    if not _SYNCING_GROUPS:
        _SYNCING_GROUPS = True
        try:
            if sc is not None:
                for ob in list(sc.objects):
                    if GRP.is_array_or_mirror(ob) and GRP.get_source_sphere(ob, sc) == obj:
                        GRP.sync_array_mirror(ob, sync_black_hole, scene=sc)
        finally:
            _SYNCING_GROUPS = False

    if dirty:
        obj.update_tag()


def _on_preset_update(obj, context):
    global _APPLYING_PRESET
    if _APPLYING_PRESET:
        return
    is_sphere = is_v077(obj)
    is_outline = is_outline_v077(obj)
    if not (is_sphere or is_outline):
        return
    data = P.PRESET_DATA.get(obj.bh_preset)
    if not data:
        return
    _APPLYING_PRESET = True
    try:
        obj.bh_ring_style = data["style"]
        obj.bh_color_scheme = data["scheme"]
        obj.bh_main_color = data["main_color"]
        obj.bh_glow_color = data["glow_color"]
        obj.bh_inner_color = data["inner_color"]
        obj.bh_split_arcs = data.get("split_arcs", False)
        obj.bh_rainbow_rim = float(data.get("rainbow_rim", 0.0))
        obj.bh_filaments = float(data["filaments"])
        obj.bh_filament_reach = float(data.get("filament_reach", P.DEFAULT_FILAMENT_REACH))
        obj.bh_starfield = float(data.get("starfield", P.DEFAULT_STARFIELD))
        obj.bh_crystal = data["crystal"]
        obj.bh_haze = data["haze"]
        obj.bh_sparkles = data["sparkles"]
        obj.bh_debris = data["debris"]
        obj.bh_escape_particles = data.get("escape", False)
        obj[P.LIGHT_MULT_ATTR] = float(data["light_strength"])
        if is_outline:
            obj[BRIGHT] = float(data.get("brightness", 1.0))
            obj[RING_THICKNESS] = float(data.get("thickness", 1.0))
            obj.bh_surface_type = data.get("surface_type", "NONE")
    finally:
        _APPLYING_PRESET = False
    if is_outline:
        sync_outline_object(obj)
    else:
        sync_black_hole(obj)


def _on_variation_update(obj, context):
    """Fast attribute-only update when 变化 seed changes (ZERO shader node-tree rebuild!)."""
    if _APPLYING_PRESET:
        return
    if not (is_v077(obj) or is_outline_v077(obj)):
        return
    _sync_variation_attrs(obj, allow_auto_angle=True)
    S.sync_light_colors(obj)
    if is_outline_v077(obj):
        FX.sync_outline_halo(obj, gravity_on=False)
    if GRP.is_merge_group(obj):
        GRP.sync_merge_fx(obj)
    else:
        FX.sync_fx_children(obj, force_full=False)
    obj.update_tag()


def _on_nebula_image_update(obj, context):
    """Fast datablock-only swap when 星云图 changes (ZERO shader node-tree rebuild!)."""
    if _APPLYING_PRESET:
        return
    if not (is_v080(obj) or is_outline_v080(obj)):
        return
    neb_img = _valid_nebula_image(obj)
    if is_outline_v080(obj):
        for slot in obj.material_slots:
            if slot.material is not None:
                nm = S.swap_nebula_image_on_material(slot.material, neb_img, owner_objs=(obj,))
                if nm != slot.material:
                    slot.material = nm
        if GRP.is_merge_group(obj):
            if obj.material_slots and obj.material_slots[0].material is not None:
                FX._set_gn_material(obj, "材质", obj.material_slots[0].material)
        obj.update_tag()
        return

    if obj.data and hasattr(obj.data, "materials"):
        for idx, old_m in enumerate(list(obj.data.materials)):
            if old_m is not None:
                new_m = S.swap_nebula_image_on_material(old_m, neb_img, owner_objs=(obj,))
                if new_m != old_m:
                    obj.data.materials[idx] = new_m
    global _SYNCING_GROUPS
    if not _SYNCING_GROUPS:
        _SYNCING_GROUPS = True
        try:
            sc = getattr(bpy.context, "scene", None)
            if sc is not None:
                for ob in list(sc.objects):
                    if GRP.is_array_or_mirror(ob) and GRP.get_source_sphere(ob, sc) == obj:
                        GRP.sync_array_mirror(ob, sync_black_hole, scene=sc)
        finally:
            _SYNCING_GROUPS = False
    obj.update_tag()


def _on_param_update(obj, context):
    if _APPLYING_PRESET:
        return
    if GRP.is_merge_group(obj):
        GRP.sync_merge_group(obj, sync_outline_object)
    elif is_outline_v073(obj):
        sync_outline_object(obj)
    elif is_v073(obj):
        sync_black_hole(obj)


def _on_shader_value_update(obj, context):
    if _APPLYING_PRESET or not (is_v080(obj) or is_outline_v080(obj)):
        return
    _sync_shader_values(obj)
    obj.update_tag()
    if is_outline_v080(obj):
        FX.sync_outline_sampling_values(obj)
        if GRP.is_merge_group(obj) and obj.bh_ring_style == "THIN_EDGE":
            FX.sync_outline_halo(obj, gravity_on=False)
    elif not _SYNCING_GROUPS:
        scene = getattr(context, "scene", None)
        if scene:
            GRP.sync_source_sampling_values(obj, scene)


def _on_crystal_workload_update(obj, context):
    if _APPLYING_PRESET or not (is_v080(obj) or is_outline_v080(obj)):
        return
    if obj.bh_crystal and obj.bh_crystal_flow in P.CRYSTAL_ACTIVITY_FLOWS:
        material = obj.material_slots[0].material if obj.material_slots else None
        key = material.get(P.MATERIAL_KEY_TAG, "").split("|") if material else ()
        if S.crystal_flow_for_object(obj) not in key:
            _on_param_update(obj, context)
            return
    _on_shader_value_update(obj, context)


def _on_merge_update(obj, context):
    if _APPLYING_PRESET:
        return
    if GRP.is_merge_group(obj):
        GRP.sync_merge_group(obj, sync_outline_object)


def _on_array_mirror_update(obj, context):
    global _SYNCING_GROUPS
    if _APPLYING_PRESET or _SYNCING_GROUPS:
        return
    if GRP.is_array_or_mirror(obj):
        _SYNCING_GROUPS = True
        try:
            GRP.sync_array_mirror(obj, sync_black_hole, scene=getattr(context, "scene", None))
        finally:
            _SYNCING_GROUPS = False


def _clone_sphere_for_realize(context, src, loc, scl, var_look=False, var_part=False, copy_idx=1):
    """Create a real independent editable black hole cloned from src for the 实化 operator."""
    global _APPLYING_PRESET
    scene = context.scene
    hole_name = COL.next_hole_name(scene)
    child_col = COL.create_child_collection(scene, hole_name, hole_name)

    core_mesh = ball_core_two_slot("黑洞 · 核心", CONTACT_B, CARRIER, u_seg=64, v_seg=32)
    sphere = bpy.data.objects.new(hole_name, core_mesh)
    child_col.objects.link(sphere)
    sphere.visible_diffuse = sphere.visible_shadow = sphere.visible_volume_scatter = False
    sphere.location = loc
    sx, sy, sz = abs(src.scale.x), abs(src.scale.y), abs(src.scale.z)
    sphere.scale = (sx * scl[0], sy * scl[1], sz * scl[2])

    init_var = _pick_fresh_variation(scene) if var_look else int(src.bh_variation)
    init_vp = P.variation_params(init_var)

    sphere[TAG] = True
    sphere[VERSION_TAG] = True
    sphere[P.COLLECTION_NAME_TAG] = child_col.name
    sphere[BRIGHT] = float(src.get(BRIGHT, 1.0))
    sphere.id_properties_ui(BRIGHT).update(min=0, soft_max=4)
    sphere[CLEAR] = float(src.get(CLEAR, DEFAULT_CLEAR))
    sphere.id_properties_ui(CLEAR).update(min=0, max=1)
    sphere[GRAVITY] = float(src.get(GRAVITY, DEFAULT_GRAVITY))
    sphere.id_properties_ui(GRAVITY).update(min=0, max=1)
    sphere[RING_ANGLE] = float(init_vp["auto_angle"]) if var_look else float(src.get(RING_ANGLE, DEFAULT_RING_ANGLE))
    sphere[P.ANGLE_AUTO_VAL_TAG] = float(init_vp["auto_angle"])
    sphere.id_properties_ui(RING_ANGLE).update(min=0.0, max=360.0)
    sphere[RING_THICKNESS] = float(src.get(RING_THICKNESS, DEFAULT_RING_THICKNESS))
    sphere.id_properties_ui(RING_THICKNESS).update(min=0.1, soft_min=0.3, soft_max=3.0, max=5.0)
    sphere[LIGHT] = bool(src.get(LIGHT, True))
    sphere[P.LIGHT_MULT_ATTR] = float(src.get(P.LIGHT_MULT_ATTR, 1.0))
    sphere[P.INSTANCE_VAR_ATTR] = 0.0

    _APPLYING_PRESET = True
    try:
        sphere.bh_preset = src.bh_preset
        sphere.bh_variation = init_var
        sphere.bh_ring_style = src.bh_ring_style
        sphere.bh_color_scheme = src.bh_color_scheme
        sphere.bh_main_color = tuple(src.bh_main_color)
        sphere.bh_glow_color = tuple(src.bh_glow_color)
        sphere.bh_inner_color = tuple(src.bh_inner_color)
        sphere.bh_split_arcs = bool(src.bh_split_arcs)
        sphere.bh_rainbow_rim = float(src.bh_rainbow_rim)
        sphere.bh_filaments = float(src.bh_filaments)
        sphere.bh_filament_reach = float(src.bh_filament_reach)
        sphere.bh_starfield = float(src.bh_starfield)
        sphere.bh_nebula_image = src.bh_nebula_image
        for key in P.SHADER_VALUE_PROPS + P.CRYSTAL_IMAGES + P.CRYSTAL_MOTION_PROPS:
            setattr(sphere, key, getattr(src, key))
        sphere.bh_arc_gap_len = float(src.bh_arc_gap_len)
        sphere.bh_arc_gap_pos = float(src.bh_arc_gap_pos)
        sphere.bh_haze = bool(src.bh_haze)
        sphere.bh_sparkles = bool(src.bh_sparkles)
        sphere.bh_crystal = bool(src.bh_crystal)
        sphere.bh_debris = bool(src.bh_debris)
        sphere.bh_debris_material = src.bh_debris_material
        sphere.bh_escape_particles = bool(src.bh_escape_particles)
        sphere.bh_escape_amount = float(src.bh_escape_amount)
        sphere.bh_particle_anim = bool(src.bh_particle_anim)
        sphere.bh_particle_time = float(src.bh_particle_time)
        sphere.bh_particle_layout = src.bh_particle_layout
        sphere.bh_particle_seed = (int(src.bh_particle_seed) + copy_idx * 97 + 13) if var_part else int(src.bh_particle_seed)
        sphere.bh_disturbance = src.bh_disturbance
        sphere.bh_surface_type = src.bh_surface_type
        sphere.bh_surface_strength = float(src.bh_surface_strength)
        sphere.bh_surface_color = tuple(src.bh_surface_color)
        sphere.bh_contour_width = float(src.bh_contour_width)
        sphere.bh_surface_scale = float(src.bh_surface_scale)
        sphere.bh_surface_bump = float(src.bh_surface_bump)
        sphere.bh_surface_invert = bool(src.bh_surface_invert)
        sphere.bh_surface_image = src.bh_surface_image
        sphere.bh_viewport_preview = bool(src.bh_viewport_preview)
    finally:
        _APPLYING_PRESET = False

    _attach_sphere_helpers(scene, sphere, child_col)
    return sphere


def ball(name, *radii, u_seg=64, v_seg=32):
    bm = bmesh.new()
    for radius in radii:
        sphere = bmesh.ops.create_uvsphere(bm, u_segments=u_seg, v_segments=v_seg, radius=1)
        for vert in sphere["verts"]:
            vert.co = vert.co.normalized() * (radius / VISIBLE)
    for face in bm.faces:
        face.smooth = True
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def ball_core_two_slot(name, r_contact=CONTACT_B, r_carrier=CARRIER, u_seg=64, v_seg=32):
    """Build 2-shell core mesh with Slot 0 = CARRIER (outer, no AO) and Slot 1 = CONTACT_B (inner)."""
    bm = bmesh.new()
    s_car = bmesh.ops.create_uvsphere(bm, u_segments=u_seg, v_segments=v_seg, radius=1)
    for vert in s_car["verts"]:
        vert.co = vert.co.normalized() * (r_carrier / VISIBLE)
    car_verts = set(s_car["verts"])
    for face in bm.faces:
        face.smooth = True
        face.material_index = 0

    s_con = bmesh.ops.create_uvsphere(bm, u_segments=u_seg, v_segments=v_seg, radius=1)
    for vert in s_con["verts"]:
        vert.co = vert.co.normalized() * (r_contact / VISIBLE)
    for face in bm.faces:
        face.smooth = True
        if all(v not in car_verts for v in face.verts):
            face.material_index = 1

    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def _attach_sphere_helpers(scene, sphere, child_col):
    """Create all helper children (lens, light, haze, sparkles, debris, escape) strictly inside child_col."""
    roles = {child.get(ROLE) for child in sphere.children}
    if "lens" not in roles:
        lens_mesh = ball("黑洞 · 透镜", LENS, u_seg=32, v_seg=16)
        shell = bpy.data.objects.new("黑洞 · 引力壳", lens_mesh)
        child_col.objects.link(shell)
        shell.parent = sphere
        shell[ROLE] = "lens"
        shell.visible_diffuse = shell.visible_shadow = shell.visible_volume_scatter = False
        lens_mesh.materials.append(S.shared_lens_material())
        shell.display_type = "WIRE"
        shell.hide_select = True
        shell.hide_render = True
        S.drive(shell, "hide_viewport", sphere, "g <= 0", g=f'["{GRAVITY}"]')

    if "light" not in roles:
        lamp = bpy.data.lights.new("黑洞 · 接触与环境光", "POINT")
        lamp.cycles.use_multiple_importance_sampling = True
        S.light_profile(lamp, sphere)
        light = bpy.data.objects.new("黑洞 · 周围照明", lamp)
        child_col.objects.link(light)
        light.visible_camera = False
        light.visible_glossy = True
        light.visible_transmission = False
        light.parent = sphere
        light[TAG] = True
        light[ROLE] = "light"
        S.drive(lamp, "energy", sphere,
                f"{BASE_WATTS} * bright * mult * r * r",
                bright=f'["{BRIGHT}"]', mult=f'["{P.LIGHT_MULT_ATTR}"]', r="scale[0]")
        S.drive(lamp, "shadow_soft_size", sphere, f"abs(r) * {LAMP_B / VISIBLE}", r="scale[0]")
        for path in ("hide_viewport", "hide_render"):
            S.drive(light, path, sphere, "1 - enabled", enabled=f'["{LIGHT}"]')

    for role, create in (("haze", FX.create_haze), ("sparkles", FX.create_sparkles),
                         ("debris", FX.create_debris), ("escape", FX.create_escape_particles)):
        if role not in roles:
            create(bpy.context, sphere, collection=child_col)
    FX.ensure_solid_guide(sphere, child_col)
    COL.mark_helpers(child_col, sphere, sphere.children)
    sync_black_hole(sphere)


def _compute_outline_bounds(obj):
    """Return (char_radius_local, bbox_center_local, fx_radius_local) from obj.bound_box."""
    bb = obj.bound_box
    xs = [p[0] for p in bb]
    ys = [p[1] for p in bb]
    zs = [p[2] for p in bb]
    dims = sorted([max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)])
    char_r = max(0.5 * dims[1], 0.14 * dims[2], 0.05)
    fx_r = max(char_r, 0.42 * dims[2], 0.08)
    ctr = ((min(xs) + max(xs)) * 0.5, (min(ys) + max(ys)) * 0.5, (min(zs) + max(zs)) * 0.5)
    return char_r, ctr, fx_r


def _attach_outline_light(scene, obj, helper_col, char_r, ctr):
    """Create a modest MIS helper point light for an outline-mode object inside its helper collection."""
    lamp = bpy.data.lights.new(f"黑洞 · 轮廓照明 · {obj.name}", "POINT")
    lamp.cycles.use_multiple_importance_sampling = True
    S.light_profile(lamp, obj)
    light = bpy.data.objects.new(f"黑洞 · 轮廓照明 · {obj.name}", lamp)
    helper_col.objects.link(light)
    light.parent = obj
    light.location = ctr
    light.visible_camera = False
    light.visible_glossy = True
    light.visible_transmission = False
    light[TAG] = True
    light[ROLE] = "outline_light"
    S.drive(lamp, "energy", obj,
            f"{BASE_WATTS * 0.45} * bright * mult * ({char_r * char_r}) * r * r",
            bright=f'["{BRIGHT}"]', mult=f'["{P.LIGHT_MULT_ATTR}"]', r="scale[0]")
    S.drive(lamp, "shadow_soft_size", obj, f"max(abs(r) * {char_r * 0.45}, 0.05)", r="scale[0]")
    for path in ("hide_viewport", "hide_render"):
        S.drive(light, path, obj, "1 - enabled", enabled=f'["{LIGHT}"]')
    return light


class BLACKHOLE_OT_add(bpy.types.Operator):
    bl_idname = "mesh.add_black_hole"
    bl_label = "添加黑洞"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        global _APPLYING_PRESET
        scene = context.scene
        hole_name = COL.next_hole_name(scene)
        child_col = COL.create_child_collection(scene, hole_name, hole_name)

        core_mesh = ball_core_two_slot("黑洞 · 核心", CONTACT_B, CARRIER, u_seg=64, v_seg=32)
        sphere = bpy.data.objects.new(hole_name, core_mesh)
        child_col.objects.link(sphere)
        sphere.visible_diffuse = sphere.visible_shadow = sphere.visible_volume_scatter = False
        sphere.location = scene.cursor.location
        set_diameter(sphere, DEFAULT_DIAMETER)

        init_var = _pick_fresh_variation(scene)
        init_vp = P.variation_params(init_var)

        sphere[TAG] = True
        sphere[VERSION_TAG] = True
        sphere[P.COLLECTION_NAME_TAG] = child_col.name
        sphere[BRIGHT] = 1.0
        sphere.id_properties_ui(BRIGHT).update(min=0, soft_max=4)
        sphere[CLEAR] = DEFAULT_CLEAR
        sphere.id_properties_ui(CLEAR).update(min=0, max=1, description="0 全黑，越往右越透出背后的东西")
        sphere[GRAVITY] = DEFAULT_GRAVITY
        sphere.id_properties_ui(GRAVITY).update(min=0, max=1, description="使光环外的背景弯曲")
        sphere[RING_ANGLE] = float(init_vp["auto_angle"])
        sphere[P.ANGLE_AUTO_VAL_TAG] = float(init_vp["auto_angle"])
        sphere.id_properties_ui(RING_ANGLE).update(
            min=0.0, max=360.0, description="光环展开段在画面中的位置（0° 在上方，顺时针增加）")
        sphere[RING_THICKNESS] = DEFAULT_RING_THICKNESS
        sphere.id_properties_ui(RING_THICKNESS).update(
            min=0.1, soft_min=0.3, soft_max=3.0, max=5.0, description="光环宽度与分色展开的整体倍率")
        sphere[LIGHT] = True
        sphere[P.LIGHT_MULT_ATTR] = 1.0

        _APPLYING_PRESET = True
        try:
            d = P.PRESET_DATA["ENERGY_DOME"]
            sphere.bh_preset = "ENERGY_DOME"
            sphere.bh_variation = init_var
            sphere.bh_ring_style = d["style"]
            sphere.bh_color_scheme = d["scheme"]
            sphere.bh_main_color = d["main_color"]
            sphere.bh_glow_color = d["glow_color"]
            sphere.bh_inner_color = d["inner_color"]
            sphere.bh_split_arcs = d.get("split_arcs", False)
            sphere.bh_rainbow_rim = float(d.get("rainbow_rim", P.DEFAULT_RAINBOW_RIM))
            sphere.bh_filaments = float(d["filaments"])
            sphere.bh_filament_reach = float(d.get("filament_reach", P.DEFAULT_FILAMENT_REACH))
            sphere.bh_starfield = float(d.get("starfield", P.DEFAULT_STARFIELD))
            sphere.bh_nebula_image = S.load_a_stars_image()
            sphere.bh_arc_gap_len = P.DEFAULT_ARC_GAP_LEN
            sphere.bh_arc_gap_pos = P.DEFAULT_ARC_GAP_POS
            sphere.bh_haze = d["haze"]
            sphere.bh_sparkles = d["sparkles"]
            sphere.bh_crystal = d["crystal"]
            sphere.bh_debris = d["debris"]
            sphere.bh_escape_particles = d.get("escape", False)
            sphere.bh_escape_amount = P.DEFAULT_ESCAPE_COUNT
            sphere.bh_particle_anim = False
            sphere.bh_particle_time = P.DEFAULT_PARTICLE_TIME
            sphere.bh_particle_layout = P.DEFAULT_PARTICLE_LAYOUT
            sphere.bh_particle_seed = P.DEFAULT_PARTICLE_SEED
            sphere.bh_disturbance = "NONE"
            sphere.bh_surface_type = "NONE"
            sphere.bh_surface_strength = 1.0
            sphere.bh_surface_color = (0.86, 0.72, 1.0)
            sphere.bh_contour_width = 1.0
            sphere.bh_surface_scale = 1.0
            sphere.bh_surface_bump = 0.45
            sphere.bh_surface_invert = False
            sphere.bh_viewport_preview = False
            sphere[P.LIGHT_MULT_ATTR] = float(d["light_strength"])
        finally:
            _APPLYING_PRESET = False

        _attach_sphere_helpers(scene, sphere, child_col)

        for selected in context.selected_objects:
            selected.select_set(False)
        sphere.select_set(True)
        context.view_layer.objects.active = sphere
        return {"FINISHED"}


class BLACKHOLE_OT_delete_black_hole(bpy.types.Operator):
    bl_idname = "blackhole.delete_black_hole"
    bl_label = "删除黑洞"
    bl_description = "删除当前黑洞及其全部辅助对象，并自动清理空集合"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = sphere_for(context.active_object)
        return bool(obj and not is_outline_v073(obj))

    def execute(self, context):
        obj = sphere_for(context.active_object)
        if not obj or is_outline_v073(obj):
            return {"CANCELLED"}
        scene = context.scene
        _reconcile_scene(scene)
        col = COL.get_owned_collection(scene, obj)
        for ctrl in list(scene.objects):
            if GRP.is_array_or_mirror(ctrl) and GRP.get_source_sphere(ctrl, scene) == obj:
                GRP.remove_array_mirror(scene, ctrl, sync_black_hole)
        for controller in DIS.controllers_for(obj, scene):
            DIS.remove(DIS.cache_for(controller))
        if col and col.objects.get(obj.name) == obj:
            COL.remove_owned_objects(col, [child for child in obj.children if child.get(ROLE)] + [obj])
        else:
            bpy.data.objects.remove(obj, do_unlink=True)
        _reconcile_scene(scene)
        context.view_layer.update()
        return {"FINISHED"}


class BLACKHOLE_OT_apply_outline(bpy.types.Operator):
    bl_idname = "blackhole.apply_outline"
    bl_label = "给选中物体加黑洞效果"
    bl_description = "为选中的网格/文字等任意物体赋予沿轮廓发光的黑洞材质（不移动原物体所在集合）"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if context.mode != "OBJECT":
            return False
        return any(
            o.type in _OUTLINE_ALLOWED_TYPES and not o.get(TAG) and not o.get(ROLE)
            for o in context.selected_objects
        )

    def execute(self, context):
        global _APPLYING_PRESET
        scene = context.scene
        applied = 0
        for obj in list(context.selected_objects):
            if obj.type not in _OUTLINE_ALLOWED_TYPES or obj.get(TAG) or obj.get(ROLE):
                continue
            # Save original materials & visibility flags ONLY once (safe if re-applied)
            if P.OUTLINE_ORIG_MATS_TAG not in obj:
                had_slots = len(obj.material_slots) > 0
                saved = [
                    [slot.link, slot.material.name if slot.material else ""]
                    for slot in obj.material_slots
                ]
                obj[P.OUTLINE_ORIG_MATS_TAG] = json.dumps({"had_slots": had_slots, "slots": saved})
                obj[P.OUTLINE_ORIG_VIS_TAG] = json.dumps({
                    "diffuse": bool(obj.visible_diffuse),
                    "shadow": bool(obj.visible_shadow),
                    "volume": bool(obj.visible_volume_scatter),
                })

            char_r, ctr, fx_r = _compute_outline_bounds(obj)
            init_var = _pick_fresh_variation(scene)
            init_vp = P.variation_params(init_var)

            obj[P.OUTLINE_TAG] = True
            obj[P.OUTLINE_SIZE_ATTR] = float(char_r)
            obj[P.OUTLINE_CENTER_ATTR] = ctr
            obj[P.LIGHT_MULT_ATTR] = 1.0
            obj[BRIGHT] = 1.0
            obj.id_properties_ui(BRIGHT).update(min=0, soft_max=4)
            obj[CLEAR] = DEFAULT_CLEAR
            obj.id_properties_ui(CLEAR).update(min=0, max=1, description="0 全黑，越往右越透出背后的东西")
            obj[GRAVITY] = 0.0
            obj.id_properties_ui(GRAVITY).update(min=0, max=1, description="近似轮廓背景引力偏折")
            obj[RING_ANGLE] = float(init_vp["auto_angle"])
            obj[P.ANGLE_AUTO_VAL_TAG] = float(init_vp["auto_angle"])
            obj.id_properties_ui(RING_ANGLE).update(
                min=0.0, max=360.0, description="光环展开段在画面中的位置（0° 在上方，顺时针增加）")
            obj[RING_THICKNESS] = DEFAULT_RING_THICKNESS
            obj.id_properties_ui(RING_THICKNESS).update(
                min=0.1, soft_min=0.3, soft_max=3.0, max=5.0, description="轮廓光环相对物体尺寸的宽度倍率")
            obj[LIGHT] = True
            obj.visible_diffuse = obj.visible_shadow = obj.visible_volume_scatter = False

            # All helper objects go strictly into '黑洞 / <obj.name>'; user object stays in its own collection!
            helper_col = COL.get_owned_collection(scene, obj)
            if helper_col is None:
                helper_col = COL.create_child_collection(scene, obj.name, obj.name)
                obj[P.COLLECTION_NAME_TAG] = helper_col.name

            existing_roles = {c.get(ROLE) for c in obj.children if c.get(ROLE)}
            if "outline_light" not in existing_roles:
                _attach_outline_light(scene, obj, helper_col, char_r, ctr)
            if "outline_halo" not in existing_roles:
                FX.create_outline_halo(context, obj, collection=helper_col)
            if "haze" not in existing_roles:
                FX.create_outline_haze(context, obj, char_r, ctr, collection=helper_col)
            fx_scale = max(fx_r * P.VISIBLE, 0.05)
            for r_key, creator in (
                ("sparkles", FX.create_sparkles),
                ("debris", FX.create_debris),
                ("escape", FX.create_escape_particles),
            ):
                if r_key not in existing_roles:
                    ch = creator(context, obj, collection=helper_col)
                    ch.location = ctr
                    ch.scale = (fx_scale, fx_scale, fx_scale)

            _APPLYING_PRESET = True
            try:
                obj.bh_preset = "ENERGY_DOME"
                obj.bh_variation = init_var
                obj.bh_ring_style = "SPLIT"
                obj.bh_color_scheme = "SPECTRAL"
                obj.bh_main_color = (1.0, 0.45, 0.80)
                obj.bh_glow_color = (1.0, 0.12, 0.56)
                obj.bh_inner_color = (0.48, 0.18, 0.34)
                obj.bh_split_arcs = True
                obj.bh_rainbow_rim = float(P.PRESET_DATA["ENERGY_DOME"].get("rainbow_rim", P.DEFAULT_RAINBOW_RIM))
                obj.bh_filaments = float(P.PRESET_DATA["ENERGY_DOME"]["filaments"])
                obj.bh_filament_reach = float(P.PRESET_DATA["ENERGY_DOME"].get("filament_reach", P.DEFAULT_FILAMENT_REACH))
                obj.bh_starfield = float(P.PRESET_DATA["ENERGY_DOME"].get("starfield", P.DEFAULT_STARFIELD))
                obj.bh_nebula_image = S.load_a_stars_image()
                obj.bh_arc_gap_len = P.DEFAULT_ARC_GAP_LEN
                obj.bh_arc_gap_pos = P.DEFAULT_ARC_GAP_POS
                obj.bh_crystal = False
                obj.bh_haze = False
                obj.bh_sparkles = False
                obj.bh_debris = False
                obj.bh_escape_particles = False
                obj.bh_escape_amount = P.DEFAULT_ESCAPE_COUNT
                obj.bh_particle_anim = False
                obj.bh_particle_time = P.DEFAULT_PARTICLE_TIME
                obj.bh_particle_layout = P.DEFAULT_PARTICLE_LAYOUT
                obj.bh_particle_seed = P.DEFAULT_PARTICLE_SEED
                obj.bh_surface_type = "NONE"
                obj.bh_surface_strength = 1.0
                obj.bh_surface_color = (0.86, 0.72, 1.0)
                obj.bh_contour_width = 1.0
                obj.bh_surface_scale = 1.0
                obj.bh_surface_bump = 0.45
                obj.bh_surface_invert = False
                obj.bh_viewport_preview = False
            finally:
                _APPLYING_PRESET = False

            COL.mark_helpers(helper_col, obj, obj.children)
            sync_outline_object(obj)
            applied += 1

        if applied == 0:
            return {"CANCELLED"}
        return {"FINISHED"}


class BLACKHOLE_OT_remove_outline(bpy.types.Operator):
    bl_idname = "blackhole.remove_outline"
    bl_label = "移除黑洞效果"
    bl_description = "恢复选中物体原有的材质与可见性设置，并清理轮廓辅助对象与空集合"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if context.mode != "OBJECT":
            return False
        targets = list(context.selected_objects)
        if context.active_object and context.active_object not in targets:
            targets.append(context.active_object)
        return any(is_outline_v073(sphere_for(o) or o) for o in targets)

    def execute(self, context):
        scene = context.scene
        targets = []
        for o in list(context.selected_objects) + ([context.active_object] if context.active_object else []):
            root = sphere_for(o) or o
            if is_outline_v073(root) and root not in targets:
                targets.append(root)
        if not targets:
            return {"CANCELLED"}

        for obj in targets:
            # Restore original materials
            raw_m = obj.get(P.OUTLINE_ORIG_MATS_TAG)
            if raw_m:
                info = json.loads(raw_m)
                had_slots = info.get("had_slots", False)
                slots = info.get("slots", [])
                if not had_slots:
                    if obj.data and hasattr(obj.data, "materials"):
                        obj.data.materials.clear()
                else:
                    for idx, (lnk, mname) in enumerate(slots):
                        if idx < len(obj.material_slots):
                            obj.material_slots[idx].link = lnk
                            obj.material_slots[idx].material = bpy.data.materials.get(mname) if mname else None
            # Restore visibility
            raw_v = obj.get(P.OUTLINE_ORIG_VIS_TAG)
            if raw_v:
                vinfo = json.loads(raw_v)
                obj.visible_diffuse = vinfo.get("diffuse", True)
                obj.visible_shadow = vinfo.get("shadow", True)
                obj.visible_volume_scatter = vinfo.get("volume", True)

            # Delete ALL outline helpers (light, halo shell, haze, sparkles, debris, escape)
            for ch in list(obj.children):
                if ch.get(ROLE):
                    bpy.data.objects.remove(ch, do_unlink=True)

            # Remove outline custom properties cleanly
            for key in (P.OUTLINE_TAG, P.OUTLINE_SIZE_ATTR, P.OUTLINE_CENTER_ATTR,
                        P.OUTLINE_ORIG_MATS_TAG, P.OUTLINE_ORIG_VIS_TAG, P.COLLECTION_NAME_TAG,
                        P.ANGLE_AUTO_VAL_TAG, P.VAR_A_ATTR, P.VAR_B_ATTR, P.VAR_C_ATTR,
                        P.VAR_D_ATTR, P.VAR_E_ATTR, P.LIGHT_MULT_ATTR):
                if key in obj:
                    del obj[key]
            obj.update_tag()

        COL.cleanup_empty_collections(scene)
        return {"FINISHED"}


class BLACKHOLE_OT_reroll_variation(bpy.types.Operator):
    bl_idname = "blackhole.reroll_variation"
    bl_label = "换一个"
    bl_description = "随机生成新的「变化」种子，在当前预设风格内即时变换外观与粒子分布"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = sphere_for(context.active_object)
        return is_v075(obj) or is_outline_v075(obj)

    def execute(self, context):
        obj = sphere_for(context.active_object)
        if not obj:
            return {"CANCELLED"}
        obj.bh_variation = _pick_fresh_variation(context.scene, exclude=obj.bh_variation)
        return {"FINISHED"}


class BLACKHOLE_OT_organize_collections(bpy.types.Operator):
    bl_idname = "blackhole.organize_collections"
    bl_label = "整理到集合"
    bl_description = "将场景中未归类的黑洞（含 0.7.2 旧版）及辅助对象整理到「黑洞」集合下"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        n = COL.organize_legacy_holes(context.scene)
        self.report({"INFO"}, f"已整理 {n} 个黑洞到「{P.COLLECTION_ROOT_NAME}」集合")
        return {"FINISHED"}


class BLACKHOLE_OT_freeze_particles(bpy.types.Operator):
    bl_idname = "blackhole.freeze_particles"
    bl_label = "冻结当前帧"
    bl_description = "将当前时间轴帧号写入粒子时间并关闭粒子动画，定格当前粒子形态"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = sphere_for(context.active_object)
        return is_v077(obj) or is_outline_v077(obj)

    def execute(self, context):
        obj = sphere_for(context.active_object)
        if not obj:
            return {"CANCELLED"}
        obj.bh_particle_time = float(context.scene.frame_current)
        obj.bh_particle_anim = False
        sync_black_hole(obj)
        return {"FINISHED"}


class BLACKHOLE_OT_freeze_crystal(bpy.types.Operator):
    bl_idname = "blackhole.freeze_crystal"
    bl_label = "冻结当前帧"
    bl_description = "定格这一帧的晶体形态"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = sphere_for(context.active_object)
        return bool(obj and obj.bh_crystal and obj.bh_crystal_anim)

    def execute(self, context):
        obj = sphere_for(context.active_object)
        obj.bh_crystal_time = context.scene.frame_current_final
        obj.bh_crystal_anim = False
        return {"FINISHED"}


class BLACKHOLE_OT_full_viewport(bpy.types.Operator):
    bl_idname = "blackhole.full_viewport"
    bl_label = "完整预览"
    bl_description = "在视口查看完整特效，最终渲染始终使用完整质量"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = _viewport_quality_owner(context.active_object, context.scene)
        return is_v080(obj) or is_outline_v080(obj)

    def execute(self, context):
        _viewport_quality_owner(context.active_object, context.scene).bh_viewport_preview = False
        return {"FINISHED"}


def _viewport_quality_owner(obj, scene):
    ctrl = ctrl_for(obj)
    if ctrl is not None:
        return GRP.get_source_sphere(ctrl, scene)
    controller = DIS.controller_for(obj)
    if controller is not None:
        cache = DIS.cache_for(controller)
        return cache.get(DIS.TARGET) if cache else None
    return sphere_for(obj)


class BLACKHOLE_OT_merge_selected(bpy.types.Operator):
    bl_idname = "blackhole.merge_selected"
    bl_label = "融合选中黑洞"
    bl_description = "将选中的多个黑洞（或当前阵列/镜像副本）合并为可实时跟随移动与缩放的融球融合组"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def _collect_members(cls, context):
        ctrl = ctrl_for(context.active_object)
        if ctrl is not None:
            src = GRP.get_source_sphere(ctrl)
            copies = sorted(
                [c for c in ctrl.children if c.get(P.ARRAY_COPY_TAG) is not None],
                key=lambda o: int(o.get(P.ARRAY_COPY_TAG, 0)),
            )
            if src is not None and copies:
                return [src] + copies
        members = []
        for o in context.selected_objects:
            sp = sphere_for(o)
            if sp and is_v079(sp) and sp not in members:
                members.append(sp)
        act = sphere_for(context.active_object)
        if act and is_v079(act) and act not in members:
            members.insert(0, act)
        return members

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and len(cls._collect_members(context)) >= 2

    def execute(self, context):
        global _APPLYING_PRESET
        members = self._collect_members(context)
        if len(members) < 2:
            return {"CANCELLED"}
        _reconcile_scene(context.scene)
        context.view_layer.update()
        members = self._collect_members(context)
        if len(members) < 2:
            return {"CANCELLED"}
        _APPLYING_PRESET = True
        try:
            grp = GRP.create_merge_group(context, members, sync_outline_object)
        finally:
            _APPLYING_PRESET = False
        if grp is None:
            return {"CANCELLED"}
        GRP.sync_merge_group(grp, sync_outline_object)
        for s in context.selected_objects:
            s.select_set(False)
        grp.select_set(True)
        context.view_layer.objects.active = grp
        context.view_layer.update()
        return {"FINISHED"}


class BLACKHOLE_OT_split_merge_group(bpy.types.Operator):
    bl_idname = "blackhole.split_merge_group"
    bl_label = "拆分融合组"
    bl_description = "移除当前融合组并完整恢复各成员黑洞球体"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = sphere_for(context.active_object)
        return bool(context.mode == "OBJECT" and GRP.is_merge_group(obj))

    def execute(self, context):
        obj = sphere_for(context.active_object)
        if not GRP.is_merge_group(obj):
            return {"CANCELLED"}
        members = GRP.split_merge_group(context.scene, obj)
        if members:
            for s in context.selected_objects:
                s.select_set(False)
            for m in members:
                if m.name in context.scene.objects and not m.hide_viewport:
                    m.select_set(True)
            context.view_layer.objects.active = members[0]
        context.view_layer.update()
        return {"FINISHED"}


class BLACKHOLE_OT_create_array(bpy.types.Operator):
    bl_idname = "blackhole.create_array"
    bl_label = "阵列"
    bl_description = "实时阵列当前黑洞（完整保留光环、照明、体积雾与粒子，支持外观/粒子独立变化）"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = sphere_for(context.active_object)
        return bool(context.mode == "OBJECT" and is_v079(obj))

    def execute(self, context):
        global _APPLYING_PRESET
        src = sphere_for(context.active_object)
        if not is_v079(src):
            return {"CANCELLED"}
        _reconcile_scene(context.scene)
        col = COL.get_owned_collection(context.scene, src)
        if src.type != "MESH" or src.data is None or not src.data.polygons or col is None:
            self.report({"WARNING"}, "找不到可用的黑洞主体或专用集合")
            return {"CANCELLED"}
        _attach_sphere_helpers(context.scene, src, col)
        context.view_layer.update()
        _APPLYING_PRESET = True
        try:
            ctrl = GRP.create_array_or_mirror(context, src, "ARRAY", sync_black_hole)
        finally:
            _APPLYING_PRESET = False
        GRP.sync_array_mirror(ctrl, sync_black_hole, scene=context.scene)
        for s in context.selected_objects:
            s.select_set(False)
        ctrl.select_set(True)
        context.view_layer.objects.active = ctrl
        context.view_layer.update()
        return {"FINISHED"}


class BLACKHOLE_OT_create_mirror(bpy.types.Operator):
    bl_idname = "blackhole.create_mirror"
    bl_label = "镜像"
    bl_description = "实时镜像当前黑洞（完整保留光环方位、细弧、照明与粒子）"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = sphere_for(context.active_object)
        return bool(context.mode == "OBJECT" and is_v079(obj))

    def execute(self, context):
        global _APPLYING_PRESET
        src = sphere_for(context.active_object)
        if not is_v079(src):
            return {"CANCELLED"}
        _reconcile_scene(context.scene)
        col = COL.get_owned_collection(context.scene, src)
        if src.type != "MESH" or src.data is None or not src.data.polygons or col is None:
            self.report({"WARNING"}, "找不到可用的黑洞主体或专用集合")
            return {"CANCELLED"}
        _attach_sphere_helpers(context.scene, src, col)
        context.view_layer.update()
        _APPLYING_PRESET = True
        try:
            ctrl = GRP.create_array_or_mirror(context, src, "MIRROR", sync_black_hole)
        finally:
            _APPLYING_PRESET = False
        GRP.sync_array_mirror(ctrl, sync_black_hole, scene=context.scene)
        for s in context.selected_objects:
            s.select_set(False)
        ctrl.select_set(True)
        context.view_layer.objects.active = ctrl
        context.view_layer.update()
        return {"FINISHED"}


class BLACKHOLE_OT_realize_array_mirror(bpy.types.Operator):
    bl_idname = "blackhole.realize_array_mirror"
    bl_label = "实化"
    bl_description = "将阵列或镜像副本转换为各自独立可编辑的黑洞物体（各自拥有独立子集合）"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(context.mode == "OBJECT" and ctrl_for(context.active_object) is not None)

    def execute(self, context):
        ctrl = ctrl_for(context.active_object)
        if ctrl is None:
            return {"CANCELLED"}
        src = GRP.get_source_sphere(ctrl, context.scene)
        if src is None or src.data is None or not src.data.polygons:
            self.report({"WARNING"}, "找不到可用的阵列或镜像源")
            return {"CANCELLED"}
        GRP.sync_array_mirror(ctrl, sync_black_hole, scene=context.scene)
        context.view_layer.update()
        realized = GRP.realize_array_mirror(context, ctrl, _clone_sphere_for_realize, sync_black_hole)
        if realized:
            for s in context.selected_objects:
                s.select_set(False)
            for sp in realized:
                sp.select_set(True)
            context.view_layer.objects.active = realized[0]
        _reconcile_scene(context.scene)
        context.view_layer.update()
        return {"FINISHED"}


class BLACKHOLE_OT_remove_array_mirror(bpy.types.Operator):
    bl_idname = "blackhole.remove_array_mirror"
    bl_label = "移除阵列/镜像"
    bl_description = "删除当前阵列或镜像及其副本集合，原黑洞保持不变"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(context.mode == "OBJECT" and ctrl_for(context.active_object) is not None)

    def execute(self, context):
        ctrl = ctrl_for(context.active_object)
        if ctrl is None:
            return {"CANCELLED"}
        src = GRP.remove_array_mirror(context.scene, ctrl, sync_black_hole)
        if src is not None and src.name in context.scene.objects:
            for s in context.selected_objects:
                s.select_set(False)
            src.select_set(True)
            context.view_layer.objects.active = src
        _reconcile_scene(context.scene)
        context.view_layer.update()
        return {"FINISHED"}


def _dissolve_source(context):
    hole = sphere_for(context.active_object)
    if context.mode != "OBJECT" or not is_v080(hole):
        return None
    meshes = [obj for obj in context.selected_objects if obj != hole and obj.type == "MESH"
              and not (obj.get(TAG) or obj.get(ROLE))]
    return meshes[0] if len(meshes) == 1 else None


def _on_dissolve_update(obj, context):
    if DIS.controller_for(obj):
        DIS.sync(obj, context.scene)


class BLACKHOLE_OT_bind_dissolve(bpy.types.Operator):
    bl_idname = "blackhole.bind_dissolve"
    bl_label = "消散到活动黑洞"
    bl_description = "选中一个网格并使黑洞成为活动对象，让近侧表面碎成保留原材质的碎片"
    bl_options = {"REGISTER", "UNDO"}

    vertex_group: StringProperty(name="限定顶点组", description="留空时对整个物体生效")

    @classmethod
    def poll(cls, context):
        return _dissolve_source(context) is not None

    def invoke(self, context, event):
        source = _dissolve_source(context)
        if source and source.vertex_groups:
            self.vertex_group = ""
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def draw(self, context):
        if (source := _dissolve_source(context)) is not None:
            self.layout.prop_search(self, "vertex_group", source, "vertex_groups")

    def execute(self, context):
        source = _dissolve_source(context)
        if not source:
            return {"CANCELLED"}
        if self.vertex_group and self.vertex_group not in source.vertex_groups:
            self.report({"ERROR"}, "找不到指定的顶点组")
            return {"CANCELLED"}
        hole = sphere_for(context.active_object)
        _reconcile_scene(context.scene)
        try:
            DIS.bind(context, source, hole, self.vertex_group)
        except (ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class BLACKHOLE_OT_remove_dissolve(bpy.types.Operator):
    bl_idname = "blackhole.remove_dissolve"
    bl_label = "移除消散"
    bl_description = "移除该消散控制器并恢复原物体"
    bl_options = {"REGISTER", "UNDO"}

    controller_name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        controller = DIS.controller_for(context.scene.objects.get(self.controller_name)
                                        or context.active_object)
        cache = DIS.cache_for(controller)
        if not cache:
            return {"CANCELLED"}
        hole = cache.get(DIS.TARGET)
        active = context.active_object == controller
        DIS.remove(cache)
        if active and hole and context.view_layer.objects.get(hole.name) and not hole.hide_viewport:
            hole.select_set(True)
            context.view_layer.objects.active = hole
        return {"FINISHED"}


def _draw_viewport_quality(layout, owner):
    row = layout.row(align=True)
    row.prop(owner, "bh_viewport_preview", text="轻量视口", toggle=True)
    row.operator("blackhole.full_viewport", depress=not owner.bh_viewport_preview)


def _draw_dissolve(layout, controller, active=False):
    box = layout.box()
    cache = DIS.cache_for(controller)
    source = cache.get(DIS.SOURCE) if cache else None
    if source:
        box.label(text=source.name, icon="MESH_DATA")
    box.prop(controller, "bh_dissolve_progress", slider=True)
    box.prop(controller, "bh_dissolve_size")
    if active and cache and (owner := cache.get(DIS.TARGET)):
        _draw_viewport_quality(box, owner)
    box.operator("blackhole.remove_dissolve", icon="X").controller_name = controller.name


class BLACKHOLE_PT_panel(bpy.types.Panel):
    bl_label = "黑洞能源"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "黑洞"

    def draw(self, context):
        layout = self.layout
        row_top = layout.row(align=True)
        row_top.operator("mesh.add_black_hole", icon="MESH_UVSPHERE")
        obj = sphere_for(context.active_object)
        ctrl = ctrl_for(context.active_object)
        dissolves = DIS.controllers_for(obj, context.scene)
        active_dissolve = DIS.controller_for(context.active_object)
        if active_dissolve:
            _draw_dissolve(layout, active_dissolve, active=True)
        if obj and not is_outline_v073(obj):
            row_top.operator("blackhole.delete_black_hole", text="", icon="TRASH")
            layout.operator("blackhole.bind_dissolve", icon="MOD_EXPLODE")
            for controller in dissolves:
                _draw_dissolve(layout, controller)

        row_out = layout.row(align=True)
        row_out.operator("blackhole.apply_outline", text="给选中物体加黑洞效果")
        if obj and is_outline_v073(obj) and not GRP.is_merge_group(obj):
            row_out.operator("blackhole.remove_outline", text="移除")

        # 0.7.9 Group / Array / Mirror quick bar
        row_grp = layout.row(align=True)
        row_grp.operator("blackhole.merge_selected", text="融合选中黑洞", icon="META_BALL")
        if obj and is_v079(obj):
            row_am = layout.row(align=True)
            row_am.operator("blackhole.create_array", text="阵列", icon="MOD_ARRAY")
            row_am.operator("blackhole.create_mirror", text="镜像", icon="MOD_MIRROR")

        # Warning if user added Blender's built-in Array or Mirror modifier to a black hole sphere!
        if obj and is_v079(obj):
            has_bad_mod = any(m.type in ("ARRAY", "MIRROR") for m in obj.modifiers)
            if has_bad_mod:
                wbox = layout.box()
                wbox.label(text="内置阵列/镜像修改器会破坏黑洞着色", icon="ERROR")
                wbox.label(text="请改用上方「阵列 / 镜像」按钮")

        # Active Array or Mirror Controller UI
        if ctrl is not None:
            is_arr = GRP.is_array_ctrl(ctrl)
            box = layout.box()
            box.label(text="当前：黑洞阵列" if is_arr else "当前：黑洞镜像",
                      icon="MOD_ARRAY" if is_arr else "MOD_MIRROR")
            if is_arr:
                box.prop(ctrl, "bh_array_mode", text="方式")
                box.prop(ctrl, "bh_array_count", text="数量")
                if ctrl.bh_array_mode == "LINEAR":
                    box.prop(ctrl, "bh_array_axis", text="轴向")
                    box.prop(ctrl, "bh_array_spacing", text="间距")
                else:
                    box.prop(ctrl, "bh_array_radius", text="半径")
                    box.prop(ctrl, "bh_array_angle", text="角度", slider=True)
            else:
                row_ax = box.row(align=True)
                row_ax.prop(ctrl, "bh_mirror_x", text="X", toggle=True)
                row_ax.prop(ctrl, "bh_mirror_y", text="Y", toggle=True)
                row_ax.prop(ctrl, "bh_mirror_z", text="Z", toggle=True)
                box.prop(ctrl, "bh_mirror_pivot", text="镜像中心")

            box.separator()
            box.prop(ctrl, "bh_inst_var_look", text="外观各不同")
            box.prop(ctrl, "bh_inst_var_particles", text="粒子各不同")
            quality_owner = GRP.get_source_sphere(ctrl, context.scene)
            if quality_owner is not None:
                _draw_viewport_quality(box, quality_owner)

            row_act = box.row(align=True)
            row_act.operator("blackhole.realize_array_mirror", text="实化")
            row_act.operator("blackhole.remove_array_mirror",
                             text="移除阵列" if is_arr else "移除镜像", icon="TRASH")

        if obj:
            outline = is_outline_v073(obj)
            is_merge = GRP.is_merge_group(obj)
            if is_merge:
                mbox = layout.box()
                mbox.label(text="当前：黑洞融合组（融球）", icon="META_BALL")
                mbox.prop(obj, "bh_merge_enabled", text="融合")
                r_ma = mbox.row()
                r_ma.enabled = bool(obj.bh_merge_enabled)
                r_ma.prop(obj, "bh_merge_amount", text="融合程度", slider=True)
                mbox.operator("blackhole.split_merge_group", text="拆分融合组", icon="UNLINKED")
            elif outline:
                layout.label(text="当前：轮廓模式（任意物体）", icon="OUTLINER_OB_MESH")

            if is_v075(obj) or outline:
                layout.prop(obj, "bh_preset", text="预设")
                row_var = layout.row(align=True)
                row_var.prop(obj, "bh_variation", text="变化")
                row_var.operator("blackhole.reroll_variation", text="换一个", icon="FILE_REFRESH")

            r_diam = layout.row()
            r_diam.enabled = not outline
            r_diam.prop(obj, "bh_diameter", text="直径")

            layout.prop(obj, f'["{BRIGHT}"]', text="亮度")
            layout.prop(obj, f'["{CLEAR}"]', text="内部透明度", slider=True)

            if GRAVITY in obj or outline:
                r_g = layout.row()
                r_g.enabled = not outline
                if is_v077(obj) or outline:
                    r_g.prop(obj, "bh_gravity_ui", text="引力", slider=True)
                else:
                    r_g.prop(obj, f'["{GRAVITY}"]', text="引力", slider=True)

            if RING_ANGLE in obj:
                layout.prop(obj, f'["{RING_ANGLE}"]', text="光环位置", slider=True)

            if RING_THICKNESS in obj:
                layout.prop(obj, f'["{RING_THICKNESS}"]', text="光环厚度", slider=True)

            if is_v077(obj) or outline:
                if not is_merge:
                    layout.prop(obj, "bh_illuminate_ui", text="照亮周围")
                _draw_viewport_quality(layout, obj)
            else:
                layout.prop(obj, f'["{LIGHT}"]', text="照亮周围")

        layout.separator()
        layout.operator("blackhole.organize_collections", text="整理到集合", icon="OUTLINER_COLLECTION")


class BLACKHOLE_PT_style_panel(bpy.types.Panel):
    bl_label = "样式与颜色"
    bl_parent_id = "BLACKHOLE_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "黑洞"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        obj = sphere_for(context.active_object)
        return is_v073(obj) or is_outline_v073(obj)

    def draw(self, context):
        layout = self.layout
        obj = sphere_for(context.active_object)
        if not obj:
            return
        outline = is_outline_v073(obj)

        layout.prop(obj, "bh_ring_style", text="光环样式")

        layout.prop(obj, "bh_split_arcs", text="分色细弧")
        arcs_col = layout.column(align=True)
        arcs_col.enabled = bool(obj.bh_split_arcs)
        arcs_col.prop(obj, "bh_arc_gap_len", text="断口长度", slider=True)
        arcs_col.prop(obj, "bh_arc_gap_pos", text="断口位置", slider=True)
        layout.prop(obj, "bh_rainbow_rim", text="彩边强度", slider=True)
        layout.prop(obj, "bh_filaments", slider=True)
        fil_col = layout.column(align=True)
        fil_col.enabled = obj.bh_filaments > 0.0
        fil_col.prop(obj, "bh_filament_reach", text="光丝范围", slider=True)
        layout.prop(obj, "bh_starfield", text="星空", slider=True)
        nebula = layout.column(align=True)
        nebula.enabled = obj.bh_starfield > 0.0
        neb_split = nebula.split(factor=0.34, align=True)
        neb_split.label(text="星云图")
        neb_split.template_ID(obj, "bh_nebula_image", open="image.open")
        row = nebula.row(align=True)
        row.prop(obj, P.NEBULA_U, slider=True)
        row.prop(obj, P.NEBULA_V, slider=True)
        nebula.prop(obj, P.NEBULA_SCALE)
        layout.prop(obj, P.STAR_POINTS, slider=True)

        layout.separator()
        layout.prop(obj, "bh_color_scheme", text="配色")

        col = layout.column(align=True)
        col.enabled = (obj.bh_color_scheme == "CUSTOM")
        col.prop(obj, "bh_main_color", text="主色")
        col.prop(obj, "bh_glow_color", text="辉光色")
        col.prop(obj, "bh_inner_color", text="内部色")

        layout.separator()
        layout.label(text="表面效果")
        layout.prop(obj, "bh_surface_type", text="类型")
        stype = obj.bh_surface_type
        if stype != "NONE":
            layout.prop(obj, "bh_surface_strength", text="强度", slider=True)
        if stype == "CONTOUR":
            layout.prop(obj, "bh_surface_color", text="线条颜色")
            layout.prop(obj, "bh_contour_width", text="线条粗细", slider=True)
            layout.prop(obj, "bh_surface_scale", text="疏密", slider=True)
            layout.prop(obj, "bh_surface_bump", text="凹凸", slider=True)
        elif stype == "TEXTURE":
            layout.prop(obj, "bh_surface_image", text="贴图")
            layout.prop(obj, "bh_surface_color", text="线条颜色")
            layout.prop(obj, "bh_surface_scale", text="大小", slider=True)
            layout.prop(obj, "bh_surface_bump", text="凹凸", slider=True)
            layout.prop(obj, "bh_surface_invert", text="反相")
        elif stype == "LASER":
            layout.prop(obj, "bh_surface_scale", text="大小", slider=True)
            layout.prop(obj, "bh_surface_image", text="贴图")
            if obj.bh_surface_image is not None:
                layout.prop(obj, "bh_surface_invert", text="反相")
            layout.prop(obj, "bh_surface_bump", text="凹凸", slider=True)

        layout.separator()
        layout.prop(obj, "bh_crystal", text="晶体面")
        if obj.bh_crystal:
            crystal = layout.column(align=True)
            for key in P.CRYSTAL_IMAGES:
                row = crystal.split(factor=0.34, align=True)
                row.label(text=obj.bl_rna.properties[key].name)
                row.template_ID(obj, key, open="image.open")
            crystal.prop(obj, P.CRYSTAL_SCALE)
            crystal.prop(obj, P.CRYSTAL_RELIEF, slider=True)
            crystal.prop(obj, P.CRYSTAL_COVERAGE, slider=True)
            flow = obj.bh_crystal_flow
            placement = crystal.row(align=True)
            placement.enabled = 0.0 < obj.bh_crystal_coverage < 1.0 or flow != "CRAWL"
            placement.prop(obj, P.CRYSTAL_DIRECTION)
            motion = layout.column(align=True)
            motion.prop(obj, P.CRYSTAL_FLOW)
            motion.prop(obj, P.CRYSTAL_SPEED)
            if flow in {"SLIDE", "WATER"}:
                motion.prop(obj, P.CRYSTAL_FLOW_ANGLE)
            if flow in P.CRYSTAL_ACTIVITY_FLOWS:
                motion.prop(obj, P.CRYSTAL_ACTIVITY, slider=True)
            motion.prop(obj, P.CRYSTAL_ANIM)
            time = motion.row(align=True)
            time.enabled = not obj.bh_crystal_anim
            time.prop(obj, P.CRYSTAL_TIME)
            motion.operator("blackhole.freeze_crystal")

        fx_col = layout.column()
        fx_col.prop(obj, "bh_haze", text="体积雾")
        fx_col.prop(obj, "bh_sparkles", text="闪光微尘")
        fx_col.prop(obj, "bh_debris", text="碎石")
        row = fx_col.row()
        row.enabled = bool(obj.bh_debris)
        row.prop(obj, "bh_debris_material", text="碎石材质")
        fx_col.prop(obj, "bh_escape_particles", text="逸散粒子")
        row_esc = fx_col.row()
        row_esc.enabled = bool(obj.bh_escape_particles)
        row_esc.prop(obj, "bh_escape_amount", text="数量", slider=True)

        if obj.bh_escape_particles or obj.bh_debris or obj.bh_sparkles or DIS.controllers_for(obj, context.scene):
            pbox = layout.box()
            pbox.prop(obj, "bh_particle_layout", text="分布方式")
            pbox.prop(obj, "bh_particle_seed", text="随机种子")
            pbox.prop(obj, "bh_particle_anim", text="粒子动画")
            row_pt = pbox.row(align=True)
            row_pt.enabled = not bool(obj.bh_particle_anim)
            row_pt.prop(obj, "bh_particle_time", text="粒子时间")
            pbox.operator("blackhole.freeze_particles", text="冻结当前帧")

        layout.separator()
        r_dist = layout.row()
        r_dist.enabled = not outline
        r_dist.prop(obj, "bh_disturbance", text="扰动")


_OBJECT_PROPS = (
    ("bh_diameter", lambda: FloatProperty(
        name="直径", description="暗核加主光环的可见直径", unit="LENGTH",
        min=.0001, soft_max=5, get=diameter, set=set_diameter)),
    ("bh_dissolve_progress", lambda: FloatProperty(
        name="消散进度", description="从靠近黑洞的一侧向远侧推进",
        min=0.0, max=1.0, update=_on_dissolve_update)),
    ("bh_dissolve_size", lambda: FloatProperty(
        name="碎片大小", description="脱落碎片的大小倍率", min=0.1, soft_max=2.0, max=3.0,
        default=1.0, update=_on_dissolve_update)),
    ("bh_gravity_ui", lambda: FloatProperty(
        name="引力", description="使光环外的背景弯曲", min=0.0, max=1.0,
        get=_get_gravity_ui, set=_set_gravity_ui)),
    ("bh_illuminate_ui", lambda: BoolProperty(
        name="照亮周围", description="向周围物体投射辉光与接触光",
        get=_get_light_ui, set=_set_light_ui)),
    ("bh_viewport_preview", lambda: BoolProperty(
        name="轻量视口",
        description="视口保留暗核、主环和基础纹理，简化光丝和晶体，暂停重型外效。完整预览可查看全部效果",
        default=False, update=_on_param_update)),
    ("bh_preset", lambda: EnumProperty(
        name="预设", items=P.PRESETS, default="ENERGY_DOME", update=_on_preset_update)),
    ("bh_variation", lambda: IntProperty(
        name="变化",
        description="单个黑洞或轮廓物体的随机变化种子（同一种子可精确复现完全一致的外观）",
        default=0, min=0, max=999999, soft_max=9999, update=_on_variation_update)),
    ("bh_ring_style", lambda: EnumProperty(
        name="光环样式", items=P.RING_STYLES, default="SPLIT", update=_on_param_update)),
    ("bh_split_arcs", lambda: BoolProperty(
        name="分色细弧", description="在光环外沿叠加贴合球面或轮廓的流色细弧",
        default=True, update=_on_param_update)),
    ("bh_rainbow_rim", lambda: FloatProperty(
        name="彩边强度",
        description="在光环边缘叠加光谱彩虹描边与流色细弧的强度（自定义配色下同样保持光谱彩边点缀；设为 0 时完全跳过零开销）",
        min=0.0, max=1.0, default=P.DEFAULT_RAINBOW_RIM, subtype="FACTOR", update=_on_param_update)),
    (P.FILAMENT_ATTR, lambda: FloatProperty(
        name="外扩光丝", description="调节从外沿向外散开的流光丝束、内侧淡冷弧与星云散边。0 关闭，变化与光环位置控制汇入方向",
        min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_on_param_update)),
    (P.FILAMENT_REACH_ATTR, lambda: FloatProperty(
        name="光丝范围", description="外扩光丝与散边向外延伸的距离倍率",
        min=0.5, max=2.0, default=P.DEFAULT_FILAMENT_REACH, update=_on_param_update)),
    (P.STARFIELD_ATTR, lambda: FloatProperty(
        name="星空", description="在暗核内与光环外沿叠加伪星空星点、弯曲透镜弧纹与星尘散边（0 关闭，变化移动星点）",
        min=0.0, max=1.0, default=P.DEFAULT_STARFIELD, subtype="FACTOR", update=_on_param_update)),
    ("bh_nebula_image", lambda: PointerProperty(
        name="星云图",
        description="主环内暗核的星云/星空贴图（支持 PNG/JPG/EXR/HDR，留空使用内置星云图）",
        type=bpy.types.Image, update=_on_nebula_image_update)),
    (P.NEBULA_U, lambda: FloatProperty(
        name="星云位置 U", description="沿贴图 U 方向移动暗核星云的取样", min=-1.0, max=1.0,
        default=0.0, update=_on_shader_value_update)),
    (P.NEBULA_V, lambda: FloatProperty(
        name="星云位置 V", description="径向或纵向移动星云图", min=-1.0, max=1.0,
        default=0.0, update=_on_shader_value_update)),
    (P.NEBULA_SCALE, lambda: FloatProperty(
        name="星云缩放", description="星云图取样缩放，值越大图案越密",
        min=0.25, max=8.0, default=1.0, update=_on_shader_value_update)),
    (P.STAR_POINTS, lambda: FloatProperty(
        name="星点", description="独立于星云图，在光环和暗核添加程序星点",
        min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_on_shader_value_update)),
    ("bh_arc_gap_len", lambda: FloatProperty(
        name="断口长度", description="细弧断开的角度范围（0° 为整圈闭合）",
        min=0.0, max=180.0, default=P.DEFAULT_ARC_GAP_LEN, update=_on_param_update)),
    ("bh_arc_gap_pos", lambda: FloatProperty(
        name="断口位置", description="细弧断口在画面中的位置（0° 在上方，顺时针增加）",
        min=0.0, max=360.0, default=P.DEFAULT_ARC_GAP_POS, update=_on_param_update)),
    ("bh_color_scheme", lambda: EnumProperty(
        name="配色", items=P.COLOR_SCHEMES, default="SPECTRAL", update=_on_param_update)),
    ("bh_main_color", lambda: FloatVectorProperty(
        name="主色", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(1.0, 0.45, 0.80), update=_on_param_update)),
    ("bh_glow_color", lambda: FloatVectorProperty(
        name="辉光色", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(1.0, 0.12, 0.56), update=_on_param_update)),
    ("bh_inner_color", lambda: FloatVectorProperty(
        name="内部色", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(0.48, 0.18, 0.34), update=_on_param_update)),
    ("bh_haze", lambda: BoolProperty(
        name="体积雾", default=False, update=_on_param_update)),
    ("bh_sparkles", lambda: BoolProperty(
        name="闪光微尘", default=False, update=_on_param_update)),
    ("bh_crystal", lambda: BoolProperty(
        name="晶体面", default=False, update=_on_param_update)),
    ("bh_crystal_alpha", lambda: PointerProperty(
        name="晶体 Alpha", description="灰度或透明度遮罩，白色显示晶体",
        type=bpy.types.Image, update=_on_param_update)),
    ("bh_crystal_normal", lambda: PointerProperty(
        name="晶体法线", description="切线空间 +Y 法线贴图，使用 Non-Color",
        type=bpy.types.Image, update=_on_param_update)),
    ("bh_crystal_height", lambda: PointerProperty(
        name="晶体置换", description="灰度高度贴图，通过凹凸隆起晶体面",
        type=bpy.types.Image, update=_on_param_update)),
    (P.CRYSTAL_SCALE, lambda: FloatProperty(
        name="晶体缩放", description="值越大晶面和贴图越密。超过 2 后只缓慢变密（8 约等于 3.5），保证图案仍看得清",
        min=0.25, max=8.0, default=1.0, update=_on_shader_value_update)),
    (P.CRYSTAL_RELIEF, lambda: FloatProperty(
        name="隆起强度", description="调节晶面凸起和棱边受光",
        min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_on_crystal_workload_update)),
    (P.CRYSTAL_COVERAGE, lambda: FloatProperty(
        name="覆盖范围", description="从晶体位置向外扩展。0 隐藏晶体，1 覆盖整个表面",
        min=0.0, max=1.0, default=1.0, subtype="FACTOR", update=_on_shader_value_update)),
    (P.CRYSTAL_DIRECTION, lambda: FloatVectorProperty(
        name="晶体位置", description="拖动方向球，在物体局部空间选择晶体生长的位置",
        size=3, min=-1.0, max=1.0, default=(0.0, -1.0, 0.0), subtype="DIRECTION", update=_on_shader_value_update)),
    (P.CRYSTAL_ACTIVITY, lambda: FloatProperty(
        name="活性", description="控制纹理流动、边缘起伏和细微隆起的幅度",
        min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_on_crystal_workload_update)),
    (P.CRYSTAL_FLOW, lambda: EnumProperty(
        name="流动方式", items=P.CRYSTAL_FLOW_MODES, default=P.DEFAULT_CRYSTAL_FLOW, update=_on_param_update)),
    (P.CRYSTAL_SPEED, lambda: FloatProperty(
        name="流动速度", description="速度为 0 时保持静止，负值反向",
        min=-4.0, max=4.0, soft_min=-2.0, soft_max=2.0, default=1.0, update=_on_shader_value_update)),
    (P.CRYSTAL_FLOW_ANGLE, lambda: FloatProperty(
        name="流动方向", description="以晶体所在面为基准，调整滑移或水波的方向",
        min=-math.pi, max=math.pi, default=0.0, subtype="ANGLE", update=_on_shader_value_update)),
    (P.CRYSTAL_ANIM, lambda: BoolProperty(
        name="晶体动画", description="开启后晶体跟随时间轴播放",
        default=False, update=_on_shader_value_update)),
    (P.CRYSTAL_TIME, lambda: FloatProperty(
        name="晶体时间", description="关闭晶体动画时使用的帧号，可以挑选静帧",
        default=1.0, soft_min=1.0, soft_max=240.0, update=_on_shader_value_update)),
    ("bh_debris", lambda: BoolProperty(
        name="碎石", default=False, update=_on_param_update)),
    ("bh_debris_material", lambda: PointerProperty(
        name="碎石材质", type=bpy.types.Material, update=_on_param_update)),
    ("bh_escape_particles", lambda: BoolProperty(
        name="逸散粒子", description="在黑洞周围向外逸散的微型黑洞粒子与柔和发光圆点",
        default=False, update=_on_param_update)),
    ("bh_escape_amount", lambda: FloatProperty(
        name="数量", description="逸散粒子的数量倍率",
        min=0.1, soft_max=2.5, max=3.0, default=P.DEFAULT_ESCAPE_COUNT, update=_on_param_update)),
    ("bh_particle_anim", lambda: BoolProperty(
        name="粒子动画", description="开启后逸散粒子、碎石与闪光微尘跟随时间轴无缝循环流动",
        default=False, update=_on_param_update)),
    ("bh_particle_time", lambda: FloatProperty(
        name="粒子时间", description="关闭粒子动画时定格的粒子时刻（对应帧数）",
        soft_min=0.0, soft_max=240.0, default=P.DEFAULT_PARTICLE_TIME, update=_on_param_update)),
    ("bh_particle_layout", lambda: EnumProperty(
        name="分布方式", items=P.PARTICLE_LAYOUTS,
        default=P.DEFAULT_PARTICLE_LAYOUT, update=_on_param_update)),
    ("bh_particle_seed", lambda: IntProperty(
        name="随机种子", description="默认跟随「变化」种子；设为非 0 时在「变化」基础上额外偏移粒子排布（与粒子时间配合生效）",
        default=P.DEFAULT_PARTICLE_SEED, min=0, soft_max=9999, update=_on_param_update)),
    ("bh_disturbance", lambda: EnumProperty(
        name="扰动", items=P.DISTURBANCES, default="NONE", update=_on_param_update)),
    ("bh_surface_type", lambda: EnumProperty(
        name="类型", items=P.SURFACE_TYPES, default="NONE", update=_on_param_update)),
    ("bh_surface_strength", lambda: FloatProperty(
        name="强度", min=0.0, soft_max=2.5, max=4.0, default=1.0, update=_on_param_update)),
    ("bh_surface_color", lambda: FloatVectorProperty(
        name="线条颜色", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(0.86, 0.72, 1.0), update=_on_param_update)),
    ("bh_contour_width", lambda: FloatProperty(
        name="线条粗细", min=0.1, soft_max=2.5, max=3.0, default=1.0, update=_on_param_update)),
    ("bh_surface_scale", lambda: FloatProperty(
        name="疏密/大小", min=0.2, soft_max=4.0, max=6.0, default=1.0, update=_on_param_update)),
    ("bh_surface_bump", lambda: FloatProperty(
        name="凹凸", min=-1.0, max=1.0, default=0.45, update=_on_param_update)),
    ("bh_surface_invert", lambda: BoolProperty(
        name="反相", default=False, update=_on_param_update)),
    ("bh_surface_image", lambda: PointerProperty(
        name="贴图", type=bpy.types.Image, update=_on_param_update)),
    # 0.7.9 Merge group properties
    ("bh_merge_enabled", lambda: BoolProperty(
        name="融合", description="开启后成员黑洞按距离平滑融合成一体；关闭后恢复为各自独立球体",
        default=True, update=_on_merge_update)),
    ("bh_merge_amount", lambda: FloatProperty(
        name="融合程度", description="控制黑洞开始产生融球粘连的距离与连接颈部的粗细",
        min=0.0, max=1.0, default=0.45, subtype="FACTOR", update=_on_merge_update)),
    # 0.7.9 Array / Mirror controller properties
    ("bh_array_mode", lambda: EnumProperty(
        name="方式", items=P.ARRAY_MODES, default="LINEAR", update=_on_array_mirror_update)),
    ("bh_array_axis", lambda: EnumProperty(
        name="轴向", items=P.AXIS_ITEMS, default="X", update=_on_array_mirror_update)),
    ("bh_array_count", lambda: IntProperty(
        name="数量", min=2, max=32, soft_max=16, default=4, update=_on_array_mirror_update)),
    ("bh_array_spacing", lambda: FloatProperty(
        name="间距", description="相邻副本间距（相对可见直径的倍率）",
        min=0.2, soft_max=4.0, max=13.0, default=1.5, update=_on_array_mirror_update)),
    ("bh_array_radius", lambda: FloatProperty(
        name="半径", unit="LENGTH", min=0.1, soft_max=10.0, default=2.6, update=_on_array_mirror_update)),
    ("bh_array_angle", lambda: FloatProperty(
        name="角度", min=10.0, max=360.0, default=360.0, update=_on_array_mirror_update)),
    ("bh_mirror_x", lambda: BoolProperty(
        name="镜像 X", default=True, update=_on_array_mirror_update)),
    ("bh_mirror_y", lambda: BoolProperty(
        name="镜像 Y", default=False, update=_on_array_mirror_update)),
    ("bh_mirror_z", lambda: BoolProperty(
        name="镜像 Z", default=False, update=_on_array_mirror_update)),
    ("bh_mirror_pivot", lambda: EnumProperty(
        name="镜像中心", items=P.MIRROR_PIVOTS, default="ORIGIN", update=_on_array_mirror_update)),
    ("bh_inst_var_look", lambda: BoolProperty(
        name="外观各不同", description="每个阵列/镜像副本独立随机化光环、细弧与配色细节（经 Cycles 实例随机驱动）",
        default=False, update=_on_array_mirror_update)),
    ("bh_inst_var_particles", lambda: BoolProperty(
        name="粒子各不同", description="每个阵列/镜像副本拥有各自独立的微尘、碎石与逸散粒子排布",
        default=False, update=_on_array_mirror_update)),
)

_CLASSES = (
    BLACKHOLE_OT_add,
    BLACKHOLE_OT_delete_black_hole,
    BLACKHOLE_OT_apply_outline,
    BLACKHOLE_OT_remove_outline,
    BLACKHOLE_OT_reroll_variation,
    BLACKHOLE_OT_organize_collections,
    BLACKHOLE_OT_freeze_particles,
    BLACKHOLE_OT_freeze_crystal,
    BLACKHOLE_OT_full_viewport,
    BLACKHOLE_OT_merge_selected,
    BLACKHOLE_OT_split_merge_group,
    BLACKHOLE_OT_create_array,
    BLACKHOLE_OT_create_mirror,
    BLACKHOLE_OT_realize_array_mirror,
    BLACKHOLE_OT_remove_array_mirror,
    BLACKHOLE_OT_bind_dissolve,
    BLACKHOLE_OT_remove_dissolve,
    BLACKHOLE_PT_panel,
    BLACKHOLE_PT_style_panel,
)


_PENDING_SCENES = {}


def _reconcile_scene(scene, updates=()):
    global _RECONCILING_COLS, _SYNCING_GROUPS
    if _RECONCILING_COLS:
        return
    _RECONCILING_COLS = _SYNCING_GROUPS = True
    try:
        COL.reconcile_collections(scene, rebuild_helpers_fn=_attach_sphere_helpers)
        owners = [obj for obj in scene.objects if is_v080(obj) or is_outline_v080(obj)]
        if "RESTORE" in updates:
            for owner in owners:
                if owner.bh_viewport_preview or any(S.material_needs_refresh(slot.material) for slot in owner.material_slots):
                    sync_black_hole(owner)
        for owner in owners:
            if is_v080(owner):
                col = COL.get_owned_collection(scene, owner)
                if col:
                    guide = FX.ensure_solid_guide(owner, col)
                    COL.mark_helpers(col, owner, [guide])
            elif GRP.is_merge_group(owner):
                for helper in owner.children:
                    if helper.get(ROLE) == "outline_halo" and helper.display_type != "WIRE":
                        helper.display_type = "WIRE"
        preview_sources = [obj for obj in owners if obj.bh_viewport_preview and GRP.has_particles(obj)
                           and not obj.hide_render]
        limit = GRP.PREVIEW_PARTICLE_LIMIT
        skipped_fx = set(preview_sources[limit:])
        GRP.reconcile_live_groups(scene, sync_black_hole, sync_outline_object,
                                  repair_source_fn=_attach_sphere_helpers,
                                  preview_slots=max(limit - len(preview_sources), 0))
        DIS.reconcile(scene)
        COL.cleanup_orphan_collections(scene)
        for obj in scene.objects:
            if not (is_v080(obj) or is_outline_v080(obj)):
                continue
            if "RESTORE" in updates and GRP.is_merge_group(obj):
                sync_outline_object(obj)
            if "MATERIAL" in updates and obj.bh_debris and obj.bh_debris_material is None:
                FX.sync_debris_material(obj)
            if "IMAGE" in updates and (obj.bh_filaments > 0.0 or obj.bh_starfield > 0.0):
                if obj.bh_nebula_image is None:
                    _on_nebula_image_update(obj, None)
            if not GRP.is_merge_group(obj) and ("SCENE" in updates or obj.bh_viewport_preview):
                FX.sync_fx_children(obj, scene=scene, skip_preview_fx=obj in skipped_fx)
    finally:
        _RECONCILING_COLS = _SYNCING_GROUPS = False


def _flush_scene_updates():
    if bpy.app.is_job_running("RENDER"):
        return 0.1
    if bpy.context.mode != "OBJECT":
        return 0.1
    pending = list(_PENDING_SCENES.items())
    _PENDING_SCENES.clear()
    for name, updates in pending:
        scene = bpy.data.scenes.get(name)
        if scene:
            _reconcile_scene(scene, updates)
            if bpy.context.scene == scene and bpy.context.view_layer:
                bpy.context.view_layer.update()
    return 0.0 if _PENDING_SCENES else None


def _queue_scene_update(scene, updates=()):
    _PENDING_SCENES.setdefault(scene.name, set()).update(updates)
    if not bpy.app.timers.is_registered(_flush_scene_updates):
        bpy.app.timers.register(_flush_scene_updates, first_interval=0.0)


_OBJECT_COUNTS = {}
_OWNED_KEYS = (P.TAG, ROLE, VERSION_TAG, P.OUTLINE_TAG)


def _touches_black_holes(depsgraph):
    for update in depsgraph.updates:
        obj = update.id
        if isinstance(obj, bpy.types.Object):
            obj = obj.original
            if any(key in obj for key in _OWNED_KEYS):
                return True
    return False


@bpy.app.handlers.persistent
def _on_depsgraph_update(scene, depsgraph):
    if _RECONCILING_COLS or depsgraph.mode != "VIEWPORT":
        return
    updates = {kind for kind in ("MATERIAL", "IMAGE", "SCENE", "OBJECT", "COLLECTION")
               if depsgraph.id_type_updated(kind)}
    if not updates or COL.find_root_collection(scene) is None:
        return
    # 0.8.18: moving, editing or playing back objects that are not black holes, their helpers or
    # outline targets needs no reconcile pass. Adding or deleting objects still does.
    count = len(scene.objects)
    same_count = _OBJECT_COUNTS.get(scene.name) == count
    _OBJECT_COUNTS[scene.name] = count
    if updates == {"OBJECT"} and same_count and not _touches_black_holes(depsgraph):
        return
    _queue_scene_update(scene, updates)


@bpy.app.handlers.persistent
def _on_restore(_):
    _PENDING_SCENES.clear()
    for scene in bpy.data.scenes:
        if COL.find_root_collection(scene):
            _queue_scene_update(scene, {"SCENE", "RESTORE"})


def _queue_initial_update():
    _on_restore(None)
    return None


_HANDLER_PAIRS = (
    ("depsgraph_update_post", _on_depsgraph_update),
    ("load_post", _on_restore),
    ("undo_post", _on_restore),
    ("redo_post", _on_restore),
)


def register():
    for name, factory in _OBJECT_PROPS:
        setattr(bpy.types.Object, name, factory())
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    for hname, fn in _HANDLER_PAIRS:
        hlist = getattr(bpy.app.handlers, hname)
        if fn not in hlist:
            hlist.append(fn)
    if not bpy.app.timers.is_registered(_queue_initial_update):
        bpy.app.timers.register(_queue_initial_update, first_interval=0.0)


def unregister():
    for callback in (_queue_initial_update, _flush_scene_updates):
        if bpy.app.timers.is_registered(callback):
            bpy.app.timers.unregister(callback)
    _PENDING_SCENES.clear()
    _OBJECT_COUNTS.clear()
    for hname, fn in _HANDLER_PAIRS:
        hlist = getattr(bpy.app.handlers, hname)
        if fn in hlist:
            hlist.remove(fn)
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    for name, _ in reversed(_OBJECT_PROPS):
        if hasattr(bpy.types.Object, name):
            delattr(bpy.types.Object, name)
