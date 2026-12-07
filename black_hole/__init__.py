"""Camera-ray emission and single-pass Cycles deflection for a black hole."""
bl_info = {
    "name": "黑洞能源 · Black Hole",
    "author": "Codex",
    "version": (0, 7, 2),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 > 黑洞",
    "description": "多预设黑洞光环、分色细弧、表面效果、大块晶体面、引力扰动与透明反射交互",
    "category": "Add Mesh",
}

import importlib
import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, PointerProperty

from . import presets as P
from . import shaders as S
from . import fx as FX

if "bpy" in locals():
    importlib.reload(P)
    importlib.reload(S)
    importlib.reload(FX)

# Re-export constants and Graph for compatibility with existing test scripts.
DEFAULT_DIAMETER = P.DEFAULT_DIAMETER
BAND_WIDTH, WIDTH_VARIATION = P.BAND_WIDTH, P.WIDTH_VARIATION
CREST, HALO, VISIBLE = P.CREST, P.HALO, P.VISIBLE
CORE_SHELL, LENS, LENS_RADIAL, K, TAPER_START = P.CORE_SHELL, P.LENS, P.LENS_RADIAL, P.K, P.TAPER_START
CARRIER = P.CARRIER
DEFAULT_GRAVITY, DEFAULT_CLEAR = P.DEFAULT_GRAVITY, P.DEFAULT_CLEAR
DEFAULT_RING_ANGLE, DEFAULT_RING_THICKNESS = P.DEFAULT_RING_ANGLE, P.DEFAULT_RING_THICKNESS
CONTACT_B, LAMP_B, IOR, BASE_WATTS = P.CONTACT_B, P.LAMP_B, P.IOR, P.BASE_WATTS
TAG, ROLE, VERSION_TAG, MATERIAL_TAG = P.TAG, P.ROLE, P.VERSION_TAG, P.MATERIAL_TAG
BRIGHT, CLEAR, LIGHT, GRAVITY = P.BRIGHT, P.CLEAR, P.LIGHT, P.GRAVITY
RING_ANGLE, RING_THICKNESS = P.RING_ANGLE, P.RING_THICKNESS
Graph = S.Graph

_APPLYING_PRESET = False


def diameter(obj):
    return abs(obj.scale.x) * 2


def set_diameter(obj, value):
    obj.scale = (value * .5,) * 3


def sphere_for(obj):
    if obj and (obj.get(ROLE) or obj.get("bh_role_071") or obj.get("bh_role_070") or obj.get("bh_role_060") or obj.get("bh_role_050")
                or obj.get("bh_role_040") or obj.get("bh_role_030")
                or (obj.type == "LIGHT" and obj.get(TAG))):
        obj = obj.parent
    return obj if obj and obj.type == "MESH" and obj.get(TAG) else None


def is_v072(obj):
    return bool(obj and obj.get(VERSION_TAG))


# Keep aliases for backwards compatibility in scripts
is_v071 = is_v072
is_v070 = is_v072


