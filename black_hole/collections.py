"""Collection organization for 黑洞能源 0.7.9 (Addition F + Merge / Array / Mirror groups).
- Top collection: '黑洞' under scene.collection (created on demand, deleted when empty).
- Each spherical black hole gets its own child collection (e.g. '黑洞 · 01') holding
  the sphere + all helper children (lens, light, haze, sparkles, debris, escape).
- Each outline-mode object stays in its own user collection(s); ONLY its helper objects
  go into a child collection named after the object under '黑洞'.
- Handles rename, Shift+D duplication, deletion, and empty-collection cleanup cleanly.
"""
import re
import bpy
from . import presets as P


def find_root_collection(scene):
    if scene is None:
        return None
    for col in scene.collection.children:
        if col.get(P.COLLECTION_ROOT_TAG) or col.name == P.COLLECTION_ROOT_NAME:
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
        if col is not None:
            return col
    for col in root.children:
        if col.get(P.COLLECTION_OWNER_TAG) == obj.name:
            return col
    return None


def cleanup_empty_collections(scene):
    """Remove empty black-hole child collections, and remove '黑洞' itself once empty."""
    root = find_root_collection(scene)
    if root is None:
        return
    for ch in list(root.children):
        if len(ch.objects) == 0 and len(ch.children) == 0:
            root.children.unlink(ch)
            if ch.users == 0:
                bpy.data.collections.remove(ch)
    if len(root.objects) == 0 and len(root.children) == 0:
        if root.name in scene.collection.children:
            scene.collection.children.unlink(root)
        if root.users == 0:
            bpy.data.collections.remove(root)


def reconcile_collections(scene, rebuild_helpers_fn=None):
    """Handle renaming and Shift+D duplication of 0.7.7 black holes & outline objects.
    - Renaming a black hole or outline object renames its child collection to match.
    - Duplicating (Shift+D) a black hole creates a brand-new child collection for the
      duplicate, moves its children (or rebuilds missing helpers if only sphere was duplicated),
      and guarantees ZERO shared helpers or wrong-collection placement.
    - Cleans up any child collection left empty after deletion.
    """
    if scene is None:
        return
    root = find_root_collection(scene)

    # Collect all 0.7.7 spherical holes and outline objects in the scene
    holes = [o for o in scene.objects if o.get(P.VERSION_TAG) and not o.get(P.OUTLINE_TAG)]
    outlines = [o for o in scene.objects if o.get(P.OUTLINE_TAG)]

    # Group spherical holes by their claimed collection name to detect Shift+D duplicates!
    claimed = {}
    for h in holes:
        cname = h.get(P.COLLECTION_NAME_TAG, "")
        claimed.setdefault(cname, []).append(h)

    for cname, group in claimed.items():
        if len(group) > 1:
            # Keep the original owner (matching col[OWNER] or cname), give every duplicate its own collection!
            orig = None
            col_existing = root.children.get(cname) if (root and cname) else None
            orig_owner_name = col_existing.get(P.COLLECTION_OWNER_TAG) if col_existing else cname
            for h in group:
                if h.name == orig_owner_name:
                    orig = h
                    break
            if orig is None:
                orig = group[0]
            for dup in group:
                if dup == orig:
                    continue
                new_col = create_child_collection(scene, dup.name, dup.name)
                dup[P.COLLECTION_NAME_TAG] = new_col.name
                link_exclusively(dup, new_col)
                if len(dup.children) == 0 and rebuild_helpers_fn is not None:
                    # User pressed Shift+D on the sphere alone without selecting children:
                    # create fresh independent helpers inside the duplicate's own collection!
                    rebuild_helpers_fn(scene, dup, new_col)
                else:
                    for ch in dup.children:
                        link_exclusively(ch, new_col)

    # Sync renames & ensure every 0.7.7 hole + its children stay strictly in its own collection
    root = find_root_collection(scene)
    for h in holes:
        col = get_owned_collection(scene, h)
        if col is None:
            col = create_child_collection(scene, h.name, h.name)
            h[P.COLLECTION_NAME_TAG] = col.name
        if col.name != h.name:
            col.name = h.name
            h[P.COLLECTION_NAME_TAG] = col.name
        if col.get(P.COLLECTION_OWNER_TAG) != h.name:
            col[P.COLLECTION_OWNER_TAG] = h.name
        # Keep sphere and all its helper children in its collection (ignoring internal .bh_core_inst_* collections)
        vis_cols_h = [c for c in h.users_collection if not _is_internal_inst_col(c)]
        if h.name not in col.objects or len(vis_cols_h) != 1:
            link_exclusively(h, col)
        for ch in h.children:
            vis_cols_c = [c for c in ch.users_collection if not _is_internal_inst_col(c)]
            if ch.name not in col.objects or len(vis_cols_c) != 1:
                link_exclusively(ch, col)

    # Sync outline-mode helper collections (NEVER move the user's outline object itself!)
    # Merge groups keep BOTH themselves and their halo shell inside their own child collection.
    out_claimed = {}
    for o in outlines:
        if o.get(P.MERGE_GROUP_TAG):
            continue
        cname = o.get(P.COLLECTION_NAME_TAG, "")
        if cname:
            out_claimed.setdefault(cname, []).append(o)
    for cname, group in out_claimed.items():
        if len(group) > 1:
            orig = group[0]
            for dup in group[1:]:
                helpers = [c for c in dup.children if c.get(P.ROLE)]
                if helpers:
                    new_col = create_child_collection(scene, dup.name, dup.name)
                    dup[P.COLLECTION_NAME_TAG] = new_col.name
                    for ch in helpers:
                        link_exclusively(ch, new_col)
                else:
                    dup[P.COLLECTION_NAME_TAG] = ""
    for o in outlines:
        if o.get(P.MERGE_GROUP_TAG):
            continue
        helpers = [c for c in o.children if c.get(P.ROLE)]
        if not helpers:
            continue
        col = get_owned_collection(scene, o)
        if col is None:
            col = create_child_collection(scene, o.name, o.name)
            o[P.COLLECTION_NAME_TAG] = col.name
        if col.name != o.name:
            col.name = o.name
            o[P.COLLECTION_NAME_TAG] = col.name
        if col.get(P.COLLECTION_OWNER_TAG) != o.name:
            col[P.COLLECTION_OWNER_TAG] = o.name
        for ch in helpers:
            if ch.name not in col.objects or len(ch.users_collection) != 1:
                link_exclusively(ch, col)

    cleanup_empty_collections(scene)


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
