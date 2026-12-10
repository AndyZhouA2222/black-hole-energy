"""Cycles shader builders for 黑洞能源."""
import math
from pathlib import Path
import bpy
from . import presets as P

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_REF_BLEND = _ASSETS_DIR / "bh_refs_082.blend"
_A_STARS_FILE = _ASSETS_DIR / "a_stars_nebula.png"
_A_STARS_IMG_NAME = "BH_A_Stars_Nebula_082"
MATERIAL_REVISION = "0818"
CRYSTAL_MATERIAL_REVISION = "CRYSTAL0818"
WATER_SURFACE_DIM = 0.8
SPLIT_FILAMENT_BACKING = 0.95
ARC_BACKING_GAIN = 1.3
_NEBULA_TEX_LABELS = {
    "暗核A星云",
    "暗核A星云邻域P",
    "暗核A星云邻域M",
    "轮廓A星空",
    "轮廓A星空邻域P",
    "轮廓A星空邻域M",
}


def material_needs_refresh(mat):
    if not mat or not mat.get(P.MATERIAL_TAG):
        return False
    keys = mat.get(P.MATERIAL_KEY_TAG, "").split("|")
    return MATERIAL_REVISION not in keys or ("C1" in keys and CRYSTAL_MATERIAL_REVISION not in keys)


def resolve_nebula_image(nebula_image=None):
    """Return the user-selected nebula image if valid, else the bundled a_stars_nebula.png."""
    if nebula_image is not None and nebula_image.name in bpy.data.images:
        return nebula_image
    return load_a_stars_image()


def _set_nebula_image_in_tree(tree, img):
    """Update existing core nebula image nodes without rebuilding the tree."""
    changed = False
    if tree is None:
        return False
    for n in tree.nodes:
        if n.type == "TEX_IMAGE" and n.label in _NEBULA_TEX_LABELS:
            if n.image != img:
                n.image = img
                changed = True
        elif n.type == "GROUP" and n.node_tree is not None:
            if _set_nebula_image_in_tree(n.node_tree, img):
                changed = True
    return changed


def _rewrite_neb_key(key_str, img_name):
    parts = key_str.split("|")
    out = [p for p in parts if not p.startswith("NEB:")]
    if img_name:
        out.append(f"NEB:{img_name}")
    return "|".join(out)


def _material_user_count_in_scene(mat, exclude_objs=()):
    """Count distinct non-excluded mesh/object slots referencing mat."""
    ex = set(exclude_objs)
    cnt = 0
    for ob in bpy.data.objects:
        if ob in ex:
            continue
        for slot in getattr(ob, "material_slots", ()):
            if slot.material == mat:
                cnt += 1
        data = getattr(ob, "data", None)
        if data is not None and hasattr(data, "materials"):
            for m in data.materials:
                if m == mat:
                    cnt += 1
        for mod in getattr(ob, "modifiers", ()):
            if mod.type == "NODES" and mod.node_group:
                for s in mod.node_group.interface.items_tree:
                    if s.in_out == "INPUT" and s.socket_type == "NodeSocketMaterial":
                        if mod.get(s.identifier) == mat:
                            cnt += 1
    return cnt


def swap_nebula_image_on_material(mat, new_img, owner_objs=()):
    """Swap the nebula image datablock for a material WITHOUT rebuilding its node tree.
    Returns the target material (cached match, in-place updated mat, or datablock-copied mat)."""
    if mat is None or not mat.use_nodes:
        return mat
    old_key = mat.get(P.MATERIAL_KEY_TAG, "")
    if "|NEB:" not in old_key or "|STARS084" not in old_key:
        return mat
    img = resolve_nebula_image(new_img)
    new_key = _rewrite_neb_key(old_key, img.name)
    if new_key == old_key:
        _set_nebula_image_in_tree(mat.node_tree, img)
        return mat

    # 1. Reuse existing cached material if another hole already uses this exact image+config
    for cand in bpy.data.materials:
        if cand.library is None and cand.get(P.MATERIAL_KEY_TAG) == new_key:
            _set_nebula_image_in_tree(cand.node_tree, img)
            return cand

    # 2. If exclusively used by owner_objs, swap in-place (ZERO node-tree rebuild, ZERO datablock copy!)
    if _material_user_count_in_scene(mat, exclude_objs=owner_objs) == 0:
        _set_nebula_image_in_tree(mat.node_tree, img)
        mat[P.MATERIAL_KEY_TAG] = new_key
        return mat

    # 3. Shared with other holes using the old image -> duplicate datablock & swap image (ZERO tree rebuild!)
    mat_copy = mat.copy()
    mat_copy[P.MATERIAL_KEY_TAG] = new_key
    for n in mat_copy.node_tree.nodes:
        if n.type == "GROUP" and n.node_tree is not None:
            ng_copy = n.node_tree.copy()
            n.node_tree = ng_copy
            _set_nebula_image_in_tree(ng_copy, img)
    _set_nebula_image_in_tree(mat_copy.node_tree, img)
    return mat_copy


def _hdr_compress_color(g, raw_col, label="HDR压限"):
    """Chroma-preserving Reinhard soft-knee HDR normalization -> strictly bounded [0, ~0.45]
    plus an HDR-excess indicator (0 for all SDR images <= 1.0, 1 for blazing HDR > 2.5)
    and raw luminance for core-star dark-to-mid gating."""
    m, v = g.scalar, g.vector
    raw_pos = v("MAXIMUM", raw_col, (0.0, 0.0, 0.0))
    luma_raw = m("MAXIMUM", v("DOT_PRODUCT", raw_pos, (0.2126, 0.7152, 0.0722)), 0.0)
    # Soft-knee: L / (1 + 2.2 * L) in [0, 0.454); leaves dark stars (L=0.02 -> 0.96x) nearly untouched!
    scale = m("DIVIDE", 1.0, m("ADD", 1.0, m("MULTIPLY", luma_raw, 2.20)))
    comp = v("MINIMUM", v("SCALE", raw_pos, scale), (0.65, 0.65, 0.65))
    luma_comp = m("MULTIPLY", luma_raw, scale)
    is_hdr = g.smoothstep01(luma_raw, 1.0, 2.5)
    return comp, luma_comp, is_hdr, luma_raw


def _mirror_wrap01(g, x, label="镜像无缝"):
    """Triangle-wave mirror wrap: 1 - |2 * fract(x) - 1| in [0, 1], periodic with ZERO seam on any image."""
    m = g.scalar
    return m("SUBTRACT", 1.0, m("ABSOLUTE", m("SUBTRACT", m("MULTIPLY", m("FRACT", x), 2.0), 1.0)))


def _nebula_axis(g, coord, offset_key):
    m = g.scalar
    scale_delta = m("SUBTRACT", m("MAXIMUM", g.attribute(P.NEBULA_SCALE), 0.25), 1.0)
    offset = m("MULTIPLY", m("SUBTRACT", coord, 0.5), scale_delta)
    return m("ADD", coord, m("ADD", offset, g.attribute(offset_key)))


def _star_points_shader(g, x, y, seed, mask):
    """Sparse camera-plane stars, with random point sizes and a soft skirt on the brighter ones."""
    m, v = g.scalar, g.vector
    strength = g.attribute(P.STAR_POINTS)
    coord = g.node("ShaderNodeCombineXYZ", "星点坐标", [(0, x), (1, y)]).outputs[0]
    shifted = v("ADD", coord, seed)
    cells = g.node("ShaderNodeTexVoronoi", "星点分布", [
        ("Vector", shifted), ("Scale", 15.0),
    ], voronoi_dimensions="2D", feature="F1")
    rand = g.node("ShaderNodeSeparateColor", "星点大小与亮度", [(0, cells.outputs["Color"])])
    radius = m("ADD", 0.046, m("MULTIPLY", rand.outputs["Red"], 0.055))
    dist = m("DIVIDE", cells.outputs["Distance"], radius)
    bright = g.smoothstep01(rand.outputs["Green"], 0.48, 1.0)
    point = g.smootherstep_inv(dist, 0.12, 1.0)
    halo = m("MULTIPLY", g.smootherstep_inv(dist, 0.0, 3.5), m("POWER", bright, 4.0))
    power = m("MULTIPLY", bright, m("ADD", m("MULTIPLY", 2.5, point), m("MULTIPLY", 0.20, halo)))
    color = g.mix_vec(rand.outputs["Blue"], (0.48, 0.69, 1.0), (1.0, 0.77, 0.58))
    emission = g.shader("Emission", "星点发光", color, m("MULTIPLY", power, m("MULTIPLY", strength, mask)))
    return g.node("ShaderNodeMixShader", "仅在星点开启时采样", [
        (0, m("GREATER_THAN", strength, 0.0)), (2, emission),
    ]).outputs[0]


def load_j_filament_group(lite=False):
    """Load J's bundled Disk filament node group from black_hole/assets/bh_refs_082.blend."""
    gname = "BH_J_Disk_Filaments_Lite" if lite else "BH_J_Disk_Filaments"
    existing = bpy.data.node_groups.get(gname)
    if existing and existing.type == "SHADER":
        return existing
    with bpy.data.libraries.load(str(_REF_BLEND), link=False) as (src, dst):
        if gname in src.node_groups:
            dst.node_groups = [gname]
    ng = bpy.data.node_groups.get(gname)
    if ng is None:
        raise RuntimeError(f"Missing bundled J node group '{gname}' in {_REF_BLEND}")
    ng.use_fake_user = False
    return ng


def load_a_stars_image():
    """Load A's downscaled seamless stars_texture_01 copy and pack it for .blend portability."""
    existing = bpy.data.images.get(_A_STARS_IMG_NAME)
    if existing is not None:
        return existing
    img = bpy.data.images.load(str(_A_STARS_FILE), check_existing=True)
    img.name = _A_STARS_IMG_NAME
    try:
        img.colorspace_settings.name = "sRGB"
    except Exception:
        pass
    try:
        if img.packed_file is None:
            img.pack()
    except Exception:
        pass
    return img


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
                depth = max(depth, self.depth.get(value.node.name, 0) + 1)
            else:
                sock = node.inputs[key]
                if isinstance(value, (tuple, list)):
                    if sock.type == "RGBA" and len(value) == 3:
                        value = (*value, 1.0)
                    elif sock.type == "VECTOR" and len(value) == 4:
                        value = value[:3]
                sock.default_value = value
        self.depth[node.name] = depth
        node.location = (depth * 250, -self.columns.get(depth, 0))
        self.columns[depth] = self.columns.get(depth, 0) + (440 if kind == "ShaderNodeTexNoise" else 245)
        return node

    def scalar(self, op, a, b=0):
        return self.node("ShaderNodeMath", op, [(0, a), (1, b)], operation=op).outputs[0]

    def vector(self, op, a, b=None):
        if isinstance(a, tuple) and len(a) == 4:
            a = a[:3]
        if isinstance(b, tuple) and len(b) == 4:
            b = b[:3]
        inputs = [(0, a)]
        if b is not None:
            inputs.append((3 if op == "SCALE" else 1, b))
        n = self.node("ShaderNodeVectorMath", op, inputs, operation=op)
        return n.outputs["Value" if op in {"DOT_PRODUCT", "LENGTH"} else "Vector"]

    def mix_vec(self, fac, a, b):
        if isinstance(a, tuple) and len(a) == 4:
            a = a[:3]
        if isinstance(b, tuple) and len(b) == 4:
            b = b[:3]
        if isinstance(fac, (int, float)):
            if fac <= 0.0:
                return a
            if fac >= 1.0:
                return b
        n = self.node("ShaderNodeMix", "MIX_VEC", [(0, fac), (4, a), (5, b)],
                      data_type="VECTOR", clamp_factor=False)
        return n.outputs[1]

    def clamp01(self, x):
        return self.node("ShaderNodeClamp", "CLAMP01", [(0, x), (1, 0.0), (2, 1.0)],
                         clamp_type="MINMAX").outputs[0]

    def smoothstep01(self, x, lo=0.0, hi=1.0):
        return self.node("ShaderNodeMapRange", "SMOOTHSTEP",
                         [(0, x), (1, float(lo)), (2, float(hi)), (3, 0.0), (4, 1.0)],
                         interpolation_type="SMOOTHSTEP", clamp=True).outputs[0]

    def smootherstep_inv(self, x, lo=0.0, hi=1.0):
        """Exact 1 - (6t^5 - 15t^4 + 10t^3) for t = clamp((x - lo)/(hi - lo), 0, 1) in 1 node."""
        return self.node("ShaderNodeMapRange", "SMOOTHERSTEP_INV",
                         [(0, x), (1, float(lo)), (2, float(hi)), (3, 1.0), (4, 0.0)],
                         interpolation_type="SMOOTHERSTEP", clamp=True).outputs[0]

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
        """Remap [lo, hi] -> [0, 1] in 1 MapRange node before ColorRamp."""
        span = float(hi - lo)
        t = self.node("ShaderNodeMapRange", label + "映射",
                      [(0, value), (1, float(lo)), (2, float(hi)), (3, 0.0), (4, 1.0)],
                      interpolation_type="LINEAR", clamp=True).outputs[0]
        norm_stops = [((float(pos) - float(lo)) / span, rgb) for pos, rgb in stops]
        return self.ramp(t, norm_stops, label)

    def lobe(self, delta, width, label):
        m = self.scalar
        w3 = (3.0 * width) if isinstance(width, (int, float)) else m("MULTIPLY", 3.0, width)
        x = m("DIVIDE", m("ABSOLUTE", delta), w3)
        return self.ramp(x, [(0, 1), (.16, .85), (.333, .50), (.55, .15), (.78, .022), (1, 0)], label)

    def attribute(self, key, output="Fac"):
        return self.node("ShaderNodeAttribute", key, attribute_type="OBJECT", attribute_name=key).outputs[output]

    def shader(self, kind, label, *values):
        return self.node("ShaderNode" + kind, label, list(enumerate(values))).outputs[0]

    def transform(self, value, src, dst, mode="POINT"):
        return self.node("ShaderNodeVectorTransform", src + " → " + dst, [(0, value)],
                         vector_type=mode, convert_from=src, convert_to=dst).outputs[0]

    def ray_coordinates(self, geo):
        """Closest point and signed shell height along the view ray, in local mesh units."""
        v = self.vector
        local = self.transform(geo.outputs["Position"], "WORLD", "OBJECT")
        ray_back = v("NORMALIZE", geo.outputs["Incoming"])
        d_obj = v("NORMALIZE", self.transform(ray_back, "WORLD", "OBJECT", "VECTOR"))
        height = v("DOT_PRODUCT", local, d_obj)
        closest = v("SUBTRACT", local, v("SCALE", d_obj, height))
        return self.scalar("MULTIPLY", v("LENGTH", closest), P.VISIBLE), closest, local, ray_back, d_obj, height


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
    if isinstance(signed, (int, float)) and signed == 0:
        fac = g.scalar("ADD", .5, g.scalar("MULTIPLY", azimuth, .76))
    else:
        fac = g.scalar("ADD", .5, g.scalar("ADD", g.scalar("MULTIPLY", signed, 11),
                                           g.scalar("MULTIPLY", azimuth, .76)))
    return g.ramp(fac, [(0, (.025, .007, 1)), (.47, (.42, .002, 1)), (1, (1, .002, .14))], "蓝紫到品红")


def deflected(g, geo, b, straight, trans, local, ray_back, ray_orig_w=None,
              disturb="NONE", gravity_on=True, tint=(1, 1, 1), bump_vec=None):
    """Feature-pruned single-pass Cycles refraction supporting NONE / SWIRL / RIPPLE / SWIRL_RIPPLE
    and optional interior surface 凹凸 perturbation. Uses exact analytical sphere normal."""
    m, v = g.scalar, g.vector
    d = v("SCALE", ray_back, -1.0)
    backf = geo.outputs["Backfacing"]

    has_swirl = disturb in ("SWIRL", "SWIRL_RIPPLE")
    has_ripple = disturb in ("RIPPLE", "SWIRL_RIPPLE")
    has_disturb = has_swirl or has_ripple

    if gravity_on:
        g_val = g.attribute(P.GRAVITY)
        if not has_disturb:
            # Classic 0.6.0 exact radial range [1.34..1.72], zero quintic/swirl/ripple overhead.
            taper = g.ramp_range(b, P.TAPER_START, P.LENS_RADIAL, [(P.TAPER_START, 1.0), (P.LENS_RADIAL, 0.0)], "径向边缘归零")
            k_const = P.K
            alpha = m("MULTIPLY", taper, m("DIVIDE", m("MULTIPLY", g_val, k_const), m("MAXIMUM", b, 1.0)))
        else:
            # C2 quintic smoothstep s5 = 1 - (6t^5 - 15t^4 + 10t^3) across [1.12..2.08] in 1 node!
            s5 = g.smootherstep_inv(b, 1.12, 2.08)
            k_const = 0.020 if has_swirl else 0.210
            alpha0 = m("MULTIPLY", s5, m("DIVIDE", m("MULTIPLY", g_val, k_const), m("MAXIMUM", b, 1.0)))
            if has_ripple:
                rip_env = m("MULTIPLY",
                            m("MULTIPLY", m("POWER", m("SUBTRACT", 1.0, s5), 0.45), m("POWER", s5, 0.50)),
                            1.93)
                rip_phase = m("MULTIPLY", m("SUBTRACT", b, 1.12), 2.0 * math.pi * 2.5)
                rip_amp = 0.014 if has_swirl else 0.030
                rip_delta = m("MULTIPLY", m("MULTIPLY", g_val, rip_amp), m("MULTIPLY", rip_env, m("SINE", rip_phase)))
                alpha = m("ADD", alpha0, rip_delta)
            else:
                alpha = alpha0

        # Analytical sphere normal (exact even on 64x32 sphere!).
        n_out = v("NORMALIZE", g.transform(local, "OBJECT", "WORLD", "VECTOR"))
        inward = g.mix_vec(backf, v("SCALE", n_out, -1.0), n_out)
        tangent = v("NORMALIZE", v("SUBTRACT", inward, v("SCALE", d, v("DOT_PRODUCT", inward, d))))
        bent = v("ADD", v("SCALE", d, m("COSINE", alpha)), v("SCALE", tangent, m("SINE", alpha)))
        any_bend = m("ABSOLUTE", alpha)

        if has_swirl:
            ctr_w = g.transform((0, 0, 0), "OBJECT", "WORLD", "POINT")
            view_axis = v("NORMALIZE", v("SUBTRACT", ctr_w, ray_orig_w))
            omega = m("MULTIPLY", m("MULTIPLY", g_val, 2.72), m("POWER", s5, 1.35))
            bent = g.node("ShaderNodeVectorRotate", "旋涡绕视轴旋转",
                          [("Vector", bent), ("Axis", view_axis), ("Angle", omega)],
                          rotation_type="AXIS_ANGLE").outputs["Vector"]
            any_bend = m("ADD", any_bend, m("ABSOLUTE", omega))
    else:
        bent = d
        any_bend = 0.0

    if bump_vec is not None:
        in_disc = m("LESS_THAN", b, 1.0)
        b_len = v("LENGTH", bump_vec)
        has_bump = m("MULTIPLY", in_disc, m("GREATER_THAN", b_len, 1e-4))
        bent_bump = v("NORMALIZE", v("ADD", d, bump_vec))
        bent = g.mix_vec(has_bump, bent, bent_bump)
        straight = m("MULTIPLY", straight, m("SUBTRACT", 1.0, has_bump))
        bump_bend = m("MULTIPLY", b_len, has_bump)
        any_bend = bump_bend if isinstance(any_bend, float) else m("ADD", any_bend, bump_bend)

    ior_eff = m("ADD", m("MULTIPLY", P.IOR, m("SUBTRACT", 1.0, backf)),
                       m("MULTIPLY", 1.0 / P.IOR, backf))
    snell = v("NORMALIZE", v("SUBTRACT", d, v("SCALE", bent, P.IOR)))
    refraction = g.node("ShaderNodeBsdfRefraction", "入壳单次折射",
                        [("Color", tint), ("Roughness", 0), ("IOR", ior_eff), ("Normal", snell)])
    straight = m("MAXIMUM", straight, m("LESS_THAN", any_bend, .000001))
    return g.shader("MixShader", "单次偏折", straight, refraction.outputs[0], trans)


def inner_ring_emission(g, b, is_custom, main_col, default_col=(.010, .011, .021), radius=.914, strength=1.0):
    m, v = g.scalar, g.vector
    distance = m("ABSOLUTE", m("SUBTRACT", b, radius))
    prof = g.ramp(m("MULTIPLY", distance, 145), [(0, 1.0), (.45, .76), (1, 0.0)], "内侧细环")
    col = v("SCALE", g.mix_vec(.35, main_col, (1.0, 1.0, 1.0)), .020) if is_custom else default_col
    w = prof if strength == 1.0 else m("MULTIPLY", prof, strength)
    return v("SCALE", col, w)


def apply_spectral_hs(g, rgb, hue_shift, sat_scale):
    """Apply subtle +-14 deg hue & +-10% saturation variation to 叠色 emission ONLY (1 node)."""
    hue_in = g.scalar("ADD", 0.5, hue_shift)
    return g.node("ShaderNodeHueSaturation", "叠色微调", [
        ("Hue", hue_in), ("Saturation", sat_scale), ("Value", 1.0), ("Fac", 1.0), ("Color", rgb),
    ]).outputs["Color"]


ARC_PRISM = [
    (0.00, (1.00, 0.015, 0.44)),
    (0.14, (1.00, 0.76, 0.92)),
    (0.26, (0.54, 0.10, 1.00)),
    (0.38, (1.00, 0.04, 0.50)),
    (0.50, (1.00, 0.28, 0.005)),
    (0.62, (0.68, 1.00, 0.01)),
    (0.75, (0.00, 0.94, 1.00)),
    (0.88, (0.48, 0.14, 1.00)),
    (1.00, (1.00, 0.015, 0.44)),
]
ARC_PINK = [
    (0.00, (1.00, 0.010, 0.42)),
    (0.20, (1.00, 0.06, 0.62)),
    (0.36, (1.00, 0.72, 0.94)),
    (0.52, (0.56, 0.12, 1.00)),
    (0.70, (0.88, 0.04, 0.78)),
    (0.86, (1.00, 0.015, 0.46)),
    (1.00, (1.00, 0.010, 0.42)),
]


def shared_split_arcs_group(scheme_mode="SPECTRAL", gap_on=False):
    """Lean scheme-specialized ShaderNodeTree for 分色细弧 (0.8.0).
    Only builds the active colour scheme (叠色 or 自定义), prunes gap trig when 断口长度 == 0."""
    is_custom = (scheme_mode == "CUSTOM")
    tag = ("自定义" if is_custom else "叠色") + ("·断口" if gap_on else "")
    label = f"黑洞 · 分色细弧 · {tag} 0.8.0"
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
    _in("色相偏", "NodeSocketFloat", 0.0)
    _in("变化D", "NodeSocketVector", (0.0, 1.0, 1.0))
    _in("变化E", "NodeSocketVector", (0.0, 0.0, 0.0))
    if gap_on:
        _in("断口长度", "NodeSocketFloat", 0.0)
        _in("断口位置", "NodeSocketFloat", P.DEFAULT_ARC_GAP_POS)
    if is_custom:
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
    hue_ph = gin.outputs["色相偏"]
    sep_vd = g.node("ShaderNodeSeparateXYZ", "细弧变化D", [(0, gin.outputs["变化D"])])
    lobe_ph, spread_mul, bright_mul = sep_vd.outputs["X"], sep_vd.outputs["Y"], sep_vd.outputs["Z"]
    sep_ve = g.node("ShaderNodeSeparateXYZ", "细弧变化E", [(0, gin.outputs["变化E"])])
    p4_v, rim_ph2 = sep_ve.outputs["X"], sep_ve.outputs["Y"]

    t = m("MAXIMUM", thickness, 0.10)
    radial = m("DIVIDE", m("SUBTRACT", b, base_r), t)
    outside_only = g.ramp(m("DIVIDE", radial, 0.0045), [(0.0, 0.0), (1.0, 1.0)], "细弧仅在盘外")

    min_w = m("DIVIDE", g.node("ShaderNodeClamp", "像素宽限幅",
                               [(0, px_w), (1, 0.0030), (2, 0.014)], clamp_type="MINMAX").outputs[0], t)

    theta_rel = m("ARCTAN2", cross, align)
    u_rel = m("ADD", m("DIVIDE", theta_rel, 2.0 * math.pi), 0.5)

    align01 = g.clamp01(m("ADD", 0.5, m("MULTIPLY", 0.5, align)))
    spread_main = m("POWER", align01, 1.55)

    if gap_on:
        gap_deg = gin.outputs["断口长度"]
        gap_pos = gin.outputs["断口位置"]
        gphi = m("MULTIPLY", gap_pos, math.pi / 180.0)
        gx, gy = m("SINE", gphi), m("COSINE", gphi)
        cos_d = g.node("ShaderNodeClamp", "断口余弦",
                       [(0, m("ADD", m("MULTIPLY", ux, gx), m("MULTIPLY", uy, gy))),
                        (1, -0.9999), (2, 0.9999)], clamp_type="MINMAX").outputs[0]
        ang_d = m("ARCCOSINE", cos_d)
        half_g = m("MULTIPLY", gap_deg, math.pi / 360.0)
        has_gap = g.clamp01(m("DIVIDE", gap_deg, 3.0))
        fade_w = m("MAXIMUM", m("ADD", m("MULTIPLY", half_g, 0.48), 0.16), 0.001)

    if is_custom:
        main_col = gin.outputs["主色"]
        glow_col = gin.outputs["辉光色"]
        inner_col = gin.outputs["内部色"]
        cust_hot = hot_core_color(g, main_col, 0.55)
        cust_deep = g.mix_vec(0.45, glow_col, inner_col)

    # Reuse 2*theta_rel and 3*theta_rel across all 4 arcs
    th2 = m("MULTIPLY", theta_rel, 2.0)
    th3 = m("MULTIPLY", theta_rel, 3.0)

    def _lobe_pos(th_mul, phase, power=1.5):
        c = m("COSINE", m("ADD", th_mul, phase))
        return m("POWER", g.clamp01(m("ADD", 0.5, m("MULTIPLY", 0.5, c))), power)

    def _arc_extent(center_rad, half_span_deg, fade_deg):
        if half_span_deg >= 179.0:
            return None
        dc = m("COSINE", m("SUBTRACT", theta_rel, center_rad))
        dist_ang = m("ARCCOSINE", g.node("ShaderNodeClamp", "弧段余弦",
                                         [(0, dc), (1, -0.9999), (2, 0.9999)], clamp_type="MINMAX").outputs[0])
        hs = math.radians(half_span_deg)
        fw = max(math.radians(fade_deg), 0.05)
        return g.smoothstep01(m("DIVIDE", m("SUBTRACT", hs, dist_ang), fw))

    arc_defs = [
        ("中亮主弧", 0.003, 0.036, 0.016, -0.72, 0.008, 1.35,
         -14.0, 126.0, 42.0,
         0.0030, 0.0048, 0.85, 6.2, 2.4, 0.14,
         "prism", 0.06, 0.00),
        ("中亮副弧", 0.004, 0.066, 0.024, 1.25, 0.010, -0.82,
         30.0, 112.0, 40.0,
         0.0026, 0.0042, -1.10, 4.4, 1.6, 0.12,
         "pink", 0.34, 0.05),
        ("外发丝1", 0.008, 0.092, 0.026, -1.48, 0.012, 2.05,
         -6.0, 92.0, 36.0,
         0.0024, 0.0034, 2.20, 2.2, 0.65, 0.08,
         "pink", 0.64, 0.11),
        ("对侧微弧", 0.005, 0.014, 0.030, 2.55, 0.012, -1.85,
         158.0, 94.0, 36.0,
         0.0024, 0.0036, -2.05, 3.0, 1.0, 0.10,
         "prism", 0.46, 0.08),
    ]

    total = None
    for idx_a, (label_a, sep_base, sep_main, sep_l2, ph2, sep_l3, ph3,
                c_deg, h_span, f_deg,
                w_min, w_max, w_ph, e_core, e_sh, w_mix,
                pal_key, col_ph, stagger) in enumerate(arc_defs):

        sign_a = 1.0 if (idx_a % 2 == 0) else -0.85
        ph2_v = m("ADD", ph2, m("MULTIPLY", lobe_ph, sign_a))
        ph3_v = m("ADD", ph3, m("MULTIPLY", rim_ph2, -sign_a))
        l2 = _lobe_pos(th2, ph2_v, 1.75)
        l3 = _lobe_pos(th3, ph3_v, 1.90)
        off_raw = m("ADD", sep_base,
                    m("MULTIPLY",
                      m("ADD", m("MULTIPLY", sep_main, spread_main),
                        m("ADD", m("MULTIPLY", sep_l2, l2), m("MULTIPLY", sep_l3, l3))),
                      spread_mul))
        off = m("MINIMUM", off_raw, 0.195)

        mod_ang = _lobe_pos(th2, m("ADD", w_ph, m("MULTIPLY", lobe_ph, 0.55 * sign_a)), 1.25)
        w_var = m("ADD", 1.0, m("MULTIPLY", p4_v, 0.18 * sign_a))
        w_target = m("MULTIPLY", m("ADD", w_min, m("MULTIPLY", w_max - w_min, mod_ang)), w_var)
        w_eff = m("MAXIMUM", w_target, min_w)
        aa_gain = m("POWER", m("DIVIDE", w_target, w_eff), 0.72)

        delta = m("SUBTRACT", radial, off)
        c_lobe = g.lobe(delta, w_eff, label_a + "芯")
        g_lobe = g.lobe(delta, m("MULTIPLY", w_eff, 1.95), label_a + "柔光")

        c_rad_v = m("ADD", math.radians(c_deg), m("MULTIPLY", p4_v, math.radians(38.0) * sign_a))
        ext = _arc_extent(c_rad_v, h_span, f_deg)
        amp_var = m("ADD", 0.52, m("MULTIPLY", 0.58, mod_ang))
        if ext is not None:
            amp_var = m("MULTIPLY", amp_var, ext)
        amp_var = m("MULTIPLY", m("MULTIPLY", amp_var, aa_gain), bright_mul)

        if gap_on:
            hg_i = m("ADD", half_g, m("MULTIPLY", stagger, has_gap)) if stagger > 0.0 else half_g
            gv_smooth = g.smoothstep01(m("DIVIDE", m("SUBTRACT", ang_d, m("MULTIPLY", hg_i, 0.74)), fade_w))
            gv_i = m("ADD", m("SUBTRACT", 1.0, has_gap), m("MULTIPLY", has_gap, gv_smooth))
            arc_scale = m("MULTIPLY", amp_var, gv_i)
        else:
            arc_scale = amp_var

        p_i = m("FRACT", m("ADD", u_rel, m("ADD", col_ph, hue_ph)))
        if is_custom:
            ang_p = m("MULTIPLY", p_i, 2.0 * math.pi)
            w1 = m("ADD", 0.5, m("MULTIPLY", 0.5, m("SINE", ang_p)))
            w2 = m("ADD", 0.5, m("MULTIPLY", 0.5, m("COSINE", ang_p)))
            col_i = g.mix_vec(w2, g.mix_vec(w1, cust_deep, glow_col), g.mix_vec(w1, main_col, cust_hot))
        else:
            col_i = g.ramp(p_i, ARC_PRISM if pal_key == "prism" else ARC_PINK, label_a + "流色")
        core_c = g.mix_vec(w_mix, col_i, (1.0, 0.97, 1.0))

        arc_em = v("ADD",
                   v("SCALE", core_c, m("MULTIPLY", e_core, c_lobe)),
                   v("SCALE", col_i, m("MULTIPLY", e_sh, g_lobe)))
        arc_em = v("SCALE", arc_em, arc_scale)
        total = arc_em if total is None else v("ADD", total, arc_em)

    out_em = v("SCALE", total, outside_only)
    g.node("NodeGroupOutput", "分色细弧输出", [(0, out_em)])
    return tree