def sync_black_hole(obj):
    """Push RNA property values into Cycles object attributes, style material, and child FX."""
    if not is_v071(obj):
        return
    obj[P.SCHEME_ATTR] = P.SCHEME_TO_INDEX.get(obj.bh_color_scheme, 0.0)
    mc = obj.bh_main_color
    gc = obj.bh_glow_color
    ic = obj.bh_inner_color
    obj[P.MAIN_COL_ATTR] = (float(mc[0]), float(mc[1]), float(mc[2]), 1.0)
    obj[P.GLOW_COL_ATTR] = (float(gc[0]), float(gc[1]), float(gc[2]), 1.0)
    obj[P.INNER_COL_ATTR] = (float(ic[0]), float(ic[1]), float(ic[2]), 1.0)
    obj[P.DISTURB_ATTR] = P.DISTURB_TO_INDEX.get(obj.bh_disturbance, 0.0)
    obj[P.CRYSTAL_ATTR] = 1.0 if obj.bh_crystal else 0.0
    obj[P.SPLIT_ARCS_ATTR] = 1.0 if obj.bh_split_arcs else 0.0
    obj[P.ARC_GAP_LEN_ATTR] = float(obj.bh_arc_gap_len)
    obj[P.ARC_GAP_POS_ATTR] = float(obj.bh_arc_gap_pos)
    obj[P.SURF_TYPE_ATTR] = P.SURFACE_TO_INDEX.get(obj.bh_surface_type, 0.0)
    obj[P.SURF_STRENGTH_ATTR] = float(obj.bh_surface_strength)
    sc = obj.bh_surface_color
    obj[P.SURF_COLOR_ATTR] = (float(sc[0]), float(sc[1]), float(sc[2]), 1.0)
    obj[P.SURF_WIDTH_ATTR] = float(obj.bh_contour_width)
    obj[P.SURF_SCALE_ATTR] = float(obj.bh_surface_scale)
    obj[P.SURF_BUMP_ATTR] = float(obj.bh_surface_bump)
    obj[P.SURF_INVERT_ATTR] = 1.0 if obj.bh_surface_invert else 0.0

    # Swap core material to the lean per-style shared material (binding picked image only if needed).
    surf_img = getattr(obj, "bh_surface_image", None)
    if surf_img is not None and surf_img.name not in bpy.data.images:
        surf_img = None
    active_img = surf_img if obj.bh_surface_type in ("TEXTURE", "LASER") else None
    mat = S.shared_core_material(obj.bh_ring_style, surface_image=active_img)
    if obj.data and obj.data.materials:
        if obj.data.materials[0] != mat:
            obj.data.materials[0] = mat
    elif obj.data:
        obj.data.materials.append(mat)

    # Sync lens shell disturbance attribute.
    for child in obj.children:
        if child.get(ROLE) == "lens":
            child[P.DISTURB_ATTR] = obj[P.DISTURB_ATTR]
            child.update_tag()

    # Sync point light colours and optional FX child objects.
    S.sync_light_colors(obj)
    FX.sync_fx_children(obj)

    obj.update_tag()


def _on_preset_update(obj, context):
    global _APPLYING_PRESET
    if _APPLYING_PRESET or not is_v071(obj):
        return
    data = P.PRESET_DATA.get(obj.bh_preset)
    if not data:
        return
    _APPLYING_PRESET = True
    try:
        obj.bh_ring_style = data["style"]
        obj.bh_color_scheme = data["scheme"]
        obj.bh_main_color = data["main_color"]
        obj.bh_glow_color = data["glow_color"]
        obj.bh_inner_color = data["inner_color"]
        obj.bh_split_arcs = data.get("split_arcs", False)
        obj.bh_haze = data["haze"]
        obj.bh_sparkles = data["sparkles"]
        obj.bh_crystal = data["crystal"]
        obj.bh_debris = data["debris"]
        obj.bh_escape_particles = data.get("escape", False)
        obj[P.LIGHT_MULT_ATTR] = float(data["light_strength"])
    finally:
        _APPLYING_PRESET = False
    sync_black_hole(obj)


def _on_param_update(obj, context):
    if _APPLYING_PRESET or not is_v071(obj):
        return
    sync_black_hole(obj)


def ball(name, *radii):
    bm = bmesh.new()
    for radius in radii:
        sphere = bmesh.ops.create_uvsphere(bm, u_segments=192, v_segments=96, radius=1)
        for vert in sphere["verts"]:
            vert.co = vert.co.normalized() * (radius / VISIBLE)
    for face in bm.faces:
        face.smooth = True
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


