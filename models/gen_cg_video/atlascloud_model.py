"""
AtlasCloudModel: wrapper around the Atlas Cloud video-generation API.

Reference: https://www.atlascloud.ai/docs?utm_source=github&utm_medium=link&utm_campaign=GameFactory-3A

Atlas Cloud serves video models from several vendors (Seedance, Wan, Kling, ...)
behind one key. Each model id has one endpoint per task, e.g.
``bytedance/seedance-2.6-flash/text-to-video``; ``model_path`` names the family
(``bytedance/seedance-2.6-flash``) and the task suffix is chosen from the mode.

CONTRACT DEVIATIONS (model_require.md targets local-weight models;
                     see agent_skills/develop_harness/api_model_require.md):
  C1  R2.1/R2.2 -> R9.1  `model_path` is a model family id from GET /api/v1/models.
  C2  R2.3      -> R9.2  `device` is accepted for parity and ignored.
  C3  R3.6      -> R9.3  no torch inference context; this is an HTTP API.
  C4  R4.1-R4.3 -> R9.4  `unload()` closes the HTTP session.
  C5  R3.3/R3.4 -> R9.5  `seed` is forwarded; reproducibility is not guaranteed.
  C6  R3.1      -> R9.6  submit, poll and download are hidden by `infer()`.
  C7  R1.2              `infer_and_save(..., output_path)` writes caller's path.
  C8  (new)     -> R9.8  identical billed requests use the response cache.
  C9  (new)     -> R9.9  shared HTTP retries classify terminal failures.
"""

from __future__ import annotations

import logging
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Optional

from models.common import cloud_api
from models.gen_cg_video.utils import VideoGenerationInput, VideoGenerationMode

logger = logging.getLogger(__name__)

# Not configurable, so the API key is only ever sent to this host.
API_BASE = "https://api.atlascloud.ai/api/v1"
SIGNUP_URL = "https://console.atlascloud.ai/api-keys?utm_source=github&utm_medium=link&utm_campaign=GameFactory-3A"
DEFAULT_MODEL = "bytedance/seedance-2.6-flash"

# Atlas model ids end in the task they perform.
TASK_SUFFIX: dict[VideoGenerationMode, str] = {
    VideoGenerationMode.TEXT_TO_VIDEO: "text-to-video",
    VideoGenerationMode.FIRST_FRAME_TO_VIDEO: "image-to-video",
    VideoGenerationMode.FIRST_LAST_FRAME_TO_VIDEO: "image-to-video",
    VideoGenerationMode.REFERENCE_TO_VIDEO: "reference-to-video",
}

DONE_STATES = ("completed", "succeeded")
FAILED_STATES = ("failed", "timeout", "canceled", "cancelled")


