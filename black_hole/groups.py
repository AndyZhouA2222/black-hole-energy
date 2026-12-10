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


SOURCE_ID = "bh_source_id"
MEMBER_IDS = "bh_merge_member_ids"
COPY_CORE = "copy_core"
VISIBLE_SPACING = "bh_visible_spacing_086"
PREVIEW_PARTICLE_LIMIT = 1
MERGE_FX_PROPS = ("bh_haze", "bh_sparkles", "bh_debris", "bh_escape_particles")
MERGE_FX_ROLES = ("haze", "sparkles", "debris", "escape")
MERGE_FIELD_MEMBERS = "bh_merge_field_members"


def merge_active(group):
    return group.bh_merge_enabled and group.bh_merge_amount > 0.0


def get_source_sphere(ctrl_obj, scene=None):
    if not ctrl_obj:
        return None
    objects = scene.objects if scene else bpy.data.objects
    key = ctrl_obj.get(SOURCE_ID)
    name = ctrl_obj.get(P.ARRAY_SOURCE_TAG, "")
    ob = objects.get(name)
    if key and (ob is None or ob.get(COL.OWNER_ID) != key):
        ob = next((candidate for candidate in objects if candidate.get(COL.OWNER_ID) == key), None)
    return ob if (ob and ob.get(P.VERSION_TAG) and not ob.get(P.OUTLINE_TAG)) else None


def get_merge_members(group_obj, scene=None):
    """Return list of live member objects (black hole spheres or array copy empties)."""
    if not is_merge_group(group_obj):
        return []
    objects = scene.objects if scene else bpy.data.objects
    keys = group_obj.get(MEMBER_IDS)
    if keys:
        by_id = {obj.get(COL.OWNER_ID): obj for obj in objects if obj.get(COL.OWNER_ID)}
        return [by_id[key] for key in json.loads(keys) if key in by_id]
    return [obj for name in json.loads(group_obj.get(P.MERGE_MEMBERS_TAG, "[]"))
            if (obj := objects.get(name)) is not None and
            (obj.get(P.VERSION_TAG) or obj.get(P.ARRAY_COPY_TAG) is not None)]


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
    tree = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    tree[COL.SUPPORT_ID] = True
    tree[P.VIEWPORT_GEOMETRY] = True
    if is_halo:
        tree[P.MERGE_FIELD] = True
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    s_blend = tree.interface.new_socket(name="融合程度", in_out="INPUT", socket_type="NodeSocketFloat")
    s_blend.default_value = 0.45
    tree.interface.new_socket(name="轻量视口", in_out="INPUT", socket_type="NodeSocketFloat")
    if is_halo:
        s_off = tree.interface.new_socket(name="外扩距离", in_out="INPUT", socket_type="NodeSocketFloat")
        s_off.default_value = 0.36
    tree.interface.new_socket(name="材质", in_out="INPUT", socket_type="NodeSocketMaterial")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")
    pos = tree.nodes.new("GeometryNodeInputPosition").outputs["Position"]

    # Radius factor: dark-disc + rim radius of a sphere black hole in world units = abs(scale.x) * (CREST / VISIBLE)
    rad_fac = P.RIM_RADIUS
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

    # Adding the same offset to all radii translates the same 3D isovalue.
    blend_cl = _gn_m(tree, "MINIMUM", _gn_m(tree, "MAXIMUM", gin.outputs["融合程度"], 0.0), 1.0)
    s_core = _gn_m(tree, "MAXIMUM", _gn_m(tree, "MULTIPLY", r_avg, _gn_m(tree, "ADD", 0.04, _gn_m(tree, "MULTIPLY", blend_cl, 0.58))), 0.01)
    s_val = s_core

    # VolumeCube density field (-sdf)
    sdf_v, _, _, _ = _eval_lse_sdf_and_grad(tree, pos, ctrs, eff_rads, s_val)
    density = _gn_m(tree, "MULTIPLY", sdf_v, -1.0)

    # Live bounding box for VolumeCube covering all members + neck margin
    pad_s = _gn_m(tree, "ADD", _gn_m(tree, "MULTIPLY", s_val, max(1.35, math.log(n_mem))),
                  _gn_m(tree, "MULTIPLY", r_avg, 0.22))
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
    light = _gn_m(tree, "MULTIPLY", tree.nodes.new("GeometryNodeIsViewport").outputs[0], gin.outputs["轻量视口"])
    vox = _gn_m(tree, "MULTIPLY", vox, _gn_m(tree, "ADD", 1.0, _gn_m(tree, "MULTIPLY", light, 0.43)))
    minimum = _gn_m(tree, "SUBTRACT", 24.0, _gn_m(tree, "MULTIPLY", light, 6.0))

    def _axis_res(sp_sock):
        raw = _gn_m(tree, "DIVIDE", sp_sock, vox)
        cl = _gn_m(tree, "MINIMUM", _gn_m(tree, "MAXIMUM", raw, minimum), max_res)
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

    if is_halo:
        # Only the bound is meshed. Cycles evaluates the band on the ray itself.
        set_m = tree.nodes.new("GeometryNodeSetMaterial")
        tree.links.new(v2m.outputs["Mesh"], set_m.inputs["Geometry"])
        tree.links.new(gin.outputs["材质"], set_m.inputs["Material"])
        tree.links.new(set_m.outputs["Geometry"], gout.inputs["Geometry"])
        return tree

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


