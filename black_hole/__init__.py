"""Static accretion disk and single-entry Cycles deflection shell."""
bl_info = {
    "name": "黑洞能源 · Black Hole",
    "author": "Codex",
    "version": (0, 3, 0),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 > 黑洞",
    "description": "引力透镜、粉紫吸积盘和可切换照明",
    "category": "Add Mesh",
}

import math
import bmesh
import bpy
from bpy.props import FloatProperty

DEFAULT_DIAMETER = 1.6
CORE_SHELL = 1.105
DISK_IN, DISK_FADE, DISK_OUT = 1.30, 10.0, 10.35
LENS, K, TAPER_START = 10.6, 2.0, 7.1
DEFAULT_GRAVITY = .60
IOR = 1.6
# Root scale is the nominal visible radius. Mesh coordinates are in that space.
VISIBLE = 8.05
BASE_WATTS = 320.0
TAG = "black_hole_010"
ROLE = "bh_role_030"
MATERIAL_TAG = "black_hole_optics_030"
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

    def impact(self, geo, radius):
        m = self.scalar
        cos = self.vector("DOT_PRODUCT", geo.outputs["Normal"], geo.outputs["Incoming"])
        sin = m("SQRT", m("MAXIMUM", 0, m("SUBTRACT", 1, m("MULTIPLY", cos, cos))))
        return m("MULTIPLY", sin, radius)


def core_shader(g):
    m = g.scalar
    geo = g.node("ShaderNodeNewGeometry", "核心交点")
    b = g.impact(geo, CORE_SHELL)
    u = m("MULTIPLY", m("SUBTRACT", b, .939), 7.2)
    color = g.ramp(u, [(0,0),(.19,(0,.012,.023)),(.32,(.02,.32,.51)),
                       (.41,(.80,.92,1)),(.46,(1,.92,.97)),(.55,(.90,.17,.40)),
                       (.69,(.20,.016,.14)),(.85,(.024,.004,.036)),(1,0)], "青 · 白 · 粉 · 淡紫")
    mask = g.ramp(u, [(0,1),(.41,1),(.49,0)], "核心轮廓")
    opacity = m("MULTIPLY", mask, m("SUBTRACT", 1, g.attribute(CLEAR)))
    trans = g.shader("BsdfTransparent", "透过")
    tint = g.ramp(b, [(0,(.00042,.00016,.00056)),(.86,(.0006,.00022,.00085)),
                      (1,(.0018,.0006,.0025))], "近黑紫")
    body = g.shader("MixShader", "核心覆盖", opacity, trans, g.shader("Emission", "内核", tint, 1))
    ring = g.shader("Emission", "细环", color, m("MULTIPLY", g.attribute(BRIGHT), 14))
    return g.shader("MixShader", "只绘正面", geo.outputs["Backfacing"],
                    g.shader("AddShader", "边光", body, ring), trans)


def disk_shader(g):
    m, v = g.scalar, g.vector
    geo = g.node("ShaderNodeNewGeometry", "真实盘面交点")
    p = geo.outputs["Position"]
    center = g.node("ShaderNodeObjectInfo", "盘心").outputs["Location"]
    eye = g.transform((0,0,0), "CAMERA", "WORLD")
    facing = v("DOT_PRODUCT", v("SUBTRACT", p, center), v("SUBTRACT", eye, center))
    far = m("LESS_THAN", facing, 0)
    local = g.transform(p, "WORLD", "OBJECT")
    planar = v("MULTIPLY", local, (1,1,0))
    r = m("MULTIPLY", v("LENGTH", planar), VISIBLE)
    unit = v("NORMALIZE", planar)
    orbit = v("SCALE", unit, 1.20)
    xy = g.node("ShaderNodeSeparateXYZ", "盘面方位", [(0,unit)])
    y = xy.outputs["Y"]
    # A tapered inner emission edge opens a gap at the crown. The smaller
    # bright radius at the ansae lets the streams turn close to the shadow.
    inner = m("ADD", DISK_IN, m("MULTIPLY", 3.35, m("MULTIPLY",y,y)))
    depth = v("DOT_PRODUCT", v("NORMALIZE",v("SUBTRACT",p,center)),
                             v("NORMALIZE",v("SUBTRACT",center,eye)))
    feather = g.ramp(depth, [(0,0),(.085,.14),(.30,1)], "后半盘边缘渐隐")
    def noise(radial_frequency, label):
        n = g.node("ShaderNodeTexNoise", label, [("Vector",orbit),
                   ("W",m("MULTIPLY", r, radial_frequency)),("Scale",1),("Detail",.6)],
                   noise_dimensions="4D")
        return n.outputs["Fac"]
    warp = m("MULTIPLY", noise(.85,"轨道缓变"), 2.8)
    # Localised elliptical swirls on both shoulders transition back into
    # circular orbits away from the turn. Coordinates close at the angle seam.
    sx = m("MULTIPLY", r, m("ABSOLUTE",xy.outputs["X"]))
    sy = m("MULTIPLY", r, y)
    dx = m("SUBTRACT", sx, 2.85)
    dy = m("MULTIPLY", m("SUBTRACT", sy, 1.15), .65)
    rho = m("SQRT", m("ADD", m("MULTIPLY",dx,dx), m("MULTIPLY",dy,dy)))
    swirl = g.ramp(m("DIVIDE", rho, 1.65), [(0,1),(.45,.80),(1,0)], "两侧回旋")
    stream = m("ADD",r,m("MULTIPLY",swirl,m("SUBTRACT",m("ADD",2.85,rho),r)))
    wave = m("SINE", m("ADD", m("MULTIPLY", stream, 13.8), warp))
    strands = m("ADD", noise(2.1,"轨道长丝"), m("MULTIPLY", wave, .27))
    filament = g.ramp(strands, [(.22,.002),(.44,.014),(.53,.07),(.62,.56),(.73,1)], "细丝与暗隙")
    outer = m("ADD", 7.25, m("MULTIPLY", DISK_FADE-7.25, m("MULTIPLY",y,y)))
    u = m("DIVIDE", m("SUBTRACT", r, inner), m("SUBTRACT", outer, inner))
    envelope = g.ramp(u, [(0,0),(.042,.74),(.095,1),(.56,.85),(.86,.46),(1,0)], "内缘与外晕")
    color = g.ramp(u, [(0,(1,.63,.78)),(.32,(1,.24,.57)),(.72,(.65,.21,.75)),
                       (1,(.35,.22,.82))], "珠粉至淡紫")
    power = m("MULTIPLY", m("MULTIPLY", envelope, filament), m("MULTIPLY", g.attribute(BRIGHT), 3.25))
    em = g.shader("Emission", "双面盘丝", color, m("MULTIPLY", power, m("MULTIPLY", far, feather)))
    return g.shader("AddShader", "透过与自发光", g.shader("BsdfTransparent","透过"), em)


