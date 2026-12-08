"""Seed Audio 1.5 dialogue via the synchronous Ark audio generation endpoint.

Reference: https://docs.volcengine.com/docs/ark/generate-audio-api?lang=zh

CONTRACT DEVIATIONS (see agent_skills/develop_harness/api_model_require.md):
  C1 (R9.1) `model_path` is a model ID.
  C2 (R9.2) `device` is accepted for slot parity and ignored.
  C3 (R9.3) Inference runs remotely without torch.
  C4 (R9.4) `unload()` closes the HTTP session.
  C5 (R9.5) `seed` is accepted for slot parity. Reproducibility is not guaranteed.
  C8 (R9.8) `cache_dir` reuses successful paid responses.
  C9 (R9.9) Automatic retries are disabled for the generation POST.
"""
from __future__ import annotations

import os
import time
from contextlib import closing
from typing import Any
from urllib.parse import urlsplit

from models.common import cloud_api
from models.gen_audio.seed_audio_utils import decode_wav_bytes


class SeedAudio15Model:
    """Generate a single spoken line through Ark using `ARK_API_KEY`."""

    PROVIDER = "seed_audio_15"

    def __init__(
        self,
        model_path: str = "doubao-seed-audio-1-5-261128",
        device: str = "cpu",
        *,
        cache_dir: str | None = None,
        verbose: bool = False,
    ):
        self.model_path = model_path  # [CONTRACT-DEVIATION C1]
        self.device = device  # [CONTRACT-DEVIATION C2]
        self.api_base = os.environ.get("ARK_API_BASE") or "https://ark.cn-beijing.volces.com/api/v3"
        self.verbose = verbose
        self._client: cloud_api.CloudAPIClient | None = None
        self._cache = cloud_api.ResponseCache(cache_dir, self.PROVIDER)  # [CONTRACT-DEVIATION C8]
        self.last_call_info: dict[str, Any] = {}

    @property
    def client(self) -> cloud_api.CloudAPIClient:
        """Resolve credentials on the first cache miss."""
        if self._client is None:
            key = cloud_api.require_api_key(
                None, "ARK_API_KEY", "https://console.volcengine.com/ark/", who="SeedAudio15Model",
            )
            self._client = cloud_api.CloudAPIClient(
                self.api_base, key, timeout=300,
                max_retries=0,  # [CONTRACT-DEVIATION C9] A failed POST may have been billed.
            )
        return self._client

    def unload(self) -> None:
        """Close the HTTP session. Safe to call repeatedly."""
        if self._client is not None:  # [CONTRACT-DEVIATION C4]
            self._client.close()
            self._client = None

    # [CONTRACT-DEVIATION C3, C5] Remote inference with no provider seed.
    def infer(
        self,
        text: str,
        seed: int = 42,
        language: str = "Auto",
        speaker_id: str = "Vivian",
        instruct: str = "",
        reference_audio: tuple[Any, int] | None = None,
        reference_text: str | None = None,
    ) -> dict[str, Any]:
        """Return float32 [channels, samples] audio and sample rate in Hz.

        Language and acting directions are included in the prompt. Qwen speaker
        names and seeds are ignored. Server-side reproducibility is not guaranteed.
        """
        if not text.strip():
            raise ValueError("Seed Audio 1.5 requires a non-empty dialogue line.")
        if reference_audio is not None or reference_text:
            raise ValueError("Seed Audio 1.5 dialogue currently supports text input only.")
        directions = ["Generate one character voice line, with voice only and no music or sound effects."]
        if language and language.lower() != "auto":
            directions.append(f"Speak in {language}.")
        if instruct:
            directions.append(instruct)
        directions.append(f'Read this line exactly: "{text}"')
        payload = {
            "model": self.model_path,
            "content": [{"type": "text", "text": "\n".join(directions)}],
            "output_format": "wav",
            "audio_config": {"sample_rate": 24_000},
        }
        request = {"api_base": self.api_base, "payload": payload}
        cache_key = cloud_api.request_hash(request)
        start = time.monotonic()
        audio_bytes = self._cache.get(cache_key, ext="wav")
        cached = audio_bytes is not None
        response = {}
        if audio_bytes is None:
            response = self.client.request("POST", "/contents/generations", json_body=payload)
            audios = (response.get("content") or {}).get("audios") or []
            url = audios[0].get("url") if audios else None
            if not url or urlsplit(url).scheme != "https":
                raise cloud_api.CloudAPIError("Seed Audio 1.5 returned no HTTPS audio download URL.")
            # The signed download URL does not need the Ark key. Only the GET can retry.
            with closing(cloud_api.CloudAPIClient(self.api_base, "")) as download:
                download.session.headers.pop("Authorization", None)
                try:
                    audio_bytes = download.download(url)
                except cloud_api.CloudAPIError as exc:
                    raise cloud_api.CloudAPIError(
                        f"Seed Audio 1.5 generation {response.get('id')!r}: audio download "
                        f"failed (HTTP {exc.status or 'unavailable'}).",
                        status=exc.status, task_id=response.get("id"),
                    ) from None
        try:
            result = decode_wav_bytes(audio_bytes)
        except ValueError as exc:
            raise cloud_api.CloudAPIError("Seed Audio 1.5 returned invalid WAV audio.") from exc

        usage = response.get("usage") or {}
        self.last_call_info = {
            "provider": self.PROVIDER,
            "model": self.model_path,
            "cached": cached,
            "cache_key": cache_key,
            "elapsed_sec": round(time.monotonic() - start, 2),
            "bytes": len(audio_bytes),
            "duration_sec": result["waveform"].shape[-1] / result["sample_rate"],
        }
        if not cached:
            self.last_call_info.update(
                task_id=response.get("id"),
                duration_ms=usage.get("duration_ms"),
                final_duration_ms=usage.get("final_duration_ms"),
            )
            self._cache.put(cache_key, audio_bytes, {**request, **self.last_call_info}, ext="wav")
        if self.verbose:
            print(f"[seed_audio_15] {self.last_call_info}")
        return result
