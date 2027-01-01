# CG-video generation and QA Skill

Use this Skill for **text-to-video, first-frame-to-video, first/last-frame
transitions, and reference-image-conditioned CG-video generation**. Generate
video only after the game plan defines its narrative purpose, visual style,
shot, duration, and acceptance criteria.

## Chain, boundaries, and artifacts

```text
Game plan → game-cg-director → cg_tasks.jsonl
→ GenCGVideoOperator → VideoGenerationInput → video backend
→ MP4 bytes → video.mp4 + meta.json
```

| Layer | Location | Responsibility |
|---|---|---|
| Model | `<REPO_PATH>/models/gen_cg_video/` | Model-native inference, cloud transport, and lifecycle |
| Operator | `<REPO_PATH>/operators/gen_cg_video/` | Task fields, local image loading, artifact paths, and metadata |
| Pipeline | `<REPO_PATH>/pipeline/assets_gen/gen_cg_video/` | Backend selection, CLI, JSONL batches, and summaries |
| Harness | `<REPO_PATH>/test/harness/` | CPU-only, network-free chain validation |
| Director sub-Skill | `<REPO_PATH>/agent_skills/asset_qa/cg_video/game-cg-director/` | Model-specific storyboard prompts and validated task rows |

Paths in this Skill are written from the repository root. Resolve every
`<REPO_PATH>/...` from there, and run every `bash` and `python` command below
with `<REPO_PATH>/` as the working directory.

Standard artifact layout:

```text
test_data/outputs/<game_id>/<run_id>/assets/cg_video/<task_id>/
├── video.mp4
└── meta.json
```

A game that plays a clip through the Browser Serving gateway loads it by task
identity at play time, and that request serves a stored artifact rather than
creating one. Generate every clip named in the game plan during production, and
run the play-time gateway with `A3GAME_BROWSER_CG_VIDEO_PREBUILT_ONLY=1`, so a
clip that was never generated is reported as failed instead of being generated
inside a page load. Where the served bytes have to stay fixed, pin the producing
`run_id`: an unpinned lookup answers with the newest matching artifact.

Do not pass local image paths into a model directly. The task/JSONL uses local
paths; the operator resolves them and converts images to `PIL.Image.Image`.
Python callers with images already in memory may pass image objects, but never
provide both an image object and its corresponding path field.

## Directing sub-Skill and Harness handoff

Use `<REPO_PATH>/agent_skills/asset_qa/cg_video/game-cg-director/SKILL.md` when
the approved game plan defines the purpose of a CG clip but does not yet provide
a model-ready prompt. It is a child capability of this Skill, not an alternative
generation backend. The child creates and validates one directing envelope per
output clip and never invokes a model.

Read it and the files it selects, then validate every envelope it hands back
before that row is used — a non-zero exit is blocking:

```bash
python3 <REPO_PATH>/agent_skills/asset_qa/cg_video/game-cg-director/scripts/validate_output.py <envelope.json>
```

Validation is the only check between a prompt and a paid generation. The
pipeline and the Browser Serving gateway accept any row whose execution fields
are well-formed, so an envelope that never passed the validator reaches a
backend unchallenged.

Select the input workspace before calling the child:

```text
test_data/test_samples/<game_id>/cg_video/
├── requirement.txt
├── ref_images/                  # optional
├── ref_videos/                  # optional
├── ref_audio/                   # optional
└── cg_tasks.jsonl
```

Pass the child the selected `game_id`, one of `opening`, `cutscene`, `ultimate`,
or `promo`, the planned action and acceptance criteria, optional reference
roles and paths, model choice, duration, aspect ratio, seed, and task ID. For a
sequence requiring several independent generations, call the child once per
clip and preserve continuity anchors across the envelopes.

The child validates its directing envelope, adds the selected workspace
identity, and writes the complete object as one compact line directly to
`cg_tasks.jsonl`:

```text
game_id                                      ← selected workspace
task_id, mode, model, scene
duration_sec, aspect_ratio, prompt, meta
seed                                         ← when present
first_frame_path                             ← first-frame mode only
last_frame_path                              ← first/last-frame mode only
reference_image_paths                        ← reference mode when present
reference_video_paths, reference_audio_paths ← reference mode when present
```

