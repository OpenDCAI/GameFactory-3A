"""Offline tests for the Hi3D TokenHub backend and its pipeline entry point."""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_api_3d_object import FakeResponse, cloud_api, stubs

from models.gen_3d_object import Hi3DModel
from pipeline.assets_gen.gen_3d_object import run
from pipeline.assets_gen.gen_3d_scene import run as scene_run
from pipeline.common import paths as legacy_paths

API = "https://tokenhub.tencentmaas.com/v1/api/3d"
GLB_URL = "https://example.com/hi3d.glb?signature=test"
TASK_ID = "hi3d-task-id"


class TestHi3D(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict("os.environ", {"TOKENHUB_API_KEY": "offline-key"},
                                       clear=True))
        transport = stack.enter_context(patch("requests.Session.request", autospec=True))
        transport.side_effect = self.request
        self.calls = []
        self.job = {"object": "3d_job", "created_at": 1787890699, "request_id": "request-id"}
        self.submit_response = FakeResponse(200, {**self.job, "id": TASK_ID, "status": "queued"})
        self.state = "completed"
        self.query_error = None
        self.download_status = 200
        self.glb = stubs.make_minimal_glb(triangles=3)
        self.credits = 45
        self.image = stubs.make_ref_image(256)

    def request(self, session, method, url, *, json, **kwargs):
        self.calls.append((method, url, json))
        if (method, url) == ("POST", API + "/submit"):
            self.assertEqual(session.headers["Authorization"], "Bearer offline-key")
            return self.submit_response
        if (method, url) == ("POST", API + "/query"):
            self.assertEqual(session.headers["Authorization"], "Bearer offline-key")
            if self.query_error:
                return FakeResponse(200, {"error": {"type": "api_error", "code": self.query_error}})
            response = {**self.job, "status": self.state}
            if self.state == "completed":
                response.update(completed_at=1787892116, result_credit_consumed=self.credits,
                                data={"url": GLB_URL, "cover_url": "https://example.com/cover.png"})
            return FakeResponse(200, response)
        if (method, url) == ("GET", GLB_URL):
            self.assertNotIn("Authorization", session.headers)
            return FakeResponse(self.download_status, self.glb)
        self.fail(f"Unexpected HTTP request: {method} {url}")

    def model(self, **kwargs):
        return Hi3DModel(device="cpu", cache_dir=self.root, timeout=0, **kwargs)

    def test_pipeline_submits_textured_glb_and_caches_it(self):
        image_path = self.root / "reference.png"
        self.image.save(image_path)
        task_dir = self.root / "output"
        args = ["run.py", "--backend", "hi3d", "--device", "cpu", "--image", str(image_path),
                "--decimation-target", "20000", "--cache-dir", str(self.root),
                "--game", "hi3d_test", "--run-id", "offline"]
        with (patch.object(sys, "argv", args),
              patch.object(run.paths, "task_output_dir", return_value=task_dir)):
            run.main()
        self.assertEqual(self.calls, [
            ("POST", API + "/submit", {
                "model": "hi3d-3.0", "request_type": 3, "resolution": "2048quality", "format": 2,
                "image_base64": base64.b64encode(
                    cloud_api.image_to_png_bytes(self.image.convert("RGBA"))).decode("ascii"),
            }),
            ("POST", API + "/query", {"model": "hi3d-3.0", "id": TASK_ID}),
            ("GET", GLB_URL, None),
        ])
        self.assertEqual((task_dir / "model.glb").read_bytes(), self.glb)
        meta = json.loads((task_dir / "meta.json").read_text())
        self.assertEqual(meta["model_call"]["credits"], 45)
        self.assertEqual(meta["model_call"]["task_id"], TASK_ID)
        self.assertEqual(meta["model_call"]["resolution"], "2048quality")
        self.assertIn("ground_plate", meta)
        cache_meta = next(self.root.glob("hi3d/*.meta.json"))
        self.assertEqual(json.loads(cache_meta.read_text())["credits"], 45)

        with patch.dict("os.environ", {}, clear=True):
            cached = self.model()
            self.assertEqual(cached.infer(self.image.convert("RGBA")), self.glb)
        self.assertTrue(cached.last_call_info["cached"])
        self.assertEqual(cached.last_call_info["resolution"], "2048quality")
        self.assertEqual(len(self.calls), 3)

    def test_scene_pipeline_defaults_to_master_and_saves_glb_unchanged(self):
        self.glb = stubs.make_textured_glb()
        self.credits = 145
        image_path = self.root / "room.png"
        image = self.image.convert("RGBA")
        image.putpixel((0, 0), (50, 100, 200, 0))
        image.save(image_path)
        task_dir = self.root / "scene"
        args = ["run.py", "--backend", "hi3d", "--device", "cpu", "--image", str(image_path),
                "--cache-dir", str(self.root),
                "--game", "hi3d_test", "--run-id", "offline", "--task-id", "room"]
        with (patch.object(sys, "argv", args),
              patch.object(scene_run.paths, "task_output_dir", return_value=task_dir),
              patch.object(scene_run, "load_sky_model", side_effect=AssertionError("sky stage"))):
            scene_run.main()
        self.assertEqual(self.calls, [
            ("POST", API + "/submit", {
                "model": "hi3d-3.0", "request_type": 3, "resolution": "2048master", "format": 2,
                "image_base64": base64.b64encode(cloud_api.image_to_png_bytes(image)).decode(),
            }),
            ("POST", API + "/query", {"model": "hi3d-3.0", "id": TASK_ID}),
            ("GET", GLB_URL, None),
        ])
        self.assertEqual((task_dir / "scene.glb").read_bytes(), self.glb)
        self.assertEqual(sorted(p.name for p in task_dir.iterdir()), ["meta.json", "scene.glb"])
        meta = json.loads((task_dir / "meta.json").read_text())
        self.assertEqual(meta["task_kind"], "3d_scene")
        self.assertEqual(meta["num_frames"], 0)
        self.assertEqual(meta["model_call"]["resolution"], "2048master")
        self.assertEqual(meta["model_call"]["credits"], 145)

    def test_scene_jsonl_accepts_quality_override_and_writes_summary(self):
        image_path = self.root / "room.png"
        self.image.save(image_path)
        tasks = self.root / "tasks.jsonl"
        tasks.write_text(json.dumps({"game_id": "hi3d_test", "task_id": "room",
                                     "image_path": str(image_path)}) + "\n")
        args = ["run.py", "--backend", "hi3d", "--device", "cpu", "--tasks", str(tasks),
                "--hi3d-resolution", "2048quality", "--cache-dir", str(self.root),
                "--run-id", "offline"]
        self.assertIs(scene_run.paths, legacy_paths)
        with (patch.object(sys, "argv", args),
              patch.object(legacy_paths, "OUTPUT_ROOT", self.root)):
            scene_run.main()
            summary_path = scene_run.paths.results_summary_path("hi3d_test", "3d_scene", "offline")
        self.assertEqual(self.calls[0][2]["resolution"], "2048quality")
        (result,) = json.loads(summary_path.read_text())
        self.assertEqual(result["task_id"], "room")
        self.assertEqual(result["num_frames"], 0)
        glb = Path(result["glb_path"])
        self.assertEqual(glb.read_bytes(), self.glb)
        meta = json.loads(glb.with_name("meta.json").read_text())
        self.assertEqual(meta["model_call"]["resolution"], "2048quality")

    def test_injected_scene_model_writes_glb_without_a_video_stage(self):
        operator = scene_run.make_operator(self.model(), output_dir=str(self.root))
        result = operator.run({"task_id": "direct", "image": self.image})
        self.assertEqual(Path(result["glb_path"]).read_bytes(), self.glb)
        self.assertEqual(result["num_frames"], 0)
        self.assertIsNone(result["points_path"])

    def test_scene_loader_defaults_to_master(self):
        model, video_model = scene_run.load_model("hi3d-3.0", device="cpu", backend="hi3d")
        self.assertEqual(model.resolution, "2048master")
        self.assertIsNone(video_model)
        self.assertEqual(self.calls, [])

    def test_modes_keep_separate_pending_tasks_and_cache_entries(self):
        modes = ("2048quality", "2048master")
        ids = dict(zip(modes, (TASK_ID, "master-task-id")))
        self.state = "in_progress"
        for mode in modes:
            self.submit_response = FakeResponse(200, {**self.job, "id": ids[mode], "status": "queued"})
            with self.assertRaises(cloud_api.CloudTaskTimeout) as timeout:
                self.model(resolution=mode).infer(self.image)
            self.assertEqual(timeout.exception.task_id, ids[mode])
        self.assertEqual(len(list(self.root.glob("hi3d/pending/*.json"))), 2)
        self.assertEqual([payload["resolution"] for _, url, payload in self.calls
                          if url.endswith("/submit")], list(modes))

        self.state = "completed"
        self.calls.clear()
        glbs = dict(zip(modes, (self.glb, stubs.make_textured_glb())))
        for mode in modes:
            self.glb = glbs[mode]
            model = self.model(resolution=mode)
            self.assertEqual(model.infer(self.image), glbs[mode])
            self.assertTrue(model.last_call_info["resumed"])
            self.assertEqual(model.last_call_info["task_id"], ids[mode])
        self.assertEqual([url for _, url, _ in self.calls], [API + "/query", GLB_URL] * 2)
        self.assertEqual([payload["id"] for _, url, payload in self.calls
                          if url.endswith("/query")], list(ids.values()))
        self.assertEqual(list(self.root.glob("hi3d/pending/*.json")), [])

        self.calls.clear()
        with patch.dict("os.environ", {}, clear=True):
            for mode in modes:
                model = self.model(resolution=mode)
                self.assertEqual(model.infer(self.image), glbs[mode])
                self.assertTrue(model.last_call_info["cached"])
                self.assertEqual(model.last_call_info["resolution"], mode)
        self.assertEqual(self.calls, [])
        self.assertEqual({json.loads(p.read_text())["resolution"]
                          for p in self.root.glob("hi3d/*.meta.json")}, set(modes))

    def test_remembers_task_after_timeout_and_download_failure(self):
        self.state = "processing"
        with self.assertRaises(cloud_api.CloudTaskTimeout) as timeout:
            self.model().infer(self.image)
        self.assertEqual(timeout.exception.task_id, TASK_ID)
        (checkpoint,) = self.root.glob("hi3d/pending/*.json")
        self.assertEqual(json.loads(checkpoint.read_text())["task_id"], TASK_ID)

        self.state = "completed"
        self.download_status = 403
        with self.assertRaisesRegex(cloud_api.CloudAPIError, TASK_ID):
            self.model().infer(self.image)
        self.assertTrue(checkpoint.exists())

        self.download_status = 200
        model = self.model()
        self.assertEqual(model.infer(self.image), self.glb)
        self.assertTrue(model.last_call_info["resumed"])
        self.assertEqual(sum(url.endswith("/submit") for _, url, _ in self.calls), 1)
        self.assertFalse(checkpoint.exists())

    def test_failed_or_expired_task_stops_recovery_without_a_new_submit(self):
        for seed, state, code, reason in (
            (0, "failed", None, "failed"),
            (1, "processing", "FailedOperation.GenerateFailed", "failed"),
            (2, "processing", "FailedOperation.JobNotExist", "expired or invalid"),
        ):
            with self.subTest(state=state, code=code):
                self.calls.clear()
                self.state, self.query_error = state, code
                image = stubs.make_ref_image(256, seed=seed)
                for _ in range(2):
                    with self.assertRaisesRegex(cloud_api.CloudTaskFailed, reason) as error:
                        self.model().infer(image)
                    self.assertEqual(error.exception.task_id, TASK_ID)
                self.assertEqual([url for _, url, _ in self.calls],
                                 [API + "/submit", API + "/query"])

    def test_submit_error_is_not_retried(self):
        for status, body, error in (
            (503, {"error": {"message": "Unavailable"}}, cloud_api.CloudAPIServerError),
            (200, {"error": {"code": "FailedOperation.BalanceNotEnough",
                            "type": "api_error", "message": "Balance not enough"}},
             cloud_api.CloudAPIQuotaError),
        ):
            with self.subTest(status=status):
                self.calls.clear()
                self.submit_response = FakeResponse(status, body)
                with self.assertRaises(error):
                    self.model().infer(self.image)
                self.assertEqual(len(self.calls), 1)

    def test_invalid_download_does_not_enter_cache(self):
        self.glb = b"not a GLB"
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "Invalid TokenHub Hi3D GLB"):
            self.model().infer(self.image)
        self.assertEqual(list(self.root.glob("hi3d/*.glb")), [])
        self.assertEqual(len(list(self.root.glob("hi3d/pending/*.json"))), 1)

    def test_rejects_unsupported_inputs_before_network(self):
        with self.assertRaisesRegex(ValueError, "hi3d-3.0"):
            self.model(model_path="hi3d-2.1")
        with self.assertRaisesRegex(ValueError, "output_format='glb'"):
            self.model(output_format="obj")
        with self.assertRaisesRegex(ValueError, "--low-poly"):
            self.model(low_poly=True)
        with self.assertRaisesRegex(ValueError, "2048quality or 2048master"):
            self.model(resolution="2048flash")
        with self.assertRaisesRegex(ValueError, "single reference image"):
            self.model().infer()
        with (patch.dict("os.environ", {}, clear=True),
              self.assertRaisesRegex(cloud_api.CloudAPIAuthError, "TOKENHUB_API_KEY")):
            self.model().infer(self.image)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
