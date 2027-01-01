"""
MartLLMModel: wrapper around the MartLLM video-generation API.

Reference: https://martllm.com/docs/media

MartLLM serves video models from several makers (Seedance, Kling, Wan, Veo and
others) behind one key, on one OpenAI-style route: ``POST /v1/video/generations``
starts a job, ``GET /v1/video/generations/<id>`` reports it and
``GET /v1/media/artifacts/<id>/0`` returns the MP4. ``model_path`` is either a
full model id from ``GET /v1/models?type=video`` or a family listed in
``FAMILIES``, whose model for the request mode is picked automatically.

CONTRACT DEVIATIONS (model_require.md targets local-weight models;
                     see agent_skills/develop_harness/api_model_require.md):
  C1  R2.1/R2.2 -> R9.1  `model_path` is a model id or family from GET /v1/models.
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
API_BASE = "https://api.martllm.com/v1"
SIGNUP_URL = "https://martllm.com/signup?ref=agent:gamefactory-3a&next=/dashboard/keys"
SUBMIT_PATH = "/video/generations"
DEFAULT_MODEL = "bytedance/seedance-2-6-flash"
# The API's error code for a finished clip whose file is no longer kept.
FILE_EXPIRED = "artifact_expired"

# A family names one model per request mode; any other model_path is a full model id.
FAMILIES: dict[str, dict[VideoGenerationMode, str]] = {
    DEFAULT_MODEL: {
        VideoGenerationMode.TEXT_TO_VIDEO: "bytedance/seedance-2-6-flash-text-to-video-basic",
        VideoGenerationMode.FIRST_FRAME_TO_VIDEO: "bytedance/seedance-2-6-flash-image-to-video-basic",
        VideoGenerationMode.FIRST_LAST_FRAME_TO_VIDEO: "bytedance/seedance-2-6-flash-image-to-video-basic",
        VideoGenerationMode.REFERENCE_TO_VIDEO: "bytedance/seedance-2-6-flash-reference-to-video-basic",
    },
}


def _error_message(body: Any) -> str:
    """The API's own words, or "" when it did not write the answer."""
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return message[:500] if isinstance(message, str) else ""


def _refused(error: Exception) -> bool:
    """Whether the API itself turned a submission down: final and uncharged."""
    payload = getattr(error, "payload", None)
    return (bool(_error_message(payload)) and "type" in payload["error"]
            and error.status not in (409, 500))


def _file_expired(error: Exception) -> bool:
    """Whether the API says the finished clip's file is no longer kept."""
    payload = getattr(error, "payload", None)
    detail = payload.get("error") if isinstance(payload, dict) else None
    return isinstance(detail, dict) and detail.get("code") == FILE_EXPIRED


def _digest(value: Any) -> Any:
    """A request field with every image data URI replaced by its hash."""
    if isinstance(value, str) and value.startswith("data:"):
        return cloud_api.bytes_hash(value.encode("utf-8"))
    if isinstance(value, list):
        return [_digest(item) for item in value]
    return value


def _http_error(status: int, body: Any) -> cloud_api.CloudAPIError:
    message = _error_message(body)
    # A gateway's page is not classified by its text: "load balancer" is no balance.
    error = cloud_api.classify_http_error(status, body if message else "")
    return type(error)(f"MartLLM answered HTTP {status}: {message or 'no usable answer'}",
                       status=status, payload=body)