class AtlasCloudModel:
    """Cloud video generation through Atlas Cloud.

    ``request.mode`` selects the text-to-video, image-to-video or
    reference-to-video endpoint of the chosen model family. Which settings a
    model accepts (durations, resolutions, ratios) is decided by the API.
    """

    PROVIDER = "atlascloud"
    SUPPORTED_MODES = frozenset(VideoGenerationMode)

    def __init__(
        self,
        model_path: str = DEFAULT_MODEL,
        device: str = "cuda",
        *,
        api_key: Optional[str] = None,
        timeout: int = 1800,
        poll_interval: float = 5.0,
        max_retries: int = 3,
        cache_dir: Optional[str] = None,
        resolution: str = "720p",
        ratio: str = "auto",
        generate_audio: bool = True,
        watermark: bool = False,
        http_timeout: int = 60,
        verbose: bool = False,
    ):
        # [CONTRACT-DEVIATION C1] Model family id, not a local weight path.
        # [CONTRACT-DEVIATION C2] Kept for swappable model construction; ignored.
        family = str(model_path).strip().strip("/")
        for suffix in set(TASK_SUFFIX.values()):
            family = family.removesuffix("/" + suffix)
        self.model_path = family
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
        self._client: Optional[cloud_api.CloudAPIClient] = None
        self._cache = cloud_api.ResponseCache(cache_dir, self.PROVIDER)
        self.last_call_info: dict[str, Any] = {}

    @property
    def client(self) -> cloud_api.CloudAPIClient:
        """Create the authenticated HTTP client on first use (R9.7)."""
        if self._client is None:
            key = cloud_api.require_api_key(
                self.api_key, "ATLASCLOUD_API_KEY", SIGNUP_URL, who="AtlasCloudModel"
            )
            self._client = cloud_api.CloudAPIClient(
                API_BASE, key, timeout=self.http_timeout, max_retries=self.max_retries,
            )
        return self._client

    def unload(self) -> None:
        """[C4] Close the HTTP session; safe before use and safe twice."""
        if self._client is not None:
            self._client.close()
            self._client = None

    close = unload

    @staticmethod
    def _unwrap(response: Any) -> dict[str, Any]:
        """Atlas wraps every answer as ``{"code": ..., "message": ..., "data": {...}}``."""
        if not isinstance(response, dict):
            raise cloud_api.CloudAPIError(
                f"unexpected Atlas Cloud response type {type(response).__name__}: {response!r}"
            )
        data = response.get("data")
        if isinstance(data, dict):
            return data
        message = response.get("message") or response.get("msg") or response
        classified = cloud_api.classify_http_error(400, response)
        raise type(classified)(f"Atlas Cloud API error: {message}", payload=response)

    def _model_id(self, request: VideoGenerationInput) -> str:
        return f"{self.model_path}/{TASK_SUFFIX[request.mode]}"

    def _build_payload(self, request: VideoGenerationInput) -> dict[str, Any]:
        if int(request.duration_sec) != request.duration_sec:
            raise ValueError("Atlas Cloud duration_sec must be a whole number of seconds")
        payload: dict[str, Any] = {
            "model": self._model_id(request),
            "prompt": request.prompt,
            "duration": int(request.duration_sec),
            "resolution": self.resolution,
            "aspect_ratio": self.ratio,
            "generate_audio": self.generate_audio,
            # [CONTRACT-DEVIATION C5] Forwarded, but not guaranteed deterministic.
            "seed": request.seed,
            "watermark": self.watermark,
        }
        uri = lambda image: cloud_api.image_to_data_uri(cloud_api.image_to_png_bytes(image))  # noqa: E731
        if request.mode is VideoGenerationMode.FIRST_FRAME_TO_VIDEO:
            payload["image"] = uri(request.first_frame)
        elif request.mode is VideoGenerationMode.FIRST_LAST_FRAME_TO_VIDEO:
            payload["image"] = uri(request.first_frame)
            payload["last_image"] = uri(request.last_frame)
        elif request.mode is VideoGenerationMode.REFERENCE_TO_VIDEO:
            payload["reference_images"] = [uri(image) for image in request.reference_images]
        return payload

    @staticmethod
    def _cache_descriptor(payload: dict[str, Any]) -> dict[str, Any]:
        """The payload with every image data URI replaced by its hash."""
        def digest(value: Any) -> Any:
            if isinstance(value, str) and value.startswith("data:"):
                return {"sha256": cloud_api.bytes_hash(value.encode("utf-8"))}
            if isinstance(value, list):
                return [digest(item) for item in value]
            return value
        return {"provider": AtlasCloudModel.PROVIDER,
                "payload": {key: digest(value) for key, value in payload.items()}}

    def _submit(self, payload: dict[str, Any]) -> str:
        response = self._unwrap(self.client.request("POST", "/model/generateVideo", json_body=payload))
        task_id = response.get("id")
        if not task_id:
            raise cloud_api.CloudAPIError(
                f"Atlas Cloud accepted the request but returned no task id: {response}",
                payload=response,
            )
        return str(task_id)

    def _fetch_task(self, task_id: str) -> dict[str, Any]:
        return self._unwrap(self.client.request("GET", f"/model/prediction/{task_id}"))

    def _wait(self, task_id: str, *, verbose: bool) -> dict[str, Any]:
        return cloud_api.poll_task(
            lambda: self._fetch_task(task_id),
            task_id=task_id,
            timeout=self.timeout,
            poll_interval=self.poll_interval,
            done_states=DONE_STATES,
            failed_states=FAILED_STATES,
            verbose=verbose,
        )

    def _download(self, task: dict[str, Any]) -> bytes:
        outputs = task.get("outputs")
        url = outputs[0] if isinstance(outputs, list) and outputs else None
        if not isinstance(url, str) or not url.startswith("https://"):
            raise cloud_api.CloudAPIError(
                f"Atlas Cloud task {task.get('id')} completed without an HTTPS video URL",
                task_id=str(task.get("id") or "") or None,
                payload=task,
            )
        # A public storage link: the API key does not belong in this request.
        with closing(cloud_api.CloudAPIClient(
            "", "", timeout=self.http_timeout, max_retries=self.max_retries, redact_errors=True,
        )) as client:
            client.session.headers.pop("Authorization", None)
            return client.download(url)

    def infer(self, request: VideoGenerationInput, **provider_kwargs: Any) -> bytes:
        """Generate a video and return the downloaded MP4 bytes.

        Args:
            request: Validated prompt, duration and mode-specific PIL images.
            **provider_kwargs: Atlas request fields overriding constructor defaults.

        Returns:
            MP4 artifact bytes.
        """
        if not isinstance(request, VideoGenerationInput):
            raise TypeError(
                "request must be models.gen_cg_video.VideoGenerationInput, "
                f"not {type(request).__name__}"
            )
        # [CONTRACT-DEVIATION C3] No local inference.
        verbose = bool(provider_kwargs.pop("verbose", self.verbose))
        payload = {**self._build_payload(request), **provider_kwargs}
        cache_key = cloud_api.request_hash(self._cache_descriptor(payload))
        cached = self._cache.get(cache_key, ext="mp4")
        if cached is not None:
            self.last_call_info = {
                "provider": self.PROVIDER,
                "model": payload["model"],
                "mode": request.mode.value,
                "cached": True,
                "cache_key": cache_key,
                "bytes": len(cached),
            }
            return cached

        t0 = time.time()
        task_id = self._submit(payload)
        # [CONTRACT-DEVIATION C6] Block until the clip has ended.
        task = self._wait(task_id, verbose=verbose)
        data = self._download(task)
        elapsed = time.time() - t0

        self.last_call_info = {
            "provider": self.PROVIDER,
            "model": payload["model"],
            "mode": request.mode.value,
            "task_id": task_id,
            "elapsed_sec": round(elapsed, 2),
            "bytes": len(data),
            "cached": False,
            "usage": {k: task.get(k) for k in ("completion_tokens", "total_tokens")},
        }
        self._cache.put(cache_key, data, self.last_call_info, ext="mp4")
        logger.info(
            "[atlascloud] task=%s model=%s elapsed=%.1fs bytes=%d",
            task_id, payload["model"], elapsed, len(data),
        )
        return data

    def infer_and_save(
        self,
        request: VideoGenerationInput,
        output_path: str,
        **provider_kwargs: Any,
    ) -> str:
        """[C7] Generate one video, save to the caller's path, and return it."""
        if not output_path:
            raise ValueError("output_path is required (model_require.md R1.2)")
        data = self.infer(request, **provider_kwargs)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return str(out)
