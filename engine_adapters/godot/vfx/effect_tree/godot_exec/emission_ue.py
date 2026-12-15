# -*- coding: utf-8 -*-
"""The UE executor's emission computations (spawn points, counts, timing) in pure Python, without Godot."""
import glob
import json
import math
import os
import random
import re
import struct

from . import ext
from . import preset
from . import relations

HERE = os.path.dirname(os.path.abspath(__file__))


def _vfx_edit():
    from .common import VFX_EDIT as _V
    return _V


VFX_EDIT = _vfx_edit()

JITTER_TOPOS = ("sphere", "hemisphere", "cone", "cylinder", "arc_circle", "box", "single_placement", "torus")
TOPO_EXTRA = ("line", "spline_trajectory", "sequential", "stroke_set", "bundle", "ring_stack", "torus",
              "mesh_surface", "skinned_surface", "signed_distance_field", "depth_buffer", "point_cache_form")
TOPO_APPROX = {"mesh_surface": "近似:人台尺寸胶囊表面", "skinned_surface": "近似:人台尺寸胶囊表面",
               "signed_distance_field": "场类拓扑未实现,退成球内", "depth_buffer": "场类拓扑未实现,退成球内",
               "point_cache_form": "网格粒子上无点云资产,退成球内"}
CURVE_MODES = {"ease_out": 0, "constant": 1, "linear_up": 2, "linear_down": 3, "ease_in": 4, "pulse": 5, "flicker": 6}
LOOK_CLASS = {"smoke_wisp": "smoke", "smoke_puff": "smoke", "dust_cloud": "smoke", "ash": "smoke",
              "fire_flame": "fire", "explosion": "explosion"}
LOOK_PROFILE = {"smoke": (1.00, 0.15, 0.70, 1.25, 0.20), "fire": (0.06, 0.12, 0.85, 1.00, 0.00),
                "explosion": (1.00, 0.15, 0.70, 1.30, 0.10)}
FLOW_PROFILE = {"smoke": (7.0, 0.010, -0.35), "fire": (4.0, 0.02, 0.55), "explosion": (6.0, 0.01, -0.25)}
NIAGARA_SHAPED_MOTION = {"orbit", "vortex", "swirl", "spiral", "gather", "attract", "follow_path", "transform_curve"}
SPARK_VARIANTS = ("spray", "burst", "impact_violet", "white_streak")
ORIENT_FORWARD = ("outward", "inward", "velocity", "path", "camera", "world_up", "fixed")
ORIENT_UP = ("world_up", "radial", "camera", "path", "fixed")
ORIENT_PIVOT = ("center", "base", "tip")
FACING_FWD = {"velocity_aligned": "velocity", "camera_plane": "camera", "camera_position": "camera"}
ALPHA_CARD_LIFT = 4.0
MESH_PARTICLE_CAP = 600
N_FRAMES, FPS = 90, 30


def ue(p, k=100.0):
    x, y, z = (float(v) for v in p)
    return (-z * k, x * k, y * k)


def ue2g(v, k=0.01):
    return (v[0] * k, v[2] * k, v[1] * k)


def fl(d, k, default=0.0):
    try:
        v = (d or {}).get(k, default)
        return float(default if v is None else v)
    except (TypeError, ValueError):
        return float(default)


def _bez(cps, t):
    a, b, c, d = cps[0], cps[1], cps[2], cps[3]
    u = 1.0 - t
    return tuple(u ** 3 * a[i] + 3 * u * u * t * b[i] + 3 * u * t * t * c[i] + t ** 3 * d[i] for i in range(3))


def sample_topology_point(topo_t, tp, center, rnd, k, n):
    tp = tp or {}
    cx, cy, cz = (float(x) for x in (center or [0.0, 1.0, 0.0]))
    t = (k + rnd.random()) / max(n, 1)
    if topo_t == "line":
        a = tp.get("from") or [cx - 1.0, cy, cz]; b = tp.get("to") or [cx + 1.0, cy, cz]
        p = tuple(float(a[i]) + (float(b[i]) - float(a[i])) * t + (rnd.random() - 0.5) * 0.03 for i in range(3))
        return p, tuple(float(b[i]) - float(a[i]) for i in range(3))
    if topo_t in ("spline_trajectory", "sequential"):
        cps = tp.get("control_points")
        if preset.AGENT_EXT and tp.get("_poly200"):          # extended: through every control point (ext.py)
            return ext.poly_point(tp["_poly200"], t)
        if isinstance(cps, list) and len(cps) >= 4:
            cps = [tuple(float(x) for x in c) for c in cps[:4]]
            p = _bez(cps, t); q = _bez(cps, min(1.0, t + 0.01))
            return p, tuple(q[i] - p[i] for i in range(3))
        hx = tp.get("helix") or {}
        r = float(hx.get("radius", tp.get("radius", 0.5))); h = float(hx.get("height", 1.4)); turns = float(hx.get("turns", 1.5))
        a = 2 * math.pi * turns * t
        return (cx + r * math.cos(a), cy + h * t, cz + r * math.sin(a)), (-math.sin(a), h / max(turns, 0.1), math.cos(a))
    if topo_t in ("stroke_set", "bundle"):
        ns = max(1, int(tp.get("strips", 5)))
        s_i = k % ns
        rs = random.Random(1000 + s_i)
        spread = float(tp.get("spread", tp.get("start_radius", 0.3)))
        a0 = 2 * math.pi * s_i / ns + rs.random() * 0.5
        start = (cx + spread * 0.3 * math.cos(a0), cy, cz + spread * 0.3 * math.sin(a0))
        dvec = (spread * math.cos(a0), 1.0, spread * math.sin(a0))
        L = float(tp.get("length", 1.2)); nrm = math.sqrt(sum(x * x for x in dvec)) or 1.0
        u = rnd.random()
        return tuple(start[i] + dvec[i] / nrm * L * u for i in range(3)), dvec
    if topo_t == "ring_stack":
        rings = max(1, int(tp.get("rings", 4))); i = k % rings; h = i / max(rings - 1, 1)
        rb = float(tp.get("radius_bottom", tp.get("radius", 0.6))); rt = float(tp.get("radius_top", rb * (1.0 - float(tp.get("taper", 0.0)))))
        r = rb + (rt - rb) * h; a = 2 * math.pi * rnd.random()
        return (cx + r * math.cos(a), cy + float(tp.get("height", 1.0)) * h, cz + r * math.sin(a)), (math.cos(a), 0.0, math.sin(a))
    if topo_t == "torus":
        R = float(tp.get("radius", 0.8)); tube = float(tp.get("tube", R * 0.15))
        th, ph = 2 * math.pi * rnd.random(), 2 * math.pi * rnd.random()
        rr = R + tube * math.cos(ph)
        return (cx + rr * math.cos(th), cy + tube * math.sin(ph), cz + rr * math.sin(th)), (math.cos(th), 0.0, math.sin(th))
    if topo_t in ("mesh_surface", "skinned_surface"):
        sf = tp.get("_surface") if isinstance(tp, dict) else None
        if sf and sf.get("pts"):                         # extended preset: points of the target's real surface (ext.surface_points)
            q = sf["pts"][int(rnd.random() * len(sf["pts"])) % len(sf["pts"])]
            dx, dz = q[0] - sf["axis"][0], q[2] - sf["axis"][1]
            dn = math.sqrt(dx * dx + dz * dz) or 1.0
            return (q[0], q[1], q[2]), (dx / dn, 0.0, dz / dn)
        a = 2 * math.pi * rnd.random(); y = 0.1 + 1.6 * rnd.random(); r = 0.22 if y > 1.45 else 0.2
        return (r * math.cos(a), y, r * math.sin(a)), (math.cos(a), 0.0, math.sin(a))
    r = float(tp.get("radius", 0.5)) * rnd.random() ** (1.0 / 3.0)
    th, ph = 2 * math.pi * rnd.random(), math.acos(2 * rnd.random() - 1)
    d = (math.sin(ph) * math.cos(th), math.cos(ph), math.sin(ph) * math.sin(th))
    return (cx + r * d[0], cy + r * d[1], cz + r * d[2]), d


