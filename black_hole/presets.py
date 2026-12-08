"""Constants, enums, deterministic variation hash, and presets for 黑洞能源 0.8.4."""
import colorsys
import math

DEFAULT_DIAMETER = 1.6
# Lengths below are in units of the dark-disc radius.
BAND_WIDTH, WIDTH_VARIATION = .047, .020
CREST = 1.12
HALO = .065  # legacy diameter reference offset so VISIBLE matches 0.6.0
VISIBLE = CREST + HALO
# Object scale and optical coordinates retain their pre-0.8.6 units.
RIM_RADIUS = CREST / VISIBLE
CORE_SHELL = 2.18
LENS, LENS_RADIAL, K, TAPER_START = 2.22, 1.72, .105, 1.34
CARRIER = LENS + .004
DEFAULT_GRAVITY = .32
DEFAULT_CLEAR = .12  # slider value; shader uses its cube (.12**3 ~ .0017)
DEFAULT_RING_ANGLE = 225.0  # picture-space angle (deg): 0 = top, clockwise
DEFAULT_RING_THICKNESS = 1.0
DEFAULT_ARC_GAP_LEN = 0.0  # deg (0-180, 0 = full ring)
DEFAULT_ARC_GAP_POS = 45.0  # picture-space angle (deg): 0 = top, clockwise
DEFAULT_ESCAPE_COUNT = 1.0  # multiplier for 逸散粒子 count (0.1..3.0)
DEFAULT_PARTICLE_TIME = 24.0  # frozen particle moment (in timeline frame units)
CONTACT_B = 1.13
LAMP_B = 1.40
IOR = 1.6
BASE_WATTS = 320.0

TAG = "black_hole_010"
ROLE = "bh_role_080"
VERSION_TAG = "bh_v080"
OUTLINE_TAG = "bh_outline_080"
OUTLINE_SIZE_ATTR = "bh_outline_size"
OUTLINE_CENTER_ATTR = "bh_outline_ctr"
SMOOTH_NORMAL_ATTR = "bh_smooth_n"
CONVEX_ATTR = "bh_convex"
OUTLINE_ORIG_MATS_TAG = "bh_orig_mats_080"
OUTLINE_ORIG_VIS_TAG = "bh_orig_vis_080"
COLLECTION_ROOT_NAME = "黑洞"
COLLECTION_ROOT_TAG = "bh_root_col_080"
COLLECTION_OWNER_TAG = "bh_col_owner_080"
COLLECTION_NAME_TAG = "bh_col_name_080"
MATERIAL_TAG = "black_hole_optics_080"
MATERIAL_STYLE_TAG = "bh_style_080"
MATERIAL_KEY_TAG = "bh_mat_key_080"
ANGLE_AUTO_VAL_TAG = "bh_angle_auto_080"
RAINBOW_RIM_ATTR = "bh_rainbow_rim"
DEFAULT_RAINBOW_RIM = 1.0

# 0.7.9 / 0.8.0 Merge groups & Array / Mirror instancing tags
INSTANCE_VAR_ATTR = "bh_inst_var"
MERGE_GROUP_TAG = "bh_merge_group_080"
MERGE_MEMBERS_TAG = "bh_merge_members_080"
MERGE_FIELD = "bh_merge_field_089"
VIEWPORT_GEOMETRY = "bh_viewport_geometry_0817"
VIEWPORT_MODIFIER = "黑洞 · 轻量视口材质"
MERGE_BLEND = "bh_merge_blend_089"
MERGE_SPAN = "bh_merge_span_089"
MERGE_SUPPRESSED_FX = "bh_merge_suppressed_089"
ARRAY_CTRL_TAG = "bh_array_ctrl_080"
MIRROR_CTRL_TAG = "bh_mirror_ctrl_080"
ARRAY_SOURCE_TAG = "bh_array_src_080"
ARRAY_COPY_TAG = "bh_array_copy_080"
ARRAY_CORE_COL_TAG = "bh_core_col_080"

