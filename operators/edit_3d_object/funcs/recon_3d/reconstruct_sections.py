"""Extract a new triangle surface from measured depth intervals (NumPy only)."""
from __future__ import annotations

import math


def reconstruct_sections(
    sections: dict,
    *,
    bounds=None,
    depth_quantization: float = 20.0,
    smoothing=(.75, .65, .55, -.38, .55, -.35, .38),
    max_voxels: int = 128_000_000,
    boundary_filter=None,
    return_intermediate: bool = False,
) -> dict:
    """Build an outward-wound mesh from ``axes`` and spans of (ray, near, far).

    Ray IDs are ``y * len(x) + x``; use the sampler's depth quantization.
    ``bounds`` gives inclusive axis ranges; crops are closed by default.
    ``boundary_filter`` masks quads by lower grid coordinates before smoothing.
    ``return_intermediate`` also returns the cropped field and axes.
    """
    import numpy as np

    axes = tuple(np.asarray(axis, dtype=float) for axis in sections["axes"])
    if len(axes) != 3 or any(
        a.ndim != 1 or len(a) < 2 or not np.isfinite(a).all() or (np.diff(a) <= 0).any()
        for a in axes
    ):
        raise ValueError("axes must contain three strictly increasing finite arrays")
    if not math.isfinite(depth_quantization) or depth_quantization <= 0:
        raise ValueError("depth_quantization must be positive and finite")
    spans = np.asarray(sections["spans"], dtype=float)
    if not (spans.ndim == 1 or (spans.ndim == 2 and spans.shape[1] == 3)) or spans.size % 3:
        raise ValueError("spans must be flat triples or have shape (N, 3)")
    pixels, near, far = spans.reshape(-1, 3).T
    if (not np.isfinite(spans).all() or (pixels != np.floor(pixels)).any()
            or (pixels < 0).any() or (pixels >= len(axes[0]) * len(axes[1])).any()
            or (near > far).any()):
        raise ValueError("invalid ray id or depth interval")
    columns = pixels.astype(np.intp) % len(axes[0])
    rows = pixels.astype(np.intp) // len(axes[0])
    if bounds is None:
        bounds = [(-np.inf, np.inf)] * 3
    bounds = np.asarray(bounds, dtype=float)
    if bounds.shape != (3, 2) or np.isnan(bounds).any() or (bounds[:, 0] > bounds[:, 1]).any():
        raise ValueError("bounds must contain three ordered (min, max) ranges")
    starts = [axis.searchsorted(low) for axis, (low, _) in zip(axes, bounds)]
    stops = [axis.searchsorted(high, side="right") for axis, (_, high) in zip(axes, bounds)]
    cropped = tuple(axis[start:stop] for axis, start, stop in zip(axes, starts, stops))
    shape = tuple(map(len, cropped))
    if min(shape) < 2:
        raise ValueError("crop must include at least two samples per axis")
    if math.prod(n + 2 for n in shape) > max_voxels:
        raise ValueError("voxel limit exceeded; narrow bounds or increase max_voxels")

    field = np.zeros(shape, dtype=bool)
    z0 = cropped[2].searchsorted(near / depth_quantization, side="right")
    z1 = cropped[2].searchsorted(far / depth_quantization, side="left")
    inside = (columns >= starts[0]) & (columns < stops[0]) & (rows >= starts[1]) & (rows < stops[1])
    for x, y, lo, hi in zip(columns[inside] - starts[0], rows[inside] - starts[1], z0[inside], z1[inside]):
        field[x, y, lo:hi] = True
    mesh = _surface(field, cropped, smoothing, boundary_filter)
    if return_intermediate:
        return {"mesh": mesh, "field": field, "axes": cropped}
    return mesh


def _surface(field, axes, smoothing, boundary_filter):
    import numpy as np

    gains = tuple(smoothing)
    if not np.isfinite(gains).all() or any(abs(gain) > 1 for gain in gains):
        raise ValueError("smoothing gains must be finite and within [-1, 1]")
    if not field.any():
        raise ValueError("no occupied voxels in the requested bounds")

    padded = np.pad(field, 1)
    axes = [np.r_[2*a[0]-a[1], a, 2*a[-1]-a[-2]] for a in axes]
    basis = np.eye(3, dtype=np.intp)
    cells, centers, orders = [], [], []
    for axis in range(3):
        first, last = basis[(axis+1) % 3], basis[(axis+2) % 3]
        for sign in (-1, 1):
            boundary = (slice(1, -1),) * 3
            neighbor = list(boundary)
            neighbor[axis] = slice(2, None) if sign > 0 else slice(None, -2)
            start = np.argwhere(field & ~padded[tuple(neighbor)]) + 1
            if sign < 0:
                start -= basis[axis]
            center = np.column_stack([a[start[:, dim]] for dim, a in enumerate(axes)])
            if boundary_filter is not None:
                keep = np.asarray(boundary_filter(center), dtype=bool)
                if keep.shape != (len(start),):
                    raise ValueError("boundary_filter must return one boolean per quad")
                start, center = start[keep], center[keep]
            center[:, axis] = (center[:, axis] + axes[axis][start[:, axis] + 1]) / 2
            corners = np.stack([start, start-first, start-first-last, start-last], axis=1)
            cells.append(np.ravel_multi_index(corners.transpose(2, 0, 1), padded.shape))
            centers.append(center)
            orders.append((0, 1, 2, 0, 2, 3) if sign > 0 else (0, 2, 1, 0, 3, 2))

    if not any(len(group) for group in cells):
        raise ValueError("boundary_filter removed every surface quad")
    _, ids = np.unique(np.concatenate(cells).ravel(), return_inverse=True)
    corners = ids.reshape(-1, 4)
    groups = np.split(corners, np.cumsum([len(group) for group in cells[:-1]]))
    faces = np.concatenate([group[:, order].reshape(-1, 3) for group, order in zip(groups, orders)])
    counts = np.bincount(ids)
    vertices = np.column_stack([
        np.bincount(ids, np.repeat(axis, 4)) / counts for axis in np.concatenate(centers).T
    ])
    flat = faces.ravel()
    neighbors = np.roll(faces, -1, axis=1).ravel()
    valence = np.bincount(flat)
    for gain in gains:
        average = np.column_stack([
            np.bincount(flat, vertices[neighbors, dim]) / valence for dim in range(3)
        ])
        vertices += gain * (average - vertices)
    return {"vertices": vertices, "faces": faces}