def shared_rainbow_fringe_group():
    """Shared lean spectral rainbow rim fringe (0.8.0):
    Cyan/green/yellow on the inner lip (d < 0), pink/magenta/violet on the outer lip (d > 0),
    with angular spectral flow shifted by 变化's 色相偏. Always spectral even in 自定义 mode!"""
    label = "黑洞 · 彩虹描边层 0.8.0"
    existing = bpy.data.node_groups.get(label)
    if existing and existing.type == "SHADER":
        return existing

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    def _in(name, stype, default=0.0):
        s = tree.interface.new_socket(name=name, in_out="INPUT", socket_type=stype)
        if hasattr(s, "default_value"):
            s.default_value = default
        return s

    _in("径向距离", "NodeSocketFloat", 0.0)
    _in("方位相", "NodeSocketFloat", 0.0)
    _in("宽度", "NodeSocketFloat", 1.0)
    _in("强度", "NodeSocketFloat", 0.35)
    tree.interface.new_socket(name="虹边发光", in_out="OUTPUT", socket_type="NodeSocketColor")

    g = Graph(tree)
    m, v = g.scalar, g.vector
    gin = g.node("NodeGroupInput", "彩边输入")
    d_raw = gin.outputs["径向距离"]
    u_ang = gin.outputs["方位相"]
    width = m("MAXIMUM", gin.outputs["宽度"], 0.25)
    strength = m("MAXIMUM", gin.outputs["强度"], 0.0)

    d = m("DIVIDE", d_raw, width)
    ang = m("MULTIPLY", u_ang, 2.0 * math.pi)
    s_flow = m("ADD", 0.5, m("MULTIPLY", 0.5, m("SINE", ang)))
    c_flow = m("ADD", 0.5, m("MULTIPLY", 0.5, m("COSINE", ang)))
    mod_in = m("ADD", 0.72, m("MULTIPLY", 0.38, s_flow))
    mod_out = m("ADD", 0.72, m("MULTIPLY", 0.38, c_flow))

    # Crisp, non-overlapping spectral dispersion bands in the AgX/Filmic peak-chroma sweet spot!
    # Spatially separated from the white-clipped rim core so colours stay vivid instead of clipping to white:
    # Inner side (d < 0): electric cyan -> emerald green -> warm yellow
    l_cyan = g.lobe(m("ADD", d, 0.036), 0.0085, "内青边")
    l_grn = g.lobe(m("ADD", d, 0.020), 0.0068, "内绿黄边")
    c_cyan = g.mix_vec(c_flow, (0.00, 0.88, 1.00), (0.02, 0.42, 1.00))
    c_grn = g.mix_vec(s_flow, (0.04, 1.00, 0.14), (1.00, 0.82, 0.00))

    # Outer side (d > 0): hot magenta/coral -> electric violet/cobalt
    l_pink = g.lobe(m("SUBTRACT", d, 0.022), 0.0075, "外品红边")
    l_vio = g.lobe(m("SUBTRACT", d, 0.040), 0.0105, "外紫边")
    c_pink = g.mix_vec(s_flow, (1.00, 0.01, 0.44), (1.00, 0.22, 0.00))
    c_vio = g.mix_vec(c_flow, (0.44, 0.02, 1.00), (0.00, 0.52, 1.00))

    in_em = v("ADD", v("SCALE", c_cyan, m("MULTIPLY", 3.8, l_cyan)),
                     v("SCALE", c_grn, m("MULTIPLY", 3.6, l_grn)))
    out_em = v("ADD", v("SCALE", c_pink, m("MULTIPLY", 4.2, l_pink)),
                      v("SCALE", c_vio, m("MULTIPLY", 3.6, l_vio)))
    combined = v("ADD", v("SCALE", in_em, mod_in), v("SCALE", out_em, mod_out))
    out_col = v("SCALE", combined, strength)

    g.node("NodeGroupOutput", "彩边输出", [(0, out_col)])
    return tree


def _eval_rainbow_fringe(g, d_rad, u_ang, strength, width=1.0, label="彩虹描边"):
    return g.node("ShaderNodeGroup", label, [
        ("径向距离", d_rad), ("方位相", u_ang), ("宽度", width), ("强度", strength),
    ], node_tree=shared_rainbow_fringe_group()).outputs["虹边发光"]


def filament_emission(g, style_id, ctx, root, reach, *, is_outline=False, preview=False):
    """Procedural outer filaments and their daylight backing."""
    m, v = g.scalar, g.vector
    b = ctx["b"]
    align, cross = ctx["align"], ctx["cross"]
    theta = m("ARCTAN2", cross, align)
    inflow_ang = m("SUBTRACT", theta, m("MULTIPLY", ctx["lobe_ph"], 0.35))
    cos_in = m("COSINE", inflow_ang)
    sin_in = m("SINE", inflow_ang)

    use_backing = (not is_outline) or (style_id in ("SPLIT", "ACCRETION", "MULTI_RING"))

    # 0.8.4: Full-360° balanced halo with mild 1.5–1.7× brighter side (rotated by 光环位置, varied by 变化).
    # Never collapses the opposite side to dark!
    facing_in = g.clamp01(m("ADD", 0.5, m("MULTIPLY", 0.5, cos_in)))
    inflow_wide = facing_in
    inflow_hot = m("MULTIPLY", facing_in, facing_in)
    reach_mul = g.node("ShaderNodeClamp", "光丝范围限幅", [
        (0, ctx["filament_reach"]), (1, 0.5), (2, 2.0),
    ], clamp_type="MINMAX").outputs[0]
    eff_reach = m("MULTIPLY", reach, reach_mul)

    if is_outline:
        inner_off = 0.045 * reach
        gap_off = 0.115 * reach
        band_span = m("MULTIPLY", eff_reach, 0.88)
        arc_w = 0.011
    elif style_id == "ACCRETION":
        inner_off = 0.056
        gap_off = 0.145
        band_span = m("MULTIPLY", eff_reach, 0.86)
        arc_w = 0.0085
    elif style_id == "MULTI_RING":
        inner_off = 0.065
        gap_off = 0.155
        band_span = m("MULTIPLY", eff_reach, 0.86)
        arc_w = 0.0090
    elif style_id == "SPLIT":
        inner_off = 0.055
        gap_off = 0.175
        band_span = m("MULTIPLY", eff_reach, 0.86)
        arc_w = 0.0085
    else:
        inner_off = 0.055
        gap_off = 0.128
        band_span = m("MULTIPLY", eff_reach, 0.88)
        arc_w = 0.0085

    r_inner_arc = root + inner_off
    band_start = root + gap_off

    # Accretion keeps a fixed radial profile as its bright side turns around the centre.
    if style_id == "ACCRETION":
        flare = 1.0
    elif ctx.get("instance_var"):
        flare = m("ADD", 0.78, m("MULTIPLY", facing_in, 0.48))
    else:
        flare = m("ADD", 0.92, m("MULTIPLY", facing_in, 0.16))
    r_band = m("DIVIDE", m("SUBTRACT", b, band_start), m("MULTIPLY", band_span, flare))

    alpha_acc = 0.0
    tint_col = None

    if use_backing:
        # Deep chroma-preserving transparent backing tint for daylight (ZERO green leak on violet/magenta, deep bronze on accretion)
        if style_id == "ACCRETION":
            tint_col = g.mix_vec(0.28, (0.075, 0.014, 0.001), v("SCALE", ctx["glow_col"], 0.14)) if ctx["is_custom"] else (0.12, 0.008, 0.10)
        elif style_id == "MULTI_RING":
            if ctx["is_custom"]:
                sat_g = v("MULTIPLY", ctx["glow_col"], ctx["glow_col"])
                tint_col = g.mix_vec(0.45, (0.020, 0.0002, 0.14), v("SCALE", sat_g, 0.16))
            else:
                tint_col = (0.030, 0.0005, 0.18)
        elif style_id == "SPLIT":
            if ctx["is_custom"]:
                sat_g = v("MULTIPLY", ctx["glow_col"], ctx["glow_col"])
                tint_col = v("SCALE", sat_g, 0.14)
            else:
                tint_col = g.mix_vec(inflow_wide, (0.006, 0.032, 0.15), (0.11, 0.0004, 0.055))
        else:
            if ctx["is_custom"]:
                sat_g = v("MULTIPLY", ctx["glow_col"], ctx["glow_col"])
                tint_col = v("SCALE", sat_g, 0.18)
            else:
                pal = P.STYLE_SPECTRAL_GLOW.get(style_id, (0.4, 0.1, 0.3))
                tint_col = v("SCALE", pal, 0.18)

    fil_str = ctx["filament_strength"]

    r_j_in = m("SUBTRACT", 1.0, r_band)
    if preview or (is_outline and style_id == "CONCENTRIC"):
        # Analytic spiral filament wave for wide CONCENTRIC outline halo (zero 3D noise -> keeps Torus < 285 ms!)
        sp_ph = m("ADD", m("MULTIPLY", r_band, 26.0), m("MULTIPLY", theta, 2.0))
        sp_w1 = m("POWER", m("ADD", 0.5, m("MULTIPLY", 0.5, m("SINE", sp_ph))), 3.0)
        sp_w2 = m("POWER", m("ADD", 0.5, m("MULTIPLY", 0.5, m("COSINE", m("SUBTRACT", m("MULTIPLY", r_band, 44.0), theta)))), 4.0)
        j_raw = m("MULTIPLY", m("ADD", m("MULTIPLY", sp_w1, 0.72), m("MULTIPLY", sp_w2, 0.45)), 3.2)
    else:
        twist_j = m("ADD", theta, m("MULTIPLY", g.clamp01(r_band), m("ADD", 0.32, m("MULTIPLY", ctx["p2"], 0.22))))
        j_grp = g.node("ShaderNodeGroup", "J吸积光丝", [
            ("RadiusU", r_j_in),
            ("CosTheta", m("COSINE", twist_j)),
            ("SinTheta", m("SINE", twist_j)),
            ("Height", m("MULTIPLY", ctx["filament_height"], 0.00035)),
            ("SeedOffset", ctx["var_c"]),
        ], node_tree=load_j_filament_group(lite=is_outline))
        j_raw = j_grp.outputs["Filament"]

    in_j_band = m("MULTIPLY", g.smoothstep01(r_band, -0.02, 0.06), g.smoothstep01(r_band, 1.02, 0.86))
    j_dir_amp = m("ADD", 0.70, m("MULTIPLY", facing_in, 0.38))
    j_body = m("MULTIPLY", m("MULTIPLY", j_raw, in_j_band), j_dir_amp)

    # High-saturation filament palettes
    if style_id == "ACCRETION":
        if ctx["is_custom"]:
            # Faithful J copper-gold palette: deep copper-amber -> warm J copper (1.0, 0.497, 0.249) -> warm gold core
            j_deep = g.mix_vec(0.35, (0.86, 0.25, 0.03), ctx["glow_col"])
            j_mid = g.mix_vec(0.32, (1.0, 0.49685, 0.24872), ctx["main_col"])
            j_hot = (1.0, 0.80, 0.44)
            mid_t = g.smoothstep01(j_raw, 0.35, 2.2)
            hot_t = g.smoothstep01(j_raw, 2.4, 8.8)
            j_col = g.mix_vec(hot_t, g.mix_vec(mid_t, j_deep, j_mid), j_hot)
        else:
            phase = m("FRACT", m("ADD", m("ADD", m("DIVIDE", theta, math.tau), 0.5), ctx["arc_hue_phase"]))
            j_col = g.ramp(phase, ARC_PRISM, "吸积叠色丝")
        j_gain = 1.15
    elif style_id == "SPLIT":
        if ctx["is_custom"]:
            j_col = g.mix_vec(g.smoothstep01(j_raw, 1.4, 7.0), ctx["glow_col"], hot_core_color(g, ctx["main_col"], 0.18))
        else:
            pink_blue = g.mix_vec(inflow_wide, (0.14, 0.42, 1.00), (1.00, 0.12, 0.52))
            j_col = g.mix_vec(inflow_hot, pink_blue, (1.00, 0.40, 0.76))
        j_gain = 0.24
    elif style_id == "MULTI_RING":
        if ctx["is_custom"]:
            # Pure saturated electric violet (squared glow_col kills green wash over daylight walls!)
            sat_g = v("MULTIPLY", ctx["glow_col"], ctx["glow_col"])
            c_deep = g.mix_vec(0.25, sat_g, (0.14, 0.005, 1.00))
            c_hi = g.mix_vec(0.32, sat_g, ctx["glow_col"])
            j_col = g.mix_vec(g.smoothstep01(j_raw, 1.4, 7.5), c_deep, c_hi)
        else:
            phase = m("FRACT", m("ADD", m("ADD", m("DIVIDE", theta, math.tau), 0.5), ctx["arc_hue_phase"]))
            j_col = g.ramp(phase, ARC_PRISM, "多环叠色丝")
        j_gain = 0.30
    else:
        if ctx["is_custom"]:
            j_col = g.mix_vec(g.smoothstep01(j_raw, 1.2, 6.5), ctx["glow_col"], ctx["main_col"])
        else:
            pal = P.STYLE_SPECTRAL_GLOW.get(style_id, (1.0, 0.45, 0.80))
            j_col = g.mix_vec(g.smoothstep01(j_raw, 1.2, 6.5), pal, hot_core_color(g, pal, 0.25))
        j_gain = 0.36

    j_em = v("SCALE", j_col, m("MULTIPLY", j_body, j_gain))

    # Faint cool arc in the gap before the main filaments.
    d_inner = m("SUBTRACT", b, r_inner_arc)
    inner_core = g.lobe(d_inner, arc_w, "J内淡冷弧芯")
    shoulder_mod = m("ADD", 0.22, m("MULTIPLY", 0.78, m("POWER", m("ABSOLUTE", sin_in), 1.35)))
    inner_prof = m("MULTIPLY", inner_core, shoulder_mod)
    cool_arc_col = (0.58, 0.76, 1.00)
    if ctx["is_custom"] and style_id != "ACCRETION":
        cool_arc_col = g.mix_vec(0.14, cool_arc_col, hot_core_color(g, ctx["main_col"], 0.30))
    inner_gain = 1.28 if style_id == "ACCRETION" else 0.55
    inner_arc_em = v("SCALE", cool_arc_col, m("MULTIPLY", inner_prof, inner_gain))

    fil_em = v("SCALE", v("ADD", j_em, inner_arc_em), fil_str)
    if use_backing:
        j_vis = g.clamp01(m("MULTIPLY", j_body, 0.85))
        if style_id == "ACCRETION":
            # Keep dark moat + dark inter-filament gaps deeply darkened against bright cloudy sky!
            rim_collar = g.ramp_range(b, 0.99, 1.78, [
                (0.99, 0.96), (1.12, 0.88), (1.42, 0.74), (1.66, 0.35), (1.78, 0.0),
            ], "日光吸积暗隙衬底")
        else:
            collar_hi = 1.36 if style_id == "MULTI_RING" else (1.26 if style_id == "SPLIT" else 1.24)
            collar_mid = 1.22 if style_id == "MULTI_RING" else 1.16
            rim_collar = g.ramp_range(b, 0.99, collar_hi, [
                (0.99, 0.98), (1.13, 0.94), (collar_mid, 0.65), (collar_hi, 0.0),
            ], "日光紧致光环衬底")
        # 0.8.18: 分色光环 used a weak 0.35 backing, so on white ground and bright sky the outer
        # filaments disappeared. Same backing as the other styles; dark scenes are unaffected.
        j_back_w = SPLIT_FILAMENT_BACKING if style_id == "SPLIT" else 0.95
        fil_dens = g.clamp01(m("ADD",
                               m("MULTIPLY", j_vis, j_back_w),
                               m("ADD", m("MULTIPLY", inner_prof, 0.45), rim_collar)))
        alpha_acc = m("MULTIPLY", fil_dens, g.clamp01(m("MULTIPLY", fil_str, 2.00)))
        if style_id == "SPLIT":
            # 0.8.18: in daylight the dark moat between the rim and the filaments showed plain white
            # ground. A saturated rim-coloured collar tints it (like the violet collar of
            # ref_daylight_museum). It multiplies the background only, so dark scenes stay as they were.
            d_rim = m("MULTIPLY", m("SUBTRACT", b, root), 0.60 / reach)
            collar_w = g.ramp_range(d_rim, 0.0, 0.40, [
                (0.0, 0.90), (0.06, 0.76), (0.16, 0.44), (0.28, 0.13), (0.40, 0.0),
            ], "日光分色光环色领")
            collar_w = m("MULTIPLY", collar_w, g.clamp01(m("MULTIPLY", fil_str, 2.00)))
            if ctx["is_custom"]:
                sat_g = v("MULTIPLY", ctx["glow_col"], ctx["glow_col"])
                collar_col = g.mix_vec(0.35, sat_g, ctx["glow_col"])
            else:
                collar_col = g.mix_vec(inflow_wide, (0.28, 0.07, 0.88), (0.80, 0.05, 0.62))
            ctx["split_collar"] = (collar_w, collar_col)
    return fil_em, alpha_acc, tint_col


def sphere_core_starfield(g, b, align, cross, ctx, nebula_image=None, style_id=None):
    """0.8.4 subtle fake starfield inside the sphere dark core (b < 0.96, on CONTACT shell):
    - Per-seed full-panorama region + mirror flip
    - Mirror-wrapped & dark-to-mid bandpass gated -> ZERO grey nebula waves even on blazing EXR/HDR!
    - ~1/3 brightness of 0.8.2 (tex gain 0.22, curved streak 0.11); gold-tinted on ACCRETION."""
    m, v = g.scalar, g.vector
    a_img = resolve_nebula_image(nebula_image)
    star_str = ctx["starfield_strength"]
    theta = m("ARCTAN2", cross, align)

    b_cl = g.clamp01(m("DIVIDE", b, 0.96))
    b_lens = m("POWER", m("MAXIMUM", b_cl, 1e-4), 0.74)
    th_c = m("ADD", m("ADD", theta, ctx["rim_ph2"]), m("MULTIPLY", b_lens, 0.45))
    cx_c = m("MULTIPLY", b_lens, m("COSINE", th_c))
    cy_c = m("MULTIPLY", b_lens, m("SINE", th_c))

    flip_c = m("SUBTRACT", m("MULTIPLY", m("GREATER_THAN", ctx["p3"], 0.0), 2.0), 1.0)
    u_c0 = m("ADD", m("MULTIPLY", ctx["extra_phase"], 1.37), m("MULTIPLY", ctx["p1"], 0.35))
    v_c0 = m("ADD", 0.50, m("MULTIPLY", ctx["p2"], 0.34))
    u_lin = m("ADD", u_c0, m("MULTIPLY", m("MULTIPLY", cx_c, 0.46), flip_c))
    v_lin = m("ADD", v_c0, m("MULTIPLY", cy_c, 0.64))
    u_core = _mirror_wrap01(g, _nebula_axis(g, u_lin, P.NEBULA_U), "暗核U镜像")
    v_core = _mirror_wrap01(g, _nebula_axis(g, v_lin, P.NEBULA_V), "暗核V镜像")
    uv_core = g.node("ShaderNodeCombineXYZ", "暗核星空UV", [("X", u_core), ("Y", v_core)]).outputs["Vector"]

    tex_raw = g.node("ShaderNodeTexImage", "暗核A星云", [("Vector", uv_core)],
                     image=a_img, extension="REPEAT", interpolation="Linear").outputs["Color"]
    tex, luma, _, _ = _hdr_compress_color(g, tex_raw, "暗核HDR压限")

    # 2-neighbor local-maximum peak detector + dark-neighborhood gate + strict linear ceiling:
    # Kills BOTH blazing HDR wave bodies AND smooth wave flanks/contours while keeping crisp dark-space stars!
    du_hp, dv_hp = 0.0085, 0.0065
    uv_p = g.node("ShaderNodeCombineXYZ", "暗核邻域P", [
        ("X", _mirror_wrap01(g, m("ADD", u_core, du_hp), "暗核U+")),
        ("Y", _mirror_wrap01(g, m("ADD", v_core, dv_hp), "暗核V+")),
    ]).outputs["Vector"]
    uv_m = g.node("ShaderNodeCombineXYZ", "暗核邻域M", [
        ("X", _mirror_wrap01(g, m("SUBTRACT", u_core, du_hp), "暗核U-")),
        ("Y", _mirror_wrap01(g, m("SUBTRACT", v_core, dv_hp), "暗核V-")),
    ]).outputs["Vector"]
    tex_p = g.node("ShaderNodeTexImage", "暗核A星云邻域P", [("Vector", uv_p)],
                   image=a_img, extension="REPEAT", interpolation="Linear").outputs["Color"]
    tex_m = g.node("ShaderNodeTexImage", "暗核A星云邻域M", [("Vector", uv_m)],
                   image=a_img, extension="REPEAT", interpolation="Linear").outputs["Color"]
    lp_raw = m("MAXIMUM", v("DOT_PRODUCT", v("MAXIMUM", tex_p, (0.0, 0.0, 0.0)), (0.2126, 0.7152, 0.0722)), 0.0)
    lm_raw = m("MAXIMUM", v("DOT_PRODUCT", v("MAXIMUM", tex_m, (0.0, 0.0, 0.0)), (0.2126, 0.7152, 0.0722)), 0.0)
    lp_c = m("DIVIDE", lp_raw, m("ADD", 1.0, m("MULTIPLY", lp_raw, 2.20)))
    lm_c = m("DIVIDE", lm_raw, m("ADD", 1.0, m("MULTIPLY", lm_raw, 2.20)))
    peak = m("MAXIMUM", m("MINIMUM", m("SUBTRACT", luma, lp_c), m("SUBTRACT", luma, lm_c)), 0.0)
    dark_bg = g.smootherstep_inv(m("MAXIMUM", lp_raw, lm_raw), 0.06, 0.24)
    core_pts = m("MULTIPLY", m("POWER", g.smoothstep01(peak, 0.032, 0.22), 2.15), dark_bg)
    core_env = g.ramp_range(b, 0.0, 0.96, [
        (0.00, 0.50), (0.35, 0.90), (0.78, 1.00), (0.91, 0.30), (0.96, 0.00),
    ], "暗核星空包络")
    if style_id == "ACCRETION" and ctx.get("is_custom"):
        tex_core_col = v("SCALE", (1.0, 0.72, 0.32), luma)
    else:
        tex_core_col = tex
    core_tex_em = v("MINIMUM",
                    v("SCALE", tex_core_col, m("MULTIPLY", m("MULTIPLY", core_pts, core_env), 0.22)),
                    (0.014, 0.014, 0.014))

    # 1 whisper-faint curved lensed crescent streak (~1/3 of 0.8.2's 0.34 -> 0.11, thinner 0.0055!)
    r_streak = m("ADD", 0.76, m("MULTIPLY", ctx["p4"], 0.06))
    st_rad = g.lobe(m("SUBTRACT", b, r_streak), 0.0055, "暗核透镜弧径")
    ang_st = m("SUBTRACT", theta, m("ADD", ctx["lobe_ph"], 1.15))
    st_az = m("MULTIPLY", m("POWER", g.clamp01(m("SUBTRACT", m("COSINE", ang_st), 0.74)), 1.7), 3.4)
    st_col = (1.0, 0.76, 0.42) if (style_id == "ACCRETION" and ctx.get("is_custom")) else (0.58, 0.76, 1.00)
    streak_em = v("SCALE", st_col, m("MULTIPLY", m("MULTIPLY", st_rad, st_az), 0.11))

    in_core = m("LESS_THAN", b, 0.96)
    return v("SCALE", v("ADD", core_tex_em, streak_em), m("MULTIPLY", in_core, star_str))


def outline_core_starfield(g, p_obj, n_obj, i_w, var_c_v, p1, p2, p3, extra_phase, lobe_ph, rim_u, star_str,
                           nebula_image=None, style_id=None, is_custom=False):
    """0.8.4 subtle per-seed fake starfield inside outline & merge group dark cores (local-peak HDR-safe)."""
    m, v = g.scalar, g.vector
    a_img = resolve_nebula_image(nebula_image)
    p_cam = g.transform(p_obj, "OBJECT", "CAMERA", "VECTOR")
    sep = g.node("ShaderNodeSeparateXYZ", "轮廓星空坐标", [(0, p_cam)])
    flip_c = m("SUBTRACT", m("MULTIPLY", m("GREATER_THAN", p3, 0.0), 2.0), 1.0)
    u_c0 = m("ADD", m("MULTIPLY", extra_phase, 1.37), m("MULTIPLY", p1, 0.35))
    v_c0 = m("ADD", 0.50, m("MULTIPLY", p2, 0.34))
    u_lin = m("ADD", u_c0, m("MULTIPLY", m("MULTIPLY", sep.outputs["X"], 0.38), flip_c))
    v_lin = m("ADD", v_c0, m("MULTIPLY", sep.outputs["Y"], 0.56))
    u_c = _mirror_wrap01(g, _nebula_axis(g, u_lin, P.NEBULA_U), "轮廓星U镜像")
    v_c = _mirror_wrap01(g, _nebula_axis(g, v_lin, P.NEBULA_V), "轮廓星V镜像")
    uv_c = g.node("ShaderNodeCombineXYZ", "轮廓暗核星空UV", [("X", u_c), ("Y", v_c)]).outputs["Vector"]
    tex_raw = g.node("ShaderNodeTexImage", "轮廓A星空", [("Vector", uv_c)],
                     image=a_img, extension="REPEAT", interpolation="Linear").outputs["Color"]
    tex, luma, _, _ = _hdr_compress_color(g, tex_raw, "轮廓暗核HDR压限")

    du_hp, dv_hp = 0.0085, 0.0065
    uv_p = g.node("ShaderNodeCombineXYZ", "轮廓邻域P", [
        ("X", _mirror_wrap01(g, m("ADD", u_c, du_hp), "轮廓星U+")),
        ("Y", _mirror_wrap01(g, m("ADD", v_c, dv_hp), "轮廓星V+")),
    ]).outputs["Vector"]
    uv_m = g.node("ShaderNodeCombineXYZ", "轮廓邻域M", [
        ("X", _mirror_wrap01(g, m("SUBTRACT", u_c, du_hp), "轮廓星U-")),
        ("Y", _mirror_wrap01(g, m("SUBTRACT", v_c, dv_hp), "轮廓星V-")),
    ]).outputs["Vector"]
    tex_p = g.node("ShaderNodeTexImage", "轮廓A星空邻域P", [("Vector", uv_p)],
                   image=a_img, extension="REPEAT", interpolation="Linear").outputs["Color"]
    tex_m = g.node("ShaderNodeTexImage", "轮廓A星空邻域M", [("Vector", uv_m)],
                   image=a_img, extension="REPEAT", interpolation="Linear").outputs["Color"]
    lp_raw = m("MAXIMUM", v("DOT_PRODUCT", v("MAXIMUM", tex_p, (0.0, 0.0, 0.0)), (0.2126, 0.7152, 0.0722)), 0.0)
    lm_raw = m("MAXIMUM", v("DOT_PRODUCT", v("MAXIMUM", tex_m, (0.0, 0.0, 0.0)), (0.2126, 0.7152, 0.0722)), 0.0)
    lp_c = m("DIVIDE", lp_raw, m("ADD", 1.0, m("MULTIPLY", lp_raw, 2.20)))
    lm_c = m("DIVIDE", lm_raw, m("ADD", 1.0, m("MULTIPLY", lm_raw, 2.20)))
    peak = m("MAXIMUM", m("MINIMUM", m("SUBTRACT", luma, lp_c), m("SUBTRACT", luma, lm_c)), 0.0)
    dark_bg = g.smootherstep_inv(m("MAXIMUM", lp_raw, lm_raw), 0.06, 0.24)
    pts = m("MULTIPLY", m("POWER", g.smoothstep01(peak, 0.032, 0.22), 2.15), dark_bg)
    core_mask = g.smoothstep01(rim_u, 0.22, 0.65)
    core_col = v("SCALE", (1.0, 0.72, 0.32), luma) if (style_id == "ACCRETION" and is_custom) else tex
    return v("MINIMUM",
             v("SCALE", core_col, m("MULTIPLY", m("MULTIPLY", pts, core_mask), m("MULTIPLY", star_str, 0.24))),
             (0.014, 0.014, 0.014))


def crystal_images_for_object(obj):
    return tuple(getattr(obj, name) for name in P.CRYSTAL_IMAGES) if obj.bh_crystal else ()


def crystal_flow_for_object(obj):
    flow = obj.bh_crystal_flow
    if flow in P.CRYSTAL_ACTIVITY_FLOWS and obj.bh_crystal_activity == 0.0:
        return "STATIC_FLAT" if obj.bh_crystal_relief == 0.0 else "STATIC"
    return flow


def _crystal_image_key(images):
    return "|".join(f"{role}:{img.name}" for role, img in zip(("A", "N", "H"), images) if img)


def _crystal_clock(g):
    m = g.scalar
    motion = g.node("ShaderNodeSeparateXYZ", "活性、播放、静帧", [
        (0, g.attribute(P.CRYSTAL_MOTION_ATTR, "Vector")),
    ]).outputs
    frame = g.node("ShaderNodeValue", "场景时间轴").outputs[0]
    frame.driver_add("default_value").driver.expression = "frame"
    time = m("ADD", motion["Z"], m("MULTIPLY", motion["Y"], m("SUBTRACT", frame, motion["Z"])))
    return time, motion["X"]


def _crystal_axis(g):
    direction = g.attribute(P.CRYSTAL_DIRECTION, "Vector")
    has_no_direction = g.scalar("LESS_THAN", g.vector("LENGTH", direction), 0.001)
    return g.vector("NORMALIZE", g.mix_vec(has_no_direction, direction, (0, -1, 0)))


def _crystal_patch(g, coord, axis, coverage):
    m, v = g.scalar, g.vector
    alignment = v("DOT_PRODUCT", v("NORMALIZE", coord), axis)
    threshold = m("SUBTRACT", 1.0, m("MULTIPLY", 2.0, coverage))
    edge_distance = m("SUBTRACT", alignment, threshold)
    edge_room = m("MINIMUM", coverage, m("SUBTRACT", 1.0, coverage))
    feather = m("ADD", 0.045, m("MULTIPLY", m("MINIMUM", edge_room, 0.32), 0.26))
    patch = g.smoothstep01(m("DIVIDE", edge_distance, feather), -0.5, 0.5)
    patch = m("MULTIPLY", patch, m("GREATER_THAN", coverage, 0.0))
    return m("MAXIMUM", patch, m("GREATER_THAN", coverage, 0.999999))


def _crystal_rotate(g, coord, axis, angle):
    return g.node("ShaderNodeVectorRotate", "晶体环流旋转", [
        ("Vector", coord), ("Axis", axis), ("Angle", angle),
    ], rotation_type="AXIS_ANGLE").outputs["Vector"]


def shared_crystal_growth_group():
    """Warp the surface coordinates shared by procedural facets and image maps."""
    label = "黑洞 · 晶体表面蠕动 0.8.16"
    tree = bpy.data.node_groups.get(label)
    if tree and tree.type == "SHADER":
        return tree

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    tree.interface.new_socket(name="物体坐标", in_out="INPUT", socket_type="NodeSocketVector")
    tree.interface.new_socket(name="物体法线", in_out="INPUT", socket_type="NodeSocketVector")
    tree.interface.new_socket(name="变化偏移", in_out="INPUT", socket_type="NodeSocketVector")
    tree.interface.new_socket(name="采样坐标", in_out="OUTPUT", socket_type="NodeSocketVector")
    for name in ("晶体权重", "最小隆起", "活性"):
        tree.interface.new_socket(name=name, in_out="OUTPUT", socket_type="NodeSocketFloat")

    g = Graph(tree)
    m, v = g.scalar, g.vector
    inputs = g.node("NodeGroupInput", "晶体生长输入").outputs
    coord, normal, seed = inputs["物体坐标"], inputs["物体法线"], inputs["变化偏移"]
    time, activity = _crystal_clock(g)
    # Keep the original phase at frame 1 and at every frame of a legacy 1× animation.
    time = m("ADD", 1.0, m("MULTIPLY", m("SUBTRACT", time, 1.0), g.attribute(P.CRYSTAL_SPEED)))

    flow_coord = v("ADD", coord, v("SCALE", seed, 0.48))
    noise = g.node("ShaderNodeTexNoise", "缓慢流变的噪波", [
        ("Vector", flow_coord), ("W", m("MULTIPLY", time, 0.027)),
        ("Scale", 3.7), ("Detail", 2.0), ("Roughness", 0.56),
    ], noise_dimensions="4D").outputs["Fac"]
    phase = m("ADD", m("SUBTRACT", v("DOT_PRODUCT", flow_coord, (13.2, 6.0, 8.4)),
                       m("MULTIPLY", time, 0.078)), m("MULTIPLY", noise, 9.5))

    wave = g.node("ShaderNodeCombineXYZ", "错相的表面蠕动", [
        (0, m("SINE", phase)),
        (1, m("SINE", m("ADD", phase, 2.1))),
        (2, m("SINE", m("ADD", phase, 4.2))),
    ]).outputs[0]
    # One noise sample drives the amplitude and phase of all three coordinates.
    amplitude = m("ADD", 0.052, m("MULTIPLY", m("SUBTRACT", noise, 0.5), 0.12))
    warp = v("SCALE", wave, m("MULTIPLY", amplitude, activity))
    tangent_warp = v("SUBTRACT", warp, v("SCALE", normal, v("DOT_PRODUCT", warp, normal)))
    sample = v("ADD", coord, tangent_warp)
    patch = _crystal_patch(g, coord, _crystal_axis(g), g.attribute(P.CRYSTAL_COVERAGE))
    g.node("NodeGroupOutput", "晶体蠕动输出", [
        ("采样坐标", sample), ("晶体权重", patch),
        ("最小隆起", m("MULTIPLY", activity, 0.28)), ("活性", activity),
    ])
    return tree


