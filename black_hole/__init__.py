"""Camera-ray emission, single-pass Cycles deflection, per-hole deterministic variation (变化 / 换一个),
camera-aware disc clearance, full shape-driven outline halo shells & FX, rainbow rim accent (彩边强度),
and collection management for 黑洞能源 0.7.8."""
bl_info = {
    "name": "黑洞能源 · Black Hole",
    "author": "Codex",
    "version": (0, 7, 8),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 > 黑洞",
    "description": "高性能多预设黑洞、任意物体完整形状光环壳、彩边强度、每洞独立变化与集合管理",
    "category": "Add Mesh",
}

import importlib
import json
import random
import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, PointerProperty

from . import presets as P
from . import shaders as S
from . import fx as FX
from . import collections as COL

if "bpy" in locals():
    importlib.reload(P)
    importlib.reload(S)
    importlib.reload(FX)
    importlib.reload(COL)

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
_SYS_RNG = random.SystemRandom()

_OUTLINE_ALLOWED_TYPES = {"MESH", "FONT", "CURVE", "SURFACE", "META"}


def diameter(obj):
    return abs(obj.scale.x) * 2


def set_diameter(obj, value):
    obj.scale = (value * .5,) * 3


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


def is_outline_v078(obj):
    return bool(obj and obj.get(P.OUTLINE_TAG))


def is_v078(obj):
    return bool(obj and obj.get(VERSION_TAG) and not obj.get(P.OUTLINE_TAG))


def sphere_for(obj):
    if obj and (obj.get(ROLE) or obj.get("bh_role_077") or obj.get("bh_role_076") or obj.get("bh_role_075")
                or obj.get("bh_role_074") or obj.get("bh_role_073") or obj.get("bh_role_072")
                or obj.get("bh_role_071") or obj.get("bh_role_070") or obj.get("bh_role_060")
                or obj.get("bh_role_050") or obj.get("bh_role_040") or obj.get("bh_role_030")
                or (obj.type == "LIGHT" and obj.get(TAG))):
        obj = obj.parent
    if obj and is_outline_v078(obj):
        return obj
    return obj if obj and obj.type == "MESH" and obj.get(TAG) else None


# Aliases for script compatibility
is_outline_v077 = is_outline_v078
is_outline_v076 = is_outline_v078
is_outline_v075 = is_outline_v078
is_outline_v074 = is_outline_v078
is_outline_v073 = is_outline_v078
is_v077 = is_v078
is_v076 = is_v078
is_v075 = is_v078
is_v074 = is_v078
is_v073 = is_v078
is_v072 = is_v078
is_v071 = is_v078
is_v070 = is_v078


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


def _sync_common_shader_attrs(obj):
    dirty = False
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

    # Core object surface keeps dark core, crisp edge, surface effects & crystal
    # (outer arcs/halo now live on the shape-driven outer halo shell when style != THIN_EDGE!)
    mat = S.shared_outline_material(
        style_id=obj.bh_ring_style,
        scheme_mode=obj.bh_color_scheme,
        split_arcs=(bool(obj.bh_split_arcs) and obj.bh_ring_style == "THIN_EDGE"),
        crystal=bool(obj.bh_crystal),
        surf_type=obj.bh_surface_type,
        surface_image=active_img,
    )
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

    S.sync_light_colors(obj)
    # Gravity refraction is intentionally disabled on outline objects (single-layer low-poly shell
    # produces visible outer seams & concave discontinuities on Torus/Cube/Text).
    FX.sync_outline_halo(obj, gravity_on=False)
    FX.sync_fx_children(obj, force_full=force_full)
    if dirty:
        obj.update_tag()


def sync_black_hole(obj, force_full=False):
    """Push RNA property values into Cycles attributes, 2-slot lean materials, and child FX.
    Core material is always full quality; 视口预览 only hides fog & lowers particle density in viewport."""
    if is_outline_v074(obj):
        sync_outline_object(obj, force_full=force_full)
        return
    if not is_v074(obj):
        return
    dirty = _sync_common_shader_attrs(obj)
    dirty |= _set_attr_if_changed(obj, P.DISTURB_ATTR, P.DISTURB_TO_INDEX.get(obj.bh_disturbance, 0.0))
    dirty |= _set_attr_if_changed(obj, P.ARC_GAP_LEN_ATTR, float(obj.bh_arc_gap_len))
    dirty |= _set_attr_if_changed(obj, P.ARC_GAP_POS_ATTR, float(obj.bh_arc_gap_pos))

    surf_img = getattr(obj, "bh_surface_image", None)
    if surf_img is not None and surf_img.name not in bpy.data.images:
        surf_img = None
    active_img = surf_img if obj.bh_surface_type in ("TEXTURE", "LASER") else None
    gravity_on = float(obj.get(GRAVITY, DEFAULT_GRAVITY)) > 1e-6
    light_on = bool(obj.get(LIGHT, True))

    mat_car, mat_con = S.shared_core_materials(
        style_id=obj.bh_ring_style,
        scheme_mode=obj.bh_color_scheme,
        split_arcs=bool(obj.bh_split_arcs),
        arc_gap_on=(float(obj.bh_arc_gap_len) > 1e-4),
        crystal=bool(obj.bh_crystal),
        surf_type=obj.bh_surface_type,
        surface_image=active_img,
        disturb=obj.bh_disturbance,
        gravity_on=gravity_on,
        light_on=light_on,
        rainbow_on=(float(obj.bh_rainbow_rim) > 1e-4),
    )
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

    S.sync_light_colors(obj)
    FX.sync_fx_children(obj, force_full=force_full)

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
    FX.sync_fx_children(obj, force_full=False)
    obj.update_tag()


