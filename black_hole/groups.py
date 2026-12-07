"""0.8.0 Merge groups (analytic Newton-projected SDF smooth-min + analytic halo) and Array / Mirror instancing."""
import json
import math
import bpy
from mathutils import Vector

from . import presets as P
from . import shaders as S
from . import fx as FX
from . import collections as COL


# ---------------------------------------------------------------------------
# Helpers for identifying merge groups & array/mirror controllers
# ---------------------------------------------------------------------------

def is_merge_group(obj):
    return bool(obj and obj.get(P.MERGE_GROUP_TAG))


def is_array_ctrl(obj):
    return bool(obj and obj.get(P.ARRAY_CTRL_TAG))


def is_mirror_ctrl(obj):
    return bool(obj and obj.get(P.MIRROR_CTRL_TAG))


def is_array_or_mirror(obj):
    return is_array_ctrl(obj) or is_mirror_ctrl(obj)


def get_source_sphere(ctrl_obj):
    if not ctrl_obj:
        return None
    name = ctrl_obj.get(P.ARRAY_SOURCE_TAG)
    if not name:
        return None
    ob = bpy.data.objects.get(name)
    return ob if (ob and ob.get(P.VERSION_TAG) and not ob.get(P.OUTLINE_TAG)) else None


def get_merge_members(group_obj):
    """Return list of live member objects (black hole spheres or array copy empties)."""
    if not is_merge_group(group_obj):
        return []
    try:
        names = json.loads(group_obj.get(P.MERGE_MEMBERS_TAG, "[]"))
    except Exception:
        return []
    out = []
    for n in names:
        ob = bpy.data.objects.get(n)
        if ob is not None:
            out.append(ob)
    return out


# ---------------------------------------------------------------------------
# 1. Metaball-like Merge Groups (VolumeCube + Shifted Log-Sum-Exp Smooth-Min)
# ---------------------------------------------------------------------------

def _gn_m(tree, op, a, b=None):
    n = tree.nodes.new("ShaderNodeMath")
    n.operation = op
    if isinstance(a, (int, float)):
        n.inputs[0].default_value = float(a)
    else:
        tree.links.new(a, n.inputs[0])
    if b is not None:
        if isinstance(b, (int, float)):
            n.inputs[1].default_value = float(b)
        else:
            tree.links.new(b, n.inputs[1])
    return n.outputs[0]


def _gn_v(tree, op, a, b=None):
    n = tree.nodes.new("ShaderNodeVectorMath")
    n.operation = op
    if isinstance(a, tuple):
        n.inputs[0].default_value = a
    else:
        tree.links.new(a, n.inputs[0])
    if b is not None:
        if isinstance(b, (int, float)):
            n.inputs["Scale" if op == "SCALE" else 1].default_value = float(b)
        elif isinstance(b, tuple):
            n.inputs[1].default_value = b
        else:
            tree.links.new(b, n.inputs["Scale" if op == "SCALE" else 1])
    return n.outputs["Value" if op in ("DISTANCE", "DOT_PRODUCT", "LENGTH") else "Vector"]


def _gn_smoothstep(tree, x, lo, hi):
    t = _gn_m(tree, "DIVIDE", _gn_m(tree, "SUBTRACT", x, lo), max(hi - lo, 1e-5))
    t = _gn_m(tree, "MINIMUM", _gn_m(tree, "MAXIMUM", t, 0.0), 1.0)
    tt = _gn_m(tree, "MULTIPLY", t, t)
    return _gn_m(tree, "MULTIPLY", tt, _gn_m(tree, "SUBTRACT", 3.0, _gn_m(tree, "MULTIPLY", 2.0, t)))


def _eval_lse_sdf_and_grad(tree, pos_sock, ctrs, rads, s_val):
    """Evaluate exact shifted Log-Sum-Exp smooth-min SDF and its exact analytical gradient at pos_sock:
      sdf(p)  = d_min - s * ln(sum_i w_i),   w_i = exp(-(d_i - d_min) / s)
      grad(p) = (sum_i w_i * (p - c_i) / |p - c_i|) / (sum_i w_i)
    Returns (sdf, grad_vec, grad_len, n_unit)."""
    dists = []
    udirs = []
    for ctr, r_i in zip(ctrs, rads):
        dv = _gn_v(tree, "SUBTRACT", pos_sock, ctr)
        dl = _gn_m(tree, "MAXIMUM", _gn_v(tree, "LENGTH", dv), 1e-5)
        u_i = _gn_v(tree, "SCALE", dv, _gn_m(tree, "DIVIDE", 1.0, dl))
        d_i = _gn_m(tree, "SUBTRACT", dl, r_i)
        dists.append(d_i)
        udirs.append(u_i)

    d_min = dists[0]
    for d_i in dists[1:]:
        d_min = _gn_m(tree, "MINIMUM", d_min, d_i)

    inv_neg_s = _gn_m(tree, "DIVIDE", -1.0, s_val)
    w_sum = None
    g_sum = None
    for d_i, u_i in zip(dists, udirs):
        diff = _gn_m(tree, "SUBTRACT", d_i, d_min)
        arg = _gn_m(tree, "MAXIMUM", _gn_m(tree, "MULTIPLY", diff, inv_neg_s), -40.0)
        w_i = _gn_m(tree, "EXPONENT", arg)
        w_sum = w_i if w_sum is None else _gn_m(tree, "ADD", w_sum, w_i)
        wu = _gn_v(tree, "SCALE", u_i, w_i)
        g_sum = wu if g_sum is None else _gn_v(tree, "ADD", g_sum, wu)

    w_safe = _gn_m(tree, "MAXIMUM", w_sum, 1.0)
    ln_sum = _gn_m(tree, "LOGARITHM", w_safe, math.e)
    sdf = _gn_m(tree, "SUBTRACT", d_min, _gn_m(tree, "MULTIPLY", s_val, ln_sum))
    grad = _gn_v(tree, "SCALE", g_sum, _gn_m(tree, "DIVIDE", 1.0, w_safe))
    g_len = _gn_v(tree, "LENGTH", grad)
    n_unit = _gn_v(tree, "NORMALIZE", grad)
    return sdf, grad, g_len, n_unit


