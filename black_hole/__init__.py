"""Camera-ray emission and single-pass Cycles deflection for a black hole."""
bl_info = {
    "name": "黑洞能源 · Black Hole",
    "author": "Codex",
    "version": (0, 6, 0),
    "blender": (4, 0, 0),
    "location": "3D 视图 > 侧栏 > 黑洞",
    "description": "粉紫环丝、背景引力偏折和可切换照明",
    "category": "Add Mesh",
}

import math
import bmesh
import bpy
from bpy.props import FloatProperty

DEFAULT_DIAMETER = 1.6
# Lengths below are in units of the dark-disc radius.
BAND_WIDTH, WIDTH_VARIATION = .047, .020
CREST = 1.12
HALO = .065
VISIBLE = CREST + HALO
CORE_SHELL = 1.33
LENS, K, TAPER_START = 1.72, .105, 1.34
# Adjacent optical surfaces put both deflections at the same depth. The
# slightly nearer main carrier makes the wall mapping increase at the join.
CARRIER = LENS + .002
DEFAULT_GRAVITY = .32
DEFAULT_CLEAR = .12  # slider value; the shader uses its cube (.12**3 ~ .0017)
DEFAULT_RING_ANGLE = 225.0  # picture-space angle (deg): 0 = top, clockwise
DEFAULT_RING_THICKNESS = 1.0
CONTACT_B = 1.13
LAMP_B = 1.40
IOR = 1.6
BASE_WATTS = 320.0
TAG = "black_hole_010"
ROLE = "bh_role_060"
MATERIAL_TAG = "black_hole_optics_060"
BRIGHT, CLEAR, LIGHT, GRAVITY = "bh_brightness", "bh_transparency", "bh_illuminate", "bh_gravity"
RING_ANGLE, RING_THICKNESS = "bh_ring_angle", "bh_ring_thickness"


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


