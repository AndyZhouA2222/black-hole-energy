"""Collection organization for 黑洞能源 0.8.0 (Addition F + Merge / Array / Mirror groups).
- Top collection: '黑洞' under scene.collection (created on demand, deleted when empty).
- Each spherical black hole gets its own child collection (e.g. '黑洞 · 01') holding
  the sphere + all helper children (lens, light, haze, sparkles, debris, escape).
- Each outline-mode object stays in its own user collection(s); ONLY its helper objects
  go into a child collection named after the object under '黑洞'.
- Handles rename, Shift+D duplication, deletion, and empty-collection cleanup cleanly.
"""
import re
import uuid
import bpy
from . import presets as P

OWNER_ID = "bh_owner_id"
SUPPORT_ID = "bh_helper_owner_id"
OWNER_MESH = "bh_owned_mesh"


def identity(obj):
    if not obj.get(OWNER_ID):
        obj[OWNER_ID] = uuid.uuid4().hex
    return obj[OWNER_ID]


def bind_owner(col, obj):
    for key, value in ((OWNER_ID, identity(obj)), (P.COLLECTION_OWNER_TAG, obj.name)):
        if col.get(key) != value:
            col[key] = value
    if obj.get(P.COLLECTION_NAME_TAG) != col.name:
        obj[P.COLLECTION_NAME_TAG] = col.name
    if (obj.get(P.VERSION_TAG) or obj.get(P.MERGE_GROUP_TAG)) and obj.data:
        if col.get(OWNER_MESH) != obj.data.name:
            col[OWNER_MESH] = obj.data.name


def is_helper(obj):
    return bool(obj.get(P.ROLE) or obj.get(P.ARRAY_COPY_TAG) is not None)


def mark_helpers(col, owner, helpers):
    bind_owner(col, owner)
    for child in helpers:
        if col.objects.get(child.name) == child and child.get(SUPPORT_ID) != owner[OWNER_ID]:
            child[SUPPORT_ID] = owner[OWNER_ID]


def remember_outline_material(col, material):
    if col is not None and col.get("bh_outline_material") != material.name:
        col["bh_outline_material"] = material.name


def find_root_collection(scene):
    if scene is None:
        return None
    for col in scene.collection.children:
        if col.get(P.COLLECTION_ROOT_TAG) or (col.name == P.COLLECTION_ROOT_NAME and
                any(child.get(P.COLLECTION_OWNER_TAG) for child in col.children)):
            return col
    return None


def get_or_create_root_collection(scene):
    col = find_root_collection(scene)
    if col is not None:
        if not col.get(P.COLLECTION_ROOT_TAG):
            col[P.COLLECTION_ROOT_TAG] = True
        return col
    col = bpy.data.collections.new(P.COLLECTION_ROOT_NAME)
    col[P.COLLECTION_ROOT_TAG] = True
    scene.collection.children.link(col)
    return col


def next_named_group_name(scene, prefix):
    """Find next clean numbered name '<prefix> · 01', '<prefix> · 02', ... avoiding collisions."""
    used = set()
    pat = re.compile(rf"^{re.escape(prefix)} · (\d+)$")
    root = find_root_collection(scene)
    if root:
        for ch in root.children:
            m = pat.match(ch.name)
            if m:
                used.add(int(m.group(1)))
    for obj in bpy.data.objects:
        m = pat.match(obj.name)
        if m:
            used.add(int(m.group(1)))
    idx = 1
    while idx in used:
        idx += 1
    return f"{prefix} · {idx:02d}"


def next_hole_name(scene):
    """Find next clean numbered name '黑洞 · 01', '黑洞 · 02', ... avoiding collisions."""
    return next_named_group_name(scene, "黑洞")


def create_child_collection(scene, name, owner_name):
    root = get_or_create_root_collection(scene)
    col = bpy.data.collections.new(name)
    col[P.COLLECTION_OWNER_TAG] = owner_name
    root.children.link(col)
    return col


def _is_internal_inst_col(col):
    return bool(col and col.name.startswith(".bh_core_inst_"))


def link_exclusively(obj, target_col):
    """Link obj into target_col and unlink it from all other scene-visible collections
    (preserving internal .bh_core_inst_* helper collections used for 粒子各不同)."""
    if obj.name not in target_col.objects:
        target_col.objects.link(obj)
    for col in list(obj.users_collection):
        if col != target_col and not _is_internal_inst_col(col):
            col.objects.unlink(obj)


