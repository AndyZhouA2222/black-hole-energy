"""Cycles ShaderNodeTree builders for 黑洞能源 0.7.0 (per-style lean graphs)."""
import math
import bpy
from . import presets as P


class Graph:
    """Place nodes in dependency columns, in the order each branch is built."""

    def __init__(self, tree):
        self.tree = tree
        self.columns = {}
        self.depth = {}

    def node(self, kind, label, inputs=(), **settings):
        node = self.tree.nodes.new(kind)
        node.label = label
        for key, value in settings.items():
            setattr(node, key, value)
        depth = 0
        for key, value in inputs:
            if isinstance(value, bpy.types.NodeSocket):
                self.tree.links.new(value, node.inputs[key])
                depth = max(depth, self.depth[value.node.name] + 1)
            else:
                node.inputs[key].default_value = value
        self.depth[node.name] = depth
        node.location = (depth * 250, -self.columns.get(depth, 0))
        self.columns[depth] = self.columns.get(depth, 0) + (440 if kind == "ShaderNodeTexNoise" else 245)
        return node

    def scalar(self, op, a, b=0):
        return self.node("ShaderNodeMath", op, [(0, a), (1, b)], operation=op).outputs[0]

    def vector(self, op, a, b=None):
        inputs = [(0, a)]
        if b is not None:
            inputs.append((3 if op == "SCALE" else 1, b))
        n = self.node("ShaderNodeVectorMath", op, inputs, operation=op)
        return n.outputs["Value" if op in {"DOT_PRODUCT", "LENGTH"} else "Vector"]

    def mix_vec(self, fac, a, b):
        m, v = self.scalar, self.vector
        return v("ADD", v("SCALE", a, m("SUBTRACT", 1.0, fac)), v("SCALE", b, fac))

    def clamp01(self, x):
        return self.scalar("MINIMUM", self.scalar("MAXIMUM", x, 0.0), 1.0)

    def ramp(self, value, stops, label):
        n = self.node("ShaderNodeValToRGB", label, [(0, value)])
        n.width = 220
        ramp = n.color_ramp
        ramp.interpolation = "EASE"
        ramp.elements.remove(ramp.elements[1])
        for i, (pos, rgb) in enumerate(stops):
            e = ramp.elements.new(pos) if i else ramp.elements[0]
            e.position = max(0.0, min(1.0, float(pos)))
            if isinstance(rgb, (int, float)):
                rgb = (rgb,) * 3
            e.color = (*rgb, 1)
        return n.outputs[0]

    def ramp_range(self, value, lo, hi, stops, label):
        """Remap [lo, hi] -> [0, 1] before ColorRamp so stops outside [0, 1] never clamp."""
        span = float(hi - lo)
        t = self.scalar("DIVIDE", self.scalar("SUBTRACT", value, float(lo)), span)
        norm_stops = [((float(pos) - float(lo)) / span, rgb) for pos, rgb in stops]
        return self.ramp(t, norm_stops, label)

    def lobe(self, delta, width, label):
        m = self.scalar
        x = m("DIVIDE", m("ABSOLUTE", delta), m("MULTIPLY", 3.0, width))
        return self.ramp(x, [(0, 1), (.16, .85), (.333, .50), (.55, .15), (.78, .022), (1, 0)], label)

    def attribute(self, key, output="Fac"):
        return self.node("ShaderNodeAttribute", key, attribute_type="OBJECT", attribute_name=key).outputs[output]

    def shader(self, kind, label, *values):
        return self.node("ShaderNode" + kind, label, list(enumerate(values))).outputs[0]

    def transform(self, value, src, dst, mode="POINT"):
        return self.node("ShaderNodeVectorTransform", src + " → " + dst, [(0, value)],
                         vector_type=mode, convert_from=src, convert_to=dst).outputs[0]

    def ray_coordinates(self, geo):
        """Closest point on the view ray to the origin, in local mesh units."""
        v = self.vector
        p = self.transform(geo.outputs["Position"], "WORLD", "OBJECT")
        d = v("NORMALIZE", self.transform(geo.outputs["Incoming"], "WORLD", "OBJECT", "VECTOR"))
        closest = v("SUBTRACT", p, v("SCALE", d, v("DOT_PRODUCT", p, d)))
        return self.scalar("MULTIPLY", v("LENGTH", closest), P.VISIBLE), closest


def hot_core_color(g, main_col, white_bias=0.52):
    """Blend main_col toward white so high-energy cores read as white-hot light under AgX."""
    return g.mix_vec(white_bias, main_col, (1.0, 1.0, 1.0))


def contact_hue_spectral(g, direction, signed, style_id="SPLIT"):
    if style_id == "LAYERED":
        return (1.0, 0.16, 0.22)
    if style_id == "CONCENTRIC":
        return (0.90, 0.80, 0.72)
    x = g.node("ShaderNodeSeparateXYZ", "接触方位", [(0, direction)]).outputs["X"]
    azimuth = g.scalar("SINE", g.scalar("MULTIPLY", x, 6.4))
    fac = g.scalar("ADD", .5, g.scalar("ADD", g.scalar("MULTIPLY", signed, 11),
                                       g.scalar("MULTIPLY", azimuth, .76)))
    return g.ramp(fac, [(0, (.025, .007, 1)), (.47, (.42, .002, 1)), (1, (1, .002, .14))], "蓝紫到品红")


def deflected(g, geo, b, straight, trans, tint=(1, 1, 1, 1)):
    """Single-pass Cycles refraction supporting radial bending, 旋涡 (frame-dragging rotation
    about the camera->centre axis), 涟漪 (fold-free radial ripple), and 旋涡+涟漪."""
    m, v = g.scalar, g.vector
    normal, inc = geo.outputs["Normal"], geo.outputs["Incoming"]
    d = v("SCALE", inc, -1.0)
    g_val = g.attribute(P.GRAVITY)
    disturb = g.attribute(P.DISTURB_ATTR)

    # Decode disturbance enum: 0=NONE, 1=SWIRL, 2=RIPPLE, 3=SWIRL_RIPPLE
    has_disturb = m("GREATER_THAN", disturb, .5)
    has_ripple = m("GREATER_THAN", disturb, 1.5)
    # has_swirl = 1 for 1 and 3: abs(disturb - 1) < 0.25 or abs(disturb - 3) < 0.25
    is_swirl1 = m("LESS_THAN", m("ABSOLUTE", m("SUBTRACT", disturb, 1.0)), .25)
    is_swirl3 = m("LESS_THAN", m("ABSOLUTE", m("SUBTRACT", disturb, 3.0)), .25)
    has_swirl = m("MAXIMUM", is_swirl1, is_swirl3)

    # Smooth taper: 0.6.0 exact range [1.34..1.72] for NONE; extended [1.12..2.06] for disturbance.
    edge_none = m("DIVIDE", m("SUBTRACT", b, P.TAPER_START), P.LENS_RADIAL - P.TAPER_START)
    taper_none = g.ramp(edge_none, [(0, 1), (1, 0)], "径向边缘归零")
    t_ext = g.clamp01(m("DIVIDE", m("SUBTRACT", b, 1.12), 2.06 - 1.12))
    taper_ext = g.ramp(t_ext, [(0, 1), (1, 0)], "扰动边缘归零")
    taper = m("ADD", m("MULTIPLY", taper_none, m("SUBTRACT", 1.0, has_disturb)),
                     m("MULTIPLY", taper_ext, has_disturb))

    alpha0 = m("MULTIPLY", taper, m("DIVIDE", m("MULTIPLY", g_val, P.K), m("MAXIMUM", b, 1.0)))

    # Fold-free ring-shaped ripple along b (fades gently at inner edge and smoothly to 0 at 2.06).
    rip_in = g.clamp01(m("DIVIDE", m("SUBTRACT", b, 1.12), .14))
    rip_out = m("POWER", m("SUBTRACT", 1.0, t_ext), 1.7)
    rip_phase = m("MULTIPLY", m("SUBTRACT", b, 1.12), 2.0 * math.pi * 3.2)
    rip_delta = m("MULTIPLY", m("MULTIPLY", g_val, .0115),
                  m("MULTIPLY", m("MULTIPLY", rip_in, rip_out), m("SINE", rip_phase)))
    alpha = m("ADD", alpha0, m("MULTIPLY", has_ripple, rip_delta))

    inward = v("SCALE", normal, -1.0)
    tangent = v("NORMALIZE", v("SUBTRACT", inward, v("SCALE", d, v("DOT_PRODUCT", inward, d))))
    bent_rad = v("ADD", v("SCALE", d, m("COSINE", alpha)), v("SCALE", tangent, m("SINE", alpha)))

    # Swirl: rotate outgoing ray about the camera->centre axis by an angle largest near the hole
    # and smoothly 0 at b = 2.06. Preserves transverse angle length so Jacobian stays fold-free.
    cam_w = g.transform((0, 0, 0), "CAMERA", "WORLD", "POINT")
    ctr_w = g.transform((0, 0, 0), "OBJECT", "WORLD", "POINT")
    view_axis = v("NORMALIZE", v("SUBTRACT", ctr_w, cam_w))
    omega = m("MULTIPLY", has_swirl,
              m("MULTIPLY", m("MULTIPLY", g_val, 1.50), m("POWER", m("SUBTRACT", 1.0, t_ext), 2.0)))
    bent = g.node("ShaderNodeVectorRotate", "旋涡绕视轴旋转",
                  [("Vector", bent_rad), ("Axis", view_axis), ("Angle", omega)],
                  rotation_type="AXIS_ANGLE").outputs["Vector"]

    snell = v("NORMALIZE", v("SUBTRACT", d, v("SCALE", bent, P.IOR)))
    refraction = g.node("ShaderNodeBsdfRefraction", "入壳单次折射",
                        [("Color", tint), ("Roughness", 0), ("IOR", P.IOR), ("Normal", snell)])
    any_bend = m("ADD", m("ABSOLUTE", alpha), m("ABSOLUTE", omega))
    straight = m("MAXIMUM", straight, m("LESS_THAN", any_bend, .000001))
    return g.shader("MixShader", "单次偏折", straight, refraction.outputs[0], trans)


