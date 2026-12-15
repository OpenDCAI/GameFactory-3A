# -*- coding: utf-8 -*-
"""gen: program cards. A tree can carry a few lines of Python that compute where each card of an element is,
which way it points and how big it is at every frame; the executor plays the keys back.
"""
import json
import os
import subprocess
import sys

MAX_CARDS = 600
MAX_KEYS = 200

RUNNER = r'''
import json, sys, math
import numpy as np
fps, n_frames = 30, 90
T = n_frames / float(fps)
def smoothstep(a, b, v):
    t = min(max((v - a) / (b - a + 1e-9), 0.0), 1.0)
    return t * t * (3 - 2 * t)
def lerp(a, b, u):
    return a + (b - a) * u
def _h(i, seed):
    v = (int(i) * 374761393 + int(seed) * 668265263) & 0xFFFFFFFF
    v = (v ^ (v >> 13)) * 1274126177 & 0xFFFFFFFF
    return (v & 0xFFFF) / 65535.0
def fbm1(t, seed=0, scale=2.0):
    out, amp, f, tot = 0.0, 0.5, float(scale), 0.0
    for o in range(4):
        p = t * f; i = math.floor(p); u = p - i; u = u * u * (3 - 2 * u)
        out += amp * (_h(i, seed + o) * (1 - u) + _h(i + 1, seed + o) * u)
        tot += amp; amp *= 0.5; f *= 2.0
    return out / tot
def along(points, u):
    P = [np.asarray(p, dtype=float) for p in points]
    if len(P) == 1:
        return P[0].tolist()
    seg = [float(np.linalg.norm(P[i + 1] - P[i])) for i in range(len(P) - 1)]
    L = sum(seg) or 1e-9
    d = min(max(float(u), 0.0), 1.0) * L
    for i, s in enumerate(seg):
        if d <= s or i == len(seg) - 1:
            return (P[i] + (P[i + 1] - P[i]) * (d / s if s > 1e-9 else 0.0)).tolist()
        d -= s
    return P[-1].tolist()
def catmull(points, u):
    P = [np.asarray(p, dtype=float) for p in points]
    if len(P) < 3:
        return along(points, u)
    n = len(P) - 1
    x = min(max(float(u), 0.0), 1.0) * n
    i = min(int(math.floor(x)), n - 1); s = x - i
    p0, p1, p2, p3 = P[max(i - 1, 0)], P[i], P[i + 1], P[min(i + 2, n)]
    return (0.5 * ((2 * p1) + (-p0 + p2) * s + (2 * p0 - 5 * p1 + 4 * p2 - p3) * s * s + (-p0 + 3 * p1 - 3 * p2 + p3) * s ** 3)).tolist()
def aim(dx, dy):
    return math.degrees(math.atan2(float(dx), float(dy)))
def sim(n=100, origin=(0.0, 0.0, 0.0), spread=0.0, direction=(0.0, 1.0, 0.0), cone_deg=30.0, speed=(1.0, 3.0),
        gravity=-9.8, drag=0.5, curl=0.0, curl_scale=1.5, vortex=0.0, vortex_center=None, pull=0.0,
        ground=None, bounce=0.4, friction=0.6, t0=0.0, stagger=0.0, life=(1.0, 2.0),
        size=0.1, scale_end=None, shape="plane", spin=0.0, seed=0, keys=16):
    rng = np.random.RandomState(int(seed))
    o = np.asarray(origin, dtype=float)
    d = np.asarray(direction, dtype=float); d = d / (np.linalg.norm(d) + 1e-9)
    a = np.array([1.0, 0.0, 0.0]) if abs(d[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(d, a); u = u / (np.linalg.norm(u) + 1e-9); w = np.cross(d, u)
    spd = speed if isinstance(speed, (list, tuple)) else (float(speed), float(speed))
    lifer = life if isinstance(life, (list, tuple)) else (float(life), float(life))
    spr = np.asarray(spread, dtype=float) if isinstance(spread, (list, tuple)) else np.array([float(spread)] * 3)
    vc = np.asarray(vortex_center if vortex_center is not None else origin, dtype=float)
    dt = 1.0 / 60.0
    out = []
    for k in range(int(n)):
        ts = max(float(t0) + (float(stagger) * k / max(int(n) - 1, 1) if stagger else 0.0), 0.0)
        lf = float(rng.uniform(lifer[0], lifer[1])) if lifer[1] > lifer[0] else float(lifer[0])
        te = min(ts + lf, T)
        p = o + rng.uniform(-1.0, 1.0, 3) * spr
        ang = math.radians(float(cone_deg)) * math.sqrt(rng.uniform())
        phi = rng.uniform(0.0, 2.0 * math.pi)
        vel = (d * math.cos(ang) + (u * math.cos(phi) + w * math.sin(phi)) * math.sin(ang)) * rng.uniform(spd[0], spd[1])
        steps = max(int(math.ceil(lf / dt)), 1)
        samp = set(int(round(j * (steps - 1) / max(int(keys) - 1, 1))) for j in range(max(int(keys), 2)))
        pos = [[ts] + [float(x) for x in p]]
        cur = p.copy(); t = ts
        for i in range(steps):
            f = np.array([0.0, float(gravity), 0.0]) - float(drag) * vel
            if curl:
                f = f + float(curl) * 6.0 * np.array([fbm1(t * curl_scale + cur[0], seed + k * 3 + 1) - 0.5,
                                                      fbm1(t * curl_scale + cur[1], seed + k * 3 + 2) - 0.5,
                                                      fbm1(t * curl_scale + cur[2], seed + k * 3 + 3) - 0.5])
            if vortex or pull:
                r = cur - vc; r[1] = 0.0
                rn = float(np.linalg.norm(r)) + 1e-6
                tang = np.array([-r[2], 0.0, r[0]]) / rn
                f = f + (float(vortex) - float(np.dot(vel, tang))) * tang * 4.0 - float(pull) * r / rn
            vel = vel + f * dt
            nxt = cur + vel * dt
            hit = False
            if ground is not None and nxt[1] < float(ground) and vel[1] < 0.0:
                nxt[1] = float(ground); vel[1] = -vel[1] * float(bounce); vel[0] *= float(friction); vel[2] *= float(friction); hit = True
            cur = nxt; t += dt
            if (hit or i in samp) and t <= te + 1e-6 and len(pos) < 190:
                pos.append([round(t, 4)] + [round(float(x), 4) for x in cur])
        card = {"shape": shape, "size": size, "pos": pos, "life": [round(ts, 4), round(te, 4)]}
        if scale_end is not None:
            card["scale"] = [[round(ts, 4), 1.0], [round(te, 4), float(scale_end)]]
        if spin:
            r0 = rng.uniform(0.0, 360.0)
            card["rot"] = [[round(ts, 4), r0], [round(te, 4), r0 + float(spin) * (te - ts)]]
        out.append(card)
    return out
def trail(head, n_seg=12, lag=0.04, width=0.08, length=0.25, taper=0.4, shape="plane"):
    H = sorted([[float(v) for v in h] for h in head], key=lambda h: h[0])
    if len(H) < 2:
        raise SystemExit("trail(head) 至少要 2 个位置键")
    def at(t):
        if t <= H[0][0]:
            return H[0][1:]
        for i in range(len(H) - 1):
            if H[i][0] <= t <= H[i + 1][0]:
                u = (t - H[i][0]) / max(H[i + 1][0] - H[i][0], 1e-9)
                return [H[i][k] + (H[i + 1][k] - H[i][k]) * u for k in (1, 2, 3)]
        return H[-1][1:]
    t0, t1 = H[0][0], H[-1][0]
    out = []
    for i in range(int(n_seg)):
        d = i * float(lag)
        pos, rot = [], []
        f0, f1 = int(math.floor((t0 + d) * fps)), int(math.ceil(min(t1 + d, T) * fps))
        for f in range(f0, f1 + 1):
            t = f / fps
            p = at(t - d); q = at(t - d + 1.0 / fps)
            pos.append([round(t, 4)] + [round(v, 4) for v in p])
            rot.append([round(t, 4), aim(q[0] - p[0], q[1] - p[1])])
        k = 1.0 - float(taper) * i / max(int(n_seg) - 1, 1)
        out.append({"shape": shape, "size": [float(width) * k, float(length) * k], "pos": pos, "rot": rot,
                    "life": [round(t0 + d, 4), round(min(t1 + d, T), 4)]})
    return out
cards = None
exec(open(sys.argv[1], encoding="utf-8").read())
if not isinstance(cards, list) or not cards:
    raise SystemExit("cards 必须是非空列表")
if len(cards) > %(MAX_CARDS)d:
    raise SystemExit("cards 超过 %(MAX_CARDS)d 片(%%d)" %% len(cards))
SHAPES = {"plane": "quad", "sphere": "/Engine/BasicShapes/Sphere.Sphere", "cube": "/Engine/BasicShapes/Cube.Cube",
          "cone": "/Engine/BasicShapes/Cone.Cone", "cylinder": "/Engine/BasicShapes/Cylinder.Cylinder"}
def fr(t):
    return int(round(float(t) * fps))
def ue(x, y, z):
    return [-float(z) * 100.0, float(x) * 100.0, float(y) * 100.0]
out = []
bb = [[1e9, 1e9, 1e9], [-1e9, -1e9, -1e9]]
for k, c in enumerate(cards):
    if not isinstance(c, dict):
        raise SystemExit("cards[%%d] 不是 dict" %% k)
    shape = str(c.get("shape", "plane")).lower()
    if shape not in SHAPES:
        raise SystemExit("cards[%%d].shape=%%r 不认(plane/sphere/cube/cone/cylinder)" %% (k, shape))
    pos = c.get("pos")
    if not isinstance(pos, list) or not pos or any(len(p) != 4 for p in pos):
        raise SystemExit("cards[%%d].pos 要是 [[t,x,y,z],...]" %% k)
    if len(pos) > %(MAX_KEYS)d:
        raise SystemExit("cards[%%d].pos 超过 %(MAX_KEYS)d 个键" %% k)
    pos = sorted(pos, key=lambda p: p[0])
    size = c.get("size", 0.2)
    if shape == "plane":
        w, h = (float(size[0]), float(size[1])) if isinstance(size, (list, tuple)) else (float(size), float(size))
        base = [1.0, w, h]
    else:
        base = ([float(v) for v in size] + [0, 0, 0])[:3] if isinstance(size, (list, tuple)) else [float(size)] * 3
        base = [base[2], base[0], base[1]]
    sc = c.get("scale") or [[0.0, 1.0]]
    sc = sorted([[float(s[0]), float(s[1])] for s in sc], key=lambda s: s[0])
    life = c.get("life")
    def gate(t):
        if not life:
            return 1.0
        return 1.0 if float(life[0]) - 1e-6 <= t <= float(life[1]) + 1e-6 else 0.0
    def s_at(t):
        if t <= sc[0][0]:
            return sc[0][1]
        for i in range(len(sc) - 1):
            if sc[i][0] <= t <= sc[i + 1][0]:
                u = (t - sc[i][0]) / max(sc[i + 1][0] - sc[i][0], 1e-9)
                return sc[i][1] + (sc[i + 1][1] - sc[i][1]) * u
        return sc[-1][1]
    times = sorted({s[0] for s in sc} | ({0.0} if not life else set()))
    if life:
        t0, t1 = float(life[0]), float(life[1])
        times = sorted(set(times) | {0.0, max(t0 - 1.0 / fps, 0.0), t0, t1, t1 + 1.0 / fps})
    keys = {"Location.X": [], "Location.Y": [], "Location.Z": [], "Rotation.X": [], "Rotation.Y": [], "Rotation.Z": [],
            "Scale.X": [], "Scale.Y": [], "Scale.Z": []}
    for t, x, y, z in pos:
        L = ue(x, y, z)
        for i, n in enumerate(("Location.X", "Location.Y", "Location.Z")):
            keys[n].append([fr(t), L[i]])
        for i in range(3):
            bb[0][i] = min(bb[0][i], float((x, y, z)[i])); bb[1][i] = max(bb[1][i], float((x, y, z)[i]))
    rot = c.get("rot") or [[0.0, 0.0]]
    for r in sorted(rot, key=lambda r: r[0]):
        r = list(r) + [0.0, 0.0, 0.0]
        keys["Rotation.X"].append([fr(r[0]), float(r[1])]); keys["Rotation.Y"].append([fr(r[0]), float(r[2])]); keys["Rotation.Z"].append([fr(r[0]), float(r[3])])
    seen = set()
    for t in times:
        f = fr(t)
        if f in seen:
            continue
        seen.add(f)
        g = s_at(t) * gate(t)
        for i, n in enumerate(("Scale.X", "Scale.Y", "Scale.Z")):
            keys[n].append([f, max(base[i] * g, 0.0)])
    for n in keys:
        keys[n].sort(key=lambda kv: kv[0])
    L0 = ue(*pos[0][1:])
    out.append({"group": sys.argv[3], "shape": shape, "mesh": SHAPES[shape], "material": None,
                "location": L0, "rotation": [float(rot[0][1]) if rot else 0.0, 0.0, 0.0],
                "scale": [keys["Scale.X"][0][1], keys["Scale.Y"][0][1], keys["Scale.Z"][0][1]], "keys": keys,
                "life": [float(life[0]), float(life[1])] if life else [0.0, T],
                "idx": (k / float(len(cards) - 1)) if len(cards) > 1 else 0.0})
json.dump({"fps": fps, "n_frames": n_frames, "gen": True, "source": "gen:" + sys.argv[3], "cards": out},
          open(sys.argv[2], "w", encoding="utf-8"))
print(json.dumps({"n": len(out), "bbox_m": bb}))
''' % {"MAX_CARDS": MAX_CARDS, "MAX_KEYS": MAX_KEYS}


