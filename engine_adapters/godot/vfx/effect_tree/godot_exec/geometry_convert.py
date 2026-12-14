# -*- coding: utf-8 -*-
"""Convert the meshes the UE executor imports (fbx: references, FBX files of the mesh bank, the human_dummy prop)
into GLB files of the stage library (prefix gx_; existing files are kept).

    python godot_exec/geometry_convert.py [--trees <tree folder>] [--all-bank] [--dry]
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
GODOT = os.environ.get("GODOT_EXE", "godot")

CONV_GD = r'''extends SceneTree
func _collect(n: Node, xf: Transform3D, out: Array) -> void:
	var x := xf
	if n is Node3D:
		x = xf * (n as Node3D).transform
	if n is MeshInstance3D and (n as MeshInstance3D).mesh != null:
		out.append([(n as MeshInstance3D).mesh, x])
	for c in n.get_children():
		_collect(c, x, out)

# Share of triangle corners whose stored normal is missing or lies in the face plane. The FBX files of the mesh bank
# store all-zero normals; UE rebuilds such normals when it imports the file, Godot keeps them (they come out as one
# fixed direction), which turns the Fresnel rim on over the whole face.
func _bad_normals(am: ArrayMesh) -> float:
	var arr := am.surface_get_arrays(0)
	var v: PackedVector3Array = arr[Mesh.ARRAY_VERTEX]
	if arr[Mesh.ARRAY_NORMAL] == null:
		return 1.0
	var n: PackedVector3Array = arr[Mesh.ARRAY_NORMAL]
	if n.size() != v.size():
		return 1.0
	var ii := PackedInt32Array()
	if arr[Mesh.ARRAY_INDEX] != null:
		ii = arr[Mesh.ARRAY_INDEX]
	else:
		ii.resize(v.size())
		for k in v.size():
			ii[k] = k
	var bad := 0
	var tot := 0
	for t in range(0, ii.size() - 2, 3):
		var fn := (v[ii[t + 1]] - v[ii[t]]).cross(v[ii[t + 2]] - v[ii[t]])
		if fn.length() < 1e-12:
			continue
		fn = fn.normalized()
		for c in 3:
			var nv := n[ii[t + c]]
			tot += 1
			if nv.length() < 0.5 or absf(nv.normalized().dot(fn)) < 0.3:
				bad += 1
	return float(bad) / max(tot, 1)

func _init() -> void:
	var args := OS.get_cmdline_user_args()
	var i := 0
	while i + 1 < args.size():
		var src: String = args[i]
		var dst: String = args[i + 1]
		i += 2
		var doc
		var state
		if src.to_lower().ends_with(".fbx"):
			doc = FBXDocument.new()
			state = FBXState.new()
		else:
			doc = GLTFDocument.new()
			state = GLTFState.new()
		var err: int = doc.append_from_file(src, state)
		if err != OK:
			print("[gx] FAIL ", src, " err=", err)
			continue
		var scene: Node = doc.generate_scene(state)
		var items: Array = []
		_collect(scene, Transform3D.IDENTITY, items)
		var st := SurfaceTool.new()
		st.begin(Mesh.PRIMITIVE_TRIANGLES)
		var ns := 0
		for it in items:
			var m: Mesh = it[0]
			for s in m.get_surface_count():
				if m.surface_get_primitive_type(s) == Mesh.PRIMITIVE_TRIANGLES:
					st.append_from(m, s, it[1])
					ns += 1
		var am := st.commit()
		var bad := _bad_normals(am) if am.get_surface_count() > 0 else 0.0
		if bad > 0.1:
			var st2 := SurfaceTool.new()
			st2.create_from(am, 0)
			st2.generate_normals()                     # smooth by position, like UE's rebuild of invalid normals
			am = st2.commit()
		var mi := MeshInstance3D.new()
		mi.name = "mesh"
		mi.mesh = am
		var root := Node3D.new()
		root.name = "root"
		root.add_child(mi)
		mi.owner = root
		var gd := GLTFDocument.new()
		var gs := GLTFState.new()
		err = gd.append_from_scene(root, gs)
		if err == OK:
			err = gd.write_to_filesystem(gs, dst)
		print("[gx] ", "OK " if err == OK else "FAIL ", dst, " surfaces=", ns, " aabb=", am.get_aabb(),
			" normals_rebuilt=%.2f" % bad if bad > 0.1 else "")
		scene.free()
		root.free()
	quit()
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trees", required=True, help="folder with tree JSON files")
    ap.add_argument("--all-bank", action="store_true", help="convert every mesh of the mesh bank, not only the referenced ones")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    trees = [json.load(open(fp, encoding="utf-8")) for fp in glob.glob(os.path.join(a.trees, "**", "*.json"), recursive=True)]
    convert(trees, all_bank=a.all_bank, dry=a.dry)


def convert(trees, all_bank=False, dry=False, log=print):
    """Convert the meshes these trees reference into stage-library GLB files (existing files are kept)."""
    from godot_exec import geometry_prims as GP
    print = log                                                       # noqa: A001
    vfx, lib = GP._repo_paths()
    out_dir = os.path.join(lib, "meshes")
    os.makedirs(out_dir, exist_ok=True)
    rels = set()
    for t in trees:
        for e in t.get("elements") or []:
            p = (((e.get("carriers") or [{}])[0]).get("params") or {}).get("primitive")
            if isinstance(p, str) and p.startswith("fbx:"):
                rels.add(p[4:])
            elif isinstance(p, str) and p.startswith("mesh:"):
                r, _ = GP.resolve_mesh_ref(p, "x/x")
                if r:
                    rels.add(r)
            for asg in e.get("assets") or []:
                if asg.get("kind") in ("mesh", "generated_mesh") and asg.get("ref"):
                    rels.add(GP.GEN_PREFIX + str(asg["ref"]) + "/model.glb")
    if all_bank:
        for rows in GP.meshbank().values():
            for r in rows:
                rels.add(r["file"] if r["file"].startswith("data/") else "data/tex3b/" + r["file"])
    jobs, copied = [], []
    for rel in sorted(rels):
        src = os.path.join(vfx, rel)
        lid = GP.lib_id_for(rel)
        if rel.startswith(GP.GEN_PREFIX):
            if os.path.exists(os.path.join(out_dir, lid + ".glb")):
                continue
            dst = os.path.join(out_dir, "gx_" + lid + ".glb")
            if os.path.exists(src) and not os.path.exists(dst):
                copied.append((src, dst))
            continue
        dst = os.path.join(out_dir, lid + ".glb")
        if not os.path.exists(src):
            print("[gx] 源文件缺失", rel)
            continue
        if not os.path.exists(dst):
            jobs.append((src, dst))
    print(f"[gx] 待转换 {len(jobs)} 个,待复制 {len(copied)} 个 -> {out_dir}")
    if dry:
        for s, d in jobs + copied:
            print("   ", os.path.basename(d), "<-", s)
        return
    for s, d in copied:
        shutil.copy2(s, d)
        print("[gx] COPY", d)
    if jobs:
        tmp = tempfile.mkdtemp(prefix="gx_conv_")
        open(os.path.join(tmp, "project.godot"), "w", encoding="utf-8").write('config_version=5\n\n[application]\nconfig/name="gx_conv"\n')
        open(os.path.join(tmp, "conv.gd"), "w", encoding="utf-8", newline="\n").write(CONV_GD)
        args = [x for sd in jobs for x in sd]
        for i in range(0, len(args), 40):
            r = subprocess.run([GODOT, "--headless", "--path", tmp, "--script", "res://conv.gd", "--"] + args[i:i + 40],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                               **({"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {}))
            for ln in (r.stdout or "").splitlines():
                if ln.startswith("[gx]"):
                    print(ln)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