ARRAY_MODES = [
    ("LINEAR", "直线", "沿指定轴向等距排列黑洞副本"),
    ("RING", "环形", "绕圆环均匀排列黑洞副本"),
]
AXIS_ITEMS = [
    ("X", "X 轴", "沿 X 轴方向排列"),
    ("Y", "Y 轴", "沿 Y 轴方向排列"),
    ("Z", "Z 轴", "沿 Z 轴方向排列"),
]
MIRROR_PIVOTS = [
    ("ORIGIN", "世界原点", "以世界原点 (0, 0, 0) 为对称中心镜像"),
    ("CURSOR", "3D 游标", "以当前 3D 游标位置为对称中心镜像"),
]

# Variation shader attributes (3-float signed Vectors computed deterministically from bh_variation seed, zero shader rebuild!)
VAR_A_ATTR = "bh_var_a"  # (hue_shift_spec, sat_scale_spec, arc_hue_phase)
VAR_B_ATTR = "bh_var_b"  # (style_p1, style_p2, style_p3) in [-1, 1]
VAR_C_ATTR = "bh_var_c"  # (ox, oy, oz) 3D noise/crystal/haze offset
VAR_D_ATTR = "bh_var_d"  # (lobe_phase, arc_spread_mul, arc_bright_mul)
VAR_E_ATTR = "bh_var_e"  # (style_p4, rim_phase_2, extra_phase)

# Custom IDProperties (read by UI sliders and Cycles ShaderNodeAttribute)
BRIGHT = "bh_brightness"
CLEAR = "bh_transparency"
LIGHT = "bh_illuminate"
GRAVITY = "bh_gravity"
RING_ANGLE = "bh_ring_angle"
RING_THICKNESS = "bh_ring_thickness"

# Shader-synced IDProperties
SCHEME_ATTR = "bh_scheme_idx"
MAIN_COL_ATTR = "bh_main_col"
GLOW_COL_ATTR = "bh_glow_col"
INNER_COL_ATTR = "bh_inner_col"
DISTURB_ATTR = "bh_disturb_idx"
CRYSTAL_ATTR = "bh_crystal_on"
LIGHT_MULT_ATTR = "bh_light_mult"
SPLIT_ARCS_ATTR = "bh_split_arcs_on"
FILAMENT_ATTR = "bh_filaments"
FILAMENT_REACH_ATTR = "bh_filament_reach"
STARFIELD_ATTR = "bh_starfield"
NEBULA_U = "bh_nebula_u"
NEBULA_V = "bh_nebula_v"
NEBULA_SCALE = "bh_nebula_scale"
STAR_POINTS = "bh_star_points"
CRYSTAL_SCALE = "bh_crystal_scale"
CRYSTAL_RELIEF = "bh_crystal_relief"
CRYSTAL_DIRECTION = "bh_crystal_direction"
CRYSTAL_COVERAGE = "bh_crystal_coverage"
CRYSTAL_ACTIVITY = "bh_crystal_activity"
CRYSTAL_ANIM = "bh_crystal_anim"
CRYSTAL_TIME = "bh_crystal_time"
CRYSTAL_FLOW = "bh_crystal_flow"
CRYSTAL_SPEED = "bh_crystal_speed"
CRYSTAL_FLOW_ANGLE = "bh_crystal_flow_angle"
CRYSTAL_FLOW_MODES = (
    ("CRAWL", "蠕动", "贴图局部拉伸、收缩"),
    ("SLIDE", "滑移", "贴图沿指定方向滑过固定的晶体区域"),
    ("ORBIT", "环流", "贴图围绕晶体位置指向的局部轴旋转"),
    ("WATER", "水波", "波纹沿指定方向传播，带动贴图与高光"),
)
DEFAULT_CRYSTAL_FLOW = "CRAWL"
CRYSTAL_ACTIVITY_FLOWS = {"CRAWL", "WATER"}
CRYSTAL_MOTION_ATTR = "bh_crystal_motion"
CRYSTAL_MOTION_PROPS = (CRYSTAL_DIRECTION, CRYSTAL_ACTIVITY, CRYSTAL_ANIM, CRYSTAL_TIME, CRYSTAL_FLOW)
CRYSTAL_VECTOR_ATTRS = (CRYSTAL_DIRECTION, CRYSTAL_MOTION_ATTR)
CRYSTAL_IMAGES = ("bh_crystal_alpha", "bh_crystal_normal", "bh_crystal_height")
SHADER_VALUE_PROPS = (
    NEBULA_U, NEBULA_V, NEBULA_SCALE, STAR_POINTS,
    CRYSTAL_SCALE, CRYSTAL_RELIEF, CRYSTAL_COVERAGE, CRYSTAL_SPEED, CRYSTAL_FLOW_ANGLE,
)
DEFAULT_FILAMENT_REACH = 1.0
DEFAULT_STARFIELD = 0.0
ARC_GAP_LEN_ATTR = "bh_arc_gap_len"
ARC_GAP_POS_ATTR = "bh_arc_gap_pos"
SURF_TYPE_ATTR = "bh_surf_type_idx"
SURF_STRENGTH_ATTR = "bh_surf_strength"
SURF_COLOR_ATTR = "bh_surf_col"
SURF_WIDTH_ATTR = "bh_surf_width"
SURF_SCALE_ATTR = "bh_surf_scale"
SURF_BUMP_ATTR = "bh_surf_bump"
SURF_INVERT_ATTR = "bh_surf_invert"

