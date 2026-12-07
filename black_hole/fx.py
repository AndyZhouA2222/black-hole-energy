"""Optional static FX child objects for 黑洞能源 0.7.2: 体积雾, 闪光微尘, 碎石."""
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
    label = "黑洞 · 体积雾 0.7.2"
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


def _gn_effective_time(tree, anim_sock, time_sock):
    """Return effective particle time in frames using Scene Time when 粒子动画 is ON,
    or the frozen 粒子时间 float when OFF. Pure Geometry Nodes, zero keyframes/handlers."""
    st = tree.nodes.new("GeometryNodeInputSceneTime").outputs["Frame"]
    a = _gn_math(tree, "MINIMUM", _gn_math(tree, "MAXIMUM", anim_sock, 0.0), 1.0)
    return _gn_math(tree, "ADD",
                    _gn_math(tree, "MULTIPLY", time_sock, _gn_math(tree, "SUBTRACT", 1.0, a)),
                    _gn_math(tree, "MULTIPLY", st, a))


def _gn_smoothstep01(tree, x):
    c = _gn_math(tree, "MINIMUM", _gn_math(tree, "MAXIMUM", x, 0.0), 1.0)
    return _gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", c, c),
                    _gn_math(tree, "SUBTRACT", 3.0, _gn_math(tree, "MULTIPLY", 2.0, c)))