def _gen_assets(tree):
    for e in tree.get("elements") or []:
        for a in e.get("assets") or []:
            ref = a.get("ref") or ""
            if a.get("kind") == "point_cache" and ref.startswith("gen:") and isinstance((a.get("meta") or {}).get("gen"), str):
                yield e.get("id"), ref[4:], a


def prepare(tree, out_dir, timeout=20, python=None):
    gens = list(_gen_assets(tree))
    if not gens:
        return tree, [], []
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    runner = os.path.join(out_dir, "_gen_runner.py")
    open(runner, "w", encoding="utf-8").write(RUNNER)
    tree = json.loads(json.dumps(tree))
    notes, errors, bad = [], [], []
    for eid, name, a in _gen_assets(tree):
        code_p = os.path.join(out_dir, f"gen_{name}.py")
        outp = os.path.join(out_dir, f"{name}.cards.json")
        open(code_p, "w", encoding="utf-8").write(a["meta"]["gen"])
        try:
            p = subprocess.run([python or sys.executable, "-I", runner, code_p, outp, name], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=out_dir)
            ok = p.returncode == 0 and os.path.exists(outp)
            err = "" if ok else ((p.stderr or "").strip().splitlines() or [(p.stdout or "?").strip()[-300:]])[-1][:300]
            info = {}
            if ok:
                try:
                    info = json.loads((p.stdout or "").strip().splitlines()[-1])
                except Exception:
                    info = {}
        except subprocess.TimeoutExpired:
            ok, err, info = False, f"超过 {timeout} 秒", {}
        if ok:
            a["meta"] = dict(a["meta"], format="card_keys", file=os.path.abspath(outp).replace("\\", "/"), gen_cards=True)
            bb = info.get("bbox_m")
            notes.append(f"{eid}: 程序卡片 gen:{name} → {info.get('n', '?')} 片"
                         + (f",范围 x {bb[0][0]:.1f}~{bb[1][0]:.1f} y {bb[0][1]:.1f}~{bb[1][1]:.1f} z {bb[0][2]:.1f}~{bb[1][2]:.1f} m" if bb else ""))
        else:
            bad.append((eid, a))
            errors.append(f"程序卡片 gen:{name}(元素 {eid})没跑成,这个资产已摘掉、元素按原写法出:{err}")
    for eid, a in bad:
        for e in tree.get("elements") or []:
            if e.get("id") == eid and a in (e.get("assets") or []):
                e["assets"] = [x for x in e["assets"] if x is not a]
    return tree, notes, errors


if __name__ == "__main__":
    t = json.load(open(sys.argv[1], encoding="utf-8"))
    t2, n, e = prepare(t, sys.argv[2])
    print("\n".join(n + e))
    json.dump(t2, open(sys.argv[3], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
