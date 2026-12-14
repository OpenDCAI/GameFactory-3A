# -*- coding: utf-8 -*-
"""draw: textures. A tree can carry a few lines of numpy that draw a mask texture.

In the tree (valid schema 4.3):
  an element's assets get {"kind": "texture", "ref": "draw:<name>", "meta": {"draw": "<python code>", "size": 512}}
  and a texture parameter refers to it: carriers[].appearance.techniques[].params.texture = "draw:<name>"
  (noise_mask / dissolve / uv_scroll ...), or custom_material.mask / custom_material.textures.
The code gets np, size, x / y (a -1..1 grid, y up), r / theta (polar), fbm(x, y, octaves=4, seed=0, scale=4.0) and
smoothstep(a, b, v), and assigns img: a (size, size) array of 0..1 floats (or 0..255 integers). The grey value is the
mask (white = there); the colour still comes from the material.
Each texture runs in a process of its own (python -I) with a 20 s limit. This is not a sandbox: the code runs with
the rights of the current user, so only render trees you trust. A texture that fails falls back to bank:noise_tile
and the reason is returned.
run_trees.py --preset extended calls prepare(tree, out_dir) before translating: it draws the PNG files and replaces
every draw:<name> in the tree with the absolute path of its PNG. Same code as the UE executor's agent_draw.py.
"""
import json
import os
import subprocess
import sys

RUNNER = r'''
import json, sys, math
import numpy as np
size = int(sys.argv[2])
_g = np.linspace(-1.0, 1.0, size)
x, y = np.meshgrid(_g, -_g)
r = np.sqrt(x * x + y * y)
theta = np.arctan2(y, x)
def smoothstep(a, b, v):
    t = np.clip((v - a) / (b - a + 1e-9), 0.0, 1.0)
    return t * t * (3 - 2 * t)
def _vnoise(px, py, seed):
    ix, iy = np.floor(px).astype(np.int64), np.floor(py).astype(np.int64)
    fx, fy = px - ix, py - iy
    def h(a, b):
        v = (a * 374761393 + b * 668265263 + seed * 2147483647) & 0xFFFFFFFF
        v = (v ^ (v >> 13)) * 1274126177 & 0xFFFFFFFF
        return (v & 0xFFFF) / 65535.0
    u, w = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    return (h(ix, iy) * (1 - u) + h(ix + 1, iy) * u) * (1 - w) + (h(ix, iy + 1) * (1 - u) + h(ix + 1, iy + 1) * u) * w
def fbm(px, py, octaves=4, seed=0, scale=4.0):
    out, amp, f, tot = 0.0, 0.5, scale, 0.0
    for o in range(int(octaves)):
        out = out + amp * _vnoise(px * f, py * f, seed + o)
        tot += amp; amp *= 0.5; f *= 2.0
    return out / tot
img = None
exec(open(sys.argv[1], encoding="utf-8").read())
_raw = np.asarray(img)
_is_int = np.issubdtype(_raw.dtype, np.integer)
a = _raw.astype(np.float64)
if a.ndim == 3:
    a = a[..., -1] if a.shape[-1] == 4 else a.mean(axis=-1)
if a.shape != (size, size):
    raise SystemExit(f"img 形状 {a.shape},应为 ({size}, {size})")
if _is_int:
    a = a / 255.0
a = np.clip(np.nan_to_num(a), 0.0, 1.0)
from PIL import Image
Image.fromarray((a * 255).astype(np.uint8), "L").save(sys.argv[3])
print(json.dumps({"mean": float(a.mean()), "max": float(a.max())}))
'''


def _draw_assets(tree):
    for e in tree.get("elements") or []:
        for a in e.get("assets") or []:
            ref = a.get("ref") or ""
            if a.get("kind") == "texture" and ref.startswith("draw:") and isinstance((a.get("meta") or {}).get("draw"), str):
                yield e.get("id"), ref[5:], a["meta"]


def _walk_replace(o, mapping):
    if isinstance(o, dict):
        return {k: _walk_replace(v, mapping) for k, v in o.items()}
    if isinstance(o, list):
        return [_walk_replace(v, mapping) for v in o]
    if isinstance(o, str) and o.startswith("draw:"):
        return mapping.get(o[5:], "bank:noise_tile")
    return o


def prepare(tree, out_dir, timeout=20, python=None):
    draws = list(_draw_assets(tree))
    uses = json.dumps(tree, ensure_ascii=False).count('"draw:')
    if not draws and not uses:
        return tree, [], []
    os.makedirs(out_dir, exist_ok=True)
    runner = os.path.join(out_dir, "_draw_runner.py")
    open(runner, "w", encoding="utf-8").write(RUNNER)
    mapping, notes, errors = {}, [], []
    for eid, name, meta in draws:
        if name in mapping:
            continue
        size = int(min(max(int(meta.get("size", 512) or 512), 64), 1024))
        code_p = os.path.join(out_dir, f"{name}.py")
        png = os.path.join(out_dir, f"{name}.png")
        open(code_p, "w", encoding="utf-8").write(meta["draw"])
        try:
            p = subprocess.run([python or sys.executable, "-I", "-X", "utf8", runner, code_p, str(size), png], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=out_dir)
            ok = p.returncode == 0 and os.path.exists(png)
            err = "" if ok else ((p.stderr or "").strip().splitlines() or ["?"])[-1][:300]
        except subprocess.TimeoutExpired:
            ok, err = False, f"超过 {timeout} 秒"
        if ok:
            mapping[name] = os.path.abspath(png).replace("\\", "/")
            notes.append(f"{eid}: 自定义贴图 draw:{name} → {size}x{size}")
        else:
            errors.append(f"自定义贴图 draw:{name}(元素 {eid})画失败,已退回 bank:noise_tile:{err}")
    missing = sorted({s[5:] for s in _strings(tree) if s.startswith("draw:")} - set(mapping) - {n for _, n, _ in draws})
    for m in missing:
        errors.append(f"引用了 draw:{m},但没有元素在 assets 里给出它的 meta.draw 代码,已退回 bank:noise_tile")
    return _walk_replace(tree, mapping), notes, errors


def _strings(o):
    if isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from _strings(v)
    elif isinstance(o, str):
        yield o