def inner_ring_emission(g, b, scheme, main_col, default_col=(.010, .011, .021), radius=.914, strength=1.0):
    m, v = g.scalar, g.vector
    distance = m("ABSOLUTE", m("SUBTRACT", b, radius))
    prof = g.ramp(m("MULTIPLY", distance, 145), [(0, 1.0), (.45, .76), (1, 0.0)], "内侧细环")
    custom_col = v("SCALE", g.mix_vec(.35, main_col, (1.0, 1.0, 1.0)), .020)
    col = g.mix_vec(scheme, default_col, custom_col)
    return v("SCALE", col, m("MULTIPLY", prof, strength))


def style_split(g, ctx):
    """分色光环: clean single-circle tight rim + outward-flaring flowing-colour streamers."""
    m, v = g.scalar, g.vector
    b, align, cross, radial_dir = ctx["b"], ctx["align"], ctx["cross"], ctx["radial_dir"]
    thickness, scheme = ctx["thickness"], ctx["scheme"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]

    t = m("MAXIMUM", thickness, .05)
    radial = m("DIVIDE", m("SUBTRACT", b, P.CREST), t)

    # Progress s in [0, 1] along the split arc centred on RING_ANGLE.
    on_side = g.ramp(m("DIVIDE", m("SUBTRACT", align, .20), .42), [(0, 0), (.45, .62), (1, 1)], "展开半侧")
    s = g.clamp01(m("DIVIDE", m("ADD", m("MULTIPLY", cross, -1.0), .68), 1.48))
    peel = m("POWER", s, 2.05)
    edge_tip = m("MULTIPLY", on_side, g.ramp(s, [
        (0.00, 0.00), (0.62, 0.00), (0.76, 0.85), (0.88, 1.00), (0.98, 0.20), (1.00, 0.00)
    ], "贴边末端彩虹"))

    # --- 1. Tight main rim strictly on the circle (radial = 0, b = CREST) ---
    core_w = g.lobe(radial, .0052, "炽白主芯")
    pink_out = g.lobe(m("SUBTRACT", radial, .0085), .0092, "外侧品红边")
    pink_in = g.lobe(m("ADD", radial, .0058), .0062, "内缘粉紫边")

    edge_rainbow = g.ramp(s, [
        (0.00, (1.00, .20, .64)),
        (0.66, (.56, .24, 1.00)),
        (0.77, (.02, .90, 1.00)),
        (0.87, (.06, 1.00, .34)),
        (0.95, (.74, 1.00, .03)),
        (1.00, (1.00, .20, .64)),
    ], "圆周沿线变色")
    spec_core = g.mix_vec(m("MULTIPLY", edge_tip, .72), (1.0, .93, .98), edge_rainbow)
    cust_core = hot_core_color(g, main_col, .58)
    core_rgb = g.mix_vec(scheme, spec_core, cust_core)

    out_rgb = g.mix_vec(scheme, (1.0, .04, .46), main_col)
    in_rgb = g.mix_vec(scheme, (.92, .10, .70), glow_col)

    total = v("SCALE", core_rgb, m("MULTIPLY", 21.0, core_w))
    total = v("ADD", total, v("SCALE", out_rgb, m("MULTIPLY", 11.0, pink_out)))
    total = v("ADD", total, v("SCALE", in_rgb, m("MULTIPLY", 6.8, pink_in)))

    # Tight rim inner lip accent
    tight_only = m("SUBTRACT", 1.0, m("MULTIPLY", edge_tip, .85))
    cyan_lip = g.lobe(m("ADD", radial, .0075), .0065, "紧边青紫内唇")
    lip_spec = g.ramp(m("ADD", .5, m("MULTIPLY", cross, .5)),
                      [(0, (.92, .14, .62)), (.42, (.35, .32, 1.0)), (.64, (.04, .88, 1.0)), (1, (.58, .20, 1.0))],
                      "紧边沿弧微变")
    lip_col = g.mix_vec(scheme, lip_spec, glow_col)
    total = v("ADD", total, v("SCALE", lip_col, m("MULTIPLY", 5.5, m("MULTIPLY", cyan_lip, tight_only))))

    # --- 2. Outward-flaring streamers (strictly radial > 0, outside the black disc) ---
    outside_only = g.ramp(m("DIVIDE", m("ADD", radial, .001), .007), [(0, 0), (1, 1)], "仅限圆盘外")
    stream_base = m("MULTIPLY", on_side, outside_only)
    cust_stream_hi = hot_core_color(g, main_col, .42)
    cust_stream_lo = g.mix_vec(.35, main_col, glow_col)

    stream_specs = [
        ("外逸丝1", .075, .0038, 6.8,
         [(0.00, 0.00), (0.08, 0.85), (0.22, 1.00), (0.55, 0.88), (0.76, 0.32), (0.88, 0.00)],
         [(0.00, (1.00, .06, .48)), (0.32, (1.00, .72, .92)), (0.56, (.62, .20, 1.00)), (0.72, (.02, .90, 1.00)), (0.84, (.42, 1.00, .10))]),
        ("外逸丝2", .160, .0046, 8.2,
         [(0.00, 0.00), (0.07, 0.82), (0.20, 1.00), (0.60, 0.92), (0.82, 0.38), (0.94, 0.00)],
         [(0.00, (1.00, .04, .44)), (0.30, (1.00, .24, .72)), (0.52, (1.00, .92, 1.00)), (0.72, (.58, .22, 1.00)), (0.84, (.04, .92, 1.00)), (0.93, (.62, 1.00, .06))]),
        ("外逸丝3", .255, .0048, 8.4,
         [(0.00, 0.00), (0.09, 0.80), (0.24, 1.00), (0.66, 0.94), (0.86, 0.40), (0.98, 0.00)],
         [(0.00, (1.00, .06, .48)), (0.34, (.98, .38, .86)), (0.58, (1.00, .88, 1.00)), (0.76, (.56, .20, 1.00)), (0.88, (.04, .88, 1.00)), (0.97, (.36, 1.00, .16))]),
        ("外逸丝4", .345, .0056, 6.0,
         [(0.00, 0.00), (0.12, 0.75), (0.28, 1.00), (0.70, 0.90), (0.90, 0.32), (1.00, 0.00)],
         [(0.00, (1.00, .04, .42)), (0.38, (.90, .18, .88)), (0.64, (.74, .48, 1.00)), (0.82, (.22, .68, 1.00)), (0.93, (.08, .96, .52)), (1.00, (.74, 1.00, .05))]),
    ]

    for idx, (label, max_off, width, energy, tip_stops, col_stops) in enumerate(stream_specs):
        off = m("MULTIPLY", max_off, peel)
        line_w = m("MULTIPLY", width, m("ADD", .72, m("MULTIPLY", .55, peel)))
        tip_f = m("MULTIPLY", stream_base, g.ramp(s, tip_stops, label + "尾端渐隐"))
        spec_c = g.ramp(s, col_stops, label + "流动色")
        cust_c = g.mix_vec(s, cust_stream_hi if idx % 2 else main_col, glow_col if idx >= 2 else cust_stream_lo)
        col = g.mix_vec(scheme, spec_c, cust_c)
        core_l = g.lobe(m("SUBTRACT", radial, off), line_w, label)
        glow_l = g.lobe(m("SUBTRACT", radial, off), m("MULTIPLY", line_w, 3.0), label + "柔光")
        w_sum = m("MULTIPLY", tip_f, m("ADD", m("MULTIPLY", energy, core_l),
                                              m("MULTIPLY", energy * .34, glow_l)))
        total = v("ADD", total, v("SCALE", col, w_sum))

    # Translucent glowing ribbon veil linking the outward-flaring streamers
    veil_env = m("MULTIPLY", stream_base, g.ramp(s, [
        (0.00, 0.00), (0.10, 0.85), (0.55, 0.95), (0.82, 0.32), (0.96, 0.00)
    ], "柔纱尾端渐隐"))
    veil = g.lobe(m("SUBTRACT", radial, m("MULTIPLY", .165, peel)),
                  m("ADD", .020, m("MULTIPLY", .145, peel)), "外逸光带柔纱")
    veil_spec = g.ramp(s, [
        (0.00, (1.00, .04, .48)),
        (0.42, (.96, .18, .92)),
        (0.74, (.48, .26, 1.00)),
        (0.88, (.06, .88, .86)),
        (0.98, (.52, .98, .10)),
    ], "柔纱流动色")
    veil_col = g.mix_vec(scheme, veil_spec, glow_col)
    total = v("ADD", total, v("SCALE", veil_col, m("MULTIPLY", m("MULTIPLY", veil_env, 2.7), veil)))

    # --- 3. Wide soft outer glow (reads as hot light in daylight, clean in dark) ---
    outer_dist = m("MAXIMUM", radial, m("MULTIPLY", radial, -6.5))
    halo_near = g.ramp(m("DIVIDE", outer_dist, .072),
                       [(0, 1), (.18, .74), (.45, .26), (.74, .055), (1, 0)], "贴边热晕")
    halo_near_col = g.mix_vec(scheme, (11.5, 1.35, 5.20), v("SCALE", glow_col, 11.0))
    total = v("ADD", total, v("SCALE", halo_near_col, halo_near))

    halo_far = g.ramp(m("DIVIDE", outer_dist, .210),
                      [(0, 1), (.18, .60), (.42, .22), (.70, .052), (1, 0)], "柔和远晕")
    halo_far_col = g.mix_vec(scheme, (3.10, .42, 1.55), v("SCALE", glow_col, 3.0))
    total = v("ADD", total, v("SCALE", halo_far_col, halo_far))

    # Inner soft violet rim falloff
    inside_dist = m("MAXIMUM", m("MULTIPLY", radial, -1), m("MULTIPLY", radial, 4.0))
    haze = g.ramp(m("DIVIDE", inside_dist, .115),
                  [(0, 1), (.15, .64), (.38, .22), (.70, .040), (1, 0)], "内侧紫晕")
    haze_col = g.mix_vec(scheme, (.85, .36, 2.25), v("SCALE", glow_col, 1.95))
    total = v("ADD", total, v("SCALE", haze_col, haze))

    # --- 4. Subtle inner ring & strand band (0.6.0 heritage inside the disc) ---
    ring = inner_ring_emission(g, b, scheme, main_col)
    width = m("ADD", P.BAND_WIDTH, m("MULTIPLY", P.WIDTH_VARIATION, align))
    u = m("DIVIDE", m("SUBTRACT", b, 1.0), width)
    orbit = v("SCALE", radial_dir, 1.16)

    def noise(w, label):
        return g.node("ShaderNodeTexNoise", label, [("Vector", orbit), ("W", w),
                      ("Scale", 1), ("Detail", .35)], noise_dimensions="4D").outputs["Fac"]

    drift = noise(m("MULTIPLY", u, 3.8), "轨道缓变")
    phase = m("ADD", m("MULTIPLY", u, 44), m("MULTIPLY", drift, 12))
    fine = noise(m("MULTIPLY", u, 15.5), "长丝疏密")
    signal = m("ADD", m("MULTIPLY", m("SINE", phase), .26), fine)
    lines = g.ramp(signal, [(.35, 0), (.59, .015), (.72, .30), (.84, 1)], "独立高温丝芯")
    envelope = g.ramp(u, [(0, 1), (.20, .92), (.55, .65), (.85, .24), (1, 0)], "向外渐隐")
    hot = g.ramp(noise(m("MULTIPLY", u, 7.2), "丝束明暗"), [(.26, .19), (.48, .56), (.75, 1)], "局部渐弱")
    shoulder = g.ramp(signal, [(.15, 0), (.43, .045), (.68, .28), (.88, .63)], "丝边柔光")
    onset = g.ramp(u, [(0, 0), (.045, 1)], "内侧亮丝起伏")
    gain = m("MULTIPLY", m("MULTIPLY", m("ADD", .76, m("MULTIPLY", .47, align)), envelope),
             m("MULTIPLY", hot, onset))
    s_hi = g.mix_vec(scheme, (1.38, .52, .99), hot_core_color(g, main_col, .35))
    s_lo = g.mix_vec(scheme, (.23, .014, .35), v("SCALE", glow_col, .42))
    strands = v("ADD", v("SCALE", s_hi, lines), v("SCALE", s_lo, shoulder))
    combined = v("ADD", v("ADD", ring, v("SCALE", strands, m("MULTIPLY", gain, .055))), total)
    return dict(emission=combined, cover=None)


