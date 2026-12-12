# HappyWan and HappyWan Prime

```json machine-checks
{
  "model": "happywan",
  "min_duration_sec": 2,
  "max_duration_sec": 45,
  "whole_seconds": true,
  "aspect_ratios": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"],
  "max_prompt_chars": 25000,
  "max_reference_images": 50
}
```

Use a short description of the subject, observable action, setting, camera,
and desired sound. For a sequence, describe shots in playback order. Keep
output controls in the task or runner options.

- Text mode uses the prompt alone for direction.
- First-frame mode describes how action proceeds from the supplied image.
  First/last-frame mode describes a transition between the two compositions.
  Supply the endpoints through their dedicated path fields.
- In reference mode, `Image 1` is the first item in `reference_image_paths`,
  `Image 2` is the second, and so on. Preserve path order and use those labels
  in the prompt to bind each input to a subject, prop, or visual attribute.
  Supply up to 50 images. The Director rejects video and audio references.
- Each image needs 240–8000 pixels per side, at most an 8:1 aspect ratio, and a
  PNG representation no larger than 30 MB. Use small images for inline upload.
  Plan endpoint frames in the intended framing because the API uses adaptive
  ratio for those modes. The API ignores the shared task's seed.
