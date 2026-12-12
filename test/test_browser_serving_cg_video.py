"""Contract checks for Browser Serving CG-video job orchestration."""

from __future__ import annotations

import contextlib
from importlib.util import find_spec
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from pipeline.common import paths


class _StubVideoModel:
    def __init__(self) -> None:
        self.calls = 0

    def infer_and_save(self, request, output_path: str) -> str:
        del request
        self.calls += 1
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"stub-mp4")
        return str(target)


class _RecordingVideoModel:
    """A model that records ``last_call_info`` the way a real backend does.

    ``runtime`` is the field that marks an artifact as a real generation, so a
    model that omits it produces artifacts the gateway must refuse to reuse.
    """

    def __init__(self, delay: float = 0.0) -> None:
        self.calls = 0
        self.delay = delay
        self.last_call_info: dict[str, object] = {}

    def infer_and_save(self, request, output_path: str) -> str:
        del request
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"stub-mp4")
        self.last_call_info = {
            "provider": "stub",
            "runtime": "local",
            "model": "stub-h3",
            "bytes": len(b"stub-mp4"),
            "cached": False,
        }
        return str(target)


class BrowserServingCgVideoTests(unittest.TestCase):
    def test_task_identity_is_queued_and_materialized(self) -> None:
        from engine_adapters.browser_serving.cg_video import CgVideoGateway

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = root / "samples"
            outputs = root / "outputs"
            task_dir = samples / "game_demo" / "cg_video"
            task_dir.mkdir(parents=True)
            (task_dir / "cg_tasks.jsonl").write_text(
                json.dumps(
                    {
                        "game_id": "game_demo",
                        "task_id": "opening_001",
                        "model": "h3",
                        "mode": "text_to_video",
                        "scene": "opening",
                        "duration_sec": 1,
                        "aspect_ratio": "16:9",
                        "prompt": "A short establishing shot.",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.object(
                paths,
                "TEST_SAMPLES_ROOT",
                samples,
            ), mock.patch.object(paths, "OUTPUT_ROOT", outputs):
                gateway = CgVideoGateway(
                    output_root=outputs,
                    model_factory=lambda backend, task, options: _StubVideoModel(),
                )
                try:
                    queued = gateway.submit(
                        game_id="game_demo",
                        task_id="opening_001",
                        run_id="run_001",
                        idempotency_key="race-intro",
                        playback={"autoplay": True, "muted": True},
                    )
                    self.assertIn(
                        queued["status"],
                        {"queued", "running", "ready"},
                    )
                    for _ in range(100):
                        current = gateway.get(queued["request_id"])
                        if current["status"] in {"ready", "failed"}:
                            break
                        time.sleep(0.01)
                    self.assertEqual(current["status"], "ready")
                    self.assertEqual(current["playback"]["muted"], True)
                    artifact = current["video"]["artifact_id"]
                    self.assertTrue(gateway.media_path(artifact).is_file())
                    duplicate = gateway.submit(
                        game_id="game_demo",
                        task_id="opening_001",
                        run_id="run_001",
                        idempotency_key="race-intro",
                    )
                    self.assertEqual(duplicate["request_id"], queued["request_id"])
                finally:
                    gateway.close()

    def test_reference_audio_and_video_are_rejected_before_queueing(self) -> None:
        from engine_adapters.browser_serving.cg_video import CgVideoGateway

        gateway = CgVideoGateway(enabled=True)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                samples = root / "samples" / "game_demo" / "cg_video"
                samples.mkdir(parents=True)
                (samples / "cg_tasks.jsonl").write_text(
                    json.dumps(
                        {
                            "game_id": "game_demo",
                            "task_id": "cutscene_001",
                            "mode": "reference_to_video",
                            "prompt": "Use the declared references.",
                            "reference_video_paths": ["future.mp4"],
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )
                with mock.patch.object(paths, "TEST_SAMPLES_ROOT", root / "samples"):
                    with self.assertRaises(NotImplementedError):
                        gateway.submit(
                            game_id="game_demo",
                            task_id="cutscene_001",
                        )
        finally:
            gateway.close()


class CgVideoReuseTests(unittest.TestCase):
    """A materialized artifact is an asset: ask again, get the same clip.

    A miss is the case worth pinning down: it regenerates by default, and with
    ``prebuilt_only`` it must not.
    """

    def _fixture(self, *, model=None, delay: float = 0.0, prebuilt_only: bool = False):
        from engine_adapters.browser_serving.cg_video import CgVideoGateway

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        samples = root / "samples"
        outputs = root / "outputs"
        task_dir = samples / "game_demo" / "cg_video"
        task_dir.mkdir(parents=True)
        row = {
            "game_id": "game_demo",
            "task_id": "opening_001",
            "model": "h3",
            "mode": "text_to_video",
            "scene": "opening",
            "duration_sec": 1,
            "seed": 42,
            "prompt": "A short establishing shot.",
        }
        task_jsonl = task_dir / "cg_tasks.jsonl"

        def write_task(**overrides) -> None:
            task_jsonl.write_text(
                json.dumps({**row, **overrides}) + "\n", encoding="utf-8"
            )

        write_task()

        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(paths, "TEST_SAMPLES_ROOT", samples))
        stack.enter_context(mock.patch.object(paths, "OUTPUT_ROOT", outputs))

        if model is None:
            model = _RecordingVideoModel(delay=delay)
        gateway = CgVideoGateway(
            output_root=outputs,
            prebuilt_only=prebuilt_only,
            model_factory=lambda backend, task, options: model,
        )
        self.addCleanup(gateway.close)
        return gateway, model, outputs, write_task

    @staticmethod
    def _wait(gateway, request_id: str, timeout: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            current = gateway.get(request_id)
            if current["status"] in {"ready", "failed"}:
                return current
            time.sleep(0.01)
        raise AssertionError(f"job {request_id} never settled")

    @staticmethod
    def _store_artifact(outputs, run_id: str, **overrides) -> Path:
        """Hand-write the layout a real generation leaves on disk."""

        task_dir = paths.task_output_dir(
            "game_demo", "cg_video", "opening_001", run_id=run_id
        )
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / "video.mp4").write_bytes(b"stored-mp4")
        meta = {
            "task_id": "opening_001",
            "game_id": "game_demo",
            "run_id": run_id,
            "mode": "text_to_video",
            "prompt": "A short establishing shot.",
            "duration_sec": 1,
            "seed": 42,
            "first_frame_path": None,
            "last_frame_path": None,
            "reference_image_paths": [],
            "model_call": {"provider": "stub", "runtime": "local"},
            **overrides,
        }
        (task_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return task_dir

    def test_repeat_submit_reuses_the_materialized_artifact(self) -> None:
        gateway, model, outputs, _ = self._fixture()
        first = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="run_001"
        )
        done = self._wait(gateway, first["request_id"])
        self.assertEqual(done["status"], "ready")
        self.assertEqual(model.calls, 1)
        artifact = done["video"]["artifact_id"]
        runs_before = sorted(entry.name for entry in (outputs / "game_demo").glob("*"))

        # A page reload submits with run_id="auto" and no idempotency key, so an
        # artifact-level lookup is the only thing that can catch it.
        second = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="auto"
        )
        self.assertEqual(second["status"], "ready")
        self.assertEqual(second["video"]["artifact_id"], artifact)
        self.assertEqual(second["run_id"], "run_001")
        self.assertEqual(model.calls, 1)
        self.assertTrue(gateway.media_path(artifact).is_file())
        self.assertEqual(
            sorted(entry.name for entry in (outputs / "game_demo").glob("*")),
            runs_before,
        )

    def test_reuse_is_skipped_when_the_task_definition_changed(self) -> None:
        gateway, model, _outputs, write_task = self._fixture()
        first = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="run_001"
        )
        done = self._wait(gateway, first["request_id"])

        write_task(prompt="A completely different shot.")
        second = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="run_002"
        )
        self.assertIn(second["status"], {"queued", "running"})
        again = self._wait(gateway, second["request_id"])
        self.assertNotEqual(again["video"]["artifact_id"], done["video"]["artifact_id"])
        self.assertEqual(model.calls, 2)

    def test_reuse_requires_a_recorded_generation(self) -> None:
        stub = _StubVideoModel()
        gateway, _, _, _ = self._fixture(model=stub)
        first = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="run_001"
        )
        done = self._wait(gateway, first["request_id"])

        # The stub records no `model_call`, so the artifact cannot be shown to be
        # a real generation and must not be handed back as one.
        second = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="run_002"
        )
        self.assertIn(second["status"], {"queued", "running"})
        again = self._wait(gateway, second["request_id"])
        self.assertNotEqual(again["video"]["artifact_id"], done["video"]["artifact_id"])
        self.assertEqual(stub.calls, 2)

    def test_reuse_can_be_disabled(self) -> None:
        gateway, model, _outputs, _ = self._fixture()
        first = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="run_001"
        )
        done = self._wait(gateway, first["request_id"])

        second = gateway.submit(
            game_id="game_demo",
            task_id="opening_001",
            run_id="run_002",
            options={"reuse": False},
        )
        self.assertIn(second["status"], {"queued", "running"})
        again = self._wait(gateway, second["request_id"])
        self.assertNotEqual(again["video"]["artifact_id"], done["video"]["artifact_id"])
        self.assertEqual(model.calls, 2)

    def test_prebuilt_only_serves_a_stored_artifact(self) -> None:
        gateway, model, outputs, _ = self._fixture(prebuilt_only=True)
        self._store_artifact(outputs, "run_007")

        hit = gateway.submit(game_id="game_demo", task_id="opening_001", run_id="auto")
        self.assertEqual(hit["status"], "ready")
        self.assertEqual(hit["run_id"], "run_007")
        self.assertEqual(model.calls, 0)

    def test_prebuilt_only_reports_a_missing_artifact(self) -> None:
        gateway, model, outputs, _ = self._fixture(prebuilt_only=True)
        # The request that changed this demo's ending clip was a play-time miss
        # that fell through to a ~100 s H3 generation.  Here it answers, and the
        # answer is that production has not generated this clip.
        miss = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="auto"
        )
        self.assertEqual(miss["status"], "failed")
        self.assertIn("pre-generated", miss["error"])
        self.assertEqual(model.calls, 0)
        self.assertEqual(list((outputs / "game_demo").glob("*")), [])

    def test_prebuilt_only_refuses_a_regeneration_request(self) -> None:
        gateway, model, _outputs, _ = self._fixture(prebuilt_only=True)
        # `reuse: false` asks for a regeneration, which is the one thing a
        # play-time gateway must not do, so it cannot be the way around the gate.
        forced = gateway.submit(
            game_id="game_demo",
            task_id="opening_001",
            run_id="run_002",
            options={"reuse": False},
        )
        self.assertEqual(forced["status"], "failed")
        self.assertEqual(model.calls, 0)

    def test_pinned_run_id_scopes_the_lookup(self) -> None:
        gateway, model, _outputs, _ = self._fixture()
        first = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="run_001"
        )
        self._wait(gateway, first["request_id"])

        # An explicit run id asks about *that* run, so it must not quietly serve
        # a different run's artifact.
        second = gateway.submit(
            game_id="game_demo", task_id="opening_001", run_id="run_002"
        )
        self.assertIn(second["status"], {"queued", "running"})
        self._wait(gateway, second["request_id"])
        self.assertEqual(model.calls, 2)

    def test_duplicate_submits_during_a_generation_share_one_job(self) -> None:
        gateway, model, _outputs, _ = self._fixture(delay=0.4)
        first = gateway.submit(game_id="game_demo", task_id="opening_001", run_id="auto")
        # Arrives while the first is still generating.  At max_workers=1 a second
        # job here would queue a whole extra generation behind the first, which is
        # how reloading a page used to make the wait longer instead of shorter.
        second = gateway.submit(game_id="game_demo", task_id="opening_001", run_id="auto")
        self.assertEqual(second["request_id"], first["request_id"])
        self._wait(gateway, first["request_id"])
        self.assertEqual(model.calls, 1)

    def test_newest_artifact_wins_by_write_time_not_directory_name(self) -> None:
        gateway, model, outputs, _ = self._fixture()
        # Two stored artifacts for one task.  'cachecheck' sorts after the
        # timestamped name but was written first, so picking by directory name
        # would return the stale one.
        older = self._store_artifact(outputs, "cachecheck")
        newer = self._store_artifact(outputs, "20200101_000000")
        os.utime(older / "meta.json", (1_000_000, 1_000_000))
        os.utime(newer / "meta.json", (2_000_000, 2_000_000))

        hit = gateway.submit(game_id="game_demo", task_id="opening_001", run_id="auto")
        self.assertEqual(hit["status"], "ready")
        self.assertEqual(hit["run_id"], "20200101_000000")
        self.assertEqual(model.calls, 0)

    def test_restart_recovers_artifacts_from_disk(self) -> None:
        gateway, _model, outputs, _ = self._fixture()
        task_dir = self._store_artifact(outputs, "run_009")
        from engine_adapters.browser_serving.cg_video import _artifact_id

        artifact = _artifact_id("game_demo", "run_009", "opening_001")
        # A fresh process has never seen this artifact id, but the id is a pure
        # function of the on-disk layout, so the media route can still serve it.
        gateway._artifacts.clear()
        self.assertTrue(gateway.media_path(artifact).is_file())
        self.assertTrue((task_dir / "video.mp4").is_file())


