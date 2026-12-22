"""Checks for the JSON catalogues behind SCENE_ASSETS and ASSET_PACK."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from operators.gen_3d_object.funcs.load import asset_pack
from operators.gen_3d_scene.funcs.placement import scene_assets
from operators.hf_asset import DEFAULT_HF_REPO_ID, load_catalog, merge_catalog

REPO_ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 64
REVISION = "461112fb912429bb844a4b2d03e2513d3137bc19"

BUILT_IN_SCENE_ASSETS = {
    "env_forest_sunrise", "env_golden_sunset", "env_stone_hall", "env_city_overpass",
    "env_quarry_noon", "sky_equirect_day", "tex_grass_ground", "tex_water_normals",
    "tex_brick_wall", "tex_grain_noise", "spr_glow", "spr_spark", "spr_flare",
    "scene_city_diorama",
}
SCENE_CATEGORY_COUNTS = {
    "water-and-coasts": 10, "fantasy-and-abstract": 9, "urban": 21,
    "natural-landscapes": 14, "architecture": 6, "interiors": 15,
    "still-life-and-objects": 4, "industrial-and-transport": 8, "mixed-collections": 5,
}
STAGEABLE_SCENES = {
    "blender-effort-still-life", "blender-effort-floating-island",
    "blender-effort-neon-city", "lanterntown", "room-studio",
}


def scene_row(**overrides):
    row = {
        "id": "sample", "title": "Sample", "kind": "source", "format": "zip",
        "delivery_type": "web", "source_id": "source-001", "filename": "scene.zip",
        "revision": REVISION, "sha256": SHA, "licence": "MIT", "attribution": "Someone",
    }
    row.update(overrides)
    return row


def object_row(**overrides):
    row = {
        "id": "pine_01", "type": "tree", "format": "glb", "filename": "model.glb",
        "revision": REVISION, "asset_type": "prop", "forward_axis": "+z",
        "height_metres": 8.0, "licence": "CC0-1.0", "attribution": "Someone",
    }
    row.update(overrides)
    return row


class CatalogueFileMixin:
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, text):
        path = self.root / "catalog.json"
        path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
        return path

    def load_scenes(self, catalogue):
        return load_catalog(
            self.write(catalogue), scene_assets._SCENE_ROW_REQUIRED,
            scene_assets._SCENE_ROW_OPTIONAL, scene_assets._scene_entry,
        )

    def load_objects(self, catalogue):
        return load_catalog(
            self.write(catalogue), asset_pack._OBJECT_ROW_REQUIRED,
            asset_pack._OBJECT_ROW_OPTIONAL, asset_pack._object_entry,
        )


class SceneCatalogueTests(unittest.TestCase):
    def setUp(self):
        self.hf = {k: v for k, v in scene_assets.SCENE_ASSETS.items() if "hf" in v}

    def test_registry_keeps_built_ins_and_every_sample(self):
        registry = scene_assets.SCENE_ASSETS
        self.assertEqual(set(registry) - set(self.hf), BUILT_IN_SCENE_ASSETS)
        self.assertEqual(len(self.hf), 92)
        counts = {}
        for entry in self.hf.values():
            counts[entry["category"]] = counts.get(entry["category"], 0) + 1
        self.assertEqual(counts, SCENE_CATEGORY_COUNTS)

    def test_categories_group_one_sample_per_line(self):
        path = scene_assets.SCENE_CATALOG_PATH
        catalogue = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual({k: len(v) for k, v in catalogue.items()}, SCENE_CATEGORY_COUNTS)
        lines = [line.strip().rstrip(",") for line in path.read_text(encoding="utf-8").splitlines()]
        rows = [json.loads(line) for line in lines if line.startswith('{"id"')]
        self.assertEqual(sorted(row["id"] for row in rows), sorted(self.hf))

    def test_runtime_entries_have_the_expanded_hub_source(self):
        scopes = {"directory": 0, "file": 0}
        for asset_id, entry in self.hf.items():
            source = entry["hf"]
            directory = f"scenes/{entry['category']}/{asset_id}"
            self.assertEqual(source["directory"], directory)
            self.assertEqual(entry["tags"], (entry["category"],))
            self.assertEqual(source["revision"], REVISION)
            self.assertRegex(source["sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(Path(source["filename"]).suffix[1:].lower(), entry["format"])
            self.assertNotIn("repo_id", source)
            if source["download_path"] == f"{directory}/":
                scopes["directory"] += 1
            else:
                self.assertEqual(source["download_path"], f"{directory}/{source['filename']}")
                scopes["file"] += 1
            for field in ("title", "delivery_type", "source_id", "licence", "attribution"):
                self.assertIsInstance(entry[field], str)
        self.assertEqual(scopes, {"directory": 53, "file": 39})

    def test_only_glb_scenes_can_be_staged(self):
        stageable = {k for k, v in self.hf.items() if v["kind"] == "scene"}
        self.assertEqual(stageable, STAGEABLE_SCENES)
        self.assertTrue(all(self.hf[k]["format"] == "glb" for k in stageable))
        self.assertTrue(all(v["kind"] == "source" for k, v in self.hf.items() if k not in stageable))

    def test_special_fields_survive(self):
        self.assertEqual(
            scene_assets.SCENE_ASSETS["golden-gate-bridge"]["archive_entry_path"],
            "golden-gate-bridge-cf6491504aa053a171fd176994a495ebca4cec36/index.html",
        )
        self.assertEqual(sum("archive_entry_path" in v for v in self.hf.values()), 51)
        self.assertEqual(sum("status" in v for v in self.hf.values()), 2)

    def test_import_reads_only_local_files_from_any_directory(self):
        script = (
            "import socket, sys\n"
            "def blocked(*args, **kwargs): raise AssertionError('network access during import')\n"
            "socket.socket.connect = blocked\n"
            "socket.socket.connect_ex = blocked\n"
            "sys.modules['huggingface_hub'] = None\n"
            "from operators.gen_3d_scene.funcs.placement import scene_assets\n"
            "from operators.gen_3d_object.funcs.load import asset_pack\n"
            "print(len(scene_assets.SCENE_ASSETS), len(asset_pack.ASSET_PACK))\n"
        )
        with tempfile.TemporaryDirectory() as elsewhere:
            result = subprocess.run(
                [sys.executable, "-c", script], cwd=elsewhere, capture_output=True, text=True,
                env={"PYTHONPATH": str(REPO_ROOT), "PATH": ""}, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["106", "3"])


class CatalogueValidationTests(CatalogueFileMixin, unittest.TestCase):
    def test_row_expands_to_scene_entry(self):
        entries = self.load_scenes({"urban": [scene_row(scope="file", repo_id="me/library")]})
        self.assertEqual(entries["sample"]["hf"], {
            "directory": "scenes/urban/sample",
            "filename": "scene.zip",
            "download_path": "scenes/urban/sample/scene.zip",
            "revision": REVISION,
            "sha256": SHA,
            "repo_id": "me/library",
        })

    def test_invalid_catalogues_are_rejected(self):
        cases = [
            ("duplicate id", {"urban": [scene_row()], "interiors": [scene_row()]}),
            ("duplicate keys", '{"urban": [], "urban": []}'),
            ("missing", {"urban": [{k: v for k, v in scene_row().items() if k != "sha256"}]}),
            ("unknown", {"urban": [scene_row(colour="red")]}),
            ("wrong type", {"urban": [scene_row(title=["Sample"])]}),
            ("wrong type", {"urban": [scene_row(revision=True)]}),
            ("valid id", {"urban": [scene_row(id="../escape")]}),
            ("valid id", {"urban": ["not a row"]}),
            ("primary filename", {"urban": [scene_row(filename="nested/scene.zip")]}),
            ("primary filename", {"urban": [scene_row(filename="meta.json")]}),
            ("SHA-256", {"urban": [scene_row(sha256="abc")]}),
            ("kind", {"urban": [scene_row(kind="texture")]}),
            ("scope", {"urban": [scene_row(scope="everything")]}),
            ("list of samples", {"urban": scene_row()}),
            ("list of samples", {"../urban": []}),
            ("mapping categories", [scene_row()]),
        ]
        for message, catalogue in cases:
            with self.subTest(message, catalogue=catalogue), self.assertRaisesRegex(ValueError, message):
                self.load_scenes(catalogue)

    def test_merge_never_replaces_registered_assets(self):
        registry = {"lanterntown": {"kind": "scene"}}
        with self.assertRaisesRegex(ValueError, "already registered"):
            merge_catalog(registry, {"lanterntown": {"kind": "source"}, "new": {}}, "catalog.json")
        self.assertEqual(registry, {"lanterntown": {"kind": "scene"}})

    def test_scene_catalogue_cannot_shadow_a_built_in(self):
        entries = self.load_scenes({"urban": [scene_row(id="tex_brick_wall")]})
        with self.assertRaisesRegex(ValueError, "tex_brick_wall"):
            merge_catalog(dict(scene_assets.SCENE_ASSETS), entries, "catalog.json")


class ObjectCatalogueTests(CatalogueFileMixin, unittest.TestCase):
    def test_placeholder_keeps_the_built_in_pack(self):
        self.assertEqual(json.loads(asset_pack.OBJECT_CATALOG_PATH.read_text(encoding="utf-8")), {})
        self.assertEqual(set(asset_pack.ASSET_PACK), {"robot_expressive", "fox", "toy_car"})
        self.assertTrue(all("url" in entry for entry in asset_pack.ASSET_PACK.values()))

    def test_row_expands_to_object_entry(self):
        entries = self.load_objects({"foreground": [object_row(tags=["tree"], sha256=SHA, notes="Tall")]})
        self.assertEqual(entries["pine_01"], {
            "hf": {
                "directory": "foreground/tree/pine_01",
                "filename": "model.glb",
                "download_path": "foreground/tree/pine_01/",
                "revision": REVISION,
                "sha256": SHA,
            },
            "category": "foreground",
            "type": "tree",
            "format": "glb",
            "asset_type": "prop",
            "forward_axis": "+z",
            "height_metres": 8.0,
            "licence": "CC0-1.0",
            "attribution": "Someone",
            "tags": ("tree",),
            "notes": "Tall",
        })

    def test_object_specific_fields_are_checked(self):
        cases = [
            ("must be a GLB", object_row(filename="model.fbx")),
            ("must be a GLB", object_row(format="fbx")),
            ("signed axis", object_row(forward_axis="forward")),
            ("positive", object_row(height_metres=0)),
            ("wrong type", object_row(height_metres="8")),
            ("wrong type", object_row(height_metres=True)),
            ("tags must be strings", object_row(tags=[1])),
            ("missing", {k: v for k, v in object_row().items() if k != "attribution"}),
        ]
        for message, row in cases:
            with self.subTest(message, row=row), self.assertRaisesRegex(ValueError, message):
                self.load_objects({"foreground": [row]})

    def test_registered_object_downloads_its_directory(self):
        entry = self.load_objects({"foreground": [object_row()]})["pine_01"]
        snapshot = self.root / "snapshot"
        primary = snapshot / "foreground/tree/pine_01/model.glb"
        primary.parent.mkdir(parents=True)
        primary.write_bytes(b"glb")
        (primary.parent / "meta.json").write_text("{}", encoding="utf-8")
        snapshot_download = Mock(return_value=snapshot)
        hub = {
            "huggingface_hub": SimpleNamespace(snapshot_download=snapshot_download),
            "huggingface_hub.constants": SimpleNamespace(HF_HUB_OFFLINE=False),
        }
        with patch.dict(sys.modules, hub), patch.dict(asset_pack.ASSET_PACK, {"pine_01": entry}):
            self.assertEqual(asset_pack.download("pine_01", self.root / "cache"), primary)
        snapshot_download.assert_called_once_with(
            repo_id=DEFAULT_HF_REPO_ID, repo_type="dataset", revision=REVISION,
            allow_patterns=["foreground/tree/pine_01/*"], cache_dir=self.root / "cache",
            local_files_only=False,
        )


if __name__ == "__main__":
    unittest.main()