def style_thin_edge(g, ctx):
    """细边: pure black disc, delicate inner ring, and one razor-crisp glowing edge."""
    m, v = g.scalar, g.vector
    b, align, cross = ctx["b"], ctx["align"], ctx["cross"]
    thickness, scheme = ctx["thickness"], ctx["scheme"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]

    t = m("MAXIMUM", thickness, .05)
    radial = m("DIVIDE", m("SUBTRACT", b, P.CREST), t)

    # Subtle directional emphasis toward RING_ANGLE (0.68..1.32) so the edge feels alive.
    side_boost = m("ADD", .95, m("MULTIPLY", .35, align))

    core = g.lobe(radial, .0036, "极细亮边")
    aura = g.lobe(m("SUBTRACT", radial, .004), .016, "贴边柔光")
    outer_dist = m("MAXIMUM", radial, m("MULTIPLY", radial, -5.0))
    veil = g.ramp(m("DIVIDE", outer_dist, .058), [(0, 1), (.25, .45), (.65, .08), (1, 0)], "微弱外晕")

    # Spectral: white core + delicate pink/cyan/violet iridescent fringe along the arc.
    spec_aura = g.ramp(m("ADD", .5, m("MULTIPLY", cross, .5)),
                       [(0, (1.0, .16, .62)), (.38, (.58, .22, 1.0)), (.68, (.08, .88, 1.0)), (1, (.96, .24, .78))],
                       "细边光谱")
    core_col = g.mix_vec(scheme, (1.0, .96, 1.0), hot_core_color(g, main_col, .60))
    aura_col = g.mix_vec(scheme, spec_aura, glow_col)

    rim = v("SCALE", core_col, m("MULTIPLY", 18.0, core))
    rim = v("ADD", rim, v("SCALE", aura_col, m("MULTIPLY", 4.2, aura)))
    rim = v("ADD", rim, v("SCALE", aura_col, m("MULTIPLY", 1.35, veil)))
    rim = v("SCALE", rim, side_boost)

    ring = inner_ring_emission(g, b, scheme, main_col, strength=1.2)
    return dict(emission=v("ADD", ring, rim), cover=None)


