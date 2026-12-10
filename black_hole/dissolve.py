"""Cached surface fragments and live, camera-aware instancing for 消散."""
from collections import defaultdict, deque
from math import ceil, pi
from uuid import uuid4

import bpy
from mathutils import Vector

from . import collections as COL
from . import fx as FX
from . import presets as P


ROLE = "dissolve"
CACHE = "bh_dissolve_cache_086"
SOURCE, TARGET, POINTS, CONTROLLER = "source", "target", "points", "controller"
TREE = "tree"
PROTOTYPES = "prototypes"
BINDING_ID = "bh_dissolve_binding"
CENTER = "bh_dissolve_center"
ELIGIBLE = "bh_dissolve_eligible"
RADIUS = "bh_dissolve_radius"
SHARD_ID = "bh_dissolve_index"


def _attribute(mesh, name, kind, domain, values):
    attribute = mesh.attributes.new(name, kind, domain)
    if kind == "FLOAT_VECTOR":
        attribute.data.foreach_set("vector", [value for vector in values for value in vector])
    else:
        attribute.data.foreach_set("value", values)
    return attribute


def _clusters(mesh, eligible):
    """Grow connected patches on each side of a vertex-group boundary."""
    polygons = mesh.polygons
    edges = defaultdict(list)
    adjacency = [[] for _ in polygons]
    for polygon in polygons:
        for edge in polygon.edge_keys:
            incident = edges[edge]
            for index in incident:
                if eligible[index] == eligible[polygon.index]:
                    adjacency[index].append(polygon.index)
                    adjacency[polygon.index].append(index)
            incident.append(polygon.index)

    patch_size = max(1, ceil(len(polygons) / 330), 4 if len(polygons) > 70 else 1)
    assigned = bytearray(len(polygons))
    for start in range(len(polygons)):
        if assigned[start]:
            continue
        stack = deque([start])
        assigned[start] = True
        patch = [start]
        while stack and len(patch) < patch_size:
            for index in adjacency[stack.popleft()]:
                if assigned[index]:
                    continue
                assigned[index] = True
                stack.append(index)
                patch.append(index)
                if len(patch) == patch_size:
                    break
        yield patch


def _make_shard(body, patch, center, source_loops, materials, index):
    vertices = list(dict.fromkeys(vertex for i in patch for vertex in body.polygons[i].vertices))
    local = {vertex: i for i, vertex in enumerate(vertices)}
    front = [body.vertices[vertex].co - center for vertex in vertices]
    extent = max(v.length for v in front)
    depth = max(extent * 0.17, 1e-6)
    back = [point - body.vertices[vertex].normal * depth for point, vertex in zip(front, vertices)]
    rear = len(front)
    faces, parent_faces, loop_map = [], [], []
    boundary = {}
    for index_in_body in patch:
        polygon = body.polygons[index_in_body]
        verts = [local[i] for i in polygon.vertices]
        loops = list(polygon.loop_indices)
        faces.extend((verts, [rear + i for i in reversed(verts)]))
        parent_faces.extend(((polygon, polygon.use_smooth), (polygon, False)))
        loop_map.extend(loops)
        loop_map.extend(reversed(loops))
        for a, b, la, lb in zip(verts, verts[1:] + verts[:1], loops, loops[1:] + loops[:1]):
            edge = (min(a, b), max(a, b))
            if edge in boundary:
                boundary[edge] = None
            else:
                boundary[edge] = (a, b, la, lb, polygon)
    for edge in boundary.values():
        if edge is not None:
            a, b, la, lb, polygon = edge
            faces.append((b, a, a + rear, b + rear))
            parent_faces.append((polygon, False))
            loop_map.extend((lb, la, la, lb))

    mesh = bpy.data.meshes.new("黑洞 · 消散碎片")
    mesh.from_pydata(front + back, [], faces)
    for material in materials:
        mesh.materials.append(material)
    for polygon, (original, smooth) in zip(mesh.polygons, parent_faces):
        polygon.material_index = original.material_index
        polygon.use_smooth = smooth
    for name, coordinates, render in source_loops:
        uv = mesh.uv_layers.new(name=name)
        uv.data.foreach_set("uv", [coordinates[2 * i + component] for i in loop_map for component in (0, 1)])
        uv.active_render = render
    if source_loops:
        mesh.uv_layers.active_index = body.uv_layers.active_index
    for original in body.color_attributes:
        colors = mesh.color_attributes.new(name=original.name, type=original.data_type, domain=original.domain)
        indices = loop_map if original.domain == "CORNER" else vertices + vertices
        colors.data.foreach_set("color", [channel for i in indices for channel in original.data[i].color])
    radius = max(point.length for point in front + back)
    # Collection Info sorts prototypes by object name, including across bindings.
    return bpy.data.objects.new(f"黑洞 · 消散碎片 {index:07d}", mesh), radius


