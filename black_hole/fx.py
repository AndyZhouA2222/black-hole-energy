"""Optional static/animated FX child objects for 黑洞能源 0.8.0:
体积雾, 闪光微尘, 碎石, 逸散粒子 — with 视口预览 (Is Viewport),
分布方式 (环绕一圈 3D / 面向相机), and organic randomness + 随机种子."""
import math
import bmesh
import bpy
from . import presets as P
from . import shaders as S

SOLID_GUIDE = "solid_guide"
HAZE_REVISION_KEY = "bh_haze_rev"
HAZE_REVISION = "0818"


def _sphere_mesh(name, radius, u_seg=24, v_seg=12):
    bm = bmesh.new()
    s = bmesh.ops.create_uvsphere(bm, u_segments=u_seg, v_segments=v_seg, radius=1.0)
    for vert in s["verts"]:
        vert.co = vert.co.normalized() * radius
    for face in bm.faces:
        face.smooth = True
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def ensure_solid_guide(owner, collection):
    """Give the optical carrier a solid rim-sized silhouette for layout."""
    if owner.display_type != "WIRE":
        owner.display_type = "WIRE"
    guide = next((child for child in owner.children if child.get(P.ROLE) == SOLID_GUIDE), None)
    if guide is None:
        name = "黑洞 · 可见直径"
        mesh = bpy.data.meshes.get(name)
        if mesh is None or not mesh.get(SOLID_GUIDE):
            mesh = _sphere_mesh(name, P.RIM_RADIUS, u_seg=48, v_seg=24)
            mesh[SOLID_GUIDE] = True
        guide = bpy.data.objects.new(name, mesh)
        collection.objects.link(guide)
        guide.parent = owner
        guide[P.ROLE] = SOLID_GUIDE
        guide.display_type = "SOLID"
        guide.hide_select = True
        guide.hide_render = True
        guide.visible_camera = guide.visible_diffuse = guide.visible_glossy = False
        guide.visible_transmission = guide.visible_volume_scatter = guide.visible_shadow = False
    if guide.hide_viewport != owner.hide_viewport:
        guide.hide_viewport = owner.hide_viewport
    return guide


def _dummy_mesh(name):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
    return mesh


def effective_glow_color(sphere):
    style_id = getattr(sphere, "bh_ring_style", "SPLIT")
    if getattr(sphere, "bh_color_scheme", "SPECTRAL") == "CUSTOM":
        return tuple(sphere.bh_glow_color)
    base = P.STYLE_SPECTRAL_GLOW.get(style_id, (1.0, 0.38, 0.76))
    vp = P.variation_params(getattr(sphere, "bh_variation", 0))
    return P.shift_rgb_hs(base, vp["hue_shift_spec"], vp["sat_scale_spec"])


def effective_main_color(sphere):
    if getattr(sphere, "bh_color_scheme", "SPECTRAL") == "CUSTOM":
        return tuple(sphere.bh_main_color)
    return (1.0, 0.92, 0.98)


def _vec_close(a, b, eps=1e-5):
    if a is None or len(a) != len(b):
        return False
    return all(abs(float(x) - float(y)) < eps for x, y in zip(a, b))


# ---------------------------------------------------------------------------
# 1. 体积雾 (short-range volumetric wisps; Is Shadow Ray gate eliminates 500s
#    of volume shadow marching while preserving exact 0.7.2 look!)
# ---------------------------------------------------------------------------

def shared_haze_material(merge_count=0):
    label = f"黑洞 · 融合体积雾 {merge_count} 0.8.18" if merge_count else "黑洞 · 体积雾 0.8.18"
    tag = "merge_haze" if merge_count else "haze"
    original = bpy.data.materials.get(label)
    if original and original.library is None and original.get(P.MATERIAL_TAG) == tag \
            and original.get(HAZE_REVISION_KEY) == HAZE_REVISION:
        return original
    if not merge_count:
        for mat in bpy.data.materials:
            if (mat.library is None and mat.get(P.MATERIAL_TAG) == tag
                    and mat.get(HAZE_REVISION_KEY) == HAZE_REVISION):
                return mat

    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = tag
    mat[HAZE_REVISION_KEY] = HAZE_REVISION
    mat.use_nodes = True
    mat.cycles.emission_sampling = "NONE"
    mat.cycles.volume_step_rate = 3.5
    tree = mat.node_tree
    tree.nodes.clear()
    g = S.Graph(tree)
    m, v = g.scalar, g.vector

    if merge_count:
        geo = g.node("ShaderNodeNewGeometry", "融合雾坐标")
        pos = geo.outputs["Position"]
        ctr_w = g.transform(g.attribute(P.OUTLINE_CENTER_ATTR, "Vector"), "OBJECT", "WORLD", "POINT")
        p = v("SCALE", v("SUBTRACT", pos, ctr_w),
              m("DIVIDE", 1.0, m("MAXIMUM", g.attribute(P.OUTLINE_SIZE_ATTR), 0.02)))
        r = m("ADD", 1.0, S.merge_distance(g, merge_count, pos))
        ray = v("NORMALIZE", geo.outputs["Incoming"])
        projected = S.merge_distance(g, merge_count, pos, ray, projected_only=True)
    else:
        obj_co = g.node("ShaderNodeTexCoord", "局部坐标").outputs["Object"]
        p = v("SCALE", obj_co, P.VISIBLE)
        r = v("LENGTH", p)

    phi = m("MULTIPLY", g.attribute(P.RING_ANGLE), math.pi / 180.0)
    px_py_pz = g.node("ShaderNodeSeparateXYZ", "坐标分量", [(0, p)])
    px, py, pz = px_py_pz.outputs["X"], px_py_pz.outputs["Y"], px_py_pz.outputs["Z"]
    tx, tz = m("SINE", phi), m("COSINE", phi)
    along = m("ADD", m("MULTIPLY", px, tx), m("MULTIPLY", pz, tz))
    perp = m("SUBTRACT", m("MULTIPLY", px, tz), m("MULTIPLY", pz, tx))

    p_shift = g.node("ShaderNodeCombineXYZ", "偏移雾团", [
        ("X", m("MULTIPLY", m("SUBTRACT", along, .42), .72)),
        ("Y", m("MULTIPLY", py, 1.15)),
        ("Z", m("MULTIPLY", perp, .95)),
    ]).outputs["Vector"]
    r_plume = v("LENGTH", p_shift)

    swirl_ang = m("DIVIDE", 1.2, m("MAXIMUM", r, .75))
    p_curl = g.node("ShaderNodeVectorRotate", "雾缕微旋",
                    [("Vector", p), ("Axis", (0.0, 1.0, 0.0)), ("Angle", swirl_ang)],
                    rotation_type="AXIS_ANGLE").outputs["Vector"]
    p_curl_v = v("ADD", p_curl, g.attribute(P.VAR_C_ATTR, "Vector"))
    n_coarse = g.node("ShaderNodeTexNoise", "雾缕主形",
                      [("Vector", p_curl_v), ("Scale", 1.35), ("Detail", 4.5), ("Roughness", .62), ("Distortion", .85)],
                      noise_dimensions="3D").outputs["Fac"]
    n_fine = g.node("ShaderNodeTexNoise", "细雾丝",
                    [("Vector", p_curl_v), ("Scale", 3.1), ("Detail", 3.5), ("Roughness", .55)],
                    noise_dimensions="3D").outputs["Fac"]
    wisp_raw = m("ADD", m("MULTIPLY", n_coarse, .72), m("MULTIPLY", n_fine, .28))
    wisps = g.ramp(wisp_raw, [(.34, 0.0), (.54, .28), (.72, .85), (.88, 1.0)], "雾缕对比")

    inner_cut = g.ramp_range(r, 1.01, 1.18, [(1.01, 0.0), (1.18, 1.0)], "暗核清空")
    outer_cut = g.ramp_range(r, 1.65, 2.30, [(1.65, 1.0), (2.05, .32), (2.30, 0.0)], "外边界归零")
    plume_env = (m("MULTIPLY", 0.57, g.smoothstep01(projected, 0.025, 0.19)) if merge_count else
                 g.ramp_range(r_plume, 0.40, 1.85, [(0.40, 1.0), (1.05, .62), (1.50, .18), (1.85, 0.0)], "侧向逸散"))
    side_r = v("LENGTH", p) if merge_count else r
    side_bias = m("ADD", .45, m("MULTIPLY", .75, g.clamp01(m("ADD", m("DIVIDE", along, m("MAXIMUM", side_r, .5)), .35))))

    plume_side = m("MULTIPLY", plume_env, side_bias)
    field = m("MULTIPLY", m("MULTIPLY", inner_cut, outer_cut), m("MULTIPLY", plume_side, wisps))
    # 0.8.18: the noise only matters where the cheap envelope is non-zero. Used as a closure-mix
    # factor below, Cycles jumps over both noise textures everywhere else (same pixels, fewer steps' cost).
    occupied = m("GREATER_THAN", m("MULTIPLY", m("MULTIPLY", inner_cut, outer_cut), plume_side), 0.0)

    glow_col = g.attribute(P.GLOW_COL_ATTR, "Color")
    bright = g.attribute(P.BRIGHT)
    em_strength = m("MULTIPLY", m("MULTIPLY", field, 1.65), bright)

    # 0.8.3: Pure self-emissive volume + chroma-selective absorption when 外扩光丝 > 0
    # (at bh_filaments == 0, stays exact 0.8.2 parameters for 0/0 pixel equality!).
    fil_h = g.clamp01(g.attribute(P.FILAMENT_ATTR))
    em_mul = m("SUBTRACT", 1.65, m("MULTIPLY", fil_h, 0.65))
    em_vol = g.node("ShaderNodeEmission", "体积雾自发光", [
        ("Color", glow_col),
        ("Strength", m("MULTIPLY", m("MULTIPLY", field, em_mul), bright)),
    ]).outputs["Emission"]
    abs_082 = g.mix_vec(0.24, glow_col, (0.04, 0.005, 0.14))
    abs_083 = g.mix_vec(0.75, glow_col, (0.08, 0.002, 0.42))
    abs_col = g.mix_vec(fil_h, abs_082, abs_083)
    abs_dens_mul = m("ADD", 0.42, m("MULTIPLY", fil_h, 1.80))
    abs_vol = g.node("ShaderNodeVolumeAbsorption", "体积雾日光衬底", [
        ("Color", abs_col),
        ("Density", m("MULTIPLY", field, abs_dens_mul)),
    ]).outputs["Volume"]
    vol = g.shader("AddShader", "纯自发光体积雾", em_vol, abs_vol)
    lp = g.node("ShaderNodeLightPath", "体积光路")
    active = m("MULTIPLY", m("SUBTRACT", 1.0, lp.outputs["Is Shadow Ray"]), occupied)
    vol_gated = g.node("ShaderNodeMixShader", "跳过阴影与空白体积步进",
                       [(0, active), (2, vol)]).outputs[0]
    out = g.node("ShaderNodeOutputMaterial", "输出", [("Volume", vol_gated)])
    out.target = "CYCLES"
    return mat


def _upgrade_haze_material(child):
    """Swap a pre-0.8.18 single-hole haze material for the current one (same look, cheaper)."""
    mesh = child.data
    old = mesh.materials[0] if mesh is not None and len(mesh.materials) else None
    if old is None or old.get(P.MATERIAL_TAG) != "haze" or old.get(HAZE_REVISION_KEY) == HAZE_REVISION:
        return False
    new = shared_haze_material()
    mesh.materials[0] = new
    _set_gn_material(child, "材质", new)
    return True


def create_haze(context, sphere, collection=None):
    mesh = _sphere_mesh("黑洞 · 体积雾网格", 2.30 / P.VISIBLE, u_seg=24, v_seg=12)
    obj = bpy.data.objects.new("黑洞 · 体积雾", mesh)
    (collection or context.collection).objects.link(obj)
    obj.parent = sphere
    obj[P.ROLE] = "haze"
    obj.display_type = "WIRE"
    obj.hide_select = True
    obj.visible_diffuse = obj.visible_shadow = obj.visible_glossy = obj.visible_transmission = False
    obj.visible_volume_scatter = False
    mesh.materials.append(shared_haze_material())
    obj[P.BRIGHT] = float(sphere[P.BRIGHT])
    obj[P.RING_ANGLE] = float(sphere[P.RING_ANGLE])
    obj[P.GLOW_COL_ATTR] = (*effective_glow_color(sphere), 1.0)
    S.drive(obj, f'["{P.BRIGHT}"]', sphere, "v", v=f'["{P.BRIGHT}"]')
    S.drive(obj, f'["{P.RING_ANGLE}"]', sphere, "v", v=f'["{P.RING_ANGLE}"]')
    return obj


# ---------------------------------------------------------------------------
# Geometry Nodes helpers: math, vec, seed-aware RNG, Is Viewport, Camera basis
# ---------------------------------------------------------------------------

def _gn_math(tree, op, a, b=None):
    n = tree.nodes.new("ShaderNodeMath")
    n.operation = op
    if isinstance(a, bpy.types.NodeSocket):
        tree.links.new(a, n.inputs[0])
    else:
        n.inputs[0].default_value = float(a)
    if b is not None:
        if isinstance(b, bpy.types.NodeSocket):
            tree.links.new(b, n.inputs[1])
        else:
            n.inputs[1].default_value = float(b)
    return n.outputs[0]


def _gn_vec(tree, op, a, b=None):
    n = tree.nodes.new("ShaderNodeVectorMath")
    n.operation = op
    if isinstance(a, bpy.types.NodeSocket):
        tree.links.new(a, n.inputs[0])
    else:
        n.inputs[0].default_value = a
    if b is not None:
        idx = 3 if op == "SCALE" else 1
        if isinstance(b, bpy.types.NodeSocket):
            tree.links.new(b, n.inputs[idx])
        else:
            n.inputs[idx].default_value = b
    return n.outputs["Value" if op in ("DOT_PRODUCT", "LENGTH") else "Vector"]


def _gn_rand(tree, lo, hi, seed_base, idx_sock, user_seed_sock=None):
    n = tree.nodes.new("FunctionNodeRandomValue")
    n.data_type = "FLOAT"
    n.inputs["Min"].default_value = float(lo)
    n.inputs["Max"].default_value = float(hi)
    if user_seed_sock is not None:
        s_sum = _gn_math(tree, "ADD", user_seed_sock, float(seed_base))
        tree.links.new(s_sum, n.inputs["Seed"])
    else:
        n.inputs["Seed"].default_value = int(seed_base)
    tree.links.new(idx_sock, n.inputs["ID"])
    return n.outputs["Value"]


def _gn_effective_time(tree, animated, time_sock):
    """Static trees contain NO Scene Time node -> 0.002 ms/frame when 粒子动画 is OFF!"""
    if animated:
        return tree.nodes.new("GeometryNodeInputSceneTime").outputs["Frame"]
    return time_sock


def _gn_smoothstep01(tree, x):
    n = tree.nodes.new("ShaderNodeMapRange")
    n.interpolation_type = "SMOOTHSTEP"
    n.clamp = True
    n.inputs["From Min"].default_value = 0.0
    n.inputs["From Max"].default_value = 1.0
    n.inputs["To Min"].default_value = 0.0
    n.inputs["To Max"].default_value = 1.0
    tree.links.new(x, n.inputs["Value"])
    return n.outputs["Result"]


def _gn_vp_count(tree, full_count, vp_ratio, vp_sock):
    """Return full_count in final render (or 视口预览 OFF), and reduced count in viewport when ON."""
    is_vp = tree.nodes.new("GeometryNodeIsViewport").outputs["Is Viewport"]
    use_vp = _gn_math(tree, "MULTIPLY", is_vp, vp_sock)
    scale = _gn_math(tree, "ADD", 1.0, _gn_math(tree, "MULTIPLY", use_vp, float(vp_ratio) - 1.0))
    return _gn_math(tree, "MAXIMUM", _gn_math(tree, "ROUND", _gn_math(tree, "MULTIPLY", full_count, scale)), 1.0)