def style_multi_ring(g, ctx):
    """多重细环: 3-4 thin glowing gyroscope-like rings, slightly tilted and offset."""
    m, v = g.scalar, g.vector
    b, align, cross = ctx["b"], ctx["align"], ctx["cross"]
    thickness, scheme = ctx["thickness"], ctx["scheme"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]

    t = m("MAXIMUM", thickness, .15)
    t_off = m("MINIMUM", t, 2.2)  # keep offsets inside shell even at high thickness
    # Rotated picture-space coordinates aligned with RING_ANGLE
    pa = m("MULTIPLY", b, align)
    pp = m("MULTIPLY", b, cross)

    core_cust = hot_core_color(g, main_col, .62)
    inner_edge_cust = g.mix_vec(.35, core_cust, (.65, .96, 1.0))  # crisp pale white-cyan inner rim

    # Ring 0: tight inner anchor ring hugging the black disc (ref_violet_holes_rock)
    r0_d = m("DIVIDE", m("SUBTRACT", b, 1.045), t)
    r0_core = g.lobe(r0_d, .0055, "内贴环芯")
    r0_glow = g.lobe(m("SUBTRACT", r0_d, .016), .036, "内贴环厚晕")
    r0_c = g.mix_vec(scheme, (.75, .96, 1.0), inner_edge_cust)
    r0_g = g.mix_vec(scheme, (.68, .22, 1.0), glow_col)
    total = v("ADD", v("SCALE", r0_c, m("MULTIPLY", 18.0, r0_core)),
                     v("SCALE", r0_g, m("MULTIPLY", 5.2, r0_glow)))

    # 3 tilted, offset gyroscope hoops leaning toward RING_ANGLE (ref_violet_pillar)
    hoops = [
        # (label, ox, oy, rot_deg, sx, sy, width, energy, spec_core, spec_glow)
        ("陀螺细环1", .072,  .018,  20.0, 1.165, 1.055, .0062, 15.5, (1.0, .82, .96), (1.0, .08, .56)),
        ("陀螺细环2", .052, -.044, -27.0, 1.215, 1.072, .0058, 14.0, (.78, .92, 1.0), (.18, .48, 1.0)),
        ("陀螺细环3", .096,  .034,  44.0, 1.275, 1.100, .0052, 11.5, (.92, 1.0, .88), (.10, .92, .68)),
    ]
    for label, ox, oy, rot_deg, sx, sy, w_base, energy, sp_core, sp_glow in hoops:
        rad = math.radians(rot_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        dx = m("SUBTRACT", pa, m("MULTIPLY", ox, t_off))
        dy = m("SUBTRACT", pp, m("MULTIPLY", oy, t_off))
        u_rot = m("ADD", m("MULTIPLY", dx, ca), m("MULTIPLY", dy, sa))
        v_rot = m("SUBTRACT", m("MULTIPLY", dy, ca), m("MULTIPLY", dx, sa))
        # Scale ellipse expansion gently with thickness while keeping inside > 1.03
        sx_eff = m("ADD", 1.03, m("MULTIPLY", sx - 1.03, t_off))
        sy_eff = m("ADD", 1.03, m("MULTIPLY", sy - 1.03, t_off))
        du = m("DIVIDE", u_rot, sx_eff)
        dv = m("DIVIDE", v_rot, sy_eff)
        ell = m("SQRT", m("ADD", m("MULTIPLY", du, du), m("MULTIPLY", dv, dv)))
        dist = m("DIVIDE", m("SUBTRACT", ell, 1.0), t)

        # Brighter on the leaning/front side of the tilted hoop
        front = m("ADD", .78, m("MULTIPLY", .44, align))
        c_lobe = g.lobe(dist, w_base, label + "芯")
        g_lobe = g.lobe(dist, w_base * 4.4, label + "晕")
        c_col = g.mix_vec(scheme, sp_core, core_cust)
        g_col = g.mix_vec(scheme, sp_glow, glow_col)
        hoop_em = v("ADD", v("SCALE", c_col, m("MULTIPLY", energy, c_lobe)),
                           v("SCALE", g_col, m("MULTIPLY", energy * .30, g_lobe)))
        total = v("ADD", total, v("SCALE", hoop_em, front))

    # Rich enveloping soft halo aura around the ring bundle
    aura_d = m("DIVIDE", m("MAXIMUM", m("SUBTRACT", b, 1.12), m("MULTIPLY", m("SUBTRACT", b, 1.12), -3.2)), t_off)
    aura = g.ramp(m("DIVIDE", aura_d, .34), [(0, 1), (.20, .62), (.50, .20), (.80, .035), (1, 0)], "外围柔光")
    aura_col = g.mix_vec(scheme, (.74, .22, 1.0), glow_col)
    aura_boost = m("ADD", .85, m("MULTIPLY", .35, align))
    total = v("ADD", total, v("SCALE", aura_col, m("MULTIPLY", m("MULTIPLY", aura, 3.0), aura_boost)))

    cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, 1.045), 62)), [(0, 1), (1, 0)], "多重细环暗盘")
    ring = inner_ring_emission(g, b, scheme, main_col, strength=.85)
    return dict(emission=v("ADD", ring, total), cover=cover)


def style_accretion(g, ctx):
    """吸积光带: crisp photon inner ring + dark moat + prominent flowing orbital strand band + thin outer edge."""
    m, v = g.scalar, g.vector
    b, align, radial_dir = ctx["b"], ctx["align"], ctx["radial_dir"]
    thickness, scheme = ctx["thickness"], ctx["scheme"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]

    t = m("MAXIMUM", thickness, .15)
    # Tight crisp photon inner ring right at the black disc edge (ref_wrap_orange_marked & ref_inner_ring_marked)
    inner_d = m("DIVIDE", m("SUBTRACT", b, 1.008), t)
    photon = g.lobe(inner_d, .0048, "光子内细环")
    photon_glow = g.lobe(inner_d, .014, "光子内环柔光")
    p_col = g.mix_vec(scheme, (1.0, .92, .98), hot_core_color(g, main_col, .72))
    total = v("ADD", v("SCALE", p_col, m("MULTIPLY", 15.5, photon)),
                     v("SCALE", g.mix_vec(scheme, (1.0, .30, .72), glow_col), m("MULTIPLY", 2.2, photon_glow)))

    # Prominent multi-strand accretion band starting outside a clean narrow dark moat (b ~ 1.055)
    band_w = m("MULTIPLY", m("ADD", .34, m("MULTIPLY", .11, align)), m("MINIMUM", t, 2.2))
    u = m("DIVIDE", m("SUBTRACT", b, 1.055), band_w)
    orbit = v("SCALE", radial_dir, 1.25)

    def noise(w, scale, detail, label):
        return g.node("ShaderNodeTexNoise", label, [("Vector", orbit), ("W", w),
                      ("Scale", scale), ("Detail", detail)], noise_dimensions="4D").outputs["Fac"]

    # Two frequency tiers of seamless orbital plasma filaments
    drift = noise(m("MULTIPLY", u, 4.2), 1.0, .6, "流束缓变")
    phase_a = m("ADD", m("MULTIPLY", u, 32.0), m("MULTIPLY", drift, 10.0))
    phase_b = m("ADD", m("MULTIPLY", u, 68.0), m("MULTIPLY", drift, 18.0))
    fine_n = noise(m("MULTIPLY", u, 13.0), 1.35, .8, "丝束密度")
    coarse_sig = m("ADD", m("MULTIPLY", m("SINE", phase_a), .34), fine_n)
    fine_sig = m("ADD", m("MULTIPLY", m("SINE", phase_b), .28), fine_n)

    ribbons = g.ramp(coarse_sig, [(.22, 0), (.46, .18), (.68, .68), (.86, 1.0)], "高温主光丝")
    threads = g.ramp(fine_sig, [(.44, 0), (.64, .12), (.78, .62), (.90, 1.0)], "细亮丝芯")
    clump = g.ramp(noise(m("MULTIPLY", u, 6.2), 1.1, .5, "沿环明暗"), [(.22, .32), (.52, .75), (.80, 1.0)], "亮暗起伏")

    # Band radial envelope: sharp onset after the dark moat, peaks inner-mid, tapers cleanly outward
    env = g.ramp(u, [(0.0, 0.0), (.05, .82), (.18, 1.0), (.55, .74), (.82, .28), (1.0, 0.0)], "光带包络")
    bed = g.ramp(u, [(0.0, 0.0), (.08, .55), (.30, .82), (.68, .35), (1.0, 0.0)], "等离子体底辉")
    dir_boost = m("ADD", .78, m("MULTIPLY", .44, align))
    amp = m("MULTIPLY", m("MULTIPLY", env, clump), dir_boost)

    # Colour ramp across u (in 叠色: white-cyan inner -> hot pink-magenta mid -> violet outer)
    spec_hi = g.ramp(u, [(0.0, (.85, .98, 1.0)), (.28, (1.0, .86, .96)), (.65, (1.0, .28, .72)), (1.0, (.56, .20, 1.0))], "叠色丝芯")
    spec_lo = g.ramp(u, [(0.0, (.12, .78, 1.0)), (.42, (1.0, .06, .48)), (1.0, (.44, .12, 1.0))], "叠色底辉")
    cust_hi = hot_core_color(g, main_col, .52)
    cust_mid = main_col
    cust_lo = glow_col

    hi_col = g.mix_vec(scheme, spec_hi, cust_hi)
    mid_col = g.mix_vec(scheme, spec_hi, cust_mid)
    lo_col = g.mix_vec(scheme, spec_lo, cust_lo)

    strand_em = v("ADD", v("SCALE", hi_col, m("MULTIPLY", threads, 9.5)),
                         v("SCALE", mid_col, m("MULTIPLY", ribbons, 4.6)))
    total = v("ADD", total, v("SCALE", strand_em, amp))
    total = v("ADD", total, v("SCALE", lo_col, m("MULTIPLY", m("MULTIPLY", bed, dir_boost), 1.9)))

    # Crisp thin outer boundary edge capping the accretion band
    outer_edge = g.lobe(m("SUBTRACT", u, .92), .024, "吸积外细边")
    oe_col = g.mix_vec(scheme, (1.0, .62, .92), hot_core_color(g, main_col, .35))
    total = v("ADD", total, v("SCALE", oe_col, m("MULTIPLY", m("MULTIPLY", outer_edge, dir_boost), 3.8)))

    # Soft outer glow spilling gently past the outer edge
    out_d = m("MAXIMUM", m("SUBTRACT", u, .85), m("MULTIPLY", m("SUBTRACT", u, .85), -3.0))
    out_halo = g.ramp(m("DIVIDE", out_d, .55), [(0, 1), (.30, .40), (.70, .07), (1, 0)], "吸积外柔光")
    total = v("ADD", total, v("SCALE", lo_col, m("MULTIPLY", m("MULTIPLY", out_halo, dir_boost), 1.45)))

    cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, 1.008), 64)), [(0, 1), (1, 0)], "吸积暗盘")
    return dict(emission=total, cover=cover)


