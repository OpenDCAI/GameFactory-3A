# -*- coding: utf-8 -*-
"""hold_frames.py —— 顿帧(hit_stop)/ 慢动作(slow_mo)在出片阶段落地。

用法:python hold_frames.py <png_dir> <compile_report.json> [--frames 90]
读编译报告 REPORT["screen"][*]:
  hit_stop = [k, H]        第 k 帧停 H 帧(k 再重复 H-1 次);
  slow_mo  = [k0, k1, rate] [k0, k1) 每帧重复 round(1/rate) 次(0.5 → 2 倍慢,0.25 → 4 倍慢)。
重排 png 序列(%04d.png),后面顺延,截到 --frames 帧。没有这两项的树原样不动。
为什么不在引擎里做:MRQ 5.7 认到 Sequencer 时间膨胀轨("Time Dilation was used")但不多渲帧,连渲模式还只出了 12 帧;
画面上"所有东西连镜头抖动一起定住 / 变慢"和复制帧完全一样,所以放到这里做,结果确定(慢动作是整数倍复制,没有插帧)。
"""
import argparse, json, os, re, sys


def plan(n, stops, slows, total):
    reps = [1] * n
    for k, h in stops:
        if 0 <= k < n:
            reps[k] = max(reps[k], h)
    for k0, k1, rate in slows:
        r = max(1, int(round(1.0 / max(rate, 0.05))))
        for f in range(max(0, k0), min(n, k1)):
            reps[f] = max(reps[f], r)
    order = []
    for f in range(n):
        order += [f] * reps[f]
        if len(order) >= total:
            break
    return order[:total]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("png_dir"); ap.add_argument("report"); ap.add_argument("--frames", type=int, default=90)
    a = ap.parse_args()
    if not os.path.exists(a.report):
        print(f"[hold_frames] 没有报告 {a.report},跳过"); return 0
    rep = json.load(open(a.report, encoding="utf-8"))
    stops, slows = [], []
    for r in rep.get("screen") or []:
        hs = r.get("hit_stop")
        if isinstance(hs, list) and len(hs) == 2:
            stops.append((int(hs[0]), max(2, int(hs[1]))))
        sm = r.get("slow_mo")
        if isinstance(sm, list) and len(sm) == 3:
            slows.append((int(sm[0]), int(sm[1]), float(sm[2])))
    if not stops and not slows:
        return 0
    files = sorted(f for f in os.listdir(a.png_dir) if re.fullmatch(r"\d{4}\.png", f))
    if not files:
        print("[hold_frames] 没有帧"); return 0
    order = plan(len(files), stops, slows, a.frames)
    tmp = []
    for i, src_i in enumerate(order):
        src = os.path.join(a.png_dir, files[src_i]); dst = os.path.join(a.png_dir, f"hold_{i:04d}.png")
        if order.count(src_i) > 1 or src_i != i:
            data = open(src, "rb").read(); open(dst, "wb").write(data)
        else:
            os.rename(src, dst)
        tmp.append(dst)
    for f in files:                                   # 没用到的原帧(被截掉的尾巴)删掉
        p = os.path.join(a.png_dir, f)
        if os.path.exists(p):
            os.remove(p)
    for i, t in enumerate(tmp):
        os.rename(t, os.path.join(a.png_dir, f"{i:04d}.png"))
    print(f"[hold_frames] {os.path.basename(a.report)}: stops={stops} slows={slows} {len(files)} 帧 → {len(tmp)} 帧")
    return 0


if __name__ == "__main__":
    sys.exit(main())
