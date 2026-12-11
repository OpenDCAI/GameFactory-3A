"""Alibaba Cloud Model Studio HappyWan and HappyWan Prime video generation."""
from __future__ import annotations

from contextlib import closing
from math import isfinite
import os
from pathlib import Path
import re
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

from ..common import cloud_api
from ..common.task_recovery import PendingTaskStore
from .utils import VideoGenerationInput, VideoGenerationMode


MODELS = ("happywan", "happywan-prime")
REGIONS = (
    "cn-beijing", "ap-southeast-1", "us-east-1", "ap-northeast-1",
    "eu-central-1", "cn-hongkong",
)
RESOLUTIONS = ("480P", "720P", "1080P")
RATIOS = ("adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16")
SIGNUP_URL = "https://modelstudio.console.alibabacloud.com/"
SUBMIT_PATH = "/services/aigc/video-generation/video-synthesis"
TERMINAL_STATES = ("FAILED", "CANCELED", "UNKNOWN")


def resolve_happywan_checkpoint(backend, model, *, default: str = "happywan") -> str | None:
    """Resolve HappyWan task fields, leaving legacy task aliases to their callers."""
    backend = str(backend or "").strip().lower()
    model = str(model or "").strip().lower()
    if backend not in MODELS and model not in MODELS:
        return None
    if ((backend and backend not in MODELS) or (model and model not in MODELS)
            or (backend == "happywan-prime" and model == "happywan")):
        raise ValueError("Conflicting HappyWan task backend and model declarations")
    return model or ("happywan-prime" if backend == "happywan-prime" else default)


