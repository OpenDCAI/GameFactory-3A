"""Run from the repository root: python test/test_3d_object_compose.py.

Build a rigid body + armour + weapon preview. Edit CONFIG below to use your
own assets. This example does not test skinned clothing or cloth simulation.
"""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from models.common.glb_utils import glb_json_chunk, glb_triangle_count, read_glb_mesh
from models.common.glb_writer import load_mesh_asset, select_triangles, write_raw_mesh_glb
from operators.gen_3d_object.operator import Gen3DObjectOperator
from operators.gen_3d_object.funcs.code.code_asset import check_windings
from operators.gen_3d_object.funcs.code.code_asset_templates.human_template import segment, synth

OUTPUT_DIR = Path("test_data/outputs/compose_demo")
USE_DEMO_ASSETS = True
# Positions and lengths are metres; rotations are XYZ degrees in Y-up space.
CONFIG = {
    "body": "test_data/inputs/character.glb",
    "armour": "test_data/inputs/armour.glb",
    "height_metres": 1.75,
    "subject": "character with armour and sword",
    # Set True to fit the shell as separate pieces.
    "segment_armour": False,
    "socket_definitions": {
        "weapon_hand": {"slot": "hand", "side": "r", "bone": "RightHand"},
        "back": {"slot": "torso", "offset": [0, 0.04, -0.08], "bone": "Chest"},
    },
    # Optional overrides for measured slot placement.
    "slot_definitions": {},
    "grip_templates": {
        "sword": {"socket": "weapon_hand", "length": 0.9,
                  "rotation": [0, 0, -90], "offset": [0.04, 0, 0.02],
                  "long_axis": "x"},
    },
    "weapons": [{"id": "weapon-sword", "kind": "sword",
                 "source": "test_data/inputs/sword.glb"}],
}
# Set False for previews of external meshes that still need source review.
STRICT = True


def test_compose() -> None:
    config = {**CONFIG, "weapons": [dict(weapon) for weapon in CONFIG["weapons"]]}
    if USE_DEMO_ASSETS:
        library = synth.write_library(str(OUTPUT_DIR / "inputs"))
        config.update(body=library["bodies"]["nominal"],
                      armour=library["armours"]["short_plate"])
        config["weapons"][0]["source"] = library["weapons"]["sword"]

    operator = Gen3DObjectOperator(model=None, output_dir=str(OUTPUT_DIR))
    result = operator.run({"task_id": "compose_demo", "compose": config, "strict": STRICT})
    assert result.get("glb_path"), result.get("warnings")
    doc = glb_json_chunk(Path(result["glb_path"]).read_bytes())
    names = {node.get("name") for node in doc["nodes"]}
    expected = {"figure", *(w["id"] for w in config["weapons"])}
    if config.get("armour") and not config["segment_armour"]:
        expected.add("armour-whole")
    assert expected <= names, names
    records = json.loads(Path(result["compose"]["sockets_path"]).read_text())
    assert {row["id"] for row in records} == set(config["socket_definitions"])
    for row in records:
        assert row.get("bone") == config["socket_definitions"][row["id"]].get("bone")
    for warning in result.get("warnings", []):
        print(f"Warning: {warning}")
    print(f"Compose passed: {OUTPUT_DIR / 'compose_demo.glb'}")
    print(f"Report: {OUTPUT_DIR / 'compose_demo_compose/report.json'}")


