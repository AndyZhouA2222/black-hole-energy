"""A static, ray-profiled energy source for Cycles."""
bl_info = {
    "name": "黑洞能源 · Black Hole",
    "author": "Codex",
    "version": (0, 1, 0),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 > 黑洞",
    "description": "带非对称辉光和可切换照明的黑洞能源",
    "category": "Add Mesh",
}

import bmesh
import bpy
from bpy.props import FloatProperty

SHELL = 1.055
BASE_WATTS = 320.0
TAG = "black_hole_010"
BRIGHT = "bh_brightness"
CLEAR = "bh_transparency"
LIGHT = "bh_illuminate"


def make_group():
    tree = bpy.data.node_groups.new("黑洞 · 径向光谱", "ShaderNodeTree")
    tree.interface.new_socket(name="表面", in_out="OUTPUT", socket_type="NodeSocketShader")

    def node(kind, label, x, y):
        n = tree.nodes.new(kind)
        n.label = label
        n.location = x, y
        return n

    def put(value, socket):
        if isinstance(value, bpy.types.NodeSocket):
            tree.links.new(value, socket)
        else:
            socket.default_value = value

    def math(op, a, b, label, x, y):
        n = node("ShaderNodeMath", label, x, y)
        n.operation = op
        put(a, n.inputs[0])
        put(b, n.inputs[1])
        return n.outputs[0]

    def ramp(value, stops, label, x, y):
        n = node("ShaderNodeValToRGB", label, x, y)
        n.width = 235
        put(value, n.inputs[0])
        colors = n.color_ramp
        colors.interpolation = "EASE"
        colors.elements.remove(colors.elements[1])
        for i, (position, rgb) in enumerate(stops):
            e = colors.elements.new(position) if i else colors.elements[0]
            e.position = position
            if isinstance(rgb, (int, float)):
                rgb = (rgb,) * 3
            e.color = (*rgb, 1)
        return n.outputs[0]

    def attr(key, label, x, y):
        n = node("ShaderNodeAttribute", label, x, y)
        n.attribute_type = "OBJECT"
        n.attribute_name = key
        return n.outputs["Fac"]

    geo = node("ShaderNodeNewGeometry", "着色法线与入射方向", 0, 650)
    dot = node("ShaderNodeVectorMath", "cos θ", 220, 650)
    dot.operation = "DOT_PRODUCT"
    put(geo.outputs["Normal"], dot.inputs[0])
    put(geo.outputs["Incoming"], dot.inputs[1])
    cos = dot.outputs["Value"]
    square = math("MULTIPLY", cos, cos, "cos² θ", 430, 650)
    sine2 = math("SUBTRACT", 1, square, "sin² θ", 620, 650)
    sine = math("SQRT", sine2, 0, "sin θ", 810, 650)
    b = math("MULTIPLY", sine, SHELL, "b · 以核心半径为单位", 1010, 650)
    # Resolve the narrow spectrum on an expanded ramp, from b=.93 to 1.055.
    start = .93
    offset = math("SUBTRACT", b, start, "光谱起点", 1220, 690)
    u = math("DIVIDE", offset, SHELL - start, "光谱坐标", 1420, 690)

    def spectrum(stops, name, x, y):
        return ramp(u, [((v-start)/(SHELL-start), color) for v, color in stops], name, x, y)

    # Linear RGB radiances, normalized to keep the editable ramp in [0, 1].
    def radiance(stops):
        return [(1 + (v-1)*.84 if v > 1 else v, tuple(c / 60 for c in rgb)) for v, rgb in stops]

    edges = radiance([
        (.930, (0, 0, 0)), (.966, (.021, .006, .045)),
        (.980, (.16, .038, .22)), (.986, (.57, .13, .52)),
        (.991, (.01, 1.90, 3.6)), (.994, (.04, 4.1, 4.4)),
        (.996, (24, 25, 31)), (1.000, (47, 41, 49)),
        (1.002, (10, 4.6, 12)), (1.004, (36, 23, 39)),
        (1.006, (14, 5.2, 18)), (1.009, (8.5, .10, 10.2)),
        (1.016, (5.8, .025, 7.5)), (1.030, (.9, .008, .67)),
        (1.043, (.036, .002, .045)),
        (SHELL, (0, 0, 0))])
    cyan = spectrum(edges, "内缘青蓝色段", 1660, 1050)
    violet_edges = list(edges)
    violet_edges[3:6] = radiance([(.986, (1.16, .11, 1.0)), (.991, (2.8, .25, 3.05)),
                                  (.994, (6.2, .56, 6.9))])
    violet = spectrum(violet_edges, "内缘粉紫色段", 1660, 770)

    tex = node("ShaderNodeTexCoord", "球体局部坐标", 800, 120)
    xyz = node("ShaderNodeSeparateXYZ", "局部方向", 1020, 100)
    put(tex.outputs["Object"], xyz.inputs[0])
    phase = math("ADD", xyz.outputs["X"], .55, "虹彩方位", 1230, 410)
    phase = ramp(phase, [(.24, 0), (.57, 1), (.85, .65)], "青紫过渡", 1650, 490)
    hue = node("ShaderNodeMixRGB", "方位虹彩", 1960, 810)
    put(phase, hue.inputs[0])
    put(cyan, hue.inputs[1])
    put(violet, hue.inputs[2])
    band = hue.outputs[0]
    local_z = math("MULTIPLY", xyz.outputs["Z"], .5, "方向半程", 1220, 150)
    direction = math("ADD", local_z, .5, "−Z → +Z", 1420, 150)
    fall = ramp(direction, [(0, 0), (.28, .0002), (.5, .012), (.72, .31), (.96, 1)],
                "下侧消隐 · 上侧最亮", 1660, 240)
    bright = attr(BRIGHT, "物体 · 亮度", 1680, -40)
    gain = math("MULTIPLY", fall, bright, "定向亮度", 1950, 320)
    gain = math("MULTIPLY", gain, 60, "光谱辐亮度", 2160, 320)
    rim = node("ShaderNodeEmission", "光环", 2370, 680)
    put(band, rim.inputs[0])
    # Grain modulation below is limited to the colored inner shoulder.

    mask = spectrum([(.930, 1), (.994, 1), (1.005, 0)], "核心覆盖率", 1660, -350)
    clear = attr(CLEAR, "物体 · 内部透明度", 1660, -640)
    opacity = math("SUBTRACT", 1, clear, "内部不透明度", 1950, -540)
    weight = math("MULTIPLY", mask, opacity, "暗部覆盖", 2160, -450)
    tint = ramp(b, [(0, (.045, .028, .028)), (.84, (.045, .028, .032)),
                    (.96, (.056, .033, .066)), (1, (.13, .064, .15))],
                "棕紫内核 → 淡紫边缘", 1660, -930)
    grain = node("ShaderNodeTexNoise", "物体空间 · 细颗粒", 1220, -1240)
    put(tex.outputs["Object"], grain.inputs["Vector"])
    grain.inputs["Scale"].default_value = 720
    grain.inputs["Detail"].default_value = 1.2
    shoulder = spectrum([(.93, 0), (.976, 0), (.985, 1), (.990, .8), (.994, 0)],
                        "内缘颗粒遮罩", 1930, 1400)
    mottling = math("SUBTRACT", grain.outputs["Fac"], .50, "细粒起伏", 1930, 1110)
    mottling = math("MULTIPLY", mottling, 2.45, "内缘颗粒强度", 2150, 1100)
    mottling = math("MULTIPLY", shoulder, mottling, "局限于内缘", 2340, 1250)
    mottling = math("ADD", mottling, 1, "颗粒增益", 2530, 1250)
    put(math("MULTIPLY", gain, mottling, "光环辐亮度", 2740, 1100), rim.inputs[1])
    strength = math("MULTIPLY", grain.outputs["Fac"], .48, "颗粒对比", 1660, -1250)
    strength = math("ADD", strength, .76, "内部明暗", 1950, -1250)
    body = node("ShaderNodeEmission", "内核底色", 2370, -900)
    put(tint, body.inputs[0])
    put(math("MULTIPLY", strength, weight, "内核显色", 2160, -990), body.inputs[1])
    transparent = node("ShaderNodeBsdfTransparent", "透过背景", 2360, -90)
    extinct = node("ShaderNodeBsdfTransparent", "消光", 2360, -260)
    extinct.inputs[0].default_value = (0, 0, 0, 1)
    mix = node("ShaderNodeMixShader", "连续透射率", 2580, -200)
    put(weight, mix.inputs[0])
    put(transparent.outputs[0], mix.inputs[1])
    put(extinct.outputs[0], mix.inputs[2])
    interior = node("ShaderNodeAddShader", "透射与内核", 2800, -220)
    put(mix.outputs[0], interior.inputs[0])
    put(body.outputs[0], interior.inputs[1])
    surface = node("ShaderNodeAddShader", "叠加边光", 3020, 400)
    put(interior.outputs[0], surface.inputs[0])
    put(rim.outputs[0], surface.inputs[1])
    face = node("ShaderNodeMixShader", "背面全透明", 3230, 380)
    put(geo.outputs["Backfacing"], face.inputs[0])
    put(surface.outputs[0], face.inputs[1])
    put(transparent.outputs[0], face.inputs[2])
    put(face.outputs[0], node("NodeGroupOutput", "表面", 3440, 380).inputs[0])
    return tree