SURFACE_TYPES = [
    ("NONE", "无", "不启用表面效果"),
    ("CONTOUR", "等高线", "内置程序化平滑有机等高线"),
    ("TEXTURE", "贴图", "使用任意黑白或 Alpha 贴图作为表面图案"),
    ("LASER", "镭射", "随视角变色的全息薄膜镭射，由等高线或所选贴图遮罩"),
]
SURFACE_TO_INDEX = {"NONE": 0.0, "CONTOUR": 1.0, "TEXTURE": 2.0, "LASER": 3.0}

RING_STYLES = [
    ("SPLIT", "分色光环", "单圆炽白流色主边，可叠加贴合圆周的分色细弧"),
    ("MULTI_RING", "多重细环", "3–4 道略微倾斜错开的发光细环"),
    ("ACCRETION", "吸积光带", "显著的缠绕环丝光带与清晰外边"),
    ("THIN_EDGE", "细边", "纯黑圆盘、内侧细环与一道纤细亮边"),
    ("LAYERED", "层叠光晕", "全圆多层柔和光晕与刷纹渐隐外雾"),
    ("CONCENTRIC", "同心虹环", "宽淡同心半透环、虹彩细边与对称尖翼闪点"),
]
STYLE_LABELS = {k: v for k, v, _ in RING_STYLES}

COLOR_SCHEMES = [
    ("SPECTRAL", "叠色", "光谱层叠配色，重合成白芯，展开显光谱色"),
    ("CUSTOM", "自定义", "使用主色、辉光色与内部色自定义配色"),
]
SCHEME_TO_INDEX = {"SPECTRAL": 0.0, "CUSTOM": 1.0}

DISTURBANCES = [
    ("NONE", "无", "仅径向引力偏折"),
    ("SWIRL", "旋涡", "在偏折上叠加绕视轴的旋涡扭转"),
    ("RIPPLE", "涟漪", "在径向偏折上叠加向外衰减的环状涟漪"),
    ("SWIRL_RIPPLE", "旋涡+涟漪", "同时开启旋涡扭转与环状涟漪"),
]
DISTURB_TO_INDEX = {"NONE": 0.0, "SWIRL": 1.0, "RIPPLE": 2.0, "SWIRL_RIPPLE": 3.0}

PARTICLE_LAYOUTS = [
    ("AROUND", "环绕一圈", "粒子与碎石在黑洞四周 3D 环绕分布，任意角度观看都饱满自然"),
    ("CAMERA", "面向相机", "粒子与碎石围绕当前场景相机的轮廓平面分布，移动或切换相机时自动朝向镜头"),
]
DEFAULT_PARTICLE_LAYOUT = "AROUND"
DEFAULT_PARTICLE_SEED = 0