def test_segmented_compose() -> None:
    """Fit all six combinations in one directory, including repeated paths."""
    with TemporaryDirectory() as directory:
        library = synth.write_library(str(Path(directory) / "inputs"))
        operator = Gen3DObjectOperator(model=None, output_dir=directory)
        for body in library["bodies"].values():
            fits = set()
            for armour in library["armours"].values():
                config = {"body": body, "height_metres": 1.75, "armour": armour,
                          "socket_definitions": {"mount": {"at": [0, 0.2, 0]}}}
                result = operator.run({"task_id": "segmented", "compose": config})
                assert result["spec_ok"], result.get("warnings")
                report = result["compose"]
                assert report["segmented"] and report["validation"]["ok"]
                assert report["cut_guide"] == "nodes" and not report["thickened"]
                assert sum(report["segments"].values()) == glb_triangle_count(Path(armour).read_bytes())
                assert report["segments"].keys() == report["segment_paths"].keys()
                marks = report["landmarks"]
                assert 0.08 < marks["neck_width"] < 0.12
                assert 0.28 < marks["chest_width"] < 0.46
                assert 0 < marks["shoulder_x"] < marks["wrist_x"] < marks["arm_reach"]

                doc = glb_json_chunk(Path(result["glb_path"]).read_bytes())
                nodes = {node["name"]: node for node in doc["nodes"]}
                assert "armour-whole" not in nodes
                parts = {p["id"]: p for p in doc["extras"]["gamefactory3a"]["spec"]["parts"]}
                mount_y = parts["figure"]["at"][1] + report["sockets"][0]["at"][1]
                assert abs(mount_y - (config["height_metres"] / 2 + 0.2)) < 1e-6
                fits.add(tuple(tuple(parts["armour-" + key]["size"])
                               for key in sorted(report["segments"])))
                for region, count in report["segments"].items():
                    data = Path(report["segment_paths"][region]).read_bytes()
                    assert glb_triangle_count(data) == count
                    name = "armour-" + region
                    mesh = doc["meshes"][nodes[name]["mesh"]]
                    assert sum(doc["accessors"][p["indices"]]["count"]
                               for p in mesh["primitives"]) == 3 * count
                    target = parts["figure" if region == "torso" else "figure-" + region]
                    assert parts[name]["at"] == target["at"]
                    assert all(b <= a <= b * 1.1 for a, b in zip(parts[name]["size"], target["size"]))
            assert len(fits) == len(library["armours"]), "distinct shells collapsed to one fit"


