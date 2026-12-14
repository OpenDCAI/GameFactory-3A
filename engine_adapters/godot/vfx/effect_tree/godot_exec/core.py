# -*- coding: utf-8 -*-
"""godot_exec.core —— 效果树(schema 4.3)→ Godot 4.7 GDScript(extends Node3D, func build(ctx))。
11-08 起从 godot_tree_exec.py v1 拆成模块:core(调度 / 机位 / 灯 / 逐帧循环)+ materials / geometry / emission / strips / screen
(+ stage_props 舞台靶物)。公共约定(坐标映射、El、Part、ue_same、add_tick)见 common.py。

11-08 合并(4 个模块并行开发后):
  · 分派同 UE place_element:灯 / 条带(strips)/ 网格载体(geometry 摆放 + materials.mesh_material,不建 GPU 粒子)/
    卡片类(emission 解析式粒子 shader 直接做 process_material + materials 卡片材质)/ 画面层(screen)。
  · 逐帧钩子是列表(entry['ticks'],按注册顺序调用),不再由模块互相串联。
  · 时钟与 UE 成片同相:UE 成片第 k 帧 = 序列第 k-1 帧;_process 先 t += delta 再求值,所以 t 初值 = -UE_FRAME_LEAD/30,
    输出第 n 帧 t = (n-1)/30。只在这里补一次(strips_mat.UE_FRAME_SHIFT = 0,screen 按 t 查表)。
  · 包络 / 脉动全在各模块 shader 里按 UE 自己算;core 只给 ShaderMaterial 写 t_el,灯光亮度 = 包络(UE 灯只有包络亮度键,不吃运动)。
"""
import os

from . import emission, geometry, geometry_plan, materials, relations, screen, sixway, stage_props, strips, vat
from .common import El, col, env_fields, f, hexrgb, u2g, v3

UE_DEFAULT_CAM = {"distance": 4.2, "height": 2.3, "target": [0.0, 0.8, 0.0]}    # UE CAM_DISTANCE_CM / CAM_HEIGHT_CM / LOOK_AT_CM(Godot 坐标)
# Frames by which the Godot clock is moved back to match the UE video. Against the released dataset videos
# (compile_many + the movie render queue in executor_ue), most trees come out one frame early at 0, the screen layer
# included, while a few line up; 1 aligns most trees and puts those few one frame late, so the default stays 0.
# The separate benchmark renderer needed 2.
UE_FRAME_LEAD = int(os.environ.get("GODOT_EXEC_FRAME_LEAD", "0"))

ENV_FN = ["func _env(e: Dictionary, tt: float) -> float:",
          "\tvar x := tt - float(e.start)",
          "\tif x < 0.0:", "\t\treturn 0.0",
          "\tvar per := float(e.app) + float(e.hold) + float(e.diss)",
          "\tif bool(e.loop) and float(e.cycle) > 0.0 and per > 0.0:", "\t\tx = fmod(x, max(per, float(e.cycle)))",
          "\tif x < float(e.app):", "\t\treturn x / max(float(e.app), 0.001)",
          "\tx -= float(e.app)",
          "\tif x < float(e.hold):", "\t\treturn 1.0",
          "\tx -= float(e.hold)",
          "\tif x < float(e.diss):", "\t\treturn 1.0 - x / max(float(e.diss), 0.001)",
          "\treturn 0.0", ""]

PROCESS_FN = ["func _process(delta: float) -> void:",
              "\tt += delta",
              "\tfor e in els:",
              "\t\tfor m in e.get('mats', []):",
              "\t\t\t(m as ShaderMaterial).set_shader_parameter('t_el', t - float(e.start))",
              "\t\tif e.type == 'light':",
              "\t\t\t(e.node as OmniLight3D).light_energy = float(e.base) * _env(e, t)",
              "\t\tfor fn in e.get('ticks', []):",
              "\t\t\tcall(String(fn), e, t, delta)"]


def camera_of(tree):
    """树 parameters 里的 camera_distance_m / camera_height_m / camera_target_m(Unity 米)→ Godot 机位;与 UE apply_camera_params /
    camera_transform 同:机位 = 目标点沿 UE +X(Godot +X)退 distance,高度是绝对高度。返回 (pos, target, 是否来自树)。"""
    c = dict(UE_DEFAULT_CAM)
    got = False
    for p in tree.get("parameters", []) or []:
        nm, val = p.get("name"), p.get("value")
        try:
            if nm == "camera_distance_m":
                c["distance"] = float(val); got = True
            elif nm == "camera_height_m":
                c["height"] = float(val); got = True
            elif nm == "camera_target_m":
                c["target"] = u2g(val); got = True
        except (TypeError, ValueError):
            pass
    t = c["target"]
    return [t[0] + c["distance"], c["height"], t[2]], t, got