def build_merge_sdf_gn(group_name, member_objs, scale_source_obj=None, is_halo=False):
    """Build a live 0.8.0 analytic Geometry Nodes tree for a merge group (core OR outer halo shell):
    - Uniform VolumeCube -> VolumeToMesh (Adaptivity = 0.0, zero stretched adaptive triangles!)
    - 2 exact Newton projection steps onto the analytical shifted Log-Sum-Exp smooth-min surface
    - Exact analytical normal attribute (bh_smooth_n) + convexity mask (bh_convex) stored on POINT domain!
    Updates live in C++ whenever any member moves, changes 直径, or changes 融合程度."""
    suffix = "外壳几何" if is_halo else "融合几何"
    ng_name = f"黑洞 · {suffix} · {group_name}"
    old = bpy.data.node_groups.get(ng_name)
    if old and old.type == "GEOMETRY":
        bpy.data.node_groups.remove(old, do_unlink=True)

    tree = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    s_blend = tree.interface.new_socket(name="融合程度", in_out="INPUT", socket_type="NodeSocketFloat")
    s_blend.default_value = 0.45
    if is_halo:
        s_off = tree.interface.new_socket(name="外扩距离", in_out="INPUT", socket_type="NodeSocketFloat")
        s_off.default_value = 0.36
    tree.interface.new_socket(name="材质", in_out="INPUT", socket_type="NodeSocketMaterial")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")
    pos = tree.nodes.new("GeometryNodeInputPosition").outputs["Position"]

    # Radius factor: dark-disc + rim radius of a sphere black hole in world units = abs(scale.x) * (CREST / VISIBLE)
    rad_fac = P.CREST / P.VISIBLE
    off_sock = _gn_m(tree, "MAXIMUM", gin.outputs["外扩距离"], 0.02) if is_halo else None

    src_r_sock = None
    if scale_source_obj is not None:
        oi_src = tree.nodes.new("GeometryNodeObjectInfo")
        oi_src.transform_space = "RELATIVE"
        oi_src.inputs["Object"].default_value = scale_source_obj
        sep_ss = tree.nodes.new("ShaderNodeSeparateXYZ")
        tree.links.new(oi_src.outputs["Scale"], sep_ss.inputs["Vector"])
        src_r_sock = _gn_m(tree, "MULTIPLY", _gn_m(tree, "ABSOLUTE", sep_ss.outputs["X"]), rad_fac)

    ctrs = []
    base_rads = []
    eff_rads = []
    for mob in member_objs:
        oi = tree.nodes.new("GeometryNodeObjectInfo")
        oi.transform_space = "RELATIVE"
        oi.inputs["Object"].default_value = mob
        ctr = oi.outputs["Location"]
        sep_s = tree.nodes.new("ShaderNodeSeparateXYZ")
        tree.links.new(oi.outputs["Scale"], sep_s.inputs["Vector"])
        sx_abs = _gn_m(tree, "ABSOLUTE", sep_s.outputs["X"])
        if src_r_sock is not None and mob.get(P.ARRAY_COPY_TAG) is not None:
            r_i = _gn_m(tree, "MULTIPLY", src_r_sock, sx_abs)
        else:
            r_i = _gn_m(tree, "MULTIPLY", sx_abs, rad_fac)
        r_i = _gn_m(tree, "MAXIMUM", r_i, 0.02)
        ctrs.append(ctr)
        base_rads.append(r_i)
        eff_rads.append(_gn_m(tree, "ADD", r_i, off_sock) if is_halo else r_i)

    n_mem = max(len(member_objs), 1)
    r_sum = base_rads[0]
    for r_i in base_rads[1:]:
        r_sum = _gn_m(tree, "ADD", r_sum, r_i)
    r_avg = _gn_m(tree, "DIVIDE", r_sum, float(n_mem))

    # Smooth-min softness s = r_avg * (0.04 + 0.58 * 融合程度) (+ gentle smoothing margin on halo shell)
    blend_cl = _gn_m(tree, "MINIMUM", _gn_m(tree, "MAXIMUM", gin.outputs["融合程度"], 0.0), 1.0)
    s_core = _gn_m(tree, "MAXIMUM", _gn_m(tree, "MULTIPLY", r_avg, _gn_m(tree, "ADD", 0.04, _gn_m(tree, "MULTIPLY", blend_cl, 0.58))), 0.01)
    s_val = _gn_m(tree, "ADD", s_core, _gn_m(tree, "MULTIPLY", off_sock, 0.25)) if is_halo else s_core

    # VolumeCube density field (-sdf)
    sdf_v, _, _, _ = _eval_lse_sdf_and_grad(tree, pos, ctrs, eff_rads, s_val)
    density = _gn_m(tree, "MULTIPLY", sdf_v, -1.0)

    # Live bounding box for VolumeCube covering all members + neck margin
    pad_s = _gn_m(tree, "ADD", _gn_m(tree, "MULTIPLY", s_val, 1.35), _gn_m(tree, "MULTIPLY", r_avg, 0.22))
    bb_min = None
    bb_max = None
    for ctr, r_i in zip(ctrs, eff_rads):
        ext = _gn_m(tree, "ADD", r_i, pad_s)
        ext_v = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(ext, ext_v.inputs["X"])
        tree.links.new(ext, ext_v.inputs["Y"])
        tree.links.new(ext, ext_v.inputs["Z"])
        lo_i = _gn_v(tree, "SUBTRACT", ctr, ext_v.outputs["Vector"])
        hi_i = _gn_v(tree, "ADD", ctr, ext_v.outputs["Vector"])
        bb_min = lo_i if bb_min is None else _gn_v(tree, "MINIMUM", bb_min, lo_i)
        bb_max = hi_i if bb_max is None else _gn_v(tree, "MAXIMUM", bb_max, hi_i)

    span = _gn_v(tree, "SUBTRACT", bb_max, bb_min)
    sep_sp = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(span, sep_sp.inputs["Vector"])
    vox_fac = 0.145 if is_halo else 0.125
    max_res = 52.0 if is_halo else 58.0
    vox = _gn_m(tree, "MAXIMUM", _gn_m(tree, "MULTIPLY", r_avg, vox_fac), 0.03)

    def _axis_res(sp_sock):
        raw = _gn_m(tree, "DIVIDE", sp_sock, vox)
        cl = _gn_m(tree, "MINIMUM", _gn_m(tree, "MAXIMUM", raw, 24.0), max_res)
        return _gn_m(tree, "ROUND", cl)

    vc = tree.nodes.new("GeometryNodeVolumeCube")
    tree.links.new(density, vc.inputs["Density"])
    vc.inputs["Background"].default_value = -1.0
    tree.links.new(bb_min, vc.inputs["Min"])
    tree.links.new(bb_max, vc.inputs["Max"])
    tree.links.new(_axis_res(sep_sp.outputs["X"]), vc.inputs["Resolution X"])
    tree.links.new(_axis_res(sep_sp.outputs["Y"]), vc.inputs["Resolution Y"])
    tree.links.new(_axis_res(sep_sp.outputs["Z"]), vc.inputs["Resolution Z"])

    # Uniform meshing (Adaptivity = 0.0) -> clean even quads, zero stretched adaptive triangles!
    v2m = tree.nodes.new("GeometryNodeVolumeToMesh")
    v2m.inputs["Threshold"].default_value = 0.0
    v2m.inputs["Adaptivity"].default_value = 0.0
    tree.links.new(vc.outputs["Volume"], v2m.inputs["Volume"])

    sm = tree.nodes.new("GeometryNodeSetShadeSmooth")
    sm.inputs["Shade Smooth"].default_value = True
    tree.links.new(v2m.outputs["Mesh"], sm.inputs["Geometry"])

    # 2 exact damped Newton projection steps onto the true analytic smooth-min surface!
    cur_geo = sm.outputs["Geometry"]
    for _step in range(2):
        sdf_p, grad_p, gl_p, _ = _eval_lse_sdf_and_grad(tree, pos, ctrs, eff_rads, s_val)
        denom = _gn_m(tree, "MAXIMUM", _gn_m(tree, "MULTIPLY", gl_p, gl_p), 0.25)
        step_s = _gn_m(tree, "DIVIDE", sdf_p, denom)
        p_new = _gn_v(tree, "SUBTRACT", pos, _gn_v(tree, "SCALE", grad_p, step_s))
        sp_n = tree.nodes.new("GeometryNodeSetPosition")
        tree.links.new(cur_geo, sp_n.inputs["Geometry"])
        tree.links.new(p_new, sp_n.inputs["Position"])
        cur_geo = sp_n.outputs["Geometry"]

    # Evaluate exact analytic normal & gradient magnitude at the projected surface!
    _, _, gl_f, n_exact = _eval_lse_sdf_and_grad(tree, pos, ctrs, eff_rads, s_val)

    st_n = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    st_n.domain = "POINT"
    st_n.data_type = "FLOAT_VECTOR"
    st_n.inputs["Name"].default_value = P.SMOOTH_NORMAL_ATTR
    tree.links.new(cur_geo, st_n.inputs["Geometry"])
    tree.links.new(n_exact, st_n.inputs["Value"])

    # Convexity mask: kills pinched concave crotch/saddle patches while preserving the entire smooth outer silhouette
    # and keeping far-apart isolated spheres (gl_f == 1.0, curv ~ +0.06) 100% 360-deg bright!
    c_grad = _gn_smoothstep(tree, gl_f, 0.68, 0.96)
    blur_w = tree.nodes.new("GeometryNodeBlurAttribute")
    blur_w.data_type = "FLOAT_VECTOR"
    blur_w.inputs["Iterations"].default_value = 14
    blur_w.inputs["Weight"].default_value = 0.88
    tree.links.new(pos, blur_w.inputs["Value"])
    dp = _gn_v(tree, "SUBTRACT", pos, blur_w.outputs["Value"])
    curv = _gn_m(tree, "DIVIDE", _gn_v(tree, "DOT_PRODUCT", dp, n_exact), _gn_m(tree, "MAXIMUM", r_avg, 0.05))
    c_lap = _gn_smoothstep(tree, curv, -0.004, 0.032)
    convex = _gn_m(tree, "MULTIPLY", c_grad, c_lap)

    st_c = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    st_c.domain = "POINT"
    st_c.data_type = "FLOAT"
    st_c.inputs["Name"].default_value = P.CONVEX_ATTR
    tree.links.new(st_n.outputs["Geometry"], st_c.inputs["Geometry"])
    tree.links.new(convex, st_c.inputs["Value"])

    set_m = tree.nodes.new("GeometryNodeSetMaterial")
    tree.links.new(st_c.outputs["Geometry"], set_m.inputs["Geometry"])
    tree.links.new(gin.outputs["材质"], set_m.inputs["Material"])
    tree.links.new(set_m.outputs["Geometry"], gout.inputs["Geometry"])
    return tree