def get_owned_collection(scene, obj):
    """Return the child collection under '黑洞' owned by obj, if present."""
    root = find_root_collection(scene)
    if root is None:
        return None
    cname = obj.get(P.COLLECTION_NAME_TAG)
    if cname:
        col = root.children.get(cname)
        if col is not None and (not col.get(OWNER_ID) or col.get(OWNER_ID) == obj.get(OWNER_ID)):
            return col
    for col in root.children:
        if (col.get(OWNER_ID) and col.get(OWNER_ID) == obj.get(OWNER_ID)) or (
                not col.get(OWNER_ID) and col.get(P.COLLECTION_OWNER_TAG) == obj.name):
            return col
    return None


def cleanup_empty_collections(scene):
    """Remove empty black-hole child collections, and remove '黑洞' itself once empty."""
    root = find_root_collection(scene)
    if root is None:
        return
    for ch in list(root.children):
        if ch.get(P.COLLECTION_OWNER_TAG) and len(ch.objects) == 0 and len(ch.children) == 0:
            root.children.unlink(ch)
            if ch.users == 0:
                bpy.data.collections.remove(ch)
    if root.get(P.COLLECTION_ROOT_TAG) and len(root.objects) == 0 and len(root.children) == 0:
        if root.name in scene.collection.children:
            scene.collection.children.unlink(root)
        if root.users == 0:
            bpy.data.collections.remove(root)


def reconcile_collections(scene, rebuild_helpers_fn=None):
    """Assign each owner its own collection, including native and group duplicates."""
    root = find_root_collection(scene)
    owners = [obj for obj in scene.objects if obj.get(P.VERSION_TAG) or obj.get(P.OUTLINE_TAG)]
    claims = {}
    for obj in owners:
        owned_name = obj.get(P.COLLECTION_NAME_TAG)
        claims.setdefault(owned_name, []).append(obj)

    for name, objects in claims.items():
        original_col = root.children.get(name) if root and name else None
        original_name = original_col.get(P.COLLECTION_OWNER_TAG) if original_col else None
        objects.sort(key=lambda obj: obj.name != original_name)
        for index, owner in enumerate(objects):
            helpers = [child for child in owner.children if child.get(P.ROLE)]
            outline = bool(owner.get(P.OUTLINE_TAG))
            merge = bool(owner.get(P.MERGE_GROUP_TAG))
            if merge and index:
                continue
            duplicate = original_col is not None and index > 0
            col = None if duplicate else get_owned_collection(scene, owner)
            if col is None:
                if outline and not helpers:
                    if duplicate:
                        owner[P.COLLECTION_NAME_TAG] = ""
                        owner[OWNER_ID] = uuid.uuid4().hex
                    continue
                col = create_child_collection(scene, owner.name, owner.name)
                if not outline or merge:
                    col.objects.link(owner)
                for child in helpers:
                    if not duplicate or original_col.objects.get(child.name) == child:
                        col.objects.link(child)
                        if duplicate:
                            original_col.objects.unlink(child)
                if duplicate:
                    if original_col.objects.get(owner.name) == owner:
                        original_col.objects.unlink(owner)
                    owner[OWNER_ID] = uuid.uuid4().hex
            if col.name != owner.name:
                col.name = owner.name
            mark_helpers(col, owner, helpers)
            if duplicate and not outline and rebuild_helpers_fn is not None:
                original = objects[0]
                if owner.data == original.data:
                    owner.data = owner.data.copy()
                for helper in helpers:
                    if isinstance(helper.data, bpy.types.Light) and helper.data.users > 1:
                        helper.data = helper.data.copy()
                    for data in (helper, helper.data):
                        anim = data.animation_data if data else None
                        if anim:
                            for curve in anim.drivers:
                                for var in curve.driver.variables:
                                    for target in var.targets:
                                        if target.id == original:
                                            target.id = owner
                rebuild_helpers_fn(scene, owner, col)


def _referenced_groups(tree):
    if tree is None:
        return set()
    return {node.node_tree for node in tree.nodes if node.type == "GROUP" and node.node_tree}