def _gn_camera_basis(tree, cam_obj_sock, ortho, origin=None, has_camera=None):
    """Build orthonormal (U=right, V=up, W=to-camera) vectors in object-local space using
    Object Info (RELATIVE) pointed at scene.camera. Fallback to (X, Z, -Y) if no camera."""
    oinfo = tree.nodes.new("GeometryNodeObjectInfo")
    oinfo.transform_space = "RELATIVE"
    tree.links.new(cam_obj_sock, oinfo.inputs["Object"])
    cam_loc = oinfo.outputs["Location"]
    cam_len = _gn_vec(tree, "LENGTH", cam_loc)
    has_cam = has_camera if has_camera is not None else _gn_math(tree, "GREATER_THAN", cam_len, 1e-4)
    if origin is not None:
        cam_loc = _gn_vec(tree, "SUBTRACT", cam_loc, origin)
        cam_len = _gn_vec(tree, "LENGTH", cam_loc)

    # W = toward camera (normalized); fallback (0, -1, 0)
    direction = tree.nodes.new("ShaderNodeVectorRotate")
    direction.rotation_type = "EULER_XYZ"
    direction.inputs["Vector"].default_value = (0.0, 0.0, 1.0)
    tree.links.new(oinfo.outputs["Rotation"], direction.inputs["Rotation"])
    aim = tree.nodes.new("GeometryNodeSwitch")
    aim.input_type = "VECTOR"
    tree.links.new(ortho, aim.inputs["Switch"])
    tree.links.new(_gn_vec(tree, "NORMALIZE", cam_loc), aim.inputs["False"])
    tree.links.new(direction.outputs["Vector"], aim.inputs["True"])
    sw_w = tree.nodes.new("GeometryNodeSwitch")
    sw_w.input_type = "VECTOR"
    tree.links.new(has_cam, sw_w.inputs["Switch"])
    sw_w.inputs["False"].default_value = (0.0, -1.0, 0.0)
    tree.links.new(aim.outputs["Output"], sw_w.inputs["True"])
    W = sw_w.outputs["Output"]

    # Pick stable up reference: (0,0,1) unless |W.z| > 0.98, then (0,1,0)
    w_z = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(W, w_z.inputs["Vector"])
    near_pole = _gn_math(tree, "GREATER_THAN", _gn_math(tree, "ABSOLUTE", w_z.outputs["Z"]), 0.98)
    sw_up = tree.nodes.new("GeometryNodeSwitch")
    sw_up.input_type = "VECTOR"
    tree.links.new(near_pole, sw_up.inputs["Switch"])
    sw_up.inputs["False"].default_value = (0.0, 0.0, 1.0)
    sw_up.inputs["True"].default_value = (0.0, 1.0, 0.0)

    # U = right = normalize(cross(up_ref, W)), V = up = normalize(cross(W, U))
    U = _gn_vec(tree, "NORMALIZE", _gn_vec(tree, "CROSS_PRODUCT", sw_up.outputs["Output"], W))
    V = _gn_vec(tree, "NORMALIZE", _gn_vec(tree, "CROSS_PRODUCT", W, U))
    return U, V, W, cam_len, ortho


def _gn_instance_radius(tree, scale, prototype_radius=1.0):
    separate = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(scale, separate.inputs["Vector"])
    x, y, z = separate.outputs
    largest = _gn_math(tree, "MAXIMUM", x, _gn_math(tree, "MAXIMUM", y, z))
    return _gn_math(tree, "MULTIPLY", largest, prototype_radius)


def _gn_push_off_disc(tree, pos_vec, cam_info, r_clear_b, spread_b, idx_sock, user_seed_sock, seed_salt=4100,
                      piece_radius=0.0, allow_occluded=True):
    """Push any piece in front of the black disc radially outward in perspective picture space
    so particles/rocks/glowing orbs NEVER clutter the dark core from the scene camera's view.
    Pieces behind the hole (depth_w <= -0.12 R) are left untouched (naturally occluded by the hole)."""
    if cam_info is None or r_clear_b <= 0.0:
        return pos_vec
    U, V, W, cam_len, ortho = cam_info
    depth_w = _gn_vec(tree, "DOT_PRODUCT", pos_vec, W)
    p_perp = _gn_vec(tree, "SUBTRACT", pos_vec, _gn_vec(tree, "SCALE", W, depth_w))
    r_perp = _gn_vec(tree, "LENGTH", p_perp)

    cam_safe = _gn_math(tree, "MAXIMUM", cam_len, 1.0)
    denom = _gn_math(tree, "MAXIMUM", _gn_math(tree, "SUBTRACT", cam_safe, depth_w), _gn_math(tree, "MULTIPLY", cam_safe, 0.15))
    scale = tree.nodes.new("GeometryNodeSwitch")
    scale.input_type = "FLOAT"
    tree.links.new(ortho, scale.inputs["Switch"])
    tree.links.new(_gn_math(tree, "DIVIDE", cam_safe, denom), scale.inputs["False"])
    scale.inputs["True"].default_value = 1.0
    scale_p = scale.outputs["Output"]
    r_pic = _gn_math(tree, "MULTIPLY", r_perp, scale_p)

    near_denom = _gn_math(tree, "MAXIMUM", _gn_math(tree, "SUBTRACT", denom, piece_radius),
                          _gn_math(tree, "MULTIPLY", cam_safe, 0.15))
    near_scale = tree.nodes.new("GeometryNodeSwitch")
    near_scale.input_type = "FLOAT"
    tree.links.new(ortho, near_scale.inputs["Switch"])
    tree.links.new(_gn_math(tree, "DIVIDE", cam_safe, near_denom), near_scale.inputs["False"])
    near_scale.inputs["True"].default_value = 1.0
    margin = _gn_math(tree, "MULTIPLY", piece_radius, near_scale.outputs["Output"])
    r_clear_loc = _gn_math(tree, "ADD", float(r_clear_b) / P.VISIBLE, margin)
    inside_disc = _gn_math(tree, "LESS_THAN", r_pic, r_clear_loc)
    need_push = inside_disc
    if allow_occluded:
        in_front = _gn_math(tree, "GREATER_THAN", _gn_math(tree, "ADD", depth_w, piece_radius), -0.12 / P.VISIBLE)
        need_push = _gn_math(tree, "MULTIPLY", in_front, inside_disc)

    # Deterministic fallback direction if a piece lands dead-center on the camera axis
    seed_f = user_seed_sock if user_seed_sock is not None else 0.0
    ang_fb = _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", idx_sock, 2.3999632), _gn_math(tree, "MULTIPLY", seed_f, 0.73))
    dir_fb = _gn_vec(tree, "ADD", _gn_vec(tree, "SCALE", U, _gn_math(tree, "COSINE", ang_fb)),
                     _gn_vec(tree, "SCALE", V, _gn_math(tree, "SINE", ang_fb)))
    has_perp = _gn_math(tree, "GREATER_THAN", r_perp, 1e-4)
    sw_dir = tree.nodes.new("GeometryNodeSwitch")
    sw_dir.input_type = "VECTOR"
    tree.links.new(has_perp, sw_dir.inputs["Switch"])
    tree.links.new(dir_fb, sw_dir.inputs["False"])
    tree.links.new(_gn_vec(tree, "NORMALIZE", p_perp), sw_dir.inputs["True"])
    dir_perp = sw_dir.outputs["Output"]

    # Organic radial scatter into the lively rim zone [r_clear_b, r_clear_b + spread_b] (no rigid ring!)
    r_jitter = _gn_rand(tree, 0.0, float(spread_b), seed_salt, idx_sock, user_seed_sock)
    r_target_pic = _gn_math(tree, "ADD", r_clear_loc, _gn_math(tree, "DIVIDE", r_jitter, P.VISIBLE))
    r_target_perp = _gn_math(tree, "DIVIDE", r_target_pic, scale_p)
    p_pushed = _gn_vec(tree, "ADD", _gn_vec(tree, "SCALE", W, depth_w), _gn_vec(tree, "SCALE", dir_perp, r_target_perp))

    sw_out = tree.nodes.new("GeometryNodeSwitch")
    sw_out.input_type = "VECTOR"
    tree.links.new(_gn_math(tree, "GREATER_THAN", need_push, 0.5), sw_out.inputs["Switch"])
    tree.links.new(pos_vec, sw_out.inputs["False"])
    tree.links.new(p_pushed, sw_out.inputs["True"])
    return sw_out.outputs["Output"]


def _gn_project_to_basis(tree, cx, cy_depth, cz, U, V, W):
    """Map canonical (cx=right, cz=up, cy_depth=along-camera) into (U, V, W)."""
    return _gn_vec(tree, "ADD",
                   _gn_vec(tree, "ADD", _gn_vec(tree, "SCALE", U, cx), _gn_vec(tree, "SCALE", V, cz)),
                   _gn_vec(tree, "SCALE", W, cy_depth))


def _gn_vec_rotate_euler(tree, vec_sock, rx, ry, rz):
    """Rotate a vector by Euler angles (rx, ry, rz) sequentially around X, Y, Z."""
    def _rot1(v_in, axis, ang):
        n = tree.nodes.new("ShaderNodeVectorRotate")
        n.rotation_type = "AXIS_ANGLE"
        n.inputs["Axis"].default_value = axis
        tree.links.new(v_in, n.inputs["Vector"])
        if isinstance(ang, bpy.types.NodeSocket):
            tree.links.new(ang, n.inputs["Angle"])
        else:
            n.inputs["Angle"].default_value = float(ang)
        return n.outputs["Vector"]
    v1 = _rot1(vec_sock, (1.0, 0.0, 0.0), rx)
    v2 = _rot1(v1, (0.0, 1.0, 0.0), ry)
    return _rot1(v2, (0.0, 0.0, 1.0), rz)


# ---------------------------------------------------------------------------
# Organic spiral + loose stray builder (supports 环绕一圈 3D & 面向相机 + 随机种子)
# ---------------------------------------------------------------------------