def _set_member_cores_hidden(members, hidden):
    """Hide/show member sphere cores and their lens shells while keeping lights, fog & particles visible!"""
    seen = set()
    for mob in members:
        if mob is None or mob.name in seen:
            continue
        seen.add(mob.name)
        if not (mob.get(P.VERSION_TAG) and not mob.get(P.OUTLINE_TAG)):
            continue
        if mob.hide_viewport != hidden:
            mob.hide_viewport = hidden
        if mob.hide_render != hidden:
            mob.hide_render = hidden
        for ch in mob.children:
            if ch.get(P.ROLE) == "lens":
                if hidden:
                    ch.hide_viewport = True
                else:
                    ch.hide_viewport = (float(mob.get(P.GRAVITY, P.DEFAULT_GRAVITY)) <= 0.0)


def _merge_member_stats(members, scale_src=None):
    """Return (avg_radius, mean_center) of member objects in world space."""
    rad_fac = P.CREST / P.VISIBLE
    rs = []
    cs = []
    src_r = abs(scale_src.scale.x) * rad_fac if scale_src is not None else None
    for mob in members:
        loc = mob.matrix_world.translation
        cs.append(loc.copy())
        if src_r is not None and mob.get(P.ARRAY_COPY_TAG) is not None:
            rs.append(max(src_r * abs(mob.scale.x), 0.05))
        else:
            rs.append(max(abs(mob.scale.x) * rad_fac, 0.05))
    if not rs:
        return 0.75, (0.0, 0.0, 0.0)
    r_avg = sum(rs) / len(rs)
    ctr = sum(cs, Vector((0.0, 0.0, 0.0))) / len(cs)
    return float(r_avg), (float(ctr.x), float(ctr.y), float(ctr.z))


