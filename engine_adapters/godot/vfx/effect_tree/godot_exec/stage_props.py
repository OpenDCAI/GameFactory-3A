# -*- coding: utf-8 -*-
"""舞台预置靶物(题目字段 stage_props;出题规范 v2.0 第 11 节)。属于舞台,不算模型交付(与「要角色的题人台由舞台补」同一口径)。

UE 侧(只读对照):pipeline.py render 阶段 job["props"] = item["stage_props"] → ue_stage/bench_compile.py 在执行器出完序列后
bench_lib.dress(seq, post, props, has_char=needs_char_v5(item)) → add_props:按 prop_layout 摆 /Engine/BasicShapes/Cube(100 cm、
轴心在中心)缩放到尺寸、M_PropGray(线性反照率 0.18、粗糙度 0.85、不发光、不透明、静止);target_dummy 用 add_dummy 放第二个 human_dummy
(最长边归一 1.75 m、底面落地、yaw 180 面朝标准角色)。prompts._prop_layout 是同一套数字的副本。

Godot 侧:Godot 舞台(godot_stage/stage.gd)只有人台和后处理灰柱,没有靶物;按同一 prop_layout 在 build() 里补(core.translate 调用),
坐标 UE (x, y, z) cm → Godot (x, z, y) / 100(common 的约定);人台用素材库 gx_human_dummy.glb(与舞台人台同一个 model.glb),
摆法同 stage.gd 的标准人台(水平居中、脚底落地),再按 UE 转 180° 面朝标准角色。
"""


CHAR_W_CM = 50.0
DUMMY_HEIGHT_CM = 175.0
PROP_GRAY_LIN = 0.18 * 0.65        # UE M_PropGray 0.18 × 0.65:Godot 舞台地面同样按 0.65 压(stage.gd FLOOR_LIN:Godot 漫反射比 UE 亮)
PROP_ROUGH = 0.85
DUMMY_LIB_ID = "gx_human_dummy"


def prop_layout(props, has_char):
    """= ue_stage/bench_lib.prop_layout(那边 import unreal,这里不能 import):{名字: (中心 cm, 尺寸 cm)},UE 坐标。"""
    W, H = CHAR_W_CM, DUMMY_HEIGHT_CM
    two_posts = "target_post_2" in props
    out = {}
    for p in props:
        if p == "target_wall":
            out[p] = ((-2 * W, 0.0, H / 2), (20.0, 5 * W, H))
        elif p == "target_box":
            out[p] = ((0.0, 2.5 * W if has_char else 0.0, 0.75 * W), (1.5 * W, 1.5 * W, 1.5 * W))
        elif p == "target_post":
            y = 1.5 * W if has_char else (-1.5 * W if two_posts else 0.0)
            out[p] = ((0.0, y, H / 2), (0.5 * W, 0.5 * W, H))
        elif p == "target_post_2":
            out[p] = ((0.0, 3 * W if has_char else 1.5 * W, H / 2), (0.5 * W, 0.5 * W, H))
        elif p == "target_dummy":
            out[p] = ((0.0, 2.5 * W, H / 2), (40.0, 50.0, H))
    return out


def _has_char(item):
    try:
        from prompts import needs_char_v5               # bench 题目的角色判断;本包没有 prompts 模块,走下面的兜底
        return bool(needs_char_v5(item))
    except Exception:                                    # noqa: BLE001
        return bool(item.get("stage_char"))


def _g(v):
    return "Vector3(%.4f, %.4f, %.4f)" % (v[0] / 100.0, v[2] / 100.0, v[1] / 100.0)


def build(item, rep):
    """返回 build() 里的 GDScript 行;rep["stage_props"] 记摆了什么。题目没有 stage_props 时返回 []。"""
    props = list((item or {}).get("stage_props") or [])
    if not props:
        return []
    has_char = _has_char(item)
    lay = prop_layout(props, has_char)
    unknown = [p for p in props if p not in lay]
    rep["stage_props"] = {"props": props, "has_char": has_char, "unknown": unknown,
                          "layout_cm": {k: {"center": list(c), "size": list(s)} for k, (c, s) in lay.items()}}
    L = ["\t# ---- 舞台靶物(stage_props,属于舞台不算交付;= UE bench_lib.add_props)",
         "\tvar spmat := StandardMaterial3D.new()",
         f"\tspmat.albedo_color = Color({PROP_GRAY_LIN:.4f}, {PROP_GRAY_LIN:.4f}, {PROP_GRAY_LIN:.4f}).linear_to_srgb()",
         f"\tspmat.roughness = {PROP_ROUGH:.2f}"]
    for k, (name, (c, sz)) in enumerate(lay.items()):
        v = f"sp{k}"
        if name == "target_dummy":
            L += [f"\tvar {v}m: Mesh = ctx.mesh('{DUMMY_LIB_ID}')",
                  f"\tvar {v} := Node3D.new()", f"\t{v}.name = 'StageProp_{name}'",
                  f"\tctx.root.add_child({v})",
                  f"\t{v}.position = {_g((c[0], c[1], 0.0))}",
                  f"\t{v}.rotation_degrees = Vector3(0.0, 180.0, 0.0)",          # UE yaw 180:面朝 -Y(标准角色)
                  f"\tif {v}m != null:",
                  f"\t\tvar {v}i := MeshInstance3D.new()", f"\t\t{v}i.mesh = {v}m",
                  f"\t\tvar {v}b: AABB = {v}m.get_aabb()",
                  f"\t\tvar {v}s := {DUMMY_HEIGHT_CM / 100.0:.4f} / maxf(maxf({v}b.size.x, {v}b.size.y), maxf({v}b.size.z, 0.001))",
                  f"\t\t{v}i.scale = Vector3({v}s, {v}s, {v}s)",
                  f"\t\tvar {v}c := {v}b.get_center()",
                  f"\t\t{v}i.position = Vector3(-{v}c.x * {v}s, -{v}b.position.y * {v}s, -{v}c.z * {v}s)",
                  f"\t\t{v}i.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON",
                  f"\t\t{v}.add_child({v}i)"]
        else:
            L += [f"\tvar {v}b := BoxMesh.new()", f"\t{v}b.size = {_g(sz)}", f"\t{v}b.material = spmat",
                  f"\tvar {v} := MeshInstance3D.new()", f"\t{v}.name = 'StageProp_{name}'", f"\t{v}.mesh = {v}b",
                  f"\t{v}.position = {_g(c)}", f"\t{v}.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON",
                  f"\tctx.root.add_child({v})"]
    return L
