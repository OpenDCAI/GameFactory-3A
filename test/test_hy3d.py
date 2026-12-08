"""Offline TokenHub HY3D tests using the documented 3d_job responses."""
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

from models.gen_3d_object import Hunyuan3DModel
from pipeline.assets_gen.gen_3d_object import run

API = "https://tokenhub.tencentmaas.com/v1/api/3d"
GLB_URL = "https://test.cos.ap-guangzhou.tencentcos.cn/asset.glb?signature=test"
TASK_ID = "1472198765432100320"


class TestHY3D(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict("os.environ", {"TOKENHUB_API_KEY": "offline-key"},
                                       clear=True))
        transport = stack.enter_context(patch("requests.Session.request", autospec=True))
        transport.side_effect = self.request
        self.calls = []
        self.submit_status = 200
        self.download_status = 200
        self.state = "completed"
        self.job = {"object": "3d_job", "created_at": 1784884760, "request_id": "request-id"}
        self.assets = [
            {"type": "obj", "url": "https://example.com/asset.zip"},
            {"type": "glb", "url": GLB_URL, "preview_image_url": "https://example.com/preview.png"},
        ]
        self.glb = stubs.make_minimal_glb(triangles=3)

    def request(self, session, method, url, *, json, **kwargs):
        self.calls.append((method, url, json))
        if (method, url) == ("POST", API + "/submit"):
            self.assertEqual(session.headers["Authorization"], "Bearer offline-key")
            if self.submit_status != 200:
                return FakeResponse(self.submit_status, {"error": {"message": "Unavailable"}})
            return FakeResponse(200, {**self.job, "id": TASK_ID, "status": "queued"})
        if (method, url) == ("POST", API + "/query"):
            self.assertEqual(session.headers["Authorization"], "Bearer offline-key")
            response = {**self.job, "status": self.state}
            if self.state == "completed":
                response.update(completed_at=1784885898, data=self.assets)
            return FakeResponse(200, response)
        if (method, url) == ("GET", GLB_URL):
            self.assertNotIn("Authorization", session.headers)
            return FakeResponse(self.download_status, self.glb)
        self.fail(f"Unexpected HTTP request: {method} {url}")

    def model(self, **kwargs):
        return Hunyuan3DModel(device="cpu", cache_dir=self.root, timeout=0, **kwargs)

    def test_image_payload_and_cached_glb(self):
        image = stubs.make_ref_image(256)
        model = self.model()
        self.assertEqual(model.infer(image, prompt="图片描述", decimation_target=20_000,
                                     texture_size=2048), self.glb)
        self.assertEqual(self.calls, [
            ("POST", API + "/submit", {
                "model": "hy-3d-3.6", "face_count": 20_000, "tex_res": "2k",
                "image_base64": base64.b64encode(cloud_api.image_to_png_bytes(image)).decode(),
            }),
            ("POST", API + "/query", {"model": "hy-3d-3.6", "id": TASK_ID}),
            ("GET", GLB_URL, None),
        ])
        meta_path = next(self.root.glob("hy3d/*.meta.json"))
        self.assertEqual(json.loads(meta_path.read_text())["task_id"], TASK_ID)
        with patch.dict("os.environ", {}, clear=True):
            cached = self.model()
            self.assertEqual(cached.infer(image, seed=17, decimation_target=20_000,
                                          texture_size=2048), self.glb)
        self.assertTrue(cached.last_call_info["cached"])
        self.assertEqual(len(self.calls), 3)

    def test_text_pipeline_cli_uses_31_defaults_and_writes_meta(self):
        args = ["run.py", "--backend", "hy3d", "--ckpt", "hy-3d-3.1", "--device", "cpu",
                "--cache-dir", str(self.root), "--game", "hy3d_test", "--run-id", "offline",
                "--task-id", "text", "--prompt", "一把复古木椅"]
        with (patch.object(sys, "argv", args),
              patch.object(run.paths, "task_output_dir", return_value=self.root / "text")):
            run.main()
        self.assertEqual(self.calls[:2], [
            ("POST", API + "/submit", {"model": "hy-3d-3.1", "prompt": "一把复古木椅"}),
            ("POST", API + "/query", {"model": "hy-3d-3.1", "id": TASK_ID}),
        ])
        task_dir = self.root / "text"
        self.assertEqual((task_dir / "model.glb").read_bytes(), self.glb)
        meta = json.loads((task_dir / "meta.json").read_text())
        self.assertEqual(meta["prompt"], "一把复古木椅")
        self.assertEqual(meta["model_call"]["task_id"], TASK_ID)
        self.assertIn("ground_plate", meta)

    def test_operator_prefers_image_when_task_also_has_prompt(self):
        model = self.model()
        operator = run.make_operator(model, output_dir=str(self.root))
        image_path = self.root / "reference.png"
        stubs.make_ref_image(256).save(image_path)
        run.generate({"image_path": str(image_path), "prompt": "已有图片的说明",
                      "decimation_target": 15_000}, operator)
        payload = self.calls[0][2]
        self.assertEqual(payload.keys(), {"image_base64", "model", "face_count", "tex_res"})
        self.assertEqual(payload["face_count"], 15_000)

    def test_accepted_task_survives_timeout_and_download_error(self):
        self.state = "in_progress"
        with self.assertRaises(cloud_api.CloudTaskTimeout) as timeout:
            self.model().infer(prompt="一把木椅")
        self.assertEqual(timeout.exception.task_id, TASK_ID)
        self.assertEqual(len(list(self.root.glob("hy3d/pending/*.json"))), 1)

        self.state = "completed"
        self.download_status = 403
        with self.assertRaisesRegex(cloud_api.CloudAPIError, TASK_ID):
            self.model().infer(prompt="一把木椅")
        self.assertEqual(len(list(self.root.glob("hy3d/pending/*.json"))), 1)

        self.download_status = 200
        resumed = self.model()
        self.assertEqual(resumed.infer(prompt="一把木椅"), self.glb)
        self.assertTrue(resumed.last_call_info["resumed"])
        self.assertEqual(sum(url.endswith("/submit") for _, url, _ in self.calls), 1)
        self.assertEqual(list(self.root.glob("hy3d/pending/*.json")), [])

    def test_failed_task_stops_recovery_without_a_new_submit(self):
        self.state = "in_progress"
        with self.assertRaises(cloud_api.CloudTaskTimeout):
            self.model().infer(prompt="一把木椅")
        self.state = "failed"
        for _ in range(2):
            with self.assertRaisesRegex(cloud_api.CloudTaskFailed, "failed") as error:
                self.model().infer(prompt="一把木椅")
            self.assertEqual(error.exception.task_id, TASK_ID)
        self.assertEqual([url for _, url, _ in self.calls],
                         [API + "/submit", API + "/query", API + "/query"])

    def test_expired_checkpoint_stops_before_network(self):
        self.state = "in_progress"
        with self.assertRaises(cloud_api.CloudTaskTimeout):
            self.model().infer(prompt="一把木椅")
        (checkpoint,) = self.root.glob("hy3d/pending/*.json")
        record = json.loads(checkpoint.read_text())
        checkpoint.write_text(json.dumps({**record, "created_at": 0}))
        self.calls.clear()

        with self.assertRaisesRegex(cloud_api.CloudTaskFailed, "expired") as error:
            self.model().infer(prompt="一把木椅")
        self.assertEqual(error.exception.task_id, TASK_ID)
        self.assertTrue(checkpoint.exists())
        self.assertEqual(self.calls, [])

    def test_missing_glb_does_not_download_obj_or_cache_it(self):
        self.assets = self.assets[:1]
        with self.assertRaisesRegex(cloud_api.CloudAPIRequestError, "no GLB URL"):
            self.model().infer(prompt="一把木椅")
        self.assertEqual([url.rsplit("/", 1)[-1] for _, url, _ in self.calls],
                         ["submit", "query"])
        self.assertEqual(list(self.root.glob("hy3d/*.glb")), [])

    def test_submit_server_error_is_not_retried(self):
        self.submit_status = 503
        with self.assertRaises(cloud_api.CloudAPIServerError):
            self.model().infer(prompt="一把木椅")
        self.assertEqual(len(self.calls), 1)

    def test_rejects_unsupported_options_before_transport(self):
        with self.assertRaisesRegex(ValueError, "--low-poly"):
            self.model(low_poly=True)
        with self.assertRaisesRegex(ValueError, "output_format='glb'"):
            self.model(output_format="fbx")
        with self.assertRaisesRegex(ValueError, "between 3000 and 1500000"):
            self.model(model_path="hy-3d-3.1").infer(prompt="一把木椅", decimation_target=1000)
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(cloud_api.CloudAPIAuthError, "TOKENHUB_API_KEY"):
                self.model().infer(prompt="一把木椅")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
