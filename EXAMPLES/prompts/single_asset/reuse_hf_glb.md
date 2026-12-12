# Find and preview one reusable 3D asset

Find one stylized low-poly town environment for a three.js project in our
`czkk566/scene-library` Hugging Face Dataset. We need an existing GLB that can
be viewed from above and at street level. Work from this repository checkout
and use the [library asset workflow](../../../agent_skills/asset_qa/3d_scene/SKILL.md#reusing-and-editing-library-assets).

- Search the repository indexes or the Hugging Face scene catalogue. Select an
  asset based on the town setting, low-poly style, GLB format and licence. Report
  the ID you selected and the reasons it matches.
- Download the selected GLB and any files it needs at the same Dataset commit.
  Compare the GLB's SHA-256 with the published checksum and record the result.
- Create a small three.js preview that loads the local asset. Frame the town so
  its geometry and materials are visible and allow the camera to orbit and zoom.
  Open the preview and check that the asset loads and renders.

Deliver the GLB and preview, a local launch command, and an asset record with the
selected ID, source path, Dataset commit, licence, attribution and SHA-256.
Include one screenshot from the running preview or report the exact check that
could not be completed.
