"""Tencent Cloud TokenHub HY3D 3.6 / 3.1 single-object generation.

API: https://cloud.tencent.com/document/product/1823/141364
     https://cloud.tencent.com/document/product/1823/137181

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


class Hunyuan3DModel:
    """Generate a textured GLB from one image or a text prompt via TokenHub."""

    supports_text_to_3d = True
    default_decimation_target = None  # Explicit face_count is billable on 3.1.

    def __init__(
        self,
        model_path: str = "hy-3d-3.6",
        device: str = "cuda",
        *,
        api_key: Optional[str] = None,
        timeout: int = 1800,
        poll_interval: float = 4.0,
        max_retries: int = 3,
        cache_dir: Optional[str] = None,
        output_format: str = "glb",
        low_poly: bool = False,
        api_base: Optional[str] = None,
        http_timeout: int = 60,
        verbose: bool = False,
    ):
        # [CONTRACT-DEVIATION C1] model_path is a TokenHub model ID.
        self.model_path = model_path
        # [CONTRACT-DEVIATION C2] device is accepted for interface parity.
        self.device = device
        if self.model_path not in ("hy-3d-3.6", "hy-3d-3.1"):
            raise ValueError("HY3D supports --ckpt hy-3d-3.6 or hy-3d-3.1")
        self.output_format = output_format.lower().lstrip(".")
        if self.output_format != "glb":
            raise ValueError("The HY3D backend requires output_format='glb'")
        if low_poly:
            raise ValueError("HY3D 3.6/3.1 do not support --low-poly; use --decimation-target")

        self.api_key = api_key
        self.api_base = (api_base or os.environ.get("TOKENHUB_API_BASE")
                         or "https://tokenhub.tencentmaas.com").rstrip("/")
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.max_retries = max_retries
        self.http_timeout = http_timeout
        self.verbose = verbose
        self._client: Optional[cloud_api.CloudAPIClient] = None
        self._cache = cloud_api.ResponseCache(cache_dir, "hy3d")
        self.last_call_info: dict[str, Any] = {}

    @property
    def client(self) -> cloud_api.CloudAPIClient:
        if self._client is None:
            key = cloud_api.require_api_key(
                self.api_key, "TOKENHUB_API_KEY",
                "https://console.cloud.tencent.com/tokenhub/apikey", who="Hunyuan3DModel")
            self._client = cloud_api.CloudAPIClient(
                self.api_base, key, timeout=self.http_timeout, max_retries=self.max_retries)
        return self._client

    def unload(self) -> None:
        """[C4] Close the session; safe to call more than once."""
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
        *,
        prompt: Optional[str] = None,
        negative_prompt: Optional[str] = None,
        image_url: Optional[str] = None,
        verbose: Optional[bool] = None,
        **provider_kwargs: Any,
    ) -> bytes:
        """Return GLB bytes. [C5] seed is ignored; 3.6 supports 2K/4K/8K textures."""
        if negative_prompt or provider_kwargs:
            raise ValueError("HY3D backend does not expose negative_prompt or extra API parameters")
        png = cloud_api.image_to_png_bytes(image) if image is not None else None
        payload: dict[str, Any] = {"model": self.model_path}
        if png is None:
            if image_url:
                payload["image_url"] = image_url
            elif prompt and prompt.strip():
                payload["prompt"] = prompt
            else:
                raise ValueError("Hunyuan3DModel.infer needs an image or a text prompt")

        is_36 = self.model_path == "hy-3d-3.6"
        if decimation_target is not None:
            low, high = (1_000, 2_000_000) if is_36 else (3_000, 1_500_000)
            if not low <= decimation_target <= high:
                raise ValueError(f"{self.model_path} face_count must be between {low} and {high}")
            payload["face_count"] = decimation_target
        if is_36 and texture_size in (2048, 4096, 8192):
            payload["tex_res"] = f"{texture_size // 1024}k"
        verbose = self.verbose if verbose is None else verbose

        # [C8] Hash input bytes separately; do not put credentials in the artifact key.
        cache_key = cloud_api.request_hash({
            "api_base": self.api_base, "payload": payload, "output_format": self.output_format,
            "image_sha256": cloud_api.bytes_hash(png) if png is not None else None,
        })
        cached = self._cache.get(cache_key)
        if cached is not None:
            return self._cached_result(cached, cache_key)
        if not self._cache.enabled:
            return self._generate(cache_key, payload, png, verbose)

        scope = cloud_api.request_hash({
            "request": cache_key,
            "credential_sha256": cloud_api.bytes_hash(self.client._api_key.encode("utf-8")),
        })
        store = PendingTaskStore(self._cache.root, scope)
        with store.lock(timeout=self.timeout):
            cached = self._cache.get(cache_key)
            if cached is not None:
                return self._cached_result(cached, cache_key)
            return self._generate(cache_key, payload, png, verbose, store=store)

    def _cached_result(self, data: bytes, cache_key: str) -> bytes:
        self.last_call_info = {
            "provider": "hy3d", "model": self.model_path, "cached": True,
            "resumed": False, "cache_key": cache_key, **glb_summary(data),
        }
        return data

    def _submit(self, payload: dict, png: Optional[bytes]) -> str:
        if png is not None:
            payload = {**payload, "image_base64": base64.b64encode(png).decode("ascii")}
        # A submit timeout may hide an accepted billable task. Retry queries only.
        with closing(cloud_api.CloudAPIClient(
            self.api_base, self.client._api_key, timeout=self.http_timeout, max_retries=0,
        )) as client:
            task = client.request("POST", "/v1/api/3d/submit", json_body=payload)
        task_id = task.get("id")
        if not task_id:
            raise cloud_api.CloudAPIRequestError(
                f"TokenHub submit returned no task ID: {task!r}", payload=task)
        return task_id

    def _generate(self, cache_key: str, payload: dict, png: Optional[bytes],
                  verbose: bool, *, store: Optional[PendingTaskStore] = None) -> bytes:
        t0 = time.monotonic()
        task_id = store.load(max_age=24 * 60 * 60) if store is not None else None
        resumed = task_id is not None
        if not resumed:
            task_id = self._submit(payload, png)
            if store is not None:
                store.save(task_id)
        if verbose:
            print(f"[hy3d] {'resuming' if resumed else 'submitted'} task {task_id}")

        try:
            task = cloud_api.poll_task(
                lambda: self.client.request("POST", "/v1/api/3d/query", json_body={
                    "model": self.model_path, "id": task_id,
                }),
                task_id=task_id, timeout=self.timeout, poll_interval=self.poll_interval,
                done_states=("completed",), failed_states=("failed",), verbose=verbose,
            )
            url = next((item.get("url") for item in task.get("data") or []
                        if item.get("type") == "glb" and item.get("url")), None)
            if not url:
                raise cloud_api.CloudAPIRequestError("TokenHub returned no GLB URL")
            # The GLB is hosted on COS. Its URL does not need the TokenHub key.
            with closing(cloud_api.CloudAPIClient(
                self.api_base, "", timeout=self.http_timeout, max_retries=self.max_retries,
            )) as download:
                download.session.headers.pop("Authorization", None)
                data = download.download(url)
            summary = glb_summary(data)
            if "error" in summary:
                raise cloud_api.CloudAPIError(f"Invalid TokenHub GLB: {summary['error']}")
        except cloud_api.CloudAPIError as exc:
            exc.task_id = task_id
            if store is not None and isinstance(exc, cloud_api.CloudTaskFailed):
                raise store.mark_terminal(task_id, "failed") from exc
            recovery = (" Rerun with the same input and cache to resume while the "
                        "TokenHub task is available (task ID valid for 24 hours)."
                        if store is not None else "")
            exc.args = (f"TokenHub task {task_id}: {exc}.{recovery}",)
            raise

        self.last_call_info = {
            "provider": "hy3d", "model": self.model_path, "task_id": task_id,
            "elapsed_sec": round(time.monotonic() - t0, 1), "cached": False,
            "resumed": resumed, "cache_key": cache_key, **summary,
        }
        logger.info("[hy3d] %s", self.last_call_info)
        if verbose:
            print(f"[hy3d] {self.last_call_info}")
        self._cache.put(cache_key, data, self.last_call_info)
        if store is not None:
            try:
                store.clear()
            except OSError:
                logger.warning("[hy3d] could not remove checkpoint %s", store.path)
        return data

    def infer_and_save(
        self,
        image: Any = None,
        output_path: Optional[str] = None,
        seed: int = 42,
        decimation_target: Optional[int] = None,
        texture_size: Optional[int] = None,
        *,
        prompt: Optional[str] = None,
        negative_prompt: Optional[str] = None,
        image_url: Optional[str] = None,
        verbose: Optional[bool] = None,
        **provider_kwargs: Any,
    ) -> str:
        """[C7] Write the GLB to the caller's output_path."""
        if not output_path:
            raise ValueError("output_path is required (model_require.md R1.2)")
        data = self.infer(image, seed, decimation_target, texture_size,
                          prompt=prompt, negative_prompt=negative_prompt,
                          image_url=image_url, verbose=verbose, **provider_kwargs)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return str(out)
