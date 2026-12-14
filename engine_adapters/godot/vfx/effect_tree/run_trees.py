# -*- coding: utf-8 -*-
"""Render effect trees with Godot 4.

    python run_trees.py --trees <tree .json files or folders> --out <output folder> --godot <path to the Godot console binary>
                        [--preset seed|holdout|extended] [--data <folder that contains data/>]
                        [--ids a,b,c | --ids-file ids.txt] [--no-render]

Presets carry the names of the UE executor. seed and holdout are the same here (the screen layer is always drawn).
extended reads trees written for the UE extended preset: the tree is first rewritten by the same code as in UE
(godot_exec/ext.py), then custom materials, draw: textures, gen: cards, decals, surface effects, hit_stop / slow_mo
and the card switches VFX_CARD_ENV_END / VFX_PARTICLE_LOOK / VFX_NIAGARA apply; the README lists what differs from
UE. draw: and gen: run the Python code a tree carries, with the rights of the current user: only render trees you
trust with it.

For each tree: <out>/<id>.gd (the generated GDScript), <out>/<id>.mp4 (768x768, 30 fps, 90 frames) and one entry in
<out>/report.json with the notes of everything the Godot executor approximates or does not render.
Exits with 1 when a tree fails to translate or render.
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PRESETS = {"seed": {}, "holdout": {},
           "extended": {"VFX_CUSTOM_MATERIAL": "1", "VFX_CARD_ENV_END": "1", "VFX_PARTICLE_LOOK": "1", "VFX_NIAGARA": "1",
                        "VFX_ASSET_SLOT": "1", "VFX_AGENT_EXT": "1"}}


def tree_files(paths, ids):
    """--trees takes tree .json files or folders of them, as in the UE executor; --ids / --ids-file pick from them."""
    files = []
    for t in paths:
        if os.path.isdir(t):
            files += sorted(glob.glob(os.path.join(t, "*.json")))
        elif os.path.isfile(t) and t.endswith(".json"):
            files.append(t)
        else:
            sys.exit(f"--trees: {t} is neither a tree .json file nor a folder")
    if ids:
        stem = {os.path.splitext(os.path.basename(f))[0]: f for f in files}
        missing = [i for i in ids if i not in stem]
        if missing:
            sys.exit("ids not found under --trees: " + ", ".join(missing))
        files = [stem[i] for i in dict.fromkeys(ids)]
    return files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trees", required=True, nargs="+", help="tree .json files, or folders of them")
    ap.add_argument("--out", required=True)
    ap.add_argument("--data", default=os.path.join(HERE, "..", "executor_ue"),
                    help="folder that contains data/ (kb, tex3b, assets); default: the UE executor package next to this one")
    ap.add_argument("--godot", default=os.environ.get("GODOT_EXE", "godot"))
    ap.add_argument("--preset", default="seed", choices=sorted(PRESETS))
    ap.add_argument("--ids", default="", help="comma-separated tree ids to pick from --trees")
    ap.add_argument("--ids-file", default="", help="file of tree ids (one per line) to pick from --trees")
    ap.add_argument("--no-render", action="store_true", help="translate only")
    ap.add_argument("--keep-frames", action="store_true")
    ap.add_argument("--skip-existing", action="store_true", help="keep trees whose <out>/<id>.mp4 already exists")
    a = ap.parse_args()

    data = os.path.abspath(a.data)
    if not os.path.isdir(os.path.join(data, "data", "kb")):
        sys.exit(f"{data} has no data/kb: pass --data <folder that contains data/>")
    os.environ["VFX_EDIT_ROOT"] = data
    os.environ["GODOT_EXE"] = a.godot
    os.environ.update(PRESETS[a.preset])
    sys.path.insert(0, HERE)
    import render
    from godot_exec import geometry_convert, translate

    ids = [x for x in a.ids.split(",") if x]
    if a.ids_file:
        ids += [x.strip() for x in open(a.ids_file, encoding="utf-8").read().replace(",", " ").split() if x.strip()]
    files = tree_files(a.trees, ids)
    out = os.path.abspath(a.out)
    if a.skip_existing:
        files = [f for f in files if not os.path.exists(os.path.join(out, os.path.splitext(os.path.basename(f))[0] + ".mp4"))]
    if not files:
        sys.exit("no trees to render")
    os.makedirs(out, exist_ok=True)
    lib = render.prepare_library()

    trees = {os.path.splitext(os.path.basename(f))[0]: json.load(open(f, encoding="utf-8")) for f in files}
    drawn, tree_ext = {}, {}
    from godot_exec import draw, gen, ext
    if a.preset == "extended":                         # draw: textures -> PNG files, gen: cards -> key files
        for tid in list(trees):
            trees[tid], notes, errors = draw.prepare(trees[tid], os.path.join(out, "work", "draw", tid))
            trees[tid], n2, e2 = gen.prepare(trees[tid], os.path.join(out, "work", "gen", tid))
            trees[tid], xn, xlim = ext.prepare(trees[tid])      # what the UE compiler does first under the extended preset
            drawn[tid] = (notes + n2, errors + e2 + xlim)
            tree_ext[tid] = xn
    else:
        for tid in list(trees):
            errors = []
            if '"draw:' in json.dumps(trees[tid]):
                trees[tid] = draw._walk_replace(trees[tid], {})
                errors.append("draw: textures are not drawn without --preset extended: they fall back to bank:noise_tile")
            trees[tid], hit = gen.strip(trees[tid])
            if hit:
                errors.append("gen: program cards are not generated without --preset extended: these elements are drawn "
                              "as written (%s)" % ", ".join(str(h) for h in hit))
            if errors:
                drawn[tid] = ([], errors)
    if not a.no_render:
        geometry_convert.convert(list(trees.values()))

    report, jobs = {}, []
    for tid, tree in trees.items():
        try:
            code, rep = translate(tree, {"id": tid}, lib, ue_effect_id=tree.get("effect_id") or tid)
        except Exception as e:  # noqa: BLE001
            report[tid] = {"ok": False, "stage": "translate", "error": f"{type(e).__name__}: {e}"}
            print(f"[run] {tid}: translate FAILED {type(e).__name__}: {e}")
            continue
        gd = os.path.join(out, f"{tid}.gd")
        open(gd, "w", encoding="utf-8", newline="\n").write(code)
        report[tid] = {"ok": None, "degraded": rep.get("degradations", []) + drawn.get(tid, ([], []))[1],
                       "same_as_ue": rep.get("ue_same_ignored", [])}
        if drawn.get(tid, ([], []))[0]:
            report[tid]["drawn"] = drawn[tid][0]
        if rep.get("custom_materials"):
            report[tid]["custom_materials"] = sorted(set(rep["custom_materials"]))
        if rep.get("program_cards"):
            report[tid]["program_cards"] = rep["program_cards"]
        if tree_ext.get(tid):
            report[tid]["tree_ext"] = tree_ext[tid]
        if rep.get("card_ext"):
            report[tid]["card_ext"] = rep["card_ext"]
        jobs.append({"code": gd, "effect_id": tid, "out_mp4": os.path.join(out, f"{tid}.mp4")})

    if not a.no_render:
        res = render.render_code(jobs, os.path.join(out, "work"), keep_frames=a.keep_frames)
        for tid, r in res.items():
            report[tid].update({k: r.get(k) for k in ("ok", "stage", "frames", "error", "runtime_errors", "shader_errors")
                                if r.get(k) not in (None, [], "")})
            report[tid]["ok"] = bool(r.get("ok"))
            if r.get("black"):
                report[tid]["degraded"] = report[tid]["degraded"] + ["every sampled frame of the video is black: the scene was not drawn (an invalid value in a shader can do this)"]
            if r.get("shader_errors") and report[tid].get("custom_materials"):   # the engine rejected a translated shader
                report[tid]["degraded"] = report[tid]["degraded"] + [
                    "a custom material did not compile in Godot and its element is not drawn correctly (elements with a "
                    "custom material: %s): %s" % (", ".join(report[tid]["custom_materials"]), e) for e in r["shader_errors"][:4]]
    # this run fails when a tree did not translate, or (when rendering) did not render
    failed = [t for t, r in report.items() if r.get("ok") is False or (not a.no_render and not r.get("ok"))]
    rp = os.path.join(out, "report.json")
    if a.skip_existing and os.path.exists(rp):
        old = json.load(open(rp, encoding="utf-8"))
        old.update(report)
        report = old
    json.dump(report, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    n_ok = sum(1 for r in report.values() if r.get("ok"))
    n_deg = sum(1 for r in report.values() if r.get("degraded"))
    print(f"[run] {len(report)} trees, {n_ok} rendered, {n_deg} with notes -> {out}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