def dispersion(g, b, fan, cross, thickness):
    """Add coloured radiance in linear RGB before Cycles applies the view transform."""
    m, v = g.scalar, g.vector
    t = m("MAXIMUM", thickness, .05)
    radial = m("DIVIDE", m("SUBTRACT", b, CREST), t)

    def lobe(delta, width, label):
        # Compact approximation to a Gaussian, width measured at half maximum.
        x = m("DIVIDE", m("ABSOLUTE", delta), m("MULTIPLY", 3, width))
        return g.ramp(x, [(0,1),(.16,.85),(.333,.50),(.55,.15),(.78,.022),(1,0)], label)

    total = (0,0,0)
    # Outer white-pink stays on the circle (offset ~0); inner spectral threads
    # peel progressively inward on the limited split segment, staying thin and saturated.
    # Tight (fan=0): all 7 overlap near r=0 and sum to an incandescent white core.
    # Split (fan=1): outer cyan lip + vivid pink/magenta ribbon, a clean translucent valley,
    # then a crisp glowing cyan -> emerald -> yellow-green inner arc.
    for name, tight_off, split_off, tight_w, split_w, e_tight, e_split, rgb in [
        ("天青外丝",  .0015,  .0085, .0026, .0020,  5.5,  4.2, (.01, .76, 1.0)),
        ("白粉主芯",  .0000,  .0000, .0038, .0026, 15.0,  6.2, (1.0, .30, .70)),
        ("玫红主带",  .0004, -.0078, .0040, .0036, 13.0,  8.8, (1.0, .01, .34)),
        ("丁香紫丝", -.0016, -.0168, .0036, .0025,  8.5,  3.6, (.68, .10, 1.0)),
        ("冰蓝细丝", -.0032, -.0255, .0034, .0022,  6.5,  2.0, (.10, .50, 1.0)),
        ("青光细线", -.0040, -.0510, .0034, .0022,  8.0,  4.8, (.005, .94, .98)),
        ("黄绿内线", -.0028, -.0635, .0032, .0021,  8.0,  5.0, (.32, 1.0, .01)),
    ]:
        off = m("ADD", tight_off, m("MULTIPLY", split_off - tight_off, fan))
        width = m("ADD", tight_w, m("MULTIPLY", split_w - tight_w, fan))
        energy = m("ADD", e_tight, m("MULTIPLY", e_split - e_tight, fan))
        weight = m("MULTIPLY", energy, lobe(m("SUBTRACT", radial, off), width, name))
        total = v("ADD", total, v("SCALE", rgb, weight))

    # Razor-thin pale highlight striations riding inside the outer pink ribbon on the split arc.
    for offset, rgb in [(-.0022, (1.0, .90, 1.15)), (-.0108, (.65, .88, 1.25))]:
        ridge = lobe(m("SUBTRACT", radial, m("MULTIPLY", offset, fan)), .0012, "粉带内的高光")
        total = v("ADD", total, v("SCALE", rgb, m("MULTIPLY", m("MULTIPLY", fan, 2.4), ridge)))

    # Soft additive glow sheaths around the outer pink ribbon and inner cyan-green arc.
    pink_sheath = lobe(m("SUBTRACT", radial, m("MULTIPLY", -.0045, fan)), .011, "粉带柔光")
    total = v("ADD", total, v("SCALE", (1.0, .04, .44), m("MULTIPLY", m("MULTIPLY", fan, 2.1), pink_sheath)))
    green_sheath = lobe(m("SUBTRACT", radial, m("MULTIPLY", -.0575, fan)), .0085, "绿线柔光")
    total = v("ADD", total, v("SCALE", (.05, .98, .28), m("MULTIPLY", m("MULTIPLY", fan, 1.1), green_sheath)))

    # Soft outer additive glow stays active around the whole circle (vivid pink-magenta on split too).
    outer_distance = m("MAXIMUM", radial, m("MULTIPLY", radial, -2.6))
    halo = g.ramp(m("DIVIDE", outer_distance, HALO),
                  [(0,1),(.15,.70),(.42,.19),(.70,.033),(1,0)], "贴边外晕")
    halo_col = v("ADD", v("SCALE", (6.6, .44, 2.35), m("SUBTRACT", 1, fan)),
                        v("SCALE", (6.2, .08, 2.55), fan))
    total = v("ADD", total, v("SCALE", halo_col, halo))

    # Inner soft haze: violet on the tight rim, shifting gently with the inner green arc on split.
    inner = m("SUBTRACT", radial, m("MULTIPLY", -.0635, fan))
    inside_distance = m("MAXIMUM", m("MULTIPLY", inner, -1), m("MULTIPLY", inner, 2))
    haze = g.ramp(m("DIVIDE", inside_distance, .095),
                  [(0,1),(.17,.69),(.40,.24),(.73,.045),(1,0)], "内侧紫雾")
    haze_col = v("ADD", v("SCALE", (.34, .30, 1.0), m("SUBTRACT", 1, fan)),
                        v("SCALE", (.05, .36, .14), fan))
    total = v("ADD", total, v("SCALE", haze_col, haze))

    # Crisp cyan/violet inner fringe on the tight rim, with gentle hue drift along the arc.
    ice = lobe(m("ADD", radial, .008), .0080, "冰青内肩")
    fringe = g.ramp(m("ADD", .5, m("MULTIPLY", cross, .5)),
                    [(0,(.90,.14,.56)),(.44,(.28,.32,.92)),(.63,(.015,.90,1)),(1,(.52,.18,.98))],
                    "沿弧变色的内肩")
    total = v("ADD", total, v("SCALE", fringe, m("MULTIPLY", 4.4, m("MULTIPLY", ice, m("SUBTRACT", 1, fan)))))
    return total


def contact_hue(g, direction, signed):
    # Variation along the shell keeps both blue and pink visible on the
    # exposed (outer) half of a crossing. The radial shift ties them together.
    x = g.node("ShaderNodeSeparateXYZ","接触方位",[(0,direction)]).outputs["X"]
    azimuth = g.scalar("SINE",g.scalar("MULTIPLY",x,6.4))
    fac = g.scalar("ADD",.5,g.scalar("ADD",g.scalar("MULTIPLY",signed,11),
                                       g.scalar("MULTIPLY",azimuth,.76)))
    return g.ramp(fac,[(0,(.025,.007,1)),(.47,(.42,.002,1)),(1,(1,.002,.14))],"蓝紫到品红")