def _build_spiral_points(tree, count, angle_sock, r_min, r_max, power_r, swirl_turns,
                         y_spread, seed_base, size_min, size_max, elong_z,
                         jit_inner=0.04, jit_outer=0.18, tidal_stretch=0.65,
                         far_shrink=0.35, t_eff=None,
                         aspect_x=0.55, aspect_y=0.44, size_pow=1.0,
                         rand_tumble=False, life_in_span=0.10, y_bias=-0.04,
                         layout_mode="AROUND", cam_basis=None, user_seed_sock=None,
                         stray_frac=0.18, clump_amp=0.085, stretch_var=False):
    """Build organic uneven spiral arms + clumps/gaps + loose strays, either in 3D surround
    ('AROUND') or oriented to the active scene camera ('CAMERA')."""
    line = tree.nodes.new("GeometryNodeMeshLine")
    line.count_mode = "TOTAL"
    line.mode = "OFFSET"
    if isinstance(count, bpy.types.NodeSocket):
        tree.links.new(count, line.inputs["Count"])
    else:
        line.inputs["Count"].default_value = int(count)
    line.inputs["Offset"].default_value = (0.0, 0.0, 0.0)

    pts = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(line.outputs["Mesh"], pts.inputs["Mesh"])
    idx = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]

    # Seed-dependent global phase shifts so changing 随机种子 rerolls arm angles, lengths & clumps
    seed_f = user_seed_sock if user_seed_sock is not None else 0.0
    s_ang0 = _gn_math(tree, "MULTIPLY", _gn_math(tree, "SINE", _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", seed_f, 1.37), 0.4)), 0.75)
    s_ang1 = _gn_math(tree, "MULTIPLY", _gn_math(tree, "COSINE", _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", seed_f, 2.13), 1.1)), 0.85)
    s_ang2 = _gn_math(tree, "MULTIPLY", _gn_math(tree, "SINE", _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", seed_f, 3.09), 2.2)), 0.90)

    # Uneven arm population: Arm 0 (~40% dominant), Arm 1 (~27% mid), Arm 2 (~15% sparse), Strays (~18% loose!)
    arm_u = _gn_rand(tree, 0.0, 1.0, seed_base + 3, idx, user_seed_sock)
    is_stray = _gn_math(tree, "GREATER_THAN", arm_u, 1.0 - stray_frac)
    in_arm = _gn_math(tree, "SUBTRACT", 1.0, is_stray)
    is_a1 = _gn_math(tree, "MULTIPLY", _gn_math(tree, "GREATER_THAN", arm_u, 0.40), _gn_math(tree, "LESS_THAN", arm_u, 0.67))
    is_a2 = _gn_math(tree, "MULTIPLY", _gn_math(tree, "GREATER_THAN", arm_u, 0.67), in_arm)

    # Uneven arm lengths, widths, swirl tightness & starting angles
    arm_len_mul = _gn_math(tree, "ADD", 1.16,
                           _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a1, -0.26),
                                    _gn_math(tree, "MULTIPLY", is_a2, -0.44)))
    arm_wid_mul = _gn_math(tree, "ADD", 0.85,
                           _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a1, 0.45),
                                    _gn_math(tree, "MULTIPLY", is_a2, 0.85)))
    arm_swirl_mul = _gn_math(tree, "ADD", 1.12,
                             _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a1, -0.18),
                                      _gn_math(tree, "MULTIPLY", is_a2, -0.32)))

    # Radial coordinate with seamless inward flow + organic clumping & gaps!
    ph0 = _gn_rand(tree, 0.0, 1.0, seed_base + 1, idx, user_seed_sock)
    if t_eff is not None:
        spd = _gn_rand(tree, 0.0042, 0.0128, seed_base + 11, idx, user_seed_sock)
        u_raw = _gn_math(tree, "FRACT", _gn_math(tree, "SUBTRACT", ph0, _gn_math(tree, "MULTIPLY", t_eff, spd)))
        life_in = _gn_smoothstep01(tree, _gn_math(tree, "DIVIDE", u_raw, life_in_span))
        life_out = _gn_smoothstep01(tree, _gn_math(tree, "DIVIDE", _gn_math(tree, "SUBTRACT", 1.0, u_raw), 0.16))
        life_env = _gn_math(tree, "MULTIPLY", life_in, life_out)
    else:
        u_raw = ph0
        life_env = None

    # Clumps & gaps warp along the arm (pulls nearby particles into natural clusters leaving visible gaps!)
    clump_ph = _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a1, 2.1),
                        _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a2, 4.3),
                                 _gn_math(tree, "MULTIPLY", seed_f, 1.17)))
    c_w1 = _gn_math(tree, "MULTIPLY", clump_amp,
                    _gn_math(tree, "SINE", _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", u_raw, 17.5), clump_ph)))
    c_w2 = _gn_math(tree, "MULTIPLY", clump_amp * 0.55,
                    _gn_math(tree, "COSINE", _gn_math(tree, "SUBTRACT", _gn_math(tree, "MULTIPLY", u_raw, 33.0), clump_ph)))
    u_lin = _gn_math(tree, "MINIMUM", _gn_math(tree, "MAXIMUM", _gn_math(tree, "ADD", u_raw, _gn_math(tree, "ADD", c_w1, c_w2)), 0.001), 0.999)

    u = _gn_math(tree, "POWER", u_lin, power_r)
    span_r = float(r_max - r_min)
    r_jit = _gn_rand(tree, -0.09, 0.14, seed_base + 17, idx, user_seed_sock)
    eff_len = _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", arm_len_mul, in_arm),
                       _gn_math(tree, "MULTIPLY", 1.18, is_stray))
    r_b = _gn_math(tree, "MAXIMUM",
                   _gn_math(tree, "ADD", r_min, _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", span_r, eff_len), u),
                                                         _gn_math(tree, "MULTIPLY", r_jit, span_r))),
                   r_min * 0.96)
    r = _gn_math(tree, "DIVIDE", r_b, P.VISIBLE)

    phi = _gn_math(tree, "MULTIPLY", angle_sock, math.pi / 180.0)
    arm_off = _gn_math(tree, "ADD", s_ang0,
                       _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a1, _gn_math(tree, "ADD", 1.85, s_ang1)),
                                _gn_math(tree, "MULTIPLY", is_a2, _gn_math(tree, "ADD", 3.95, s_ang2))))
    base_ang = _gn_math(tree, "ADD", phi, arm_off)

    # Organic angular jitter (narrower at root, wider & uneven along arms; full 2*pi for loose strays!)
    jit_raw = _gn_math(tree, "SUBTRACT",
                       _gn_math(tree, "ADD", _gn_rand(tree, 0.0, 1.0, seed_base + 5, idx, user_seed_sock),
                                _gn_rand(tree, 0.0, 1.0, seed_base + 15, idx, user_seed_sock)),
                       1.0)
    arm_jit = _gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", jit_raw, arm_wid_mul),
                       _gn_math(tree, "ADD", jit_inner, _gn_math(tree, "MULTIPLY", u, jit_outer)))
    stray_ang = _gn_rand(tree, 0.0, 2.0 * math.pi, seed_base + 19, idx, user_seed_sock)

    twist_eff = _gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", swirl_turns, arm_swirl_mul),
                         _gn_math(tree, "POWER", _gn_math(tree, "SUBTRACT", 1.0, u), 1.40))
    theta_arm = _gn_math(tree, "ADD", _gn_math(tree, "ADD", base_ang, twist_eff), arm_jit)
    theta = _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", theta_arm, in_arm),
                     _gn_math(tree, "MULTIPLY", stray_ang, is_stray))

    sin_t = _gn_math(tree, "SINE", theta)
    cos_t = _gn_math(tree, "COSINE", theta)
    cx = _gn_math(tree, "MULTIPLY", r, sin_t)
    cz = _gn_math(tree, "MULTIPLY", r, cos_t)
    y_raw = _gn_rand(tree, -1.0, 1.0, seed_base + 6, idx, user_seed_sock)
    cy = _gn_math(tree, "DIVIDE",
                  _gn_math(tree, "ADD",
                           _gn_math(tree, "MULTIPLY", y_raw, _gn_math(tree, "ADD", 0.10, _gn_math(tree, "MULTIPLY", u, y_spread))),
                           y_bias),
                  P.VISIBLE)

    # Canonical tangent vector in (cx, cy, cz)
    dr = float(r_max - r_min)
    rdt = _gn_math(tree, "MULTIPLY", r_b,
                   _gn_math(tree, "MULTIPLY", -swirl_turns * 1.40,
                            _gn_math(tree, "POWER", _gn_math(tree, "MAXIMUM", _gn_math(tree, "SUBTRACT", 1.0, u), 0.02), 0.40)))
    tx = _gn_math(tree, "MULTIPLY", -1.0, _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", dr, sin_t),
                                                               _gn_math(tree, "MULTIPLY", rdt, cos_t)))
    tz = _gn_math(tree, "MULTIPLY", -1.0, _gn_math(tree, "SUBTRACT", _gn_math(tree, "MULTIPLY", dr, cos_t),
                                                                    _gn_math(tree, "MULTIPLY", rdt, sin_t)))
    ty = _gn_math(tree, "MULTIPLY", cy, -0.35)

    if layout_mode == "CAMERA" and cam_basis is not None:
        U, V, W = cam_basis[:3]
        pos_vec = _gn_project_to_basis(tree, cx, cy, cz, U, V, W)
        tan_vec = _gn_project_to_basis(tree, tx, ty, tz, U, V, W)
    else:
        # 'AROUND' (环绕一圈): 3D tilted orbital planes per arm + isotropic 3D sphere for loose strays!
        pos_comb = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(cx, pos_comb.inputs["X"])
        tree.links.new(cy, pos_comb.inputs["Y"])
        tree.links.new(cz, pos_comb.inputs["Z"])
        tan_comb = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(tx, tan_comb.inputs["X"])
        tree.links.new(ty, tan_comb.inputs["Y"])
        tree.links.new(tz, tan_comb.inputs["Z"])

        # Each arm tilts into its own 3D orbital plane around the sphere so EVERY camera angle looks full!
        tilt_x = _gn_math(tree, "ADD", _gn_math(tree, "ADD", 0.42, _gn_math(tree, "MULTIPLY", s_ang0, 0.35)),
                          _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a1, -1.35),
                                   _gn_math(tree, "MULTIPLY", is_a2, 0.85)))
        tilt_y = _gn_math(tree, "ADD", _gn_math(tree, "ADD", -0.28, _gn_math(tree, "MULTIPLY", s_ang1, 0.40)),
                          _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a1, 1.05),
                                   _gn_math(tree, "MULTIPLY", is_a2, -1.15)))
        tilt_z = _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", s_ang2, 0.45),
                          _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a1, 0.72),
                                   _gn_math(tree, "MULTIPLY", is_a2, 1.65)))
        arm_pos3 = _gn_vec_rotate_euler(tree, pos_comb.outputs["Vector"], tilt_x, tilt_y, tilt_z)
        arm_tan3 = _gn_vec_rotate_euler(tree, tan_comb.outputs["Vector"], tilt_x, tilt_y, tilt_z)

        # Loose strays: full 3D isotropic spherical distribution around all sides of the black hole!
        cos_el = _gn_rand(tree, -1.0, 1.0, seed_base + 29, idx, user_seed_sock)
        sin_el = _gn_math(tree, "SQRT", _gn_math(tree, "MAXIMUM", _gn_math(tree, "SUBTRACT", 1.0, _gn_math(tree, "MULTIPLY", cos_el, cos_el)), 0.0))
        s_comb = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", r, sin_el), sin_t), s_comb.inputs["X"])
        tree.links.new(_gn_math(tree, "MULTIPLY", r, cos_el), s_comb.inputs["Y"])
        tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", r, sin_el), cos_t), s_comb.inputs["Z"])

        sw_pos = tree.nodes.new("GeometryNodeSwitch")
        sw_pos.input_type = "VECTOR"
        tree.links.new(is_stray, sw_pos.inputs["Switch"])
        tree.links.new(arm_pos3, sw_pos.inputs["False"])
        tree.links.new(s_comb.outputs["Vector"], sw_pos.inputs["True"])
        pos_vec = sw_pos.outputs["Output"]
        tan_vec = arm_tan3

    align_rot = tree.nodes.new("FunctionNodeAlignEulerToVector")
    align_rot.axis = "Z"
    tree.links.new(tan_vec, align_rot.inputs["Vector"])
    rot_out = align_rot.outputs["Rotation"]

    if rand_tumble:
        # Full 3D random orientation per rock piece
        rx = _gn_rand(tree, 0.0, 2.0 * math.pi, seed_base + 21, idx, user_seed_sock)
        ry = _gn_rand(tree, 0.0, 2.0 * math.pi, seed_base + 22, idx, user_seed_sock)
        rz = _gn_rand(tree, 0.0, 2.0 * math.pi, seed_base + 23, idx, user_seed_sock)
        tumble_e = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(rx, tumble_e.inputs["X"])
        tree.links.new(ry, tumble_e.inputs["Y"])
        tree.links.new(rz, tumble_e.inputs["Z"])
        rot_e = tree.nodes.new("FunctionNodeRotateEuler")
        rot_e.type = "EULER"
        rot_e.space = "LOCAL"
        tree.links.new(rot_out, rot_e.inputs["Rotation"])
        tree.links.new(tumble_e.outputs["Vector"], rot_e.inputs["Rotate By"])
        rot_out = rot_e.outputs["Rotation"]

    # Wider heavy-tailed size spread (few bold large pieces + many medium & tiny pieces!)
    far_taper = _gn_math(tree, "SUBTRACT", 1.0, _gn_math(tree, "MULTIPLY", far_shrink, _gn_math(tree, "POWER", u, 2.0)))
    if size_pow > 1.01:
        s_u = _gn_math(tree, "POWER", _gn_rand(tree, 0.0, 1.0, seed_base + 7, idx, user_seed_sock), size_pow)
        s_jit = _gn_rand(tree, 0.72, 1.32, seed_base + 27, idx, user_seed_sock)
        s_raw = _gn_math(tree, "MULTIPLY", _gn_math(tree, "ADD", size_min, _gn_math(tree, "MULTIPLY", size_max - size_min, s_u)), s_jit)
        s_base = _gn_math(tree, "MULTIPLY", s_raw, far_taper)
    else:
        s_rand = _gn_math(tree, "POWER", _gn_rand(tree, 0.0, 1.0, seed_base + 7, idx, user_seed_sock), 1.85)
        s_base = _gn_math(tree, "MULTIPLY", far_taper,
                          _gn_math(tree, "ADD", size_min, _gn_math(tree, "MULTIPLY", size_max - size_min, s_rand)))
    if life_env is not None:
        s_base = _gn_math(tree, "MULTIPLY", s_base, life_env)
    s_base = _gn_math(tree, "DIVIDE", s_base, P.VISIBLE)

    stretch_base = _gn_math(tree, "ADD", elong_z, _gn_math(tree, "MULTIPLY", tidal_stretch, _gn_math(tree, "SUBTRACT", 1.0, u)))
    if stretch_var:
        ax_jit = _gn_rand(tree, 0.48, 1.52, seed_base + 24, idx, user_seed_sock)
        ay_jit = _gn_rand(tree, 0.42, 1.45, seed_base + 25, idx, user_seed_sock)
        az_jit = _gn_rand(tree, 0.58, 1.95, seed_base + 26, idx, user_seed_sock)
    else:
        ax_jit = _gn_rand(tree, 0.65, 1.45, seed_base + 24, idx, user_seed_sock)
        ay_jit = _gn_rand(tree, 0.65, 1.45, seed_base + 25, idx, user_seed_sock)
        az_jit = _gn_rand(tree, 0.55, 1.85, seed_base + 26, idx, user_seed_sock)
    sc_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", s_base, aspect_x), ax_jit), sc_comb.inputs["X"])
    tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", s_base, aspect_y), ay_jit), sc_comb.inputs["Y"])
    tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", s_base, stretch_base), az_jit), sc_comb.inputs["Z"])

    piece_radius = _gn_instance_radius(tree, sc_comb.outputs["Vector"], 1.75 if stretch_var else 1.0)
    pos_vec = _gn_push_off_disc(tree, pos_vec, cam_basis, r_clear_b=1.02, spread_b=0.24,
                                piece_radius=piece_radius, idx_sock=idx, user_seed_sock=user_seed_sock,
                                seed_salt=seed_base + 4100)
    set_pos = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(pts.outputs["Points"], set_pos.inputs["Geometry"])
    tree.links.new(pos_vec, set_pos.inputs["Position"])
    return set_pos.outputs["Geometry"], rot_out, sc_comb.outputs["Vector"]


# ---------------------------------------------------------------------------
# 2. 闪光微尘
# ---------------------------------------------------------------------------

def shared_sparkles_material():
    label = "黑洞 · 闪光微尘材质 0.8.0"
    original = bpy.data.materials.get(label)
    if original and original.library is None and original.get(P.MATERIAL_TAG) == "sparkles":
        return original
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_TAG) == "sparkles":
            return mat

    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "sparkles"
    mat.use_nodes = True
    mat.cycles.emission_sampling = "NONE"
    tree = mat.node_tree
    tree.nodes.clear()
    g = S.Graph(tree)
    m = g.scalar

    rand = g.node("ShaderNodeObjectInfo", "微尘随机").outputs["Random"]
    main_col = g.attribute(P.MAIN_COL_ATTR, "Color")
    glow_col = g.attribute(P.GLOW_COL_ATTR, "Color")
    bright = g.attribute(P.BRIGHT)

    hot_col = S.hot_core_color(g, main_col, .65)
    col = g.mix_vec(g.ramp(rand, [(0.0, 0.0), (.45, .35), (1.0, 1.0)], "微尘冷暖"), hot_col, glow_col)
    strength = m("MULTIPLY", m("ADD", 8.0, m("MULTIPLY", rand, 24.0)), bright)
    em = g.shader("Emission", "闪光微尘发光", col, strength)
    out = g.node("ShaderNodeOutputMaterial", "输出", [("Surface", em)])
    out.target = "CYCLES"
    return mat


def shared_sparkles_gn(animated=False, layout_mode="AROUND"):
    ltag = "相机" if layout_mode == "CAMERA" else "环绕"
    label = f"黑洞 · 闪光微尘 · {'动画' if animated else '静态'}·{ltag} 0.8.5"
    ng = bpy.data.node_groups.get(label)
    if ng and ng.type == "GEOMETRY":
        return ng
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ang_sock = tree.interface.new_socket(name="光环角度", in_out="INPUT", socket_type="NodeSocketFloat")
    ang_sock.default_value = P.DEFAULT_RING_ANGLE
    time_sock = tree.interface.new_socket(name="粒子时间", in_out="INPUT", socket_type="NodeSocketFloat")
    time_sock.default_value = P.DEFAULT_PARTICLE_TIME
    vp_sock = tree.interface.new_socket(name="视口预览", in_out="INPUT", socket_type="NodeSocketFloat")
    vp_sock.default_value = 0.0
    seed_sock = tree.interface.new_socket(name="随机种子", in_out="INPUT", socket_type="NodeSocketInt")
    seed_sock.default_value = P.DEFAULT_PARTICLE_SEED
    tree.interface.new_socket(name="参考相机", in_out="INPUT", socket_type="NodeSocketObject")
    tree.interface.new_socket(name="正交相机", in_out="INPUT", socket_type="NodeSocketBool")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")
    t_eff = _gn_effective_time(tree, animated, gin.outputs["粒子时间"])
    cnt_sp = _gn_vp_count(tree, 190.0, 0.29, gin.outputs["视口预览"])
    cam_basis = _gn_camera_basis(tree, gin.outputs["参考相机"], gin.outputs["正交相机"])

    pts, rot, scale = _build_spiral_points(
        tree, count=cnt_sp, angle_sock=gin.outputs["光环角度"],
        r_min=1.04, r_max=2.28, power_r=2.05, swirl_turns=2.55,
        y_spread=0.38, seed_base=710, size_min=0.0024, size_max=0.0115,
        elong_z=2.6, jit_inner=0.055, jit_outer=0.22, tidal_stretch=1.0,
        t_eff=t_eff, layout_mode=layout_mode, cam_basis=cam_basis,
        user_seed_sock=gin.outputs["随机种子"], stray_frac=0.22, clump_amp=0.095,
    )

    ico = tree.nodes.new("GeometryNodeMeshIcoSphere")
    ico.inputs["Radius"].default_value = 1.0
    ico.inputs["Subdivisions"].default_value = 1

    inst = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(pts, inst.inputs["Points"])
    tree.links.new(ico.outputs["Mesh"], inst.inputs["Instance"])
    tree.links.new(rot, inst.inputs["Rotation"])
    tree.links.new(scale, inst.inputs["Scale"])

    set_mat = tree.nodes.new("GeometryNodeSetMaterial")
    set_mat.inputs["Material"].default_value = shared_sparkles_material()
    tree.links.new(inst.outputs["Instances"], set_mat.inputs["Geometry"])
    tree.links.new(set_mat.outputs["Geometry"], gout.inputs["Geometry"])
    return tree


def create_sparkles(context, sphere, collection=None):
    mesh = _dummy_mesh("黑洞 · 闪光微尘占位")
    obj = bpy.data.objects.new("黑洞 · 闪光微尘", mesh)
    (collection or context.collection).objects.link(obj)
    obj.parent = sphere
    obj[P.ROLE] = "sparkles"
    obj.hide_select = True
    obj.visible_diffuse = obj.visible_shadow = obj.visible_volume_scatter = False

    mod = obj.modifiers.new("闪光微尘", "NODES")
    ng = shared_sparkles_gn(animated=False, layout_mode=P.DEFAULT_PARTICLE_LAYOUT)
    mod.node_group = ng
    ang_id = next(s.identifier for s in ng.interface.items_tree if s.in_out == "INPUT" and s.name == "光环角度")
    mod[ang_id] = float(sphere[P.RING_ANGLE])
    S.drive(mod, f'["{ang_id}"]', sphere, "a", a=f'["{P.RING_ANGLE}"]')

    obj[P.BRIGHT] = float(sphere[P.BRIGHT])
    obj[P.MAIN_COL_ATTR] = (*effective_main_color(sphere), 1.0)
    obj[P.GLOW_COL_ATTR] = (*effective_glow_color(sphere), 1.0)
    S.drive(obj, f'["{P.BRIGHT}"]', sphere, "v", v=f'["{P.BRIGHT}"]')
    return obj


# ---------------------------------------------------------------------------
# 3. 碎石 + 碎石材质
# ---------------------------------------------------------------------------

def default_rock_material():
    label = "黑洞 · 默认碎石 0.8.0"
    original = bpy.data.materials.get(label)
    if original and original.library is None and original.get(P.MATERIAL_TAG) == "default_rock":
        return original
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_TAG) == "default_rock":
            return mat

    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "default_rock"
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    g = S.Graph(tree)

    tc = g.node("ShaderNodeTexCoord", "岩石坐标").outputs["Object"]
    n1 = g.node("ShaderNodeTexNoise", "石纹",
                [("Vector", tc), ("Scale", 6.5), ("Detail", 7.0), ("Roughness", .68)],
                noise_dimensions="3D").outputs["Fac"]
    col = g.ramp(n1, [(0.0, (.18, .18, .19)), (.45, (.32, .32, .34)), (.80, (.46, .46, .48)), (1.0, (.56, .55, .54))], "中性灰石")
    bsdf = g.node("ShaderNodeBsdfPrincipled", "碎石材质", [
        ("Base Color", col),
        ("Roughness", .80),
    ]).outputs["BSDF"]
    out = g.node("ShaderNodeOutputMaterial", "输出", [("Surface", bsdf)])
    out.target = "CYCLES"
    return mat