def style_layered(g, ctx):
    """层叠光晕: round multi-layer soft halo (ref_layered_red, completely circular, brushed streaks)."""
    m, v = g.scalar, g.vector
    b, align, radial_dir = ctx["b"], ctx["align"], ctx["radial_dir"]
    thickness, scheme = ctx["thickness"], ctx["scheme"]
    main_col, glow_col, inner_col = ctx["main_col"], ctx["glow_col"], ctx["inner_col"]

    # Round all the way around; RING_ANGLE gently boosts thickness & brightness on one side.
    t_eff = m("MULTIPLY", m("MAXIMUM", thickness, .20), m("ADD", .92, m("MULTIPLY", .16, align)))
    # Clamp outer radial expansion gently so the wide outer haze finishes before CORE_SHELL = 2.18.
    r = m("DIVIDE", m("SUBTRACT", b, 1.0), m("MINIMUM", t_eff, 1.65))
    side_amp = m("ADD", .84, m("MULTIPLY", .34, align))

    # Soft brushed circumferential streaks (smooth orbital brushstrokes, NOT crisp hard lines).
    orbit = v("SCALE", radial_dir, .50)
    b_low = g.node("ShaderNodeTexNoise", "宽幅刷纹", [("Vector", orbit), ("W", m("MULTIPLY", r, 11.0)),
                   ("Scale", .72), ("Detail", 1.5)], noise_dimensions="4D").outputs["Fac"]
    b_mid = g.node("ShaderNodeTexNoise", "细腻刷纹", [("Vector", orbit), ("W", m("MULTIPLY", r, 28.0)),
                   ("Scale", 1.05), ("Detail", 1.8)], noise_dimensions="4D").outputs["Fac"]
    brush_mix = m("ADD", m("MULTIPLY", b_low, .55), m("MULTIPLY", b_mid, .45))
    brush_soft = m("ADD", .40, m("MULTIPLY", brush_mix, 1.24))
    brush_haze = m("ADD", .22, m("MULTIPLY", brush_mix, 1.62))

    # --- Layer 1: thin bright pink-white inner ring right at the black disc (r ~ 0.008) ---
    in_core = g.lobe(m("SUBTRACT", r, .008), .0068, "内粉白细环")
    in_halo = g.lobe(m("SUBTRACT", r, .012), .022, "内环柔粉边")
    in_c = g.mix_vec(scheme, (1.0, .90, .96), hot_core_color(g, main_col, .65))
    in_h = g.mix_vec(scheme, (1.0, .38, .62), main_col)
    total = v("ADD", v("SCALE", in_c, m("MULTIPLY", 15.0, in_core)),
                     v("SCALE", in_h, m("MULTIPLY", 3.4, in_halo)))

    # --- Layer 2: dark gap with faint cool blue-grey haze (r ~ 0.025 .. 0.18) ---
    gap_env = g.ramp_range(r, 0.0, 0.24, [(0.020, 0.0), (.065, .78), (.115, 1.0), (.170, .52), (.225, 0.0)], "暗隙冷雾")
    gap_spec = (.15, .30, .60)
    gap_cust = v("SCALE", g.mix_vec(.45, inner_col, glow_col), .75)
    gap_col = g.mix_vec(scheme, gap_spec, gap_cust)
    total = v("ADD", total, v("SCALE", gap_col, m("MULTIPLY", m("MULTIPLY", gap_env, brush_soft), .52)))

    # --- Layer 3: thick temperature-graded band (blue -> hot white -> pink -> deep red) ---
    blue_lip = g.lobe(m("SUBTRACT", r, .205), .044, "蓝光内沿")
    hot_core = g.lobe(m("SUBTRACT", r, .275), .058, "炽白主带")
    pink_mid = g.lobe(m("SUBTRACT", r, .385), .094, "柔粉过渡带")
    red_body = g.lobe(m("SUBTRACT", r, .525), .142, "深红主带")

    c_blue = g.mix_vec(scheme, (.14, .56, 1.0), g.mix_vec(.35, main_col, glow_col))
    c_hot = g.mix_vec(scheme, (.92, .97, 1.0), hot_core_color(g, main_col, .68))
    c_pink = g.mix_vec(scheme, (1.0, .30, .40), main_col)
    c_red = g.mix_vec(scheme, (.84, .06, .09), glow_col)

    band = v("SCALE", c_blue, m("MULTIPLY", 4.8, blue_lip))
    band = v("ADD", band, v("SCALE", c_hot, m("MULTIPLY", 8.6, hot_core)))
    band = v("ADD", band, v("SCALE", c_pink, m("MULTIPLY", 3.6, pink_mid)))
    band = v("ADD", band, v("SCALE", c_red, m("MULTIPLY", 1.75, red_body)))
    band_gate = g.ramp_range(r, 0.12, 0.19, [(.12, 0.0), (.19, 1.0)], "暗隙隔离")
    total = v("ADD", total, v("SCALE", band, m("MULTIPLY", m("MULTIPLY", band_gate, brush_soft), side_amp)))

    # --- Layer 4: wide faint brushed outer haze reaching ~1.5-2.10x disc radius ---
    shell_fade = g.ramp_range(b, 1.84, 2.16, [(1.84, 1.0), (2.06, .28), (2.16, 0.0)], "远雾平滑截断")
    haze_env = g.ramp_range(r, 0.40, 1.22, [(.40, 0.0), (.58, 1.0), (.78, .60), (.98, .26), (1.20, 0.0)], "远红柔雾")
    haze_col = g.mix_vec(scheme, (.72, .05, .07), v("SCALE", glow_col, .82))
    haze_w = m("MULTIPLY", m("MULTIPLY", haze_env, shell_fade), m("MULTIPLY", brush_haze, side_amp))
    total = v("ADD", total, v("SCALE", haze_col, m("MULTIPLY", haze_w, 1.08)))

    cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, 1.005), 68)), [(0, 1), (1, 0)], "层叠暗盘")
    return dict(emission=total, cover=cover)


