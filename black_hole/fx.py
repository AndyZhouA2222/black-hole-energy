"""Optional static FX child objects for 黑洞能源 0.7.0: 体积雾, 闪光微尘, 碎石."""
import math
import bmesh
import bpy
from . import presets as P
from . import shaders as S


def _sphere_mesh(name, radius, u_seg=48, v_seg=24):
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


def _dummy_mesh(name):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
    return mesh


def effective_glow_color(sphere):
    style_id = getattr(sphere, "bh_ring_style", "SPLIT")
    if getattr(sphere, "bh_color_scheme", "SPECTRAL") == "CUSTOM":
        return tuple(sphere.bh_glow_color)
    return P.STYLE_SPECTRAL_GLOW.get(style_id, (1.0, 0.38, 0.76))


def effective_main_color(sphere):
    if getattr(sphere, "bh_color_scheme", "SPECTRAL") == "CUSTOM":
        return tuple(sphere.bh_main_color)
    return (1.0, 0.92, 0.98)


# ---------------------------------------------------------------------------
# 1. 体积雾 (short-range volumetric wisps leaking asymmetrically from the hole)
# ---------------------------------------------------------------------------

def shared_haze_material():
    label = "黑洞 · 体积雾 0.7.0"
    original = bpy.data.materials.get(label)
    if original and original.library is None and original.get(P.MATERIAL_TAG) == "haze":
        return original
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_TAG) == "haze":
            return mat

    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "haze"
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    g = S.Graph(tree)
    m, v = g.scalar, g.vector

    # Object coordinates scaled to dark-disc b units (radius ~ 2.35).
    obj_co = g.node("ShaderNodeTexCoord", "局部坐标").outputs["Object"]
    p = v("SCALE", obj_co, P.VISIBLE)
    r = v("LENGTH", p)

    # Rotate plume direction to follow RING_ANGLE in the XZ plane (0 deg = +Z, clockwise toward +X).
    phi = m("MULTIPLY", g.attribute(P.RING_ANGLE), math.pi / 180.0)
    px_py_pz = g.node("ShaderNodeSeparateXYZ", "坐标分量", [(0, p)])
    px, py, pz = px_py_pz.outputs["X"], px_py_pz.outputs["Y"], px_py_pz.outputs["Z"]
    tx, tz = m("SINE", phi), m("COSINE", phi)
    # Dot with plume axis -> asymmetric leaking wisp drift toward RING_ANGLE side.
    along = m("ADD", m("MULTIPLY", px, tx), m("MULTIPLY", pz, tz))
    perp = m("SUBTRACT", m("MULTIPLY", px, tz), m("MULTIPLY", pz, tx))

    # Shifted plume centre so wisps trail generously toward the RING_ANGLE side (ref_violet_vitrine).
    p_shift = g.node("ShaderNodeCombineXYZ", "偏移雾团", [
        ("X", m("MULTIPLY", m("SUBTRACT", along, .42), .72)),
        ("Y", m("MULTIPLY", py, 1.15)),
        ("Z", m("MULTIPLY", perp, .95)),
    ]).outputs["Vector"]
    r_plume = v("LENGTH", p_shift)

    # Swirled 3D noise for delicate leaking volumetric wisps (not a uniform fuzzy ball).
    swirl_ang = m("MULTIPLY", m("DIVIDE", 1.2, m("MAXIMUM", r, .75)), 1.0)
    p_curl = g.node("ShaderNodeVectorRotate", "雾缕微旋",
                    [("Vector", p), ("Axis", (0.0, 1.0, 0.0)), ("Angle", swirl_ang)],
                    rotation_type="AXIS_ANGLE").outputs["Vector"]
    n_coarse = g.node("ShaderNodeTexNoise", "雾缕主形",
                      [("Vector", p_curl), ("Scale", 1.35), ("Detail", 4.5), ("Roughness", .62), ("Distortion", .85)],
                      noise_dimensions="3D").outputs["Fac"]
    n_fine = g.node("ShaderNodeTexNoise", "细雾丝",
                    [("Vector", p_curl), ("Scale", 3.1), ("Detail", 3.5), ("Roughness", .55)],
                    noise_dimensions="3D").outputs["Fac"]
    wisp_raw = m("ADD", m("MULTIPLY", n_coarse, .72), m("MULTIPLY", n_fine, .28))
    wisps = g.ramp(wisp_raw, [(.34, 0.0), (.54, .28), (.72, .85), (.88, 1.0)], "雾缕对比")

    # Radial envelope: empty inside black core (r < 0.88), peaks near rim & plume, strictly 0 before r=2.30.
    inner_cut = g.ramp_range(r, 0.84, 1.08, [(0.84, 0.0), (1.08, 1.0)], "暗核清空")
    outer_cut = g.ramp_range(r, 1.65, 2.30, [(1.65, 1.0), (2.05, .32), (2.30, 0.0)], "外边界归零")
    plume_env = g.ramp_range(r_plume, 0.40, 1.85, [(0.40, 1.0), (1.05, .62), (1.50, .18), (1.85, 0.0)], "侧向逸散")
    side_bias = m("ADD", .45, m("MULTIPLY", .75, g.clamp01(m("ADD", m("DIVIDE", along, m("MAXIMUM", r, .5)), .35))))

    field = m("MULTIPLY", m("MULTIPLY", inner_cut, outer_cut), m("MULTIPLY", m("MULTIPLY", plume_env, side_bias), wisps))

    glow_col = g.attribute(P.GLOW_COL_ATTR, "Color")
    bright = g.attribute(P.BRIGHT)
    em_strength = m("MULTIPLY", m("MULTIPLY", field, 1.65), bright)
    # Light scattering + glowing emission volume (fast on CPU, zero world mutation).
    vol = g.node("ShaderNodeVolumePrincipled", "体积雾着色", [
        ("Color", glow_col),
        ("Density", m("MULTIPLY", field, .14)),
        ("Anisotropy", .35),
        ("Emission Strength", em_strength),
        ("Emission Color", glow_col),
    ]).outputs["Volume"]

    out = g.node("ShaderNodeOutputMaterial", "输出", [("Volume", vol)])
    out.target = "CYCLES"
    return mat