class HappyWanBrowserServingTests(unittest.TestCase):
    def setUp(self):
        import requests

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.outputs = self.root / "outputs"
        self.enterContext(mock.patch.object(paths, "TEST_SAMPLES_ROOT", self.root / "samples"))
        self.enterContext(mock.patch.object(paths, "OUTPUT_ROOT", self.outputs))
        self.enterContext(mock.patch.dict(os.environ, {
            "DASHSCOPE_API_KEY": "fixture-key", "HAPPYWAN_WORKSPACE_ID": "llm-fixture",
            "HAPPYWAN_REGION": "cn-beijing", "GAMEFACTORY3A_API_CACHE": str(self.root / "cache"),
        }))
        self.submissions = []
        self.pause_submit = None
        self.enterContext(mock.patch.object(requests.Session, "request", autospec=True, side_effect=self.respond))
        self.write_task()

    def respond(self, session, method, url, **kwargs):
        import requests

        response = requests.Response()
        response.status_code = 200
        if method == "POST":
            payload = kwargs["json"]
            self.submissions.append(payload)
            task_id = f"fixture-{len(self.submissions)}"
            if self.pause_submit is not None:
                self.pause_submit.wait(5)
            response._content = json.dumps({"output": {"task_id": task_id}}).encode()
        elif url.startswith("https://media.example/"):
            self.assertNotIn("Authorization", session.headers)
            response._content = b"\x00\x00\x00\x18ftypmp42" + url.rsplit("/", 1)[-1].encode()
        else:
            self.assertTrue(url.startswith("https://llm-fixture.cn-beijing.maas.aliyuncs.com/api/v1/tasks/"))
            response._content = json.dumps({"output": {
                "task_status": "SUCCEEDED", "video_url": "https://media.example/" + url.rsplit("/", 1)[-1],
            }}).encode()
        return response

    def write_task(self, **overrides):
        target = paths.task_jsonl("game_demo", "cg_video")
        target.parent.mkdir(parents=True, exist_ok=True)
        row = {"game_id": "game_demo", "task_id": "opening_001", "model": "happywan", "mode": "text_to_video",
               "duration_sec": 2, "aspect_ratio": "16:9", "prompt": "The gates open.", **overrides}
        target.write_text(json.dumps(row) + "\n")

    def gateway(self, **options):
        from engine_adapters.browser_serving.cg_video import CgVideoGateway

        gateway = CgVideoGateway(output_root=self.outputs, **{"allow_cloud": True, **options})
        self.addCleanup(gateway.close)
        return gateway

    def submit(self, gateway, **kwargs):
        return gateway.submit(game_id="game_demo", task_id="opening_001", **kwargs)

    def ready(self, gateway, **kwargs):
        job = self.submit(gateway, **kwargs)
        job = CgVideoReuseTests._wait(gateway, job["request_id"])
        self.assertEqual(job["status"], "ready", job.get("error"))
        return job

    def test_task_fields_resolve_coherently_and_allow_explicit_browser_override(self):
        gateway = self.gateway()
        self.write_task(backend="happywan", model="happywan-prime")
        self.ready(gateway)
        self.ready(gateway, backend="happywan")
        self.write_task(backend="happywan-prime", model="happywan")
        for override in ("", "happywan-prime"):
            with self.assertRaisesRegex(ValueError, "Conflicting HappyWan"):
                self.submit(gateway, backend=override)
        self.assertEqual([payload["model"] for payload in self.submissions], ["happywan-prime", "happywan"])

    def test_model_routing_and_idempotency_keep_artifacts_distinct(self):
        gateway = self.gateway(max_workers=2)
        self.write_task(model="happywan-prime")
        prime = self.ready(gateway, idempotency_key="same-trigger")
        for overrides in ({"backend": "happywan"}, {"options": {"ratio": "4:3"}}, {"options": {"reuse": False}}):
            with self.subTest(overrides=overrides):
                repeat = self.submit(gateway, idempotency_key="same-trigger", **overrides)
                self.assertEqual(repeat["request_id"], prime["request_id"])
        self.assertEqual(len(self.submissions), 1)

        standard = self.ready(gateway, backend="happywan", idempotency_key="standard-trigger")
        changed = self.ready(gateway, backend="happywan", idempotency_key="changed-trigger", options={"ratio": "4:3"})
        self.assertEqual([data["model"] for data in self.submissions], ["happywan-prime", "happywan", "happywan"])
        self.assertNotEqual(prime["run_id"], standard["run_id"])
        prime_id, standard_id = prime["video"]["artifact_id"], standard["video"]["artifact_id"]
        self.assertNotEqual(prime_id, standard_id)
        self.assertNotEqual(changed["video"]["artifact_id"], standard_id)
        self.assertNotEqual(gateway.media_path(prime_id).read_bytes(), gateway.media_path(standard_id).read_bytes())
        self.assertEqual(self.ready(gateway, backend="happywan")["video"]["artifact_id"], standard_id)
        self.assertEqual(self.ready(gateway)["video"]["artifact_id"], prime_id)

    def test_pinned_run_blocks_conflicting_inflight_and_published_artifacts(self):
        from engine_adapters.browser_serving.cg_video import CgVideoError

        gateway = self.gateway(max_workers=2)
        self.pause_submit = threading.Event()
        self.addCleanup(self.pause_submit.set)
        first = self.submit(gateway, run_id="pinned", idempotency_key="clip")
        repeat = self.submit(gateway, run_id="pinned")
        self.assertEqual(first["request_id"], repeat["request_id"])
        for options in ({"backend": "happywan-prime"}, {"options": {"resolution": "480P"}}, {"backend": "seedance"}):
            with self.subTest(options=options), self.assertRaisesRegex(CgVideoError, "active job"):
                self.submit(gateway, run_id="pinned", **options)
        self.pause_submit.set()
        job = CgVideoReuseTests._wait(gateway, first["request_id"])
        self.assertEqual(job["status"], "ready", job.get("error"))
        for options in ({"backend": "happywan-prime"}, {"options": {"watermark": True}},
                        {"backend": "seedance"}, {"options": {"reuse": False}}):
            with self.subTest(options=options), self.assertRaisesRegex(CgVideoError, "already has"):
                self.submit(gateway, run_id="pinned", **options)
        self.assertEqual(len(self.submissions), 1)

    @unittest.skipUnless(
        find_spec("fastapi") and (find_spec("httpx") or find_spec("httpx2")) and find_spec("python_multipart"),
        "HTTP route test requires FastAPI, its test client and python-multipart",
    )
    def test_prebuilt_http_routes_deliver_original_bytes_without_cloud_access(self):
        from fastapi.testclient import TestClient
        from engine_adapters.browser_serving.config import BrowserServingConfig
        from engine_adapters.browser_serving.gateway.app import create_app
        from engine_adapters.browser_serving.registry import EngineRegistry
        from engine_adapters.browser_serving.service import BrowserServingService

        created = self.ready(self.gateway(), run_id="prebuilt", options={"resolution": "480P"})
        prebuilt = self.gateway(allow_cloud=False, prebuilt_only=True)
        config = BrowserServingConfig(public_gateway_url="http://testserver")
        app = create_app(BrowserServingService(EngineRegistry([]), config, cg_video=prebuilt), config=config)
        with TestClient(app) as client, mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
            payload = {"game_id": "game_demo", "task_id": "opening_001", "options": {"resolution": "480P"}}
            response = client.post("/api/cg-video", json=payload)
            self.assertEqual(response.status_code, 202)
            job = response.json()["payload"]
            self.assertEqual(job["status"], "ready")
            self.assertEqual(job["video"]["artifact_id"], created["video"]["artifact_id"])
            status = client.get(f"/api/cg-video/{job['request_id']}").json()["payload"]
            media = client.get(status["video"]["url"])
            self.assertEqual(media.headers["content-type"], "video/mp4")
            self.assertEqual(media.content, b"\x00\x00\x00\x18ftypmp42fixture-1")
            for options in ({"resolution": "720P"}, {"resolution": "480P", "reuse": False}):
                miss = client.post("/api/cg-video", json={**payload, "options": options}).json()["payload"]
                self.assertEqual(miss["status"], "failed")
        self.assertEqual(len(self.submissions), 1)

    def test_artifact_comparison_rejects_other_providers_and_incomplete_metadata(self):
        gateway = self.gateway()
        created = self.ready(gateway)
        prebuilt = self.gateway(prebuilt_only=True)
        task_dir = gateway.media_path(created["video"]["artifact_id"]).parent
        meta_file = task_dir / "meta.json"
        original = json.loads(meta_file.read_text())
        for backend in ("seedance", "happywan-prime"):
            self.assertEqual(self.submit(prebuilt, backend=backend)["status"], "failed")
        for field in ("resolution", "ratio", "audio", "watermark"):
            requested = {"resolution": "720P", "ratio": "4:3", "audio": False, "watermark": True}[field]
            option = "generate_audio" if field == "audio" else field
            self.assertEqual(self.submit(prebuilt, options={option: requested})["status"], "failed")
        for provider in ("seedance", "minimax-h3", "happywan"):
            meta_file.write_text(json.dumps({**original, "model_call": {"provider": provider, "runtime": "api"}}))
            self.assertEqual(self.submit(prebuilt)["status"], "failed")
        incomplete = dict(original["model_call"])
        del incomplete["parameters"]
        meta_file.write_text(json.dumps({**original, "model_call": incomplete}))
        self.assertEqual(self.submit(prebuilt)["status"], "failed")
        self.assertEqual(len(self.submissions), 1)

    def test_persisted_fingerprint_checks_image_content_and_order(self):
        from PIL import Image

        images = [self.root / "one.png", self.root / "two.png"]
        for path, color in zip(images, ("red", "blue")):
            Image.new("RGB", (320, 240), color).save(path)
        refs = [str(path) for path in images]
        self.write_task(mode="reference_to_video", reference_image_paths=refs)
        created = self.ready(self.gateway())
        prebuilt = self.gateway(prebuilt_only=True)
        self.assertEqual(self.submit(prebuilt)["video"]["artifact_id"], created["video"]["artifact_id"])
        self.write_task(mode="reference_to_video", reference_image_paths=refs[::-1])
        self.assertEqual(self.submit(prebuilt)["status"], "failed")
        self.write_task(mode="reference_to_video", reference_image_paths=refs)
        Image.new("RGB", (320, 240), "green").save(images[0])
        self.assertEqual(self.submit(prebuilt)["status"], "failed")
        self.assertEqual(len(self.submissions), 1)

    def test_rejects_cloud_calls_external_endpoint_overrides_and_unsupported_inputs(self):
        from engine_adapters.browser_serving.cg_video import CgVideoError

        with self.assertRaisesRegex(CgVideoError, "Cloud CG-video generation is disabled"):
            self.submit(self.gateway(allow_cloud=False))
        gateway = self.gateway()
        for option in ("api_base", "endpoint", "workspace_id", "region"):
            with self.subTest(option=option), self.assertRaisesRegex(ValueError, "Unsupported CG-video options"):
                self.submit(gateway, options={option: "https://external.example"})
        for field in ("reference_video_paths", "reference_audio_paths"):
            self.write_task(**{field: ["unsupported"]})
            with self.assertRaisesRegex(ValueError, field):
                self.submit(gateway)
        self.write_task(duration_sec=2.5)
        with self.assertRaisesRegex(ValueError, "integer from 2 to 45"):
            self.submit(gateway)
        self.assertEqual(self.submissions, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
