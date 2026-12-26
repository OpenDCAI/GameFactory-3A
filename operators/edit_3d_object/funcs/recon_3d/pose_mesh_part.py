"""Place a rigid local mesh part under a caller-provided animated anchor."""
from __future__ import annotations

from ._mesh import _geometry


def pose_mesh_part(part: dict, anchor_transform, *, local_transform=None) -> dict:
    """Pose a rigid part with ``anchor_transform @ local_transform``.

    Use rigid 4x4 column-vector transforms; omitted local means identity.
    Vertices, normals and tangents follow the pose; other fields stay unchanged.
    """
    import numpy as np

    vertices, _ = _geometry(part, "part")
    transform = _rigid_matrix(anchor_transform, "anchor_transform")
    if local_transform is not None:
        transform = transform @ _rigid_matrix(local_transform, "local_transform")
    rotation = transform[:3, :3]
    with np.errstate(over="ignore", invalid="ignore"):
        posed = vertices @ rotation.T + transform[:3, 3]
    if not np.isfinite(posed).all():
        raise ValueError("pose produced non-finite vertices")
    result = {**part, "vertices": posed}
    for key, width in (("normals", 3), ("tangents", 4)):
        if key in part:
            vectors = np.asarray(part[key], dtype=float)
            if vectors.shape != (len(vertices), width) or not np.isfinite(vectors).all():
                raise ValueError(f"{key} must be finite with shape (N, {width})")
            rotated = vectors.copy()
            rotated[:, :3] = vectors[:, :3] @ rotation.T
            result[key] = rotated
    return result


def _rigid_matrix(values, label):
    import numpy as np

    matrix = np.asarray(values, dtype=float)
    if (matrix.shape != (4, 4) or not np.isfinite(matrix).all()
            or not np.allclose(matrix[3], [0, 0, 0, 1], rtol=0, atol=1e-7)):
        raise ValueError(f"{label} must be a finite affine 4x4 matrix")
    rotation = matrix[:3, :3]
    if (np.max(abs(rotation)) > 1.000001
            or not np.allclose(rotation.T @ rotation, np.eye(3), rtol=0, atol=1e-6)
            or np.linalg.det(rotation) <= 0):
        raise ValueError(f"{label} must be a proper rigid transform")
    return matrix
