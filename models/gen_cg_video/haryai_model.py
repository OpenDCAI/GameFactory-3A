"""
HaryAIModel: wrapper around the HaryAI video-generation API.

HaryAI is a hosted third-party gateway. Seedance and Kling use its Volcengine Ark
task format, HappyWan and Wan 3.0 its DashScope task format.

Reference: https://haryai.com/en/docs/video

CONTRACT DEVIATIONS (model_require.md targets local-weight models;
                     see agent_skills/develop_harness/api_model_require.md):
  C1  R2.1/R2.2 -> R9.1  `model_path` is a model id from the reference above.
  C2  R2.3      -> R9.2  `device` is accepted for parity and ignored.
  C3  R3.6      -> R9.3  no torch inference context; this is an HTTP API.
  C4  R4.1-R4.3 -> R9.4  `unload()` closes the HTTP session.
  C5  R3.3/R3.4 -> R9.5  `seed` is forwarded where the model takes one;
                         reproducibility is not guaranteed.
  C6  R3.1      -> R9.6  submit, poll and download are hidden by `infer()`.
  C7  R1.2              `infer_and_save(..., output_path)` writes caller's path.
  C8  (new)     -> R9.8  finished clips are cached, accepted ones resumed.
  C9  (new)     -> R9.9  reads are retried; a paid submission is sent once.
"""
from __future__ import annotations

from contextlib import closing
import logging
import os
from pathlib import Path
import re
from time import monotonic
from typing import Any

from ..common import cloud_api
from ..common.task_recovery import PendingTaskStore
from .utils import VideoGenerationInput, VideoGenerationMode

logger = logging.getLogger(__name__)

# Not configurable, so the API key is only ever sent to this host.
API_BASE = "https://api.haryai.com/api"
SIGNUP_URL = "https://haryai.com/en/dashboard"
DEFAULT_MODEL = "doubao-seedance-2-0-260128"
ARK_TASKS = "/v3/contents/generations/tasks"
DASHSCOPE_SUBMIT = "/v1/services/aigc/video-generation/video-synthesis"
DASHSCOPE_TASKS = "/v1/tasks"
# A finished clip can be downloaded for this long.
LINK_LIFETIME = 24 * 60 * 60


def _error_message(body: Any) -> str:
    """The API's own words, or "" when it did not write the answer."""
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    message = (error if isinstance(error, dict) else body).get("message")
    return message[:500] if isinstance(message, str) else ""


def _http_error(status: int, body: Any) -> cloud_api.CloudAPIError:
    message = _error_message(body)
    # A proxy's page is not classified by its text: "load balancer" is no balance.
    error = cloud_api.classify_http_error(status, body if message else "")
    return type(error)(f"HaryAI answered HTTP {status}: {message or 'no usable answer'}",
                       status=status, payload=body)


