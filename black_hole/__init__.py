"""Camera-ray emission and single-pass Cycles deflection for a black hole."""
bl_info = {
    "name": "黑洞能源 · Black Hole",
    "author": "Codex",
    "version": (0, 7, 0),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 > 黑洞",
    "description": "多预设黑洞光环、自定义配色、引力扰动、体积雾、晶体面与碎石微尘",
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
    if obj and (obj.get(ROLE) or obj.get("bh_role_060") or obj.get("bh_role_050")
                or obj.get("bh_role_040") or obj.get("bh_role_030")
                or (obj.type == "LIGHT" and obj.get(TAG))):
        obj = obj.parent
    return obj if obj and obj.type == "MESH" and obj.get(TAG) else None


def is_v070(obj):
    return bool(obj and obj.get(VERSION_TAG))


def sync_black_hole(obj):
    """Push RNA property values into Cycles object attributes, style material, and child FX."""
    if not is_v070(obj):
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

    # Swap core material to the lean per-style shared material.
    mat = S.shared_core_material(obj.bh_ring_style)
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
    if _APPLYING_PRESET or not is_v070(obj):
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
        obj.bh_haze = data["haze"]
        obj.bh_sparkles = data["sparkles"]
        obj.bh_crystal = data["crystal"]
        obj.bh_debris = data["debris"]
        obj[P.LIGHT_MULT_ATTR] = float(data["light_strength"])
    finally:
        _APPLYING_PRESET = False
    sync_black_hole(obj)


def _on_param_update(obj, context):
    if _APPLYING_PRESET or not is_v070(obj):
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
        core_mesh = ball("黑洞 · 核心", CONTACT_B, CORE_SHELL, CARRIER)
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
        for path in ("hide_render", "hide_viewport"):
            S.drive(shell, path, sphere, "g <= 0", g=f'["{GRAVITY}"]')

        lamp = bpy.data.lights.new("黑洞 · 接触与环境光", "POINT")
        lamp.cycles.use_multiple_importance_sampling = False
        S.light_profile(lamp, sphere)
        light = bpy.data.objects.new("黑洞 · 周围照明", lamp)
        context.collection.objects.link(light)
        light.visible_camera = light.visible_glossy = light.visible_transmission = False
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
            sphere.bh_haze = d["haze"]
            sphere.bh_sparkles = d["sparkles"]
            sphere.bh_crystal = d["crystal"]
            sphere.bh_debris = d["debris"]
            sphere.bh_disturbance = "NONE"
            sphere[P.LIGHT_MULT_ATTR] = float(d["light_strength"])
        finally:
            _APPLYING_PRESET = False
        sync_black_hole(sphere)

        for selected in context.selected_objects:
            selected.select_set(False)
        sphere.select_set(True)
        context.view_layer.objects.active = sphere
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
        layout.prop(obj, "bh_color_scheme", text="配色")

        col = layout.column(align=True)
        col.enabled = (obj.bh_color_scheme == "CUSTOM")
        col.prop(obj, "bh_main_color", text="主色")
        col.prop(obj, "bh_glow_color", text="辉光色")
        col.prop(obj, "bh_inner_color", text="内部色")

        layout.separator()
        layout.prop(obj, "bh_haze", text="体积雾")
        layout.prop(obj, "bh_sparkles", text="闪光微尘")
        layout.prop(obj, "bh_crystal", text="晶体面")
        layout.prop(obj, "bh_debris", text="碎石")
        row = layout.row()
        row.enabled = bool(obj.bh_debris)
        row.prop(obj, "bh_debris_material", text="碎石材质")

        layout.separator()
        layout.prop(obj, "bh_disturbance", text="扰动")


_OBJECT_PROPS = (
    ("bh_diameter", lambda: FloatProperty(
        name="直径", unit="LENGTH", min=.0001, soft_max=5, get=diameter, set=set_diameter)),
    ("bh_preset", lambda: EnumProperty(
        name="预设", items=P.PRESETS, default="ENERGY_DOME", update=_on_preset_update)),
    ("bh_ring_style", lambda: EnumProperty(
        name="光环样式", items=P.RING_STYLES, default="SPLIT", update=_on_param_update)),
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
    ("bh_disturbance", lambda: EnumProperty(
        name="扰动", items=P.DISTURBANCES, default="NONE", update=_on_param_update)),
)

_CLASSES = (BLACKHOLE_OT_add, BLACKHOLE_PT_panel, BLACKHOLE_PT_style_panel)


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