def create_merge_group(context, members, sync_outline_fn):
    """Create a live metaball-like 融合组 from >=2 black holes (or from an Array/Mirror controller)."""
    scene = context.scene
    scale_src = None
    first_sphere = None
    for m in members:
        if m.get(P.VERSION_TAG) and not m.get(P.OUTLINE_TAG):
            first_sphere = m
            break
    if first_sphere is None:
        return None
    if any(m.get(P.ARRAY_COPY_TAG) is not None for m in members):
        scale_src = first_sphere

    grp_name = COL.next_named_group_name(scene, "融合组")
    child_col = COL.create_child_collection(scene, grp_name, grp_name)

    mesh = bpy.data.meshes.new(f"{grp_name} · 占位")
    grp_obj = bpy.data.objects.new(grp_name, mesh)
    child_col.objects.link(grp_obj)
    grp_obj.location = (0.0, 0.0, 0.0)
    grp_obj.visible_diffuse = grp_obj.visible_shadow = grp_obj.visible_volume_scatter = False

    r_avg, ctr = _merge_member_stats(members, scale_src=scale_src)

    grp_obj[P.MERGE_GROUP_TAG] = True
    grp_obj[P.MERGE_MEMBERS_TAG] = json.dumps([m.name for m in members])
    if scale_src is not None:
        grp_obj[P.ARRAY_SOURCE_TAG] = scale_src.name
    grp_obj[P.OUTLINE_TAG] = True
    grp_obj[P.COLLECTION_NAME_TAG] = child_col.name
    grp_obj[P.OUTLINE_SIZE_ATTR] = float(r_avg)
    grp_obj[P.OUTLINE_CENTER_ATTR] = ctr
    grp_obj[P.LIGHT_MULT_ATTR] = float(first_sphere.get(P.LIGHT_MULT_ATTR, 1.0))
    grp_obj[P.BRIGHT] = float(first_sphere.get(P.BRIGHT, 1.0))
    grp_obj.id_properties_ui(P.BRIGHT).update(min=0, soft_max=4)
    grp_obj[P.CLEAR] = float(first_sphere.get(P.CLEAR, P.DEFAULT_CLEAR))
    grp_obj.id_properties_ui(P.CLEAR).update(min=0, max=1)
    grp_obj[P.GRAVITY] = 0.0
    grp_obj[P.RING_ANGLE] = float(first_sphere.get(P.RING_ANGLE, P.DEFAULT_RING_ANGLE))
    grp_obj[P.ANGLE_AUTO_VAL_TAG] = float(first_sphere.get(P.ANGLE_AUTO_VAL_TAG, P.DEFAULT_RING_ANGLE))
    grp_obj.id_properties_ui(P.RING_ANGLE).update(min=0.0, max=360.0)
    grp_obj[P.RING_THICKNESS] = float(first_sphere.get(P.RING_THICKNESS, P.DEFAULT_RING_THICKNESS))
    grp_obj.id_properties_ui(P.RING_THICKNESS).update(min=0.1, soft_min=0.3, soft_max=3.0, max=5.0)
    grp_obj[P.LIGHT] = False  # Members keep their own point lights!

    # Attach live metaball SDF Geometry Nodes modifier
    mod = grp_obj.modifiers.new("黑洞融合", "NODES")
    mod.node_group = build_merge_sdf_gn(grp_name, members, scale_source_obj=scale_src)

    # Inherit preset, colours, variation & rainbow rim from the first member!
    grp_obj.bh_merge_enabled = True
    grp_obj.bh_merge_amount = 0.45
    grp_obj.bh_preset = first_sphere.bh_preset
    grp_obj.bh_variation = int(first_sphere.bh_variation)
    grp_obj.bh_ring_style = first_sphere.bh_ring_style
    grp_obj.bh_color_scheme = first_sphere.bh_color_scheme
    grp_obj.bh_main_color = tuple(first_sphere.bh_main_color)
    grp_obj.bh_glow_color = tuple(first_sphere.bh_glow_color)
    grp_obj.bh_inner_color = tuple(first_sphere.bh_inner_color)
    grp_obj.bh_split_arcs = bool(first_sphere.bh_split_arcs)
    grp_obj.bh_rainbow_rim = float(first_sphere.bh_rainbow_rim)
    grp_obj.bh_filaments = float(first_sphere.bh_filaments)
    grp_obj.bh_filament_reach = float(first_sphere.bh_filament_reach)
    grp_obj.bh_starfield = float(first_sphere.bh_starfield)
    grp_obj.bh_nebula_image = getattr(first_sphere, "bh_nebula_image", None)
    grp_obj.bh_arc_gap_len = float(first_sphere.bh_arc_gap_len)
    grp_obj.bh_arc_gap_pos = float(first_sphere.bh_arc_gap_pos)
    grp_obj.bh_crystal = bool(first_sphere.bh_crystal)
    grp_obj.bh_surface_type = first_sphere.bh_surface_type
    grp_obj.bh_surface_strength = float(first_sphere.bh_surface_strength)
    grp_obj.bh_surface_color = tuple(first_sphere.bh_surface_color)
    grp_obj.bh_contour_width = float(first_sphere.bh_contour_width)
    grp_obj.bh_surface_scale = float(first_sphere.bh_surface_scale)
    grp_obj.bh_surface_bump = float(first_sphere.bh_surface_bump)
    grp_obj.bh_surface_invert = bool(first_sphere.bh_surface_invert)
    grp_obj.bh_surface_image = first_sphere.bh_surface_image
    grp_obj.bh_haze = False
    grp_obj.bh_sparkles = False
    grp_obj.bh_debris = False
    grp_obj.bh_escape_particles = False
    grp_obj.bh_viewport_preview = bool(first_sphere.bh_viewport_preview)

    # Attach 0.8.0 analytic outer halo shell (exact offset smooth-min SDF -> zero double-voxelization!)
    halo_ng = build_merge_sdf_gn(grp_name, members, scale_source_obj=scale_src, is_halo=True)
    FX.create_outline_halo(context, grp_obj, collection=child_col, node_group_override=halo_ng)

    sync_merge_group(grp_obj, sync_outline_fn)
    return grp_obj