def spawn_jitter(topo_t, tp):
    if topo_t not in JITTER_TOPOS:
        return (0.0, 0.0, 0.0)
    r = float(tp.get("radius", 0.3) or 0.3) * 100.0
    if topo_t == "box":
        sz = tp.get("size") or [0.5, 0.2, 0.5]
        return (float(sz[0]) * 50.0, float(sz[2]) * 50.0, float(sz[1]) * 50.0)
    if topo_t == "single_placement":
        return (8.0, 8.0, 5.0)
    if topo_t == "arc_circle":
        return (r * 0.12, r * 0.12, 5.0)
    h = float(tp.get("height", 0.1) or 0.1) * 50.0
    return (r * 0.3, r * 0.3, max(h * 0.6, 4.0))


def unflatten(pts):
    zs = [p[2] for p in pts]
    if len(zs) < 2 or max(zs) - min(zs) >= 0.01:
        return pts, False
    return [(p[0], p[1], p[2] + (1.0 if i % 2 else 0.0)) for i, p in enumerate(pts)], True


def hex_rgb(h, default="#ffffff"):
    h = (h if isinstance(h, str) else default).lstrip("#")
    if len(h) != 6:
        h = default.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


_JSON = {}


def _kb(name):
    if name not in _JSON:
        p = os.path.join(VFX_EDIT, "data", "kb", name)
        try:
            _JSON[name] = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            _JSON[name] = {}
    return _JSON[name]


def card_tex(el_raw):
    car = (el_raw.get("carriers") or [{}])[0]
    for t in (car.get("appearance") or {}).get("techniques") or []:
        if t.get("technique") == "noise_mask" and (t.get("params") or {}).get("texture"):
            return t["params"]["texture"]
    return None


def card_look(tex_ref):
    if not preset.PARTICLE_LOOK or not isinstance(tex_ref, str):
        return None
    m = re.match(r"^(?:bank|flip):([a-z_0-9]+)", tex_ref)
    cls = m.group(1) if m else os.path.basename(os.path.dirname(tex_ref.replace(chr(92), "/")))
    return LOOK_CLASS.get(cls)


def flip_oneshot(ref):
    if not (isinstance(ref, str) and ref.startswith("flip:")):
        return False
    import hashlib
    body = ref[5:]
    cls, _, idx_s = body.partition("#")
    cls = cls.strip(); attrs = {}
    if "{" in cls and cls.endswith("}"):
        cls, _, a = cls.partition("{"); cls = cls.strip()
        for kv in a[:-1].split(","):
            k, _, v = kv.partition(":")
            if k.strip() and v.strip():
                attrs[k.strip()] = v.strip()
    rows = sorted([e for e in (_kb("flipbook_atlas_bank.json").get("entries") or []) if e.get("cls") == cls],
                  key=lambda x: int(x["id"].rsplit("_", 1)[1]))
    if not rows:
        return False
    pool = [r for r in rows if not r.get("pin_only")] or rows
    if attrs and not idx_s.strip().isdigit():
        pool = [r for r in pool if all((r.get("attrs") or {}).get(k) == v for k, v in attrs.items())] or pool
    if idx_s.strip().isdigit():
        return bool(rows[int(idx_s) % len(rows)].get("oneshot"))
    h = hashlib.md5(f"_|{cls}".encode("utf-8")).hexdigest()
    return bool(pool[int(h, 16) % len(pool)].get("oneshot"))


def content_scale(tex_ref):
    sc = (_kb("texture_content_scale.json") or {}).get("scale", {})
    if not isinstance(tex_ref, str):
        return 1.0, False
    m = re.match(r"^(bank|flip):([a-z_0-9]+)[^#]*(?:#(\d+))?", tex_ref)
    if not m:
        return float(sc.get(tex_ref.replace(chr(92), "/"), 1.0)), False
    kind, cls, idx = m.group(1), m.group(2), m.group(3)
    if kind == "bank":
        rows = [r for r in (_kb("texture_bank.json").get("entries") or _kb("texture_bank.json").get("textures") or [])
                if isinstance(r, dict) and (r.get("cls") or r.get("class")) == cls] if isinstance(_kb("texture_bank.json"), dict) else \
            [r for r in _kb("texture_bank.json") if (r.get("cls") or r.get("class")) == cls]
        rows.sort(key=lambda x: int(str(x["id"]).rsplit("_", 1)[1]))
        if rows and idx is not None:
            return float(sc.get("data/tex3b/" + rows[int(idx) % len(rows)]["file"], 1.0)), False
        vals = [float(sc.get("data/tex3b/" + r["file"], 1.0)) for r in rows]
        return (sum(vals) / len(vals) if vals else 1.0), True
    rows = sorted([e for e in (_kb("flipbook_atlas_bank.json").get("entries") or []) if e.get("cls") == cls],
                  key=lambda x: int(x["id"].rsplit("_", 1)[1]))
    if rows and idx is not None:
        return float(sc.get("data/tex3b/" + rows[int(idx) % len(rows)]["file"], 1.0)), False
    vals = [float(sc.get("data/tex3b/" + r["file"], 1.0)) for r in rows] or [float(v) for k, v in sc.items() if f"/{cls}" in k]
    return (sum(vals) / len(vals) if vals else 1.0), True


def ue_rot_matrix(roll, pitch, yaw):
    sp, cp = math.sin(math.radians(pitch)), math.cos(math.radians(pitch))
    sy, cy = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    sr, cr = math.sin(math.radians(roll)), math.cos(math.radians(roll))
    return [[cp * cy, cp * sy, sp],
            [sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp],
            [-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp]]


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def rotator_from_matrix(m):
    x, y, z = m
    pitch = math.degrees(math.atan2(x[2], math.sqrt(x[0] ** 2 + x[1] ** 2)))
    yaw = math.degrees(math.atan2(x[1], x[0]))
    sy_axis = ue_rot_matrix(0.0, pitch, yaw)[1]
    roll = math.degrees(math.atan2(_dot(z, sy_axis), _dot(y, sy_axis)))
    return roll, pitch, yaw


def make_rot_from_z(zv):
    nz = _norm(zv)
    up = [0.0, 0.0, 1.0] if abs(nz[2]) < (1.0 - 1e-4) else [1.0, 0.0, 0.0]
    nx = _norm(_cross(up, nz))
    ny = _cross(nz, nx)
    return rotator_from_matrix([nx, ny, nz])


def make_rot_from_zx(zv, xv):
    nz = _norm(zv); nxx = _norm(xv)
    if abs(_dot(nz, nxx)) > 1.0 - 1e-4:
        return make_rot_from_z(zv)
    ny = _norm(_cross(nz, nxx))
    nx = _cross(ny, nz)
    return rotator_from_matrix([nx, ny, nz])