def _set_member_cores_hidden(members, hidden, group=None):
    """Suppress member optics for the fused state and remember each helper's visibility."""
    seen = set()
    for mob in members:
        if mob is None or mob.name in seen:
            continue
        seen.add(mob.name)
        if mob.get(P.ARRAY_COPY_TAG) is not None:
            cores = [child for child in mob.children if child.get(P.ROLE) == COPY_CORE]
        elif mob.get(P.VERSION_TAG) and not mob.get(P.OUTLINE_TAG):
            cores = [mob]
        else:
            continue
        source = mob if cores == [mob] else get_source_sphere(mob.parent)
        for core in cores:
            if core.hide_viewport != hidden:
                core.hide_viewport = hidden
            if core.hide_render != hidden:
                core.hide_render = hidden
            for child in core.children:
                role = child.get(P.ROLE)
                if role == FX.SOLID_GUIDE:
                    if child.hide_viewport != hidden:
                        child.hide_viewport = hidden
                elif role in MERGE_FX_ROLES:
                    saved = child.get(P.MERGE_SUPPRESSED_FX)
                    if hidden and saved is None:
                        desired = (int(child.hide_render), int(child.hide_viewport))
                        child[P.MERGE_SUPPRESSED_FX] = desired
                        FX._set_fx_enabled(child, not desired[0], bool(desired[1]))
                    elif not hidden and saved is not None:
                        hide_render, hide_viewport = saved[:]
                        del child[P.MERGE_SUPPRESSED_FX]
                        FX._set_fx_enabled(child, not hide_render, bool(hide_viewport))
                elif role == "lens" and bool(child.get(P.MERGE_SUPPRESSED_FX)) != hidden:
                    if hidden:
                        child[P.MERGE_SUPPRESSED_FX] = True
                        child.driver_remove("hide_viewport")
                        child.hide_viewport = True
                    else:
                        del child[P.MERGE_SUPPRESSED_FX]
                        if source is not None:
                            FX._sync_lighting_preview(child, source, "lens")
                elif role == "light" and source is not None:
                    FX._sync_lighting_preview(child, source, "light", group if hidden else source)


def _merge_member_stats(members, scale_src=None):
    """Return average visible radius and mean centre in world space."""
    rad_fac = P.RIM_RADIUS
    rs = []
    cs = []
    src_r = scale_src.matrix_world.to_3x3().col[0].length * rad_fac if scale_src is not None else None
    for mob in members:
        loc = mob.matrix_world.translation
        cs.append(loc.copy())
        if src_r is not None and mob.get(P.ARRAY_COPY_TAG) is not None:
            rs.append(max(src_r * mob.matrix_world.to_3x3().col[0].length, 0.02))
        else:
            rs.append(max(mob.matrix_world.to_3x3().col[0].length * rad_fac, 0.02))
    if not rs:
        return 0.75, (0.0, 0.0, 0.0)
    r_avg = sum(rs) / len(rs)
    ctr = sum(cs, Vector((0.0, 0.0, 0.0))) / len(cs)
    return float(r_avg), (float(ctr.x), float(ctr.y), float(ctr.z))