def shared_crystal_flow_group(mode):
    """Move the sampling coordinates under a stationary crystal mask."""
    version = "0.8.16" if mode == "WATER" else "0.8.14"
    label = f"黑洞 · 晶体流动 · {mode} {version}"
    tree = bpy.data.node_groups.get(label)
    if tree and tree.type == "SHADER":
        return tree

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    tree.interface.new_socket(name="物体坐标", in_out="INPUT", socket_type="NodeSocketVector")
    tree.interface.new_socket(name="采样坐标", in_out="OUTPUT", socket_type="NodeSocketVector")
    for name in ("晶体权重", "起伏高度", "最小隆起", "活性"):
        tree.interface.new_socket(name=name, in_out="OUTPUT", socket_type="NodeSocketFloat")

    g = Graph(tree)
    m, v = g.scalar, g.vector
    coord = g.node("NodeGroupInput", "晶体流动输入").outputs["物体坐标"]
    time, activity = _crystal_clock(g)
    elapsed = m("MULTIPLY", m("SUBTRACT", time, 1.0), g.attribute(P.CRYSTAL_SPEED))
    axis = _crystal_axis(g)
    patch = _crystal_patch(g, coord, axis, g.attribute(P.CRYSTAL_COVERAGE))
    outputs = [("晶体权重", patch)]
    ripple, relief = 0.0, 0.0

    if mode == "ORBIT":
        angle = m("MULTIPLY", elapsed, -0.024)
        sample = _crystal_rotate(g, coord, axis, angle)
        tree.interface.new_socket(name="采样轴", in_out="OUTPUT", socket_type="NodeSocketVector")
        tree.interface.new_socket(name="采样角度", in_out="OUTPUT", socket_type="NodeSocketFloat")
        outputs.extend([("采样轴", axis), ("采样角度", angle)])
    else:
        almost_pole = m("GREATER_THAN", m("ABSOLUTE", v("DOT_PRODUCT", axis, (0, 0, 1))), 0.97)
        up = g.mix_vec(almost_pole, (0, 0, 1), (0, 1, 0))
        tangent = v("NORMALIZE", v("CROSS_PRODUCT", up, axis))
        bitangent = v("CROSS_PRODUCT", axis, tangent)
        angle = g.attribute(P.CRYSTAL_FLOW_ANGLE)
        direction = v("ADD", v("SCALE", tangent, m("COSINE", angle)),
                      v("SCALE", bitangent, m("SINE", angle)))
        if mode == "SLIDE":
            sample = v("SUBTRACT", coord, v("SCALE", direction, m("MULTIPLY", elapsed, 0.011)))
        else:
            across = v("CROSS_PRODUCT", axis, direction)
            advected = v("SUBTRACT", coord, v("SCALE", direction, m("MULTIPLY", elapsed, 0.017)))
            stretched = v("ADD", advected, v("SCALE", across, m("MULTIPLY", v("DOT_PRODUCT", coord, across), 0.34)))
            water = g.node("ShaderNodeTexNoise", "连续水面起伏", [
                ("Vector", stretched), ("Scale", 2.85), ("Detail", 1.2), ("Roughness", 0.44),
                ("W", m("MULTIPLY", elapsed, 0.013)),
            ], noise_dimensions="4D").outputs["Fac"]
            height_delta = m("SUBTRACT", water, 0.5)
            along = m("MULTIPLY", height_delta, 0.22)
            side_phase = m("ADD", m("MULTIPLY", v("DOT_PRODUCT", advected, across), 7.5),
                           m("ADD", m("MULTIPLY", water, 5.0), m("MULTIPLY", elapsed, 0.026)))
            sideways = m("MULTIPLY", m("MULTIPLY", height_delta, 0.16), m("SINE", side_phase))
            sample_warp = v("ADD", v("SCALE", direction, along), v("SCALE", across, sideways))
            sample = v("ADD", coord, v("SCALE", sample_warp, activity))
            ripple = m("MULTIPLY", activity, m("MULTIPLY", height_delta, 0.29))
            relief = m("MULTIPLY", activity, 0.49)
    outputs.extend([("采样坐标", sample), ("起伏高度", ripple), ("最小隆起", relief),
                    ("活性", activity if mode == "WATER" else 0.0)])
    g.node("NodeGroupOutput", "晶体流动输出", outputs)
    return tree


def _crystal_growth(g, coord, normal, seed, mode):
    if mode in {"STATIC", "STATIC_FLAT"}:
        return {
            "采样坐标": coord,
            "晶体权重": _crystal_patch(g, coord, _crystal_axis(g), g.attribute(P.CRYSTAL_COVERAGE)),
            "最小隆起": 0.0,
            "活性": 0.0,
        }
    if mode == "CRAWL":
        return g.node("ShaderNodeGroup", "晶体区域与流动", [
            ("物体坐标", coord), ("物体法线", normal), ("变化偏移", seed),
        ], node_tree=shared_crystal_growth_group()).outputs
    return g.node("ShaderNodeGroup", "晶体区域与流动", [("物体坐标", coord)],
                  node_tree=shared_crystal_flow_group(mode)).outputs


def crystal_scale(g):
    """0.8.18: 晶体缩放 as used by every crystal pattern. Up to 2 it is unchanged; above 2 the
    pattern only gets finer slowly (4 -> 2.5, 8 -> 3.5) so facets and map cells stay readable."""
    m = g.scalar
    s = m("MAXIMUM", g.attribute(P.CRYSTAL_SCALE), 0.25)
    return m("SUBTRACT", s, m("MULTIPLY", m("MAXIMUM", m("SUBTRACT", s, 2.0), 0.0), 0.75))


def _crystal_relief(g, normal, procedural_height, mask, tint, images, growth, *, flat=False):
    """Blend three object-space projections and light the perturbed normal against the rim."""
    m, v = g.scalar, g.vector
    alpha_image, normal_image, height_image = images or (None, None, None)
    texture_bound = any(images)
    if flat and not (alpha_image or height_image):
        return v("SCALE", v("SCALE", tint, 0.045), mask) if texture_bound else (0.0, 0.0, 0.0)
    if flat:
        # A zero-strength normal slot cannot change the picture. Leave it out of Cycles.
        normal_image = None
    else:
        strength = g.attribute(P.CRYSTAL_RELIEF)
        bump_strength = m("MAXIMUM", strength, growth["最小隆起"])
        normal_w = v("NORMALIZE", g.transform(normal, "OBJECT", "WORLD", "NORMAL"))
        bumped_base = normal_w
    scale = crystal_scale(g)
    height = procedural_height
    alpha = 1.0
    if texture_bound:
        flow_coord = growth["采样坐标"]
        pos = g.node("ShaderNodeSeparateXYZ", "晶体贴图共用流动坐标", [(0, v("SCALE", flow_coord, scale))]).outputs
        sample_angle = growth.get("采样角度")
        sample_normal = normal
        if sample_angle is not None:
            sample_axis = growth["采样轴"]
            sample_normal = _crystal_rotate(g, normal, sample_axis, sample_angle)
        # 0.8.18: n^8 instead of n^4 narrows the zone where two projections overlap (less ghosting).
        weights8 = v("MULTIPLY", sample_normal, sample_normal)
        weights8 = v("MULTIPLY", weights8, weights8)
        weights8 = v("MULTIPLY", weights8, weights8)
        inv_sum = m("DIVIDE", 1.0, v("DOT_PRODUCT", weights8, (1.0, 1.0, 1.0)))
        weights = g.node("ShaderNodeSeparateXYZ", "三向混合权重", [(0, v("SCALE", weights8, inv_sum))]).outputs
        alpha, mapped_height, slopes = (0.0 if alpha_image else 1.0), 0.0, (0.0, 0.0, 0.0)
        axes = ("X", "Y", "Z")
        for index, axis in enumerate(axes):
            u, va = axes[(index + 1) % 3], axes[(index + 2) % 3]
            uv = g.node("ShaderNodeCombineXYZ", f"晶体投影 {axis}", [(0, pos[u]), (1, pos[va])]).outputs[0]
            textures = {}
            for image in (alpha_image, normal_image, height_image):
                if image and image not in textures:
                    textures[image] = g.node("ShaderNodeTexImage", f"晶体贴图 {axis}", [("Vector", uv)],
                                             image=image, extension="REPEAT", interpolation="Linear").outputs
            weight = weights[axis]
            if alpha_image:
                sample = textures[alpha_image]
                alpha = m("ADD", alpha, m("MULTIPLY", weight, m("MULTIPLY", sample["Color"], sample["Alpha"])))
            if height_image:
                mapped_height = m("ADD", mapped_height, m("MULTIPLY", weight, textures[height_image]["Color"]))
            if normal_image:
                sample = v("SUBTRACT", v("SCALE", textures[normal_image]["Color"], 2.0), (1.0, 1.0, 1.0))
                tangent = g.node("ShaderNodeSeparateXYZ", "切线法线分量", [(0, sample)]).outputs
                z = m("MAXIMUM", tangent["Z"], 0.28)
                slope = g.node("ShaderNodeCombineXYZ", f"晶体切线 {axis}", [
                    (u, m("DIVIDE", tangent["X"], z)), (va, m("DIVIDE", tangent["Y"], z)),
                ]).outputs[0]
                slopes = v("ADD", slopes, v("SCALE", slope, weight))
        if height_image:
            height = mapped_height
        elif alpha_image and growth["活性"] != 0.0:
            # With an Alpha map alone, let its contours supply the moving relief.
            relief_blend = m("SUBTRACT", g.clamp01(alpha), procedural_height)
            height = m("ADD", procedural_height, m("MULTIPLY", growth["活性"], relief_blend))
        if normal_image:
            if sample_angle is not None:
                slopes = _crystal_rotate(g, slopes, sample_axis, m("MULTIPLY", sample_angle, -1.0))
            tangent = v("SUBTRACT", slopes, v("SCALE", normal, v("DOT_PRODUCT", slopes, normal)))
            perturbed = v("ADD", normal, v("SCALE", tangent, m("MULTIPLY", bump_strength, 0.42)))
            bumped_base = v("NORMALIZE", g.transform(perturbed, "OBJECT", "WORLD", "NORMAL"))
    ripple = growth.get("起伏高度")
    if ripple is not None:
        height = m("ADD", height, ripple)
    masked = m("MULTIPLY", mask, g.clamp01(alpha))
    if texture_bound:
        fill = m("ADD", 0.024, m("MULTIPLY", g.clamp01(height), 0.087)) if height_image else 0.045
    if flat:
        return v("SCALE", v("SCALE", tint, fill), masked)

    distance = v("LENGTH", g.transform((0.028, 0.0, 0.0), "OBJECT", "WORLD", "VECTOR"))
    bump = g.node("ShaderNodeBump", "晶棱微隆起", [
        ("Height", height),
        ("Normal", bumped_base), ("Strength", bump_strength), ("Distance", distance),
    ]).outputs["Normal"]
    # A broad virtual rim key keeps the crystal readable in the black hole's emissive shader.
    key = v("NORMALIZE", g.transform((-0.47, -0.58, 0.67), "OBJECT", "WORLD", "VECTOR"))
    original = v("DOT_PRODUCT", normal_w, key)
    lighting = m("SUBTRACT", v("DOT_PRODUCT", bump, key), original)
    lit = m("MAXIMUM", lighting, 0.0)
    shade = m("MAXIMUM", m("MULTIPLY", lighting, -1.0), 0.0)
    edge = v("ADD", v("SCALE", tint, m("MULTIPLY", lit, 0.68)),
                    v("SCALE", (0.22, 0.17, 0.35), m("MULTIPLY", shade, 0.16)))
    if texture_bound:
        edge = v("ADD", edge, v("SCALE", tint, fill))
    else:
        masked = m("MULTIPLY", masked, m("GREATER_THAN", bump_strength, 0.0))
    return v("SCALE", edge, masked)


def shared_crystal_facets_group(scheme_mode="SPECTRAL"):
    """Lean scheme-specialized ShaderNodeTree for 晶体面 (0.8.0)."""
    is_custom = (scheme_mode == "CUSTOM")
    tag = "自定义" if is_custom else "叠色"
    label = f"黑洞 · 晶体面 · {tag} 0.8.18"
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
    _in("亮度", "NodeSocketFloat", 1.0)
    _in("变化偏移", "NodeSocketVector", (0.0, 0.0, 0.0))
    if is_custom:
        _in("主色", "NodeSocketColor", (1.0, 0.45, 0.80, 1.0))
        _in("辉光色", "NodeSocketColor", (1.0, 0.12, 0.56, 1.0))
        _in("内部色", "NodeSocketColor", (0.48, 0.18, 0.34, 1.0))
    tree.interface.new_socket(name="晶面发光", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket(name="透射调制", in_out="OUTPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket(name="晶棱高度", in_out="OUTPUT", socket_type="NodeSocketFloat")

    g = Graph(tree)
    m, v = g.scalar, g.vector
    gin = g.node("NodeGroupInput", "晶体面输入")

    surf_dir = gin.outputs["球面方向"]
    b = gin.outputs["b"]
    cover = gin.outputs["遮罩"]
    brightness = gin.outputs["亮度"]
    var_c = gin.outputs["变化偏移"]

    rot_eul = v("ADD", (0.42, 0.31, 0.55), v("SCALE", var_c, 0.26))
    p_rot = g.node("ShaderNodeVectorRotate", "晶格偏转", [
        ("Vector", surf_dir), ("Rotation", rot_eul),
    ], rotation_type="EULER_XYZ").outputs["Vector"]
    sep = g.node("ShaderNodeSeparateXYZ", "晶格分量", [(0, p_rot)])
    rx, ry, rz = sep.outputs["X"], sep.outputs["Y"], sep.outputs["Z"]

    ax, ay, az = m("ABSOLUTE", rx), m("ABSOLUTE", ry), m("ABSOLUTE", rz)
    l1 = m("MAXIMUM", m("ADD", m("ADD", ax, ay), az), 1e-6)
    N = m("MULTIPLY", 3.0, crystal_scale(g))
    # Above 晶体缩放 2 keep a whole number of facets per octant: a fractional count leaves
    # half cells along the octant seams, which read as large dark holes.
    above_two = m("GREATER_THAN", g.attribute(P.CRYSTAL_SCALE), 2.0)
    N = m("ADD", N, m("MULTIPLY", above_two, m("SUBTRACT", m("ROUND", N), N)))
    inv_l1_n = m("DIVIDE", N, l1)
    hi = m("SUBTRACT", N, 1e-4)
    su = g.node("ShaderNodeClamp", "su", [(0, m("MULTIPLY", ax, inv_l1_n)), (1, 1e-4), (2, hi)], clamp_type="MINMAX").outputs[0]
    sv = g.node("ShaderNodeClamp", "sv", [(0, m("MULTIPLY", ay, inv_l1_n)), (1, 1e-4), (2, hi)], clamp_type="MINMAX").outputs[0]
    sw = g.node("ShaderNodeClamp", "sw", [(0, m("MULTIPLY", az, inv_l1_n)), (1, 1e-4), (2, hi)], clamp_type="MINMAX").outputs[0]

    iu, iv, iw = m("FLOOR", su), m("FLOOR", sv), m("FLOOR", sw)
    fu, fv, fw = m("FRACT", su), m("FRACT", sv), m("FRACT", sw)

    du = m("MINIMUM", fu, m("SUBTRACT", 1.0, fu))
    dv = m("MINIMUM", fv, m("SUBTRACT", 1.0, fv))
    dw = m("MINIMUM", fw, m("SUBTRACT", 1.0, fw))
    d_edge = m("MINIMUM", du, m("MINIMUM", dv, dw))
    edge_hi = g.ramp_range(d_edge, 0.0, 0.020, [(0.0, 1.0), (0.007, 0.28), (0.020, 0.0)], "直棱微高光")

    sx = m("SUBTRACT", m("MULTIPLY", m("GREATER_THAN", rx, 0.0), 2.0), 1.0)
    sy = m("SUBTRACT", m("MULTIPLY", m("GREATER_THAN", ry, 0.0), 2.0), 1.0)
    sz = m("SUBTRACT", m("MULTIPLY", m("GREATER_THAN", rz, 0.0), 2.0), 1.0)
    nx_f = m("MULTIPLY", sx, m("ADD", iu, 0.5))
    ny_f = m("MULTIPLY", sy, m("ADD", iv, 0.5))
    nz_f = m("MULTIPLY", sz, m("ADD", iw, 0.5))
    n_facet = v("NORMALIZE", g.node("ShaderNodeCombineXYZ", "晶面法线", [
        ("X", nx_f), ("Y", ny_f), ("Z", nz_f),
    ]).outputs["Vector"])
    cid = v("ADD", g.node("ShaderNodeCombineXYZ", "晶面编号", [
        ("X", m("ADD", nx_f, 3.7)), ("Y", m("ADD", ny_f, 5.3)), ("Z", m("ADD", nz_f, 7.1)),
    ]).outputs["Vector"], var_c)

    wn = g.node("ShaderNodeTexWhiteNoise", "晶面随机", [("Vector", cid)], noise_dimensions="3D")
    wn_rgb = g.node("ShaderNodeSeparateColor", "晶面随机色", [(0, wn.outputs["Color"])])
    wn_val, wn_warm = wn.outputs["Value"], wn_rgb.outputs["Red"]

    lit = g.clamp01(m("ADD", m("MULTIPLY", v("DOT_PRODUCT", n_facet, (-0.42, -0.58, 0.70)), 0.5), 0.5))
    f_raw = g.clamp01(m("ADD", m("MULTIPLY", lit, 0.56), m("MULTIPLY", wn_val, 0.44)))
    f_val = g.ramp(f_raw, [(0.0, 0.05), (0.34, 0.18), (0.64, 0.68), (1.0, 1.0)], "晶面明暗对比")

    cryst_rad = g.ramp_range(b, 0.0, 1.12, [
        (0.0, 0.22), (0.45, 0.44), (0.78, 0.84), (1.00, 1.0), (1.12, 0.0),
    ], "晶面径向包络")
    cryst_mask = m("MULTIPLY", cover, cryst_rad)

    if is_custom:
        f_cool = g.mix_vec(0.42, gin.outputs["内部色"], gin.outputs["辉光色"])
        f_warm = g.mix_vec(0.55, gin.outputs["主色"], (1.0, 0.86, 0.78))
    else:
        f_cool = (0.28, 0.18, 0.50)
        f_warm = (0.98, 0.44, 0.46)
    warm_fac = g.ramp(m("ADD", m("MULTIPLY", wn_warm, 0.65), m("MULTIPLY", f_val, 0.35)),
                      [(0.0, 0.0), (0.38, 0.25), (0.70, 0.85), (1.0, 1.0)], "晶面冷暖对比")
    facet_tint = g.mix_vec(warm_fac, f_cool, f_warm)

    facet_luma = m("ADD", 0.004, m("MULTIPLY", f_val, 0.072))
    edge_col = g.mix_vec(0.45, facet_tint, (1.0, 0.90, 0.96))
    facet_em = v("ADD", v("SCALE", facet_tint, facet_luma),
                        v("SCALE", edge_col, m("MULTIPLY", edge_hi, 0.026)))
    bright_fac = m("ADD", 0.68, m("MULTIPLY", brightness, 0.32))
    out_em = v("SCALE", facet_em, m("MULTIPLY", cryst_mask, bright_fac))
    trans_mod = m("ADD", 1.0, m("MULTIPLY", cryst_mask, m("MULTIPLY", m("SUBTRACT", f_val, 0.40), 0.95)))

    relief = g.smoothstep01(d_edge, 0.0, 0.10)
    g.node("NodeGroupOutput", "晶体面输出", [(0, out_em), (1, trans_mod), (2, relief)])
    return tree


def shared_surface_fx_group(surf_type="CONTOUR", surface_image=None):
    """Mode-specialized ShaderNodeTree for 表面效果 (CONTOUR / TEXTURE / LASER) in 0.8.0.
    Never evaluates 3x 3D Noise when TEXTURE is active, and never exists in the shader when NONE."""
    img_name = surface_image.name if (surface_image is not None and surf_type in ("TEXTURE", "LASER")) else None
    label = f"黑洞 · 表面效果 · {surf_type}" + (f" · {img_name}" if img_name else "") + " 0.8.0"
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
    _in("强度", "NodeSocketFloat", 1.0)
    _in("线条颜色", "NodeSocketColor", (0.86, 0.72, 1.0, 1.0))
    _in("线条粗细", "NodeSocketFloat", 1.0)
    _in("大小", "NodeSocketFloat", 1.0)
    _in("凹凸", "NodeSocketFloat", 0.45)
    _in("反相", "NodeSocketFloat", 0.0)
    _in("变化偏移", "NodeSocketVector", (0.0, 0.0, 0.0))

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
    strength = gin.outputs["强度"]
    line_col = gin.outputs["线条颜色"]
    line_w_in = gin.outputs["线条粗细"]
    scale_in = gin.outputs["大小"]
    bump_in = gin.outputs["凹凸"]
    invert_in = gin.outputs["反相"]
    var_c = gin.outputs["变化偏移"]

    is_laser = (surf_type == "LASER")
    use_image = (surface_image is not None and surf_type in ("TEXTURE", "LASER"))
    scale = m("MAXIMUM", scale_in, 0.10)

    eps = 0.0045
    p0 = surf_dir
    px = v("NORMALIZE", v("ADD", surf_dir, v("SCALE", r_obj, eps)))
    py = v("NORMALIZE", v("ADD", surf_dir, v("SCALE", u_obj, eps)))

    h0 = None
    if not use_image:
        # Procedural smooth organic 等高线 (3D height-field contours + variation offset)
        n_scale = m("MULTIPLY", scale, 1.85)
        n_off = v("SCALE", var_c, 0.45)
        def _height(pt, tag):
            return g.node("ShaderNodeTexNoise", tag, [
                ("Vector", v("ADD", v("SCALE", pt, n_scale), n_off)),
                ("Scale", 1.0), ("Detail", 2.0), ("Roughness", 0.40), ("Distortion", 0.34),
            ], noise_dimensions="3D").outputs["Fac"]

        h0 = _height(p0, "等高场0")
        hx = _height(px, "等高场X")
        hy = _height(py, "等高场Y")

        dhx = m("DIVIDE", m("SUBTRACT", hx, h0), eps)
        dhy = m("DIVIDE", m("SUBTRACT", hy, h0), eps)
        g_mag = m("MAXIMUM", m("SQRT", m("ADD", m("MULTIPLY", dhx, dhx), m("MULTIPLY", dhy, dhy))), 0.16)

        bands = 13.0
        w_eff = m("MULTIPLY", g.node("ShaderNodeClamp", "粗细限幅",
                                     [(0, line_w_in), (1, 0.12), (2, 3.0)], clamp_type="MINMAX").outputs[0], 0.0050)
        inv_bg = m("DIVIDE", 1.0, m("MULTIPLY", bands, g_mag))
        w_soft = m("MULTIPLY", w_eff, 0.78)
        def _contour_mask(hv):
            ph = m("MULTIPLY", hv, bands)
            d_band = m("ABSOLUTE", m("SUBTRACT", m("FRACT", m("ADD", ph, 0.5)), 0.5))
            dist = m("MULTIPLY", d_band, inv_bg)
            sm = g.smoothstep01(m("DIVIDE", m("SUBTRACT", w_eff, dist), w_soft))
            maj = m("ADD", 0.58, m("MULTIPLY", 0.42, m("POWER", m("COSINE", m("MULTIPLY", hv, 4.0 * math.pi)), 2.0)))
            return m("MULTIPLY", sm, maj)

        pat = _contour_mask(h0)
        dmx = m("SUBTRACT", _contour_mask(hx), pat)
        dmy = m("SUBTRACT", _contour_mask(hy), pat)
    else:
        # User Image 贴图 (zero 3D noise for TEXTURE; single h0 only if LASER needs film_p shift)
        def _tex_eval(pt, tag):
            sep = g.node("ShaderNodeSeparateXYZ", tag + "XYZ", [(0, pt)])
            sx, sy, sz = sep.outputs["X"], sep.outputs["Y"], sep.outputs["Z"]
            u_c = m("ADD", m("MULTIPLY", m("DIVIDE", m("ARCTAN2", sx, m("MULTIPLY", sy, -1.0)), math.pi), scale), 0.5)
            z_cl = g.node("ShaderNodeClamp", tag + "Z", [(0, sz), (1, -0.9999), (2, 0.9999)], clamp_type="MINMAX").outputs[0]
            v_c = m("ADD", m("MULTIPLY", m("DIVIDE", m("ARCSINE", z_cl), math.pi), scale), 0.5)
            uv = g.node("ShaderNodeCombineXYZ", tag + "UV", [("X", u_c), ("Y", v_c)]).outputs["Vector"]
            tex = g.node("ShaderNodeTexImage", tag, [("Vector", uv)],
                         image=surface_image, extension="REPEAT", interpolation="Linear")
            luma = v("DOT_PRODUCT", tex.outputs["Color"], (0.2126, 0.7152, 0.0722))
            raw = m("MULTIPLY", luma, tex.outputs["Alpha"])
            inv_c = g.clamp01(m("MULTIPLY", m("SUBTRACT", 0.98, raw), 2.1))
            return m("ADD", m("MULTIPLY", raw, m("SUBTRACT", 1.0, invert_in)), m("MULTIPLY", inv_c, invert_in))

        pat = _tex_eval(p0, "表面贴图0")
        dmx = m("SUBTRACT", _tex_eval(px, "表面贴图X"), pat)
        dmy = m("SUBTRACT", _tex_eval(py, "表面贴图Y"), pat)
        if is_laser:
            n_scale = m("MULTIPLY", scale, 1.85)
            h0 = g.node("ShaderNodeTexNoise", "等高场0", [
                ("Vector", v("SCALE", p0, n_scale)),
                ("Scale", 1.0), ("Detail", 2.0), ("Roughness", 0.40), ("Distortion", 0.34),
            ], noise_dimensions="3D").outputs["Fac"]

    if is_laser:
        ndotv = g.clamp01(v("DOT_PRODUCT", surf_dir, d_obj))
        view_drift = m("ADD", m("MULTIPLY", v("DOT_PRODUCT", surf_dir, r_obj), 0.45),
                              m("MULTIPLY", v("DOT_PRODUCT", surf_dir, u_obj), 0.35))
        film_p = m("FRACT", m("ADD", m("MULTIPLY", m("SUBTRACT", 1.0, ndotv), 1.85),
                              m("ADD", m("MULTIPLY", view_drift, 0.55), m("MULTIPLY", h0, 0.35))))
        active_col = g.ramp(film_p, [
            (0.00, (0.04, 0.92, 1.00)),
            (0.20, (0.52, 0.22, 1.00)),
            (0.40, (1.00, 0.14, 0.66)),
            (0.60, (1.00, 0.78, 0.12)),
            (0.80, (0.12, 1.00, 0.46)),
            (1.00, (0.04, 0.92, 1.00)),
        ], "镭射薄膜虹彩")
        base_gain = 0.40
    else:
        active_col = line_col
        base_gain = 0.14

    bump_cl = g.node("ShaderNodeClamp", "凹凸限幅", [(0, bump_in), (1, -1.0), (2, 1.0)], clamp_type="MINMAX").outputs[0]
    bevel = m("MULTIPLY", m("ADD", m("MULTIPLY", dmx, -0.68), m("MULTIPLY", dmy, 0.73)),
              m("MULTIPLY", bump_cl, 2.2))
    hi_edge = m("MAXIMUM", bevel, 0.0)
    sh_edge = m("MAXIMUM", m("MULTIPLY", bevel, -1.0), 0.0)

    hi_col = g.mix_vec(0.62, active_col, (1.0, 0.98, 1.0))
    sh_att = m("SUBTRACT", 1.0, m("MULTIPLY", g.clamp01(m("MULTIPLY", sh_edge, 1.45)), 0.85))
    surf_env = g.ramp_range(b, 0.0, 1.12, [(0.0, 0.86), (0.85, 1.0), (1.02, 0.70), (1.12, 0.0)], "表面边缘淡出")

    gate = m("MULTIPLY", cover, m("MULTIPLY", surf_env, m("MAXIMUM", strength, 0.0)))
    ink_em = v("SCALE", active_col, m("MULTIPLY", m("MULTIPLY", pat, base_gain), sh_att))
    bev_em = v("SCALE", hi_col, m("MULTIPLY", hi_edge, 0.46))
    out_em = v("SCALE", v("ADD", ink_em, bev_em), gate)

    gate_cl = m("MINIMUM", gate, 1.0)
    shadow_mult = m("SUBTRACT", 1.0, m("MULTIPLY", m("MULTIPLY", g.clamp01(sh_edge), 0.65), gate_cl))

    ref_gain = m("MULTIPLY", m("MULTIPLY", bump_cl, 0.042), m("MINIMUM", gate, 1.5))
    ref_dx = g.node("ShaderNodeClamp", "微扰X限幅", [(0, m("MULTIPLY", dmx, ref_gain)), (1, -0.036), (2, 0.036)], clamp_type="MINMAX").outputs[0]
    ref_dy = g.node("ShaderNodeClamp", "微扰Y限幅", [(0, m("MULTIPLY", dmy, ref_gain)), (1, -0.036), (2, 0.036)], clamp_type="MINMAX").outputs[0]

    g.node("NodeGroupOutput", "表面效果输出", [
        (0, out_em), (1, shadow_mult), (2, ref_dx), (3, ref_dy),
    ])
    return tree


def split_rim_emission(g, ctx, radial):
    """Shade the white core and its saturated shoulders at the main ring."""
    m, v = g.scalar, g.vector
    ux, uy = ctx["ux"], ctx["uy"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]

    fil_on = ctx.get("filament_strength") is not None
    core_w = g.lobe(radial, .0024 if fil_on else .0046, "炽白主芯")
    out_lip = g.lobe(m("SUBTRACT", radial, .0062 if fil_on else .0085), .0070 if fil_on else .0092, "外侧高饱和品红边")
    in_lip = g.lobe(m("ADD", radial, .0056 if fil_on else .0075), .0064 if fil_on else .0082, "内缘高饱和品红边")

    if ctx["is_custom"]:
        core_rgb = hot_core_color(g, main_col, .24 if fil_on else .62)
        out_rgb = main_col
        in_rgb = glow_col
        halo_near_col = v("SCALE", glow_col, 3.2 if fil_on else 6.6)
        halo_far_col = v("SCALE", glow_col, 0.52 if fil_on else 1.45)
        haze_col = v("SCALE", glow_col, 0.90 if fil_on else 1.65)
    else:
        u_rim = m("FRACT", m("ADD", m("ADD", m("DIVIDE", m("ARCTAN2", ux, uy), 2.0 * math.pi), 0.5), ctx["arc_hue_phase"]))
        rim_drift = g.ramp(u_rim, [
            (0.00, (1.00, 0.015, 0.44)),
            (0.24, (1.00, 0.012, 0.40)),
            (0.42, (1.00, 0.10, 0.62)),
            (0.52, (1.00, 0.26, 0.78)),
            (0.66, (0.58, 0.10, 1.00)),
            (0.77, (0.04, 0.72, 1.00)),
            (0.88, (0.86, 0.04, 0.74)),
            (1.00, (1.00, 0.015, 0.44)),
        ], "主边沿环色漂")
        core_rgb = g.mix_vec(0.26 if fil_on else 0.68, rim_drift, (1.0, 0.96, 1.0))
        out_rgb = rim_drift
        in_rgb = g.mix_vec(0.22, rim_drift, (1.00, 0.015, 0.46))
        halo_near_col = v("SCALE", g.mix_vec(0.32, rim_drift, (1.00, 0.010, 0.42)), 3.4 if fil_on else 7.0)
        halo_far_col = v("SCALE", g.mix_vec(0.45, rim_drift, (1.00, 0.012, 0.44)), 0.55 if fil_on else 1.55)
        haze_col = (0.90, .018, 0.72) if fil_on else (1.65, .04, 1.25)

    total = v("SCALE", core_rgb, m("MULTIPLY", 6.8 if fil_on else 17.5, core_w))
    total = v("ADD", total, v("SCALE", out_rgb, m("MULTIPLY", 7.2 if fil_on else 11.2, out_lip)))
    total = v("ADD", total, v("SCALE", in_rgb, m("MULTIPLY", 5.4 if fil_on else 8.8, in_lip)))

    outer_dist = m("MAXIMUM", radial, m("MULTIPLY", radial, -6.5))
    halo_near = g.ramp(m("DIVIDE", outer_dist, .014 if fil_on else .026),
                       [(0, 1), (.20, .56), (.48, .14), (.76, .022), (1, 0)], "贴边紧热晕")
    total = v("ADD", total, v("SCALE", halo_near_col, halo_near))

    halo_far = g.ramp(m("DIVIDE", outer_dist, .038 if fil_on else .082),
                      [(0, 1), (.16, .30), (.38, .075), (.68, .010), (1, 0)], "收紧柔和外晕")
    total = v("ADD", total, v("SCALE", halo_far_col, halo_far))

    inside_dist = m("MAXIMUM", m("MULTIPLY", radial, -1), m("MULTIPLY", radial, 4.0))
    haze = g.ramp(m("DIVIDE", inside_dist, .090),
                  [(0, 1), (.18, .58), (.42, .18), (.74, .030), (1, 0)], "内侧品红紫晕")
    total = v("ADD", total, v("SCALE", haze_col, haze))
    return total


def style_split(g, ctx):
    """分色光环: dominant hot magenta/pink-flanked white-core rim + inner ring & strand band."""
    m, v = g.scalar, g.vector
    b, align, radial_dir = ctx["b"], ctx["align"], ctx["radial_dir"]
    is_custom = ctx["is_custom"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]
    t = m("MAXIMUM", ctx["thickness"], .05)
    radial = m("DIVIDE", m("SUBTRACT", b, P.CREST), t)
    total = split_rim_emission(g, ctx, radial)

    if is_custom:
        s_hi = hot_core_color(g, main_col, .35)
        s_lo = v("SCALE", glow_col, .42)
    else:
        s_hi = (1.38, .52, .99)
        s_lo = (.23, .014, .35)

    ring = inner_ring_emission(g, b, is_custom, main_col)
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
    strands = v("ADD", v("SCALE", s_hi, lines), v("SCALE", s_lo, shoulder))
    combined = v("ADD", v("ADD", ring, v("SCALE", strands, m("MULTIPLY", gain, .055))), total)
    return dict(emission=combined, cover=None, base_r=P.CREST)


def style_thin_edge(g, ctx):
    """细边: pure black disc, delicate inner ring, and one razor-crisp glowing edge
    with seeded asymmetric thickness, optional partial second hairline, pale violet/white hue shift & +-20% brightness."""
    m, v = g.scalar, g.vector
    b, align, cross = ctx["b"], ctx["align"], ctx["cross"]
    thickness, is_custom = ctx["thickness"], ctx["is_custom"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]
    p1, p2, p3, p4 = ctx["p1"], ctx["p2"], ctx["p3"], ctx["p4"]
    lobe_ph, bright_mul, rim_ph2 = ctx["lobe_ph"], ctx["bright_mul"], ctx["rim_ph2"]

    t = m("MAXIMUM", thickness, .05)
    radial = m("DIVIDE", m("SUBTRACT", b, P.CREST), t)

    # Seeded asymmetric thickness around the circle (thicker on one side, hairline on the other)
    theta_t = m("ARCTAN2", cross, align)
    thick_dir = m("COSINE", m("SUBTRACT", theta_t, lobe_ph))
    thick01 = g.clamp01(m("ADD", 0.5, m("MULTIPLY", 0.5, thick_dir)))
    thick_pow = m("POWER", thick01, 1.45)
    asym_amp = m("ADD", 0.90, m("MULTIPLY", 0.65, m("ABSOLUTE", p1)))
    w_core = m("MULTIPLY", .0024, m("ADD", 0.72, m("MULTIPLY", asym_amp, thick_pow)))
    w_aura = m("MULTIPLY", .0115, m("ADD", 0.58, m("MULTIPLY", m("MULTIPLY", asym_amp, 1.55), thick_pow)))
    veil_span = m("MULTIPLY", .048, m("ADD", 0.60, m("MULTIPLY", m("MULTIPLY", asym_amp, 1.35), thick_pow)))

    side_boost = m("MULTIPLY", m("ADD", 0.72, m("MULTIPLY", 0.76, thick_pow)), bright_mul)

    core = g.lobe(radial, w_core, "极细亮边")
    aura = g.lobe(m("SUBTRACT", radial, m("MULTIPLY", w_core, 1.25)), w_aura, "贴边柔光")
    outer_dist = m("MAXIMUM", radial, m("MULTIPLY", radial, -5.0))
    veil = g.ramp(m("DIVIDE", outer_dist, veil_span), [(0, 1), (.25, .45), (.65, .08), (1, 0)], "微弱外晕")

    if is_custom:
        # Subtle shift within pale violet / white while honouring the preset's pale-violet character
        pale_ice = (0.86, 0.92, 1.00)
        pale_lilac = (0.94, 0.72, 1.00)
        hue_mix = g.clamp01(m("ADD", 0.5, m("MULTIPLY", 0.45, m("SINE", m("ADD", theta_t, m("MULTIPLY", p3, 2.5))))))
        tint_shift = g.mix_vec(hue_mix, pale_ice, pale_lilac)
        core_col = g.mix_vec(0.28, hot_core_color(g, main_col, .58), tint_shift)
        aura_col = g.mix_vec(0.22, glow_col, tint_shift)
    else:
        core_col = (1.0, .96, 1.0)
        aura_col = g.ramp(m("FRACT", m("ADD", m("ADD", .5, m("MULTIPLY", cross, .5)), ctx["arc_hue_phase"])),
                          [(0, (1.0, .16, .62)), (.38, (.58, .22, 1.0)), (.68, (.08, .88, 1.0)), (1, (.96, .24, .78))],
                          "细边光谱")

    rim = v("SCALE", core_col, m("MULTIPLY", 18.5, core))
    rim = v("ADD", rim, v("SCALE", aura_col, m("ADD", m("MULTIPLY", 4.6, aura), m("MULTIPLY", 1.55, veil))))
    rim = v("SCALE", rim, side_boost)

    # Faint second hairline on part of the circle for ~55% of seeds (when p2 > -0.10)
    has_sec = g.smoothstep01(m("DIVIDE", m("ADD", p2, 0.12), 0.25))
    sec_off = m("ADD", 0.024, m("MULTIPLY", 0.024, g.clamp01(m("ADD", 0.5, m("MULTIPLY", 0.5, p4)))))
    sec_arc_cos = m("COSINE", m("SUBTRACT", theta_t, rim_ph2))
    sec_arc_env = g.smoothstep01(m("DIVIDE", m("SUBTRACT", sec_arc_cos, -0.05), 0.55))
    sec_lobe = g.lobe(m("SUBTRACT", radial, sec_off), 0.0030, "细边次发丝")
    sec_glow = g.lobe(m("SUBTRACT", radial, sec_off), 0.011, "细边次柔光")
    sec_em = v("ADD", v("SCALE", core_col, m("MULTIPLY", 7.8, sec_lobe)),
                      v("SCALE", aura_col, m("MULTIPLY", 2.2, sec_glow)))
    rim = v("ADD", rim, v("SCALE", sec_em, m("MULTIPLY", m("MULTIPLY", has_sec, sec_arc_env), bright_mul)))

    ring = inner_ring_emission(g, b, is_custom, main_col, strength=m("ADD", 1.15, m("MULTIPLY", .45, p4)))
    return dict(emission=v("ADD", ring, rim), cover=None, base_r=P.CREST)


def style_multi_ring(g, ctx):
    """多重细环: 3-4 thin glowing gyroscope-like rings, tilts & offsets varied per seed."""
    m, v = g.scalar, g.vector
    b, align, cross = ctx["b"], ctx["align"], ctx["cross"]
    thickness, is_custom = ctx["thickness"], ctx["is_custom"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]
    p1, p2, p3, p4 = ctx["p1"], ctx["p2"], ctx["p3"], ctx["p4"]

    t = m("MAXIMUM", thickness, .15)
    t_off = m("MINIMUM", t, 2.2)
    pa = m("MULTIPLY", b, align)
    pp = m("MULTIPLY", b, cross)

    fil_on = ctx.get("filament_strength") is not None
    if is_custom:
        if fil_on:
            # Squared glow_col drives neon chroma purity (low green -> crisp electric violet even on sunlit white marble!)
            sat_g = v("MULTIPLY", glow_col, glow_col)
            core_cust = g.mix_vec(.22, sat_g, main_col)
            r0_c = g.mix_vec(.25, sat_g, main_col)
            r0_g = sat_g
            aura_col = sat_g
        else:
            core_cust = hot_core_color(g, main_col, .62)
            r0_c = g.mix_vec(.35, core_cust, (.65, .96, 1.0))
            r0_g = glow_col
            aura_col = glow_col
    else:
        core_cust = None
        r0_c = (.75, .96, 1.0)
        r0_g = (.68, .22, 1.0)
        aura_col = (.74, .22, 1.0)

    r0_d = m("DIVIDE", m("SUBTRACT", b, 1.045), t)
    r0_core = g.lobe(r0_d, .0022 if fil_on else .0055, "内贴环芯")
    r0_glow = g.lobe(m("SUBTRACT", r0_d, .009 if fil_on else .016), .016 if fil_on else .036, "内贴环厚晕")
    total = v("ADD", v("SCALE", r0_c, m("MULTIPLY", 5.2 if fil_on else 18.0, r0_core)),
                     v("SCALE", r0_g, m("MULTIPLY", 3.4 if fil_on else 5.2, r0_glow)))
    rb_on = bool(ctx.get("rainbow_on"))
    rb_str = ctx.get("rainbow_str")
    u_rb = ctx.get("u_rb")
    if rb_on:
        # Place crisp spectral fringe hugging the inner dark-disc lip (b~0.994, pitch-black canvas -> vivid cyan/green!)
        d_in_v = m("DIVIDE", m("SUBTRACT", b, 0.994), t)
        total = v("ADD", total, _eval_rainbow_fringe(g, d_in_v, u_rb, m("MULTIPLY", rb_str, 1.35 if fil_on else 1.85), 1.20, "多环内彩边"))

    front = m("ADD", .78, m("MULTIPLY", .44, align))
    if fil_on:
        hoops = [
            ("陀螺细环1", .056,  .014,  20.0, 1.135, 1.046, .0024, 4.6, (1.0, .82, .96), (1.0, .08, .56), p1, p2, p3),
            ("陀螺细环2", .042, -.034, -27.0, 1.178, 1.060, .0022, 3.8, (.78, .92, 1.0), (.18, .48, 1.0), p2, p3, p4),
            ("陀螺细环3", .072,  .026,  44.0, 1.225, 1.080, .0020, 3.0, (.92, 1.0, .88), (.10, .92, .68), p3, p4, p1),
        ]
    else:
        hoops = [
            ("陀螺细环1", .072,  .018,  20.0, 1.165, 1.055, .0062, 15.5, (1.0, .82, .96), (1.0, .08, .56), p1, p2, p3),
            ("陀螺细环2", .052, -.044, -27.0, 1.215, 1.072, .0058, 14.0, (.78, .92, 1.0), (.18, .48, 1.0), p2, p3, p4),
            ("陀螺细环3", .096,  .034,  44.0, 1.275, 1.100, .0052, 11.5, (.92, 1.0, .88), (.10, .92, .68), p3, p4, p1),
        ]
    hoop_sum = None
    for idx_h, (label, ox, oy, rot_deg, sx, sy, w_base, energy, sp_core, sp_glow, va, vb, vc) in enumerate(hoops):
        rad = m("ADD", math.radians(rot_deg), m("MULTIPLY", va, math.radians(28.0)))
        ca, sa = m("COSINE", rad), m("SINE", rad)
        ox_v = m("ADD", ox, m("MULTIPLY", vb, 0.036))
        oy_v = m("ADD", oy, m("MULTIPLY", vc, 0.032))
        dx = m("SUBTRACT", pa, m("MULTIPLY", ox_v, t_off))
        dy = m("SUBTRACT", pp, m("MULTIPLY", oy_v, t_off))
        u_rot = m("ADD", m("MULTIPLY", dx, ca), m("MULTIPLY", dy, sa))
        v_rot = m("SUBTRACT", m("MULTIPLY", dy, ca), m("MULTIPLY", dx, sa))
        sx_v = m("ADD", sx, m("MULTIPLY", vc, 0.048))
        sy_v = m("ADD", sy, m("MULTIPLY", va, 0.026))
        sx_eff = m("ADD", 1.03, m("MULTIPLY", m("SUBTRACT", sx_v, 1.03), t_off))
        sy_eff = m("ADD", 1.03, m("MULTIPLY", m("SUBTRACT", sy_v, 1.03), t_off))
        du = m("DIVIDE", u_rot, sx_eff)
        dv = m("DIVIDE", v_rot, sy_eff)
        ell = m("SQRT", m("ADD", m("MULTIPLY", du, du), m("MULTIPLY", dv, dv)))
        dist = m("DIVIDE", m("SUBTRACT", ell, 1.0), t)

        c_lobe = g.lobe(dist, w_base, label + "芯")
        g_lobe = g.lobe(dist, w_base * (2.2 if fil_on else 4.4), label + "晕")
        c_col = core_cust if is_custom else sp_core
        g_col = r0_g if is_custom else sp_glow
        hoop_em = v("ADD", v("SCALE", c_col, m("MULTIPLY", energy, c_lobe)),
                           v("SCALE", g_col, m("MULTIPLY", energy * (.48 if fil_on else .30), g_lobe)))
        if rb_on and idx_h in (0, 2):
            u_h = m("FRACT", m("ADD", u_rb, idx_h * 0.34))
            hoop_em = v("ADD", hoop_em, _eval_rainbow_fringe(g, dist, u_h, m("MULTIPLY", rb_str, 0.95 if fil_on else 1.80), 1.40, label + "彩边"))
        hoop_sum = hoop_em if hoop_sum is None else v("ADD", hoop_sum, hoop_em)
    total = v("ADD", total, v("SCALE", hoop_sum, front))

    b_m = m("SUBTRACT", b, 1.10 if fil_on else 1.12)
    aura_d = m("DIVIDE", m("MAXIMUM", b_m, m("MULTIPLY", b_m, -3.2)), t_off)
    aura = g.ramp(m("DIVIDE", aura_d, .15 if fil_on else .34), [(0, 1), (.20, .62), (.50, .20), (.80, .035), (1, 0)], "外围柔光")
    aura_boost = m("ADD", .85, m("MULTIPLY", .35, align))
    total = v("ADD", total, v("SCALE", aura_col, m("MULTIPLY", m("MULTIPLY", aura, 1.25 if fil_on else 3.0), aura_boost)))

    cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, 1.045), 62)), [(0, 1), (1, 0)], "多重细环暗盘")
    ring = inner_ring_emission(g, b, is_custom, main_col, strength=.85)
    return dict(emission=v("ADD", ring, total), cover=cover, base_r=1.055)


