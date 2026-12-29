"""Evaluate linear blend skinning on an already bound mesh."""
from __future__ import annotations

from ._mesh import _geometry


def skin_mesh(mesh: dict, joint_matrices) -> dict:
    """Pose a rest mesh using existing indices, weights and joint matrices.

    Nonnegative weights must sum to 1 per vertex. Use 4x4 column-vector joint
    matrices with inverse bind folded in. Recompute normals/tangents if moved.
    """
    import numpy as np

    vertices, _ = _geometry(mesh, "source")
    matrices = np.asarray(joint_matrices, dtype=float)
    indices = np.asarray(mesh["skin_indices"])
    weights = np.asarray(mesh["skin_weights"], dtype=float)
    if (matrices.ndim != 3 or matrices.shape[1:] != (4, 4) or not len(matrices)
            or not np.isfinite(matrices).all()
            or not np.allclose(matrices[:, 3], [0, 0, 0, 1], rtol=0, atol=1e-7)):
        raise ValueError("joint_matrices must be finite affine 4x4 matrices")
    if (indices.ndim != 2 or len(indices) != len(vertices) or indices.shape[1] == 0
            or not np.issubdtype(indices.dtype, np.integer)
            or (indices < 0).any() or (indices >= len(matrices)).any()):
        raise ValueError("skin_indices must be valid joint indices with shape (N, K)")
    if (weights.shape != indices.shape or not np.isfinite(weights).all() or (weights < 0).any()
            or not np.allclose(weights.sum(axis=1), 1, rtol=0, atol=1e-5)):
        raise ValueError("skin_weights must match indices and sum to 1 per vertex")

    posed = np.zeros_like(vertices)
    with np.errstate(over="ignore", invalid="ignore"):
        for slot in range(indices.shape[1]):
            active = weights[:, slot] > 0
            transform = matrices[indices[active, slot], :3]
            moved = np.einsum("nij,nj->ni", transform[:, :, :3], vertices[active]) + transform[:, :, 3]
            posed[active] += weights[active, slot, None]*moved
    if not np.isfinite(posed).all():
        raise ValueError("skinning produced non-finite vertices")
    result = {**mesh, "vertices": posed}
    if not np.array_equal(posed, vertices):
        result.pop("normals", None)
        result.pop("tangents", None)
    return result
