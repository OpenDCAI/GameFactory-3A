"""
Offline contract tests for the Audio cloud backends.

No network, API key, GPU or model weights are used. Run from the repo root:
    python test/test_api_audio.py
"""
from __future__ import annotations

import base64
import inspect
import io
import json
import os
import sys
import tempfile
import unittest
import uuid
import wave
from pathlib import Path
from unittest import mock

import numpy as np
import requests

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from models.common import cloud_api  # noqa: E402
from models.gen_audio import ElevenLabsSFXModel, ElevenMusicModel, SeedAudio15Model  # noqa: E402
from models.gen_audio.seed_audio_model import (  # noqa: E402
    API_ENDPOINT,
    CREATE_PATH,
    DEFAULT_API_BASE,
    SeedAudioModel,
)
from models.gen_audio.seed_audio_utils import SeedAudioAPIClient  # noqa: E402


def make_wav(sample_rate: int = 24_000, duration: float = 0.25) -> bytes:
    samples = max(1, int(sample_rate * duration))
    t = np.arange(samples, dtype=np.float32) / sample_rate
    pcm = (0.2 * np.sin(2 * np.pi * 220 * t) * 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm.tobytes())
    return buffer.getvalue()


class FakeClient:
    def __init__(self, response: dict, artifact: bytes | None = None):
        self.response = response
        self.artifact = artifact
        self.calls: list[tuple[str, str, dict]] = []
        self.downloads: list[str] = []
        self.closed = False

    def request(self, method: str, path: str, **kwargs):
        self.calls.append((method, path, kwargs))
        return self.response

    def download(self, url: str, **kwargs):
        self.downloads.append(url)
        if self.artifact is None:
            raise AssertionError("download was not scripted")
        return self.artifact

    def close(self):
        self.closed = True


def make_model(mode: str = "dialogue", response: dict | None = None, **kwargs):
    audio = make_wav()
    response = response or {
        "status": 200,
        "body": {"audio": base64.b64encode(audio).decode("ascii"), "duration": 0.25},
    }
    model = SeedAudioModel(mode=mode, api_key="test-key", **kwargs)
    model._client = FakeClient(response, artifact=audio)
    return model


class TestConstruction(unittest.TestCase):
    def test_shared_client_contract_stays_provider_neutral(self):
        client = cloud_api.CloudAPIClient("https://api.example", "secret")
        self.assertEqual(client.auth_header, "Authorization")
        self.assertEqual(client.auth_template, "Bearer {key}")
        self.assertNotIn(
            "headers",
            inspect.signature(cloud_api.CloudAPIClient.request).parameters,
        )

    def test_china_api_endpoint_is_the_default(self):
        self.assertEqual(DEFAULT_API_BASE, "https://openspeech.bytedance.com")
        self.assertEqual(
            API_ENDPOINT,
            "https://openspeech.bytedance.com/api/v3/tts/create",
        )

    def test_constructs_without_key_and_accepts_cpu(self):
        saved = os.environ.pop("SEED_AUDIO_API_KEY", None)
        try:
            model = SeedAudioModel(device="cpu")
            self.assertEqual(model.device, "cpu")
            self.assertIsNone(model._client)
        finally:
            if saved is not None:
                os.environ["SEED_AUDIO_API_KEY"] = saved

    def test_missing_key_is_actionable(self):
        saved = os.environ.pop("SEED_AUDIO_API_KEY", None)
        try:
            with self.assertRaises(cloud_api.CloudAPIAuthError) as ctx:
                SeedAudioModel().infer(text="发现目标")
            self.assertIn("SEED_AUDIO_API_KEY", str(ctx.exception))
            self.assertIn("http", str(ctx.exception))
        finally:
            if saved is not None:
                os.environ["SEED_AUDIO_API_KEY"] = saved

    def test_custom_api_key_header(self):
        client = SeedAudioModel(api_key="secret").client
        self.assertIsInstance(client, SeedAudioAPIClient)
        self.assertEqual(client.auth_header, "X-Api-Key")
        self.assertEqual(client.auth_template, "{key}")

    def test_seed_audio_client_owns_request_headers(self):
        captured_headers = []

        class Response:
            ok = True
            status_code = 200
            headers = {}

            @staticmethod
            def json():
                return {"code": 0}

        class Session:
            def __init__(self):
                self.headers = {}

            def request(self, method, url, **kwargs):
                captured_headers.append(dict(self.headers))
                return Response()

            def close(self):
                pass

        class Requests:
            class ConnectionError(Exception):
                pass

            class Timeout(Exception):
                pass

            @staticmethod
            def Session():
                return Session()

        with mock.patch.object(cloud_api, "_requests", return_value=Requests):
            client = SeedAudioAPIClient(
                "https://api.example", "secret", max_retries=0
            )
            client.request("POST", "/create", json_body={"model": "seed-audio-1.0"})
            client.request("POST", "/create", json_body={"model": "seed-audio-1.0"})

        first_id = captured_headers[0]["X-Api-Request-Id"]
        second_id = captured_headers[1]["X-Api-Request-Id"]
        uuid.UUID(first_id)
        uuid.UUID(second_id)
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(captured_headers[0]["X-Api-Key"], "secret")

    def test_unload_is_idempotent(self):
        model = make_model()
        client = model._client
        model.unload()
        model.unload()
        self.assertTrue(client.closed)
        self.assertIsNone(model._client)


