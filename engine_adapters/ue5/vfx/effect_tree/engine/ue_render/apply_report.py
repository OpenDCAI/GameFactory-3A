# -*- coding: utf-8 -*-
"""apply_report.py —— 每个元素每个字段回报 effective / ignored / degraded / label / default / unknown。
纯 python,不依赖 unreal:执行器编译时调用,analysis/recompute_apply.py 离线重算已渲批次也用它。

依据 = 实测能力表 data/kb/executor_capability_measured.json(探针矩阵在 VFX_EXEC_V2 下测)按"载体台"查,再叠本元素实际的降级信息。
底座取值(单件网格的 burst / single_placement、载体本身的拓扑、光源元素)在探针里记为 identity,查不到格子,按 default(照常生效)处理。
"""
import json
import os

LABEL_FIELDS = ("element.role", "element.anchor", "element.space", "element.kind", "element.backend.mode", "element.backend.sim_target")
CELL = {"effective": "effective", "partial": "degraded", "rejected": "ignored", "no_effect": "ignored", "crash": "ignored", "broken": "ignored"}
BASELINE = {
    ("carrier.topology", "mesh"), ("carrier.topology", "billboard"), ("carrier.topology", "strip"), ("carrier.topology", "light"),
    ("appearance.blend", "additive"), ("appearance.lighting", "unlit"), ("phase.curve", "ease_out"), ("phase.trigger", "loop"),
}
_CAP = {}


def load_cap(repo_root):
    if repo_root not in _CAP:
        p = os.path.join(repo_root, "data", "kb", "executor_capability_measured.json")
        cap = {}
        if os.path.exists(p):
            for r in json.load(open(p, encoding="utf-8")).get("values", []):
                cap[(r["field"], str(r["value"]))] = r.get("by_stage") or {}
        _CAP[repo_root] = cap
    return _CAP[repo_root]


def stage_of(element):
    car = (element.get("carriers") or [{}])[0].get("topology")
    tp = ((element.get("spawn") or {}).get("topology") or [{}])[0].get("technique")
    if car == "mesh":
        return "mesh_single" if tp == "single_placement" else "mesh_particles"
    return car


def fields_of(element):
    car = (element.get("carriers") or [{}])[0]
    app = car.get("appearance") or {}
    ph = element.get("phase") or {}
    items = [("carrier.topology", car.get("topology")), ("appearance.blend", app.get("blend")), ("appearance.lighting", app.get("lighting")),
             ("phase.trigger", ph.get("trigger")), ("phase.curve", (ph.get("envelope") or {}).get("curve")),
             ("carrier.facing", (car.get("bindings") or {}).get("facing")), ("carrier.primitive", car.get("primitive")),
             ("carrier.size_mode", car.get("size_mode")), ("appearance.shading_source", app.get("shading_source")),
             ("appearance.emissive", (app.get("emissive") or {}).get("mode") if isinstance(app.get("emissive"), dict) else None),
             ("appearance.uv_animation", (app.get("uv_animation") or {}).get("mode")),
             ("element.role", element.get("role")), ("element.anchor", element.get("anchor")), ("element.space", element.get("space")),
             ("element.kind", element.get("kind")), ("element.backend.mode", (element.get("backend") or {}).get("mode")),
             ("element.backend.sim_target", (element.get("backend") or {}).get("sim_target"))]
    items += [("carrier." + k, v) for k, v in (car.get("render_state") or {}).items()]
    items += [("appearance.technique", t.get("technique")) for t in app.get("techniques") or []]
    items += [("motion.technique", m.get("technique")) for m in element.get("motion") or []]
    items += [("spawn.topology", t.get("technique")) for t in (element.get("spawn") or {}).get("topology") or []]
    items += [("spawn.rates", r.get("technique")) for r in (element.get("spawn") or {}).get("rates") or []]
    items += [("asset.kind", a.get("kind")) for a in element.get("assets") or []]
    for c in element.get("collision") or []:
        items += [("collision.shape", c.get("shape")), ("collision.behavior", c.get("behavior")), ("collision.mode", c.get("mode"))]
    items += [("carrier.driver", mp.get("driver")) for mp in ((car.get("bindings") or {}).get("material_params") or [])]
    return [(f, v) for f, v in items if v is not None]


def build_apply(element, degrades, exec_v2, repo_root):
    """degrades = 本元素的降级文字列表。"""
    stage = stage_of(element)
    cap = load_cap(repo_root)
    out = []
    for f, v in fields_of(element):
        if f in LABEL_FIELDS:
            st = "label"
        elif stage == "light":
            st = "default"                                     # 光源:位置 / 颜色 / 脉冲按灯的路径生效,其余外观字段对灯无意义
        elif (f, str(v)) in BASELINE or (stage in ("mesh_single", "strip") and f in ("spawn.topology", "spawn.rates")):
            st = "default"                                     # 底座取值:探针里是 identity;条带的生成拓扑就是条带路径本身,各有专门分支
        else:
            cell = (cap.get((f, str(v))) or {}).get(stage)
            if cell is None:
                st = "unknown"
            elif cell == "identity":
                st = "default"
            else:
                st = CELL.get(cell, "unknown")
        hit = [d for d in degrades if str(v) in d] if st != "label" else []
        if hit:
            st = "ignored" if any(("未实现" in d or "已忽略" in d) and "近似" not in d for d in hit) else "degraded"
        out.append({"field": f, "value": v, "status": st})
    return {"stage": stage, "exec_v2": exec_v2, "fields": out}