The current Operator reads only its supported execution fields and safely
ignores the remaining directing metadata. Do not weaken the task row because
one backend supports fewer inputs. Preserve existing JSONL rows and replace a
matching `task_id` only for an explicit revision.

The Runner selects model and aspect ratio per process. Invoke one task at a time
when a JSONL contains mixed execution configurations:

| Envelope model | Runner selection |
|---|---|
| `h3` | `--backend minimax-h3 --minimax-runtime local --ckpt Comfy-Org/MiniMax-H3` |
| `seedance` | `--backend seedance` |
| `happywan` | `--backend happywan --ckpt happywan` |
| `happywan-prime` | `--backend happywan --ckpt happywan-prime` |

Pass the task's aspect ratio with `--ratio` for Seedance and for HappyWan text-to-video
or reference-image tasks. For local H3, translate the ratio to
an explicitly selected `--width` and `--height` supported by the installation;
do not silently ignore the envelope value. Then run the standard pipeline with
an explicit task file and run ID:

```bash
python pipeline/assets_gen/gen_cg_video/run.py \
  --tasks test_data/test_samples/<game_id>/cg_video/cg_tasks.jsonl \
  --task-id <task_id> \
  --run-id <run_id> \
  <backend-and-format-options>
```

Video and audio references may be authored where the model profile allows
them, but the current Operator does not pass them to the model. The current pipeline
produces one `video.mp4` per task; assembling several clips into one edited
master is a separate post-production step.

## Shared modes

| Mode | Required image input | Use |
|---|---|---|
| `text_to_video` | none | Create a shot from a text prompt |
| `first_frame_to_video` | `first_frame` | Animate a planned opening composition |
| `first_last_frame_to_video` | `first_frame`, `last_frame` | Create a controlled keyframe-to-keyframe transition |
| `reference_to_video` | one or more ordered `reference_images` | Preserve character/environment visual references |

Reference-image order is meaningful. State the role of each image in the prompt
when composition depends on it. A backend rejects unsupported mode/backend pairs
rather than silently routing the request to a different model.

## Backend selection

| Backend/runtime | Text | First frame | First + last | Reference images | Best fit |
|---|---:|---:|---:|---:|---|
| Seedance 2.0 cloud API | yes | yes | yes | yes | High-quality cloud generation across all shared modes |
| HappyWan and HappyWan Prime cloud API | yes | yes | yes | yes | Cloud generation through Alibaba Cloud Model Studio |
| MiniMax Hailuo 2.3 API | yes | yes | no | no | Cloud T2V and I2V only |
| MiniMax H3 local / ComfyUI | yes | yes | yes | yes | Local controlled generation with substantial hardware and storage |
| loopling cloud API | yes | by model | by model | by model | Cloud generation with video models from several providers through one key |
| HaryAI cloud API | yes | yes | yes | by model | Cloud generation with Seedance, Kling, HappyWan or Wan 3.0 through a third-party gateway |
| Atlas Cloud API | yes | yes | yes | yes | Cloud generation with Seedance, Wan, Kling and other video models through one key |
| MartLLM API | yes | yes | yes | yes | Cloud generation with Seedance, Kling, Wan, Veo and other video models through one key |
| AI API (aiapi.network) | yes | yes | no | no | Cloud T2V and I2V with Seedance, Kling, Wan, Veo and other video models through one key |

Choose the route deliberately. Cloud calls may cost credits; the local MiniMax
path needs a capable NVIDIA GPU, a compatible CUDA/PyTorch stack, large RAM/VRAM,
and approximately 40 GiB free cache space for common modes (about 60 GiB if
reference-to-video is also required).