def style_accretion(g, ctx):
    """吸积光带: crisp photon inner ring + dark moat + flowing orbital strand band
    with seeded width, strand density/twist, hotter side & warm hue phase."""
    m, v = g.scalar, g.vector
    b, align, cross, radial_dir = ctx["b"], ctx["align"], ctx["cross"], ctx["radial_dir"]
    thickness, is_custom = ctx["thickness"], ctx["is_custom"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]
    p1, p2, p3, p4, var_c = ctx["p1"], ctx["p2"], ctx["p3"], ctx["p4"], ctx["var_c"]
    rim_ph2 = ctx["rim_ph2"]

    t = m("MAXIMUM", thickness, .15)
    inner_d = m("DIVIDE", m("SUBTRACT", b, 1.008), t)
    photon = g.lobe(inner_d, .0048, "光子内细环")
    photon_glow = g.lobe(inner_d, .014, "光子内环柔光")

    # The seed sets the width. The ring angle moves the bright side around that same circular band.
    theta_a = m("ARCTAN2", cross, align)
    hot_side = m("COSINE", m("SUBTRACT", theta_a, rim_ph2))
    w_var = m("ADD", 1.04, m("MULTIPLY", p4, 0.34))
    band_w = m("MULTIPLY", m("MULTIPLY", 0.35, w_var), m("MINIMUM", t, 2.2))
    u = m("DIVIDE", m("SUBTRACT", b, 1.055), band_w)
    orbit = v("ADD", v("SCALE", radial_dir, 1.25), v("SCALE", var_c, 0.38))

    def noise(w, scale, detail, label):
        return g.node("ShaderNodeTexNoise", label, [("Vector", orbit), ("W", w),
                      ("Scale", scale), ("Detail", detail)], noise_dimensions="4D").outputs["Fac"]

    # Seeded strand density & twist (coarser bold ribbons vs tightly-wound filaments)
    freq_a = m("ADD", 30.0, m("MULTIPLY", p1, 13.0))
    freq_b = m("ADD", 66.0, m("MULTIPLY", p2, 24.0))
    twist_a = m("ADD", 11.0, m("MULTIPLY", p2, 5.5))
    twist_b = m("ADD", 19.0, m("MULTIPLY", p1, 8.0))

    drift = noise(m("ADD", m("MULTIPLY", u, 4.2), m("MULTIPLY", p1, 4.0)), 1.0, .6, "流束缓变")
    phase_a = m("ADD", m("ADD", m("MULTIPLY", u, freq_a), m("MULTIPLY", drift, twist_a)), m("MULTIPLY", p2, 3.2))
    phase_b = m("ADD", m("ADD", m("MULTIPLY", u, freq_b), m("MULTIPLY", drift, twist_b)), m("MULTIPLY", p3, 4.8))
    fine_n = noise(m("ADD", m("MULTIPLY", u, 13.0), m("MULTIPLY", p2, 5.5)), 1.35, .8, "丝束密度")
    coarse_sig = m("ADD", m("MULTIPLY", m("SINE", phase_a), .38), fine_n)
    fine_sig = m("ADD", m("MULTIPLY", m("SINE", phase_b), .32), fine_n)

    ribbons = g.ramp(coarse_sig, [(.22, 0), (.46, .18), (.68, .68), (.86, 1.0)], "高温主光丝")
    threads = g.ramp(fine_sig, [(.44, 0), (.64, .12), (.78, .62), (.90, 1.0)], "细亮丝芯")
    clump = g.ramp(noise(m("ADD", m("MULTIPLY", u, 6.2), m("MULTIPLY", p3, 4.5)), 1.1, .5, "沿环明暗"),
                   [(.20, .24), (.52, .74), (.80, 1.0)], "亮暗起伏")

    env = g.ramp(u, [(0.0, 0.0), (.05, .82), (.18, 1.0), (.55, .74), (.82, .28), (1.0, 0.0)], "光带包络")
    bed = g.ramp(u, [(0.0, 0.0), (.08, .55), (.30, .82), (.68, .35), (1.0, 0.0)], "等离子体底辉")
    # Seeded lopsided relativistic hotter side (0.42 .. 1.68)
    dir_boost = m("ADD", 1.02, m("MULTIPLY", 0.62, hot_side))
    amp = m("MULTIPLY", m("MULTIPLY", env, clump), dir_boost)

    if is_custom:
        # Subtle warm hue phase within gold / amber / copper-orange
        warm_t = g.clamp01(m("ADD", 0.5, m("MULTIPLY", 0.45, m("ADD", p3, m("MULTIPLY", 0.35, hot_side)))))
        warm_tint = g.mix_vec(warm_t, (1.0, 0.42, 0.05), (1.0, 0.88, 0.52))
        p_col = hot_core_color(g, main_col, .72)
        p_gcol = glow_col
        hi_col = g.mix_vec(0.28, hot_core_color(g, main_col, .52), warm_tint)
        mid_col = g.mix_vec(0.30, main_col, warm_tint)
        lo_col = g.mix_vec(0.24, glow_col, (1.0, 0.24, 0.02))
        oe_col = hot_core_color(g, main_col, .35)
    else:
        p_col = (1.0, .92, .98)
        p_gcol = (1.0, .30, .72)
        spec_hi = g.ramp(u, [(0.0, (.85, .98, 1.0)), (.28, (1.0, .86, .96)), (.65, (1.0, .28, .72)), (1.0, (.56, .20, 1.0))], "叠色丝芯")
        hi_col = spec_hi
        mid_col = spec_hi
        lo_col = g.ramp(u, [(0.0, (.12, .78, 1.0)), (.42, (1.0, .06, .48)), (1.0, (.44, .12, 1.0))], "叠色底辉")
        oe_col = (1.0, .62, .92)

    total = v("ADD", v("SCALE", p_col, m("MULTIPLY", 15.5, photon)),
                     v("SCALE", p_gcol, m("MULTIPLY", 2.2, photon_glow)))
    strength = ctx.get("filament_strength")
    if strength is not None:
        # Let J's crisp filaments + dark moat + faint inner arc dominate the broad gold band cleanly.
        legacy_band = m("POWER", m("SUBTRACT", 1.0, strength), 2.5)
        amp = m("MULTIPLY", amp, legacy_band)
    strand_em = v("ADD", v("SCALE", hi_col, m("MULTIPLY", threads, 9.5)),
                         v("SCALE", mid_col, m("MULTIPLY", ribbons, 4.6)))
    total = v("ADD", total, v("SCALE", strand_em, amp))

    outer_edge = g.lobe(m("SUBTRACT", u, .92), .024, "吸积外细边")
    u_m = m("SUBTRACT", u, .85)
    out_d = m("MAXIMUM", u_m, m("MULTIPLY", u_m, -3.0))
    out_halo = g.ramp(m("DIVIDE", out_d, .55), [(0, 1), (.30, .40), (.70, .07), (1, 0)], "吸积外柔光")

    band_boost = m("MULTIPLY", dir_boost, legacy_band) if strength is not None else dir_boost
    total = v("ADD", total, v("SCALE", lo_col, m("MULTIPLY", m("ADD", m("MULTIPLY", bed, 1.9), m("MULTIPLY", out_halo, 1.45)), band_boost)))
    total = v("ADD", total, v("SCALE", oe_col, m("MULTIPLY", m("MULTIPLY", outer_edge, band_boost), 3.8)))

    # 0.8.0 彩边强度: spectral rainbow fringe ONLY on the inner edge of the band & the outer rim (gold stays gold!)
    if ctx.get("rainbow_on"):
        rb_str = ctx["rainbow_str"]
        u_rb = ctx["u_rb"]
        # Inner edge sits strictly on the dark-disc / dark-moat boundary (zero bleed into the golden plasma!)
        d_in_edge = m("DIVIDE", m("SUBTRACT", b, 0.992), t)
        # Outer rim sits strictly outside the outer golden edge (u >= 1.04 -> dark/sky canvas, gold stays pure gold!)
        d_out_edge = m("MULTIPLY", m("SUBTRACT", u, 1.04), 0.36)
        rb_in = _eval_rainbow_fringe(g, d_in_edge, u_rb, m("MULTIPLY", rb_str, 1.45), 0.95, "吸积内缘彩边")
        rb_out = _eval_rainbow_fringe(g, d_out_edge, m("FRACT", m("ADD", u_rb, 0.38)),
                                      m("MULTIPLY", m("MULTIPLY", rb_str, 1.35), dir_boost), 1.15, "吸积外缘彩边")
        total = v("ADD", total, v("ADD", rb_in, rb_out))

    cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, 1.008), 64)), [(0, 1), (1, 0)], "吸积暗盘")
    return dict(emission=total, cover=cover, base_r=1.02)


def style_layered(g, ctx):
    """层叠光晕: round multi-layer soft halo with widened seeded outer red reach (1.4-2.1R),
    lopsidedness, dark gap width, brushed streak pattern & blue/white/pink/red balance."""
    m, v = g.scalar, g.vector
    b, align, cross, radial_dir = ctx["b"], ctx["align"], ctx["cross"], ctx["radial_dir"]
    thickness, is_custom = ctx["thickness"], ctx["is_custom"]
    main_col, glow_col, inner_col = ctx["main_col"], ctx["glow_col"], ctx["inner_col"]
    p1, p2, p3, p4, var_c = ctx["p1"], ctx["p2"], ctx["p3"], ctx["p4"], ctx["var_c"]
    lobe_ph, rim_ph2 = ctx["lobe_ph"], ctx["rim_ph2"]

    theta_l = m("ARCTAN2", cross, align)
    lopsided = m("COSINE", m("SUBTRACT", theta_l, lobe_ph))
    lop_amp = m("ADD", 0.34, m("MULTIPLY", 0.28, m("ABSOLUTE", p2)))
    # Outer haze reach varies 1.4..2.1 R (reach_mul in [0.62, 1.38])
    reach_mul = m("ADD", 1.00, m("MULTIPLY", p1, 0.36))
    t_eff = m("MULTIPLY", m("MAXIMUM", thickness, .20),
              m("MULTIPLY", reach_mul, m("ADD", 1.0, m("MULTIPLY", 0.26, lopsided))))
    r = m("DIVIDE", m("SUBTRACT", b, 1.0), m("MINIMUM", t_eff, 1.95))
    side_amp = m("ADD", 0.96, m("MULTIPLY", lop_amp, lopsided))

    orbit = v("ADD", v("SCALE", radial_dir, .50), v("SCALE", var_c, 0.42))
    b_low = g.node("ShaderNodeTexNoise", "宽幅刷纹", [("Vector", orbit), ("W", m("ADD", m("MULTIPLY", r, 11.0), m("MULTIPLY", p1, 4.5))),
                   ("Scale", .72), ("Detail", 1.5)], noise_dimensions="4D").outputs["Fac"]
    b_mid = g.node("ShaderNodeTexNoise", "细腻刷纹", [("Vector", orbit), ("W", m("ADD", m("MULTIPLY", r, 28.0), m("MULTIPLY", p2, 6.5))),
                   ("Scale", 1.05), ("Detail", 1.8)], noise_dimensions="4D").outputs["Fac"]
    brush_mix = m("ADD", m("MULTIPLY", b_low, .55), m("MULTIPLY", b_mid, .45))
    brush_soft = m("ADD", .32, m("MULTIPLY", brush_mix, 1.44))
    brush_haze = m("ADD", .16, m("MULTIPLY", brush_mix, 1.82))

    if is_custom:
        in_c = hot_core_color(g, main_col, .65)
        in_h = main_col
        gap_col = v("SCALE", g.mix_vec(.45, inner_col, glow_col), .75)
        c_blue = g.mix_vec(.35, main_col, glow_col)
        c_hot = hot_core_color(g, main_col, .68)
        c_pink = main_col
        c_red = glow_col
        haze_col = v("SCALE", glow_col, .82)
    else:
        in_c = (1.0, .90, .96)
        in_h = (1.0, .38, .62)
        gap_col = (.15, .30, .60)
        c_blue = (.14, .56, 1.0)
        c_hot = (.92, .97, 1.0)
        c_pink = (1.0, .30, .40)
        c_red = (.84, .06, .09)
        haze_col = (.72, .05, .07)

    in_core = g.lobe(m("SUBTRACT", r, .008), .0068, "内粉白细环")
    in_halo = g.lobe(m("SUBTRACT", r, .012), .022, "内环柔粉边")
    total = v("ADD", v("SCALE", in_c, m("MULTIPLY", 15.0, in_core)),
                     v("SCALE", in_h, m("MULTIPLY", 3.4, in_halo)))

    # Dark gap width varies clearly per seed (narrow 0.13 vs wide 0.30)
    gap_shift = m("MULTIPLY", p3, 0.085)
    r_g = m("SUBTRACT", r, gap_shift)
    gap_env = g.ramp_range(r, 0.0, 0.32, [(0.020, 0.0), (.085, .78), (.160, 1.0), (.240, .48), (.320, 0.0)], "暗隙冷雾")
    total = v("ADD", total, v("SCALE", gap_col, m("MULTIPLY", m("MULTIPLY", gap_env, brush_soft),
                                                   m("ADD", 0.56, m("MULTIPLY", p3, 0.34)))))

    # Balance of blue, white, pink, and red within the scheme!
    w_blue = m("ADD", 4.8, m("MULTIPLY", p2, 2.8))
    w_hot = m("ADD", 8.6, m("MULTIPLY", p3, 2.4))
    w_pink = m("ADD", 3.8, m("MULTIPLY", p4, 2.4))
    w_red = m("ADD", 1.95, m("MULTIPLY", p1, 1.05))

    blue_lip = g.lobe(m("SUBTRACT", r_g, .205), .046, "蓝光内沿")
    hot_core = g.lobe(m("SUBTRACT", r_g, .275), .060, "炽白主带")
    pink_mid = g.lobe(m("SUBTRACT", r_g, .395), .098, "柔粉过渡带")
    red_body = g.lobe(m("SUBTRACT", r_g, .545), .155, "深红主带")

    band = v("SCALE", c_blue, m("MULTIPLY", w_blue, blue_lip))
    band = v("ADD", band, v("SCALE", c_hot, m("MULTIPLY", w_hot, hot_core)))
    band = v("ADD", band, v("SCALE", c_pink, m("MULTIPLY", w_pink, pink_mid)))
    band = v("ADD", band, v("SCALE", c_red, m("MULTIPLY", w_red, red_body)))
    band_gate = g.ramp_range(r_g, 0.11, 0.19, [(.11, 0.0), (.19, 1.0)], "暗隙隔离")
    total = v("ADD", total, v("SCALE", band, m("MULTIPLY", m("MULTIPLY", band_gate, brush_soft), side_amp)))

    shell_fade = g.ramp_range(b, 1.88, 2.16, [(1.88, 1.0), (2.08, .28), (2.16, 0.0)], "远雾平滑截断")
    haze_env = g.ramp_range(r_g, 0.36, 1.24, [(.36, 0.0), (.56, 1.0), (.78, .62), (1.02, .24), (1.24, 0.0)], "远红柔雾")
    haze_gain = m("ADD", 1.15, m("MULTIPLY", p1, 0.52))
    haze_w = m("MULTIPLY", m("MULTIPLY", haze_env, shell_fade), m("MULTIPLY", brush_haze, side_amp))
    total = v("ADD", total, v("SCALE", haze_col, m("MULTIPLY", haze_w, haze_gain)))

    cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, 1.005), 68)), [(0, 1), (1, 0)], "层叠暗盘")
    return dict(emission=total, cover=cover, base_r=1.02)