def _bind_merge_field(helper, group, members, scale_src):
    """Expose the live GN sphere inputs to Cycles without rebuilding a material on transforms."""
    signature = json.dumps([COL.identity(member) for member in members])
    if helper.get(MERGE_FIELD_MEMBERS) == signature:
        return
    previous_count = int(helper.get(P.MERGE_FIELD, 0))
    for index in range(previous_count):
        for kind in ("c", "r"):
            key = f"{P.MERGE_FIELD}_{kind}{index}"
            helper.driver_remove(f'["{key}"]')
            if key in helper:
                del helper[key]

    def transform_variable(driver, name, obj, channel):
        var = driver.variables.new()
        var.name = name
        var.type = "TRANSFORMS"
        var.targets[0].id = obj
        var.targets[0].transform_space = "WORLD_SPACE"
        var.targets[0].transform_type = channel

    for index, member in enumerate(members):
        center_key = f"{P.MERGE_FIELD}_c{index}"
        helper[center_key] = tuple(member.matrix_world.translation)
        for axis, channel in enumerate(("LOC_X", "LOC_Y", "LOC_Z")):
            driver = helper.driver_add(f'["{center_key}"]', axis).driver
            transform_variable(driver, "c", member, channel)
            driver.expression = "c"

        radius_key = f"{P.MERGE_FIELD}_r{index}"
        helper[radius_key] = 0.8
        driver = helper.driver_add(f'["{radius_key}"]').driver
        transform_variable(driver, "r", member, "SCALE_X")
        expression = f"max(abs(r)*{P.RIM_RADIUS},0.02)"
        if scale_src is not None and member.get(P.ARRAY_COPY_TAG) is not None:
            transform_variable(driver, "s", scale_src, "SCALE_X")
            expression = f"max(abs(r*s)*{P.RIM_RADIUS},0.02)"
        driver.expression = expression

    helper[P.MERGE_BLEND] = group.bh_merge_amount
    S.drive(helper, f'["{P.MERGE_BLEND}"]', group, "b", b="bh_merge_amount")
    helper[P.MERGE_FIELD] = len(members)
    helper[MERGE_FIELD_MEMBERS] = signature


def _sync_merge_frame(group, members, scale_src):
    radius, center = _merge_member_stats(members, scale_src)
    local_center = group.matrix_world.inverted_safe() @ Vector(center)
    positions = [member.matrix_world.translation for member in members]
    span = max((b - a for i, a in enumerate(positions) for b in positions[i+1:]),
               key=lambda delta: delta.length_squared, default=Vector()) * 0.5
    if span.length_squared > 1e-8:
        axis = span.normalized()
        width = max((pos - Vector(center)).cross(axis).length for pos in positions)
        span = axis * max(0.0, span.length - width)
    dirty = False
    for key, value in ((P.OUTLINE_SIZE_ATTR, radius), (P.OUTLINE_CENTER_ATTR, tuple(local_center)),
                       (P.MERGE_SPAN, tuple(span))):
        current = group.get(key)
        changed = (not FX._vec_close(current, value) if isinstance(value, tuple)
                   else current is None or abs(current - value) > 1e-5)
        if changed:
            group[key] = value
            dirty = True
    if dirty:
        group.update_tag()
    return dirty


def _prepare_merge_halo(group, halo, members, scale_src):
    mod = next((mod for mod in halo.modifiers if mod.type == "NODES"), None)
    if mod is None:
        mod = halo.modifiers.new("黑洞外壳", "NODES")
    old = mod.node_group
    if not old or not old.get(P.MERGE_FIELD) or not old.get(P.VIEWPORT_GEOMETRY):
        mod.node_group = build_merge_sdf_gn(group.name, members, scale_src, is_halo=True)
        if old and old.users == 0:
            bpy.data.node_groups.remove(old)
    _bind_merge_field(halo, group, members, scale_src)


def _copy_merge_fx_settings(group, first, members):
    for prop in MERGE_FX_PROPS:
        # Older merge optics left these on the members. Collect the visible layers
        # into the group while retaining effect settings from the first member.
        group[prop] = bool(getattr(group, prop) or any(
            getattr(member, prop) for member in members if member.get(P.VERSION_TAG)))
    for prop in ("bh_escape_amount", "bh_particle_anim", "bh_particle_time", "bh_particle_seed"):
        if prop not in group:
            group[prop] = getattr(first, prop)
    if "bh_particle_layout" not in group:
        # Enum RNA storage is its integer value.
        layouts = group.bl_rna.properties["bh_particle_layout"].enum_items
        group["bh_particle_layout"] = layouts[first.bh_particle_layout].value
    group[P.MERGE_FIELD] = True
    if group.bh_debris_material is None and first.bh_debris_material is not None:
        group.bh_debris_material = first.bh_debris_material


