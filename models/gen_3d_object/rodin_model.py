"""Hyper3D Rodin single-image generation. https://docs.hyper3d.ai/en/get-started/quick-start

With RODIN_API_KEY set in the environment and personal upload and credit approval:
    from models.gen_3d_object import RodinModel
    data = RodinModel(confirm_upload="personal").infer(image)

CONTRACT DEVIATIONS (agent_skills/develop_harness/api_model_require.md):
  C1 → R9.1  model_path selects a Rodin tier.
  C2 → R9.2  device is accepted and ignored.
  C3 → R9.3  No torch or local weights.
  C4 → R9.4  unload() closes the HTTP session.
  C5 → R9.5  seed is forwarded. Server-side reproducibility is not guaranteed.
  C6 → R9.6  infer() blocks through submission, polling and download.
  C7         infer_and_save() writes to the caller's explicit path.
  C8 → R9.8  cache_dir enables response caching and duplicate submission protection.
  C9 → R9.9  Only retry reads, never a billable submission.
"""
from __future__ import annotations

import logging
import math
import os
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit
from uuid import UUID

from models.common import cloud_api
from models.common.glb_utils import glb_summary
from models.common.task_recovery import PendingTaskStore

logger = logging.getLogger(__name__)
_API = "https://api.hyper3d.com/api/v2"
_DASHBOARD = "https://hyper3d.ai/workspace/api-dashboard"


_MESSAGES = {
    "IMAGE_CONTENT_VIOLATION": "Choose a different image that meets the content requirements.",
    "API_OBJECT_NOT_FOUND_ON_IMAGE": "Use an image with a clearly visible subject.",
    "API_PARALLELISM_LIMIT_REACHED": "Wait for an existing task to finish before trying again.",
    "INVALID_REQUEST": "Check the input, tier and generation parameters.",
    "NO_SUCH_TASK": "Check the task, its owner and whether it is still available.",
    "ASSET_NOT_AVAILABLE": "Check that the requested asset is available.",
}


def _checked(response: dict, stage: str) -> dict:
    """Rodin can reject a request with HTTP 201. Only expose known error codes."""
    if not isinstance(response, dict):
        raise cloud_api.CloudAPIError("Invalid Rodin response")
    error = response.get("error")
    if error is None or error == "":
        return response
    if not isinstance(error, str):
        raise cloud_api.CloudAPIError("Invalid Rodin error response")
    if error == "API_INSUFFICIENT_FUNDS":
        raise cloud_api.CloudAPIQuotaError("Insufficient Rodin credits")
    if error in ("API_NO_ACTIVE_SUBSCRIPTION", "API_SUBSCRIPTION_PLAN_TOO_LOW", "PERMISSION_DENIED"):
        raise cloud_api.CloudAPIAuthError("Rodin API access denied for this tier or task")
    if stage == "download" and error == "INVALID_REQUEST":
        raise cloud_api.CloudAPIRequestError("No downloadable files for this task and account.")
    if error in _MESSAGES:
        raise cloud_api.CloudAPIRequestError(f"Rodin {stage}: {error}. {_MESSAGES[error]}")
    raise cloud_api.CloudAPIError(f"Unknown Rodin {stage} error. Check the task before retrying.")


def _http_error(status, body):
    # Ignore prose, especially on gateway failures with an uncertain submit outcome.
    if status in (400, 401, 402, 403) and isinstance(body, dict):
        if body.get("error") == "API_INSUFFICIENT_FUNDS":
            return cloud_api.CloudAPIQuotaError("Insufficient Rodin credits", status=status)
    return cloud_api.classify_http_error(status, None)


def _summary(data: bytes) -> dict:
    try:
        summary = glb_summary(data)
        if (data[4:8] != b"\x02\x00\x00\x00" or int.from_bytes(data[8:12], "little") != len(data)
                or "error" in summary or not summary["meshes"] or not summary["triangles"]):
            raise cloud_api.CloudAPIError("Invalid or empty Rodin GLB")
    except (TypeError, AttributeError, IndexError, KeyError):
        raise cloud_api.CloudAPIError("Invalid Rodin mesh data") from None
    summary.pop("generator", None)  # Arbitrary asset text does not belong in logs.
    return summary


def _public_id(task_id: str, mode: str) -> str:
    # Anyone holding the shared evaluation key must treat task UUIDs as private.
    if mode == "trial":
        return "trial-" + cloud_api.bytes_hash(task_id.encode())[:12]
    return task_id