def style_concentric(g, ctx):
    """同心虹环: dark disc, smoky rings, thin-film fringes and tapered wing glints."""
    m, v = g.scalar, g.vector
    b, cross = ctx["b"], ctx["cross"]
    thickness, is_custom = ctx["thickness"], ctx["is_custom"]
    main_col, glow_col = ctx["main_col"], ctx["glow_col"]
    p1, p2, p3, rim_ph2 = ctx["p1"], ctx["p2"], ctx["p3"], ctx["rim_ph2"]

    t_scale = g.node("ShaderNodeClamp", "同心厚度", [(0, thickness), (1, .30), (2, 1.35)], clamp_type="MINMAX").outputs[0]
    be = m("ADD", 1.0, m("DIVIDE", m("SUBTRACT", b, 1.0), t_scale))

    disc_cov = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, 1.00), 68)), [(0, 1.0), (1, 0.0)], "中心黑盘")
    ring_cov = g.ramp_range(be, 1.00, 2.02, [
        (1.00, .52), (1.18, .44), (1.25, .18), (1.32, .62),
        (1.48, .56), (1.60, .28), (1.68, .56), (1.88, .48), (1.96, .08), (2.02, 0.0)
    ], "同心半透遮光")
    cover = m("MAXIMUM", disc_cov, ring_cov)

    abs_cross = m("ABSOLUTE", cross)
    ring_sheen_prof = g.ramp_range(be, 1.00, 2.00, [
        (1.00, 0.0), (1.03, .16), (1.17, .22), (1.23, .09), (1.29, .02),
        (1.36, .14), (1.50, .20), (1.60, .06), (1.67, .02),
        (1.72, .16), (1.86, .20), (1.94, .05), (2.00, 0.0)
    ], "同心灰环质感")
    ring_ang = m("ADD", .72, m("MULTIPLY", .36, abs_cross))
    sheen_col = v("SCALE", g.mix_vec(.55, main_col, (.5, .5, .5)), .46) if is_custom else (.42, .44, .48)
    total = v("SCALE", sheen_col, m("MULTIPLY", ring_sheen_prof, ring_ang))

    wing_angle = g.smootherstep_inv(abs_cross, 0.0, 0.29)
    inner_ring_r = m("ADD", 1.244, m("MULTIPLY", p1, 0.025))
    wing_r = m("ADD", inner_ring_r, m("MULTIPLY", m("ADD", 0.136, m("MULTIPLY", p2, 0.023)), wing_angle))
    inner_rim = g.lobe(m("SUBTRACT", be, inner_ring_r), 0.012, "内亮细环")
    wing_line = g.lobe(m("SUBTRACT", be, wing_r), 0.015, "翼尖细弧")
    wing_halo = g.lobe(m("SUBTRACT", be, wing_r), 0.033, "翼尖柔晕")

    if is_custom:
        wing_col = main_col
        wing_glow_c = g.mix_vec(.34, main_col, glow_col)
        outer_col = hot_core_color(g, main_col, .55)
        tip_col = glow_col
    else:
        wing_col = (.62, .72, 1.0)
        wing_glow_c = (.68, .28, .85)
        outer_col = (1.0, .96, .90)
        tip_col = (1.0, .48, .20)

    total = v("ADD", total, v("SCALE", outer_col, m("MULTIPLY", 3.8, inner_rim)))
    total = v("ADD", total, v("SCALE", wing_col, m("MULTIPLY", wing_angle, m("MULTIPLY", 1.6, wing_line))))
    total = v("ADD", total, v("SCALE", wing_glow_c, m("MULTIPLY", wing_angle, m("MULTIPLY", 0.28, wing_halo))))

    r_out_ring = m("ADD", 1.92, m("MULTIPLY", p1, 0.055))
    outer_rim = g.lobe(m("SUBTRACT", be, r_out_ring), .013, "外亮细环")
    total = v("ADD", total, v("SCALE", outer_col, m("MULTIPLY", 6.2, outer_rim)))

    film_mod = m("ADD", .72, m("MULTIPLY", .28, m("SINE", m("ADD", m("MULTIPLY", cross, 3.5), rim_ph2))))
    fringe_defs = [
        (-.030, (.22, .20, 1.0), 0.0),
        (-.013, (.04, .96, .42), 0.35),
        (+.013, (1.0, .78, .08), 0.70),
        (+.028, (1.0, .14, .22), 1.0),
    ]
    fringe_cols = [g.mix_vec(cm, glow_col, main_col) if is_custom else sp for _, sp, cm in fringe_defs]
    fringe_sum = None
    for idx_f, (off, _, _) in enumerate(fringe_defs):
        fl_in = g.lobe(m("SUBTRACT", be, m("ADD", inner_ring_r, off)), .010, "内虹")
        fl_out = g.lobe(m("SUBTRACT", be, m("ADD", r_out_ring, off)), .010, "外虹")
        w_f = m("ADD", m("MULTIPLY", fl_in, 0.85 * 3.4), m("MULTIPLY", fl_out, 0.95 * 3.4))
        fc = v("SCALE", fringe_cols[idx_f], w_f)
        fringe_sum = fc if fringe_sum is None else v("ADD", fringe_sum, fc)
    total = v("ADD", total, v("SCALE", fringe_sum, film_mod))

    # Glint positions shift gently along the wings per seed!
    glint_cross = m("ABSOLUTE", m("SUBTRACT", cross, m("MULTIPLY", p3, 0.08)))
    tip_az = g.lobe(glint_cross, 0.027, "翼尖窄角")
    tip_rad = g.lobe(m("SUBTRACT", be, m("ADD", wing_r, 0.034)), .036, "翼尖暖闪")
    total = v("ADD", total, v("SCALE", tip_col, m("MULTIPLY", m("MULTIPLY", tip_rad, 2.1), tip_az)))

    # 0.8.0 彩边强度: thin-film spectral fringe on concentric ring edges, strongest on inner bright ring & wing tips!
    # Uses 2 lean group calls (inner bright ring + outer concentric ring) to keep SVM stack well below 170!
    if ctx.get("rainbow_on"):
        rb_str = ctx["rainbow_str"]
        u_rb = ctx["u_rb"]
        tip_boost = m("ADD", 1.0, m("MULTIPLY", 1.95, m("MULTIPLY", g.lobe(glint_cross, 0.11, "翼尖彩边角"),
                                                        g.lobe(m("SUBTRACT", be, wing_r), 0.18, "翼尖彩边径"))))
        rb_in_out = _eval_rainbow_fringe(g, m("SUBTRACT", be, inner_ring_r), u_rb,
                                         m("MULTIPLY", m("MULTIPLY", rb_str, 1.75), tip_boost), 1.55, "同心内环彩边")
        rb_outer = _eval_rainbow_fringe(g, m("SUBTRACT", be, r_out_ring), m("FRACT", m("ADD", u_rb, 0.45)),
                                        m("MULTIPLY", rb_str, 1.35), 1.45, "同心外环彩边")
        total = v("ADD", total, v("ADD", rb_in_out, rb_outer))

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


def _gated_emission(g, color, gate, label):
    """0.8.18: emit `color` through its own closure, mixed in only where `gate` > 0.
    Cycles jumps over every node that only feeds this branch (e.g. the bump copies of the
    crystal relief) wherever the gate is 0. Same light as adding `color` to the main emission."""
    emission = g.shader("Emission", label, color, 1.0)
    return g.node("ShaderNodeMixShader", label + " · 区域外跳过",
                  [(0, g.scalar("GREATER_THAN", gate, 0.0)), (2, emission)]).outputs[0]


def build_core_shader(g, style_id, scheme_mode="SPECTRAL", shell_role="CARRIER",
                      split_arcs=False, arc_gap_on=False, crystal=False, surf_type="NONE", surface_image=None,
                      disturb="NONE", gravity_on=True, light_on=False, rainbow_on=False, inst_var_on=False,
                      filament_on=False, starfield_on=False, nebula_image=None, crystal_images=(),
                      crystal_flow=P.DEFAULT_CRYSTAL_FLOW, preview=False):
    """Build the full or lightweight shader for a CARRIER or CONTACT shell."""
    m, v = g.scalar, g.vector
    is_custom = (scheme_mode == "CUSTOM")
    is_carrier = (shell_role == "CARRIER")
    has_surf = (surf_type in ("CONTOUR", "LASER") or (surf_type == "TEXTURE" and surface_image is not None))

    geo = g.node("ShaderNodeNewGeometry", "正面交点")
    lp = g.node("ShaderNodeLightPath", "光路判定")
    b, closest, local, ray_back, d_obj, height = g.ray_coordinates(geo)

    radial_dir = v("NORMALIZE", closest) if style_id in ("SPLIT", "ACCRETION", "LAYERED") else None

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
    # Compact per-hole deterministic variation attributes (zero shader rebuild on 换一个!)
    var_a_v = g.attribute(P.VAR_A_ATTR, "Vector")
    sep_va = g.node("ShaderNodeSeparateXYZ", "变化A", [(0, var_a_v)])
    hue_shift_spec, sat_scale_spec, arc_hue_phase = sep_va.outputs["X"], sep_va.outputs["Y"], sep_va.outputs["Z"]

    var_b_v = g.attribute(P.VAR_B_ATTR, "Vector")
    sep_vb = g.node("ShaderNodeSeparateXYZ", "变化B", [(0, var_b_v)])
    p1, p2, p3 = sep_vb.outputs["X"], sep_vb.outputs["Y"], sep_vb.outputs["Z"]

    var_c_v = g.attribute(P.VAR_C_ATTR, "Vector")
    var_d_v = g.attribute(P.VAR_D_ATTR, "Vector")
    sep_vd = g.node("ShaderNodeSeparateXYZ", "变化D", [(0, var_d_v)])
    lobe_ph, spread_mul, bright_mul = sep_vd.outputs["X"], sep_vd.outputs["Y"], sep_vd.outputs["Z"]
    var_e_v = g.attribute(P.VAR_E_ATTR, "Vector")
    sep_ve = g.node("ShaderNodeSeparateXYZ", "变化E", [(0, var_e_v)])
    p4, rim_ph2, extra_phase = sep_ve.outputs["X"], sep_ve.outputs["Y"], sep_ve.outputs["Z"]

    # 0.8.0 外观各不同: per-instance variation driven by Cycles Object Info -> Random (0 nodes when OFF!)
    if inst_var_on:
        oi_iv = g.node("ShaderNodeObjectInfo", "实例随机")
        r_inst = oi_iv.outputs["Random"]
        def _wn_vec(salt, tag):
            wn = g.node("ShaderNodeTexWhiteNoise", tag, [("W", m("ADD", m("MULTIPLY", r_inst, 13.37), salt))],
                        noise_dimensions="1D")
            sp = g.node("ShaderNodeSeparateColor", tag + "分", [(0, wn.outputs["Color"])])
            return sp.outputs["Red"], sp.outputs["Green"], sp.outputs["Blue"], wn.outputs["Value"]
        iv_a1, iv_a2, iv_a3, iv_ang = _wn_vec(1.13, "实例变化A")
        iv_b1, iv_b2, iv_b3, iv_p4 = _wn_vec(4.71, "实例变化B")
        iv_d1, iv_d2, iv_d3, iv_e2 = _wn_vec(9.29, "实例变化D")

        # Rotate 光环位置 & vary hue/sat/arc phase/lobes/spread/brightness per collection instance!
        phi = m("ADD", phi, m("MULTIPLY", m("SUBTRACT", iv_ang, 0.5), 2.0 * math.pi))
        hue_shift_spec = m("MULTIPLY", m("SUBTRACT", iv_a1, 0.5), 0.11)
        sat_scale_spec = m("ADD", 0.88, m("MULTIPLY", iv_a2, 0.24))
        arc_hue_phase = m("FRACT", m("ADD", arc_hue_phase, iv_a3))
        p1 = m("SUBTRACT", m("MULTIPLY", iv_b1, 2.0), 1.0)
        p2 = m("SUBTRACT", m("MULTIPLY", iv_b2, 2.0), 1.0)
        p3 = m("SUBTRACT", m("MULTIPLY", iv_b3, 2.0), 1.0)
        p4 = m("SUBTRACT", m("MULTIPLY", iv_p4, 2.0), 1.0)
        lobe_ph = m("MULTIPLY", iv_d1, 2.0 * math.pi)
        spread_mul = m("ADD", 0.70, m("MULTIPLY", iv_d2, 0.65))
        bright_mul = m("ADD", 0.78, m("MULTIPLY", iv_d3, 0.44))
        rim_ph2 = m("MULTIPLY", iv_e2, 2.0 * math.pi)
        extra_phase = m("FRACT", m("ADD", extra_phase, iv_a2))
        var_d_v = g.node("ShaderNodeCombineXYZ", "实例D", [("X", lobe_ph), ("Y", spread_mul), ("Z", bright_mul)]).outputs["Vector"]
        var_e_v = g.node("ShaderNodeCombineXYZ", "实例E", [("X", p4), ("Y", rim_ph2), ("Z", extra_phase)]).outputs["Vector"]
        var_c_v = v("ADD", var_c_v, g.node("ShaderNodeCombineXYZ", "实例C", [
            ("X", m("MULTIPLY", p1, 3.2)), ("Y", m("MULTIPLY", p2, 3.2)), ("Z", m("MULTIPLY", p3, 3.2)),
        ]).outputs["Vector"])

    tx, ty = m("SINE", phi), m("COSINE", phi)
    align = m("ADD", m("MULTIPLY", ux, tx), m("MULTIPLY", uy, ty))
    cross = m("SUBTRACT", m("MULTIPLY", ux, ty), m("MULTIPLY", uy, tx))

    main_col = g.attribute(P.MAIN_COL_ATTR, "Color") if is_custom else None
    glow_col = g.attribute(P.GLOW_COL_ATTR, "Color") if (is_custom or (not is_carrier and light_on)) else None
    inner_col = g.attribute(P.INNER_COL_ATTR, "Color") if is_custom else None
    thickness = g.attribute(P.RING_THICKNESS)
    if inst_var_on:
        thickness = m("MULTIPLY", thickness, m("ADD", 0.70, m("MULTIPLY", iv_d2, 0.64)))
        if is_custom:
            palette_range = 0.045 if style_id == "ACCRETION" else 0.13
            hue = m("ADD", 0.5 - palette_range / 2, m("MULTIPLY", iv_a1, palette_range))
            def vary_color(color, label):
                return g.node("ShaderNodeHueSaturation", label, [("Hue", hue), ("Color", color)]).outputs["Color"]
            main_col = vary_color(main_col, "主色实例色相")
            glow_col = vary_color(glow_col, "辉光实例色相")
            inner_col = vary_color(inner_col, "内色实例色相")
    brightness = g.attribute(P.BRIGHT)

    # 0.8.0 彩边强度: completely omitted from node tree when rainbow_on is False!
    # On 能源穹顶 (SPLIT + SPECTRAL), the 0.7.7 spectral rim & arcs are preserved 100% unchanged at 彩边强度 = 1.0!
    is_energy_dome_spec = (style_id == "SPLIT" and not is_custom)
    eff_rb_layer = bool(rainbow_on) and not is_energy_dome_spec
    rb_str = g.attribute(P.RAINBOW_RIM_ATTR) if (eff_rb_layer or (is_energy_dome_spec and split_arcs)) else None
    u_rb = (m("FRACT", m("ADD", m("ADD", m("DIVIDE", m("ARCTAN2", ux, uy), 2.0 * math.pi), 0.5), arc_hue_phase))
            if eff_rb_layer else None)

    ctx = dict(
        geo=geo, b=b, closest=closest, radial_dir=radial_dir,
        ux=ux, uy=uy, align=align, cross=cross, thickness=thickness,
        is_custom=is_custom, main_col=main_col, glow_col=glow_col, inner_col=inner_col,
        ray_right=ray_right, ray_up=ray_up,
        arc_hue_phase=arc_hue_phase, hue_shift_spec=hue_shift_spec, p1=p1, p2=p2, p3=p3, p4=p4,
        var_c=var_c_v, lobe_ph=lobe_ph, spread_mul=spread_mul, bright_mul=bright_mul,
        rim_ph2=rim_ph2, extra_phase=extra_phase,
        rainbow_on=eff_rb_layer, rainbow_str=rb_str, u_rb=u_rb, instance_var=inst_var_on,
    )
    if filament_on and is_carrier:
        ctx["filament_strength"] = g.attribute(P.FILAMENT_ATTR)
        ctx["filament_reach"] = g.attribute(P.FILAMENT_REACH_ATTR)
        ctx["filament_height"] = height
    if starfield_on:
        ctx["starfield_strength"] = g.attribute(P.STARFIELD_ATTR)
    res = STYLE_BUILDERS[style_id](g, ctx)
    combined = res["emission"]
    cover = res.get("cover")
    base_r = res.get("base_r", P.CREST)
    if cover is None:
        cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, P.CREST), 58)),
                       [(0, 1), (1, 0)], "外缘透射过渡")

    # Generic spectral rim fringe for styles without custom edge placement (THIN_EDGE / LAYERED / SPLIT+CUSTOM)
    if eff_rb_layer and style_id not in ("MULTI_RING", "ACCRETION", "CONCENTRIC"):
        d_rb = m("DIVIDE", m("SUBTRACT", b, float(base_r)), m("MAXIMUM", thickness, 0.15))
        combined = v("ADD", combined, _eval_rainbow_fringe(g, d_rb, u_rb, rb_str, 1.0, "主边彩虹描边"))

    # Optional 分色细弧 (completely omitted when OFF; reused in SPECTRAL mode for 彩边强度 accent!)
    arc_em_for_backing = None
    if split_arcs or eff_rb_layer:
        obj_r_w = m("MAXIMUM", v("LENGTH", g.transform((1.0, 0.0, 0.0), "OBJECT", "WORLD", "VECTOR")), 1e-4)
        px_w = m("DIVIDE", m("MULTIPLY", lp.outputs["Ray Length"], 0.00145 * P.VISIBLE), obj_r_w)
        if split_arcs:
            arc_inputs = [
                ("b", b), ("基半径", float(base_r)), ("ux", ux), ("uy", uy),
                ("align", align), ("cross", cross), ("像素宽", px_w), ("厚度", thickness),
                ("色相偏", arc_hue_phase), ("变化D", var_d_v), ("变化E", var_e_v),
            ]
            if arc_gap_on:
                arc_inputs += [
                    ("断口长度", g.attribute(P.ARC_GAP_LEN_ATTR)),
                    ("断口位置", g.attribute(P.ARC_GAP_POS_ATTR)),
                ]
            if is_custom:
                arc_inputs += [("主色", main_col), ("辉光色", glow_col), ("内部色", inner_col)]
            arcs_grp = g.node("ShaderNodeGroup", "分色细弧层", arc_inputs,
                              node_tree=shared_split_arcs_group(scheme_mode, gap_on=arc_gap_on))
            arc_out = arcs_grp.outputs["发光"]
            if is_energy_dome_spec:
                # 0.8.4: full crisp 分色细弧 visibility in dark & bright daylight (never dimmed!)
                arc_out = v("SCALE", arc_out, m("MULTIPLY", rb_str, 1.25) if (filament_on and is_carrier) else rb_str)
            arc_em_for_backing = arc_out
            combined = v("ADD", combined, arc_out)
        elif eff_rb_layer:
            # Always use SPECTRAL split arcs even when scheme_mode == CUSTOM so rainbow stays rainbow!
            # On ACCRETION keep any manual 彩边强度 subtle so copper-gold remains dominant.
            arc_gain_map = {
                "MULTI_RING": 1.15 if (filament_on and is_carrier) else 1.65,
                "ACCRETION": 0.16 if (filament_on and is_carrier) else 0.95,
                "CONCENTRIC": 0.90,
            }
            arc_gain = arc_gain_map.get(style_id, 1.05)
            arc_base_r = {"MULTI_RING": 1.22, "ACCRETION": 1.40, "CONCENTRIC": 1.32}.get(style_id, float(base_r))
            rb_arc_inputs = [
                ("b", b), ("基半径", arc_base_r), ("ux", ux), ("uy", uy),
                ("align", align), ("cross", cross), ("像素宽", px_w), ("厚度", thickness),
                ("色相偏", arc_hue_phase), ("变化D", var_d_v), ("变化E", var_e_v),
            ]
            rb_arcs = g.node("ShaderNodeGroup", "彩边分色细弧", rb_arc_inputs,
                             node_tree=shared_split_arcs_group("SPECTRAL", gap_on=False))
            rb_arc_out = v("SCALE", rb_arcs.outputs["发光"], m("MULTIPLY", rb_str, arc_gain))
            arc_em_for_backing = rb_arc_out
            combined = v("ADD", combined, rb_arc_out)

    fil_alpha = None
    fil_tint_col = None
    if filament_on and is_carrier:
        root = 1.008 if style_id == "ACCRETION" else (1.16 if style_id == "MULTI_RING" else base_r)
        reach = 0.76 if style_id == "ACCRETION" else (0.74 if style_id == "MULTI_RING" else 0.60)
        fil_em, fil_alpha, fil_tint_col = filament_emission(g, style_id, ctx, root, reach, preview=preview)
        combined = v("ADD", combined, fil_em)
        # Let 分色细弧 locally darken bright daylight skies behind each thin arc so arcs POP in daylight too!
        if arc_em_for_backing is not None and fil_tint_col is not None:
            arc_luma = m("MAXIMUM", v("DOT_PRODUCT", arc_em_for_backing, (0.2126, 0.7152, 0.0722)), 0.0)
            arc_vis = g.clamp01(m("MULTIPLY", arc_luma, ARC_BACKING_GAIN if style_id == "SPLIT" else 0.65))
            fil_alpha = arc_vis if isinstance(fil_alpha, float) else m("MAXIMUM", fil_alpha, arc_vis)

    # Subtle +-14 deg hue / +-10% saturation shift for 叠色 ONLY (custom colours stay exact!)
    if not is_custom:
        combined = apply_spectral_hs(g, combined, hue_shift_spec, sat_scale_spec)

    # Compute object-space sphere surface coordinate ONLY if 晶体面 or 表面效果 is ON!
    surf_dir = None
    if crystal or has_surf:
        r_surf = P.CREST / P.VISIBLE
        b_norm = m("MINIMUM", m("DIVIDE", b, P.CREST), 1.0)
        z_front = m("SQRT", m("MAXIMUM", m("SUBTRACT", 1.0, m("MULTIPLY", b_norm, b_norm)), 0.0))
        surf_dir = v("NORMALIZE", v("ADD", v("SCALE", closest, 1.0 / r_surf), v("SCALE", d_obj, z_front)))

    # Interior transmission tint & deep dark volume (scheme-pruned)
    clear = m("POWER", g.attribute(P.CLEAR), 3)
    if is_custom:
        inner_boost = g.ramp(b, [(0, .75), (.72, .88), (1.0, 1.25)], "内部色径向提亮")
        depth = v("SCALE", v("ADD", inner_col, (.08, .08, .08)), inner_boost)
    else:
        depth = g.ramp(b, [(0, (.46, .19, .31)), (.68, (.50, .20, .36)),
                           (.88, (.67, .26, .55)), (1, (.84, .36, .78))], "酒紫透射")

    cryst_em = None
    relief_em = None
    trans_mod = None
    if crystal:
        flat_crystal = crystal_flow == "STATIC_FLAT"
        growth = _crystal_growth(g, surf_dir, surf_dir, var_c_v, crystal_flow)
        sample_coord = growth["采样坐标"]
        crystal_cover = m("MULTIPLY", cover, growth["晶体权重"])
        cryst_grp = None
        if not any(crystal_images) or (not flat_crystal and crystal_images[2] is None):
            cryst_inputs = [("球面方向", sample_coord), ("b", b), ("遮罩", crystal_cover),
                            ("亮度", brightness), ("变化偏移", var_c_v)]
            if is_custom:
                cryst_inputs += [("主色", main_col), ("辉光色", glow_col), ("内部色", inner_col)]
            cryst_grp = g.node("ShaderNodeGroup", "晶体面层", cryst_inputs,
                               node_tree=shared_crystal_facets_group(scheme_mode)).outputs
        crystal_mask = m("MULTIPLY", crystal_cover, g.smootherstep_inv(b, 0.92, 1.12))
        procedural_height = cryst_grp["晶棱高度"] if cryst_grp is not None else 0.0
        relief = _crystal_relief(g, surf_dir, procedural_height, crystal_mask,
                                 main_col if is_custom else (.50, .25, .64), crystal_images, growth, flat=flat_crystal)
        if not isinstance(relief, tuple):
            relief_em = _gated_emission(g, relief, crystal_mask, "晶体隆起光")
        if not any(crystal_images):
            cryst_em = cryst_grp["晶面发光"]
            trans_mod = cryst_grp["透射调制"]

    surf_em = None
    surf_sh = None
    bump_vec = None
    if has_surf:
        r_obj = v("NORMALIZE", g.transform(ray_right, "WORLD", "OBJECT", "VECTOR"))
        u_obj = v("NORMALIZE", g.transform(ray_up, "WORLD", "OBJECT", "VECTOR"))
        surf_cover = cover
        if crystal and crystal_flow == "WATER":
            # 0.8.18: fixed contour lines read as thin white rings on top of moving water.
            # Under the 水波 patch the surface lines sink to 20% so the water carries the surface.
            surf_cover = m("SUBTRACT", cover, m("MULTIPLY", crystal_cover, WATER_SURFACE_DIM))
        surf_grp = g.node("ShaderNodeGroup", "表面效果层", [
            ("球面方向", surf_dir), ("右向物体", r_obj), ("上向物体", u_obj), ("视线物体", d_obj),
            ("b", b), ("遮罩", surf_cover),
            ("强度", g.attribute(P.SURF_STRENGTH_ATTR)),
            ("线条颜色", g.attribute(P.SURF_COLOR_ATTR, "Color")),
            ("线条粗细", g.attribute(P.SURF_WIDTH_ATTR)),
            ("大小", g.attribute(P.SURF_SCALE_ATTR)),
            ("凹凸", g.attribute(P.SURF_BUMP_ATTR)),
            ("反相", g.attribute(P.SURF_INVERT_ATTR)),
            ("变化偏移", var_c_v),
        ], node_tree=shared_surface_fx_group(surf_type, surface_image))
        surf_em = surf_grp.outputs["表面发光"]
        surf_sh = surf_grp.outputs["暗部压深"]
        if not preview:
            bump_vec = v("ADD", v("SCALE", ray_right, surf_grp.outputs["微扰X"]),
                                v("SCALE", ray_up, surf_grp.outputs["微扰Y"]))

    outer_cov = m("SUBTRACT", 1, cover)
    outer_tint = None
    if fil_alpha is not None and not isinstance(fil_alpha, float) and fil_tint_col is not None:
        # 0.8.3 chroma-preserving daylight backing: tints bright background behind active rim collar,
        # filaments & A-fringe to deep saturated hue with zero green leak (zero effect on dark scenes!).
        outer_tint = g.mix_vec(g.clamp01(fil_alpha), (1.0, 1.0, 1.0), fil_tint_col)
        if ctx.get("split_collar") is not None:
            collar_w, collar_col = ctx["split_collar"]
            outer_tint = v("MULTIPLY", outer_tint, g.mix_vec(collar_w, (1.0, 1.0, 1.0), collar_col))

    mask = m("LESS_THAN", b, 1.0)
    trans = g.shader("BsdfTransparent", "透过")

    # Ray-local origin in object space (computed ONCE, reused by swirl & dual-shell dispatch)
    ray_orig_w = v("ADD", geo.outputs["Position"], v("SCALE", ray_back, lp.outputs["Ray Length"]))
    ray_orig_obj = g.transform(ray_orig_w, "WORLD", "OBJECT", "POINT")
    ray_inside = m("LESS_THAN", v("LENGTH", ray_orig_obj), (P.CARRIER / P.VISIBLE) * 0.985)

    if is_custom:
        vol_prof = g.ramp(b, [(0, .010), (.60, .022), (.88, .042), (1.0, .070)], "自定义内核亮度")
        volume_base = v("SCALE", inner_col, vol_prof)
    else:
        volume_base = g.ramp(b, [(0, (.0032, .0008, .0020)), (.58, (.007, .0014, .005)),
                                 (.84, (.012, .0023, .009)), (.92, (.016, .0025, .013)),
                                 (.968, (.014, .0022, .013)), (1, (.024, .003, .028))], "内核与暗环")
    core_stars = None
    if starfield_on and not is_carrier:
        core_stars = sphere_core_starfield(g, b, align, cross, ctx, nebula_image=nebula_image, style_id=style_id)
    if is_carrier:
        rim_stars = m("MULTIPLY", g.smoothstep01(b, 1.015, 1.15), g.smootherstep_inv(b, 1.30, 1.63))
    else:
        rim_stars = m("ADD", 0.065, m("MULTIPLY", 0.55, g.smoothstep01(b, 0.86, 0.99)))
    stars = _star_points_shader(g, m("MULTIPLY", ux, b), m("MULTIPLY", uy, b), var_c_v, rim_stars)

    def body_and_light(with_interior):
        """Transmission, refraction and emission of this shell. Crystal and surface layers only
        enter where the interior cover is non-zero; elsewhere they are exactly neutral."""
        t_mod = trans_mod if with_interior else None
        s_sh = surf_sh if with_interior else None
        d_col = depth
        if t_mod is not None and s_sh is not None:
            d_col = v("SCALE", d_col, m("MULTIPLY", t_mod, s_sh))
        elif t_mod is not None:
            d_col = v("SCALE", d_col, t_mod)
        elif s_sh is not None:
            d_col = v("SCALE", d_col, s_sh)
        d_col = g.mix_vec(clear, d_col, (1.0, 1.0, 1.0))
        tint = v("ADD", v("SCALE", outer_tint if outer_tint is not None else (1, 1, 1), outer_cov),
                 v("SCALE", d_col, m("MULTIPLY", cover, clear)))
        filtered = g.shader("BsdfTransparent", "掠射透光", tint)
        bump = bump_vec if with_interior else None
        # Refraction completely omitted when gravity == 0 and no surface bump!
        if gravity_on or (bump is not None):
            body = deflected(g, geo, b, mask, filtered, local, ray_back, ray_orig_w=ray_orig_w,
                             disturb=disturb, gravity_on=gravity_on, tint=tint, bump_vec=bump)
        else:
            body = filtered
        volume = v("SCALE", volume_base, s_sh) if s_sh is not None else volume_base
        interior_em = v("SCALE", volume, m("MULTIPLY", cover, m("SUBTRACT", 1, clear)))
        if core_stars is not None:
            interior_em = v("ADD", interior_em, core_stars)
        if with_interior and cryst_em is not None:
            interior_em = v("ADD", interior_em, cryst_em)
        if with_interior and surf_em is not None:
            interior_em = v("ADD", interior_em, surf_em)
        em_col = v("ADD", v("SCALE", combined, brightness), interior_em)
        light = g.shader("Emission", "芯光与内部深度", em_col, 1)
        light = g.shader("AddShader", "芯光与星点", light, stars)
        if with_interior and relief_em is not None:
            light = g.shader("AddShader", "芯光与晶体隆起", light, relief_em)
        return g.shader("AddShader", "核心与环带", body, light)

    if crystal or has_surf:
        # 0.8.18: outside the dark disc (cover == 0) every crystal / surface term is neutral, yet the
        # carrier shell paid for their noise, facets and bump on the whole halo. Two closure branches
        # let Cycles skip those nodes there; inside the disc the result is the same graph as before.
        content = g.node("ShaderNodeMixShader", "仅在暗盘内计算晶体与表面", [
            (0, m("GREATER_THAN", cover, 0.0)), (1, body_and_light(False)), (2, body_and_light(True)),
        ]).outputs[0]
    else:
        content = body_and_light(False)

    backf = geo.outputs["Backfacing"]
    frontf = m("SUBTRACT", 1.0, backf)
    transmission = lp.outputs["Is Transmission Ray"]

    if not is_carrier:
        # CONTACT_B shell (Slot 1): ONLY includes AO when 照亮周围 is ON!
        if light_on:
            probe = v("LENGTH", g.transform((.069 / P.VISIBLE, 0, 0), "OBJECT", "WORLD", "VECTOR"))
            proximity = g.node("ShaderNodeAmbientOcclusion", "接触面的邻近遮挡",
                               [("Distance", probe)], samples=6).outputs["AO"]
            contact = m("MULTIPLY", m("SUBTRACT", 1, proximity), 3.4)
            if is_custom:
                c_hue = glow_col
            else:
                direction = v("NORMALIZE", g.transform(local, "OBJECT", "WORLD", "VECTOR"))
                c_hue = contact_hue_spectral(g, direction, 0, style_id)
            contact_light = g.shader("Emission", "接触面辉光", c_hue, m("MULTIPLY", contact, brightness))
            gated_contact = g.node("ShaderNodeMixShader", "实物交界面上的接触光",
                                   [(0, frontf), (2, contact_light)]).outputs[0]
            content = g.shader("AddShader", "表面发光", content, gated_contact)

        draw_phy_f = m("MULTIPLY", frontf,
                       m("MAXIMUM", m("MULTIPLY", mask, m("SUBTRACT", 1.0, transmission)),
                         m("MULTIPLY", ray_inside, m("SUBTRACT", 1.0, mask))))
        skip = m("SUBTRACT", 1.0, draw_phy_f)
    else:
        # CARRIER shell (Slot 0): ZERO AO ever!
        draw_car_f = m("MULTIPLY", frontf, m("MAXIMUM", m("SUBTRACT", 1.0, mask), transmission))
        toward_ctr = m("GREATER_THAN", v("DOT_PRODUCT", ray_orig_obj, d_obj), 0.0)
        draw_car_b = m("MULTIPLY", backf,
                       m("MULTIPLY", m("MULTIPLY", ray_inside, toward_ctr), m("GREATER_THAN", b, P.CONTACT_B)))
        draw_any = m("MINIMUM", m("ADD", draw_car_f, draw_car_b), 1.0)
        in_domain = m("LESS_THAN", b, P.CORE_SHELL)
        skip = m("SUBTRACT", 1.0, m("MULTIPLY", draw_any, in_domain))

    return g.shader("MixShader", "只绘正面", skip, content, trans)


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
    m, v = g.scalar, g.vector
    geo = g.node("ShaderNodeNewGeometry", "球形灯采样")
    lp = g.node("ShaderNodeLightPath", "光路类型")
    length = lp.outputs["Ray Length"]
    is_glossy = m("MAXIMUM", lp.outputs["Is Glossy Ray"], m("GREATER_THAN", lp.outputs["Glossy Depth"], 0.5))

    radius = g.node("ShaderNodeValue", "光源半径").outputs[0]
    drive(radius, "default_value", sphere, f"abs(r) * {P.LAMP_B / P.VISIBLE}", r="scale[0]")
    step = m("DIVIDE", length, radius)
    tn_n = v("NORMALIZE", geo.outputs["True Normal"])
    inc_n = v("NORMALIZE", geo.outputs["Incoming"])
    receiver = v("ADD", geo.outputs["True Normal"], v("SCALE", geo.outputs["Incoming"], step))
    b = m("MULTIPLY", P.LAMP_B, v("LENGTH", receiver))
    signed = m("SUBTRACT", b, P.CONTACT_B)
    profile = g.ramp(m("MULTIPLY", m("ABSOLUTE", signed), 11),
                     [(0, 1), (.25, .78), (.64, .17), (1, 0)], "边界照度")

    amb_rgb = g.node("ShaderNodeRGB", "环境辉光色", name="BH_AMBIENT_RGB")
    amb_rgb.outputs[0].default_value = (1.0, .46, .82, 1.0)
    con_rgb = g.node("ShaderNodeRGB", "接触主色", name="BH_CONTACT_RGB")
    con_rgb.outputs[0].default_value = (1.0, .05, .45, 1.0)
    use_custom = g.node("ShaderNodeValue", "自定义开关", name="BH_USE_CUSTOM")
    use_custom.outputs[0].default_value = 0.0

    spec_hue = contact_hue_spectral(g, v("NORMALIZE", receiver), signed, "SPLIT")
    hue = g.mix_vec(use_custom.outputs[0], spec_hue, con_rgb.outputs[0])

    power = m("MULTIPLY", 3.8, profile)
    ambient = g.ramp(m("SUBTRACT", b, 1.25),
                     [(0, .025), (.22, .12), (.5, .78), (.8, 1)], "环境光随距离恢复")
    diff_color = v("ADD", v("SCALE", amb_rgb.outputs[0], ambient), v("SCALE", hue, power))

    dot_ni = m("ABSOLUTE", v("DOT_PRODUCT", tn_n, inc_n))
    ring_only = g.ramp_range(dot_ni, 0.0, 0.52, [(0.0, 0.55), (0.28, 1.0), (0.46, 0.18), (0.52, 0.0)], "光球中空环")
    glossy_col = v("SCALE", amb_rgb.outputs[0], m("MULTIPLY", ring_only, 0.62))

    final_col = g.mix_vec(is_glossy, diff_color, glossy_col)
    em = g.shader("Emission", "环境与接触照明", final_col, 1)
    g.node("ShaderNodeOutputLight", "灯光", [(0, em)])