def sync_merge_fx(group, force_full=False, scene=None):
    scene = scene or bpy.context.scene
    col = COL.get_owned_collection(scene, group)
    members = get_merge_members(group, scene)
    if col is None or not members:
        return
    scale_src = get_source_sphere(group, scene)
    first = next((member for member in members if member.get(P.VERSION_TAG)), scale_src)
    if not group.get(P.MERGE_FIELD) and first is not None:
        _copy_merge_fx_settings(group, first, members)
    children = {obj.get(P.ROLE): obj for obj in group.children}
    active = merge_active(group)
    radius = float(group.get(P.OUTLINE_SIZE_ATTR, 0.8))
    local_center = tuple(group.get(P.OUTLINE_CENTER_ATTR, (0.0, 0.0, 0.0)))
    active_children = []
    for role, prop, create in zip(MERGE_FX_ROLES, MERGE_FX_PROPS,
                                  (FX.create_haze, FX.create_sparkles, FX.create_debris, FX.create_escape_particles)):
        child = children.get(role)
        enabled = active and getattr(group, prop)
        if not enabled:
            if child is not None:
                FX._set_fx_enabled(child, False)
            continue
        if child is None:
            child = create(bpy.context, group, collection=col)
            COL.mark_helpers(col, group, [child])
        if role == "haze":
            mod = child.modifiers.get("融合体积雾")
            if mod is None:
                mod = child.modifiers.new("融合体积雾", "NODES")
            if not mod.node_group or child.get(MERGE_FIELD_MEMBERS) != group.get(MEMBER_IDS):
                old = mod.node_group
                mod.node_group = build_merge_sdf_gn(group.name + " · 雾", members, scale_src, is_halo=True)
                if old and old.users == 0:
                    bpy.data.node_groups.remove(old)
            _bind_merge_field(child, group, members, scale_src)
            dirty = FX._sync_gn_float(child, "融合程度", group.bh_merge_amount)
            dirty |= FX._sync_gn_float(child, "外扩距离", radius * 1.35)
            material = FX.shared_haze_material(len(members))
            dirty |= FX._set_gn_material(child, "材质", material)
            if child.data.materials[0] != material:
                child.data.materials[0] = material
                dirty = True
            for key, value in ((P.OUTLINE_SIZE_ATTR, radius), (P.OUTLINE_CENTER_ATTR, local_center)):
                current = child.get(key)
                changed = not FX._vec_close(current, value) if isinstance(value, tuple) else current != value
                if changed:
                    child[key] = value
                    dirty = True
        else:
            mod = child.modifiers.get("融合粒子分布")
            if mod is None:
                mod = child.modifiers.new("融合粒子分布", "NODES")
                mod.node_group = FX.shared_merge_particle_placement()
            dirty = FX._set_gn_object(child, "融合体", group)
            dirty |= FX._sync_gn_float(child, "特征半径", radius)
            dirty |= FX._sync_gn_float(child, "粒子包围倍率", 1.75 if role == "debris" else 1.0)
            mode_socket = FX._gn_socket_id(mod, "面向相机")
            camera_layout = group.bh_particle_layout == "CAMERA"
            if bool(mod.get(mode_socket)) != camera_layout:
                mod[mode_socket] = camera_layout
                dirty = True
        if dirty:
            child.update_tag()
        active_children.append(child)
    if active_children:
        FX.sync_fx_children(group, force_full=force_full, scene=scene, children_override=active_children)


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
        grp_obj[SOURCE_ID] = COL.identity(scale_src)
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
    for key in P.SHADER_VALUE_PROPS + P.CRYSTAL_IMAGES + P.CRYSTAL_MOTION_PROPS:
        setattr(grp_obj, key, getattr(first_sphere, key))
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
    _copy_merge_fx_settings(grp_obj, first_sphere, members)

    # Attach 0.8.0 analytic outer halo shell (exact offset smooth-min SDF -> zero double-voxelization!)
    halo_ng = build_merge_sdf_gn(grp_name, members, scale_source_obj=scale_src, is_halo=True)
    halo = FX.create_outline_halo(context, grp_obj, collection=child_col, node_group_override=halo_ng)
    halo.display_type = "WIRE"

    COL.mark_helpers(child_col, grp_obj, grp_obj.children)
    _remember_merge_members(grp_obj, child_col, members)
    sync_merge_group(grp_obj, sync_outline_fn)
    return grp_obj


def sync_merge_group(group_obj, sync_outline_fn):
    """Sync 融合 on/off, 融合程度, live member bounds, outline material & 0.7.7 outer halo shell."""
    if not is_merge_group(group_obj):
        return
    members = get_merge_members(group_obj)
    scale_src = get_source_sphere(group_obj)
    if len(members) < 2:
        return
    _sync_merge_frame(group_obj, members, scale_src)
    halo = next((child for child in group_obj.children if child.get(P.ROLE) == "outline_halo"), None)
    if halo is not None:
        _prepare_merge_halo(group_obj, halo, members, scale_src)

    enabled = merge_active(group_obj)
    if enabled:
        _set_member_cores_hidden(members, True, group_obj)
    else:
        _restore_unmerged_members(bpy.context.scene, group_obj, members)

    if group_obj.hide_viewport:
        group_obj.hide_viewport = False
    if group_obj.hide_render != (not enabled):
        group_obj.hide_render = not enabled
    for mod in group_obj.modifiers:
        if mod.type == "NODES" and mod.name != P.VIEWPORT_MODIFIER and mod.show_viewport != enabled:
            mod.show_viewport = enabled

    # Sync outline shader & outer halo shell
    sync_outline_fn(group_obj)

    # Push 融合程度 & active core outline material into the SDF GN modifier!
    core_mat = group_obj.material_slots[0].material if group_obj.material_slots else None
    FX._sync_gn_float(group_obj, "融合程度", float(getattr(group_obj, "bh_merge_amount", 0.45)))
    FX._sync_gn_float(group_obj, "轻量视口", float(group_obj.bh_viewport_preview))
    if core_mat is not None:
        FX._set_gn_material(group_obj, "材质", core_mat)

    group_obj.update_tag()