def _rock_chunk_proto(tree):
    ico = tree.nodes.new("GeometryNodeMeshIcoSphere")
    ico.inputs["Radius"].default_value = 1.0
    ico.inputs["Subdivisions"].default_value = 2

    pos = tree.nodes.new("GeometryNodeInputPosition").outputs["Position"]
    norm = tree.nodes.new("GeometryNodeInputNormal").outputs["Normal"]
    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.noise_dimensions = "3D"
    noise.inputs["Scale"].default_value = 1.45
    noise.inputs["Detail"].default_value = 2.5
    tree.links.new(pos, noise.inputs["Vector"])

    vor = tree.nodes.new("ShaderNodeTexVoronoi")
    vor.voronoi_dimensions = "3D"
    vor.feature = "F1"
    vor.inputs["Scale"].default_value = 1.65
    tree.links.new(pos, vor.inputs["Vector"])

    mix_d = _gn_math(tree, "ADD",
                     _gn_math(tree, "MULTIPLY", _gn_math(tree, "SUBTRACT", noise.outputs["Fac"], 0.46), 0.72),
                     _gn_math(tree, "MULTIPLY", _gn_math(tree, "SUBTRACT", vor.outputs["Distance"], 0.50), 0.55))
    vscale = tree.nodes.new("ShaderNodeVectorMath")
    vscale.operation = "SCALE"
    tree.links.new(norm, vscale.inputs[0])
    tree.links.new(mix_d, vscale.inputs[3])

    set_p = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(ico.outputs["Mesh"], set_p.inputs["Geometry"])
    tree.links.new(vscale.outputs["Vector"], set_p.inputs["Offset"])

    flat = tree.nodes.new("GeometryNodeSetShadeSmooth")
    flat.inputs["Shade Smooth"].default_value = False
    tree.links.new(set_p.outputs["Geometry"], flat.inputs["Geometry"])
    return flat.outputs["Geometry"]


def shared_debris_gn(animated=False, layout_mode="AROUND"):
    ltag = "相机" if layout_mode == "CAMERA" else "环绕"
    label = f"黑洞 · 碎石 · {'动画' if animated else '静态'}·{ltag} 0.8.5"
    ng = bpy.data.node_groups.get(label)
    if ng and ng.type == "GEOMETRY":
        return ng
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ang_sock = tree.interface.new_socket(name="光环角度", in_out="INPUT", socket_type="NodeSocketFloat")
    ang_sock.default_value = P.DEFAULT_RING_ANGLE
    mat_sock = tree.interface.new_socket(name="碎石材质", in_out="INPUT", socket_type="NodeSocketMaterial")
    mat_sock.default_value = default_rock_material()
    time_sock = tree.interface.new_socket(name="粒子时间", in_out="INPUT", socket_type="NodeSocketFloat")
    time_sock.default_value = P.DEFAULT_PARTICLE_TIME
    vp_sock = tree.interface.new_socket(name="视口预览", in_out="INPUT", socket_type="NodeSocketFloat")
    vp_sock.default_value = 0.0
    seed_sock = tree.interface.new_socket(name="随机种子", in_out="INPUT", socket_type="NodeSocketInt")
    seed_sock.default_value = P.DEFAULT_PARTICLE_SEED
    tree.interface.new_socket(name="参考相机", in_out="INPUT", socket_type="NodeSocketObject")
    tree.interface.new_socket(name="正交相机", in_out="INPUT", socket_type="NodeSocketBool")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")
    t_eff = _gn_effective_time(tree, animated, gin.outputs["粒子时间"])
    useed = gin.outputs["随机种子"]
    cnt_a = _gn_vp_count(tree, 54.0, 0.33, gin.outputs["视口预览"])
    cnt_s = _gn_vp_count(tree, 10.0, 0.40, gin.outputs["视口预览"])
    cnt_d = _gn_vp_count(tree, 130.0, 0.25, gin.outputs["视口预览"])
    cam_basis = _gn_camera_basis(tree, gin.outputs["参考相机"], gin.outputs["正交相机"])

    rock_mesh = _rock_chunk_proto(tree)

    # Branch A1: 54 chunky rocks — wider heavy-tailed size spread (few big boulders + many small),
    # clumps & gaps, uneven arm widths/lengths/densities, random 3D rotation & stretch, loose strays!
    pts_a, rot_a, sc_a = _build_spiral_points(
        tree, count=cnt_a, angle_sock=gin.outputs["光环角度"],
        r_min=1.13, r_max=2.04, power_r=1.55, swirl_turns=1.95,
        y_spread=0.28, seed_base=810, size_min=0.015, size_max=0.195,
        elong_z=1.18, jit_inner=0.065, jit_outer=0.24, tidal_stretch=0.22,
        far_shrink=0.30, t_eff=t_eff,
        aspect_x=0.88, aspect_y=0.76, size_pow=3.25, rand_tumble=True,
        life_in_span=0.06, y_bias=-0.06,
        layout_mode=layout_mode, cam_basis=cam_basis, user_seed_sock=useed,
        stray_frac=0.20, clump_amp=0.105, stretch_var=True,
    )
    inst_a = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(pts_a, inst_a.inputs["Points"])
    tree.links.new(rock_mesh, inst_a.inputs["Instance"])
    tree.links.new(rot_a, inst_a.inputs["Rotation"])
    tree.links.new(sc_a, inst_a.inputs["Scale"])

    # Branch A2: 10 bold irregular fractured slabs hugging the rim (clumped & seed-varied)
    line_s = tree.nodes.new("GeometryNodeMeshLine")
    line_s.count_mode = "TOTAL"
    line_s.mode = "OFFSET"
    tree.links.new(cnt_s, line_s.inputs["Count"])
    line_s.inputs["Offset"].default_value = (0.0, 0.0, 0.0)
    pts_s = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(line_s.outputs["Mesh"], pts_s.inputs["Mesh"])
    idx_s = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]

    ang_s0 = _gn_rand(tree, 0.0, 2.0 * math.pi, 860, idx_s, useed)
    # Angular clumping so slabs group organically rather than evenly spaced
    ang_s = _gn_math(tree, "ADD", ang_s0,
                     _gn_math(tree, "MULTIPLY", 0.45, _gn_math(tree, "SINE", _gn_math(tree, "MULTIPLY", ang_s0, 3.0))))
    rad_s = _gn_math(tree, "DIVIDE", _gn_rand(tree, 1.15, 1.46, 861, idx_s, useed), P.VISIBLE)
    sin_s, cos_s = _gn_math(tree, "SINE", ang_s), _gn_math(tree, "COSINE", ang_s)

    if layout_mode == "CAMERA" and cam_basis is not None:
        U, V, W = cam_basis[:3]
        sy_c = _gn_math(tree, "DIVIDE", _gn_rand(tree, -0.24, 0.24, 862, idx_s, useed), P.VISIBLE)
        pos_s_vec = _gn_project_to_basis(tree, _gn_math(tree, "MULTIPLY", rad_s, sin_s), sy_c,
                                         _gn_math(tree, "MULTIPLY", rad_s, cos_s), U, V, W)
    else:
        cos_el_s = _gn_rand(tree, -0.92, 0.92, 862, idx_s, useed)
        sin_el_s = _gn_math(tree, "SQRT", _gn_math(tree, "MAXIMUM", _gn_math(tree, "SUBTRACT", 1.0, _gn_math(tree, "MULTIPLY", cos_el_s, cos_el_s)), 0.0))
        p_s = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", rad_s, sin_el_s), sin_s), p_s.inputs["X"])
        tree.links.new(_gn_math(tree, "MULTIPLY", rad_s, cos_el_s), p_s.inputs["Y"])
        tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", rad_s, sin_el_s), cos_s), p_s.inputs["Z"])
        pos_s_vec = p_s.outputs["Vector"]

    rot_s_e = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(_gn_rand(tree, 0.0, 2.0 * math.pi, 864, idx_s, useed), rot_s_e.inputs["X"])
    tree.links.new(_gn_rand(tree, 0.0, 2.0 * math.pi, 865, idx_s, useed), rot_s_e.inputs["Y"])
    tree.links.new(_gn_rand(tree, 0.0, 2.0 * math.pi, 866, idx_s, useed), rot_s_e.inputs["Z"])

    su_s = _gn_math(tree, "POWER", _gn_rand(tree, 0.0, 1.0, 863, idx_s, useed), 2.4)
    sz_s = _gn_math(tree, "DIVIDE", _gn_math(tree, "ADD", 0.032, _gn_math(tree, "MULTIPLY", 0.148, su_s)), P.VISIBLE)
    sc_s = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(_gn_math(tree, "MULTIPLY", sz_s, _gn_rand(tree, 0.50, 1.48, 867, idx_s, useed)), sc_s.inputs["X"])
    tree.links.new(_gn_math(tree, "MULTIPLY", sz_s, _gn_rand(tree, 0.45, 1.38, 868, idx_s, useed)), sc_s.inputs["Y"])
    tree.links.new(_gn_math(tree, "MULTIPLY", sz_s, _gn_rand(tree, 0.65, 1.95, 869, idx_s, useed)), sc_s.inputs["Z"])

    slab_radius = _gn_instance_radius(tree, sc_s.outputs["Vector"], 1.75)
    pos_s_vec = _gn_push_off_disc(tree, pos_s_vec, cam_basis, r_clear_b=1.05, spread_b=0.22,
                                 piece_radius=slab_radius, idx_sock=idx_s, user_seed_sock=useed, seed_salt=4860)
    set_s = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(pts_s.outputs["Points"], set_s.inputs["Geometry"])
    tree.links.new(pos_s_vec, set_s.inputs["Position"])

    inst_s = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(set_s.outputs["Geometry"], inst_s.inputs["Points"])
    tree.links.new(rock_mesh, inst_s.inputs["Instance"])
    tree.links.new(rot_s_e.outputs["Vector"], inst_s.inputs["Rotation"])
    tree.links.new(sc_s.outputs["Vector"], inst_s.inputs["Scale"])

    # Branch B: 130 small irregular rock grit/crumbs with clumps, gaps & strays
    pts_d, rot_d, sc_d = _build_spiral_points(
        tree, count=cnt_d, angle_sock=gin.outputs["光环角度"],
        r_min=1.09, r_max=2.02, power_r=1.60, swirl_turns=1.95,
        y_spread=0.30, seed_base=910, size_min=0.005, size_max=0.028,
        elong_z=1.30, jit_inner=0.075, jit_outer=0.26, tidal_stretch=0.25,
        far_shrink=0.35, t_eff=t_eff,
        aspect_x=0.85, aspect_y=0.75, size_pow=2.4, rand_tumble=True,
        life_in_span=0.06, y_bias=-0.06,
        layout_mode=layout_mode, cam_basis=cam_basis, user_seed_sock=useed,
        stray_frac=0.24, clump_amp=0.10, stretch_var=True,
    )
    dust_ico = tree.nodes.new("GeometryNodeMeshIcoSphere")
    dust_ico.inputs["Radius"].default_value = 1.0
    dust_ico.inputs["Subdivisions"].default_value = 1
    inst_d = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(pts_d, inst_d.inputs["Points"])
    tree.links.new(dust_ico.outputs["Mesh"], inst_d.inputs["Instance"])
    tree.links.new(rot_d, inst_d.inputs["Rotation"])
    tree.links.new(sc_d, inst_d.inputs["Scale"])

    join = tree.nodes.new("GeometryNodeJoinGeometry")
    tree.links.new(inst_a.outputs["Instances"], join.inputs["Geometry"])
    tree.links.new(inst_s.outputs["Instances"], join.inputs["Geometry"])
    tree.links.new(inst_d.outputs["Instances"], join.inputs["Geometry"])

    set_mat = tree.nodes.new("GeometryNodeSetMaterial")
    tree.links.new(join.outputs["Geometry"], set_mat.inputs["Geometry"])
    tree.links.new(gin.outputs["碎石材质"], set_mat.inputs["Material"])
    tree.links.new(set_mat.outputs["Geometry"], gout.inputs["Geometry"])
    return tree


def create_debris(context, sphere, collection=None):
    mesh = _dummy_mesh("黑洞 · 碎石占位")
    obj = bpy.data.objects.new("黑洞 · 碎石", mesh)
    (collection or context.collection).objects.link(obj)
    obj.parent = sphere
    obj[P.ROLE] = "debris"
    obj.hide_select = True
    obj.visible_shadow = False

    mod = obj.modifiers.new("碎石与粉尘", "NODES")
    ng = shared_debris_gn(animated=False, layout_mode=P.DEFAULT_PARTICLE_LAYOUT)
    mod.node_group = ng
    ang_id = next(s.identifier for s in ng.interface.items_tree if s.in_out == "INPUT" and s.name == "光环角度")
    mat_id = next(s.identifier for s in ng.interface.items_tree if s.in_out == "INPUT" and s.name == "碎石材质")
    mod[ang_id] = float(sphere[P.RING_ANGLE])
    mod[mat_id] = default_rock_material()
    S.drive(mod, f'["{ang_id}"]', sphere, "a", a=f'["{P.RING_ANGLE}"]')
    return obj


# ---------------------------------------------------------------------------
# Sync helpers for GN modifiers & FX children
# ---------------------------------------------------------------------------

def _gn_socket_id(mod, name):
    ng = mod.node_group
    if not ng:
        return None
    for s in ng.interface.items_tree:
        if s.in_out == "INPUT" and s.name == name:
            return s.identifier
    return None


def _preview_material_group(slotted):
    label = "黑洞 · 轻量视口材质 · 双壳" if slotted else "黑洞 · 轻量视口材质 · 单壳"
    tree = bpy.data.node_groups.get(label)
    if tree and tree.bl_idname == "GeometryNodeTree":
        return tree
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    for index in range(2 if slotted else 1):
        tree.interface.new_socket(name=f"轻量 {index}", in_out="INPUT", socket_type="NodeSocketMaterial")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    inputs = tree.nodes.new("NodeGroupInput").outputs
    geometry = inputs["Geometry"]
    material_index = tree.nodes.new("GeometryNodeInputMaterialIndex").outputs[0] if slotted else None
    for index in reversed(range(2 if slotted else 1)):
        assign = tree.nodes.new("GeometryNodeSetMaterial")
        tree.links.new(geometry, assign.inputs["Geometry"])
        tree.links.new(inputs[f"轻量 {index}"], assign.inputs["Material"])
        if material_index is not None:
            test = "GREATER_THAN" if index == 1 else "LESS_THAN"
            tree.links.new(_gn_math(tree, test, material_index, .5), assign.inputs["Selection"])
        geometry = assign.outputs["Geometry"]
    tree.links.new(geometry, tree.nodes.new("NodeGroupOutput").inputs["Geometry"])
    return tree


def sync_viewport_materials(obj, preview=()):
    """Assign cheaper materials on plugin meshes through a viewport-only modifier."""
    mod = obj.modifiers.get(P.VIEWPORT_MODIFIER)
    if not preview:
        if mod and mod.show_viewport:
            mod.show_viewport = False
        return
    if mod is None:
        mod = obj.modifiers.new(P.VIEWPORT_MODIFIER, "NODES")
        mod.show_render = False
        mod.show_in_editmode = False
    tree = _preview_material_group(len(preview) == 2)
    if mod.node_group != tree:
        mod.node_group = tree
    if mod.show_render:
        mod.show_render = False
    if not mod.show_viewport:
        mod.show_viewport = True
    dirty = False
    for index, material in enumerate(preview):
        socket = _gn_socket_id(mod, f"轻量 {index}")
        if mod.get(socket) != material:
            mod[socket] = material
            dirty = True
    if dirty:
        obj.update_tag()