def lens_shader(g):
    m, v = g.scalar, g.vector
    geo = g.node("ShaderNodeNewGeometry", "壳面入射")
    normal, inc = geo.outputs["Normal"], geo.outputs["Incoming"]
    d = v("SCALE", inc, -1)
    b = g.impact(geo, LENS)
    edge = m("DIVIDE", m("SUBTRACT", b, TAPER_START), LENS-TAPER_START)
    taper = g.ramp(edge, [(0,1),(1,0)], "边缘平滑归零")
    alpha = m("MULTIPLY", taper, m("DIVIDE", m("MULTIPLY", g.attribute(GRAVITY), K),
                                      m("MAXIMUM", b, 1)))
    # Rays aimed inside the capture cone may approach the centre, never overshoot it.
    alpha = m("MINIMUM", alpha, m("ARCSINE", m("DIVIDE", b, LENS)))
    alpha = m("MINIMUM", alpha, .78)
    inward = v("SCALE", normal, -1)
    tangent = v("NORMALIZE", v("SUBTRACT", inward, v("SCALE", d, v("DOT_PRODUCT", inward, d))))
    bent = v("ADD", v("SCALE", d, m("COSINE",alpha)), v("SCALE", tangent, m("SINE",alpha)))
    snell = v("NORMALIZE", v("SUBTRACT", d, v("SCALE", bent, IOR)))
    refraction = g.node("ShaderNodeBsdfRefraction", "入壳单次折射",
                        [("Color",(1,1,1,1)),("Roughness",0),("IOR",IOR),("Normal",snell)])
    eye = g.transform((0,0,0), "CAMERA", "OBJECT")
    inside = m("LESS_THAN", v("LENGTH", eye), LENS/VISIBLE)
    straight = m("MAXIMUM", geo.outputs["Backfacing"], inside)
    straight = m("MAXIMUM", straight, m("LESS_THAN", taper, .00001))
    return g.shader("MixShader", "出壳与壳内相机直通", straight, refraction.outputs[0],
                    g.shader("BsdfTransparent","出射"))


def shared_material(role, name, builder):
    label = "黑洞 · " + name + " 0.3"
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
    if obj and (obj.get(ROLE) or (obj.type == "LIGHT" and obj.get(TAG))):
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


def annulus():
    # A thin, closed lenticular cross-section gives tangential rays a surface
    # at either lip. Both faces carry half the optically thin disk emission.
    n, rings = 256, 42
    verts = []
    for j in range(rings):
        t = math.tau*j/rings
        r = .5*(DISK_OUT+DISK_IN) + .5*(DISK_OUT-DISK_IN)*math.cos(t)
        z = .16*math.sin(t)
        for i in range(n):
            a = math.tau*i/n
            verts.append((r*math.cos(a)/VISIBLE, r*math.sin(a)/VISIBLE, z/VISIBLE))
    faces = [(j*n+i, j*n+(i+1)%n, ((j+1)%rings)*n+(i+1)%n, ((j+1)%rings)*n+i)
             for j in range(rings) for i in range(n)]
    mesh = bpy.data.meshes.new("黑洞 · 薄盘")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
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
        sphere.id_properties_ui(GRAVITY).update(min=0, max=1, description="使后半盘的像拱起")
        sphere[LIGHT] = True

        disk = mesh_object("吸积盘", annulus(), "disk", disk_shader, sphere)
        shell = mesh_object("引力壳", ball("黑洞 · 透镜", LENS), "lens", lens_shader, sphere)
        shell.display_type = "WIRE"
        shell.hide_select = True
        for child,key in [(disk,BRIGHT),(shell,GRAVITY)]:
            child[key] = sphere[key]
            drive(child, f'["{key}"]', sphere, "value", value=f'["{key}"]')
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
            layout.label(text="旋转物体可改变盘面角度" if GRAVITY in obj else "旋转物体可改变光环亮的一侧")


def register():
    bpy.types.Object.bh_diameter = FloatProperty(
        name="直径", unit="LENGTH", min=.0001, soft_max=5, get=diameter, set=set_diameter)
    bpy.utils.register_class(BLACKHOLE_OT_add)
    bpy.utils.register_class(BLACKHOLE_PT_panel)


def unregister():
    bpy.utils.unregister_class(BLACKHOLE_PT_panel)
    bpy.utils.unregister_class(BLACKHOLE_OT_add)
    del bpy.types.Object.bh_diameter