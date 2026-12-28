"""Apply a local morph or procedural displacement to existing mesh vertices."""
from __future__ import annotations

from ._mesh import _geometry


def deform_mesh(mesh: dict, offsets, *, weight: float = 1.0, mask=None) -> dict:
    """Apply per-vertex offsets to the rest mesh without changing topology.

    Use mesh-space deltas, a finite ``weight`` and an optional [0, 1] mask.
    Recompute normals and tangents after displacement.
    """
    import numpy as np

    vertices, _ = _geometry(mesh, "source")
    delta = np.asarray(offsets, dtype=float)
    if delta.shape != vertices.shape or not np.isfinite(delta).all():
        raise ValueError("offsets must be finite with one 3D vector per vertex")
    if not np.isscalar(weight) or not np.isfinite(weight):
        raise ValueError("weight must be a finite scalar")
    if mask is not None:
        mask = np.asarray(mask, dtype=float)
        if (mask.shape != (len(vertices),) or not np.isfinite(mask).all()
                or ((mask < 0) | (mask > 1)).any()):
            raise ValueError("mask must contain one value in [0, 1] per vertex")
        delta = delta * mask[:, None]
    with np.errstate(over="ignore", invalid="ignore"):
        posed = vertices + float(weight) * delta
    if not np.isfinite(posed).all():
        raise ValueError("deformation produced non-finite vertices")
    result = {**mesh, "vertices": posed}
    if not np.array_equal(posed, vertices):
        result.pop("normals", None)
        result.pop("tangents", None)
    return result
