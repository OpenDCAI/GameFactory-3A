"""
AIAPINetworkModel: wrapper around the video-generation API of AI API (aiapi.network).

Reference: https://docs.aiapi.network/api-reference/video

CONTRACT DEVIATIONS (model_require.md targets local-weight models;
                     see agent_skills/develop_harness/api_model_require.md):
  C1  R2.1/R2.2 -> R9.1  `model_path` is a model id from the reference above.
  C2  R2.3      -> R9.2  `device` is accepted for parity and ignored.
  C3  R3.6      -> R9.3  no torch inference context; this is an HTTP API.
  C4  R4.1-R4.3 -> R9.4  `unload()` closes the HTTP session.
  C5  R3.3/R3.4 -> R9.5  `seed` is forwarded; reproducibility is not guaranteed.
  C6  R3.1      -> R9.6  submit, poll and download are hidden by `infer()`.
  C7  R1.2              `infer_and_save(..., output_path)` writes caller's path.
  C8  (new)     -> R9.8  finished clips are cached, accepted ones resumed.
  C9  (new)     -> R9.9  reads are retried; an unclear submission is repeated by
                         the next run under the same Idempotency-Key.
"""
from __future__ import annotations

from contextlib import closing
import logging
import os
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from ..common import cloud_api
from ..common.task_recovery import PendingTaskStore
from .utils import VideoGenerationInput, VideoGenerationMode

logger = logging.getLogger(__name__)

# Not configurable, so the API key is only ever sent to this host.
API_BASE = "https://api.aiapi.network/v1"
SIGNUP_URL = "https://aiapi.network/keys"
SUBMIT_PATH = "/video/generations"
DEFAULT_MODEL = "seedance-2-5-flash"
# The default family has one model id per task; any other `model_path` is sent as written.
DEFAULT_MODEL_IDS = {
    VideoGenerationMode.TEXT_TO_VIDEO: "seedance-2-5-flash-text-to-video-basic",
    VideoGenerationMode.FIRST_FRAME_TO_VIDEO: "seedance-2-5-flash-image-to-video-basic",
}
# A finished clip can be downloaded for this long.
FILE_LIFETIME = 3 * 60 * 60


def _error_message(body: Any) -> str:
    """The API's own words, or "" when it did not write the answer."""
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return message[:500] if isinstance(message, str) else ""


def _refused(error: Exception) -> bool:
    """Whether the API itself turned a submission down: final and uncharged."""
    status = getattr(error, "status", None) or 0
    return (bool(_error_message(getattr(error, "payload", None)))
            and 400 <= status < 500 and status != 409)


def _http_error(status: int, body: Any) -> cloud_api.CloudAPIError:
    message = _error_message(body)
    # A proxy's page is not classified by its text: "load balancer" is no balance.
    error = cloud_api.classify_http_error(status, body if message else "")
    return type(error)(f"AI API answered HTTP {status}: {message or 'no usable answer'}",
                       status=status, payload=body)