**Prefer the cloud APIs — Seedance 2.0, then MiniMax Hailuo 2.3** — with local
MiniMax H3 as the fallback for a declined budget or an offline requirement. Video
is the most expensive asset type here and is billed per generated second, so
before the first call **pause and follow *Paid cloud backend* in
`<REPO_PATH>/agent_skills/asset_qa/README.md`**: send the purchase/API-key page
(<https://console.volcengine.com/ark> for Seedance,
<https://modelstudio.console.alibabacloud.com/> for HappyWan,
<https://platform.minimax.io/user-center/basic-information/interface-key> for
MiniMax, <https://loopling.ai/developers/keys> for loopling,
<https://haryai.com/en/dashboard> for HaryAI,
<https://console.atlascloud.ai/api-keys?utm_source=github&utm_medium=link&utm_campaign=GameFactory-3A> for Atlas Cloud,
<https://martllm.com/signup?ref=agent:gamefactory-3a&next=/dashboard/keys> for MartLLM,
<https://aiapi.network/keys> for AI API),
state the estimated cost as clips × duration × resolution including
retries, ask the user to buy access and supply `ARK_API_KEY`, `DASHSCOPE_API_KEY`,
`MINIMAX_API_KEY`, `LOOPLING_API_KEY`, `HARYAI_API_KEY`, `ATLASCLOUD_API_KEY`, `MARTLLM_API_KEY`, or `AI_API_KEY`, and wait for an explicit answer.

## Common CLI usage

Text to video:

```bash
python pipeline/assets_gen/gen_cg_video/run.py \
  --backend seedance \
  --prompt "A paper dragon flies over misty mountains." \
  --mode text_to_video \
  --duration-sec 5 \
  --task-id paper_dragon \
  --game gameA_cyberpunk_shooter \
  --run-id auto \
  --cache-dir test_data/outputs/_api_cache
```

Frame and reference modes:

```bash
# First frame
python pipeline/assets_gen/gen_cg_video/run.py \
  --backend seedance \
  --mode first_frame_to_video \
  --first-frame /absolute/path/first.png \
  --prompt "The character walks forward." \
  --duration-sec 5

# First and last frame
python pipeline/assets_gen/gen_cg_video/run.py \
  --backend seedance \
  --mode first_last_frame_to_video \
  --first-frame /absolute/path/first.png \
  --last-frame /absolute/path/last.png \
  --prompt "Transition naturally between the two frames." \
  --duration-sec 5

# Ordered references; repeat the flag
python pipeline/assets_gen/gen_cg_video/run.py \
  --backend seedance \
  --mode reference_to_video \
  --reference-image /absolute/path/character.png \
  --reference-image /absolute/path/environment.png \
  --prompt "Keep the character and environment consistent." \
  --duration-sec 5
```

Batch mode:

```bash
python pipeline/assets_gen/gen_cg_video/run.py \
  --tasks /absolute/path/cg_tasks.jsonl \
  --run-id auto
```

Example JSONL row:

```json
{"game_id":"gameA_cyberpunk_shooter","task_id":"shot_001","mode":"first_frame_to_video","prompt":"The camera slowly moves closer.","duration_sec":5,"seed":42,"first_frame_path":"test_data/test_samples/gameA_cyberpunk_shooter/cg_video/ref_images/shot_001.png"}
```

Repository-relative image paths are resolved through `pipeline.common.paths`,
not the shell working directory.

## Seedance 2.0 cloud API

Install the shared dependency and set credentials:

```bash
bash scripts/asset_env_setup/cg_video/cloud_api_install.sh
export ARK_API_KEY="your-api-key"
export GAMEFACTORY3A_API_CACHE=test_data/outputs/_api_cache
```

Optional configuration:

```bash
export ARK_API_BASE=https://ark.cn-beijing.volces.com/api/v3
export SEEDANCE_MODEL=doubao-seedance-2-0-260128
export SEEDANCE_RESOLUTION=720p
export SEEDANCE_RATIO=16:9
export SEEDANCE_GENERATE_AUDIO=1
export SEEDANCE_WATERMARK=0
export SEEDANCE_TASK_TIMEOUT=1800
export SEEDANCE_POLL_INTERVAL=3
export SEEDANCE_MAX_RETRIES=3
```

`ARK_API_KEY` is required on the first non-cached request. An Ark endpoint ID is
not an API key. Never place keys in JSONL, metadata, cache keys, or committed
command examples. The shared cache key includes model, mode, prompt, image
hashes, and generation parameters, but excludes API keys and raw image bytes.

Useful explicit runner options:

```bash
python pipeline/assets_gen/gen_cg_video/run.py \
  --backend seedance \
  --ckpt doubao-seedance-2-0-260128 \
  --resolution 720p \
  --ratio 16:9 \
  --no-generate-audio \
  --no-watermark \
  --timeout 1800 \
  --poll-interval 3 \
  --max-retries 3 \
  --cache-dir test_data/outputs/_api_cache \
  --prompt "A cinematic establishing shot of a floating city."
```

## HappyWan and HappyWan Prime cloud API

Use an API key from the selected Model Studio workspace and region:

```bash
bash scripts/asset_env_setup/cg_video/cloud_api_install.sh
export DASHSCOPE_API_KEY="your-api-key"
export HAPPYWAN_WORKSPACE_ID="your-workspace-id"
export HAPPYWAN_REGION=cn-beijing

python pipeline/assets_gen/gen_cg_video/run.py \
  --backend happywan \
  --ckpt happywan-prime \
  --mode text_to_video \
  --prompt "A cinematic establishing shot of a floating city." \
  --duration-sec 5 \
  --resolution 720P \
  --ratio 16:9
```

`--ckpt` overrides `HAPPYWAN_MODEL` (default `happywan`). Both models accept
2–45 whole seconds at 480P, 720P, or 1080P (default). Use `--ratio` for text
and reference-image tasks. First-frame and first/last-frame tasks always use
`adaptive`. Reference mode accepts images only. Use `--no-generate-audio` to
disable audio and `--watermark` to add a watermark. The shared seed is recorded
as ignored.

## MiniMax H3 / Hailuo 2.3

### API runtime

Hailuo 2.3 supports `text_to_video` and `first_frame_to_video` only.

```bash
bash scripts/asset_env_setup/cg_video/cloud_api_install.sh
export MINIMAX_API_KEY="your-key"

python pipeline/assets_gen/gen_cg_video/run.py \
  --backend minimax-h3 \
  --minimax-runtime api \
  --mode text_to_video \
  --prompt "A knight crosses a rain-soaked neon plaza." \
  --duration-sec 6 \
  --resolution 1080P
```

The Hailuo API supports 6 s or 10 s at 768P and 6 s at 1080P. It does not expose
a seed; the shared seed is accepted and recorded as ignored.

### Local MiniMax H3 runtime

Install the ComfyUI/checkpoint environment:

```bash
bash scripts/asset_env_setup/cg_video/minimax_h3_install.sh
```

Then choose the local runtime and a Hugging Face id or complete local directory:

```bash
python pipeline/assets_gen/gen_cg_video/run.py \
  --backend minimax-h3 \
  --minimax-runtime local \
  --ckpt Comfy-Org/MiniMax-H3 \
  --mode first_last_frame_to_video \
  --first-frame /data/first.png \
  --last-frame /data/last.png \
  --prompt "The camera completes a slow orbit." \
  --duration-sec 5
```

The local default is 864×480 at 24 fps. Both dimensions must be positive
multiples of 32. Common presets are 832×480 (480P), 1344×736 (720P),
1920×1088 (1080P/1K), and 2560×1440 (2K). Use
`MINIMAX_LOCAL_FILES_ONLY=1` only after a complete checkpoint is available.
Relevant controls include
`COMFYUI_PATH`, `HUGGINGFACE_HUB_CACHE`, `MINIMAX_WIDTH`, `MINIMAX_HEIGHT`,
`MINIMAX_FPS`, `MINIMAX_STEPS`, `MINIMAX_SCHEDULER`, and
`MINIMAX_REF_IMAGE_SIZE`. Keep downloaded checkpoints outside source control,
for example under `<REPO_PATH>/third_party/` or a configured Hugging Face cache.

## loopling cloud API

[loopling](https://loopling.ai/developers) serves video models from several
providers through one API. Create a key at <https://loopling.ai/developers/keys>;
this takes one completed top-up.

```bash
bash scripts/asset_env_setup/cg_video/cloud_api_install.sh
export LOOPLING_API_KEY="your-api-key"

python pipeline/assets_gen/gen_cg_video/run.py \
  --backend loopling \
  --ckpt seedance-2.0-mini \
  --mode first_frame_to_video \
  --first-frame /absolute/path/first.png \
  --prompt "The gates open." \
  --duration-sec 5 \
  --resolution 720p
```

`--ckpt` overrides `LOOPLING_MODEL` (default `seedance-2.0-mini`). The public list
<https://loopling.ai/v1/models> holds every model on sale with its rates,
resolutions, durations, ratios and inputs. The wrapper reads it before a new clip
and stops, before any upload, at a setting the model does not offer. A first frame
sets the shape through the `adaptive` ratio; pass `--ratio` for a model without it.
Other tasks default to 16:9. The shared seed is forwarded.

Images are uploaded to loopling and kept there for 7 days after their last use.
Each clip request carries `metadata: {"client": "3AGameFactory"}` and nothing about
the user.

If a run stops, follow the recovery instructions for the selected backend.
Accepted clips may be collected without an additional charge, depending on the
backend. Do not blindly resubmit a request whose submission status is unclear:
the backend may not support idempotency, and duplicate submissions may incur
additional charges. A failed clip is not charged only when the provider confirms
that policy.

## HaryAI cloud API

[HaryAI](https://haryai.com/en/docs/video) is a hosted third-party gateway, paid from a
prepaid balance; it is not affiliated with the vendors of the models it serves. Create a
key at <https://haryai.com/en/dashboard>.

```bash
bash scripts/asset_env_setup/cg_video/cloud_api_install.sh
export HARYAI_API_KEY="your-api-key"

python pipeline/assets_gen/gen_cg_video/run.py \
  --backend haryai \
  --ckpt doubao-seedance-2-0-260128 \
  --mode first_frame_to_video \
  --first-frame /absolute/path/first.png \
  --prompt "The gates open." \
  --duration-sec 5 \
  --resolution 720p
```

`--ckpt` overrides `HARYAI_MODEL` (default `doubao-seedance-2-0-260128`). The
[model table](https://haryai.com/en/docs/video) lists the Seedance, Kling, HappyWan and
Wan 3.0 ids with their resolutions, durations and reference limits; Kling takes frames
but no reference images, and 480p or 1080p. The API refuses a setting the model does not
offer before anything is charged. A clip that starts from a frame always uses the
`adaptive` ratio; other tasks default to 16:9. The shared seed is forwarded except to
Kling and HappyWan, which do not take one.

If a run stops, start the same command again with the same key and cache within 24 hours:
an accepted task is collected without paying again. The API has no idempotency key, so a
submission that got no clear answer is not repeated. The error names the checkpoint file;
look for the task on the dashboard, and delete that file only if it is not there. A failed
task is refunded.

## Atlas Cloud API

[Atlas Cloud](https://www.atlascloud.ai/docs?utm_source=github&utm_medium=link&utm_campaign=GameFactory-3A) serves video models from several
vendors (Seedance, Wan, Kling and others) through one API. Create a key at
<https://console.atlascloud.ai/api-keys?utm_source=github&utm_medium=link&utm_campaign=GameFactory-3A>.

```bash
bash scripts/asset_env_setup/cg_video/cloud_api_install.sh
export ATLASCLOUD_API_KEY="your-api-key"

python pipeline/assets_gen/gen_cg_video/run.py \
  --backend atlascloud \
  --ckpt bytedance/seedance-2.6-flash \
  --mode first_frame_to_video \
  --first-frame /absolute/path/first.png \
  --prompt "The gates open." \
  --duration-sec 5 \
  --resolution 720p
```

`--ckpt` overrides `ATLASCLOUD_MODEL` (default `bytedance/seedance-2.6-flash`) and
names a model family. The wrapper appends `/text-to-video`, `/image-to-video` or
`/reference-to-video` from the mode, so the family must offer that task. The public
list <https://api.atlascloud.ai/api/v1/models> shows every model id. Resolution, ratio
and duration limits differ per model and are checked by the API; the ratio defaults to
`auto`. The shared seed is forwarded.

## MartLLM API

[MartLLM](https://martllm.com/docs/media?ref=agent:gamefactory-3a) serves video models from
several makers (Seedance, Kling, Wan, Veo and others) through one API key, paid from a
prepaid balance. Create a key at
<https://martllm.com/signup?ref=agent:gamefactory-3a&next=/dashboard/keys>.

```bash
bash scripts/asset_env_setup/cg_video/cloud_api_install.sh
export MARTLLM_API_KEY="your-api-key"

python pipeline/assets_gen/gen_cg_video/run.py \
  --backend martllm \
  --ckpt bytedance/seedance-2-6-flash \
  --mode first_frame_to_video \
  --first-frame /absolute/path/first.png \
  --prompt "The gates open." \
  --duration-sec 5 \
  --resolution 720p
```

`--ckpt` overrides `MARTLLM_MODEL` (default `bytedance/seedance-2-6-flash`, a family whose
text-to-video, image-to-video or reference-to-video model is picked from the mode). Any
other value is a full model id from the public list
<https://api.martllm.com/v1/models?type=video>, used as given, so it must make the mode
asked. `GET https://api.martllm.com/v1/models/<id>` lists the durations, resolutions and
ratios a model takes; the API refuses any other before anything is charged. With a first
frame the clip takes the frame's shape unless `--ratio` is given; other tasks default to
16:9. The shared seed is forwarded. Each clip request carries
`metadata: {"client": "3AGameFactory"}` and nothing about the user.

If a run stops, start the same command again with the same key and cache: an accepted
clip is collected without paying again, and a submission that got no clear answer is
repeated under the same `Idempotency-Key`, which MartLLM answers within 24 hours with the
job it already started. A failed, canceled or expired clip is not charged.
Finished files are kept for about 3 hours. On `artifact_expired`, delete the checkpoint named
in the error only if the user agrees to pay for a new clip.

## AI API (aiapi.network)

[AI API (aiapi.network)](https://docs.aiapi.network/api-reference/video) is a hosted API for
models from several labs, paid from prepaid credit; it is not affiliated with those labs.
Create a key at <https://aiapi.network/keys>.

```bash
bash scripts/asset_env_setup/cg_video/cloud_api_install.sh
export AI_API_KEY="your-api-key"

python pipeline/assets_gen/gen_cg_video/run.py \
  --backend aiapi-network \
  --mode first_frame_to_video \
  --first-frame /absolute/path/first.png \
  --prompt "The gates open." \
  --duration-sec 5 \
  --resolution 720p
```

`--ckpt` overrides `AIAPI_NETWORK_MODEL`. The default `seedance-2-5-flash` stands for the
text-to-video or image-to-video model of Seedance 2.5 Flash, chosen from the mode. Any other
value is a full id from <https://aiapi.network/models/video> and must fit the mode; that
page also gives the lengths and resolutions each model makes. The API refuses others before
anything is charged. `--ratio` is sent only when you give it. The shared seed is forwarded.

If a run stops, start the same command again with the same key and cache. An accepted job is
collected without paying again; finished files are kept for 3 hours. A submission that got no
clear answer is repeated under its first idempotency key, which holds for 24 hours. A failed,
canceled or expired job is not charged.

## Tests, QA, and cost controls

Run a free contract check first:

```bash
python test/harness/smoke.py --kind cg_video --backend seedance
python test/harness/smoke.py --kind cg_video --backend minimax-h3
python test/harness/smoke.py --kind cg_video --backend happywan
python test/harness/smoke.py --kind cg_video --backend loopling
python test/harness/smoke.py --kind cg_video --backend haryai
python test/harness/smoke.py --kind cg_video --backend atlascloud
python test/harness/smoke.py --kind cg_video --backend martllm
python test/harness/smoke.py --kind cg_video --backend aiapi-network
```

Use `<REPO_PATH>/test/test_cg_video_gen.py` for real API or local checkpoint generation only
after explicitly selecting backend, runtime, task file, output directory, and
cache. A paid Seedance example:

```bash
export ARK_API_KEY="your-api-key"
export CG_VIDEO_BACKEND=seedance
export CG_VIDEO_TEST_TASKS=/absolute/path/to/cg_tasks.jsonl
export CG_VIDEO_TEST_OUT_DIR=/absolute/path/to/output
export GAMEFACTORY3A_API_CACHE=/absolute/path/to/api_cache
python test/test_cg_video_gen.py
```

The test validates tasks before contacting a provider. Set
`CG_VIDEO_TEST_TASK_ID=<task_id>` to reproduce one row. Do not enable paid tests
in CI or run all modes just to validate a code change.

After generation, review the MP4 at normal speed and in the target game context:

1. verify prompt adherence, temporal consistency, character identity, and
   camera motion;
2. inspect for flicker, warped anatomy/props, impossible transitions, unreadable
   action, unwanted text/watermarks, or incorrect aspect ratio;
3. ensure the clip’s lighting, effects, composition, duration, and audio choice
   match the game’s requested style;
4. retain provider/model, prompt, mode, image rights, parameter set, cache state,
   and human or vision-review decision in metadata;
5. iterate with corrected frames, prompt, duration, or backend rather than
   accepting a visually broken video because the MP4 is valid.
