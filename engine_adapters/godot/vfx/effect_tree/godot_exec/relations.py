# -*- coding: utf-8 -*-
"""Parent -> child binding of the tree's relations, ported from the UE executor (tree_compile_b.py: main() and the
helpers _parents_of / order_by_relations / record_instances / relation_points).

UE binds an edge {type, source, target} when it is listed for the tree in data/kb/relations_bind.json, or when it is
emits / spawns / samples and the source element orbits (EXEC_V2, which both dataset presets turn on). A bound child
is placed on its parent's instance points, and a child of an orbiting parent inherits that orbit (an "emits" child
becomes the parent's trail). Every other relation is an annotation and does not change the picture.

Instance points are recorded where UE records them: single meshes and lights (their position), arc strips, cards and
mesh particles (every instance). Children read them in cards, mesh particles and arc strips.
"""
import copy
import json
import os

from .common import VFX_EDIT

INSTANCES = {}          # element id -> instance positions (Unity metres), filled while the elements are placed
_REP = {}               # report of the tree being translated (set by prepare)


def _bind_list(effect_id):
    try:
        b = json.load(open(os.path.join(VFX_EDIT, "data", "kb", "relations_bind.json"), encoding="utf-8")).get("bind", {})
    except (OSError, ValueError):
        b = {}
    return {(x.get("type"), x.get("source"), x.get("target")) for x in b.get(effect_id or "", [])}


def prepare(tree, rep):
    """Copy of the tree with the bound relations spread onto their targets (_rel_parents, inherited orbit,
    _orbit_trail), with rep["relations_apply"] as in the UE report. Clears the instance registry."""
    global _REP
    _REP = rep
    INSTANCES.clear()
    tree = copy.deepcopy(tree)
    by_id = {e.get("id"): e for e in tree.get("elements") or []}
    bind = _bind_list(tree.get("effect_id"))
    for r in tree.get("relations") or []:
        typ, s, t = r.get("type"), r.get("source"), r.get("target")
        tgt, src = by_id.get(t), by_id.get(s)
        bindable = typ in ("emits", "spawns", "samples") and src is not None and \
            any(m.get("technique") == "orbit" for m in (src.get("motion") or []))
        bound = tgt is not None and ((typ, s, t) in bind or bindable)
        rep.setdefault("relations_apply", []).append({"type": typ, "source": s, "target": t, "status": "effective" if bound else
                                                      ("label" if typ in ("triggers", "conforms", "illuminates") else "ignored")})
        if not bound:
            if typ:
                rep.setdefault("relations_annotation_only", []).append({"element": t, "type": typ, "from": s})
            continue
        tgt.setdefault("_rel_parents", []).append({"type": "spawns" if typ == "emits" else typ, "from": s, "on": None})
        pm = {m.get("technique"): m for m in (src.get("motion") or [])} if src is not None else {}
        cm = {m.get("technique") for m in (tgt.get("motion") or [])}
        if "orbit" in pm and "orbit" not in cm:
            tgt["motion"] = list(tgt.get("motion") or []) + [copy.deepcopy(pm["orbit"])]
            tgt["_orbit_trail"] = typ == "emits"
            rep.setdefault("exec_v2_inherited_motion", []).append({"element": t, "from": s, "motion": "orbit"})
        elif "projectile_arc" in pm:
            rep.setdefault("ue_same_ignored", []).append(f"{t}: 父 {s} 走 projectile_arc,子元素不跟随轨迹,只落在父的起点(UE 同样)")
    return tree


def parents_of(raw):
    out = list(raw.get("_rel_parents") or [])
    for r in raw.get("relations") or []:                 # element-level relations: fallback for old drafts, as in UE
        if r.get("type") in ("spawns", "samples") and r.get("from"):
            out.append({"type": r["type"], "from": r["from"], "on": r.get("on")})
    return out


def order(elements):
    """Indices of the elements, parents before children (stable; on a cycle the rest keeps the original order)."""
    ids = {e.get("id") for e in elements}
    deps = {k: {r.get("from") for r in parents_of(e) if r.get("type") in ("spawns", "samples") and r.get("from") in ids}
            for k, e in enumerate(elements)}
    out, done, rest = [], set(), list(range(len(elements)))
    while rest:
        ready = [k for k in rest if deps[k] <= done]
        if not ready:
            out += rest
            break
        out += ready
        done |= {elements[k].get("id") for k in ready}
        rest = [k for k in rest if k not in ready]
    return out


def record(eid, pts_m):
    """Instance positions (Unity metres) of a placed element, for its children."""
    pts = [tuple(float(x) for x in p[:3]) for p in pts_m if p is not None]
    if pts:
        INSTANCES[eid] = pts


def points(raw, want):
    """want positions (Unity metres) cycled from the parent's instances, or None when the element is not bound
    (or its parent recorded none: then it keeps its own spawn shape, as in UE)."""
    eid = raw.get("id", "?")
    for r in parents_of(raw):
        if r.get("type") not in ("spawns", "samples"):
            continue
        pts = INSTANCES.get(r.get("from"))
        if not pts:
            _REP.setdefault("relations_annotation_only", []).append({"element": eid, "type": "bind-fallback", "from": r.get("from")})
            continue
        if r.get("on") in ("death", "collision", "location"):
            _REP.setdefault("ue_same_ignored", []).append(
                f"{eid}: relations.on={r['on']} 只落实了位置,触发时序未实现,子按自身包络出现(UE 同样)")
        _REP.setdefault("spawned_from", {})[eid] = r.get("from")
        return [pts[k % len(pts)] for k in range(max(int(want), 1))]
    return None


def own_position(tp):
    """UE place_element: position, else center, else (0, 1, 0)."""
    return [float(x) for x in (tp.get("position") or tp.get("center") or [0.0, 1.0, 0.0])]
