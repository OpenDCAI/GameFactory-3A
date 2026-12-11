"""Offline HappyWan protocol, recovery, and task routing tests."""
from __future__ import annotations

import base64
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image
import requests

from models.common import cloud_api
from models.gen_cg_video import HappyWanModel, VideoGenerationInput
from pipeline.assets_gen.gen_cg_video import run


MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isomfixture"
KEY = "fixture-paid-key"
URL = "https://results.example/video.mp4?Signature=fixture-signature"


def _result(status="SUCCEEDED"):
    output = {"task_id": "task-1", "task_status": status}
    data = {"output": output}
    if status == "SUCCEEDED":
        output["video_url"] = URL
        data["usage"] = {"fps": 24, "output_video_duration": 2.0, "ratio": "16:9"}
    return data


class HappyWanModelTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": KEY}))
        self.calls = []
        self.responses = []
        self.enterContext(mock.patch.object(requests.Session, "request", autospec=True, side_effect=self.respond))
        self.red = Image.new("RGB", (320, 240), "red")
        self.blue = Image.new("RGB", (320, 240), "blue")

    def respond(self, session, method, url, **kwargs):
        self.calls.append((method, url, dict(session.headers), kwargs.get("json")))
        if "Authorization" in session.headers:
            self.assertIs(kwargs.get("allow_redirects"), False)
        self.assertTrue(self.responses, "Unexpected HTTP request")
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        response = requests.Response()
        response.url = url
        response.status_code, body = result if isinstance(result, tuple) else (200, result)
        response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return response

    def model(self, checkpoint="happywan", **options):
        options = {
            "workspace_id": "llm-fixture", "region": "cn-beijing", "cache_dir": self.root / "cache",
            "max_retries": 0, "poll_interval": 0.001, **options,
        }
        model = HappyWanModel(checkpoint, **options)
        self.addCleanup(model.unload)
        return model

    def request(self, mode="text_to_video", **options):
        return VideoGenerationInput(mode, "A crane crosses the courtyard.", **{"duration_sec": 2, **options})

    def success(self, *before_success):
        self.responses.extend([_result("PENDING"), *before_success, _result(), MP4])

    def pending(self):
        return list((self.root / "cache" / "happywan" / "pending").glob("*.json"))

    def test_payload_and_media_order_for_all_four_modes(self):
        cases = (
            ("text_to_video", {}, [], []),
            ("first_frame_to_video", {"first_frame": self.red}, ["first_frame"], [self.red]),
            ("first_last_frame_to_video", {"first_frame": self.red, "last_frame": self.blue},
             ["first_frame", "last_frame"], [self.red, self.blue]),
            ("reference_to_video", {"reference_images": (self.blue, self.red)},
             ["reference_image", "reference_image"], [self.blue, self.red]),
        )
        model = self.model("happywan-prime", ratio="16:9", resolution="480p", generate_audio=False, watermark=True)
        for mode, inputs, roles, images in cases:
            with self.subTest(mode=mode):
                self.success()
                request = self.request(mode, duration_sec=5.0, seed=92, **inputs)
                self.assertEqual(model.infer(request), MP4)
                payload = self.calls[-3][3]
                self.assertEqual(payload["model"], "happywan-prime")
                self.assertEqual(payload["input"]["prompt"], request.prompt)
                self.assertEqual(payload["parameters"], {
                    "reference_task_type": "reference" if mode == "reference_to_video" else "auto",
                    "ratio": "adaptive" if "first_frame" in inputs else "16:9",
                    "duration": 5, "resolution": "480P", "audio": False,
                    "watermark": True, "output_format": "mp4",
                })
                self.assertIs(type(payload["parameters"]["duration"]), int)
                self.assertNotIn("seed", json.dumps(payload))
                self.assertEqual(model.last_call_info["seed_ignored"], 92)
                media = payload["input"].get("media", [])
                self.assertEqual([item["type"] for item in media], roles)
                for item, image in zip(media, images):
                    self.assertTrue(item["url"].startswith("data:image/png;base64,"))
                    with Image.open(BytesIO(base64.b64decode(item["url"].split(",", 1)[1]))) as decoded:
                        self.assertEqual(decoded.getpixel((0, 0)), image.getpixel((0, 0)))
                self.assertEqual("media" in payload["input"], bool(roles))

    def test_async_transport_download_and_network_free_cache_with_provenance(self):
        self.success(_result("PENDING"), _result("RUNNING"))
        first = self.model()
        first.infer_and_save(self.request(), str(self.root / "first.mp4"))
        endpoint = "https://llm-fixture.cn-beijing.maas.aliyuncs.com/api/v1"
        self.assertEqual([method for method, *_ in self.calls], ["POST", "GET", "GET", "GET", "GET"])
        self.assertEqual(self.calls[0][1], endpoint + "/services/aigc/video-generation/video-synthesis")
        self.assertEqual(self.calls[0][2]["X-DashScope-Async"], "enable")
        self.assertEqual(self.calls[0][2]["Content-Type"], "application/json")
        for method, url, headers, _ in self.calls[:-1]:
            self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
            if method == "GET":
                self.assertEqual(url, endpoint + "/tasks/task-1")
        self.assertEqual(self.calls[-1][1], URL)
        self.assertNotIn("Authorization", self.calls[-1][2])
        self.assertEqual(self.pending(), [])
        with mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
            second = self.model()
            second.infer_and_save(self.request(seed=7), str(self.root / "copy.mp4"))
        self.assertEqual(len(self.calls), 5)
        self.assertEqual((self.root / "copy.mp4").read_bytes(), MP4)
        key = first.last_call_info["cache_key"]
        provenance = json.loads((self.root / "cache" / "happywan" / f"{key}.meta.json").read_text())
        self.assertEqual(provenance["task_id"], "task-1")
        self.assertEqual(provenance["usage"], first.last_call_info["usage"])
        self.assertEqual(second.last_call_info["cache_key"], key)
        self.assertNotIn("task_id", second.last_call_info)
        self.assertTrue(second.last_call_info["cached"])
        self.assertFalse(second.last_call_info["resumed"])

    def test_cache_identity_separates_checkpoints_workspace_options_and_image_order(self):
        request = self.request("reference_to_video", reference_images=(self.blue, self.red))
        variants = (
            (self.model(), request),
            (self.model("happywan-prime"), request),
            (self.model(workspace_id="llm-other"), request),
            (self.model(watermark=True), request),
            (self.model(), self.request("reference_to_video", reference_images=(self.red, self.blue))),
        )
        keys = set()
        for model, input_ in variants:
            self.success()
            model.infer(input_)
            keys.add(model.last_call_info["cache_key"])
        self.assertEqual(len(keys), len(variants))
        self.assertEqual([payload["model"] for method, _, _, payload in self.calls if method == "POST"],
                         ["happywan", "happywan-prime", "happywan", "happywan", "happywan"])

    def test_duration_options_and_images_fail_before_network(self):
        model = self.model()
        for duration in (1, 2.5, 46, float("nan"), float("inf")):
            with self.subTest(duration=duration), self.assertRaisesRegex(ValueError, "integer from 2 to 45"):
                model.infer(self.request(duration_sec=duration))
        for options in ({"ratio": "2:1"}, {"resolution": "4K"}, {"workspace_id": "somewhere.example"},
                        {"region": "test-region"}, {"checkpoint": "happywan-prime-us"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.model(**options)
        for image in (Image.new("RGB", (239, 300)), Image.new("RGB", (250, 2010)),
                      Image.new("RGB", (8001, 240))):
            with self.assertRaisesRegex(ValueError, "per side"):
                model.infer(self.request("first_frame_to_video", first_frame=image))
        with self.assertRaisesRegex(ValueError, "at most 50"):
            model.infer(self.request("reference_to_video", reference_images=(self.blue,) * 51))
        with mock.patch.object(cloud_api, "image_to_png_bytes", return_value=b"x" * 30_000_001):
            with self.assertRaisesRegex(ValueError, "30 MB"):
                model.infer(self.request("first_frame_to_video", first_frame=self.blue))
        with self.assertRaises(ValueError):
            self.request("first_frame_to_video", last_frame=self.red)
        self.assertEqual(self.calls, [])

    def test_poll_timeout_recovers_same_task_in_fresh_instance(self):
        self.responses.extend([_result("PENDING"), _result("RUNNING")])
        with mock.patch.object(cloud_api.time, "time", side_effect=[100, 101, 102, 103, 104]):
            with self.assertRaises(cloud_api.CloudTaskTimeout) as error:
                self.model(timeout=0.01).infer(self.request())
        self.assertEqual(error.exception.task_id, "task-1")
        pending = self.pending()[0]
        record = json.loads(pending.read_text())
        record["created_at"] = cloud_api.time.time()
        pending.write_text(json.dumps(record))
        self.responses.extend([_result(), MP4])
        model = self.model()
        model.infer(self.request())
        self.assertEqual([method for method, *_ in self.calls], ["POST", "GET", "GET", "GET"])
        self.assertTrue(model.last_call_info["resumed"])
        self.assertEqual(self.pending(), [])

    def test_failed_download_preserves_task_and_redacts_secrets(self):
        self.responses.extend([_result("PENDING"), _result(), (500, {"message": KEY + URL})])
        with self.assertRaises(cloud_api.CloudAPIError) as error:
            self.model().infer(self.request())
        self.assertEqual(error.exception.task_id, "task-1")
        self.assertNotIn(KEY, str(error.exception))
        self.assertNotIn("fixture-signature", str(error.exception))
        self.assertEqual(len(self.pending()), 1)
        self.responses.extend([_result(), MP4])
        model = self.model()
        model.infer(self.request())
        self.assertTrue(model.last_call_info["resumed"])
        self.assertEqual(sum(method == "POST" for method, *_ in self.calls), 1)

    def test_save_failure_keeps_pending_until_artifact_and_cache_are_written(self):
        self.success()
        real_write = cloud_api._atomic_write
        output = self.root / "video.mp4"

        def fail_output(path, data):
            if path == output:
                raise OSError("output could not be written")
            real_write(path, data)

        with mock.patch.object(cloud_api, "_atomic_write", side_effect=fail_output):
            with self.assertRaisesRegex(OSError, "output could not"):
                self.model().infer_and_save(self.request(), str(output))
        self.assertEqual(len(self.pending()), 1)
        self.assertEqual(list((self.root / "cache").rglob("*.mp4")), [])
        self.responses.extend([_result(), MP4])
        self.model().infer_and_save(self.request(), str(output))
        self.assertEqual(output.read_bytes(), MP4)
        self.assertEqual(self.pending(), [])
        self.assertEqual(sum(method == "POST" for method, *_ in self.calls), 1)

    def test_terminal_states_block_repeated_paid_submission(self):
        model = self.model()
        for duration, status in enumerate(("FAILED", "CANCELED", "UNKNOWN"), 2):
            with self.subTest(status=status):
                self.responses.extend([_result("PENDING"), _result(status)])
                request = self.request(duration_sec=duration)
                for _ in range(2):
                    with self.assertRaisesRegex(cloud_api.CloudTaskFailed, status):
                        model.infer(request)
        self.assertEqual([method for method, *_ in self.calls], ["POST", "GET"] * 3)

    def test_expired_checkpoint_is_not_queried_or_resubmitted(self):
        self.responses.extend([_result("PENDING"), requests.ConnectionError("fixture")])
        with self.assertRaises(cloud_api.CloudAPIError):
            self.model().infer(self.request())
        pending = self.pending()[0]
        record = json.loads(pending.read_text())
        record["created_at"] -= 25 * 60 * 60
        pending.write_text(json.dumps(record))
        with self.assertRaisesRegex(cloud_api.CloudTaskFailed, "expired"):
            self.model().infer(self.request())
        self.assertEqual([method for method, *_ in self.calls], ["POST", "GET"])

    def test_submit_timeout_or_invalid_reply_blocks_repeat_across_instances(self):
        uncertain = (requests.Timeout(KEY), {"output": {}}, (502, b"bad gateway"), (307, b"redirect"))
        for duration, result in enumerate(uncertain, 2):
            with self.subTest(result=type(result)):
                self.responses.append(result)
                request = self.request(duration_sec=duration)
                for _ in range(2):
                    with self.assertRaises(cloud_api.CloudAPIError) as error:
                        self.model(max_retries=2).infer(request)
                    self.assertIn("Checkpoint", str(error.exception))
                    self.assertNotIn(KEY, str(error.exception))
        self.assertEqual([method for method, *_ in self.calls], ["POST"] * len(uncertain))

    def test_explicit_validation_rejection_allows_a_corrected_credential_to_retry(self):
        self.responses.append((401, {"code": "InvalidApiKey", "message": KEY}))
        with self.assertRaises(cloud_api.CloudAPIAuthError) as error:
            self.model().infer(self.request())
        self.assertNotIn(KEY, str(error.exception))
        self.assertEqual(self.pending(), [])
        self.success()
        self.model().infer(self.request())
        self.assertEqual(sum(method == "POST" for method, *_ in self.calls), 2)

    def test_cli_single_task_reaches_operator_and_writes_canonical_metadata(self):
        from common import paths

        first = self.root / "first.png"
        last = self.root / "last.png"
        self.red.save(first)
        self.blue.save(last)
        self.success()
        argv = [
            "run.py", "--backend", "happywan", "--ckpt", "happywan-prime",
            "--happywan-workspace-id", "llm-fixture", "--happywan-region", "cn-beijing",
            "--cache-dir", str(self.root / "cache"), "--game", "demo", "--run-id", "smoke",
            "--task-id", "cutscene", "--mode", "first_last_frame_to_video",
            "--first-frame", str(first), "--last-frame", str(last), "--duration-sec", "2",
            "--prompt", "Cross the court.", "--resolution", "480P", "--ratio", "16:9",
        ]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(paths, "OUTPUT_ROOT", self.root):
            with mock.patch("sys.stdout", new=StringIO()):
                run.main()
        output = self.root / "demo/smoke/assets/cg_video/cutscene"
        self.assertEqual((output / "video.mp4").read_bytes(), MP4)
        meta = json.loads((output / "meta.json").read_text())
        self.assertEqual(meta["model_call"]["model"], "happywan-prime")
        self.assertEqual(meta["model_call"]["parameters"]["ratio"], "adaptive")
        self.assertEqual(meta["first_frame_path"], str(first))


class HappyWanRoutingTests(unittest.TestCase):
    def test_checkpoint_cli_precedence_and_existing_backend_defaults(self):
        cases = (
            ([], "seedance", run.DEFAULT_CKPT, "720p", "16:9", 3.0),
            (["--backend", "minimax-h3"], "minimax-h3", "MiniMax-Hailuo-2.3", "768P", None, 3.0),
            (["--backend", "happywan"], "happywan", "happywan-prime", "1080P", "adaptive", 15.0),
            (["--backend", "happywan", "--ckpt", "happywan", "--resolution", "720P", "--ratio", "4:3"],
             "happywan", "happywan", "720P", "4:3", 15.0),
        )
        for argv, backend, ckpt, resolution, ratio, interval in cases:
            with self.subTest(backend=backend, ckpt=ckpt), mock.patch.dict(os.environ, {"HAPPYWAN_MODEL": "happywan-prime"}, clear=True), \
                    mock.patch.object(sys, "argv", ["run.py", "--prompt", "A courtyard.", *argv]), \
                    mock.patch.object(run, "load_model") as load, mock.patch.object(run, "make_operator"), \
                    mock.patch.object(run, "generate"), mock.patch("sys.stdout", new=StringIO()):
                run.main()
                self.assertEqual(load.call_args.args, (ckpt,))
                self.assertEqual(load.call_args.kwargs["backend"], backend)
                self.assertEqual(load.call_args.kwargs["resolution"], resolution)
                self.assertEqual(load.call_args.kwargs.get("ratio"), ratio)
                self.assertEqual(load.call_args.kwargs["poll_interval"], interval)
        with mock.patch.dict(os.environ, {"HAPPYWAN_WORKSPACE_ID": "env-test", "HAPPYWAN_REGION": "ap-southeast-1"}, clear=True):
            self.assertEqual(run.resolve_ckpt("happywan", None), "happywan")
            model = run.load_model(run.resolve_ckpt("happywan", "happywan-prime"), backend="happywan",
                                   workspace_id="cli-test", region="cn-beijing")
            self.assertEqual(model.model_path, "happywan-prime")
            self.assertEqual(model.api_base, "https://cli-test.cn-beijing.maas.aliyuncs.com/api/v1")
            self.assertEqual(HappyWanModel().api_base, "https://env-test.ap-southeast-1.maas.aliyuncs.com/api/v1")

    def test_jsonl_guard_blocks_wrong_checkpoint_and_unsupported_media(self):
        model = HappyWanModel(workspace_id="llm-fixture")
        operator = mock.Mock(model=model)
        with tempfile.TemporaryDirectory() as tmp:
            task_file = Path(tmp) / "cg_tasks.jsonl"
            for fields, reason in (({"model": "happywan-prime"}, "declared HappyWan"),
                                   ({"reference_video_paths": ["test.mp4"]}, "reference_video_paths"),
                                   ({"reference_audio_paths": ["test.wav"]}, "reference_audio_paths")):
                task_file.write_text(json.dumps({"game_id": "game_demo", "task_id": "clip_01", **fields}) + "\n")
                with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, reason):
                    run.run_from_jsonl(str(task_file), operator)
            operator.model = mock.Mock(model_path="seedance")
            with self.assertRaisesRegex(ValueError, "declared HappyWan"):
                run.generate({"model": "happywan-prime"}, operator)
        operator.run.assert_not_called()

    def test_cli_task_fields_follow_shared_happywan_checkpoint_selection(self):
        prime = mock.Mock(model=HappyWanModel("happywan-prime", workspace_id="llm-fixture"))
        run.generate({"backend": "happywan", "model": "happywan-prime"}, prime)
        run.generate({"backend": "happywan"}, prime)
        run.generate({"model": "happywan-prime"}, prime)
        with self.assertRaisesRegex(ValueError, "Conflicting HappyWan"):
            run.generate({"backend": "happywan-prime", "model": "happywan"}, prime)
        self.assertEqual(prime.run.call_count, 3)

    def test_director_profile_and_validator(self):
        director = Path(__file__).resolve().parents[1] / "agent_skills/asset_qa/cg_video/game-cg-director"
        validate = runpy.run_path(str(director / "scripts/validate_output.py"))["validate"]
        valid = {"mode": "reference_to_video", "task_id": "clip_01", "scene": "cutscene", "duration_sec": 5.0,
                 "aspect_ratio": "16:9", "prompt": "Follow the rider in Image 1.", "reference_image_paths": ["rider.png"],
                 "meta": {"skill": "game-cg-director", "defaults_applied": []}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "task.json"
            for model in ("seedance", "happywan", "happywan-prime"):
                path.write_text(json.dumps({**valid, "model": model}))
                self.assertEqual(validate(path), [], model)
            for fields, reason in (({"duration_sec": 5.2}, "whole seconds"), ({"duration_sec": 50}, "maximum 45"),
                                   ({"aspect_ratio": "2:1"}, "aspect_ratio"), ({"reference_video_paths": ["x.mp4"]}, "reference_video_paths"),
                                   ({"reference_audio_paths": ["x.wav"]}, "reference_audio_paths"),
                                   ({"reference_image_paths": [f"{i}.png" for i in range(51)]}, "maximum is 50")):
                with self.subTest(fields=fields):
                    path.write_text(json.dumps({**valid, "model": "happywan-prime", **fields}))
                    self.assertIn(reason, " ".join(validate(path)))
            self.assertIn("otherwise use `h3`", (director / "SKILL.md").read_text())