class BLACKHOLE_OT_add(bpy.types.Operator):
    bl_idname = "mesh.add_black_hole"
    bl_label = "添加黑洞"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        global _APPLYING_PRESET
        core_mesh = ball("黑洞 · 核心", CONTACT_B, CARRIER)
        sphere = bpy.data.objects.new("黑洞 · 能源", core_mesh)
        context.collection.objects.link(sphere)
        sphere.visible_diffuse = sphere.visible_shadow = sphere.visible_volume_scatter = False
        core_mesh.materials.append(S.shared_core_material("SPLIT"))
        sphere.location = context.scene.cursor.location
        set_diameter(sphere, DEFAULT_DIAMETER)

        sphere[TAG] = True
        sphere[VERSION_TAG] = True
        sphere[BRIGHT] = 1.0
        sphere.id_properties_ui(BRIGHT).update(min=0, soft_max=4)
        sphere[CLEAR] = DEFAULT_CLEAR
        sphere.id_properties_ui(CLEAR).update(min=0, max=1, description="0 全黑，越往右越透出背后的东西")
        sphere[GRAVITY] = DEFAULT_GRAVITY
        sphere.id_properties_ui(GRAVITY).update(min=0, max=1, description="使光环外的背景弯曲")
        sphere[RING_ANGLE] = DEFAULT_RING_ANGLE
        sphere.id_properties_ui(RING_ANGLE).update(
            min=0.0, max=360.0, description="光环展开段在画面中的位置（0° 在上方，顺时针增加）")
        sphere[RING_THICKNESS] = DEFAULT_RING_THICKNESS
        sphere.id_properties_ui(RING_THICKNESS).update(
            min=0.1, soft_min=0.3, soft_max=3.0, max=5.0, description="光环宽度与分色展开的整体倍率")
        sphere[LIGHT] = True
        sphere[P.LIGHT_MULT_ATTR] = 1.0

        lens_mesh = ball("黑洞 · 透镜", LENS)
        shell = bpy.data.objects.new("黑洞 · 引力壳", lens_mesh)
        context.collection.objects.link(shell)
        shell.parent = sphere
        shell[ROLE] = "lens"
        shell.visible_diffuse = shell.visible_shadow = shell.visible_volume_scatter = False
        lens_mesh.materials.append(S.shared_lens_material())
        shell.display_type = "WIRE"
        shell.hide_select = True
        shell[GRAVITY] = sphere[GRAVITY]
        shell[P.DISTURB_ATTR] = 0.0
        S.drive(shell, f'["{GRAVITY}"]', sphere, "value", value=f'["{GRAVITY}"]')
        # Viewport wireframe guide only: CARRIER (2.224) already covers the entire deflection domain
        # [1.0, 2.08], so keeping the guide out of Cycles rays saves 2-4 transparent bounces per reflection.
        shell.hide_render = True
        S.drive(shell, "hide_viewport", sphere, "g <= 0", g=f'["{GRAVITY}"]')

        lamp = bpy.data.lights.new("黑洞 · 接触与环境光", "POINT")
        lamp.cycles.use_multiple_importance_sampling = True
        S.light_profile(lamp, sphere)
        light = bpy.data.objects.new("黑洞 · 周围照明", lamp)
        context.collection.objects.link(light)
        light.visible_camera = False
        light.visible_glossy = True
        light.visible_transmission = False
        light.parent = sphere
        light[TAG] = True
        light[ROLE] = "light"
        S.drive(lamp, "energy", sphere,
                f"{BASE_WATTS} * bright * mult * r * r",
                bright=f'["{BRIGHT}"]', mult=f'["{P.LIGHT_MULT_ATTR}"]', r="scale[0]")
        S.drive(lamp, "shadow_soft_size", sphere, f"abs(r) * {LAMP_B / VISIBLE}", r="scale[0]")
        for path in ("hide_viewport", "hide_render"):
            S.drive(light, path, sphere, "1 - enabled", enabled=f'["{LIGHT}"]')

        # Create optional static FX children (all hidden by default until toggled or preset turns on).
        FX.create_haze(context, sphere)
        FX.create_sparkles(context, sphere)
        FX.create_debris(context, sphere)
        FX.create_escape_particles(context, sphere)

        # Apply default preset (能源穹顶) cleanly.
        _APPLYING_PRESET = True
        try:
            d = P.PRESET_DATA["ENERGY_DOME"]
            sphere.bh_preset = "ENERGY_DOME"
            sphere.bh_ring_style = d["style"]
            sphere.bh_color_scheme = d["scheme"]
            sphere.bh_main_color = d["main_color"]
            sphere.bh_glow_color = d["glow_color"]
            sphere.bh_inner_color = d["inner_color"]
            sphere.bh_split_arcs = d.get("split_arcs", False)
            sphere.bh_arc_gap_len = P.DEFAULT_ARC_GAP_LEN
            sphere.bh_arc_gap_pos = P.DEFAULT_ARC_GAP_POS
            sphere.bh_haze = d["haze"]
            sphere.bh_sparkles = d["sparkles"]
            sphere.bh_crystal = d["crystal"]
            sphere.bh_debris = d["debris"]
            sphere.bh_escape_particles = d.get("escape", False)
            sphere.bh_escape_amount = P.DEFAULT_ESCAPE_COUNT
            sphere.bh_particle_anim = False
            sphere.bh_particle_time = P.DEFAULT_PARTICLE_TIME
            sphere.bh_disturbance = "NONE"
            sphere.bh_surface_type = "NONE"
            sphere.bh_surface_strength = 1.0
            sphere.bh_surface_color = (0.86, 0.72, 1.0)
            sphere.bh_contour_width = 1.0
            sphere.bh_surface_scale = 1.0
            sphere.bh_surface_bump = 0.45
            sphere.bh_surface_invert = False
            sphere[P.LIGHT_MULT_ATTR] = float(d["light_strength"])
        finally:
            _APPLYING_PRESET = False
        sync_black_hole(sphere)

        for selected in context.selected_objects:
            selected.select_set(False)
        sphere.select_set(True)
        context.view_layer.objects.active = sphere
        return {"FINISHED"}