def _remember_merge_members(group, col, members):
    ids = json.dumps([COL.identity(member) for member in members])
    if group.get(MEMBER_IDS) != ids:
        group[MEMBER_IDS] = ids
        group[P.MERGE_MEMBERS_TAG] = json.dumps([member.name for member in members])
    if col.get(P.MERGE_MEMBERS_TAG) != ids:
        col[P.MERGE_MEMBERS_TAG] = ids
    mod = next((mod for mod in group.modifiers if mod.type == "NODES" and mod.node_group), None)
    if mod and col.get("bh_owned_merge_tree") != mod.node_group.name:
        col["bh_owned_merge_tree"] = mod.node_group.name


def restore_deleted_merge(scene, col, member_ids):
    keys = set(json.loads(member_ids))
    members = [obj for obj in scene.objects if obj.get(COL.OWNER_ID) in keys]
    group = next((obj for obj in scene.objects if obj.get(COL.OWNER_ID) == col.get(COL.OWNER_ID)), None)
    _restore_unmerged_members(scene, group, members)


def _restore_unmerged_members(scene, removed_group, members):
    other_members = {member for group in scene.objects if is_merge_group(group) and merge_active(group)
                     and group != removed_group for member in get_merge_members(group, scene)}
    members = [member for member in members if member not in other_members]
    _set_member_cores_hidden(members, hidden=False)


def split_merge_group(scene, group_obj):
    """Remove the merge group and restore the remaining members."""
    if not is_merge_group(group_obj):
        return []
    members = get_merge_members(group_obj, scene)
    col = COL.get_owned_collection(scene, group_obj)
    if col is not None:
        _remember_merge_members(group_obj, col, members)
        restore_deleted_merge(scene, col, col[P.MERGE_MEMBERS_TAG])
        helpers = [child for child in group_obj.children if child.get(P.ROLE)]
        COL.remove_owned_objects(col, [*helpers, group_obj])
    else:
        _restore_unmerged_members(scene, group_obj, members)
        bpy.data.objects.remove(group_obj, do_unlink=True)
    COL.cleanup_empty_collections(scene)
    return members


# ---------------------------------------------------------------------------
# 2. Array & Mirror via Collection Instancing + Independent Per-Copy Toggles
# ---------------------------------------------------------------------------

def _cleanup_core_only_collection(ctrl):
    """Release a 0.8.4 internal collection after clearing our own instance pointers."""
    name = ctrl.get(P.ARRAY_CORE_COL_TAG)
    if name:
        col = bpy.data.collections.get(name)
        if col is not None and name.startswith(".bh_core_inst_") and col.users == 0 and all(
                obj.get(P.VERSION_TAG) or obj.get(P.ROLE) in {"lens", "light", "haze"} for obj in col.objects):
            bpy.data.collections.remove(col)
        del ctrl[P.ARRAY_CORE_COL_TAG]


def _compute_array_transforms(ctrl_obj, source_sphere):
    """Return list of (world_location, scale_tuple) for copies k = 1 .. N-1 (copy 0 is source_sphere)."""
    orig_loc = source_sphere.matrix_world.translation
    diam = abs(source_sphere.scale.x) * 2.0 * P.RIM_RADIUS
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
    orig_loc = source_sphere.matrix_world.translation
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


_COPY_SHADER_ATTRS = (
    P.BRIGHT, P.CLEAR, P.GRAVITY, P.RING_ANGLE, P.RING_THICKNESS,
    P.MAIN_COL_ATTR, P.GLOW_COL_ATTR, P.INNER_COL_ATTR, P.DISTURB_ATTR,
    P.ARC_GAP_LEN_ATTR, P.ARC_GAP_POS_ATTR, P.RAINBOW_RIM_ATTR,
    P.VAR_A_ATTR, P.VAR_B_ATTR, P.VAR_C_ATTR, P.VAR_D_ATTR, P.VAR_E_ATTR,
    P.FILAMENT_ATTR, P.FILAMENT_REACH_ATTR, P.STARFIELD_ATTR,
    P.SURF_STRENGTH_ATTR, P.SURF_COLOR_ATTR, P.SURF_WIDTH_ATTR,
    P.SURF_SCALE_ATTR, P.SURF_BUMP_ATTR, P.SURF_INVERT_ATTR,
) + P.SHADER_VALUE_PROPS + P.CRYSTAL_VECTOR_ATTRS
_PARTICLE_ROLES = {"sparkles", "debris", "escape"}
_COPY_HELPER_ROLES = _PARTICLE_ROLES | {"lens", "light", "haze"}