class TestInference(unittest.TestCase):
    def test_dialogue_request_and_nested_response(self):
        model = make_model(mode="dialogue", speaker_id="speaker-resource-1")
        result = model.infer(
            text="发现目标",
            language="Chinese",
            instruct="Speak urgently.",
            speaker_id="Vivian",  # Qwen id must not replace the configured resource.
        )
        self.assertEqual(result["waveform"].shape[0], 1)
        self.assertEqual(result["sample_rate"], 24_000)
        method, path, kwargs = model._client.calls[0]
        self.assertEqual((method, path), ("POST", CREATE_PATH))
        payload = kwargs["json_body"]
        self.assertEqual(payload["model"], "seed-audio-1.0")
        self.assertIn("发现目标", payload["text_prompt"])
        self.assertIn("Speak urgently", payload["text_prompt"])
        self.assertEqual(payload["references"], [{"speaker": "speaker-resource-1"}])
        self.assertEqual(payload["audio_config"]["format"], "wav")

    def test_sound_effect_request(self):
        model = make_model(mode="sound_effect")
        model.infer(prompt="a close thunder crack", duration_sec=3.5, seed=9,
                    num_steps=4, cfg=4.5)
        payload = model._client.calls[0][2]["json_body"]
        self.assertIn("a close thunder crack", payload["text_prompt"])
        self.assertIn("3.5 seconds", payload["text_prompt"])
        self.assertNotIn("seed", payload)
        self.assertNotIn("num_steps", payload)
        self.assertNotIn("cfg", payload)

    def test_reference_audio_is_encoded_instead_of_speaker(self):
        model = make_model(mode="dialogue", speaker_id="configured-speaker")
        reference = np.zeros((1, 800), dtype=np.float32)
        model.infer(text="Hold position", reference_audio=(reference, 16_000),
                    reference_text="Reference line")
        reference_payload = model._client.calls[0][2]["json_body"]["references"][0]
        self.assertIn("audio_data", reference_payload)
        self.assertNotIn("speaker", reference_payload)
        self.assertNotIn("text", reference_payload)
        self.assertIn("@Audio1", model._client.calls[0][2]["json_body"]["text_prompt"])
        self.assertTrue(base64.b64decode(reference_payload["audio_data"]).startswith(b"RIFF"))

    def test_top_level_url_response_is_downloaded(self):
        response = {"code": 0, "url": "https://cdn.example/clip.wav"}
        model = make_model(mode="sound_effect", response=response)
        result = model.infer(prompt="one rifle shot")
        self.assertEqual(model._client.downloads, ["https://cdn.example/clip.wav"])
        self.assertGreater(result["waveform"].shape[-1], 0)

    def test_cache_hit_sends_zero_requests(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            first = make_model(mode="dialogue", cache_dir=cache_dir)
            first_result = first.infer(text="Cached line")
            self.assertEqual(len(first._client.calls), 1)

            second = make_model(mode="dialogue", cache_dir=cache_dir)
            second_result = second.infer(text="Cached line")
            self.assertEqual(second._client.calls, [])
            self.assertTrue(second.last_call_info["cached"])
            np.testing.assert_allclose(
                first_result["waveform"], second_result["waveform"], atol=1e-6
            )


class TestElevenLabsSFX(unittest.TestCase):
    def test_cli_requests_v3_and_writes_resampled_pcm16_wav(self):
        from pipeline.assets_gen.gen_audio import run

        with tempfile.TemporaryDirectory() as output_dir:
            argv = [
                str(run.__file__), "--audio-type", "sound_effect",
                "--sound-effect-backend", "elevenlabs_sfx", "--device", "cpu",
                "--prompt", "a wooden latch clicking shut", "--duration-sec", "0.5",
                "--sample-rate", "48000", "--out-dir", output_dir, "--task-id", "latch",
                "--cache-dir", str(Path(output_dir) / "cache"),
            ]
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}),
                mock.patch.object(requests.Session, "request", autospec=True) as send,
            ):
                send.return_value = mock.Mock(ok=True, content=make_wav(duration=0.5))
                run.main()

            send.assert_called_once()
            session, method, url = send.call_args.args
            self.assertEqual(session.headers["xi-api-key"], "test-key")
            self.assertEqual(method, "POST")
            self.assertEqual(url, "https://api.elevenlabs.io/v1/sound-generation")
            self.assertEqual(send.call_args.kwargs["params"], {"output_format": "wav_24000"})
            self.assertEqual(send.call_args.kwargs["json"], {
                "text": "a wooden latch clicking shut",
                "model_id": "eleven_text_to_sound_v3",
                "duration_seconds": 0.5,
            })
            with wave.open(str(Path(output_dir) / "latch.wav"), "rb") as wav_file:
                self.assertEqual(wav_file.getframerate(), 48_000)
                self.assertEqual(wav_file.getsampwidth(), 2)
                self.assertEqual(wav_file.getnframes(), 24_000)
                self.assertTrue(np.any(np.frombuffer(wav_file.readframes(24_000), dtype="<i2")))

    def test_cache_hit_without_credentials_or_network(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            first = ElevenLabsSFXModel(cache_dir=cache_dir)
            with (
                mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}),
                mock.patch.object(requests.Session, "request") as send,
            ):
                send.return_value = mock.Mock(ok=True, content=make_wav())
                result = first.infer("a latch clicking shut")
                self.assertNotIn("duration_seconds", send.call_args.kwargs["json"])

            second = ElevenLabsSFXModel(cache_dir=cache_dir)
            with (
                mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": ""}),
                mock.patch.object(requests.Session, "request") as send,
            ):
                cached = second.infer("a latch clicking shut", seed=9, num_steps=8, cfg=5.0)
                send.assert_not_called()
            self.assertIsNone(second._client)
            self.assertTrue(second.last_call_info["cached"])
            self.assertEqual(cached["sample_rate"], 24_000)
            np.testing.assert_array_equal(result["waveform"], cached["waveform"])

    def test_duration_range(self):
        model = ElevenLabsSFXModel()
        model._client = mock.Mock()
        model._client.request.return_value = make_wav()
        for duration in (0, 0.49, 30.01):
            with self.subTest(duration=duration), self.assertRaisesRegex(ValueError, "duration_sec"):
                model.infer("wind in the trees", duration_sec=duration)
        model._client.request.assert_not_called()
        model.infer("wind in the trees", duration_sec=30)
        self.assertEqual(model._client.request.call_args.kwargs["json_body"]["duration_seconds"], 30)

    def test_invalid_wav_is_not_cached(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            model = ElevenLabsSFXModel(cache_dir=cache_dir)
            model._client = mock.Mock()
            model._client.request.return_value = b"not a WAV"
            with self.assertRaisesRegex(cloud_api.CloudAPIError, "invalid WAV"):
                model.infer("wind in the trees")
            self.assertEqual(list(Path(cache_dir).iterdir()), [])

    def test_generation_is_not_retried_on_timeout_or_server_error(self):
        unavailable = mock.Mock(ok=False, status_code=503, headers={})
        unavailable.json.return_value = {"detail": {"message": "Service unavailable"}}
        with mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}):
            for failure in (requests.ReadTimeout("read timed out"), unavailable):
                with (
                    self.subTest(failure=failure),
                    mock.patch.object(requests.Session, "request", side_effect=[failure]) as send,
                    self.assertRaises(cloud_api.CloudAPIServerError),
                ):
                    ElevenLabsSFXModel().infer("wind in the trees")
                send.assert_called_once()


