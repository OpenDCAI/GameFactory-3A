"""Eleven Music v2.5 prompt-to-instrumental backend.

Reference: https://elevenlabs.io/docs/api-reference/music/compose

CONTRACT DEVIATIONS (see agent_skills/develop_harness/api_model_require.md):
  C1 (R9.1) `model_path` is a model ID.
  C2 (R9.2) `device` is accepted for slot parity and ignored.
  C3 (R9.3) Inference runs remotely without torch.
  C4 (R9.4) `unload()` closes the HTTP session.
  C8 (R9.8) `cache_dir` reuses successful paid responses.
  C9 (R9.9) Automatic retries are disabled for the generation POST.
"""
from __future__ import annotations

import time
from typing import Any

from models.common import cloud_api


class ElevenMusicModel:
    """Generate one instrumental BGM clip using `ELEVENLABS_API_KEY`."""

    PROVIDER = "eleven_music"

    def __init__(
        self,
        model_path: str = "music_v2_5",
        device: str = "cpu",
        *,
        cache_dir: str | None = None,
        verbose: bool = False,
    ):
        self.model_path = model_path  # [CONTRACT-DEVIATION C1]
        self.device = device  # [CONTRACT-DEVIATION C2]
        self.verbose = verbose
        self._client: cloud_api.CloudAPIClient | None = None
        self._cache = cloud_api.ResponseCache(cache_dir, self.PROVIDER)  # [CONTRACT-DEVIATION C8]
        self.last_call_info: dict[str, Any] = {}

    @property
    def client(self) -> cloud_api.CloudAPIClient:
        """Resolve credentials on the first cache miss."""
        if self._client is None:
            key = cloud_api.require_api_key(
                None, "ELEVENLABS_API_KEY", "https://elevenlabs.io/app/api/api-keys",
                who="ElevenMusicModel",
            )
            self._client = cloud_api.CloudAPIClient(
                "https://api.elevenlabs.io", key, timeout=300,
                max_retries=0,  # [CONTRACT-DEVIATION C9] A failed POST may have been billed.
                auth_header="xi-api-key", auth_template="{key}",
            )
        return self._client

    def unload(self) -> None:
        """Close the HTTP session. Safe to call repeatedly."""
        if self._client is not None:  # [CONTRACT-DEVIATION C4]
            self._client.close()
            self._client = None

    # [CONTRACT-DEVIATION C3] Remote inference without torch.
    def infer(self, prompt: str, duration_sec: float | None = None) -> dict[str, Any]:
        """Return instrumental music as float32 [channels, samples] at 24 kHz."""
        import numpy as np

        if not prompt.strip():
            raise ValueError("Eleven Music requires a non-empty BGM prompt.")
        duration = float(duration_sec) if duration_sec is not None else 0
        if not 3 <= duration <= 600:
            raise ValueError("Eleven Music BGM requires duration_sec between 3 and 600 seconds.")

        payload = {
            "prompt": prompt,
            "model_id": self.model_path,
            "music_length_ms": round(duration * 1000),
            "force_instrumental": True,
        }
        params = {"output_format": "pcm_24000"}
        request = {"payload": payload, **params}
        cache_key = cloud_api.request_hash(request)
        start = time.monotonic()
        audio_bytes = self._cache.get(cache_key, ext="pcm")
        cached = audio_bytes is not None
        if audio_bytes is None:
            audio_bytes = self.client.request(
                "POST", "/v1/music", json_body=payload, params=params, expect_json=False,
            )

        if not audio_bytes or len(audio_bytes) % 2:
            raise cloud_api.CloudAPIError("Eleven Music returned invalid 16-bit PCM audio.")
        sample_rate = 24_000
        samples = np.frombuffer(audio_bytes, dtype="<i2")
        # Raw PCM omits channel metadata. Match mono or stereo to the requested frame count.
        expected_frames = payload["music_length_ms"] * sample_rate // 1000
        matching_channels = [
            count for count in (1, 2)
            if samples.size % count == 0
            and abs(samples.size // count - expected_frames) <= expected_frames / 4
        ]
        if not matching_channels:
            raise cloud_api.CloudAPIError("Eleven Music returned PCM with an unexpected frame count.")
        channels, = matching_channels
        waveform = samples.reshape(-1, channels).T.astype(np.float32) / 32768.0
        if not cached:
            self._cache.put(cache_key, audio_bytes, request, ext="pcm")

        self.last_call_info = {
            "provider": self.PROVIDER,
            "model": self.model_path,
            "cached": cached,
            "cache_key": cache_key,
            "elapsed_sec": round(time.monotonic() - start, 2),
            "bytes": len(audio_bytes),
        }
        if self.verbose:
            print(f"[eleven_music] {self.last_call_info}")
        return {"waveform": waveform, "sample_rate": sample_rate}