def _build_cache(cache, source, body, vertex_group, collection):
    group_index = source.vertex_groups[vertex_group].index if vertex_group else None
    eligible = [True] * len(body.polygons)
    if group_index is not None:
        weights = [next((item.weight for item in vertex.groups if item.group == group_index), 0.0)
                   for vertex in body.vertices]
        eligible = [all(weights[i] > 0.0 for i in face.vertices) for face in body.polygons]
    if not any(eligible):
        raise ValueError("顶点组内没有完整面")

    prototypes = bpy.data.collections.new("黑洞 · 消散碎片原型")
    cache[PROTOTYPES] = prototypes
    uv_layers = []
    for uv in body.uv_layers:
        coordinates = [0.0] * (2 * len(body.loops))
        uv.data.foreach_get("uv", coordinates)
        uv_layers.append((uv.name, coordinates, uv.active_render))
    materials = tuple(body.materials)
    centers = [None] * len(body.polygons)
    positions, radii, shards = [], [], []
    for patch in _clusters(body, eligible):
        center = sum((body.polygons[i].center for i in patch), Vector()) / len(patch)
        for i in patch:
            centers[i] = center
        if eligible[patch[0]]:
            shard, radius = _make_shard(body, patch, center, uv_layers, materials, len(positions))
            prototypes.objects.link(shard)
            positions.append(center)
            radii.append(radius)
            shards.append(shard)

    # Blender sorts by the final (globally unique) names. Use the actual order
    # instead of assuming other scenes or bindings never use these names.
    order = {obj: index for index, obj in enumerate(sorted(prototypes.objects, key=lambda obj: obj.name))}
    indices = [order[obj] for obj in shards]
    mesh = bpy.data.meshes.new("黑洞 · 消散碎片中心")
    points = bpy.data.objects.new("黑洞 · 消散碎片中心", mesh)
    cache[POINTS] = points
    points.hide_render = points.hide_select = True
    points[P.ROLE] = "dissolve_points"
    collection.objects.link(points)
    mesh.from_pydata(positions, [], [])
    _attribute(mesh, SHARD_ID, "INT", "POINT", indices)
    _attribute(mesh, RADIUS, "FLOAT", "POINT", radii)
    _attribute(mesh, CENTER, "FLOAT_VECTOR", "POINT", positions)
    for name in (CENTER, ELIGIBLE):
        if (old := body.attributes.get(name)) is not None:
            body.attributes.remove(old)
    _attribute(body, CENTER, "FLOAT_VECTOR", "FACE", centers)
    _attribute(body, ELIGIBLE, "BOOLEAN", "FACE", eligible)


