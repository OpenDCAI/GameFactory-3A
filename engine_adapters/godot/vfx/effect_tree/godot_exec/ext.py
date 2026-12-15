# -*- coding: utf-8 -*-
"""Host side of the tree extensions of the UE executor's extended preset (shared by the Godot and Unity executors).

agent_ext.py in this folder is a byte-for-byte copy of executor_ue/engine/ue_render_agent/agent_ext.py: the rewriting of a
tree before it is compiled and the parameter conversions are taken from it unchanged, so the three engines read a tree
the same way. Only what an engine draws is written per engine.

prepare(tree) does what the UE compiler does first under VFX_AGENT_EXT (normalize_tree): one element per spawn.rates
entry ("at" moves its start), short envelope.cycle replayed, more than 600 mesh particles split, carrier and lighting
aliases, lighting = distortion as a custom material, mesh_orientation, colours of the screen layer, conform_to_target as
a relation. It then attaches the card parameters of every billboard element (element["_ext"]["card"]).
"""
import copy
import importlib
import math
import os

_AX = None
IRID_LUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "luts", "lut_iridescent.png").replace("\\", "/")


class _V(object):
    """What the UE code expects from unity_to_ue_cm: a point with x, y, z."""
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


def to_ue(q):
    """Tree metres (Unity axes) to UE centimetres."""
    return _V(-float(q[2]) * 100.0, float(q[0]) * 100.0, float(q[1]) * 100.0)


def ax():
    """agent_ext with every extension set on, as the UE extended preset has them."""
    global _AX
    if _AX is None:
        for k in ("VFX_AGENT_EXT2", "VFX_AGENT_EXT3", "VFX_AGENT_EXT4"):
            os.environ[k] = "1"
        _AX = importlib.import_module(__package__ + ".agent_ext" if __package__ else "agent_ext")
    return _AX


def poly_point(poly, t):
    """agent_ext.spline_point on a prepared polyline (_poly200): the point at t in [0, 1] and the direction there."""
    t = min(max(float(t), 0.0), 1.0)
    i = min(int(t * (len(poly) - 1)), len(poly) - 2)
    p, q = poly[i], poly[i + 1]
    return tuple(float(x) for x in p), tuple(float(q[k]) - float(p[k]) for k in range(3))


def _gen(element):
    return any(str(a.get("ref", "")).startswith("gen:") or (a.get("meta") or {}).get("gen_cards")
               for a in element.get("assets") or [] if isinstance(a, dict))


def card_params(element):
    """The extended card material's parameters of a billboard element: {"vecs": {name: [x, y, z]}, "used": [...],
    "gather": [scatter, [x, y, z] in metres, seconds, delay] or None}. Vectors P25 and F0..F15 are UE centimetres."""
    A = ax()
    tp = ((((element.get("spawn") or {}).get("topology") or [{}])[0]) or {}).get("params") or {}
    center = tp.get("center") or tp.get("position") or [0.0, 1.0, 0.0]
    env = (element.get("phase") or {}).get("envelope") or {}
    vecs, used, gather = A.card_ax_vecs(element, to_ue, float(env.get("start", 0.0) or 0.0), center)
    return {"vecs": {k: [float(x) for x in v] for k, v in vecs.items()}, "used": sorted(used),
            "gather": None if gather is None else [float(gather[0]), [float(x) for x in gather[1]], float(gather[2]), float(gather[3])],
            "center": [float(x) for x in center]}


def _first_card_m(element):
    """Where the first card of a gen: element is spawned (tree metres), or None."""
    try:
        import json
        from . import gen
        a = gen.asset_of(element)
        data = json.load(open(a["meta"]["file"], encoding="utf-8"))
        cards = data.get("cards") if isinstance(data, dict) else data
        x, y, z = (float(v) for v in cards[0]["location"])           # UE cm
        return [y / 100.0, z / 100.0, -x / 100.0]
    except Exception:
        return None