def create_haze(context, sphere):
    mesh = _sphere_mesh("黑洞 · 体积雾网格", 2.35 / P.VISIBLE, u_seg=48, v_seg=24)
    obj = bpy.data.objects.new("黑洞 · 体积雾", mesh)
    context.collection.objects.link(obj)
    obj.parent = sphere
    obj[P.ROLE] = "haze"
    obj.display_type = "WIRE"
    obj.hide_select = True
    obj.visible_diffuse = obj.visible_shadow = obj.visible_glossy = obj.visible_transmission = False
    mesh.materials.append(shared_haze_material())
    obj[P.BRIGHT] = float(sphere[P.BRIGHT])
    obj[P.RING_ANGLE] = float(sphere[P.RING_ANGLE])
    obj[P.GLOW_COL_ATTR] = (*effective_glow_color(sphere), 1.0)
    S.drive(obj, f'["{P.BRIGHT}"]', sphere, "v", v=f'["{P.BRIGHT}"]')
    S.drive(obj, f'["{P.RING_ANGLE}"]', sphere, "v", v=f'["{P.RING_ANGLE}"]')
    return obj


# ---------------------------------------------------------------------------
# Helper: Geometry Nodes spiral inflow stream builder (static, fixed seed)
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


def _gn_rand(tree, lo, hi, seed, idx_sock):
    n = tree.nodes.new("FunctionNodeRandomValue")
    n.data_type = "FLOAT"
    n.inputs["Min"].default_value = float(lo)
    n.inputs["Max"].default_value = float(hi)
    n.inputs["Seed"].default_value = int(seed)
    tree.links.new(idx_sock, n.inputs["ID"])
    return n.outputs["Value"]