def _ue_light_rgb(hx):
    """UE sets the light colour as LinearColor(r/255, g/255, b/255), i.e. the hex value taken as linear; Godot decodes
    light_color from sRGB, so encode it once here to land on the same linear colour."""
    def enc(c):
        return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1.0 / 2.4) - 0.055
    return tuple(enc(c) for c in hexrgb(hx))


def _light(el):
    n = el.n
    raw = f(el.cp, "intensity", 3000.0)
    energy = max(0.8, min(raw / 2000.0, 4.0)) * 0.3          # 量级同 UE clamp(tree/2000, 0.8, 4);0.3 是对着 UE 地面光斑亮度调的
    emission.light_notes(el)
    relations.record(el.eid, [relations.own_position(el.tp)])     # a light is one instance point (UE record_instances)
    return ([f"\tvar {n} := OmniLight3D.new()", f"\t{n}.position = {v3(el.pos)}", f"\t{n}.light_color = {col(_ue_light_rgb(el.ap.get('color')))}",
             f"\t{n}.omni_range = 2.2", f"\t{n}.shadow_enabled = false", f"\tctx.root.add_child({n})"],
            f"{{'node': {n}, 'type': 'light', 'base': {energy:.4f}, {env_fields(el)}}}")


def _single_mesh(el):
    """单件网格:geometry 摆放(变换与运动由 geo_tick 每帧按 UE add_transform_keys 整体覆盖)+ materials 网格材质。"""
    n = el.n
    g = geometry.single_mesh(el)
    m = materials.mesh_material(el, el.cp.get("primitive", "plane"))
    emission.mesh_notes(el)
    lines = g.lines + m.lines + [f"\t{n}.position = {v3(el.pos)}", f"\t{n}.material_override = {n}mat", f"\tctx.root.add_child({n})"]
    return lines, f"{{'node': {n}, 'type': 'mesh', 'mats': [{n}mat], {env_fields(el)}}}"


def _vat(el):
    """VAT 包(地面流体 / 空中流体团 / 果冻):真顶点动画网格 + 移植的 UE 流体母材质(vat.py)。包源文件取不到时返回 None,
    走原来的静态代理(geometry 记降级)。"""
    part = vat.build(el, geometry_plan.make_plan(el, vat_real=True))
    if part is None:
        return None
    emission.mesh_notes(el)
    return part.lines, part.entry


def _mesh_particles(el):
    """网格载体的多件网格(网格粒子 / ring_stack / periodic_burst):走几何模块的逐件摆放(不建 GPU 粒子、不调 particle_material);
    材质由 geometry 调 materials.mesh_material(branch="mesh_particle"),逐件包络 / t_el 由 geo_tick 写。"""
    n = el.n
    L = [f"\tvar {n} := Node3D.new()", f"\tctx.root.add_child({n})"]
    L += geometry.particle_mesh(el).lines
    emission.mesh_notes(el)
    return L, f"{{'node': {n}, 'type': 'meshset', {env_fields(el)}}}"


def _particles(el):
    """卡片类:GPUParticles3D 的 process_material 直接用发射模块的解析式粒子 shader({n}pm,UE 同一采样点 / 同一 WPO 闭式运动),
    绘制材质用材质模块的卡片着色器({n}mat,形状 / 序列图 / 公告板 / 强度;颜色 / 不透明度读粒子 COLOR)。"""
    n = el.n
    pm = emission.process_material(el)
    amount = int((pm.entry or {}).get("amount", 1))
    gm = geometry.particle_mesh(el)
    mp = materials.particle_material(el)
    L = [f"\tvar {n}piv := Node3D.new()", f"\t{n}piv.position = {v3(el.pos)}", f"\tctx.root.add_child({n}piv)",
         f"\tvar {n} := GPUParticles3D.new()", f"\t{n}.amount = {amount}",
         f"\t{n}.lifetime = 1000.0", f"\t{n}.one_shot = true", f"\t{n}.explosiveness = 1.0",   # 粒子常驻;出生 / 寿命循环 / 淡出都在 shader 里
         f"\t{n}.fixed_fps = 0", f"\t{n}.interpolate = false", f"\t{n}.fract_delta = false",
         f"\t{n}.local_coords = true", f"\t{n}.emitting = false",                              # 发射模块的钩子在第一帧点火
         f"\t{n}.visibility_aabb = AABB(Vector3(-4, -1, -4), Vector3(8, 6, 8))"]
    L += pm.lines + gm.lines + mp.lines
    L += [f"\t{n}q.material = {n}mat", f"\t{n}.draw_pass_1 = {n}q", f"\t{n}.process_material = {n}pm", f"\t{n}piv.add_child({n})"]
    return L, f"{{'node': {n}, 'pivot': {n}piv, 'type': 'particles', 'mat': {n}mat, 'mats': [{n}mat], {env_fields(el)}}}"


