# -*- coding: utf-8 -*-
"""Conventions shared by the godot_exec modules: coordinate mapping between the tree (Unity metres, Y up), the UE
stage (centimetres, Z up) and Godot, and the element and part records.
"""
import json
import math
import os
import re


def _vfx_edit_root():
    """Data root (the folder that holds data/kb, data/tex3b, data/assets): environment variable VFX_EDIT_ROOT,
    else the UE executor package next to this one."""
    here = os.path.dirname(os.path.abspath(__file__))
    for c in (os.environ.get("VFX_EDIT_ROOT", ""), os.path.join(here, "..", "..", "executor_ue")):
        if c and os.path.isdir(os.path.join(c, "data", "kb")):
            return os.path.abspath(c)
    return os.path.abspath(os.path.join(here, "..", "..", "executor_ue"))


VFX_EDIT = _vfx_edit_root()
LIBRARY = os.path.abspath(os.environ.get("GODOT_EXEC_LIBRARY") or
                          os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "stage", "library"))


def data_path(p):
    """Asset path written in a tree -> existing file or folder, or None. Absolute paths are used as they are;
    relative ones (data/assets/...) are joined to the data root, like the UE executor does."""
    if not p:
        return None
    p = str(p)
    if os.path.isabs(p):
        if os.path.exists(p):
            return p
        s = p.replace("\\", "/")
        for mark in ("VFX-edit/", ):          # trees from the original data pipeline: absolute paths in its repo
            i = s.find(mark)
            if i >= 0 and os.path.exists(os.path.join(VFX_EDIT, s[i + len(mark):])):
                return os.path.join(VFX_EDIT, s[i + len(mark):])
        return None
    q = os.path.join(VFX_EDIT, p)
    return q if os.path.exists(q) else None


def u2g(v, default=(0.0, 0.0, 0.0)):
    v = list(v if v is not None else default) + [0.0, 0.0, 0.0]
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    return [-z, y, x]


dir_u2g = u2g


def v3(v):
    v = list(v or [0, 0, 0]) + [0, 0, 0]
    return "Vector3(%.4f, %.4f, %.4f)" % (float(v[0]), float(v[1]), float(v[2]))


def hexrgb(c, default="#FFFFFF"):
    c = (c or default)
    c = c.lstrip("#") if isinstance(c, str) else default.lstrip("#")
    if len(c) >= 6 and re.fullmatch(r"[0-9A-Fa-f]{6}", c[:6]):
        c = c[:6]
    else:
        c = default.lstrip("#")
    return tuple(int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def col(rgb, a=1.0):
    return "Color(%.4f, %.4f, %.4f, %.4f)" % (rgb[0], rgb[1], rgb[2], a)


def gds_str(s):
    return json.dumps(s, ensure_ascii=False)


UE_SAME_TAG = "[UE同]"
_UE_SAME_MARKS = ("与 UE 同", "UE 同样")


def ue_same(el, msg):
    el.rep.setdefault("ue_same_ignored", []).append(f"{el.eid}: {msg}")


def deg(el, msg):
    m = str(msg).strip()
    if m.startswith(UE_SAME_TAG):
        return ue_same(el, m[len(UE_SAME_TAG):].strip())
    if any(k in m for k in _UE_SAME_MARKS):
        return ue_same(el, m)
    el.rep["degradations"].append(f"{el.eid}: {m}")


def add_tick(el, fn):
    if fn not in el.ticks:
        el.ticks.append(fn)


def f(d, k, default=0.0):
    try:
        v = (d or {}).get(k, default)
        return float(default if v is None else v)
    except (TypeError, ValueError):
        return float(default)


class Part:
    def __init__(self, lines=None, entry=None, funcs=None):
        self.lines = lines or []
        self.entry = entry
        self.funcs = funcs or []


class El:
    def __init__(self, k, raw, rep, lib, item, tree):
        self.k, self.raw, self.rep, self.lib, self.item, self.tree = k, raw, rep, lib, item, tree
        self.eid = raw.get("id", f"e{k}")
        self.n = f"n{k}"
        self.kind = raw.get("kind")
        self.car = (raw.get("carriers") or [{}])[0]
        self.topo_car = self.car.get("topology")
        self.cp = self.car.get("params") or {}
        self.app = self.car.get("appearance") or {}
        self.ap = self.app.get("params") or {}
        self.techs = {t.get("technique"): (t.get("params") or {}) for t in self.app.get("techniques") or []}
        sp = raw.get("spawn") or {}
        self.rate = (sp.get("rates") or [{}])[0]
        topo = (sp.get("topology") or [{}])[0]
        self.topo_t = topo.get("technique")
        self.tp = topo.get("params") or {}
        self.mot = {m.get("technique"): (m.get("params") or {}) for m in raw.get("motion") or []}
        e = (raw.get("phase") or {}).get("envelope") or {}
        g = lambda key: max(f(e, key), 0.0)
        self.env = {"start": g("start"), "app": g("appearance"), "hold": g("climax") + g("sustain"), "diss": g("dissipation"),
                    "cycle": g("cycle"), "loop": (raw.get("phase") or {}).get("trigger", "loop") == "loop"}
        self.pos = u2g(self.tp.get("position") or self.tp.get("center") or [0, 1, 0])
        self.funcs = []
        self.extra = {}
        self.ticks = []


def env_fields(el):
    e = el.env
    return (f"'start': {e['start']:.4f}, 'app': {e['app']:.4f}, 'hold': {e['hold']:.4f}, 'diss': {e['diss']:.4f}, "
            f"'cycle': {e['cycle']:.4f}, 'loop': {str(e['loop']).lower()}")