def _build_spiral_points(tree, count, angle_sock, r_min, r_max, power_r, swirl_turns,
                         y_spread, seed_base, size_min, size_max, elong_z, side_focus=0.68):
    """Build static spiral inflow points converging on the hole, denser near the hole and
    on the RING_ANGLE side, smaller closer to the hole, rotated & elongated along their path."""
    line = tree.nodes.new("GeometryNodeMeshLine")
    line.count_mode = "TOTAL"
    line.mode = "OFFSET"
    line.inputs["Count"].default_value = int(count)
    line.inputs["Offset"].default_value = (0.0, 0.0, 0.0)

    pts = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(line.outputs["Mesh"], pts.inputs["Mesh"])

    idx = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]

    # Radial coordinate u in [0, 1], power-biased so density is higher closer to the hole.
    u_raw = _gn_rand(tree, 0.0, 1.0, seed_base + 1, idx)
    u = _gn_math(tree, "POWER", u_raw, power_r)
    r_b = _gn_math(tree, "ADD", r_min, _gn_math(tree, "MULTIPLY", r_max - r_min, u))
    r = _gn_math(tree, "DIVIDE", r_b, P.VISIBLE)

    # Angular placement: 6 spiral arms, ~side_focus biased toward RING_ANGLE side.
    phi = _gn_math(tree, "MULTIPLY", angle_sock, math.pi / 180.0)
    pick_side = _gn_rand(tree, 0.0, 1.0, seed_base + 2, idx)
    is_focused = _gn_math(tree, "LESS_THAN", pick_side, side_focus)

    # Focused arms: 4 discrete streams fanning around RING_ANGLE (+-72 deg)
    arm_f = _gn_math(tree, "FLOOR", _gn_rand(tree, 0.0, 4.0, seed_base + 3, idx))
    ang_focus = _gn_math(tree, "ADD", phi, _gn_math(tree, "MULTIPLY", _gn_math(tree, "SUBTRACT", arm_f, 1.5), 0.44))
    # Wrap-around arms: 6 streams covering full circle
    arm_w = _gn_math(tree, "FLOOR", _gn_rand(tree, 0.0, 6.0, seed_base + 4, idx))
    ang_wrap = _gn_math(tree, "ADD", phi, _gn_math(tree, "MULTIPLY", arm_w, 2.0 * math.pi / 6.0))
    base_ang = _gn_math(tree, "ADD",
                        _gn_math(tree, "MULTIPLY", ang_focus, is_focused),
                        _gn_math(tree, "MULTIPLY", ang_wrap, _gn_math(tree, "SUBTRACT", 1.0, is_focused)))

    # Tight angular jitter narrower near the hole (converging streams!)
    jit_raw = _gn_rand(tree, -1.0, 1.0, seed_base + 5, idx)
    jit = _gn_math(tree, "MULTIPLY", jit_raw, _gn_math(tree, "ADD", 0.06, _gn_math(tree, "MULTIPLY", u, 0.24)))

    # Spiral twist: angle winds smoothly inward as u -> 0 (converging whirlpool inflow!)
    twist = _gn_math(tree, "MULTIPLY", swirl_turns, _gn_math(tree, "POWER", _gn_math(tree, "SUBTRACT", 1.0, u), 1.35))
    theta = _gn_math(tree, "ADD", _gn_math(tree, "ADD", base_ang, twist), jit)

    # XZ coordinates (0 deg = +Z top, clockwise toward +X right) + 3D funnel thickness along Y
    sin_t = _gn_math(tree, "SINE", theta)
    cos_t = _gn_math(tree, "COSINE", theta)
    px = _gn_math(tree, "MULTIPLY", r, sin_t)
    pz = _gn_math(tree, "MULTIPLY", r, cos_t)
    y_raw = _gn_rand(tree, -1.0, 1.0, seed_base + 6, idx)
    # Bias slightly forward (-Y) so inflow streams are clearly visible around the rim without hiding behind.
    py = _gn_math(tree, "DIVIDE",
                  _gn_math(tree, "SUBTRACT",
                           _gn_math(tree, "MULTIPLY", y_raw, _gn_math(tree, "ADD", 0.14, _gn_math(tree, "MULTIPLY", u, y_spread))),
                           0.16),
                  P.VISIBLE)

    pos_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(px, pos_comb.inputs["X"])
    tree.links.new(py, pos_comb.inputs["Y"])
    tree.links.new(pz, pos_comb.inputs["Z"])

    set_pos = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(pts.outputs["Points"], set_pos.inputs["Geometry"])
    tree.links.new(pos_comb.outputs["Vector"], set_pos.inputs["Position"])

    # Exact spiral inflow tangent vector (pointing inward along the spiral path):
    # dr/du = (r_max - r_min), dtheta/du = -swirl_turns * 1.35 * (1 - u)^0.35
    dr = float(r_max - r_min)
    rdt = _gn_math(tree, "MULTIPLY", r_b,
                   _gn_math(tree, "MULTIPLY", -swirl_turns * 1.35,
                            _gn_math(tree, "POWER", _gn_math(tree, "MAXIMUM", _gn_math(tree, "SUBTRACT", 1.0, u), 0.02), 0.35)))
    # Inward tangent = -(dr * e_r + r*dtheta * e_theta)
    tx = _gn_math(tree, "MULTIPLY", -1.0, _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", dr, sin_t),
                                                               _gn_math(tree, "MULTIPLY", rdt, cos_t)))
    tz = _gn_math(tree, "MULTIPLY", -1.0, _gn_math(tree, "SUBTRACT", _gn_math(tree, "MULTIPLY", dr, cos_t),
                                                                    _gn_math(tree, "MULTIPLY", rdt, sin_t)))
    ty = _gn_math(tree, "MULTIPLY", py, -0.35)
    tan_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(tx, tan_comb.inputs["X"])
    tree.links.new(ty, tan_comb.inputs["Y"])
    tree.links.new(tz, tan_comb.inputs["Z"])

    align_rot = tree.nodes.new("FunctionNodeAlignEulerToVector")
    align_rot.axis = "Z"
    tree.links.new(tan_comb.outputs["Vector"], align_rot.inputs["Vector"])

    # Size: strictly smaller closer to the hole (u -> 0), larger further out (u -> 1), elongated along Z.
    s_rand = _gn_rand(tree, 0.50, 1.50, seed_base + 7, idx)
    s_base = _gn_math(tree, "MULTIPLY", s_rand,
                      _gn_math(tree, "ADD", size_min, _gn_math(tree, "MULTIPLY", size_max - size_min, u)))
    s_base = _gn_math(tree, "DIVIDE", s_base, P.VISIBLE)
    # Stronger elongation closer to the hole (tidal stretching!)
    stretch = _gn_math(tree, "ADD", elong_z, _gn_math(tree, "MULTIPLY", 0.45, _gn_math(tree, "SUBTRACT", 1.0, u)))
    sc_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(_gn_math(tree, "MULTIPLY", s_base, 0.65), sc_comb.inputs["X"])
    tree.links.new(_gn_math(tree, "MULTIPLY", s_base, 0.52), sc_comb.inputs["Y"])
    tree.links.new(_gn_math(tree, "MULTIPLY", s_base, stretch), sc_comb.inputs["Z"])

    return set_pos.outputs["Geometry"], align_rot.outputs["Rotation"], sc_comb.outputs["Vector"]