def _merge_entry(entry, el):
    """模块经 el.extra 追加的运行时字段与 add_tick 注册的钩子合进 entry(GDScript 字典字面量)。"""
    if not entry:
        return entry
    extra = dict(el.extra)
    if el.ticks:
        extra["ticks"] = "[" + ", ".join(f"'{t}'" for t in el.ticks) + "]"
    if not extra:
        return entry
    return entry[:-1] + ", " + ", ".join(f"'{k}': {v}" for k, v in extra.items()) + "}"


def translate(tree, item, lib_dir, ue_effect_id=None):
    """返回 (gdscript 源码, report)。
    ue_effect_id:UE 出片时这棵树实际用的 effect_id(贴图种子)。
    也可以直接写在树里的 _ue_effect_id;都没有时用树的 effect_id(贴图按 effect_id 哈希抽取,换了 id 会抽到别的图)。"""
    if ue_effect_id:
        tree = dict(tree, _ue_effect_id=ue_effect_id)
    rep = {"effect_id": tree.get("effect_id"), "ue_effect_id": tree.get("_ue_effect_id"), "engine": "godot 4.7",
           "executor": "godot_exec", "elements": [], "degradations": [], "ue_same_ignored": []}
    tree = relations.prepare(tree, rep)          # bound relations -> children (parent points, inherited orbit), as UE main()
    cam_pos, cam_tgt, cam_from_tree = camera_of(tree)
    rep["camera"] = {"position": cam_pos, "target": cam_tgt, "from_tree": cam_from_tree}
    B = [f"\tctx.camera.look_at_from_position({v3(cam_pos)}, {v3(cam_tgt)}, Vector3.UP)"]
    B += stage_props.build(item, rep)
    entries, screens, funcs = [], [], []
    elements = tree.get("elements") or []
    for k in relations.order(elements):          # parents first (UE order_by_relations); k keeps the node names stable
        raw = elements[k]
        el = El(k, raw, rep, lib_dir, item, tree)
        rep["elements"].append({"id": el.eid, "kind": el.kind, "carrier": el.topo_car, "spawn": [el.rate.get("technique"), el.topo_t],
                                "motion": sorted(el.mot), "appearance": sorted(el.techs)})
        if el.kind == "screen" or el.topo_car == "screen":
            screens.append(el)
            continue
        if el.topo_car == "light":
            lines, entry = _light(el)
        elif el.kind == "particle_strip" or el.topo_car == "strip":
            part = strips.build(el)
            lines, entry = part.lines, part.entry
            funcs += part.funcs
        elif sixway.wants(el):
            part = sixway.build(el)
            if part is None:
                continue
            lines, entry = part.lines, part.entry
        elif vat.vat_ref(el) and (vp := _vat(el)) is not None:
            lines, entry = vp                        # = UE place_element 的 VAT 分支(4441,先于单件 / 网格粒子判定)
        elif el.topo_car == "mesh" and el.topo_t in ("single_placement", None) and el.rate.get("technique") != "periodic_burst":
            lines, entry = _single_mesh(el)          # = UE place_element:car == "mesh" and topo_t == "single_placement"(不看 kind / count,只放一件)
        elif el.topo_car == "mesh":
            lines, entry = _mesh_particles(el)
        else:
            lines, entry = _particles(el)
        B += lines
        entry = _merge_entry(entry, el)
        if entry:
            entries.append(entry)
        funcs += el.funcs
    sp = screen.build(screens)
    B += sp.lines
    funcs += sp.funcs
    if sp.entry:
        entries.append(sp.entry)
    B += [f"\tels.append({e})" for e in entries]
    L = (["extends Node3D", "", f"var t := {-UE_FRAME_LEAD / 30.0:.6f}    # 与 UE 成片同相:输出第 n 帧 t = (n-1)/30(见 UE_FRAME_LEAD)",
          "var els: Array = []", ""] + ENV_FN + ["func build(ctx) -> void:"] + (B or ["\tpass"]) + [""] + PROCESS_FN + [""] + funcs)
    return "\n".join(L) + "\n", rep
