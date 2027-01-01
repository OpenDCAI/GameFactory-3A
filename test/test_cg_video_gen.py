"""
test/test_cg_video_gen.py

Offline HappyWan, loopling, HaryAI, Atlas Cloud, MartLLM and AI API checks and real generation from a local JSONL file.

Offline only:
    python -m unittest test.test_cg_video_gen.TestHappyWanOffline
    python -m unittest test.test_cg_video_gen.TestLooplingOffline
    python -m unittest test.test_cg_video_gen.TestHaryAIOffline
    python -m unittest test.test_cg_video_gen.TestAtlasCloudOffline
    python -m unittest test.test_cg_video_gen.TestMartLLMOffline
    python -m unittest test.test_cg_video_gen.TestAIAPINetworkOffline

The selected backend is loaded once, then every JSONL task is sent through the
real gen_cg_video pipeline and each generated MP4 is verified. This is the
single real-generation test entry point for Seedance API, HappyWan API, loopling
API, HaryAI API, Atlas Cloud API, MartLLM API, AI API, and the MiniMax API and local runtimes. The lightweight operator contract checks remain
in test/harness/.

Backend selection is deliberately explicit so an agent cannot accidentally
start a paid API request or a large checkpoint download. Real generation requires
``CG_VIDEO_BACKEND`` and ``CG_VIDEO_TEST_TASKS``. MiniMax also requires
``MINIMAX_H3_RUNTIME``.

Seedance API:
    ARK_API_KEY=... \
    CG_VIDEO_BACKEND=seedance \
    CG_VIDEO_TEST_TASKS=/path/to/cg_tasks.jsonl \
    python test/test_cg_video_gen.py

MiniMax API:
    MINIMAX_API_KEY=... \
    CG_VIDEO_BACKEND=minimax-h3 \
    MINIMAX_H3_RUNTIME=api \
    CG_VIDEO_TEST_TASKS=/path/to/cg_tasks.jsonl \
    python test/test_cg_video_gen.py

MiniMax local checkpoint:
    CG_VIDEO_BACKEND=minimax-h3 \
    MINIMAX_H3_RUNTIME=local \
    CG_VIDEO_CKPT=/path/to/MiniMax-H3 \
    CG_VIDEO_TEST_TASKS=/path/to/cg_tasks.jsonl \
    python test/test_cg_video_gen.py

HappyWan API (configure DASHSCOPE_API_KEY and the workspace first):
    CG_VIDEO_BACKEND=happywan \
    CG_VIDEO_CKPT=happywan-prime \
    CG_VIDEO_TEST_TASKS=/path/to/cg_tasks.jsonl \
    CG_VIDEO_TEST_TASK_ID=prime_cutscene \
    python test/test_cg_video_gen.py

loopling API:
    LOOPLING_API_KEY=... \
    CG_VIDEO_BACKEND=loopling \
    CG_VIDEO_TEST_TASKS=/path/to/cg_tasks.jsonl \
    python test/test_cg_video_gen.py

HaryAI API:
    HARYAI_API_KEY=... \
    CG_VIDEO_BACKEND=haryai \
    CG_VIDEO_TEST_TASKS=/path/to/cg_tasks.jsonl \
    python test/test_cg_video_gen.py
    
Atlas Cloud API:
    ATLASCLOUD_API_KEY=... \
    CG_VIDEO_BACKEND=atlascloud \
    CG_VIDEO_TEST_TASKS=/path/to/cg_tasks.jsonl \
    python test/test_cg_video_gen.py

MartLLM API:
    MARTLLM_API_KEY=... \
    CG_VIDEO_BACKEND=martllm \
    CG_VIDEO_TEST_TASKS=/path/to/cg_tasks.jsonl \
    python test/test_cg_video_gen.py

AI API (aiapi.network):
    AI_API_KEY=... \
    CG_VIDEO_BACKEND=aiapi-network \
    CG_VIDEO_TEST_TASKS=/path/to/cg_tasks.jsonl \
    python test/test_cg_video_gen.py

Set ``CG_VIDEO_TEST_TASK_ID`` to reproduce only one task from the JSONL.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest import mock

from PIL import Image

# ── repo root on path ───────────────────────────────────────────────────────────────────
_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))
# ───────────────────────────────────────────────────────────────────────────────

BACKEND = os.environ.get("CG_VIDEO_BACKEND")
CKPT = os.environ.get("CG_VIDEO_CKPT")
TASKS_ENV = os.environ.get("CG_VIDEO_TEST_TASKS")
TASK_ID_ENV = os.environ.get("CG_VIDEO_TEST_TASK_ID")
OUT_DIR = Path(
    os.environ.get("CG_VIDEO_TEST_OUT_DIR", _REPO_ROOT / "outputs" / "test_cg_video")
).expanduser()


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(
        f"{name} must be a boolean (1/0, true/false, yes/no, on/off): {value!r}"
    )


def _env_number(name: str, default: int | float, cast):
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return cast(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a valid {cast.__name__}: {value!r}") from exc


def _read_tasks(path: Path) -> list[tuple[int, dict[str, Any]]]:
    """Parse JSONL with actionable line-number errors before model loading."""
    tasks = []
    for lineno, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("//"):
            continue
        try:
            task = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{lineno} is not valid JSON: {exc}") from exc
        if not isinstance(task, dict):
            raise TypeError(f"{path}:{lineno} must contain one JSON object")
        tasks.append((lineno, task))
    if not tasks:
        raise RuntimeError(f"Expected at least 1 test task in {path}; found 0")
    return tasks


def _resolve_image(
    path: Path, lineno: int, task_id: str, key: str, value: Any
) -> None:
    """Verify a mode-control image exists and can be decoded."""
    if not isinstance(value, str) or not value.strip():
        raise TypeError(f"{path}:{lineno} task={task_id!r}: {key} must be a path string")
    image_path = Path(value).expanduser()
    if not image_path.is_absolute():
        candidate = _REPO_ROOT / image_path
        image_path = image_path if image_path.exists() else candidate
    if not image_path.is_file():
        raise FileNotFoundError(
            f"{path}:{lineno} task={task_id!r}: {key} does not exist: {image_path}"
        )
    try:
        with Image.open(image_path) as image:
            image.verify()
    except Exception as exc:
        raise ValueError(
            f"{path}:{lineno} task={task_id!r}: {key} is not a readable image: "
            f"{image_path}"
        ) from exc


def _preflight_tasks(
    path: Path,
    records: list[tuple[int, dict[str, Any]]],
    backend: str,
    runtime: str | None,
    resolution: str,
) -> list[dict[str, Any]]:
    """Validate the complete batch before API access or checkpoint loading."""
    from models.gen_cg_video import VideoGenerationMode

    all_modes = {mode.value for mode in VideoGenerationMode}
    minimax_api_modes = {
        VideoGenerationMode.TEXT_TO_VIDEO.value,
        VideoGenerationMode.FIRST_FRAME_TO_VIDEO.value,
    }
    seen_ids: set[str] = set()
    tasks = []

    for lineno, task in records:
        task_id = task.get("task_id")
        prefix = f"{path}:{lineno} task={task_id!r}"
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError(f"{prefix}: task_id must be a non-empty string")
        if task_id in seen_ids:
            raise ValueError(f"{prefix}: duplicate task_id would overwrite its output")
        seen_ids.add(task_id)

        mode = task.get("mode", VideoGenerationMode.TEXT_TO_VIDEO.value)
        if mode not in all_modes:
            raise ValueError(
                f"{prefix}: unsupported mode {mode!r}; expected one of {sorted(all_modes)}"
            )
        prompt = task.get("prompt", "")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError(f"{prefix}: prompt must be a non-empty string")
        duration = task.get("duration_sec", 5)
        if (
            isinstance(duration, bool)
            or not isinstance(duration, (int, float))
            or duration <= 0
        ):
            raise ValueError(f"{prefix}: duration_sec must be a positive number")
        seed = task.get("seed", 42)
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise TypeError(f"{prefix}: seed must be an integer")

        if backend == "minimax-h3" and runtime == "api":
            if mode not in minimax_api_modes:
                raise NotImplementedError(
                    f"{prefix}: MiniMax H3 API does not support {mode}; "
                    f"supported modes: {sorted(minimax_api_modes)}"
                )
            if duration not in (6, 10):
                raise ValueError(
                    f"{prefix}: MiniMax H3 API duration_sec must be 6 or 10"
                )
            if resolution.upper() == "1080P" and duration != 6:
                raise ValueError(f"{prefix}: MiniMax H3 API supports 1080P only for 6s")
        if backend == "minimax-h3" and runtime == "local" and duration > 15:
            raise ValueError(f"{prefix}: MiniMax H3 local duration_sec must be <= 15")

        first = task.get("first_frame_path")
        last = task.get("last_frame_path")
        references = task.get("reference_image_paths")
        expected = {
            VideoGenerationMode.TEXT_TO_VIDEO.value: (False, False, False),
            VideoGenerationMode.FIRST_FRAME_TO_VIDEO.value: (True, False, False),
            VideoGenerationMode.FIRST_LAST_FRAME_TO_VIDEO.value: (True, True, False),
            VideoGenerationMode.REFERENCE_TO_VIDEO.value: (False, False, True),
        }[mode]
        actual = (first is not None, last is not None, references is not None)
        if actual != expected:
            raise ValueError(
                f"{prefix}: mode={mode!r} requires first_frame_path={expected[0]}, "
                f"last_frame_path={expected[1]}, reference_image_paths={expected[2]}; "
                f"got {actual}"
            )
        if first is not None:
            _resolve_image(path, lineno, task_id, "first_frame_path", first)
        if last is not None:
            _resolve_image(path, lineno, task_id, "last_frame_path", last)
        if references is not None:
            if not isinstance(references, list) or not references:
                raise ValueError(
                    f"{prefix}: reference_image_paths must be a non-empty list"
                )
            if (
                backend == "minimax-h3"
                and runtime == "local"
                and len(references) > 9
            ):
                raise ValueError(
                    f"{prefix}: MiniMax H3 local supports at most 9 references"
                )
            for index, reference in enumerate(references):
                _resolve_image(
                    path, lineno, task_id, f"reference_image_paths[{index}]", reference
                )
        tasks.append(task)
    return tasks


def _backend_kwargs(backend: str, runtime: str | None) -> dict[str, Any]:
    """Mirror the real runner's model settings through documented env vars."""
    cache_dir = os.environ.get("GAMEFACTORY3A_API_CACHE")
    if backend == "happywan":
        return {
            "cache_dir": cache_dir,
            "resolution": os.environ.get("HAPPYWAN_RESOLUTION", "480P"),
            "ratio": os.environ.get("HAPPYWAN_RATIO", "adaptive"),
            "verbose": True,
        }
    if backend == "loopling":
        return {
            "cache_dir": cache_dir,
            "resolution": os.environ.get("LOOPLING_RESOLUTION", "480p"),
            "ratio": os.environ.get("LOOPLING_RATIO"),
            "verbose": True,
        }
    if backend == "haryai":
        return {
            "cache_dir": cache_dir,
            "resolution": os.environ.get("HARYAI_RESOLUTION", "480p"),
            "ratio": os.environ.get("HARYAI_RATIO"),
            "verbose": True,
        }
    if backend == "atlascloud":
        return {
            "cache_dir": cache_dir,
            "resolution": os.environ.get("ATLASCLOUD_RESOLUTION", "720p"),
            "ratio": os.environ.get("ATLASCLOUD_RATIO", "auto"),
            "verbose": True,
        }
    if backend == "martllm":
        return {
            "cache_dir": cache_dir,
            "resolution": os.environ.get("MARTLLM_RESOLUTION", "720p"),
            "ratio": os.environ.get("MARTLLM_RATIO"),
            "verbose": True,
        }
    if backend == "aiapi-network":
        return {
            "cache_dir": cache_dir,
            "resolution": os.environ.get("AIAPI_NETWORK_RESOLUTION", "480p"),
            "ratio": os.environ.get("AIAPI_NETWORK_RATIO"),
            "verbose": True,
        }
    if backend == "seedance":
        return {
            "cache_dir": cache_dir,
            "timeout": _env_number("SEEDANCE_TASK_TIMEOUT", 1800, int),
            "poll_interval": _env_number("SEEDANCE_POLL_INTERVAL", 3.0, float),
            "max_retries": _env_number("SEEDANCE_MAX_RETRIES", 3, int),
            "resolution": os.environ.get("SEEDANCE_RESOLUTION", "720p"),
            "ratio": os.environ.get("SEEDANCE_RATIO", "16:9"),
            "generate_audio": _env_bool("SEEDANCE_GENERATE_AUDIO", True),
            "watermark": _env_bool("SEEDANCE_WATERMARK", False),
            "verbose": True,
        }
    return {
        "runtime": runtime,
        "comfyui_path": os.environ.get("COMFYUI_PATH"),
        "hf_cache_dir": os.environ.get("HUGGINGFACE_HUB_CACHE"),
        "hf_revision": os.environ.get("MINIMAX_H3_HF_REVISION"),
        "local_files_only": _env_bool("MINIMAX_LOCAL_FILES_ONLY"),
        "width": _env_number("MINIMAX_WIDTH", 864, int),
        "height": _env_number("MINIMAX_HEIGHT", 480, int),
        "fps": _env_number("MINIMAX_FPS", 24.0, float),
        "steps": _env_number("MINIMAX_STEPS", 20, int),
        "scheduler": os.environ.get("MINIMAX_SCHEDULER", "simple"),
        "sampler_mode": os.environ.get("MINIMAX_SAMPLER_MODE", "res_multistep"),
        "ref_image_size": os.environ.get("MINIMAX_REF_IMAGE_SIZE", "match"),
        "cache_dir": cache_dir,
        "timeout": _env_number("MINIMAX_TASK_TIMEOUT", 1800, int),
        "poll_interval": _env_number("MINIMAX_POLL_INTERVAL", 3.0, float),
        "max_retries": _env_number("MINIMAX_MAX_RETRIES", 3, int),
        "resolution": os.environ.get("MINIMAX_RESOLUTION", "768P"),
        "prompt_optimizer": _env_bool("MINIMAX_PROMPT_OPTIMIZER", True),
        "fast_pretreatment": _env_bool("MINIMAX_FAST_PRETREATMENT", False),
        "verbose": True,
    }