# ---------------------------------------------------------------------------
# 2. 闪光微尘 (static instanced tiny emissive specks in spiral inflow streams)
# ---------------------------------------------------------------------------

def shared_sparkles_material():
    label = "黑洞 · 闪光微尘材质 0.7.0"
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


def shared_sparkles_gn():
    label = "黑洞 · 闪光微尘 0.7.0"
    ng = bpy.data.node_groups.get(label)
    if ng and ng.type == "GEOMETRY":
        return ng
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ang_sock = tree.interface.new_socket(name="光环角度", in_out="INPUT", socket_type="NodeSocketFloat")
    ang_sock.default_value = P.DEFAULT_RING_ANGLE
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")

    pts, rot, scale = _build_spiral_points(
        tree, count=340, angle_sock=gin.outputs["光环角度"],
        r_min=1.03, r_max=2.40, power_r=1.75, swirl_turns=2.25,
        y_spread=0.52, seed_base=710, size_min=0.0034, size_max=0.0095,
        elong_z=2.1, side_focus=0.74,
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


def create_sparkles(context, sphere):
    mesh = _dummy_mesh("黑洞 · 闪光微尘占位")
    obj = bpy.data.objects.new("黑洞 · 闪光微尘", mesh)
    context.collection.objects.link(obj)
    obj.parent = sphere
    obj[P.ROLE] = "sparkles"
    obj.hide_select = True
    obj.visible_diffuse = obj.visible_shadow = obj.visible_volume_scatter = False

    mod = obj.modifiers.new("闪光微尘", "NODES")
    ng = shared_sparkles_gn()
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
# 3. 碎石 + 碎石材质 (irregular chunks + partly swallowed chunks + fine dust)
# ---------------------------------------------------------------------------

def default_rock_material():
    label = "黑洞 · 默认碎石 0.7.0"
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
    """Build an irregular faceted rock chunk mesh inside Geometry Nodes."""
    ico = tree.nodes.new("GeometryNodeMeshIcoSphere")
    ico.inputs["Radius"].default_value = 1.0
    ico.inputs["Subdivisions"].default_value = 2

    pos = tree.nodes.new("GeometryNodeInputPosition").outputs["Position"]
    norm = tree.nodes.new("GeometryNodeInputNormal").outputs["Normal"]
    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.noise_dimensions = "3D"
    noise.inputs["Scale"].default_value = 1.85
    noise.inputs["Detail"].default_value = 2.0
    tree.links.new(pos, noise.inputs["Vector"])

    disp_amt = _gn_math(tree, "MULTIPLY", _gn_math(tree, "SUBTRACT", noise.outputs["Fac"], 0.44), 0.92)
    vscale = tree.nodes.new("ShaderNodeVectorMath")
    vscale.operation = "SCALE"
    tree.links.new(norm, vscale.inputs[0])
    tree.links.new(disp_amt, vscale.inputs[3])

    set_p = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(ico.outputs["Mesh"], set_p.inputs["Geometry"])
    tree.links.new(vscale.outputs["Vector"], set_p.inputs["Offset"])

    flat = tree.nodes.new("GeometryNodeSetShadeSmooth")
    flat.inputs["Shade Smooth"].default_value = False
    tree.links.new(set_p.outputs["Geometry"], flat.inputs["Geometry"])
    return flat.outputs["Geometry"]


def shared_debris_gn():
    label = "黑洞 · 碎石 0.7.0"
    ng = bpy.data.node_groups.get(label)
    if ng and ng.type == "GEOMETRY":
        return ng
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ang_sock = tree.interface.new_socket(name="光环角度", in_out="INPUT", socket_type="NodeSocketFloat")
    ang_sock.default_value = P.DEFAULT_RING_ANGLE
    mat_sock = tree.interface.new_socket(name="碎石材质", in_out="INPUT", socket_type="NodeSocketMaterial")
    mat_sock.default_value = default_rock_material()
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")

    rock_mesh = _rock_chunk_proto(tree)

    # Branch A1: 68 angular irregular rock chunks pulled in along spiral inflow streams.
    pts_a, rot_a, sc_a = _build_spiral_points(
        tree, count=68, angle_sock=gin.outputs["光环角度"],
        r_min=1.08, r_max=2.30, power_r=1.70, swirl_turns=2.10,
        y_spread=0.45, seed_base=810, size_min=0.020, size_max=0.072,
        elong_z=1.18, side_focus=0.72,
    )
    inst_a = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(pts_a, inst_a.inputs["Points"])
    tree.links.new(rock_mesh, inst_a.inputs["Instance"])
    tree.links.new(rot_a, inst_a.inputs["Rotation"])
    tree.links.new(sc_a, inst_a.inputs["Scale"])

    # Branch A2: 10 partly-swallowed rock chunks straddling the black disc boundary (r ~ 1.00..1.10, y ~ -0.06).
    # Because CONTACT_B = 1.13 protrudes in front of y=0, the inner part of each chunk is cleanly cut/swallowed!
    line_s = tree.nodes.new("GeometryNodeMeshLine")
    line_s.count_mode = "TOTAL"
    line_s.mode = "OFFSET"
    line_s.inputs["Count"].default_value = 10
    line_s.inputs["Offset"].default_value = (0.0, 0.0, 0.0)
    pts_s = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(line_s.outputs["Mesh"], pts_s.inputs["Mesh"])
    idx_s = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]
    phi_s = _gn_math(tree, "MULTIPLY", gin.outputs["光环角度"], math.pi / 180.0)
    ang_s = _gn_math(tree, "ADD", phi_s, _gn_rand(tree, -1.55, 1.55, 860, idx_s))
    rad_s = _gn_math(tree, "DIVIDE", _gn_rand(tree, 1.01, 1.11, 861, idx_s), P.VISIBLE)
    sx = _gn_math(tree, "MULTIPLY", rad_s, _gn_math(tree, "SINE", ang_s))
    sz = _gn_math(tree, "MULTIPLY", rad_s, _gn_math(tree, "COSINE", ang_s))
    sy = _gn_math(tree, "DIVIDE", _gn_rand(tree, -0.08, 0.04, 862, idx_s), P.VISIBLE)
    p_s = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(sx, p_s.inputs["X"])
    tree.links.new(sy, p_s.inputs["Y"])
    tree.links.new(sz, p_s.inputs["Z"])
    set_s = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(pts_s.outputs["Points"], set_s.inputs["Geometry"])
    tree.links.new(p_s.outputs["Vector"], set_s.inputs["Position"])

    inv_v = tree.nodes.new("ShaderNodeVectorMath")
    inv_v.operation = "SCALE"
    inv_v.inputs[3].default_value = -1.0
    tree.links.new(p_s.outputs["Vector"], inv_v.inputs[0])
    rot_s = tree.nodes.new("FunctionNodeAlignEulerToVector")
    rot_s.axis = "Z"
    tree.links.new(inv_v.outputs["Vector"], rot_s.inputs["Vector"])

    sz_s = _gn_math(tree, "DIVIDE", _gn_rand(tree, 0.062, 0.115, 863, idx_s), P.VISIBLE)
    sc_s = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(_gn_math(tree, "MULTIPLY", sz_s, 0.72), sc_s.inputs["X"])
    tree.links.new(_gn_math(tree, "MULTIPLY", sz_s, 0.58), sc_s.inputs["Y"])
    tree.links.new(_gn_math(tree, "MULTIPLY", sz_s, 1.45), sc_s.inputs["Z"])

    inst_s = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(set_s.outputs["Geometry"], inst_s.inputs["Points"])
    tree.links.new(rock_mesh, inst_s.inputs["Instance"])
    tree.links.new(rot_s.outputs["Rotation"], inst_s.inputs["Rotation"])
    tree.links.new(sc_s.outputs["Vector"], inst_s.inputs["Scale"])

    # Branch B: 360 fine non-glowing dust specks along the spiral inflow streams.
    pts_d, rot_d, sc_d = _build_spiral_points(
        tree, count=360, angle_sock=gin.outputs["光环角度"],
        r_min=1.03, r_max=2.36, power_r=1.80, swirl_turns=2.25,
        y_spread=0.50, seed_base=910, size_min=0.0045, size_max=0.012,
        elong_z=2.3, side_focus=0.74,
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


def create_debris(context, sphere):
    mesh = _dummy_mesh("黑洞 · 碎石占位")
    obj = bpy.data.objects.new("黑洞 · 碎石", mesh)
    context.collection.objects.link(obj)
    obj.parent = sphere
    obj[P.ROLE] = "debris"
    obj.hide_select = True
    # Diffuse & camera visible so 照亮周围 lights the chunks & dust cleanly.
    obj.visible_shadow = False

    mod = obj.modifiers.new("碎石与粉尘", "NODES")
    ng = shared_debris_gn()
    mod.node_group = ng
    ang_id = next(s.identifier for s in ng.interface.items_tree if s.in_out == "INPUT" and s.name == "光环角度")
    mat_id = next(s.identifier for s in ng.interface.items_tree if s.in_out == "INPUT" and s.name == "碎石材质")
    mod[ang_id] = float(sphere[P.RING_ANGLE])
    mod[mat_id] = default_rock_material()
    S.drive(mod, f'["{ang_id}"]', sphere, "a", a=f'["{P.RING_ANGLE}"]')
    return obj


def _debris_mat_socket_id(mod):
    ng = mod.node_group
    if not ng:
        return None
    for s in ng.interface.items_tree:
        if s.in_out == "INPUT" and s.name == "碎石材质":
            return s.identifier
    return None


def sync_debris_material(sphere):
    """Apply picked 碎石材质, or fall back automatically to default grey rock if None/deleted."""
    picked = getattr(sphere, "bh_debris_material", None)
    if picked is not None and picked.name not in bpy.data.materials:
        picked = None
    mat = picked if picked is not None else default_rock_material()
    for child in sphere.children:
        if child.get(P.ROLE) == "debris":
            for mod in child.modifiers:
                if mod.type == "NODES":
                    sid = _debris_mat_socket_id(mod)
                    if sid and mod.get(sid) != mat:
                        mod[sid] = mat
                        child.update_tag()


def sync_fx_children(sphere):
    """Sync visibility, colours, and debris material for all optional FX child objects."""
    gc = (*effective_glow_color(sphere), 1.0)
    mc = (*effective_main_color(sphere), 1.0)
    haze_on = bool(getattr(sphere, "bh_haze", False))
    spark_on = bool(getattr(sphere, "bh_sparkles", False))
    debris_on = bool(getattr(sphere, "bh_debris", False))

    for child in sphere.children:
        role = child.get(P.ROLE)
        if role == "haze":
            child[P.GLOW_COL_ATTR] = gc
            child.hide_viewport = not haze_on
            child.hide_render = not haze_on
            child.update_tag()
        elif role == "sparkles":
            child[P.MAIN_COL_ATTR] = mc
            child[P.GLOW_COL_ATTR] = gc
            child.hide_viewport = not spark_on
            child.hide_render = not spark_on
            child.update_tag()
        elif role == "debris":
            child.hide_viewport = not debris_on
            child.hide_render = not debris_on
            child.update_tag()

    sync_debris_material(sphere)
