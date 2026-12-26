"""CPU regressions for local mesh post-processing, with synthetic fixtures."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from common import paths
from operators.edit_3d_object.operator import Edit3DObjectOperator

from operators.edit_3d_object.funcs.recon_3d import (
    deform_mesh, pose_mesh_part, reconstruct_sections, replace_mesh_regions, sample_sections, skin_mesh,
)


def _box(low, high):
    x0, y0, z0 = low
    x1, y1, z1 = high
    points = np.array([(x0,y0,z0), (x1,y0,z0), (x1,y1,z0), (x0,y1,z0),
                       (x0,y0,z1), (x1,y0,z1), (x1,y1,z1), (x0,y1,z1)])
    faces = np.array([(0,2,1), (0,3,2), (4,5,6), (4,6,7), (0,1,5), (0,5,4),
                      (1,2,6), (1,6,5), (2,3,7), (2,7,6), (3,0,4), (3,4,7)])
    return points, faces


class Recon3DTest(unittest.TestCase):
    def test_sections_round_trip_counts_shared_diagonal_once(self):
        p, f = _box((0, 0, 0), (2, 2, 2))
        axis = np.arange(-.75, 3, .5)
        sampled = sample_sections(p, f, [axis]*3, return_intermediate=True)
        self.assertEqual(sampled["odd_rays"], 0)
        spans = sampled["sections"]["spans"]
        self.assertEqual(len(spans), 16)
        np.testing.assert_array_equal(spans[:, 1:], np.tile([0, 40], (16, 1)))
        output = reconstruct_sections(sampled["sections"], smoothing=(), return_intermediate=True)
        self.assertEqual(output["field"].sum(), 64)
        vertices, faces = output["mesh"]["vertices"], output["mesh"]["faces"]
        a, b, c = vertices[faces].transpose(1, 0, 2)
        normal = np.cross(b-a, c-a)
        self.assertTrue(((normal*((a+b+c)/3-1)).sum(axis=1) > 0).all())
        edges = np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
        self.assertTrue((np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)[1] == 2).all())
        with self.assertRaisesRegex(ValueError, "voxel limit"):
            reconstruct_sections(sampled["sections"], max_voxels=4)
        with self.assertRaisesRegex(ValueError, "removed every"):
            reconstruct_sections(sampled["sections"], boundary_filter=lambda q: np.zeros(len(q)))

    def test_sections_discard_odd_rays_on_open_surfaces(self):
        p, f = _box((0, 0, 0), (2, 2, 2))
        sampled = sample_sections(p, f[:2], [[.5, 1.5]]*3, return_intermediate=True)
        self.assertEqual(sampled["odd_rays"], 4)
        self.assertEqual(len(sampled["sections"]["spans"]), 0)

    def test_static_patch_replacement_has_no_rig_or_profile(self):
        p, f = _box((10, 20, 30), (12, 22, 32))
        axes = [np.arange(start+.25, start+2, .5) for start in (10, 20, 30)]
        sections = sample_sections(p, f, axes, depth_quantization=40)
        patch = reconstruct_sections(sections, depth_quantization=40)
        uv = np.full((len(p), 2), .5)
        source = {"vertices": p, "faces": f, "uvs": uv,
                  "face_attributes": {"region": np.arange(len(f))}}
        cut = np.arange(len(f)) % 2 == 0
        result = replace_mesh_regions(source, cut, {"panel": patch})
        np.testing.assert_array_equal(result["body"]["faces"], f[~cut])
        np.testing.assert_array_equal(result["body"]["face_attributes"]["region"], np.flatnonzero(~cut))
        self.assertIs(result["body"]["uvs"], uv)
        self.assertIs(result["patches"]["panel"], patch)
        self.assertNotIn("skin_weights", patch)
        np.testing.assert_array_equal(source["faces"], f)
        with self.assertRaisesRegex(ValueError, "one boolean"):
            replace_mesh_regions(source, cut.astype(int), {"panel": patch})

    def test_animate_existing_mesh_without_sections_or_rebuild(self):
        p, f = _box((2, 3, 4), (4, 5, 6))
        uv = np.zeros((len(p), 2))
        source = {"vertices": p, "faces": f, "uvs": uv,
                  "normals": np.tile([0., 0., 1.], (len(p), 1))}
        delta = np.tile([0., 0., 2.], (len(p), 1))
        mask = np.linspace(0, 1, len(p))
        half = deform_mesh(source, delta, weight=.5, mask=mask)
        np.testing.assert_allclose(half["vertices"], p+delta*.5*mask[:, None])
        np.testing.assert_allclose(deform_mesh(source, delta, weight=1, mask=mask)["vertices"],
                                   p+delta*mask[:, None])
        self.assertIs(half["faces"], f)
        self.assertIs(half["uvs"], uv)
        self.assertNotIn("normals", half)
        self.assertIn("normals", deform_mesh(source, delta, weight=0))
        np.testing.assert_array_equal(source["vertices"], p)
        with self.assertRaisesRegex(ValueError, "one 3D vector"):
            deform_mesh(source, delta[:-1])
        with self.assertRaisesRegex(ValueError, "one value"):
            deform_mesh(source, delta, mask=mask*2)

    def test_pose_detached_part_and_add_without_cutting(self):
        p, f = _box((0, 0, 0), (1, 1, 1))
        body = {"vertices": p, "faces": f}
        part = {**body, "normals": np.tile([1., 0., 0.], (len(p), 1))}
        anchor = np.array([[0, -1, 0, 3], [1, 0, 0, 5], [0, 0, 1, 7], [0, 0, 0, 1.]])
        local = np.eye(4)
        local[0, 3] = 2
        posed = pose_mesh_part(part, anchor, local_transform=local)
        result = replace_mesh_regions(body, np.zeros(len(f), dtype=bool), {"lid": posed})
        np.testing.assert_array_equal(result["body"]["faces"], f)
        expected = p[:, [1, 0, 2]]*[-1, 1, 1] + [3, 7, 7]
        np.testing.assert_allclose(result["patches"]["lid"]["vertices"], expected)
        np.testing.assert_allclose(posed["normals"], np.tile([0, 1, 0], (len(p), 1)))
        self.assertIs(posed["faces"], f)
        with self.assertRaisesRegex(ValueError, "proper rigid"):
            pose_mesh_part(part, np.diag([-1, 1, 1, 1]))

    def test_skin_existing_mesh_with_only_joint_matrices(self):
        p, f = _box((2, 3, 4), (4, 5, 6))
        mix = np.linspace(0, 1, len(p))
        mesh = {"vertices": p, "faces": f, "skin_indices": np.tile([0, 1], (len(p), 1)),
                "skin_weights": np.column_stack((1-mix, mix))}
        joints = np.stack((np.eye(4), np.eye(4)))
        joints[1, :3, 3] = [0, 4, 0]
        posed = skin_mesh(mesh, joints)
        np.testing.assert_allclose(posed["vertices"], p+mix[:, None]*[0, 4, 0])
        self.assertIs(posed["faces"], f)
        self.assertIs(posed["skin_weights"], mesh["skin_weights"])
        with self.assertRaisesRegex(ValueError, "sum to 1"):
            skin_mesh({**mesh, "skin_weights": mesh["skin_weights"]*.5}, joints)


class Edit3DObjectOperatorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=paths.REPO_ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.vertices, self.faces = _box((0, 0, 0), (2, 2, 2))
        self.mesh = {"vertices": self.vertices, "faces": self.faces}
        self.op = Edit3DObjectOperator(output_dir=self.root / "flat")

    def test_static_routes_and_intermediates(self):
        axis = np.arange(-.75, 3, .5)
        sampled = self.op.run(dict(
            self.mesh, task_id="sample", operation="sample_sections", axes=[axis] * 3,
            return_intermediate=True,
        ))
        sections = json.loads(Path(sampled["edit_path"]).read_text())
        self.assertEqual(sections["odd_rays"], 0)
        self.assertEqual(len(sections["sections"]["spans"]), 16)
        rebuilt = self.op.run({
            "task_id": "rebuild", "operation": "reconstruct_sections",
            "input_path": Path(sampled["edit_path"]).relative_to(paths.REPO_ROOT),
            "smoothing": [], "return_intermediate": True,
        })
        data = json.loads(Path(rebuilt["edit_path"]).read_text())
        self.assertEqual(np.count_nonzero(data["field"]), 64)
        result = self.op.run({
            "task_id": "replace", "operation": "replace_mesh_regions", "mesh": self.mesh,
            "cut_mask": np.arange(len(self.faces)) % 2 == 0, "patches": {"new": data["mesh"]},
        })
        replaced = json.loads(Path(result["edit_path"]).read_text())
        np.testing.assert_array_equal(replaced["body"]["faces"], self.faces[1::2])
        self.assertEqual(replaced["patches"]["new"], data["mesh"])
        for item in (sampled, rebuilt, result):
            self.assertEqual(self.op.eval(item, {}), {"artifact_valid": 1.0})

        bare = self.op.run(dict(self.mesh, task_id="bare", operation="sample_sections", axes=[axis] * 3))
        rebuilt_bare = self.op.run({
            "task_id": "rebuild_bare", "operation": "reconstruct_sections",
            "input_path": bare["edit_path"], "smoothing": [],
        })
        self.assertEqual(json.loads(Path(rebuilt_bare["edit_path"]).read_text()), data["mesh"])

    def test_dynamic_routes_batch_and_output_modes(self):
        transform = np.eye(4)
        transform[:3, 3] = [0, 2, 0]
        bound = {**self.mesh, "skin_indices": np.zeros((len(self.vertices), 1), dtype=int),
                 "skin_weights": np.ones((len(self.vertices), 1))}
        tasks = [
            {"task_id": "deform", "operation": "deform_mesh", "mesh": self.mesh,
             "offsets": np.tile([0, 4, 0], (len(self.vertices), 1)), "weight": .5},
            {"task_id": "pose", "operation": "pose_mesh_part", "part": self.mesh,
             "anchor_transform": transform},
            {"task_id": "skin", "operation": "skin_mesh", "mesh": bound,
             "joint_matrices": [transform]},
        ]
        game_op = Edit3DObjectOperator(run_id="edits", default_game_id="game")
        with patch.object(paths, "OUTPUT_ROOT", self.root):
            results = game_op.run_batch(tasks)
            for task, result in zip(tasks, results):
                target = Path(result["edit_path"])
                self.assertEqual(target, paths.task_output_dir(
                    "game", "edit_3d_object", task["task_id"], "edits", create=False,
                ) / "edit.json")
                data = json.loads(target.read_text())
                np.testing.assert_allclose(data["vertices"], self.vertices + [0, 2, 0])
                self.assertEqual(game_op.eval(result, task), {"artifact_valid": 1.0})
                meta = json.loads((target.parent / "meta.json").read_text())
                self.assertEqual(meta, {**result, "run_id": "edits"})
        flat = self.op.run({**tasks[0], "game_id": "game"})
        self.assertEqual(Path(flat["edit_path"]), self.root / "flat" / "deform.json")
        self.assertEqual(flat["game_id"], "")
        self.assertFalse((self.root / "flat" / "meta.json").exists())

    def test_invalid_input_and_corrupt_artifact(self):
        with self.assertRaisesRegex(ValueError, "Unknown operation"):
            self.op.run({"operation": "invalid"})
        with self.assertRaisesRegex(ValueError, "requires: offsets"):
            self.op.run({"operation": "deform_mesh", "mesh": self.mesh})
        with self.assertRaisesRegex(ValueError, "one 3D vector"):
            self.op.run({"operation": "deform_mesh", "mesh": self.mesh, "offsets": [[0, 0, 0]]})
        target = self.root / "corrupt.json"
        target.write_text("not-json", encoding="utf-8")
        self.assertEqual(self.op.eval({"edit_path": str(target)}, {})["artifact_valid"], 0.0)


if __name__ == "__main__":
    unittest.main()