def core_shader(g):
    m, v = g.scalar, g.vector
    geo = g.node("ShaderNodeNewGeometry", "正面交点")
    b, closest = g.ray_coordinates(geo)
    radial = v("NORMALIZE", closest)

    # Picture-space direction of the ray around the black hole's centre.
    # Camera space has +X right and +Y up; 0 deg = top (+Y), increasing clockwise.
    closest_cam = g.transform(closest, "OBJECT", "CAMERA", "VECTOR")
    cam_xy = g.node("ShaderNodeSeparateXYZ", "画面方位", [(0, closest_cam)])
    rx, ry = cam_xy.outputs["X"], cam_xy.outputs["Y"]
    rlen = m("MAXIMUM", m("SQRT", m("ADD", m("MULTIPLY", rx, rx), m("MULTIPLY", ry, ry))), 1e-6)
    ux, uy = m("DIVIDE", rx, rlen), m("DIVIDE", ry, rlen)
    phi = m("MULTIPLY", g.attribute(RING_ANGLE), math.pi / 180.0)
    tx, ty = m("SINE", phi), m("COSINE", phi)
    align = m("ADD", m("MULTIPLY", ux, tx), m("MULTIPLY", uy, ty))
    cross = m("SUBTRACT", m("MULTIPLY", ux, ty), m("MULTIPLY", uy, tx))

    # Limited split segment (<= 1/4 circle) centred at RING_ANGLE, peaking at align = 1.
    fan_t = m("DIVIDE", m("SUBTRACT", align, .66), .34)
    fan = g.ramp(fan_t, [(0,0),(.25,.05),(.50,.24),(.75,.62),(1,1)], "局部平滑展开")

    # Strand band thick side follows the same picture-space angle.
    width = m("ADD", BAND_WIDTH, m("MULTIPLY", WIDTH_VARIATION, align))
    u = m("DIVIDE", m("SUBTRACT", b, 1), width)
    orbit = v("SCALE", radial, 1.16)

    def noise(w, label):
        return g.node("ShaderNodeTexNoise", label, [("Vector", orbit), ("W", w),
                      ("Scale", 1), ("Detail", .35)], noise_dimensions="4D").outputs["Fac"]

    # Slow angular drift moves ridges together. Faster radial noise varies their
    # spacing and interrupts individual ridges without opening an angular seam.
    drift = noise(m("MULTIPLY", u, 3.8), "轨道缓变")
    phase = m("ADD", m("MULTIPLY", u, 44), m("MULTIPLY", drift, 12))
    fine = noise(m("MULTIPLY", u, 15.5), "长丝疏密")
    signal = m("ADD", m("MULTIPLY", m("SINE", phase), .26), fine)
    lines = g.ramp(signal, [(.35,0),(.59,.015),(.72,.30),(.84,1)], "独立高温丝芯")
    envelope = g.ramp(u, [(0,1),(.20,.92),(.55,.65),(.85,.24),(1,0)], "向外渐隐")
    mask = m("LESS_THAN", b, 1)
    trans = g.shader("BsdfTransparent", "透过")
    eye = g.transform((0,0,0), "CAMERA", "OBJECT")
    inside = m("LESS_THAN", v("LENGTH", eye), CARRIER/VISIBLE)
    outer = dispersion(g, b, fan, cross, g.attribute(RING_THICKNESS))
    # Keep the dark disc's opacity boundary on a single clean circle at b = CREST.
    cover = g.ramp(m("ADD", .5, m("MULTIPLY", m("SUBTRACT", b, CREST), 58)),
                   [(0,1),(1,0)], "外缘透射过渡")
    depth = g.ramp(b, [(0,(.46,.19,.31)),(.68,(.50,.20,.36)),
                      (.88,(.67,.26,.55)),(1,(.84,.36,.78))], "酒紫透射")
    # Perceptual slider: the cube spreads the useful dark range over the whole bar.
    clear = m("POWER", g.attribute(CLEAR), 3)
    depth = v("ADD", v("SCALE",depth,m("SUBTRACT",1,clear)),v("SCALE",(1,1,1),clear))
    tint = v("ADD", v("SCALE", (1,1,1), m("SUBTRACT",1,cover)),
             v("SCALE",depth,m("MULTIPLY",cover,clear)))
    filtered = g.shader("BsdfTransparent", "掠射透光", tint)
    straight = m("MAXIMUM", inside, mask)
    body = deflected(g, geo, b, straight, filtered, tint)
    volume = g.ramp(b, [(0,(.0032,.0008,.0020)),(.58,(.007,.0014,.005)),
                    (.84,(.012,.0023,.009)),(.92,(.016,.0025,.013)),
                    (.968,(.014,.0022,.013)),(1,(.024,.003,.028))], "内核与暗环")
    distance = m("ABSOLUTE", m("SUBTRACT", b, .914))
    ring = g.ramp(m("MULTIPLY", distance, 145), [(0,(.010,.011,.021)),
                  (.45,(.008,.008,.016)),(1,0)], "内侧细环")
    hot = g.ramp(noise(m("MULTIPLY", u, 7.2), "丝束明暗"),
                 [(.26,.19),(.48,.56),(.75,1)], "局部渐弱")
    shoulder = g.ramp(signal, [(.15,0),(.43,.045),(.68,.28),(.88,.63)], "丝边柔光")
    onset = g.ramp(u, [(0,0),(.045,1)], "内侧亮丝起伏")
    gain = m("MULTIPLY", m("ADD", .76, m("MULTIPLY", .47, align)), envelope)
    gain = m("MULTIPLY", gain, m("MULTIPLY", hot, onset))
    strands = v("ADD", v("SCALE",(1.38,.52,.99),lines),
                       v("SCALE",(.23,.014,.35),shoulder))
    combined = v("ADD", ring, v("SCALE",strands,m("MULTIPLY",gain,.055)))
    combined = v("ADD", combined, outer)
    brightness = g.attribute(BRIGHT)
    light = g.shader("Emission", "芯光与内部深度", v("ADD",
        v("SCALE",combined,brightness),v("SCALE",volume,m("MULTIPLY",cover,m("SUBTRACT",1,clear)))), 1)
    local = g.transform(geo.outputs["Position"], "WORLD", "OBJECT")
    carrier = m("GREATER_THAN", v("LENGTH", local), (CORE_SHELL+CARRIER)/(2*VISIBLE))
    # From outside, draw at the first (unbent) hit. From inside the optical
    # shell, the smaller display surface still occludes foregrounds correctly.
    # In the disc a camera ray stays straight: shade it on the smaller mesh
    # so buildings in front retain their actual depth. An already-refracted
    # ray has received its overlay at the carrier and skips the inner mesh.
    transmission = g.node("ShaderNodeLightPath", "已透射光线").outputs["Is Transmission Ray"]
    outer_hit = m("MULTIPLY",m("SUBTRACT",1,inside),
                  m("MAXIMUM",m("SUBTRACT",1,mask),transmission))
    physical = m("LESS_THAN",v("LENGTH",local),(CONTACT_B+CORE_SHELL)/(2*VISIBLE))
    # Short AO probes detect nearby scene geometry at the physical surface.
    # Only that surface receives the contact fringe, in object-scaled metres.
    probe = v("LENGTH",g.transform((.069/VISIBLE,0,0),"OBJECT","WORLD","VECTOR"))
    proximity = g.node("ShaderNodeAmbientOcclusion","接触面的邻近遮挡",
                       [("Distance",probe)],samples=12).outputs["AO"]
    direction = v("NORMALIZE",g.transform(local,"OBJECT","WORLD","VECTOR"))
    contact = m("MULTIPLY",m("SUBTRACT",1,proximity),3.4)
    enabled = m("MULTIPLY",physical,g.attribute(LIGHT))
    contact_light = g.shader("Emission","接触面辉光",contact_hue(g,direction,0),
                             m("MULTIPLY", contact, brightness))
    gated_contact = g.node("ShaderNodeMixShader", "实物交界面上的接触光",
                           [(0,enabled),(2,contact_light)]).outputs[0]
    light = g.shader("AddShader","表面发光",light,gated_contact)
    # Three surfaces share the root material. A straight disc ray shades
    # once at the contact radius. The intermediate surface supplies the rim
    # only for a camera already inside the optical carrier.
    mid_hit = m("MULTIPLY",inside,m("SUBTRACT",1,mask))
    inner_hit = m("SUBTRACT",1,m("MAXIMUM",outer_hit,mid_hit))
    skip = m("MAXIMUM", m("ABSOLUTE",m("SUBTRACT",carrier,outer_hit)),
                         m("ABSOLUTE",m("SUBTRACT",physical,inner_hit)))
    skip = m("MAXIMUM",skip,m("MAXIMUM",geo.outputs["Backfacing"],m("GREATER_THAN",b,CORE_SHELL)))
    return g.shader("MixShader", "只绘正面", skip,
                    g.shader("AddShader", "核心与环带", body, light), trans)