def _sync_lighting_preview(child, owner, role, preview_owner=None):
    if role == "lens" and child.get(P.MERGE_SUPPRESSED_FX):
        return
    curve = child.animation_data.drivers.find("hide_viewport") if child.animation_data else None
    expression = "g <= 0 or low" if role == "lens" else "not enabled or low"
    if preview_owner is None:
        preview_owner = owner
        low = curve.driver.variables.get("low") if curve else None
        assigned = low.targets[0].id if low else None
        if assigned and assigned.get(P.MERGE_GROUP_TAG) and child.parent.hide_render:
            preview_owner = assigned
    if curve:
        variables = curve.driver.variables
        if (curve.driver.expression == expression and len(variables) == 2 and
                variables[0].targets[0].id == owner and variables[1].targets[0].id == preview_owner):
            return
        child.driver_remove("hide_viewport")
    if role == "lens":
        S.drive(child, "hide_viewport", owner, expression, g=f'["{P.GRAVITY}"]', low="bh_viewport_preview")
    else:
        S.drive(child, "hide_viewport", owner, expression, enabled=f'["{P.LIGHT}"]', low="bh_viewport_preview")
    curve = child.animation_data.drivers.find("hide_viewport")
    curve.driver.variables["low"].targets[0].id = preview_owner


def _swap_gn_group(child, target_ng, sphere):
    """Swap modifier node group ONLY when changed, preserving/re-syncing socket values."""
    changed = False
    for mod in child.modifiers:
        if mod.type != "NODES" or mod.name == P.VIEWPORT_MODIFIER or (mod.node_group and mod.node_group.get(P.MERGE_FIELD)):
            continue
        if mod.node_group != target_ng:
            mod.node_group = target_ng
            changed = True
            ang_id = _gn_socket_id(mod, "光环角度")
            if ang_id:
                mod[ang_id] = float(sphere[P.RING_ANGLE])
    return changed


def sync_debris_material(sphere, children_override=None):
    picked = getattr(sphere, "bh_debris_material", None)
    if picked is not None and picked.name not in bpy.data.materials:
        picked = None
    mat = picked if picked is not None else default_rock_material()
    targets = children_override if children_override is not None else sphere.children
    for child in targets:
        if child.get(P.ROLE) == "debris":
            for mod in child.modifiers:
                if mod.type == "NODES":
                    sid = _gn_socket_id(mod, "碎石材质")
                    if sid and mod.get(sid) != mat:
                        mod[sid] = mat
                        child.update_tag()


def _sync_gn_float(child, sock_name, val):
    changed = False
    for mod in child.modifiers:
        if mod.type == "NODES" and mod.node_group:
            sid = _gn_socket_id(mod, sock_name)
            if sid is not None and abs(float(mod.get(sid, -9999.0)) - float(val)) > 1e-5:
                mod[sid] = float(val)
                changed = True
    return changed


def _sync_gn_int(child, sock_name, val):
    changed = False
    ival = int(val)
    for mod in child.modifiers:
        if mod.type == "NODES" and mod.node_group:
            sid = _gn_socket_id(mod, sock_name)
            if sid is not None and int(mod.get(sid, -999999)) != ival:
                mod[sid] = ival
                changed = True
    return changed


def _sync_gn_camera(child, cam_obj):
    changed = False
    ortho = bool(cam_obj and cam_obj.type == "CAMERA" and cam_obj.data.type == "ORTHO")
    for mod in child.modifiers:
        if mod.type == "NODES" and mod.node_group:
            sid = _gn_socket_id(mod, "参考相机")
            if sid is not None and mod.get(sid) != cam_obj:
                mod[sid] = cam_obj
                changed = True
            ortho_id = _gn_socket_id(mod, "正交相机")
            if ortho_id and bool(mod.get(ortho_id)) != ortho:
                mod[ortho_id] = ortho
                changed = True
    return changed


def _shared_copy_clearance_gn(role):
    """Reuse the source helper's instances and move only those crossing the copy's core."""
    label = f"黑洞 · 共用粒子避让 · {role} 0.8.5"
    tree = bpy.data.node_groups.get(label)
    if tree is not None:
        return tree
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket(name="原粒子", in_out="INPUT", socket_type="NodeSocketObject")
    tree.interface.new_socket(name="参考相机", in_out="INPUT", socket_type="NodeSocketObject")
    tree.interface.new_socket(name="正交相机", in_out="INPUT", socket_type="NodeSocketBool")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    inputs = tree.nodes.new("NodeGroupInput").outputs
    output = tree.nodes.new("NodeGroupOutput").inputs
    source = tree.nodes.new("GeometryNodeObjectInfo")
    source.transform_space = "ORIGINAL"
    tree.links.new(inputs["原粒子"], source.inputs["Object"])
    camera = _gn_camera_basis(tree, inputs["参考相机"], inputs["正交相机"])
    position = tree.nodes.new("GeometryNodeInputPosition").outputs["Position"]
    index = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]
    scale = tree.nodes.new("GeometryNodeInputInstanceScale").outputs["Scale"]
    clearance = {"sparkles": 1.02, "debris": 1.05, "escape": 1.18}[role]
    radius = _gn_instance_radius(tree, scale, 1.75 if role == "debris" else 1.0)
    safe = _gn_push_off_disc(tree, position, camera, clearance, 0.22, index, None,
                            piece_radius=radius)
    translate = tree.nodes.new("GeometryNodeTranslateInstances")
    translate.inputs["Local Space"].default_value = False
    tree.links.new(source.outputs["Geometry"], translate.inputs["Instances"])
    tree.links.new(_gn_vec(tree, "SUBTRACT", safe, position), translate.inputs["Translation"])
    tree.links.new(translate.outputs["Instances"], output["Geometry"])
    return tree


def sync_shared_copy_particles(child, original, sphere, scene, skip_preview_fx):
    role = child[P.ROLE]
    enabled = {"sparkles": sphere.bh_sparkles, "debris": sphere.bh_debris,
               "escape": sphere.bh_escape_particles}[role]
    hidden = not enabled or (sphere.bh_viewport_preview and skip_preview_fx)
    dirty = _set_fx_enabled(child, enabled, hide_viewport_override=hidden)
    if enabled:
        dirty |= _swap_gn_group(child, _shared_copy_clearance_gn(role), sphere)
        dirty |= _sync_gn_camera(child, scene.camera)
        dirty |= _set_gn_object(child, "原粒子", original)
    for key in (P.SCHEME_ATTR, P.MAIN_COL_ATTR, P.GLOW_COL_ATTR, P.INNER_COL_ATTR):
        value = original.get(key)
        current = child.get(key)
        if hasattr(value, "to_list"):
            value = value.to_list()
        if hasattr(current, "to_list"):
            current = current.to_list()
        if value is not None and current != value:
            child[key] = value
            dirty = True
    if dirty:
        child.update_tag()


def shared_merge_particle_placement():
    """Reposition the existing particle instances on the fused skin and clear
    the projected mesh, including the neck and the visible size of each piece.
    """
    label = "黑洞 · 融合粒子分布 0.8.9"
    tree = bpy.data.node_groups.get(label)
    if tree is not None:
        return tree
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree[P.MERGE_FIELD] = True
    for name, kind in (
        ("Geometry", "Geometry"), ("融合体", "Object"), ("参考相机", "Object"), ("正交相机", "Bool"),
        ("面向相机", "Bool"), ("特征半径", "Float"), ("粒子包围倍率", "Float"), ("随机种子", "Int"),
    ):
        tree.interface.new_socket(name=name, in_out="INPUT", socket_type=f"NodeSocket{kind}")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    inputs = tree.nodes.new("NodeGroupInput").outputs
    output = tree.nodes.new("NodeGroupOutput").inputs
    m, v = lambda *args: _gn_math(tree, *args), lambda *args: _gn_vec(tree, *args)
    radius = inputs["特征半径"]
    position = tree.nodes.new("GeometryNodeInputPosition").outputs["Position"]
    index = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]
    instance_scale = tree.nodes.new("GeometryNodeInputInstanceScale").outputs["Scale"]

    body = tree.nodes.new("GeometryNodeObjectInfo")
    body.transform_space = "RELATIVE"
    tree.links.new(inputs["融合体"], body.inputs["Object"])
    normal_attr = tree.nodes.new("GeometryNodeInputNamedAttribute")
    normal_attr.data_type = "FLOAT_VECTOR"
    normal_attr.inputs["Name"].default_value = P.SMOOTH_NORMAL_ATTR
    normal = normal_attr.outputs["Attribute"]

    camera = tree.nodes.new("GeometryNodeObjectInfo")
    camera.transform_space = "RELATIVE"
    tree.links.new(inputs["参考相机"], camera.inputs["Object"])
    camera_pos = camera.outputs["Location"]
    forward = tree.nodes.new("ShaderNodeVectorRotate")
    forward.rotation_type = "EULER_XYZ"
    forward.inputs["Vector"].default_value = (0.0, 0.0, 1.0)
    tree.links.new(camera.outputs["Rotation"], forward.inputs["Rotation"])
    has_camera = m("GREATER_THAN", v("LENGTH", camera_pos), 1e-4)
    direction = tree.nodes.new("GeometryNodeSwitch")
    direction.input_type = "VECTOR"
    direction.inputs["False"].default_value = (0.0, -1.0, 0.0)
    tree.links.new(has_camera, direction.inputs["Switch"])
    tree.links.new(forward.outputs["Vector"], direction.inputs["True"])
    w = direction.outputs["Output"]
    perspective = m("MULTIPLY", has_camera, m("SUBTRACT", 1.0, inputs["正交相机"]))

    def eye_at(point):
        return v("NORMALIZE", v("ADD", v("SCALE", v("SUBTRACT", camera_pos, point), perspective),
                                v("SCALE", w, m("SUBTRACT", 1.0, perspective))))

    def flatten(point):
        rel = v("SUBTRACT", point, v("SCALE", camera_pos, perspective))
        depth = v("DOT_PRODUCT", rel, w)
        plane = v("SUBTRACT", rel, v("SCALE", w, depth))
        factor = m("DIVIDE", 1.0, m("ADD", 1.0, m("MULTIPLY", perspective,
                   m("SUBTRACT", m("MAXIMUM", m("MULTIPLY", depth, -1.0), 0.05), 1.0))))
        return v("SCALE", plane, factor), factor

    body_mesh = body.outputs["Geometry"]
    projected = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(body_mesh, projected.inputs["Geometry"])
    tree.links.new(flatten(position)[0], projected.inputs["Position"])

    points = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(body_mesh, points.inputs["Mesh"])
    at_rim = m("LESS_THAN", m("ABSOLUTE", v("DOT_PRODUCT", normal, eye_at(position))), 0.28)
    selection = m("MAXIMUM", at_rim, m("SUBTRACT", 1.0, inputs["面向相机"]))
    tree.links.new(selection, points.inputs["Selection"])
    size = tree.nodes.new("GeometryNodeAttributeDomainSize")
    size.component = "POINTCLOUD"
    tree.links.new(points.outputs["Points"], size.inputs["Geometry"])
    fraction = _gn_rand(tree, 0.0, 0.99999, 8900, index, inputs["随机种子"])
    sample_index = m("FLOOR", m("MULTIPLY", fraction, size.outputs["Point Count"]))

    def sample(value):
        node = tree.nodes.new("GeometryNodeSampleIndex")
        node.data_type = "FLOAT_VECTOR"
        tree.links.new(points.outputs["Points"], node.inputs["Geometry"])
        tree.links.new(value, node.inputs["Value"])
        tree.links.new(sample_index, node.inputs["Index"])
        return node.outputs["Value"]

    anchor = sample(position)
    outward = v("NORMALIZE", sample(normal))
    eye = eye_at(anchor)
    outward = v("NORMALIZE", v("SUBTRACT", outward, v("SCALE", eye,
                m("MULTIPLY", inputs["面向相机"], v("DOT_PRODUCT", outward, eye)))))
    nominal_gap = m("MAXIMUM", 0.045, m("SUBTRACT", m("MULTIPLY", v("LENGTH", position), P.VISIBLE), 1.0))
    particle_size = m("MULTIPLY", _gn_instance_radius(tree, instance_scale),
                      m("MULTIPLY", radius, inputs["粒子包围倍率"]))
    spacing = m("ADD", m("MULTIPLY", nominal_gap, radius), m("MULTIPLY", 1.20, particle_size))
    destination = v("ADD", anchor, v("SCALE", outward, spacing))

    projected_p, projection_scale = flatten(destination)
    proximity = tree.nodes.new("GeometryNodeProximity")
    proximity.target_element = "FACES"
    tree.links.new(projected.outputs["Geometry"], proximity.inputs["Target"])
    tree.links.new(projected_p, proximity.inputs["Source Position"])
    margin = m("MULTIPLY", projection_scale, m("ADD", m("MULTIPLY", radius, 0.024),
                                               m("MULTIPLY", particle_size, 1.24)))
    delete = tree.nodes.new("GeometryNodeDeleteGeometry")
    delete.domain = "INSTANCE"
    tree.links.new(inputs["Geometry"], delete.inputs["Geometry"])
    # Delete only after translation and scaling. The selection is captured on
    # the original instances to preserve their stable sample index.
    capture = tree.nodes.new("GeometryNodeCaptureAttribute")
    capture.domain = "INSTANCE"
    capture.data_type = "BOOLEAN"
    tree.links.new(inputs["Geometry"], capture.inputs["Geometry"])
    tree.links.new(m("LESS_THAN", proximity.outputs["Distance"], margin), capture.inputs["Value"])
    move = tree.nodes.new("GeometryNodeTranslateInstances")
    move.inputs["Local Space"].default_value = False
    tree.links.new(capture.outputs["Geometry"], move.inputs["Instances"])
    tree.links.new(v("SUBTRACT", destination, position), move.inputs["Translation"])
    scale = tree.nodes.new("GeometryNodeScaleInstances")
    tree.links.new(move.outputs["Instances"], scale.inputs["Instances"])
    tree.links.new(m("MULTIPLY", radius, P.VISIBLE), scale.inputs["Scale"])
    tree.links.new(scale.outputs["Instances"], delete.inputs["Geometry"])
    tree.links.new(capture.outputs["Attribute"], delete.inputs["Selection"])
    tree.links.new(delete.outputs["Geometry"], output["Geometry"])
    return tree


def sync_scene_camera_for_hole(sphere, scene=None):
    """Cheaply update '参考相机' on FX children ONLY when scene.camera changed (for both layouts)."""
    sc = scene or bpy.context.scene
    cam = sc.camera if sc else None
    for child in sphere.children:
        if child.get(P.ROLE) in ("sparkles", "debris", "escape"):
            if _sync_gn_camera(child, cam):
                child.update_tag()


def _set_fx_enabled(child, enabled, hide_viewport_override=None):
    changed = False
    hide_r = not bool(enabled)
    hide_v = hide_r if hide_viewport_override is None else bool(hide_viewport_override)
    if P.MERGE_SUPPRESSED_FX in child:
        desired = (int(hide_r), int(hide_v))
        if tuple(child[P.MERGE_SUPPRESSED_FX]) != desired:
            child[P.MERGE_SUPPRESSED_FX] = desired
        hide_r = hide_v = True
    if child.hide_viewport != hide_v:
        child.hide_viewport = hide_v
        changed = True
    if child.hide_render != hide_r:
        child.hide_render = hide_r
        changed = True
    for mod in child.modifiers:
        if mod.type == "NODES" and mod.name != P.VIEWPORT_MODIFIER:
            if mod.show_viewport != (not hide_v):
                mod.show_viewport = (not hide_v)
                changed = True
            if mod.show_render != (not hide_r):
                mod.show_render = (not hide_r)
                changed = True
    return changed