class BLACKHOLE_OT_freeze_particles(bpy.types.Operator):
    bl_idname = "blackhole.freeze_particles"
    bl_label = "冻结当前帧"
    bl_description = "将当前时间轴帧号写入粒子时间并关闭粒子动画，定格当前粒子形态"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return is_v071(sphere_for(context.active_object))

    def execute(self, context):
        obj = sphere_for(context.active_object)
        if not obj:
            return {"CANCELLED"}
        obj.bh_particle_time = float(context.scene.frame_current)
        obj.bh_particle_anim = False
        sync_black_hole(obj)
        return {"FINISHED"}


class BLACKHOLE_PT_panel(bpy.types.Panel):
    bl_label = "黑洞能源"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "黑洞"

    def draw(self, context):
        layout = self.layout
        layout.operator("mesh.add_black_hole")
        obj = sphere_for(context.active_object)
        if obj:
            if is_v070(obj):
                layout.prop(obj, "bh_preset", text="预设")
            layout.prop(obj, "bh_diameter", text="直径")
            layout.prop(obj, f'["{BRIGHT}"]', text="亮度")
            layout.prop(obj, f'["{CLEAR}"]', text="内部透明度", slider=True)
            if GRAVITY in obj:
                layout.prop(obj, f'["{GRAVITY}"]', text="引力", slider=True)
            if RING_ANGLE in obj:
                layout.prop(obj, f'["{RING_ANGLE}"]', text="光环位置", slider=True)
            if RING_THICKNESS in obj:
                layout.prop(obj, f'["{RING_THICKNESS}"]', text="光环厚度", slider=True)
            layout.prop(obj, f'["{LIGHT}"]', text="照亮周围")