def deflected(g, geo, b, straight, trans, tint=(1,1,1,1)):
    m, v = g.scalar, g.vector
    normal, inc = geo.outputs["Normal"], geo.outputs["Incoming"]
    d = v("SCALE", inc, -1)
    edge = m("DIVIDE", m("SUBTRACT", b, TAPER_START), LENS-TAPER_START)
    taper = g.ramp(edge, [(0,1),(1,0)], "边缘平滑归零")
    alpha = m("MULTIPLY", taper, m("DIVIDE", m("MULTIPLY", g.attribute(GRAVITY), K),
                                      m("MAXIMUM", b, 1)))
    inward = v("SCALE", normal, -1)
    tangent = v("NORMALIZE", v("SUBTRACT", inward, v("SCALE", d, v("DOT_PRODUCT", inward, d))))
    bent = v("ADD", v("SCALE", d, m("COSINE",alpha)), v("SCALE", tangent, m("SINE",alpha)))
    snell = v("NORMALIZE", v("SUBTRACT", d, v("SCALE", bent, IOR)))
    refraction = g.node("ShaderNodeBsdfRefraction", "入壳单次折射",
                        [("Color",tint),("Roughness",0),("IOR",IOR),("Normal",snell)])
    straight = m("MAXIMUM", straight, m("LESS_THAN", alpha, .000001))
    return g.shader("MixShader", "单次偏折", straight, refraction.outputs[0], trans)


