"""Offline Rodin model, billing guard and 3D object runner tests."""
from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_api_3d_object import FakeResponse, cloud_api, stubs

from models.gen_3d_object import Hi3DModel, RodinModel
from pipeline.assets_gen.gen_3d_object import run

API = "https://api.hyper3d.com/api/v2"
TASK = "123e4567-e89b-12d3-a456-426614174000"
ASSET = "https://example.invalid/model.glb?signature=private"
SUBMITTED = {"uuid": TASK, "jobs": {"uuids": ["a", "b"], "subscription_key": "private-subscription"}, "consumed": 0.5}
DONE = {"jobs": [{"uuid": "a", "status": "Done"}, {"uuid": "b", "status": "Done"}]}
FILES = {"list": [{"name": "preview.png"}, {"name": "model.glb", "url": ASSET}]}


class TestRodin(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {}, clear=True))
        self.now = 0
        stack.enter_context(patch("time.monotonic", side_effect=lambda: self.now))
        self.sleep = stack.enter_context(patch("time.sleep", side_effect=self.advance))
        self.http = stack.enter_context(patch("requests.Session.request", autospec=True))
        self.http.side_effect = self.request
        self.image = stubs.make_ref_image(64)
        self.glb = stubs.make_textured_glb()
        self.replies = [SUBMITTED, DONE, FILES, self.glb]
        self.calls = []

    def advance(self, delay):
        self.now += delay

    def request(self, session, method, url, **kwargs):
        self.assertFalse(session.trust_env)
        self.assertFalse(kwargs["allow_redirects"])
        self.calls.append((method, url, kwargs, session.headers.get("Authorization")))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, FakeResponse) else FakeResponse(201, reply)

    def test_contract_and_missing_credentials(self):
        model = RodinModel(device="cpu", confirm_upload="trial")
        self.assertEqual(inspect.signature(model.infer_and_save),
                         inspect.signature(Hi3DModel().infer_and_save))
        model.unload()
        model.unload()
        for value in (None, "", "  \t"):
            if value is not None:
                os.environ["RODIN_API_KEY"] = value
            with self.assertRaisesRegex(cloud_api.CloudAPIAuthError, "RODIN_API_KEY.*https://"):
                model.infer(self.image)
            self.assertEqual(os.getenv("RODIN_API_KEY"), value)
        self.http.assert_not_called()

    def test_approval_must_match_current_source(self):
        for key, mode in (("offline", None), ("offline", "trial"), ("vibecoding", "personal")):
            os.environ["RODIN_API_KEY"] = key
            with self.assertRaisesRegex(ValueError, "--confirm-rodin-upload"):
                RodinModel(confirm_upload=mode).infer(self.image)
        self.http.assert_not_called()

    def test_cli_refuses_unapproved_upload(self):
        source = self.root / "source.png"
        self.image.save(source)
        os.environ["RODIN_API_KEY"] = "offline"
        args = ["run.py", "--backend", "rodin", "--image", str(source), "--out-dir", str(self.root)]
        with patch.object(sys, "argv", args), self.assertRaisesRegex(ValueError, "may spend credits"):
            run.main()
        self.http.assert_not_called()

    def test_default_does_not_select_rodin(self):
        os.environ["RODIN_API_KEY"] = "offline"
        with (patch.object(sys, "argv", ["run.py", "--image", "unused.png"]),
              patch.object(run, "load_model") as load, patch.object(run, "generate")):
            run.main()
        self.assertEqual(load.call_args.kwargs["backend"], "trellis2")
        self.http.assert_not_called()

    def test_pipeline_personal_upload_and_cache(self):
        source = self.root / "source.png"
        self.image.save(source)
        os.environ["RODIN_API_KEY"] = "  offline-secret  "
        args = ["run.py", "--image", str(source), "--backend", "rodin", "--device", "cpu",
                "--confirm-rodin-upload", "personal", "--game", "offline", "--seed", "7",
                "--cache-dir", str(self.root), "--decimation-target", "9000"]
        with (patch.object(sys, "argv", args),
              patch.object(run.paths, "task_output_dir", return_value=self.root),
              self.assertLogs("models.gen_3d_object.rodin_model", level="INFO") as logs):
            run.main()
        self.assertIn("may spend credits", logs.output[0])
        self.assertEqual([(m, u) for m, u, _, _ in self.calls], [
            ("POST", API + "/rodin"), ("POST", API + "/status"),
            ("POST", API + "/download"), ("GET", ASSET)])
        self.assertEqual([c[3] for c in self.calls], ["Bearer offline-secret"] * 3 + [None])
        upload = self.calls[0][2]
        self.assertEqual(upload["data"], {"tier": "Gen-2.5-Low", "geometry_file_format": "glb",
                                          "seed": 7, "mesh_mode": "Raw", "material": "PBR",
                                          "quality_override": 9000})
        self.assertEqual(upload["files"]["images"][1],
                         cloud_api.image_to_png_bytes(self.image.convert("RGBA")))
        self.assertEqual(self.calls[1][2]["json"], {"subscription_key": "private-subscription"})
        self.assertEqual(self.calls[2][2]["json"], {"task_uuid": TASK})
        # A UV-split cube has a legitimate bottom. Keep all faces and textures.
        self.assertEqual((self.root / "model.glb").read_bytes(), self.glb)
        record = json.loads((self.root / "meta.json").read_text())
        meta = record["model_call"]
        self.assertEqual(meta["triangles"], 12)
        self.assertIsNone(record["texture_size"])
        self.assertNotIn("ground_plate", record)
        self.assertEqual(next(self.root.glob("rodin/*.glb")).read_bytes(), self.glb)
        self.assertEqual((meta["task_id"], meta["credits"], meta["bytes"]), (TASK, 0.5, len(self.glb)))
        recorded = str(logs.output) + "".join(p.read_text() for p in self.root.rglob("*.json"))
        for sensitive in ("offline-secret", "private-subscription", ASSET):
            self.assertNotIn(sensitive, recorded)
        os.environ.clear()
        cached = RodinModel(cache_dir=self.root)
        self.assertEqual(cached.infer(self.image.convert("RGBA"), 7, 9000), self.glb)
        self.assertTrue(cached.last_call_info["cached"])
        with self.assertRaises(cloud_api.CloudAPIAuthError):
            cached.infer(self.image.convert("RGBA"), 8, 9000)
        self.assertEqual(len(self.calls), 4)

    def test_trial_frozen_across_polls_and_transient_errors(self):
        os.environ["RODIN_API_KEY"] = " vibecoding "
        self.replies[1:1] = [FakeResponse(429, {}, {"Retry-After": "12"}),
                             {"jobs": [{"uuid": "a", "status": "Done"}, {"uuid": "b", "status": "Waiting"}]}]
        self.sleep.side_effect = lambda _: os.environ.update(RODIN_API_KEY="offline")
        with self.assertLogs("models.gen_3d_object.rodin_model") as logs:
            self.assertEqual(RodinModel(confirm_upload="trial").infer(self.image), self.glb)
        self.assertIn("public trial", logs.output[0])
        self.assertEqual([c[3] for c in self.calls], ["Bearer vibecoding"] * 5 + [None])
        self.assertEqual([c[1] for c in self.calls].count(API + "/status"), 3)
        waits = [c.args[0] for c in self.sleep.call_args_list]
        self.assertEqual(waits[0], 5)
        self.assertIn(12, waits)
        self.assertIn(10, waits)

    def test_no_submission_retry_or_key_switch(self):
        for mode, key in (("trial", "vibecoding"), ("personal", "offline-secret")):
            os.environ["RODIN_API_KEY"] = key
            for response, error in (
                (FakeResponse(401, {"message": key}), cloud_api.CloudAPIAuthError),
                (FakeResponse(403, {"error": "API_INSUFFICIENT_FUNDS"}), cloud_api.CloudAPIQuotaError),
                ({"error": "API_INSUFFICIENT_FUNDS"}, cloud_api.CloudAPIQuotaError),
                (FakeResponse(500, {"message": key}), cloud_api.CloudAPIServerError),
                (FakeResponse(307, {}), cloud_api.CloudAPIError),
                (requests.Timeout(key), cloud_api.CloudAPIServerError),
            ):
                self.calls.clear()
                self.replies = [response]
                with self.assertRaises(error) as caught:
                    RodinModel(confirm_upload=mode).infer(self.image)
                self.assertNotIn(key, str(caught.exception))
                self.assertEqual("your own RODIN_API_KEY" in str(caught.exception), mode == "trial")
                self.assertEqual([c[3] for c in self.calls], ["Bearer " + key])

    def test_any_failed_job_stops_polling(self):
        os.environ["RODIN_API_KEY"] = "offline"
        self.replies[1] = {"jobs": [{"status": "Failed"}, {"status": "Done"}]}
        with self.assertRaisesRegex(cloud_api.CloudTaskFailed, TASK):
            RodinModel(confirm_upload="personal").infer(self.image)
        self.assertEqual(len(self.calls), 2)

    def test_timeout_blocks_duplicate_payment_without_storing_subscription(self):
        os.environ["RODIN_API_KEY"] = "offline"
        model = RodinModel(timeout=12, confirm_upload="personal", cache_dir=self.root)
        self.replies[1] = {"jobs": [{"uuid": "a", "status": "Waiting"}]}
        with self.assertRaisesRegex(cloud_api.CloudTaskTimeout, TASK):
            model.infer(self.image)
        with self.assertRaisesRegex(cloud_api.CloudAPIError, TASK):
            model.infer(self.image)
        checkpoint = next(self.root.glob("rodin/pending/*.json")).read_text()
        self.assertNotIn("private-subscription", checkpoint)
        self.assertEqual(self.now, 12)
        self.assertEqual(len(self.calls), 2)

    def test_ambiguous_submission_blocks_duplicate(self):
        os.environ["RODIN_API_KEY"] = "offline"
        self.replies = [requests.Timeout()]
        model = RodinModel(confirm_upload="personal", cache_dir=self.root)
        with self.assertRaises(cloud_api.CloudAPIServerError):
            model.infer(self.image)
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "may have been accepted"):
            model.infer(self.image)
        self.assertEqual(len(self.calls), 1)

    def test_bad_results_never_saved(self):
        os.environ["RODIN_API_KEY"] = "offline"
        for replies in ([{"error": "NO_SUCH_TASK"}], [{"jobs": [{}]}], [DONE, {"list": []}],
                        [DONE, {"list": [{"name": "model.glb", "url": "http://example.invalid"}]}],
                        [DONE, FILES, b"invalid"], [DONE, FILES, FakeResponse(302, {})]):
            self.replies = [SUBMITTED, *replies]
            with self.assertRaises(cloud_api.CloudAPIError):
                RodinModel(confirm_upload="personal").infer_and_save(self.image, self.root / "out.glb")
            self.assertFalse((self.root / "out.glb").exists())

    def test_download_failure_redacts_signed_url_and_keeps_task_id(self):
        os.environ["RODIN_API_KEY"] = "offline"
        self.replies[-1] = requests.ConnectionError(ASSET)
        with self.assertRaises(cloud_api.CloudAPIServerError) as caught:
            RodinModel(confirm_upload="personal", max_retries=0).infer(self.image)
        self.assertEqual(caught.exception.task_id, TASK)
        self.assertNotIn(ASSET, str(caught.exception))

    def test_too_short_timeout_never_submits(self):
        os.environ["RODIN_API_KEY"] = "offline"
        for timeout in (0, 5, float("nan")):
            with self.assertRaises(ValueError):
                RodinModel(timeout=timeout, confirm_upload="personal").infer(self.image)
        self.http.assert_not_called()

    def test_complete_job_set_required_even_when_every_visible_job_is_done(self):
        os.environ["RODIN_API_KEY"] = "offline"
        self.replies[1:1] = [{"jobs": []}, {"jobs": DONE["jobs"][:1]}]
        RodinModel(confirm_upload="personal").infer(self.image)
        self.assertEqual([c[1] for c in self.calls].count(API + "/status"), 3)
        self.assertEqual(self.now, 30)

    def test_single_job_and_invalid_submission(self):
        os.environ["RODIN_API_KEY"] = "offline"
        self.replies[0] = dict(SUBMITTED, jobs={"subscription_key": "s", "uuids": ["only"]})
        self.replies[1] = {"jobs": [{"uuid": "only", "status": "Done"}]}
        self.assertEqual(RodinModel(confirm_upload="personal").infer(self.image), self.glb)
        self.replies = [dict(SUBMITTED, jobs={"subscription_key": "s"})]
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "identifiers"):
            RodinModel(confirm_upload="personal").infer(self.image)

    def test_rate_limit_respects_budget_and_never_sleeps_after_final_attempt(self):
        os.environ["RODIN_API_KEY"] = "offline"
        limited = FakeResponse(429, {}, {"Retry-After": "120"})
        self.replies.insert(1, limited)
        RodinModel(confirm_upload="personal").infer(self.image)
        self.assertEqual(self.now, 125)
        self.replies = [SUBMITTED, limited]
        with self.assertRaises(cloud_api.CloudTaskTimeout):
            RodinModel(timeout=15, confirm_upload="personal").infer(self.image)
        self.assertEqual(self.now, 130)
        self.assertEqual(self.calls[-1][2]["timeout"], 10)
        self.replies = [limited]
        with self.assertRaises(cloud_api.CloudAPIRateLimitError):
            RodinModel(confirm_upload="personal").infer(self.image)
        self.assertEqual(self.now, 130)

    def test_ambiguous_503_never_clears_pending(self):
        os.environ["RODIN_API_KEY"] = "offline"
        self.replies = [FakeResponse(503, {"message": "upstream load balancer unavailable"})]
        model = RodinModel(confirm_upload="personal", cache_dir=self.root)
        with self.assertRaises(cloud_api.CloudAPIServerError):
            model.infer(self.image)
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "may have been accepted"):
            model.infer(self.image)
        self.assertEqual(len(self.calls), 1)

    def test_business_errors_are_actionable_without_echoing_details(self):
        os.environ["RODIN_API_KEY"] = "offline"
        for code, advice in (("IMAGE_CONTENT_VIOLATION", "different image"),
                             ("INVALID_REQUEST", "parameters"),
                             ("NO_SUCH_TASK", "owner"),
                             ("API_OBJECT_NOT_FOUND_ON_IMAGE", "subject"),
                             ("API_PARALLELISM_LIMIT_REACHED", "Wait")):
            self.replies = [{"error": code, "message": "private"}]
            with self.assertRaisesRegex(cloud_api.CloudAPIRequestError, advice) as caught:
                RodinModel(confirm_upload="personal").infer(self.image)
            self.assertNotIn("private", str(caught.exception))

    def test_trial_reference_private_even_on_failure_and_retry(self):
        os.environ["RODIN_API_KEY"] = "vibecoding"
        model = RodinModel(cache_dir=self.root, confirm_upload="trial", verbose=True)
        output = StringIO()
        with redirect_stdout(output), self.assertLogs("models", level="DEBUG") as logs:
            model.infer(self.image)
            self.assertEqual(model.last_call_info["key_mode"], "trial")
            self.assertTrue(model.last_call_info["task_id"].startswith("trial-"))
            self.assertEqual(self.calls[2][2]["json"], {"task_uuid": TASK})
            self.replies = [SUBMITTED, {"jobs": [{"uuid": "a", "status": "Failed"}]}]
            for _ in range(2):
                with self.assertRaises(cloud_api.CloudAPIError) as caught:
                    model.infer(self.image, seed=7)
                self.assertNotIn(TASK, str(caught.exception))
                self.assertNotEqual(TASK, caught.exception.task_id)
        public = output.getvalue() + str(logs.output) + next(self.root.rglob("*.meta.json")).read_text()
        for value in (TASK, "vibecoding", "private-subscription", ASSET):
            self.assertNotIn(value, public)
        checkpoint = next(self.root.glob("rodin/pending/*.json")).read_text()
        self.assertIn(TASK, checkpoint)
        self.assertNotIn("private-subscription", checkpoint)

    def test_completed_task_resumes_only_the_download(self):
        os.environ["RODIN_API_KEY"] = "offline"
        self.replies = [SUBMITTED, DONE, FILES, requests.Timeout(), FILES, self.glb]
        model = RodinModel(cache_dir=self.root, confirm_upload="personal", max_retries=0)
        with self.assertRaises(cloud_api.CloudAPIServerError):
            model.infer(self.image)
        fresh = RodinModel(cache_dir=self.root, confirm_upload="personal")
        self.assertEqual(fresh.infer(self.image), self.glb)
        self.assertTrue(fresh.last_call_info["resumed"])
        self.assertEqual([c[1] for c in self.calls].count(API + "/rodin"), 1)
        self.assertEqual([c[1] for c in self.calls].count(API + "/download"), 2)
        self.assertFalse(list(self.root.glob("rodin/pending/*.json")))

    def test_mode_and_account_isolation_and_corrupt_cache(self):
        os.environ["RODIN_API_KEY"] = "vibecoding"
        trial = RodinModel(cache_dir=self.root, confirm_upload="trial")
        self.replies = [SUBMITTED, DONE, FILES, self.glb, requests.Timeout(),
                        SUBMITTED, DONE, FILES, self.glb]
        trial.infer(self.image)
        os.environ["RODIN_API_KEY"] = "first"
        personal = RodinModel(cache_dir=self.root, confirm_upload="personal")
        with self.assertRaises(cloud_api.CloudAPIServerError):
            personal.infer(self.image)
        os.environ["RODIN_API_KEY"] = "second"
        personal.infer(self.image)
        self.assertFalse(personal.last_call_info["cached"])
        self.assertEqual(personal.last_call_info["key_mode"], "personal")
        os.environ.clear()
        trial.infer(self.image)
        self.assertTrue(trial.last_call_info["cached"])
        self.assertEqual(trial.last_call_info["key_mode"], "trial")
        with self.assertRaisesRegex(ValueError, "Both"):
            RodinModel(cache_dir=self.root).infer(self.image)
        blob = self.root / "rodin" / (trial.last_call_info["cache_key"] + ".glb")
        for content in (b"damaged", b""):
            blob.write_bytes(content)
            with self.assertRaisesRegex(cloud_api.CloudAPIError, "Invalid cached"):
                trial.infer(self.image)
        self.assertEqual(len(self.calls), 9)

    def test_texture_request_and_cache_identity(self):
        os.environ["RODIN_API_KEY"] = "offline"
        model = RodinModel(confirm_upload="personal", cache_dir=self.root)
        self.replies *= 3
        for size in (512, 1024, 2048):
            model.infer(self.image, texture_size=size)
            self.assertEqual(self.calls[-4][2]["data"]["texture_resolution"], size)
            self.assertEqual(model.last_call_info["texture_resolution"], size)
        model.infer(self.image, texture_size=1024)
        self.assertTrue(model.last_call_info["cached"])
        self.assertEqual(len(self.calls), 12)

    def test_cli_zero_target_rejected_locally(self):
        source = self.root / "source.png"
        self.image.save(source)
        args = ["run.py", "--backend", "rodin", "--image", str(source), "--out-dir", str(self.root),
                "--decimation-target", "0"]
        with patch.object(sys, "argv", args), self.assertRaisesRegex(ValueError, "face target"):
            run.main()
        self.http.assert_not_called()

    def test_batch_checks_all_inputs_before_first_submission(self):
        os.environ["RODIN_API_KEY"] = "offline"
        source = self.root / "source.png"
        self.image.save(source)
        first = {"task_id": "crate", "image_path": str(source)}
        tasks = self.root / "tasks.jsonl"
        model = RodinModel(confirm_upload="personal")
        operator = run.make_operator(model, output_dir=str(self.root))
        for bad in ({"prompt": "text only"}, {"image_path": "missing.png"}, {"asset_path": "missing.glb"},
                    dict(first, texture_size=4096), dict(first, seed=True)):
            tasks.write_text(json.dumps(first) + "\n" + json.dumps(bad))
            with self.assertRaisesRegex(ValueError, "Preflight"):
                run.run_from_jsonl(str(tasks), operator)
        self.http.assert_not_called()
        tasks.write_text(json.dumps(dict(first, texture_size=512, strip_ground_plate=True)))
        with patch("operators.gen_3d_object.funcs.model.mesh_cleanup.strip_ground_plate",
                   return_value={"applied": False}) as clean:
            run.run_from_jsonl(str(tasks), operator)
            clean.assert_called_once()
        self.assertEqual(self.calls[0][2]["data"]["texture_resolution"], 512)

    def test_trial_batch_never_publishes_uuid(self):
        os.environ["RODIN_API_KEY"] = "vibecoding"
        source = self.root / "input.png"
        self.image.save(source)
        tasks = self.root / "batch.jsonl"
        tasks.write_text(json.dumps({"image_path": str(source), "task_id": "house", "game_id": "demo"}))
        model = RodinModel(cache_dir=self.root, confirm_upload="trial", verbose=True)
        out = StringIO()
        with redirect_stdout(out), patch.object(run.paths, "task_output_dir", return_value=self.root):
            run.run_from_jsonl(str(tasks), run.make_operator(model))
        meta = (self.root / "meta.json").read_text()
        self.assertIn("trial-", meta)
        self.assertNotIn(TASK, meta + out.getvalue())
        os.environ["RODIN_API_KEY"] = "offline"
        with self.assertRaisesRegex(ValueError, "--confirm-rodin-upload"):
            model.infer(self.image.convert("RGBA"))
        self.assertEqual(len(self.calls), 4)

    def test_direct_batch_rejects_late_invalid_settings(self):
        model = RodinModel(confirm_upload="personal")
        operator = run.make_operator(model, output_dir=str(self.root))
        with self.assertRaisesRegex(ValueError, "Preflight failed for invalid"):
            operator.run_batch([{"image": self.image, "task_id": "valid"},
                                {"image": self.image, "task_id": "invalid", "seed": False}])
        self.http.assert_not_called()

    def test_old_cache_and_pending_record_never_trigger_silent_submission(self):
        os.environ["RODIN_API_KEY"] = "offline"
        model = RodinModel(confirm_upload="personal", cache_dir=self.root)
        digest = cloud_api.request_hash({
            "fields": model.validate_settings(),
            "image": cloud_api.bytes_hash(cloud_api.image_to_png_bytes(self.image)),
        })
        cache = cloud_api.ResponseCache(self.root, "rodin")
        blob = cache.put(digest, self.glb, {"task_id": TASK})
        self.assertEqual(model.infer(self.image), self.glb)
        self.assertEqual(model.last_call_info["key_mode"], "unknown")
        self.assertNotIn(TASK, str(model.last_call_info))
        blob.unlink()
        checkpoint = self.root / "rodin" / "pending" / (digest + ".json")
        checkpoint.write_text(json.dumps({"task_id": TASK}))
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "previous Rodin"):
            model.infer(self.image)
        self.http.assert_not_called()

    def test_invalid_options_fail_locally(self):
        for options in ({"output_format": "fbx"}, {"low_poly": True}, {"model_path": "unknown"}):
            with self.assertRaises(ValueError):
                RodinModel(**options)
        for options in ({"seed": 65536}, {"seed": True}, {"decimation_target": 1}, {"texture_size": 4096}):
            with self.assertRaises(ValueError):
                RodinModel().infer(self.image, **options)
        self.http.assert_not_called()


if __name__ == "__main__":
    unittest.main()
