"""Cycles ShaderNodeTree builders for 黑洞能源 0.7.2 (per-style lean graphs + shared layers)."""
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


def deflected(g, geo, b, straight, trans, tint=(1, 1, 1, 1), bump_vec=None):
    """Single-pass Cycles refraction supporting radial bending, 旋涡 (frame-dragging rotation
    about the camera->centre axis), 涟漪 (fold-free radial ripple), 旋涡+涟漪,
    and optional subtle interior surface 凹凸 normal perturbation."""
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

    # Smooth taper: 0.6.0 exact range [1.34..1.72] for NONE; C2 quintic smoothstep [1.12..2.08] for disturbance.
    edge_none = m("DIVIDE", m("SUBTRACT", b, P.TAPER_START), P.LENS_RADIAL - P.TAPER_START)
    taper_none = g.ramp(edge_none, [(0, 1), (1, 0)], "径向边缘归零")
    t_ext = g.clamp01(m("DIVIDE", m("SUBTRACT", b, 1.12), 2.08 - 1.12))
    # C2 quintic smoothstep s5 = 1 - (6t^5 - 15t^4 + 10t^3): zero 1st & 2nd derivative at both ends!
    t2 = m("MULTIPLY", t_ext, t_ext)
    t3 = m("MULTIPLY", t2, t_ext)
    q_poly = m("ADD", m("MULTIPLY", t_ext, m("SUBTRACT", m("MULTIPLY", t_ext, 6.0), 15.0)), 10.0)
    s5 = m("SUBTRACT", 1.0, m("MULTIPLY", t3, q_poly))
    taper = m("ADD", m("MULTIPLY", taper_none, m("SUBTRACT", 1.0, has_disturb)),
                     m("MULTIPLY", s5, has_disturb))

    # Radial lensing strength by disturbance mode:
    # - NONE: classic 0.6.0 P.K = 0.105
    # - SWIRL / SWIRL_RIPPLE: gentle 0.020 so >90 deg polar wrap stays strictly kink-free
    # - RIPPLE only: 0.210 provides a smooth negative-slope radial cushion so bold concentric
    #   ripples (2.5 cycles, amp 0.030 -> ~3x stronger than 0.7.1) stay strictly fold-free (min J > 0.06)!
    is_ripple_only = m("MULTIPLY", has_ripple, m("SUBTRACT", 1.0, has_swirl))
    k_base = m("ADD", m("MULTIPLY", P.K, m("SUBTRACT", 1.0, has_swirl)),
                      m("MULTIPLY", 0.020, has_swirl))
    k_eff = m("ADD", m("MULTIPLY", k_base, m("SUBTRACT", 1.0, is_ripple_only)),
                     m("MULTIPLY", 0.210, is_ripple_only))
    alpha0 = m("MULTIPLY", taper, m("DIVIDE", m("MULTIPLY", g_val, k_eff), m("MAXIMUM", b, 1.0)))

    # Bold, clearly readable, strictly fold-free concentric ring ripples (2.5 crisp cycles across [1.12..2.08]).
    s5_cl = m("MAXIMUM", s5, 0.0)
    rip_env = m("MULTIPLY",
                m("MULTIPLY", m("POWER", m("MAXIMUM", m("SUBTRACT", 1.0, s5_cl), 0.0), 0.45),
                  m("POWER", s5_cl, 0.50)),
                1.93)
    rip_phase = m("MULTIPLY", m("SUBTRACT", b, 1.12), 2.0 * math.pi * 2.5)
    rip_amp = m("ADD", m("MULTIPLY", 0.030, m("SUBTRACT", 1.0, has_swirl)),
                       m("MULTIPLY", 0.014, has_swirl))
    rip_delta = m("MULTIPLY", m("MULTIPLY", g_val, rip_amp),
                  m("MULTIPLY", rip_env, m("SINE", rip_phase)))
    alpha = m("ADD", alpha0, m("MULTIPLY", has_ripple, rip_delta))

    backf = geo.outputs["Backfacing"]
    inward = g.mix_vec(backf, v("SCALE", normal, -1.0), normal)
    tangent = v("NORMALIZE", v("SUBTRACT", inward, v("SCALE", d, v("DOT_PRODUCT", inward, d))))
    bent_rad = v("ADD", v("SCALE", d, m("COSINE", alpha)), v("SCALE", tangent, m("SINE", alpha)))

    # Swirl: strong smooth monotonic polar whirlpool (>120 deg wrap next to disc at gravity=1,
    # C2-smoothly 0 at shell edge b=2.08). Uses ray-local origin so reflections work cleanly too.
    ray_len = g.node("ShaderNodeLightPath", "光线段长").outputs["Ray Length"]
    ray_orig = v("ADD", geo.outputs["Position"], v("SCALE", v("NORMALIZE", inc), ray_len))
    ctr_w = g.transform((0, 0, 0), "OBJECT", "WORLD", "POINT")
    view_axis = v("NORMALIZE", v("SUBTRACT", ctr_w, ray_orig))
    omega = m("MULTIPLY", has_swirl,
              m("MULTIPLY", m("MULTIPLY", g_val, 2.72), m("POWER", m("MAXIMUM", s5, 0.0), 1.35)))
    bent = g.node("ShaderNodeVectorRotate", "旋涡绕视轴旋转",
                  [("Vector", bent_rad), ("Axis", view_axis), ("Angle", omega)],
                  rotation_type="AXIS_ANGLE").outputs["Vector"]

    any_bend = m("ADD", m("ABSOLUTE", alpha), m("ABSOLUTE", omega))
    if bump_vec is not None:
        # Interior surface 凹凸: subtle bounded normal perturbation only inside disc (b < 1.0).
        in_disc = m("LESS_THAN", b, 1.0)
        b_len = v("LENGTH", bump_vec)
        has_bump = m("MULTIPLY", in_disc, m("GREATER_THAN", b_len, 1e-4))
        bent_bump = v("NORMALIZE", v("ADD", d, bump_vec))
        bent = g.mix_vec(has_bump, bent, bent_bump)
        # Allow interior refraction only when bump is active (outside stays governed by straight).
        straight = m("MULTIPLY", straight, m("SUBTRACT", 1.0, has_bump))
        any_bend = m("ADD", any_bend, m("MULTIPLY", b_len, has_bump))

    # On backfaces (e.g. reflection rays starting inside CARRIER on water/close mirror), Cycles
    # flips eta to IOR instead of 1/IOR, so passing 1/IOR avoids total internal reflection.
    ior_eff = m("ADD", m("MULTIPLY", P.IOR, m("SUBTRACT", 1.0, backf)),
                       m("MULTIPLY", 1.0 / P.IOR, backf))
    snell = v("NORMALIZE", v("SUBTRACT", d, v("SCALE", bent, P.IOR)))
    refraction = g.node("ShaderNodeBsdfRefraction", "入壳单次折射",
                        [("Color", tint), ("Roughness", 0), ("IOR", ior_eff), ("Normal", snell)])
    straight = m("MAXIMUM", straight, m("LESS_THAN", any_bend, .000001))
    return g.shader("MixShader", "单次偏折", straight, refraction.outputs[0], trans)


def inner_ring_emission(g, b, scheme, main_col, default_col=(.010, .011, .021), radius=.914, strength=1.0):
    m, v = g.scalar, g.vector
    distance = m("ABSOLUTE", m("SUBTRACT", b, radius))
    prof = g.ramp(m("MULTIPLY", distance, 145), [(0, 1.0), (.45, .76), (1, 0.0)], "内侧细环")
    custom_col = v("SCALE", g.mix_vec(.35, main_col, (1.0, 1.0, 1.0)), .020)
    col = g.mix_vec(scheme, default_col, custom_col)
    return v("SCALE", col, m("MULTIPLY", prof, strength))


