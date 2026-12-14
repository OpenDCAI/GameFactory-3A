# -*- coding: utf-8 -*-
"""Hit-stop and slow motion, applied to the rendered frames.

    python hold_frames.py <png_dir> <compile_report.json> [--frames 90]

Repeats frames as the screen entries of the compile report ask (hit_stop = [k, H], slow_mo = [k0, k1, rate]),
shifts the rest and cuts the sequence to --frames.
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
    for f in files:
        p = os.path.join(a.png_dir, f)
        if os.path.exists(p):
            os.remove(p)
    for i, t in enumerate(tmp):
        os.rename(t, os.path.join(a.png_dir, f"{i:04d}.png"))
    print(f"[hold_frames] {os.path.basename(a.report)}: stops={stops} slows={slows} {len(files)} 帧 → {len(tmp)} 帧")
    return 0


if __name__ == "__main__":
    sys.exit(main())