def sync_merge_group(group_obj, sync_outline_fn):
    """Sync 融合 on/off, 融合程度, live member bounds, outline material & 0.7.7 outer halo shell."""
    if not is_merge_group(group_obj):
        return
    members = get_merge_members(group_obj)
    scale_src = get_source_sphere(group_obj)
    r_avg, ctr = _merge_member_stats(members, scale_src=scale_src)
    if abs(float(group_obj.get(P.OUTLINE_SIZE_ATTR, 0.0)) - r_avg) > 1e-4:
        group_obj[P.OUTLINE_SIZE_ATTR] = float(r_avg)
    cur_c = group_obj.get(P.OUTLINE_CENTER_ATTR)
    if cur_c is None or any(abs(float(a) - float(b)) > 1e-4 for a, b in zip(cur_c, ctr)):
        group_obj[P.OUTLINE_CENTER_ATTR] = ctr

    enabled = bool(getattr(group_obj, "bh_merge_enabled", True))
    _set_member_cores_hidden(members, hidden=enabled)

    if group_obj.hide_viewport != (not enabled):
        group_obj.hide_viewport = not enabled
    if group_obj.hide_render != (not enabled):
        group_obj.hide_render = not enabled

    # Sync outline shader & outer halo shell
    sync_outline_fn(group_obj)

    # Push 融合程度 & active core outline material into the SDF GN modifier!
    core_mat = group_obj.material_slots[0].material if group_obj.material_slots else None
    FX._sync_gn_float(group_obj, "融合程度", float(getattr(group_obj, "bh_merge_amount", 0.45)))
    if core_mat is not None:
        FX._set_gn_material(group_obj, "材质", core_mat)

    # When 融合 is OFF, ensure halo shell is also hidden
    if not enabled:
        for ch in group_obj.children:
            if ch.get(P.ROLE) == "outline_halo":
                FX._set_fx_enabled(ch, False)
    group_obj.update_tag()