def _vec_close(a, b, eps=1e-5):
    return all(abs(float(x) - float(y)) < eps for x, y in zip(a, b))


def sync_light_colors(sphere):
    """Update child point light colour nodes ONLY when values actually change (avoids shader recompile)."""
    style_id = getattr(sphere, "bh_ring_style", "SPLIT")
    is_custom = (getattr(sphere, "bh_color_scheme", "SPECTRAL") == "CUSTOM")
    if is_custom:
        gc = tuple(sphere.bh_glow_color)
        amb = (*gc, 1.0)
        con = (*gc, 1.0)
        use_cust = 1.0
    else:
        base_gc = P.STYLE_SPECTRAL_GLOW.get(style_id, (1.0, 0.42, 0.80))
        vp = P.variation_params(getattr(sphere, "bh_variation", 0))
        gc = P.shift_rgb_hs(base_gc, vp["hue_shift_spec"], vp["sat_scale_spec"])
        amb = (*gc, 1.0)
        con = (*gc, 1.0)
        use_cust = 0.0 if style_id in ("SPLIT", "MULTI_RING", "ACCRETION", "THIN_EDGE") else 1.0

    for child in sphere.children:
        if child.type == "LIGHT" and child.data and child.data.use_nodes:
            nodes = child.data.node_tree.nodes
            n_amb = nodes.get("BH_AMBIENT_RGB")
            if n_amb and not _vec_close(n_amb.outputs[0].default_value, amb):
                n_amb.outputs[0].default_value = amb
            n_con = nodes.get("BH_CONTACT_RGB")
            if n_con and not _vec_close(n_con.outputs[0].default_value, con):
                n_con.outputs[0].default_value = con
            n_uc = nodes.get("BH_USE_CUSTOM")
            if n_uc and abs(float(n_uc.outputs[0].default_value) - use_cust) > 1e-5:
                n_uc.outputs[0].default_value = use_cust


def _make_shell_material(style_id, scheme_mode, shell_role, split_arcs, arc_gap_on, crystal,
                         surf_type, surface_image, disturb, gravity_on, light_on, rainbow_on=False,
                         inst_var_on=False, filament_on=False, starfield_on=False, nebula_image=None,
                         crystal_images=(), crystal_flow=P.DEFAULT_CRYSTAL_FLOW, preview=False):
    # Normalize unused flags so cache hits are maximized!
    eff_arcs = bool(split_arcs)
    eff_gap = bool(split_arcs and arc_gap_on)
    eff_cryst = bool(crystal)
    eff_surf = surf_type if (surf_type in ("CONTOUR", "LASER") or (surf_type == "TEXTURE" and surface_image is not None)) else "NONE"
    img_key = surface_image.name if (surface_image is not None and eff_surf in ("TEXTURE", "LASER")) else ""
    eff_dist = disturb if gravity_on else "NONE"
    eff_light = bool(light_on) if shell_role == "CONTACT" else False
    eff_rb = bool(rainbow_on) and not (style_id == "SPLIT" and scheme_mode == "SPECTRAL")
    eff_iv = bool(inst_var_on)
    eff_filament = bool(filament_on) and shell_role == "CARRIER"
    eff_stars = bool(starfield_on) and shell_role == "CONTACT"
    neb_img = resolve_nebula_image(nebula_image) if eff_stars else None

    key_str = "|".join([
        style_id, scheme_mode, shell_role,
        ("AG" if eff_gap else "A1") if eff_arcs else "A0",
        "C1" if eff_cryst else "C0",
        eff_surf, img_key, eff_dist,
        "G1" if gravity_on else "G0",
        "L1" if eff_light else "L0",
        "R1" if eff_rb else "R0",
        "IV085" if eff_iv else "IV0", MATERIAL_REVISION, _crystal_image_key(crystal_images) if eff_cryst else "",
    ])
    if eff_cryst:
        key_str += f"|{CRYSTAL_MATERIAL_REVISION}|{crystal_flow}"
    if preview:
        key_str += "|VIEWPORT0817"
    if eff_filament:
        key_str += "|FILAMENT0818" if style_id == "SPLIT" else "|FILAMENT084"
    if eff_stars:
        key_str += "|STARS084"
    if neb_img is not None:
        key_str += f"|NEB:{neb_img.name}"
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_KEY_TAG) == key_str:
            if surface_image is not None and eff_surf in ("TEXTURE", "LASER"):
                shared_surface_fx_group(eff_surf, surface_image)
            if neb_img is not None:
                _set_nebula_image_in_tree(mat.node_tree, neb_img)
            return mat

    style_label = P.STYLE_LABELS[style_id]
    shell_tag = "外壳" if shell_role == "CARRIER" else "内核"
    flags = []
    if scheme_mode == "CUSTOM":
        flags.append("自选")
    if eff_arcs:
        flags.append("细弧断口" if eff_gap else "细弧")
    if eff_rb:
        flags.append("彩边")
    if eff_iv:
        flags.append("实例变化")
    if eff_filament:
        flags.append("外扩光丝")
    if eff_stars:
        flags.append("星空")
    if eff_cryst:
        flags.append("晶面")
    if eff_surf != "NONE":
        flags.append(eff_surf)
    if eff_dist != "NONE":
        flags.append(eff_dist)
    if not gravity_on:
        flags.append("无引力")
    if eff_light:
        flags.append("接触光")
    suffix = ("·" + "+".join(flags)) if flags else ""
    version = "0.8.7"
    label = f"黑洞 · {style_label} · {shell_tag}{suffix} {version}" + (" · 轻量视口" if preview else "")

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    tree.interface.new_socket(name="表面", in_out="OUTPUT", socket_type="NodeSocketShader")
    g = Graph(tree)
    g.node("NodeGroupOutput", "表面", [(0, build_core_shader(
        g, style_id, scheme_mode=scheme_mode, shell_role=shell_role,
        split_arcs=eff_arcs, arc_gap_on=eff_gap, crystal=eff_cryst, surf_type=eff_surf,
        surface_image=surface_image, disturb=eff_dist,
        gravity_on=gravity_on, light_on=eff_light, rainbow_on=eff_rb, inst_var_on=eff_iv,
        filament_on=eff_filament, starfield_on=eff_stars, nebula_image=neb_img,
        crystal_images=crystal_images, crystal_flow=crystal_flow, preview=preview,
    ))])

    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "core"
    mat[P.MATERIAL_STYLE_TAG] = style_id
    mat[P.MATERIAL_KEY_TAG] = key_str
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


def sphere_materials_for_object(obj, varied=False, preview=False):
    surface_image = obj.bh_surface_image if obj.bh_surface_type in ("TEXTURE", "LASER") else None
    crystal_images = crystal_images_for_object(obj)
    return shared_core_materials(
        style_id=obj.bh_ring_style, scheme_mode=obj.bh_color_scheme,
        split_arcs=obj.bh_split_arcs, arc_gap_on=obj.bh_arc_gap_len > 1e-4,
        crystal=obj.bh_crystal, surf_type=obj.bh_surface_type, surface_image=surface_image,
        crystal_images=crystal_images, crystal_flow="STATIC_FLAT" if preview else crystal_flow_for_object(obj),
        disturb=obj.bh_disturbance, gravity_on=not preview and float(obj.get(P.GRAVITY, P.DEFAULT_GRAVITY)) > 1e-6,
        light_on=not preview and bool(obj.get(P.LIGHT, True)), rainbow_on=obj.bh_rainbow_rim > 1e-4,
        inst_var_on=varied, filament_on=obj.bh_filaments > 0.0,
        starfield_on=not preview and obj.bh_starfield > 0.0, nebula_image=obj.bh_nebula_image, preview=preview,
    )


def shared_core_materials(style_id, scheme_mode="SPECTRAL", split_arcs=False, arc_gap_on=False,
                          crystal=False, surf_type="NONE", surface_image=None, disturb="NONE",
                          gravity_on=True, light_on=False, rainbow_on=False, inst_var_on=False,
                          filament_on=False, starfield_on=False, nebula_image=None, crystal_images=(),
                          crystal_flow=P.DEFAULT_CRYSTAL_FLOW, preview=False):
    """Return (mat_carrier_slot0, mat_contact_slot1) for the 2-shell core mesh."""
    mat_car = _make_shell_material(
        style_id, scheme_mode, "CARRIER", split_arcs, arc_gap_on, crystal,
        surf_type, surface_image, disturb, gravity_on, False, rainbow_on=rainbow_on, inst_var_on=inst_var_on,
        filament_on=filament_on, starfield_on=starfield_on, nebula_image=nebula_image,
        crystal_images=crystal_images, crystal_flow=crystal_flow, preview=preview,
    )
    mat_con = _make_shell_material(
        style_id, scheme_mode, "CONTACT", split_arcs, arc_gap_on, crystal,
        surf_type, surface_image, disturb, gravity_on, light_on, rainbow_on=rainbow_on, inst_var_on=inst_var_on,
        starfield_on=starfield_on, nebula_image=nebula_image, crystal_images=crystal_images,
        crystal_flow=crystal_flow, preview=preview,
    )
    return mat_car, mat_con


def shared_core_material(style_id, surface_image=None):
    """Compatibility helper returning the default CARRIER material for a style."""
    return _make_shell_material(
        style_id, "SPECTRAL", "CARRIER", False, False, False,
        "TEXTURE" if surface_image else "NONE", surface_image, "NONE", True, False,
    )


def shared_lens_material():
    """Minimal viewport-guide material (黑洞 · 引力壳 is hide_render=True)."""
    label = "黑洞 · 引力壳 0.8.0"
    original = bpy.data.materials.get(label)
    if original and original.library is None and original.get(P.MATERIAL_TAG) == "lens":
        return original
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_TAG) == "lens":
            return mat
    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "lens"
    mat.use_nodes = True
    mat.cycles.emission_sampling = "NONE"
    tree = mat.node_tree
    tree.nodes.clear()
    tr = tree.nodes.new("ShaderNodeBsdfTransparent")
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.target = "CYCLES"
    out.location.x = 220
    tree.links.new(tr.outputs[0], out.inputs["Surface"])
    return mat


# ---------------------------------------------------------------------------
# Arbitrary-mesh Outline Mode shader (0.8.0: all 6 preset styles mapped to
# silhouette equivalents + clean object-space 等高线/贴图/镭射 & 3D 晶体面!)
# ---------------------------------------------------------------------------

