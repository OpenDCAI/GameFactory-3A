# -*- coding: utf-8 -*-
"""画面层(kind = screen,carrier = screen):整屏后处理技法 + 相机运动 + 顿帧 / 慢动作。11-08 补到与 UE 同一套字段语义。
对齐对象:executor_ue/engine/ue_render/tree_compile_b.py(下面的行号指开发时对照的同功能副本,按函数名找)
  _screen_weights 2936 / _screen_flash_weights 2975 / _screen_progress 2998 / screen_pp_spec 3017 / _vig_color 3109 /
  screen_needs_pp / screen_needs_style 3122–3144 / _screen_center 3146 / _make_shake_class 3156 / apply_screen_layer 3186–3491;
  逐帧数值在 Python 里按 apply_screen_layer 原样算成 90 帧的表(UE 打成 Sequencer 键 / MPC 键),Godot 每帧查表设 uniform。
  顿帧 / 慢动作 = UE 出片后处理 hold_frames 的 plan()(复制帧):这里在逐帧钩子里把场景时钟拨回去(画面同样定住)。
  默认不执行(HOLD_FRAMES):发布包的 UE run_trees.py 不做这一步,数据集视频里也没有。
实现:
  * 要后处理材质 / 调色(SCREEN_PP、STYLE、饱和度 / 偏移 / 增益 / 对比度 / 暗角 / 色散)时:SubViewport + 同位姿相机渲出「色调映射之后」的画面,
    贴在 ctx.camera 前的全屏四边形(screen_shader)按 UE 的公式逐像素处理;主相机换成线性环境(不再二次色调映射 / 辉光)。
  * glow_boost → 舞台 Environment.glow_intensity(UE BloomIntensity 的同比例);camera_punch → 焦距(视场角);
    camera_shake → UE PerlinNoise 相机抖动(位移 cm × (1, 1, 0.6),旋转 pitch / yaw / roll × (1, 1, 0.3)),写 ctx.camera。
"""
import math

from . import screen_shader as SS
from .common import Part, deg, ue_same

FPS, N = 30, 90
SCREEN_BASE = {"vignette": 0.4, "bloom": 0.675, "focal": 28.0}
STAGE_GLOW = 0.8               # stage.gd 的 glow_intensity(对应 UE 默认 BloomIntensity 0.675)
STAGE_FOV_FOCAL = 28.0
PP_NEEDED = ("radial_blur", "shockwave", "invert", "pixelate", "fisheye", "water_ripple", "heat_haze", "edge_blur",
             "ghost", "color_keep", "noise", "scanlines", "glitch")
STYLE_TECHS = ("posterize", "halftone", "outline", "ink_wash", "comic", "thermal", "speed_lines", "lens_drops", "lens_frost", "sketch",
               "focus_shift")
# 帧对齐(11-08 合并):UE 成片第 k 帧 = 序列第 k-1 帧;core 统一补偿(t = 序列秒),这里按 t 查表(下标 = round(t·30)),不再另补。
# 顿帧 / 慢动作:UE 执行器把它们交给出片阶段的 hold_frames.py;但 bench 的 ue_render 只在 executor_flags 带 agent 时才调它,
# ours 终版成片(flags = dsyn)实际没有顿帧 / 慢动作(post_034 / combo_001 逐帧核过)—— 那是 UE 出片链的静默丢失。
# Godot 按执行器语义做(True);要与 ours 成片逐帧对拍时改 False(此时记降级)。
HOLD_FRAMES = False           # 默认关,与 UE 一致(见文件头)
SHAKE_LAYER = 19               # 全屏四边形单独放第 20 层:SubViewport 相机不拍它


def _f(p, k, d):
    try:
        v = p.get(k, d)
        return float(d if v is None else v)
    except (TypeError, ValueError):
        return float(d)


