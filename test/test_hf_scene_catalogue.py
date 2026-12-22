"""Checks for downloading registered Hugging Face scenes by catalogue ID."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from operators.gen_3d_scene.funcs.placement import scene_assets
from operators.hf_asset import asset_source_url


class HuggingFaceSceneCatalogueTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.snapshot = Path(temporary.name) / "snapshot"
        self.cache = Path(temporary.name) / "cache"
        self.snapshot_download = Mock(return_value=self.snapshot)
        hub = patch.dict(sys.modules, {
            "huggingface_hub": SimpleNamespace(snapshot_download=self.snapshot_download),
            "huggingface_hub.constants": SimpleNamespace(HF_HUB_OFFLINE=False),
        })
        hub.start()
        self.addCleanup(hub.stop)

    def add_download(self, asset_id, *, metadata_hash=None):
        entry = scene_assets.SCENE_ASSETS[asset_id]
        source = entry["hf"].copy()
        directory = self.snapshot / source["directory"]
        directory.mkdir(parents=True)
        primary = directory / source["filename"]
        primary.write_bytes(b"scene payload")
        source["sha256"] = hashlib.sha256(primary.read_bytes()).hexdigest()
        metadata = {} if metadata_hash is None else {"sha256": metadata_hash}
        (directory / "meta.json").write_text(json.dumps(metadata), encoding="utf-8")
        catalogue = patch.dict(scene_assets.SCENE_ASSETS, {asset_id: {**entry, "hf": source}})
        catalogue.start()
        self.addCleanup(catalogue.stop)
        return primary

    def test_single_file_scope_selects_primary_and_metadata(self):
        asset_id = "ccore-threejs-web"
        primary = self.add_download(asset_id)
        source = scene_assets.SCENE_ASSETS[asset_id]["hf"]
        self.assertEqual(scene_assets.download(asset_id, self.cache), primary)
        self.snapshot_download.assert_called_once_with(
            repo_id="czkk566/scene-library",
            repo_type="dataset",
            revision=source["revision"],
            allow_patterns=[source["download_path"], f"{source['directory']}/meta.json"],
            cache_dir=self.cache,
            local_files_only=False,
        )

    def test_directory_scope_preserves_filename_with_spaces(self):
        asset_id = "cineboard3d-plus-bridges-of-madison-county"
        primary = self.add_download(asset_id)
        entry = scene_assets.SCENE_ASSETS[asset_id]
        self.assertEqual(scene_assets.download(asset_id, self.cache), primary)
        self.assertEqual(
            self.snapshot_download.call_args.kwargs["allow_patterns"],
            [f"{entry['hf']['directory']}/*"],
        )
        self.assertTrue(
            asset_source_url(entry).endswith("/The%20Bridges%20of%20Madison%20County.zip")
        )

    def test_every_recorded_checksum_must_match(self):
        with self.subTest(source="catalogue"):
            primary = self.add_download("lanterntown")
            primary.write_bytes(b"changed bytes")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                scene_assets.download("lanterntown", self.cache)
        with self.subTest(source="metadata"):
            self.add_download("abyssal-garden", metadata_hash="0" * 64)
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                scene_assets.download("abyssal-garden", self.cache)

    def test_download_only_sources_reject_threejs_staging_before_download(self):
        with self.assertRaisesRegex(ValueError, "download-only"):
            scene_assets.stage(self.cache, "ccore-threejs-web")
        with self.assertRaisesRegex(ValueError, "Download-only"):
            scene_assets.fetch_scene_assets(
                games=["example"], assets=["lanterntown", "ccore-threejs-web"],
            )
        self.snapshot_download.assert_not_called()

    def test_glb_scene_stages_in_threejs_with_its_attribution(self):
        primary = self.add_download("lanterntown")
        project = self.cache / "project"
        result = scene_assets.stage(project, "lanterntown", cache_dir=self.cache)
        self.assertEqual(Path(result["path"]).read_bytes(), primary.read_bytes())
        manifest = json.loads((project / "public/assets/manifest.json").read_text(encoding="utf-8"))
        entry = manifest["assets"][result["artifact_id"]]
        self.assertEqual(entry["attribution"], scene_assets.SCENE_ASSETS["lanterntown"]["attribution"])
        self.assertEqual(entry["orientation"]["runtime_yaw_degrees"], 0)