def shared_outline_crystal_group(scheme_mode="SPECTRAL"):
    """Clean 3D object-space Voronoi crystal facets for arbitrary outline meshes (scale-invariant)."""
    is_custom = (scheme_mode == "CUSTOM")
    label = f"黑洞 · 轮廓晶体面 · {'自选' if is_custom else '叠色'} 0.8.18"
    existing = bpy.data.node_groups.get(label)
    if existing and existing.type == "SHADER":
        return existing

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    def _in(name, stype, default=0.0):
        s = tree.interface.new_socket(name=name, in_out="INPUT", socket_type=stype)
        if hasattr(s, "default_value"):
            s.default_value = default
        return s

    _in("物体坐标", "NodeSocketVector", (0.0, 0.0, 0.0))
    _in("物体法线", "NodeSocketVector", (0.0, 0.0, 1.0))
    _in("遮罩", "NodeSocketFloat", 1.0)
    _in("亮度", "NodeSocketFloat", 1.0)
    _in("变化偏移", "NodeSocketVector", (0.0, 0.0, 0.0))
    if is_custom:
        _in("主色", "NodeSocketColor", (1.0, 0.45, 0.80, 1.0))
        _in("辉光色", "NodeSocketColor", (1.0, 0.12, 0.56, 1.0))
        _in("内部色", "NodeSocketColor", (0.48, 0.18, 0.34, 1.0))

    tree.interface.new_socket(name="晶面发光", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket(name="透射调制", in_out="OUTPUT", socket_type="NodeSocketFloat")
    tree.interface.new_socket(name="晶棱高度", in_out="OUTPUT", socket_type="NodeSocketFloat")

    g = Graph(tree)
    m, v = g.scalar, g.vector
    gin = g.node("NodeGroupInput", "轮廓晶面输入")
    p_obj = v("ADD", gin.outputs["物体坐标"], v("SCALE", gin.outputs["变化偏移"], 0.35))
    n_obj = gin.outputs["物体法线"]
    cover = gin.outputs["遮罩"]
    brightness = gin.outputs["亮度"]

    # 3D Voronoi cells in normalized object space -> angular flat crystal facets on ANY mesh!
    scale = m("MULTIPLY", 2.15, crystal_scale(g))
    vor_f1 = g.node("ShaderNodeTexVoronoi", "晶胞F1", [
        ("Vector", p_obj), ("Scale", scale), ("Randomness", 0.82),
    ], voronoi_dimensions="3D", feature="F1")
    vor_edge = g.node("ShaderNodeTexVoronoi", "晶棱距离", [
        ("Vector", p_obj), ("Scale", scale), ("Randomness", 0.82),
    ], voronoi_dimensions="3D", feature="DISTANCE_TO_EDGE")

    cell_pos = vor_f1.outputs["Position"]
    wn = g.node("ShaderNodeTexWhiteNoise", "晶胞随机", [("Vector", cell_pos)], noise_dimensions="3D")
    wn_rgb = g.node("ShaderNodeSeparateColor", "晶胞色值", [(0, wn.outputs["Color"])])
    wn_val = wn.outputs["Value"]
    wn_warm = wn_rgb.outputs["Red"]

    # Per-cell pseudo-facet normal blended with mesh normal so adjacent cells catch light differently
    f_dir = v("NORMALIZE", v("ADD", v("SUBTRACT", wn.outputs["Color"], (0.5, 0.5, 0.5)), v("SCALE", n_obj, 0.55)))
    lit = g.clamp01(m("ADD", m("MULTIPLY", v("DOT_PRODUCT", f_dir, (-0.42, -0.58, 0.70)), 0.5), 0.5))
    f_raw = g.clamp01(m("ADD", m("MULTIPLY", lit, 0.58), m("MULTIPLY", wn_val, 0.42)))
    f_val = g.ramp(f_raw, [(0.0, 0.04), (0.36, 0.16), (0.66, 0.68), (1.0, 1.0)], "轮廓晶面明暗")

    edge_hi = g.ramp_range(vor_edge.outputs["Distance"], 0.0, 0.036, [
        (0.0, 1.0), (0.014, 0.34), (0.036, 0.0),
    ], "轮廓晶棱高光")

    if is_custom:
        f_cool = g.mix_vec(0.42, gin.outputs["内部色"], gin.outputs["辉光色"])
        f_warm = g.mix_vec(0.55, gin.outputs["主色"], (1.0, 0.88, 0.80))
    else:
        f_cool = (0.28, 0.18, 0.54)
        f_warm = (0.98, 0.46, 0.52)
    warm_fac = g.ramp(m("ADD", m("MULTIPLY", wn_warm, 0.65), m("MULTIPLY", f_val, 0.35)),
                      [(0.0, 0.0), (0.36, 0.22), (0.68, 0.86), (1.0, 1.0)], "轮廓晶面冷暖")
    facet_tint = g.mix_vec(warm_fac, f_cool, f_warm)

    facet_luma = m("ADD", 0.005, m("MULTIPLY", f_val, 0.082))
    edge_col = g.mix_vec(0.48, facet_tint, (1.0, 0.92, 0.98))
    facet_em = v("ADD", v("SCALE", facet_tint, facet_luma),
                        v("SCALE", edge_col, m("MULTIPLY", edge_hi, 0.095)))
    bright_fac = m("ADD", 0.72, m("MULTIPLY", brightness, 0.28))
    out_em = v("SCALE", facet_em, m("MULTIPLY", cover, bright_fac))
    trans_mod = m("ADD", 1.0, m("MULTIPLY", cover, m("MULTIPLY", m("SUBTRACT", f_val, 0.40), 0.85)))

    relief = g.smoothstep01(vor_edge.outputs["Distance"], 0.0, 0.12)
    g.node("NodeGroupOutput", "轮廓晶体面输出", [(0, out_em), (1, trans_mod), (2, relief)])
    return tree


def shared_outline_surface_fx_group(surf_type="CONTOUR", surface_image=None):
    """Clean 3D object-space 表面效果 (CONTOUR / TEXTURE / LASER) for arbitrary outline meshes.
    Uses true tangent-plane finite differences (no spherical normalization!) so lines stay
    crisp and glowing on the dark body across Suzanne, Torus, flat Cube, and 3D Text."""
    img_name = surface_image.name if (surface_image is not None and surf_type in ("TEXTURE", "LASER")) else None
    label = f"黑洞 · 轮廓表面效果 · {surf_type}" + (f" · {img_name}" if img_name else "") + " 0.8.0"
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

    _in("物体坐标", "NodeSocketVector", (0.0, 0.0, 0.0))
    _in("物体法线", "NodeSocketVector", (0.0, 0.0, 1.0))
    _in("右向物体", "NodeSocketVector", (1.0, 0.0, 0.0))
    _in("上向物体", "NodeSocketVector", (0.0, 0.0, 1.0))
    _in("视线物体", "NodeSocketVector", (0.0, -1.0, 0.0))
    _in("遮罩", "NodeSocketFloat", 1.0)
    _in("强度", "NodeSocketFloat", 1.0)
    _in("线条颜色", "NodeSocketColor", (0.86, 0.72, 1.0, 1.0))
    _in("线条粗细", "NodeSocketFloat", 1.0)
    _in("大小", "NodeSocketFloat", 1.0)
    _in("凹凸", "NodeSocketFloat", 0.45)
    _in("反相", "NodeSocketFloat", 0.0)
    _in("变化偏移", "NodeSocketVector", (0.0, 0.0, 0.0))

    tree.interface.new_socket(name="表面发光", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket(name="暗部压深", in_out="OUTPUT", socket_type="NodeSocketFloat")

    g = Graph(tree)
    m, v = g.scalar, g.vector
    gin = g.node("NodeGroupInput", "轮廓表面输入")

    p0 = v("ADD", gin.outputs["物体坐标"], v("SCALE", gin.outputs["变化偏移"], 0.35))
    n_obj = gin.outputs["物体法线"]
    r_obj = gin.outputs["右向物体"]
    u_obj = gin.outputs["上向物体"]
    d_obj = gin.outputs["视线物体"]
    cover = gin.outputs["遮罩"]
    strength = gin.outputs["强度"]
    line_col = gin.outputs["线条颜色"]
    line_w_in = gin.outputs["线条粗细"]
    scale_in = gin.outputs["大小"]
    bump_in = gin.outputs["凹凸"]
    invert_in = gin.outputs["反相"]

    is_laser = (surf_type == "LASER")
    use_image = (surface_image is not None and surf_type in ("TEXTURE", "LASER"))
    scale = m("MAXIMUM", scale_in, 0.10)

    # Project r_obj / u_obj onto the local mesh tangent plane so finite differences follow the actual surface!
    r_tan = v("NORMALIZE", v("SUBTRACT", r_obj, v("SCALE", n_obj, v("DOT_PRODUCT", r_obj, n_obj))))
    u_tan = v("NORMALIZE", v("SUBTRACT", u_obj, v("SCALE", n_obj, v("DOT_PRODUCT", u_obj, n_obj))))
    eps = 0.0050
    px = v("ADD", p0, v("SCALE", r_tan, eps))
    py = v("ADD", p0, v("SCALE", u_tan, eps))

    h0 = None
    if not use_image:
        # Clean 3D object-space organic 等高线 (true tangent gradient -> crisp glowing lines!)
        n_scale = m("MULTIPLY", scale, 1.45)
        def _height(pt, tag):
            return g.node("ShaderNodeTexNoise", tag, [
                ("Vector", v("SCALE", pt, n_scale)),
                ("Scale", 1.0), ("Detail", 1.8), ("Roughness", 0.38), ("Distortion", 0.30),
            ], noise_dimensions="3D").outputs["Fac"]

        h0 = _height(p0, "轮廓等高0")
        hx = _height(px, "轮廓等高X")
        hy = _height(py, "轮廓等高Y")

        dhx = m("DIVIDE", m("SUBTRACT", hx, h0), eps)
        dhy = m("DIVIDE", m("SUBTRACT", hy, h0), eps)
        g_mag = m("MAXIMUM", m("SQRT", m("ADD", m("MULTIPLY", dhx, dhx), m("MULTIPLY", dhy, dhy))), 0.22)

        bands = 11.5
        w_eff = m("MULTIPLY", g.node("ShaderNodeClamp", "粗细限幅",
                                     [(0, line_w_in), (1, 0.12), (2, 3.0)], clamp_type="MINMAX").outputs[0], 0.0062)
        inv_bg = m("DIVIDE", 1.0, m("MULTIPLY", bands, g_mag))
        w_soft = m("MULTIPLY", w_eff, 0.72)

        def _contour_mask(hv):
            ph = m("MULTIPLY", hv, bands)
            d_band = m("ABSOLUTE", m("SUBTRACT", m("FRACT", m("ADD", ph, 0.5)), 0.5))
            dist = m("MULTIPLY", d_band, inv_bg)
            sm = g.smoothstep01(m("DIVIDE", m("SUBTRACT", w_eff, dist), w_soft))
            maj = m("ADD", 0.60, m("MULTIPLY", 0.40, m("POWER", m("COSINE", m("MULTIPLY", hv, 4.0 * math.pi)), 2.0)))
            return m("MULTIPLY", sm, maj)

        pat = _contour_mask(h0)
        dmx = m("SUBTRACT", _contour_mask(hx), pat)
        dmy = m("SUBTRACT", _contour_mask(hy), pat)
    else:
        # Clean triplanar box-projected 贴图 in normalized object space (works on Cube, Torus, Suzanne, Text!)
        sep_n = g.node("ShaderNodeSeparateXYZ", "三向法线", [(0, n_obj)])
        wx = m("POWER", m("ABSOLUTE", sep_n.outputs["X"]), 4.0)
        wy = m("POWER", m("ABSOLUTE", sep_n.outputs["Y"]), 4.0)
        wz = m("POWER", m("ABSOLUTE", sep_n.outputs["Z"]), 4.0)
        wsum = m("MAXIMUM", m("ADD", m("ADD", wx, wy), wz), 1e-5)
        wx, wy, wz = m("DIVIDE", wx, wsum), m("DIVIDE", wy, wsum), m("DIVIDE", wz, wsum)
        uv_scale = m("MULTIPLY", scale, 0.55)

        def _triplanar_eval(pt, tag):
            sp = g.node("ShaderNodeSeparateXYZ", tag + "P", [(0, v("SCALE", pt, uv_scale))])
            sx, sy, sz = sp.outputs["X"], sp.outputs["Y"], sp.outputs["Z"]
            def _sample(u_in, v_in, ptag):
                uv = g.node("ShaderNodeCombineXYZ", tag + ptag, [
                    ("X", m("ADD", u_in, 0.5)), ("Y", m("ADD", v_in, 0.5)),
                ]).outputs["Vector"]
                tex = g.node("ShaderNodeTexImage", tag + ptag + "T", [("Vector", uv)],
                             image=surface_image, extension="REPEAT", interpolation="Linear")
                luma = v("DOT_PRODUCT", tex.outputs["Color"], (0.2126, 0.7152, 0.0722))
                return m("MULTIPLY", luma, tex.outputs["Alpha"])
            val = m("ADD", m("ADD", m("MULTIPLY", _sample(sy, sz, "YZ"), wx),
                                    m("MULTIPLY", _sample(sx, sz, "XZ"), wy)),
                           m("MULTIPLY", _sample(sx, sy, "XY"), wz))
            inv_c = g.clamp01(m("MULTIPLY", m("SUBTRACT", 0.98, val), 2.1))
            return m("ADD", m("MULTIPLY", val, m("SUBTRACT", 1.0, invert_in)), m("MULTIPLY", inv_c, invert_in))

        pat = _triplanar_eval(p0, "轮廓贴图0")
        dmx = m("SUBTRACT", _triplanar_eval(px, "轮廓贴图X"), pat)
        dmy = m("SUBTRACT", _triplanar_eval(py, "轮廓贴图Y"), pat)
        if is_laser:
            n_scale = m("MULTIPLY", scale, 1.45)
            h0 = g.node("ShaderNodeTexNoise", "轮廓镭射相位", [
                ("Vector", v("SCALE", p0, n_scale)),
                ("Scale", 1.0), ("Detail", 1.6), ("Roughness", 0.38), ("Distortion", 0.25),
            ], noise_dimensions="3D").outputs["Fac"]

    if is_laser:
        ndotv = g.clamp01(m("ABSOLUTE", v("DOT_PRODUCT", n_obj, d_obj)))
        view_drift = m("ADD", m("MULTIPLY", v("DOT_PRODUCT", n_obj, r_obj), 0.45),
                              m("MULTIPLY", v("DOT_PRODUCT", n_obj, u_obj), 0.35))
        film_p = m("FRACT", m("ADD", m("MULTIPLY", m("SUBTRACT", 1.0, ndotv), 1.85),
                              m("ADD", m("MULTIPLY", view_drift, 0.55), m("MULTIPLY", h0, 0.35))))
        active_col = g.ramp(film_p, [
            (0.00, (0.04, 0.92, 1.00)),
            (0.20, (0.52, 0.22, 1.00)),
            (0.40, (1.00, 0.14, 0.66)),
            (0.60, (1.00, 0.78, 0.12)),
            (0.80, (0.12, 1.00, 0.46)),
            (1.00, (0.04, 0.92, 1.00)),
        ], "轮廓镭射虹彩")
        base_gain = 0.58
    else:
        active_col = line_col
        base_gain = 0.28

    bump_cl = g.node("ShaderNodeClamp", "凹凸限幅", [(0, bump_in), (1, -1.0), (2, 1.0)], clamp_type="MINMAX").outputs[0]
    bevel = m("MULTIPLY", m("ADD", m("MULTIPLY", dmx, -0.68), m("MULTIPLY", dmy, 0.73)),
              m("MULTIPLY", bump_cl, 1.65))
    hi_edge = m("MAXIMUM", bevel, 0.0)
    sh_edge = m("MAXIMUM", m("MULTIPLY", bevel, -1.0), 0.0)

    hi_col = g.mix_vec(0.62, active_col, (1.0, 0.98, 1.0))
    sh_att = m("SUBTRACT", 1.0, m("MULTIPLY", g.clamp01(m("MULTIPLY", sh_edge, 1.35)), 0.75))

    gate = m("MULTIPLY", cover, m("MAXIMUM", strength, 0.0))
    ink_em = v("SCALE", active_col, m("MULTIPLY", m("MULTIPLY", pat, base_gain), sh_att))
    bev_em = v("SCALE", hi_col, m("MULTIPLY", hi_edge, 0.34))
    out_em = v("SCALE", v("ADD", ink_em, bev_em), gate)

    gate_cl = m("MINIMUM", gate, 1.0)
    shadow_mult = m("SUBTRACT", 1.0, m("MULTIPLY", m("MULTIPLY", g.clamp01(sh_edge), 0.55), gate_cl))

    g.node("NodeGroupOutput", "轮廓表面输出", [(0, out_em), (1, shadow_mult)])
    return tree


def build_outline_shader(g, style_id="SPLIT", scheme_mode="SPECTRAL", split_arcs=True, crystal=False,
                         surf_type="NONE", surface_image=None, use_smooth_attr=False, starfield_on=False,
                         nebula_image=None, crystal_images=(), crystal_flow=P.DEFAULT_CRYSTAL_FLOW):
    """Build a noise-free, scale-invariant silhouette black-hole shader (0.8.0):
    - Merge groups (use_smooth_attr=True) read exact analytic bh_smooth_n & bh_convex attributes.
    - User outline objects (use_smooth_attr=False) use noise-free Phong geo.Normal + geo.Pointiness
      (zero Bevel noise, zero modifiers on user mesh!) + outward-facing convexity gate to keep concave holes dark."""
    m, v = g.scalar, g.vector
    is_custom = (scheme_mode == "CUSTOM")
    has_surf = (surf_type in ("CONTOUR", "LASER") or (surf_type == "TEXTURE" and surface_image is not None))

    geo = g.node("ShaderNodeNewGeometry", "轮廓几何")
    lp = g.node("ShaderNodeLightPath", "轮廓光路")

    brightness = g.attribute(P.BRIGHT)
    thickness = g.attribute(P.RING_THICKNESS)
    clear = m("POWER", g.attribute(P.CLEAR), 3.0)
    char_local = m("MAXIMUM", g.attribute(P.OUTLINE_SIZE_ATTR), 1e-4)
    bbox_ctr = g.attribute(P.OUTLINE_CENTER_ATTR, "Vector")

    t_cl = g.node("ShaderNodeClamp", "厚度限幅", [(0, thickness), (1, 0.15), (2, 4.0)], clamp_type="MINMAX").outputs[0]
    i_w = v("NORMALIZE", geo.outputs["Incoming"])
    n_raw = v("NORMALIZE", geo.outputs["Normal"])

    # Normalized object-space coordinates (computed early so outward convexity gate reuses it!)
    local = g.transform(geo.outputs["Position"], "WORLD", "OBJECT")
    p_obj = v("SCALE", v("SUBTRACT", local, bbox_ctr), m("DIVIDE", 1.0, char_local))

    if use_smooth_attr:
        # Merge group: exact C-infinity analytic normal (bh_smooth_n) + analytic convexity (bh_convex)!
        sn_attr = g.node("ShaderNodeAttribute", "解析法线", attribute_name=P.SMOOTH_NORMAL_ATTR,
                         attribute_type="GEOMETRY").outputs["Vector"]
        sn_w = v("NORMALIZE", g.transform(sn_attr, "OBJECT", "WORLD", "NORMAL"))
        has_sn = m("GREATER_THAN", v("LENGTH", sn_attr), 0.01)
        n_use = v("NORMALIZE", g.mix_vec(has_sn, n_raw, sn_w))
        cv_attr = g.node("ShaderNodeAttribute", "解析凸度", attribute_name=P.CONVEX_ATTR,
                         attribute_type="GEOMETRY").outputs["Fac"]
        body_convex_gate = g.clamp01(cv_attr)
        ndotv = m("ABSOLUTE", v("DOT_PRODUCT", n_use, i_w))
        facing = g.clamp01(m("SUBTRACT", 1.0, ndotv))
        facing_pow = 1.32 if style_id == "THIN_EDGE" else (1.42 if style_id in ("LAYERED", "ACCRETION") else 1.48)
        rim_t = m("POWER", facing, facing_pow)
    else:
        # User outline object: 100% noise-free Phong normal + Pointiness for sharp convex Cube/Text edges!
        n_use = n_raw
        ndotv = m("ABSOLUTE", v("DOT_PRODUCT", n_use, i_w))
        facing = g.clamp01(m("SUBTRACT", 1.0, ndotv))
        facing_pow = 1.32 if style_id == "THIN_EDGE" else (1.42 if style_id in ("LAYERED", "ACCRETION") else 1.48)
        facing_sharp = m("POWER", facing, facing_pow)
        crease = g.smoothstep01(m("DIVIDE", m("SUBTRACT", geo.outputs["Pointiness"], 0.515), 0.055))
        rim_t = m("MAXIMUM", facing_sharp, m("MULTIPLY", crease, m("ADD", 0.22, m("MULTIPLY", 0.78, facing))))
        # Outward-facing convexity gate keeps concave inner holes (e.g. Torus inner hole) cleanly dark!
        n_obj_g = v("NORMALIZE", g.transform(n_raw, "WORLD", "OBJECT", "NORMAL"))
        rdot_b = v("DOT_PRODUCT", n_obj_g, v("NORMALIZE", p_obj))
        body_convex_gate = g.smoothstep01(m("DIVIDE", m("SUBTRACT", rdot_b, -0.18), 0.40))

    # Scale-invariant rim coordinate: rim_u = 0 right at the silhouette outline, 1 deep inside dark core
    span_base = {
        "SPLIT": 0.24,
        "MULTI_RING": 0.30,
        "ACCRETION": 0.34,
        "THIN_EDGE": 0.30,
        "CONCENTRIC": 0.32,
        "LAYERED": 0.38,
    }.get(style_id, 0.26)
    rim_span = m("MULTIPLY", span_base, m("POWER", t_cl, 0.65))
    rim_u = g.clamp01(m("DIVIDE", m("SUBTRACT", 1.0, rim_t), m("MAXIMUM", rim_span, 0.04)))

    # Silhouette-following colour flow around ANY shape (screen-space angle around object + normal)
    var_a_v = g.attribute(P.VAR_A_ATTR, "Vector")
    sep_va = g.node("ShaderNodeSeparateXYZ", "轮廓变化A", [(0, var_a_v)])
    hue_shift_spec, sat_scale_spec, arc_hue_phase = sep_va.outputs["X"], sep_va.outputs["Y"], sep_va.outputs["Z"]

    var_b_v = g.attribute(P.VAR_B_ATTR, "Vector")
    sep_vb = g.node("ShaderNodeSeparateXYZ", "轮廓变化B", [(0, var_b_v)])
    p1, p2, p3 = sep_vb.outputs["X"], sep_vb.outputs["Y"], sep_vb.outputs["Z"]

    var_c_v = g.attribute(P.VAR_C_ATTR, "Vector")
    var_d_v = g.attribute(P.VAR_D_ATTR, "Vector")
    sep_vd = g.node("ShaderNodeSeparateXYZ", "轮廓变化D", [(0, var_d_v)])
    lobe_ph, spread_mul, bright_mul = sep_vd.outputs["X"], sep_vd.outputs["Y"], sep_vd.outputs["Z"]
    var_e_v = g.attribute(P.VAR_E_ATTR, "Vector")
    sep_ve = g.node("ShaderNodeSeparateXYZ", "轮廓变化E", [(0, var_e_v)])
    p4, rim_ph2, extra_phase = sep_ve.outputs["X"], sep_ve.outputs["Y"], sep_ve.outputs["Z"]

    obj_info = g.node("ShaderNodeObjectInfo", "轮廓中心")
    rel_w = v("SUBTRACT", geo.outputs["Position"], obj_info.outputs["Location"])
    rel_cam = v("NORMALIZE", g.transform(rel_w, "WORLD", "CAMERA", "VECTOR"))
    n_cam = v("NORMALIZE", g.transform(n_use, "WORLD", "CAMERA", "VECTOR"))
    flow_vec = v("ADD", v("SCALE", rel_cam, 0.72), v("SCALE", n_cam, 0.28))
    sep_nc = g.node("ShaderNodeSeparateXYZ", "轮廓方位", [(0, flow_vec)])
    theta_f = m("ARCTAN2", sep_nc.outputs["X"], sep_nc.outputs["Y"])
    u_flow = m("FRACT", m("ADD", m("ADD", m("DIVIDE", theta_f, 2.0 * math.pi), 0.5), arc_hue_phase))

    main_col = g.attribute(P.MAIN_COL_ATTR, "Color") if is_custom else None
    glow_col = g.attribute(P.GLOW_COL_ATTR, "Color") if is_custom else None
    inner_col = g.attribute(P.INNER_COL_ATTR, "Color") if is_custom else None

    # Normalized object-space coordinates already computed above as p_obj

    if is_custom:
        depth = v("ADD", inner_col, (.08, .08, .08))
        vol_base = v("SCALE", inner_col, 0.022)
    else:
        depth = g.ramp(rim_t, [(0.0, (.46, .19, .31)), (0.7, (.55, .22, .42)), (1.0, (.84, .36, .78))], "轮廓酒紫透射")
        vol_base = g.ramp(rim_t, [(0.0, (.0035, .0009, .0022)), (0.75, (.012, .0024, .010)), (1.0, (.024, .0035, .028))], "轮廓暗核深度")

    # -----------------------------------------------------------------------
    # Style-specific silhouette emission (every preset has a distinct look!)
    # -----------------------------------------------------------------------
    if style_id == "THIN_EDGE":
        # 细边: one ultra-crisp razor edge, minimal inner spill, maximum dark void
        core_w = g.lobe(rim_u, 0.085, "细边炽芯")
        lip_w = g.lobe(m("SUBTRACT", rim_u, 0.125), 0.145, "细边贴光")
        if is_custom:
            c_col = hot_core_color(g, main_col, 0.62)
            l_col = glow_col
        else:
            c_col = (1.0, 0.96, 1.0)
            l_col = g.ramp(u_flow, [
                (0.00, (1.00, 0.16, 0.62)), (0.38, (0.58, 0.22, 1.00)),
                (0.68, (0.08, 0.88, 1.00)), (1.00, (1.00, 0.16, 0.62)),
            ], "细边光谱")
        rim_em = v("ADD", v("SCALE", c_col, m("MULTIPLY", 25.0, core_w)),
                          v("SCALE", l_col, m("MULTIPLY", 7.8, lip_w)))
        core_mask = core_w

    elif style_id == "MULTI_RING":
        # 多重细环: 3 distinct separated rim lines weaving around the silhouette (varied per seed!)
        w1 = m("ADD", 0.025, m("MULTIPLY", 0.016, m("SINE", m("ADD", m("MULTIPLY", theta_f, 2.0), lobe_ph))))
        w2 = m("ADD", m("ADD", 0.215, m("MULTIPLY", p1, 0.045)),
               m("MULTIPLY", 0.042, m("SINE", m("ADD", m("MULTIPLY", theta_f, 2.0), rim_ph2))))
        w3 = m("ADD", m("ADD", 0.425, m("MULTIPLY", p2, 0.055)),
               m("MULTIPLY", 0.050, m("COSINE", m("ADD", m("MULTIPLY", theta_f, 3.0), m("MULTIPLY", lobe_ph, -1.3)))))
        r1 = g.lobe(m("SUBTRACT", rim_u, w1), 0.034, "多重细环1")
        r2 = g.lobe(m("SUBTRACT", rim_u, w2), 0.030, "多重细环2")
        r3 = g.lobe(m("SUBTRACT", rim_u, w3), 0.026, "多重细环3")
        aura = g.ramp(rim_u, [(0.0, 1.0), (0.30, 0.55), (0.68, 0.15), (1.0, 0.0)], "多重环柔光")
        if is_custom:
            c1 = hot_core_color(g, main_col, 0.65)
            c2 = main_col
            c3 = g.mix_vec(0.45, main_col, glow_col)
            a_col = glow_col
        else:
            c1 = (0.82, 0.96, 1.00)
            c2 = (1.00, 0.24, 0.72)
            c3 = (0.20, 0.64, 1.00)
            a_col = (0.62, 0.16, 1.00)
        rim_em = v("SCALE", c1, m("MULTIPLY", 17.5, r1))
        rim_em = v("ADD", rim_em, v("SCALE", c2, m("MULTIPLY", 13.5, r2)))
        rim_em = v("ADD", rim_em, v("SCALE", c3, m("MULTIPLY", 9.8, r3)))
        rim_em = v("ADD", rim_em, v("SCALE", a_col, m("MULTIPLY", 3.6, aura)))
        core_mask = m("MAXIMUM", r1, m("MULTIPLY", r2, 0.6))

    elif style_id == "ACCRETION":
        # 吸积光带: crisp photon edge + clean dark moat + warm striated orbital plasma ribbon
        photon = g.lobe(m("SUBTRACT", rim_u, 0.022), 0.028, "轮廓光子内环")
        u_band = g.clamp01(m("DIVIDE", m("SUBTRACT", rim_u, 0.17), 0.72))
        drift = g.node("ShaderNodeTexNoise", "吸积流束", [
            ("Vector", v("ADD", v("SCALE", p_obj, 2.2), v("SCALE", var_c_v, 0.35))), ("Scale", 1.0), ("Detail", 1.5),
        ], noise_dimensions="3D").outputs["Fac"]
        stripes_a = m("ADD", 0.5, m("MULTIPLY", 0.5, m("SINE", m("ADD", m("MULTIPLY", u_band, 22.0), m("MULTIPLY", drift, 7.5)))))
        stripes_b = m("ADD", 0.5, m("MULTIPLY", 0.5, m("SINE", m("ADD", m("MULTIPLY", u_band, 44.0), m("MULTIPLY", drift, 12.0)))))
        ribbons = g.ramp(stripes_a, [(0.25, 0.0), (0.62, 0.55), (0.88, 1.0)], "吸积主丝")
        threads = g.ramp(stripes_b, [(0.52, 0.0), (0.78, 0.65), (0.94, 1.0)], "吸积亮丝")
        env = g.ramp(u_band, [(0.0, 0.0), (0.08, 0.85), (0.28, 1.0), (0.72, 0.45), (1.0, 0.0)], "吸积带包络")
        bed = g.ramp(u_band, [(0.0, 0.0), (0.14, 0.60), (0.45, 0.72), (0.85, 0.18), (1.0, 0.0)], "吸积底辉")
        if is_custom:
            p_col = hot_core_color(g, main_col, 0.72)
            hi_col = hot_core_color(g, main_col, 0.48)
            mid_col = main_col
            lo_col = glow_col
        else:
            p_col = (1.00, 0.94, 0.86)
            hi_col = (1.00, 0.84, 0.44)
            mid_col = (1.00, 0.46, 0.12)
            lo_col = (0.86, 0.18, 0.04)
        rim_em = v("SCALE", p_col, m("MULTIPLY", 16.5, photon))
        band_em = v("ADD", v("SCALE", hi_col, m("MULTIPLY", threads, 9.5)),
                           v("SCALE", mid_col, m("MULTIPLY", ribbons, 5.2)))
        rim_em = v("ADD", rim_em, v("SCALE", band_em, env))
        rim_em = v("ADD", rim_em, v("SCALE", lo_col, m("MULTIPLY", bed, 2.8)))
        core_mask = photon

    elif style_id == "CONCENTRIC":
        # 同心虹环: pale silvery rim + shimmering thin-film iridescent fringe + soft pale secondary ring
        c_edge = g.lobe(m("SUBTRACT", rim_u, 0.025), 0.036, "同心银白边")
        fringe = g.lobe(m("SUBTRACT", rim_u, 0.17), 0.115, "同心虹彩带")
        sec_r = g.lobe(m("SUBTRACT", rim_u, 0.48), 0.055, "同心次环")
        soft_h = g.ramp(rim_u, [(0.0, 0.85), (0.28, 0.42), (0.70, 0.12), (1.0, 0.0)], "同心柔雾")
        p_iris = m("FRACT", m("ADD", m("MULTIPLY", rim_u, 2.6), m("MULTIPLY", u_flow, 1.0)))
        if is_custom:
            e_col = hot_core_color(g, main_col, 0.74)
            f_col = g.mix_vec(m("ADD", 0.5, m("MULTIPLY", 0.5, m("SINE", m("MULTIPLY", p_iris, 2.0 * math.pi)))),
                              main_col, glow_col)
            s_col = g.mix_vec(0.45, main_col, (0.94, 0.96, 1.0))
        else:
            e_col = (0.96, 0.95, 0.92)
            f_col = g.ramp(p_iris, [
                (0.00, (0.58, 0.96, 1.00)),
                (0.26, (0.76, 0.68, 1.00)),
                (0.52, (1.00, 0.64, 0.82)),
                (0.76, (1.00, 0.88, 0.56)),
                (1.00, (0.58, 0.96, 1.00)),
            ], "同心薄膜虹彩")
            s_col = (0.86, 0.90, 0.98)
        rim_em = v("SCALE", e_col, m("MULTIPLY", 15.5, c_edge))
        rim_em = v("ADD", rim_em, v("SCALE", f_col, m("MULTIPLY", 6.8, fringe)))
        rim_em = v("ADD", rim_em, v("SCALE", s_col, m("ADD", m("MULTIPLY", 4.8, sec_r), m("MULTIPLY", 1.8, soft_h))))
        core_mask = c_edge

    elif style_id == "LAYERED":
        # 层叠光晕: wider lush multi-layer rim glow (blue-white -> pink -> deep crimson red) + brushed texture
        brush = g.node("ShaderNodeTexNoise", "层叠刷纹", [
            ("Vector", v("ADD", v("SCALE", p_obj, 2.8), v("SCALE", var_c_v, 0.35))), ("Scale", 1.0), ("Detail", 1.6),
        ], noise_dimensions="3D").outputs["Fac"]
        b_mod = m("ADD", 0.72, m("MULTIPLY", brush, 0.56))
        l_core = g.lobe(m("SUBTRACT", rim_u, 0.025), 0.055, "层叠蓝白芯")
        l_pink = g.lobe(m("SUBTRACT", rim_u, 0.22), 0.165, "层叠粉红中层")
        l_red = g.ramp(rim_u, [(0.0, 0.75), (0.28, 0.95), (0.62, 0.42), (0.92, 0.06), (1.0, 0.0)], "层叠深红外晕")
        if is_custom:
            c_hi = hot_core_color(g, main_col, 0.70)
            c_mid = main_col
            c_lo = glow_col
        else:
            c_hi = (0.84, 0.94, 1.00)
            c_mid = (1.00, 0.34, 0.62)
            c_lo = (0.92, 0.06, 0.14)
        rim_em = v("SCALE", c_hi, m("MULTIPLY", 16.5, l_core))
        rim_em = v("ADD", rim_em, v("SCALE", c_mid, m("MULTIPLY", m("MULTIPLY", 7.8, l_pink), b_mod)))
        rim_em = v("ADD", rim_em, v("SCALE", c_lo, m("MULTIPLY", m("MULTIPLY", 3.4, l_red), b_mod)))
        core_mask = l_core

    else:
        # SPLIT (分色光环 / 能源穹顶): vivid flowing spectral/custom rim + crisp core
        if is_custom:
            ang_p = m("MULTIPLY", u_flow, 2.0 * math.pi)
            w_f = m("ADD", 0.5, m("MULTIPLY", 0.5, m("SINE", ang_p)))
            rim_flow = g.mix_vec(w_f, main_col, glow_col)
            core_rgb = hot_core_color(g, main_col, 0.56)
            lip_rgb = rim_flow
            halo_rgb = glow_col
        else:
            rim_flow = g.ramp(u_flow, [
                (0.00, (1.00, 0.03, 0.48)),
                (0.18, (1.00, 0.28, 0.08)),
                (0.34, (0.58, 0.12, 1.00)),
                (0.52, (0.02, 0.88, 1.00)),
                (0.68, (0.14, 1.00, 0.62)),
                (0.84, (0.90, 0.06, 0.88)),
                (1.00, (1.00, 0.03, 0.48)),
            ], "轮廓流色")
            core_rgb = g.mix_vec(0.42, rim_flow, (1.0, 0.97, 1.0))
            lip_rgb = rim_flow
            halo_rgb = rim_flow

        core_w = g.lobe(rim_u, 0.055, "轮廓炽白芯")
        lip_w = g.lobe(m("SUBTRACT", rim_u, 0.11), 0.13, "轮廓高饱和边")
        halo_w = g.ramp(rim_u, [(0.0, 1.0), (0.24, 0.52), (0.58, 0.12), (0.88, 0.015), (1.0, 0.0)], "轮廓内晕")

        rim_em = v("SCALE", core_rgb, m("MULTIPLY", 18.5, core_w))
        rim_em = v("ADD", rim_em, v("SCALE", lip_rgb, m("MULTIPLY", 11.0, lip_w)))
        rim_em = v("ADD", rim_em, v("SCALE", halo_rgb, m("MULTIPLY", 3.4, halo_w)))
        if use_smooth_attr:
            # The merge shell supplies the sharp main ring. Leave only a little inner colour here.
            rim_em = v("SCALE", halo_rgb, m("MULTIPLY", 0.9, halo_w))
        core_mask = core_w

    # Optional 分色细弧 parallel flowing secondary arc along the outline (varied per seed!)
    if split_arcs:
        off_arc = m("ADD", m("MULTIPLY", 0.34, spread_mul),
                    m("MULTIPLY", 0.11, m("SINE", m("ADD", m("MULTIPLY", theta_f, 2.0), lobe_ph))))
        arc_lobe = g.lobe(m("SUBTRACT", rim_u, off_arc), 0.048, "轮廓分色细弧")
        p_prism = m("FRACT", m("ADD", u_flow, m("ADD", 0.24, extra_phase)))
        if is_custom:
            ap2 = m("MULTIPLY", p_prism, 2.0 * math.pi)
            arc_c = g.mix_vec(m("ADD", 0.5, m("MULTIPLY", 0.5, m("COSINE", ap2))),
                              g.mix_vec(0.45, glow_col, inner_col), hot_core_color(g, main_col, 0.5))
        else:
            arc_c = g.ramp(p_prism, [
                (0.00, (1.00, 0.02, 0.46)),
                (0.22, (0.54, 0.10, 1.00)),
                (0.46, (1.00, 0.30, 0.01)),
                (0.60, (0.68, 1.00, 0.02)),
                (0.76, (0.00, 0.94, 1.00)),
                (1.00, (1.00, 0.02, 0.46)),
            ], "轮廓虹彩细弧")
        rim_em = v("ADD", rim_em, v("SCALE", arc_c, m("MULTIPLY", m("MULTIPLY", 7.2, bright_mul), arc_lobe)))

    if not is_custom:
        rim_em = apply_spectral_hs(g, rim_em, hue_shift_spec, sat_scale_spec)

    # Clean scale-invariant object-space 晶体面 & 表面效果 (等高线 / 贴图 / 镭射)
    cryst_em = None
    relief_em = None
    trans_mod = None
    surf_em = None
    surf_sh = None
    if crystal or has_surf:
        n_obj = v("NORMALIZE", g.transform(n_raw, "WORLD", "OBJECT", "VECTOR"))
        cover_in = g.clamp01(m("SUBTRACT", 1.0, m("MULTIPLY", core_mask, 0.85)))

        if crystal:
            flat_crystal = crystal_flow == "STATIC_FLAT"
            relief_normal = v("NORMALIZE", g.transform(n_use, "WORLD", "OBJECT", "NORMAL"))
            growth = _crystal_growth(g, p_obj, relief_normal, var_c_v, crystal_flow)
            sample_coord = growth["采样坐标"]
            crystal_cover = m("MULTIPLY", cover_in, growth["晶体权重"])
            cryst_grp = None
            if not any(crystal_images) or (not flat_crystal and crystal_images[2] is None):
                cryst_inputs = [("物体坐标", sample_coord), ("物体法线", n_obj), ("遮罩", crystal_cover),
                                ("亮度", brightness), ("变化偏移", var_c_v)]
                if is_custom:
                    cryst_inputs += [("主色", main_col), ("辉光色", glow_col), ("内部色", inner_col)]
                cryst_grp = g.node("ShaderNodeGroup", "轮廓晶体面", cryst_inputs,
                                   node_tree=shared_outline_crystal_group(scheme_mode)).outputs
            procedural_height = cryst_grp["晶棱高度"] if cryst_grp is not None else 0.0
            relief = _crystal_relief(g, relief_normal, procedural_height, crystal_cover,
                                     main_col if is_custom else (.50, .25, .64), crystal_images, growth, flat=flat_crystal)
            if not isinstance(relief, tuple):
                relief_em = _gated_emission(g, relief, crystal_cover, "轮廓晶体隆起光")
            if not any(crystal_images):
                cryst_em = cryst_grp["晶面发光"]
                trans_mod = cryst_grp["透射调制"]

        if has_surf:
            cam_up_w = v("NORMALIZE", g.transform((0, 1, 0), "CAMERA", "WORLD", "VECTOR"))
            cam_rt_w = v("NORMALIZE", g.transform((1, 0, 0), "CAMERA", "WORLD", "VECTOR"))
            raw_r = v("CROSS_PRODUCT", cam_up_w, i_w)
            fb_r = v("CROSS_PRODUCT", cam_rt_w, i_w)
            ray_right = v("NORMALIZE", g.mix_vec(m("LESS_THAN", v("LENGTH", raw_r), 1e-3), raw_r, fb_r))
            ray_up = v("NORMALIZE", v("CROSS_PRODUCT", i_w, ray_right))
            r_obj = v("NORMALIZE", g.transform(ray_right, "WORLD", "OBJECT", "VECTOR"))
            u_obj = v("NORMALIZE", g.transform(ray_up, "WORLD", "OBJECT", "VECTOR"))
            d_obj = v("NORMALIZE", g.transform(i_w, "WORLD", "OBJECT", "VECTOR"))
            surf_cover = cover_in
            if crystal and crystal_flow == "WATER":
                surf_cover = m("SUBTRACT", cover_in, m("MULTIPLY", crystal_cover, WATER_SURFACE_DIM))
            surf_grp = g.node("ShaderNodeGroup", "轮廓表面效果", [
                ("物体坐标", p_obj), ("物体法线", n_obj),
                ("右向物体", r_obj), ("上向物体", u_obj), ("视线物体", d_obj),
                ("遮罩", surf_cover),
                ("强度", g.attribute(P.SURF_STRENGTH_ATTR)),
                ("线条颜色", g.attribute(P.SURF_COLOR_ATTR, "Color")),
                ("线条粗细", g.attribute(P.SURF_WIDTH_ATTR)),
                ("大小", g.attribute(P.SURF_SCALE_ATTR)),
                ("凹凸", g.attribute(P.SURF_BUMP_ATTR)),
                ("反相", g.attribute(P.SURF_INVERT_ATTR)),
                ("变化偏移", var_c_v),
            ], node_tree=shared_outline_surface_fx_group(surf_type, surface_image))
            surf_em = surf_grp.outputs["表面发光"]
            surf_sh = surf_grp.outputs["暗部压深"]

    if trans_mod is not None and surf_sh is not None:
        depth = v("SCALE", depth, m("MULTIPLY", trans_mod, surf_sh))
    elif trans_mod is not None:
        depth = v("SCALE", depth, trans_mod)
    elif surf_sh is not None:
        depth = v("SCALE", depth, surf_sh)
    depth = g.mix_vec(clear, depth, (1.0, 1.0, 1.0))

    tint = v("SCALE", depth, clear)
    body_trans = g.shader("BsdfTransparent", "轮廓透射", tint)

    vol_em = v("SCALE", vol_base, surf_sh) if surf_sh is not None else vol_base
    interior_em = v("SCALE", vol_em, m("SUBTRACT", 1.0, clear))
    if starfield_on:
        n_obj_sf = v("NORMALIZE", g.transform(n_raw, "WORLD", "OBJECT", "VECTOR"))
        core_stars = outline_core_starfield(
            g, p_obj, n_obj_sf, i_w, var_c_v, p1, p2, p3, extra_phase, lobe_ph, rim_u,
            g.attribute(P.STARFIELD_ATTR), nebula_image=nebula_image,
            style_id=style_id, is_custom=is_custom,
        )
        interior_em = v("ADD", interior_em, core_stars)
    if cryst_em is not None:
        interior_em = v("ADD", interior_em, cryst_em)
    if surf_em is not None:
        interior_em = v("ADD", interior_em, surf_em)

    total_em_col = v("ADD", v("SCALE", rim_em, m("MULTIPLY", brightness, body_convex_gate)), interior_em)
    em_sh = g.shader("Emission", "轮廓黑洞发光", total_em_col, 1.0)
    if relief_em is not None:
        em_sh = g.shader("AddShader", "轮廓发光与晶体隆起", em_sh, relief_em)
    if not use_smooth_attr:
        p_cam = g.transform(p_obj, "OBJECT", "CAMERA", "VECTOR")
        coords = g.node("ShaderNodeSeparateXYZ", "轮廓星点坐标", [(0, p_cam)]).outputs
        rim_stars = m("ADD", 0.065, m("MULTIPLY", 0.85, g.smootherstep_inv(rim_u, 0.10, 0.55)))
        stars = _star_points_shader(g, coords["X"], coords["Y"], var_c_v, rim_stars)
        em_sh = g.shader("AddShader", "轮廓与星点", em_sh, stars)
    front_sh = g.shader("AddShader", "轮廓本体叠加", body_trans, em_sh)

    # Backfaces and secondary occluded interior faces pass straight through cleanly (concave/thin safe!)
    # Threshold 1.5 allows 1 transparent bounce through the outer halo shell before hitting the dark core!
    trans_clear = g.shader("BsdfTransparent", "轮廓背面透过")
    sec_hit = m("GREATER_THAN", lp.outputs["Transparent Depth"], 1.5)
    skip = m("MAXIMUM", geo.outputs["Backfacing"], sec_hit)
    return g.shader("MixShader", "只绘可见正面", skip, front_sh, trans_clear)


def shared_outline_material(style_id="SPLIT", scheme_mode="SPECTRAL", split_arcs=True, crystal=False,
                            surf_type="NONE", surface_image=None, use_smooth_attr=False, starfield_on=False,
                            nebula_image=None, crystal_images=(), crystal_flow=P.DEFAULT_CRYSTAL_FLOW, preview=False):
    """Return cached lean outline-mode black-hole material for arbitrary meshes/text/merge groups."""
    eff_arcs = bool(split_arcs)
    eff_cryst = bool(crystal)
    eff_surf = surf_type if (surf_type in ("CONTOUR", "LASER") or (surf_type == "TEXTURE" and surface_image is not None)) else "NONE"
    img_key = surface_image.name if (surface_image is not None and eff_surf in ("TEXTURE", "LASER")) else ""
    eff_sm = bool(use_smooth_attr)
    eff_stars = bool(starfield_on)
    neb_img = resolve_nebula_image(nebula_image) if eff_stars else None

    key_str = "|".join([
        "OUTLINE",
        style_id,
        scheme_mode,
        "A1" if eff_arcs else "A0",
        "C1" if eff_cryst else "C0",
        "SM1" if eff_sm else "SM0",
        eff_surf, img_key, MATERIAL_REVISION, _crystal_image_key(crystal_images) if eff_cryst else "",
    ])
    if eff_cryst:
        key_str += f"|{CRYSTAL_MATERIAL_REVISION}|{crystal_flow}"
    if preview:
        key_str += "|VIEWPORT0817"
    if eff_stars:
        key_str += f"|STARS084|NEB:{neb_img.name}"
    if eff_sm:
        key_str += "|MERGE0810" if style_id == "SPLIT" else "|MERGE089"
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_KEY_TAG) == key_str:
            if surface_image is not None and eff_surf in ("TEXTURE", "LASER"):
                shared_outline_surface_fx_group(eff_surf, surface_image)
            if neb_img is not None:
                _set_nebula_image_in_tree(mat.node_tree, neb_img)
            return mat

    style_label = P.STYLE_LABELS.get(style_id, style_id)
    flags = []
    if scheme_mode == "CUSTOM":
        flags.append("自选")
    if eff_arcs:
        flags.append("细弧")
    if eff_sm:
        flags.append("解析")
    if eff_stars:
        flags.append("星空")
    if eff_cryst:
        flags.append("晶面")
    if eff_surf != "NONE":
        flags.append(eff_surf)
    suffix = ("·" + "+".join(flags)) if flags else ""
    version = "0.8.7"
    label = f"黑洞 · 轮廓 · {style_label}{suffix} {version}" + (" · 轻量视口" if preview else "")

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    tree.interface.new_socket(name="表面", in_out="OUTPUT", socket_type="NodeSocketShader")
    g = Graph(tree)
    g.node("NodeGroupOutput", "表面", [(0, build_outline_shader(
        g, style_id=style_id, scheme_mode=scheme_mode, split_arcs=eff_arcs, crystal=eff_cryst,
        surf_type=eff_surf, surface_image=surface_image, use_smooth_attr=eff_sm, starfield_on=eff_stars,
        nebula_image=neb_img, crystal_images=crystal_images, crystal_flow=crystal_flow,
    ))])

    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "outline"
    mat[P.MATERIAL_STYLE_TAG] = style_id
    mat[P.MATERIAL_KEY_TAG] = key_str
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


# ---------------------------------------------------------------------------
# Arbitrary-mesh Outline Mode Outer Halo Shell Shader (0.8.0):
# Renders outer glow, 分色细弧, 多重细环, 吸积光带, 同心虹环, 层叠光晕
# OUTSIDE the object's silhouette on a low-poly Minkowski-SDF halo shell,
# reusing the sphere style builders & shared_split_arcs_group!
# ---------------------------------------------------------------------------

def merge_distance(g, count, position, ray=None, projected_only=False):
    """LSE field in visible-radius units, sampled near its minimum along the
    current ray for surface effects and directly in 3D for fog.
    """
    m, v = g.scalar, g.vector
    radius = m("MAXIMUM", g.attribute(P.OUTLINE_SIZE_ATTR), 0.02)
    inv_r = m("DIVIDE", 1.0, radius)
    softness = m("MAXIMUM", m("ADD", 0.04, m("MULTIPLY", g.attribute(P.MERGE_BLEND), 0.58)),
                 m("MULTIPLY", 0.01, inv_r))
    inv_neg_s = m("DIVIDE", -1.0, softness)

    def member(index):
        center = g.attribute(f"{P.MERGE_FIELD}_c{index}", "Vector")
        member_r = g.attribute(f"{P.MERGE_FIELD}_r{index}")
        return center, member_r

    def weight(length, member_r):
        d = m("MULTIPLY", m("SUBTRACT", length, member_r), inv_r)
        exponent = m("MINIMUM", m("MAXIMUM", m("MULTIPLY", d, inv_neg_s), -60.0), 60.0)
        return m("EXPONENT", exponent)

    if ray is not None:
        # A weighted tangent plane is exact for a side view with coplanar
        # centres; resampling the 3D field avoids summing circles at different depths.
        depth_sum, weights, best_depth, best_weight = 0.0, 0.0, 0.0, 0.0
        for index in range(count):
            center, member_r = member(index)
            delta = v("SUBTRACT", center, position)
            depth = v("DOT_PRODUCT", delta, ray)
            projected = v("SUBTRACT", delta, v("SCALE", ray, depth))
            w = weight(v("LENGTH", projected), member_r)
            weights = m("ADD", weights, w)
            if not projected_only:
                depth_sum = m("ADD", depth_sum, m("MULTIPLY", depth, w))
                closer = m("GREATER_THAN", w, best_weight)
                best_depth = m("ADD", best_depth, m("MULTIPLY", closer, m("SUBTRACT", depth, best_depth)))
                best_weight = m("MAXIMUM", best_weight, w)
        if projected_only:
            return m("MULTIPLY", m("MULTIPLY", -1.0, softness),
                     m("LOGARITHM", m("MAXIMUM", weights, 1e-26), math.e))
        depth = m("DIVIDE", depth_sum, m("MAXIMUM", weights, 1e-26))
        shift = m("SUBTRACT", depth, best_depth)
        # A view down the line of members can have separate minima along one
        # ray. Keep the local tangent sample when the weighted plane strays.
        depth = m("ADD", best_depth, m("MULTIPLY", shift, g.smootherstep_inv(
            m("MULTIPLY", m("ABSOLUTE", shift), inv_r), 0.45, 0.95)))
        position = v("ADD", position, v("SCALE", ray, depth))

    weights, grad = 0.0, (0.0, 0.0, 0.0)
    for index in range(count):
        center, member_r = member(index)
        delta = v("SUBTRACT", position, center)
        length = v("LENGTH", delta)
        w = weight(length, member_r)
        weights = m("ADD", weights, w)
        if ray is not None:
            grad = v("ADD", grad, v("SCALE", delta, m("DIVIDE", w, m("MAXIMUM", length, 1e-5))))
    safe_weight = m("MAXIMUM", weights, 1e-26)
    distance = m("MULTIPLY", m("MULTIPLY", -1.0, softness), m("LOGARITHM", safe_weight, math.e))
    if ray is None:
        return distance
    transverse = v("SUBTRACT", grad, v("SCALE", ray, v("DOT_PRODUCT", grad, ray)))
    slope = m("DIVIDE", v("LENGTH", transverse), safe_weight)
    return m("DIVIDE", distance, m("MAXIMUM", slope, 0.65))


def build_outline_halo_shader(g, style_id="SPLIT", scheme_mode="SPECTRAL",
                              split_arcs=True, arc_gap_on=False, gravity_on=False, rainbow_on=False,
                              filament_on=False, merge_count=0, preview=False):
    """Additive transparent emission (plus optional gentle gravity refraction) on the outer halo shell."""
    m, v = g.scalar, g.vector
    is_custom = (scheme_mode == "CUSTOM")
    merge_split = bool(merge_count) and style_id == "SPLIT"

    geo = g.node("ShaderNodeNewGeometry", "外壳几何")
    lp = g.node("ShaderNodeLightPath", "外壳光路")
    obj_info = g.node("ShaderNodeObjectInfo", "外壳中心")

    i_w = v("NORMALIZE", geo.outputs["Incoming"])
    n_raw_w = v("NORMALIZE", geo.outputs["Normal"])

    # 0.8.0: Read smoothed / analytic normal attribute (bh_smooth_n) & convexity mask (bh_convex)!
    # Fallback to raw mesh normal if attribute is ever absent.
    sn_attr = g.node("ShaderNodeAttribute", "外壳平滑法线", attribute_name=P.SMOOTH_NORMAL_ATTR,
                     attribute_type="GEOMETRY").outputs["Vector"]
    sn_w = v("NORMALIZE", g.transform(sn_attr, "OBJECT", "WORLD", "NORMAL"))
    has_sn = m("GREATER_THAN", v("LENGTH", sn_attr), 0.01)
    n_w = v("NORMALIZE", g.mix_vec(has_sn, n_raw_w, sn_w))

    cv_attr = g.node("ShaderNodeAttribute", "外壳凸度", attribute_name=P.CONVEX_ATTR,
                     attribute_type="GEOMETRY").outputs["Fac"]
    # If bh_smooth_n is present, bh_convex is also present; otherwise default 1.0
    convex_gate = m("ADD", m("SUBTRACT", 1.0, has_sn), m("MULTIPLY", has_sn, g.clamp01(cv_attr)))

    ndotv = g.clamp01(m("ABSOLUTE", v("DOT_PRODUCT", n_w, i_w)))
    sin_t = m("SQRT", m("MAXIMUM", m("SUBTRACT", 1.0, m("MULTIPLY", ndotv, ndotv)), 0.0))

    # Map sin_t (0 at core face -> 1 at outer halo silhouette) to sphere-compatible impact parameter b_eff!
    # Wide styles (LAYERED / CONCENTRIC) expand further outward (1.0 .. 2.08); tight styles (1.0 .. 1.62).
    if style_id in ("LAYERED", "CONCENTRIC"):
        sin_lo = 0.42
        b_span = 1.06
        in_lo, in_w = 0.16, 0.20
    elif style_id == "ACCRETION":
        sin_lo = 0.48
        b_span = 0.68
        in_lo, in_w = 0.20, 0.20
    elif style_id == "MULTI_RING":
        sin_lo = 0.48
        b_span = 0.60
        in_lo, in_w = 0.20, 0.20
    else:
        sin_lo = 0.60
        b_span = 0.52
        in_lo, in_w = 0.52, 0.16

    if merge_count:
        distance = merge_distance(g, merge_count, geo.outputs["Position"], i_w, projected_only=preview)
        b_eff = m("ADD", 1.0, distance)
        inner_fade = 0.008 if merge_split else 0.024
        in_gate = g.smoothstep01(distance, -0.004, inner_fade)
        scale = m("MAXIMUM", 1.0, g.attribute(P.FILAMENT_REACH_ATTR)) if filament_on else 1.0
        out_gate = g.smootherstep_inv(m("DIVIDE", distance, scale), b_span * 1.12, b_span * 1.50)
        shell_gate = m("MULTIPLY", in_gate, out_gate)
    else:
        u_out = g.clamp01(m("DIVIDE", m("SUBTRACT", sin_t, sin_lo), 1.0 - sin_lo))
        b_eff = m("ADD", 1.0, m("MULTIPLY", u_out, b_span))
        in_gate = g.smoothstep01(m("DIVIDE", m("SUBTRACT", sin_t, in_lo), in_w))
        out_gate = g.smoothstep01(m("DIVIDE", m("SUBTRACT", 1.0, sin_t), 0.050))
        shell_gate = m("MULTIPLY", m("MULTIPLY", in_gate, out_gate), convex_gate)

    # Normalized object-space center & steady picture-space orthonormal frame around the silhouette
    char_local = m("MAXIMUM", g.attribute(P.OUTLINE_SIZE_ATTR), 1e-4)
    bbox_ctr = g.attribute(P.OUTLINE_CENTER_ATTR, "Vector")
    world_ctr = g.transform(bbox_ctr, "OBJECT", "WORLD", "POINT")
    rel_w = v("SUBTRACT", geo.outputs["Position"], world_ctr)
    if merge_count:
        # Compress the long axis of the projected group before measuring phase.
        # The phase winds once around the group and never switches member angles.
        rel_plane = v("MULTIPLY", g.transform(rel_w, "WORLD", "CAMERA", "VECTOR"), (1.0, 1.0, 0.0))
        span_plane = v("MULTIPLY", g.transform(g.attribute(P.MERGE_SPAN, "Vector"),
                                             "WORLD", "CAMERA", "VECTOR"), (1.0, 1.0, 0.0))
        axis = v("NORMALIZE", span_plane)
        stretch = m("DIVIDE", v("LENGTH", span_plane),
                    m("ADD", char_local, v("LENGTH", span_plane)))
        dir_cam = v("SUBTRACT", rel_plane, v("SCALE", axis, m("MULTIPLY", stretch,
                                                           v("DOT_PRODUCT", rel_plane, axis))))
    else:
        rel_cam = v("NORMALIZE", g.transform(rel_w, "WORLD", "CAMERA", "VECTOR"))
        n_cam = v("NORMALIZE", g.transform(n_w, "WORLD", "CAMERA", "VECTOR"))
        dir_cam = v("NORMALIZE", v("ADD", v("SCALE", rel_cam, 0.80), v("SCALE", n_cam, 0.20)))
    sep_dc = g.node("ShaderNodeSeparateXYZ", "外壳方位", [(0, dir_cam)])
    rx, ry = sep_dc.outputs["X"], sep_dc.outputs["Y"]
    rlen = m("MAXIMUM", m("SQRT", m("ADD", m("MULTIPLY", rx, rx), m("MULTIPLY", ry, ry))), 1e-5)
    ux, uy = m("DIVIDE", rx, rlen), m("DIVIDE", ry, rlen)

    phi = m("MULTIPLY", g.attribute(P.RING_ANGLE), math.pi / 180.0)
    tx, ty = m("SINE", phi), m("COSINE", phi)
    align = m("ADD", m("MULTIPLY", ux, tx), m("MULTIPLY", uy, ty))
    cross = m("SUBTRACT", m("MULTIPLY", ux, ty), m("MULTIPLY", uy, tx))
    theta_rel = m("ARCTAN2", cross, align)

    # Normalized object-space direction for 4D orbital noise in ACCRETION / LAYERED
    local = g.transform(geo.outputs["Position"], "WORLD", "OBJECT")
    radial_dir = (v("NORMALIZE", dir_cam) if merge_count else
                  v("NORMALIZE", v("SCALE", v("SUBTRACT", local, bbox_ctr), m("DIVIDE", 1.0, char_local))))

    main_col = g.attribute(P.MAIN_COL_ATTR, "Color") if is_custom else None
    glow_col = g.attribute(P.GLOW_COL_ATTR, "Color") if is_custom else None
    inner_col = g.attribute(P.INNER_COL_ATTR, "Color") if is_custom else None
    thickness = g.attribute(P.RING_THICKNESS)
    brightness = g.attribute(P.BRIGHT)

    # Unpack deterministic 0.7.6 variation attributes
    var_a_v = g.attribute(P.VAR_A_ATTR, "Vector")
    sep_va = g.node("ShaderNodeSeparateXYZ", "外壳变化A", [(0, var_a_v)])
    hue_shift_spec, sat_scale_spec, arc_hue_phase = sep_va.outputs["X"], sep_va.outputs["Y"], sep_va.outputs["Z"]

    var_b_v = g.attribute(P.VAR_B_ATTR, "Vector")
    sep_vb = g.node("ShaderNodeSeparateXYZ", "外壳变化B", [(0, var_b_v)])
    p1, p2, p3 = sep_vb.outputs["X"], sep_vb.outputs["Y"], sep_vb.outputs["Z"]

    var_c_v = g.attribute(P.VAR_C_ATTR, "Vector")
    var_d_v = g.attribute(P.VAR_D_ATTR, "Vector")
    sep_vd = g.node("ShaderNodeSeparateXYZ", "外壳变化D", [(0, var_d_v)])
    lobe_ph, spread_mul, bright_mul = sep_vd.outputs["X"], sep_vd.outputs["Y"], sep_vd.outputs["Z"]
    var_e_v = g.attribute(P.VAR_E_ATTR, "Vector")
    sep_ve = g.node("ShaderNodeSeparateXYZ", "外壳变化E", [(0, var_e_v)])
    p4, rim_ph2, extra_phase = sep_ve.outputs["X"], sep_ve.outputs["Y"], sep_ve.outputs["Z"]

    is_energy_dome_spec = (style_id == "SPLIT" and not is_custom)
    eff_rb_layer = bool(rainbow_on) and not is_energy_dome_spec
    rb_str = g.attribute(P.RAINBOW_RIM_ATTR) if (eff_rb_layer or (is_energy_dome_spec and split_arcs)) else None
    u_rb = (m("FRACT", m("ADD", m("ADD", m("DIVIDE", m("ARCTAN2", ux, uy), 2.0 * math.pi), 0.5), arc_hue_phase))
            if eff_rb_layer else None)

    ctx = dict(
        geo=geo, b=b_eff, closest=radial_dir, radial_dir=radial_dir,
        ux=ux, uy=uy, align=align, cross=cross, thickness=thickness,
        is_custom=is_custom, main_col=main_col, glow_col=glow_col, inner_col=inner_col,
        ray_right=None, ray_up=None,
        arc_hue_phase=arc_hue_phase, hue_shift_spec=hue_shift_spec, p1=p1, p2=p2, p3=p3, p4=p4,
        var_c=var_c_v, lobe_ph=lobe_ph, spread_mul=spread_mul, bright_mul=bright_mul,
        rim_ph2=rim_ph2, extra_phase=extra_phase,
        rainbow_on=eff_rb_layer, rainbow_str=rb_str, u_rb=u_rb,
    )

    if filament_on:
        ctx["filament_strength"] = g.attribute(P.FILAMENT_ATTR)
        ctx["filament_reach"] = g.attribute(P.FILAMENT_REACH_ATTR)
        ctx["filament_height"] = distance if merge_count else ndotv
    if style_id == "THIN_EDGE" and (filament_on or merge_count):
        # Thin-edge outline draws its rim and optional arcs on the core.
        em_col = None
        base_r = 1.02
    elif style_id == "LAYERED":
        res = style_layered(g, ctx)
        em_col = res["emission"]
        base_r = 1.02
    elif style_id == "ACCRETION":
        res = style_accretion(g, ctx)
        em_col = res["emission"]
        base_r = 1.02
    elif style_id == "CONCENTRIC":
        res = style_concentric(g, ctx)
        em_col = res["emission"]
        base_r = 1.02
    elif style_id == "MULTI_RING":
        # 3-4 distinct glowing rings shaped by the object, tilted & offset relative to each other!
        t = m("MAXIMUM", thickness, 0.20)
        t_off = m("MINIMUM", t, 1.8)
        if is_custom:
            c_hot = hot_core_color(g, main_col, 0.34 if merge_count else 0.62)
            c0 = g.mix_vec(0.35, c_hot, (0.68, 0.96, 1.0))
            a_col = glow_col
        else:
            c_hot = None
            c0 = (0.78, 0.96, 1.0)
            a_col = (0.72, 0.20, 1.0)

        hoop_specs = [
            ("轮廓细环1", 1.07, 0.048,  0.35, 0.011, 14.5, (1.0, .82, .96), (1.0, .08, .56), p1, lobe_ph),
            ("轮廓细环2", 1.18, 0.068, -0.85, 0.010, 13.0, (.78, .92, 1.0), (.18, .48, 1.0), p2, rim_ph2),
            ("轮廓细环3", 1.30, 0.082,  1.40, 0.009, 10.5, (.92, 1.0, .88), (.10, .92, .68), p3, m("MULTIPLY", lobe_ph, -1.3)),
        ]
        em_col = None
        for idx_h, (hlbl, r_base, wob_amp, ph0, wb, eng, sp_c, sp_g, pv, vph) in enumerate(hoop_specs):
            # Tilted / offset distance along the silhouette contour -> genuinely 3D-tilted rings following the shape!
            r_target = m("ADD", m("ADD", r_base, m("MULTIPLY", pv, 0.045)),
                         m("MULTIPLY", m("MULTIPLY", wob_amp, t_off),
                           m("SINE", m("ADD", m("ADD", m("MULTIPLY", theta_rel, 2.0), ph0), vph))))
            d_h = m("DIVIDE", m("SUBTRACT", b_eff, r_target), t)
            cl = g.lobe(d_h, wb * (0.72 if merge_count else 1.0), hlbl + "芯")
            gl = g.lobe(d_h, wb * (2.8 if merge_count else 4.2), hlbl + "晕")
            cc = (g.mix_vec(0.18 + idx_h * 0.15, c_hot, glow_col) if merge_count and is_custom
                  else c_hot if is_custom else sp_c)
            gc = glow_col if is_custom else sp_g
            if merge_count:
                eng *= 0.58 if idx_h == 0 else 0.42
            he = v("ADD", v("SCALE", cc, m("MULTIPLY", eng, cl)),
                          v("SCALE", gc, m("MULTIPLY", eng * 0.34, gl)))
            if eff_rb_layer and idx_h in (0, 2):
                u_h = m("FRACT", m("ADD", u_rb, idx_h * 0.34))
                he = v("ADD", he, _eval_rainbow_fringe(g, d_h, u_h, m("MULTIPLY", rb_str, 1.95), 1.55, hlbl + "彩边"))
            em_col = he if em_col is None else v("ADD", em_col, he)
        aura = g.ramp_range(b_eff, 1.00, 1.56, [(1.00, 0.95), (1.16, 0.58), (1.36, 0.18), (1.56, 0.0)], "轮廓多环柔光")
        em_col = v("ADD", em_col, v("SCALE", a_col, m("MULTIPLY", aura, 1.0 if merge_count else 3.2)))
        base_r = 1.05
    elif merge_split:
        base_r = 1.008
        t = m("MAXIMUM", thickness, 0.05)
        radial = m("DIVIDE", m("MULTIPLY", m("SUBTRACT", b_eff, base_r), P.VISIBLE), t)
        em_col = split_rim_emission(g, ctx, radial)
    else:
        # SPLIT (能源穹顶 / 分色光环): vivid magenta/spectral main outer glow hugging silhouette
        t = m("MAXIMUM", thickness, 0.15)
        rad_s = m("DIVIDE", m("SUBTRACT", b_eff, 1.12), t)
        core_w = g.lobe(rad_s, 0.032, "外壳主芯")
        lip_w = g.lobe(m("SUBTRACT", rad_s, 0.025), 0.068, "外壳品红边")
        out_d = m("MAXIMUM", rad_s, m("MULTIPLY", rad_s, -4.5))
        halo_w = g.ramp(m("DIVIDE", out_d, 0.24), [(0.0, 1.0), (0.28, 0.52), (0.64, 0.14), (1.0, 0.0)], "外壳柔晕")
        if is_custom:
            c_core = hot_core_color(g, main_col, 0.62)
            c_lip = main_col
            c_halo = glow_col
        else:
            u_rim = m("FRACT", m("ADD", m("ADD", m("DIVIDE", m("ARCTAN2", ux, uy), 2.0 * math.pi), 0.5), arc_hue_phase))
            rim_drift = g.ramp(u_rim, [
                (0.00, (1.00, 0.015, 0.44)), (0.24, (1.00, 0.012, 0.40)),
                (0.42, (1.00, 0.10, 0.62)), (0.56, (0.58, 0.10, 1.00)),
                (0.75, (0.04, 0.78, 1.00)), (0.88, (0.86, 0.04, 0.74)),
                (1.00, (1.00, 0.015, 0.44)),
            ], "外壳流色")
            c_core = g.mix_vec(0.65, rim_drift, (1.0, 0.96, 1.0))
            c_lip = rim_drift
            c_halo = g.mix_vec(0.35, rim_drift, (1.00, 0.012, 0.44))
        em_col = v("SCALE", c_core, m("MULTIPLY", 15.0, core_w))
        em_col = v("ADD", em_col, v("SCALE", c_lip, m("MULTIPLY", 9.5, lip_w)))
        em_col = v("ADD", em_col, v("SCALE", c_halo, m("MULTIPLY", 5.2, halo_w)))
        base_r = 1.12

    if eff_rb_layer and style_id not in ("MULTI_RING", "ACCRETION", "CONCENTRIC"):
        d_rb = m("DIVIDE", m("SUBTRACT", b_eff, float(base_r)), m("MAXIMUM", thickness, 0.15))
        em_col = v("ADD", em_col, _eval_rainbow_fringe(g, d_rb, u_rb, rb_str, 1.15, "外壳主彩边"))

    # Optional 分色细弧 (exact shared_split_arcs_group; reused in SPECTRAL mode for 彩边强度!)
    split_arc_em = None
    if split_arcs or eff_rb_layer:
        sx_w = v("LENGTH", g.transform((1.0, 0.0, 0.0), "OBJECT", "WORLD", "VECTOR"))
        obj_r_w = m("MAXIMUM", m("MULTIPLY", char_local, sx_w), 1e-4)
        px_w = m("DIVIDE", m("MULTIPLY", lp.outputs["Ray Length"], 0.00145 * P.VISIBLE), obj_r_w)
        if split_arcs:
            arc_inputs = [
                ("b", b_eff), ("基半径", float(base_r)), ("ux", ux), ("uy", uy),
                ("align", align), ("cross", cross), ("像素宽", px_w), ("厚度", thickness),
                ("色相偏", arc_hue_phase), ("变化D", var_d_v), ("变化E", var_e_v),
            ]
            if arc_gap_on:
                arc_inputs += [
                    ("断口长度", g.attribute(P.ARC_GAP_LEN_ATTR)),
                    ("断口位置", g.attribute(P.ARC_GAP_POS_ATTR)),
                ]
            if is_custom:
                arc_inputs += [("主色", main_col), ("辉光色", glow_col), ("内部色", inner_col)]
            arcs_grp = g.node("ShaderNodeGroup", "外壳分色细弧", arc_inputs,
                              node_tree=shared_split_arcs_group(scheme_mode, gap_on=arc_gap_on))
            arc_out = arcs_grp.outputs["发光"]
            if is_energy_dome_spec:
                arc_out = v("SCALE", arc_out, rb_str)
            em_col = v("ADD", em_col, arc_out)
            split_arc_em = arc_out
        elif eff_rb_layer:
            arc_gain_map = {"MULTI_RING": 1.65, "ACCRETION": 0.95, "CONCENTRIC": 0.90}
            arc_gain = arc_gain_map.get(style_id, 1.05)
            arc_base_r = {"MULTI_RING": 1.22, "ACCRETION": 1.40, "CONCENTRIC": 1.32}.get(style_id, float(base_r))
            rb_arc_inputs = [
                ("b", b_eff), ("基半径", arc_base_r), ("ux", ux), ("uy", uy),
                ("align", align), ("cross", cross), ("像素宽", px_w), ("厚度", thickness),
                ("色相偏", arc_hue_phase), ("变化D", var_d_v), ("变化E", var_e_v),
            ]
            rb_arcs = g.node("ShaderNodeGroup", "外壳彩边细弧", rb_arc_inputs,
                             node_tree=shared_split_arcs_group("SPECTRAL", gap_on=False))
            em_col = v("ADD", em_col, v("SCALE", rb_arcs.outputs["发光"], m("MULTIPLY", rb_str, arc_gain)))

    # Gate emission strictly to the outer halo band and scale by brightness.
    if em_col is not None and not is_custom:
        em_col = apply_spectral_hs(g, em_col, hue_shift_spec, sat_scale_spec)
    shell_gain = m("MULTIPLY", shell_gate, brightness)
    em_sh = None
    if em_col is not None:
        em_sh = g.shader("Emission", "外壳叠加发光", v("SCALE", em_col, shell_gain), 1.0)
    trans = g.shader("BsdfTransparent", "外壳全透")

    # Optional gentle shape-aware gravity refraction outside the silhouette (zero seam bell falloff!)
    if gravity_on and not merge_count:
        grav = g.attribute(P.GRAVITY)
        bell = m("MULTIPLY", m("MULTIPLY", 4.0, u_out), m("SUBTRACT", 1.0, u_out))
        bend_ang = m("MULTIPLY", m("MULTIPLY", grav, 0.085), m("MULTIPLY", bell, shell_gate))
        # Tangential inward pull toward the object silhouette (bend ray slightly toward -n_w)
        d_in = v("SCALE", i_w, -1.0)
        tang_in = v("NORMALIZE", v("SUBTRACT", n_w, v("SCALE", d_in, v("DOT_PRODUCT", n_w, d_in))))
        bent = v("NORMALIZE", v("SUBTRACT", d_in, v("SCALE", tang_in, bend_ang)))
        ior_g = 1.35
        snell = v("NORMALIZE", v("SUBTRACT", d_in, v("SCALE", bent, ior_g)))
        refr = g.node("ShaderNodeBsdfRefraction", "外壳引力偏折",
                      [("Color", (1.0, 1.0, 1.0, 1.0)), ("Roughness", 0.0), ("IOR", ior_g), ("Normal", snell)])
        use_refr = m("MULTIPLY", m("GREATER_THAN", bend_ang, 1e-4), m("LESS_THAN", lp.outputs["Transparent Depth"], 0.5))
        base_pass = g.shader("MixShader", "引力通透混合", use_refr, trans, refr.outputs[0])
    else:
        base_pass = trans

    if filament_on:
        root = 1.08 if style_id == "CONCENTRIC" else (1.02 if style_id == "ACCRETION" else base_r)
        if merge_split:
            # Express the merged offsets in the original sphere shader's units.
            sphere_b = m("ADD", P.CREST, m("MULTIPLY", m("SUBTRACT", b_eff, root), P.VISIBLE))
            filament_ctx, filament_root = dict(ctx, b=sphere_b), P.CREST
            reach = 0.60
        else:
            filament_ctx, filament_root = ctx, root
            reach = 0.36 if style_id == "CONCENTRIC" else max(0.28, min(0.58, 1.0 + 0.90 * b_span - root))
        filament, fil_alpha, fil_tint_col = filament_emission(
            g, style_id, filament_ctx, filament_root, reach, is_outline=not merge_split, preview=preview,
        )
        use_outline_backing = (style_id in ("SPLIT", "ACCRETION", "MULTI_RING")) and (fil_tint_col is not None) and not isinstance(fil_alpha, float)
        if merge_split and split_arc_em is not None and use_outline_backing:
            arc_luma = m("MAXIMUM", v("DOT_PRODUCT", split_arc_em, (0.2126, 0.7152, 0.0722)), 0.0)
            fil_alpha = m("MAXIMUM", fil_alpha, g.clamp01(m("MULTIPLY", arc_luma, 0.65)))
        if not is_custom and use_outline_backing:
            filament = apply_spectral_hs(g, filament, hue_shift_spec, sat_scale_spec)
        filament_sh = g.shader("Emission", "外扩光丝发光", v("SCALE", filament, shell_gain), 1.0)
        band_hi = root + reach * (1.00 if style_id == "CONCENTRIC" else 1.15)
        if merge_count and filament_on and style_id != "CONCENTRIC":
            band_hi = m("ADD", root, m("MULTIPLY", reach * 1.15, m("MAXIMUM", 1.0, ctx["filament_reach"])))
        band = m("MULTIPLY", m("GREATER_THAN", b_eff, root), m("LESS_THAN", b_eff, band_hi))
        visible = m("MULTIPLY", band, m("GREATER_THAN", shell_gate, 0.0))
        if use_outline_backing:
            fil_tint_vec = g.mix_vec(g.clamp01(m("MULTIPLY", m("MULTIPLY", fil_alpha, shell_gate), 0.88)),
                                     (1.0, 1.0, 1.0), fil_tint_col)
            if filament_ctx.get("split_collar") is not None:
                collar_w, collar_col = filament_ctx["split_collar"]
                collar_w = m("MULTIPLY", m("MULTIPLY", collar_w, shell_gate), 0.88)
                fil_tint_vec = v("MULTIPLY", fil_tint_vec, g.mix_vec(collar_w, (1.0, 1.0, 1.0), collar_col))
            fil_base = g.shader("BsdfTransparent", "外壳日光衬底", fil_tint_vec)
            fil_band_sh = g.shader("AddShader", "外扩光丝与衬底", fil_base, filament_sh)
            base_pass = g.node("ShaderNodeMixShader", "仅在外扩带采样", [(0, visible), (1, base_pass), (2, fil_band_sh)]).outputs[0]
        else:
            # Fast empty-branch gate for wide secondary outline shells (keeps Torus Concentric < 300 ms!)
            filament_sh = g.node("ShaderNodeMixShader", "仅在外扩带采样", [(0, visible), (2, filament_sh)]).outputs[0]
            em_sh = filament_sh if em_sh is None else g.shader("AddShader", "光环与外扩光丝", em_sh, filament_sh)

    back_sh = base_pass if em_sh is None else g.shader("AddShader", "外壳透明叠加", base_pass, em_sh)
    if merge_count:
        stars = _star_points_shader(g, m("MULTIPLY", ux, b_eff), m("MULTIPLY", uy, b_eff), var_c_v,
                                    m("MULTIPLY", shell_gate, g.smoothstep01(distance, 0.04, 0.16)))
        back_sh = g.shader("AddShader", "融合外沿星点", back_sh, stars)
    # Draw ONLY on the BACK face of the halo shell when Transparent Depth < 1.5!
    # Unoccluded outer rays pass only through halo front (TD == 1 < 1.5 -> illuminated!).
    # Rays passing through a translucent dark core have TD >= 2 -> ZERO halo bleed inside the dark core!
    use_back = m("MULTIPLY", geo.outputs["Backfacing"], m("LESS_THAN", lp.outputs["Transparent Depth"], 1.5))
    return g.shader("MixShader", "只绘外壳背面", use_back, trans, back_sh)


def shared_outline_halo_material(style_id="SPLIT", scheme_mode="SPECTRAL",
                                 split_arcs=True, arc_gap_on=False, gravity_on=False, rainbow_on=False,
                                 filament_on=False, merge_count=0, preview=False):
    """Return the procedural outer halo shell material for an outline-mode object."""
    filament_only = (bool(filament_on) or bool(merge_count)) and style_id == "THIN_EDGE"
    eff_arcs = bool(split_arcs) and not filament_only
    eff_gap = bool(eff_arcs and arc_gap_on)
    eff_grav = bool(gravity_on)
    eff_rb = bool(rainbow_on) and not filament_only and not (style_id == "SPLIT" and scheme_mode == "SPECTRAL")
    eff_fil = bool(filament_on)
    key_str = "|".join([
        "OUTLINE_HALO", style_id, scheme_mode,
        ("AG" if eff_gap else "A1") if eff_arcs else "A0",
        "G1" if eff_grav else "G0",
        "R1" if eff_rb else "R0", MATERIAL_REVISION,
    ])
    if eff_fil:
        key_str += "|FILAMENT0818" if style_id == "SPLIT" else "|FILAMENT084"
    if merge_count:
        key_str += f"|MERGE0810:{merge_count}"
    if preview:
        key_str += "|VIEWPORT0817"
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(P.MATERIAL_KEY_TAG) == key_str:
            return mat

    style_label = P.STYLE_LABELS.get(style_id, style_id)
    flags = []
    if scheme_mode == "CUSTOM":
        flags.append("自选")
    if eff_arcs:
        flags.append("细弧断口" if eff_gap else "细弧")
    if eff_rb:
        flags.append("彩边")
    if eff_grav:
        flags.append("引力")
    if eff_fil:
        flags.append("外扩光丝")
    suffix = ("·" + "+".join(flags)) if flags else ""
    version = "0.8.7"
    label = f"黑洞 · 轮廓外壳 · {style_label}{suffix} {version}" + (" · 轻量视口" if preview else "")

    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    tree.interface.new_socket(name="表面", in_out="OUTPUT", socket_type="NodeSocketShader")
    g = Graph(tree)
    g.node("NodeGroupOutput", "表面", [(0, build_outline_halo_shader(
        g, style_id=style_id, scheme_mode=scheme_mode,
        split_arcs=eff_arcs, arc_gap_on=eff_gap, gravity_on=eff_grav, rainbow_on=eff_rb,
        filament_on=eff_fil, merge_count=merge_count, preview=preview,
    ))])

    mat = bpy.data.materials.new(label)
    mat[P.MATERIAL_TAG] = "outline_halo"
    mat[P.MATERIAL_STYLE_TAG] = style_id
    mat[P.MATERIAL_KEY_TAG] = key_str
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