def style_concentric(g, ctx):
    """同心虹环: dark disc, pointed eye-wing inner bright ring, smoky translucent concentric rings,
    thin-film iridescent fringes, and opposite bright glints with warm wing-tip accents."""
    m, v = g.scalar, g.vector
    b, align, cross = ctx["b"], ctx["align"], ctx["cross"]
    thickness, scheme = ctx["thickness"], ctx["scheme"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]

    t_scale = m("MINIMUM", m("MAXIMUM", thickness, .30), 1.35)
    be = m("ADD", 1.0, m("DIVIDE", m("SUBTRACT", b, 1.0), t_scale))

    # --- 1. Concentric translucent smoky-grey rings (cover + subtle pale metallic sheen) ---
    disc_cov = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, 1.00), 68)), [(0, 1.0), (1, 0.0)], "中心黑盘")
    ring_cov = g.ramp_range(be, 1.00, 2.02, [
        (1.00, .52), (1.18, .44), (1.25, .18), (1.32, .62),
        (1.48, .56), (1.60, .28), (1.68, .56), (1.88, .48), (1.96, .08), (2.02, 0.0)
    ], "同心半透遮光")
    cover = m("MAXIMUM", disc_cov, ring_cov)

    ring_sheen_prof = g.ramp_range(be, 1.00, 2.00, [
        (1.00, 0.0), (1.03, .16), (1.17, .22), (1.23, .09), (1.29, .02),
        (1.36, .14), (1.50, .20), (1.60, .06), (1.67, .02),
        (1.72, .16), (1.86, .20), (1.94, .05), (2.00, 0.0)
    ], "同心灰环质感")
    ring_ang = m("ADD", .72, m("MULTIPLY", .36, m("ABSOLUTE", cross)))
    sheen_col = g.mix_vec(scheme, (.42, .44, .48), v("SCALE", g.mix_vec(.55, main_col, (.5, .5, .5)), .46))
    total = v("SCALE", sheen_col, m("MULTIPLY", ring_sheen_prof, ring_ang))

    # --- 2. Innermost bright ring swelling into two opposite pinched eye-wing bulges ---
    pole = m("ABSOLUTE", align)
    wing_t = g.clamp01(m("DIVIDE", m("SUBTRACT", pole, .76), .24))
    wing_in = m("POWER", wing_t, 2.3)
    wing_out = m("POWER", wing_t, 4.2)

    inner_ring = g.lobe(m("SUBTRACT", be, 1.24), .014, "内亮环")
    r_in = m("SUBTRACT", 1.24, m("MULTIPLY", .245, wing_in))
    r_out = m("ADD", 1.24, m("MULTIPLY", .38, wing_out))
    above_in = g.ramp(m("DIVIDE", m("SUBTRACT", be, m("SUBTRACT", r_in, .012)), .024), [(0, 0), (1, 1)], "眼翼内界")
    below_out = g.ramp(m("DIVIDE", m("SUBTRACT", m("ADD", r_out, .014), be), .028), [(0, 0), (1, 1)], "眼翼外界")
    wing_mask = m("MULTIPLY", m("MULTIPLY", above_in, below_out),
                  g.ramp(wing_t, [(0.0, 0.0), (.18, .30), (.52, .92), (1.0, 1.0)], "眼翼包络"))
    wing_col = g.mix_vec(scheme, (1.0, .94, .84), hot_core_color(g, main_col, .65))
    total = v("ADD", total, v("SCALE", wing_col, m("MULTIPLY", 8.2, inner_ring)))
    total = v("ADD", total, v("SCALE", wing_col, m("MULTIPLY", 5.8, wing_mask)))

    # Crisp bright outer ring rim at be = 1.92
    outer_rim = g.lobe(m("SUBTRACT", be, 1.92), .014, "外亮细环")
    outer_col = g.mix_vec(scheme, (1.0, .96, .90), hot_core_color(g, main_col, .55))
    total = v("ADD", total, v("SCALE", outer_col, m("MULTIPLY", 6.2, outer_rim)))

    # --- 3. Thin-film iridescent rainbow fringes (CD-like) on ring edges ---
    not_wing = m("SUBTRACT", 1.0, m("MULTIPLY", wing_mask, .65))
    film_mod = m("ADD", .72, m("MULTIPLY", .28, m("SINE", m("MULTIPLY", cross, 3.5))))
    for r_edge, amp_edge, tag in [(1.24, 1.0, "内虹"), (1.92, .95, "外虹")]:
        for off, sp_rgb, cust_mix in [
            (-.032, (.22, .20, 1.0), 0.0),
            (-.014, (.04, .96, .42), 0.35),
            (+.014, (1.0, .78, .08), 0.70),
            (+.030, (1.0, .14, .22), 1.0),
        ]:
            fl = g.lobe(m("SUBTRACT", be, r_edge + off), .011, tag)
            cust_f = g.mix_vec(cust_mix, glow_col, main_col)
            f_col = g.mix_vec(scheme, sp_rgb, cust_f)
            w_f = m("MULTIPLY", m("MULTIPLY", fl, amp_edge * 4.0), m("MULTIPLY", not_wing, film_mod))
            total = v("ADD", total, v("SCALE", f_col, w_f))

    # --- 4. Small warm red-orange glints right at the pointed wing tips ---
    tip_az = m("POWER", g.clamp01(m("DIVIDE", m("SUBTRACT", pole, .94), .06)), 1.6)
    tip_rad = g.lobe(m("SUBTRACT", be, 1.63), .030, "翼尖红闪")
    tip_in = g.lobe(m("SUBTRACT", be, 1.03), .024, "内缘红闪")
    tip_col = g.mix_vec(scheme, (1.0, .16, .02), glow_col)
    total = v("ADD", total, v("SCALE", tip_col, m("MULTIPLY", m("ADD", m("MULTIPLY", tip_rad, 7.2),
                                                                       m("MULTIPLY", tip_in, 4.2)), tip_az)))

    # --- 5. Two very bright specular glints with soft flare along the RING_ANGLE axis ---
    for sign, label, e_core, e_flare in [(1.0, "主高光", 15.0, 2.4), (-1.0, "副高光", 9.0, 1.5)]:
        s_align = m("MULTIPLY", align, sign)
        az_tight = m("POWER", g.clamp01(m("DIVIDE", m("SUBTRACT", s_align, .93), .07)), 2.8)
        az_wide = m("POWER", g.clamp01(m("DIVIDE", m("SUBTRACT", s_align, .76), .24)), 2.4)
        rad_tight = g.lobe(m("SUBTRACT", be, 1.32), .046, label + "核")
        rad_wide = g.lobe(m("SUBTRACT", be, 1.34), .165, label + "耀斑")
        g_core_c = g.mix_vec(scheme, (1.0, .97, .92), hot_core_color(g, main_col, .78))
        g_flare_c = g.mix_vec(scheme, (1.0, .86, .74), g.mix_vec(.45, glow_col, (1.0, .95, .90)))
        total = v("ADD", total, v("SCALE", g_core_c, m("MULTIPLY", m("MULTIPLY", az_tight, rad_tight), e_core)))
        total = v("ADD", total, v("SCALE", g_flare_c, m("MULTIPLY", m("MULTIPLY", az_wide, rad_wide), e_flare)))

    shell_fade = g.ramp_range(b, 1.98, 2.16, [(1.98, 1.0), (2.16, 0.0)], "外缘平滑截断")
    return dict(emission=v("SCALE", total, shell_fade), cover=cover)


STYLE_BUILDERS = {
    "SPLIT": style_split,
    "THIN_EDGE": style_thin_edge,
    "MULTI_RING": style_multi_ring,
    "ACCRETION": style_accretion,
    "LAYERED": style_layered,
    "CONCENTRIC": style_concentric,
}