def lens_shader(g):
    geo = g.node("ShaderNodeNewGeometry", "外壳交点")
    b, _ = g.ray_coordinates(geo)
    eye = g.transform((0,0,0), "CAMERA", "OBJECT")
    inside = g.scalar("LESS_THAN", g.vector("LENGTH", eye), CARRIER/VISIBLE)
    straight = g.scalar("MAXIMUM", inside, geo.outputs["Backfacing"])
    straight = g.scalar("MAXIMUM", straight, g.scalar("LESS_THAN", b, CORE_SHELL))
    return deflected(g, geo, b, straight, g.shader("BsdfTransparent","直通"))


def light_profile(lamp, sphere):
    # At a sampled spherical point light Ng points outwards. Adding the ray
    # back to the receiver gives its position relative to the lamp centre.
    lamp.use_nodes = True
    tree = lamp.node_tree
    tree.nodes.clear()
    g = Graph(tree)
    geo = g.node("ShaderNodeNewGeometry","球形灯采样")
    length = g.node("ShaderNodeLightPath","到接收点").outputs["Ray Length"]
    radius = g.node("ShaderNodeValue","光源半径").outputs[0]
    drive(radius,"default_value",sphere,f"abs(r) * {LAMP_B/VISIBLE}",r="scale[0]")
    step = g.scalar("DIVIDE",length,radius)
    receiver = g.vector("ADD",geo.outputs["True Normal"],g.vector("SCALE",geo.outputs["Incoming"],step))
    b = g.scalar("MULTIPLY",LAMP_B,g.vector("LENGTH",receiver))
    signed = g.scalar("SUBTRACT",b,CONTACT_B)
    profile = g.ramp(g.scalar("MULTIPLY",g.scalar("ABSOLUTE",signed),11),
                     [(0,1),(.25,.78),(.64,.17),(1,0)],"边界照度")
    hue = contact_hue(g,g.vector("NORMALIZE",receiver),signed)
    gain = g.node("ShaderNodeValue","接触亮度")
    gain.outputs[0].default_value = 3.8
    power = g.scalar("MULTIPLY",gain.outputs[0],profile)
    ambient = g.ramp(g.scalar("SUBTRACT",b,1.25),
                     [(0,.025),(.22,.12),(.5,.78),(.8,1)],"环境光随距离恢复")
    color = g.vector("ADD",g.vector("SCALE",(1,.46,.82),ambient),g.vector("SCALE",hue,power))
    em = g.shader("Emission","环境与接触照明",color,1)
    g.node("ShaderNodeOutputLight","灯光",[(0,em)])