def test_imported_armour() -> None:
    """Losing node labels must not slice separate shells or grant them provenance."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        library = synth.write_library(str(root / "inputs"))
        operator = Gen3DObjectOperator(model=None, output_dir=directory)
        body = library["bodies"]["nominal"]
        original = Path(library["armours"]["short_plate"]).read_bytes()
        armour = write_raw_mesh_glb(read_glb_mesh(original), root / "shell.glb", name="shell")
        config = {"body": body, "armour": armour, "height_metres": 1.75}
        result = operator.run({"task_id": "imported", "compose": config})
        assert result["spec_ok"], result.get("warnings")
        assert sum(result["compose"]["segments"].values()) == glb_triangle_count(original)
        winding = next(g for g in result["gates"]["reports"] if g["gate"] == "windings")
        assert not winding["unclosed_generated"] and not winding["inverted"]
        doc = glb_json_chunk(Path(result["glb_path"]).read_bytes())
        parts = {p["id"]: p for p in doc["extras"]["gamefactory3a"]["spec"]["parts"]}
        for region in ("torso", "hand-l", "hand-r"):
            target = parts["figure" if region == "torso" else "figure-" + region]
            assert parts["armour-" + region]["at"] == target["at"]

        # A modified file with stale embedded primitives must remain an external mesh.
        edited = root / "edited.glb"
        data = bytearray(Path(body).read_bytes())
        data[data.index(b"BIN\x00") + 4] ^= 1
        edited.write_bytes(data)
        config["body"] = str(edited)
        blocked = operator.run({"task_id": "unverified", "compose": config})
        assert blocked["compose"]["body_primitives"] == 0 and not blocked["glb_path"]
        assert any(g["gate"] == "provenance" and not g["ok"] for g in blocked["gates"]["reports"])


def test_segment_materials() -> None:
    """The top of a two-material mesh uses the second material after a cut."""
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d494844520000000100000001080200000090"
        "7753de0000000c4944415408d763f8cfc000000301010018dd8db0000000"
        "0049454e44ae426082"
    )
    points = [(0, 0), (1, 0), (1, 1), (0, 1), (0.5, 0.5)]
    fan = [0, 1, 4, 1, 2, 4, 2, 3, 4, 3, 0, 4]
    mesh = {
        "positions": [(x, y + dy, 0) for dy in (0, 2) for x, y in points],
        "normals": [(0, 0, 1)] * 10, "uvs": points * 2, "has_uvs": True,
        "indices": fan + [i + 5 for i in fan],
        "materials": [{}, {"mrImage": png, "mrMimeType": "image/png"}],
        "material_runs": [{"start": 0, "count": 12, "material": 0},
                          {"start": 12, "count": 12, "material": 1}],
    }
    with TemporaryDirectory() as directory:
        pieces = {"top": select_triangles(mesh, range(12, 24, 3)),
                  "bottom": select_triangles(mesh, range(0, 12, 3))}
        paths = segment.write_segments(pieces, directory)
        top = read_glb_mesh(Path(paths["top"]).read_bytes())
        assert top["low"] == (0, 2, 0) and top["high"] == (1, 3, 0)
        assert top["uvs"] == pieces["top"]["uvs"]
        assert top["materials"][top["material_runs"][0]["material"]]["mrImage"] == png
        bottom = read_glb_mesh(Path(paths["bottom"]).read_bytes())
        assert bottom["materials"][0]["metallic"] == 1.0

        source = segment.write_segments({"both": mesh}, directory)["both"]
        trimmed = load_mesh_asset(source, trim=(0.5, 1.0))
        assert trimmed["triangles"] == 4
        assert trimmed["materials"][trimmed["material_runs"][0]["material"]]["mrImage"] == png
        segment.write_segments({"both": pieces["bottom"]}, directory)
        assert load_mesh_asset(source, trim=(0.5, 1.0))["triangles"] == 1

        # A single planar plate needs a back and rim to enclose a volume.
        panel = segment.write_segments({"torso": pieces["top"]}, directory)["torso"]
        info = {}
        plate = segment.segment_mesh(panel, min_triangles=4, info=info)["torso"]
        assert info["thickened"] == ["torso"] and plate["triangles"] == 16
        for index in plate["indices"][-24:]:
            assert abs(plate["normals"][index][2]) < 1e-6  # Side walls face out in XY.
        assert max(p[2] for p in plate["positions"]) > min(p[2] for p in plate["positions"])
        repaired = segment.write_segments({"torso": plate}, directory)["torso"]
        winding = check_windings({"parts": [
            {"id": "panel", "kind": "mesh", "source": repaired, "at": [0, 0, 0], "size": [1] * 3},
        ]})
        assert winding["ok"] and not winding["unclosed_generated"], winding

        disconnected = segment.write_segments({"torso": mesh}, directory)["torso"]
        try:
            segment.segment_mesh(disconnected)
        except segment.SegmentError as exc:
            assert "disconnected" in str(exc)
        else:
            raise AssertionError("Two separate open panels must not pass as a closed plate")


def test_untextured_panel() -> None:
    """A two-triangle plate keeps both colours and needs no UV channel."""
    mesh = {
        "positions": [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        "normals": [(0, 0, 1)] * 4, "indices": [0, 1, 2, 0, 2, 3],
        "materials": [{"baseColor": [1, 0, 0, 1]}, {"baseColor": [0, 1, 0, 1]}],
        "material_runs": [{"start": 0, "count": 3, "material": 0},
                          {"start": 3, "count": 3, "material": 1}],
    }
    with TemporaryDirectory() as directory:
        src = write_raw_mesh_glb(mesh, Path(directory) / "panel.glb", name="torso")
        pieces = segment.segment_mesh(src, min_triangles=2)
        paths = segment.write_segments(pieces, directory)
        panel = read_glb_mesh(Path(paths["torso"]).read_bytes())
        assert not panel["has_uvs"] and panel["triangles"] == 12
        colours = [panel["materials"][r["material"]]["baseColor"]
                   for r in panel["material_runs"][:2]]
        assert colours == [m["baseColor"] for m in mesh["materials"]]


if __name__ == "__main__":
    test_compose()
    test_segmented_compose()
    test_imported_armour()
    test_segment_materials()
    test_untextured_panel()
