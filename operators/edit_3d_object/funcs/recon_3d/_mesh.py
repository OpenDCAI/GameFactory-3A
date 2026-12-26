"""Shared validation for array-backed triangle meshes."""
from __future__ import annotations


def _geometry(mesh, label):
    import numpy as np

    points = np.asarray(mesh["vertices"], dtype=float)
    faces = np.asarray(mesh["faces"])
    if points.ndim != 2 or points.shape[1] != 3 or not len(points) or not np.isfinite(points).all():
        raise ValueError(f"{label} vertices must be finite with shape (N, 3)")
    if (faces.ndim != 2 or faces.shape[1] != 3 or not np.issubdtype(faces.dtype, np.integer)
            or (faces < 0).any() or (faces >= len(points)).any()):
        raise ValueError(f"{label} faces must be valid integer triples")
    return points, faces