def compose(a, b):
    ma, mb = ue_rot_matrix(*a), ue_rot_matrix(*b)
    m = [[sum(ma[i][k] * mb[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    return rotator_from_matrix(m)


def resolve_orientation(cp):
    o = dict((cp or {}).get("orientation") or {})
    fwd = o.get("forward")
    if fwd is None:
        fwd = ("outward" if cp.get("orient_outward") else "inward" if cp.get("orient_inward") else
               "path" if cp.get("orient_to_path") else "camera" if cp.get("upright") else "fixed")
    up = o.get("up") or cp.get("orient_up") or "fixed"
    pivot = o.get("pivot") or cp.get("pivot") or "center"
    bad = []
    if fwd not in ORIENT_FORWARD:
        bad.append(f"orientation.forward 未知词 {fwd},退到默认"); fwd = "fixed"
    if up not in ORIENT_UP:
        bad.append(f"orientation.up 未知词 {up},退到默认"); up = "fixed"
    if pivot not in ORIENT_PIVOT:
        bad.append(f"orientation.pivot 未知词 {pivot},退到默认"); pivot = "center"
    return {"forward": fwd, "up": up, "pivot": pivot,
            "roll_deg": fl(o, "roll_deg", fl(cp, "roll_deg")),
            "yaw_jitter_deg": fl(o, "yaw_jitter_deg", fl(cp, "yaw_random_deg")),
            "roll_jitter_deg": fl(o, "roll_jitter_deg", fl(cp, "roll_random_deg")),
            "follow": bool(o.get("follow", True))}, bad


def env_of(raw):
    return (raw.get("phase") or {}).get("envelope") or {}


def env_total(env):
    return sum(fl(env, k) for k in ("appearance", "climax", "sustain", "dissipation"))


def motions(raw):
    return {m.get("technique"): (m.get("params") or {}) for m in raw.get("motion") or []}


def card_v2(raw, center_unity):
    mot = motions(raw)
    used = set()
    vel = [0.0, 0.0, 0.0]; side = radial = 0.0
    vd = mot.get("velocity_direction")
    if vd is not None:
        d = vd.get("direction"); sp = fl(vd, "speed", 1.0)
        if isinstance(d, list) and len(d) == 3:
            vel = [vel[i] + float(d[i]) * sp for i in range(3)]
        vel[0] += fl(vd, "wind")
        side = fl(vd, "side"); radial = fl(vd, "radial")
        if any(vel) or side or radial:
            used.add("velocity_direction")
    v_ue = ue(vel)
    grav = fl(mot.get("force"), "gravity") * 100.0 if "force" in mot else 0.0
    drag = fl(mot.get("drag"), "strength") if "drag" in mot else 0.0
    orb_w = 0.0; ctr = center_unity
    if "orbit" in mot:
        o = mot["orbit"]; ctr = o.get("center", center_unity)
        orb_w = 2.0 * math.pi / max(fl(o, "period", 1.5), 0.05) * (-1.0 if o.get("clockwise") else 1.0)
    tc = mot.get("transform_curve", {})
    orb_w += fl(tc, "spin") * 2.0 * math.pi / 3.0
    pulse = fl(tc, "pulse")
    gr = tc.get("grow") or {}
    tum = fl(mot.get("tumble"), "rate") * 2.0 * math.pi if "tumble" in mot else 0.0
    for k, on in (("force", grav), ("drag", drag), ("orbit", "orbit" in mot), ("transform_curve", orb_w or pulse or gr), ("tumble", tum)):
        if on:
            used.add(k)
    env = env_of(raw)
    tot = env_total(env) or 3.0
    curve = CURVE_MODES.get(str(env.get("curve", "")), 0)
    facing = str(((raw.get("carriers") or [{}])[0].get("bindings") or {}).get("facing") or "")
    vecs = {"curve": float(curve), "tot": tot, "env_end": 1.0 if preset.CARD_ENV_END else 0.0,
            "face_vel": 1.0 if facing == "velocity_aligned" else 0.0,
            "P9": v_ue, "grav": grav, "drag": drag, "orbw": orb_w, "tum": tum, "pulse": pulse,
            "gfrom": fl(gr, "from", 1.0) if gr else 1.0, "radial": radial * 100.0, "gdur": fl(gr, "duration", 1.5) if gr else 0.0,
            "side": side * 100.0, "gdelay": fl(gr, "delay") if gr else 0.0, "gto": fl(gr, "to", 1.0) if gr else 1.0,
            "trail": 1.0 if raw.get("_orbit_trail") else 0.0,     # P13.z: a card of age a sits where its orbiting parent was a s ago
            "orbc": ue([float(x) for x in ctr])}
    return vecs, used


def _hash_idx(p):
    s = math.sin(p[0] * 0.01 * 12.9898 + p[1] * 0.01 * 78.233 + p[2] * 0.01 * 37.719) * 43758.5453
    return s - math.floor(s)


def _card_count(rate):
    if rate.get("technique") == "constant":
        c = int(float(rate.get("per_second", 30)) * float(rate.get("lifetime", 1.0)))
    else:
        c = int(rate.get("count", 40))
    return max(1 if preset.AGENT_EXT else 4, min(c, 4000))    # extended: as many cards as the tree says


def niagara_class(raw, topo_t, tp):
    car = (raw.get("carriers") or [{}])[0]
    cp = car.get("params") or {}
    tex = card_tex(raw)
    look_pre = card_look(tex)
    mo = motions(raw)
    up = fl(mo.get("velocity_direction"), "up")
    sz0 = fl(cp, "size", 0.3)
    rad = fl(tp, "radius", 0.3)
    if not preset.NIAGARA:
        return None, None
    nlook = look_pre
    var = cp.get("niagara_variant")
    if look_pre is None and var in SPARK_VARIANTS and re.match(r"^(?:bank|flip):spark_(?:splash|trail)", str(tex or "")):
        nlook = "spark"
    if nlook is None:
        return None, None
    if preset.AGENT_EXT and not cp.get("niagara"):          # UE extended: the template only when carrier.params.niagara asks for it
        return None, "默认不换 Niagara 模板(carrier.params.niagara=true 才换)"
    app = car.get("appearance") or {}
    if preset.CUSTOM_MATERIAL and (isinstance(app.get("custom_material"), dict) or
                                   isinstance((app.get("params") or {}).get("custom_material"), dict)):
        return None, "写了 custom_material,按卡片 + 自定义材质出,不换 Niagara 模板"       # UE CUSTOM_CARD (place_element)
    compact = (topo_t in ("cone", "cylinder", "single_placement") and rad <= 0.5) or \
              (topo_t in ("sphere", "hemisphere") and 2.0 * rad <= 1.5 * sz0)
    shaped = sorted(set(mo) & NIAGARA_SHAPED_MOTION)
    vd = mo.get("velocity_direction") or {}
    rate = ((raw.get("spawn") or {}).get("rates") or [{}])[0]
    reach = max(fl(vd, k) for k in ("up", "down", "speed")) * (fl(rate, "lifetime", 1.0) or 1.0)
    if nlook == "spark":
        compact = topo_t in ("cone", "cylinder", "single_placement", "sphere", "hemisphere") and rad <= 0.3 and \
                  not (topo_t == "cylinder" and (fl(tp, "height", 0.1) or 0.1) > 0.5)
    free = (look_pre == "explosion" and fl(vd, "radial") > 0.0) or (look_pre in ("fire", "smoke") and up > 0.2) or \
           (nlook == "spark" and (reach > 0.2 or "force" in mo or (raw.get("phase") or {}).get("trigger") in ("burst", "event")))
    lava = look_pre == "fire" and re.search(r"lava|magma|molten|erupt|volcan", str(raw.get("id", "")).lower())
    skip = ("岩浆 / 喷发不是火焰,保留原卡片" if lava else
            f"出生形状 {topo_t}(半径 {rad:.2f} m)是造型,模板接不了" if not compact else
            f"有造型运动 {shaped}" if shaped else "原地不动(不上升 / 不迸开)" if not free else None)
    return (None, skip) if skip else (nlook, None)


def card_points(raw, topo_t, tp, count):
    rnd = random.Random(5)
    radius_m = fl(tp, "radius", 0.3)
    center = tp.get("center") or tp.get("position") or [0.0, 1.0, 0.0]
    center = [float(x) for x in center]
    look_pre = card_look(card_tex(raw))
    pts, pts_m, degs = [], [], []
    par = relations.points(raw, count)
    if par is not None:
        # bound to a parent: cards are born on the parent's instances, with a little jitter so they do not
        # collapse into one point (UE 4489, same Random(5) draws)
        for (px, py, pz) in par:
            q = (px + (rnd.random() - 0.5) * 0.04, py + (rnd.random() - 0.5) * 0.04, pz + (rnd.random() - 0.5) * 0.04)
            pts_m.append(q)
            pts.append(ue(q))
    for k in range(count if par is None else 0):
        u, v = rnd.random(), rnd.random()
        if topo_t in ("sphere", "hemisphere"):
            th, ph = 2 * math.pi * u, math.acos(2 * v - 1)
            rr = radius_m if tp.get("shell") else radius_m * rnd.random() ** (1.0 / 3.0)
            px = center[0] + rr * math.sin(ph) * math.cos(th)
            py = center[1] + abs(rr * math.cos(ph)) if topo_t == "hemisphere" else center[1] + rr * math.cos(ph)
            pz = center[2] + rr * math.sin(ph) * math.sin(th)
        elif topo_t in ("arc_circle", "cylinder", "cone"):
            a = 2 * math.pi * u
            rr = radius_m * math.sqrt(v) if (look_pre and topo_t != "arc_circle") else radius_m * (0.85 + 0.3 * v)
            px = center[0] + rr * math.cos(a)
            py = center[1] + (v - 0.5) * fl(tp, "height", 0.1)
            pz = center[2] + rr * math.sin(a)
        elif topo_t == "box":
            size = tp.get("size", [2.0, 0.2, 2.0])
            px = center[0] + (u - 0.5) * float(size[0])
            py = center[1] + (v - 0.5) * float(size[1])
            pz = center[2] + (rnd.random() - 0.5) * float(size[2])
        elif topo_t in TOPO_EXTRA:
            (px, py, pz), _ = sample_topology_point(topo_t, tp, center, rnd, k, count)
        else:
            px = center[0] + (u - 0.5) * 0.06
            py = center[1] + (v - 0.5) * 0.06
            pz = center[2] + (rnd.random() - 0.5) * 0.06
        pts_m.append((px, py, pz))
        pts.append(ue((px, py, pz)))
    relations.record(raw.get("id", "?"), pts_m)
    if topo_t in TOPO_APPROX and topo_t != "point_cache_form" and not (isinstance(tp, dict) and tp.get("_surface")):
        degs.append(f"[UE同] spawn.topology={topo_t} {TOPO_APPROX[topo_t]}(UE 同样近似)")
    pts, fixed = unflatten(pts)
    if fixed:
        degs.append("[UE同] 取点厚度为 0(全在同一高度),补 1 cm 厚度")
    return pts, degs


def card_spec(raw, topo_t, tp):
    car = (raw.get("carriers") or [{}])[0]
    cp = car.get("params") or {}
    app = car.get("appearance") or {}
    rate = ((raw.get("spawn") or {}).get("rates") or [{}])[0]
    count = _card_count(rate)
    pts, degs = card_points(raw, topo_t, tp, count)
    mot = motions(raw)
    env = env_of(raw)
    start = fl(env, "start")
    lifetime = fl(rate, "lifetime", 1.2)
    up = fl(mot.get("velocity_direction"), "up"); down = fl(mot.get("velocity_direction"), "down")
    rise = (up - down) * 100.0
    v2, used = card_v2(raw, tp.get("center") or [0.0, 1.0, 0.0])
    if "velocity_direction" in mot and up == 0.0 and down == 0.0 and "velocity_direction" not in used:
        rise = 45.0
    if "force" in mot and rise == 0.0 and "force" not in used:
        rise = -fl(mot["force"], "gravity", -0.3) * 60.0
    if (used & {"velocity_direction", "force"} or raw.get("_orbit_trail")) and rise == 0.0:
        rise = 0.002                          # turns the life loop on (fade in / out, colour over life), negligible motion
    wander = fl(mot.get("turbulence"), "strength") * 60.0
    spread = fl(env, "appearance", 0.3)
    tex = card_tex(raw)
    fb_once = flip_oneshot(tex)
    look = card_look(tex)
    if look and rise == 0.0 and not fb_once:
        rise = 0.002
    moving = abs(rise) > 1.0 or bool(used & {"velocity_direction", "force"})
    p7x = rise if (rise or "velocity_direction" in mot or "force" in mot) else 0.0
    spec = {"mode": "card", "pts": pts, "start": start, "dur": 0.3, "spread": spread, "scatter": 0.0, "gather": (0.0, 0.0, 0.0),
            "jitter": wander * 0.4, "settle": 1.0, "rise": p7x, "period": lifetime, "wander": wander,
            "fade_bottom": 0.0, "size_cm": fl(cp, "size", 0.05) * 100.0, "look": look,
            "rot_rand": 0.0, "size_jit": 0.0, "cscale": 1.0, "lg0": 1.0, "lg1": 1.0, "rot_rate": 0.0,
            "spawn_j": (0.0, 0.0, 0.0), "flow": (0.0, 0.0, 0.0), **v2}
    if look in LOOK_PROFILE:
        rr, sj, g0, g1, rate_r = LOOK_PROFILE[look]
        cs, approx = content_scale(tex)
        spec.update({"rot_rand": rr, "size_jit": sj, "cscale": cs, "lg0": g0, "lg1": g1, "rot_rate": rate_r,
                     "flow": FLOW_PROFILE[look] if moving else (0.0, 0.0, 0.0),
                     "spawn_j": spawn_jitter(topo_t, tp) if abs(rise) > 1.0 else (0.0, 0.0, 0.0)})
        if approx:
            degs.append(f"卡片贴图 {tex} 没写序号,UE 按节点名哈希挑图、Godot 取不到同一张;卡片内容放大(PARTICLE_LOOK)取该类均值 {cs:.2f}")
    ap = app.get("params") or {}
    colors = {}
    for tq in app.get("techniques", []) or []:
        for kk in ("color", "color_to"):
            if kk in (tq.get("params") or {}):
                colors.setdefault(kk, tq["params"][kk])
    for kk in ("color", "color_to"):
        if kk in ap:
            colors.setdefault(kk, ap[kk])
    if "color" in colors:
        c0 = hex_rgb(colors["color"]); c1 = hex_rgb(colors.get("color_to", colors["color"]))
        if app.get("blend") in ("alpha", "alpha_composite", "masked", "opaque"):
            lut = (c1, tuple((a + b) // 2 for a, b in zip(c0, c1)), c0)
        else:
            lut = (c1, c0, tuple(int(x * 0.25) for x in c0))
    else:
        lut = None
    spec["lut"] = lut
    spec["v2_used"] = sorted(used)
    ax_used = set()
    if preset.AGENT_EXT:
        # tree_compile_agent.py, card branch under AGENT_EXT: the extended card parameters come with the tree
        # (element._ext.card, written by ext.py from agent_ext.card_ax_vecs). gather_scatter sets the gathering;
        # without it a card is born in place instead of flying in from the world origin for 0.3 s.
        xc = (raw.get("_ext") or {}).get("card") or {}
        g = xc.get("gather")
        if g:
            spec.update(start=start + float(g[3]), dur=max(float(g[2]), 0.05), scatter=float(g[0]), gather=ue([float(x) for x in g[1]]))
        else:
            c0_ = tp.get("center") or tp.get("position") or [0.0, 1.0, 0.0]
            spec.update(dur=0.001, gather=ue([float(x) for x in c0_]))
        spec["ax"] = {k: tuple(float(x) for x in v) for k, v in (xc.get("vecs") or {}).items()}
        spec["z_lower"] = 1.0                    # the lowest card would sit at height 0, where the bottom fade hides it
        ax_used = set(xc.get("used") or [])
        if "tumble" in mot:
            ax_used.add("tumble")
        if any(tq.get("technique") == "iridescent" for tq in app.get("techniques") or []) and (raw.get("_ext") or {}).get("irid_lut"):
            spec["lut_file"] = raw["_ext"]["irid_lut"]     # the rainbow band runs over the card's life
            ax_used.add("iridescent")
        spec["ax_used"] = sorted(ax_used)
    for mn in mot:
        if mn not in used and mn not in ax_used and mn not in ("velocity_direction", "turbulence", "force", "reveal_progress") and not \
                (mn == "transform_curve" and not (spec["orbw"] or spec["pulse"] or spec["gdur"])):
            degs.append(f"[UE同] 运动 {mn} 在卡片上 UE 不生效(card_v2 不读),Godot 同样忽略")
    if "transform_curve" in mot:
        tcp_ = mot["transform_curve"]
        for kk in ("swing", "drift", "scale_from", "scale_to", "spin_axis"):
            if kk in tcp_:
                degs.append(f"[UE同] transform_curve.{kk} 在卡片上 UE 不生效,Godot 同样忽略")
    return spec, degs


def pcache_file(raw):
    for a in raw.get("assets") or []:
        meta = a.get("meta") or {}
        if a.get("kind") in ("point_cache", "texture") and meta.get("format") in ("unity_pcache", "unity_vf_sdf"):
            return a, meta
    return None, None


def _local_path(p):
    from .common import data_path
    return data_path(p)


_PC = {}


def load_pcache(path, max_points=20000, seed=7):
    key = (path, max_points, seed)
    if key in _PC:
        return _PC[key]
    pts = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        props = []
        for line in f:
            s = line.strip()
            if s.startswith("property"):
                props.append(s.split()[-1])
            if s == "end_header":
                break
        ix = props.index("position.x") if "position.x" in props else 0
        for line in f:
            parts = line.split()
            if len(parts) < ix + 3:
                continue
            try:
                pts.append((float(parts[ix]), float(parts[ix + 1]), float(parts[ix + 2])))
            except ValueError:
                continue
    rnd = random.Random(seed)
    if len(pts) > max_points:
        pts = rnd.sample(pts, max_points)
    _PC[key] = pts
    return pts


_VF = {}


def sdf_surface_points(path, box_size=4.0, shell=0.06, max_points=24000, seed=7):
    """Unity .vf scalar field (signed distance): centres of the voxels with |sdf| < shell, inside a box of edge
    box_size centred on the origin (metres, Unity local, Y up). Same sampling and same random subset as the UE executor."""
    key = (path, box_size, shell, max_points, seed)
    if key in _VF:
        return _VF[key]
    with open(path, "rb") as fh:
        magic = fh.read(4)
        if magic != b"VF_F":
            raise RuntimeError(f"not a scalar .vf (magic={magic!r})")
        nx, ny, nz = struct.unpack("<HHH", fh.read(6))
        vals = struct.unpack(f"<{nx * ny * nz}f", fh.read(nx * ny * nz * 4))
    pts = []
    for k in range(nz):
        for j in range(ny):
            base = (k * ny + j) * nx
            for i in range(nx):
                if abs(vals[base + i]) < shell:
                    pts.append(((i + 0.5) / nx - 0.5, (j + 0.5) / ny - 0.5, (k + 0.5) / nz - 0.5))
    rnd = random.Random(seed)
    if len(pts) > max_points:
        pts = rnd.sample(pts, max_points)
    _VF[key] = [(x * box_size, y * box_size, z * box_size) for x, y, z in pts]
    return _VF[key]


def rotate_y_deg(p, deg):
    a = math.radians(deg)
    x, y, z = p
    return (x * math.cos(a) + z * math.sin(a), y, -x * math.sin(a) + z * math.cos(a))


def pcache_spec(raw):
    asset, meta = pcache_file(raw)
    if asset is None:
        return None, ["[UE同] point_cache_form 但没有可读的 pcache / sdf 资产,UE 同样不出"]
    src = _local_path(meta.get("file"))
    if src is None:
        return None, [f"形态资产文件不存在: {meta.get('file')}"]
    car = (raw.get("carriers") or [{}])[0]
    cp = car.get("params") or {}
    app = car.get("appearance") or {}
    center = meta.get("center_m", [0.0, 0.0, 0.0])
    rot_y = float(meta.get("rotate_y_deg", 0.0))
    max_pts = int(meta.get("max_points", 20000))
    rate0 = ((raw.get("spawn") or {}).get("rates") or [{}])[0]
    want = int(rate0.get("count", 0) or 0) or None
    if want:
        max_pts = min(max_pts, want)
    if meta.get("format") == "unity_vf_sdf":
        try:
            local = sdf_surface_points(src, box_size=fl(meta, "box_size_m", 4.0), shell=fl(meta, "shell", 0.03), max_points=max_pts)
        except (OSError, RuntimeError, struct.error) as ex:
            return None, [f"形态资产读不出来: {meta.get('file')} ({ex})"]
    else:
        local = load_pcache(src, max_points=max_pts)
    ys = [p[1] for p in local] or [0.0]
    ymin, ymax = min(ys), max(ys)
    pts, hs = [], []
    for p in local:
        q = rotate_y_deg(p, rot_y) if rot_y else p
        q = (q[0] + center[0], q[1] + center[1], q[2] + center[2])
        pts.append(ue(q))
        hs.append((p[1] - ymin) / max(ymax - ymin, 1e-6))
    degs = []
    pts, fixed = unflatten(pts)
    if fixed:
        degs.append("[UE同] 取点厚度为 0,补 1 cm 厚度")
    mot = motions(raw)
    env = env_of(raw)
    gs = mot.get("gather_scatter")
    start = fl(env, "start")
    gdur = fl(gs, "duration", 1.5); spread = fl(gs, "spread", 0.8)
    if gs is None:
        gdur, spread, start = 0.05, 0.0, -5.0
    # UE extended (agent2, _pcache_env_vecs): the cards follow the element's envelope; a tree that names no curve
    # (ease_out) gets the constant window. Without gather_scatter the window starts at the element's start here. UE
    # leaves its start at -5 s there, so its window is over before the clip begins and the cards never show.
    p_curve, p_tot, p_end = 0.0, 3.0, 0.0
    if preset.AGENT_EXT:
        p_curve = float(CURVE_MODES.get(str(env.get("curve", "")), 0)) or 1.0
        p_tot, p_end = env_total(env) or 3.0, 1.0
        if gs is None:
            start = fl(env, "start")
    jitter = fl(mot.get("turbulence"), "strength", 0.03) * 100.0
    up = fl(mot.get("velocity_direction"), "up"); dn = fl(mot.get("velocity_direction"), "down")
    rise = (up - dn) * 100.0
    life = fl(rate0, "lifetime", 1.2)
    wander = fl(mot.get("turbulence"), "strength") * 60.0
    scatter = 1.0 if str((gs or {}).get("mode", "gather")) in ("scatter", "disperse", "dissolve") else 0.0
    gather = meta.get("gather_from_m")
    colors = {}
    for tq in app.get("techniques", []) or []:
        for kk in ("color", "color_to"):
            if kk in (tq.get("params") or {}):
                colors.setdefault(kk, tq["params"][kk])
    for kk in ("color", "color_to"):
        if kk in (app.get("params") or {}):
            colors.setdefault(kk, app["params"][kk])
    lut = None
    if "color" in colors:
        c0 = hex_rgb(colors["color"]); c1 = hex_rgb(colors.get("color_to", colors["color"]))
        lut = (c0, tuple((a + b) / 2.0 for a, b in zip(c0, c1)), c1)
    spec = {"mode": "pcache", "pts": pts, "hs": hs, "start": start, "dur": gdur, "spread": spread, "scatter": scatter,
            "gather": ue(gather) if gather else (0.0, 0.0, 0.0), "jitter": jitter, "settle": 0.15,
            "rise": rise if rise != 0.0 else 0.0, "period": life if rise != 0.0 else 1.0, "wander": wander if rise != 0.0 else 0.0,
            "fade_bottom": fl(meta, "fade_bottom", 0.12), "size_cm": fl(cp, "size", 0.06) * 100.0, "look": None,
            "rot_rand": 0.0, "size_jit": 0.0, "cscale": 1.0, "lg0": 1.0, "lg1": 1.0, "rot_rate": 0.0,
            "spawn_j": (0.0, 0.0, 0.0), "flow": (0.0, 0.0, 0.0),
            "curve": p_curve, "tot": p_tot, "env_end": p_end, "face_vel": 0.0, "P9": (0.0, 0.0, 0.0), "grav": 0.0, "drag": 0.0,
            "orbw": 0.0, "tum": 0.0, "pulse": 0.0, "gfrom": 1.0, "radial": 0.0, "gdur": 0.0, "side": 0.0, "gdelay": 0.0,
            "gto": 1.0, "trail": 0.0, "orbc": (0.0, 0.0, 0.0), "lut": lut, "v2_used": []}
    for mn in mot:
        if mn not in ("gather_scatter", "turbulence", "velocity_direction", "reveal_progress"):
            degs.append(f"[UE同] 运动 {mn} 在点云形卡片上 UE 不生效,Godot 同样忽略")
    return spec, degs


def facing_orientation(car, cp):
    f = ((car.get("bindings") or {}).get("facing"))
    if not f or (cp or {}).get("orientation"):
        return cp, None
    if f in FACING_FWD:
        cp = dict(cp); cp["orientation"] = {"forward": FACING_FWD[f]}
        return cp, None
    return cp, f"[UE同] bindings.facing={f} 未实现,按旧朝向"


def _tc_from(raw):
    return [m for m in raw.get("motion") or [] if m.get("technique") in ("orbit", "transform_curve", "projectile_arc")]


def mesh_instances(raw, topo_t, tp):
    car = (raw.get("carriers") or [{}])[0]
    env = env_of(raw)
    rate = ((raw.get("spawn") or {}).get("rates") or [{}])[0]
    degs = []
    count = int(rate.get("count", 24) or 24)
    if count > MESH_PARTICLE_CAP:
        degs.append(f"[UE同] spawn.rates count {count} 超出网格粒子上限,近似为 600")
        count = MESH_PARTICLE_CAP
    rad = fl(tp, "radius", 0.4)
    center = [float(x) for x in (tp.get("center") or [0.0, 1.0, 0.0])]
    cpp, fd = facing_orientation(car, car.get("params") or {})
    if fd:
        degs.append(fd)
    rnd = random.Random(int(tp.get("seed", 23)))
    ori, bad = resolve_orientation(cpp)
    degs += bad
    stagger = fl(cpp, "stagger"); life = fl(cpp, "life")
    start0 = fl(env, "start")
    pts = []
    if topo_t == "sequential":
        cps = tp.get("control_points") or [[-1.0, 1.0, 0.0], [-0.3, 1.4, 0.3], [0.3, 1.4, -0.3], [1.0, 1.0, 0.0]]
        cps = [tuple(float(x) for x in c) for c in cps]
        poly = tp.get("_poly200") if preset.AGENT_EXT else None
        if len(cps) < 4 and not poly:
            degs.append(f"sequential 控制点只有 {len(cps)} 个,UE 原执行器取前 4 个会出错;Godot 补齐到 4 个")
            while len(cps) < 4:
                cps.append(cps[-1])
        for k in range(count):
            t = k / max(count - 1, 1)
            if poly:
                pts.append(ext.poly_point(poly, t))
                continue
            p = _bez(cps, t); p2 = _bez(cps, min(1.0, t + 0.01))
            pts.append((p, tuple(p2[i] - p[i] for i in range(3))))
    else:
        for k in range(count):
            u, v = rnd.random(), rnd.random()
            if topo_t in ("sphere", "hemisphere"):
                th, ph = 2 * math.pi * u, math.acos(2 * v - 1)
                rr = rad * (0.9 + 0.5 * rnd.random())
                px = center[0] + rr * math.sin(ph) * math.cos(th)
                py = center[1] + rr * math.cos(ph) * (0.6 if topo_t == "hemisphere" else 1.0)
                pz = center[2] + rr * math.sin(ph) * math.sin(th)
                if topo_t == "hemisphere":
                    py = center[1] + abs(py - center[1])
                d = (px - center[0], py - center[1], pz - center[2])
            elif topo_t == "arc_circle":
                th = 2 * math.pi * u
                rr = rad * (0.9 + 0.5 * rnd.random())
                px, py, pz = center[0] + rr * math.cos(th), center[1], center[2] + rr * math.sin(th)
                d = (math.cos(th), 0.0, math.sin(th))
                if tp.get("plane", "xz") == "xy":
                    px, py, pz = center[0] + rr * math.cos(th), center[1] + rr * math.sin(th), center[2]
                    d = (math.cos(th), math.sin(th), 0.0)
            elif topo_t == "cone":
                hgt = fl(tp, "height", rad)
                th = 2 * math.pi * u
                tt = 0.35 + 0.65 * v
                rr = rad * tt
                px, py, pz = center[0] + rr * math.cos(th), center[1] + hgt * tt, center[2] + rr * math.sin(th)
                d = (rr * math.cos(th), hgt * tt, rr * math.sin(th))
            elif topo_t == "torus":
                tube = fl(tp, "tube", rad * 0.15)
                th, ph = 2 * math.pi * u, 2 * math.pi * v
                rr = rad + tube * math.cos(ph)
                px, py, pz = center[0] + rr * math.cos(th), center[1] + tube * math.sin(ph), center[2] + rr * math.sin(th)
                d = (math.cos(th), 0.0, math.sin(th))
            elif topo_t == "cylinder":
                th = 2 * math.pi * u
                rr = rad * math.sqrt(rnd.random())
                px, py, pz = center[0] + rr * math.cos(th), center[1] + (v - 0.5) * fl(tp, "height", 0.4), center[2] + rr * math.sin(th)
                d = (math.cos(th), 0.0, math.sin(th))
            elif topo_t in TOPO_EXTRA:
                (px, py, pz), d = sample_topology_point(topo_t, tp, center, rnd, k, count)
            else:
                size = tp.get("size", [2.0, 1.0, 2.0])
                px = center[0] + (u - 0.5) * float(size[0])
                py = center[1] + (v - 0.5) * float(size[1])
                pz = center[2] + (rnd.random() - 0.5) * float(size[2])
                d = None
            pts.append(((px, py, pz), d))
    if topo_t in TOPO_APPROX and not (isinstance(tp, dict) and tp.get("_surface")):
        degs.append(f"[UE同] spawn.topology={topo_t} {TOPO_APPROX[topo_t]}(UE 同样近似)")
    up_mode, pivot = ori["up"], ori["pivot"]
    upright = ori["forward"] == "camera"
    o_out, o_in = ori["forward"] == "outward", ori["forward"] == "inward"
    o_path = ori["forward"] in ("path", "velocity")
    prim = str(cpp.get("primitive", "sphere"))
    is_fbx = prim.startswith("fbx:") or prim.startswith("mesh:")
    if is_fbx:
        degs.append("真网格(fbx:/mesh:)的 pre_rot / 根部 gap 由网格自身决定,Godot 按网格原点为轴心放(网格模块负责网格朝向)")
    inst = []
    for k, (p, d) in enumerate(pts):
        loc = ue(p)
        if upright:
            rot = (ori["roll_jitter_deg"] * (rnd.random() - 0.5), 0.0, ori["yaw_jitter_deg"] * (rnd.random() - 0.5))
        elif (o_out or o_in or o_path) and d is not None:
            dv = ue(d)
            fwd = [-dv[0], -dv[1], -dv[2]] if o_in else list(dv)
            rot = make_rot_from_zx(fwd, [0.0, 0.0, 1.0]) if up_mode == "world_up" else make_rot_from_z(fwd)
        else:
            rot = (0.0, 0.0, ori["yaw_jitter_deg"] * rnd.random())
        if ori["roll_deg"]:
            rot = compose((ori["roll_deg"], 0.0, 0.0), rot)
        jit_s = 0.6 + 0.8 * rnd.random()
        if pivot == "base" and d is not None and not o_in and not is_fbx:
            gap = 50.0 * fl(cpp, "scale", 0.05) * jit_s * 100.0 / 50.0
            dvn = ue(d); nd = math.sqrt(sum(x * x for x in dvn)) or 1.0
            loc = tuple(loc[i] + dvn[i] / nd * gap for i in range(3))
        sc = jit_s
        if cpp.get("scale_xyz") and not is_fbx:
            sc = 0.8 + 0.4 * rnd.random()
        win = None
        if stagger > 0.0:
            t0 = start0 + k * stagger
            win = (t0, t0 + (life if life > 0 else 9.0))
        inst.append({"pos": loc, "rot": rot, "scale_rel": sc, "win": win, "d": d})
    mo = motions(raw)
    own = _tc_from(raw)
    tumble, vel, drag = mo.get("tumble"), mo.get("velocity_direction"), mo.get("drag")
    rnd2 = random.Random(29)
    for k, it in enumerate(inst):
        it.update({"spin": 0.0, "spin_axis": "yaw", "drift": None, "drift_decay": 0.0, "arc_delay": None, "grow_delay": None, "pulse_default": 0.0})
        tc = None
        for m in own:
            pm = dict(m.get("params") or {})
            if m.get("technique") == "projectile_arc":
                it["arc_delay"] = fl(pm, "delay") + fl(pm, "stagger") * rnd2.random()
            if m.get("technique") == "transform_curve":
                tc = pm
                it["spin"] = fl(pm, "spin"); it["spin_axis"] = str(pm.get("spin_axis", "yaw"))
                if pm.get("drift") is not None:
                    it["drift"] = ue([float(x) for x in pm["drift"]]); it["drift_decay"] = fl(pm, "drift_decay")
        if tumble is not None or vel is not None:
            if tc is None:
                tc = {}
            if tumble is not None:
                rate_t = fl(tumble, "rate", 0.6)
                it["spin"] = rate_t * (0.5 + rnd2.random()) * (1 if rnd2.random() < 0.5 else -1)
                it["spin_axis"] = tumble.get("axis") or rnd2.choice(["roll", "pitch", "yaw"])
            if vel is not None:
                up = fl(vel, "up"); dn = fl(vel, "down"); side = fl(vel, "side")
                jx = side * (2.0 * rnd2.random() - 1.0) + fl(vel, "wind") * (0.6 + 0.8 * rnd2.random())
                dr = [jx, (up - dn) * (0.7 + 0.6 * rnd2.random()), side * (2.0 * rnd2.random() - 1.0)]
                radial = fl(vel, "radial")
                if radial != 0.0 and it["d"] is not None:
                    dvec = it["d"]; nrm = math.sqrt(sum(x * x for x in dvec)) or 1.0
                    jr = radial * (0.7 + 0.6 * rnd2.random())
                    dr = [dr[i] + dvec[i] / nrm * jr for i in range(3)]
                it["drift"] = ue(dr)
                it["drift_decay"] = fl(drag, "strength", 0.8) if drag is not None else 0.0
        if stagger > 0.0 and tc is not None and tc.get("grow"):
            it["grow_delay"] = start0 + k * stagger
        if k == 0 and not own and tumble is None and vel is None:
            it["pulse_default"] = 0.25
    windows_needed = not any(it["win"] for it in inst) and start0 > 0.0
    if windows_needed:
        rev = [(m.get("params") or {}).get("mode") for m in raw.get("motion") or [] if m.get("technique") == "reveal_progress"]
        if any(md in ("dissolve", "disappear", "vanish", "burst", "decay", "fade") for md in rev):
            tot = env_total(env)
            for it in inst:
                it["win"] = (start0, start0 + (tot if tot > 0 else 9.0) + 0.1)
    for mn in mo:
        if mn in ("force", "turbulence", "gather_scatter", "flow_along_spline"):
            degs.append(f"[UE同] 运动 {mn} 在网格粒子上 UE 不生效(MESH_PARTICLE_V2 只读 orbit / transform_curve / projectile_arc / tumble / velocity / drag),Godot 同样忽略")
    return inst, elem_motion(raw, orbit_face=(o_out or o_in) and ori["follow"]), degs


def ring_stack_instances(raw, tp):
    n_ring = max(1, int(tp.get("rings", 24)))
    height = fl(tp, "height", 3.8)
    r_b = fl(tp, "radius_bottom", 0.25); r_t = fl(tp, "radius_top", 1.8)
    ppow = fl(tp, "profile_pow", 1.4)
    center = [float(x) for x in (tp.get("center") or [0.0, 0.0, 0.0])]
    overlap = fl(tp, "overlap", 1.4); tilt = fl(tp, "tilt_deg", 5.0)
    spin_jit = fl(tp, "spin_jitter", 0.35); tile_jit = fl(tp, "tile_jitter", 0.5)
    rnd = random.Random(int(tp.get("seed", 11)))
    mo = motions(raw)
    base_spin = fl(mo.get("transform_curve"), "spin")
    step_m = height / max(n_ring - 1, 1)
    inst = []
    for i in range(n_ring):
        h = i / max(n_ring - 1, 1)
        r_m = r_b + (r_t - r_b) * (h ** ppow)
        rnd.random(); rnd.random()
        if tp.get("erosion_top") is not None:
            pass
        rnd.random()
        loc = ue((center[0], center[1] + h * height, center[2]))
        rot = (tilt * (2.0 * rnd.random() - 1.0), tilt * (2.0 * rnd.random() - 1.0), 360.0 * rnd.random())
        sxy = r_m * 100.0 / 50.0
        sz = overlap * step_m * 100.0 / 24.0 if n_ring > 1 else sxy * 0.3
        spin = base_spin * (1.0 + spin_jit * (2.0 * rnd.random() - 1.0))
        inst.append({"pos": loc, "rot": rot, "scale_xyz": (sxy, sxy, sz), "scale_rel": 1.0, "win": None, "spin": spin,
                     "spin_axis": "yaw", "drift": None, "drift_decay": 0.0, "arc_delay": None, "grow_delay": None, "pulse_default": 0.0,
                     "d": None})
    return inst, elem_motion(raw), []


def periodic_instances(raw, tp):
    env = env_of(raw)
    rate0 = ((raw.get("spawn") or {}).get("rates") or [{}])[0]
    pos = tp.get("position") or tp.get("center") or [0.0, 1.0, 0.0]
    cp = (raw.get("carriers") or [{}])[0].get("params") or {}
    period = 1.0 / max(fl(rate0, "per_second", 1.0), 1e-3)
    reps = int(rate0.get("count", max(1, int(3.0 / max(period, 0.1)))))
    life_p = fl(rate0, "lifetime", period)
    st0 = fl(env, "start")
    rot = (fl(cp, "roll_deg"), fl(cp, "pitch_deg"), fl(cp, "yaw_deg"))
    mo = motions(raw)
    tc = mo.get("transform_curve") or {}
    inst = []
    for k in range(max(reps, 1)):
        inst.append({"pos": ue(pos), "rot": rot, "scale_rel": 1.0, "win": (st0 + k * period, st0 + k * period + life_p),
                     "spin": fl(tc, "spin"), "spin_axis": str(tc.get("spin_axis", "yaw")), "drift": None, "drift_decay": 0.0,
                     "arc_delay": fl(mo.get("projectile_arc"), "delay") if "projectile_arc" in mo else None,
                     "grow_delay": (st0 + k * period) if tc.get("grow") else None, "pulse_default": 0.0, "d": None})
        if tc.get("drift") is not None:
            inst[-1]["drift"] = ue([float(x) for x in tc["drift"]]); inst[-1]["drift_decay"] = fl(tc, "drift_decay")
    return inst, elem_motion(raw), []


def single_placement_instance(raw, tp):
    pos = tp.get("position") or tp.get("center") or [0.0, 1.0, 0.0]
    cp = (raw.get("carriers") or [{}])[0].get("params") or {}
    mo = motions(raw)
    tc = mo.get("transform_curve") or {}
    env = env_of(raw)
    it = {"pos": ue(pos), "rot": (fl(cp, "roll_deg"), fl(cp, "pitch_deg"), fl(cp, "yaw_deg")), "scale_rel": 1.0, "win": None,
          "spin": fl(tc, "spin"), "spin_axis": str(tc.get("spin_axis", "yaw")), "drift": None, "drift_decay": 0.0,
          "arc_delay": fl(mo.get("projectile_arc"), "delay") if "projectile_arc" in mo else None, "grow_delay": None,
          "pulse_default": 0.0, "d": None}
    if tc.get("drift") is not None:
        it["drift"] = ue([float(x) for x in tc["drift"]]); it["drift_decay"] = fl(tc, "drift_decay")
    st = fl(env, "start")
    rev = [(m.get("params") or {}).get("mode") for m in raw.get("motion") or [] if m.get("technique") == "reveal_progress"]
    if st > 0.0 and any(md in ("dissolve", "disappear", "vanish", "burst", "decay", "fade") for md in rev):
        tot = env_total(env)
        it["win"] = (st, st + (tot if tot > 0 else 9.0) + 0.1)
    return [it], elem_motion(raw), []


def elem_motion(raw, orbit_face=False):
    mo = motions(raw)
    tc = mo.get("transform_curve") or {}
    em = {"pulse": fl(tc, "pulse"), "grow": None, "swing": None, "orbit": None, "arc": None,
          "spin_turns": None, "drift_accel": 0.0}
    g = tc.get("grow")
    if isinstance(g, dict):
        em["grow"] = {"from": fl(g, "from", 0.2), "to": fl(g, "to", 1.0), "delay": fl(g, "delay"), "dur": max(fl(g, "duration", 1.5), 1e-3),
                      "ease_out": g.get("ease") == "out"}
    sw = tc.get("swing")
    if isinstance(sw, dict):
        em["swing"] = {"deg": fl(sw, "deg", 30.0), "period": max(fl(sw, "period", 1.2), 0.05), "axis": str(sw.get("axis", "yaw"))}
    o = mo.get("orbit")
    if o is not None:
        c = o.get("center", [0.0, 0.0, 0.0])
        em["orbit"] = {"c": ue([float(x) for x in c]), "vertical": o.get("plane", "xz") == "xy",
                       "w": (2.0 * math.pi / max(fl(o, "period", 1.5), 0.05)) * (-1.0 if o.get("clockwise") else 1.0),
                       "bob": fl(o, "bob") * 100.0, "inward": fl(o, "inward") * 100.0,
                       "face": bool(o.get("face_radial")) or orbit_face}
    a = mo.get("projectile_arc")
    if a is not None and a.get("start") is not None:
        em["arc"] = {"start": ue([float(x) for x in a["start"]]), "flight": max(fl(a, "duration", 1.2), 1e-3),
                     "lift": fl(a, "arc_height") * 100.0, "delay": fl(a, "delay")}
    return em


def elem_motion_degs(raw, single=True, ext_used=None):
    out = []
    mo = motions(raw)
    tc = mo.get("transform_curve") or {}
    more = ("spin_turns", "spin_duration", "spin_delay", "spin_ease", "drift_accel") if ext_used is not None else ()   # extended preset
    for kk in tc:
        if kk not in ("spin", "spin_axis", "pulse", "grow", "swing", "drift", "drift_decay") + more:
            out.append(f"[UE同] transform_curve.{kk} 在 UE 成片口径下不读(add_transform_keys 不认),Godot 同样忽略")
    a = mo.get("projectile_arc")
    if a is not None and a.get("start") is None:
        out.append("[UE同] projectile_arc 没写 start,UE 不飞,Godot 同样不飞")
    if a is not None and a.get("to") is not None:
        out.append("[UE同] projectile_arc.to 在 UE 不读(终点 = 元素位置),Godot 同样忽略")
    if single:
        for mn in mo:
            if mn in ("velocity_direction", "force", "turbulence", "drag", "tumble", "gather_scatter", "flow_along_spline") \
                    and mn not in (ext_used or ()):
                out.append(f"[UE同] 运动 {mn} 在单件网格上 UE 不生效(单件只走 add_transform_keys),Godot 同样忽略")
    return out
