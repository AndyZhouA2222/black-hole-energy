"""View-ray strand band and a background-only Cycles deflection shell."""
bl_info = {
    "name": "黑洞能源 · Black Hole",
    "author": "Codex",
    "version": (0, 4, 0),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 > 黑洞",
    "description": "粉紫环丝、背景引力偏折和可切换照明",
    "category": "Add Mesh",
}

import bmesh
import bpy
from bpy.props import FloatProperty

DEFAULT_DIAMETER = 1.6
# b is ray distance in black-disc radii. The mesh ends at the widest glow.
BAND_WIDTH, WIDTH_VARIATION = .355, .075
VISIBLE = 1 + BAND_WIDTH  # Opposite angular widths sum to twice this radius.
CORE_SHELL = VISIBLE + WIDTH_VARIATION
LENS, K = 2.32, .26
BEND_START, BEND_FULL, TAPER_START = 1.50, 1.80, 1.92
DEFAULT_GRAVITY = .32
IOR = 1.6
BASE_WATTS = 320.0
TAG = "black_hole_010"
ROLE = "bh_role_040"
MATERIAL_TAG = "black_hole_optics_040"
BRIGHT, CLEAR, LIGHT, GRAVITY = "bh_brightness", "bh_transparency", "bh_illuminate", "bh_gravity"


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
        return self.node("ShaderNodeMath", op, [(0,a),(1,b)], operation=op).outputs[0]

    def vector(self, op, a, b=None):
        inputs = [(0,a)]
        if b is not None:
            inputs.append((3 if op == "SCALE" else 1, b))
        n = self.node("ShaderNodeVectorMath", op, inputs, operation=op)
        return n.outputs["Value" if op in {"DOT_PRODUCT","LENGTH"} else "Vector"]

    def ramp(self, value, stops, label):
        n = self.node("ShaderNodeValToRGB", label, [(0,value)])
        n.width = 220
        ramp = n.color_ramp
        ramp.interpolation = "EASE"
        ramp.elements.remove(ramp.elements[1])
        for i,(pos,rgb) in enumerate(stops):
            e = ramp.elements.new(pos) if i else ramp.elements[0]
            e.position = pos
            if isinstance(rgb, (int,float)):
                rgb = (rgb,)*3
            e.color = (*rgb,1)
        return n.outputs[0]

    def attribute(self, key):
        return self.node("ShaderNodeAttribute", key, attribute_type="OBJECT", attribute_name=key).outputs["Fac"]

    def shader(self, kind, label, *values):
        return self.node("ShaderNode" + kind, label, list(enumerate(values))).outputs[0]

    def transform(self, value, src, dst, mode="POINT"):
        return self.node("ShaderNodeVectorTransform", src + " → " + dst, [(0,value)],
                         vector_type=mode, convert_from=src, convert_to=dst).outputs[0]

    def ray_coordinates(self, geo):
        """Closest point on the view ray to the origin, in local mesh units."""
        v = self.vector
        p = self.transform(geo.outputs["Position"], "WORLD", "OBJECT")
        d = v("NORMALIZE", self.transform(geo.outputs["Incoming"], "WORLD", "OBJECT", "VECTOR"))
        closest = v("SUBTRACT", p, v("SCALE", d, v("DOT_PRODUCT", p, d)))
        return self.scalar("MULTIPLY", v("LENGTH", closest), VISIBLE), closest


