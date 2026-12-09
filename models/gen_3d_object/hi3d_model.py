"""Tencent Cloud TokenHub Hi3D 3.0 single-image generation.

API: https://cloud.tencent.com/document/product/1823/137207

CONTRACT DEVIATIONS (agent_skills/develop_harness/api_model_require.md):
  C1 → R9.1  model_path is a TokenHub model ID.
  C2 → R9.2  device is accepted and ignored.
  C3 → R9.3  No torch or local weights.
  C4 → R9.4  unload() closes the HTTP session.
  C5 → R9.5  No API seed; server-side reproducibility is not guaranteed.
  C6 → R9.6  infer() submits, polls and downloads synchronously.
  C7         infer_and_save() writes to the caller's explicit output path.
  C8 → R9.8  cache_dir enables response caching and task recovery.
  C9 → R9.9  Retry transient query/download errors via CloudAPIClient.
"""
from __future__ import annotations

import base64
import logging
import os
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Optional

from models.common import cloud_api
from models.common.glb_utils import glb_summary
from models.common.task_recovery import PendingTaskStore

logger = logging.getLogger(__name__)


class Hi3DModel:
    """Generate a textured GLB from one image via TokenHub."""

    default_decimation_target = None

    def __init__(
        self,
        model_path: str = "hi3d-3.0",
        device: str = "cuda",
        *,
        api_key: Optional[str] = None,
        timeout: int = 1800,
        poll_interval: float = 4.0,
        max_retries: int = 3,
        cache_dir: Optional[str] = None,
        output_format: str = "glb",
        low_poly: bool = False,
        resolution: str = "2048quality",
        api_base: Optional[str] = None,
        http_timeout: int = 60,
        verbose: bool = False,
    ):
        # [CONTRACT-DEVIATION C1] model_path is a TokenHub model ID.
        self.model_path = model_path
        # [CONTRACT-DEVIATION C2] device is accepted for interface parity.
        self.device = device
        if self.model_path != "hi3d-3.0":
            raise ValueError("Hi3D requires --ckpt hi3d-3.0")
        self.output_format = output_format.lower().lstrip(".")
        if self.output_format != "glb":
            raise ValueError("The Hi3D backend requires output_format='glb'")
        if low_poly:
            raise ValueError("Hi3D does not support --low-poly; use Tripo P2 for low-poly meshes")
        if resolution not in ("2048quality", "2048master"):
            raise ValueError("Hi3D resolution must be 2048quality or 2048master")
        self.resolution = resolution

        self.api_key = api_key
        self.api_base = (api_base or os.environ.get("TOKENHUB_API_BASE")
                         or "https://tokenhub.tencentmaas.com").rstrip("/")
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.max_retries = max_retries  # [CONTRACT-DEVIATION C9]
        self.http_timeout = http_timeout
        self.verbose = verbose
        self._client: Optional[cloud_api.CloudAPIClient] = None
        self._cache = cloud_api.ResponseCache(cache_dir, "hi3d")  # [CONTRACT-DEVIATION C8]
        self.last_call_info: dict[str, Any] = {}

    @property
    def client(self) -> cloud_api.CloudAPIClient:
        if self._client is None:
            key = cloud_api.require_api_key(
                self.api_key, "TOKENHUB_API_KEY",
                "https://console.cloud.tencent.com/tokenhub/apikey", who="Hi3DModel")
            self._client = cloud_api.CloudAPIClient(
                self.api_base, key, timeout=self.http_timeout, max_retries=self.max_retries)
        return self._client

    def unload(self) -> None:
        # [CONTRACT-DEVIATION C4] Release the HTTP session.
        if self._client is not None:
            self._client.close()
            self._client = None

    close = unload

    def infer(
        self,
        image: Any = None,
        seed: int = 42,
        decimation_target: Optional[int] = None,
        texture_size: Optional[int] = None,
    ) -> bytes:
        """Return GLB bytes using the selected resolution and provider face count."""
        # [CONTRACT-DEVIATION C3/C5] No local inference; the API has no seed.
        if image is None:
            raise ValueError("Hi3DModel.infer requires a single reference image")
        png = cloud_api.image_to_png_bytes(image)
        # Hi3D's optional face field starts at 100,000. Leave it at the provider default.
        payload = {"model": self.model_path, "request_type": 3,
                   "resolution": self.resolution, "format": 2}
        cache_key = cloud_api.request_hash({
            "api_base": self.api_base, "payload": payload, "output_format": self.output_format,
            "image_sha256": cloud_api.bytes_hash(png),
        })
        cached = self._cache.get(cache_key)
        if cached is not None:
            return self._cached_result(cached, cache_key)
        if not self._cache.enabled:
            return self._generate(cache_key, payload, png)

        scope = cloud_api.request_hash({
            "request": cache_key,
            "credential_sha256": cloud_api.bytes_hash(self.client._api_key.encode("utf-8")),
        })
        store = PendingTaskStore(self._cache.root, scope)
        with store.lock(timeout=self.timeout):
            cached = self._cache.get(cache_key)
            if cached is not None:
                return self._cached_result(cached, cache_key)
            return self._generate(cache_key, payload, png, store=store)

    def _cached_result(self, data: bytes, cache_key: str) -> bytes:
        self.last_call_info = {
            "provider": "hi3d", "model": self.model_path, "cached": True,
            "resolution": self.resolution,
            "resumed": False, "cache_key": cache_key, **glb_summary(data),
        }
        return data

    def _query_task(self, task_id: str) -> dict:
        task = self.client.request("POST", "/v1/api/3d/query", json_body={
            "model": self.model_path, "id": task_id,
        })
        # Hi3D reports these query errors in the body of an HTTP 200 response.
        code = (task.get("error") or {}).get("code")
        if code == "FailedOperation.JobNotExist":
            return {**task, "status": "expired or invalid"}
        if code == "FailedOperation.GenerateFailed":
            return {**task, "status": "failed"}
        return task

    def _generate(self, cache_key: str, payload: dict, png: bytes,
                  *, store: Optional[PendingTaskStore] = None) -> bytes:
        t0 = time.monotonic()
        task_id = store.load() if store is not None else None
        resumed = task_id is not None
        if not resumed:
            # A submit timeout may hide an accepted billable task. Retry queries only.
            with closing(cloud_api.CloudAPIClient(
                self.api_base, self.client._api_key, timeout=self.http_timeout, max_retries=0,
            )) as submit:
                task = submit.request("POST", "/v1/api/3d/submit", json_body={
                    **payload, "image_base64": base64.b64encode(png).decode("ascii"),
                })
            task_id = task.get("id")
            error = task.get("error")
            if error or not task_id:
                error_type = (cloud_api.CloudAPIQuotaError
                              if error and error.get("code") == "FailedOperation.BalanceNotEnough"
                              else cloud_api.CloudAPIRequestError)
                raise error_type(f"TokenHub Hi3D submit failed: {error or 'no task ID'}",
                                 payload=task)
            if store is not None:
                store.save(task_id)
        if self.verbose:
            print(f"[hi3d] {'resuming' if resumed else 'submitted'} task {task_id}")

        try:
            # [CONTRACT-DEVIATION C6] Poll and download before returning GLB bytes.
            task = cloud_api.poll_task(
                lambda: self._query_task(task_id),
                task_id=task_id, timeout=self.timeout, poll_interval=self.poll_interval,
                done_states=("completed",), failed_states=("failed", "expired or invalid"),
                verbose=self.verbose,
            )
            url = (task.get("data") or {}).get("url")
            if not url:
                raise cloud_api.CloudAPIRequestError("TokenHub Hi3D returned no GLB URL")
            with closing(cloud_api.CloudAPIClient(
                self.api_base, "", timeout=self.http_timeout, max_retries=self.max_retries,
            )) as download:
                download.session.headers.pop("Authorization", None)
                data = download.download(url)
            summary = glb_summary(data)
            if "error" in summary:
                raise cloud_api.CloudAPIError(f"Invalid TokenHub Hi3D GLB: {summary['error']}")
        except cloud_api.CloudAPIError as exc:
            exc.task_id = task_id
            if store is not None:
                if isinstance(exc, cloud_api.CloudTaskFailed):
                    raise store.mark_terminal(task_id, exc.payload["status"].lower()) from exc
                exc.args = (f"TokenHub Hi3D task {task_id}: {exc}. "
                            "Rerun with the same input and cache to resume the task.",)
            raise

        self.last_call_info = {
            "provider": "hi3d", "model": self.model_path, "task_id": task_id,
            "resolution": payload["resolution"],
            "elapsed_sec": round(time.monotonic() - t0, 1), "cached": False,
            "resumed": resumed, "cache_key": cache_key,
            "credits": task.get("result_credit_consumed"), **summary,
        }
        logger.info("[hi3d] %s", self.last_call_info)
        if self.verbose:
            print(f"[hi3d] {self.last_call_info}")
        self._cache.put(cache_key, data, self.last_call_info)
        if store is not None:
            try:
                store.clear()
            except OSError:
                logger.warning("[hi3d] could not remove checkpoint %s", store.path)
        return data

    def infer_and_save(
        self,
        image: Any = None,
        output_path: Optional[str] = None,
        seed: int = 42,
        decimation_target: Optional[int] = None,
        texture_size: Optional[int] = None,
    ) -> str:
        # [CONTRACT-DEVIATION C7] Write to the caller's explicit path.
        if not output_path:
            raise ValueError("output_path is required (model_require.md R1.2)")
        data = self.infer(image, seed, decimation_target, texture_size)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return str(out)
