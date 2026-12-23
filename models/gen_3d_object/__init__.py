"""
models/gen_3d_object/

Single-asset 3D generation backends. All of them satisfy the same slot in
`operators/gen_3d_object/operator.py`:

    infer_and_save(image, output_path, seed, decimation_target, texture_size) -> str

| class          | file                 | kind                        |
|----------------|----------------------|-----------------------------|
| `Trellis2Model`| `trellis_2_model.py` | local weights, GPU          |
| `RodinModel`   | `rodin_model.py`     | cloud API (Hyper3D)         |
| `TripoModel`   | `tripo_model.py`     | cloud API (Tripo3D)         |
| `MeshyModel`   | `meshy_model.py`     | cloud API (Meshy)           |
| `Hunyuan3DModel` | `hunyuan3d_model.py` | cloud API (Tencent TokenHub) |
| `Hi3DModel`     | `hi3d_model.py`      | cloud API (Tencent TokenHub) |

The cloud wrappers import nothing heavier than the stdlib at module level, so
importing this package stays cheap. `Trellis2Model` is resolved lazily because
importing it manipulates `sys.path` for the vendored TRELLIS.2 tree.
"""
from __future__ import annotations

from typing import Any

from .hi3d_model import Hi3DModel
from .hunyuan3d_model import Hunyuan3DModel
from .meshy_model import MeshyModel
from .rodin_model import RodinModel
from .tripo_model import TripoModel

__all__ = ["Hi3DModel", "Hunyuan3DModel", "MeshyModel", "RodinModel", "TripoModel", "Trellis2Model"]


def __getattr__(name: str) -> Any:
    """Lazy re-export of the local-weight backend (PEP 562)."""
    if name == "Trellis2Model":
        from .trellis_2_model import Trellis2Model
        return Trellis2Model
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