def shared_material():
    for mat in bpy.data.materials:
        if mat.get(TAG) and mat.library is None:
            return mat
    mat = bpy.data.materials.new("黑洞 · 能源表面")
    mat[TAG] = True
    mat.use_nodes = True
    mat.cycles.emission_sampling = "NONE"
    tree = mat.node_tree
    tree.nodes.clear()
    group = tree.nodes.new("ShaderNodeGroup")
    group.node_tree = make_group()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.target = "CYCLES"
    out.location.x = 240
    tree.links.new(group.outputs[0], out.inputs["Surface"])
    return mat


def drive(owner, path, sphere, expression, **sources):
    d = owner.driver_add(path).driver
    for name, data_path in sources.items():
        var = d.variables.new()
        var.name = name
        var.type = "SINGLE_PROP"
        var.targets[0].id = sphere
        var.targets[0].data_path = data_path
    d.expression = expression


def diameter(obj):
    return abs(obj.scale.x) * 2


def set_diameter(obj, value):
    obj.scale = (value * .5,) * 3


def sphere_for(obj):
    if obj and obj.type == "LIGHT" and obj.get(TAG):
        obj = obj.parent
    return obj if obj and obj.type == "MESH" and obj.get(TAG) else None


class BLACKHOLE_OT_add(bpy.types.Operator):
    bl_idname = "mesh.add_black_hole"
    bl_label = "添加黑洞"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        mesh = bpy.data.meshes.new("黑洞 · 单位球")
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=192, v_segments=96, radius=1)
        for v in bm.verts:
            v.co.normalize()
        for f in bm.faces:
            f.smooth = True
        bm.to_mesh(mesh)
        bm.free()
        sphere = bpy.data.objects.new("黑洞能源", mesh)
        context.collection.objects.link(sphere)
        sphere.location = context.scene.cursor.location
        set_diameter(sphere, 1.6)
        sphere[TAG] = True
        sphere[BRIGHT] = 1.0
        sphere.id_properties_ui(BRIGHT).update(min=0, soft_max=4, description="光环与点光源的共同亮度")
        sphere[CLEAR] = .012
        sphere.id_properties_ui(CLEAR).update(min=0, max=1, description="透过核心的背景比例")
        sphere[LIGHT] = True
        sphere.visible_diffuse = sphere.visible_shadow = sphere.visible_volume_scatter = False
        mesh.materials.append(shared_material())

        lamp = bpy.data.lights.new("黑洞 · 淡紫光", "POINT")
        lamp.color = (1.0, .46, .82)
        light = bpy.data.objects.new("黑洞 · 周围照明", lamp)
        context.collection.objects.link(light)
        light.parent = sphere
        light[TAG] = True
        drive(lamp, "energy", sphere, f"{BASE_WATTS} * bright * r * r", bright=f'["{BRIGHT}"]', r="scale[0]")
        drive(lamp, "shadow_soft_size", sphere, f"abs(r) / {SHELL}", r="scale[0]")
        for path in ("hide_viewport", "hide_render"):
            drive(light, path, sphere, "1 - enabled", enabled=f'["{LIGHT}"]')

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
            layout.prop(obj, "bh_diameter", text="直径")
            layout.prop(obj, f'["{BRIGHT}"]', text="亮度")
            layout.prop(obj, f'["{CLEAR}"]', text="内部透明度", slider=True)
            layout.prop(obj, f'["{LIGHT}"]', text="照亮周围")
            layout.label(text="旋转物体可改变光环亮的一侧")


def register():
    bpy.types.Object.bh_diameter = FloatProperty(
        name="直径", unit="LENGTH", min=.0001, soft_max=10, get=diameter, set=set_diameter)
    bpy.utils.register_class(BLACKHOLE_OT_add)
    bpy.utils.register_class(BLACKHOLE_PT_panel)


def unregister():
    bpy.utils.unregister_class(BLACKHOLE_PT_panel)
    bpy.utils.unregister_class(BLACKHOLE_OT_add)
    del bpy.types.Object.bh_diameter