def shared_split_arcs_group():
    """Single shared ShaderNodeTree ('黑洞 · 分色细弧 0.7.2') used by all six core styles.
    Renders a clear hierarchy of concentric flowing-colour arcs tightly hugging the silhouette
    outside base_r: one dominant hot magenta/pink-flanked white band, two medium uneven arcs,
    and two faint anti-aliased hairlines with independent angular extents, smooth uneven spacing
    (widest near 光环位置, merging into the main band elsewhere), vivid flowing hues (including
    an orange -> yellow-green -> cyan stretch), and smooth gap control (断口长度 & 断口位置)."""
    label = "黑洞 · 分色细弧 0.7.2"
    existing = bpy.data.node_groups.get(label)
    if existing and existing.type == "SHADER":
        return existing

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    def _in(name, stype, default=0.0):
        s = tree.interface.new_socket(name=name, in_out="INPUT", socket_type=stype)
        if hasattr(s, "default_value"):
            s.default_value = default
        return s

    _in("b", "NodeSocketFloat", 1.12)
    _in("基半径", "NodeSocketFloat", P.CREST)
    _in("ux", "NodeSocketFloat", 0.0)
    _in("uy", "NodeSocketFloat", 1.0)
    _in("align", "NodeSocketFloat", 0.0)
    _in("cross", "NodeSocketFloat", 0.0)
    _in("像素宽", "NodeSocketFloat", 0.0034)
    _in("厚度", "NodeSocketFloat", 1.0)
    _in("开启", "NodeSocketFloat", 0.0)
    _in("断口长度", "NodeSocketFloat", 0.0)
    _in("断口位置", "NodeSocketFloat", P.DEFAULT_ARC_GAP_POS)
    _in("配色", "NodeSocketFloat", 0.0)
    _in("主色", "NodeSocketColor", (1.0, 0.45, 0.80, 1.0))
    _in("辉光色", "NodeSocketColor", (1.0, 0.12, 0.56, 1.0))
    _in("内部色", "NodeSocketColor", (0.48, 0.18, 0.34, 1.0))
    tree.interface.new_socket(name="发光", in_out="OUTPUT", socket_type="NodeSocketColor")

    g = Graph(tree)
    m, v = g.scalar, g.vector
    gin = g.node("NodeGroupInput", "分色细弧输入")

    b = gin.outputs["b"]
    base_r = gin.outputs["基半径"]
    ux = gin.outputs["ux"]
    uy = gin.outputs["uy"]
    align = gin.outputs["align"]
    cross = gin.outputs["cross"]
    px_w = gin.outputs["像素宽"]
    thickness = gin.outputs["厚度"]
    enabled = gin.outputs["开启"]
    gap_deg = gin.outputs["断口长度"]
    gap_pos = gin.outputs["断口位置"]
    scheme = gin.outputs["配色"]
    main_col = gin.outputs["主色"]
    glow_col = gin.outputs["辉光色"]
    inner_col = gin.outputs["内部色"]

    t = m("MAXIMUM", thickness, 0.10)
    radial = m("DIVIDE", m("SUBTRACT", b, base_r), t)
    # Strictly outside the black disc / main rim: zero inside.
    outside_only = g.ramp(m("DIVIDE", radial, 0.0045), [(0.0, 0.0), (1.0, 1.0)], "细弧仅在盘外")

    # Anti-aliasing minimum lobe width in radial units (scales smoothly with view distance / pixel footprint).
    min_w = m("DIVIDE", m("MINIMUM", m("MAXIMUM", px_w, 0.0030), 0.014), t)

    # Picture-space angle relative to 光环位置 (theta_rel = 0 AT 光环位置, strictly 2*pi periodic).
    theta_rel = m("ARCTAN2", cross, align)
    u_rel = m("ADD", m("DIVIDE", theta_rel, 2.0 * math.pi), 0.5)

    # Primary spread peak centered on 光环位置 (align = +1 -> 1.0, opposite -> 0.0).
    align01 = g.clamp01(m("ADD", 0.5, m("MULTIPLY", 0.5, align)))
    spread_main = m("POWER", align01, 1.55)

    # Smooth gap envelope from 断口长度 (0..180 deg) and 断口位置 (picture angle, 0 = top, CW).
    gphi = m("MULTIPLY", gap_pos, math.pi / 180.0)
    gx, gy = m("SINE", gphi), m("COSINE", gphi)
    cos_d = m("MINIMUM", m("MAXIMUM", m("ADD", m("MULTIPLY", ux, gx), m("MULTIPLY", uy, gy)), -0.9999), 0.9999)
    ang_d = m("ARCCOSINE", cos_d)
    half_g = m("MULTIPLY", gap_deg, math.pi / 360.0)
    has_gap = g.clamp01(m("DIVIDE", gap_deg, 3.0))
    fade_w = m("MAXIMUM", m("ADD", m("MULTIPLY", half_g, 0.48), 0.16), 0.001)

    # Custom palette anchors derived strictly from the three picked colours.
    cust_hot = hot_core_color(g, main_col, 0.55)
    cust_deep = g.mix_vec(0.45, glow_col, inner_col)

    # Two distinct vivid flowing-colour palettes (high chromaticity so colours read clearly under AgX
    # in both daylight and dark without washing out to whitish-violet):
    # A) Saturated magenta-pink -> white -> lavender-violet -> hot rose-pink
    stops_pink = [
        (0.00, (1.00, 0.010, 0.42)),  # saturated hot magenta-pink
        (0.20, (1.00, 0.06, 0.62)),   # vivid electric pink
        (0.36, (1.00, 0.72, 0.94)),   # bright pink-white accent
        (0.52, (0.56, 0.12, 1.00)),   # vibrant lavender-violet
        (0.70, (0.88, 0.04, 0.78)),   # rich orchid-magenta
        (0.86, (1.00, 0.015, 0.46)),  # deep hot pink
        (1.00, (1.00, 0.010, 0.42)),  # seamless wrap
    ]
    # B) Pink -> lavender -> vivid warm orange -> yellow-green -> electric cyan -> pink (zoom ref inner line!)
    stops_prism = [
        (0.00, (1.00, 0.015, 0.44)),  # hot magenta-pink
        (0.14, (1.00, 0.76, 0.92)),   # white-pink highlight
        (0.26, (0.54, 0.10, 1.00)),   # lavender-violet
        (0.38, (1.00, 0.04, 0.50)),   # magenta transition
        (0.50, (1.00, 0.28, 0.005)),  # vivid saturated orange
        (0.62, (0.68, 1.00, 0.01)),   # vivid yellow-green lime
        (0.75, (0.00, 0.94, 1.00)),   # crisp electric cyan
        (0.88, (0.48, 0.14, 1.00)),   # violet-blue
        (1.00, (1.00, 0.015, 0.44)),  # seamless wrap
    ]

    def _lobe_pos(freq, phase, power=1.5):
        """Smooth [0, 1] periodic angular lobe: (0.5 + 0.5 * cos(freq * theta_rel + phase))^power."""
        c = m("COSINE", m("ADD", m("MULTIPLY", theta_rel, freq), phase))
        return m("POWER", g.clamp01(m("ADD", 0.5, m("MULTIPLY", 0.5, c))), power)

    def _arc_extent(center_deg, half_span_deg, fade_deg):
        """Smooth [0, 1] partial-arc angular extent mask with cubic smoothstep fade-in & fade-out.
        Returns 1.0 inside the arc, smoothly fading to 0 outside so arcs start/end naturally."""
        if half_span_deg >= 179.0:
            return None
        cr = math.radians(center_deg)
        dc = m("COSINE", m("SUBTRACT", theta_rel, cr))
        dist_ang = m("ARCCOSINE", m("MINIMUM", m("MAXIMUM", dc, -0.9999), 0.9999))
        hs = math.radians(half_span_deg)
        fw = max(math.radians(fade_deg), 0.05)
        t_raw = g.clamp01(m("DIVIDE", m("SUBTRACT", hs, dist_ang), fw))
        return m("MULTIPLY", m("MULTIPLY", t_raw, t_raw), m("SUBTRACT", 3.0, m("MULTIPLY", 2.0, t_raw)))

    # Clear visual hierarchy of 4 outer arcs flanking the dominant main rim band (NOT equal!):
    # Each arc has independent smooth multi-lobe separation >= 0 (merging right into the main band
    # in places, fanning apart with visibly uneven gaps widest near 光环位置), independent start/end
    # extent with smooth fade, slow width & brightness modulation, vivid flowing hues, and smooth AA.
    # Tuple fields:
    # (label, sep_base, sep_main, sep_l2, ph2, sep_l3, ph3,
    #  center_deg, half_span_deg, fade_deg,
    #  w_min, w_max, w_ph, energy_core, energy_shoulder, white_mix,
    #  stops, col_phase, stagger)
    arc_defs = [
        # 1. Medium-bright primary inner arc (~250 deg): peels smoothly from merged (0.004) to ~0.054,
        #    carries the vivid orange -> yellow-green -> cyan stretch along its inner/peeling curve!
        ("中亮主弧", 0.003, 0.036, 0.016, -0.72, 0.008, 1.35,
         -14.0, 126.0, 42.0,
         0.0030, 0.0048, 0.85, 6.2, 2.4, 0.14,
         stops_prism, 0.06, 0.00),
        # 2. Medium secondary pink-lavender arc (~220 deg): offset center +32 deg & different lobe phase
        #    so the gap between arc 1 & arc 2 swells and pinches organically (peaks ~0.098 near 光环位置).
        ("中亮副弧", 0.004, 0.066, 0.024, 1.25, 0.010, -0.82,
         30.0, 112.0, 40.0,
         0.0026, 0.0042, -1.10, 4.4, 1.6, 0.12,
         stops_pink, 0.34, 0.05),
        # 3. Faint outer hairline (~180 deg near 光环位置): sits at ~0.132 max (< 1.145 R) with an
        #    independent 3-lobe undulation for clearly uneven outer spacing; delicate soft AA profile!
        ("外发丝1", 0.008, 0.092, 0.026, -1.48, 0.012, 2.05,
         -6.0, 92.0, 36.0,
         0.0024, 0.0034, 2.20, 2.2, 0.65, 0.08,
         stops_pink, 0.64, 0.11),
        # 4. Counter-flank delicate hairline (~185 deg centered opposite +158 deg): ensures gentle
        #    asymmetric variation around the whole circle so every angle has something subtle to read.
        ("对侧微弧", 0.005, 0.014, 0.030, 2.55, 0.012, -1.85,
         158.0, 94.0, 36.0,
         0.0024, 0.0036, -2.05, 3.0, 1.0, 0.10,
         stops_prism, 0.46, 0.08),
    ]

    total = None
    for (label_a, sep_base, sep_main, sep_l2, ph2, sep_l3, ph3,
         c_deg, h_span, f_deg,
         w_min, w_max, w_ph, e_core, e_sh, w_mix,
         stops_i, col_ph, stagger) in arc_defs:

        # Smooth uneven separation >= 0: widest around 光环位置, overlapping 2nd/3rd harmonics with seeded phases.
        l2 = _lobe_pos(2.0, ph2, 1.75)
        l3 = _lobe_pos(3.0, ph3, 1.90)
        off = m("ADD", sep_base,
                m("ADD", m("MULTIPLY", sep_main, spread_main),
                  m("ADD", m("MULTIPLY", sep_l2, l2), m("MULTIPLY", sep_l3, l3))))
        # Hard safety cap so no arc ever flares beyond ~0.134 in radial units (< 1.148 R at default thickness).
        off = m("MINIMUM", off, 0.134)

        # Slow angular width & brightness undulation along the arc (thicker/brighter in places, thinning elsewhere).
        mod_ang = _lobe_pos(2.0, w_ph, 1.25)
        w_target = m("ADD", w_min, m("MULTIPLY", w_max - w_min, mod_ang))
        # Pixel-footprint anti-aliasing: keep line width >= min_w and preserve visual weight smoothly!
        w_eff = m("MAXIMUM", w_target, min_w)
        aa_gain = m("POWER", m("DIVIDE", w_target, w_eff), 0.72)

        delta = m("SUBTRACT", radial, off)
        c_lobe = g.lobe(delta, w_eff, label_a + "芯")
        g_lobe = g.lobe(delta, m("MULTIPLY", w_eff, 1.95), label_a + "柔光")

        # Partial-arc angular extent fade (smooth fade-in/out at independent start/end angles).
        ext = _arc_extent(c_deg, h_span, f_deg)
        amp_var = m("ADD", 0.52, m("MULTIPLY", 0.58, mod_ang))
        if ext is not None:
            amp_var = m("MULTIPLY", amp_var, ext)
        amp_var = m("MULTIPLY", amp_var, aa_gain)

        # Staggered smooth gap fade from 断口长度 / 断口位置 (cubic smoothstep, zero hard edge).
        hg_i = m("ADD", half_g, m("MULTIPLY", stagger, has_gap))
        gv_raw = g.clamp01(m("DIVIDE", m("SUBTRACT", ang_d, m("MULTIPLY", hg_i, 0.74)), fade_w))
        gv_smooth = m("MULTIPLY", m("MULTIPLY", gv_raw, gv_raw), m("SUBTRACT", 3.0, m("MULTIPLY", 2.0, gv_raw)))
        gv_i = m("ADD", m("SUBTRACT", 1.0, has_gap), m("MULTIPLY", has_gap, gv_smooth))

        # Vivid flowing colour along the arc (seamless 2*pi wrap, anchored to 光环位置 + phase).
        p_i = m("FRACT", m("ADD", u_rel, col_ph))
        spec_c = g.ramp(p_i, stops_i, label_a + "流色")
        ang_p = m("MULTIPLY", p_i, 2.0 * math.pi)
        w1 = m("ADD", 0.5, m("MULTIPLY", 0.5, m("SINE", ang_p)))
        w2 = m("ADD", 0.5, m("MULTIPLY", 0.5, m("COSINE", ang_p)))
        cust_c = g.mix_vec(w2, g.mix_vec(w1, cust_deep, glow_col), g.mix_vec(w1, main_col, cust_hot))
        col_i = g.mix_vec(scheme, spec_c, cust_c)
        core_c = g.mix_vec(w_mix, col_i, (1.0, 0.97, 1.0))

        arc_em = v("ADD",
                   v("SCALE", core_c, m("MULTIPLY", e_core, c_lobe)),
                   v("SCALE", col_i, m("MULTIPLY", e_sh, g_lobe)))
        arc_em = v("SCALE", arc_em, m("MULTIPLY", amp_var, gv_i))
        total = arc_em if total is None else v("ADD", total, arc_em)

    gate = m("MULTIPLY", enabled, outside_only)
    out_em = v("SCALE", total, gate)
    g.node("NodeGroupOutput", "分色细弧输出", [(0, out_em)])
    return tree