def _build_nodes(cache):
    tree = bpy.data.node_groups.new("黑洞 · 消散几何", "GeometryNodeTree")
    tree[COL.SUPPORT_ID] = True
    tree[P.VIEWPORT_GEOMETRY] = True
    cache[TREE] = tree.name
    for name, kind, default in (
        ("Geometry", "Geometry", None), ("消散进度", "Float", 0.0), ("碎片大小", "Float", 1.0),
        ("粒子时间", "Float", 24.0), ("粒子动画", "Bool", False), ("视口预览", "Float", 0.0),
        ("参考相机", "Object", None), ("正交相机", "Bool", False), ("相机有效", "Bool", False),
    ):
        pin = tree.interface.new_socket(name=name, in_out="INPUT", socket_type="NodeSocket" + kind)
        if default is not None:
            pin.default_value = default
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    new, link = tree.nodes.new, tree.links.new

    def math(op, a, b=None):
        return FX._gn_math(tree, op, a, b)

    def vec(op, a, b=None):
        return FX._gn_vec(tree, op, a, b)

    def node(kind, **inputs):
        n = new(kind)
        for name, value in inputs.items():
            if isinstance(value, bpy.types.NodeSocket):
                link(value, n.inputs[name])
            else:
                n.inputs[name].default_value = value
        return n

    def attr(name, kind):
        n = node("GeometryNodeInputNamedAttribute", Name=name)
        n.data_type = kind
        return n.outputs["Attribute"]

    def obj_info(obj):
        n = node("GeometryNodeObjectInfo", Object=obj)
        n.transform_space = "RELATIVE"
        return n.outputs

    inp = new("NodeGroupInput").outputs
    out = new("NodeGroupOutput").inputs
    body = obj_info(cache[SOURCE])
    target = obj_info(cache[TARGET])
    points = obj_info(cache[POINTS])["Geometry"]
    prototypes = node("GeometryNodeCollectionInfo", Collection=cache[PROTOTYPES],
                      **{"Separate Children": True, "Reset Children": True}).outputs[0]
    clock = new("GeometryNodeSwitch")
    clock.input_type = "FLOAT"
    link(inp["粒子动画"], clock.inputs["Switch"])
    link(inp["粒子时间"], clock.inputs["False"])
    link(new("GeometryNodeInputSceneTime").outputs["Frame"], clock.inputs["True"])
    time = clock.outputs[0]

    def world(local):
        rot = new("ShaderNodeVectorRotate")
        rot.rotation_type = "EULER_XYZ"
        link(vec("MULTIPLY", local, body["Scale"]), rot.inputs["Vector"])
        link(body["Rotation"], rot.inputs["Rotation"])
        return vec("ADD", rot.outputs[0], body["Location"])

    start = world(attr(CENTER, "FLOAT_VECTOR"))
    delta = vec("SUBTRACT", start, target["Location"])
    distance = vec("LENGTH", delta)
    stats = new("GeometryNodeAttributeStatistic")
    stats.domain = "POINT"
    link(points, stats.inputs["Geometry"])
    link(distance, stats.inputs["Attribute"])
    span = math("MAXIMUM", math("SUBTRACT", stats.outputs["Max"], stats.outputs["Min"]), .0001)
    rank = math("DIVIDE", math("SUBTRACT", distance, stats.outputs["Min"]), span)
    progress = inp["消散进度"]
    # A short lead-in keeps progress 0 intact, and the last patch can finish at 1.
    front = math("SUBTRACT", math("MULTIPLY", progress, 1.30), .015)
    past = math("SUBTRACT", front, rank)
    detached = math("GREATER_THAN", past, 0)
    age = FX._gn_smoothstep01(tree, math("DIVIDE", past, .27))

    delete = node("GeometryNodeDeleteGeometry", Geometry=inp["Geometry"],
                  Selection=math("MULTIPLY", detached, attr(ELIGIBLE, "BOOLEAN")))
    delete.domain = "FACE"
    intact = node("GeometryNodeTransform", Geometry=delete.outputs[0],
                  Translation=body["Location"], Rotation=body["Rotation"], Scale=body["Scale"]).outputs[0]

    idx = attr(SHARD_ID, "INT")
    preview = math("MULTIPLY", node("GeometryNodeIsViewport").outputs[0], inp["视口预览"])
    shaken = math("ADD", math("MULTIPLY", time, .12), math("MULTIPLY", idx, 2.3999632))
    turn = math("SINE", math("MULTIPLY", age, pi))
    curve = math("MULTIPLY", turn, math("ADD", .25, math("MULTIPLY", math("SINE", shaken), .13)))
    axis = vec("NORMALIZE", (0.13, 0.68, 1.0))
    bend = vec("CROSS_PRODUCT", axis, delta)
    scale_axes = node("ShaderNodeSeparateXYZ", Vector=vec("ABSOLUTE", body["Scale"])).outputs
    body_scale = math("MAXIMUM", scale_axes["X"], math("MAXIMUM", scale_axes["Y"], scale_axes["Z"]))
    target_axes = node("ShaderNodeSeparateXYZ", Vector=vec("ABSOLUTE", target["Scale"])).outputs
    optical_scale = math("MAXIMUM", .0001, math("MAXIMUM", target_axes["X"],
                                             math("MAXIMUM", target_axes["Y"], target_axes["Z"])))
    right, up, towards_camera, camera_distance, ortho = FX._gn_camera_basis(
        tree, inp["参考相机"], inp["正交相机"], origin=target["Location"], has_camera=inp["相机有效"])
    camera = (right, up, towards_camera, math("DIVIDE", camera_distance, optical_scale), ortho)
    rim_distance = math("MULTIPLY", optical_scale, P.RIM_RADIUS * .96)
    final_radius = math("MINIMUM", 1, math("DIVIDE", rim_distance, math("MAXIMUM", distance, .0001)))

    def drift(life, curve_amount, radius):
        # Each piece starts at its source, bends on the way in, and tapers at the lens.
        motion = math("MULTIPLY", math("SINE", shaken),
                      math("MULTIPLY", .06, math("SINE", math("MULTIPLY", life, pi))))
        travel = math("ADD", life, motion)
        radial = vec("SCALE", delta, math("SUBTRACT", 1, math("MULTIPLY", travel,
                                                             math("SUBTRACT", 1, final_radius))))
        incoming = vec("ADD", radial, vec("SCALE", bend, curve_amount))
        canonical = vec("SCALE", incoming, math("DIVIDE", 1, optical_scale))
        margin = math("DIVIDE", radius, optical_scale)
        safe = FX._gn_push_off_disc(tree, canonical, camera, P.CREST * 1.015, 0.0, idx, None,
                                    piece_radius=margin, allow_occluded=False)
        return vec("ADD", target["Location"], vec("SCALE", safe, optical_scale))

    def instance(prototype, selection, position, scale, rotation, pick=False):
        place = node("GeometryNodeSetPosition", Geometry=points, Position=position)
        inst = node("GeometryNodeInstanceOnPoints", Points=place.outputs[0], Instance=prototype,
                    Selection=selection, Scale=scale, Rotation=rotation, **{"Pick Instance": pick})
        if pick:
            link(idx, inst.inputs["Instance Index"])
        return inst.outputs[0]

    remain = math("SUBTRACT", 1, age)
    # Size affects detached pieces only. A short taper avoids an abrupt scale jump.
    sized = math("ADD", 1, math("MULTIPLY", math("SUBTRACT", inp["碎片大小"], 1),
                                 FX._gn_smoothstep01(tree, math("MULTIPLY", age, 9))))
    shrink = math("MULTIPLY", sized, math("POWER", remain, 1.22))
    radius = math("MULTIPLY", attr(RADIUS, "FLOAT"), math("MULTIPLY", body_scale, shrink))
    subset = math("SUBTRACT", 1, math("MULTIPLY", preview,
                                     math("GREATER_THAN", math("MODULO", idx, 4), .5)))
    life_mask = math("MULTIPLY", detached, math("GREATER_THAN", remain, .005))
    rotation = vec("ADD", body["Rotation"], vec("SCALE", (0.8, -1.1, 1.4),
                                                math("MULTIPLY", age, math("SINE", shaken))))
    fragments = instance(prototypes, math("MULTIPLY", life_mask, subset), drift(age, curve, radius),
                         vec("SCALE", body["Scale"], shrink), rotation, pick=True)

    dust_life = FX._gn_smoothstep01(tree, math("DIVIDE", past, .19))
    dust_scale = math("MULTIPLY", optical_scale, math("MULTIPLY", .022,
                       math("MULTIPLY", math("SUBTRACT", 1, dust_life), math("ADD", .45,
                       math("MULTIPLY", math("SINE", idx), .31)))))
    dust_proto = node("GeometryNodeMeshIcoSphere", Radius=1.0, Subdivisions=1).outputs[0]
    dust_subset = math("MULTIPLY", math("LESS_THAN", math("MODULO", idx, 8), 4),
                       math("SUBTRACT", 1, preview))
    dust_mask = math("MULTIPLY", dust_subset, math("MULTIPLY", detached,
                     math("MULTIPLY", math("GREATER_THAN", dust_life, .12),
                          math("LESS_THAN", dust_life, .975))))
    dust = instance(dust_proto, dust_mask, drift(dust_life, math("MULTIPLY", curve, 1.6), dust_scale),
                    dust_scale, (0, 0, 0))
    join = new("GeometryNodeJoinGeometry")
    for geometry in (intact, fragments, dust):
        link(geometry, join.inputs[0])
    link(join.outputs[0], out[0])
    return tree