class BLACKHOLE_PT_style_panel(bpy.types.Panel):
    bl_label = "样式与颜色"
    bl_parent_id = "BLACKHOLE_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "黑洞"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return is_v070(sphere_for(context.active_object))

    def draw(self, context):
        layout = self.layout
        obj = sphere_for(context.active_object)
        if not obj:
            return
        layout.prop(obj, "bh_ring_style", text="光环样式")
        layout.prop(obj, "bh_split_arcs", text="分色细弧")
        arcs_col = layout.column(align=True)
        arcs_col.enabled = bool(obj.bh_split_arcs)
        arcs_col.prop(obj, "bh_arc_gap_len", text="断口长度", slider=True)
        arcs_col.prop(obj, "bh_arc_gap_pos", text="断口位置", slider=True)

        layout.separator()
        layout.prop(obj, "bh_color_scheme", text="配色")

        col = layout.column(align=True)
        col.enabled = (obj.bh_color_scheme == "CUSTOM")
        col.prop(obj, "bh_main_color", text="主色")
        col.prop(obj, "bh_glow_color", text="辉光色")
        col.prop(obj, "bh_inner_color", text="内部色")

        layout.separator()
        layout.label(text="表面效果")
        layout.prop(obj, "bh_surface_type", text="类型")
        stype = obj.bh_surface_type
        if stype != "NONE":
            layout.prop(obj, "bh_surface_strength", text="强度", slider=True)
        if stype == "CONTOUR":
            layout.prop(obj, "bh_surface_color", text="线条颜色")
            layout.prop(obj, "bh_contour_width", text="线条粗细", slider=True)
            layout.prop(obj, "bh_surface_scale", text="疏密", slider=True)
            layout.prop(obj, "bh_surface_bump", text="凹凸", slider=True)
        elif stype == "TEXTURE":
            layout.prop(obj, "bh_surface_image", text="贴图")
            layout.prop(obj, "bh_surface_color", text="线条颜色")
            layout.prop(obj, "bh_surface_scale", text="大小", slider=True)
            layout.prop(obj, "bh_surface_bump", text="凹凸", slider=True)
            layout.prop(obj, "bh_surface_invert", text="反相")
        elif stype == "LASER":
            layout.prop(obj, "bh_surface_scale", text="大小", slider=True)
            layout.prop(obj, "bh_surface_image", text="贴图")
            if obj.bh_surface_image is not None:
                layout.prop(obj, "bh_surface_invert", text="反相")
            layout.prop(obj, "bh_surface_bump", text="凹凸", slider=True)

        layout.separator()
        layout.prop(obj, "bh_haze", text="体积雾")
        layout.prop(obj, "bh_sparkles", text="闪光微尘")
        layout.prop(obj, "bh_crystal", text="晶体面")
        layout.prop(obj, "bh_debris", text="碎石")
        row = layout.row()
        row.enabled = bool(obj.bh_debris)
        row.prop(obj, "bh_debris_material", text="碎石材质")
        layout.prop(obj, "bh_escape_particles", text="逸散粒子")
        row_esc = layout.row()
        row_esc.enabled = bool(obj.bh_escape_particles)
        row_esc.prop(obj, "bh_escape_amount", text="数量", slider=True)

        if obj.bh_escape_particles or obj.bh_debris or obj.bh_sparkles:
            pbox = layout.box()
            pbox.prop(obj, "bh_particle_anim", text="粒子动画")
            row_pt = pbox.row(align=True)
            row_pt.enabled = not bool(obj.bh_particle_anim)
            row_pt.prop(obj, "bh_particle_time", text="粒子时间")
            pbox.operator("blackhole.freeze_particles", text="冻结当前帧")

        layout.separator()
        layout.prop(obj, "bh_disturbance", text="扰动")