def shared_crystal_facets_group():
    """Shared ShaderNodeTree ('黑洞 · 晶体面 0.7.2'): large flat geodesic triangular facets
    (octahedral N=2 subdivision, ~12-16 facets across visible disc) in object space."""
    label = "黑洞 · 晶体面 0.7.2"
    existing = bpy.data.node_groups.get(label)
    if existing and existing.type == "SHADER":
        return existing

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    def _in(name, stype, default=0.0):
        s = tree.interface.new_socket(name=name, in_out="INPUT", socket_type=stype)
        if hasattr(s, "default_value"):
            s.default_value = default
        return s

    _in("球面方向", "NodeSocketVector", (0.0, -1.0, 0.0))
    _in("b", "NodeSocketFloat", 0.0)
    _in("遮罩", "NodeSocketFloat", 1.0)
    _in("开启", "NodeSocketFloat", 0.0)
    _in("亮度", "NodeSocketFloat", 1.0)
    _in("配色", "NodeSocketFloat", 0.0)
    _in("主色", "NodeSocketColor", (1.0, 0.45, 0.80, 1.0))
    _in("辉光色", "NodeSocketColor", (1.0, 0.12, 0.56, 1.0))
    _in("内部色", "NodeSocketColor", (0.48, 0.18, 0.34, 1.0))
    tree.interface.new_socket(name="晶面发光", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket(name="透射调制", in_out="OUTPUT", socket_type="NodeSocketFloat")

    g = Graph(tree)
    m, v = g.scalar, g.vector
    gin = g.node("NodeGroupInput", "晶体面输入")

    surf_dir = gin.outputs["球面方向"]
    b = gin.outputs["b"]
    cover = gin.outputs["遮罩"]
    crystal_on = gin.outputs["开启"]
    brightness = gin.outputs["亮度"]
    scheme = gin.outputs["配色"]
    main_col = gin.outputs["主色"]
    glow_col = gin.outputs["辉光色"]
    inner_col = gin.outputs["内部色"]

    # Deterministic tilt so octahedron vertices sit off-centre like a cut gem dome.
    p_rot = g.node("ShaderNodeVectorRotate", "晶格偏转", [
        ("Vector", surf_dir), ("Rotation", (0.42, 0.31, 0.55)),
    ], rotation_type="EULER_XYZ").outputs["Vector"]
    sep = g.node("ShaderNodeSeparateXYZ", "晶格分量", [(0, p_rot)])
    rx, ry, rz = sep.outputs["X"], sep.outputs["Y"], sep.outputs["Z"]

    ax, ay, az = m("ABSOLUTE", rx), m("ABSOLUTE", ry), m("ABSOLUTE", rz)
    l1 = m("MAXIMUM", m("ADD", m("ADD", ax, ay), az), 1e-6)
    # N = 3 octahedral subdivision -> ~14-16 large flat straight-edged triangles across the visible disc.
    N = 3.0
    su = m("MINIMUM", m("MAXIMUM", m("MULTIPLY", m("DIVIDE", ax, l1), N), 1e-4), N - 1e-4)
    sv = m("MINIMUM", m("MAXIMUM", m("MULTIPLY", m("DIVIDE", ay, l1), N), 1e-4), N - 1e-4)
    sw = m("MINIMUM", m("MAXIMUM", m("MULTIPLY", m("DIVIDE", az, l1), N), 1e-4), N - 1e-4)

    iu, iv, iw = m("FLOOR", su), m("FLOOR", sv), m("FLOOR", sw)
    fu, fv, fw = m("FRACT", su), m("FRACT", sv), m("FRACT", sw)

    # Distance to nearest straight triangle edge (exact geodesic great-circle edges).
    du = m("MINIMUM", fu, m("SUBTRACT", 1.0, fu))
    dv = m("MINIMUM", fv, m("SUBTRACT", 1.0, fv))
    dw = m("MINIMUM", fw, m("SUBTRACT", 1.0, fw))
    d_edge = m("MINIMUM", du, m("MINIMUM", dv, dw))
    edge_hi = g.ramp_range(d_edge, 0.0, 0.020, [(0.0, 1.0), (0.007, 0.28), (0.020, 0.0)], "直棱微高光")

    # Octant signs (+1 / -1) + unique per-triangle ID & flat geometric facet normal.
    sx = m("SUBTRACT", m("MULTIPLY", m("GREATER_THAN", rx, 0.0), 2.0), 1.0)
    sy = m("SUBTRACT", m("MULTIPLY", m("GREATER_THAN", ry, 0.0), 2.0), 1.0)
    sz = m("SUBTRACT", m("MULTIPLY", m("GREATER_THAN", rz, 0.0), 2.0), 1.0)
    nx_f = m("MULTIPLY", sx, m("ADD", iu, 0.5))
    ny_f = m("MULTIPLY", sy, m("ADD", iv, 0.5))
    nz_f = m("MULTIPLY", sz, m("ADD", iw, 0.5))
    n_facet = v("NORMALIZE", g.node("ShaderNodeCombineXYZ", "晶面法线", [
        ("X", nx_f), ("Y", ny_f), ("Z", nz_f),
    ]).outputs["Vector"])
    cid = g.node("ShaderNodeCombineXYZ", "晶面编号", [
        ("X", m("ADD", nx_f, 3.7)), ("Y", m("ADD", ny_f, 5.3)), ("Z", m("ADD", nz_f, 7.1)),
    ]).outputs["Vector"]

    wn = g.node("ShaderNodeTexWhiteNoise", "晶面随机", [("Vector", cid)], noise_dimensions="3D")
    wn_rgb = g.node("ShaderNodeSeparateColor", "晶面随机色", [(0, wn.outputs["Color"])])
    wn_val, wn_warm = wn.outputs["Value"], wn_rgb.outputs["Red"]

    # Flat directional shading + per-facet contrast so neighbouring facets clearly differ.
    lit = g.clamp01(m("ADD", m("MULTIPLY", v("DOT_PRODUCT", n_facet, (-0.42, -0.58, 0.70)), 0.5), 0.5))
    f_raw = g.clamp01(m("ADD", m("MULTIPLY", lit, 0.56), m("MULTIPLY", wn_val, 0.44)))
    f_val = g.ramp(f_raw, [(0.0, 0.05), (0.34, 0.18), (0.64, 0.68), (1.0, 1.0)], "晶面明暗对比")

    # Visible across the whole dome, stronger toward the rim, keeping the hole reading dark.
    cryst_rad = g.ramp_range(b, 0.0, 1.12, [
        (0.0, 0.22), (0.45, 0.44), (0.78, 0.84), (1.00, 1.0), (1.12, 0.0),
    ], "晶面径向包络")
    cryst_mask = m("MULTIPLY", m("MULTIPLY", crystal_on, cover), cryst_rad)

    # Cool vs warm tint contrast between neighbouring facets (ref_rim_crystal_dome).
    cool_spec = (0.28, 0.18, 0.50)
    warm_spec = (0.98, 0.44, 0.46)
    cool_cust = g.mix_vec(0.42, inner_col, glow_col)
    warm_cust = g.mix_vec(0.55, main_col, (1.0, 0.86, 0.78))
    f_cool = g.mix_vec(scheme, cool_spec, cool_cust)
    f_warm = g.mix_vec(scheme, warm_spec, warm_cust)
    warm_fac = g.ramp(m("ADD", m("MULTIPLY", wn_warm, 0.65), m("MULTIPLY", f_val, 0.35)),
                      [(0.0, 0.0), (0.38, 0.25), (0.70, 0.85), (1.0, 1.0)], "晶面冷暖对比")
    facet_tint = g.mix_vec(warm_fac, f_cool, f_warm)

    # Clear yet dark-reading facet radiance + crisp straight-edge highlight.
    facet_luma = m("ADD", 0.004, m("MULTIPLY", f_val, 0.072))
    edge_col = g.mix_vec(0.45, facet_tint, (1.0, 0.90, 0.96))
    facet_em = v("ADD", v("SCALE", facet_tint, facet_luma),
                        v("SCALE", edge_col, m("MULTIPLY", edge_hi, 0.026)))
    bright_fac = m("ADD", 0.68, m("MULTIPLY", brightness, 0.32))
    out_em = v("SCALE", facet_em, m("MULTIPLY", cryst_mask, bright_fac))
    trans_mod = m("ADD", 1.0, m("MULTIPLY", cryst_mask, m("MULTIPLY", m("SUBTRACT", f_val, 0.40), 0.95)))

    g.node("NodeGroupOutput", "晶体面输出", [(0, out_em), (1, trans_mod)])
    return tree


def shared_surface_fx_group(surface_image=None):
    """Shared ShaderNodeTree for 表面效果 (无 / 等高线 / 贴图 / 镭射) with real 凹凸 bevel
    shading and subtle fold-free refraction normal perturbation in object space."""
    img_name = surface_image.name if surface_image is not None else None
    label = f"黑洞 · 表面效果 · {img_name} 0.7.2" if img_name else "黑洞 · 表面效果 0.7.2"
    existing = bpy.data.node_groups.get(label)
    if existing and existing.type == "SHADER":
        if surface_image is not None:
            for n in existing.nodes:
                if n.type == "TEX_IMAGE":
                    n.image = surface_image
        return existing

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    def _in(name, stype, default=0.0):
        s = tree.interface.new_socket(name=name, in_out="INPUT", socket_type=stype)
        if hasattr(s, "default_value"):
            s.default_value = default
        return s

    _in("球面方向", "NodeSocketVector", (0.0, -1.0, 0.0))
    _in("右向物体", "NodeSocketVector", (1.0, 0.0, 0.0))
    _in("上向物体", "NodeSocketVector", (0.0, 0.0, 1.0))
    _in("视线物体", "NodeSocketVector", (0.0, -1.0, 0.0))
    _in("b", "NodeSocketFloat", 0.0)
    _in("遮罩", "NodeSocketFloat", 1.0)
    _in("类型", "NodeSocketFloat", 0.0)
    _in("强度", "NodeSocketFloat", 1.0)
    _in("线条颜色", "NodeSocketColor", (0.86, 0.72, 1.0, 1.0))
    _in("线条粗细", "NodeSocketFloat", 1.0)
    _in("大小", "NodeSocketFloat", 1.0)
    _in("凹凸", "NodeSocketFloat", 0.45)
    _in("反相", "NodeSocketFloat", 0.0)

    tree.interface.new_socket(name="表面发光", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket(name="暗部压深", in_out="OUTPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket(name="微扰X", in_out="OUTPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket(name="微扰Y", in_out="OUTPUT", socket_type="NodeSocketFloat")

    g = Graph(tree)
    m, v = g.scalar, g.vector
    gin = g.node("NodeGroupInput", "表面效果输入")

    surf_dir = gin.outputs["球面方向"]
    r_obj = gin.outputs["右向物体"]
    u_obj = gin.outputs["上向物体"]
    d_obj = gin.outputs["视线物体"]
    b = gin.outputs["b"]
    cover = gin.outputs["遮罩"]
    stype = gin.outputs["类型"]
    strength = gin.outputs["强度"]
    line_col = gin.outputs["线条颜色"]
    line_w_in = gin.outputs["线条粗细"]
    scale_in = gin.outputs["大小"]
    bump_in = gin.outputs["凹凸"]
    invert_in = gin.outputs["反相"]

    is_on = m("GREATER_THAN", stype, 0.5)
    is_tex = m("LESS_THAN", m("ABSOLUTE", m("SUBTRACT", stype, 2.0)), 0.25)
    is_laser = m("GREATER_THAN", stype, 2.5)
    scale = m("MAXIMUM", scale_in, 0.10)

    # 3 finite-difference points on the object-space unit sphere along screen right & up.
    eps = 0.0045
    p0 = surf_dir
    px = v("NORMALIZE", v("ADD", surf_dir, v("SCALE", r_obj, eps)))
    py = v("NORMALIZE", v("ADD", surf_dir, v("SCALE", u_obj, eps)))

    # --- Branch A: Procedural smooth organic 等高线 (3D height-field contours) ---
    n_scale = m("MULTIPLY", scale, 1.85)
    def _height(pt, tag):
        return g.node("ShaderNodeTexNoise", tag, [
            ("Vector", v("SCALE", pt, n_scale)),
            ("Scale", 1.0), ("Detail", 2.0), ("Roughness", 0.40), ("Distortion", 0.34),
        ], noise_dimensions="3D").outputs["Fac"]

    h0 = _height(p0, "等高场0")
    hx = _height(px, "等高场X")
    hy = _height(py, "等高场Y")

    dhx = m("DIVIDE", m("SUBTRACT", hx, h0), eps)
    dhy = m("DIVIDE", m("SUBTRACT", hy, h0), eps)
    g_mag = m("MAXIMUM", m("SQRT", m("ADD", m("MULTIPLY", dhx, dhx), m("MULTIPLY", dhy, dhy))), 0.16)

    bands = 13.0
    w_eff = m("MULTIPLY", m("MINIMUM", m("MAXIMUM", line_w_in, 0.12), 3.0), 0.0050)
    def _contour_mask(hv):
        ph = m("MULTIPLY", hv, bands)
        d_band = m("ABSOLUTE", m("SUBTRACT", m("FRACT", m("ADD", ph, 0.5)), 0.5))
        dist = m("DIVIDE", d_band, m("MULTIPLY", bands, g_mag))
        # Smooth anti-aliased line profile: 1 at centre, 0 outside w_eff
        t_ln = g.clamp01(m("DIVIDE", m("SUBTRACT", w_eff, dist), m("MULTIPLY", w_eff, 0.78)))
        sm = m("MULTIPLY", m("MULTIPLY", t_ln, t_ln), m("SUBTRACT", 3.0, m("MULTIPLY", 2.0, t_ln)))
        # Subtle major/minor contour weight variation like topographic maps (test_contour_alpha.jpg)
        maj = m("ADD", 0.58, m("MULTIPLY", 0.42, m("POWER", m("COSINE", m("MULTIPLY", hv, 4.0 * math.pi)), 2.0)))
        return m("MULTIPLY", sm, maj)

    c0 = _contour_mask(h0)
    cx = _contour_mask(hx)
    cy = _contour_mask(hy)
    cdx = m("SUBTRACT", cx, c0)
    cdy = m("SUBTRACT", cy, c0)

    # --- Branch B: User Image 贴图 (spherical UV centred on -Y front, object space) ---
    if surface_image is not None:
        def _tex_eval(pt, tag):
            sep = g.node("ShaderNodeSeparateXYZ", tag + "XYZ", [(0, pt)])
            sx, sy, sz = sep.outputs["X"], sep.outputs["Y"], sep.outputs["Z"]
            u_c = m("ADD", m("MULTIPLY", m("DIVIDE", m("ARCTAN2", sx, m("MULTIPLY", sy, -1.0)), math.pi), scale), 0.5)
            z_cl = m("MINIMUM", m("MAXIMUM", sz, -0.9999), 0.9999)
            v_c = m("ADD", m("MULTIPLY", m("DIVIDE", m("ARCSINE", z_cl), math.pi), scale), 0.5)
            uv = g.node("ShaderNodeCombineXYZ", tag + "UV", [("X", u_c), ("Y", v_c)]).outputs["Vector"]
            tex = g.node("ShaderNodeTexImage", tag, [("Vector", uv)],
                         image=surface_image, extension="REPEAT", interpolation="Linear")
            luma = v("DOT_PRODUCT", tex.outputs["Color"], (0.2126, 0.7152, 0.0722))
            raw = m("MULTIPLY", luma, tex.outputs["Alpha"])
            inv_c = g.clamp01(m("MULTIPLY", m("SUBTRACT", m("SUBTRACT", 1.0, raw), 0.02), 2.1))
            return m("ADD", m("MULTIPLY", raw, m("SUBTRACT", 1.0, invert_in)), m("MULTIPLY", inv_c, invert_in))

        t0 = _tex_eval(p0, "表面贴图0")
        tx = _tex_eval(px, "表面贴图X")
        ty = _tex_eval(py, "表面贴图Y")
        tdx = m("SUBTRACT", tx, t0)
        tdy = m("SUBTRACT", ty, t0)

        # Both TEXTURE and LASER use the picked image when an image is assigned.
        use_tex = m("MAXIMUM", is_tex, is_laser)
        pat = m("ADD", m("MULTIPLY", c0, m("SUBTRACT", 1.0, use_tex)), m("MULTIPLY", t0, use_tex))
        dmx = m("ADD", m("MULTIPLY", cdx, m("SUBTRACT", 1.0, use_tex)), m("MULTIPLY", tdx, use_tex))
        dmy = m("ADD", m("MULTIPLY", cdy, m("SUBTRACT", 1.0, use_tex)), m("MULTIPLY", tdy, use_tex))
    else:
        # No image picked: TEXTURE produces 0 cleanly; CONTOUR and LASER use procedural contour.
        not_tex = m("SUBTRACT", 1.0, is_tex)
        pat = m("MULTIPLY", c0, not_tex)
        dmx = m("MULTIPLY", cdx, not_tex)
        dmy = m("MULTIPLY", cdy, not_tex)

    # --- Colour: 线条颜色 (for 等高线/贴图) vs holographic thin-film rainbow (for 镭射) ---
    ndotv = g.clamp01(v("DOT_PRODUCT", surf_dir, d_obj))
    view_drift = m("ADD", m("MULTIPLY", v("DOT_PRODUCT", surf_dir, r_obj), 0.45),
                          m("MULTIPLY", v("DOT_PRODUCT", surf_dir, u_obj), 0.35))
    film_p = m("FRACT", m("ADD", m("MULTIPLY", m("SUBTRACT", 1.0, ndotv), 1.85),
                          m("ADD", m("MULTIPLY", view_drift, 0.55), m("MULTIPLY", h0, 0.35))))
    laser_col = g.ramp(film_p, [
        (0.00, (0.04, 0.92, 1.00)),
        (0.20, (0.52, 0.22, 1.00)),
        (0.40, (1.00, 0.14, 0.66)),
        (0.60, (1.00, 0.78, 0.12)),
        (0.80, (0.12, 1.00, 0.46)),
        (1.00, (0.04, 0.92, 1.00)),
    ], "镭射薄膜虹彩")
    active_col = g.mix_vec(is_laser, line_col, laser_col)

    # --- Embossed 凹凸 lighting (fixed upper-left picture-space key light) ---
    bump_cl = m("MINIMUM", m("MAXIMUM", bump_in, -1.0), 1.0)
    bevel = m("MULTIPLY", m("ADD", m("MULTIPLY", dmx, -0.68), m("MULTIPLY", dmy, 0.73)),
              m("MULTIPLY", bump_cl, 2.2))
    hi_edge = m("MAXIMUM", bevel, 0.0)
    sh_edge = m("MAXIMUM", m("MULTIPLY", bevel, -1.0), 0.0)

    # Keep the hole reading as dark: faint glowing ink + crisp raised/engraved highlight & dark groove.
    base_gain = m("ADD", 0.14, m("MULTIPLY", is_laser, 0.26))
    hi_col = g.mix_vec(0.62, active_col, (1.0, 0.98, 1.0))
    sh_att = m("SUBTRACT", 1.0, m("MULTIPLY", g.clamp01(m("MULTIPLY", sh_edge, 1.45)), 0.85))
    surf_env = g.ramp_range(b, 0.0, 1.12, [(0.0, 0.86), (0.85, 1.0), (1.02, 0.70), (1.12, 0.0)], "表面边缘淡出")

    gate = m("MULTIPLY", m("MULTIPLY", is_on, cover), m("MULTIPLY", surf_env, m("MAXIMUM", strength, 0.0)))
    ink_em = v("SCALE", active_col, m("MULTIPLY", m("MULTIPLY", pat, base_gain), sh_att))
    bev_em = v("SCALE", hi_col, m("MULTIPLY", hi_edge, 0.46))
    out_em = v("SCALE", v("ADD", ink_em, bev_em), gate)

    # Darken interior slightly on the shadow side of embossed grooves (1.0 when flat/off).
    shadow_mult = m("SUBTRACT", 1.0, m("MULTIPLY", m("MULTIPLY", g.clamp01(sh_edge), 0.65),
                                       m("MINIMUM", gate, 1.0)))

    # Subtle bounded refraction perturbation (<= 0.036 rad, fold-free) for 凹凸 when 内部透明度 > 0.
    ref_gain = m("MULTIPLY", m("MULTIPLY", bump_cl, 0.042), m("MINIMUM", gate, 1.5))
    ref_dx = m("MINIMUM", m("MAXIMUM", m("MULTIPLY", dmx, ref_gain), -0.036), 0.036)
    ref_dy = m("MINIMUM", m("MAXIMUM", m("MULTIPLY", dmy, ref_gain), -0.036), 0.036)

    g.node("NodeGroupOutput", "表面效果输出", [
        (0, out_em), (1, shadow_mult), (2, ref_dx), (3, ref_dy),
    ])
    return tree


def style_split(g, ctx):
    """分色光环: dominant hot magenta/pink-flanked white-core rim with vivid flowing hue drift
    (saturated magenta-pink dominant -> white/pink -> brief lavender/cyan accent) and tight halo."""
    m, v = g.scalar, g.vector
    b, align, ux, uy, radial_dir = ctx["b"], ctx["align"], ctx["ux"], ctx["uy"], ctx["radial_dir"]
    thickness, scheme = ctx["thickness"], ctx["scheme"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]

    t = m("MAXIMUM", thickness, .05)
    radial = m("DIVIDE", m("SUBTRACT", b, P.CREST), t)

    # Rich saturated magenta/pink dominant around the rim (ref_rim_flow_full & ref_rim_crystal_dome),
    # drifting through incandescent rose-pink, lavender-violet and a brief electric cyan accent.
    u_rim = m("ADD", m("DIVIDE", m("ARCTAN2", ux, uy), 2.0 * math.pi), 0.5)
    rim_drift = g.ramp(u_rim, [
        (0.00, (1.00, 0.015, 0.44)),  # bottom: vivid hot magenta-pink
        (0.24, (1.00, 0.012, 0.40)),  # left: deeply saturated magenta-pink
        (0.42, (1.00, 0.10, 0.62)),   # top-left: electric rose-pink
        (0.52, (1.00, 0.26, 0.78)),   # top: luminous pink-magenta
        (0.66, (0.58, 0.10, 1.00)),   # top-right: vibrant lavender-violet
        (0.77, (0.04, 0.72, 1.00)),   # right accent: crisp electric cyan-blue
        (0.88, (0.86, 0.04, 0.74)),   # bottom-right: vivid magenta-orchid
        (1.00, (1.00, 0.015, 0.44)),  # seamless wrap
    ], "主边沿环色漂")

    # --- 1. Dominant hot main band strictly on the circle (white core + saturated magenta/pink flanks) ---
    core_w = g.lobe(radial, .0046, "炽白主芯")
    out_lip = g.lobe(m("SUBTRACT", radial, .0085), .0092, "外侧高饱和品红边")
    in_lip = g.lobe(m("ADD", radial, .0075), .0082, "内缘高饱和品红边")

    spec_core = g.mix_vec(0.68, rim_drift, (1.0, 0.96, 1.0))
    cust_core = hot_core_color(g, main_col, .62)
    core_rgb = g.mix_vec(scheme, spec_core, cust_core)
    out_rgb = g.mix_vec(scheme, rim_drift, main_col)
    in_rgb = g.mix_vec(scheme, g.mix_vec(0.22, rim_drift, (1.00, 0.015, 0.46)), glow_col)

    total = v("SCALE", core_rgb, m("MULTIPLY", 17.5, core_w))
    total = v("ADD", total, v("SCALE", out_rgb, m("MULTIPLY", 11.2, out_lip)))
    total = v("ADD", total, v("SCALE", in_rgb, m("MULTIPLY", 8.8, in_lip)))

    # --- 2. Tight saturated magenta/pink glow hugging the rim (vivid in daylight & dark, clean valleys for arcs) ---
    outer_dist = m("MAXIMUM", radial, m("MULTIPLY", radial, -6.5))
    halo_near = g.ramp(m("DIVIDE", outer_dist, .026),
                       [(0, 1), (.20, .56), (.48, .14), (.76, .022), (1, 0)], "贴边紧热晕")
    halo_near_col = g.mix_vec(scheme, v("SCALE", g.mix_vec(0.32, rim_drift, (1.00, 0.010, 0.42)), 7.0),
                              v("SCALE", glow_col, 6.6))
    total = v("ADD", total, v("SCALE", halo_near_col, halo_near))

    halo_far = g.ramp(m("DIVIDE", outer_dist, .082),
                      [(0, 1), (.16, .30), (.38, .075), (.68, .010), (1, 0)], "收紧柔和外晕")
    halo_far_col = g.mix_vec(scheme, v("SCALE", g.mix_vec(0.45, rim_drift, (1.00, 0.012, 0.44)), 1.55),
                             v("SCALE", glow_col, 1.45))
    total = v("ADD", total, v("SCALE", halo_far_col, halo_far))

    # Tighter inner soft magenta-violet rim falloff
    inside_dist = m("MAXIMUM", m("MULTIPLY", radial, -1), m("MULTIPLY", radial, 4.0))
    haze = g.ramp(m("DIVIDE", inside_dist, .090),
                  [(0, 1), (.18, .58), (.42, .18), (.74, .030), (1, 0)], "内侧品红紫晕")
    haze_col = g.mix_vec(scheme, (1.65, .04, 1.25), v("SCALE", glow_col, 1.65))
    total = v("ADD", total, v("SCALE", haze_col, haze))

    # --- 3. Subtle inner ring & strand band (0.6.0 heritage inside the disc) ---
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
    return dict(emission=combined, cover=None, base_r=P.CREST)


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
    return dict(emission=v("ADD", ring, rim), cover=None, base_r=P.CREST)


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
    return dict(emission=v("ADD", ring, total), cover=cover, base_r=1.055)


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
    return dict(emission=total, cover=cover, base_r=1.02)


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
    return dict(emission=total, cover=cover, base_r=1.02)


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

    # --- 2. Bright inner ring swelling into two SOLID, FILLED, SHARP POINTED WEDGES on left & right ---
    # (ref_concentric_front: inner edge hugs the circular ring cleanly, outer edge curves concavely
    # as a function of |sin(theta)| = abs_cross so both wedges taper to razor-sharp horizontal tips
    # with the entire wedge filled and bright, plus a small warm glint at each tip.)
    abs_cross = m("ABSOLUTE", cross)

    # Smooth concave taper in |sin(theta)| = abs_cross (linear at equator -> TRUE sharp pointed tip!)
    u_out = g.clamp01(m("SUBTRACT", 1.0, m("DIVIDE", abs_cross, 0.50)))
    r_wedge_out = m("ADD", 1.258, m("MULTIPLY", 0.435, m("POWER", u_out, 2.35)))

    # Inner edge stays circular on the ring (be = 1.212) across top & bottom and hugs smoothly
    # toward the circular dark disc (be = 1.035) only at the narrow wedge root so the dark core stays round.
    u_in = g.clamp01(m("SUBTRACT", 1.0, m("DIVIDE", abs_cross, 0.28)))
    r_wedge_in = m("SUBTRACT", 1.212, m("MULTIPLY", 0.175, m("POWER", u_in, 2.15)))

    # Solid filled mask for the unified ring + sharp pointed wedges (clean 0.011 anti-aliased edge)
    in_gate = g.clamp01(m("DIVIDE", m("SUBTRACT", be, m("SUBTRACT", r_wedge_in, 0.011)), 0.022))
    in_gate = m("MULTIPLY", m("MULTIPLY", in_gate, in_gate), m("SUBTRACT", 3.0, m("MULTIPLY", 2.0, in_gate)))
    out_gate = g.clamp01(m("DIVIDE", m("SUBTRACT", m("ADD", r_wedge_out, 0.011), be), 0.022))
    out_gate = m("MULTIPLY", m("MULTIPLY", out_gate, out_gate), m("SUBTRACT", 3.0, m("MULTIPLY", 2.0, out_gate)))
    wedge_fill = m("MULTIPLY", in_gate, out_gate)

    # Soft warm-amber halo hugging the edges of the solid ring + pointed wedges
    edge_glow_out = g.lobe(m("SUBTRACT", be, r_wedge_out), 0.030, "楔外柔晕")
    edge_glow_in = g.lobe(m("SUBTRACT", be, r_wedge_in), 0.022, "楔内柔晕")
    wedge_halo = m("MAXIMUM", edge_glow_out, edge_glow_in)

    wing_col = g.mix_vec(scheme, (1.0, .95, .86), hot_core_color(g, main_col, .68))
    wing_glow_c = g.mix_vec(scheme, (.98, .62, .32), main_col)
    total = v("ADD", total, v("SCALE", wing_col, m("MULTIPLY", 9.4, wedge_fill)))
    total = v("ADD", total, v("SCALE", wing_glow_c, m("MULTIPLY", 2.4, wedge_halo)))

    # Crisp bright outer ring rim at be = 1.92
    outer_rim = g.lobe(m("SUBTRACT", be, 1.92), .013, "外亮细环")
    outer_col = g.mix_vec(scheme, (1.0, .96, .90), hot_core_color(g, main_col, .55))
    total = v("ADD", total, v("SCALE", outer_col, m("MULTIPLY", 6.2, outer_rim)))

    # --- 3. Thin-film iridescent rainbow fringes (CD-like) on ring edges ---
    not_wing = m("SUBTRACT", 1.0, m("MINIMUM", wedge_fill, 0.85))
    film_mod = m("ADD", .72, m("MULTIPLY", .28, m("SINE", m("MULTIPLY", cross, 3.5))))
    for r_edge, amp_edge, tag in [(1.25, 0.85, "内虹"), (1.92, .95, "外虹")]:
        for off, sp_rgb, cust_mix in [
            (-.030, (.22, .20, 1.0), 0.0),
            (-.013, (.04, .96, .42), 0.35),
            (+.013, (1.0, .78, .08), 0.70),
            (+.028, (1.0, .14, .22), 1.0),
        ]:
            r_ref = r_wedge_out if tag == "内虹" else r_edge
            fl = g.lobe(m("SUBTRACT", be, m("ADD", r_ref, off) if tag == "内虹" else r_edge + off), .010, tag)
            cust_f = g.mix_vec(cust_mix, glow_col, main_col)
            f_col = g.mix_vec(scheme, sp_rgb, cust_f)
            w_f = m("MULTIPLY", m("MULTIPLY", fl, amp_edge * 3.4), m("MULTIPLY", not_wing, film_mod))
            total = v("ADD", total, v("SCALE", f_col, w_f))

    # --- 4. Small crisp warm orange-red glints right at each sharp pointed wedge tip ---
    tip_az = g.lobe(abs_cross, 0.032, "翼尖窄角")
    tip_rad = g.lobe(m("SUBTRACT", be, 1.715), .028, "翼尖暖红闪")
    tip_col = g.mix_vec(scheme, (1.0, .22, .03), glow_col)
    total = v("ADD", total, v("SCALE", tip_col, m("MULTIPLY", m("MULTIPLY", tip_rad, 9.5), tip_az)))

    tip_core_az = g.lobe(abs_cross, 0.018, "尖闪核角")
    tip_core_rad = g.lobe(m("SUBTRACT", be, 1.690), .022, "尖闪核径")
    tip_core_c = g.mix_vec(scheme, (1.0, .96, .88), hot_core_color(g, main_col, .78))
    total = v("ADD", total, v("SCALE", tip_core_c, m("MULTIPLY", m("MULTIPLY", tip_core_az, tip_core_rad), 7.8)))

    shell_fade = g.ramp_range(b, 1.98, 2.16, [(1.98, 1.0), (2.16, 0.0)], "外缘平滑截断")
    return dict(emission=v("SCALE", total, shell_fade), cover=cover, base_r=1.02)


STYLE_BUILDERS = {
    "SPLIT": style_split,
    "THIN_EDGE": style_thin_edge,
    "MULTI_RING": style_multi_ring,
    "ACCRETION": style_accretion,
    "LAYERED": style_layered,
    "CONCENTRIC": style_concentric,
}


def build_core_shader(g, style_id, surface_image=None):
    """Build a dedicated, lean ShaderNodeTree for a single ring style."""
    m, v = g.scalar, g.vector
    geo = g.node("ShaderNodeNewGeometry", "正面交点")
    b, closest = g.ray_coordinates(geo)
    radial_dir = v("NORMALIZE", closest)

    # Incoming-ray orthonormal frame so silhouette angles stay circular and exact
    # from any camera angle (orbit, top, bottom) as well as inside mirrors and glass.
    ray_back = v("NORMALIZE", geo.outputs["Incoming"])
    cam_up_w = v("NORMALIZE", g.transform((0, 1, 0), "CAMERA", "WORLD", "VECTOR"))
    cam_rt_w = v("NORMALIZE", g.transform((1, 0, 0), "CAMERA", "WORLD", "VECTOR"))
    raw_right = v("CROSS_PRODUCT", cam_up_w, ray_back)
    fb_right = v("CROSS_PRODUCT", cam_rt_w, ray_back)
    use_fb = m("LESS_THAN", v("LENGTH", raw_right), 1e-3)
    ray_right = v("NORMALIZE", g.mix_vec(use_fb, raw_right, fb_right))
    ray_up = v("NORMALIZE", v("CROSS_PRODUCT", ray_back, ray_right))

    closest_w = g.transform(closest, "OBJECT", "WORLD", "VECTOR")
    rx = v("DOT_PRODUCT", closest_w, ray_right)
    ry = v("DOT_PRODUCT", closest_w, ray_up)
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
        ux=ux, uy=uy, align=align, cross=cross, thickness=thickness,
        scheme=scheme, main_col=main_col, glow_col=glow_col, inner_col=inner_col,
        ray_right=ray_right, ray_up=ray_up,
    )
    res = STYLE_BUILDERS[style_id](g, ctx)
    combined = res["emission"]
    cover = res.get("cover")
    base_r = res.get("base_r", P.CREST)
    if cover is None:
        cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, P.CREST), 58)),
                       [(0, 1), (1, 0)], "外缘透射过渡")

    # Estimate approximate pixel footprint in b-units so hairlines stay anti-aliased at any distance.
    lp_aa = g.node("ShaderNodeLightPath", "抗锯齿光程")
    obj_r_w = m("MAXIMUM", v("LENGTH", g.transform((1.0, 0.0, 0.0), "OBJECT", "WORLD", "VECTOR")), 1e-4)
    px_w = m("DIVIDE", m("MULTIPLY", lp_aa.outputs["Ray Length"], 0.00145 * P.VISIBLE), obj_r_w)

    # Shared 分色细弧 layer (one node group shared by all six styles).
    arcs_grp = g.node("ShaderNodeGroup", "分色细弧层", [
        ("b", b),
        ("基半径", float(base_r)),
        ("ux", ux),
        ("uy", uy),
        ("align", align),
        ("cross", cross),
        ("像素宽", px_w),
        ("厚度", thickness),
        ("开启", g.attribute(P.SPLIT_ARCS_ATTR)),
        ("断口长度", g.attribute(P.ARC_GAP_LEN_ATTR)),
        ("断口位置", g.attribute(P.ARC_GAP_POS_ATTR)),
        ("配色", scheme),
        ("主色", main_col),
        ("辉光色", glow_col),
        ("内部色", inner_col),
    ], node_tree=shared_split_arcs_group())
    combined = v("ADD", combined, arcs_grp.outputs["发光"])

    # Continuous object-space unit sphere surface coordinate (scales with 直径, rotates with object,
    # seamless across b in [0, CREST] for both 晶体面 and 表面效果).
    d_obj = v("NORMALIZE", g.transform(geo.outputs["Incoming"], "WORLD", "OBJECT", "VECTOR"))
    r_surf = P.CREST / P.VISIBLE
    b_norm = m("MINIMUM", m("DIVIDE", b, P.CREST), 1.0)
    z_front = m("SQRT", m("MAXIMUM", m("SUBTRACT", 1.0, m("MULTIPLY", b_norm, b_norm)), 0.0))
    surf_dir = v("NORMALIZE", v("ADD", v("SCALE", closest, 1.0 / r_surf), v("SCALE", d_obj, z_front)))

    # Interior transmission tint & deep dark volume (respects 内部色 in 自定义).
    local = g.transform(geo.outputs["Position"], "WORLD", "OBJECT")
    clear = m("POWER", g.attribute(P.CLEAR), 3)
    depth_spec = g.ramp(b, [(0, (.46, .19, .31)), (.68, (.50, .20, .36)),
                            (.88, (.67, .26, .55)), (1, (.84, .36, .78))], "酒紫透射")
    inner_boost = g.ramp(b, [(0, .75), (.72, .88), (1.0, 1.25)], "内部色径向提亮")
    depth_cust = v("SCALE", v("ADD", inner_col, (.08, .08, .08)), inner_boost)
    depth = g.mix_vec(scheme, depth_spec, depth_cust)

    # Optional 晶体面 (large flat low-poly crystal facets, shared node group).
    cryst_grp = g.node("ShaderNodeGroup", "晶体面层", [
        ("球面方向", surf_dir),
        ("b", b),
        ("遮罩", cover),
        ("开启", g.attribute(P.CRYSTAL_ATTR)),
        ("亮度", brightness),
        ("配色", scheme),
        ("主色", main_col),
        ("辉光色", glow_col),
        ("内部色", inner_col),
    ], node_tree=shared_crystal_facets_group())
    cryst_em = cryst_grp.outputs["晶面发光"]
    trans_mod = cryst_grp.outputs["透射调制"]

    # Optional 表面效果 (等高线 / 贴图 / 镭射) in object space, compatible with all styles & 晶体面.
    r_obj = v("NORMALIZE", g.transform(ray_right, "WORLD", "OBJECT", "VECTOR"))
    u_obj = v("NORMALIZE", g.transform(ray_up, "WORLD", "OBJECT", "VECTOR"))
    surf_grp = g.node("ShaderNodeGroup", "表面效果层", [
        ("球面方向", surf_dir),
        ("右向物体", r_obj),
        ("上向物体", u_obj),
        ("视线物体", d_obj),
        ("b", b),
        ("遮罩", cover),
        ("类型", g.attribute(P.SURF_TYPE_ATTR)),
        ("强度", g.attribute(P.SURF_STRENGTH_ATTR)),
        ("线条颜色", g.attribute(P.SURF_COLOR_ATTR, "Color")),
        ("线条粗细", g.attribute(P.SURF_WIDTH_ATTR)),
        ("大小", g.attribute(P.SURF_SCALE_ATTR)),
        ("凹凸", g.attribute(P.SURF_BUMP_ATTR)),
        ("反相", g.attribute(P.SURF_INVERT_ATTR)),
    ], node_tree=shared_surface_fx_group(surface_image))
    surf_em = surf_grp.outputs["表面发光"]
    surf_sh = surf_grp.outputs["暗部压深"]
    bump_vec = v("ADD", v("SCALE", ray_right, surf_grp.outputs["微扰X"]),
                        v("SCALE", ray_up, surf_grp.outputs["微扰Y"]))

    depth = v("SCALE", depth, m("MULTIPLY", trans_mod, surf_sh))
    depth = g.mix_vec(clear, depth, (1.0, 1.0, 1.0))

    tint = v("ADD", v("SCALE", (1, 1, 1), m("SUBTRACT", 1, cover)),
             v("SCALE", depth, m("MULTIPLY", cover, clear)))
    filtered = g.shader("BsdfTransparent", "掠射透光", tint)

    mask = m("LESS_THAN", b, 1.0)
    trans = g.shader("BsdfTransparent", "透过")

    # Ray-local origin in object space (works identically for camera rays AND glossy/reflection
    # rays starting on water planes, floors, or mirrors physically inside CARRIER!).
    lp_hit = g.node("ShaderNodeLightPath", "光路判定")
    ray_orig_w = v("ADD", geo.outputs["Position"],
                   v("SCALE", v("NORMALIZE", geo.outputs["Incoming"]), lp_hit.outputs["Ray Length"]))
    ray_orig_obj = g.transform(ray_orig_w, "WORLD", "OBJECT", "POINT")
    ray_inside = m("LESS_THAN", v("LENGTH", ray_orig_obj), (P.CARRIER / P.VISIBLE) * 0.985)

    straight = mask
    body = deflected(g, geo, b, straight, filtered, tint, bump_vec=bump_vec)

    vol_spec = g.ramp(b, [(0, (.0032, .0008, .0020)), (.58, (.007, .0014, .005)),
                          (.84, (.012, .0023, .009)), (.92, (.016, .0025, .013)),
                          (.968, (.014, .0022, .013)), (1, (.024, .003, .028))], "内核与暗环")
    vol_prof = g.ramp(b, [(0, .010), (.60, .022), (.88, .042), (1.0, .070)], "自定义内核亮度")
    vol_cust = v("SCALE", inner_col, vol_prof)
    volume = v("SCALE", g.mix_vec(scheme, vol_spec, vol_cust), surf_sh)

    interior_em = v("ADD", v("ADD", v("SCALE", volume, m("MULTIPLY", cover, m("SUBTRACT", 1, clear))), cryst_em), surf_em)
    em_col = v("ADD", v("SCALE", combined, brightness), interior_em)
    light = g.shader("Emission", "芯光与内部深度", em_col, 1)

    # 2-shell dispatch (CONTACT_B=1.13 & CARRIER=2.224): cuts transparent bounces from 8+ down to 1-2
    # so mirror/glass/water reflections work cleanly at Blender's default transparent_max_bounces = 8,
    # and handles reflection rays originating inside CARRIER (e.g. water right below the hole) seamlessly!
    carrier = m("GREATER_THAN", v("LENGTH", local), (P.CONTACT_B + P.CARRIER) / (2 * P.VISIBLE))
    physical = m("SUBTRACT", 1.0, carrier)
    backf = geo.outputs["Backfacing"]
    frontf = m("SUBTRACT", 1.0, backf)
    transmission = lp_hit.outputs["Is Transmission Ray"]

    # Contact glow where scene geometry intersects the physical boundary.
    probe = v("LENGTH", g.transform((.069 / P.VISIBLE, 0, 0), "OBJECT", "WORLD", "VECTOR"))
    proximity = g.node("ShaderNodeAmbientOcclusion", "接触面的邻近遮挡",
                       [("Distance", probe)], samples=12).outputs["AO"]
    direction = v("NORMALIZE", g.transform(local, "OBJECT", "WORLD", "VECTOR"))
    contact = m("MULTIPLY", m("SUBTRACT", 1, proximity), 3.4)
    enabled = m("MULTIPLY", m("MULTIPLY", physical, frontf), g.attribute(P.LIGHT))
    c_hue = g.mix_vec(scheme, contact_hue_spectral(g, direction, 0, style_id), glow_col)
    contact_light = g.shader("Emission", "接触面辉光", c_hue, m("MULTIPLY", contact, brightness))
    gated_contact = g.node("ShaderNodeMixShader", "实物交界面上的接触光",
                           [(0, enabled), (2, contact_light)]).outputs[0]
    light = g.shader("AddShader", "表面发光", light, gated_contact)

    # Exact single-draw mask across both shells:
    # 1. CARRIER frontface: draws b >= 1.0 (or any transmitted ray through front glass).
    draw_car_f = m("MULTIPLY", m("MULTIPLY", carrier, frontf),
                   m("MAXIMUM", m("SUBTRACT", 1.0, mask), transmission))
    # 2. CONTACT_B frontface: draws b < 1.0 (when not already drawn by transmission on CARRIER),
    #    AND draws 1.0 <= b < CONTACT_B when the ray originated inside CARRIER (water/close mirror).
    draw_phy_f = m("MULTIPLY", m("MULTIPLY", physical, frontf),
                   m("MAXIMUM", m("MULTIPLY", mask, m("SUBTRACT", 1.0, transmission)),
                     m("MULTIPLY", ray_inside, m("SUBTRACT", 1.0, mask))))
    # 3. CARRIER backface: draws b >= CONTACT_B ONLY when the ray genuinely originated inside CARRIER
    #    AND is heading toward the black hole (dot(ray_orig_obj, d_obj) > 0, rejecting refracted rays
    #    heading away into water/floor below).
    toward_ctr = m("GREATER_THAN", v("DOT_PRODUCT", ray_orig_obj, d_obj), 0.0)
    draw_car_b = m("MULTIPLY", m("MULTIPLY", carrier, backf),
                   m("MULTIPLY", m("MULTIPLY", ray_inside, toward_ctr), m("GREATER_THAN", b, P.CONTACT_B)))
    draw_any = m("MINIMUM", m("ADD", m("ADD", draw_car_f, draw_phy_f), draw_car_b), 1.0)
    in_domain = m("LESS_THAN", b, P.CORE_SHELL)
    skip = m("SUBTRACT", 1.0, m("MULTIPLY", draw_any, in_domain))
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
    """Per-black-hole spherical point light whose colour tracks 辉光色 or style spectral glow.
    Gives coloured specular highlights on rough glass/water while strictly suppressing the
    light sphere on singular mirror/transmission rays so no white disc ever appears."""
    lamp.use_nodes = True
    tree = lamp.node_tree
    tree.nodes.clear()
    g = Graph(tree)
    m, v = g.scalar, g.vector
    geo = g.node("ShaderNodeNewGeometry", "球形灯采样")
    lp = g.node("ShaderNodeLightPath", "光路类型")
    length = lp.outputs["Ray Length"]
    is_glossy = m("MAXIMUM", lp.outputs["Is Glossy Ray"], m("GREATER_THAN", lp.outputs["Glossy Depth"], 0.5))

    radius = g.node("ShaderNodeValue", "光源半径").outputs[0]
    drive(radius, "default_value", sphere, f"abs(r) * {P.LAMP_B / P.VISIBLE}", r="scale[0]")
    step = m("DIVIDE", length, radius)
    receiver = v("ADD", geo.outputs["True Normal"], v("SCALE", geo.outputs["Incoming"], step))
    b = m("MULTIPLY", P.LAMP_B, v("LENGTH", receiver))
    signed = m("SUBTRACT", b, P.CONTACT_B)
    profile = g.ramp(m("MULTIPLY", m("ABSOLUTE", signed), 11),
                     [(0, 1), (.25, .78), (.64, .17), (1, 0)], "边界照度")

    # Synced colour sockets updated cleanly by sync_light_colors(sphere).
    amb_rgb = g.node("ShaderNodeRGB", "环境辉光色", name="BH_AMBIENT_RGB")
    amb_rgb.outputs[0].default_value = (1.0, .46, .82, 1.0)
    con_rgb = g.node("ShaderNodeRGB", "接触主色", name="BH_CONTACT_RGB")
    con_rgb.outputs[0].default_value = (1.0, .05, .45, 1.0)
    use_custom = g.node("ShaderNodeValue", "自定义开关", name="BH_USE_CUSTOM")
    use_custom.outputs[0].default_value = 0.0

    spec_hue = contact_hue_spectral(g, v("NORMALIZE", receiver), signed, "SPLIT")
    hue = g.mix_vec(use_custom.outputs[0], spec_hue, con_rgb.outputs[0])

    gain = g.node("ShaderNodeValue", "接触亮度")
    gain.outputs[0].default_value = 3.8
    power = m("MULTIPLY", gain.outputs[0], profile)
    ambient = g.ramp(m("SUBTRACT", b, 1.25),
                     [(0, .025), (.22, .12), (.5, .78), (.8, 1)], "环境光随距离恢复")
    diff_color = v("ADD", v("SCALE", amb_rgb.outputs[0], ambient), v("SCALE", hue, power))

    # Glossy ray protection:
    # For ANY glossy ray (direct reflection off glass/water or NEE specular highlight),
    # suppress the centre of the light sphere (|N.I| > 0.52 -> strictly 0 inside the dark disc,
    # NEVER a white/pink disc covering the black hole!) while emitting a rich saturated coloured
    # specular glow exclusively along the outer grazing ring (|N.I| < 0.52).
    # Note: light.visible_transmission = False already prevents transmission rays hitting the light
    # sphere directly, while keeping diffuse walls seen through glass/lens fully illuminated!
    dot_ni = m("ABSOLUTE", v("DOT_PRODUCT", v("NORMALIZE", geo.outputs["True Normal"]),
                             v("NORMALIZE", geo.outputs["Incoming"])))
    ring_only = g.ramp_range(dot_ni, 0.0, 0.52, [(0.0, 0.55), (0.28, 1.0), (0.46, 0.18), (0.52, 0.0)], "光球中空环")
    glossy_col = v("SCALE", amb_rgb.outputs[0], m("MULTIPLY", ring_only, 0.62))

    # Diffuse rays keep full diff_color (even behind glass/lens); glossy rays use hollow ring glossy_col.
    final_col = g.mix_vec(is_glossy, diff_color, glossy_col)
    em = g.shader("Emission", "环境与接触照明", final_col, 1)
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