def core_shader(g):
    m, v = g.scalar, g.vector
    geo = g.node("ShaderNodeNewGeometry", "正面交点")
    b, closest = g.ray_coordinates(geo)
    radial = v("NORMALIZE", closest)
    side = v("DOT_PRODUCT", radial, (-.45, 0, .893))
    width = m("ADD", BAND_WIDTH, m("MULTIPLY", WIDTH_VARIATION, side))
    u = m("DIVIDE", m("SUBTRACT", b, 1), width)
    orbit = v("SCALE", radial, 1.16)

    def noise(w, label):
        return g.node("ShaderNodeTexNoise", label, [("Vector", orbit), ("W", w),
                      ("Scale", 1), ("Detail", .35)], noise_dimensions="4D").outputs["Fac"]

    # Slow angular drift moves ridges together. Faster radial noise varies their
    # spacing and interrupts individual ridges without opening an angular seam.
    drift = noise(m("MULTIPLY", u, 3.8), "轨道缓变")
    phase = m("ADD", m("MULTIPLY", u, 49), m("MULTIPLY", drift, 15))
    fine = noise(m("MULTIPLY", u, 15.5), "长丝疏密")
    signal = m("ADD", m("MULTIPLY", m("SINE", phase), .26), fine)
    lines = g.ramp(signal, [(.15,0),(.42,.015),(.56,.18),(.70,.9),(.84,1)], "锐利亮丝与暗隙")
    envelope = g.ramp(u, [(0,1),(.20,.92),(.55,.65),(.8,.34),(1,0)], "向外渐隐")
    # Cover the background up to the black disc edge. The band adds only light.
    mask = m("LESS_THAN", b, 1)
    trans = g.shader("BsdfTransparent", "透过")
    opacity = m("MULTIPLY", mask, m("SUBTRACT", 1, g.attribute(CLEAR)))
    body = g.shader("MixShader", "黑色内核与环外暗隙", opacity, trans,
                    g.shader("Emission", "内核", (.00042,.00016,.00056,1), 1))
    distance = m("ABSOLUTE", m("SUBTRACT", b, .914))
    ring = g.ramp(m("MULTIPLY", distance, 120), [(0,(.185,.153,.174)),
                  (.40,(.17,.14,.16)),(.90,0)], "内侧细环")
    color = g.ramp(u, [(0,(.74,.85,1)),(.075,(1,.80,.91)),(.34,(1,.37,.66)),
                       (.74,(.82,.24,.76)),(1,(.48,.26,.84))], "冷白 · 粉 · 淡紫")
    edge = g.ramp(u, [(0,1),(.025,.85),(.065,0)], "明亮内缘")
    hot = g.ramp(noise(m("MULTIPLY", u, 7.2), "丝束明暗"),
                 [(.26,.28),(.48,.68),(.65,1),(.85,1)], "局部渐弱")
    strands = m("MULTIPLY", lines, m("MULTIPLY", hot, 5.4))
    glow = m("ADD", .13, m("ADD", edge, strands))
    gain = m("MULTIPLY", m("ADD", 1.02, m("MULTIPLY", .32, side)), envelope)
    power = m("MULTIPLY", m("SUBTRACT", 1, mask), m("MULTIPLY", gain, glow))
    combined = v("ADD", ring, v("SCALE", color, power))
    light = g.shader("Emission", "环和丝带", combined, g.attribute(BRIGHT))
    return g.shader("MixShader", "只绘正面", geo.outputs["Backfacing"],
                    g.shader("AddShader", "核心与环带", body, light), trans)


def lens_shader(g):
    m, v = g.scalar, g.vector
    geo = g.node("ShaderNodeNewGeometry", "壳面入射")
    normal, inc = geo.outputs["Normal"], geo.outputs["Incoming"]
    d = v("SCALE", inc, -1)
    b, _ = g.ray_coordinates(geo)
    edge = m("DIVIDE", m("SUBTRACT", b, TAPER_START), LENS-TAPER_START)
    taper = g.ramp(edge, [(0,1),(1,0)], "边缘平滑归零")
    start = m("DIVIDE", m("SUBTRACT", b, BEND_START), BEND_FULL-BEND_START)
    weight = m("MULTIPLY", taper, g.ramp(start, [(0,0),(1,1)], "环带外起弯"))
    alpha = m("MULTIPLY", weight, m("DIVIDE", m("MULTIPLY", g.attribute(GRAVITY), K),
                                      m("MAXIMUM", b, 1)))
    inward = v("SCALE", normal, -1)
    tangent = v("NORMALIZE", v("SUBTRACT", inward, v("SCALE", d, v("DOT_PRODUCT", inward, d))))
    bent = v("ADD", v("SCALE", d, m("COSINE",alpha)), v("SCALE", tangent, m("SINE",alpha)))
    snell = v("NORMALIZE", v("SUBTRACT", d, v("SCALE", bent, IOR)))
    refraction = g.node("ShaderNodeBsdfRefraction", "入壳单次折射",
                        [("Color",(1,1,1,1)),("Roughness",0),("IOR",IOR),("Normal",snell)])
    eye = g.transform((0,0,0), "CAMERA", "OBJECT")
    inside = m("LESS_THAN", v("LENGTH", eye), LENS/VISIBLE)
    straight = m("MAXIMUM", geo.outputs["Backfacing"], inside)
    straight = m("MAXIMUM", straight, m("LESS_THAN", weight, .00001))
    return g.shader("MixShader", "出壳与壳内相机直通", straight, refraction.outputs[0],
                    g.shader("BsdfTransparent","出射"))