PRESETS = [
    ("ENERGY_DOME", "能源穹顶", "分色光环 + 叠色 + 全圆外扩光丝与星空"),
    ("CLASSIC_DOME", "经典穹顶", "0.8.0 经典能源穹顶：贴球多层分色细弧，无外扩光丝与星空"),
    ("VIOLET_RING", "紫色光圈", "多重细环 + 强紫光 + 体积雾、闪光微尘与碎石"),
    ("ACCRETION_BAND", "吸积光带", "暖铜金色缠绕吸积光带，带暗隙与内侧淡冷弧"),
    ("PURE_THIN", "纯黑细边", "纯黑内核配淡紫细边与微弱照明"),
    ("CONCENTRIC_IRIS", "同心虹环", "同心半透环、薄膜虹彩边与对称眼翼高光"),
    ("LAYERED_HALO", "层叠光晕", "全圆蓝白到粉红深红层叠软光晕"),
]

PRESET_DATA = {
    "ENERGY_DOME": dict(
        style="SPLIT",
        scheme="SPECTRAL",
        main_color=(1.0, 0.45, 0.80),
        glow_color=(1.0, 0.12, 0.56),
        inner_color=(0.48, 0.18, 0.34),
        split_arcs=True,
        rainbow_rim=1.0,
        filaments=0.65,
        filament_reach=1.0,
        starfield=0.75,
        haze=False,
        sparkles=False,
        crystal=False,
        debris=False,
        light_strength=1.0,
    ),
    "CLASSIC_DOME": dict(
        style="SPLIT",
        scheme="SPECTRAL",
        main_color=(1.0, 0.45, 0.80),
        glow_color=(1.0, 0.12, 0.56),
        inner_color=(0.48, 0.18, 0.34),
        split_arcs=True,
        rainbow_rim=1.0,
        filaments=0.0,
        filament_reach=1.0,
        starfield=0.0,
        haze=False,
        sparkles=False,
        crystal=False,
        debris=False,
        light_strength=1.0,
    ),
    "VIOLET_RING": dict(
        style="MULTI_RING",
        scheme="CUSTOM",
        main_color=(0.82, 0.72, 1.0),
        glow_color=(0.44, 0.10, 1.0),
        inner_color=(0.14, 0.04, 0.30),
        split_arcs=False,
        rainbow_rim=0.35,
        filaments=0.55,
        filament_reach=1.05,
        starfield=0.65,
        haze=True,
        sparkles=True,
        crystal=False,
        debris=True,
        escape=True,
        light_strength=2.6,
    ),
    "ACCRETION_BAND": dict(
        style="ACCRETION",
        scheme="CUSTOM",
        main_color=(1.0, 0.66, 0.24),
        glow_color=(0.98, 0.34, 0.06),
        inner_color=(0.24, 0.08, 0.02),
        split_arcs=False,
        rainbow_rim=0.0,
        filaments=0.78,
        filament_reach=1.0,
        starfield=0.08,
        haze=False,
        sparkles=False,
        crystal=False,
        debris=False,
        light_strength=1.35,
    ),
    "PURE_THIN": dict(
        style="THIN_EDGE",
        scheme="CUSTOM",
        main_color=(0.84, 0.74, 1.0),
        glow_color=(0.48, 0.20, 1.0),
        inner_color=(0.04, 0.02, 0.10),
        split_arcs=False,
        rainbow_rim=0.0,
        filaments=0.0,
        filament_reach=1.0,
        starfield=0.0,
        haze=False,
        sparkles=False,
        crystal=False,
        debris=False,
        light_strength=0.35,
    ),
    "CONCENTRIC_IRIS": dict(
        style="CONCENTRIC",
        scheme="SPECTRAL",
        main_color=(0.96, 0.92, 0.86),
        glow_color=(0.74, 0.80, 1.0),
        inner_color=(0.12, 0.12, 0.15),
        split_arcs=False,
        rainbow_rim=0.40,
        filaments=0.30,
        filament_reach=1.0,
        starfield=0.0,
        haze=False,
        sparkles=False,
        crystal=False,
        debris=False,
        light_strength=1.0,
    ),
    "LAYERED_HALO": dict(
        style="LAYERED",
        scheme="SPECTRAL",
        main_color=(1.0, 0.56, 0.62),
        glow_color=(0.92, 0.10, 0.14),
        inner_color=(0.12, 0.18, 0.34),
        split_arcs=False,
        rainbow_rim=0.0,
        filaments=0.22,
        filament_reach=1.0,
        starfield=0.0,
        haze=False,
        sparkles=False,
        crystal=False,
        debris=False,
        light_strength=1.55,
    ),
}