def _on_param_update(obj, context):
    if _APPLYING_PRESET:
        return
    if is_outline_v073(obj):
        sync_outline_object(obj)
    elif is_v073(obj):
        sync_black_hole(obj)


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

    # Dummy context-like holder not needed: pass collection explicitly to FX builders!
    FX.create_haze(bpy.context, sphere, collection=child_col)
    FX.create_sparkles(bpy.context, sphere, collection=child_col)
    FX.create_debris(bpy.context, sphere, collection=child_col)
    FX.create_escape_particles(bpy.context, sphere, collection=child_col)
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
        to_remove = list(obj.children) + [obj]
        for o in to_remove:
            bpy.data.objects.remove(o, do_unlink=True)
        COL.cleanup_empty_collections(scene)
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
        if obj and not is_outline_v073(obj):
            row_top.operator("blackhole.delete_black_hole", text="", icon="TRASH")

        row_out = layout.row(align=True)
        row_out.operator("blackhole.apply_outline", text="给选中物体加黑洞效果")
        if obj and is_outline_v073(obj):
            row_out.operator("blackhole.remove_outline", text="移除")

        if obj:
            outline = is_outline_v073(obj)
            if outline:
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
                layout.prop(obj, "bh_illuminate_ui", text="照亮周围")
                layout.prop(obj, "bh_viewport_preview", text="视口预览")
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

        if obj.bh_escape_particles or obj.bh_debris or obj.bh_sparkles:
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
        name="直径", unit="LENGTH", min=.0001, soft_max=5, get=diameter, set=set_diameter)),
    ("bh_gravity_ui", lambda: FloatProperty(
        name="引力", description="使光环外的背景弯曲", min=0.0, max=1.0,
        get=_get_gravity_ui, set=_set_gravity_ui)),
    ("bh_illuminate_ui", lambda: BoolProperty(
        name="照亮周围", description="向周围物体投射辉光与接触光",
        get=_get_light_ui, set=_set_light_ui)),
    ("bh_viewport_preview", lambda: BoolProperty(
        name="视口预览",
        description="在视口中临时隐藏体积雾并降低粒子/碎石数量（核心外观、细弧、表面效果与晶体面完全保留），最终渲染自动保持完整画质",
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
)

_CLASSES = (
    BLACKHOLE_OT_add,
    BLACKHOLE_OT_delete_black_hole,
    BLACKHOLE_OT_apply_outline,
    BLACKHOLE_OT_remove_outline,
    BLACKHOLE_OT_reroll_variation,
    BLACKHOLE_OT_organize_collections,
    BLACKHOLE_OT_freeze_particles,
    BLACKHOLE_PT_panel,
    BLACKHOLE_PT_style_panel,
)


@bpy.app.handlers.persistent
def _on_depsgraph_update(scene, depsgraph):
    """Cheap selective sync:
    - MATERIAL update -> restore default rock if a picked 碎石材质 was deleted.
    - SCENE update -> keep CAMERA-mode FX pointed at scene.camera (zero cost on normal frames!).
    - OBJECT / COLLECTION update -> reconcile renamed/duplicated (Shift+D) collections & empty cleanup."""
    global _RECONCILING_COLS
    mat_upd = depsgraph.id_type_updated("MATERIAL")
    sc_upd = depsgraph.id_type_updated("SCENE")
    obj_upd = depsgraph.id_type_updated("OBJECT") or depsgraph.id_type_updated("COLLECTION")
    if not mat_upd and not sc_upd and not obj_upd:
        return
    if obj_upd and not _RECONCILING_COLS:
        _RECONCILING_COLS = True
        try:
            COL.reconcile_collections(scene, rebuild_helpers_fn=_attach_sphere_helpers)
        finally:
            _RECONCILING_COLS = False
    if mat_upd or sc_upd:
        for obj in scene.objects:
            if not (is_v077(obj) or is_outline_v077(obj)):
                continue
            if mat_upd and obj.bh_debris and getattr(obj, "bh_debris_material", None) is None:
                FX.sync_debris_material(obj)
            if sc_upd:
                FX.sync_scene_camera_for_hole(obj, scene=scene)


_HANDLER_PAIRS = (
    ("depsgraph_update_post", _on_depsgraph_update),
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


def unregister():
    for hname, fn in _HANDLER_PAIRS:
        hlist = getattr(bpy.app.handlers, hname)
        if fn in hlist:
            hlist.remove(fn)
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    for name, _ in reversed(_OBJECT_PROPS):
        if hasattr(bpy.types.Object, name):
            delattr(bpy.types.Object, name)
