"""Tests for gen_motion and its Puppeteer motion-retarget function."""
from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock


_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_TEST_DIR = _REPO_ROOT / "test"
_HARNESS = _TEST_DIR / "harness"
for _path in (_TEST_DIR, _HARNESS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import test_rigging_retarget  # noqa: E402
import stubs  # noqa: E402

from operators.gen_motion.funcs.fetch_motion import (  # noqa: E402
    fetch_motion,
    list_motion_sources,
    measure_bvh_extent,
    suggest_global_scale,
)
from operators.gen_motion.funcs.retarget_utils.mapping_presets import (  # noqa: E402
    identify_motion_file,
    identify_source_skeleton,
    normalise_mapping,
    registry,
)
from operators.gen_motion.funcs.retarget_utils.validate_mapping import (  # noqa: E402
    load_and_validate_mapping,
)
from operators.gen_motion.funcs.retarget_motion import (  # noqa: E402
    _subprocess_env as _retarget_subprocess_env,
    ensure_retarget_runtime,
    normalise_mesh_ext,
    normalise_source_ext,
    retarget_motion,
)
from operators.gen_motion.metrics import evaluate  # noqa: E402
from operators.gen_motion.operator import GenMotionOperator  # noqa: E402


class MotionRetargetFixture:
    def __init__(self, root: Path):
        self.source = root / "source.bvh"
        self.target = root / "target.glb"
        self.rig = root / "target_rig.txt"
        self.mapping = root / "mapping.json"
        self.source.write_text(
            "HIERARCHY\nROOT Hips\nMOTION\nFrames: 1\n"
            "Frame Time: 0.033333\n",
            encoding="utf-8",
        )
        self.target.write_bytes(b"glTF" + bytes(64))
        self.rig.write_text(
            "joints joint0 0 0 0\nroot joint0\n"
            "skin 0 joint0 1.0\n",
            encoding="utf-8",
        )
        self.mapping.write_text(
            json.dumps(stubs.retarget_mapping(), indent=2),
            encoding="utf-8",
        )

    def task(self, *, mapping: bool = True) -> dict:
        return {
            "task_id": "retarget_unit",
            "task_type": "retarget",
            "source_motion_path": str(self.source),
            "target_glb_path": str(self.target),
            "target_rig_path": str(self.rig),
            "mapping_path": str(self.mapping) if mapping else None,
            "fps": 20,
        }


class TestGenMotionOperator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aaagf_motion_test_")
        self.root = Path(self.tmp.name)
        self.fixture = MotionRetargetFixture(self.root)
        self.retarget_fn = mock.Mock(side_effect=stubs.stub_retarget_motion)
        self.operator = GenMotionOperator(
            output_dir=str(self.root / "outputs"),
            retarget_fn=self.retarget_fn,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_explicit_mapping_writes_four_artifacts(self):
        result = self.operator.run(self.fixture.task())
        self.assertEqual(result["task_kind"], "motion")
        self.assertEqual(result["game_id"], "")
        for key in (
            "retargeted_fbx_path",
            "anim_only_fbx_path",
            "mapping_path",
            "retarget_info_path",
        ):
            path = Path(result[key])
            self.assertTrue(path.is_file(), key)
            self.assertGreater(path.stat().st_size, 0, key)
            self.assertTrue(path.name.startswith("retarget_unit"))
        self.assertEqual(
            json.loads(Path(result["mapping_path"]).read_text())["bone_map"],
            stubs.retarget_mapping()["bone_map"],
        )

    def test_missing_mapping_uses_automatic_mapping_path(self):
        result = self.operator.run(self.fixture.task(mapping=False))
        self.assertTrue(Path(result["mapping_path"]).is_file())
        self.assertIsNone(self.retarget_fn.call_args.kwargs["mapping_path"])

    def test_animation_only_can_be_disabled(self):
        task = self.fixture.task()
        task["export_anim_only"] = False
        result = self.operator.run(task)
        self.assertIsNone(result["anim_only_fbx_path"])

    def test_invalid_mapping_fails_before_function_call(self):
        self.fixture.mapping.write_text('{"bone_map": {}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "non-empty 'bone_map'"):
            self.operator.run(self.fixture.task())
        self.retarget_fn.assert_not_called()

    def test_wrong_source_extension_is_rejected(self):
        bad_source = self.root / "source.txt"
        bad_source.write_text("not motion", encoding="utf-8")
        task = self.fixture.task()
        task["source_motion_path"] = str(bad_source)
        with self.assertRaisesRegex(ValueError, r"\.bvh'? or '?\.fbx"):
            self.operator.run(task)

    def test_obj_target_mesh_is_accepted_under_either_key(self):
        obj = self.root / "target.obj"
        obj.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
        for key in ("target_mesh_path", "target_glb_path"):
            task = self.fixture.task()
            task.pop("target_glb_path")
            task[key] = str(obj)
            task["task_id"] = f"obj_{key}"
            result = self.operator.run(task)
            self.assertTrue(Path(result["retargeted_fbx_path"]).is_file(), key)
            self.assertEqual(
                self.retarget_fn.call_args.kwargs["target_mesh_path"],
                str(obj),
            )

    def test_unusable_target_mesh_format_is_rejected(self):
        bad = self.root / "target.txt"
        bad.write_text("not a mesh", encoding="utf-8")
        task = self.fixture.task()
        task["target_glb_path"] = str(bad)
        with self.assertRaisesRegex(ValueError, "target mesh must be one of"):
            self.operator.run(task)
        self.retarget_fn.assert_not_called()

    def test_unknown_task_type_is_explicitly_unimplemented(self):
        task = self.fixture.task()
        task["task_type"] = "generate"
        with self.assertRaisesRegex(NotImplementedError, "Unsupported"):
            self.operator.run(task)

    def test_structural_metrics(self):
        result = self.operator.run(self.fixture.task())
        score = evaluate(result, self.fixture.task())
        self.assertTrue(score["artifact_valid"])
        self.assertTrue(score["mapping_valid"])
        self.assertEqual(score["required_chain_coverage"], 1.0)
        self.assertTrue(score["timing_preserved"])
        self.assertEqual(score["fps"], 20)


class TestGenMotionHumanStages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aaagf_humanoid_test_")
        self.root = Path(self.tmp.name)
        self.target = self.root / "avatar.glb"
        self.target.write_bytes(stubs.make_minimal_glb())
        self.puppeteer = stubs.StubPuppeteerModel()
        self.momask = stubs.StubMoMaskModel()
        self.retarget_fn = mock.Mock(side_effect=stubs.stub_retarget_motion)
        self.operator = GenMotionOperator(
            output_dir=str(self.root / "outputs"),
            puppeteer_model=self.puppeteer,
            momask_model=self.momask,
            retarget_fn=self.retarget_fn,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_rig_writes_puppeteer_artifacts_and_forwards_seed(self):
        result = self.operator.run(
            {
                "task_id": "rig_unit",
                "task_type": "rig",
                "target_glb_path": str(self.target),
                "seed": 17,
            }
        )
        self.assertIsNotNone(result["rig_path"])
        self.assertIsNotNone(result["skeleton_path"])
        self.assertIsNotNone(result["mesh_obj_path"])
        self.assertIsNone(result["motion_bvh_path"])
        self.assertIsNone(result["retargeted_fbx_path"])
        self.assertEqual(self.puppeteer.calls[0]["seed"], 17)
        self.assertEqual(self.puppeteer.calls[0]["mesh_format"], ".glb")
        score = evaluate(result, {"task_type": "rig"})
        self.assertTrue(score["artifact_valid"])
        self.assertEqual(score["joint_count"], 6)

    def test_text_to_motion_writes_native_20fps_artifacts(self):
        task = {
            "task_id": "motion_unit",
            "task_type": "text_to_motion",
            "prompt": "A person turns left.",
            "seed": 9,
            "motion_length": 40,
            "in_place": True,
        }
        result = self.operator.run(task)
        for key in (
            "motion_bvh_path",
            "raw_motion_bvh_path",
            "ik_motion_bvh_path",
            "joints_npy_path",
            "preview_mp4_path",
        ):
            self.assertTrue(Path(result[key]).is_file(), key)
        self.assertEqual(self.momask.calls[0]["seed"], 9)
        self.assertEqual(self.momask.calls[0]["motion_length"], 40)
        self.assertTrue(self.momask.calls[0]["in_place"])
        score = evaluate(result, task)
        self.assertTrue(score["artifact_valid"])
        self.assertEqual(score["motion_fps"], 20)
        self.assertEqual(score["motion_frame_count"], 2)

    def test_humanoid_runs_rig_motion_then_retarget(self):
        task = {
            "task_id": "humanoid_unit",
            "task_type": "humanoid",
            "target_glb_path": str(self.target),
            "prompt": "A person walks forward and waves.",
            "in_place": True,
        }
        result = self.operator.run(task)
        expected = (
            "rig_path",
            "skeleton_path",
            "mesh_obj_path",
            "motion_bvh_path",
            "raw_motion_bvh_path",
            "ik_motion_bvh_path",
            "joints_npy_path",
            "preview_mp4_path",
            "retargeted_fbx_path",
            "anim_only_fbx_path",
            "mapping_path",
            "retarget_info_path",
        )
        for key in expected:
            self.assertIsNotNone(result[key], key)
            self.assertTrue(Path(result[key]).is_file(), key)
        self.assertEqual(
            self.retarget_fn.call_args.kwargs["source_motion_path"],
            result["motion_bvh_path"],
        )
        self.assertEqual(self.retarget_fn.call_args.kwargs["fps"], 20)
        score = evaluate(result, task)
        self.assertTrue(score["artifact_valid"])
        self.assertTrue(score["rig_valid"])
        self.assertTrue(score["motion_valid"])
        self.assertTrue(score["retarget_valid"])

    def test_models_are_required_only_for_their_stages(self):
        operator = GenMotionOperator(
            output_dir=str(self.root / "missing"),
            retarget_fn=stubs.stub_retarget_motion,
        )
        with self.assertRaisesRegex(RuntimeError, "PuppeteerModel"):
            operator.run(
                {
                    "task_id": "missing_rig",
                    "task_type": "rig",
                    "target_glb_path": str(self.target),
                }
            )
        with self.assertRaisesRegex(RuntimeError, "MoMaskModel"):
            operator.run(
                {
                    "task_id": "missing_motion",
                    "task_type": "text_to_motion",
                    "prompt": "Walk.",
                }
            )


class TestMotionModelContracts(unittest.TestCase):
    def test_momask_matplotlib_compatibility_registers_3d_axes(self):
        import types

        from models.gen_motion.momask_utils.momask_entrypoint import (
            _install_matplotlib_compatibility,
        )

        class FakeAxes:
            lines = property(lambda self: [])
            collections = property(lambda self: [])

            def add_line(self, _artist):
                pass

            def add_collection(self, _artist):
                pass

        class FakeAxes3D:
            def __init__(self, figure, *_args, **_kwargs):
                self.figure = figure

        class FakeFigure:
            def __init__(self):
                self.axes = []

            def add_axes(self, axes):
                self.axes.append(axes)

        matplotlib = types.ModuleType("matplotlib")
        matplotlib_axes = types.ModuleType("matplotlib.axes")
        matplotlib_axes.Axes = FakeAxes
        matplotlib.axes = matplotlib_axes
        mpl_toolkits = types.ModuleType("mpl_toolkits")
        mplot3d = types.ModuleType("mpl_toolkits.mplot3d")
        axes3d = types.ModuleType("mpl_toolkits.mplot3d.axes3d")
        axes3d.Axes3D = FakeAxes3D
        mplot3d.axes3d = axes3d
        mpl_toolkits.mplot3d = mplot3d
        modules = {
            "matplotlib": matplotlib,
            "matplotlib.axes": matplotlib_axes,
            "mpl_toolkits": mpl_toolkits,
            "mpl_toolkits.mplot3d": mplot3d,
            "mpl_toolkits.mplot3d.axes3d": axes3d,
        }
        with mock.patch.dict(sys.modules, modules):
            _install_matplotlib_compatibility()
            figure = FakeFigure()
            axes = axes3d.Axes3D(figure)
        self.assertIn(axes, figure.axes)

    def test_puppeteer_cpu_inference_is_rejected_before_loading(self):
        from models.gen_motion import PuppeteerModel

        model = PuppeteerModel("missing", device="cpu")
        with self.assertRaisesRegex(RuntimeError, "requires CUDA"):
            model.infer(b"mesh", mesh_format=".obj")

    def test_missing_runtime_paths_have_actionable_errors(self):
        from models.gen_motion import MoMaskModel, PuppeteerModel

        with self.assertRaisesRegex(RuntimeError, "runtime is incomplete"):
            PuppeteerModel(
                str(_REPO_ROOT / "missing_puppeteer"),
                python_bin=sys.executable,
            ).load()
        with self.assertRaisesRegex(RuntimeError, "runtime is incomplete"):
            MoMaskModel(
                str(_REPO_ROOT / "missing_momask"),
                python_bin=sys.executable,
            ).load()

    def test_puppeteer_forwards_seed_to_both_stages(self):
        from models.gen_motion import PuppeteerModel

        with tempfile.TemporaryDirectory(prefix="aaagf_puppeteer_fake_") as tmp:
            root = Path(tmp)
            for path in (
                root / "skeleton" / "demo.py",
                root
                / "skeleton"
                / "skeleton_ckpts"
                / "puppeteer_skeleton_w_diverse_pose.pth",
                root / "skinning" / "main.py",
                root
                / "skinning"
                / "skinning_ckpts"
                / "puppeteer_skin_w_diverse_pose_depth1.pth",
                root
                / "skeleton"
                / "third_partys"
                / "opt-350m"
                / "config.json",
                root
                / "skeleton"
                / "third_partys"
                / "Michelangelo"
                / "checkpoints"
                / "aligned_shape_latents"
                / "shapevae-256.ckpt",
                root
                / "skinning"
                / "third_partys"
                / "PartField"
                / "ckpt"
                / "model_objaverse.ckpt",
            ):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"stub")

            model = PuppeteerModel(
                str(root),
                python_bin=sys.executable,
            )
            commands = []

            def fake_run(command, *, cwd, stage):
                commands.append((stage, command))
                if stage == "skeleton":
                    output = Path(command[command.index("--output_dir") + 1])
                    name = command[command.index("--save_name") + 1]
                    predicted = output / name / "avatar_pred.txt"
                    predicted.parent.mkdir(parents=True, exist_ok=True)
                    predicted.write_text(
                        "joints joint0 0 0 0\nroot joint0\n",
                        encoding="utf-8",
                    )
                else:
                    output = Path(command[command.index("--save_folder") + 1])
                    rig = output / "generate" / "avatar_skin.txt"
                    rig.parent.mkdir(parents=True, exist_ok=True)
                    rig.write_text(
                        "joints joint0 0 0 0\nroot joint0\n"
                        "skin 0 joint0 1.0\n",
                        encoding="utf-8",
                    )

            with mock.patch.object(model, "_run", side_effect=fake_run):
                result = model.infer(
                    b"o Avatar\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n",
                    mesh_format=".obj",
                    seed=23,
                )
            self.assertEqual(len(commands), 2)
            for _, command in commands:
                self.assertIn("--seed", command)
                self.assertEqual(command[command.index("--seed") + 1], "23")
            self.assertEqual(
                commands[0][1][commands[0][1].index("--llm") + 1],
                "third_partys/opt-350m",
            )
            self.assertIn("--post_filter", commands[1][1])
            self.assertEqual(result["joint_count"], 1)
            self.assertEqual(result["skin_vertex_count"], 1)

    def test_puppeteer_weights_only_failure_explains_the_opt_in(self):
        from models.gen_motion import PuppeteerModel

        model = PuppeteerModel("unused", python_bin=sys.executable)
        rejected = "_pickle.UnpicklingError: Weights only load failed. ..."
        trust = {"A3GF_PUPPETEER_TRUST_CHECKPOINTS": "1"}
        trust_hint = ("A3GF_PUPPETEER_TRUST_CHECKPOINTS=1",)
        safe_hint = (
            "TORCH_FORCE_WEIGHTS_ONLY_LOAD is set",
            "unset TORCH_FORCE_WEIGHTS_ONLY_LOAD",
            "docs/vibe_recovery/blackwell-port.md",
            "export A3GF_PUPPETEER_TRUST_CHECKPOINTS=1",
        )
        cases = (
            # (child return code, child stderr, caller environment,
            #  TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD in the child, texts in the error)
            (1, rejected, {}, None, trust_hint),
            (1, "RuntimeError: CUDA out of memory", {}, None, None),
            (0, "", trust, "1", None),
            (
                1,
                rejected,
                {"A3GF_PUPPETEER_TRUST_CHECKPOINTS": "0"},
                None,
                trust_hint,
            ),
            # Already unrestricted: the trust flag could not help.
            (1, rejected, trust, "1", None),
            (1, rejected, {"TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD": "1"}, "1", None),
            # An explicit safe policy wins and is named as the cause.
            (
                1,
                rejected,
                {**trust, "TORCH_FORCE_WEIGHTS_ONLY_LOAD": "1"},
                None,
                safe_hint,
            ),
            (1, rejected, {"TORCH_FORCE_WEIGHTS_ONLY_LOAD": "1"}, None, safe_hint),
            # Both inherited: the safe one wins, the other is not passed on
            # (PyTorch refuses to start with both truthy).
            (
                1,
                rejected,
                {
                    "TORCH_FORCE_WEIGHTS_ONLY_LOAD": "1",
                    "TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD": "1",
                },
                None,
                safe_hint,
            ),
            (
                1,
                rejected,
                {
                    **trust,
                    "TORCH_FORCE_WEIGHTS_ONLY_LOAD": "true",
                    "TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD": "yes",
                },
                None,
                safe_hint,
            ),
        )
        for returncode, stderr, caller_env, child_value, expected in cases:
            with self.subTest(stderr=stderr, caller_env=caller_env):
                captured = {}

                def fake_run(command, **kwargs):
                    captured.update(kwargs["env"])
                    return subprocess.CompletedProcess(
                        command, returncode, "", stderr
                    )

                clean = {
                    key: value
                    for key, value in os.environ.items()
                    if not key.startswith(("TORCH_FORCE_", "A3GF_PUPPETEER_TRUST"))
                }
                message = ""
                with mock.patch.dict(
                    os.environ, {**clean, **caller_env}, clear=True
                ), mock.patch(
                    "models.gen_motion.puppeteer_model.subprocess.run",
                    side_effect=fake_run,
                ):
                    if returncode == 0:
                        model._run(["python"], cwd=_REPO_ROOT, stage="skeleton")
                    else:
                        with self.assertRaises(RuntimeError) as raised:
                            model._run(
                                ["python"], cwd=_REPO_ROOT, stage="skeleton"
                            )
                        message = str(raised.exception)
                # The wrapper never opts in by itself.
                self.assertEqual(
                    captured.get("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"),
                    child_value,
                )
                # The safe policy is always passed on unchanged.
                self.assertEqual(
                    captured.get("TORCH_FORCE_WEIGHTS_ONLY_LOAD"),
                    caller_env.get("TORCH_FORCE_WEIGHTS_ONLY_LOAD"),
                )
                if expected is None:
                    self.assertNotIn("Hint:", message)
                else:
                    for text in expected:
                        self.assertIn(text, message)

    # -- MoMask weights archive (scripts/asset_env_setup/gen_motion) --------

    _MOMASK_MEMBER = "length_estimator/model/finest.tar"
    _MOMASK_SIBLING = "rvq_nq6_dc512_nc512_noshare_qdp0.2/model/net_best_fid.tar"
    _MOMASK_DIR = "empty_dir"

    @staticmethod
    def _build_momask_archive(path, payload=b"weights", extra=None):
        import hashlib

        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr(TestMotionModelContracts._MOMASK_MEMBER, payload)
            bundle.writestr(TestMotionModelContracts._MOMASK_SIBLING, b"sibling")
            bundle.writestr(TestMotionModelContracts._MOMASK_DIR + "/", b"")
            for name, content in (extra or {}).items():
                bundle.writestr(name, content)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _momask_layout(self, *, build=True):
        """Load download_weights.py and lay out a private temp tree."""
        import importlib.util
        from types import SimpleNamespace

        spec = importlib.util.spec_from_file_location(
            "aaagf_download_weights",
            _REPO_ROOT / "scripts/asset_env_setup/gen_motion/download_weights.py",
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tmp = Path(tempfile.mkdtemp(prefix="aaagf_momask_zip_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        source = tmp / "momask-codes"
        cache = tmp / "cache"
        archive = cache / "momask_humanml3d_models.zip"
        destination = source / "checkpoints/t2m"
        return SimpleNamespace(
            module=module,
            tmp=tmp,
            source=source,
            cache=cache,
            archive=archive,
            destination=destination,
            target=destination / self._MOMASK_MEMBER,
            sibling=destination / self._MOMASK_SIBLING,
            digest=self._build_momask_archive(archive) if build else None,
        )

    def _momask_patches(self, layout, digest=None, download=None):
        """Replace gdown (no network) and the pinned digest for one call."""
        import contextlib

        def no_download(**_kwargs):
            raise AssertionError("a cached archive must not be downloaded")

        stack = contextlib.ExitStack()
        stack.enter_context(
            mock.patch.dict(
                sys.modules, {"gdown": mock.Mock(download=download or no_download)}
            )
        )
        stack.enter_context(
            mock.patch.object(
                layout.module, "MOMASK_SHA256", digest or layout.digest
            )
        )
        return stack

    def _momask_install(self, layout):
        with self._momask_patches(layout):
            layout.module._download_momask(layout.source, layout.cache)
        # A known old timestamp makes "left alone" independent of clock
        # resolution.
        for path in (layout.target, layout.sibling):
            os.utime(path, ns=(1_000_000_000, 1_000_000_000))

    def test_momask_cached_archive_with_another_digest_is_refused(self):
        layout = self._momask_layout()
        with self._momask_patches(layout, digest="0" * 64):
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                layout.module._download_momask(layout.source, layout.cache)
        self.assertFalse(layout.destination.exists())

    def test_momask_extraction_is_a_no_op_when_everything_matches(self):
        layout = self._momask_layout()
        self._momask_install(layout)
        self.assertEqual(layout.target.read_bytes(), b"weights")
        self.assertEqual(layout.sibling.read_bytes(), b"sibling")
        self.assertTrue((layout.destination / self._MOMASK_DIR).is_dir())
        self.assertFalse(
            layout.module._verified_extract(
                layout.archive, layout.destination, layout.digest
            )
        )
        for path in (layout.target, layout.sibling):
            self.assertEqual(path.stat().st_mtime_ns, 1_000_000_000)

    def test_momask_changed_file_is_restored_and_siblings_are_left_alone(self):
        layout = self._momask_layout()
        self._momask_install(layout)
        layout.target.write_bytes(b"changed")
        self.assertTrue(
            layout.module._verified_extract(
                layout.archive, layout.destination, layout.digest
            )
        )
        self.assertEqual(layout.target.read_bytes(), b"weights")
        self.assertEqual(layout.sibling.stat().st_mtime_ns, 1_000_000_000)

    def test_momask_removed_empty_directory_alone_is_recreated(self):
        layout = self._momask_layout()
        self._momask_install(layout)
        (layout.destination / self._MOMASK_DIR).rmdir()
        self.assertTrue(
            layout.module._verified_extract(
                layout.archive, layout.destination, layout.digest
            )
        )
        self.assertTrue((layout.destination / self._MOMASK_DIR).is_dir())
        for path in (layout.target, layout.sibling):
            self.assertEqual(path.stat().st_mtime_ns, 1_000_000_000)

    def test_momask_type_conflicts_are_refused_before_anything_is_replaced(self):
        import re

        def directory_for_file(layout):
            layout.sibling.unlink()
            layout.sibling.mkdir()
            return layout.sibling

        def file_for_directory(layout):
            shutil.rmtree(layout.sibling.parent)
            layout.sibling.parent.write_bytes(b"in the way")
            return layout.sibling.parent

        for conflict in (directory_for_file, file_for_directory):
            with self.subTest(conflict=conflict.__name__):
                layout = self._momask_layout()
                self._momask_install(layout)
                # The archive lists this member first; it must not be
                # replaced although the conflict sits on a later member.
                layout.target.write_bytes(b"changed")
                blocked = conflict(layout)
                with self.assertRaisesRegex(
                    RuntimeError, re.escape(str(blocked))
                ):
                    layout.module._verified_extract(
                        layout.archive, layout.destination, layout.digest
                    )
                self.assertEqual(layout.target.read_bytes(), b"changed")
                self.assertEqual(
                    list(layout.destination.glob(".a3gf_staging_*")), []
                )

    def test_momask_staging_lives_inside_destination_and_is_removed(self):
        layout = self._momask_layout()
        replaced = []
        real_replace = os.replace

        def recording_replace(src, dst):
            replaced.append(Path(src))
            return real_replace(src, dst)

        with self._momask_patches(layout), mock.patch.object(
            layout.module.os, "replace", side_effect=recording_replace
        ):
            layout.module._download_momask(layout.source, layout.cache)
        self.assertEqual(len(replaced), 2)
        for staged in replaced:
            self.assertEqual(staged.parent.parent, layout.destination)
            self.assertTrue(staged.parent.name.startswith(".a3gf_staging_"))
        for folder in (layout.destination, layout.destination.parent):
            self.assertEqual(list(folder.glob(".a3gf_staging_*")), [])

    def test_momask_archive_cannot_use_the_staging_name(self):
        layout = self._momask_layout(build=False)
        layout.digest = self._build_momask_archive(
            layout.archive, extra={".a3gf_staging_x/file": b"x"}
        )
        with self._momask_patches(layout):
            with self.assertRaisesRegex(RuntimeError, "Reserved path"):
                layout.module._download_momask(layout.source, layout.cache)
        self.assertFalse((layout.destination / ".a3gf_staging_x").exists())

    def test_momask_download_with_another_digest_is_not_kept(self):
        layout = self._momask_layout(build=False)
        digest = self._build_momask_archive(layout.tmp / "expected.zip")

        def wrong_download(output, **_kwargs):
            self._build_momask_archive(Path(output), b"something else")
            return output

        with self._momask_patches(layout, digest=digest, download=wrong_download):
            with self.assertRaisesRegex(RuntimeError, "not kept"):
                layout.module._download_momask(layout.source, layout.cache)
        self.assertEqual(list(layout.cache.iterdir()), [])

    def test_momask_download_that_is_not_a_zip_is_not_kept(self):
        layout = self._momask_layout(build=False)
        digest = self._build_momask_archive(layout.tmp / "expected.zip")

        def html_download(output, **_kwargs):
            Path(output).write_bytes(b"<html>Quota exceeded</html>")
            return output

        with self._momask_patches(layout, digest=digest, download=html_download):
            with self.assertRaisesRegex(RuntimeError, "not a valid ZIP"):
                layout.module._download_momask(layout.source, layout.cache)
        # gdown returns an existing output at once under resume=True, so a
        # kept file would make every retry fail the same way.
        self.assertEqual(list(layout.cache.iterdir()), [])

        # A failed transfer (no path returned) keeps gdown's own partial
        # data for the next resume.
        def failed_download(output, **_kwargs):
            Path(output + "abc123.part").write_bytes(b"first half")
            return None

        with self._momask_patches(
            layout, digest=digest, download=failed_download
        ):
            with self.assertRaisesRegex(RuntimeError, "not a valid ZIP"):
                layout.module._download_momask(layout.source, layout.cache)
        self.assertEqual(
            [path.name for path in layout.cache.iterdir()],
            ["momask_humanml3d_models.zip.partialabc123.part"],
        )

    def test_momask_symlink_inside_destination_is_refused(self):
        layout = self._momask_layout()
        self._momask_install(layout)
        outside = layout.tmp / "outside.tar"
        outside.write_bytes(b"weights")
        layout.target.unlink()
        try:
            layout.target.symlink_to(outside)
        except OSError:
            self.skipTest("symbolic links are not available here")
        with self._momask_patches(layout):
            with self.assertRaisesRegex(RuntimeError, "symbolic link"):
                layout.module._download_momask(layout.source, layout.cache)
        self.assertEqual(outside.read_bytes(), b"weights")
        self.assertTrue(layout.target.is_symlink())

    def test_momask_symlinked_destination_is_accepted(self):
        layout = self._momask_layout()
        elsewhere = layout.tmp / "other_disk" / "t2m"
        elsewhere.mkdir(parents=True)
        layout.destination.parent.mkdir(parents=True)
        try:
            layout.destination.symlink_to(elsewhere, target_is_directory=True)
        except OSError:
            self.skipTest("symbolic links are not available here")
        # The folder holding the link need not be writable: staging happens
        # inside the destination, next to the files it replaces.
        checkpoints = layout.destination.parent
        if os.name == "posix" and os.geteuid() != 0:
            checkpoints.chmod(0o555)
            self.addCleanup(checkpoints.chmod, 0o755)
        with self._momask_patches(layout):
            layout.module._download_momask(layout.source, layout.cache)
        self.assertTrue(layout.destination.is_symlink())
        self.assertEqual(
            (elsewhere / self._MOMASK_MEMBER).read_bytes(), b"weights"
        )
        self.assertEqual(list(elsewhere.glob(".a3gf_staging_*")), [])
        self.assertFalse(
            layout.module._verified_extract(
                layout.archive, layout.destination, layout.digest
            )
        )

    def test_momask_forwards_generation_parameters_and_cleans_output(self):
        import numpy as np

        from models.gen_motion import MoMaskModel

        with tempfile.TemporaryDirectory(prefix="aaagf_momask_fake_") as tmp:
            root = Path(tmp)
            required = (
                root / "gen_t2m.py",
                root
                / "checkpoints"
                / "t2m"
                / "t2m_nlayer8_nhead6_ld384_ff1024_cdp0.1_rvq6ns"
                / "opt.txt",
                root
                / "checkpoints"
                / "t2m"
                / "t2m_nlayer8_nhead6_ld384_ff1024_cdp0.1_rvq6ns"
                / "model"
                / "latest.tar",
                root
                / "checkpoints"
                / "t2m"
                / "tres_nlayer8_ld384_ff1024_rvq6ns_cdp0.2_sw"
                / "opt.txt",
                root
                / "checkpoints"
                / "t2m"
                / "tres_nlayer8_ld384_ff1024_rvq6ns_cdp0.2_sw"
                / "model"
                / "net_best_fid.tar",
                root
                / "checkpoints"
                / "t2m"
                / "rvq_nq6_dc512_nc512_noshare_qdp0.2"
                / "opt.txt",
                root
                / "checkpoints"
                / "t2m"
                / "rvq_nq6_dc512_nc512_noshare_qdp0.2"
                / "model"
                / "net_best_fid.tar",
                root
                / "checkpoints"
                / "t2m"
                / "length_estimator"
                / "model"
                / "finest.tar",
            )
            for path in required:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"stub")

            captured = {}

            def fake_subprocess(command, **kwargs):
                captured["command"] = command
                captured["env"] = kwargs["env"]
                ext = command[command.index("--ext") + 1]
                animation = root / "generation" / ext / "animations" / "0"
                joints = root / "generation" / ext / "joints" / "0"
                animation.mkdir(parents=True)
                joints.mkdir(parents=True)
                bvh = (
                    "HIERARCHY\nROOT Hips\n{\n"
                    "CHANNELS 6 Xposition Yposition Zposition "
                    "Zrotation Xrotation Yrotation\n}\n"
                    "MOTION\nFrames: 1\nFrame Time: 0.05\n"
                    "1 2 3 0 0 0\n"
                )
                (animation / "sample0_repeat0_len40.bvh").write_text(bvh)
                (animation / "sample0_repeat0_len40_ik.bvh").write_text(bvh)
                (animation / "sample0_repeat0_len40.mp4").write_bytes(b"mp4")
                (animation / "sample0_repeat0_len40_ik.mp4").write_bytes(
                    b"mp4ik"
                )
                np.save(
                    joints / "sample0_repeat0_len40.npy",
                    np.zeros((1, 22, 3), dtype=np.float32),
                )
                np.save(
                    joints / "sample0_repeat0_len40_ik.npy",
                    np.ones((1, 22, 3), dtype=np.float32),
                )
                return subprocess.CompletedProcess(command, 0, "", "")

            model = MoMaskModel(
                str(root),
                python_bin=sys.executable,
                device="cpu",
            )
            with mock.patch(
                "models.gen_motion.momask_model.subprocess.run",
                side_effect=fake_subprocess,
            ), mock.patch.dict(
                os.environ,
                {
                    "TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD": "1",
                    "A3GF_PUPPETEER_TRUST_CHECKPOINTS": "1",
                },
            ):
                result = model.infer(
                    "Walk and wave.",
                    seed=31,
                    motion_length=40,
                    cond_scale=3.5,
                    time_steps=12,
                    in_place=True,
                )
            # An opt-out meant for Puppeteer must not reach MoMask, whose
            # checkpoints load under PyTorch's default weights-only check.
            self.assertNotIn(
                "TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", captured["env"]
            )
            command = captured["command"]
            expected = {
                "--seed": "31",
                "--motion_length": "40",
                "--cond_scale": "3.5",
                "--time_steps": "12",
                "--gpu_id": "-1",
            }
            for flag, value in expected.items():
                self.assertEqual(command[command.index(flag) + 1], value)
            self.assertEqual(result["fps"], 20)
            self.assertFalse(any((root / "generation").glob("aaagf_*")))


class TestMappingRegistry(unittest.TestCase):
    """The registry an agent reads before deciding how to map bones."""

    def test_registry_lists_source_skeletons(self):
        payload = registry()
        names = {entry["name"] for entry in payload["source_skeletons"]}
        self.assertIn("mixamo", names)
        self.assertIn("momask_bvh", names)
        self.assertIn("mapping_auto", payload["default_strategy"])

    def test_normalise_mapping_renames_legacy_keys(self):
        data = normalise_mapping(
            {
                "root_bones": {"mixamo": "mixamorig:Hips", "target": "joint0"},
                "bone_map": {"mixamorig:Hips": "joint0"},
                "retarget_chains": {
                    "spine": {
                        "mixamo": ["mixamorig:Hips"],
                        "puppeteer": ["joint0"],
                    }
                },
            }
        )
        self.assertEqual(data["root_bones"]["source"], "mixamorig:Hips")
        self.assertEqual(data["root_bones"]["puppeteer"], "joint0")
        self.assertEqual(
            data["retarget_chains"]["spine"]["source"],
            ["mixamorig:Hips"],
        )

    def test_mixamo_bone_names_identify_their_skeleton(self):
        name, confidence = identify_source_skeleton(
            [
                "mixamorig:Hips",
                "mixamorig:Spine",
                "mixamorig:Spine1",
                "mixamorig:Spine2",
                "mixamorig:Neck",
                "mixamorig:Head",
                "mixamorig:LeftShoulder",
                "mixamorig:LeftArm",
                "mixamorig:LeftForeArm",
                "mixamorig:LeftHand",
                "mixamorig:RightShoulder",
                "mixamorig:RightArm",
                "mixamorig:RightForeArm",
                "mixamorig:RightHand",
                "mixamorig:LeftUpLeg",
                "mixamorig:LeftLeg",
                "mixamorig:LeftFoot",
                "mixamorig:LeftToeBase",
                "mixamorig:RightUpLeg",
                "mixamorig:RightLeg",
                "mixamorig:RightFoot",
                "mixamorig:RightToeBase",
            ]
        )
        self.assertEqual(name, "mixamo")
        self.assertGreater(confidence, 0.9)

    def test_an_unrecognisable_skeleton_is_admitted_rather_than_guessed(self):
        name, confidence = identify_source_skeleton(["a", "b", "c"])
        self.assertIsNone(name)
        self.assertLess(confidence, 0.6)

    def test_bvh_hierarchy_is_read_without_blender(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "walk.bvh"
            clip.write_text(_MIXAMO_BVH, encoding="utf-8")
            report = identify_motion_file(clip)
        self.assertEqual(report["format"], "bvh")
        self.assertEqual(report["bone_count"], 3)


#: A three-bone Mixamo-named BVH. Short on purpose: identification reads the
#: hierarchy only, so the sample block never has to be realistic.
_MIXAMO_BVH = """HIERARCHY
ROOT mixamorig:Hips
{
  OFFSET 0 0 0
  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation
  JOINT mixamorig:Spine
  {
    OFFSET 0 10 0
    CHANNELS 3 Zrotation Xrotation Yrotation
    JOINT mixamorig:Head
    {
      OFFSET 0 50 0
      CHANNELS 3 Zrotation Xrotation Yrotation
      End Site
      {
        OFFSET 0 20 0
      }
    }
  }
}
MOTION
Frames: 1
Frame Time: 0.033333
0 0 0 0 0 0 0 0 0 0 0 0
"""


class TestExternalMotionSources(unittest.TestCase):
    """Bringing a clip in from Mixamo and friends when generation is not good
    enough."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aaagf_fetch_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_known_sources_declare_licence_and_access(self):
        sources = {entry["name"]: entry for entry in list_motion_sources()}
        self.assertIn("mixamo", sources)
        self.assertIn("cmu_bvh", sources)
        for entry in sources.values():
            self.assertIn(entry["access"], {"manual", "direct"})
            self.assertTrue(entry["licence"])
            self.assertTrue(entry["how_to_download"])

    def test_local_clip_is_ingested_with_provenance(self):
        clip = self.root / "downloaded.bvh"
        clip.write_text(_MIXAMO_BVH, encoding="utf-8")
        result = fetch_motion(
            source="mixamo",
            path=str(clip),
            dest_dir=str(self.root / "task"),
        )
        self.assertTrue(Path(result["motion_path"]).is_file())
        record = json.loads(
            Path(result["provenance_path"]).read_text(encoding="utf-8")
        )
        self.assertEqual(record["source"], "mixamo")
        self.assertTrue(record["licence"])
        self.assertEqual(record["nominal_units"], "centimetres")

    def test_a_zip_download_yields_its_single_clip(self):
        archive = self.root / "pack.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("clips/walk.bvh", _MIXAMO_BVH)
            bundle.writestr("readme.txt", "not a clip")
        result = fetch_motion(
            source="local",
            path=str(archive),
            dest_dir=str(self.root / "task"),
        )
        self.assertTrue(Path(result["motion_path"]).name == "walk.bvh")

    def test_an_ambiguous_archive_asks_which_clip(self):
        archive = self.root / "pack.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("walk.bvh", _MIXAMO_BVH)
            bundle.writestr("run.bvh", _MIXAMO_BVH)
        with self.assertRaisesRegex(ValueError, "pass member="):
            fetch_motion(
                source="local",
                path=str(archive),
                dest_dir=str(self.root / "task"),
            )

    def test_login_gated_sources_refuse_to_be_scraped(self):
        with self.assertRaises(PermissionError) as caught:
            fetch_motion(
                source="mixamo",
                url="https://www.mixamo.com/some/clip.fbx",
                dest_dir=str(self.root / "task"),
            )
        message = str(caught.exception)
        self.assertIn("Sign in at mixamo.com", message)
        self.assertIn("path=", message)

    def test_scale_is_measured_from_both_skeletons(self):
        clip = self.root / "walk.bvh"
        clip.write_text(_MIXAMO_BVH, encoding="utf-8")
        rig = self.root / "rig.txt"
        rig.write_text(
            "joints joint0 0 0 0\njoints joint1 0 0 1.8\nroot joint0\n",
            encoding="utf-8",
        )
        self.assertAlmostEqual(measure_bvh_extent(clip), 80.0, places=3)
        suggestion = suggest_global_scale(clip, rig)
        self.assertTrue(suggestion["confident"])
        self.assertAlmostEqual(
            suggestion["suggested_global_scale"],
            1.8 / 80.0,
            places=6,
        )

    def test_an_fbx_clip_cannot_be_measured_and_says_so(self):
        clip = self.root / "walk.fbx"
        clip.write_bytes(b"Kaydara FBX Binary  \x00" + bytes(32))
        rig = self.root / "rig.txt"
        rig.write_text(
            "joints joint0 0 0 0\njoints joint1 0 0 1.8\nroot joint0\n",
            encoding="utf-8",
        )
        suggestion = suggest_global_scale(clip, rig)
        self.assertFalse(suggestion["confident"])
        self.assertIsNone(suggestion["suggested_global_scale"])
        self.assertIn("centimetres", suggestion["reason"])


class TestRetargetFunction(unittest.TestCase):
    def test_source_extension_validation(self):
        self.assertEqual(normalise_source_ext("BVH"), ".bvh")
        self.assertEqual(normalise_source_ext(".fbx"), ".fbx")
        with self.assertRaisesRegex(ValueError, "source_ext"):
            normalise_source_ext(".glb")

    def test_mesh_extension_validation(self):
        for value in (".glb", "OBJ", ".gltf", ".ply", ".stl"):
            self.assertTrue(normalise_mesh_ext(value).startswith("."))
        with self.assertRaisesRegex(ValueError, "target mesh must be one of"):
            normalise_mesh_ext(".bvh")

    def test_missing_bpy_runtime_has_actionable_error(self):
        ensure_retarget_runtime.cache_clear()
        missing = str(_REPO_ROOT / "does_not_exist" / "python.exe")
        with self.assertRaisesRegex(
            RuntimeError,
            "A3GF_RETARGET_BPY_PYTHON",
        ):
            ensure_retarget_runtime(missing)

    def test_mapping_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mapping.json"
            path.write_text('{"bone_map": {"Hips": "joint0"}}')
            data = load_and_validate_mapping(path)
            self.assertEqual(data["bone_map"]["Hips"], "joint0")
            path.write_text('{"bone_map": []}')
            with self.assertRaisesRegex(ValueError, "bone_map"):
                load_and_validate_mapping(path)

    def test_auto_mapping_and_two_export_commands(self):
        module = importlib.import_module(
            "operators.gen_motion.funcs.retarget_motion"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = MotionRetargetFixture(root)

            def fake_run(
                _bpy_python,
                backend_module,
                _args,
                *,
                expected,
                device,
                verbose,
            ):
                self.assertEqual(device, "cpu")
                self.assertFalse(verbose)
                if backend_module.endswith("mapping_auto"):
                    expected[0].write_text(
                        json.dumps(stubs.retarget_mapping()),
                        encoding="utf-8",
                    )
                    return
                for path in expected:
                    if path.suffix == ".json":
                        path.write_text(
                            json.dumps(stubs.retarget_info(30)),
                            encoding="utf-8",
                        )
                    else:
                        path.write_bytes(
                            b"Kaydara FBX Binary  \x00" + bytes(32)
                        )

            with (
                mock.patch.object(
                    module,
                    "ensure_retarget_runtime",
                    return_value=sys.executable,
                ),
                mock.patch.object(
                    module,
                    "_run_module",
                    side_effect=fake_run,
                ) as run_module,
            ):
                result = retarget_motion(
                    bpy_python=sys.executable,
                    source_motion_path=str(fixture.source),
                    target_mesh_path=str(fixture.target),
                    target_rig_path=str(fixture.rig),
                    output_path=str(root / "retargeted.fbx"),
                    anim_only_output_path=str(root / "animation.fbx"),
                    mapping_path=None,
                    mapping_output_path=str(root / "mapping_out.json"),
                    info_output_path=str(root / "retarget_info.json"),
                )

            self.assertEqual(run_module.call_count, 3)
            modules = [
                call.args[1] for call in run_module.call_args_list
            ]
            self.assertTrue(modules[0].endswith("mapping_auto"))
            self.assertTrue(modules[1].endswith("world_delta"))
            self.assertTrue(modules[2].endswith("world_delta"))
            self.assertIn(
                "--anim-only",
                run_module.call_args_list[2].args[2],
            )
            for key in (
                "retargeted_fbx_path",
                "anim_only_fbx_path",
                "mapping_path",
                "retarget_info_path",
            ):
                self.assertTrue(Path(result[key]).is_file())


class TestGenMotionEvaluationPipeline(unittest.TestCase):
    def test_existing_artifacts_are_scored_without_generation(self):
        from pipeline.assets_gen.gen_motion.eval import evaluate_tasks
        from pipeline.common import paths

        game_id = "_motion_eval_test"
        run_id = "_test"
        with tempfile.TemporaryDirectory(prefix="aaagf_motion_eval_") as tmp:
            fixture = MotionRetargetFixture(Path(tmp))
            operator = GenMotionOperator(
                run_id=run_id,
                default_game_id=game_id,
                retarget_fn=stubs.stub_retarget_motion,
            )
            task = {
                **fixture.task(),
                "game_id": game_id,
                "task_id": "eval_task",
            }
            operator.run(task)
            tasks_path = Path(tmp) / "tasks.jsonl"
            tasks_path.write_text(json.dumps(task) + "\n", encoding="utf-8")
            try:
                scores = evaluate_tasks(
                    str(tasks_path),
                    game_filter=game_id,
                    run_id=run_id,
                )
                self.assertEqual(len(scores), 1)
                self.assertTrue(scores[0]["artifact_valid"])
                metrics_path = (
                    paths.eval_output_dir(
                        game_id,
                        "motion",
                        "eval_task",
                        run_id=run_id,
                        create=False,
                    )
                    / "metrics.json"
                )
                self.assertTrue(metrics_path.is_file())
            finally:
                shutil.rmtree(
                    paths.game_output_dir(game_id),
                    ignore_errors=True,
                )


_BPY_PYTHON = os.environ.get("A3GF_RETARGET_BPY_PYTHON")


@unittest.skipUnless(
    _BPY_PYTHON,
    "Set A3GF_RETARGET_BPY_PYTHON for the synthetic bpy integration test.",
)
class TestGenMotionSyntheticBpyIntegration(unittest.TestCase):
    """Run a generated one-bone asset through the real bpy subprocess."""

    game_id = "_motion_synthetic_integration"
    run_id = "_test"

    @classmethod
    def tearDownClass(cls):
        from pipeline.common import paths

        shutil.rmtree(paths.game_output_dir(cls.game_id), ignore_errors=True)

    def test_synthetic_pipeline(self):
        from pipeline.assets_gen.gen_motion.run import (
            generate,
            load_retarget_runtime,
            make_operator,
        )

        with tempfile.TemporaryDirectory(prefix="aaagf_motion_bpy_") as tmp:
            root = Path(tmp)
            source = root / "source.bvh"
            target = root / "target.glb"
            rig = root / "target_rig.txt"
            mapping = root / "mapping.json"

            source.write_text(
                "HIERARCHY\n"
                "ROOT Hips\n"
                "{\n"
                "  OFFSET 0 0 0\n"
                "  CHANNELS 6 Xposition Yposition Zposition "
                "Zrotation Xrotation Yrotation\n"
                "  End Site\n"
                "  {\n"
                "    OFFSET 0 1 0\n"
                "  }\n"
                "}\n"
                "MOTION\n"
                "Frames: 2\n"
                "Frame Time: 0.033333\n"
                "0 0 0 0 0 0\n"
                "0.1 0 0 5 0 0\n",
                encoding="utf-8",
            )
            subprocess.run(
                [
                    str(_BPY_PYTHON),
                    "-c",
                    (
                        "import trimesh; "
                        f"trimesh.creation.box().export({str(target)!r})"
                    ),
                ],
                check=True,
                capture_output=True,
                text=True,
                env=_retarget_subprocess_env(str(_BPY_PYTHON), "cpu"),
            )
            rig.write_text(
                "\n".join(
                    [
                        "joints joint0 0 0 0",
                        "root joint0",
                        *[f"skin {index} joint0 1.0" for index in range(8)],
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            mapping.write_text(
                json.dumps(
                    {
                        "root_bones": {
                            "source": "Hips",
                            "puppeteer": "joint0",
                        },
                        "bone_map": {"Hips": "joint0"},
                        "retarget_chains": {},
                    }
                ),
                encoding="utf-8",
            )

            runtime = load_retarget_runtime(str(_BPY_PYTHON), device="cpu")
            operator = make_operator(
                runtime,
                run_id=self.run_id,
                default_game_id=self.game_id,
            )
            result = generate(
                {
                    "game_id": self.game_id,
                    "task_id": "synthetic_retarget",
                    "task_type": "retarget",
                    "source_motion_path": str(source),
                    "target_glb_path": str(target),
                    "target_rig_path": str(rig),
                    "mapping_path": str(mapping),
                    "fps": 30,
                },
                operator,
            )
            for key in (
                "retargeted_fbx_path",
                "anim_only_fbx_path",
                "mapping_path",
                "retarget_info_path",
            ):
                path = Path(result[key])
                self.assertTrue(path.is_file(), key)
                self.assertGreater(path.stat().st_size, 0, key)
            self.assertEqual(result["task_kind"], "motion")
            self.assertTrue(
                (Path(result["output_dir"]) / "meta.json").is_file()
            )


_REAL_ENV = {
    "bpy_python": os.environ.get("A3GF_RETARGET_BPY_PYTHON"),
    "source_motion": os.environ.get("A3GF_RETARGET_SOURCE_MOTION"),
    "target_glb": os.environ.get("A3GF_RETARGET_TARGET_GLB"),
    "target_rig": os.environ.get("A3GF_RETARGET_TARGET_RIG"),
}
_REAL_READY = all(_REAL_ENV.values())


@unittest.skipUnless(
    _REAL_READY,
    "Set A3GF_RETARGET_BPY_PYTHON, A3GF_RETARGET_SOURCE_MOTION, "
    "A3GF_RETARGET_TARGET_GLB and A3GF_RETARGET_TARGET_RIG for the real test.",
)
class TestGenMotionRealIntegration(unittest.TestCase):
    """Optional real bpy integration test using external, uncommitted assets."""

    game_id = "_motion_integration"
    run_id = "_test"

    @classmethod
    def tearDownClass(cls):
        from pipeline.common import paths

        shutil.rmtree(paths.game_output_dir(cls.game_id), ignore_errors=True)

    def test_real_pipeline(self):
        from pipeline.assets_gen.gen_motion.run import (
            generate,
            load_retarget_runtime,
            make_operator,
        )

        runtime = load_retarget_runtime(_REAL_ENV["bpy_python"], device="cpu")
        operator = make_operator(
            runtime,
            run_id=self.run_id,
            default_game_id=self.game_id,
        )
        task = {
            "game_id": self.game_id,
            "task_id": "real_retarget",
            "task_type": "retarget",
            "source_motion_path": _REAL_ENV["source_motion"],
            "target_glb_path": _REAL_ENV["target_glb"],
            "target_rig_path": _REAL_ENV["target_rig"],
            "mapping_path": os.environ.get("A3GF_RETARGET_MAPPING"),
            "fps": int(os.environ.get("A3GF_RETARGET_FPS", "30")),
        }
        result = generate(task, operator)
        for key in (
            "retargeted_fbx_path",
            "anim_only_fbx_path",
            "mapping_path",
            "retarget_info_path",
        ):
            path = Path(result[key])
            self.assertTrue(path.is_file(), key)
            self.assertGreater(path.stat().st_size, 0, key)
        self.assertTrue((Path(result["output_dir"]) / "meta.json").is_file())


_HUMANOID_ENV = {
    "puppeteer_root": os.environ.get("A3GF_PUPPETEER_MODEL_PATH"),
    "puppeteer_python": os.environ.get("A3GF_PUPPETEER_PYTHON"),
    "momask_root": os.environ.get("A3GF_MOMASK_MODEL_PATH"),
    "momask_python": os.environ.get("A3GF_MOMASK_PYTHON"),
    "bpy_python": os.environ.get("A3GF_RETARGET_BPY_PYTHON"),
    "target_glb": os.environ.get("A3GF_HUMANOID_TARGET_GLB"),
}


@unittest.skipUnless(
    all(_HUMANOID_ENV.values()),
    "Set the A3GF Puppeteer, MoMask, bpy and humanoid GLB environment "
    "variables for the complete real chain.",
)
class TestGenMotionRealHumanoidIntegration(unittest.TestCase):
    """Static GLB -> rig -> generated BVH -> FBX, using external weights."""

    game_id = "_motion_humanoid_integration"
    run_id = "_test"

    @classmethod
    def tearDownClass(cls):
        from pipeline.common import paths

        shutil.rmtree(paths.game_output_dir(cls.game_id), ignore_errors=True)

    def test_complete_humanoid_chain_and_fbx_reimport(self):
        from pipeline.assets_gen.gen_motion.run import (
            generate,
            load_momask_model,
            load_puppeteer_model,
            load_retarget_runtime,
            make_operator,
        )

        puppeteer = load_puppeteer_model(
            _HUMANOID_ENV["puppeteer_root"],
            python_bin=_HUMANOID_ENV["puppeteer_python"],
            device="cuda",
        )
        momask = load_momask_model(
            _HUMANOID_ENV["momask_root"],
            python_bin=_HUMANOID_ENV["momask_python"],
            device="cuda",
        )
        bpy_python = load_retarget_runtime(
            _HUMANOID_ENV["bpy_python"],
            device="cpu",
        )
        operator = make_operator(
            bpy_python,
            puppeteer_model=puppeteer,
            momask_model=momask,
            run_id=self.run_id,
            default_game_id=self.game_id,
        )
        try:
            result = generate(
                {
                    "game_id": self.game_id,
                    "task_id": "real_humanoid",
                    "task_type": "humanoid",
                    "target_glb_path": _HUMANOID_ENV["target_glb"],
                    "prompt": "A person walks forward and waves.",
                    "motion_length": 40,
                    "seed": 42,
                    "in_place": True,
                },
                operator,
            )
        finally:
            puppeteer.unload()
            momask.unload()

        for key in (
            "rig_path",
            "skeleton_path",
            "mesh_obj_path",
            "motion_bvh_path",
            "raw_motion_bvh_path",
            "ik_motion_bvh_path",
            "joints_npy_path",
            "preview_mp4_path",
            "retargeted_fbx_path",
            "anim_only_fbx_path",
            "mapping_path",
            "retarget_info_path",
        ):
            path = Path(result[key])
            self.assertTrue(path.is_file(), key)
            self.assertGreater(path.stat().st_size, 0, key)

        ffmpeg_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
        ffmpeg = Path(_HUMANOID_ENV["momask_python"]).with_name(ffmpeg_name)
        preview_frame = Path(result["output_dir"]) / "preview_frame.png"
        subprocess.run(
            [
                str(ffmpeg),
                "-y",
                "-v",
                "error",
                "-ss",
                "1.0",
                "-i",
                result["preview_mp4_path"],
                "-frames:v",
                "1",
                str(preview_frame),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        from PIL import Image
        import numpy as np

        pixels = np.asarray(Image.open(preview_frame).convert("RGB"))
        body = pixels[pixels.shape[0] // 10 :]
        colorful_pixels = np.ptp(body, axis=2) > 24
        self.assertGreater(
            int(np.count_nonzero(colorful_pixels)),
            200,
            "MoMask preview contains no visible colored skeleton below title",
        )

        report_path = Path(result["output_dir"]) / "fbx_inspection.json"
        subprocess.run(
            [
                str(bpy_python),
                "-m",
                "operators.gen_motion.funcs.retarget_utils.inspect_fbx",
                "--input",
                result["retargeted_fbx_path"],
                "--output",
                str(report_path),
            ],
            cwd=str(_REPO_ROOT),
            check=True,
            capture_output=True,
            text=True,
            env=_retarget_subprocess_env(str(bpy_python), "cpu"),
        )
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertTrue(report["valid"])
        self.assertGreater(report["mesh_count"], 0)
        self.assertGreater(report["armature_count"], 0)
        self.assertGreater(report["action_count"], 0)
        self.assertGreater(report["keyframe_count"], 0)
        self.assertEqual(report["fps"], 20)
        self.assertTrue(report.get("pose_animated", True))


@unittest.skipUnless(
    _BPY_PYTHON,
    "Set A3GF_RETARGET_BPY_PYTHON for the humanoid fixture bpy integration test.",
)
class TestGenMotionHumanoidFixtureBpyIntegration(unittest.TestCase):
    """
    Build a synthetic Mixamo-named walk, retarget it, then re-import the FBX
    through the Blender motion importer — the path a real asset takes.
    """

    game_id = "_motion_humanoid_fixture"
    run_id = "_test"

    @classmethod
    def tearDownClass(cls):
        from pipeline.common import paths

        shutil.rmtree(paths.game_output_dir(cls.game_id), ignore_errors=True)

    def test_fixture_retarget_and_blender_import(self):
        from pipeline.assets_gen.gen_motion.run import (
            generate,
            load_retarget_runtime,
            make_operator,
        )

        with tempfile.TemporaryDirectory(prefix="aaagf_mofix_") as tmp:
            root = Path(tmp)
            paths = test_rigging_retarget.build_all(root / "fixture", mesh_format=".glb")
            obj_mesh = test_rigging_retarget.build_mesh(root / "fixture" / "character.obj")
            obj_rig = test_rigging_retarget.build_rig(
                root / "fixture" / "character_obj_rig.txt",
                obj_mesh,
            )

            runtime = load_retarget_runtime(str(_BPY_PYTHON), device="cpu")
            operator = make_operator(
                runtime,
                run_id=self.run_id,
                default_game_id=self.game_id,
            )

            # GLB target
            glb_result = generate(
                {
                    "game_id": self.game_id,
                    "task_id": "fixture_glb",
                    "task_type": "retarget",
                    "source_motion_path": paths["motion_path"],
                    "target_mesh_path": paths["mesh_path"],
                    "target_rig_path": paths["rig_path"],
                    "fps": 30,
                },
                operator,
            )
            for key in (
                "retargeted_fbx_path",
                "anim_only_fbx_path",
                "mapping_path",
                "retarget_info_path",
            ):
                self.assertTrue(Path(glb_result[key]).is_file(), key)

            mapping = json.loads(
                Path(glb_result["mapping_path"]).read_text(encoding="utf-8")
            )
            self.assertGreaterEqual(len(mapping["bone_map"]), 15)
            self.assertEqual(
                mapping["root_bones"].get("source")
                or mapping["root_bones"].get("mixamo"),
                "mixamorig:Hips",
            )

            # OBJ target (same topology)
            obj_result = generate(
                {
                    "game_id": self.game_id,
                    "task_id": "fixture_obj",
                    "task_type": "retarget",
                    "source_motion_path": paths["motion_path"],
                    "target_mesh_path": str(obj_mesh),
                    "target_rig_path": str(obj_rig),
                    "fps": 30,
                },
                operator,
            )
            self.assertTrue(Path(obj_result["retargeted_fbx_path"]).is_file())

            inspect_report = Path(glb_result["output_dir"]) / "fbx_inspection.json"
            subprocess.run(
                [
                    str(runtime),
                    "-m",
                    "operators.gen_motion.funcs.retarget_utils.inspect_fbx",
                    "--input",
                    glb_result["retargeted_fbx_path"],
                    "--output",
                    str(inspect_report),
                ],
                cwd=str(_REPO_ROOT),
                check=True,
                capture_output=True,
                text=True,
                env=_retarget_subprocess_env(str(runtime), "cpu"),
            )
            inspection = json.loads(inspect_report.read_text(encoding="utf-8"))
            self.assertTrue(inspection["valid"])
            self.assertTrue(inspection["pose_animated"])
            self.assertTrue(inspection["skinned"])
            self.assertGreater(inspection["bone_count"], 10)
            self.assertGreater(inspection["height_m"], 1.0)
            self.assertLess(inspection["height_m"], 2.5)

            import_report = Path(glb_result["output_dir"]) / "blender_import.json"
            import_lib = Path(glb_result["output_dir"]) / "blender_lib"
            proc = subprocess.run(
                [
                    str(runtime),
                    str(
                        _REPO_ROOT
                        / "legacy_engine_adapters"
                        / "blender"
                        / "import_generated"
                        / "import_motion.py"
                    ),
                    "--src",
                    glb_result["retargeted_fbx_path"],
                    "--dest",
                    str(import_lib),
                    "--name",
                    "FixtureWalk",
                    "--report",
                    str(import_report),
                ],
                cwd=str(_REPO_ROOT),
                capture_output=True,
                text=True,
                env={
                    **_retarget_subprocess_env(str(runtime), "cpu"),
                    "AAAGF_BLENDER_EXIT_ON_DONE": "1",
                },
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=(proc.stdout or "")[-1500:] + (proc.stderr or "")[-1500:],
            )
            imported = json.loads(import_report.read_text(encoding="utf-8"))
            self.assertTrue(imported["ok"])
            self.assertTrue(imported["pose_animated"])
            self.assertEqual(imported["armature"], "FixtureWalk")


if __name__ == "__main__":
    unittest.main(verbosity=2)