def auto_lights(tree):
    """VFX_AGENT_EXT3: a tree without a light gets a point light for each of its bright main elements (at most 3):
    role main_form / event_burst, carrier billboard / mesh / strip, additive. max(0.8, min(0.9 * intensity, 2.5)) cd,
    radius 260 cm, the element's colour, at the element (not lower than 25 cm), on the element's envelope. The
    lights are added to the tree as light elements; returns the notes."""
    els = [e for e in tree.get("elements") or [] if isinstance(e, dict)]
    if any(((e.get("carriers") or [{}])[0] or {}).get("topology") == "light" for e in els):
        return []
    notes, add = [], []
    for e in els:
        car0 = (e.get("carriers") or [{}])[0] or {}
        app0 = car0.get("appearance") or {}
        if e.get("kind") == "screen" or e.get("role") not in ("main_form", "event_burst") \
                or car0.get("topology") not in ("billboard", "mesh", "strip"):
            continue
        if str(app0.get("blend", "additive")) != "additive" or len(add) >= 3:
            continue
        pp0 = app0.get("params") or {}
        tp0 = ((((e.get("spawn") or {}).get("topology") or [{}])[0] or {}).get("params") or {})
        pos, where = tp0.get("position") or tp0.get("center"), ""
        try:
            if pos is None:                                 # UE takes the element's first actor
                if car0.get("topology") == "mesh":
                    cps = tp0.get("control_points")
                    pos = (cps[0] if _AX._pts_ok(cps) else tp0.get("from")) or [0.0, 1.0, 0.0]
                    where = " (at the element's first point)"
                else:
                    pos = _first_card_m(e) or [0.0, 0.0, 0.0]     # cards and strips are built around the world origin
            pos = [float(pos[0]), max(float(pos[1]), 0.25), float(pos[2])]
            pk = max(0.8, min(0.9 * float(pp0.get("intensity", 1.0) or 1.0), 2.5))
        except Exception as ex:
            notes.append("%s: no automatic light (%s: %s)" % (e.get("id"), type(ex).__name__, str(ex)[:80]))
            continue
        env0 = (e.get("phase") or {}).get("envelope") or {}
        g = lambda k, d=0.0: float(env0.get(k, d) or 0.0)
        app = max(float(env0.get("appearance", 0.1)), 0.05)
        dis = float(env0.get("dissipation", 0.1))
        total = max(g("appearance") + g("climax") + g("sustain") + g("dissipation"), 0.2)
        light = {"id": "%s__light" % e.get("id"), "role": "detail", "kind": "light", "space": "local",
                 "phase": {"trigger": "burst", "envelope": {"start": g("start"), "appearance": app, "climax": 0.0,
                                                           "sustain": max(total - app - dis, 0.0), "dissipation": dis,
                                                           "curve": "ease_out", "cycle": 0.0}},
                 "spawn": {"rates": [{"technique": "burst", "count": 1}],
                           "topology": [{"technique": "single_placement", "params": {"position": pos}}]},
                 "motion": [],
                 "carriers": [{"topology": "light", "params": {"intensity": pk * 2000.0, "_radius_cm": 260.0},
                               "appearance": {"lighting": "unlit", "blend": "additive", "techniques": [],
                                              "params": ({"color": pp0["color"]} if pp0.get("color") else {})}}],
                 "_ext": {"auto_light": e.get("id")}}
        add.append(light)
        notes.append("%s: automatic point light (%.1f cd, on the element's envelope, colour %s)%s" % (e.get("id"), pk, pp0.get("color"), where))
    tree["elements"] = (tree.get("elements") or []) + add
    return notes


SHELL_SCALE = 1.012
SURFACE_N = 4000