class AIAPINetworkModel:
    """Cloud-only CG backend. ``device`` is accepted for interface parity.

    The local cache keeps finished clips and lets a repeat invocation collect an
    accepted one.
    """

    PROVIDER = "aiapi-network"
    # The API's name for a last frame or for reference images differs by model.
    SUPPORTED_MODES = frozenset(DEFAULT_MODEL_IDS)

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
        if watermark:
            raise ValueError("AI API has no watermark option; drop the watermark option")
        # [CONTRACT-DEVIATION C1] Model id, not a local weight path.
        # [CONTRACT-DEVIATION C2] Kept for swappable model construction; ignored.
        self.model_path = str(model_path).strip().lower()
        self.device = device
        self.api_key = api_key
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.max_retries = max_retries
        self.resolution = str(resolution).lower()
        self.ratio = ratio
        self.generate_audio = generate_audio
        self.http_timeout = http_timeout
        self.verbose = verbose
        cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        # [CONTRACT-DEVIATION C8] Always on: it also holds the pending submission.
        self._cache = cloud_api.ResponseCache(
            cache_dir or os.environ.get("GAMEFACTORY3A_API_CACHE") or cache_home / "gamefactory3a",
            self.PROVIDER,
        )
        self._client: cloud_api.CloudAPIClient | None = None
        self.last_call_info: dict[str, Any] = {}

    def _new_client(self, **options: Any) -> cloud_api.CloudAPIClient:
        key = cloud_api.require_api_key(
            self.api_key, "AI_API_KEY", SIGNUP_URL, who="AIAPINetworkModel"
        )
        return cloud_api.CloudAPIClient(
            API_BASE, key, timeout=self.http_timeout, allow_redirects=False,
            error_classifier=_http_error, **options,
        )

    @property
    def client(self) -> cloud_api.CloudAPIClient:
        if self._client is None:
            self._client = self._new_client(max_retries=self.max_retries)
        return self._client

    def unload(self) -> None:
        """[C4] Close the HTTP session; safe before use and safe twice."""
        if self._client is not None:
            self._client.close()
            self._client = None

    close = unload

    def _parameters(self, request: VideoGenerationInput) -> dict[str, Any]:
        if request.mode not in self.SUPPORTED_MODES:
            supported = ", ".join(sorted(mode.value for mode in self.SUPPORTED_MODES))
            raise ValueError(f"The aiapi-network backend does not support {request.mode.value}; "
                             f"choose one of {supported}")
        if int(request.duration_sec) != request.duration_sec:
            raise ValueError("AI API duration_sec must be a whole number of seconds")
        parameters = {
            "model": (DEFAULT_MODEL_IDS[request.mode] if self.model_path == DEFAULT_MODEL
                      else self.model_path),
            # Always sent: without it the price of the model's longest clip is held.
            "duration": int(request.duration_sec),
            "resolution": self.resolution,
            "generate_audio": self.generate_audio,
            # [CONTRACT-DEVIATION C5] Forwarded, but not guaranteed deterministic.
            "seed": request.seed,
        }
        if self.ratio:
            parameters["aspect_ratio"] = self.ratio
        return parameters

    def _submit(self, body: dict[str, Any], store: PendingTaskStore) -> str:
        repeated = store.idempotency_key is not None
        key = store.idempotency_key or uuid4().hex
        store.begin_submission(idempotency_key=key)
        # [CONTRACT-DEVIATION C9] Sent once: only the next run repeats it, under the same key.
        # The deadline keeps the client from waiting out a Retry-After it will not use.
        with closing(self._new_client(
            max_retries=0, deadline=monotonic() + self.http_timeout,
        )) as client:
            client.session.headers["Idempotency-Key"] = key
            try:
                task = client.request("POST", SUBMIT_PATH, json_body=body)
                reason = "AI API returned no job id"
            except (cloud_api.CloudAPIError, OSError) as exc:
                # Refusing a repeat says nothing about the first attempt.
                if _refused(exc) and not repeated:
                    store.clear()
                    raise
                task, reason = None, str(exc).rstrip(".")
        task_id = task.get("id") if isinstance(task, dict) else None
        if not isinstance(task_id, str) or not task_id:
            raise cloud_api.CloudAPIError(
                f"{reason}. The clip may have been accepted and charged. Run the same request "
                "again within 24 hours: it repeats this submission instead of starting another "
                f"({store.path})."
            )
        store.save(task_id)
        return task_id

    def _fetch_task(self, task_id: str) -> dict[str, Any]:
        task = self.client.request("GET", f"{SUBMIT_PATH}/{task_id}")
        if not isinstance(task, dict) or not task.get("status"):
            raise cloud_api.CloudAPIError("AI API returned no job status", task_id=task_id)
        return task

    def _wait(self, task_id: str, store: PendingTaskStore) -> dict[str, Any]:
        try:
            return cloud_api.poll_task(
                lambda: self._fetch_task(task_id), task_id=task_id, timeout=self.timeout,
                poll_interval=self.poll_interval, done_states=("completed",),
                failed_states=("failed", "canceled", "expired"), verbose=self.verbose,
            )
        except cloud_api.CloudTaskFailed as exc:
            store.clear()  # Not charged, so the next run may submit it again.
            raise cloud_api.CloudTaskFailed(
                f"AI API job {task_id} {exc.payload['status']}, not charged: "
                f"{_error_message(exc.payload) or 'no reason given'}",
                task_id=task_id, payload=exc.payload,
            ) from None

    def _download(self, task: dict[str, Any]) -> bytes:
        results = task.get("results")
        url = results[0].get("url") if isinstance(results, list) and results else None
        # The file needs the API key, which goes to no other host.
        if not isinstance(url, str) or not url.startswith(f"{API_BASE}/files/"):
            raise cloud_api.CloudAPIError("AI API returned no usable video URL")
        data = self.client.download(url)
        if b"ftyp" not in data[:64]:
            raise cloud_api.CloudAPIError("AI API result is not an MP4")
        return data

    def _generate(self, request: VideoGenerationInput, output: Path | None) -> bytes:
        # [CONTRACT-DEVIATION C3] No local inference.
        self.last_call_info = {}
        if not isinstance(request, VideoGenerationInput):
            raise TypeError("request must be a VideoGenerationInput")
        parameters = self._parameters(request)
        frame = (cloud_api.image_to_png_bytes(request.first_frame)
                 if request.first_frame is not None else None)
        info = {
            "provider": self.PROVIDER,
            "runtime": "api",
            "model": parameters["model"],
            "mode": request.mode.value,
            "parameters": parameters,
            "prompt_sha256": cloud_api.bytes_hash(request.prompt.encode("utf-8")),
            "first_frame_sha256": cloud_api.bytes_hash(frame) if frame else None,
        }
        digest = info["cache_key"] = cloud_api.request_hash(info)
        # Finished clips are reusable offline. Pending work belongs to one API key.
        credential = self.api_key or os.environ.get("AI_API_KEY") or ""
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
                task_id = store.load(max_age=FILE_LIFETIME)
                resumed = task_id is not None
                if not resumed:
                    body = {**parameters, "prompt": request.prompt}
                    if frame:
                        body["image_url"] = cloud_api.image_to_data_uri(frame)
                    task_id = self._submit(body, store)
                try:
                    # [CONTRACT-DEVIATION C6] Block until the clip has ended.
                    data = self._download(self._wait(task_id, store))
                except cloud_api.CloudTaskFailed:
                    raise
                except cloud_api.CloudAPIError as exc:
                    exc.task_id = task_id
                    reason = str(exc).rstrip(".")
                    exc.args = (f"{reason}. Job {task_id} was accepted and may be charged. Run the "
                                "same request again to collect it without paying again; the file "
                                "is kept for 3 hours.",)
                    raise
                info.update(task_id=task_id, elapsed_sec=round(monotonic() - start, 2))
            info.update(cached=cached, resumed=resumed, bytes=len(data))
            if output is not None:
                output.parent.mkdir(parents=True, exist_ok=True)
                cloud_api._atomic_write(output, data)
            if not cached:
                self._cache.put(digest, data, info, ext="mp4")
                logger.info("[aiapi-network] job=%s model=%s elapsed=%.1fs bytes=%d", task_id,
                            info["model"], info["elapsed_sec"], len(data))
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