class HappyWanModel:
    """Cloud-only CG backend. ``device`` is accepted for interface parity.

    ``model_path`` is the API model ID. The API does not expose ``seed``, so
    server-side reproducibility is not guaranteed. The local cache retains
    exact results and lets a repeat invocation recover an accepted task.
    """

    PROVIDER = "happywan"
    SUPPORTED_MODES = frozenset(VideoGenerationMode)

    def __init__(
        self,
        model_path: str = "happywan",
        device: str = "cuda",
        *,
        workspace_id: str | None = None,
        region: str | None = None,
        api_key: str | None = None,
        timeout: float = 1800,
        poll_interval: float = 15,
        max_retries: int = 3,
        cache_dir: str | Path | None = None,
        resolution: str = "1080P",
        ratio: str = "adaptive",
        generate_audio: bool = True,
        watermark: bool = False,
        http_timeout: int = 60,
        verbose: bool = False,
    ):
        self.model_path = str(model_path).strip().lower()
        if self.model_path not in MODELS:
            raise ValueError(f"HappyWan ckpt must be one of {', '.join(MODELS)}")
        workspace_id = workspace_id or os.environ.get("HAPPYWAN_WORKSPACE_ID", "")
        region = region or os.environ.get("HAPPYWAN_REGION") or "cn-beijing"
        if not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", workspace_id):
            raise ValueError("Set HAPPYWAN_WORKSPACE_ID to a Model Studio workspace ID")
        if region not in REGIONS:
            raise ValueError(f"HappyWan region must be one of {', '.join(REGIONS)}")
        self.api_base = f"https://{workspace_id.lower()}.{region}.maas.aliyuncs.com/api/v1"
        self.resolution = str(resolution).upper()
        self.ratio = ratio
        if self.resolution not in RESOLUTIONS:
            raise ValueError(f"HappyWan resolution must be one of {', '.join(RESOLUTIONS)}")
        if self.ratio not in RATIOS:
            raise ValueError(f"HappyWan ratio must be one of {', '.join(RATIOS)}")
        if not isinstance(generate_audio, bool) or not isinstance(watermark, bool):
            raise ValueError("HappyWan generate_audio and watermark must be booleans")
        if (any(not isfinite(value) or value <= 0 for value in (timeout, poll_interval, http_timeout))
                or max_retries < 0):
            raise ValueError("HappyWan timeouts and poll_interval must be positive and max_retries nonnegative")
        self.generate_audio = generate_audio
        self.watermark = watermark
        self.device = device
        self.api_key = api_key
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.http_timeout = http_timeout
        self.max_retries = max_retries
        self.verbose = verbose
        cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        self._cache = cloud_api.ResponseCache(
            cache_dir or os.environ.get("GAMEFACTORY3A_API_CACHE") or cache_home / "gamefactory3a",
            self.PROVIDER,
        )
        self._client: cloud_api.CloudAPIClient | None = None
        self.last_call_info: dict[str, Any] = {}

    @property
    def client(self) -> cloud_api.CloudAPIClient:
        if self._client is None:
            key = cloud_api.require_api_key(
                self.api_key, "DASHSCOPE_API_KEY", SIGNUP_URL, who="HappyWanModel"
            )
            self._client = cloud_api.CloudAPIClient(
                self.api_base, key, timeout=self.http_timeout,
                max_retries=self.max_retries, redact_errors=True, allow_redirects=False,
            )
        return self._client

    def unload(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    close = unload

    def _parameters(self, request: VideoGenerationInput) -> dict[str, Any]:
        duration = request.duration_sec
        if not 2 <= duration <= 45 or int(duration) != duration:
            raise ValueError("HappyWan duration_sec must be an integer from 2 to 45")
        if len(request.prompt) > 25_000:
            raise ValueError("HappyWan prompt must contain at most 25000 characters")
        use_frames = request.first_frame is not None
        return {
            "reference_task_type": (
                "reference" if request.mode is VideoGenerationMode.REFERENCE_TO_VIDEO else "auto"
            ),
            "resolution": self.resolution,
            "ratio": "adaptive" if use_frames else self.ratio,
            "duration": int(duration),
            "audio": self.generate_audio,
            "watermark": self.watermark,
            "output_format": "mp4",
        }

    @staticmethod
    def _media(request: VideoGenerationInput) -> list[tuple[str, bytes]]:
        if len(request.reference_images) > 50:
            raise ValueError("HappyWan accepts at most 50 reference images")
        images = [("reference_image", image) for image in request.reference_images]
        if request.first_frame is not None:
            images.append(("first_frame", request.first_frame))
        if request.last_frame is not None:
            images.append(("last_frame", request.last_frame))
        result = []
        for role, image in images:
            short, long = sorted(image.size)
            if short < 240 or long > 8000 or long > 8 * short:
                raise ValueError(f"HappyWan {role} requires 240–8000 pixels per side and at most 8:1 aspect ratio")
            png = cloud_api.image_to_png_bytes(image)
            if len(png) > 30_000_000:
                raise ValueError(f"HappyWan {role} exceeds 30 MB after PNG encoding")
            result.append((role, png))
        return result

    def _describe(self, request: VideoGenerationInput, parameters: dict,
                  media: list[tuple[str, bytes]]) -> dict[str, Any]:
        descriptor = {
            "provider": self.PROVIDER,
            "runtime": "api",
            "model": self.model_path,
            "mode": request.mode.value,
            "endpoint": self.api_base,
            "parameters": parameters,
            "prompt_sha256": cloud_api.bytes_hash(request.prompt.encode("utf-8")),
            "images": [{"type": role, "sha256": cloud_api.bytes_hash(png)} for role, png in media],
        }
        return {**descriptor, "cache_key": cloud_api.request_hash(descriptor)}

    def describe_request(self, request: VideoGenerationInput) -> dict[str, Any]:
        """Describe the effective request for comparison with generated artifacts."""
        return self._describe(request, self._parameters(request), self._media(request))

    def _submit(self, request: VideoGenerationInput, parameters: dict,
                media: list[tuple[str, bytes]], store: PendingTaskStore) -> str:
        payload = {"model": self.model_path, "input": {"prompt": request.prompt},
                   "parameters": parameters}
        if media:
            payload["input"]["media"] = [
                {"type": role, "url": cloud_api.image_to_data_uri(png)} for role, png in media
            ]
        # A timed-out POST may already have created a billable task.
        key = cloud_api.require_api_key(
            self.api_key, "DASHSCOPE_API_KEY", SIGNUP_URL, who="HappyWanModel"
        )
        with closing(cloud_api.CloudAPIClient(
            self.api_base, key, timeout=self.http_timeout, max_retries=0,
            redact_errors=True, allow_redirects=False,
        )) as client:
            client.session.headers.update({
                "Content-Type": "application/json",
                "X-DashScope-Async": "enable",
            })
            store.begin_submission()
            try:
                response = client.request("POST", SUBMIT_PATH, json_body=payload)
            except cloud_api.CloudAPIError as exc:
                if exc.status in cloud_api.TERMINAL_STATUS:
                    store.clear()
                    raise
                raise cloud_api.CloudAPIError(
                    f"HappyWan submission outcome is uncertain. Checkpoint: {store.path}. "
                    "Verify the task in Model Studio before allowing another paid submission.",
                    status=exc.status,
                ) from None
        output = response.get("output") if isinstance(response, dict) else None
        task_id = output.get("task_id") if isinstance(output, dict) else None
        if isinstance(task_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
            store.save(task_id)
            return task_id
        if isinstance(response, dict) and not task_id and response.get("code") in (
            "InvalidApiKey", "InvalidParameter", "MissingParameter", "AccessDenied", "ModelNotFound",
        ):
            store.clear()
            raise cloud_api.CloudAPIRequestError("HappyWan rejected the submission. Check Model Studio for details.")
        raise cloud_api.CloudAPIError(
            f"HappyWan returned no usable task ID. Checkpoint: {store.path}. "
            "Verify the task in Model Studio before allowing another paid submission."
        )

    def _fetch_task(self, task_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
            raise cloud_api.CloudAPIError("Invalid HappyWan task ID in the checkpoint")
        response = self.client.request("GET", f"/tasks/{task_id}")
        output = response.get("output") if isinstance(response, dict) else None
        status = output.get("task_status") if isinstance(output, dict) else None
        if status not in ("PENDING", "RUNNING", "SUCCEEDED", *TERMINAL_STATES):
            raise cloud_api.CloudAPIError("HappyWan returned an invalid task status", task_id=task_id)
        task = {"task_status": status}
        if status == "SUCCEEDED":
            task["video_url"] = output.get("video_url")
            usage = response.get("usage")
            if isinstance(usage, dict):
                task["usage"] = {
                    field: usage[field] for field in (
                        "video_count", "duration", "input_video_duration", "output_video_duration",
                        "fps", "SR",
                    ) if type(usage.get(field)) in (int, float)
                }
                if usage.get("ratio") in RATIOS:
                    task["usage"]["ratio"] = usage["ratio"]
                if usage.get("output_format") == "mp4":
                    task["usage"]["output_format"] = "mp4"
        return task

    def _wait(self, task_id: str, store: PendingTaskStore) -> dict[str, Any]:
        try:
            return cloud_api.poll_task(
                lambda: self._fetch_task(task_id), task_id=task_id, timeout=self.timeout,
                poll_interval=self.poll_interval, done_states=("SUCCEEDED",),
                failed_states=TERMINAL_STATES, state_key="task_status", verbose=self.verbose,
            )
        except cloud_api.CloudTaskFailed as exc:
            raise store.mark_terminal(task_id, exc.payload["task_status"]) from None

    def _download(self, task: dict, task_id: str) -> bytes:
        url = task.get("video_url")
        try:
            parts = urlsplit(url) if isinstance(url, str) else None
            valid = (parts and parts.scheme == "https" and parts.hostname
                     and parts.username is None and parts.password is None)
        except ValueError:
            valid = False
        if not valid:
            raise cloud_api.CloudAPIError("HappyWan returned no usable HTTPS video URL", task_id=task_id)
        with closing(cloud_api.CloudAPIClient(
            "", "", timeout=self.http_timeout, max_retries=self.max_retries, redact_errors=True,
        )) as client:
            client.session.headers.pop("Authorization", None)
            data = client.download(url)
        if b"ftyp" not in data[:64]:
            raise cloud_api.CloudAPIError("HappyWan result is not an MP4", task_id=task_id)
        return data

    def _generate(self, request: VideoGenerationInput, output: Path | None) -> bytes:
        self.last_call_info = {}
        if not isinstance(request, VideoGenerationInput):
            raise TypeError("request must be a VideoGenerationInput")
        parameters = self._parameters(request)
        media = self._media(request)
        info = self._describe(request, parameters, media)
        key = info["cache_key"]
        store = PendingTaskStore(self._cache.root, key)
        with store.lock(timeout=self.timeout):
            data = self._cache.get(key, ext="mp4")
            cached = data is not None
            resumed = False
            if not cached:
                start = monotonic()
                task_id = store.load(max_age=24 * 60 * 60)
                resumed = task_id is not None
                if not resumed:
                    task_id = self._submit(request, parameters, media, store)
                try:
                    task = self._wait(task_id, store)
                    data = self._download(task, task_id)
                except cloud_api.CloudAPIError as exc:
                    exc.task_id = task_id
                    raise
                info.update(task_id=task_id, elapsed_sec=round(monotonic() - start, 2))
                if "usage" in task:
                    info["usage"] = task["usage"]
            info.update(cached=cached, resumed=resumed, seed_ignored=request.seed, bytes=len(data))
            if output is not None:
                cloud_api._atomic_write(output, data)
            if not cached:
                self._cache.put(key, data, info, ext="mp4")
            store.clear()
        self.last_call_info = info
        return data

    def infer(self, request: VideoGenerationInput) -> bytes:
        return self._generate(request, None)

    def infer_and_save(self, request: VideoGenerationInput, output_path: str) -> str:
        if not output_path:
            raise ValueError("output_path is required")
        output = Path(output_path)
        self._generate(request, output)
        return str(output)