def _build_spiral_points(tree, count, angle_sock, r_min, r_max, power_r, swirl_turns,
                         y_spread, seed_base, size_min, size_max, elong_z,
                         arm_count=3, jit_inner=0.022, jit_outer=0.085, tidal_stretch=0.85,
                         far_shrink=0.35, t_eff=None,
                         aspect_x=0.55, aspect_y=0.44, size_pow=1.0,
                         rand_tumble=False, life_in_span=0.12, y_bias=-0.14):
    """Build spiral inflow points organized into 3 clear spiral arms winding into the black hole,
    with optional chunky-rock triaxial proportions and power-law size variation."""
    line = tree.nodes.new("GeometryNodeMeshLine")
    line.count_mode = "TOTAL"
    line.mode = "OFFSET"
    line.inputs["Count"].default_value = int(count)
    line.inputs["Offset"].default_value = (0.0, 0.0, 0.0)

    pts = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(line.outputs["Mesh"], pts.inputs["Mesh"])

    idx = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]

    # Radial coordinate u_lin in [0, 1): drifts seamlessly INWARD (decreasing u_lin) as t_eff advances!
    ph0 = _gn_rand(tree, 0.0, 1.0, seed_base + 1, idx)
    if t_eff is not None:
        spd = _gn_rand(tree, 0.0055, 0.0115, seed_base + 11, idx)
        u_lin = _gn_math(tree, "FRACT", _gn_math(tree, "SUBTRACT", ph0, _gn_math(tree, "MULTIPLY", t_eff, spd)))
        # Smooth zero-pop lifecycle at both ends (u_lin=0 swallowed, u_lin=1 emerging at far tip)
        life_in = _gn_smoothstep01(tree, _gn_math(tree, "DIVIDE", u_lin, life_in_span))
        life_out = _gn_smoothstep01(tree, _gn_math(tree, "DIVIDE", _gn_math(tree, "SUBTRACT", 1.0, u_lin), 0.16))
        life_env = _gn_math(tree, "MULTIPLY", life_in, life_out)
    else:
        u_lin = ph0
        life_env = None

    u = _gn_math(tree, "POWER", u_lin, power_r)
    r_b = _gn_math(tree, "ADD", r_min, _gn_math(tree, "MULTIPLY", r_max - r_min, u))
    r = _gn_math(tree, "DIVIDE", r_b, P.VISIBLE)

    # Strictly 3 distinct spiral arms starting relative to RING_ANGLE (asymmetric organic spacing:
    # 0 deg, +112 deg, +235 deg) so the arms wind gracefully into the hole without looking like confetti.
    phi = _gn_math(tree, "MULTIPLY", angle_sock, math.pi / 180.0)
    arm_i = _gn_math(tree, "FLOOR", _gn_rand(tree, 0.0, float(arm_count), seed_base + 3, idx))
    # Map arm 0 -> 0.0, arm 1 -> 1.95 rad (~112 deg), arm 2 -> 4.10 rad (~235 deg)
    is_a1 = _gn_math(tree, "LESS_THAN", _gn_math(tree, "ABSOLUTE", _gn_math(tree, "SUBTRACT", arm_i, 1.0)), 0.25)
    is_a2 = _gn_math(tree, "GREATER_THAN", arm_i, 1.5)
    arm_off = _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_a1, 1.95),
                       _gn_math(tree, "MULTIPLY", is_a2, 4.10))
    base_ang = _gn_math(tree, "ADD", phi, arm_off)

    # Tight angular scatter around each spiral arm centerline (converging right onto the rim).
    jit_raw = _gn_math(tree, "SUBTRACT",
                       _gn_math(tree, "ADD", _gn_rand(tree, 0.0, 1.0, seed_base + 5, idx),
                                _gn_rand(tree, 0.0, 1.0, seed_base + 15, idx)),
                       1.0)
    jit = _gn_math(tree, "MULTIPLY", jit_raw,
                   _gn_math(tree, "ADD", jit_inner, _gn_math(tree, "MULTIPLY", u, jit_outer)))

    # Smooth spiral winding: winds inward as u -> 0 so arms unmistakably curl into the rim!
    twist = _gn_math(tree, "MULTIPLY", swirl_turns, _gn_math(tree, "POWER", _gn_math(tree, "SUBTRACT", 1.0, u), 1.45))
    theta = _gn_math(tree, "ADD", _gn_math(tree, "ADD", base_ang, twist), jit)

    sin_t = _gn_math(tree, "SINE", theta)
    cos_t = _gn_math(tree, "COSINE", theta)
    px = _gn_math(tree, "MULTIPLY", r, sin_t)
    pz = _gn_math(tree, "MULTIPLY", r, cos_t)
    y_raw = _gn_rand(tree, -1.0, 1.0, seed_base + 6, idx)
    py = _gn_math(tree, "DIVIDE",
                  _gn_math(tree, "ADD",
                           _gn_math(tree, "MULTIPLY", y_raw, _gn_math(tree, "ADD", 0.08, _gn_math(tree, "MULTIPLY", u, y_spread))),
                           y_bias),
                  P.VISIBLE)

    pos_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(px, pos_comb.inputs["X"])
    tree.links.new(py, pos_comb.inputs["Y"])
    tree.links.new(pz, pos_comb.inputs["Z"])

    set_pos = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(pts.outputs["Points"], set_pos.inputs["Geometry"])
    tree.links.new(pos_comb.outputs["Vector"], set_pos.inputs["Position"])

    # Exact spiral inflow tangent vector (pointing inward along the spiral path)
    dr = float(r_max - r_min)
    rdt = _gn_math(tree, "MULTIPLY", r_b,
                   _gn_math(tree, "MULTIPLY", -swirl_turns * 1.45,
                            _gn_math(tree, "POWER", _gn_math(tree, "MAXIMUM", _gn_math(tree, "SUBTRACT", 1.0, u), 0.02), 0.45)))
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
    rot_out = align_rot.outputs["Rotation"]

    if rand_tumble:
        # Irregular 3D rock tumble on top of the spiral flow alignment
        rx = _gn_rand(tree, -0.55, 0.55, seed_base + 21, idx)
        ry = _gn_rand(tree, -0.55, 0.55, seed_base + 22, idx)
        rz = _gn_rand(tree, 0.0, 2.0 * math.pi, seed_base + 23, idx)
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

    # Size distribution: when size_pow > 1.0, gives a few bold larger chunks + many smaller rocks!
    far_taper = _gn_math(tree, "SUBTRACT", 1.0, _gn_math(tree, "MULTIPLY", far_shrink, _gn_math(tree, "POWER", u, 2.0)))
    if size_pow > 1.01:
        s_u = _gn_math(tree, "POWER", _gn_rand(tree, 0.0, 1.0, seed_base + 7, idx), size_pow)
        s_raw = _gn_math(tree, "ADD", size_min, _gn_math(tree, "MULTIPLY", size_max - size_min, s_u))
        # Keep big bold chunks slightly favoured in the inner-mid arm (1.1-1.6 R), tapering gently far out
        s_base = _gn_math(tree, "MULTIPLY", s_raw, far_taper)
    else:
        s_rand = _gn_rand(tree, 0.58, 1.38, seed_base + 7, idx)
        s_base = _gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", s_rand, far_taper),
                          _gn_math(tree, "ADD", size_min, _gn_math(tree, "MULTIPLY", size_max - size_min, _gn_math(tree, "POWER", u, 0.72))))
    if life_env is not None:
        s_base = _gn_math(tree, "MULTIPLY", s_base, life_env)
    s_base = _gn_math(tree, "DIVIDE", s_base, P.VISIBLE)

    stretch = _gn_math(tree, "ADD", elong_z, _gn_math(tree, "MULTIPLY", tidal_stretch, _gn_math(tree, "SUBTRACT", 1.0, u)))
    # Slight per-axis random variation for irregular chunky rocks (no identical cloned pebbles!)
    ax_jit = _gn_rand(tree, 0.80, 1.22, seed_base + 24, idx) if rand_tumble else 1.0
    ay_jit = _gn_rand(tree, 0.76, 1.18, seed_base + 25, idx) if rand_tumble else 1.0
    sc_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", s_base, aspect_x), ax_jit), sc_comb.inputs["X"])
    tree.links.new(_gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", s_base, aspect_y), ay_jit), sc_comb.inputs["Y"])
    tree.links.new(_gn_math(tree, "MULTIPLY", s_base, stretch), sc_comb.inputs["Z"])

    return set_pos.outputs["Geometry"], rot_out, sc_comb.outputs["Vector"]


# ---------------------------------------------------------------------------
# 2. 闪光微尘 (static instanced tiny emissive specks in spiral inflow streams)
# ---------------------------------------------------------------------------

def shared_sparkles_material():
    label = "黑洞 · 闪光微尘材质 0.7.2"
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
    label = "黑洞 · 闪光微尘 0.7.2"
    ng = bpy.data.node_groups.get(label)
    if ng and ng.type == "GEOMETRY":
        return ng
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ang_sock = tree.interface.new_socket(name="光环角度", in_out="INPUT", socket_type="NodeSocketFloat")
    ang_sock.default_value = P.DEFAULT_RING_ANGLE
    anim_sock = tree.interface.new_socket(name="粒子动画", in_out="INPUT", socket_type="NodeSocketFloat")
    anim_sock.default_value = 0.0
    time_sock = tree.interface.new_socket(name="粒子时间", in_out="INPUT", socket_type="NodeSocketFloat")
    time_sock.default_value = P.DEFAULT_PARTICLE_TIME
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")
    t_eff = _gn_effective_time(tree, gin.outputs["粒子动画"], gin.outputs["粒子时间"])

    pts, rot, scale = _build_spiral_points(
        tree, count=190, angle_sock=gin.outputs["光环角度"],
        r_min=1.04, r_max=2.25, power_r=2.15, swirl_turns=2.65,
        y_spread=0.34, seed_base=710, size_min=0.0032, size_max=0.0085,
        elong_z=2.8, arm_count=3, jit_inner=0.032, jit_outer=0.115, tidal_stretch=1.0,
        t_eff=t_eff,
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
    label = "黑洞 · 默认碎石 0.7.2"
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
    """Build a chunky, craggy, angular fractured rock mesh inside Geometry Nodes."""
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

    # Mix coarse noise + angular Voronoi fracture planes for chunky faceted rock slabs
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


def shared_debris_gn():
    label = "黑洞 · 碎石 0.7.2"
    ng = bpy.data.node_groups.get(label)
    if ng and ng.type == "GEOMETRY":
        return ng
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ang_sock = tree.interface.new_socket(name="光环角度", in_out="INPUT", socket_type="NodeSocketFloat")
    ang_sock.default_value = P.DEFAULT_RING_ANGLE
    mat_sock = tree.interface.new_socket(name="碎石材质", in_out="INPUT", socket_type="NodeSocketMaterial")
    mat_sock.default_value = default_rock_material()
    anim_sock = tree.interface.new_socket(name="粒子动画", in_out="INPUT", socket_type="NodeSocketFloat")
    anim_sock.default_value = 0.0
    time_sock = tree.interface.new_socket(name="粒子时间", in_out="INPUT", socket_type="NodeSocketFloat")
    time_sock.default_value = P.DEFAULT_PARTICLE_TIME
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")
    t_eff = _gn_effective_time(tree, gin.outputs["粒子动画"], gin.outputs["粒子时间"])

    rock_mesh = _rock_chunk_proto(tree)

    # Branch A1: 54 chunky irregular rock fragments pulled tightly in along 3 spiral arms
    # (~1.08-1.80 R, arms visibly terminating at the rim, few large fractured slabs + many small rocks).
    pts_a, rot_a, sc_a = _build_spiral_points(
        tree, count=54, angle_sock=gin.outputs["光环角度"],
        r_min=1.14, r_max=1.96, power_r=1.55, swirl_turns=2.05,
        y_spread=0.22, seed_base=810, size_min=0.022, size_max=0.138,
        elong_z=1.22, arm_count=3, jit_inner=0.032, jit_outer=0.095, tidal_stretch=0.22,
        far_shrink=0.35, t_eff=t_eff,
        aspect_x=0.88, aspect_y=0.76, size_pow=2.35, rand_tumble=True,
        life_in_span=0.06, y_bias=-0.16,
    )
    inst_a = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(pts_a, inst_a.inputs["Points"])
    tree.links.new(rock_mesh, inst_a.inputs["Instance"])
    tree.links.new(rot_a, inst_a.inputs["Rotation"])
    tree.links.new(sc_a, inst_a.inputs["Scale"])

    # Branch A2: 10 chunky fractured rock slabs breaking right off the rim at the 3 arm roots
    # (ref_violet_holes_rock: solid irregular angular chunks hugging ~1.12-1.36 R).
    line_s = tree.nodes.new("GeometryNodeMeshLine")
    line_s.count_mode = "TOTAL"
    line_s.mode = "OFFSET"
    line_s.inputs["Count"].default_value = 10
    line_s.inputs["Offset"].default_value = (0.0, 0.0, 0.0)
    pts_s = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(line_s.outputs["Mesh"], pts_s.inputs["Mesh"])
    idx_s = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]
    phi_s = _gn_math(tree, "MULTIPLY", gin.outputs["光环角度"], math.pi / 180.0)
    arm_s = _gn_math(tree, "MODULO", idx_s, 3.0)
    is_s1 = _gn_math(tree, "LESS_THAN", _gn_math(tree, "ABSOLUTE", _gn_math(tree, "SUBTRACT", arm_s, 1.0)), 0.25)
    is_s2 = _gn_math(tree, "GREATER_THAN", arm_s, 1.5)
    root_off = _gn_math(tree, "ADD", 2.05,
                        _gn_math(tree, "ADD", _gn_math(tree, "MULTIPLY", is_s1, 1.95),
                                 _gn_math(tree, "MULTIPLY", is_s2, 4.10)))
    ang_s = _gn_math(tree, "ADD", _gn_math(tree, "ADD", phi_s, root_off), _gn_rand(tree, -0.22, 0.22, 860, idx_s))
    rad_s = _gn_math(tree, "DIVIDE", _gn_rand(tree, 1.16, 1.40, 861, idx_s), P.VISIBLE)
    sin_s, cos_s = _gn_math(tree, "SINE", ang_s), _gn_math(tree, "COSINE", ang_s)
    sx = _gn_math(tree, "MULTIPLY", rad_s, sin_s)
    sz = _gn_math(tree, "MULTIPLY", rad_s, cos_s)
    sy = _gn_math(tree, "DIVIDE", _gn_rand(tree, -0.26, 0.04, 862, idx_s), P.VISIBLE)
    p_s = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(sx, p_s.inputs["X"])
    tree.links.new(sy, p_s.inputs["Y"])
    tree.links.new(sz, p_s.inputs["Z"])
    set_s = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(pts_s.outputs["Points"], set_s.inputs["Geometry"])
    tree.links.new(p_s.outputs["Vector"], set_s.inputs["Position"])

    # Chunky varied 3D rock orientation right at the rim
    rot_s_e = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(_gn_rand(tree, 0.0, 2.0 * math.pi, 864, idx_s), rot_s_e.inputs["X"])
    tree.links.new(_gn_rand(tree, 0.0, 2.0 * math.pi, 865, idx_s), rot_s_e.inputs["Y"])
    tree.links.new(_gn_rand(tree, 0.0, 2.0 * math.pi, 866, idx_s), rot_s_e.inputs["Z"])

    # Skewed mix of 3-4 larger fractured rock chunks + smaller chunks hugging the rim
    su_s = _gn_math(tree, "POWER", _gn_rand(tree, 0.0, 1.0, 863, idx_s), 1.8)
    sz_s = _gn_math(tree, "DIVIDE", _gn_math(tree, "ADD", 0.046, _gn_math(tree, "MULTIPLY", 0.098, su_s)), P.VISIBLE)
    sc_s = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(_gn_math(tree, "MULTIPLY", sz_s, _gn_rand(tree, 0.72, 1.15, 867, idx_s)), sc_s.inputs["X"])
    tree.links.new(_gn_math(tree, "MULTIPLY", sz_s, _gn_rand(tree, 0.68, 1.05, 868, idx_s)), sc_s.inputs["Y"])
    tree.links.new(_gn_math(tree, "MULTIPLY", sz_s, _gn_rand(tree, 0.92, 1.48, 869, idx_s)), sc_s.inputs["Z"])

    inst_s = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(set_s.outputs["Geometry"], inst_s.inputs["Points"])
    tree.links.new(rock_mesh, inst_s.inputs["Instance"])
    tree.links.new(rot_s_e.outputs["Vector"], inst_s.inputs["Rotation"])
    tree.links.new(sc_s.outputs["Vector"], inst_s.inputs["Scale"])

    # Branch B: 130 small chunky rock grit/crumbs tightly tracing the same 3 arms (1.10-1.94)
    pts_d, rot_d, sc_d = _build_spiral_points(
        tree, count=130, angle_sock=gin.outputs["光环角度"],
        r_min=1.10, r_max=1.94, power_r=1.60, swirl_turns=2.05,
        y_spread=0.22, seed_base=910, size_min=0.008, size_max=0.022,
        elong_z=1.35, arm_count=3, jit_inner=0.036, jit_outer=0.105, tidal_stretch=0.25,
        far_shrink=0.40, t_eff=t_eff,
        aspect_x=0.85, aspect_y=0.75, size_pow=1.6, rand_tumble=True,
        life_in_span=0.06, y_bias=-0.16,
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


def _sync_gn_time(child, anim_val, time_val):
    for mod in child.modifiers:
        if mod.type == "NODES" and mod.node_group:
            for s in mod.node_group.interface.items_tree:
                if s.in_out == "INPUT":
                    if s.name == "粒子动画":
                        mod[s.identifier] = anim_val
                    elif s.name == "粒子时间":
                        mod[s.identifier] = time_val


def sync_fx_children(sphere):
    """Sync visibility, colours, particle animation/time, and debris material for all optional FX child objects."""
    gc = (*effective_glow_color(sphere), 1.0)
    mc = (*effective_main_color(sphere), 1.0)
    ic = (*tuple(getattr(sphere, "bh_inner_color", (0.14, 0.04, 0.30))), 1.0)
    scheme_idx = P.SCHEME_TO_INDEX.get(getattr(sphere, "bh_color_scheme", "SPECTRAL"), 0.0)
    haze_on = bool(getattr(sphere, "bh_haze", False))
    spark_on = bool(getattr(sphere, "bh_sparkles", False))
    debris_on = bool(getattr(sphere, "bh_debris", False))
    escape_on = bool(getattr(sphere, "bh_escape_particles", False))
    escape_amt = float(getattr(sphere, "bh_escape_amount", P.DEFAULT_ESCAPE_COUNT))
    p_anim = 1.0 if getattr(sphere, "bh_particle_anim", False) else 0.0
    p_time = float(getattr(sphere, "bh_particle_time", P.DEFAULT_PARTICLE_TIME))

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
            _sync_gn_time(child, p_anim, p_time)
            child.hide_viewport = not spark_on
            child.hide_render = not spark_on
            child.update_tag()
        elif role == "debris":
            _sync_gn_time(child, p_anim, p_time)
            child.hide_viewport = not debris_on
            child.hide_render = not debris_on
            child.update_tag()
        elif role == "escape":
            child[P.SCHEME_ATTR] = scheme_idx
            child[P.MAIN_COL_ATTR] = mc
            child[P.GLOW_COL_ATTR] = gc
            child[P.INNER_COL_ATTR] = ic
            _sync_gn_time(child, p_anim, p_time)
            for mod in child.modifiers:
                if mod.type == "NODES" and mod.node_group:
                    for s in mod.node_group.interface.items_tree:
                        if s.in_out == "INPUT" and s.name == "数量":
                            mod[s.identifier] = escape_amt
            child.hide_viewport = not escape_on
            child.hide_render = not escape_on
            child.update_tag()

    sync_debris_material(sphere)


# ---------------------------------------------------------------------------
# 4. 逸散粒子 (escaping mini black-hole droplets with glowing rims + soft glowing orbs)
# ---------------------------------------------------------------------------

def shared_escape_hole_material():
    """Cheap per-instance miniature black hole material: pitch-dark core + crisp thin
    glowing silhouette rim (pink-white with hint of cyan in 叠色; follows active 配色)."""
    label = "黑洞 · 逸散黑洞粒子材质 0.7.2"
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

    # Per-instance view-angle silhouette: NdotV = 1 at mini-hole centre, 0 at silhouette rim.
    n_w = v("NORMALIZE", geo.outputs["Normal"])
    i_w = v("NORMALIZE", geo.outputs["Incoming"])
    ndotv = m("ABSOLUTE", v("DOT_PRODUCT", n_w, i_w))

    # Crisp thin glowing ring around the edge (NdotV in 0.18..0.58), pitch-dark core inside (NdotV > 0.56),
    # and soft additive glow halo outside (NdotV in 0.0..0.28) so pink-white-cyan rims shine in dark & daylight!
    rim_core = g.ramp_range(ndotv, 0.16, 0.58, [
        (0.16, 0.00), (0.28, 0.72), (0.38, 1.00), (0.48, 0.42), (0.58, 0.00),
    ], "微洞亮边")
    rim_halo = g.ramp_range(ndotv, 0.0, 0.64, [
        (0.00, 0.00), (0.14, 0.65), (0.34, 1.00), (0.52, 0.22), (0.64, 0.00),
    ], "微洞柔光")

    # Gentle pink-white-cyan rim hue shift around each mini-hole (ref_escape_particles_1/2).
    n_cam = g.transform(n_w, "WORLD", "CAMERA", "VECTOR")
    nx = g.node("ShaderNodeSeparateXYZ", "微洞方位", [(0, n_cam)]).outputs["X"]
    hue_t = g.clamp01(m("ADD", m("MULTIPLY", nx, 0.48), m("ADD", 0.40, m("MULTIPLY", rand, 0.25))))
    spec_rim = g.ramp(hue_t, [
        (0.00, (1.00, 0.06, 0.54)),  # vivid pink-magenta
        (0.38, (1.00, 0.78, 0.94)),  # pink-white core
        (0.70, (0.50, 0.26, 1.00)),  # lavender-violet
        (1.00, (0.02, 0.88, 1.00)),  # electric cyan accent
    ], "微洞叠色边")
    cust_rim = g.mix_vec(m("MULTIPLY", hue_t, 0.65), S.hot_core_color(g, main_col, 0.45), glow_col)
    rim_col = g.mix_vec(scheme, spec_rim, cust_rim)
    rim_core_col = g.mix_vec(0.32, rim_col, (1.0, 0.96, 1.0))

    # Very dark core interior (some smaller droplets read as delicate hollow rings via subtle translucency).
    core_spec = (0.010, 0.003, 0.018)
    core_cust = v("SCALE", inner_col, 0.045)
    core_col = g.mix_vec(scheme, core_spec, core_cust)

    # Solid dark black-hole core inside NdotV > 0.34 (100% real miniature black holes, NO hollow rings!)
    core_alpha = m("MULTIPLY", g.ramp_range(ndotv, 0.28, 0.42, [(0.28, 0.0), (0.42, 1.0)], "微洞暗核遮罩"), fade)

    trans = g.shader("BsdfTransparent", "微洞透明")
    dark_core = g.shader("Emission", "微洞暗核", core_col, 1.0)
    body_sh = g.shader("MixShader", "微洞本体", core_alpha, trans, dark_core)

    # Additive rim + soft coloured glow on top (fades smoothly with lifecycle fade -> zero pop!)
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
    """Soft round glowing escape orbs in vivid pink, white, blue and violet (pure additive glow)."""
    label = "黑洞 · 逸散发光粒子材质 0.7.2"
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
    # Dreamy Gaussian-like soft glowing orb: smoothly reaches 0 well before the sphere silhouette
    # edge (ndotv^4.2 halo + ndotv^11.0 hot core -> zero hard ball edges even on large 3x orbs!).
    core_w = m("POWER", ndotv, 11.0)
    halo_w = m("POWER", ndotv, 4.2)

    spec_col = g.ramp(rand, [
        (0.00, (1.00, 0.02, 0.52)),  # vivid hot pink
        (0.28, (1.00, 0.14, 0.78)),  # saturated rose-magenta
        (0.52, (0.02, 0.44, 1.00)),  # electric sky blue
        (0.76, (0.36, 0.04, 1.00)),  # deep vivid violet
        (1.00, (0.96, 0.08, 0.88)),  # neon magenta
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
    trans = g.shader("BsdfTransparent", "光点透明")
    surf = g.shader("AddShader", "光点加法柔晕", trans, em)

    out = g.node("ShaderNodeOutputMaterial", "输出", [("Surface", surf)])
    out.target = "CYCLES"
    return mat


def _build_escape_cloud(tree, count_sock, r_min, r_max, power_r, seed_base,
                        size_near, size_far, t_eff, y_depth=0.65):
    """Build outward-drifting 3D halo points around the black hole in a seamless endless cycle:
    each particle has its own random speed, phase and size, emerges smoothly near the rim,
    drifts outward, and shrinks & fades smoothly to zero (no pop, no empty start frame)."""
    line = tree.nodes.new("GeometryNodeMeshLine")
    line.count_mode = "TOTAL"
    line.mode = "OFFSET"
    line.inputs["Offset"].default_value = (0.0, 0.0, 0.0)
    tree.links.new(count_sock, line.inputs["Count"])

    pts = tree.nodes.new("GeometryNodeMeshToPoints")
    tree.links.new(line.outputs["Mesh"], pts.inputs["Mesh"])
    idx = tree.nodes.new("GeometryNodeInputIndex").outputs["Index"]

    # Seamless endless outward cycle u_lin in [0, 1): per-particle random phase & speed!
    ph0 = _gn_rand(tree, 0.0, 1.0, seed_base + 1, idx)
    spd = _gn_rand(tree, 0.0050, 0.0135, seed_base + 11, idx)
    u_lin = _gn_math(tree, "FRACT", _gn_math(tree, "ADD", ph0, _gn_math(tree, "MULTIPLY", t_eff, spd)))

    # Smooth zero-pop fade/scale lifecycle (emerges near rim, shrinks & fades out smoothly at outer edge)
    life_in = _gn_smoothstep01(tree, _gn_math(tree, "DIVIDE", u_lin, 0.14))
    life_out = _gn_smoothstep01(tree, _gn_math(tree, "DIVIDE", _gn_math(tree, "SUBTRACT", 1.0, u_lin), 0.30))
    life_env = _gn_math(tree, "MULTIPLY", life_in, life_out)

    # Power-biased outward radial distribution (denser near rim, sparse further out)
    u = _gn_math(tree, "POWER", u_lin, power_r)
    r_b = _gn_math(tree, "ADD", r_min, _gn_math(tree, "MULTIPLY", r_max - r_min, u))
    r = _gn_math(tree, "DIVIDE", r_b, P.VISIBLE)

    # Full 360 deg isotropic azimuth + gentle per-particle outward angular drift
    theta0 = _gn_rand(tree, 0.0, 2.0 * math.pi, seed_base + 2, idx)
    drift = _gn_math(tree, "MULTIPLY", u_lin, _gn_rand(tree, -0.26, 0.26, seed_base + 12, idx))
    theta = _gn_math(tree, "ADD", theta0, drift)
    px = _gn_math(tree, "MULTIPLY", r, _gn_math(tree, "SINE", theta))
    pz = _gn_math(tree, "MULTIPLY", r, _gn_math(tree, "COSINE", theta))
    y_raw = _gn_rand(tree, -1.0, 1.0, seed_base + 3, idx)
    py = _gn_math(tree, "DIVIDE",
                  _gn_math(tree, "SUBTRACT", _gn_math(tree, "MULTIPLY", y_raw, _gn_math(tree, "ADD", 0.25, _gn_math(tree, "MULTIPLY", u, y_depth))), 0.12),
                  P.VISIBLE)

    p_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(px, p_comb.inputs["X"])
    tree.links.new(py, p_comb.inputs["Y"])
    tree.links.new(pz, p_comb.inputs["Z"])

    set_p = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(pts.outputs["Points"], set_p.inputs["Geometry"])
    tree.links.new(p_comb.outputs["Vector"], set_p.inputs["Position"])

    # Sizes: varied per particle, larger near rim, shrinking & fading smoothly as they drift outward
    s_u = _gn_math(tree, "POWER", _gn_rand(tree, 0.0, 1.0, seed_base + 4, idx), 1.55)
    dist_shrink = _gn_math(tree, "SUBTRACT", 1.0, _gn_math(tree, "MULTIPLY", 0.50, u))
    s_b = _gn_math(tree, "MULTIPLY", _gn_math(tree, "MULTIPLY", dist_shrink, life_env),
                   _gn_math(tree, "ADD", size_far, _gn_math(tree, "MULTIPLY", size_near - size_far, s_u)))
    s_rad = _gn_math(tree, "DIVIDE", s_b, P.VISIBLE)
    sc_comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(s_rad, sc_comb.inputs["X"])
    tree.links.new(s_rad, sc_comb.inputs["Y"])
    tree.links.new(s_rad, sc_comb.inputs["Z"])

    return set_p.outputs["Geometry"], sc_comb.outputs["Vector"], life_env


def shared_escape_gn():
    label = "黑洞 · 逸散粒子 0.7.2"
    ng = bpy.data.node_groups.get(label)
    if ng and ng.type == "GEOMETRY":
        return ng
    tree = bpy.data.node_groups.new(label, "GeometryNodeTree")
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    amt_sock = tree.interface.new_socket(name="数量", in_out="INPUT", socket_type="NodeSocketFloat")
    amt_sock.default_value = P.DEFAULT_ESCAPE_COUNT
    anim_sock = tree.interface.new_socket(name="粒子动画", in_out="INPUT", socket_type="NodeSocketFloat")
    anim_sock.default_value = 0.0
    time_sock = tree.interface.new_socket(name="粒子时间", in_out="INPUT", socket_type="NodeSocketFloat")
    time_sock.default_value = P.DEFAULT_PARTICLE_TIME
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    gin = tree.nodes.new("NodeGroupInput")
    gout = tree.nodes.new("NodeGroupOutput")
    amt = _gn_math(tree, "MAXIMUM", gin.outputs["数量"], 0.05)
    t_eff = _gn_effective_time(tree, gin.outputs["粒子动画"], gin.outputs["粒子时间"])

    # Branch 1: Small escaping black-hole particles (1-6% of main diameter, all solid dark cores + glowing rims)
    c_holes = _gn_math(tree, "MAXIMUM", _gn_math(tree, "ROUND", _gn_math(tree, "MULTIPLY", amt, 28.0)), 1.0)
    pts_h, sc_h, fade_h = _build_escape_cloud(
        tree, c_holes, r_min=1.15, r_max=2.12, power_r=1.75, seed_base=950,
        size_near=0.092, size_far=0.018, t_eff=t_eff, y_depth=0.55,
    )
    hole_ico = tree.nodes.new("GeometryNodeMeshIcoSphere")
    hole_ico.inputs["Radius"].default_value = 1.0
    hole_ico.inputs["Subdivisions"].default_value = 3
    hole_sm = tree.nodes.new("GeometryNodeSetShadeSmooth")
    hole_sm.inputs["Shade Smooth"].default_value = True
    tree.links.new(hole_ico.outputs["Mesh"], hole_sm.inputs["Geometry"])
    hole_mat = tree.nodes.new("GeometryNodeSetMaterial")
    hole_mat.inputs["Material"].default_value = shared_escape_hole_material()
    tree.links.new(hole_sm.outputs["Geometry"], hole_mat.inputs["Geometry"])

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
    tree.links.new(_gn_rand(tree, 0.0, 1.0, 965, idx_h), store_h.inputs["Value"])

    store_hf = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    store_hf.domain = "INSTANCE"
    store_hf.data_type = "FLOAT"
    store_hf.inputs["Name"].default_value = "bh_inst_fade"
    tree.links.new(store_h.outputs["Geometry"], store_hf.inputs["Geometry"])
    tree.links.new(fade_h, store_hf.inputs["Value"])

    # Branch 2: Small round glowing dots (pinpoint up to medium soft-halo orbs in pink/blue/violet)
    c_dots = _gn_math(tree, "MAXIMUM", _gn_math(tree, "ROUND", _gn_math(tree, "MULTIPLY", amt, 50.0)), 1.0)
    pts_d, sc_d, fade_d = _build_escape_cloud(
        tree, c_dots, r_min=1.13, r_max=2.24, power_r=1.55, seed_base=990,
        size_near=0.084, size_far=0.015, t_eff=t_eff, y_depth=0.68,
    )
    dot_ico = tree.nodes.new("GeometryNodeMeshIcoSphere")
    dot_ico.inputs["Radius"].default_value = 1.0
    dot_ico.inputs["Subdivisions"].default_value = 3
    dot_sm = tree.nodes.new("GeometryNodeSetShadeSmooth")
    dot_sm.inputs["Shade Smooth"].default_value = True
    tree.links.new(dot_ico.outputs["Mesh"], dot_sm.inputs["Geometry"])
    dot_mat = tree.nodes.new("GeometryNodeSetMaterial")
    dot_mat.inputs["Material"].default_value = shared_escape_dot_material()
    tree.links.new(dot_sm.outputs["Geometry"], dot_mat.inputs["Geometry"])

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
    tree.links.new(_gn_rand(tree, 0.0, 1.0, 1005, idx_d), store_d.inputs["Value"])

    store_df = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    store_df.domain = "INSTANCE"
    store_df.data_type = "FLOAT"
    store_df.inputs["Name"].default_value = "bh_inst_fade"
    tree.links.new(store_d.outputs["Geometry"], store_df.inputs["Geometry"])
    tree.links.new(fade_d, store_df.inputs["Value"])

    # Branch 3: A few larger, dreamy soft glowing orbs (up to ~3x the small/medium largest dot,
    # in vivid pink, sky blue, and violet, matching ref_escape_particles_1/2!)
    c_big = _gn_math(tree, "MAXIMUM", _gn_math(tree, "ROUND", _gn_math(tree, "MULTIPLY", amt, 9.0)), 1.0)
    pts_b, sc_b, fade_b = _build_escape_cloud(
        tree, c_big, r_min=1.18, r_max=2.12, power_r=1.35, seed_base=1040,
        size_near=0.255, size_far=0.115, t_eff=t_eff, y_depth=0.58,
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
    tree.links.new(_gn_rand(tree, 0.0, 1.0, 1055, idx_b), store_b.inputs["Value"])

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


def create_escape_particles(context, sphere):
    mesh = _dummy_mesh("黑洞 · 逸散粒子占位")
    obj = bpy.data.objects.new("黑洞 · 逸散粒子", mesh)
    context.collection.objects.link(obj)
    obj.parent = sphere
    obj[P.ROLE] = "escape"
    obj.hide_select = True
    obj.visible_diffuse = obj.visible_shadow = obj.visible_volume_scatter = False

    mod = obj.modifiers.new("逸散粒子", "NODES")
    ng = shared_escape_gn()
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
