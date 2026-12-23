"""
LooplingModel: wrapper around the loopling video-generation API.

Reference: https://loopling.ai/developers/docs

CONTRACT DEVIATIONS (model_require.md targets local-weight models;
                     see agent_skills/develop_harness/api_model_require.md):
  C1  R2.1/R2.2 -> R9.1  `model_path` is a model id from GET /v1/models.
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
from datetime import datetime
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
API_BASE = "https://loopling.ai/v1"
SIGNUP_URL = "https://loopling.ai/developers/keys"
SUBMIT_PATH = "/video/generations"
DEFAULT_MODEL = "seedance-2.0-mini"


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


def _http_error(status: int, body: Any) -> cloud_api.CloudAPIError:
    message = _error_message(body)
    # A gateway's page is not classified by its text: "load balancer" is no balance.
    error = cloud_api.classify_http_error(status, body if message else "")
    return type(error)(f"loopling answered HTTP {status}: {message or 'no usable answer'}",
                       status=status, payload=body)


def _lifetime(task: dict) -> float:
    """Seconds from creation to `deadline_at`, the latest moment a clip can end."""
    try:
        created, deadline = (datetime.fromisoformat(task[field].replace("Z", "+00:00"))
                             for field in ("created_at", "deadline_at"))
    except (KeyError, AttributeError, ValueError):
        return 0.0
    return (deadline - created).total_seconds()


class LooplingModel:
    """Cloud-only CG backend. ``device`` is accepted for interface parity.

    ``timeout`` is a minimum: the wait goes on until the deadline the API gives
    for the clip. The local cache keeps finished clips and lets a repeat
    invocation collect an accepted one.
    """

    PROVIDER = "loopling"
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
            raise ValueError("loopling does not add watermarks; drop the watermark option")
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
            self.api_key, "LOOPLING_API_KEY", SIGNUP_URL, who="LooplingModel"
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

    def _check(self, request: VideoGenerationInput, ratio: str) -> None:
        """Refuse what the live model list does not offer, before any upload."""
        models = {row["id"]: row for row in self.client.request("GET", "/models")["data"]
                  if row.get("type") == "video" and row.get("available")}
        if self.model_path not in models:
            raise ValueError(f"loopling has no video model {self.model_path!r} on sale; "
                             f"choose one of {', '.join(models)}")
        row = models[self.model_path]
        limits = row["constraints"]
        on_sale = row["availability"]["resolutions"]
        sizes = [size for size in limits["resolutions"] if on_sale.get(size)]
        shortest, longest = limits["duration_seconds"]["min"], limits["duration_seconds"]["max"]
        images = limits["references"]["images"]
        for refused, reason in (
            (self.resolution not in sizes, f"resolution must be one of {', '.join(sizes)}"),
            (not shortest <= request.duration_sec <= longest,
             f"duration_sec must be from {shortest} to {longest}"),
            (request.first_frame is not None and limits.get("frames") is False,
             "a first frame is not supported"),
            (request.last_frame is not None and limits.get("last_frame") is False,
             "a last frame is not supported"),
            (len(request.reference_images) > images, f"at most {images} reference images"),
            (ratio not in limits["aspect_ratios"],
             f"ratio must be one of {', '.join(limits['aspect_ratios'])}"),
            (not self.generate_audio and limits.get("sound_always"), "every clip has sound"),
        ):
            if refused:
                raise ValueError(f"loopling {self.model_path}: {reason}")

    def _parameters(self, request: VideoGenerationInput) -> dict[str, Any]:
        if int(request.duration_sec) != request.duration_sec:
            raise ValueError("loopling duration_sec must be a whole number of seconds")
        # Sent even when left out: some models render 16:9 whatever the first frame's shape.
        shape = "adaptive" if request.first_frame is not None else "16:9"
        return {
            "duration": int(request.duration_sec),
            "resolution": self.resolution,
            "aspect_ratio": self.ratio or shape,
            "generate_audio": self.generate_audio,
            # [CONTRACT-DEVIATION C5] Forwarded, but not guaranteed deterministic.
            "seed": request.seed,
        }

    def _upload(self, png: bytes) -> str:
        file = self.client.request("POST", "/files", files={"file": ("image.png", png, "image/png")})
        if not isinstance(file, dict) or not isinstance(file.get("id"), str):
            raise cloud_api.CloudAPIError("loopling returned no file id for an uploaded image")
        return file["id"]

    def _submit(self, request: VideoGenerationInput, parameters: dict[str, Any],
                images: dict[str, list[bytes]], store: PendingTaskStore) -> str:
        repeated = store.idempotency_key is not None
        if not repeated:
            self._check(request, parameters["aspect_ratio"])
        body = {
            "model": self.model_path,
            "prompt": request.prompt,
            **parameters,
            # Names the calling project; holds nothing about the user.
            "metadata": {"client": "3AGameFactory"},
        }
        # The same bytes always get the same file id, so a repeated body is identical.
        for field, pngs in images.items():
            ids = [self._upload(png) for png in pngs]
            body[field] = ids if field == "reference_image_urls" else ids[0]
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
                reason = "loopling returned no task id"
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
                f"again: it repeats this submission instead of starting another ({store.path})."
            )
        store.save(task_id)
        return task_id

    def _fetch_task(self, task_id: str) -> dict[str, Any]:
        task = self.client.request("GET", f"{SUBMIT_PATH}/{task_id}")
        if not isinstance(task, dict) or not task.get("status"):
            raise cloud_api.CloudAPIError("loopling returned no task status", task_id=task_id)
        return task

    def _wait(self, task_id: str, store: PendingTaskStore) -> dict[str, Any]:
        """Poll until the clip ends or its own deadline, plus a minute, has passed."""
        started, budget, interval = monotonic(), 0.0, self.poll_interval
        while True:
            try:
                return cloud_api.poll_task(
                    lambda: self._fetch_task(task_id), task_id=task_id, timeout=budget,
                    poll_interval=interval, done_states=("succeeded",),
                    failed_states=("failed", "cancelled", "canceled"), verbose=self.verbose,
                )
            except cloud_api.CloudTaskFailed as exc:
                store.clear()  # Not charged, so the next run may submit it again.
                raise cloud_api.CloudTaskFailed(
                    f"loopling clip {task_id} {exc.payload['status']}, not charged: "
                    f"{_error_message(exc.payload) or 'no reason given'}",
                    task_id=task_id, payload=exc.payload,
                ) from None
            except cloud_api.CloudTaskTimeout as exc:
                # The first poll and every later pass read the deadline anew: it can move.
                budget = max(self.timeout, _lifetime(exc.payload) + 60) - (monotonic() - started)
                if budget <= 0:
                    raise
                interval = max(self.poll_interval, (exc.payload.get("estimated_seconds") or 0) / 10)

    def _download(self, task: dict[str, Any]) -> bytes:
        video = task.get("video")
        url = video.get("url") if isinstance(video, dict) else None
        if not isinstance(url, str) or not url.startswith("https://"):
            raise cloud_api.CloudAPIError("loopling returned no usable HTTPS video URL")
        # A signed storage link: the API key does not belong in this request.
        with closing(cloud_api.CloudAPIClient(
            "", "", timeout=self.http_timeout, max_retries=self.max_retries, redact_errors=True,
        )) as client:
            client.session.headers.pop("Authorization", None)
            data = client.download(url)
        if b"ftyp" not in data[:64]:
            raise cloud_api.CloudAPIError("loopling result is not an MP4")
        return data

    def _generate(self, request: VideoGenerationInput, output: Path | None) -> bytes:
        # [CONTRACT-DEVIATION C3] No local inference.
        self.last_call_info = {}
        if not isinstance(request, VideoGenerationInput):
            raise TypeError("request must be a VideoGenerationInput")
        parameters = self._parameters(request)
        images = {field: [cloud_api.image_to_png_bytes(image) for image in group]
                  for field, group in (
                      ("first_frame_url", [request.first_frame]),
                      ("last_frame_url", [request.last_frame]),
                      ("reference_image_urls", request.reference_images),
                  ) if group and group[0] is not None}
        info = {
            "provider": self.PROVIDER,
            "runtime": "api",
            "model": self.model_path,
            "mode": request.mode.value,
            "parameters": parameters,
            "prompt_sha256": cloud_api.bytes_hash(request.prompt.encode("utf-8")),
            "images": {field: [cloud_api.bytes_hash(png) for png in pngs]
                       for field, pngs in images.items()},
        }
        digest = info["cache_key"] = cloud_api.request_hash(info)
        # Finished clips are reusable offline. Pending work belongs to one API key.
        credential = self.api_key or os.environ.get("LOOPLING_API_KEY") or ""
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
                task_id = store.load()
                resumed = task_id is not None
                if not resumed:
                    task_id = self._submit(request, parameters, images, store)
                try:
                    # [CONTRACT-DEVIATION C6] Block until the clip has ended.
                    task = self._wait(task_id, store)
                    info["usd_payg_charged"] = task.get("usd_payg_charged")
                    data = self._download(task)
                except cloud_api.CloudTaskFailed:
                    raise
                except cloud_api.CloudAPIError as exc:
                    exc.task_id = task_id
                    reason = str(exc).rstrip(".")
                    exc.args = (f"{reason}. Clip {task_id} was accepted and may be charged. Run the "
                                "same request again to collect it at no extra cost.",)
                    raise
                info.update(task_id=task_id, elapsed_sec=round(monotonic() - start, 2))
            info.update(cached=cached, resumed=resumed, bytes=len(data))
            if output is not None:
                cloud_api._atomic_write(output, data)
            if not cached:
                self._cache.put(digest, data, info, ext="mp4")
                logger.info("[loopling] task=%s model=%s elapsed=%.1fs usd=%s bytes=%d", task_id,
                            self.model_path, info["elapsed_sec"], info["usd_payg_charged"], len(data))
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