def controller_for(obj):
    return obj if obj and obj.get(P.ROLE) == ROLE else None


def cache_for(controller):
    if not controller:
        return None
    cache = bpy.data.collections.get(controller.get(CACHE, ""))
    token = controller.get(BINDING_ID)
    if cache and token and cache.get(BINDING_ID) == token:
        return cache
    return next((col for col in bpy.data.collections if token and col.get(BINDING_ID) == token), None)


def _controller(cache):
    token = cache[BINDING_ID]
    obj = bpy.data.objects.get(cache.get(CONTROLLER, ""))
    if obj and obj.get(BINDING_ID) == token:
        return obj
    return next((obj for obj in bpy.data.objects if obj.get(BINDING_ID) == token), None)


def controllers_for(hole, scene):
    if not hole:
        return []
    col = COL.get_owned_collection(scene, hole)
    return [obj for obj in col.objects if controller_for(obj) and
            (cache := cache_for(obj)) is not None and cache.get(TARGET) == hole] if col else []


def sync(controller, scene):
    cache = cache_for(controller)
    hole = cache.get(TARGET) if cache else None
    if not hole:
        return
    mod = controller.modifiers[0]
    if mod.node_group is None or not mod.node_group.get(P.VIEWPORT_GEOMETRY):
        old = mod.node_group
        mod.node_group = _build_nodes(cache)
        if old and old.get(COL.SUPPORT_ID) and old.users == 0:
            bpy.data.node_groups.remove(old)
    camera = scene.camera
    changed = False
    for name, value in (
        ("消散进度", controller.bh_dissolve_progress), ("碎片大小", controller.bh_dissolve_size),
        ("粒子动画", hole.bh_particle_anim), ("粒子时间", hole.bh_particle_time),
        ("视口预览", float(hole.bh_viewport_preview)),
        ("参考相机", camera), ("正交相机", bool(camera and camera.data.type == "ORTHO")),
        ("相机有效", camera is not None),
    ):
        identifier = FX._gn_socket_id(mod, name)
        if mod.get(identifier) != value:
            mod[identifier] = value
            changed = True
    if changed:
        controller.update_tag()