def _glb_tris(path):
    """Triangles of a .glb as an (n, 3, 3) array in glTF axes (metres, y up), node transforms applied."""
    import json as _json
    import struct
    import numpy as np
    data = open(path, "rb").read()
    jl = struct.unpack_from("<I", data, 12)[0]
    js = _json.loads(data[20:20 + jl].decode("utf-8"))
    bl = struct.unpack_from("<I", data, 20 + jl)[0]
    blob = memoryview(data)[28 + jl:28 + jl + bl]
    ctype = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
    ncomp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}

    def acc(i):
        a = js["accessors"][i]
        bv = js["bufferViews"][a["bufferView"]]
        dt, nc = np.dtype(ctype[a["componentType"]]), ncomp[a["type"]]
        off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
        stride = bv.get("byteStride") or dt.itemsize * nc
        if stride == dt.itemsize * nc:
            arr = np.frombuffer(blob, dt, a["count"] * nc, off).reshape(a["count"], nc)
        else:
            arr = np.stack([np.frombuffer(blob, dt, nc, off + k * stride) for k in range(a["count"])])
        return arr.astype(np.float64 if a["componentType"] == 5126 else np.int64)

    def local(nd):
        if "matrix" in nd:
            return np.array(nd["matrix"], float).reshape(4, 4).T
        m = np.eye(4)
        if "scale" in nd:
            m = np.diag(list(nd["scale"]) + [1.0]) @ m
        if "rotation" in nd:
            x, y, z, w = nd["rotation"]
            r = np.eye(4)
            r[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
            m = r @ m
        if "translation" in nd:
            t = np.eye(4)
            t[:3, 3] = nd["translation"]
            m = t @ m
        return m

    out = []

    def walk(ni, parent):
        nd = js["nodes"][ni]
        m = parent @ local(nd)
        if "mesh" in nd:
            for pr in js["meshes"][nd["mesh"]]["primitives"]:
                if pr.get("mode", 4) != 4 or "POSITION" not in pr.get("attributes", {}):
                    continue
                pos = acc(pr["attributes"]["POSITION"])
                pos = pos @ m[:3, :3].T + m[:3, 3]
                idx = acc(pr["indices"]).reshape(-1) if "indices" in pr else np.arange(len(pos))
                out.append(pos[idx[:len(idx) // 3 * 3].astype(int)].reshape(-1, 3, 3))
        for c in nd.get("children", []):
            walk(c, m)

    for root in (js.get("scenes") or [{"nodes": list(range(len(js["nodes"])))}])[js.get("scene", 0)].get("nodes", []):
        walk(root, np.eye(4))
    return np.concatenate(out) if out else np.zeros((0, 3, 3))


# the basic shapes whose placement is reproduced here (names as the executors alias them)
_SURFACE_PRIMS = {"sphere": "sphere", "ball": "sphere", "hemisphere": "sphere", "box": "cube", "cube": "cube",
                  "cylinder": "cylinder", "beam": "cylinder", "pillar": "cylinder", "column": "cylinder", "cone": "cone"}


def _prim_tris(prim):
    """Triangles of a UE basic shape in its local cm (100 cm across), as an (n, 3, 3) array, or None."""
    import numpy as np
    prim = _SURFACE_PRIMS.get(str(prim))
    T = []
    if prim == "sphere":
        nu, nv = 32, 16
        P = lambda i, j: (50 * math.sin(math.pi * j / nv) * math.cos(2 * math.pi * i / nu), 50 * math.sin(math.pi * j / nv) * math.sin(2 * math.pi * i / nu),
                          50 * math.cos(math.pi * j / nv))
        for i in range(nu):
            for j in range(nv):
                a, b, c, d = P(i, j), P(i + 1, j), P(i + 1, j + 1), P(i, j + 1)
                T += [(a, b, c), (a, c, d)]
    elif prim == "cube":
        for ax in range(3):
            for sg in (-50.0, 50.0):
                q = []
                for u, v in ((-50, -50), (50, -50), (50, 50), (-50, 50)):
                    p = [0.0, 0.0, 0.0]
                    p[ax], p[(ax + 1) % 3], p[(ax + 2) % 3] = sg, u, v
                    q.append(tuple(p))
                T += [(q[0], q[1], q[2]), (q[0], q[2], q[3])]
    elif prim in ("cylinder", "cone"):
        nu = 32
        rt = 50.0 if prim == "cylinder" else 0.0
        for i in range(nu):
            a0, a1 = 2 * math.pi * i / nu, 2 * math.pi * (i + 1) / nu
            b0, b1 = (50 * math.cos(a0), 50 * math.sin(a0), -50.0), (50 * math.cos(a1), 50 * math.sin(a1), -50.0)
            t0, t1 = (rt * math.cos(a0), rt * math.sin(a0), 50.0), (rt * math.cos(a1), rt * math.sin(a1), 50.0)
            T += [(b0, b1, t1), (b0, t1, t0), ((0.0, 0.0, -50.0), b0, b1), ((0.0, 0.0, 50.0), t0, t1)]
    else:
        return None
    return np.array(T, float)


def _target_tris_ue(target):
    """World triangles (UE cm) of a single-placement mesh element as the executors place it, its location, or (None, why)."""
    import numpy as np
    from .common import VFX_EDIT
    car = (target.get("carriers") or [{}])[0] or {}
    cp = car.get("params") or {}
    topo = (((target.get("spawn") or {}).get("topology") or [{}])[0]) or {}
    if car.get("topology") != "mesh" or topo.get("technique") not in (None, "single_placement"):
        return None, "the target is not a single mesh"
    tp = topo.get("params") or {}
    loc = list(_u2ue(tp.get("position") or tp.get("center") or [0.0, 1.0, 0.0]))
    g = lambda k, d=0.0: float(cp.get(k, d) if cp.get(k) is not None else d)
    scale = g("scale", 0.5)
    gen = [a for a in target.get("assets") or [] if isinstance(a, dict) and a.get("kind") in ("mesh", "generated_mesh")]
    if gen:
        path = os.path.join(VFX_EDIT, "data", "assets", "gen_mesh", str(gen[0].get("ref")), "model.glb")
        if not os.path.isfile(path):
            return None, "the mesh file of %s is not in the data folder" % gen[0].get("ref")
        t = _glb_tris(path)
        if not len(t):
            return None, "no triangles in %s" % gen[0].get("ref")
        t = t[:, :, [0, 2, 1]] * 100.0                       # glTF (x, y up, z) metres -> the mesh's UE local (x, z, y) cm
        lo, hi = t.reshape(-1, 3).min(axis=0), t.reshape(-1, 3).max(axis=0)
        s = scale * 100.0 / max(float((hi - lo).max()), 1e-3)
        if cp.get("ground", False):
            loc[2] = loc[2] - float(lo[2]) * s
        scl = (s, s, s)
    else:
        prim = str(cp.get("primitive", "sphere"))
        t = _prim_tris(prim)
        if t is None or any(cp.get(k) for k in ("pivot", "orient_up", "orientation", "upright", "twist")):
            return None, "only prop meshes and plain sphere / cube / cylinder / cone targets are sampled here, not this %s" % prim
        prim = _SURFACE_PRIMS[prim]
        s = scale * 2.0
        if prim in ("cylinder", "cone") and cp.get("height") is not None:
            scl = (scale * 2.0, scale * 2.0, g("height", scale * 4.0))
        else:
            sx = cp.get("scale_xyz")
            scl = (s * float(sx[2]), s * float(sx[0]), s * float(sx[1])) if isinstance(sx, list) and len(sx) == 3 else (s, s, s)
    roll, pitch, yaw = g("roll_deg"), g("pitch_deg"), g("yaw_deg")
    X, Y, Z = (_rot_vec(roll, pitch, yaw, v) for v in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)))
    R = np.array([X, Y, Z], float).T                         # columns = the rotated axes
    w = (t * np.array(scl, float)) @ R.T + np.array(loc, float)
    return w, loc


def surface_points(tree, notes, limits):
    """Real surface spawn (UE conform_points under the extended preset): an element spawned on mesh_surface /
    skinned_surface that a `conforms` relation ties to a mesh element takes its spawn points from that mesh: 4000
    points, uniform by area over the mesh as it is placed (seed 7). They go into the spawn parameters as `_surface`
    = {"pts": [[x, y, z] in tree metres], "axis": [x, z] of the target}; the outward direction of a point is the
    horizontal direction away from that axis. Without them the engines keep the mannequin-sized capsule."""
    import bisect
    import random
    els = [e for e in tree.get("elements") or [] if isinstance(e, dict)]
    by_id = {e.get("id"): e for e in els}
    cache = {}
    for r in tree.get("relations") or []:
        if not isinstance(r, dict) or r.get("type") != "conforms":
            continue
        e, src = by_id.get(r.get("target")), by_id.get(r.get("source"))
        if e is None or src is None:
            continue
        tq = (((e.get("spawn") or {}).get("topology") or [{}])[0]) or {}
        if tq.get("technique") not in ("mesh_surface", "skinned_surface"):
            continue
        sid = src.get("id")
        if sid not in cache:
            try:
                tris, loc = _target_tris_ue(src)
                if tris is None:
                    cache[sid] = (None, loc)
                else:
                    import numpy as np
                    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
                    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
                    keep = area > 0
                    a, b, c, area = a[keep], b[keep], c[keep], area[keep]
                    cum = np.cumsum(area).tolist()
                    rnd = random.Random(7)
                    pts = []
                    for _ in range(SURFACE_N):
                        k = min(bisect.bisect_left(cum, rnd.random() * cum[-1]), len(cum) - 1)
                        r1, r2 = rnd.random(), rnd.random()
                        if r1 + r2 > 1:
                            r1, r2 = 1 - r1, 1 - r2
                        v = a[k] + r1 * (b[k] - a[k]) + r2 * (c[k] - a[k])
                        pts.append([round(float(v[1]) / 100.0, 4), round(float(v[2]) / 100.0, 4), round(-float(v[0]) / 100.0, 4)])
                    cache[sid] = ({"pts": pts, "axis": [round(loc[1] / 100.0, 4), round(-loc[0] / 100.0, 4)]}, None)
            except Exception as ex:
                cache[sid] = (None, "%s: %s" % (type(ex).__name__, str(ex)[:120]))
        surf, why = cache[sid]
        if surf is None:
            limits.append("%s: the surface of %s could not be sampled (%s): spawned on a mannequin-sized capsule instead" % (e.get("id"), sid, why))
            continue
        tq.setdefault("params", {})
        if not isinstance(tq["params"], dict):
            tq["params"] = {}
        tq["params"]["_surface"] = surf
        notes.append("%s: spawned on %d points of the real surface of %s" % (e.get("id"), len(surf["pts"]), sid))


def overlay_shells(tree, notes, limits):
    """VFX_AGENT_EXT4, surface effects (a mesh element with role target_overlay or carrier.params.overlay_target).
    UE puts the effect's material in the overlay slot of every mesh of the target (the stage mannequin or a mesh
    element of the tree) and also places a shell: one more copy of the mesh at the same place, 1.2 % larger, with
    the same material. Both are drawn (measured on renders: an additive effect comes out twice as bright as one
    layer), the material carries the element's own envelope, and neither layer moves. Here the element is rewritten
    into a copy of the target: its spawn, assets and mesh parameters, the effect's material as a custom material,
    no motion. `_ext.shell` tells the engine to place every piece twice (as it is, and `scale` times larger) and
    how the mask is seeded."""
    A = ax()
    if not A.AGENT4:
        return
    els = [e for e in tree.get("elements") or [] if isinstance(e, dict)]
    by_id = {e.get("id"): e for e in els}
    char = A._char_id(tree)
    drop = []
    for e in els:
        car = (e.get("carriers") or [{}])[0] or {}
        cpar = car.get("params") or {}
        if e.get("kind") == "screen" or car.get("topology") != "mesh" or not (e.get("role") == "target_overlay" or cpar.get("overlay_target")):
            continue
        appr = car.get("appearance") or {}
        ap = appr.get("params") or {}
        techs = {t.get("technique"): (t.get("params") or {}) for t in (appr.get("techniques") or []) if isinstance(t, dict)}
        cmo = ap.get("custom_material") if isinstance(ap.get("custom_material"), dict) else \
            appr.get("custom_material") if isinstance(appr.get("custom_material"), dict) else None
        if cmo:
            spec = copy.deepcopy(cmo)
        else:
            spec = {"blend": str(appr.get("blend", "additive")), "emissive": str(ap.get("color", "#ffffff")),
                    "emissive_intensity": float(ap.get("intensity", 2.0) or 2.0), "opacity": float(ap.get("opacity", 1.0) or 1.0)}
            fz = techs.get("fresnel")
            if fz is not None:
                spec["fresnel"] = {"color": str(ap.get("color_to", ap.get("color", "#ffffff"))),
                                   "intensity": float(fz.get("strength", 1.5) or 1.5), "power": float(fz.get("power", 2.5) or 2.5)}
            mt = (techs.get("noise_mask") or {}).get("texture") or (techs.get("dissolve") or {}).get("texture")
            if mt:
                spec["mask"] = mt
            if techs.get("uv_scroll") and isinstance((techs.get("uv_scroll") or {}).get("speed"), (list, tuple)):
                spec["scroll"] = list(techs["uv_scroll"]["speed"])[:2]
        spec.setdefault("push_cm", float(cpar.get("push_cm", 1.5) or 1.5))
        spec.setdefault("disc_edge", False)            # the round cut belongs to an element's own disc sheet, not to a shell
        target = str(cpar.get("overlay_target") or ((e.get("motion") or [{}])[0].get("params") or {}).get("target") or "human_dummy")
        tid = char if (target in A.CHAR_ALIAS or target == char) else target
        tgt = by_id.get(tid)
        tcar = ((tgt or {}).get("carriers") or [{}])[0] or {}
        if tgt is None or tgt is e or tcar.get("topology") != "mesh":
            limits.append("%s: overlay target %s is not in the tree (no such mesh element, or no mannequin): the surface effect is not drawn" % (e.get("id"), target))
            drop.append(e)
            continue
        e["role"] = "support_form"
        e["assets"] = copy.deepcopy(tgt.get("assets") or [])
        e["spawn"] = {"rates": [{"technique": "burst", "count": 1}],
                      "topology": copy.deepcopy((tgt.get("spawn") or {}).get("topology") or [])}
        e["motion"] = []
        car["params"] = copy.deepcopy(tcar.get("params") or {})
        car["appearance"] = {"lighting": "unlit", "blend": str(spec.get("blend", "additive")), "techniques": [],
                             "params": {"custom_material": spec, "keep_asset_material": False}}
        e.setdefault("_ext", {})["shell"] = {"target": tid, "scale": SHELL_SCALE, "mask_seed": "overlay_mask"}
        notes.append("%s: surface effect drawn as a shell over %s" % (e.get("id"), tid))
    shells = {e.get("id") for e in els if (e.get("_ext") or {}).get("shell")} | {e.get("id") for e in drop}
    if shells and tree.get("relations"):          # conform_to_target on a surface effect only names its target
        tree["relations"] = [r for r in tree["relations"] if not (isinstance(r, dict) and r.get("type") == "conforms" and r.get("target") in shells)]
    if drop:
        tree["elements"] = [e for e in tree.get("elements") or [] if not any(e is d for d in drop)]


def prepare(tree):
    """(tree as the extended compiler reads it, notes, limits). limits are what the extension cannot do; they belong
    in the report's degraded list. The tree passed in is not changed."""
    A = ax()
    out, raw = A.normalize_tree(tree)
    notes, limits = [], []
    for n in raw:
        if n.startswith("LIMIT:"):
            _, eid, msg = n.split(":", 2)
            limits.append("%s: %s" % (eid, msg))
        else:
            notes.append(n)
    overlay_shells(out, notes, limits)
    surface_points(out, notes, limits)
    for e in out.get("elements") or []:             # UE draws a card's own colour atlas (asset meta channels = rgba); not ported
        if isinstance(e, dict) and any(isinstance(a, dict) and a.get("kind") in ("flipbook", "texture")
                                       and str((a.get("meta") or {}).get("channels", "")).lower() == "rgba" for a in e.get("assets") or []):
            limits.append("%s: a colour atlas on cards (asset meta channels = rgba) is drawn by the UE executor only; "
                          "here the cards keep their greyscale shape and the element colour" % e.get("id"))
    for e in out.get("elements") or []:             # Unreal assets plugged in through element.assets exist in the UE project only
        for a in (e.get("assets") or []) if isinstance(e, dict) else []:
            if isinstance(a, dict) and (a.get("kind") == "material" or str(a.get("ref") or "").startswith("/Game/")):
                limits.append("%s: asset %s is an Unreal asset; only the UE executor can use it, the element is drawn without it"
                              % (e.get("id"), a.get("ref")))
    for e in out.get("elements") or []:             # fx: meshes are not part of the package. UE keeps the element's stand-in
        if not isinstance(e, dict):                   # shape and scales it so that its longest side is carriers[].params.scale metres
            continue
        fx = [a for a in e.get("assets") or [] if isinstance(a, dict) and a.get("kind") == "mesh" and str(a.get("ref") or "").startswith("fx:")]
        car = (e.get("carriers") or [{}])[0]
        if fx and isinstance(car, dict):
            cp = dict(car.get("params") or {})
            cp["scale"] = 0.5 * float(cp.get("scale", 1.0) or 0.0)       # the basic shapes are 1 m across at scale 0.5
            cp.pop("height", None)
            cp.pop("scale_xyz", None)
            car["params"] = cp
            e["assets"] = [a for a in e["assets"] if a not in fx]
            limits.append("%s: asset %s: the fx: mesh library is not part of this package; a stand-in shape is drawn, its longest "
                          "side carriers[].params.scale metres (as in UE)" % (e.get("id"), fx[0].get("ref")))
    for e in out.get("elements") or []:             # conform_to_target has been turned into a surface spawn (or reported) above;
        if isinstance(e, dict) and isinstance(e.get("motion"), list):      # as a motion block it does nothing in UE
            e["motion"] = [m for m in e["motion"] if not (isinstance(m, dict) and m.get("technique") == "conform_to_target")]
    for e in out.get("elements") or []:
        if not isinstance(e, dict) or e.get("kind") == "screen":
            continue
        car = (e.get("carriers") or [{}])[0] or {}
        if any(t.get("technique") == "iridescent" for t in (car.get("appearance") or {}).get("techniques") or [] if isinstance(t, dict)):
            e.setdefault("_ext", {})["irid_lut"] = IRID_LUT
        if car.get("topology") in ("mesh", "strip"):          # P8 .. P10 of the extended mesh / strip master (read by the Unity compiler)
            app = car.get("appearance") or {}
            techs = [t for t in app.get("techniques") or [] if isinstance(t, dict)]
            if A.wants_mesh_ax(app) and not any("sphere_cutout_radius_m" in (t.get("params") or {}) for t in techs):
                vecs = {k: list(v) for k, v in A.mesh_tile_vecs(app).items()}
                for t in techs:
                    if t.get("technique") == "polar_sweep" and (t.get("params") or {}).get("mode") != "off":
                        sw = A.mesh_sweep_vec(t.get("params"), (e.get("phase") or {}).get("envelope") or {})
                        if sw:
                            vecs["P8"] = list(sw)
                e.setdefault("_ext", {})["mesh_ax"] = vecs
        for tq in (e.get("spawn") or {}).get("topology") or []:
            # a spline through any number of control points other than 4 (4 = the base cubic Bezier): the curve as
            # points at equal arc length, 201 for spawn positions (agent_ext.spline_point) and 121 for a strip
            tpp = tq.get("params") if isinstance(tq, dict) else None
            cps = (tpp or {}).get("control_points")
            if tq.get("technique") in ("spline_trajectory", "sequential") and A._pts_ok(cps) and len(cps) != 4:
                key = [tuple(float(x) for x in c) for c in cps]
                tpp["_poly200"] = [list(q) for q in A.catmull_rom(key, n=200)]
                tpp["_poly120"] = [list(q) for q in A.catmull_rom(key, n=120)]
        if car.get("topology") == "billboard" and not _gen(e):
            try:
                e.setdefault("_ext", {})["card"] = card_params(e)
            except Exception as ex:                                   # a malformed parameter: the card is drawn without them
                limits.append("%s: card extension parameters could not be read (%s: %s)" % (e.get("id"), type(ex).__name__, str(ex)[:120]))
    notes += auto_lights(out)
    for e in out.get("elements") or []:             # what a transform track needs besides the actor's own motion list (read by the Unity compiler)
        if isinstance(e, dict) and e.get("kind") != "screen" and ((e.get("carriers") or [{}])[0] or {}).get("topology") != "billboard":
            c = motion_ctx(e)
            fl = c["flow"]
            e.setdefault("_ext", {})["track"] = {
                "motion_ext": c["motion_ext"], "center": list(c["center"]),
                "flow": None if not fl else {"pts_cm": [list(q) for q in fl["pts_cm"]], "speed_u": fl["speed_u"], "once": bool(fl["once"]),
                                              "start": fl["start"], "stagger": fl["stagger"]}}
    return out, notes, limits


# ---------------------------------------------------------------------------------------------------------------
# Motion of meshes and strips under the extended preset. UE writes one transform track per actor: a key every 3 frames,
# linear in between. ue_keys() is that track, with the same formulas (the extension parts come from agent_ext unchanged).
N_FRAMES, FPS = 90, 30


def _u2ue(v, scale=100.0):
    return (-float(v[2]) * scale, float(v[0]) * scale, float(v[1]) * scale)


def _rot_vec(roll, pitch, yaw, v):
    """FRotator(pitch, yaw, roll).RotateVector(v)."""
    sr, cr = math.sin(math.radians(roll)), math.cos(math.radians(roll))
    sp, cp = math.sin(math.radians(pitch)), math.cos(math.radians(pitch))
    sy, cy = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    x = (cp * cy, cp * sy, sp)
    y = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
    z = (-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)
    return tuple(x[i] * v[0] + y[i] * v[1] + z[i] * v[2] for i in range(3))


def motion_ctx(element):
    """What the UE compiler hands to the transform track of a mesh or strip element besides the actor's own motion list:
    the element-level motions merged into every actor, the element centre (UE cm) and the path of flow_along_spline."""
    AX = ax()
    car = ((element.get("carriers") or [{}])[0] or {}).get("topology")
    tp0 = ((((element.get("spawn") or {}).get("topology") or [{}])[0] or {}).get("params") or {})
    c0 = tp0.get("center") or tp0.get("position") or [0.0, 1.0, 0.0]
    out = {"motion_ext": [], "flow": None, "center": _u2ue(c0)}
    if car != "billboard":
        out["motion_ext"] = [m for m in (element.get("motion") or []) if m.get("technique") in AX.MERGE_EXT]
        if car == "mesh":
            out["flow"] = AX.flow_spec(element)
    return out


def ue_keys(motion, base_loc, base_scale, base_rot, base_scale_vec=None, pivot=None, ctx=None):
    """[lx, ly, lz, roll, pitch, yaw, sx, sy, sz] for frames 0, 3, .. 90, or None when UE writes no track.
    base_loc / pivot in UE cm, base_rot = (roll, pitch, yaw) in degrees, ctx = motion_ctx(element)."""
    AX = ax()
    ctx = ctx or {}
    motion = AX.merge_ext(motion, ctx.get("motion_ext"))
    center, flow = ctx.get("center"), ctx.get("flow")
    spin = pulse = 0.0
    spin_axis = "yaw"
    spin_curve = None
    drift_accel = 0.0
    arc = grow = swing = orbit = None
    drift = None
    drift_decay = 0.0
    for m in motion:
        if m.get("technique") == "orbit":
            orbit = m.get("params") or {}
        if m.get("technique") == "transform_curve":
            p = m.get("params") or {}
            spin = float(p.get("spin", 0.0))
            spin_axis = str(p.get("spin_axis", "yaw"))
            pulse = float(p.get("pulse", 0.0))
            grow = p.get("grow")
            swing = p.get("swing")
            drift = p.get("drift")
            drift_decay = float(p.get("drift_decay", 0.0))
            if p.get("spin_turns") is not None:
                spin_curve = {"turns": float(p["spin_turns"]), "dur": max(float(p.get("spin_duration", 1.0)), 1e-3),
                              "delay": float(p.get("spin_delay", 0.0)), "ease": str(p.get("spin_ease", "ease_out"))}
            drift_accel = float(p.get("drift_accel", 0.0))
        if m.get("technique") == "projectile_arc":
            arc = m.get("params") or {}
    ext = AX.ext_motion(motion)
    if "flow_along_spline" in ext:
        if flow:
            ext["flow_along_spline"] = flow
        else:
            ext.pop("flow_along_spline")
    bx, by, bz = (float(v) for v in base_loc)
    b_roll, b_pitch, b_yaw = (float(v) for v in base_rot)
    ctr = tuple(center) if center is not None else (0.0, 0.0, bz)
    seed = (bx * 0.013 + by * 0.029 + bz * 0.007) % 97.0
    if spin == 0.0 and pulse == 0.0 and arc is None and grow is None and swing is None and drift is None \
            and orbit is None and not ext and spin_curve is None:
        return None
    orb = None
    if orbit is not None:
        c = orbit.get("center", [0.0, 0.0, 0.0])
        cc = _u2ue(c)
        vertical = orbit.get("plane", "xz") == "xy"
        odx, ody = (by - cc[1], bz - cc[2]) if vertical else (bx - cc[0], by - cc[1])
        orb = {"vertical": vertical, "cx": cc[1] if vertical else cc[0], "cy": cc[2] if vertical else cc[1],
               "r": math.hypot(odx, ody), "a0": math.atan2(ody, odx),
               "w": (2.0 * math.pi / max(float(orbit.get("period", 1.5)), 0.05)) * (-1.0 if orbit.get("clockwise") else 1.0),
               "bob": float(orbit.get("bob", 0.0)) * 100.0, "inward": float(orbit.get("inward", 0.0)) * 100.0,
               "face": bool(orbit.get("face_radial"))}
    start_loc = None
    if arc is not None and arc.get("start") is not None:
        start_loc = _u2ue(arc["start"])
    flight = float((arc or {}).get("duration", 1.2))
    lift = float((arc or {}).get("arc_height", 0.0)) * 100.0
    delay = float((arc or {}).get("delay", 0.0))
    keys = []
    for fr in range(0, N_FRAMES + 1, 3):
        t = fr / float(FPS)
        spin_deg = spin * 360.0 * t / 3.0
        if spin_curve is not None:
            spin_deg = spin_curve["turns"] * 360.0 * AX.ease_k((t - spin_curve["delay"]) / spin_curve["dur"], spin_curve["ease"])
        yaw = b_yaw + (spin_deg if spin_axis == "yaw" else 0.0)
        roll_v, pitch_v = b_roll, b_pitch
        if spin_axis == "roll":
            roll_v += spin_deg
        elif spin_axis == "pitch":
            pitch_v += spin_deg
        if swing:
            sw = float(swing.get("deg", 30.0)) * math.sin(2.0 * math.pi * t / max(float(swing.get("period", 1.2)), 0.05))
            sax = swing.get("axis", "yaw")
            if sax == "roll":
                roll_v += sw
            elif sax == "pitch":
                pitch_v += sw
            else:
                yaw += sw
        s = base_scale * (1.0 + pulse * math.sin(t * 2.0 * math.pi / 1.5))
        if grow:
            g0 = float(grow.get("from", 0.2)); g1 = float(grow.get("to", 1.0))
            gk = max(0.0, min(1.0, (t - float(grow.get("delay", 0.0))) / max(float(grow.get("duration", 1.5)), 1e-3)))
            if grow.get("ease") == "out":
                gk = 1.0 - (1.0 - gk) ** 2.6
            s *= g0 + (g1 - g0) * gk
        lx, ly, lz = bx, by, bz
        if orb is not None:
            a = orb["a0"] + orb["w"] * t
            if orb["face"]:
                yaw += math.degrees(orb["w"] * t)
            rr = max(4.0, orb["r"] - orb["inward"] * t)
            lx = orb["cx"] + rr * math.cos(a)
            ly = orb["cy"] + rr * math.sin(a)
            lz = bz + orb["bob"] * math.sin(2.0 * a)
            if orb["vertical"]:
                lx, ly, lz = bx, orb["cx"] + rr * math.cos(a), orb["cy"] + rr * math.sin(a)
        if drift:
            dv = _u2ue(drift, 100.0)
            fac = t if drift_decay <= 0.0 else (1.0 - math.exp(-drift_decay * t)) / drift_decay
            lx += dv[0] * fac; ly += dv[1] * fac; lz += dv[2] * fac
            if drift_accel != 0.0:
                dl = math.sqrt(dv[0] ** 2 + dv[1] ** 2 + dv[2] ** 2) or 1.0
                a2 = 0.5 * drift_accel * 100.0 * t * t / dl
                lx += dv[0] * a2; ly += dv[1] * a2; lz += dv[2] * a2
        if start_loc is not None:
            k = max(0.0, min(1.0, (t - delay) / max(flight, 1e-3)))
            if arc.get("ease"):
                k = AX.ease_k(k, arc.get("ease"))
            lx = start_loc[0] + (bx - start_loc[0]) * k
            ly = start_loc[1] + (by - start_loc[1]) * k
            lz = start_loc[2] + (bz - start_loc[2]) * k + lift * 4.0 * k * (1.0 - k)
        if ext:
            o = AX.motion_offset(ext, t, (bx, by, bz), ctr, seed, drift is not None)
            lx += o[0]; ly += o[1]; lz += o[2]
            tr, tpp = AX.tumble_rot(ext, t, seed, drift is not None)
            roll_v += tr; pitch_v += tpp
            s *= AX.flow_fade(ext, t, (bx, by, bz), seed)
        if pivot is not None:
            k = s / max(base_scale, 1e-6)
            rv = _rot_vec(roll_v, pitch_v, yaw, (pivot[0] * k, pivot[1] * k, pivot[2] * k))
            lx += pivot[0] - rv[0]; ly += pivot[1] - rv[1]; lz += pivot[2] - rv[2]
        vals = [lx, ly, lz, roll_v, pitch_v, yaw, s, s, s]
        if base_scale_vec is not None:
            k = s / max(base_scale, 1e-6)
            vals[6:9] = [base_scale_vec[0] * k, base_scale_vec[1] * k, base_scale_vec[2] * k]
        keys.append(vals)
    return keys