def build_core_shader(g, style_id):
    """Build a dedicated, lean ShaderNodeTree for a single ring style."""
    m, v = g.scalar, g.vector
    geo = g.node("ShaderNodeNewGeometry", "正面交点")
    b, closest = g.ray_coordinates(geo)
    radial_dir = v("NORMALIZE", closest)

    # Picture-space direction around the black hole centre (0 deg = top, clockwise).
    closest_cam = g.transform(closest, "OBJECT", "CAMERA", "VECTOR")
    cam_xy = g.node("ShaderNodeSeparateXYZ", "画面方位", [(0, closest_cam)])
    rx, ry = cam_xy.outputs["X"], cam_xy.outputs["Y"]
    rlen = m("MAXIMUM", m("SQRT", m("ADD", m("MULTIPLY", rx, rx), m("MULTIPLY", ry, ry))), 1e-6)
    ux, uy = m("DIVIDE", rx, rlen), m("DIVIDE", ry, rlen)
    phi = m("MULTIPLY", g.attribute(P.RING_ANGLE), math.pi / 180.0)
    tx, ty = m("SINE", phi), m("COSINE", phi)
    align = m("ADD", m("MULTIPLY", ux, tx), m("MULTIPLY", uy, ty))
    cross = m("SUBTRACT", m("MULTIPLY", ux, ty), m("MULTIPLY", uy, tx))

    scheme = g.attribute(P.SCHEME_ATTR)
    main_col = g.attribute(P.MAIN_COL_ATTR, "Color")
    glow_col = g.attribute(P.GLOW_COL_ATTR, "Color")
    inner_col = g.attribute(P.INNER_COL_ATTR, "Color")
    thickness = g.attribute(P.RING_THICKNESS)
    brightness = g.attribute(P.BRIGHT)

    ctx = dict(
        geo=geo, b=b, closest=closest, radial_dir=radial_dir,
        align=align, cross=cross, thickness=thickness,
        scheme=scheme, main_col=main_col, glow_col=glow_col, inner_col=inner_col,
    )
    res = STYLE_BUILDERS[style_id](g, ctx)
    combined = res["emission"]
    cover = res.get("cover")
    if cover is None:
        cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, P.CREST), 58)),
                       [(0, 1), (1, 0)], "外缘透射过渡")

    # Interior transmission tint & deep dark volume (respects 内部色 in 自定义).
    local = g.transform(geo.outputs["Position"], "WORLD", "OBJECT")
    clear = m("POWER", g.attribute(P.CLEAR), 3)
    depth_spec = g.ramp(b, [(0, (.46, .19, .31)), (.68, (.50, .20, .36)),
                            (.88, (.67, .26, .55)), (1, (.84, .36, .78))], "酒紫透射")
    inner_boost = g.ramp(b, [(0, .75), (.72, .88), (1.0, 1.25)], "内部色径向提亮")
    depth_cust = v("SCALE", v("ADD", inner_col, (.08, .08, .08)), inner_boost)
    depth = g.mix_vec(scheme, depth_spec, depth_cust)

    # Optional 晶体面 (large flat low-poly crystal facets inside the dark disc, ref_rim_crystal_dome).
    # Stronger near the rim and upper half, fading gently toward the dark centre; static, scales with object.
    crystal_on = g.attribute(P.CRYSTAL_ATTR)
    hit_dir = v("NORMALIZE", local)
    vor_f1 = g.node("ShaderNodeTexVoronoi", "晶体面晶胞",
                    [("Vector", hit_dir), ("Scale", 2.85), ("Randomness", .90)],
                    voronoi_dimensions="3D", feature="F1").outputs["Color"]
    vor_edge = g.node("ShaderNodeTexVoronoi", "晶体面棱线",
                      [("Vector", hit_dir), ("Scale", 2.85), ("Randomness", .90)],
                      voronoi_dimensions="3D", feature="DISTANCE_TO_EDGE").outputs["Distance"]
    f_rgb = g.node("ShaderNodeSeparateColor", "晶面冷暖明暗", [(0, vor_f1)])
    f_val, f_warm = f_rgb.outputs["Red"], f_rgb.outputs["Green"]
    edge_hi = g.ramp_range(vor_edge, 0.0, 0.024, [(0.0, 1.0), (.008, .28), (.024, 0.0)], "棱线微高光")

    # Radial envelope: very faint at the centre (keeps hole dark), clearer toward the rim.
    cryst_rad = g.ramp_range(b, 0.0, 1.06, [(0.0, .05), (.42, .14), (.74, .56), (.96, 1.0), (1.06, 0.0)], "晶面径向衰减")
    top_bias = m("ADD", .48, m("MULTIPLY", .52, g.clamp01(m("ADD", m("MULTIPLY", uy, .80), .52))))
    cryst_mask = m("MULTIPLY", m("MULTIPLY", crystal_on, cover), m("MULTIPLY", cryst_rad, top_bias))

    # Subtle per-facet brightness & warmth variation (cool violet-slate vs warm rose-amber)
    cool_spec = (.36, .26, .62)
    warm_spec = (.90, .44, .46)
    cool_cust = g.mix_vec(.35, inner_col, glow_col)
    warm_cust = g.mix_vec(.55, main_col, (1.0, .86, .78))
    f_cool = g.mix_vec(scheme, cool_spec, cool_cust)
    f_warm_col = g.mix_vec(scheme, warm_spec, warm_cust)
    facet_tint = g.mix_vec(f_warm, f_cool, f_warm_col)

    # Modulate transmission slightly per facet when 内部透明度 > 0 (like sunlit translucent crystal dome)
    trans_mod = m("ADD", 1.0, m("MULTIPLY", cryst_mask, m("MULTIPLY", m("SUBTRACT", f_val, .45), .62)))
    depth = v("SCALE", depth, trans_mod)
    depth = g.mix_vec(clear, depth, (1.0, 1.0, 1.0))

    tint = v("ADD", v("SCALE", (1, 1, 1), m("SUBTRACT", 1, cover)),
             v("SCALE", depth, m("MULTIPLY", cover, clear)))
    filtered = g.shader("BsdfTransparent", "掠射透光", tint)

    mask = m("LESS_THAN", b, 1.0)
    trans = g.shader("BsdfTransparent", "透过")
    eye = g.transform((0, 0, 0), "CAMERA", "OBJECT")
    inside = m("LESS_THAN", v("LENGTH", eye), P.CARRIER / P.VISIBLE)
    straight = m("MAXIMUM", inside, mask)
    body = deflected(g, geo, b, straight, filtered, tint)

    vol_spec = g.ramp(b, [(0, (.0032, .0008, .0020)), (.58, (.007, .0014, .005)),
                          (.84, (.012, .0023, .009)), (.92, (.016, .0025, .013)),
                          (.968, (.014, .0022, .013)), (1, (.024, .003, .028))], "内核与暗环")
    vol_prof = g.ramp(b, [(0, .010), (.60, .022), (.88, .042), (1.0, .070)], "自定义内核亮度")
    vol_cust = v("SCALE", inner_col, vol_prof)
    volume = g.mix_vec(scheme, vol_spec, vol_cust)

    # Faint facet radiance + whisper-thin edge sheen (visible even at 内部透明度 0 while centre stays dark).
    facet_luma = m("ADD", .004, m("MULTIPLY", f_val, .044))
    facet_em = v("ADD", v("SCALE", facet_tint, facet_luma),
                        v("SCALE", g.mix_vec(.45, facet_tint, (1.0, .92, .96)), m("MULTIPLY", edge_hi, .012)))
    cryst_em = v("SCALE", facet_em, m("MULTIPLY", cryst_mask, m("ADD", .65, m("MULTIPLY", brightness, .35))))

    em_col = v("ADD", v("SCALE", combined, brightness),
               v("ADD", v("SCALE", volume, m("MULTIPLY", cover, m("SUBTRACT", 1, clear))), cryst_em))
    light = g.shader("Emission", "芯光与内部深度", em_col, 1)

    carrier = m("GREATER_THAN", v("LENGTH", local), (P.CORE_SHELL + P.CARRIER) / (2 * P.VISIBLE))
    transmission = g.node("ShaderNodeLightPath", "已透射光线").outputs["Is Transmission Ray"]
    outer_hit = m("MULTIPLY", m("SUBTRACT", 1, inside),
                  m("MAXIMUM", m("SUBTRACT", 1, mask), transmission))
    physical = m("LESS_THAN", v("LENGTH", local), (P.CONTACT_B + P.CORE_SHELL) / (2 * P.VISIBLE))

    # Contact glow where scene geometry intersects the physical boundary.
    probe = v("LENGTH", g.transform((.069 / P.VISIBLE, 0, 0), "OBJECT", "WORLD", "VECTOR"))
    proximity = g.node("ShaderNodeAmbientOcclusion", "接触面的邻近遮挡",
                       [("Distance", probe)], samples=12).outputs["AO"]
    direction = v("NORMALIZE", g.transform(local, "OBJECT", "WORLD", "VECTOR"))
    contact = m("MULTIPLY", m("SUBTRACT", 1, proximity), 3.4)
    enabled = m("MULTIPLY", physical, g.attribute(P.LIGHT))
    c_hue = g.mix_vec(scheme, contact_hue_spectral(g, direction, 0, style_id), glow_col)
    contact_light = g.shader("Emission", "接触面辉光", c_hue, m("MULTIPLY", contact, brightness))
    gated_contact = g.node("ShaderNodeMixShader", "实物交界面上的接触光",
                           [(0, enabled), (2, contact_light)]).outputs[0]
    light = g.shader("AddShader", "表面发光", light, gated_contact)

    mid_hit = m("MULTIPLY", inside, m("SUBTRACT", 1, mask))
    inner_hit = m("SUBTRACT", 1, m("MAXIMUM", outer_hit, mid_hit))
    skip = m("MAXIMUM", m("ABSOLUTE", m("SUBTRACT", carrier, outer_hit)),
                         m("ABSOLUTE", m("SUBTRACT", physical, inner_hit)))
    skip = m("MAXIMUM", skip, m("MAXIMUM", geo.outputs["Backfacing"], m("GREATER_THAN", b, P.CORE_SHELL)))
    return g.shader("MixShader", "只绘正面", skip,
                    g.shader("AddShader", "核心与环带", body, light), trans)


