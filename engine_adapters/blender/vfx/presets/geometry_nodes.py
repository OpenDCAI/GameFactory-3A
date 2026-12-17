"""Place a project-authored Geometry Nodes group on a native mesh object."""


def spawn(name, location, tree_name="", inputs=None, **_ignored):
    import bpy

    tree = bpy.data.node_groups.get(tree_name)
    if tree is None or tree.bl_idname != "GeometryNodeTree":
        raise ValueError(f"No Geometry Nodes group {tree_name!r} in the current file")
    known = {item.identifier for item in tree.interface.items_tree
             if item.item_type == 'SOCKET' and item.in_out == 'INPUT'}
    unknown = set(inputs or {}) - known
    if unknown:
        raise ValueError(f"Unknown Geometry Nodes inputs: {sorted(unknown)}")

    bpy.ops.mesh.primitive_plane_add(size=0.01, location=location)
    obj = bpy.context.active_object
    obj.name = name
    modifier = obj.modifiers.new(name="GeometryNodes", type="NODES")
    modifier.node_group = tree
    for key, value in (inputs or {}).items():
        modifier[key] = value
    return obj.name