class MartLLMModel:
    """Cloud-only CG backend. ``device`` is accepted for interface parity.

    Which durations, resolutions and ratios a model takes is listed by
    ``GET /v1/models/<id>``; the API refuses any other before anything is
    charged. The local cache keeps finished clips and lets a repeat invocation
    collect an accepted one.
    """

    PROVIDER = "martllm"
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
        if watermark:
            raise ValueError("MartLLM does not add watermarks; drop the watermark option")
        # [CONTRACT-DEVIATION C1] Model id or family, not a local weight path.
        # [CONTRACT-DEVIATION C2] Kept for swappable model construction; ignored.
        self.model_path = str(model_path).strip().strip("/").lower()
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
            self.api_key, "MARTLLM_API_KEY", SIGNUP_URL, who="MartLLMModel"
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

    def model_id(self, mode: VideoGenerationMode) -> str:
        """The model that serves ``mode``: the family's pick, else ``model_path`` itself."""
        return FAMILIES.get(self.model_path, {}).get(mode, self.model_path)

    def _body(self, request: VideoGenerationInput) -> dict[str, Any]:
        if int(request.duration_sec) != request.duration_sec:
            raise ValueError("MartLLM duration_sec must be a whole number of seconds")
        body: dict[str, Any] = {
            "model": self.model_id(request.mode),
            "prompt": request.prompt,
            "duration_seconds": int(request.duration_sec),
            "resolution": self.resolution,
            "audio": self.generate_audio,
            # [CONTRACT-DEVIATION C5] Forwarded, but not guaranteed deterministic.
            "seed": request.seed,
            # Names the calling project; holds nothing about the user.
            "metadata": {"client": "3AGameFactory"},
        }
        # Left out, a clip from a frame takes the frame's shape and other tasks get 16:9.
        if self.ratio and str(self.ratio).lower() not in ("auto", "adaptive"):
            body["aspect_ratio"] = self.ratio
        uri = lambda image: cloud_api.image_to_data_uri(cloud_api.image_to_png_bytes(image))  # noqa: E731
        if request.first_frame is not None:
            body["image_url"] = uri(request.first_frame)
        if request.last_frame is not None:
            body["end_image_url"] = uri(request.last_frame)
        if request.reference_images:
            body["input_images"] = [uri(image) for image in request.reference_images]
        return body

    def _submit(self, body: dict[str, Any], store: PendingTaskStore) -> str:
        repeated = store.idempotency_key is not None
        key = store.idempotency_key or uuid4().hex
        # A missing key stops here, before anything is recorded as possibly sent.
        submitter = self._new_client(max_retries=0, deadline=monotonic() + self.http_timeout)
        store.begin_submission(idempotency_key=key)
        # [CONTRACT-DEVIATION C9] Sent once: only the next run repeats it, under the same key,
        # and MartLLM answers a repeat within 24 hours with the job it already started.
        with closing(submitter) as client:
            client.session.headers["Idempotency-Key"] = key
            try:
                job = client.request("POST", SUBMIT_PATH, json_body=body)
                reason = "MartLLM returned no job id"
            except (cloud_api.CloudAPIError, OSError) as exc:
                # Refusing a repeat says nothing about the first attempt.
                if _refused(exc) and not repeated:
                    store.clear()
                    raise
                job, reason = None, str(exc).rstrip(".")
        job_id = job.get("id") if isinstance(job, dict) else None
        if not isinstance(job_id, str) or not job_id:
            raise cloud_api.CloudAPIError(
                f"{reason}. The clip may have been accepted. Run the same request again: it "
                f"repeats this submission instead of starting another ({store.path})."
            )
        store.save(job_id)
        return job_id

    def _fetch_job(self, job_id: str) -> dict[str, Any]:
        job = self.client.request("GET", f"{SUBMIT_PATH}/{job_id}")
        if not isinstance(job, dict) or not job.get("status"):
            raise cloud_api.CloudAPIError("MartLLM returned no job status", task_id=job_id)
        return job

    def _wait(self, job_id: str, store: PendingTaskStore) -> dict[str, Any]:
        try:
            return cloud_api.poll_task(
                lambda: self._fetch_job(job_id), task_id=job_id, timeout=self.timeout,
                poll_interval=self.poll_interval, done_states=("succeeded",),
                failed_states=("failed", "canceled", "cancelled", "expired"), verbose=self.verbose,
            )
        except cloud_api.CloudTaskFailed as exc:
            store.clear()  # Not charged, so the next run may submit it again.
            raise cloud_api.CloudTaskFailed(
                f"MartLLM clip {job_id} {exc.payload['status']}, not charged: "
                f"{_error_message(exc.payload) or 'no reason given'}",
                task_id=job_id, payload=exc.payload,
            ) from None

    def _download(self, job_id: str) -> bytes:
        # Served by the API host itself, so the same key and the same host.
        data = self.client.download(f"{API_BASE}/media/artifacts/{job_id}/0")
        if b"ftyp" not in data[:64]:
            raise cloud_api.CloudAPIError("MartLLM result is not an MP4", task_id=job_id)
        return data

    def _generate(self, request: VideoGenerationInput, output: Path | None) -> bytes:
        # [CONTRACT-DEVIATION C3] No local inference.
        self.last_call_info = {}
        if not isinstance(request, VideoGenerationInput):
            raise TypeError("request must be a VideoGenerationInput")
        body = self._body(request)
        info = {
            "provider": self.PROVIDER,
            "runtime": "api",
            "model": body["model"],
            "mode": request.mode.value,
            "request": {key: _digest(value) for key, value in body.items() if key != "prompt"},
            "prompt_sha256": cloud_api.bytes_hash(request.prompt.encode("utf-8")),
        }
        digest = info["cache_key"] = cloud_api.request_hash(info)
        # Finished clips are reusable offline. Pending work belongs to one API key.
        credential = self.api_key or os.environ.get("MARTLLM_API_KEY") or ""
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
                job_id = store.load()
                resumed = job_id is not None
                if not resumed:
                    job_id = self._submit(body, store)
                try:
                    # [CONTRACT-DEVIATION C6] Block until the clip has ended.
                    job = self._wait(job_id, store)
                    info["usage"] = job.get("usage")
                    data = self._download(job_id)
                except cloud_api.CloudTaskFailed:
                    raise
                except cloud_api.CloudAPIError as exc:
                    if _file_expired(exc):
                        # Charged and gone: only the user may allow another paid clip.
                        raise store.mark_terminal(job_id, FILE_EXPIRED) from exc
                    exc.task_id = job_id
                    reason = str(exc).rstrip(".")
                    exc.args = (f"{reason}. Clip {job_id} was accepted. Run the same request "
                                "again to collect it at no extra cost.",)
                    raise
                info.update(task_id=job_id, elapsed_sec=round(monotonic() - start, 2))
            info.update(cached=cached, resumed=resumed, bytes=len(data))
            if output is not None:
                cloud_api._atomic_write(output, data)
            if not cached:
                self._cache.put(digest, data, info, ext="mp4")
                logger.info("[martllm] job=%s model=%s elapsed=%.1fs bytes=%d", job_id,
                            body["model"], info["elapsed_sec"], len(data))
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