def sync_source_sampling_values(source, scene):
    for ctrl in scene.objects:
        if not is_array_or_mirror(ctrl) or get_source_sphere(ctrl, scene) != source:
            continue
        for copy in ctrl.children:
            for core in copy.children:
                if core.get(P.ROLE) == COPY_CORE:
                    for key in P.SHADER_VALUE_PROPS:
                        core[key] = getattr(source, key)
                    for key in P.CRYSTAL_VECTOR_ATTRS:
                        core[key] = tuple(source[key])
                    core.update_tag()


def _sync_copy(copy, source, col, materials, preview_materials, seed_offset, skip_preview_fx, scene):
    """Core and prototypes share data; FX modifiers evaluate in each copy's own space."""
    core = next((obj for obj in copy.children if obj.get(P.ROLE) == COPY_CORE), None)
    if core is None:
        core = bpy.data.objects.new(f"{copy.name} · 核", source.data)
        col.objects.link(core)
        core.parent = copy
        core[P.ROLE] = COPY_CORE
        core.hide_select = True
        core.visible_diffuse = core.visible_shadow = core.visible_volume_scatter = False
    if core.data != source.data:
        core.data = source.data
    basis = source.matrix_world.copy()
    basis.translation = (0, 0, 0)
    if core.matrix_basis != basis:
        core.matrix_basis = basis
    attrs_changed = False
    for key in _COPY_SHADER_ATTRS:
        value = source.get(key)
        current = core.get(key)
        if value is None:
            continue
        if hasattr(value, "to_list"):
            value = value.to_list()
        if hasattr(current, "to_list"):
            current = current.to_list()
        if current != value:
            core[key] = value
            attrs_changed = True
    if attrs_changed:
        core.update_tag()
    for slot, material in zip(core.material_slots, materials):
        if slot.link != "OBJECT":
            slot.link = "OBJECT"
        if slot.material != material:
            slot.material = material
    FX.sync_viewport_materials(core, preview_materials)

    templates = {obj.get(P.ROLE): obj for obj in source.children if obj.get(P.ROLE) in _COPY_HELPER_ROLES}
    helpers = {obj.get(P.ROLE): obj for obj in core.children if obj.get(P.ROLE) in _COPY_HELPER_ROLES}
    for role in helpers.keys() - templates.keys():
        COL.remove_owned_objects(col, [helpers.pop(role)])
    for role, template in templates.items():
        helper = helpers.get(role)
        if helper is None:
            helper = helpers[role] = template.copy()
            col.objects.link(helper)
            helper.name = f"{copy.name} · {role}"
            helper.parent = core
            if P.MERGE_SUPPRESSED_FX in helper:
                del helper[P.MERGE_SUPPRESSED_FX]
                if role == "lens":
                    S.drive(helper, "hide_viewport", source, "g <= 0", g=f'["{P.GRAVITY}"]')
            for mod in helper.modifiers:
                if mod.type == "NODES" and mod.node_group:
                    angle = FX._gn_socket_id(mod, "光环角度")
                    if angle:
                        mod.driver_remove(f'["{angle}"]')
        if helper.data != template.data:
            helper.data = template.data
        if helper.matrix_basis != template.matrix_basis:
            helper.matrix_basis = template.matrix_basis

    targets = [obj for role, obj in helpers.items() if role in {"haze", "lens", "light"} or seed_offset]
    FX.sync_fx_children(source, scene=scene, children_override=targets,
                        seed_offset=seed_offset, skip_preview_fx=skip_preview_fx)
    for obj in targets:
        if FX._sync_gn_float(obj, "光环角度", float(source[P.RING_ANGLE])):
            obj.update_tag()
    if not seed_offset:
        for role in helpers.keys() & _PARTICLE_ROLES:
            FX.sync_shared_copy_particles(helpers[role], templates[role], source, scene, skip_preview_fx)
    guide = FX.ensure_solid_guide(core, col)
    return [core, guide, *helpers.values()]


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
    ctrl[SOURCE_ID] = COL.identity(source_sphere)
    COL.bind_owner(col, ctrl)

    ctrl.bh_array_mode = "LINEAR"
    ctrl.bh_array_axis = "X"
    ctrl.bh_array_count = 4
    ctrl[VISIBLE_SPACING] = True
    ctrl.bh_array_spacing = 1.5
    ctrl.bh_array_radius = 2.6
    ctrl.bh_array_angle = 360.0
    ctrl.bh_mirror_x = True
    ctrl.bh_mirror_y = False
    ctrl.bh_mirror_z = False
    ctrl.bh_mirror_pivot = "ORIGIN"
    ctrl.bh_inst_var_look = True
    ctrl.bh_inst_var_particles = True
    return ctrl


