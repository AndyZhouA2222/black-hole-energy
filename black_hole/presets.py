"""Constants, enums, and presets for 黑洞能源 0.7.4."""

DEFAULT_DIAMETER = 1.6
# Lengths below are in units of the dark-disc radius.
BAND_WIDTH, WIDTH_VARIATION = .047, .020
CREST = 1.12
HALO = .065  # legacy diameter reference offset so VISIBLE matches 0.6.0
VISIBLE = CREST + HALO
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
ROLE = "bh_role_074"
VERSION_TAG = "bh_v074"
OUTLINE_TAG = "bh_outline_074"
OUTLINE_SIZE_ATTR = "bh_outline_size"
OUTLINE_CENTER_ATTR = "bh_outline_ctr"
OUTLINE_ORIG_MATS_TAG = "bh_orig_mats_074"
OUTLINE_ORIG_VIS_TAG = "bh_orig_vis_074"
COLLECTION_ROOT_NAME = "黑洞"
COLLECTION_ROOT_TAG = "bh_root_col_074"
COLLECTION_OWNER_TAG = "bh_col_owner_074"
COLLECTION_NAME_TAG = "bh_col_name_074"
MATERIAL_TAG = "black_hole_optics_074"
MATERIAL_STYLE_TAG = "bh_style_074"
MATERIAL_KEY_TAG = "bh_mat_key_074"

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
    ("ENERGY_DOME", "能源穹顶", "分色光环 + 叠色，经典能源穹顶外观"),
    ("VIOLET_RING", "紫色光圈", "多重细环 + 强紫光 + 体积雾、闪光微尘与碎石"),
    ("ACCRETION_BAND", "吸积光带", "暖金橙色缠绕吸积光带"),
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
        main_color=(1.0, 0.72, 0.22),
        glow_color=(1.0, 0.30, 0.04),
        inner_color=(0.24, 0.08, 0.02),
        split_arcs=False,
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
