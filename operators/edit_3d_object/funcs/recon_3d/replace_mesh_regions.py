"""Compose aligned replacement patches without binding or animating them."""
from __future__ import annotations

from ._mesh import _geometry


def replace_mesh_regions(mesh: dict, cut_mask, patches: dict) -> dict:
    """Return a trimmed ``body``, named ``patches`` and ``cut_mask``.

    Patches must share the body's frame and units; seams are not welded.
    True removes the corresponding face and its attributes; an all-False mask
    only adds patches. Vertex and patch buffers are shared with the inputs.
    """
    import numpy as np

    _, faces = _geometry(mesh, "source")
    cut = np.asarray(cut_mask)
    if cut.shape != (len(faces),) or cut.dtype != np.dtype(bool):
        raise ValueError("cut_mask must contain one boolean per source face")
    if not patches:
        raise ValueError("provide at least one replacement patch")
    for name, patch in patches.items():
        _, patch_faces = _geometry(patch, f"patch {name!r}")
        if not len(patch_faces):
            raise ValueError(f"patch {name!r} has no faces")

    keep = ~cut
    body = {**mesh, "faces": faces[keep]}
    if "face_attributes" in mesh:
        body["face_attributes"] = {}
        for name, data in mesh["face_attributes"].items():
            data = np.asarray(data)
            if not data.ndim or len(data) != len(faces):
                raise ValueError(f"face attribute {name!r} must have one entry per source face")
            body["face_attributes"][name] = data[keep]
    return {"body": body, "patches": dict(patches), "cut_mask": cut.copy()}