def split_merge_group(scene, group_obj):
    """Remove the merge group and restore all member spheres cleanly."""
    if not is_merge_group(group_obj):
        return []
    members = get_merge_members(group_obj)
    _set_member_cores_hidden(members, hidden=False)
    gn_trees = [m.node_group for m in group_obj.modifiers if m.type == "NODES" and m.node_group]
    for ch in list(group_obj.children):
        for m in ch.modifiers:
            if m.type == "NODES" and m.node_group and m.node_group not in gn_trees:
                gn_trees.append(m.node_group)
        bpy.data.objects.remove(ch, do_unlink=True)
    bpy.data.objects.remove(group_obj, do_unlink=True)
    for ng in gn_trees:
        if ng.users == 0:
            bpy.data.node_groups.remove(ng, do_unlink=True)
    COL.cleanup_empty_collections(scene)
    return members


# ---------------------------------------------------------------------------
# 2. Array & Mirror via Collection Instancing + Independent Per-Copy Toggles
# ---------------------------------------------------------------------------

def _get_or_create_core_only_collection(ctrl_obj, source_sphere):
    """Return an unlinked internal collection holding ONLY [sphere, lens, light, haze] (no particles!),
    so 粒子各不同 instances the live core/light/fog without duplicating identical particles."""
    cname = ctrl_obj.get(P.ARRAY_CORE_COL_TAG)
    col = bpy.data.collections.get(cname) if cname else None
    if col is None:
        col = bpy.data.collections.new(f".bh_core_inst_{ctrl_obj.name}")
        ctrl_obj[P.ARRAY_CORE_COL_TAG] = col.name
    col.instance_offset = source_sphere.location.copy()

    want = {source_sphere}
    for ch in source_sphere.children:
        if ch.get(P.ROLE) in ("lens", "light", "haze"):
            want.add(ch)
    for ob in list(col.objects):
        if ob not in want:
            col.objects.unlink(ob)
    for ob in want:
        if ob.name not in col.objects:
            col.objects.link(ob)
    return col


def _cleanup_core_only_collection(ctrl_obj):
    cname = ctrl_obj.get(P.ARRAY_CORE_COL_TAG)
    if cname:
        col = bpy.data.collections.get(cname)
        if col is not None:
            bpy.data.collections.remove(col, do_unlink=True)
        if P.ARRAY_CORE_COL_TAG in ctrl_obj:
            del ctrl_obj[P.ARRAY_CORE_COL_TAG]


def _compute_array_transforms(ctrl_obj, source_sphere):
    """Return list of (world_location, scale_tuple) for copies k = 1 .. N-1 (copy 0 is source_sphere)."""
    orig_loc = source_sphere.location.copy()
    diam = abs(source_sphere.scale.x) * 2.0
    mode = getattr(ctrl_obj, "bh_array_mode", "LINEAR")
    count = max(2, int(getattr(ctrl_obj, "bh_array_count", 4)))
    out = []
    if mode == "RING":
        radius = max(0.05, float(getattr(ctrl_obj, "bh_array_radius", 2.6)))
        arc_deg = float(getattr(ctrl_obj, "bh_array_angle", 360.0))
        # Ring sits in XY plane around center (orig_loc.x - radius, orig_loc.y, orig_loc.z) so copy 0 = orig_loc at angle 0!
        cx = orig_loc.x - radius
        cy = orig_loc.y
        cz = orig_loc.z
        full = abs(arc_deg - 360.0) < 1e-3
        denom = float(count) if full else float(max(count - 1, 1))
        for k in range(1, count):
            ang = math.radians(arc_deg * (k / denom))
            loc = Vector((cx + radius * math.cos(ang), cy + radius * math.sin(ang), cz))
            out.append((loc, (1.0, 1.0, 1.0)))
    else:
        spacing = float(getattr(ctrl_obj, "bh_array_spacing", 1.5))
        axis = getattr(ctrl_obj, "bh_array_axis", "X")
        step = diam * spacing
        dv = Vector((step, 0.0, 0.0)) if axis == "X" else (
            Vector((0.0, step, 0.0)) if axis == "Y" else Vector((0.0, 0.0, step))
        )
        for k in range(1, count):
            out.append((orig_loc + dv * float(k), (1.0, 1.0, 1.0)))
    return out


def _compute_mirror_transforms(ctrl_obj, source_sphere, scene):
    """Return list of (world_location, scale_tuple) for all active X/Y/Z mirror combinations."""
    orig_loc = source_sphere.location.copy()
    piv_mode = getattr(ctrl_obj, "bh_mirror_pivot", "ORIGIN")
    piv = scene.cursor.location.copy() if (piv_mode == "CURSOR" and scene) else Vector((0.0, 0.0, 0.0))
    xs = (1.0, -1.0) if getattr(ctrl_obj, "bh_mirror_x", True) else (1.0,)
    ys = (1.0, -1.0) if getattr(ctrl_obj, "bh_mirror_y", False) else (1.0,)
    zs = (1.0, -1.0) if getattr(ctrl_obj, "bh_mirror_z", False) else (1.0,)
    out = []
    for mx in xs:
        for my in ys:
            for mz in zs:
                if mx > 0 and my > 0 and mz > 0:
                    continue
                loc = Vector((
                    piv.x + mx * (orig_loc.x - piv.x),
                    piv.y + my * (orig_loc.y - piv.y),
                    piv.z + mz * (orig_loc.z - piv.z),
                ))
                out.append((loc, (mx, my, mz)))
    return out