def _screen_weights(ph):
    env = (ph or {}).get("envelope") or {}
    trig = (ph or {}).get("trigger", "burst")
    st = _f(env, "start", 0.0)
    app = max(0.0, _f(env, "appearance", 0.0))
    hold = max(0.0, _f(env, "climax", 0.0)) + max(0.0, _f(env, "sustain", 0.0))
    dis = max(0.0, _f(env, "dissipation", 0.0))
    curve = env.get("curve", "linear_up")
    clip = N / FPS
    if trig == "loop" and app + hold + dis <= 0.0:
        hold = max(0.0, clip - st - app - dis)
    tot = app + hold + dis
    w = []
    for f in range(N):
        t = f / FPS - st
        if t < 0 or (tot > 0 and t > tot):
            v = 0.0
        elif app > 0 and t < app:
            v = t / app
        elif t <= app + hold:
            v = 1.0
        elif dis > 0:
            v = max(0.0, 1.0 - (t - app - hold) / dis)
        else:
            v = 0.0
        if curve == "ease_out":
            v = 1.0 - (1.0 - v) ** 2
        elif curve == "ease_in":
            v = v * v
        elif curve == "pulse":
            v *= 0.5 + 0.5 * math.cos(2.0 * math.pi * 2.0 * max(0.0, t))
        elif curve == "flicker":
            v *= 1.0 if f % 2 == 0 else 0.35
        w.append(max(0.0, min(1.0, v)))
    return w


def _screen_flash_weights(ph, tau=0.04, hold_cap=0.07):
    env = (ph or {}).get("envelope") or {}
    st = _f(env, "start", 0.0)
    app = max(0.0, _f(env, "appearance", 0.0))
    hold = min(hold_cap, max(0.0, _f(env, "climax", 0.0)) + max(0.0, _f(env, "sustain", 0.0)))
    w = []
    for f in range(N):
        t = f / FPS - st
        if t < 0:
            v = 0.0
        elif app > 0 and t < app:
            v = t / app
        elif t <= app + hold:
            v = 1.0
        else:
            v = math.exp(-(t - app - hold) / tau)
        w.append(max(0.0, min(1.0, v)))
    return w


def _screen_progress(ph):
    env = (ph or {}).get("envelope") or {}
    trig = (ph or {}).get("trigger", "burst")
    st = _f(env, "start", 0.0)
    app = max(0.0, _f(env, "appearance", 0.0))
    hold = max(0.0, _f(env, "climax", 0.0)) + max(0.0, _f(env, "sustain", 0.0))
    dis = max(0.0, _f(env, "dissipation", 0.0))
    if trig == "loop" and app + hold + dis <= 0.0:
        hold = max(0.0, N / FPS - st - app - dis)
    tot = max(1.0 / FPS, app + hold + dis)
    return [-1.0 if (f / FPS - st < 0 or f / FPS - st > tot) else min(1.0, (f / FPS - st) / tot) for f in range(N)]


def _vig_color(p):
    c = p.get("color")
    if isinstance(c, (list, tuple)) and len(c) >= 3:
        try:
            v = [max(0.0, min(1.0, float(x))) for x in c[:3]]
            if max(v) > 0.05:
                return v
        except (TypeError, ValueError):
            pass
    return None


def _screen_center(p):
    c = p.get("center")
    if isinstance(c, (list, tuple)) and len(c) >= 2:
        try:
            return max(0.0, min(1.0, float(c[0]))), max(0.0, min(1.0, float(c[1])))
        except (TypeError, ValueError):
            pass
    return 0.5, 0.5


def _plan(stops, slows, total=N):
    """= hold_frames.plan(n=总帧, stops=[(k,H)], slows=[(k0,k1,rate)]) → 输出第 i 帧用源第 order[i] 帧。"""
    reps = [1] * total
    for k, h in stops:
        if 0 <= k < total:
            reps[k] = max(reps[k], h)
    for k0, k1, rate in slows:
        r = max(1, int(round(1.0 / max(rate, 0.05))))
        for fr in range(max(0, k0), min(total, k1)):
            reps[fr] = max(reps[fr], r)
    order = []
    for fr in range(total):
        order += [fr] * reps[fr]
        if len(order) >= total:
            break
    return order[:total]