class RodinModel:
    """Generate GLB bytes from one image. Set confirm_upload after user approval."""

    default_decimation_target = None
    default_texture_size = None
    default_strip_ground_plate = False

    def __init__(
        self,
        model_path: str = "Gen-2.5-Low",
        device: str = "cuda",
        *,
        confirm_upload: Optional[str] = None,
        timeout: int = 1800,
        poll_interval: float = 5,
        max_retries: int = 3,
        cache_dir: Optional[str] = None,
        output_format: str = "glb",
        low_poly: bool = False,
        verbose: bool = False,
    ):
        # [CONTRACT-DEVIATION C1] Both tiers support Basic API access.
        if model_path not in ("Gen-2.5-Low", "Gen-2.5-Extreme-Low"):
            raise ValueError("Use --ckpt Gen-2.5-Low or Gen-2.5-Extreme-Low")
        if output_format.lower().lstrip(".") != "glb" or low_poly:
            raise ValueError("Rodin supports --format glb without --low-poly. "
                             "Use --decimation-target to request a face budget.")
        if confirm_upload not in (None, "trial", "personal"):
            raise ValueError("confirm_upload must be trial or personal")
        if not math.isfinite(poll_interval) or type(max_retries) is not int or max_retries < 0:
            raise ValueError("Use a finite poll_interval and a non-negative integer max_retries")
        self.model_path = model_path
        self.device = device  # [CONTRACT-DEVIATION C2] Ignored.
        self.output_format = "glb"
        self.confirm_upload = confirm_upload
        self.timeout = timeout
        self.poll_interval = max(5, min(30, poll_interval))
        if not math.isfinite(timeout) or timeout <= self.poll_interval:
            raise ValueError("Rodin timeout must exceed the initial polling delay (at least 5s)")
        self.max_retries = max_retries  # [CONTRACT-DEVIATION C9]
        self.verbose = verbose
        self._cache = cloud_api.ResponseCache(cache_dir, "rodin")  # [CONTRACT-DEVIATION C8]
        self._client = None
        self.last_call_info = {}

    def unload(self) -> None:
        # [CONTRACT-DEVIATION C4] No weights to release.
        if self._client is not None:
            self._client.close()
            self._client = None

    def validate_settings(self, seed=42, decimation_target=None, texture_size=None) -> dict:
        """Build the same fields during batch preflight and inference."""
        if type(seed) is not int or not 0 <= seed <= 65535:
            raise ValueError("Rodin seed must be an integer in 0..65535")
        # [CONTRACT-DEVIATION C5] Forward the seed without seeding the local process.
        fields = {"tier": self.model_path, "geometry_file_format": "glb", "seed": seed,
                  "mesh_mode": "Raw", "material": "PBR"}
        if decimation_target is not None:
            if type(decimation_target) is not int or not 500 <= decimation_target <= 1_000_000:
                raise ValueError("Rodin face target must be in 500..1000000")
            fields["quality_override"] = decimation_target
        if texture_size is not None:
            if type(texture_size) is not int or texture_size not in (512, 1024, 2048):
                raise ValueError("Rodin texture_size must be 512, 1024 or 2048. "
                                 "Omit it for the provider default. HighPack is not enabled.")
            fields["texture_resolution"] = texture_size
        return fields

    def infer(
        self,
        image: Any = None,
        seed: int = 42,
        decimation_target: Optional[int] = None,
        texture_size: Optional[int] = None,
    ) -> bytes:
        """Return one textured GLB. Cache hits can be used offline without credentials."""
        # [CONTRACT-DEVIATION C3] No local inference.
        self.last_call_info = {}
        if image is None:
            raise ValueError("Rodin requires one reference image")
        fields = self.validate_settings(seed, decimation_target, texture_size)
        png = cloud_api.image_to_png_bytes(image)
        digest = cloud_api.request_hash({"fields": fields, "image": cloud_api.bytes_hash(png)})
        key = os.environ.get("RODIN_API_KEY", "").strip()
        mode = ("trial" if key == "vibecoding" else "personal") if key else self.confirm_upload
        if key and self.confirm_upload and self.confirm_upload != mode:
            raise ValueError(f"Configured Rodin key does not match approval. "
                             f"Review the key before using --confirm-rodin-upload {mode}.")
        if not self._cache.enabled:
            return self._generate(png, fields, digest, key, mode)

        # Completed assets are reusable offline. Pending work belongs to one account.
        keys = {m: cloud_api.request_hash({"request": digest, "mode": m})
                for m in ("trial", "personal")}
        scope = cloud_api.request_hash({"request": digest,
                                        "credential_sha256": cloud_api.bytes_hash(key.encode())})
        store = PendingTaskStore(self._cache.root, scope)
        with store.lock(timeout=self.timeout):
            candidates = [mode] if mode else list(keys)
            hits = [m for m in candidates if (self._cache.root / f"{keys[m]}.glb").exists()]
            if len(hits) > 1:
                raise ValueError("Both Rodin caches exist. Select trial or personal to read one.")
            if hits:
                return self._cached(keys[hits[0]], hits[0], fields)
            # Never silently resubmit an old unscoped request after an upgrade.
            legacy = PendingTaskStore(self._cache.root, digest)
            if (self._cache.root / f"{digest}.glb").exists():
                logger.warning("Unverified legacy Rodin cache source. Use a new cache for a fresh run.")
                return self._cached(digest, "unknown", fields)
            if legacy.path.exists():
                raise cloud_api.CloudAPIError(f"Check the previous Rodin submission at {legacy.path} "
                                              "before authorizing a new task.")
            return self._generate(png, fields, keys.get(mode, digest), key, mode, store)

    def _cached(self, digest, mode, fields):
        data = self._cache.get(digest)
        try:
            summary = _summary(data or b"")
        except cloud_api.CloudAPIError:
            raise cloud_api.CloudAPIError("Invalid cached Rodin GLB. Inspect the private cache "
                                          "before authorizing another generation.") from None
        self.last_call_info = {
            "provider": "rodin", "model": self.model_path, "cached": True, "cache_key": digest,
            "key_mode": mode, "texture_resolution": fields.get("texture_resolution"), **summary,
        }
        if self.verbose:
            print(f"[rodin] cached GLB (source: {mode})")
        return data

    def _generate(self, png, fields, digest, key, mode, store=None) -> bytes:
        if not key:
            raise cloud_api.CloudAPIAuthError(f"Set RODIN_API_KEY in the environment. See {_DASHBOARD}")
        if not key.isascii() or not key.isprintable() or " " in key:
            raise cloud_api.CloudAPIAuthError("Invalid RODIN_API_KEY format")
        trial = mode == "trial"
        notice = ("public trial (shared access, use non-sensitive images only)" if trial
                  else "personal key (may spend credits)")
        if self.confirm_upload != mode:
            raise ValueError(f"Rodin uses a {notice}. Approve image upload to Hyper3D with "
                             f"--confirm-rodin-upload {mode} before generating.")

        pending = store.load() if store else None
        if pending and not store.ready_for_download:
            label = _public_id(pending, mode)
            raise cloud_api.CloudAPIError(
                f"Check Rodin task {label} before paying again. Keep {store.path} private. "
                "Remove it only to authorize a new submission.", task_id=label)

        started = time.monotonic()
        client = self._client = cloud_api.CloudAPIClient(
            _API, key, max_retries=0, redact_errors=True, allow_redirects=False,
            error_classifier=_http_error, deadline=started + self.timeout)
        task_id = pending
        label = _public_id(pending, mode) if pending else None
        credits = None
        try:
            client.session.trust_env = False
            if not pending:
                logger.warning("Uploading one image to Hyper3D Rodin using a %s", notice)
                submission = self._submit(client, fields, png, store)
                try:
                    task_id = str(UUID(str(submission.get("uuid"))))
                except ValueError:
                    raise cloud_api.CloudAPIError("Missing or invalid Rodin task UUID") from None
                label = _public_id(task_id, mode)
                if store:
                    store.save(task_id)
                credits = submission.get("consumed")
                client.max_retries = self.max_retries
                # [CONTRACT-DEVIATION C6] Block until every submitted job is done.
                self._wait(client, label, submission.get("jobs"))
                if store:
                    store.save(task_id, ready_for_download=True)
            else:
                logger.info("Resuming Rodin download for %s", label)
                client.max_retries = self.max_retries
            data = self._download(client, task_id)
            summary = _summary(data)
        except cloud_api.CloudAPIError as exc:
            reason = str(exc)
            if label:
                reason = f"Rodin task {label}: " + reason.replace(task_id, label)
            if isinstance(exc, (cloud_api.CloudTaskTimeout, cloud_api.CloudAPIServerError)):
                reason += " The task may still run and spend credits. Check before resubmitting."
            if trial:
                reason += (" Public trial failed. Check for an existing task before retrying "
                           "with your own RODIN_API_KEY and personal credit approval.")
            raise type(exc)(reason, task_id=label, status=exc.status) from None
        finally:
            self.unload()

        self.last_call_info = {
            "provider": "rodin", "model": self.model_path, "task_id": label,
            "key_mode": mode, "texture_resolution": fields.get("texture_resolution"),
            "resumed": bool(pending), "credits": credits if type(credits) in (int, float) else None,
            "elapsed_sec": round(time.monotonic() - started, 2), "cached": False,
            "cache_key": digest, **summary,
        }
        logger.info("[rodin] %s", self.last_call_info)
        if self.verbose:
            print(f"[rodin] {self.last_call_info}")
        self._cache.put(digest, data, self.last_call_info)
        if store:
            try:
                store.clear()
            except OSError:
                logger.warning("Could not remove Rodin checkpoint %s", store.path)
        return data

    @staticmethod
    def _submit(client, fields, png, store):
        if store:
            store.begin_submission()
        try:
            return _checked(client.request(
                "POST", "/rodin", data=fields, files={"images": ("image.png", png, "image/png")}),
                "submission")
        except (cloud_api.CloudAPIAuthError, cloud_api.CloudAPIQuotaError,
                cloud_api.CloudAPIRequestError, cloud_api.CloudAPIRateLimitError):
            # Known rejection only. A lost response or 5xx may hide a paid job.
            if store:
                store.clear()
            raise

    def _wait(self, client, label: str, jobs: dict) -> None:
        subscription = jobs.get("subscription_key") if isinstance(jobs, dict) else None
        if not isinstance(subscription, str) or not subscription.strip():
            raise cloud_api.CloudAPIError("Missing Rodin subscription key")
        ids = jobs.get("uuids")
        if (not isinstance(ids, list) or not ids
                or not all(isinstance(i, str) and i.strip() for i in ids) or len(set(ids)) != len(ids)):
            raise cloud_api.CloudAPIError("Missing Rodin job identifiers")
        expected = set(ids)
        delay = self.poll_interval

        def fetch():
            nonlocal delay
            time.sleep(min(delay, cloud_api.remaining_time(client.deadline)))
            delay = min(30, delay + 5)
            response = _checked(client.request(
                "POST", "/status", json_body={"subscription_key": subscription}), "status")
            rows = response.get("jobs")
            if not isinstance(rows, list) or not all(isinstance(j, dict) for j in rows):
                raise cloud_api.CloudAPIError("Invalid Rodin job list")
            if any(j.get("status") == "Failed" for j in rows):
                return {"status": "failed"}
            if any(not isinstance(j.get("uuid"), str) or j["uuid"] not in expected
                   or j.get("status") not in ("Waiting", "Generating", "Done") for j in rows):
                raise cloud_api.CloudAPIError("Unexpected Rodin job or status")
            completed = {j["uuid"] for j in rows if j["status"] == "Done"}
            done = completed == expected and len(rows) == len(expected)
            return {"status": "done" if done else "pending"}

        cloud_api.poll_task(fetch, task_id=label, deadline=client.deadline, timeout=self.timeout,
                            poll_interval=0, done_states=("done",), failed_states=("failed",),
                            verbose=self.verbose)

    def _download(self, client, task_id: str) -> bytes:
        response = _checked(client.request("POST", "/download", json_body={"task_uuid": task_id}), "download")
        files = response.get("list")
        if isinstance(files, list):
            for item in files:
                if not isinstance(item, dict) or not str(item.get("name")).lower().endswith(".glb"):
                    continue
                url = item.get("url")
                try:
                    parsed = urlsplit(url) if isinstance(url, str) else None
                except ValueError:
                    parsed = None
                if (not parsed or not url.startswith("https://") or not parsed.hostname
                        or parsed.username is not None):
                    raise cloud_api.CloudAPIError("Invalid Rodin GLB URL")
                # Isolate signed asset URLs from both the API session and local .netrc.
                with closing(cloud_api.CloudAPIClient(
                    _API, "", max_retries=self.max_retries, redact_errors=True,
                    allow_redirects=False, deadline=client.deadline, error_classifier=_http_error,
                )) as download:
                    download.session.trust_env = False
                    download.session.headers.pop("Authorization", None)
                    return download.download(url)
        raise cloud_api.CloudAPIError("Rodin returned no GLB file")

    def infer_and_save(
        self,
        image: Any = None,
        output_path: Optional[str] = None,
        seed: int = 42,
        decimation_target: Optional[int] = None,
        texture_size: Optional[int] = None,
    ) -> str:
        # [CONTRACT-DEVIATION C7] Write only to the caller's explicit path.
        if not output_path:
            raise ValueError("output_path is required")
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        cloud_api._atomic_write(out, self.infer(image, seed, decimation_target, texture_size))
        return str(out)