def bind(context, source, hole, vertex_group):
    col = COL.get_owned_collection(context.scene, hole)
    if col is None:
        raise ValueError("找不到黑洞的集合")
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = source.evaluated_get(depsgraph)
    body = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
    if not body.polygons:
        bpy.data.meshes.remove(body)
        raise ValueError("网格需要至少一个面")
    cache = bpy.data.collections.new("黑洞 · 消散缓存")
    cache.use_fake_user = True
    cache[CACHE] = True
    cache[BINDING_ID] = uuid4().hex
    cache[SOURCE], cache[TARGET] = source, hole
    cache["body"] = body
    cache["original_viewport"], cache["original_render"] = source.hide_viewport, source.hide_render
    try:
        for index, slot in enumerate(evaluated.material_slots):
            material = slot.material.original if slot.material else None
            if index < len(body.materials) and body.materials[index] != material:
                body.materials[index] = material
        _build_cache(cache, source, body, vertex_group, col)
        controller = bpy.data.objects.new(f"消散 · {source.name}", body)
        cache[CONTROLLER], controller[CACHE] = controller.name, cache.name
        controller[BINDING_ID] = cache[BINDING_ID]
        col.objects.link(controller)
        controller[P.ROLE] = ROLE
        controller.hide_render = source.hide_render
        for flag in ("camera", "diffuse", "glossy", "transmission", "volume_scatter", "shadow"):
            attr = "visible_" + flag
            setattr(controller, attr, getattr(source, attr))
        controller.lock_location = controller.lock_rotation = controller.lock_scale = (True, True, True)
        controller.modifiers.new("黑洞消散", "NODES")
        COL.mark_helpers(col, hole, [controller, cache[POINTS]])
        sync(controller, context.scene)
        source.hide_viewport = source.hide_render = True
    except Exception:
        remove(cache)
        raise
    return controller