def lens_shader(g):
    geo = g.node("ShaderNodeNewGeometry", "外壳交点")
    b, _ = g.ray_coordinates(geo)
    eye = g.transform((0, 0, 0), "CAMERA", "OBJECT")
    inside = g.scalar("LESS_THAN", g.vector("LENGTH", eye), P.CARRIER / P.VISIBLE)
    straight = g.scalar("MAXIMUM", inside, geo.outputs["Backfacing"])
    straight = g.scalar("MAXIMUM", straight, g.scalar("LESS_THAN", b, P.CORE_SHELL))
    return deflected(g, geo, b, straight, g.shader("BsdfTransparent", "直通"))


def drive(owner, path, sphere, expression, **sources):
    d = owner.driver_add(path).driver
    for name, data_path in sources.items():
        var = d.variables.new()
        var.name = name
        var.type = "SINGLE_PROP"
        var.targets[0].id = sphere
        var.targets[0].data_path = data_path
    d.expression = expression


def light_profile(lamp, sphere):
    """Per-black-hole spherical point light whose colour tracks 辉光色 or style spectral glow."""
    lamp.use_nodes = True
    tree = lamp.node_tree
    tree.nodes.clear()
    g = Graph(tree)
    geo = g.node("ShaderNodeNewGeometry", "球形灯采样")
    length = g.node("ShaderNodeLightPath", "到接收点").outputs["Ray Length"]
    radius = g.node("ShaderNodeValue", "光源半径").outputs[0]
    drive(radius, "default_value", sphere, f"abs(r) * {P.LAMP_B / P.VISIBLE}", r="scale[0]")
    step = g.scalar("DIVIDE", length, radius)
    receiver = g.vector("ADD", geo.outputs["True Normal"], g.vector("SCALE", geo.outputs["Incoming"], step))
    b = g.scalar("MULTIPLY", P.LAMP_B, g.vector("LENGTH", receiver))
    signed = g.scalar("SUBTRACT", b, P.CONTACT_B)
    profile = g.ramp(g.scalar("MULTIPLY", g.scalar("ABSOLUTE", signed), 11),
                     [(0, 1), (.25, .78), (.64, .17), (1, 0)], "边界照度")

    # Synced colour sockets updated cleanly by sync_light_colors(sphere).
    amb_rgb = g.node("ShaderNodeRGB", "环境辉光色", name="BH_AMBIENT_RGB")
    amb_rgb.outputs[0].default_value = (1.0, .46, .82, 1.0)
    con_rgb = g.node("ShaderNodeRGB", "接触主色", name="BH_CONTACT_RGB")
    con_rgb.outputs[0].default_value = (1.0, .05, .45, 1.0)
    use_custom = g.node("ShaderNodeValue", "自定义开关", name="BH_USE_CUSTOM")
    use_custom.outputs[0].default_value = 0.0

    spec_hue = contact_hue_spectral(g, g.vector("NORMALIZE", receiver), signed, "SPLIT")
    hue = g.mix_vec(use_custom.outputs[0], spec_hue, con_rgb.outputs[0])

    gain = g.node("ShaderNodeValue", "接触亮度")
    gain.outputs[0].default_value = 3.8
    power = g.scalar("MULTIPLY", gain.outputs[0], profile)
    ambient = g.ramp(g.scalar("SUBTRACT", b, 1.25),
                     [(0, .025), (.22, .12), (.5, .78), (.8, 1)], "环境光随距离恢复")
    color = g.vector("ADD", g.vector("SCALE", amb_rgb.outputs[0], ambient), g.vector("SCALE", hue, power))
    em = g.shader("Emission", "环境与接触照明", color, 1)
    g.node("ShaderNodeOutputLight", "灯光", [(0, em)])


def sync_light_colors(sphere):
    """Update the child point light's colour nodes to reflect style + scheme + 辉光色."""
    style_id = getattr(sphere, "bh_ring_style", "SPLIT")
    is_custom = (getattr(sphere, "bh_color_scheme", "SPECTRAL") == "CUSTOM")
    if is_custom:
        gc = tuple(sphere.bh_glow_color)
        amb = gc
        con = gc
        use_cust = 1.0
    else:
        gc = P.STYLE_SPECTRAL_GLOW.get(style_id, (1.0, 0.42, 0.80))
        amb = gc
        con = gc
        use_cust = 0.0 if style_id in ("SPLIT", "MULTI_RING", "ACCRETION", "THIN_EDGE") else 1.0

    for child in sphere.children:
        if child.type == "LIGHT" and child.data and child.data.use_nodes:
            nodes = child.data.node_tree.nodes
            if "BH_AMBIENT_RGB" in nodes:
                nodes["BH_AMBIENT_RGB"].outputs[0].default_value = (*amb, 1.0)
            if "BH_CONTACT_RGB" in nodes:
                nodes["BH_CONTACT_RGB"].outputs[0].default_value = (*con, 1.0)
            if "BH_USE_CUSTOM" in nodes:
                nodes["BH_USE_CUSTOM"].outputs[0].default_value = use_cust


def shared_core_material(style_id):
    style_label = P.STYLE_LABELS[style_id]
    label = f"黑洞 · 能源 · {style_label} 0.7.0"
    original = bpy.data.materials.get(label)
    if (original and original.library is None
            and original.get(P.MATERIAL_TAG) == "core"
            and original.get(P.MATERIAL_STYLE_TAG) == style_id):
        return original
    for mat in bpy.data.materials:
        if (mat.library is None and mat.get(P.MATERIAL_TAG) == "core"
                and mat.get(P.MATERIAL_STYLE_TAG) == style_id):
            return mat
    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    tree.interface.new_socket(name="表面", in_out="OUTPUT", socket_type="NodeSocketShader")
    g = Graph(tree)
    g.node("NodeGroupOutput", "表面", [(0, build_core_shader(g, style_id))])
    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "core"
    mat[P.MATERIAL_STYLE_TAG] = style_id
    mat.use_nodes = True
    mat.cycles.emission_sampling = "NONE"
    nodes = mat.node_tree.nodes
    nodes.clear()
    group = nodes.new("ShaderNodeGroup")
    group.node_tree = tree
    out = nodes.new("ShaderNodeOutputMaterial")
    out.target = "CYCLES"
    out.location.x = 240
    mat.node_tree.links.new(group.outputs[0], out.inputs["Surface"])
    return mat


def shared_lens_material():
    label = "黑洞 · 引力壳 0.7.0"
    original = bpy.data.materials.get(label)
    if original and original.library is None and original.get(P.MATERIAL_TAG) == "lens":
        return original
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_TAG) == "lens":
            return mat
    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    tree.interface.new_socket(name="表面", in_out="OUTPUT", socket_type="NodeSocketShader")
    g = Graph(tree)
    g.node("NodeGroupOutput", "表面", [(0, lens_shader(g))])
    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "lens"
    mat.use_nodes = True
    mat.cycles.emission_sampling = "NONE"
    nodes = mat.node_tree.nodes
    nodes.clear()
    group = nodes.new("ShaderNodeGroup")
    group.node_tree = tree
    out = nodes.new("ShaderNodeOutputMaterial")
    out.target = "CYCLES"
    out.location.x = 240
    mat.node_tree.links.new(group.outputs[0], out.inputs["Surface"])
    return mat