class TestNewAudioBackends(unittest.TestCase):
    def offline_session(self, side_effect):
        return mock.patch.object(requests.Session, "request", autospec=True, side_effect=side_effect)

    def test_seed_audio_15_cli_downloads_and_caches_actual_wav(self):
        from pipeline.assets_gen.gen_audio import run

        url = "https://storage.example/line.wav?signature=signed"
        generated = mock.Mock(ok=True)
        generated.json.return_value = {
            "id": "cg-example",
            "model": "doubao-seed-audio-1-5-261128",
            "content": {"audios": [{"url": url}]},
            "output_format": "wav",
            "usage": {"duration_ms": 400, "final_duration_ms": 250},
        }
        artifact = make_wav()
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"
            args = [
                str(run.__file__), "--audio-type", "dialogue", "--dialogue-backend", "seed_audio_15",
                "--text", "快离开这里，我来断后！", "--language", "Chinese", "--emotion", "urgent",
                "--delivery", "Keep your voice low.", "--device", "cpu", "--task-id", "line",
                "--cache-dir", str(cache), "--out-dir", tmp,
            ]
            with (
                mock.patch.object(sys, "argv", args),
                mock.patch.dict(os.environ, {"ARK_API_KEY": "test-key", "ARK_API_BASE": ""}),
                self.offline_session([generated, mock.Mock(ok=True, content=artifact)]) as send,
            ):
                run.main()
            post, get = send.call_args_list
            session, method, endpoint = post.args
            self.assertEqual((method, endpoint), (
                "POST", "https://ark.cn-beijing.volces.com/api/v3/contents/generations",
            ))
            self.assertEqual(session.headers["Authorization"], "Bearer test-key")
            body = post.kwargs["json"]
            self.assertEqual(set(body), {"model", "content", "output_format", "audio_config"})
            self.assertEqual(body["model"], "doubao-seed-audio-1-5-261128")
            self.assertEqual(body["output_format"], "wav")
            self.assertEqual(body["audio_config"], {"sample_rate": 24_000})
            self.assertEqual(body["content"][0]["type"], "text")
            for part in ("快离开这里，我来断后！", "Chinese", "urgent", "Keep your voice low."):
                self.assertIn(part, body["content"][0]["text"])
            self.assertNotIn("Vivian", body["content"][0]["text"])
            self.assertEqual(get.args[1:], ("GET", url))
            self.assertNotIn("Authorization", get.args[0].headers)
            with wave.open(str(Path(tmp) / "line.wav"), "rb") as output:
                self.assertEqual((output.getframerate(), output.getnframes()), (24_000, 6000))
            metadata = next(cache.glob("seed_audio_15/*.meta.json")).read_text()
            billing = json.loads(metadata)
            self.assertEqual((billing["duration_ms"], billing["final_duration_ms"]), (400, 250))
            self.assertEqual(billing["duration_sec"], 0.25)
            self.assertNotIn("signature", metadata)
            with (
                mock.patch.dict(os.environ, {"ARK_API_KEY": "", "ARK_API_BASE": ""}),
                self.offline_session(AssertionError("Unexpected network call")) as send,
            ):
                model = SeedAudio15Model(cache_dir=str(cache))
                model.infer("快离开这里，我来断后！", language="Chinese",
                            instruct="Speak with a urgent emotion. Keep your voice low.")
                self.assertTrue(model.last_call_info["cached"])
                send.assert_not_called()

    def test_seed_audio_15_download_error_does_not_resubmit(self):
        generated = mock.Mock(ok=True)
        generated.json.return_value = {
            "id": "cg-example", "content": {"audios": [{"url": "https://storage.example/expired"}]},
        }
        expired = mock.Mock(ok=False, status_code=403)
        expired.json.return_value = {"message": "expired"}
        with (
            mock.patch.dict(os.environ, {"ARK_API_KEY": "test-key"}),
            self.offline_session([generated, expired]) as send,
            self.assertRaisesRegex(cloud_api.CloudAPIError, "cg-example.*HTTP 403"),
        ):
            SeedAudio15Model().infer("Stay here.")
        self.assertEqual([call.args[1] for call in send.call_args_list], ["POST", "GET"])

    def test_eleven_music_cli_and_bgm_batch_use_the_same_cache(self):
        from pipeline.assets_gen.gen_audio import run

        prompt = "Light instrumental strings and woodwinds for a village at dawn."
        sample_rate = 24_000
        stereo = np.tile(np.array([2000, -1000], dtype="<i2"), (sample_rate * 30, 1))
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"
            common_args = [
                str(run.__file__), "--bgm-backend", "eleven_music", "--device", "cpu",
                "--cache-dir", str(cache), "--out-dir", tmp,
            ]
            with (
                mock.patch.object(sys, "argv", common_args + [
                    "--audio-type", "bgm", "--prompt", prompt, "--duration-sec", "30", "--task-id", "score",
                ]),
                mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}),
                self.offline_session([mock.Mock(ok=True, content=stereo.tobytes())]) as send,
            ):
                run.main()
            send.assert_called_once()
            session, method, url = send.call_args.args
            self.assertEqual((method, url), ("POST", "https://api.elevenlabs.io/v1/music"))
            self.assertEqual(session.headers["xi-api-key"], "test-key")
            self.assertEqual(send.call_args.kwargs["params"], {"output_format": "pcm_24000"})
            self.assertEqual(send.call_args.kwargs["json"], {
                "prompt": prompt, "model_id": "music_v2_5", "music_length_ms": 30_000,
                "force_instrumental": True,
            })
            score = Path(tmp) / "score.wav"
            with wave.open(str(score), "rb") as output:
                self.assertEqual((output.getnchannels(), output.getsampwidth()), (2, 2))
                self.assertEqual((output.getframerate(), output.getnframes()), (sample_rate, 720_000))
                np.testing.assert_array_equal(np.frombuffer(output.readframes(1), dtype="<i2"), stereo[0])
            tasks = Path(tmp) / "tasks.jsonl"
            tasks.write_text("\n".join(map(json.dumps, [
                {"audio_type": "dialogue", "task_id": "skip", "text": "Do not render"},
                {"audio_type": "bgm", "task_id": "replayed", "prompt": prompt, "duration_sec": 30},
            ])))
            with (
                mock.patch.object(sys, "argv", common_args + ["--only-audio-type", "bgm", "--tasks", str(tasks)]),
                mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": ""}),
                self.offline_session(AssertionError("Unexpected network call")) as send,
            ):
                run.main()
                send.assert_not_called()
            self.assertEqual(score.read_bytes(), (Path(tmp) / "replayed.wav").read_bytes())
            self.assertFalse((Path(tmp) / "skip.wav").exists())

    def test_eleven_music_mono_pcm_validation(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            model = ElevenMusicModel(cache_dir=cache_dir)
            model._client = mock.Mock()
            model._client.request.return_value = b"bad"
            for duration in (None, 2.999, 600.001):
                with self.subTest(duration=duration), self.assertRaisesRegex(ValueError, "duration_sec"):
                    model.infer("Music", duration_sec=duration)
            model._client.request.assert_not_called()
            with self.assertRaisesRegex(cloud_api.CloudAPIError, "invalid 16-bit PCM"):
                model.infer("Music", duration_sec=3)
            model._client.request.return_value = b"\x00\x40" * 24_000
            with self.assertRaisesRegex(cloud_api.CloudAPIError, "unexpected frame count"):
                model.infer("Music", duration_sec=3)
            self.assertEqual(list(Path(cache_dir).iterdir()), [])
            model._client.request.return_value = b"\x00\x40" * (24_000 * 3)
            result = model.infer("Music", duration_sec=3)
            self.assertEqual(result["waveform"].shape, (1, 72_000))
            self.assertEqual(result["waveform"][0, 0], 0.5)

    def test_new_backends_do_not_retry_a_generation_post(self):
        unavailable = mock.Mock(ok=False, status_code=503, headers={})
        unavailable.json.return_value = {"error": {"message": "Service unavailable"}}
        for model, args in ((SeedAudio15Model(), ("Stay here.",)), (ElevenMusicModel(), ("Music", 30))):
            for failure in (requests.ReadTimeout("read timed out"), unavailable):
                with (
                    self.subTest(model=type(model).__name__, failure=failure),
                    mock.patch.dict(os.environ, {"ARK_API_KEY": "test-key", "ELEVENLABS_API_KEY": "test-key"}),
                    self.offline_session([failure]) as send,
                    self.assertRaises(cloud_api.CloudAPIServerError),
                ):
                    model.infer(*args)
                send.assert_called_once()


class TestOperatorIntegration(unittest.TestCase):
    def test_one_seed_model_per_audio_slot(self):
        from operators.gen_audio.operator import GenAudioOperator

        dialogue = make_model(mode="dialogue")
        sound_effect = make_model(mode="sound_effect")
        with tempfile.TemporaryDirectory() as output_dir:
            operator = GenAudioOperator(
                dialogue_model=dialogue,
                sound_effect_model=sound_effect,
                output_dir=output_dir,
            )
            dialogue_result = operator.run({
                "task_id": "spotted", "audio_type": "dialogue", "text": "发现目标",
            })
            sfx_result = operator.run({
                "task_id": "rifle", "audio_type": "sound_effect",
                "prompt": "one futuristic rifle shot",
            })
            self.assertTrue(Path(dialogue_result["audio_path"]).is_file())
            self.assertTrue(Path(sfx_result["audio_path"]).is_file())
            self.assertEqual(len(dialogue._client.calls), 1)
            self.assertEqual(len(sound_effect._client.calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
