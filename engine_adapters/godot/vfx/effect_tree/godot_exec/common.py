# -*- coding: utf-8 -*-
"""godot_exec 公共约定(各模块共用,改这里要通知所有模块)。

坐标:树里是 Unity 米(Y 向上);舞台按 UE 搭(机位在 +X 看向原点,画面右 = -Z)。
  UE:x_ue = -z_u, y_ue = x_u, z_ue = y_u(tree_compile_agent.tcp.unity_to_ue_cm)
  Godot = (X_ue, Z_ue, Y_ue) / 100  ⇒  u2g(x, y, z) = (-z, y, x)
  方向向量同一映射(dir_u2g)。v1 直接把 Unity 坐标当 Godot 用,左右偏移被渲成了前后纵深,11-08 修正。

元素上下文 El(core 建好交给各模块):
  eid / k / n(GDScript 变量名前缀,唯一)/ raw(元素 dict)/ kind / car(carrier dict)/ topo_car / cp(carrier.params)
  app / ap(appearance.params)/ techs({technique: params})/ rate / topo_t / tp / mot({technique: params})
  env({start, app, hold, diss, cycle, loop})/ pos(Godot 坐标 list)/ rep(报告,降级写 rep["degradations"])/ lib(素材库目录)
  item(题目 dict)/ tree(整棵树)

模块返回 Part:
  lines   —— 追加到 func build(ctx) 里的 GDScript 行(每行以 \\t 开头)
  entry   —— 运行时字典(GDScript 字面量);None 表示不需要逐帧更新
  funcs   —— 顶层 GDScript 函数源码;逐帧钩子用 add_tick(el, 函数名) 注册
运行时约定(core._process 每帧做,11-08 合并版):
  t = 场景秒(与 UE 成片同相:输出第 n 帧 t = (n-1)/30,见 core.UE_FRAME_LEAD;各模块不再自补帧偏移);
  对 entry.mats 里每个 ShaderMaterial 设 uniform t_el = t - start(元素本地秒)。包络 / 脉动一律在各模块 shader 里按 UE 母材质自己算
  (UE 网格 / 卡片 / 条带都不吃 core 的分段线性包络),core 不再写 env、不再乘脉动;灯光亮度 = 包络(UE 灯只有包络亮度键)。
  逐帧钩子:模块调 add_tick(el, "函数名"),core 按注册顺序每帧 call(函数名, e, t, delta)(entry['ticks'] 列表)。
降级:任何没实现 / 近似实现的字段必须 deg(el, "...") 记一条,不许静默丢弃(论文 §3.3 的硬约定)。
  UE 自己也不生效、Godot 与之一致的写法记 ue_same(el, "...") → rep["ue_same_ignored"](不算本执行器的降级,单独统计);
  deg() 收到以「[UE同]」开头或含「与 UE 同 / UE 同样」字样的消息时自动改记到 ue_same_ignored(兼容各模块旧写法)。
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
    """#RRGGBB / #RRGGBBAA → (r, g, b) 0..1;与 UE _hex_rgb 一样只取前 6 位(alpha 不读)。"""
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
    """UE 自己也不生效 / 同样近似、Godot 与之一致的写法:记到 rep["ue_same_ignored"],不算本执行器的降级。"""
    el.rep.setdefault("ue_same_ignored", []).append(f"{el.eid}: {msg}")


def deg(el, msg):
    """Godot 比 UE 差(做不到 / 近似)的字段 → rep["degradations"]。消息带 [UE同] 前缀或「与 UE 同 / UE 同样」字样时改记 ue_same。"""
    m = str(msg).strip()
    if m.startswith(UE_SAME_TAG):
        return ue_same(el, m[len(UE_SAME_TAG):].strip())
    if any(k in m for k in _UE_SAME_MARKS):
        return ue_same(el, m)
    el.rep["degradations"].append(f"{el.eid}: {m}")


def add_tick(el, fn):
    """注册逐帧钩子(顶层 GDScript 函数名,源码另放进 el.funcs);core 按注册顺序每帧 call(fn, e, t, delta)。"""
    if fn not in el.ticks:
        el.ticks.append(fn)


def f(d, k, default=0.0):
    try:
        v = (d or {}).get(k, default)
        return float(default if v is None else v)
    except (TypeError, ValueError):
        return float(default)


class Part:
    """lines: build() 里的行;entry: 运行时字典字面量;funcs: 追加到脚本顶层的 GDScript 函数(整段源码字符串,函数名要带 el.n 前缀防重名)。
    逐帧钩子用 add_tick(el, '<函数名>') 注册,core 每帧 call(<函数名>, e, t, delta)(e 是该元素的运行时字典,可在里面存状态)。"""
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
        self.pos = u2g(self.tp.get("position") or self.tp.get("center") or [0, 1, 0])    # UE place_element 缺省 [0, 1, 0]
        self.funcs = []    # 模块追加的顶层 GDScript 函数(函数名带 self.n 前缀)
        self.extra = {}    # 模块追加的运行时字段 {键: GDScript 字面量};core 合进该元素的 entry
        self.ticks = []    # 逐帧钩子函数名(add_tick 注册,按顺序调用)


def env_fields(el):
    e = el.env
    return (f"'start': {e['start']:.4f}, 'app': {e['app']:.4f}, 'hold': {e['hold']:.4f}, 'diss': {e['diss']:.4f}, "
            f"'cycle': {e['cycle']:.4f}, 'loop': {str(e['loop']).lower()}")