def _sync_source_instance_var_flag(source_sphere, sync_black_hole_fn):
    """Enable/disable per-instance look variation on source_sphere based on all active array/mirror controllers."""
    if source_sphere is None:
        return
    want = False
    for ob in bpy.data.objects:
        if is_array_or_mirror(ob) and ob.get(P.ARRAY_SOURCE_TAG) == source_sphere.name:
            if bool(getattr(ob, "bh_inst_var_look", False)):
                want = True
                break
    cur = float(source_sphere.get(P.INSTANCE_VAR_ATTR, 0.0)) > 0.5
    if cur != want:
        source_sphere[P.INSTANCE_VAR_ATTR] = 1.0 if want else 0.0
        sync_black_hole_fn(source_sphere)


def _sync_copy_particles(copy_obj, source_sphere, copy_idx, target_col, enabled, scene=None):
    """Manage per-copy seeded GN particles when 粒子各不同 is ON (or clean them up when OFF)."""
    existing = {c.get(P.ROLE): c for c in copy_obj.children if c.get(P.ROLE) in ("sparkles", "debris", "escape")}
    if not enabled:
        for c in list(existing.values()):
            bpy.data.objects.remove(c, do_unlink=True)
        return

    needed = {
        "sparkles": bool(getattr(source_sphere, "bh_sparkles", False)),
        "debris": bool(getattr(source_sphere, "bh_debris", False)),
        "escape": bool(getattr(source_sphere, "bh_escape_particles", False)),
    }
    creators = {
        "sparkles": FX.create_sparkles,
        "debris": FX.create_debris,
        "escape": FX.create_escape_particles,
    }
    sx = abs(source_sphere.scale.x)
    sy = abs(source_sphere.scale.y)
    sz = abs(source_sphere.scale.z)

    active_children = []
    for role, on in needed.items():
        ch = existing.get(role)
        if not on:
            if ch is not None:
                bpy.data.objects.remove(ch, do_unlink=True)
            continue
        if ch is None:
            ch = creators[role](bpy.context, source_sphere, collection=target_col)
            ch.parent = copy_obj
            ch.name = f"{copy_obj.name} · {role}"
        ch.location = (0.0, 0.0, 0.0)
        ch.scale = (sx, sy, sz)
        active_children.append(ch)

    if active_children:
        FX.sync_fx_children(source_sphere, force_full=False, scene=scene,
                            children_override=active_children, seed_offset=copy_idx * 97 + 13)


def create_array_or_mirror(context, source_sphere, kind, sync_black_hole_fn):
    """Create a live Array ('ARRAY') or Mirror ('MIRROR') controller instancing source_sphere's collection."""
    scene = context.scene
    prefix = "阵列" if kind == "ARRAY" else "镜像"
    ctrl_name = COL.next_named_group_name(scene, prefix)
    col = COL.create_child_collection(scene, ctrl_name, ctrl_name)

    ctrl = bpy.data.objects.new(ctrl_name, None)
    ctrl.empty_display_type = "PLAIN_AXES"
    ctrl.empty_display_size = 0.35
    col.objects.link(ctrl)
    ctrl.location = source_sphere.location.copy()

    if kind == "ARRAY":
        ctrl[P.ARRAY_CTRL_TAG] = True
    else:
        ctrl[P.MIRROR_CTRL_TAG] = True
    ctrl[P.ARRAY_SOURCE_TAG] = source_sphere.name
    ctrl[P.COLLECTION_NAME_TAG] = col.name

    ctrl.bh_array_mode = "LINEAR"
    ctrl.bh_array_axis = "X"
    ctrl.bh_array_count = 4
    ctrl.bh_array_spacing = 1.5
    ctrl.bh_array_radius = 2.6
    ctrl.bh_array_angle = 360.0
    ctrl.bh_mirror_x = True
    ctrl.bh_mirror_y = False
    ctrl.bh_mirror_z = False
    ctrl.bh_mirror_pivot = "ORIGIN"
    ctrl.bh_inst_var_look = False
    ctrl.bh_inst_var_particles = False

    sync_array_mirror(ctrl, sync_black_hole_fn, scene=scene)
    return ctrl


