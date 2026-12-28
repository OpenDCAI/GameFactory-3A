"""Sample a triangle mesh into depth intervals along +Z, without file I/O."""
from __future__ import annotations

import math


def sample_sections(vertices, faces, axes, *, depth_quantization: float = 20.0,
                    max_hits: int = 10_000_000, return_intermediate: bool = False) -> dict:
    """Sample depth ``spans`` on strictly increasing x/y/z ``axes``.

    Match mesh units and reuse ``depth_quantization`` (ticks per unit) when
    rebuilding. Offset x/y samples from repeated edge alignments. Odd-hit
    rays are skipped; this does not repair open meshes or union solids.
    """
    import numpy as np

    axes = tuple(np.asarray(axis, dtype=float) for axis in axes)
    if len(axes) != 3 or any(
        a.ndim != 1 or len(a) < 2 or not np.isfinite(a).all() or (np.diff(a) <= 0).any() for a in axes
    ):
        raise ValueError("axes must contain three strictly increasing finite arrays")
    p, f = np.asarray(vertices, dtype=float), np.asarray(faces)
    if p.ndim != 2 or p.shape[1] != 3 or not np.isfinite(p).all():
        raise ValueError("vertices must be finite with shape (N, 3)")
    if (f.ndim != 2 or f.shape[1] != 3 or not np.issubdtype(f.dtype, np.integer)
            or (f < 0).any() or (f >= len(p)).any()):
        raise ValueError("faces must be valid integer triples")
    if not math.isfinite(depth_quantization) or depth_quantization <= 0 or max_hits < 1:
        raise ValueError("depth_quantization and max_hits must be positive")

    x, y, _ = axes
    tris = p[f]
    a, b, c = tris.transpose(1, 0, 2)
    det = (b[:, 0]-a[:, 0])*(c[:, 1]-a[:, 1]) - (b[:, 1]-a[:, 1])*(c[:, 0]-a[:, 0])
    flip = det < 0
    b, c = np.where(flip[:, None], c, b), np.where(flip[:, None], b, c)
    lo, hi = tris.min(axis=1), tris.max(axis=1)
    left, right = x.searchsorted(lo[:, 0]), x.searchsorted(hi[:, 0], side="right")
    bottom, top = y.searchsorted(lo[:, 1]), y.searchsorted(hi[:, 1], side="right")
    area = (right-left)*(top-bottom)
    area[abs(det) < 1e-11] = 0
    if (area > max_hits).any():
        raise ValueError("single triangle candidate limit exceeded; narrow the axes or increase max_hits")
    valid_ids = np.flatnonzero(area)
    stops = np.cumsum(area[valid_ids])
    rays, depths = [], []
    count = 0
    start = 0
    while start < len(valid_ids):
        base = stops[start] - area[valid_ids[start]]
        end = stops.searchsorted(base + min(max_hits, 500_000), side="right")
        end = max(start+1, end)
        group = valid_ids[start:end]
        sizes = area[group]
        ids = np.repeat(group, sizes)
        offsets = np.arange(len(ids)) - np.repeat(sizes.cumsum()-sizes, sizes)
        col = left[ids] + offsets % (right-left)[ids]
        row = bottom[ids] + offsets // (right-left)[ids]
        px, py = x[col], y[row]
        aa, bb, cc = a[ids], b[ids], c[ids]
        ab, bc, ca = (_edge(start, stop, px, py) for start, stop in ((aa, bb), (bb, cc), (cc, aa)))
        inside = ab[1] & bc[1] & ca[1]
        if inside.any():
            count += np.count_nonzero(inside)
            if count > max_hits:
                raise ValueError("ray-hit limit exceeded; narrow the axes or increase max_hits")
            z = (bc[0]*aa[:, 2] + ca[0]*bb[:, 2] + ab[0]*cc[:, 2]) / abs(det[ids])
            rays.append((row*len(x)+col)[inside])
            depths.append(z[inside])
        start = end

    spans = np.empty((0, 3), dtype=np.int64)
    odd_rays = 0
    if rays:
        ray, depth = np.concatenate(rays), np.concatenate(depths)
        counts = np.bincount(ray)
        odd_rays = int(np.count_nonzero(counts % 2))
        order = np.lexsort((depth, ray))
        order = order[counts[ray[order]] % 2 == 0]
        quantized = np.rint(depth[order].reshape(-1, 2)*depth_quantization)
        if not np.isfinite(quantized).all() or (abs(quantized) >= 2.0**63).any():
            raise ValueError("quantized depths exceed the integer range")
        nonempty = quantized[:, 0] < quantized[:, 1]
        spans = np.column_stack((ray[order][::2], quantized.astype(np.int64)))[nonempty]
    sections = {"axes": axes, "spans": spans}
    return {"sections": sections, "odd_rays": odd_rays} if return_intermediate else sections


def _edge(a, b, x, y):
    dx, dy = b[:, 0]-a[:, 0], b[:, 1]-a[:, 1]
    value = dx*(y-a[:, 1]) - dy*(x-a[:, 0])
    include = (dy > 0) | ((dy == 0) & (dx < 0))
    return value, (value > 0) | ((value == 0) & include)