def sync_array_mirror(ctrl, sync_black_hole_fn, scene=None, preview_particle_copies=0):
    """Update linked objects without exposing arbitrary source collection contents."""
    if not is_array_or_mirror(ctrl):
        return 0
    sc = scene or bpy.context.scene
    src = get_source_sphere(ctrl, sc)
    col = COL.get_owned_collection(sc, ctrl)
    if src is None or col is None or src.type != "MESH" or len(src.material_slots) < 2:
        return 0
    for key, value in ((SOURCE_ID, COL.identity(src)), (P.ARRAY_SOURCE_TAG, src.name)):
        if ctrl.get(key) != value:
            ctrl[key] = value
    COL.bind_owner(col, ctrl)
    if is_array_ctrl(ctrl) and not ctrl.get(VISIBLE_SPACING):
        # Convert the saved multiplier once, keeping existing copies in place.
        ctrl[VISIBLE_SPACING] = True
        ctrl["bh_array_spacing"] = ctrl.bh_array_spacing / P.RIM_RADIUS
    if src.get(P.INSTANCE_VAR_ATTR, 0.0):
        # 0.8.4 enabled variation on the source and every controller together.
        src[P.INSTANCE_VAR_ATTR] = 0.0
        sync_black_hole_fn(src)
    source_location = src.matrix_world.translation
    if (ctrl.location - source_location).length > 1e-5:
        ctrl.location = source_location
    transforms = (_compute_array_transforms(ctrl, src) if is_array_ctrl(ctrl)
                  else _compute_mirror_transforms(ctrl, src, sc))
    existing = {int(obj[P.ARRAY_COPY_TAG]): obj for obj in ctrl.children
                if obj.get(P.ARRAY_COPY_TAG) is not None and col.objects.get(obj.name) == obj}
    for idx, copy in existing.items():
        if idx > len(transforms):
            _remove_copy(col, copy)
    varied_particles = ctrl.bh_inst_var_particles
    materials = S.sphere_materials_for_object(src, ctrl.bh_inst_var_look)
    preview_materials = (S.sphere_materials_for_object(src, ctrl.bh_inst_var_look, preview=True)
                         if src.bh_viewport_preview else ())
    for idx, (loc, scale) in enumerate(transforms, start=1):
        copy = existing.get(idx)
        if copy is None:
            copy = bpy.data.objects.new(f"{ctrl.name} · 副本 {idx:02d}", None)
            col.objects.link(copy)
            copy.parent = ctrl
            copy.empty_display_size = 0.20
            copy[P.ARRAY_COPY_TAG] = idx
        if copy.instance_collection is not None:
            copy.instance_collection = None
        if copy.instance_type != "NONE":
            copy.instance_type = "NONE"
        local = loc - source_location
        if (copy.location - local).length > 1e-5:
            copy.location = local
        if any(abs(a - b) > 1e-5 for a, b in zip(copy.scale, scale)):
            copy.scale = scale
        # Remove particle duplicates created by the old collection-instance path.
        COL.remove_owned_objects(col, [obj for obj in copy.children if obj.get(P.ROLE) in _PARTICLE_ROLES])
        helpers = _sync_copy(copy, src, col, materials, preview_materials, idx * 97 + 13 if varied_particles else 0,
                             idx > preview_particle_copies, sc)
        COL.mark_helpers(col, ctrl, [copy, *helpers])
        COL.identity(copy)
    _cleanup_core_only_collection(ctrl)
    return min(preview_particle_copies, len(transforms))


def _remove_copy(col, copy):
    cores = [obj for obj in copy.children if obj.get(P.ROLE) == COPY_CORE]
    helpers = [obj for core in cores for obj in core.children
               if obj.get(P.ROLE) in _COPY_HELPER_ROLES or obj.get(P.ROLE) == FX.SOLID_GUIDE]
    helpers.extend(obj for obj in copy.children if obj.get(P.ROLE) in _PARTICLE_ROLES)
    COL.remove_owned_objects(col, [*helpers, *cores, copy])