def sync_fx_children(sphere, force_full=False, scene=None, children_override=None, seed_offset=0,
                     skip_preview_fx=False):
    """Sync visibility, colours, static/animated + layout GN swap, 视口预览, 随机种子, and camera."""
    gc = (*effective_glow_color(sphere), 1.0)
    mc = (*effective_main_color(sphere), 1.0)
    ic = (*tuple(getattr(sphere, "bh_inner_color", (0.14, 0.04, 0.30))), 1.0)
    scheme_idx = P.SCHEME_TO_INDEX.get(getattr(sphere, "bh_color_scheme", "SPECTRAL"), 0.0)
    haze_on = bool(getattr(sphere, "bh_haze", False))
    spark_on = bool(getattr(sphere, "bh_sparkles", False))
    debris_on = bool(getattr(sphere, "bh_debris", False))
    escape_on = bool(getattr(sphere, "bh_escape_particles", False))
    escape_amt = float(getattr(sphere, "bh_escape_amount", P.DEFAULT_ESCAPE_COUNT))
    p_anim = bool(getattr(sphere, "bh_particle_anim", False))
    p_time = float(getattr(sphere, "bh_particle_time", P.DEFAULT_PARTICLE_TIME))
    p_layout = getattr(sphere, "bh_particle_layout", P.DEFAULT_PARTICLE_LAYOUT)
    var_seed = int(getattr(sphere, "bh_variation", 0))
    p_seed_user = int(getattr(sphere, "bh_particle_seed", P.DEFAULT_PARTICLE_SEED))
    p_seed = (var_seed + p_seed_user + int(seed_offset)) & 0x7FFFFFFF
    var_c = P.variation_params(var_seed)["var_c"]
    vp_preview = (not force_full) and bool(getattr(sphere, "bh_viewport_preview", False))
    vp_val = 1.0 if vp_preview else 0.0
    suppress_particles = vp_preview and skip_preview_fx
    sc = scene or getattr(bpy.context, "scene", None)
    cam = sc.camera if sc else None

    targets = children_override if children_override is not None else sphere.children
    for child in targets:
        role = child.get(P.ROLE)
        if role in {"lens", "light", "outline_light"}:
            _sync_lighting_preview(child, sphere, role)
        elif role == "haze":
            dirty = _set_fx_enabled(child, haze_on, hide_viewport_override=(not haze_on) or vp_preview)
            if haze_on:
                dirty |= _upgrade_haze_material(child)
            if not _vec_close(child.get(P.GLOW_COL_ATTR), gc):
                child[P.GLOW_COL_ATTR] = gc
                dirty = True
            if not _vec_close(child.get(P.VAR_C_ATTR), var_c):
                child[P.VAR_C_ATTR] = var_c
                dirty = True
            fil_v = float(getattr(sphere, "bh_filaments", 0.0))
            if abs(float(child.get(P.FILAMENT_ATTR, -1.0)) - fil_v) > 1e-5:
                child[P.FILAMENT_ATTR] = fil_v
                dirty = True
            if dirty:
                child.update_tag()
        elif role == "sparkles":
            dirty = _set_fx_enabled(child, spark_on, hide_viewport_override=not spark_on or suppress_particles)
            if spark_on:
                dirty |= _swap_gn_group(child, shared_sparkles_gn(animated=p_anim, layout_mode=p_layout), sphere)
                dirty |= _sync_gn_float(child, "粒子时间", p_time)
                dirty |= _sync_gn_float(child, "视口预览", vp_val)
                dirty |= _sync_gn_int(child, "随机种子", p_seed)
                dirty |= _sync_gn_camera(child, cam)
            if not _vec_close(child.get(P.MAIN_COL_ATTR), mc):
                child[P.MAIN_COL_ATTR] = mc
                dirty = True
            if not _vec_close(child.get(P.GLOW_COL_ATTR), gc):
                child[P.GLOW_COL_ATTR] = gc
                dirty = True
            if dirty:
                child.update_tag()
        elif role == "debris":
            dirty = _set_fx_enabled(child, debris_on, hide_viewport_override=not debris_on or suppress_particles)
            if debris_on:
                dirty |= _swap_gn_group(child, shared_debris_gn(animated=p_anim, layout_mode=p_layout), sphere)
                dirty |= _sync_gn_float(child, "粒子时间", p_time)
                dirty |= _sync_gn_float(child, "视口预览", vp_val)
                dirty |= _sync_gn_int(child, "随机种子", p_seed)
                dirty |= _sync_gn_camera(child, cam)
            if dirty:
                child.update_tag()
        elif role == "escape":
            dirty = _set_fx_enabled(child, escape_on, hide_viewport_override=not escape_on or suppress_particles)
            if escape_on:
                dirty |= _swap_gn_group(child, shared_escape_gn(animated=p_anim, layout_mode=p_layout), sphere)
                dirty |= _sync_gn_float(child, "粒子时间", p_time)
                dirty |= _sync_gn_float(child, "数量", escape_amt)
                dirty |= _sync_gn_float(child, "视口预览", vp_val)
                dirty |= _sync_gn_int(child, "随机种子", p_seed)
                dirty |= _sync_gn_camera(child, cam)
            if abs(float(child.get(P.SCHEME_ATTR, -1.0)) - scheme_idx) > 1e-5:
                child[P.SCHEME_ATTR] = scheme_idx
                dirty = True
            if not _vec_close(child.get(P.MAIN_COL_ATTR), mc):
                child[P.MAIN_COL_ATTR] = mc
                dirty = True
            if not _vec_close(child.get(P.GLOW_COL_ATTR), gc):
                child[P.GLOW_COL_ATTR] = gc
                dirty = True
            if not _vec_close(child.get(P.INNER_COL_ATTR), ic):
                child[P.INNER_COL_ATTR] = ic
                dirty = True
            if dirty:
                child.update_tag()

    if debris_on:
        sync_debris_material(sphere, children_override=children_override)


# ---------------------------------------------------------------------------
# 4. 逸散粒子 (low-poly Subdiv 2, 3D surround or camera-facing, clumps/gaps + 随机种子)
# ---------------------------------------------------------------------------

def shared_escape_hole_material():
    label = "黑洞 · 逸散黑洞粒子材质 0.8.0"
    original = bpy.data.materials.get(label)
    if original and original.library is None and original.get(P.MATERIAL_TAG) == "escape_hole":
        return original
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_TAG) == "escape_hole":
            return mat

    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "escape_hole"
    mat.use_nodes = True
    mat.cycles.emission_sampling = "NONE"
    tree = mat.node_tree
    tree.nodes.clear()
    g = S.Graph(tree)
    m, v = g.scalar, g.vector

    geo = g.node("ShaderNodeNewGeometry", "微洞几何")
    rand = g.node("ShaderNodeAttribute", "微洞随机", attribute_type="INSTANCER", attribute_name="bh_inst_rand").outputs["Fac"]
    fade = g.node("ShaderNodeAttribute", "微洞淡出", attribute_type="INSTANCER", attribute_name="bh_inst_fade").outputs["Fac"]
    scheme = g.attribute(P.SCHEME_ATTR)
    main_col = g.attribute(P.MAIN_COL_ATTR, "Color")
    glow_col = g.attribute(P.GLOW_COL_ATTR, "Color")
    inner_col = g.attribute(P.INNER_COL_ATTR, "Color")
    bright = g.attribute(P.BRIGHT)

    n_w = v("NORMALIZE", geo.outputs["Normal"])
    i_w = v("NORMALIZE", geo.outputs["Incoming"])
    ndotv = m("ABSOLUTE", v("DOT_PRODUCT", n_w, i_w))

    rim_core = g.ramp_range(ndotv, 0.16, 0.58, [
        (0.16, 0.00), (0.28, 0.72), (0.38, 1.00), (0.48, 0.42), (0.58, 0.00),
    ], "微洞亮边")
    rim_halo = g.ramp_range(ndotv, 0.0, 0.64, [
        (0.00, 0.00), (0.14, 0.65), (0.34, 1.00), (0.52, 0.22), (0.64, 0.00),
    ], "微洞柔光")

    n_cam = g.transform(n_w, "WORLD", "CAMERA", "VECTOR")
    nx = g.node("ShaderNodeSeparateXYZ", "微洞方位", [(0, n_cam)]).outputs["X"]
    hue_t = g.clamp01(m("ADD", m("MULTIPLY", nx, 0.48), m("ADD", 0.40, m("MULTIPLY", rand, 0.25))))
    spec_rim = g.ramp(hue_t, [
        (0.00, (1.00, 0.06, 0.54)),
        (0.38, (1.00, 0.78, 0.94)),
        (0.70, (0.50, 0.26, 1.00)),
        (1.00, (0.02, 0.88, 1.00)),
    ], "微洞叠色边")
    cust_rim = g.mix_vec(m("MULTIPLY", hue_t, 0.65), S.hot_core_color(g, main_col, 0.45), glow_col)
    rim_col = g.mix_vec(scheme, spec_rim, cust_rim)
    rim_core_col = g.mix_vec(0.32, rim_col, (1.0, 0.96, 1.0))

    core_col = g.mix_vec(scheme, (0.010, 0.003, 0.018), v("SCALE", inner_col, 0.045))
    core_alpha = m("MULTIPLY", g.ramp_range(ndotv, 0.28, 0.42, [(0.28, 0.0), (0.42, 1.0)], "微洞暗核遮罩"), fade)

    trans = g.shader("BsdfTransparent", "微洞透明")
    dark_core = g.shader("Emission", "微洞暗核", core_col, 1.0)
    body_sh = g.shader("MixShader", "微洞本体", core_alpha, trans, dark_core)

    rim_em_vec = v("SCALE",
                   v("ADD", v("SCALE", rim_core_col, m("MULTIPLY", rim_core, 5.2)),
                            v("SCALE", rim_col, m("MULTIPLY", rim_halo, 2.2))),
                   m("MULTIPLY", bright, fade))
    rim_em = g.shader("Emission", "微洞边光", rim_em_vec, 1.0)
    surf = g.shader("AddShader", "微洞叠加", body_sh, rim_em)

    out = g.node("ShaderNodeOutputMaterial", "输出", [("Surface", surf)])
    out.target = "CYCLES"
    return mat


def shared_escape_dot_material():
    label = "黑洞 · 逸散发光粒子材质 0.8.0"
    original = bpy.data.materials.get(label)
    if original and original.library is None and original.get(P.MATERIAL_TAG) == "escape_dot":
        return original
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_TAG) == "escape_dot":
            return mat

    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "escape_dot"
    mat.use_nodes = True
    mat.cycles.emission_sampling = "NONE"
    tree = mat.node_tree
    tree.nodes.clear()
    g = S.Graph(tree)
    m, v = g.scalar, g.vector

    geo = g.node("ShaderNodeNewGeometry", "光点几何")
    rand = g.node("ShaderNodeAttribute", "光点随机", attribute_type="INSTANCER", attribute_name="bh_inst_rand").outputs["Fac"]
    fade = g.node("ShaderNodeAttribute", "光点淡出", attribute_type="INSTANCER", attribute_name="bh_inst_fade").outputs["Fac"]
    scheme = g.attribute(P.SCHEME_ATTR)
    main_col = g.attribute(P.MAIN_COL_ATTR, "Color")
    glow_col = g.attribute(P.GLOW_COL_ATTR, "Color")
    bright = g.attribute(P.BRIGHT)

    ndotv = m("ABSOLUTE", v("DOT_PRODUCT", v("NORMALIZE", geo.outputs["Normal"]),
                            v("NORMALIZE", geo.outputs["Incoming"])))
    core_w = m("POWER", ndotv, 11.0)
    halo_w = m("POWER", ndotv, 4.2)

    spec_col = g.ramp(rand, [
        (0.00, (1.00, 0.02, 0.52)),
        (0.28, (1.00, 0.14, 0.78)),
        (0.52, (0.02, 0.44, 1.00)),
        (0.76, (0.36, 0.04, 1.00)),
        (1.00, (0.96, 0.08, 0.88)),
    ], "光点叠色")
    cust_hot = S.hot_core_color(g, main_col, 0.35)
    cust_col = g.mix_vec(g.ramp(rand, [(0.0, 0.0), (0.5, 0.45), (1.0, 1.0)], "光点自选"), cust_hot, glow_col)
    base_col = g.mix_vec(scheme, spec_col, cust_col)
    core_col = g.mix_vec(0.24, base_col, (1.0, 0.96, 1.0))

    em_vec = v("SCALE",
               v("ADD", v("SCALE", core_col, m("MULTIPLY", core_w, 2.4)),
                        v("SCALE", base_col, m("MULTIPLY", halo_w, 2.1))),
               m("MULTIPLY", bright, fade))
    em = g.shader("Emission", "光点发光", em_vec, 1.0)
    dot_back = m("SUBTRACT", 1.0, m("MULTIPLY", m("MULTIPLY", halo_w, fade), 0.38))
    trans = g.shader("BsdfTransparent", "光点透明", dot_back)
    surf = g.shader("AddShader", "光点加法柔晕", trans, em)

    out = g.node("ShaderNodeOutputMaterial", "输出", [("Surface", surf)])
    out.target = "CYCLES"
    return mat