class HaryAIModel:
    """Cloud-only CG backend. ``device`` is accepted for interface parity.

    The local cache keeps finished clips and lets a repeat invocation collect an
    accepted one. The API has no idempotency key, so a submission that got no
    clear answer is never repeated on its own.
    """

    PROVIDER = "haryai"
    SUPPORTED_MODES = frozenset(VideoGenerationMode)

    def __init__(
        self,
        model_path: str = DEFAULT_MODEL,
        device: str = "cuda",
        *,
        api_key: str | None = None,
        timeout: float = 1800,
        poll_interval: float = 5,
        max_retries: int = 3,
        cache_dir: str | Path | None = None,
        resolution: str = "720p",
        ratio: str | None = None,
        generate_audio: bool = True,
        watermark: bool = False,
        http_timeout: int = 60,
        verbose: bool = False,
    ):
        # [CONTRACT-DEVIATION C1] Model id, not a local weight path.
        # [CONTRACT-DEVIATION C2] Kept for swappable model construction; ignored.
        self.model_path = str(model_path).strip().lower()
        self.dashscope = self.model_path.startswith(("happywan", "wan"))
        self.device = device
        self.api_key = api_key
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.max_retries = max_retries
        self.resolution = str(resolution).lower()
        self.ratio = ratio
        self.generate_audio = generate_audio
        self.watermark = watermark
        self.http_timeout = http_timeout
        self.verbose = verbose
        cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        # [CONTRACT-DEVIATION C8] Always on: it also holds the accepted task.
        self._cache = cloud_api.ResponseCache(
            cache_dir or os.environ.get("GAMEFACTORY3A_API_CACHE") or cache_home / "gamefactory3a",
            self.PROVIDER,
        )
        self._client: cloud_api.CloudAPIClient | None = None
        self.last_call_info: dict[str, Any] = {}

    def _new_client(self, max_retries: int) -> cloud_api.CloudAPIClient:
        key = cloud_api.require_api_key(
            self.api_key, "HARYAI_API_KEY", SIGNUP_URL, who="HaryAIModel"
        )
        return cloud_api.CloudAPIClient(
            API_BASE, key, timeout=self.http_timeout, max_retries=max_retries,
            allow_redirects=False, error_classifier=_http_error,
        )

    @property
    def client(self) -> cloud_api.CloudAPIClient:
        if self._client is None:
            self._client = self._new_client(self.max_retries)
        return self._client

    def unload(self) -> None:
        """[C4] Close the HTTP session; safe before use and safe twice."""
        if self._client is not None:
            self._client.close()
            self._client = None

    close = unload

    def _parameters(self, request: VideoGenerationInput) -> dict[str, Any]:
        if int(request.duration_sec) != request.duration_sec:
            raise ValueError("HaryAI duration_sec must be a whole number of seconds")
        parameters = {
            # Always sent: without it the price of the model's longest clip is held.
            "duration": int(request.duration_sec),
            "resolution": self.resolution.upper() if self.dashscope else self.resolution,
            # A clip that starts from a frame takes the frame's shape.
            "ratio": "adaptive" if request.first_frame is not None else self.ratio or "16:9",
            "audio" if self.dashscope else "generate_audio": self.generate_audio,
            "watermark": self.watermark,
        }
        # [CONTRACT-DEVIATION C5] Kling and HappyWan refuse a seed.
        if not self.model_path.startswith(("kling", "happywan")):
            parameters["seed"] = request.seed
        return parameters

    @staticmethod
    def _images(request: VideoGenerationInput) -> list[tuple[str, bytes]]:
        images = [("reference_image", image) for image in request.reference_images]
        images += [(role, image) for role, image in (
            ("first_frame", request.first_frame), ("last_frame", request.last_frame),
        ) if image is not None]
        return [(role, cloud_api.image_to_png_bytes(image)) for role, image in images]

    def _body(self, request: VideoGenerationInput, parameters: dict[str, Any],
              images: list[tuple[str, bytes]]) -> dict[str, Any]:
        urls = [(role, cloud_api.image_to_data_uri(png)) for role, png in images]
        if self.dashscope:
            media = {"media": [{"type": role, "url": url} for role, url in urls]} if urls else {}
            return {"model": self.model_path, "input": {"prompt": request.prompt, **media},
                    "parameters": parameters}
        return {
            "model": self.model_path,
            "content": [{"type": "text", "text": request.prompt}] + [
                {"type": "image_url", "image_url": {"url": url}, "role": role} for role, url in urls
            ],
            **parameters,
        }

    def _submit(self, body: dict[str, Any], store: PendingTaskStore) -> str:
        with closing(self._new_client(max_retries=0)) as client:
            if self.dashscope:
                client.session.headers["X-DashScope-Async"] = "enable"
            store.begin_submission()
            try:
                # [CONTRACT-DEVIATION C9] A timed-out POST may already have started a paid task.
                reply = client.request(
                    "POST", DASHSCOPE_SUBMIT if self.dashscope else ARK_TASKS, json_body=body
                )
                reason = "HaryAI returned no task id"
            except (cloud_api.CloudAPIError, OSError) as exc:
                if _error_message(getattr(exc, "payload", None)):
                    store.clear()  # The API turned it down: no task, no charge.
                    raise
                reply, reason = None, str(exc).rstrip(".")
        task = reply.get("output") if self.dashscope and isinstance(reply, dict) else reply
        task_id = task.get("task_id" if self.dashscope else "id") if isinstance(task, dict) else None
        if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
            raise cloud_api.CloudAPIError(
                f"{reason}. The clip may have been accepted and charged. Look for it at "
                f"{SIGNUP_URL}; only if it is not there, delete {store.path} and run again."
            )
        store.save(task_id)
        return task_id

    def _fetch_task(self, task_id: str) -> dict[str, Any]:
        """One task as ``{status, video_url, error, usage}``, whichever format it uses."""
        path = DASHSCOPE_TASKS if self.dashscope else ARK_TASKS
        reply = self.client.request("GET", f"{path}/{task_id}")
        task = reply if isinstance(reply, dict) else {}
        if self.dashscope:
            output = task.get("output") or {}
            status, content, error = output.get("task_status"), output, output
        else:
            status, content, error = (task.get(field) for field in ("status", "content", "error"))
        if not status or status == "UNKNOWN":
            raise cloud_api.CloudAPIError("HaryAI returned no task status", task_id=task_id)
        return {"status": status, "video_url": (content or {}).get("video_url"),
                "error": _error_message(error), "usage": task.get("usage")}

    def _wait(self, task_id: str, store: PendingTaskStore) -> dict[str, Any]:
        try:
            return cloud_api.poll_task(
                lambda: self._fetch_task(task_id), task_id=task_id, timeout=self.timeout,
                poll_interval=self.poll_interval, done_states=("succeeded",),
                failed_states=("failed", "canceled", "cancelled", "expired"), verbose=self.verbose,
            )
        except cloud_api.CloudTaskFailed as exc:
            store.clear()  # A failed task is refunded, so the next run may submit it again.
            raise cloud_api.CloudTaskFailed(
                f"HaryAI task {task_id} {exc.payload['status'].lower()}, not charged: "
                f"{exc.payload['error'] or 'no reason given'}",
                task_id=task_id, payload=exc.payload,
            ) from None

    def _download(self, url: Any) -> bytes:
        if not isinstance(url, str) or not url.startswith("https://"):
            raise cloud_api.CloudAPIError("HaryAI returned no usable HTTPS video URL")
        # The link needs no API key, so none is sent.
        with closing(cloud_api.CloudAPIClient(
            "", "", timeout=self.http_timeout, max_retries=self.max_retries, redact_errors=True,
        )) as client:
            client.session.headers.pop("Authorization", None)
            data = client.download(url)
        if b"ftyp" not in data[:64]:
            raise cloud_api.CloudAPIError("HaryAI result is not an MP4")
        return data

    def _generate(self, request: VideoGenerationInput, output: Path | None) -> bytes:
        # [CONTRACT-DEVIATION C3] No local inference.
        self.last_call_info = {}
        if not isinstance(request, VideoGenerationInput):
            raise TypeError("request must be a VideoGenerationInput")
        parameters = self._parameters(request)
        images = self._images(request)
        info = {
            "provider": self.PROVIDER,
            "runtime": "api",
            "model": self.model_path,
            "mode": request.mode.value,
            "parameters": parameters,
            "prompt_sha256": cloud_api.bytes_hash(request.prompt.encode("utf-8")),
            "images": [{"type": role, "sha256": cloud_api.bytes_hash(png)} for role, png in images],
        }
        digest = info["cache_key"] = cloud_api.request_hash(info)
        # Finished clips are reusable offline. Pending work belongs to one API key.
        credential = self.api_key or os.environ.get("HARYAI_API_KEY") or ""
        store = PendingTaskStore(self._cache.root, cloud_api.request_hash({
            "request": digest,
            "credential_sha256": cloud_api.bytes_hash(credential.strip().encode("utf-8")),
        }))
        with store.lock(timeout=self.timeout):
            data = self._cache.get(digest, ext="mp4")
            cached = data is not None
            resumed = False
            if not cached:
                start = monotonic()
                task_id = store.load(max_age=LINK_LIFETIME)
                resumed = task_id is not None
                if not resumed:
                    task_id = self._submit(self._body(request, parameters, images), store)
                try:
                    # [CONTRACT-DEVIATION C6] Block until the clip has ended.
                    task = self._wait(task_id, store)
                    data = self._download(task["video_url"])
                except cloud_api.CloudTaskFailed:
                    raise
                except cloud_api.CloudAPIError as exc:
                    exc.task_id = task_id
                    reason = str(exc).rstrip(".")
                    exc.args = (f"{reason}. Task {task_id} was accepted and may be charged. Run the "
                                "same request again within 24 hours to collect it without paying "
                                "again.",)
                    raise
                info.update(task_id=task_id, elapsed_sec=round(monotonic() - start, 2),
                            usage=task["usage"])
            info.update(cached=cached, resumed=resumed, bytes=len(data))
            if output is not None:
                cloud_api._atomic_write(output, data)
            if not cached:
                self._cache.put(digest, data, info, ext="mp4")
                logger.info("[haryai] task=%s model=%s elapsed=%.1fs bytes=%d", task_id,
                            self.model_path, info["elapsed_sec"], len(data))
            store.clear()
        self.last_call_info = info
        return data

    def infer(self, request: VideoGenerationInput) -> bytes:
        """Generate one clip and return its MP4 bytes."""
        return self._generate(request, None)

    def infer_and_save(self, request: VideoGenerationInput, output_path: str) -> str:
        """[CONTRACT-DEVIATION C7] Generate one clip and save it to the caller's path."""
        if not output_path:
            raise ValueError("output_path is required")
        output = Path(output_path)
        self._generate(request, output)
        return str(output)