def layer(els):
    """apply_screen_layer 的数值部分(逐行移植):返回逐帧表与相机事件。"""
    sat = [0.0] * N; vig = [0.0] * N; bloom = [0.0] * N; fringe = [0.0] * N; punch = [0.0] * N
    dim = [0.0] * N; contrast = [0.0] * N
    offset = [[0.0, 0.0, 0.0] for _ in range(N)]
    gain = [[1.0, 1.0, 1.0] for _ in range(N)]
    radial = [0.0] * N; rcenter = (0.5, 0.5)
    shock = [0.0] * N; sradius = [0.0] * N; swidth = [0.08] * N; scenter = (0.5, 0.5)
    S = {k: [float(SS.DEFAULTS.get(k, 0.0))] * N for k in SS.PARAMS_PP}
    ST = {k: [float(SS.DEFAULTS.get(k, 0.0))] * N for k in SS.PARAMS_ST}
    shakes, stops, slows = [], [], []
    clamp = lambda x, lo, hi: max(lo, min(hi, float(x)))
    used_style = False
    for el in els:
        ph = el.raw.get("phase")
        w = _screen_weights(ph)
        active = [fr for fr in range(N) if w[fr] > 1e-3]
        win = (active[0], active[-1] + 1) if active else None
        for tq in el.app.get("techniques") or []:
            name = tq.get("technique"); p = tq.get("params") or {}
            if name == "desaturate":
                a = clamp(p.get("amount", 0.8), 0.0, 1.0)
                for fr in range(N): sat[fr] = min(1.0, sat[fr] + a * w[fr])
            elif name == "flash":
                c = p.get("color") or [1.0, 1.0, 1.0]; it = clamp(p.get("intensity", 0.8), 0.0, 2.0)
                wf = _screen_flash_weights(ph, hold_cap=max(0.07, clamp(p.get("hold_s", 0.0), 0.0, 1.0)))
                for fr in range(N):
                    for ci in range(3): offset[fr][ci] += float(c[ci]) * 0.45 * it * wf[fr]
            elif name == "vignette":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0)
                vc = _vig_color(p)
                if vc:
                    for fr in range(N): S["VigAmount"][fr] = min(1.0, S["VigAmount"][fr] + a * w[fr])
                    S["VigR"] = [vc[0]] * N; S["VigG"] = [vc[1]] * N; S["VigB"] = [vc[2]] * N
                else:
                    for fr in range(N): vig[fr] += a * w[fr]
            elif name == "glow_boost":
                a = clamp(p.get("intensity", 2.0), 0.0, 8.0)
                for fr in range(N): bloom[fr] += a * w[fr]
            elif name == "chromatic":
                a = clamp(p.get("intensity", 3.0), 0.0, 5.0)
                for fr in range(N): fringe[fr] += a * w[fr]
                deg(el, "chromatic:UE SceneFringeIntensity(镜头色散)近似为径向 R/B 错位(系数按 UE 默认镜头估)")
            elif name == "dim":
                a = clamp(p.get("amount", 0.7), 0.0, 1.0)
                for fr in range(N): dim[fr] = min(1.0, dim[fr] + a * w[fr])
            elif name == "tint":
                c = p.get("color") or [0.6, 1.0, 0.6]; a = clamp(p.get("amount", 0.6), 0.0, 1.0)
                mx = max(1e-3, max(float(x) for x in c[:3]))
                nc = [float(x) / mx for x in c[:3]]
                for fr in range(N):
                    k = a * w[fr]
                    for ci in range(3):
                        gain[fr][ci] *= (1.0 - k) + k * nc[ci]
                        offset[fr][ci] += 0.035 * k * nc[ci]
            elif name == "contrast":
                a = clamp(p.get("amount", 0.6), 0.0, 1.0)
                for fr in range(N): contrast[fr] = min(1.0, contrast[fr] + a * w[fr])
            elif name == "radial_blur":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0)
                rcenter = _screen_center(p)
                for fr in range(N): radial[fr] = min(1.0, radial[fr] + a * w[fr])
            elif name == "shockwave":
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0); wd = clamp(p.get("width", 0.08), 0.02, 0.3)
                scenter = _screen_center(p)
                pr = _screen_progress(ph)
                for fr in range(N):
                    if pr[fr] >= 0.0 and w[fr] > 1e-3:
                        shock[fr] = min(1.0, shock[fr] + a * w[fr]); sradius[fr] = 0.03 + 0.87 * pr[fr]; swidth[fr] = wd
            elif name == "invert":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for fr in range(N): S["Invert"][fr] = min(1.0, S["Invert"][fr] + a * w[fr])
            elif name == "pixelate":
                sz = clamp(p.get("size", 0.05), 0.005, 0.2)
                for fr in range(N): S["Pixelate"][fr] = max(S["Pixelate"][fr], sz * w[fr])
            elif name == "fisheye":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0)
                for fr in range(N): S["Fisheye"][fr] = min(1.0, S["Fisheye"][fr] + a * w[fr])
            elif name == "water_ripple":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0); sp = clamp(p.get("speed", 1.0), 0.1, 4.0)
                for fr in range(N):
                    S["RippleAmp"][fr] = min(1.0, S["RippleAmp"][fr] + a * w[fr]); S["RipplePhase"][fr] = fr / FPS * sp * 6.2831853
            elif name == "heat_haze":
                a = clamp(p.get("intensity", 0.7), 0.0, 1.0); sp = clamp(p.get("speed", 1.5), 0.1, 6.0)
                cc = _screen_center(p)
                S["HazeCX"] = [cc[0]] * N; S["HazeCY"] = [cc[1]] * N; S["HazeR"] = [clamp(p.get("radius", 0.3), 0.05, 0.8)] * N
                for fr in range(N):
                    S["HazeAmp"][fr] = min(1.0, S["HazeAmp"][fr] + a * w[fr]); S["HazePhase"][fr] = fr / FPS * sp
            elif name == "edge_blur":
                a = clamp(p.get("intensity", 0.7), 0.0, 1.0)
                for fr in range(N): S["EdgeBlur"][fr] = min(1.0, S["EdgeBlur"][fr] + a * w[fr])
            elif name == "ghost":
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0); off = clamp(p.get("offset", 0.02), 0.002, 0.08)
                wob = clamp(p.get("wobble_hz", 0.0), 0.0, 6.0)
                for fr in range(N):
                    S["GhostAmp"][fr] = min(1.0, S["GhostAmp"][fr] + a * w[fr])
                    S["GhostDX"][fr] = off * (math.sin(2 * math.pi * wob * fr / FPS) if wob > 0 else 1.0)
            elif name == "color_keep":
                c = p.get("color") or [1.0, 0.2, 0.1]; a = clamp(p.get("amount", 1.0), 0.0, 1.0)
                S["KeepR"] = [clamp(c[0], 0, 1)] * N; S["KeepG"] = [clamp(c[1], 0, 1)] * N; S["KeepB"] = [clamp(c[2], 0, 1)] * N
                S["KeepTol"] = [clamp(p.get("tolerance", 0.5), 0.1, 1.2)] * N
                for fr in range(N): S["KeepAmt"][fr] = min(1.0, S["KeepAmt"][fr] + a * w[fr])
            elif name == "noise":
                a = clamp(p.get("intensity", 0.5), 0.0, 1.0)
                for fr in range(N): S["Noise"][fr] = min(1.0, S["Noise"][fr] + a * w[fr]); S["NoiseSeed"][fr] = (fr * 0.37) % 7.0
            elif name == "scanlines":
                a = clamp(p.get("intensity", 0.6), 0.0, 1.0); sp = clamp(p.get("speed", 1.0), 0.0, 6.0)
                for fr in range(N): S["Scan"][fr] = min(1.0, S["Scan"][fr] + a * w[fr]); S["ScanPhase"][fr] = -fr / FPS * sp * 6.2831853
            elif name == "glitch":
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0)
                for fr in range(N): S["GlitchAmp"][fr] = min(1.0, S["GlitchAmp"][fr] + a * w[fr]); S["GlitchSeed"][fr] = (fr * 1.7 + 0.3) % 9.0
            elif name == "posterize":
                lv = clamp(p.get("levels", 4), 2, 16)
                for fr in range(N):
                    if w[fr] > 0.05: ST["Posterize"][fr] = lv
            elif name == "halftone":
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0)
                ST["HalftoneSize"] = [clamp(p.get("dot_size", 0.012), 0.004, 0.04)] * N
                for fr in range(N): ST["Halftone"][fr] = min(1.0, ST["Halftone"][fr] + a * w[fr])
            elif name == "outline":
                a = clamp(p.get("intensity", 0.9), 0.0, 1.0); c = p.get("color") or [0.0, 0.0, 0.0]
                ST["OutlineThick"] = [clamp(p.get("thickness", 1.5), 0.5, 4.0)] * N
                ST["OutR"] = [clamp(c[0], 0, 1)] * N; ST["OutG"] = [clamp(c[1], 0, 1)] * N; ST["OutB"] = [clamp(c[2], 0, 1)] * N
                for fr in range(N): ST["Outline"][fr] = min(1.0, ST["Outline"][fr] + a * w[fr])
            elif name == "ink_wash":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for fr in range(N): ST["Ink"][fr] = min(1.0, ST["Ink"][fr] + a * w[fr])
            elif name == "comic":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for fr in range(N):
                    if a * w[fr] > 0.05: ST["Posterize"][fr] = max(ST["Posterize"][fr], 4.0)
                    ST["Halftone"][fr] = min(1.0, ST["Halftone"][fr] + 0.8 * a * w[fr]); ST["Outline"][fr] = min(1.0, ST["Outline"][fr] + a * w[fr])
            elif name == "thermal":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for fr in range(N): ST["Thermal"][fr] = min(1.0, ST["Thermal"][fr] + a * w[fr])
                deg(el, "thermal:UE 用 CustomDepth 把人台 / 道具强制成橙红,Godot 没有 CustomDepth 遮罩,只按亮度映射")
            elif name == "speed_lines":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0); cc = _screen_center(p)
                ST["SpeedCX"] = [cc[0]] * N; ST["SpeedCY"] = [cc[1]] * N; ST["SpeedDensity"] = [clamp(p.get("density", 60), 20, 160)] * N
                for fr in range(N): ST["Speed"][fr] = min(1.0, ST["Speed"][fr] + a * w[fr]); ST["SpeedSeed"][fr] = float((fr // 2) % 7) * 0.37
            elif name == "lens_drops":
                a = clamp(p.get("intensity", 0.8), 0.0, 1.0); dn = clamp(p.get("density", 0.5), 0.05, 1.0)
                ST["DropsDensity"] = [clamp(p.get("grid", 8.0), 3.0, 16.0)] * N
                for fr in range(N): ST["Drops"][fr] = min(1.0, ST["Drops"][fr] + dn * min(1.0, a * 2 * w[fr])); ST["DropsPhase"][fr] = fr / FPS * 2.0
            elif name == "lens_frost":
                cov = clamp(p.get("coverage", 0.35), 0.05, 0.6); a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for fr in range(N): ST["Frost"][fr] = max(ST["Frost"][fr], cov * w[fr]); ST["FrostAmt"][fr] = min(1.0, ST["FrostAmt"][fr] + a * min(1.0, w[fr] * 1.5))
            elif name == "sketch":
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0)
                for fr in range(N): ST["Sketch"][fr] = min(1.0, ST["Sketch"][fr] + a * w[fr])
            elif name == "focus_shift":
                fm = clamp(p.get("from_m", 8.0), 0.3, 50.0) * 100.0; tm = clamp(p.get("to_m", 4.0), 0.3, 50.0) * 100.0
                a = clamp(p.get("intensity", 1.0), 0.0, 1.0); rg = clamp(p.get("range_m", 3.0), 0.5, 20.0) * 100.0
                pr = _screen_progress(ph)
                st0 = _f(((ph or {}).get("envelope") or {}), "start", 0.0)
                for fr in range(N):
                    qq = pr[fr] if pr[fr] >= 0 else (0.0 if fr / FPS < st0 else 1.0)
                    qq = qq * qq * (3 - 2 * qq)
                    ST["FocusDist"][fr] = fm + (tm - fm) * qq; ST["FocusRange"][fr] = rg
                    ST["FocusAmt"][fr] = min(1.0, ST["FocusAmt"][fr] + a * w[fr])
            else:
                deg(el, f"screen 不认识的 technique {name},跳过(与 UE 同:UE 也记这条降级)")
                continue
            if name in STYLE_TECHS:
                used_style = True
        for m in el.raw.get("motion") or []:
            name = m.get("technique"); p = m.get("params") or {}
            if name == "camera_shake":
                if win:
                    amp = clamp(p.get("amplitude_cm", 5.0), 0.0, 40.0)
                    shakes.append((win, amp, clamp(p.get("frequency_hz", 12.0), 1.0, 40.0), clamp(p.get("rotation_deg", amp * 0.25), 0.0, 10.0)))
            elif name == "camera_punch":
                z = clamp(p.get("zoom", 1.15), 0.7, 2.0)
                for fr in range(N): punch[fr] += (z - 1.0) * w[fr]
            elif name == "hit_stop":
                H = int(round(clamp(p.get("frames", 4), 2, 30)))
                k = int(round(_f((ph or {}).get("envelope") or {}, "start", 0.0) * FPS))
                if 0 <= k < N - 1:
                    stops.append((k, H))
                else:
                    deg(el, f"hit_stop 起点帧 {k} 不在片内,跳过(与 UE 同)")
            elif name == "slow_mo":
                rate = clamp(p.get("rate", 0.5), 0.15, 0.8); dur = clamp(p.get("duration_s", 0.6), 0.1, 1.5)
                k0 = int(round(_f((ph or {}).get("envelope") or {}, "start", 0.0) * FPS)); k1 = min(N, k0 + int(round(dur * FPS)))
                if 0 <= k0 < N - 1:
                    slows.append((k0, k1, rate))
                else:
                    deg(el, f"slow_mo 起点帧 {k0} 不在片内,跳过(与 UE 同)")
            else:
                deg(el, f"screen 不认识的 motion {name},跳过(与 UE 同:UE 也记这条降级)")
    S.update({"RadialStrength": radial, "RadialCX": [rcenter[0]] * N, "RadialCY": [rcenter[1]] * N,
              "ShockRadius": sradius, "ShockWidth": swidth, "ShockStrength": shock,
              "ShockCX": [scenter[0]] * N, "ShockCY": [scenter[1]] * N})
    # 相机 PostProcessSettings 的调色轨(apply_screen_layer 3412–3427 的同一组数)
    CG = {"SatK": [1.0 - sat[fr] for fr in range(N)],
          "OffR": [min(0.9, offset[fr][0]) for fr in range(N)], "OffG": [min(0.9, offset[fr][1]) for fr in range(N)],
          "OffB": [min(0.9, offset[fr][2]) for fr in range(N)],
          "GainR": [max(0.1, gain[fr][0] * (1.0 - 0.85 * dim[fr])) for fr in range(N)],
          "GainG": [max(0.1, gain[fr][1] * (1.0 - 0.85 * dim[fr])) for fr in range(N)],
          "GainB": [max(0.1, gain[fr][2] * (1.0 - 0.85 * dim[fr])) for fr in range(N)],
          "ContrastK": [1.0 + 0.8 * contrast[fr] for fr in range(N)],
          "VigK": [min(0.7, SCREEN_BASE["vignette"] + 0.3 * min(1.0, vig[fr])) if any(vig) else 0.4 for fr in range(N)],
          "Fringe": [min(5.0, fringe[fr]) for fr in range(N)]}
    CG["Grade"] = [1.0 if (abs(CG["SatK"][fr] - 1) > 1e-6 or CG["OffR"][fr] or CG["OffG"][fr] or CG["OffB"][fr] or
                          abs(CG["GainR"][fr] - 1) > 1e-6 or abs(CG["GainG"][fr] - 1) > 1e-6 or abs(CG["GainB"][fr] - 1) > 1e-6 or
                          abs(CG["ContrastK"][fr] - 1) > 1e-6 or CG["VigK"][fr] > 0.4001) else 0.0 for fr in range(N)]
    if (stops or slows) and not HOLD_FRAMES:
        for el in els:
            hs = [m.get("technique") for m in (el.raw.get("motion") or []) if m.get("technique") in ("hit_stop", "slow_mo")]
            if hs:
                ue_same(el, f"画面层 {'/'.join(sorted(set(hs)))} 未执行(screen.HOLD_FRAMES = False,与 UE 一致:"
                            f"UE 执行器把顿帧 / 慢动作留给出片后处理,发布包的 UE run_trees.py 不做这一步,数据集视频里也没有)")
                el.rep.setdefault("notes", []).append(f"{el.eid}: 写了 {'/'.join(sorted(set(hs)))};Godot 按 UE 口径不执行"
                                                      f"(HOLD_FRAMES=False),开关打开即按 hold_frames.plan 定帧 / 慢放")
        stops, slows = [], []
    return {"S": S, "ST": ST, "CG": CG, "bloom": bloom, "punch": punch, "shakes": shakes, "order": _plan(stops, slows),
            "has_stops": bool(stops or slows), "style": used_style}


def _arr(vals):
    return "PackedFloat32Array([" + ", ".join("%.5g" % v for v in vals) + "])"


def build(els):
    """els: 本树全部 screen 元素(El 列表)。返回 Part(lines / entry / funcs)。"""
    if not els:
        return Part([])
    el0 = els[0]
    for el in els:
        for kk in el.ap:
            deg(el, f"screen appearance.params.{kk} 不生效(与 UE 同:apply_screen_layer 只读 techniques)")
    Lr = layer(els)
    n = "scr"
    tracks = {}
    for k, vals in list(Lr["S"].items()) + list(Lr["CG"].items()) + list(Lr["ST"].items()):
        dv = float(SS.DEFAULTS.get(k, 0.0))
        if any(abs(v - dv) > 1e-9 for v in vals):
            tracks[k] = vals
    style = Lr["style"] or any(k in tracks for k in SS.PARAMS_ST)
    need_pp = bool(tracks)
    L, F = [], []
    ent = {"type": "'screen'", "start": "0.0", "app": "0.0", "hold": "1000.0", "diss": "0.0", "cycle": "0.0", "loop": "false",
           "cam": "ctx.camera", "n": "0", "base": f"{n}_base", "fov0": "ctx.camera.fov"}
    L += [f"\tvar {n}_base: Transform3D = ctx.camera.global_transform"]
    if need_pp:
        L += [f"\tvar {n}_sv := SubViewport.new()",
              f"\t{n}_sv.size = Vector2i(ctx.camera.get_viewport().get_visible_rect().size)",
              f"\t{n}_sv.render_target_update_mode = SubViewport.UPDATE_ALWAYS",
              f"\t{n}_sv.msaa_3d = ctx.camera.get_viewport().msaa_3d",
              f"\t{n}_sv.screen_space_aa = ctx.camera.get_viewport().screen_space_aa",
              f"\t{n}_sv.use_taa = ctx.camera.get_viewport().use_taa",
              f"\tctx.root.add_child({n}_sv)",
              f"\tvar {n}_cam := Camera3D.new()",
              f"\t{n}_cam.fov = ctx.camera.fov", f"\t{n}_cam.keep_aspect = ctx.camera.keep_aspect",
              f"\t{n}_cam.near = ctx.camera.near", f"\t{n}_cam.far = ctx.camera.far",
              f"\t{n}_cam.cull_mask = 0xFFFFF & ~(1 << {SHAKE_LAYER})",
              f"\t{n}_sv.add_child({n}_cam)", f"\t{n}_cam.current = true",
              f"\t{n}_cam.global_transform = ctx.camera.global_transform",
              # 主相机:线性、无辉光 / 雾的环境 —— 全屏四边形输出的已是色调映射后的画面
              f"\tvar {n}_env := Environment.new()", f"\t{n}_env.background_mode = Environment.BG_COLOR",
              f"\t{n}_env.background_color = Color(0, 0, 0)", f"\t{n}_env.tonemap_mode = Environment.TONE_MAPPER_LINEAR",
              f"\t{n}_env.tonemap_exposure = 1.0", f"\t{n}_env.glow_enabled = false", f"\t{n}_env.fog_enabled = false",
              f"\t{n}_env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR",
              f"\t{n}_env.ambient_light_color = ctx.environment.ambient_light_color",
              f"\tctx.camera.environment = {n}_env",
              f"\tvar {n}_sh := Shader.new()", f"\t{n}_sh.code = {_gds(SS.shader_code(style))}",
              f"\tvar {n}_mat := ShaderMaterial.new()", f"\t{n}_mat.shader = {n}_sh", f"\t{n}_mat.render_priority = 127",
              f"\t{n}_mat.set_shader_parameter('scene_tex', {n}_sv.get_texture())",
              f"\tvar {n}_q := QuadMesh.new()", f"\t{n}_q.size = Vector2(1.0, 1.0)", f"\t{n}_q.material = {n}_mat",
              f"\tvar {n}_mi := MeshInstance3D.new()", f"\t{n}_mi.mesh = {n}_q", f"\t{n}_mi.layers = 1 << {SHAKE_LAYER}",
              f"\t{n}_mi.extra_cull_margin = 16384.0", f"\t{n}_mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF",
              f"\tctx.camera.add_child({n}_mi)", f"\t{n}_mi.position = Vector3(0.0, 0.0, -0.06)"]
        ent.update({"mat": f"{n}_mat", "sv_cam": f"{n}_cam"})
        ent["tr"] = "{" + ", ".join(f"'{k}': {_arr(v)}" for k, v in tracks.items()) + "}"
    if any(Lr["bloom"]):
        ent.update({"env": "ctx.environment", "bloom": _arr([STAGE_GLOW * (1.0 + b) for b in Lr["bloom"]])})
    if any(Lr["punch"]):
        ent["focal"] = _arr([SCREEN_BASE["focal"] * (1.0 + p) for p in Lr["punch"]])
    if Lr["shakes"]:
        sh = []
        for (w0, w1), amp, freq, rot in Lr["shakes"]:
            dur = (w1 - w0) / FPS
            sh.append(f"[{w0}, {w1}, {amp:.4f}, {freq:.4f}, {rot:.4f}, {min(0.05, dur / 3):.4f}, {min(0.1, dur / 2):.4f}]")
        ent["shakes"] = "[" + ", ".join(sh) + "]"
    if Lr["has_stops"]:
        ent["order"] = "PackedInt32Array([" + ", ".join(str(x) for x in Lr["order"]) + "])"
    fn = f"{n}_tick"
    F.append(TICK % {"fn": fn, "fps": FPS, "nf": N})
    ent["ticks"] = f"['{fn}']"
    entry = "{" + ", ".join(f"'{k}': {v}" for k, v in ent.items()) + "}"
    return Part(L, entry, F)


def _gds(s):
    import json
    return json.dumps(s, ensure_ascii=False)


# 逐帧钩子:查表下标 f = round(t·30)(t = core 的场景秒,已与 UE 成片同相;顿帧 / 慢动作时本钩子把 t 拨回,f 随之定住)。
# e.n = 输出帧号,只用来查 order(hold_frames 的源帧序)。
TICK = r'''func _scr_perlin(x: float, sd: int) -> float:
	var i := floori(x)
	var fx := x - float(i)
	var h0 := sin(float(i) * 127.1 + float(sd) * 311.7) * 43758.5453
	var h1 := sin(float(i + 1) * 127.1 + float(sd) * 311.7) * 43758.5453
	var g0 := (h0 - floorf(h0)) * 2.0 - 1.0
	var g1 := (h1 - floorf(h1)) * 2.0 - 1.0
	var u := fx * fx * fx * (fx * (fx * 6.0 - 15.0) + 10.0)
	return 2.0 * lerpf(g0 * fx, g1 * (fx - 1.0), u)


func %(fn)s(e: Dictionary, tt: float, delta: float) -> void:
	var n := int(e.n)
	var f := clampi(roundi(tt * %(fps)d.0), 0, %(nf)d - 1)
	if e.has('tr'):
		var mat := e.mat as ShaderMaterial
		var tr: Dictionary = e.tr
		for k in tr:
			var arr: PackedFloat32Array = tr[k]
			mat.set_shader_parameter(k, arr[f])
	if e.has('bloom'):
		var bl: PackedFloat32Array = e.bloom
		(e.env as Environment).glow_intensity = bl[f]
	var cam := e.cam as Camera3D
	if e.has('focal'):
		var fo: PackedFloat32Array = e.focal
		cam.fov = rad_to_deg(2.0 * atan(12.0 / fo[f]))
	var xf: Transform3D = e.base
	if e.has('shakes'):
		var ts := float(f) / %(fps)d.0
		for s in e.shakes:
			var w0 := int(s[0])
			var w1 := int(s[1])
			if f < w0 or f >= w1:
				continue
			var lt := ts - float(w0) / %(fps)d.0
			var dur := float(w1 - w0) / %(fps)d.0
			var bw := 1.0
			if float(s[5]) > 0.0:
				bw = minf(bw, lt / float(s[5]))
			if float(s[6]) > 0.0:
				bw = minf(bw, (dur - lt) / float(s[6]))
			bw = clampf(bw, 0.0, 1.0)
			var ph := lt * float(s[3])
			var amp := float(s[2]) / 100.0 * bw
			var rot := deg_to_rad(float(s[4])) * bw
			var off := Vector3(_scr_perlin(ph, 2) * amp, _scr_perlin(ph, 3) * amp * 0.6, -_scr_perlin(ph, 1) * amp)
			var b := Basis(Vector3.UP, -_scr_perlin(ph, 5) * rot) * Basis(Vector3.RIGHT, _scr_perlin(ph, 4) * rot) * Basis(Vector3.FORWARD, _scr_perlin(ph, 6) * rot * 0.3)
			xf = xf * Transform3D(b, off)
	cam.global_transform = xf
	if e.has('sv_cam'):
		var sc := e.sv_cam as Camera3D
		sc.global_transform = xf
		sc.fov = cam.fov
	# 顿帧 / 慢动作(HOLD_FRAMES 开时):下一输出帧用的源帧与本帧相同 → 把场景时钟拨回(所有模块都按 t 求值,画面同样定住)
	if e.has('order'):
		var od2: PackedInt32Array = e.order
		var cur := od2[mini(n, od2.size() - 1)]
		var nxt := od2[mini(n + 1, od2.size() - 1)]
		t += float(nxt - cur - 1) * delta
	e.n = n + 1
'''