def shared_material(role, name, builder):
    label = "黑洞 · " + name + " 0.6.0"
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
    if obj and (obj.get(ROLE) or obj.get("bh_role_050") or obj.get("bh_role_040") or obj.get("bh_role_030")
                or (obj.type == "LIGHT" and obj.get(TAG))):
        obj = obj.parent
    return obj if obj and obj.type == "MESH" and obj.get(TAG) else None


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
        def mesh_object(name, mesh, role, builder, parent=None):
            obj = bpy.data.objects.new("黑洞 · "+name, mesh)
            context.collection.objects.link(obj)
            obj.parent = parent
            if parent:
                obj[ROLE] = role
            obj.visible_diffuse = obj.visible_shadow = obj.visible_volume_scatter = False
            mesh.materials.append(shared_material(role, name, builder))
            return obj

        sphere = mesh_object("能源", ball("黑洞 · 核心", CONTACT_B, CORE_SHELL, CARRIER), "core", core_shader)
        sphere.location = context.scene.cursor.location
        set_diameter(sphere, DEFAULT_DIAMETER)
        sphere[TAG] = True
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

        shell = mesh_object("引力壳", ball("黑洞 · 透镜", LENS), "lens", lens_shader, sphere)
        shell.display_type = "WIRE"
        shell.hide_select = True
        shell[GRAVITY] = sphere[GRAVITY]
        drive(shell, f'["{GRAVITY}"]', sphere, "value", value=f'["{GRAVITY}"]')
        for path in ("hide_render","hide_viewport"):
            drive(shell, path, sphere, "g <= 0", g=f'["{GRAVITY}"]')

        lamp = bpy.data.lights.new("黑洞 · 接触与环境光", "POINT")
        lamp.cycles.use_multiple_importance_sampling = False
        light_profile(lamp,sphere)
        light = bpy.data.objects.new("黑洞 · 周围照明", lamp)
        context.collection.objects.link(light)
        light.visible_camera = light.visible_glossy = light.visible_transmission = False
        light.parent = sphere
        light[TAG] = True
        drive(lamp, "energy", sphere, f"{BASE_WATTS} * bright * r * r", bright=f'["{BRIGHT}"]', r="scale[0]")
        drive(lamp, "shadow_soft_size", sphere, f"abs(r) * {LAMP_B/VISIBLE}", r="scale[0]")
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
            if RING_ANGLE in obj:
                layout.prop(obj, f'["{RING_ANGLE}"]', text="光环位置", slider=True)
            if RING_THICKNESS in obj:
                layout.prop(obj, f'["{RING_THICKNESS}"]', text="光环厚度", slider=True)
            layout.prop(obj, f'["{LIGHT}"]', text="照亮周围")
            if RING_ANGLE in obj:
                hint = "光环位置按画面角度，0° 在上方"
            elif GRAVITY not in obj:
                hint = "旋转物体可改变光环亮的一侧"
            elif any(c.get("bh_role_030") for c in obj.children):
                hint = "旋转物体可改变盘面角度"
            else:
                hint = "旋转物体可改变光环厚的一侧"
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