def remove_owned_objects(col, objects, orphan_mesh=None, orphan_groups=(), orphan_materials=()):
    """Release only objects exclusively held by the add-on collection."""
    data_blocks = {orphan_mesh} if orphan_mesh else set()
    materials = set(orphan_materials)
    groups = set(orphan_groups)
    for obj in objects:
        if col is None or col.objects.get(obj.name) != obj:
            continue
        if any(link != col and not _is_internal_inst_col(link) for link in obj.users_collection):
            col.objects.unlink(obj)
            continue
        data = obj.data
        if isinstance(data, (bpy.types.Mesh, bpy.types.Light)):
            data_blocks.add(data)
        materials.update(slot.material for slot in obj.material_slots
                         if slot.material and slot.material.get(P.MATERIAL_TAG))
        groups.update(mod.node_group for mod in obj.modifiers
                      if mod.type == "NODES" and mod.node_group)
        bpy.data.objects.remove(obj, do_unlink=True)
    for data in data_blocks:
        if data.users == 0:
            if isinstance(data, bpy.types.Mesh):
                materials.update(mat for mat in data.materials if mat and mat.get(P.MATERIAL_TAG))
            store = bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.lights
            store.remove(data)
    for mat in materials:
        if mat.users == 0:
            groups.update(_referenced_groups(mat.node_tree))
            bpy.data.materials.remove(mat)
    while groups:
        unused = {group for group in groups if group.users == 0 and
                  (group.get(SUPPORT_ID) or group.name.startswith("黑洞 · "))}
        if not unused:
            break
        for group in unused:
            groups.update(_referenced_groups(group))
        groups.difference_update(unused)
        for group in unused:
            bpy.data.node_groups.remove(group)


def cleanup_orphan_collections(scene):
    root = find_root_collection(scene)
    if not root:
        return
    live = {obj.get(OWNER_ID): obj for obj in scene.objects if obj.get(OWNER_ID)}
    for col in list(root.children):
        name = col.get(P.COLLECTION_OWNER_TAG)
        if not name:
            continue
        key = col.get(OWNER_ID)
        owner = live.get(key) if key else scene.objects.get(name)
        if owner is not None:
            continue
        helpers = [obj for obj in col.objects if is_helper(obj) and
                   (not obj.get(SUPPORT_ID) or obj.get(SUPPORT_ID) == key)]
        merge_members = col.get(P.MERGE_MEMBERS_TAG)
        mesh = bpy.data.meshes.get(col.get(OWNER_MESH, ""))
        tree = bpy.data.node_groups.get(col.get("bh_owned_merge_tree", ""))
        material = bpy.data.materials.get(col.get("bh_outline_material", ""))
        remove_owned_objects(col, helpers, orphan_mesh=mesh, orphan_groups=[tree] if tree else (),
                             orphan_materials=[material] if material and material.get(P.MATERIAL_TAG) else ())
        if merge_members:
            from . import groups as GRP
            GRP.restore_deleted_merge(scene, col, merge_members)
        if col.objects or col.children:
            for key in (OWNER_ID, OWNER_MESH, P.COLLECTION_OWNER_TAG, P.MERGE_MEMBERS_TAG,
                        "bh_owned_merge_tree", "bh_outline_material"):
                if key in col:
                    del col[key]
    cleanup_empty_collections(scene)
    for col in list(bpy.data.collections):
        if _is_internal_inst_col(col) and col.users == 0 and all(
                obj.get(P.VERSION_TAG) or obj.get(P.ROLE) in {"lens", "light", "haze"} for obj in col.objects):
            bpy.data.collections.remove(col)


def organize_legacy_holes(scene):
    """Optional operator '整理到集合': sort loose/0.7.2 black holes & their children into '黑洞'."""
    moved = 0
    for obj in list(scene.objects):
        if obj.type == "MESH" and obj.get(P.TAG) and not obj.get(P.OUTLINE_TAG):
            col = get_owned_collection(scene, obj)
            if col is None:
                col = create_child_collection(scene, obj.name, obj.name)
                obj[P.COLLECTION_NAME_TAG] = col.name
            link_exclusively(obj, col)
            for ch in obj.children:
                link_exclusively(ch, col)
            moved += 1
    cleanup_empty_collections(scene)
    return moved