def sync_array_mirror(ctrl_obj, sync_black_hole_fn, scene=None):
    """Sync all collection instances, transforms, 外观各不同, and 粒子各不同 for an Array/Mirror controller."""
    if not is_array_or_mirror(ctrl_obj):
        return
    sc = scene or getattr(bpy.context, "scene", None)
    src = get_source_sphere(ctrl_obj)
    if src is None or sc is None:
        return

    src_col = COL.get_owned_collection(sc, src)
    if src_col is None:
        return
    # Keep source collection instance_offset anchored to source sphere location!
    if (Vector(src_col.instance_offset) - src.location).length > 1e-5:
        src_col.instance_offset = src.location.copy()

    ctrl_col = COL.get_owned_collection(sc, ctrl_obj) or sc.collection
    if (ctrl_obj.location - src.location).length > 1e-5:
        ctrl_obj.location = src.location.copy()

    if is_array_ctrl(ctrl_obj):
        xforms = _compute_array_transforms(ctrl_obj, src)
    else:
        xforms = _compute_mirror_transforms(ctrl_obj, src, sc)

    var_particles = bool(getattr(ctrl_obj, "bh_inst_var_particles", False))
    if var_particles:
        inst_col = _get_or_create_core_only_collection(ctrl_obj, src)
    else:
        inst_col = src_col
        _cleanup_core_only_collection(ctrl_obj)

    existing_copies = sorted(
        [c for c in ctrl_obj.children if c.get(P.ARRAY_COPY_TAG) is not None],
        key=lambda o: int(o.get(P.ARRAY_COPY_TAG, 0)),
    )

    # Remove excess copies
    while len(existing_copies) > len(xforms):
        extra = existing_copies.pop()
        for pc in list(extra.children):
            bpy.data.objects.remove(pc, do_unlink=True)
        bpy.data.objects.remove(extra, do_unlink=True)

    # Create missing copies
    while len(existing_copies) < len(xforms):
        k = len(existing_copies) + 1
        cp = bpy.data.objects.new(f"{ctrl_obj.name} · 副本 {k:02d}", None)
        cp.empty_display_type = "PLAIN_AXES"
        cp.empty_display_size = 0.20
        cp.instance_type = "COLLECTION"
        cp.instance_collection = inst_col
        ctrl_col.objects.link(cp)
        cp.parent = ctrl_obj
        cp[P.ARRAY_COPY_TAG] = k
        existing_copies.append(cp)

    # Update transforms, collection target & per-copy particles
    for idx, (cp, (wloc, scl)) in enumerate(zip(existing_copies, xforms), start=1):
        cp[P.ARRAY_COPY_TAG] = idx
        if cp.instance_type != "COLLECTION":
            cp.instance_type = "COLLECTION"
        if cp.instance_collection != inst_col:
            cp.instance_collection = inst_col
        rel_loc = wloc - ctrl_obj.location
        if (cp.location - rel_loc).length > 1e-5:
            cp.location = rel_loc
        if any(abs(a - b) > 1e-5 for a, b in zip(cp.scale, scl)):
            cp.scale = scl
        _sync_copy_particles(cp, src, idx, ctrl_col, var_particles, scene=sc)

    _sync_source_instance_var_flag(src, sync_black_hole_fn)
    ctrl_obj.update_tag()


def remove_array_mirror(scene, ctrl_obj, sync_black_hole_fn):
    """Remove an Array or Mirror controller and all its copies, leaving the original black hole untouched."""
    if not is_array_or_mirror(ctrl_obj):
        return None
    src = get_source_sphere(ctrl_obj)
    for cp in list(ctrl_obj.children):
        for pc in list(cp.children):
            bpy.data.objects.remove(pc, do_unlink=True)
        bpy.data.objects.remove(cp, do_unlink=True)
    _cleanup_core_only_collection(ctrl_obj)
    bpy.data.objects.remove(ctrl_obj, do_unlink=True)
    if src is not None:
        _sync_source_instance_var_flag(src, sync_black_hole_fn)
    COL.cleanup_empty_collections(scene)
    return src


def realize_array_mirror(context, ctrl_obj, add_sphere_clone_fn, sync_black_hole_fn):
    """Turn every copy of an Array/Mirror into a real editable black hole in its own child collection,
    then remove the array/mirror controller."""
    scene = context.scene
    src = get_source_sphere(ctrl_obj)
    if src is None:
        return []
    var_look = bool(getattr(ctrl_obj, "bh_inst_var_look", False))
    var_part = bool(getattr(ctrl_obj, "bh_inst_var_particles", False))
    copies = sorted(
        [c for c in ctrl_obj.children if c.get(P.ARRAY_COPY_TAG) is not None],
        key=lambda o: int(o.get(P.ARRAY_COPY_TAG, 0)),
    )
    specs = [(cp.matrix_world.translation.copy(), tuple(cp.scale), int(cp.get(P.ARRAY_COPY_TAG, i)))
             for i, cp in enumerate(copies, start=1)]

    # Remove controller first so source's inst_var flag resets cleanly
    remove_array_mirror(scene, ctrl_obj, sync_black_hole_fn)

    realized = [src]
    for loc, scl, k in specs:
        new_sp = add_sphere_clone_fn(context, src, loc, scl, var_look=var_look, var_part=var_part, copy_idx=k)
        if new_sp is not None:
            realized.append(new_sp)
    return realized


def reconcile_live_groups(scene, sync_black_hole_fn, sync_outline_fn):
    """Lightweight depsgraph sync: keeps array/mirror instance_offsets & per-copy particles
    and merge group live bounds synchronized when source/member black holes are moved or edited."""
    if scene is None:
        return
    for ob in list(scene.objects):
        if is_array_or_mirror(ob):
            sync_array_mirror(ob, sync_black_hole_fn, scene=scene)
        elif is_merge_group(ob):
            members = get_merge_members(ob)
            scale_src = get_source_sphere(ob)
            r_avg, ctr = _merge_member_stats(members, scale_src=scale_src)
            changed = False
            if abs(float(ob.get(P.OUTLINE_SIZE_ATTR, 0.0)) - r_avg) > 1e-4:
                ob[P.OUTLINE_SIZE_ATTR] = float(r_avg)
                changed = True
            cur_c = ob.get(P.OUTLINE_CENTER_ATTR)
            if cur_c is None or any(abs(float(a) - float(b)) > 1e-4 for a, b in zip(cur_c, ctr)):
                ob[P.OUTLINE_CENTER_ATTR] = ctr
                changed = True
            if changed:
                FX.sync_outline_halo(ob, gravity_on=False)