_OBJECT_PROPS = (
    ("bh_diameter", lambda: FloatProperty(
        name="直径", unit="LENGTH", min=.0001, soft_max=5, get=diameter, set=set_diameter)),
    ("bh_preset", lambda: EnumProperty(
        name="预设", items=P.PRESETS, default="ENERGY_DOME", update=_on_preset_update)),
    ("bh_ring_style", lambda: EnumProperty(
        name="光环样式", items=P.RING_STYLES, default="SPLIT", update=_on_param_update)),
    ("bh_split_arcs", lambda: BoolProperty(
        name="分色细弧", description="在光环外沿叠加贴合球面的流色细弧",
        default=True, update=_on_param_update)),
    ("bh_arc_gap_len", lambda: FloatProperty(
        name="断口长度", description="细弧断开的角度范围（0° 为整圈闭合）",
        min=0.0, max=180.0, default=P.DEFAULT_ARC_GAP_LEN, update=_on_param_update)),
    ("bh_arc_gap_pos", lambda: FloatProperty(
        name="断口位置", description="细弧断口在画面中的位置（0° 在上方，顺时针增加）",
        min=0.0, max=360.0, default=P.DEFAULT_ARC_GAP_POS, update=_on_param_update)),
    ("bh_color_scheme", lambda: EnumProperty(
        name="配色", items=P.COLOR_SCHEMES, default="SPECTRAL", update=_on_param_update)),
    ("bh_main_color", lambda: FloatVectorProperty(
        name="主色", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(1.0, 0.45, 0.80), update=_on_param_update)),
    ("bh_glow_color", lambda: FloatVectorProperty(
        name="辉光色", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(1.0, 0.12, 0.56), update=_on_param_update)),
    ("bh_inner_color", lambda: FloatVectorProperty(
        name="内部色", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(0.48, 0.18, 0.34), update=_on_param_update)),
    ("bh_haze", lambda: BoolProperty(
        name="体积雾", default=False, update=_on_param_update)),
    ("bh_sparkles", lambda: BoolProperty(
        name="闪光微尘", default=False, update=_on_param_update)),
    ("bh_crystal", lambda: BoolProperty(
        name="晶体面", default=False, update=_on_param_update)),
    ("bh_debris", lambda: BoolProperty(
        name="碎石", default=False, update=_on_param_update)),
    ("bh_debris_material", lambda: PointerProperty(
        name="碎石材质", type=bpy.types.Material, update=_on_param_update)),
    ("bh_escape_particles", lambda: BoolProperty(
        name="逸散粒子", description="在黑洞周围向外逸散的微型黑洞粒子与柔和发光圆点",
        default=False, update=_on_param_update)),
    ("bh_escape_amount", lambda: FloatProperty(
        name="数量", description="逸散粒子的数量倍率",
        min=0.1, soft_max=2.5, max=3.0, default=P.DEFAULT_ESCAPE_COUNT, update=_on_param_update)),
    ("bh_particle_anim", lambda: BoolProperty(
        name="粒子动画", description="开启后逸散粒子、碎石与闪光微尘跟随时间轴无缝循环流动",
        default=False, update=_on_param_update)),
    ("bh_particle_time", lambda: FloatProperty(
        name="粒子时间", description="关闭粒子动画时定格的粒子时刻（对应帧数）",
        soft_min=0.0, soft_max=240.0, default=P.DEFAULT_PARTICLE_TIME, update=_on_param_update)),
    ("bh_disturbance", lambda: EnumProperty(
        name="扰动", items=P.DISTURBANCES, default="NONE", update=_on_param_update)),
    ("bh_surface_type", lambda: EnumProperty(
        name="类型", items=P.SURFACE_TYPES, default="NONE", update=_on_param_update)),
    ("bh_surface_strength", lambda: FloatProperty(
        name="强度", min=0.0, soft_max=2.5, max=4.0, default=1.0, update=_on_param_update)),
    ("bh_surface_color", lambda: FloatVectorProperty(
        name="线条颜色", subtype="COLOR", size=3, min=0.0, max=1.0,
        default=(0.86, 0.72, 1.0), update=_on_param_update)),
    ("bh_contour_width", lambda: FloatProperty(
        name="线条粗细", min=0.1, soft_max=2.5, max=3.0, default=1.0, update=_on_param_update)),
    ("bh_surface_scale", lambda: FloatProperty(
        name="疏密/大小", min=0.2, soft_max=4.0, max=6.0, default=1.0, update=_on_param_update)),
    ("bh_surface_bump", lambda: FloatProperty(
        name="凹凸", min=-1.0, max=1.0, default=0.45, update=_on_param_update)),
    ("bh_surface_invert", lambda: BoolProperty(
        name="反相", default=False, update=_on_param_update)),
    ("bh_surface_image", lambda: PointerProperty(
        name="贴图", type=bpy.types.Image, update=_on_param_update)),
)

_CLASSES = (BLACKHOLE_OT_add, BLACKHOLE_OT_freeze_particles, BLACKHOLE_PT_panel, BLACKHOLE_PT_style_panel)


@bpy.app.handlers.persistent
def _on_depsgraph_update(scene, depsgraph):
    """Automatically restore default grey rock if a picked 碎石材质 was deleted."""
    for obj in bpy.data.objects:
        if is_v070(obj) and getattr(obj, "bh_debris_material", None) is None:
            FX.sync_debris_material(obj)


def register():
    for name, factory in _OBJECT_PROPS:
        setattr(bpy.types.Object, name, factory())
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    if _on_depsgraph_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph_update)


def unregister():
    if _on_depsgraph_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph_update)
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    for name, _ in reversed(_OBJECT_PROPS):
        if hasattr(bpy.types.Object, name):
            delattr(bpy.types.Object, name)