def shared_material(role, name, builder):
    label = "黑洞 · " + name + " 0.4"
    original = bpy.data.materials.get(label)
    if original and original.library is None and original.get(MATERIAL_TAG) == role:
        return original
    for mat in bpy.data.materials:
        if mat.library is None and mat.get(MATERIAL_TAG) == role:
            return mat
    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    tree.interface.new_socket(name="表面", in_out="OUTPUT", socket_type="NodeSocketShader")
    g = Graph(tree)
    g.node("NodeGroupOutput", "表面", [(0,builder(g))])
    mat = bpy.data.materials.new(label)
    mat[MATERIAL_TAG] = role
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
    if obj and (obj.get(ROLE) or obj.get("bh_role_030") or (obj.type == "LIGHT" and obj.get(TAG))):
        obj = obj.parent
    return obj if obj and obj.type == "MESH" and obj.get(TAG) else None


def ball(name, radius):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=192, v_segments=96, radius=1)
    for vert in bm.verts:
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
        def mesh_object(name, mesh, role, builder, parent=None):
            obj = bpy.data.objects.new("黑洞 · "+name, mesh)
            context.collection.objects.link(obj)
            obj.parent = parent
            if parent:
                obj[ROLE] = role
            obj.visible_diffuse = obj.visible_shadow = obj.visible_volume_scatter = False
            mesh.materials.append(shared_material(role, name, builder))
            return obj

        sphere = mesh_object("能源", ball("黑洞 · 核心", CORE_SHELL), "core", core_shader)
        sphere.location = context.scene.cursor.location
        set_diameter(sphere, DEFAULT_DIAMETER)
        sphere[TAG] = True
        sphere[BRIGHT] = 1.0
        sphere.id_properties_ui(BRIGHT).update(min=0, soft_max=4)
        sphere[CLEAR] = 0.0
        sphere.id_properties_ui(CLEAR).update(min=0, max=1)
        sphere[GRAVITY] = DEFAULT_GRAVITY
        sphere.id_properties_ui(GRAVITY).update(min=0, max=1, description="使光环外的背景弯曲")
        sphere[LIGHT] = True

        shell = mesh_object("引力壳", ball("黑洞 · 透镜", LENS), "lens", lens_shader, sphere)
        shell.display_type = "WIRE"
        shell.hide_select = True
        shell[GRAVITY] = sphere[GRAVITY]
        drive(shell, f'["{GRAVITY}"]', sphere, "value", value=f'["{GRAVITY}"]')
        for path in ("hide_render","hide_viewport"):
            drive(shell, path, sphere, "g <= 0", g=f'["{GRAVITY}"]')

        lamp = bpy.data.lights.new("黑洞 · 淡紫光", "POINT")
        lamp.color = (1.0, .46, .82)
        light = bpy.data.objects.new("黑洞 · 周围照明", lamp)
        context.collection.objects.link(light)
        light.parent = sphere
        light[TAG] = True
        drive(lamp, "energy", sphere, f"{BASE_WATTS} * bright * r * r", bright=f'["{BRIGHT}"]', r="scale[0]")
        drive(lamp, "shadow_soft_size", sphere, f"abs(r) / {VISIBLE}", r="scale[0]")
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
            if GRAVITY in obj:
                layout.prop(obj, f'["{GRAVITY}"]', text="引力", slider=True)
            layout.prop(obj, f'["{LIGHT}"]', text="照亮周围")
            hint = "旋转物体可改变光环厚的一侧"
            if GRAVITY not in obj:
                hint = "旋转物体可改变光环亮的一侧"
            elif any(c.get("bh_role_030") for c in obj.children):
                hint = "旋转物体可改变盘面角度"
            layout.label(text=hint)


def register():
    bpy.types.Object.bh_diameter = FloatProperty(
        name="直径", unit="LENGTH", min=.0001, soft_max=5, get=diameter, set=set_diameter)
    bpy.utils.register_class(BLACKHOLE_OT_add)
    bpy.utils.register_class(BLACKHOLE_PT_panel)


def unregister():
    bpy.utils.unregister_class(BLACKHOLE_PT_panel)
    bpy.utils.unregister_class(BLACKHOLE_OT_add)
    del bpy.types.Object.bh_diameter