def shared_core_material(style_id, surface_image=None):
    style_label = P.STYLE_LABELS[style_id]
    img_key = surface_image.name if surface_image is not None else ""
    label = (f"黑洞 · 能源 · {style_label} · {img_key} 0.7.2"
             if img_key else f"黑洞 · 能源 · {style_label} 0.7.2")
    original = bpy.data.materials.get(label)
    if (original and original.library is None
            and original.get(P.MATERIAL_TAG) == "core"
            and original.get(P.MATERIAL_STYLE_TAG) == style_id
            and original.get("bh_surf_img_072", "") == img_key):
        if surface_image is not None:
            shared_surface_fx_group(surface_image)
        return original
    for mat in bpy.data.materials:
        if (mat.library is None and mat.get(P.MATERIAL_TAG) == "core"
                and mat.get(P.MATERIAL_STYLE_TAG) == style_id
                and mat.get("bh_surf_img_072", "") == img_key):
            if surface_image is not None:
                shared_surface_fx_group(surface_image)
            return mat
    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    tree.interface.new_socket(name="表面", in_out="OUTPUT", socket_type="NodeSocketShader")
    g = Graph(tree)
    g.node("NodeGroupOutput", "表面", [(0, build_core_shader(g, style_id, surface_image=surface_image))])
    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "core"
    mat[P.MATERIAL_STYLE_TAG] = style_id
    mat["bh_surf_img_072"] = img_key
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
    label = "黑洞 · 引力壳 0.7.2"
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