def remove_array_mirror(scene, ctrl, sync_black_hole_fn):
    """Drop only the controller's owned objects and clear legacy instancing links."""
    if not is_array_or_mirror(ctrl):
        return None
    src = get_source_sphere(ctrl, scene)
    col = COL.get_owned_collection(scene, ctrl)
    if col is not None:
        for copy in list(ctrl.children):
            if copy.get(P.ARRAY_COPY_TAG) is not None:
                _remove_copy(col, copy)
        COL.remove_owned_objects(col, [obj for obj in col.objects if obj.get(P.ROLE) == COPY_CORE])
    _cleanup_core_only_collection(ctrl)
    bpy.data.objects.remove(ctrl, do_unlink=True)
    COL.cleanup_empty_collections(scene)
    if src is not None and src.get(P.INSTANCE_VAR_ATTR, 0.0):
        src[P.INSTANCE_VAR_ATTR] = 0.0
        sync_black_hole_fn(src)
    return src


def realize_array_mirror(context, ctrl_obj, add_sphere_clone_fn, sync_black_hole_fn):
    """Turn every copy of an Array/Mirror into a real editable black hole in its own child collection,
    then remove the array/mirror controller."""
    scene = context.scene
    src = get_source_sphere(ctrl_obj, scene)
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


def reconcile_live_groups(scene, sync_black_hole_fn, sync_outline_fn, repair_source_fn, preview_slots):
    """Reconcile live IDs after Blender finishes an object/collection update."""
    for ctrl in [obj for obj in scene.objects if is_array_or_mirror(obj)]:
        if scene.objects.get(ctrl.name) != ctrl:
            continue
        source = get_source_sphere(ctrl, scene)
        col = COL.get_owned_collection(scene, source) if source else None
        if source is None or source.data is None or not source.data.polygons or col is None:
            remove_array_mirror(scene, ctrl, sync_black_hole_fn)
            continue
        if not _COPY_HELPER_ROLES.issubset({child.get(P.ROLE) for child in source.children}):
            repair_source_fn(scene, source, col)
        used = sync_array_mirror(ctrl, sync_black_hole_fn, scene=scene, preview_particle_copies=preview_slots)
        if source.bh_viewport_preview and has_particles(source):
            preview_slots -= used

    for group in [obj for obj in scene.objects if is_merge_group(obj)]:
        col = COL.get_owned_collection(scene, group)
        if col is None:
            continue
        members = get_merge_members(group, scene)
        if len(members) < 2:
            split_merge_group(scene, group)
            continue
        ids = json.loads(group.get(MEMBER_IDS, "[]"))
        prior_count = len(ids) or len(json.loads(group.get(P.MERGE_MEMBERS_TAG, "[]")))
        scale_source = get_source_sphere(group, scene)
        if scale_source is None and group.get(SOURCE_ID):
            split_merge_group(scene, group)
            continue
        if scale_source is not None and not group.get(SOURCE_ID):
            group[SOURCE_ID] = COL.identity(scale_source)
        halo = next((child for child in group.children if child.get(P.ROLE) == "outline_halo"), None)
        core_mod = next((mod for mod in group.modifiers if mod.type == "NODES"), None)
        if (core_mod is None or core_mod.node_group is None or not core_mod.node_group.get(P.VIEWPORT_GEOMETRY)
                or len(members) != prior_count or halo is None):
            old_groups = []
            if core_mod is None:
                core_mod = group.modifiers.new("黑洞融合", "NODES")
            if core_mod.node_group:
                old_groups.append(core_mod.node_group)
            core_mod.node_group = build_merge_sdf_gn(group.name, members, scale_source)
            halo_tree = build_merge_sdf_gn(group.name, members, scale_source, is_halo=True)
            if halo is None:
                halo = FX.create_outline_halo(bpy.context, group, collection=col, node_group_override=halo_tree)
            else:
                halo_mod = next((mod for mod in halo.modifiers if mod.type == "NODES"), None)
                if halo_mod is None:
                    halo_mod = halo.modifiers.new("黑洞外壳", "NODES")
                elif halo_mod.node_group:
                    old_groups.append(halo_mod.node_group)
                halo_mod.node_group = halo_tree
            for old in old_groups:
                if old.users == 0:
                    bpy.data.node_groups.remove(old)
            COL.mark_helpers(col, group, [halo])
            _remember_merge_members(group, col, members)
            sync_merge_group(group, sync_outline_fn)
        _remember_merge_members(group, col, members)
        if halo.get(P.MERGE_FIELD) != len(members) or not group.get(P.MERGE_FIELD):
            sync_merge_group(group, sync_outline_fn)
        elif _sync_merge_frame(group, members, scale_source):
            FX.sync_outline_halo(group, gravity_on=False)
        if merge_active(group):
            _set_member_cores_hidden(members, True, group)
        sync_merge_fx(group, scene=scene)


def has_particles(obj):
    return obj.bh_sparkles or obj.bh_debris or obj.bh_escape_particles