@unittest.skipUnless(BACKEND or TASKS_ENV, "Real generation requires CG_VIDEO_BACKEND and CG_VIDEO_TEST_TASKS")
class TestGenCGVideoPipeline(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not BACKEND:
            raise RuntimeError(
                "Set CG_VIDEO_BACKEND to 'seedance', 'minimax-h3', 'happywan', 'loopling', 'haryai', 'atlascloud', 'martllm', or 'aiapi-network' "
                "before running a real generation test"
            )
        if not TASKS_ENV:
            raise RuntimeError(
                "CG_VIDEO_TEST_TASKS must point to a local cg_tasks.jsonl"
            )

        cls.tasks_path = Path(TASKS_ENV).expanduser()
        if not cls.tasks_path.is_absolute():
            cls.tasks_path = _REPO_ROOT / cls.tasks_path
        if not cls.tasks_path.is_file():
            raise FileNotFoundError(f"CG task JSONL not found: {cls.tasks_path}")

        from pipeline.assets_gen.gen_cg_video.run import (
            BACKENDS,
            load_model,
            make_operator,
            resolve_ckpt,
        )

        if BACKEND not in BACKENDS:
            raise RuntimeError(
                f"Unknown CG_VIDEO_BACKEND={BACKEND!r}; choose one of "
                f"{sorted(BACKENDS)}"
            )

        runtime = None
        if BACKEND == "minimax-h3":
            runtime = os.environ.get("MINIMAX_H3_RUNTIME")
            if runtime not in {"api", "local"}:
                raise RuntimeError(
                    "MINIMAX_H3_RUNTIME must be explicitly set to 'api' or 'local' "
                    "before running a real generation test"
                )

        backend_kwargs = _backend_kwargs(BACKEND, runtime)
        records = _read_tasks(cls.tasks_path)
        if TASK_ID_ENV:
            records = [
                record for record in records if record[1].get("task_id") == TASK_ID_ENV
            ]
            if not records:
                raise RuntimeError(
                    f"CG_VIDEO_TEST_TASK_ID={TASK_ID_ENV!r} was not found in "
                    f"{cls.tasks_path}"
                )
        cls.tasks = _preflight_tasks(
            cls.tasks_path,
            records,
            BACKEND,
            runtime,
            str(backend_kwargs["resolution"]),
        )
        ckpt = resolve_ckpt(BACKEND, CKPT)
        modes = ", ".join(
            sorted({task.get("mode", "text_to_video") for task in cls.tasks})
        )
        print("[test] CG Video real-generation plan")
        print(f"       backend={BACKEND}  runtime={runtime or 'api'}  model={ckpt}")
        print(f"       tasks={len(cls.tasks)}  modes={modes}")
        print(f"       jsonl={cls.tasks_path}")
        print(f"       output={OUT_DIR}")
        print("[test] Preflight passed; loading the selected backend now.")

        cls.model = load_model(
            ckpt,
            device=os.environ.get("CG_VIDEO_DEVICE", "cuda"),
            backend=BACKEND,
            **backend_kwargs,
        )
        cls.operator = make_operator(cls.model, output_dir=str(OUT_DIR))

    @classmethod
    def tearDownClass(cls):
        model = getattr(cls, "model", None)
        if model is not None:
            model.unload()

    def test_run_all_tasks(self):
        from pipeline.assets_gen.gen_cg_video.run import run_from_jsonl

        results = run_from_jsonl(
            str(self.tasks_path), self.operator, task_filter=TASK_ID_ENV
        )

        self.assertEqual(len(results), len(self.tasks))
        for result in results:
            video = Path(result["video_path"])
            self.assertTrue(video.exists(), f"MP4 not found: {video}")
            self.assertGreater(
                video.stat().st_size, 1024, "MP4 file suspiciously small."
            )
            with video.open("rb") as stream:
                self.assertIn(
                    b"ftyp", stream.read(64), "Generated artifact is not an MP4."
                )
            self.assertGreater(result["elapsed_sec"], 0)
            print(
                f"  [ok] {result['task_id']} → {video.name}  "
                f"({result['elapsed_sec']}s)"
            )


class TestPaidSubmitIsSentOnce(unittest.TestCase):
    """An unclear answer or a redirect must not send the paid submit again."""

    BACKENDS = {
        "seedance": ({"id": "task-1"},
                     {"status": "succeeded", "content": {"video_url": "https://media.example/clip.mp4"}}),
        "minimax-h3": ({"task_id": "task-1"}, {"status": "Success", "file_id": "file-1"},
                       {"file": {"download_url": "https://media.example/clip.mp4"}}),
    }

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        # Below the redirect handling of `requests`, so a followed redirect counts as well.
        stack.enter_context(mock.patch("requests.adapters.HTTPAdapter.send", side_effect=self.send))
        stack.enter_context(mock.patch("models.common.cloud_api.time.sleep"))

    def send(self, request, **options):
        self.methods.append(request.method)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        answer.request, answer.url = request, request.url
        return answer

    @staticmethod
    def reply(status, body=None, **headers):
        import requests

        response = requests.Response()
        response.status_code = status
        response.headers.update(headers)
        response._content = b"mp4" if body is None else json.dumps(body).encode()
        return response

    def infer(self, backend, *answers):
        from models.gen_cg_video import MiniMaxH3Model, SeedanceModel, VideoGenerationInput

        self.methods, self.answers = [], list(answers)
        model = (SeedanceModel(api_key="offline") if backend == "seedance"
                 else MiniMaxH3Model(runtime="api", api_key="offline"))
        self.addCleanup(model.unload)
        return model.infer(VideoGenerationInput("text_to_video", "The gates open.", 6))

    def test_unclear_submit_is_not_repeated(self):
        import requests
        from models.common import cloud_api

        for backend in self.BACKENDS:
            for answer in (requests.ReadTimeout("timed out"), requests.ConnectionError("reset"),
                           self.reply(500), self.reply(503)):
                with self.subTest(backend=backend, answer=answer):
                    with self.assertRaisesRegex(cloud_api.CloudAPIServerError, "accepted and billed"):
                        self.infer(backend, *[answer] * 4)
                    self.assertEqual(self.methods, ["POST"])

    def test_redirected_submit_is_not_sent_again(self):
        from models.common import cloud_api

        for backend, bodies in self.BACKENDS.items():
            for status in (307, 308):
                with self.subTest(backend=backend, status=status):
                    moved = self.reply(status, Location="https://moved.example/")
                    with self.assertRaisesRegex(cloud_api.CloudAPIError, "check the base URL"):
                        self.infer(backend, moved, *(self.reply(200, body) for body in (*bodies, None)))
                    self.assertEqual(self.methods, ["POST"])

    def test_polls_and_download_still_follow_redirects(self):
        for backend, (submitted, *rest) in self.BACKENDS.items():
            with self.subTest(backend=backend):
                answers = [self.reply(200, submitted)]
                for body in (*rest, None):
                    answers += [self.reply(307, Location="https://moved.example/"), self.reply(200, body)]
                self.assertEqual(self.infer(backend, *answers), b"mp4")
                self.assertEqual(self.methods, ["POST"] + ["GET", "GET"] * (len(rest) + 1))

    def test_rate_limited_submit_and_failed_poll_are_still_retried(self):
        import requests

        for backend, (submitted, *rest) in self.BACKENDS.items():
            with self.subTest(backend=backend):
                self.assertEqual(self.infer(
                    backend, self.reply(429), self.reply(200, submitted), requests.ReadTimeout("timed out"),
                    *(self.reply(200, body) for body in rest), self.reply(200),
                ), b"mp4")
                self.assertEqual(self.methods, ["POST", "POST"] + ["GET"] * (len(rest) + 2))


class TestHappyWanOffline(unittest.TestCase):
    """Exercise the provider protocol with a temporary cache and no network."""

    def setUp(self):
        from models.gen_cg_video import VideoGenerationInput

        stack = ExitStack()
        self.addCleanup(stack.close)
        self.cache = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline"}))
        self.http = stack.enter_context(mock.patch("requests.Session.request", autospec=True))
        self.request = VideoGenerationInput("text_to_video", "The gates open.", 2)
        self.submitted = self.reply(task_id="task-1")
        self.done = self.reply(task_status="SUCCEEDED", video_url="https://media.example/clip.mp4")
        self.video = mock.Mock(ok=True, status_code=200, content=b"\x00\x00\x00\x18ftypmp42")

    @staticmethod
    def reply(**output):
        response = mock.Mock(ok=True, status_code=200)
        response.json.return_value = {"output": output}
        return response

    def model(self, checkpoint="happywan", **options):
        from models.gen_cg_video import HappyWanModel

        model = HappyWanModel(checkpoint, cache_dir=self.cache,
                              **{"workspace_id": "fixture", "region": "cn-beijing", **options})
        self.addCleanup(model.unload)
        return model

    def test_request_modes_and_image_order(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        red, blue = (Image.new("RGB", (320, 240), color) for color in ("red", "blue"))
        model = self.model("happywan-prime", ratio="16:9", resolution="480p", generate_audio=False)
        cases = (
            ("text_to_video", {}, []),
            ("first_frame_to_video", {"first_frame": red}, [("first_frame", red)]),
            ("first_last_frame_to_video", {"first_frame": red, "last_frame": blue},
             [("first_frame", red), ("last_frame", blue)]),
            ("reference_to_video", {"reference_images": (blue, red)},
             [("reference_image", blue), ("reference_image", red)]),
        )
        for mode, images, roles in cases:
            with self.subTest(mode=mode):
                self.http.side_effect = [self.submitted, self.done, self.video]
                model.infer(VideoGenerationInput(mode, self.request.prompt, 5.0, **images))
                inputs = {"prompt": self.request.prompt}
                if roles:
                    inputs["media"] = [{"type": role, "url": cloud_api.image_to_data_uri(image)}
                                       for role, image in roles]
                self.assertEqual(self.http.call_args_list[-3].kwargs["json"], {
                    "model": "happywan-prime", "input": inputs,
                    "parameters": {
                        "reference_task_type": "reference" if mode == "reference_to_video" else "auto",
                        "ratio": "adaptive" if "first_frame" in images else "16:9",
                        "duration": 5, "resolution": "480P", "audio": False,
                        "watermark": False, "output_format": "mp4",
                    },
                })

    def test_invalid_parameters(self):
        from models.gen_cg_video import VideoGenerationInput

        model = self.model()
        for duration in (1, 2.5, 46):
            with self.assertRaisesRegex(ValueError, "integer from 2 to 45"):
                model.infer(VideoGenerationInput("text_to_video", "Gates", duration))
        for options in ({"ratio": "2:1"}, {"resolution": "4K"}, {"workspace_id": "bad.host"},
                        {"region": "unknown"}, {"checkpoint": "happywan-prime-us"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.model(**options)
        image = Image.new("RGB", (239, 320))
        with self.assertRaisesRegex(ValueError, "per side"):
            model.infer(VideoGenerationInput("first_frame_to_video", "Gates", 2, first_frame=image))
        with self.assertRaisesRegex(ValueError, "at most 50"):
            model.infer(VideoGenerationInput("reference_to_video", "Gates", 2, reference_images=(image,) * 51))
        self.http.assert_not_called()

    def test_resume_and_replay_without_resubmitting(self):
        import requests
        from models.common import cloud_api

        self.http.side_effect = [self.submitted, self.reply(task_status="RUNNING"),
                                 self.done, requests.Timeout("download"), self.done, self.video]
        with mock.patch.object(cloud_api, "time") as clock, self.assertRaises(cloud_api.CloudTaskTimeout):
            clock.monotonic.side_effect = [0, 2]
            self.model(timeout=1).infer(self.request)
        with mock.patch("models.common.task_recovery.time.time", return_value=cloud_api.time.time() + 25 * 3600):
            with self.assertRaisesRegex(cloud_api.CloudTaskFailed, "expired"):
                self.model().infer(self.request)
        with self.assertRaises(cloud_api.CloudAPIError):
            self.model(max_retries=0).infer(self.request)
        resumed = self.model()
        self.assertEqual(resumed.infer(self.request), self.video.content)
        self.assertTrue(resumed.last_call_info["resumed"])
        with mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
            cached = self.model()
            self.assertEqual(cached.infer(self.request), self.video.content)
            self.assertTrue(cached.last_call_info["cached"])
        api = "https://fixture.cn-beijing.maas.aliyuncs.com/api/v1"
        poll = ("GET", api + "/tasks/task-1")
        download = ("GET", "https://media.example/clip.mp4")
        calls = self.http.call_args_list
        self.assertEqual([call.args[1:] for call in calls], [
            ("POST", api + "/services/aigc/video-generation/video-synthesis"), poll, poll, download, poll, download,
        ])
        self.assertEqual(calls[0].args[0].headers["X-DashScope-Async"], "enable")
        for call in calls:
            if call.args[1:] == download:
                self.assertNotIn("Authorization", call.args[0].headers)
            else:
                self.assertEqual(call.args[0].headers["Authorization"], "Bearer offline")
                self.assertFalse(call.kwargs["allow_redirects"])

    def test_cache_is_scoped_to_checkpoint_and_workspace(self):
        self.http.side_effect = [self.submitted, self.done, self.video] * 3
        for model in (self.model(), self.model("happywan-prime"), self.model(workspace_id="other")):
            model.infer(self.request)
        self.assertEqual([c.kwargs["json"]["model"] for c in self.http.call_args_list if c.args[1] == "POST"],
                         ["happywan", "happywan-prime", "happywan"])

    def test_uncertain_and_terminal_tasks_block_resubmission(self):
        import requests
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        for status in ("FAILED", "CANCELED", "UNKNOWN", "timeout"):
            with self.subTest(status=status):
                self.http.reset_mock()
                self.http.side_effect = ([requests.Timeout()] if status == "timeout" else
                                         [self.submitted, self.reply(task_status=status)])
                request = VideoGenerationInput("text_to_video", status, 2)
                for _ in range(2):
                    with self.assertRaises(cloud_api.CloudAPIError):
                        self.model(max_retries=2).infer(request)
                self.assertEqual([call.args[1] for call in self.http.call_args_list],
                                 ["POST"] if status == "timeout" else ["POST", "GET"])


class TestLooplingOffline(unittest.TestCase):
    """Exercise the provider protocol with a temporary cache and no network."""

    API = "https://loopling.ai/v1"
    CLIP = "vgen_3f0c8a52-6d1e-4b7a-9c35-e2a8d4f61b90"
    LINK = "https://media.example/clip.mp4?signature=s"
    MP4 = b"\x00\x00\x00\x18ftypmp42"

    def setUp(self):
        from models.gen_cg_video import VideoGenerationInput

        stack = ExitStack()
        self.addCleanup(stack.close)
        self.cache = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(mock.patch.dict(os.environ, {"LOOPLING_API_KEY": "offline"}))
        stack.enter_context(mock.patch("requests.Session.request", autospec=True, side_effect=self.serve))
        self.now = 0.0
        self.sleep = stack.enter_context(mock.patch("models.common.cloud_api.time.sleep", side_effect=self.advance))
        for clock in ("models.common.cloud_api.time.monotonic", "models.gen_cg_video.loopling_model.monotonic"):
            stack.enter_context(mock.patch(clock, side_effect=lambda: self.now))
        self.request = VideoGenerationInput("text_to_video", "The gates open.", 5)
        limits = {"resolutions": ["480p", "720p"], "aspect_ratios": ["16:9", "9:16", "adaptive"],
                  "duration_seconds": {"min": 4, "max": 15}, "references": {"images": 9},
                  "frames": True, "sound_always": False}
        row = {"type": "video", "available": True, "constraints": limits,
               "availability": {"resolutions": {"480p": True, "720p": True}}}
        self.models = [
            {**row, "id": "seedance-2.0-mini"},
            {**row, "id": "paused", "available": False},
            {**row, "id": "limited", "availability": {"resolutions": {"480p": True, "720p": False}},
             "constraints": {**limits, "last_frame": False, "sound_always": True}},
            {**row, "id": "no-frames", "constraints": {**limits, "frames": False}},
            {"id": "picture", "type": "image", "available": True},
        ]
        self.running = self.reply(200, id=self.CLIP, status="running", estimated_seconds=138,
                                  created_at="2026-12-24T02:00:00Z", deadline_at="2026-12-24T03:10:00Z")
        # The last answer of a list repeats.
        self.answers = {
            "submit": [self.reply(202, id=self.CLIP, status="queued", ink_reserved=30)],
            "poll": [self.reply(200, id=self.CLIP, status="succeeded", ink_charged=30,
                                usd_payg_charged=0.3, video={"url": self.LINK})],
            "download": [mock.Mock(ok=True, status_code=200, content=self.MP4)],
        }
        self.calls = []

    def advance(self, seconds):
        self.now += seconds

    @staticmethod
    def reply(status, /, **body):
        response = mock.Mock(ok=status < 400, status_code=status, headers={}, text=str(body))
        response.json.return_value = body
        return response

    def refusal(self, status, message="Not this one."):
        return self.reply(status, error={"type": "some_error", "code": "c", "message": message})

    def gateway_page(self):
        response = mock.Mock(ok=False, status_code=502, headers={}, text="<html>load balancer</html>")
        response.json.side_effect = ValueError("not JSON")
        return response

    def serve(self, session, method, url, **options):
        kind = {f"{self.API}/models": "models", f"{self.API}/files": "upload", self.LINK: "download",
                f"{self.API}/video/generations": "submit",
                f"{self.API}/video/generations/{self.CLIP}": "poll"}[url]
        self.calls.append((kind, dict(session.headers), options))
        if kind == "models":
            return self.reply(200, data=self.models)
        if kind == "upload":
            data = options["files"]["file"][1]
            return self.reply(201, id=f"file_{hashlib.md5(data).hexdigest()}")
        queue = self.answers[kind]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def sent(self, kind):
        return [call for call in self.calls if call[0] == kind]

    def submissions(self):
        """(Idempotency-Key, body) of every submission so far."""
        return [(headers["Idempotency-Key"], options["json"])
                for _, headers, options in self.sent("submit")]

    def model(self, checkpoint="seedance-2.0-mini", **options):
        from models.gen_cg_video import LooplingModel

        model = LooplingModel(checkpoint, cache_dir=self.cache, **options)
        self.addCleanup(model.unload)
        return model

    def test_request_modes_and_uploads(self):
        from models.gen_cg_video import VideoGenerationInput

        red, blue = (Image.new("RGB", (320, 320), color) for color in ("red", "blue"))
        model = self.model(resolution="480P", generate_audio=False)
        model.infer(VideoGenerationInput("reference_to_video", "Gates", 5.0, reference_images=(red, blue)))
        ids = self.submissions()[0][1]["reference_image_urls"]
        self.assertEqual(len(set(ids)), 2)
        for mode, images, expected in (
            ("text_to_video", {}, {"aspect_ratio": "16:9"}),
            ("first_frame_to_video", {"first_frame": red},
             {"aspect_ratio": "adaptive", "first_frame_url": ids[0]}),
            ("first_last_frame_to_video", {"first_frame": red, "last_frame": blue},
             {"aspect_ratio": "adaptive", "first_frame_url": ids[0], "last_frame_url": ids[1]}),
        ):
            with self.subTest(mode=mode):
                self.assertEqual(model.infer(VideoGenerationInput(mode, "Gates", 5.0, **images)), self.MP4)
                self.assertEqual(self.submissions()[-1][1], {
                    "model": "seedance-2.0-mini", "prompt": "Gates", "duration": 5, "seed": 42,
                    "resolution": "480p", "generate_audio": False,
                    "metadata": {"client": "3AGameFactory"}, **expected,
                })
        self.assertEqual(len({key for key, _ in self.submissions()}), 4)
        self.assertEqual(model.last_call_info["usd_payg_charged"], 0.3)
        for kind, headers, options in self.calls:
            if kind == "download":
                self.assertNotIn("Authorization", headers)
            else:
                self.assertEqual(headers["Authorization"], "Bearer offline")
                self.assertFalse(options["allow_redirects"])

    def test_settings_the_live_list_does_not_offer(self):
        from models.gen_cg_video import VideoGenerationInput

        image = Image.new("RGB", (320, 320))
        frame = VideoGenerationInput("first_frame_to_video", "Gates", 5, first_frame=image)
        for checkpoint, options, request, reason in (
            ("paused", {}, frame, "choose one of seedance-2.0-mini, limited, no-frames$"),
            ("picture", {}, frame, "on sale"),
            ("limited", {}, frame, "resolution must be one of 480p$"),
            ("limited", {"resolution": "480p", "generate_audio": False}, frame, "sound"),
            ("limited", {"resolution": "480p"}, VideoGenerationInput(
                "first_last_frame_to_video", "Gates", 5, first_frame=image, last_frame=image), "last frame"),
            ("no-frames", {}, frame, "first frame"),
            ("no-frames", {"ratio": "2:1"}, self.request, "ratio"),
            ("no-frames", {}, VideoGenerationInput("text_to_video", "Gates", 4.5), "whole number"),
            ("no-frames", {}, VideoGenerationInput("text_to_video", "Gates", 16), "from 4 to 15"),
            ("no-frames", {}, VideoGenerationInput(
                "reference_to_video", "Gates", 5, reference_images=(image,) * 10), "at most 9"),
        ):
            with self.subTest(checkpoint=checkpoint, reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.model(checkpoint, **options).infer(request)
        self.assertEqual({kind for kind, *_ in self.calls}, {"models"})
        with self.assertRaisesRegex(ValueError, "watermark"):
            self.model(watermark=True)

    def test_unclear_submission_is_repeated_under_the_same_key(self):
        import requests
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        accepted = self.answers["submit"][0]
        image = Image.new("RGB", (320, 320))
        for number, unclear in enumerate((
            requests.ReadTimeout("read timed out"), requests.exceptions.ChunkedEncodingError("cut off"),
            self.gateway_page(), self.refusal(500), self.refusal(409), self.reply(202),
        )):
            with self.subTest(number=number):
                self.calls.clear()
                # A refused repeat says nothing about the first attempt.
                self.answers["submit"] = [unclear, self.refusal(402), accepted]
                request = VideoGenerationInput("first_frame_to_video", f"Gates {number}", 5, first_frame=image)
                for _ in range(2):
                    with self.assertRaisesRegex(cloud_api.CloudAPIError, "may have been accepted and charged"):
                        self.model().infer(request)
                self.assertEqual(self.model().infer(request), self.MP4)
                first, *repeats = self.submissions()
                self.assertEqual(repeats, [first, first])

    def test_refusal_is_final_and_shown(self):
        from models.common import cloud_api

        accepted = self.answers["submit"][0]
        self.answers["submit"] = [self.refusal(status, "Add funds. " + "x" * 900)
                                  for status in (400, 401, 402, 422, 429, 502, 503)]
        for refusal in self.answers["submit"]:
            refusal.headers = {"Retry-After": "30"}
        self.answers["submit"].append(accepted)
        for status in (400, 401, 402, 422, 429, 502, 503):
            with self.subTest(status=status):
                with self.assertRaisesRegex(cloud_api.CloudAPIError, f"HTTP {status}: Add funds.") as caught:
                    self.model().infer(self.request)
                self.assertLess(len(str(caught.exception)), 600)
        self.sleep.assert_not_called()
        self.model().infer(self.request)
        self.assertEqual(len({key for key, _ in self.submissions()}), 8)

    def test_failed_clip_may_be_submitted_again(self):
        from models.common import cloud_api

        self.answers["poll"].insert(0, self.reply(200, id=self.CLIP, status="failed", ink_charged=0, error={
            "code": "content_rejected", "message": "The prompt was rejected."}))
        with self.assertRaisesRegex(cloud_api.CloudTaskFailed, "not charged: The prompt was rejected"):
            self.model().infer(self.request)
        self.model().infer(self.request)
        self.assertEqual(len({key for key, _ in self.submissions()}), 2)

    def test_wait_follows_the_deadline_and_an_accepted_clip_is_collected(self):
        import requests
        from models.common import cloud_api

        done = self.answers["poll"][0]
        self.answers["poll"] = [self.running]
        with self.assertRaisesRegex(cloud_api.CloudTaskTimeout, "Run the same request again") as caught:
            self.model(timeout=600).infer(self.request)
        self.assertEqual(caught.exception.task_id, self.CLIP)
        self.assertGreaterEqual(self.now, 70 * 60 + 60)      # deadline_at plus a minute, not `timeout`
        self.assertEqual(self.sleep.call_args_list[0].args, (13.8,))  # estimated_seconds / 10

        self.answers["poll"] = [requests.ReadTimeout("read timed out"), done, self.gateway_page(), done]
        self.answers["download"].insert(0, requests.ConnectionError("reset"))
        with self.assertRaisesRegex(cloud_api.CloudAPIError, self.CLIP):
            self.model(max_retries=0).infer(self.request)
        with self.assertRaisesRegex(cloud_api.CloudAPIError, self.CLIP):
            self.model(max_retries=0).infer(self.request)
        resumed = self.model()
        self.assertEqual(resumed.infer(self.request), self.MP4)
        self.assertTrue(resumed.last_call_info["resumed"])
        self.assertEqual(len(self.submissions()), 1)

        self.calls.clear()
        with mock.patch.dict(os.environ, {"LOOPLING_API_KEY": ""}):
            cached = self.model()
            self.assertEqual(cached.infer(self.request), self.MP4)
            self.assertTrue(cached.last_call_info["cached"])
            self.assertEqual(self.calls, [])
            with self.assertRaisesRegex(cloud_api.CloudAPIAuthError, "loopling.ai/developers/keys"):
                self.model(resolution="480p").infer(self.request)


class TestHaryAIOffline(unittest.TestCase):
    """Exercise the provider protocol with a temporary cache and no network."""

    API = "https://api.haryai.com/api"
    TASK = "task_9f2c41d07ab34e5c"
    LINK = "https://api.haryai.com/v1/media/clip.mp4"
    MP4 = b"\x00\x00\x00\x18ftypmp42"

    def setUp(self):
        from models.gen_cg_video import VideoGenerationInput

        stack = ExitStack()
        self.addCleanup(stack.close)
        self.cache = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(mock.patch.dict(os.environ, {"HARYAI_API_KEY": "offline"}))
        stack.enter_context(mock.patch("requests.Session.request", autospec=True, side_effect=self.serve))
        self.sleep = stack.enter_context(mock.patch("models.common.cloud_api.time.sleep"))
        self.request = VideoGenerationInput("text_to_video", "The gates open.", 5)
        # The last answer of a list repeats.
        self.answers = {
            "submit": [self.reply(200, id=self.TASK)],
            "poll": [self.reply(200, id=self.TASK, status="queued"),
                     self.reply(200, id=self.TASK, status="running"),
                     self.reply(200, id=self.TASK, status="succeeded", content={"video_url": self.LINK},
                                usage={"completion_tokens": 108000, "total_tokens": 108000})],
            "download": [mock.Mock(ok=True, status_code=200, content=self.MP4)],
        }
        self.calls = []

    @staticmethod
    def reply(status, /, **body):
        response = mock.Mock(ok=status < 400, status_code=status, headers={}, text=str(body))
        response.json.return_value = body
        return response

    def gateway_page(self, status=502):
        response = mock.Mock(ok=status < 400, status_code=status, headers={}, text="<html>load balancer</html>")
        response.json.side_effect = ValueError("not JSON")
        return response

    def serve(self, session, method, url, **options):
        kind = {("POST", f"{self.API}/v3/contents/generations/tasks"): "submit",
                ("GET", f"{self.API}/v3/contents/generations/tasks/{self.TASK}"): "poll",
                ("POST", f"{self.API}/v1/services/aigc/video-generation/video-synthesis"): "submit",
                ("GET", f"{self.API}/v1/tasks/{self.TASK}"): "poll",
                ("GET", self.LINK): "download"}[method, url]
        self.calls.append((kind, url, dict(session.headers), options))
        queue = self.answers[kind]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def bodies(self):
        return [options["json"] for kind, _, _, options in self.calls if kind == "submit"]

    def model(self, checkpoint="doubao-seedance-2-0-260128", **options):
        from models.gen_cg_video import HaryAIModel

        model = HaryAIModel(checkpoint, cache_dir=self.cache, **options)
        self.addCleanup(model.unload)
        return model

    def test_ark_request_modes(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        red, blue = (Image.new("RGB", (320, 320), color) for color in ("red", "blue"))
        urls = {id(image): cloud_api.image_to_data_uri(cloud_api.image_to_png_bytes(image))
                for image in (red, blue)}
        model = self.model(resolution="720P", generate_audio=False)
        for mode, images, ratio, expected in (
            ("text_to_video", {}, "16:9", ()),
            ("first_frame_to_video", {"first_frame": red}, "adaptive", (("first_frame", red),)),
            ("first_last_frame_to_video", {"first_frame": red, "last_frame": blue}, "adaptive",
             (("first_frame", red), ("last_frame", blue))),
            ("reference_to_video", {"reference_images": (red, blue)}, "16:9",
             (("reference_image", red), ("reference_image", blue))),
        ):
            with self.subTest(mode=mode):
                self.assertEqual(model.infer(VideoGenerationInput(mode, "Gates", 5.0, **images)), self.MP4)
                self.assertEqual(self.bodies()[-1], {
                    "model": "doubao-seedance-2-0-260128",
                    "content": [{"type": "text", "text": "Gates"}] + [
                        {"type": "image_url", "image_url": {"url": urls[id(image)]}, "role": role}
                        for role, image in expected],
                    "duration": 5, "resolution": "720p", "ratio": ratio,
                    "generate_audio": False, "watermark": False, "seed": 42,
                })
        self.assertEqual(model.last_call_info["usage"]["total_tokens"], 108000)
        for kind, _, headers, options in self.calls:
            if kind == "download":
                self.assertNotIn("Authorization", headers)
            else:
                self.assertEqual(headers["Authorization"], "Bearer offline")
                self.assertFalse(options["allow_redirects"])
        self.model("kling-4.5-preview-cn", resolution="1080p").infer(self.request)
        self.assertNotIn("seed", self.bodies()[-1])
        with self.assertRaisesRegex(ValueError, "whole number"):
            model.infer(VideoGenerationInput("text_to_video", "Gates", 4.5))

    def test_dashscope_models(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        image = Image.new("RGB", (320, 320))
        request = VideoGenerationInput("first_frame_to_video", "Gates", 5, first_frame=image)
        url = cloud_api.image_to_data_uri(cloud_api.image_to_png_bytes(image))
        done = self.reply(200, output={"task_id": self.TASK, "task_status": "SUCCEEDED", "video_url": self.LINK},
                          usage={"duration": 5})
        for checkpoint, seed in (("happywan", {}), ("wan3.0-video", {"seed": 42})):
            with self.subTest(checkpoint=checkpoint):
                self.answers["submit"] = [self.reply(200, output={"task_id": self.TASK, "task_status": "PENDING"})]
                self.answers["poll"] = [self.reply(200, output={"task_status": "RUNNING"}), done]
                self.assertEqual(self.model(checkpoint).infer(request), self.MP4)
                self.assertEqual(self.bodies()[-1], {
                    "model": checkpoint,
                    "input": {"prompt": "Gates", "media": [{"type": "first_frame", "url": url}]},
                    "parameters": {"duration": 5, "resolution": "720P", "ratio": "adaptive",
                                   "audio": True, "watermark": False, **seed},
                })
        self.assertEqual({headers.get("X-DashScope-Async") for kind, _, headers, _ in self.calls
                          if kind == "submit"}, {"enable"})
        self.answers["poll"] = [self.reply(200, output={
            "task_status": "FAILED", "code": "DataInspectionFailed", "message": "Blocked."})]
        with self.assertRaisesRegex(cloud_api.CloudTaskFailed, "failed, not charged: Blocked"):
            self.model("happywan").infer(self.request)

    def test_unclear_submission_is_never_repeated(self):
        import requests
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        for number, unclear in enumerate((
            requests.ReadTimeout("read timed out"), requests.exceptions.ChunkedEncodingError("cut off"),
            self.gateway_page(), self.gateway_page(200), self.reply(200),
        )):
            with self.subTest(number=number):
                self.calls.clear()
                self.answers["submit"] = [unclear]
                request = VideoGenerationInput("text_to_video", f"Gates {number}", 5)
                with self.assertRaisesRegex(cloud_api.CloudAPIError, "may have been accepted and charged"):
                    self.model().infer(request)
                with self.assertRaisesRegex(cloud_api.CloudAPIError, "may have been accepted without a task ID"):
                    self.model().infer(request)
                self.assertEqual(len(self.calls), 1)

    def test_refusal_is_final_and_shown(self):
        from models.common import cloud_api

        message = "Your balance has run out."
        refusals = [
            self.reply(400, error={"code": "InvalidParameter", "message": message}),
            self.reply(401, error={"code": "", "message": message, "type": "new_api_error"}),
            self.reply(402, code=402, message=message),
            self.reply(429, error={"code": "RateLimitExceeded", "message": message}),
            self.reply(503, error={"code": "model_not_found", "message": message}),
        ]
        accepted = self.answers["submit"][0]
        self.answers["submit"] = [*refusals, accepted]
        for refusal in refusals:
            with self.subTest(status=refusal.status_code), self.assertRaisesRegex(
                    cloud_api.CloudAPIError, f"HTTP {refusal.status_code}: {message}"):
                self.model().infer(self.request)
        self.sleep.assert_not_called()
        self.assertEqual(self.model().infer(self.request), self.MP4)

    def test_failed_task_may_be_submitted_again(self):
        from models.common import cloud_api

        self.answers["poll"].insert(0, self.reply(200, id=self.TASK, status="failed", error={
            "code": "OutputVideoSensitiveContentDetected", "message": "The output was refused."}))
        with self.assertRaisesRegex(cloud_api.CloudTaskFailed, "not charged: The output was refused"):
            self.model().infer(self.request)
        self.assertEqual(self.model().infer(self.request), self.MP4)
        self.assertEqual(len(self.bodies()), 2)

    def test_accepted_task_survives_poll_errors_and_is_collected(self):
        import requests
        from models.common import cloud_api

        done = self.answers["poll"][-1]
        # One run: errors while polling are retried.
        self.answers["poll"] = [requests.ConnectionError("reset"), self.gateway_page(), done]
        self.answers["download"].insert(0, requests.ConnectionError("reset"))
        self.assertEqual(self.model(max_retries=2, resolution="480p").infer(self.request), self.MP4)
        self.assertEqual(len(self.bodies()), 1)

        # Several runs: the saved task is collected, never submitted again.
        self.calls.clear()
        self.answers["poll"] = [requests.ReadTimeout("read timed out"), self.reply(200), done]
        self.answers["download"].insert(0, requests.ConnectionError("reset"))
        for _ in range(3):
            with self.assertRaisesRegex(cloud_api.CloudAPIError, f"Task {self.TASK} was accepted") as caught:
                self.model(max_retries=0).infer(self.request)
            self.assertEqual(caught.exception.task_id, self.TASK)
        resumed = self.model()
        self.assertEqual(resumed.infer(self.request), self.MP4)
        self.assertTrue(resumed.last_call_info["resumed"])
        self.assertEqual(len(self.bodies()), 1)

        self.calls.clear()
        with mock.patch.dict(os.environ, {"HARYAI_API_KEY": ""}):
            cached = self.model()
            self.assertEqual(cached.infer(self.request), self.MP4)
            self.assertTrue(cached.last_call_info["cached"])
            self.assertEqual(self.calls, [])
            with self.assertRaisesRegex(cloud_api.CloudAPIAuthError, "haryai.com/en/dashboard"):
                self.model(resolution="1080p").infer(self.request)
class TestAtlasCloudOffline(unittest.TestCase):
    """Exercise the Atlas Cloud protocol with a temporary cache and no network."""

    API = "https://api.atlascloud.ai/api/v1"
    LINK = "https://media.example/clip.mp4"
    MP4 = b"\x00\x00\x00\x18ftypmp42"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.cache = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(mock.patch.dict(os.environ, {"ATLASCLOUD_API_KEY": "offline"}))
        self.http = stack.enter_context(mock.patch("requests.Session.request", autospec=True))
        stack.enter_context(mock.patch("models.common.cloud_api.time.sleep"))
        self.submitted = self.reply(id="pred-1", status="processing")
        self.done = self.reply(id="pred-1", status="completed", outputs=[self.LINK])
        self.video = mock.Mock(ok=True, status_code=200, content=self.MP4)

    @staticmethod
    def reply(**data):
        response = mock.Mock(ok=True, status_code=200)
        response.json.return_value = {"code": 200, "message": "success", "data": data}
        return response

    def model(self, checkpoint="bytedance/seedance-2.6-flash", **options):
        from models.gen_cg_video import AtlasCloudModel

        model = AtlasCloudModel(checkpoint, cache_dir=self.cache, **options)
        self.addCleanup(model.unload)
        return model

    def test_request_modes_and_endpoints(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        red, blue = (Image.new("RGB", (320, 240), color) for color in ("red", "blue"))
        uri = lambda image: cloud_api.image_to_data_uri(cloud_api.image_to_png_bytes(image))  # noqa: E731
        model = self.model(resolution="1080P", generate_audio=False)
        cases = (
            ("text_to_video", {}, "text-to-video", {}),
            ("first_frame_to_video", {"first_frame": red}, "image-to-video", {"image": uri(red)}),
            ("first_last_frame_to_video", {"first_frame": red, "last_frame": blue}, "image-to-video",
             {"image": uri(red), "last_image": uri(blue)}),
            ("reference_to_video", {"reference_images": (blue, red)}, "reference-to-video",
             {"reference_images": [uri(blue), uri(red)]}),
        )
        for mode, images, task, extra in cases:
            with self.subTest(mode=mode):
                self.http.reset_mock()
                self.http.side_effect = [self.submitted, self.done, self.video]
                data = model.infer(VideoGenerationInput(mode, "Gates", 5.0, **images))
                self.assertEqual(data, self.MP4)
                post, poll, download = self.http.call_args_list
                self.assertEqual(post.args[1:3], ("POST", f"{self.API}/model/generateVideo"))
                self.assertEqual(post.kwargs["json"], {
                    "model": f"bytedance/seedance-2.6-flash/{task}", "prompt": "Gates", "duration": 5,
                    "resolution": "1080p", "aspect_ratio": "auto", "generate_audio": False,
                    "seed": 42, "watermark": False, **extra,
                })
                self.assertEqual(poll.args[1:3], ("GET", f"{self.API}/model/prediction/pred-1"))
                self.assertEqual(download.args[2], self.LINK)
                self.assertEqual(post.args[0].headers["Authorization"], "Bearer offline")
                self.assertNotIn("Authorization", download.args[0].headers)
                self.assertEqual(model.last_call_info["task_id"], "pred-1")

    def test_task_suffix_in_model_path_is_normalised(self):
        for checkpoint in ("bytedance/seedance-2.6-flash/text-to-video", "bytedance/seedance-2.6-flash/"):
            self.assertEqual(self.model(checkpoint).model_path, "bytedance/seedance-2.6-flash")

    def test_cache_and_failures(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        request = VideoGenerationInput("text_to_video", "Gates", 5)
        model = self.model()
        self.http.side_effect = [self.submitted, self.done, self.video]
        model.infer(request)
        self.http.reset_mock()
        self.assertEqual(model.infer(request), self.MP4)
        self.http.assert_not_called()
        self.assertTrue(model.last_call_info["cached"])

        other = VideoGenerationInput("text_to_video", "Failing", 5)
        for status in ("failed", "timeout"):
            with self.subTest(status=status):
                self.http.side_effect = [self.submitted, self.reply(id="pred-1", status=status)]
                with self.assertRaises(cloud_api.CloudTaskFailed):
                    model.infer(other)

    def test_errors(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        request = VideoGenerationInput("text_to_video", "Gates", 5)
        with self.assertRaises(ValueError):
            self.model().infer(VideoGenerationInput("text_to_video", "Gates", 4.5))
        self.http.side_effect = [self.submitted, self.reply(id="pred-1", status="completed", outputs=[])]
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "HTTPS video URL"):
            self.model().infer(request)
        with mock.patch.dict(os.environ, {"ATLASCLOUD_API_KEY": ""}):
            with self.assertRaisesRegex(cloud_api.CloudAPIAuthError, "utm_campaign=GameFactory-3A"):
                self.model().infer(VideoGenerationInput("text_to_video", "No key", 5))


class TestMartLLMOffline(unittest.TestCase):
    """Exercise the MartLLM protocol with a temporary cache and no network."""

    API = "https://api.martllm.com/v1"
    JOB = "6f1c0d2e-8a4b-4c3d-9e5f-1a2b3c4d5e6f"
    MP4 = b"\x00\x00\x00\x18ftypmp42"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.cache = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(mock.patch.dict(os.environ, {"MARTLLM_API_KEY": "mart_offline"}))
        stack.enter_context(mock.patch("requests.Session.request", autospec=True, side_effect=self.serve))
        stack.enter_context(mock.patch("models.common.cloud_api.time.sleep"))
        # The last answer of a list repeats.
        self.answers = {
            "submit": [self.reply(202, id=self.JOB, object="media.job", status="queued")],
            "poll": [self.reply(202, id=self.JOB, status="running"),
                     self.reply(200, id=self.JOB, status="succeeded",
                                usage={"cost_usd": 0.42, "cost_usdc": "420000"})],
            "download": [mock.Mock(ok=True, status_code=200, content=self.MP4)],
        }
        self.calls = []

    @staticmethod
    def reply(status, /, **body):
        response = mock.Mock(ok=status < 400, status_code=status, headers={}, text=str(body))
        response.json.return_value = body
        return response

    def serve(self, session, method, url, **options):
        kind = {f"{self.API}/video/generations": "submit",
                f"{self.API}/video/generations/{self.JOB}": "poll",
                f"{self.API}/media/artifacts/{self.JOB}/0": "download"}[url]
        self.calls.append((kind, method, dict(session.headers), options))
        queue = self.answers[kind]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def sent(self, kind):
        return [call for call in self.calls if call[0] == kind]

    def model(self, checkpoint="bytedance/seedance-2-6-flash", **options):
        from models.gen_cg_video import MartLLMModel

        model = MartLLMModel(checkpoint, cache_dir=self.cache, **options)
        self.addCleanup(model.unload)
        return model

    def test_request_modes_and_models(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        red, blue = (Image.new("RGB", (320, 240), color) for color in ("red", "blue"))
        uri = lambda image: cloud_api.image_to_data_uri(cloud_api.image_to_png_bytes(image))  # noqa: E731
        family = "bytedance/seedance-2-6-flash"
        cases = (
            ("text_to_video", {}, f"{family}-text-to-video-basic", {}),
            ("first_frame_to_video", {"first_frame": red}, f"{family}-image-to-video-basic",
             {"image_url": uri(red)}),
            ("first_last_frame_to_video", {"first_frame": red, "last_frame": blue},
             f"{family}-image-to-video-basic", {"image_url": uri(red), "end_image_url": uri(blue)}),
            ("reference_to_video", {"reference_images": (blue, red)},
             f"{family}-reference-to-video-basic", {"input_images": [uri(blue), uri(red)]}),
        )
        model = self.model(resolution="1080P", generate_audio=False)
        for mode, images, model_id, extra in cases:
            with self.subTest(mode=mode):
                self.calls.clear()
                self.answers["poll"] = [self.reply(200, id=self.JOB, status="succeeded")]
                data = model.infer(VideoGenerationInput(mode, "Gates", 5.0, **images))
                self.assertEqual(data, self.MP4)
                self.assertEqual([(kind, method) for kind, method, _, _ in self.calls],
                                 [("submit", "POST"), ("poll", "GET"), ("download", "GET")])
                (_, _, headers, options), = self.sent("submit")
                self.assertEqual(options["json"], {
                    "model": model_id, "prompt": "Gates", "duration_seconds": 5,
                    "resolution": "1080p", "audio": False, "seed": 42,
                    "metadata": {"client": "3AGameFactory"}, **extra,
                })
                self.assertEqual(headers["Authorization"], "Bearer mart_offline")
                self.assertRegex(headers["Idempotency-Key"], r"^[0-9a-f]{32}$")
                self.assertFalse(options["allow_redirects"])
                # The file comes from the API host, never with the key to another one.
                self.assertEqual(self.sent("download")[0][2]["Authorization"], "Bearer mart_offline")
                self.assertEqual(model.last_call_info["task_id"], self.JOB)
                self.assertEqual(model.last_call_info["model"], model_id)

    def test_full_model_id_and_ratio(self):
        from models.gen_cg_video import VideoGenerationInput

        model = self.model("kling/kling-v3-standard-text-to-video", ratio="9:16")
        model.infer(VideoGenerationInput("text_to_video", "Gates", 5))
        body = self.sent("submit")[0][3]["json"]
        self.assertEqual(body["model"], "kling/kling-v3-standard-text-to-video")
        self.assertEqual(body["aspect_ratio"], "9:16")
        for ratio in (None, "auto", "adaptive"):
            with self.subTest(ratio=ratio):
                self.assertNotIn("aspect_ratio", self.model(ratio=ratio)._body(
                    VideoGenerationInput("text_to_video", "Gates", 5)))

    def test_poll_until_done_and_cache(self):
        from models.gen_cg_video import VideoGenerationInput

        request = VideoGenerationInput("text_to_video", "Gates", 5)
        model = self.model()
        self.assertEqual(model.infer(request), self.MP4)
        self.assertEqual(len(self.sent("poll")), 2)
        self.assertEqual(model.last_call_info["usage"]["cost_usd"], 0.42)
        self.calls.clear()
        self.assertEqual(model.infer(request), self.MP4)
        self.assertEqual(self.calls, [])
        self.assertTrue(model.last_call_info["cached"])

    def test_failed_clip_is_not_charged_and_may_be_sent_again(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        request = VideoGenerationInput("text_to_video", "Failing", 5)
        for status in ("failed", "canceled", "expired"):
            with self.subTest(status=status):
                self.calls.clear()
                self.answers["poll"] = [self.reply(200, id=self.JOB, status=status,
                                                   error={"message": "No offer could make it."})]
                with self.assertRaisesRegex(cloud_api.CloudTaskFailed,
                                            f"{status}, not charged: No offer could make it"):
                    self.model().infer(request)
                self.assertEqual(len(self.sent("submit")), 1)

    def test_unclear_submission_is_repeated_under_the_same_key(self):
        import requests
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        request = VideoGenerationInput("text_to_video", "Gates", 5)
        submitted = self.answers["submit"][0]
        self.answers["submit"] = [requests.ConnectionError("reset"), submitted]
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "may have been accepted"):
            self.model().infer(request)
        self.assertEqual(self.model().infer(request), self.MP4)
        first, second = (call[2]["Idempotency-Key"] for call in self.sent("submit"))
        self.assertEqual(first, second)

    def test_refusal_is_final_and_clears_the_checkpoint(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        request = VideoGenerationInput("text_to_video", "Gates", 7)
        self.answers["submit"] = [
            self.reply(400, error={"type": "invalid_request_error", "code": "invalid_request",
                                   "message": "duration_seconds 7 is not offered."}),
            self.reply(202, id=self.JOB, status="queued"),
        ]
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "duration_seconds 7 is not offered"):
            self.model().infer(request)
        self.model().infer(request)
        first, second = (call[2]["Idempotency-Key"] for call in self.sent("submit"))
        self.assertNotEqual(first, second)

    def test_expired_file_stops_until_the_checkpoint_is_removed(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        request = VideoGenerationInput("text_to_video", "Gates", 5)
        finished = self.answers["download"][0]
        # Any other 404 says nothing about the file, so the clip stays collectable.
        self.answers["download"] = [
            self.reply(404, error={"type": "not_found_error", "code": code, "message": "Gone."})
            for code in ("not_found", "artifact_expired")] + [finished]
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "again to collect it at no extra cost"):
            self.model().infer(request)
        for _ in range(2):
            with self.assertRaisesRegex(cloud_api.CloudTaskFailed, "artifact_expired and cannot be resumed") as caught:
                self.model().infer(request)
            self.assertNotIn("no extra cost", str(caught.exception))
            self.assertEqual(caught.exception.task_id, self.JOB)
        # The second run stopped at the checkpoint, without another request.
        self.assertEqual((len(self.sent("submit")), len(self.sent("download"))), (1, 2))

        checkpoint, = (Path(self.cache) / "martllm" / "pending").glob("*.json")
        self.assertIn(str(checkpoint), str(caught.exception))
        checkpoint.unlink()
        self.assertEqual(self.model().infer(request), self.MP4)
        self.assertEqual(len(self.sent("submit")), 2)

    def test_errors(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        with self.assertRaisesRegex(ValueError, "whole number"):
            self.model().infer(VideoGenerationInput("text_to_video", "Gates", 4.5))
        with self.assertRaisesRegex(ValueError, "watermark"):
            self.model(watermark=True)
        self.answers["download"] = [mock.Mock(ok=True, status_code=200, content=b"<html>")]
        with self.assertRaisesRegex(cloud_api.CloudAPIError, "not an MP4"):
            self.model().infer(VideoGenerationInput("text_to_video", "Not a clip", 5))
        with mock.patch.dict(os.environ, {"MARTLLM_API_KEY": ""}):
            with self.assertRaisesRegex(cloud_api.CloudAPIAuthError, "ref=agent:gamefactory-3a"):
                self.model().infer(VideoGenerationInput("text_to_video", "No key", 5))


class TestAIAPINetworkOffline(unittest.TestCase):
    """Exercise the AI API protocol with a temporary cache and no network."""

    API = "https://api.aiapi.network/v1"
    JOB = "job_3Kd8"
    LINK = f"{API}/files/file_1"
    MP4 = b"\x00\x00\x00\x18ftypmp42"

    def setUp(self):
        from models.gen_cg_video import VideoGenerationInput

        stack = ExitStack()
        self.addCleanup(stack.close)
        self.cache = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(mock.patch.dict(os.environ, {"AI_API_KEY": "offline"}))
        stack.enter_context(mock.patch("requests.Session.request", autospec=True, side_effect=self.serve))
        self.sleep = stack.enter_context(mock.patch("models.common.cloud_api.time.sleep"))
        self.request = VideoGenerationInput("text_to_video", "The gates open.", 5)
        # The last answer of a list repeats.
        self.answers = {
            "submit": [self.reply(202, id=self.JOB, status="queued", results=[], error=None)],
            "poll": [self.reply(200, id=self.JOB, status="running", results=[], error=None),
                     self.reply(200, id=self.JOB, status="completed", results=[{"index": 0, "url": self.LINK}])],
            "download": [mock.Mock(ok=True, status_code=200, content=self.MP4)],
        }
        self.calls = []

    @staticmethod
    def reply(status, /, **body):
        response = mock.Mock(ok=status < 400, status_code=status, headers={}, text=str(body))
        response.json.return_value = body
        return response

    def refusal(self, status, message="Not this one."):
        return self.reply(status, error={"type": "some_error", "code": "c", "message": message})

    def serve(self, session, method, url, **options):
        kind = {("POST", f"{self.API}/video/generations"): "submit",
                ("GET", f"{self.API}/video/generations/{self.JOB}"): "poll",
                ("GET", self.LINK): "download"}[method, url]
        self.calls.append((kind, dict(session.headers), options))
        queue = self.answers[kind]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def submissions(self):
        """(Idempotency-Key, body) of every submission so far."""
        return [(headers["Idempotency-Key"], options["json"])
                for kind, headers, options in self.calls if kind == "submit"]

    def model(self, checkpoint="seedance-2-5-flash", **options):
        from models.gen_cg_video import AIAPINetworkModel

        model = AIAPINetworkModel(checkpoint, cache_dir=self.cache, **options)
        self.addCleanup(model.unload)
        return model

    def test_request_modes(self):
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        red = Image.new("RGB", (320, 320), "red")
        frame = {"image_url": cloud_api.image_to_data_uri(cloud_api.image_to_png_bytes(red))}
        for checkpoint, mode, images, options, expected in (
            ("seedance-2-5-flash", "text_to_video", {}, {"ratio": "9:16"},
             {"model": "seedance-2-5-flash-text-to-video-basic", "aspect_ratio": "9:16"}),
            ("seedance-2-5-flash", "first_frame_to_video", {"first_frame": red}, {},
             {"model": "seedance-2-5-flash-image-to-video-basic", **frame}),
            ("wan-3-0-image-to-video", "first_frame_to_video", {"first_frame": red}, {},
             {"model": "wan-3-0-image-to-video", **frame}),
        ):
            with self.subTest(checkpoint=checkpoint, mode=mode):
                model = self.model(checkpoint, resolution="480P", generate_audio=False, **options)
                self.assertEqual(model.infer(VideoGenerationInput(mode, "Gates", 5.0, **images)), self.MP4)
                self.assertEqual(self.submissions()[-1][1], {
                    "prompt": "Gates", "duration": 5, "resolution": "480p",
                    "generate_audio": False, "seed": 42, **expected,
                })
        self.assertEqual(len({key for key, _ in self.submissions()}), 3)
        for _, headers, options in self.calls:
            self.assertEqual(headers["Authorization"], "Bearer offline")
            self.assertFalse(options["allow_redirects"])

    def test_unsupported_settings_send_nothing(self):
        from models.gen_cg_video import VideoGenerationInput

        image = Image.new("RGB", (320, 320))
        for request, reason in (
            (VideoGenerationInput("first_last_frame_to_video", "Gates", 5, first_frame=image, last_frame=image),
             "does not support first_last_frame_to_video"),
            (VideoGenerationInput("reference_to_video", "Gates", 5, reference_images=(image,)),
             "does not support reference_to_video"),
            (VideoGenerationInput("text_to_video", "Gates", 4.5), "whole number"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.model().infer(request)
        with self.assertRaisesRegex(ValueError, "watermark"):
            self.model(watermark=True)
        self.assertEqual(self.calls, [])

    def test_unclear_submission_is_repeated_under_the_same_key(self):
        import requests
        from models.common import cloud_api
        from models.gen_cg_video import VideoGenerationInput

        accepted = self.answers["submit"][0]
        page = mock.Mock(ok=False, status_code=502, headers={}, text="<html>load balancer</html>")
        page.json.side_effect = ValueError("not JSON")
        for number, unclear in enumerate((
            requests.ReadTimeout("read timed out"), page, self.refusal(503), self.refusal(409), self.reply(202),
        )):
            with self.subTest(number=number):
                self.calls.clear()
                # A refused repeat says nothing about the first attempt.
                self.answers["submit"] = [unclear, self.refusal(402), accepted]
                request = VideoGenerationInput("text_to_video", f"Gates {number}", 5)
                for _ in range(2):
                    with self.assertRaisesRegex(cloud_api.CloudAPIError, "may have been accepted and charged"):
                        self.model().infer(request)
                self.assertEqual(self.model().infer(request), self.MP4)
                first, *repeats = self.submissions()
                self.assertEqual(repeats, [first, first])

    def test_refused_and_failed_jobs_may_be_submitted_again(self):
        from models.common import cloud_api

        self.answers["submit"][:0] = [self.refusal(status, "Add credit.") for status in (400, 401, 402, 429)]
        for status in (400, 401, 402, 429):
            with self.subTest(status=status), self.assertRaisesRegex(
                    cloud_api.CloudAPIError, f"HTTP {status}: Add credit."):
                self.model().infer(self.request)
        self.sleep.assert_not_called()
        done = self.answers["poll"][-1]
        self.answers["poll"] = [self.reply(200, id=self.JOB, status=status, results=[], error={
            "code": "provider_error", "message": "It broke."}) for status in ("failed", "canceled", "expired")] + [done]
        for status in ("failed", "canceled", "expired"):
            with self.subTest(status=status), self.assertRaisesRegex(
                    cloud_api.CloudTaskFailed, f"{status}, not charged: It broke"):
                self.model().infer(self.request)
        self.assertEqual(self.model().infer(self.request), self.MP4)
        self.assertEqual(len({key for key, _ in self.submissions()}), 8)

    def test_accepted_job_is_collected_and_cached(self):
        import requests
        from models.common import cloud_api

        done = self.answers["poll"][-1]
        elsewhere = self.reply(200, id=self.JOB, status="completed", results=[{"url": "https://media.example/clip.mp4"}])
        self.answers["poll"] = [requests.ReadTimeout("read timed out"), elsewhere, done]
        for _ in range(2):
            with self.assertRaisesRegex(cloud_api.CloudAPIError, f"Job {self.JOB} was accepted"):
                self.model(max_retries=0).infer(self.request)
        resumed = self.model()
        self.assertEqual(resumed.infer(self.request), self.MP4)
        self.assertTrue(resumed.last_call_info["resumed"])
        self.assertEqual(len(self.submissions()), 1)

        self.calls.clear()
        with mock.patch.dict(os.environ, {"AI_API_KEY": ""}):
            cached = self.model()
            self.assertEqual(cached.infer(self.request), self.MP4)
            self.assertTrue(cached.last_call_info["cached"])
            self.assertEqual(self.calls, [])
            with self.assertRaisesRegex(cloud_api.CloudAPIAuthError, "aiapi.network/keys"):
                self.model(resolution="1080p").infer(self.request)


if __name__ == "__main__":
    unittest.main(verbosity=2)
