"""
ElevenLabsSFXModel — synchronous ElevenLabs Sound Effects v3 API backend.

Reference: https://elevenlabs.io/docs/api-reference/text-to-sound-effects/convert

CONTRACT DEVIATIONS (see agent_skills/develop_harness/api_model_require.md):
  C1 (R9.1) `model_path` is a model ID.
  C2 (R9.2) `device` is accepted for interface parity and ignored.
  C3 (R9.3) Inference runs remotely without torch.
  C4 (R9.4) `unload()` closes the HTTP session.
  C5 (R9.5) The API ignores `seed` and does not guarantee reproducibility.
  C8 (R9.8) `cache_dir` reuses successful paid responses.
  C9 (R9.9) Automatic retries are disabled for the generation POST.
"""
from __future__ import annotations

import time
from typing import Any, Optional

from models.common import cloud_api
from models.gen_audio.seed_audio_utils import decode_wav_bytes


class ElevenLabsSFXModel:
    """Generate one sound effect from text using `ELEVENLABS_API_KEY`."""

    PROVIDER = "elevenlabs_sfx"

    def __init__(
        self,
        model_path: str = "eleven_text_to_sound_v3",
        device: str = "cpu",
        *,
        cache_dir: Optional[str] = None,
        verbose: bool = False,
    ):
        # [CONTRACT-DEVIATION C1] Cloud model ID.
        self.model_path = model_path
        # [CONTRACT-DEVIATION C2] Kept for model-slot parity.
        self.device = device
        self.cache_dir = cache_dir
        self.verbose = verbose
        self._client: Optional[cloud_api.CloudAPIClient] = None
        # [CONTRACT-DEVIATION C8] Reuse identical paid requests.
        self._cache = cloud_api.ResponseCache(cache_dir, self.PROVIDER)
        self.last_call_info: dict[str, Any] = {}

    @property
    def client(self) -> cloud_api.CloudAPIClient:
        """Resolve credentials on the first cache miss."""
        if self._client is None:
            key = cloud_api.require_api_key(
                None, "ELEVENLABS_API_KEY", "https://elevenlabs.io/app/api/api-keys",
                who="ElevenLabsSFXModel",
            )
            self._client = cloud_api.CloudAPIClient(
                "https://api.elevenlabs.io",
                key,
                timeout=120,
                max_retries=0,  # [CONTRACT-DEVIATION C9] A failed POST may have been billed.
                auth_header="xi-api-key",
                auth_template="{key}",
            )
        return self._client

    def unload(self) -> None:
        """Close the HTTP session. Safe to call repeatedly."""
        # [CONTRACT-DEVIATION C4] This model only holds an HTTP client.
        if self._client is not None:
            self._client.close()
            self._client = None

    # [CONTRACT-DEVIATION C3] Inference runs remotely.
    # [CONTRACT-DEVIATION C5] seed, num_steps and cfg are accepted for slot parity.
    def infer(
        self,
        prompt: str,
        seed: int = 42,
        duration_sec: Optional[float] = None,
        num_steps: Optional[int] = None,
        cfg: Optional[float] = None,
    ) -> dict[str, Any]:
        """Generate SFX from a prompt and an optional duration in [0.5, 30] seconds.

        The server chooses the duration if omitted. It does not accept `seed`,
        `num_steps` or `cfg`, and server-side reproducibility is not guaranteed.
        Returns `waveform` (float32 [channels, samples] in [-1, 1]) and
        `sample_rate` (Hz, read from the requested 24 kHz WAV).
        """
        if not prompt or not prompt.strip():
            raise ValueError("ElevenLabs SFX requires a non-empty sound-effect prompt.")
        payload = {"text": prompt, "model_id": self.model_path}
        if duration_sec is not None:
            duration_sec = float(duration_sec)
            if not 0.5 <= duration_sec <= 30:
                raise ValueError("ElevenLabs SFX duration_sec must be in [0.5, 30].")
            payload["duration_seconds"] = duration_sec

        params = {"output_format": "wav_24000"}
        request = {"payload": payload, **params}
        cache_key = cloud_api.request_hash(request)
        start = time.monotonic()
        audio_bytes = self._cache.get(cache_key, ext="wav")
        cached = audio_bytes is not None
        if audio_bytes is None:
            audio_bytes = self.client.request(
                "POST", "/v1/sound-generation", json_body=payload,
                params=params, expect_json=False,
            )
        try:
            result = decode_wav_bytes(audio_bytes)
        except ValueError as exc:
            raise cloud_api.CloudAPIError("ElevenLabs SFX returned invalid WAV audio.") from exc
        if not cached:
            self._cache.put(cache_key, audio_bytes, request, ext="wav")

        self.last_call_info = {
            "provider": self.PROVIDER,
            "model": self.model_path,
            "cached": cached,
            "cache_key": cache_key,
            "elapsed_sec": round(time.monotonic() - start, 2),
            "bytes": len(audio_bytes),
        }
        if self.verbose:
            print(f"[elevenlabs_sfx] {self.last_call_info}")
        return result
