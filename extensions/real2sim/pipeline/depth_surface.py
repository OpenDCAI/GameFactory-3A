"""Pure conversion from depth/pixel intrinsics to a Three.js visible-surface mesh."""


def depth_to_mesh(depth, intrinsics, stride=2, max_depth_ratio=1.12):
    import numpy as np

    if depth.ndim != 2 or intrinsics.shape != (3, 3):
        raise ValueError("depth/intrinsics shape")
    if stride < 1 or max_depth_ratio <= 1:
        raise ValueError("invalid sampling")
    h, w = depth.shape
    ys = np.arange(0, h, stride)
    xs = np.arange(0, w, stride)
    u, v = np.meshgrid(xs, ys)
    rays = np.stack([u, v, np.ones_like(u)], -1) @ np.linalg.inv(intrinsics).T
    z = depth[np.ix_(ys, xs)]
    vertices = rays * z[..., None]
    valid = np.isfinite(vertices).all(-1) & (z > 0)
    mh, mw = z.shape
    faces = []
    for j in range(mh - 1):
        for i in range(mw - 1):
            k = j * mw + i
            for ids in [(k, k + mw, k + 1), (k + 1, k + mw, k + mw + 1)]:
                if valid.ravel()[list(ids)].all():
                    zz = z.ravel()[list(ids)]
                    if zz.max() / zz.min() <= max_depth_ratio:
                        faces.append(ids)
    vertices[..., 1:] *= -1
    return (
        np.nan_to_num(vertices).reshape(-1, 3),
        np.asarray(faces, dtype=np.int64).reshape(-1, 3),
        np.stack([u / max(w - 1, 1), 1 - v / max(h - 1, 1)], -1).reshape(-1, 2),
    )
