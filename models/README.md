# models/

Thin wrappers around individual generation models. **One file per model.**

Each wrapper should expose a uniform interface (e.g., `load()`, `infer()`,
`unload()`) so operators can swap backends without knowing implementation details.

Two contracts apply, both in `agent_skills/develop_harness/`:
`model_require.md` for local-weight models, plus `api_model_require.md` (R9) when
the model is a closed-source cloud API. Shared cloud plumbing (HTTP retry, error
classification, response cache, submit → poll → download) lives in
`models/common/cloud_api.py` — do not re-implement it per provider.

## Implemented wrappers

| Slot | Class | File | Kind | Needs |
|------|-------|------|------|-------|
| `gen_3d_object` | `Trellis2Model` | `gen_3d_object/trellis_2_model.py` | local weights | GPU + the o-voxel extension |
| `gen_3d_object` | `TripoModel` | `gen_3d_object/tripo_model.py` | cloud API | `$TRIPO_API_KEY` + `scripts/asset_env_setup/3d_object/cloud_api_install.sh` |
| `gen_3d_object` | [`RodinModel`](#rodin-image-to-glb) | `gen_3d_object/rodin_model.py` | cloud API | `$RODIN_API_KEY` + `scripts/asset_env_setup/3d_object/cloud_api_install.sh` |
| `gen_3d_object` | `MeshyModel` | `gen_3d_object/meshy_model.py` | cloud API | `$MESHY_API_KEY` + `scripts/asset_env_setup/3d_object/cloud_api_install.sh` |
| `gen_3d_scene` | `WorldMirrorModel` | `gen_3d_scene/world_mirror_model.py` | local weights | GPU |
| `gen_3d_scene` | `WorldPlayModel` | `gen_3d_scene/world_play_model.py` | local weights | GPU + a checkout of HY-WorldPlay |
| `gen_cg_video` | `SeedanceModel` | `gen_cg_video/seedance_model.py` | cloud API | `$ARK_API_KEY` + `scripts/asset_env_setup/cg_video/cloud_api_install.sh` |
| `gen_cg_video` | `HappyWanModel` | `gen_cg_video/happywan_model.py` | cloud API | `$DASHSCOPE_API_KEY`, `$HAPPYWAN_WORKSPACE_ID` and `$HAPPYWAN_REGION` |
| `gen_cg_video` | `MiniMaxH3Model` | `gen_cg_video/minimax_h3_model.py` | cloud API + local pruned INT8 | `$MINIMAX_API_KEY` or `scripts/asset_env_setup/cg_video/minimax_h3_install.sh` |
| `gen_cg_video` | `LooplingModel` | `gen_cg_video/loopling_model.py` | cloud API | `$LOOPLING_API_KEY` + `scripts/asset_env_setup/cg_video/cloud_api_install.sh` |
| `gen_cg_video` | `HaryAIModel` | `gen_cg_video/haryai_model.py` | cloud API | `$HARYAI_API_KEY` + `scripts/asset_env_setup/cg_video/cloud_api_install.sh` |
| `gen_cg_video` | `AtlasCloudModel` | `gen_cg_video/atlascloud_model.py` | cloud API | `$ATLASCLOUD_API_KEY` + `scripts/asset_env_setup/cg_video/cloud_api_install.sh` |
| `gen_cg_video` | `MartLLMModel` | `gen_cg_video/martllm_model.py` | cloud API | `$MARTLLM_API_KEY` + `scripts/asset_env_setup/cg_video/cloud_api_install.sh` |
| `gen_cg_video` | `AIAPINetworkModel` | `gen_cg_video/aiapi_network_model.py` | cloud API | `$AI_API_KEY` + `scripts/asset_env_setup/cg_video/cloud_api_install.sh` |
| `gen_image` | `QwenEditModel` | `gen_image/qwen_edit_model.py` | local weights | GPU |
| `gen_image` | `SeedreamModel` | `gen_image/seedream_model.py` | cloud API | `$ARK_API_KEY` + `scripts/asset_env_setup/image/cloud_api_install.sh` |
| `gen_image` | `SDXLTurboModel` | `gen_image/sdxl_turbo.py` | local weights | GPU; concept art only, not game output |
| `gen_audio` | `SeedAudioModel` | `gen_audio/seed_audio_model.py` | cloud API | `$SEED_AUDIO_API_KEY` + `scripts/asset_env_setup/audio/cloud_api_install.sh`; one class serves both dialogue and SFX slots |
| `gen_audio` | `SeedAudio15Model` | `gen_audio/seed_audio_15_model.py` | cloud API | `$ARK_API_KEY`; single-line dialogue |
| `gen_audio` | `ElevenMusicModel` | `gen_audio/eleven_music_model.py` | cloud API | `$ELEVENLABS_API_KEY`; instrumental BGM v2.5 |
| `gen_audio` | `ElevenLabsSFXModel` | `gen_audio/elevenlabs_sfx_model.py` | cloud API | `$ELEVENLABS_API_KEY`; sound effects v3 |
| `gen_audio` | `Qwen3TTSModel` | `gen_audio/qwen3_tts_model.py` | local weights | `pip install -U qwen-tts`; CustomVoice / VoiceDesign / voice clone |
| `gen_audio` | `WooshDFlowModel` | `gen_audio/woosh_model.py` | local weights | Woosh-DFlow, Woosh-AE, TextConditionerA checkpoints; weights are CC-BY-NC |
| `gen_motion` | `PuppeteerModel` | `gen_motion/puppeteer_model.py` | external source + local weights | CUDA rigging runtime |
| `gen_motion` | `MoMaskModel` | `gen_motion/momask_model.py` | external source + local weights | CPU or CUDA generation runtime |
| `tools/image_matting` | `RMBGModel`, `DepthAnythingModel` | `tools/image_matting/{rmbg_model.py,depth_anything_model.py}` | local weights | — |
| `tools/segmentation` | `SkySegmentationModel` | `tools/segmentation/sky.py` | local weights | `onnxruntime` (CPU is fine) |

`PuppeteerModel` and `MoMaskModel` run their fixed upstream repositories in
isolated subprocesses. This avoids namespace collisions and releases GPU memory
between the rigging and motion-generation stages. Their repositories, weights,
caches and test assets are external runtime data; only these wrappers and the
reproducible setup scripts belong in Git.

All `gen_3d_object` backends expose the same
`infer_and_save(image, output_path, seed, decimation_target, texture_size)`, so
`Gen3DObjectOperator` swaps between them without changing (R6). Pick one with
`python pipeline/assets_gen/gen_3d_object/run.py --backend {trellis2,tripo,meshy,hy3d,hi3d,rodin}`.

| | Tripo | Meshy |
|---|---|---|
| free tier | 2000 credits on sign-up | 100 credits / month |
| formats | GLB (conversion endpoint not wired) | GLB, FBX, OBJ, USDZ, STL |
| text-to-3D | one task | preview + refine (two billed tasks) |
| low poly | `smart_low_poly`, P-series models | `model_type="lowpoly"` |
| face budget | `face_limit` | `target_polycount`, 100-300 000 |

The two `gen_3d_scene` wrappers chain rather than substitute for each other.
`WorldPlayModel` flies a camera through a reference image to produce frames and
`WorldMirrorModel` reconstructs geometry from frames, so `Gen3DSceneOperator`
takes them in separate slots. Only the geometry slot is required — a task that
already has footage, or that is content with what a single view can see, needs
no world model at all. `world_mirror_utils/` holds the vendored HunyuanWorldMirror
source that backs the geometry wrapper; see its README for what was changed.

`SkySegmentationModel` is a third, smaller piece of the same chain. Depth heads
cannot express "infinitely far", so they place sky at a finite depth that no
threshold separates from real surface, and it gets meshed into a curtain over
the scene. Only segmentation finds it.

## Rodin image to GLB

Use [Rodin Gen-2.5](https://docs.hyper3d.ai/en/api-specification/rodin-gen2-5)
to turn one reference image per task into a textured GLB without local weights.
TRELLIS.2 remains the default. Check the integration offline first.

```sh
bash scripts/asset_env_setup/3d_object/cloud_api_install.sh
python test/harness/smoke.py --kind 3d_object --backend rodin
python test/test_rodin.py
```

Only select Rodin after approval to upload the image to Hyper3D. For a batch,
review all selected images and agree on the estimated cost before running it.
Keep credentials in the process environment, outside chat, JSONL and source control.

- For personal use, set `RODIN_API_KEY` privately using the
  [API dashboard](https://hyper3d.ai/workspace/api-dashboard). Generation may
  spend credits. Once approved, run the example below.
- For evaluation, explicitly set `RODIN_API_KEY=vibecoding` for that invocation
  and change the approval to `--confirm-rodin-upload trial`. The
  [public test key](https://github.com/DeemosTech/rodin3d-skills/blob/main/skills/rodin3d-skill/SKILL.md#free-test-key)
  is shared and has usage and rate limits. Use only non-sensitive images.
  Keep raw task IDs and private checkpoints out of logs and shared artifacts.
  Trial runs expose a local reference in place of the provider UUID.
  Availability can change. Check usage rights before publishing assets.
- On a cache miss, a missing or blank key fails locally per R9.7. Approval must
  match the configured key. No failure switches modes. If the trial is limited,
  check for an existing task before choosing a personal key and approving a retry.

```sh
python pipeline/assets_gen/gen_3d_object/run.py --backend rodin \
    --image reference.png --task-id crate --out-dir ./generated \
    --cache-dir .tmp/rodin-cache --confirm-rodin-upload personal
```

This writes `generated/crate.glb`. The default tier is `Gen-2.5-Low`.
Use `--ckpt Gen-2.5-Extreme-Low` for simpler assets. Both accept seeds from 0
to 65535 and an optional `--decimation-target` from 500 to 1000000 faces.
Use `--rodin-texture-size` for one image or `texture_size` in JSONL to request
512, 1024 or 2048 pixels. Omit the field for the provider default. This backend
does not enable HighPack. Text-only input and `--low-poly` are unsupported.
The operator preserves the GLB by default because UV seams can make a valid
base look like an isolated floor. Set `strip_ground_plate: true` in a task
only if you want heuristic cleanup. Inspect the result afterward.

For a batch, select a reviewed JSONL with `--tasks`. The runner checks image
decoding, local GLB headers and generation parameters before the first upload.
The count is an upper bound because cache hits skip generation. This check
cannot predict cloud failures or validate the results of procedural tasks.

Use a private cache per project. Keep the same cache for retries. Completed
trial and personal results are separate. When offline without a key, select
the source explicitly if both results exist. An older unscoped result is
marked unknown. A different cache directory starts fresh and can cost credits.

Generation is submitted once. Allow more than five seconds for the initial
poll and enough time for the entire task. Timeout does not cancel server work.
After every job is confirmed done, rerunning with the same key and cache
can resume an interrupted download. Earlier interruptions require checking
the task privately before removing the pending record to authorize a new
submission. Subscription keys and signed URLs are never saved. Without a
cache, a rerun can submit a new billable task.

## Sub-modules

| Directory        | Purpose                              | Candidate models |
|------------------|--------------------------------------|------------------|
| `gen_3d_object/` | Single 3D asset generation           | TRELLIS.2, Hunyuan3D-2.1, TripoSG, Step1X-3D, Direct3D-S2, Craftsman3D, Michelangelo, Meshy, Tripo, Rodin, CSM, Luma Genie |
| `gen_3d_scene/`  | Whole-scene / world generation       | Hunyuan-WorldPlay2, FlashWorld, FantasyWorld |
| `gen_motion/`    | Motion generation and rigging models | Puppeteer and MoMask implemented; MDM, MLD, T2M-GPT, MotionGPT are candidates |
| `gen_cg_video/`  | Cinematic / CG video generation      | LTX-2.3, HunyuanVideo, Wan, Mochi, CogVideoX, Open-Sora, Seedance 2, Kling 3, Veo 3, Sora 2, Runway Gen-4, Hailuo, Vidu |
| `gen_audio/`     | Dialogue, game sound effects, and background music | Seed Audio 1.0/1.5, Qwen3-TTS, Woosh-DFlow, ElevenLabs SFX v3, and Eleven Music v2.5 implemented; other speech and SFX backends are candidates |
| `reasoning/`     | LLMs / VLMs used by the pipeline     | Claude, GPT-5.5, GLM, Kimi, DeepSeek, Gemini, Qwen, Grok, Llama, Mistral |
| `tools/`         | Utility models (depth, RMBG, seg.)   | Depth-Anything, RMBG, SAM, etc.       |
| `unified_model/` | Composite / multimodal pipelines     | e.g., end-to-end asset+motion models  |
