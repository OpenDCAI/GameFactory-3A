"""Unified operator for rigging, text-to-motion and motion retargeting."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


TASK_KIND = "motion"
# Coincident-vertex merge for vibe meshes (UV / normal seams), relative to the bounding-box scale; the reference
# framework welds the same way before skinning so graph smoothing and gating see one surface per scene node.
MESH_WELD_TOLERANCE_RATIO = 1e-5
SUPPORTED_TASK_TYPES = {"vibe", "retarget"}

#: Artifact key -> filename, one directory per task.
_PER_GAME_NAMES = {
    "rig_path": "rig.txt",
    "skeleton_path": "skeleton.txt",
    "mesh_obj_path": "mesh.obj",
    "motion_bvh_path": "motion.bvh",
    "raw_motion_bvh_path": "motion_raw.bvh",
    "ik_motion_bvh_path": "motion_ik.bvh",
    "joints_npy_path": "joints.npy",
    "preview_mp4_path": "preview.mp4",
    "retargeted_fbx_path": "retargeted.fbx",
    "anim_only_fbx_path": "animation.fbx",
    "mapping_path": "mapping.json",
    "retarget_info_path": "retarget_info.json",
    "animated_glb_path": "animated.glb",
    "rig_report_path": "rig_report.json",
    "skin_report_path": "skin_report.json",
    "vibe_report_path": "vibe_report.json",
}

#: The same artifacts under the flat layout, where one directory holds several
#: tasks and the filename carries the task id.
_LEGACY_SUFFIXES = {
    "rig_path": "_rig.txt",
    "skeleton_path": "_skeleton.txt",
    "mesh_obj_path": "_mesh.obj",
    "motion_bvh_path": "_motion.bvh",
    "raw_motion_bvh_path": "_motion_raw.bvh",
    "ik_motion_bvh_path": "_motion_ik.bvh",
    "joints_npy_path": "_joints.npy",
    "preview_mp4_path": "_preview.mp4",
    "retargeted_fbx_path": ".fbx",
    "anim_only_fbx_path": "_anim_only.fbx",
    "mapping_path": "_mapping.json",
    "retarget_info_path": "_retarget_info.json",
    "animated_glb_path": "_animated.glb",
    "rig_report_path": "_rig_report.json",
    "skin_report_path": "_skin_report.json",
    "vibe_report_path": "_vibe_report.json",
}


class GenMotionOperator:
    """Run rigging, motion generation and retargeting tasks."""

    def __init__(
        self,
        bpy_python: str | None = None,
        output_dir: Optional[str] = None,
        run_id: str = "default",
        default_game_id: Optional[str] = None,
        *,
        device: str = "cpu",
        verbose: bool = False,
        retarget_fn: Callable[..., dict] | None = None,
    ):
        self.bpy_python = str(bpy_python) if bpy_python else None
        self.run_id = run_id
        self.default_game_id = default_game_id
        self.device = str(device)
        self.verbose = bool(verbose)
        self.retarget_fn = retarget_fn
        self.output_dir = Path(output_dir) if output_dir else None
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_outputs(
        self,
        inp: dict,
        task_id: str,
    ) -> tuple[str, Path, dict[str, Path]]:
        if self.output_dir is not None:
            root = self.output_dir
            outputs = {
                key: root / f"{task_id}{suffix}"
                for key, suffix in _LEGACY_SUFFIXES.items()
            }
            return "", root, outputs

        from pipeline.common import paths

        game_id = paths.infer_game_id(inp, fallback=self.default_game_id)
        root = paths.task_output_dir(
            game_id,
            TASK_KIND,
            task_id,
            run_id=self.run_id,
        )
        outputs = {
            key: root / filename
            for key, filename in _PER_GAME_NAMES.items()
        }
        return game_id, root, outputs

    @staticmethod
    def _required_path(inp: dict, key: str, *aliases: str) -> Path:
        keys = (key, *aliases)
        value = next((inp[name] for name in keys if inp.get(name)), None)
        if not value:
            raise ValueError(
                f"Motion task requires {key!r}."
                + (f" (or {', '.join(map(repr, aliases))})" if aliases else "")
            )
        from pipeline.common import paths

        path = paths.resolve_input_path(value)
        if not path.is_file() or path.stat().st_size == 0:
            raise FileNotFoundError(f"{key} is missing or empty: {path}")
        return path

    def _target_mesh(self, inp: dict) -> Path:
        """
        The character mesh, whatever the task called it.

        ``target_glb_path`` predates OBJ support and is still what most task
        files say, so both names resolve here and the extension check is what
        actually decides whether the file is usable.
        """
        from .funcs.retarget_motion import normalise_mesh_ext

        mesh = self._required_path(inp, "target_mesh_path", "target_glb_path")
        normalise_mesh_ext(mesh.suffix)
        return mesh

    def _source_motion(self, inp: dict, outputs: dict[str, Path]) -> Path:
        """
        The clip to retarget, from disk or from an external library.

        A task either points at a file it already has (``source_motion_path``)
        or names a library to take one from (``motion_source`` with a path,
        URL or archive member). The second form exists because generated
        motion runs out of range long before a game does — see
        ``funcs.fetch_motion``.
        """
        if inp.get("motion_source"):
            from .funcs.fetch_motion import fetch_motion

            fetched = fetch_motion(
                source=str(inp["motion_source"]),
                path=inp.get("source_motion_path"),
                url=inp.get("source_motion_url"),
                member=inp.get("source_motion_member"),
                dest_dir=str(outputs["retargeted_fbx_path"].parent),
            )
            return Path(fetched["motion_path"])
        return self._required_path(inp, "source_motion_path")

    @staticmethod
    def _resolve_mapping(inp: dict) -> Path | None:
        """Return an explicit ``mapping_path``, or ``None`` to auto-derive."""
        mapping_value = inp.get("mapping_path")
        if not mapping_value:
            return None
        from pipeline.common import paths
        from .funcs.retarget_utils.validate_mapping import (
            load_and_validate_mapping,
        )

        mapping_path = paths.resolve_input_path(mapping_value)
        load_and_validate_mapping(mapping_path)
        return mapping_path

    def _retarget(
        self,
        source_motion: Path,
        target_mesh: Path,
        target_rig: Path,
        outputs: dict[str, Path],
        inp: dict,
        *,
        fps: int,
    ) -> dict[str, Any]:
        from .funcs.retarget_motion import (
            normalise_mesh_ext,
            normalise_source_ext,
        )

        normalise_source_ext(source_motion.suffix)
        normalise_mesh_ext(target_mesh.suffix)

        mapping_path = self._resolve_mapping(inp)

        if fps <= 0:
            raise ValueError(f"fps must be positive, got {fps}")
        global_scale = float(inp.get("global_scale", 1.0))
        if global_scale <= 0:
            raise ValueError(
                f"global_scale must be positive, got {global_scale}"
            )
        root_scale_value = inp.get("root_scale")
        root_scale = (
            None if root_scale_value is None else float(root_scale_value)
        )
        max_delta_deg = float(inp.get("max_delta_deg", 0.0))
        if max_delta_deg < 0:
            raise ValueError(
                f"max_delta_deg must be non-negative, got {max_delta_deg}"
            )
        export_anim_only = bool(inp.get("export_anim_only", True))
        retarget_fn = self.retarget_fn
        if retarget_fn is None:
            if not self.bpy_python:
                raise RuntimeError(
                    "Motion retargeting requires a bpy Python executable. "
                    "Pass bpy_python to GenMotionOperator or use --bpy-python."
                )
            from .funcs.retarget_motion import retarget_motion

            retarget_fn = retarget_motion

        return retarget_fn(
            bpy_python=self.bpy_python or "",
            source_motion_path=str(source_motion),
            target_mesh_path=str(target_mesh),
            target_rig_path=str(target_rig),
            output_path=str(outputs["retargeted_fbx_path"]),
            anim_only_output_path=str(outputs["anim_only_fbx_path"]),
            mapping_path=str(mapping_path) if mapping_path else None,
            mapping_output_path=str(outputs["mapping_path"]),
            info_output_path=str(outputs["retarget_info_path"]),
            fps=fps,
            global_scale=global_scale,
            root_scale=root_scale,
            max_delta_deg=max_delta_deg,
            bake_root_to_bone=bool(inp.get("bake_root_to_bone", False)),
            export_anim_only=export_anim_only,
            action_name=(
                str(inp["action_name"]) if inp.get("action_name") else None
            ),
            device=self.device,
            verbose=self.verbose,
        )

    def _vibe(
        self,
        outputs: dict[str, Path],
        inp: dict,
    ) -> dict[str, Any]:
        """Generate local procedural rig, skin, motion and optional animated GLB artifacts."""
        from .funcs.vibe_motion_utils.pipeline import generate_vibe_motion, normalize_config

        legacy = {"preset", "segments", "transitions", "creature", "template", "rig_preset",
                  "skin_preset", "num_frames", "heading_deg", "skin", "motion_overrides",
                  "rig_overrides", "skin_overrides", "fps"}.intersection(inp)
        if legacy:
            raise ValueError(f"Legacy vibe arguments were removed: {sorted(legacy)}; supply config")
        config = inp.get("config")
        if not isinstance(config, dict):
            raise ValueError("vibe requires a config containing skeleton, rhythm, style and program")
        config = normalize_config(config)
        mesh = None
        has_mesh = bool(inp.get("target_mesh_path") or inp.get("target_glb_path"))
        if has_mesh:
            from .funcs.vibe_motion_utils.skeleton import mesh_from_arrays

            mesh_path = self._target_mesh(inp)
            loaded = _load_mesh_arrays(mesh_path)
            mesh = mesh_from_arrays(loaded[0], loaded[1], name=mesh_path.stem,
                                    node_ids=loaded[2] if len(loaded) > 2 else None,
                                    weld_tolerance_ratio=MESH_WELD_TOLERANCE_RATIO)

        artifacts = generate_vibe_motion(config=config, mesh=mesh)

        _write_bytes(
            outputs["motion_bvh_path"],
            artifacts.get("bvh_bytes"),
            "vibe motion BVH",
        )
        for output_key, artifact_key, label in (
            ("rig_path", "rig_text", "rig"),
            ("skeleton_path", "skeleton_text", "skeleton"),
        ):
            if artifacts.get(artifact_key):
                _write_text(outputs[output_key], artifacts[artifact_key], label)
        if artifacts.get("animated_glb_bytes"):
            _write_bytes(outputs["animated_glb_path"], artifacts["animated_glb_bytes"], "vibe animated GLB")
        if artifacts.get("mesh_obj_bytes"):
            _write_bytes(
                outputs["mesh_obj_path"],
                artifacts["mesh_obj_bytes"],
                "vibe mesh OBJ",
            )
        for output_key, artifact_key in (
            ("skin_report_path", "skin_report_json"),
            ("rig_report_path", "rig_report_json"),
            ("vibe_report_path", "vibe_report_json"),
        ):
            if artifacts.get(artifact_key):
                path = outputs[output_key]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(artifacts[artifact_key], encoding="utf-8")

        joints = artifacts.get("joints")
        if joints is not None:
            import numpy as np

            outputs["joints_npy_path"].parent.mkdir(parents=True, exist_ok=True)
            np.save(outputs["joints_npy_path"], joints, allow_pickle=False)

        for warning in artifacts.get("warnings") or []:
            logger.warning("[gen_motion] vibe clip %s: %s", artifacts.get("action"), warning)
        for note in artifacts.get("notes") or []:
            logger.info("[gen_motion] vibe: %s", note)
        return artifacts

    def run(self, inp: dict) -> dict:
        """Execute a motion task and return its artifact paths."""
        task_type = str(inp.get("task_type", "retarget")).lower()
        if task_type not in SUPPORTED_TASK_TYPES:
            raise NotImplementedError(
                f"Unsupported motion task_type={task_type!r}. Supported: "
                + ", ".join(sorted(SUPPORTED_TASK_TYPES))
            )

        task_id = str(inp.get("task_id", f"task_{int(time.time())}"))
        seed = int(inp.get("seed", 42))
        game_id, task_dir, outputs = self._resolve_outputs(inp, task_id)
        target_mesh: Path | None = None
        source_motion: Path | None = None
        target_rig: Path | None = None
        retarget_artifacts: dict[str, Any] | None = None
        vibe_artifacts: dict[str, Any] | None = None

        t0 = time.time()
        if task_type == "vibe":
            vibe_artifacts = self._vibe(outputs, inp)

        else:
            target_mesh = self._target_mesh(inp)
            target_rig = self._required_path(inp, "target_rig_path")
            source_motion = self._source_motion(inp, outputs)
            retarget_artifacts = self._retarget(
                source_motion,
                target_mesh,
                target_rig,
                outputs,
                inp,
                fps=int(inp.get("fps", 30)),
            )
        elapsed = time.time() - t0
        result = {
            **dict.fromkeys(outputs),
            "task_id": task_id,
            "retargeted_fbx_path": _artifact_path(
                retarget_artifacts,
                "retargeted_fbx_path",
            ),
            "anim_only_fbx_path": _artifact_path(
                retarget_artifacts,
                "anim_only_fbx_path",
            ),
            "mapping_path": _artifact_path(
                retarget_artifacts,
                "mapping_path",
            ),
            "retarget_info_path": _artifact_path(
                retarget_artifacts,
                "retarget_info_path",
            ),
            # Compatibility with readers of the original result schema.
            "rigged_glb_path": None,
            "rig_check_path": None,
            "anim_report_path": None,
            "rig_task_id": None,
            "animation_task_id": None,
            "elapsed_sec": round(elapsed, 2),
            "game_id": game_id,
            "task_kind": TASK_KIND,
            "task_type": task_type,
            "output_dir": str(task_dir),
        }

        if vibe_artifacts is not None:
            result["converted_path"] = None
            current = {
                "motion_bvh_path": "bvh_bytes", "joints_npy_path": "joints",
                "rig_path": "rig_text", "skeleton_path": "skeleton_text",
                "mesh_obj_path": "mesh_obj_bytes", "skin_report_path": "skin_report_json",
                "rig_report_path": "rig_report_json", "vibe_report_path": "vibe_report_json",
                "animated_glb_path": "animated_glb_bytes",
            }
            for key, artifact in current.items():
                if vibe_artifacts.get(artifact) is not None:
                    result[key] = _existing_path(outputs[key])

        if self.output_dir is None:
            from pipeline.common import paths

            paths.write_task_meta(
                task_dir,
                {
                    **result,
                    "run_id": self.run_id,
                    "seed": seed,
                    "prompt": inp.get("prompt"),
                    "source_motion_path": (
                        str(source_motion) if source_motion else None
                    ),
                    "target_mesh_path": (
                        str(target_mesh) if target_mesh else None
                    ),
                    "target_rig_path": (
                        str(target_rig) if target_rig else None
                    ),
                    "fps": float(vibe_artifacts["fps"]) if vibe_artifacts else int(inp.get("fps", 30)),
                    "retarget_runtime": self.bpy_python,
                },
            )
        return result

    def run_batch(self, inputs: list[dict]) -> list[dict]:
        """Run motion tasks serially."""
        return [self.run(inp) for inp in inputs]

    def eval(self, result: dict, task: dict) -> dict:
        """Evaluate existing artifacts only."""
        from .metrics import evaluate

        return evaluate(result, task)


def _load_mesh_arrays(path: Path) -> tuple[Any, Any, Any]:
    """Read a mesh file into ``(vertices, faces, node_ids)`` in world space with vertex order preserved.

    ``node_ids`` gives each vertex's scene-node index, so welding never merges separate parts. GLB files are read
    directly (all primitives of one glTF node share its id, as in the reference ``Geometry``); other formats go
    through trimesh, one id per scene geometry.
    """
    import numpy as np

    if Path(path).suffix.lower() == ".glb":
        return _load_glb_arrays(Path(path))
    import trimesh

    loaded = trimesh.load(str(path), process=False, maintain_order=True)
    if not isinstance(loaded, trimesh.Scene):
        vertices = np.asarray(loaded.vertices, dtype=np.float64)
        return vertices, np.asarray(loaded.faces, dtype=np.int64), np.zeros(len(vertices), np.int64)
    verts, faces, nodes, base = [], [], [], 0
    for index, node in enumerate(loaded.graph.nodes_geometry):
        transform, geometry = loaded.graph[node]
        mesh = loaded.geometry[geometry]
        if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces):
            continue
        v = np.asarray(mesh.vertices, dtype=np.float64)
        v = v @ np.asarray(transform)[:3, :3].T + np.asarray(transform)[:3, 3]
        verts.append(v)
        faces.append(np.asarray(mesh.faces, dtype=np.int64) + base)
        nodes.append(np.full(len(v), index, np.int64))
        base += len(v)
    if not verts:
        raise ValueError(f"no triangle mesh in {path}")
    return np.concatenate(verts), np.concatenate(faces), np.concatenate(nodes)


def _load_glb_arrays(path: Path) -> tuple[Any, Any, Any]:
    """Triangle primitives of every mesh node of a GLB, in world space (node order, then primitive order)."""
    import numpy as np
    from scipy.spatial.transform import Rotation

    from .funcs.vibe_motion_utils.motion_utils.asset import accessor, read_glb

    document, binary = read_glb(path.read_bytes())
    nodes = document.get("nodes", [])
    parent = {child: i for i, node in enumerate(nodes) for child in node.get("children", [])}

    def local(node):
        if "matrix" in node:
            return np.asarray(node["matrix"], float).reshape(4, 4).T
        m = np.eye(4)
        m[:3, :3] = Rotation.from_quat(node.get("rotation", [0, 0, 0, 1])).as_matrix() * np.asarray(
            node.get("scale", [1, 1, 1]), float)
        m[:3, 3] = node.get("translation", [0, 0, 0])
        return m

    world = {}

    def world_of(i):
        if i not in world:
            world[i] = world_of(parent[i]) @ local(nodes[i]) if i in parent else local(nodes[i])
        return world[i]

    verts, faces, ids, base = [], [], [], 0
    for i, node in enumerate(nodes):
        if "mesh" not in node:
            continue
        palette = None
        if "skin" in node:
            # Skinned meshes ignore their node transform; bake the default pose through the existing skin
            # (joint world matrices times inverse bind matrices), as the reference ``prep_static`` does.
            skin = document["skins"][node["skin"]]
            ibm = (accessor(document, binary, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
                   if "inverseBindMatrices" in skin else np.tile(np.eye(4), (len(skin["joints"]), 1, 1)))
            palette = np.stack([world_of(j) for j in skin["joints"]]) @ ibm
        transform = world_of(i)
        for primitive in document["meshes"][node["mesh"]]["primitives"]:
            if primitive.get("mode", 4) != 4:
                continue
            attributes = primitive["attributes"]
            v = accessor(document, binary, attributes["POSITION"])
            f = (accessor(document, binary, primitive["indices"]).astype(np.int64).reshape(-1, 3)
                 if "indices" in primitive else np.arange(len(v), dtype=np.int64).reshape(-1, 3))
            if palette is not None and "JOINTS_0" in attributes and "WEIGHTS_0" in attributes:
                joints = accessor(document, binary, attributes["JOINTS_0"]).astype(np.int64)
                weights = accessor(document, binary, attributes["WEIGHTS_0"])
                spec = document["accessors"][attributes["WEIGHTS_0"]]
                if spec.get("normalized") and spec["componentType"] in (5121, 5123):
                    weights = weights / (255.0 if spec["componentType"] == 5121 else 65535.0)
                homogeneous = np.c_[v, np.ones(len(v))]
                v = sum(weights[:, k, None] * np.einsum("vij,vj->vi", palette[joints[:, k], :3], homogeneous)
                        for k in range(joints.shape[1]))
            else:
                v = v @ transform[:3, :3].T + transform[:3, 3]
            verts.append(v)
            faces.append(f + base)
            ids.append(np.full(len(v), i, np.int64))
            base += len(v)
    if not verts:
        raise ValueError(f"no triangle mesh in {path}")
    return np.concatenate(verts), np.concatenate(faces), np.concatenate(ids)


def _write_text(path: Path, value: Any, label: str) -> None:
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"Motion operator produced no usable {label} text.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _write_bytes(path: Path, value: Any, label: str) -> None:
    if not isinstance(value, (bytes, bytearray)) or not value:
        raise RuntimeError(f"Model returned no usable {label} bytes.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(value))


def _existing_path(path: Path) -> str | None:
    return str(path) if path.is_file() and path.stat().st_size > 0 else None


def _artifact_path(
    artifacts: dict[str, Any] | None,
    key: str,
) -> str | None:
    if not artifacts:
        return None
    value = artifacts.get(key)
    return str(value) if value else None


__all__ = ["GenMotionOperator", "SUPPORTED_TASK_TYPES", "TASK_KIND"]