def _build_escape_cloud(tree, count_sock, r_min, r_max, power_r, seed_base,
                        size_near, size_far, t_eff, y_depth=0.65,
                        layout_mode="AROUND", cam_basis=None, user_seed_sock=None,
                        size_pow=2.15, r_clear_b=1.00, spread_b=0.24):
    line = tree.nodes.new("GeometryNodeMeshLine")
    line.count_mode = "TOTAL"
    line.mode = "OFFSET"
    line.inputs["Offset"].default_value = (0.0, 0.0, 0.0)
    tree.links.new(count_sock, line.inputs["Count"])

    pts = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(line.outputs["Mesh"], pts.inputs["Mesh"])
    idx = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]
    seed_f = user_seed_sock if user_seed_sock is not None else 0.0

    ph0 = _gn_rand(tree, 0.0, 1.0, seed_base + 1, idx, user_seed_sock)
    spd = _gn_rand(tree, 0.0040, 0.0155, seed_base + 11, idx, user_seed_sock)
    u_raw = _gn_math(tree, "FRACT", _gn_math(tree, "ADD", ph0, _gn_math(tree, "MULTIPLY", t_eff, spd)))

    life_in = _gn_smoothstep01(tree, _gn_math(tree, "DIVIDE", u_raw, 0.14))
    life_out = _gn_smoothstep01(tree, _gn_math(tree, "DIVIDE", _gn_math(tree, "SUBTRACT", 1.0, u_raw), 0.30))
    life_env = _gn_math(tree, "MULTIPLY", life_in, life_out)

    # Radial clumping for organic clusters & airy gaps
    u_lin = _gn_math(tree, "MINIMUM", _gn_math(tree, "MAXIMUM",
                     _gn_math(tree, "ADD", u_raw, _gn_math(tree, "MULTIPLY", 0.075,
                              _gn_math(tree, "SINE", _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", u_raw, 15.0), seed_f)))),
                     0.001), 0.999)
    u = _gn_math(tree, "POWER", u_lin, power_r)
    r_b = _gn_math(tree, "ADD", r_min, _gn_math(tree, "MULTIPLY", r_max - r_min, u))
    r = _gn_math(tree, "DIVIDE", r_b, P.VISIBLE)

    # Angular clumping + drift
    theta0 = _gn_rand(tree, 0.0, 2.0 * math.pi, seed_base + 2, idx, user_seed_sock)
    ang_clump = _gn_math(tree, "ADD",
                         _gn_math(tree, "MULTIPLY", 0.36, _gn_math(tree, "SINE", _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", theta0, 3.0), seed_f))),
                         _gn_math(tree, "MULTIPLY", 0.20, _gn_math(tree, "COSINE", _gn_math(tree, "SUBTRACT", _gn_math(tree, "MULTIPLY", theta0, 5.0), seed_f))))
    drift = _gn_math(tree, "MULTIPLY", u_lin, _gn_rand(tree, -0.34, 0.34, seed_base + 12, idx, user_seed_sock))
    theta = _gn_math(tree, "ADD", _gn_math(tree, "ADD", theta0, ang_clump), drift)
    sin_t = _gn_math(tree, "SINE", theta)
    cos_t = _gn_math(tree, "COSINE", theta)

    if layout_mode == "CAMERA" and cam_basis is not None:
        U, V, W = cam_basis[:3]
        cx = _gn_math(tree, "MULTIPLY", r, sin_t)
        cz = _gn_math(tree, "MULTIPLY", r, cos_t)
        y_raw = _gn_rand(tree, -1.0, 1.0, seed_base + 3, idx, user_seed_sock)
        cy = _gn_math(tree, "DIVIDE",
                      _gn_math(tree, "MULTIPLY", y_raw, _gn_math(tree, "ADD", 0.22, _gn_math(tree, "MULTIPLY", u, y_depth))),
                      P.VISIBLE)
        pos_vec = _gn_project_to_basis(tree, cx, cy, cz, U, V, W)
    else:
        # 3D spherical surround ('AROUND') with clumped elevation
        cos_el0 = _gn_rand(tree, -1.0, 1.0, seed_base + 3, idx, user_seed_sock)
        cos_el = _gn_math(tree, "MINIMUM", _gn_math(tree, "MAXIMUM",
                          _gn_math(tree, "ADD", cos_el0, _gn_math(tree, "MULTIPLY", 0.18, _gn_math(tree, "SINE", _gn_math(tree, "MULTIPLY", theta0, 2.0)))),
                          -0.995), 0.995)
        sin_el = _gn_math(tree, "SQRT", _gn_math(tree, "MAXIMUM", _gn_math(tree, "SUBTRACT", 1.0, _gn_math(tree, "MULTIPLY", cos_el, cos_el)), 0.0))
        p_comb = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", r, sin_el), sin_t), p_comb.inputs["X"])
        tree.links.new(_gn_math(tree, "MULTIPLY", r, cos_el), p_comb.inputs["Y"])
        tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", r, sin_el), cos_t), p_comb.inputs["Z"])
        pos_vec = p_comb.outputs["Vector"]

    # Wider heavy-tailed size spread (few larger pieces, many small!)
    s_u = _gn_math(tree, "POWER", _gn_rand(tree, 0.0, 1.0, seed_base + 4, idx, user_seed_sock), size_pow)
    dist_shrink = _gn_math(tree, "SUBTRACT", 1.0, _gn_math(tree, "MULTIPLY", 0.48, u))
    s_b = _gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", dist_shrink, life_env),
                   _gn_math(tree, "ADD", size_far, _gn_math(tree, "MULTIPLY", size_near - size_far, s_u)))
    s_rad = _gn_math(tree, "DIVIDE", s_b, P.VISIBLE)
    pos_vec = _gn_push_off_disc(tree, pos_vec, cam_basis, r_clear_b=r_clear_b, spread_b=spread_b,
                                idx_sock=idx, user_seed_sock=user_seed_sock,
                                seed_salt=seed_base + 5100, piece_radius=s_rad)
    set_p = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(pts.outputs["Points"], set_p.inputs["Geometry"])
    tree.links.new(pos_vec, set_p.inputs["Position"])

    sc_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(s_rad, sc_comb.inputs["X"])
    tree.links.new(s_rad, sc_comb.inputs["Y"])
    tree.links.new(s_rad, sc_comb.inputs["Z"])

    return set_p.outputs["Geometry"], sc_comb.outputs["Vector"], life_env


def shared_escape_gn(animated=False, layout_mode="AROUND"):
    ltag = "相机" if layout_mode == "CAMERA" else "环绕"
    label = f"黑洞 · 逸散粒子 · {'动画' if animated else '静态'}·{ltag} 0.8.5"
    ng = bpy.data.node_groups.get(label)
    if ng and ng.type == "GEOMETRY":
        return ng
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    amt_sock = tree.interface.new_socket(name="数量", in_out="INPUT", socket_type="NodeSocketFloat")
    amt_sock.default_value = P.DEFAULT_ESCAPE_COUNT
    time_sock = tree.interface.new_socket(name="粒子时间", in_out="INPUT", socket_type="NodeSocketFloat")
    time_sock.default_value = P.DEFAULT_PARTICLE_TIME
    vp_sock = tree.interface.new_socket(name="视口预览", in_out="INPUT", socket_type="NodeSocketFloat")
    vp_sock.default_value = 0.0
    seed_sock = tree.interface.new_socket(name="随机种子", in_out="INPUT", socket_type="NodeSocketInt")
    seed_sock.default_value = P.DEFAULT_PARTICLE_SEED
    tree.interface.new_socket(name="参考相机", in_out="INPUT", socket_type="NodeSocketObject")
    tree.interface.new_socket(name="正交相机", in_out="INPUT", socket_type="NodeSocketBool")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")
    amt = _gn_math(tree, "MAXIMUM", gin.outputs["数量"], 0.05)
    t_eff = _gn_effective_time(tree, animated, gin.outputs["粒子时间"])
    useed = gin.outputs["随机种子"]
    cam_basis = _gn_camera_basis(tree, gin.outputs["参考相机"], gin.outputs["正交相机"])

    base_ico = tree.nodes.new("GeometryNodeMeshIcoSphere")
    base_ico.inputs["Radius"].default_value = 1.0
    base_ico.inputs["Subdivisions"].default_value = 2
    base_sm = tree.nodes.new("GeometryNodeSetShadeSmooth")
    base_sm.inputs["Shade Smooth"].default_value = True
    tree.links.new(base_ico.outputs["Mesh"], base_sm.inputs["Geometry"])

    # Branch 1: Escaping mini black holes
    c_holes = _gn_vp_count(tree, _gn_math(tree, "MULTIPLY", amt, 28.0), 0.36, gin.outputs["视口预览"])
    pts_h, sc_h, fade_h = _build_escape_cloud(
        tree, c_holes, r_min=1.15, r_max=2.18, power_r=1.70, seed_base=950,
        size_near=0.112, size_far=0.013, t_eff=t_eff, y_depth=0.55,
        layout_mode=layout_mode, cam_basis=cam_basis, user_seed_sock=useed, size_pow=2.35,
    )
    hole_mat = tree.nodes.new("GeometryNodeSetMaterial")
    hole_mat.inputs["Material"].default_value = shared_escape_hole_material()
    tree.links.new(base_sm.outputs["Geometry"], hole_mat.inputs["Geometry"])

    inst_h = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(pts_h, inst_h.inputs["Points"])
    tree.links.new(hole_mat.outputs["Geometry"], inst_h.inputs["Instance"])
    tree.links.new(sc_h, inst_h.inputs["Scale"])

    idx_h = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]
    store_h = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    store_h.domain = "INSTANCE"
    store_h.data_type = "FLOAT"
    store_h.inputs["Name"].default_value = "bh_inst_rand"
    tree.links.new(inst_h.outputs["Instances"], store_h.inputs["Geometry"])
    tree.links.new(_gn_rand(tree, 0.0, 1.0, 965, idx_h, useed), store_h.inputs["Value"])

    store_hf = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    store_hf.domain = "INSTANCE"
    store_hf.data_type = "FLOAT"
    store_hf.inputs["Name"].default_value = "bh_inst_fade"
    tree.links.new(store_h.outputs["Geometry"], store_hf.inputs["Geometry"])
    tree.links.new(fade_h, store_hf.inputs["Value"])

    # Branch 2: Small glowing dots
    c_dots = _gn_vp_count(tree, _gn_math(tree, "MULTIPLY", amt, 50.0), 0.32, gin.outputs["视口预览"])
    pts_d, sc_d, fade_d = _build_escape_cloud(
        tree, c_dots, r_min=1.13, r_max=2.30, power_r=1.55, seed_base=990,
        size_near=0.102, size_far=0.011, t_eff=t_eff, y_depth=0.68,
        layout_mode=layout_mode, cam_basis=cam_basis, user_seed_sock=useed, size_pow=2.40,
    )
    dot_mat = tree.nodes.new("GeometryNodeSetMaterial")
    dot_mat.inputs["Material"].default_value = shared_escape_dot_material()
    tree.links.new(base_sm.outputs["Geometry"], dot_mat.inputs["Geometry"])

    inst_d = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(pts_d, inst_d.inputs["Points"])
    tree.links.new(dot_mat.outputs["Geometry"], inst_d.inputs["Instance"])
    tree.links.new(sc_d, inst_d.inputs["Scale"])

    idx_d = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]
    store_d = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    store_d.domain = "INSTANCE"
    store_d.data_type = "FLOAT"
    store_d.inputs["Name"].default_value = "bh_inst_rand"
    tree.links.new(inst_d.outputs["Instances"], store_d.inputs["Geometry"])
    tree.links.new(_gn_rand(tree, 0.0, 1.0, 1005, idx_d, useed), store_d.inputs["Value"])

    store_df = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    store_df.domain = "INSTANCE"
    store_df.data_type = "FLOAT"
    store_df.inputs["Name"].default_value = "bh_inst_fade"
    tree.links.new(store_d.outputs["Geometry"], store_df.inputs["Geometry"])
    tree.links.new(fade_d, store_df.inputs["Value"])

    # Branch 3: Large soft glowing orbs (pushed at least 1.18 R out in picture space so they never clutter the disc!)
    c_big = _gn_vp_count(tree, _gn_math(tree, "MULTIPLY", amt, 9.0), 0.44, gin.outputs["视口预览"])
    pts_b, sc_b, fade_b = _build_escape_cloud(
        tree, c_big, r_min=1.18, r_max=2.16, power_r=1.35, seed_base=1040,
        size_near=0.285, size_far=0.095, t_eff=t_eff, y_depth=0.58,
        layout_mode=layout_mode, cam_basis=cam_basis, user_seed_sock=useed, size_pow=1.85,
        r_clear_b=1.18, spread_b=0.28,
    )
    inst_b = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(pts_b, inst_b.inputs["Points"])
    tree.links.new(dot_mat.outputs["Geometry"], inst_b.inputs["Instance"])
    tree.links.new(sc_b, inst_b.inputs["Scale"])

    idx_b = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]
    store_b = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    store_b.domain = "INSTANCE"
    store_b.data_type = "FLOAT"
    store_b.inputs["Name"].default_value = "bh_inst_rand"
    tree.links.new(inst_b.outputs["Instances"], store_b.inputs["Geometry"])
    tree.links.new(_gn_rand(tree, 0.0, 1.0, 1055, idx_b, useed), store_b.inputs["Value"])

    store_bf = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    store_bf.domain = "INSTANCE"
    store_bf.data_type = "FLOAT"
    store_bf.inputs["Name"].default_value = "bh_inst_fade"
    tree.links.new(store_b.outputs["Geometry"], store_bf.inputs["Geometry"])
    tree.links.new(fade_b, store_bf.inputs["Value"])

    join = tree.nodes.new("GeometryNodeJoinGeometry")
    tree.links.new(store_hf.outputs["Geometry"], join.inputs["Geometry"])
    tree.links.new(store_df.outputs["Geometry"], join.inputs["Geometry"])
    tree.links.new(store_bf.outputs["Geometry"], join.inputs["Geometry"])
    tree.links.new(join.outputs["Geometry"], gout.inputs["Geometry"])
    return tree


def create_escape_particles(context, sphere, collection=None):
    mesh = _dummy_mesh("黑洞 · 逸散粒子占位")
    obj = bpy.data.objects.new("黑洞 · 逸散粒子", mesh)
    (collection or context.collection).objects.link(obj)
    obj.parent = sphere
    obj[P.ROLE] = "escape"
    obj.hide_select = True
    obj.visible_diffuse = obj.visible_shadow = obj.visible_volume_scatter = False

    mod = obj.modifiers.new("逸散粒子", "NODES")
    ng = shared_escape_gn(animated=False, layout_mode=P.DEFAULT_PARTICLE_LAYOUT)
    mod.node_group = ng
    amt_id = next(s.identifier for s in ng.interface.items_tree if s.in_out == "INPUT" and s.name == "数量")
    mod[amt_id] = P.DEFAULT_ESCAPE_COUNT

    obj[P.BRIGHT] = float(sphere[P.BRIGHT])
    obj[P.SCHEME_ATTR] = P.SCHEME_TO_INDEX.get(getattr(sphere, "bh_color_scheme", "SPECTRAL"), 0.0)
    obj[P.MAIN_COL_ATTR] = (*effective_main_color(sphere), 1.0)
    obj[P.GLOW_COL_ATTR] = (*effective_glow_color(sphere), 1.0)
    obj[P.INNER_COL_ATTR] = (*tuple(getattr(sphere, "bh_inner_color", (0.14, 0.04, 0.30))), 1.0)
    S.drive(obj, f'["{P.BRIGHT}"]', sphere, "v", v=f'["{P.BRIGHT}"]')
    return obj


# ---------------------------------------------------------------------------
# 5. Outline-Mode Live Minkowski-SDF Halo Shell & Shape-Shaped Haze (0.8.0)
# ---------------------------------------------------------------------------

def _gn_smoothstep(tree, x, lo, hi):
    t = _gn_math(tree, "DIVIDE", _gn_math(tree, "SUBTRACT", x, lo), max(hi - lo, 1e-5))
    t = _gn_math(tree, "MINIMUM", _gn_math(tree, "MAXIMUM", t, 0.0), 1.0)
    tt = _gn_math(tree, "MULTIPLY", t, t)
    return _gn_math(tree, "MULTIPLY", tt, _gn_math(tree, "SUBTRACT", 3.0, _gn_math(tree, "MULTIPLY", 2.0, t)))


def shared_outline_halo_gn():
    """Live uniform-mesh smooth Minkowski-SDF offset shell (0.8.0):
    Adaptivity=0 + Position Blur(8) + Smoothed Normal Attribute (bh_smooth_n, Blur 10)
    + Convexity / Outer-Silhouette Mask (bh_convex) so outer rings stay glass-smooth and inner holes stay dark."""
    label = "黑洞 · 轮廓光环壳 · 几何 0.8.17"
    ng = bpy.data.node_groups.get(label)
    if ng and ng.type == "GEOMETRY":
        return ng

    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree[P.VIEWPORT_GEOMETRY] = True
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket(name="目标物体", in_out="INPUT", socket_type="NodeSocketObject")
    off_s = tree.interface.new_socket(name="外扩距离", in_out="INPUT", socket_type="NodeSocketFloat")
    off_s.default_value = 0.40
    vox_s = tree.interface.new_socket(name="体素精度", in_out="INPUT", socket_type="NodeSocketFloat")
    vox_s.default_value = 32.0
    tree.interface.new_socket(name="轻量视口", in_out="INPUT", socket_type="NodeSocketFloat")
    rad_s = tree.interface.new_socket(name="特征半径", in_out="INPUT", socket_type="NodeSocketFloat")
    rad_s.default_value = 0.80
    ctr_s = tree.interface.new_socket(name="包围中心", in_out="INPUT", socket_type="NodeSocketVector")
    ctr_s.default_value = (0.0, 0.0, 0.0)
    tree.interface.new_socket(name="材质", in_out="INPUT", socket_type="NodeSocketMaterial")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")

    oi = tree.nodes.new("GeometryNodeObjectInfo")
    oi.transform_space = "RELATIVE"
    tree.links.new(gin.outputs["目标物体"], oi.inputs["Object"])

    ri = tree.nodes.new("GeometryNodeRealizeInstances")
    tree.links.new(oi.outputs["Geometry"], ri.inputs["Geometry"])

    # Uniformly resample input surface so even an 8-vert Cube or 3D Text gets even surface points
    m2v0 = tree.nodes.new("GeometryNodeMeshToVolume")
    m2v0.resolution_mode = "VOXEL_AMOUNT"
    m2v0.inputs["Voxel Amount"].default_value = 26.0
    tree.links.new(ri.outputs["Geometry"], m2v0.inputs["Mesh"])

    v2m0 = tree.nodes.new("GeometryNodeVolumeToMesh")
    v2m0.inputs["Threshold"].default_value = 0.10
    v2m0.inputs["Adaptivity"].default_value = 0.0
    tree.links.new(m2v0.outputs["Volume"], v2m0.inputs["Volume"])

    # Join resampled + original mesh so zero-thickness surfaces also survive cleanly
    join_src = tree.nodes.new("GeometryNodeJoinGeometry")
    tree.links.new(v2m0.outputs["Mesh"], join_src.inputs["Geometry"])
    tree.links.new(ri.outputs["Geometry"], join_src.inputs["Geometry"])

    m2p = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(join_src.outputs["Geometry"], m2p.inputs["Mesh"])

    # Minkowski dilation: union of spheres of exact Radius = 外扩距离 -> watertight uniform quad shell!
    p2v = tree.nodes.new("GeometryNodePointsToVolume")
    p2v.resolution_mode = "VOXEL_AMOUNT"
    tree.links.new(m2p.outputs["Points"], p2v.inputs["Points"])
    light = _gn_math(tree, "MULTIPLY", tree.nodes.new("GeometryNodeIsViewport").outputs[0], gin.outputs["轻量视口"])
    resolution = _gn_math(tree, "MULTIPLY", gin.outputs["体素精度"], _gn_math(tree, "ADD", 1.0, _gn_math(tree, "MULTIPLY", light, -0.30)))
    tree.links.new(resolution, p2v.inputs["Voxel Amount"])
    tree.links.new(_gn_math(tree, "MAXIMUM", gin.outputs["外扩距离"], 0.02), p2v.inputs["Radius"])

    # Adaptivity = 0.0 eliminates long stretched adaptive triangles that caused normal wobble!
    v2m = tree.nodes.new("GeometryNodeVolumeToMesh")
    v2m.inputs["Threshold"].default_value = 0.12
    v2m.inputs["Adaptivity"].default_value = 0.0
    tree.links.new(p2v.outputs["Volume"], v2m.inputs["Volume"])

    sm = tree.nodes.new("GeometryNodeSetShadeSmooth")
    sm.inputs["Shade Smooth"].default_value = True
    tree.links.new(v2m.outputs["Mesh"], sm.inputs["Geometry"])

    pos = tree.nodes.new("GeometryNodeInputPosition")
    blur_p = tree.nodes.new("GeometryNodeBlurAttribute")
    blur_p.data_type = "FLOAT_VECTOR"
    blur_p.inputs["Iterations"].default_value = 8
    blur_p.inputs["Weight"].default_value = 0.85
    tree.links.new(pos.outputs["Position"], blur_p.inputs["Value"])

    sp = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(sm.outputs["Geometry"], sp.inputs["Geometry"])
    tree.links.new(blur_p.outputs["Value"], sp.inputs["Position"])

    # Store heavily smoothed vertex normal (bh_smooth_n) so facing-ratio bands & concentric rings stay silky smooth!
    nrm_in = tree.nodes.new("GeometryNodeInputNormal")
    blur_n = tree.nodes.new("GeometryNodeBlurAttribute")
    blur_n.data_type = "FLOAT_VECTOR"
    blur_n.inputs["Iterations"].default_value = 10
    blur_n.inputs["Weight"].default_value = 0.88
    tree.links.new(nrm_in.outputs["Normal"], blur_n.inputs["Value"])
    n_smooth = _gn_vec(tree, "NORMALIZE", blur_n.outputs["Value"])

    st_n = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    st_n.domain = "POINT"
    st_n.data_type = "FLOAT_VECTOR"
    st_n.inputs["Name"].default_value = P.SMOOTH_NORMAL_ATTR
    tree.links.new(sp.outputs["Geometry"], st_n.inputs["Geometry"])
    tree.links.new(n_smooth, st_n.inputs["Value"])

    # Store static convexity / outer-silhouette mask (bh_convex) so concave pockets & Torus inner hole stay dark!
    blur_w = tree.nodes.new("GeometryNodeBlurAttribute")
    blur_w.data_type = "FLOAT_VECTOR"
    blur_w.inputs["Iterations"].default_value = 14
    blur_w.inputs["Weight"].default_value = 0.88
    tree.links.new(pos.outputs["Position"], blur_w.inputs["Value"])
    dp = _gn_vec(tree, "SUBTRACT", pos.outputs["Position"], blur_w.outputs["Value"])
    curv = _gn_math(tree, "DIVIDE", _gn_vec(tree, "DOT_PRODUCT", dp, n_smooth),
                    _gn_math(tree, "MAXIMUM", gin.outputs["特征半径"], 0.05))
    c_lap = _gn_smoothstep(tree, curv, 0.020, 0.046)

    r_vec = _gn_vec(tree, "NORMALIZE", _gn_vec(tree, "SUBTRACT", pos.outputs["Position"], gin.outputs["包围中心"]))
    rdot = _gn_vec(tree, "DOT_PRODUCT", n_smooth, r_vec)
    c_out = _gn_smoothstep(tree, rdot, 0.05, 0.35)
    convex = _gn_math(tree, "MULTIPLY", c_lap, c_out)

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


def _sync_gn_vec(child, sock_name, vec):
    changed = False
    v3 = (float(vec[0]), float(vec[1]), float(vec[2]))
    for mod in child.modifiers:
        if mod.type == "NODES" and mod.node_group:
            sid = _gn_socket_id(mod, sock_name)
            if sid is not None:
                cur = mod.get(sid)
                if cur is None or any(abs(float(a) - float(b)) > 1e-4 for a, b in zip(cur, v3)):
                    mod[sid] = v3
                    changed = True
    return changed


def _set_gn_material(child, sock_name, mat):
    changed = False
    for mod in child.modifiers:
        if mod.type == "NODES" and mod.node_group:
            sid = _gn_socket_id(mod, sock_name)
            if sid is not None and mod.get(sid) != mat:
                mod[sid] = mat
                changed = True
    return changed


def _set_gn_object(child, sock_name, target_obj):
    changed = False
    for mod in child.modifiers:
        if mod.type == "NODES" and mod.node_group:
            sid = _gn_socket_id(mod, sock_name)
            if sid is not None and mod.get(sid) != target_obj:
                mod[sid] = target_obj
                changed = True
    return changed


def create_outline_halo(context, target_obj, collection=None, node_group_override=None):
    """Create the live smooth outer halo shell helper for an outline-mode object (or analytic merge group)."""
    mesh = _dummy_mesh("黑洞 · 轮廓光环壳占位")
    obj = bpy.data.objects.new(f"黑洞 · 轮廓光环壳 · {target_obj.name}", mesh)
    (collection or context.collection).objects.link(obj)
    obj.parent = target_obj
    obj[P.ROLE] = "outline_halo"
    obj.hide_select = True
    # Ray visibility: camera, glossy & transmission ON; diffuse, shadow & volume OFF!
    obj.visible_camera = True
    obj.visible_glossy = True
    obj.visible_transmission = True
    obj.visible_diffuse = False
    obj.visible_shadow = False
    obj.visible_volume_scatter = False

    mod = obj.modifiers.new("轮廓光环壳", "NODES")
    ng = node_group_override if node_group_override is not None else shared_outline_halo_gn()
    mod.node_group = ng
    char_r = float(target_obj.get(P.OUTLINE_SIZE_ATTR, 0.8))
    ctr = tuple(target_obj.get(P.OUTLINE_CENTER_ATTR, (0.0, 0.0, 0.0)))
    if node_group_override is None:
        _set_gn_object(obj, "目标物体", target_obj)
        _sync_gn_float(obj, "体素精度", 32.0)
        _sync_gn_float(obj, "特征半径", char_r)
        _sync_gn_vec(obj, "包围中心", ctr)
    _sync_gn_float(obj, "外扩距离", char_r * 0.42)
    obj[P.BRIGHT] = float(target_obj.get(P.BRIGHT, 1.0))
    obj[P.RING_ANGLE] = float(target_obj.get(P.RING_ANGLE, P.DEFAULT_RING_ANGLE))
    obj[P.RING_THICKNESS] = float(target_obj.get(P.RING_THICKNESS, 1.0))
    obj[P.GRAVITY] = float(target_obj.get(P.GRAVITY, 0.0))
    S.drive(obj, f'["{P.BRIGHT}"]', target_obj, "v", v=f'["{P.BRIGHT}"]')
    S.drive(obj, f'["{P.RING_ANGLE}"]', target_obj, "a", a=f'["{P.RING_ANGLE}"]')
    S.drive(obj, f'["{P.RING_THICKNESS}"]', target_obj, "t", t=f'["{P.RING_THICKNESS}"]')
    S.drive(obj, f'["{P.GRAVITY}"]', target_obj, "g", g=f'["{P.GRAVITY}"]')
    return obj


def create_outline_haze(context, target_obj, char_r, ctr, collection=None):
    """Create a shape-following low-poly volumetric fog shell for an outline-mode object."""
    mesh = _dummy_mesh("黑洞 · 轮廓体积雾占位")
    obj = bpy.data.objects.new(f"黑洞 · 体积雾 · {target_obj.name}", mesh)
    (collection or context.collection).objects.link(obj)
    obj.parent = target_obj
    # Scale into normalized sphere-haze units (1/VISIBLE = char_r) so shared_haze_material scales cleanly!
    sc_val = max(char_r * P.VISIBLE, 0.05)
    obj.location = ctr
    obj.scale = (sc_val, sc_val, sc_val)
    obj[P.ROLE] = "haze"
    obj.hide_select = True
    obj.visible_diffuse = obj.visible_shadow = obj.visible_glossy = obj.visible_transmission = False
    obj.visible_volume_scatter = False
    obj.display_type = "WIRE"

    mod = obj.modifiers.new("轮廓体积雾", "NODES")
    ng = shared_outline_halo_gn()
    mod.node_group = ng
    _set_gn_object(obj, "目标物体", target_obj)
    _sync_gn_float(obj, "外扩距离", 0.58 / P.VISIBLE)
    _sync_gn_float(obj, "体素精度", 20.0)

    haze_mat = shared_haze_material()
    _set_gn_material(obj, "材质", haze_mat)
    obj.data.materials.append(haze_mat)
    obj[P.GLOW_COL_ATTR] = (*effective_glow_color(target_obj), 1.0)
    obj[P.BRIGHT] = float(target_obj.get(P.BRIGHT, 1.0))
    obj[P.RING_ANGLE] = float(target_obj.get(P.RING_ANGLE, P.DEFAULT_RING_ANGLE))
    S.drive(obj, f'["{P.BRIGHT}"]', target_obj, "v", v=f'["{P.BRIGHT}"]')
    S.drive(obj, f'["{P.RING_ANGLE}"]', target_obj, "a", a=f'["{P.RING_ANGLE}"]')
    return obj


def sync_outline_sampling_values(target_obj, halo=None):
    if not target_obj.get(P.MERGE_GROUP_TAG):
        return
    if halo is None:
        halo = next((c for c in target_obj.children if c.get(P.ROLE) == "outline_halo"), None)
        if halo is None:
            return
    strength = getattr(target_obj, P.STAR_POINTS)
    if halo.get(P.STAR_POINTS) != strength:
        halo[P.STAR_POINTS] = strength
        halo.update_tag()


def sync_outline_halo(target_obj, gravity_on=False):
    """Sync the outer halo shell helper's geometry offset, visibility, shader attributes & material."""
    halo = next((c for c in target_obj.children if c.get(P.ROLE) == "outline_halo"), None)
    if halo is None:
        return
    low = target_obj.bh_viewport_preview
    sync_outline_sampling_values(target_obj, halo)
    style_id = getattr(target_obj, "bh_ring_style", "SPLIT")
    filament_strength = float(getattr(target_obj, "bh_filaments", 0.0))
    filament_reach = float(getattr(target_obj, "bh_filament_reach", P.DEFAULT_FILAMENT_REACH))
    merge_count = int(halo.get(P.MERGE_FIELD, 0))
    enabled = (style_id != "THIN_EDGE" or filament_strength > 0.0
               or (merge_count and getattr(target_obj, P.STAR_POINTS) > 0.0))
    if target_obj.get(P.MERGE_GROUP_TAG):
        enabled = enabled and target_obj.bh_merge_enabled and target_obj.bh_merge_amount > 0.0
    dirty = _set_fx_enabled(halo, enabled)
    if not enabled:
        if dirty:
            halo.update_tag()
        return

    char_r = max(float(target_obj.get(P.OUTLINE_SIZE_ATTR, 0.8)), 0.05)
    thick = max(0.25, min(2.2, float(target_obj.get(P.RING_THICKNESS, 1.0))))
    reach_map = {
        "SPLIT": 0.42,
        "MULTI_RING": 0.46,
        "ACCRETION": 0.50,
        "CONCENTRIC": 0.68,
        "LAYERED": 0.72,
    }
    offset_val = char_r * reach_map.get(style_id, 0.44) * (thick ** 0.55)
    ctr = tuple(target_obj.get(P.OUTLINE_CENTER_ATTR, (0.0, 0.0, 0.0)))
    if target_obj.get(P.MERGE_GROUP_TAG):
        if merge_count:
            span = {"ACCRETION": 0.68, "MULTI_RING": 0.60, "LAYERED": 1.06, "CONCENTRIC": 1.06}
            reach = max(1.0, filament_reach) if filament_strength > 0.0 else 1.0
            offset_val = char_r * (span.get(style_id, 0.52) * 1.50 * reach + 0.04)
            merge_span = tuple(target_obj.get(P.MERGE_SPAN, (0.0, 0.0, 0.0)))
            if not _vec_close(halo.get(P.MERGE_SPAN), merge_span):
                halo[P.MERGE_SPAN] = merge_span
                dirty = True
        dirty |= _sync_gn_float(halo, "融合程度", float(getattr(target_obj, "bh_merge_amount", 0.45)))
        dirty |= _sync_gn_float(halo, "外扩距离", round(offset_val, 4))
    else:
        geometry = next((mod for mod in halo.modifiers if mod.type == "NODES" and mod.name != P.VIEWPORT_MODIFIER), None)
        if geometry is not None and (not geometry.node_group or not geometry.node_group.get(P.VIEWPORT_GEOMETRY)):
            geometry.node_group = shared_outline_halo_gn()
            dirty = True
        dirty |= _set_gn_object(halo, "目标物体", target_obj)
        dirty |= _sync_gn_float(halo, "外扩距离", round(offset_val, 4))
        dirty |= _sync_gn_float(halo, "体素精度", 32.0)
        dirty |= _sync_gn_float(halo, "特征半径", char_r)
        dirty |= _sync_gn_vec(halo, "包围中心", ctr)
    dirty |= _sync_gn_float(halo, "轻量视口", float(low))

    # Sync object attributes read by build_outline_halo_shader
    attr_pairs = [
        (P.BRIGHT, float(target_obj.get(P.BRIGHT, 1.0))),
        (P.RING_ANGLE, float(target_obj.get(P.RING_ANGLE, P.DEFAULT_RING_ANGLE))),
        (P.RING_THICKNESS, float(target_obj.get(P.RING_THICKNESS, 1.0))),
        (P.GRAVITY, float(target_obj.get(P.GRAVITY, 0.0))),
        (P.OUTLINE_SIZE_ATTR, char_r),
        (P.OUTLINE_CENTER_ATTR, tuple(target_obj.get(P.OUTLINE_CENTER_ATTR, (0.0, 0.0, 0.0)))),
        (P.MAIN_COL_ATTR, tuple(target_obj.get(P.MAIN_COL_ATTR, (1.0, 0.45, 0.80, 1.0)))),
        (P.GLOW_COL_ATTR, tuple(target_obj.get(P.GLOW_COL_ATTR, (1.0, 0.12, 0.56, 1.0)))),
        (P.INNER_COL_ATTR, tuple(target_obj.get(P.INNER_COL_ATTR, (0.48, 0.18, 0.34, 1.0)))),
        (P.ARC_GAP_LEN_ATTR, float(target_obj.get(P.ARC_GAP_LEN_ATTR, 0.0))),
        (P.ARC_GAP_POS_ATTR, float(target_obj.get(P.ARC_GAP_POS_ATTR, P.DEFAULT_ARC_GAP_POS))),
        (P.RAINBOW_RIM_ATTR, float(target_obj.get(P.RAINBOW_RIM_ATTR, 0.0))),
        (P.FILAMENT_ATTR, filament_strength),
        (P.FILAMENT_REACH_ATTR, filament_reach),
        (P.VAR_A_ATTR, tuple(target_obj.get(P.VAR_A_ATTR, (0.0, 1.0, 0.0)))),
        (P.VAR_B_ATTR, tuple(target_obj.get(P.VAR_B_ATTR, (0.0, 0.0, 0.0)))),
        (P.VAR_C_ATTR, tuple(target_obj.get(P.VAR_C_ATTR, (0.0, 0.0, 0.0)))),
        (P.VAR_D_ATTR, tuple(target_obj.get(P.VAR_D_ATTR, (0.0, 1.0, 1.0)))),
        (P.VAR_E_ATTR, tuple(target_obj.get(P.VAR_E_ATTR, (0.0, 0.0, 0.0)))),
    ]
    for k, val in attr_pairs:
        cur = halo.get(k)
        if isinstance(val, tuple):
            if not _vec_close(cur, val):
                halo[k] = val
                dirty = True
        else:
            if cur is None or abs(float(cur) - float(val)) > 1e-5:
                halo[k] = val
                dirty = True

    material_settings = dict(
        style_id=style_id,
        scheme_mode=getattr(target_obj, "bh_color_scheme", "SPECTRAL"),
        split_arcs=bool(getattr(target_obj, "bh_split_arcs", False)),
        arc_gap_on=(float(getattr(target_obj, "bh_arc_gap_len", 0.0)) > 1e-4),
        gravity_on=bool(gravity_on),
        rainbow_on=(float(getattr(target_obj, "bh_rainbow_rim", 0.0)) > 1e-4),
        filament_on=filament_strength > 0.0,
        merge_count=merge_count,
    )
    mat = S.shared_outline_halo_material(**material_settings)
    preview = (S.shared_outline_halo_material(**material_settings, preview=True),) if low else ()
    sync_viewport_materials(halo, preview)
    dirty |= _set_gn_material(halo, "材质", mat)
    if halo.data:
        if len(halo.data.materials) == 0:
            halo.data.materials.append(mat)
            dirty = True
        elif halo.data.materials[0] != mat:
            halo.data.materials[0] = mat
            dirty = True
    if dirty:
        halo.update_tag()