def remove(cache):
    source = cache.get(SOURCE)
    if source:
        source.hide_viewport = bool(cache["original_viewport"])
        source.hide_render = bool(cache["original_render"])
    meshes = {cache.get("body")}
    prototypes = cache.get(PROTOTYPES)
    shards = list(prototypes.objects) if prototypes else []
    for obj in (_controller(cache), cache.get(POINTS), *shards):
        if obj:
            meshes.add(obj.data)
            bpy.data.objects.remove(obj, do_unlink=True)
    if (tree := bpy.data.node_groups.get(cache.get(TREE, ""))) is not None:
        bpy.data.node_groups.remove(tree, do_unlink=True)
    bpy.data.collections.remove(cache)
    if prototypes:
        bpy.data.collections.remove(prototypes)
    for mesh in meshes:
        if mesh and mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def _remove_copied_controllers(cache, controller, bound):
    """0.8.18: Shift+D on a 消散 controller copies its binding. Only one object may own a cache,
    otherwise removing the dissolve leaves the copy behind showing the whole source mesh."""
    if controller is not None and cache.get(CONTROLLER) != controller.name:
        cache[CONTROLLER] = controller.name
    for obj in bound.get(cache[BINDING_ID], ()):
        if obj != controller:
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if mesh is not None and mesh.users == 0 and mesh != cache.get("body"):
                bpy.data.meshes.remove(mesh)


def reconcile(scene):
    bound = {}
    for obj in bpy.data.objects:
        if obj.get(P.ROLE) == ROLE and obj.get(BINDING_ID):
            bound.setdefault(obj[BINDING_ID], []).append(obj)
    for cache in list(bpy.data.collections):
        if not cache.get(CACHE):
            continue
        source, hole, controller = cache.get(SOURCE), cache.get(TARGET), _controller(cache)
        if len(bound.get(cache.get(BINDING_ID), ())) > 1:
            _remove_copied_controllers(cache, controller, bound)
        if not (source and hole and controller):
            remove(cache)
        elif hole.name in scene.objects and controller.name in scene.objects:
            if source.name not in scene.objects:
                remove(cache)
            else:
                sync(controller, scene)