# Spectral glow/contact defaults per style (used for 照亮周围 and 体积雾 when scheme == SPECTRAL).
STYLE_SPECTRAL_GLOW = {
    "SPLIT": (1.0, 0.38, 0.76),
    "MULTI_RING": (0.72, 0.30, 1.0),
    "ACCRETION": (1.0, 0.42, 0.76),
    "THIN_EDGE": (0.74, 0.46, 1.0),
    "LAYERED": (1.0, 0.24, 0.20),
    "CONCENTRIC": (0.84, 0.86, 0.98),
}


def _hash_u01(seed, salt):
    """Deterministic splitmix64-based hash -> float in [0.0, 1.0)."""
    x = ((int(seed) & 0xFFFFFFFFFFFFFFFF) + ((int(salt) + 1) * 0x9E3779B97F4A7C15)) & 0xFFFFFFFFFFFFFFFF
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    x = x ^ (x >> 31)
    return (x & 0xFFFFFFFF) / 4294967296.0


def variation_params(seed):
    """Map integer 变化 seed deterministically to compact shader/angle parameters.
    Same integer seed ALWAYS yields identical values across runs."""
    s = int(seed)
    u = [_hash_u01(s, i) for i in range(16)]
    hue_shift_spec = (u[0] - 0.5) * 0.076     # ~ +-13.7 deg for 叠色 only
    sat_scale_spec = 0.90 + u[1] * 0.20       # +-10% saturation for 叠色 only
    arc_hue_phase = u[2]                      # [0, 1) along arcs & outline rim
    lobe_phase = u[3] * (2.0 * math.pi)       # [0, 2pi) arc lobe / fan / merge phase

    p1 = (u[4] - 0.5) * 2.0                   # [-1, +1]
    p2 = (u[5] - 0.5) * 2.0                   # [-1, +1]
    p3 = (u[6] - 0.5) * 2.0                   # [-1, +1]
    p4 = (u[7] - 0.5) * 2.0                   # [-1, +1]

    ox = (u[8] - 0.5) * 24.0
    oy = (u[9] - 0.5) * 24.0
    oz = (u[10] - 0.5) * 24.0

    arc_spread_mul = 0.68 + u[11] * 0.80      # [0.68, 1.48] wider arc fan range
    arc_bright_mul = 0.80 + u[12] * 0.40      # [0.80, 1.20] +-20% brightness spread
    rim_phase_2 = u[13] * (2.0 * math.pi)     # [0, 2pi)
    extra_phase = u[14]                       # [0, 1)

    auto_angle = round((DEFAULT_RING_ANGLE + (u[15] - 0.5) * 320.0) % 360.0, 2)
    return dict(
        var_a=(hue_shift_spec, sat_scale_spec, arc_hue_phase),
        var_b=(p1, p2, p3),
        var_c=(ox, oy, oz),
        var_d=(lobe_phase, arc_spread_mul, arc_bright_mul),
        var_e=(p4, rim_phase_2, extra_phase),
        auto_angle=auto_angle,
        hue_shift_spec=hue_shift_spec,
        sat_scale_spec=sat_scale_spec,
    )


def shift_rgb_hs(rgb, hue_shift, sat_scale):
    """Apply subtle hue/saturation shift to an RGB tuple (used for 叠色 lighting/haze only)."""
    h, s, v = colorsys.rgb_to_hsv(max(0.0, min(1.0, rgb[0])),
                                  max(0.0, min(1.0, rgb[1])),
                                  max(0.0, min(1.0, rgb[2])))
    h = (h + hue_shift) % 1.0
    s = max(0.0, min(1.0, s * sat_scale))
    return colorsys.hsv_to_rgb(h, s, v)
