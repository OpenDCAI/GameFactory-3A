"""Split armour meshes into anatomical regions using measured landmarks.

Keep named plates intact. Classify unlabelled triangles by their Y-up centroids.
Triangles are retained whole, with their UVs and materials.
"""
from __future__ import annotations

import math
from typing import Any, Sequence

from .armour_fit import SLOTS

Vec3 = tuple[float, float, float]

#: Region name -> (armour slot, side).
REGION_SLOTS: dict[str, tuple[str, str | None]] = {
    "head": ("head", None),
    "neck": ("neck", None),
    "torso": ("torso", None),
    "waist": ("waist", None),
    "hip": ("hip", None),
    "shoulder-l": ("shoulder", "l"),
    "shoulder-r": ("shoulder", "r"),
    "upperarm-l": ("upperarm", "l"),
    "upperarm-r": ("upperarm", "r"),
    "forearm-l": ("forearm", "l"),
    "forearm-r": ("forearm", "r"),
    "hand-l": ("hand", "l"),
    "hand-r": ("hand", "r"),
    "thigh-l": ("thigh", "l"),
    "thigh-r": ("thigh", "r"),
    "shin-l": ("shin", "l"),
    "shin-r": ("shin", "r"),
    "foot-l": ("foot", "l"),
    "foot-r": ("foot", "r"),
}

#: Expected longest axis for each slot.
LONG_AXIS: dict[str, str] = {
    "head": "y", "neck": "y", "torso": "y", "waist": "y", "hip": "y",
    "shoulder": "x", "upperarm": "x", "forearm": "x", "hand": "x",
    "thigh": "y", "shin": "y", "foot": "z",
}

#: Slots sized by body girth.
WRAP_SLOTS = frozenset({"torso", "waist", "hip", "neck"})


class SegmentError(ValueError):
    """A mesh that cannot be cut into wearable pieces."""


def _unusable_for_cut(measured: dict[str, Any]) -> str | None:
    """Return a reason if measured landmarks are unsuitable for segmentation."""

    fractions = measured["fractions"]
    if fractions["shoulder_y"] < 0.50:
        return (
            f"shoulder_y={fractions['shoulder_y']:.3f} of height; "
            "a cut needs shoulders in the upper half"
        )
    if fractions["neck_y"] < 0.58:
        return (
            f"neck_y={fractions['neck_y']:.3f} of height; "
            "the helmet ate the torso"
        )
    return None


def _ctx_from_measured(asset: dict[str, Any], measured: dict[str, Any]
                       ) -> dict[str, Any]:
    """Map measured landmark fractions onto the asset's centered Y-span."""

    positions = asset["positions"]
    low = min(point[1] for point in positions)
    high = max(point[1] for point in positions)
    span = high - low

    def at_y(fraction: float) -> float:
        return low + fraction * span

    fractions = measured["fractions"]
    reach = measured["arm_reach_fraction"] * span
    shoulder_x = measured["shoulder_x_fraction"] * span
    # Use the fallback wrist fraction when the profile lacks a hand flare.
    wrist_along = measured["wrist_along_arm"]
    if wrist_along < 0.55 or wrist_along > 0.95:
        wrist_along = 0.86
    wrist_x = reach * wrist_along
    chest_y = at_y(fractions["chest_y"])
    waist_y = at_y(fractions["waist_y"])
    # Enable cape separation when the mesh extends behind the chest.
    chest_band = [
        point for point in positions
        if waist_y <= point[1] <= chest_y and abs(point[0]) < shoulder_x
    ]
    chest_zs = sorted(point[2] for point in chest_band) or [0.0]
    chest_back = chest_zs[max(0, int(0.10 * (len(chest_zs) - 1)))]
    zmin = min(point[2] for point in positions)
    drop_cape = (chest_back - zmin) > span * 0.04
    return {
        "asset": asset,
        "span": span,
        "low": low,
        "high": high,
        "has_arms": True,
        "shoulder_y": at_y(fractions["shoulder_y"]),
        "neck_y": at_y(fractions["neck_y"]),
        "neck_bottom": at_y(measured["neck_bottom_fraction"]),
        "chest_y": chest_y,
        "waist_y": waist_y,
        "hip_y": at_y(fractions["hip_y"]),
        "crotch_y": at_y(fractions["crotch_y"]),
        "knee_y": at_y(fractions["knee_y"]),
        "ankle_y": at_y(fractions["ankle_y"]),
        "shoulder_x": shoulder_x,
        "arm_reach": reach,
        "wrist_x": wrist_x,
        "elbow_x": (shoulder_x + wrist_x) / 2.0,
        "chest_back": chest_back,
        "drop_cape": drop_cape,
    }


def classify_point(point: Sequence[float], ctx: dict[str, Any]) -> str:
    """Which region a point of a T-pose mesh belongs to."""

    x, y, z = float(point[0]), float(point[1]), float(point[2])
    span = ctx["span"]
    side = "l" if x < 0.0 else "r"

    # Exclude cape triangles behind the torso and below the waist.
    if (ctx.get("drop_cape")
            and y < ctx["waist_y"]
            and y > ctx["ankle_y"]
            and z < float(ctx.get("chest_back", 0.0)) - span * 0.015
            and abs(x) < ctx["shoulder_x"] * 0.70):
        return "_cape"

    if y >= ctx["neck_y"]:
        return "head"
    if (y >= ctx["neck_bottom"]
            and abs(x) < ctx["shoulder_x"] * 0.55):
        return "neck"

    # T-pose arms lie outside the torso within the shoulder-height band.
    if (ctx.get("has_arms", True)
            and abs(x) > ctx["shoulder_x"] * 1.12
            and abs(y - ctx["shoulder_y"]) < span * 0.14):
        ax = abs(x)
        if ax > ctx["wrist_x"]:
            return f"hand-{side}"
        if ax > ctx["elbow_x"]:
            return f"forearm-{side}"
        if ax > ctx["shoulder_x"] * 1.35:
            return f"upperarm-{side}"
        return f"shoulder-{side}"

    # A-pose arms extend below the shoulder-height band.
    if (ctx.get("has_arms", True)
            and abs(x) > ctx["shoulder_x"] * 1.12
            and y < ctx["shoulder_y"]
            and y > ctx["crotch_y"]):
        ax = abs(x)
        if ax > ctx["wrist_x"]:
            return f"hand-{side}"
        if ax > ctx["elbow_x"]:
            return f"forearm-{side}"
        if ax > ctx["shoulder_x"] * 1.35:
            return f"upperarm-{side}"
        return f"shoulder-{side}"

    if y < ctx["ankle_y"] + span * 0.02:
        return f"foot-{side}"
    if y < ctx["knee_y"]:
        return f"shin-{side}"
    if y < ctx["crotch_y"]:
        return f"thigh-{side}"
    if y < ctx["hip_y"] + span * 0.03:
        return "hip"
    if y < ctx["waist_y"] + (ctx["chest_y"] - ctx["waist_y"]) * 0.25:
        return "waist"
    return "torso"


def _ensure_outward(mesh: dict[str, Any]) -> None:
    """Orient disconnected solids independently. Preserve nested cavity walls."""
    points, indices = mesh["positions"], mesh["indices"]
    islands = _islands(mesh, range(0, len(indices), 3))
    bounds = [_bounds(mesh, island) for island in islands] if len(islands) > 1 else []
    for index, island in enumerate(islands):
        volume = 0.0
        for offset in island:
            a, b, c = (points[i] for i in indices[offset:offset + 3])
            volume += _dot3(a, _cross3(b, c))
        if volume >= 0:
            continue
        if bounds:
            box = bounds[index]
            if any(all(lo < a and b < hi for (lo, hi), (a, b) in zip(outer, box))
                   for outer in bounds):
                continue
        vertices = set()
        for offset in island:
            indices[offset + 1], indices[offset + 2] = indices[offset + 2], indices[offset + 1]
            vertices.update(indices[offset:offset + 3])
        for i in vertices:
            mesh["normals"][i] = tuple(-v for v in mesh["normals"][i])


def _dot3(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross3(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm3(vector: Sequence[float]) -> Vec3:
    length = math.sqrt(_dot3(vector, vector)) or 1.0
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def _principal_axis(points: Sequence[Vec3]) -> Vec3:
    """Largest-variance direction of ``points``, via power iteration."""

    count = len(points)
    if count < 8:
        return (1.0, 0.0, 0.0)
    mx = sum(p[0] for p in points) / count
    my = sum(p[1] for p in points) / count
    mz = sum(p[2] for p in points) / count
    cxx = cyy = czz = cxy = cxz = cyz = 0.0
    for x, y, z in points:
        x, y, z = x - mx, y - my, z - mz
        cxx += x * x
        cyy += y * y
        czz += z * z
        cxy += x * y
        cxz += x * z
        cyz += y * z
    inv = 1.0 / count
    cov = (
        (cxx * inv, cxy * inv, cxz * inv),
        (cxy * inv, cyy * inv, cyz * inv),
        (cxz * inv, cyz * inv, czz * inv),
    )
    # Seed the power iteration on the largest-variance axis.
    if cyy >= cxx and cyy >= czz:
        axis = (0.0, 1.0, 0.0)
    elif czz >= cxx and czz >= cyy:
        axis = (0.0, 0.0, 1.0)
    else:
        axis = (1.0, 0.0, 0.0)
    for _ in range(24):
        nx = cov[0][0] * axis[0] + cov[0][1] * axis[1] + cov[0][2] * axis[2]
        ny = cov[1][0] * axis[0] + cov[1][1] * axis[1] + cov[1][2] * axis[2]
        nz = cov[2][0] * axis[0] + cov[2][1] * axis[1] + cov[2][2] * axis[2]
        axis = _norm3((nx, ny, nz))
    return axis


def _rotation_mapping(src: Vec3, dst: Vec3) -> tuple[Vec3, Vec3, Vec3]:
    """Rodrigues rotation that maps unit ``src`` onto unit ``dst``."""

    a = _norm3(src)
    b = _norm3(dst)
    cosine = _dot3(a, b)
    if cosine > 0.9995:
        return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    if cosine < -0.9995:
        ortho = (1.0, 0.0, 0.0) if abs(a[0]) < 0.9 else (0.0, 1.0, 0.0)
        axis = _norm3(_cross3(a, ortho))
        return (
            (2 * axis[0] * axis[0] - 1.0, 2 * axis[0] * axis[1],
             2 * axis[0] * axis[2]),
            (2 * axis[1] * axis[0], 2 * axis[1] * axis[1] - 1.0,
             2 * axis[1] * axis[2]),
            (2 * axis[2] * axis[0], 2 * axis[2] * axis[1],
             2 * axis[2] * axis[2] - 1.0),
        )
    v = _cross3(a, b)
    k = 1.0 / (1.0 + cosine)
    vx00, vx01, vx02 = 0.0, -v[2], v[1]
    vx10, vx11, vx12 = v[2], 0.0, -v[0]
    vx20, vx21, vx22 = -v[1], v[0], 0.0
    s00 = vx00 * vx00 + vx01 * vx10 + vx02 * vx20
    s01 = vx00 * vx01 + vx01 * vx11 + vx02 * vx21
    s02 = vx00 * vx02 + vx01 * vx12 + vx02 * vx22
    s10 = vx10 * vx00 + vx11 * vx10 + vx12 * vx20
    s11 = vx10 * vx01 + vx11 * vx11 + vx12 * vx21
    s12 = vx10 * vx02 + vx11 * vx12 + vx12 * vx22
    s20 = vx20 * vx00 + vx21 * vx10 + vx22 * vx20
    s21 = vx20 * vx01 + vx21 * vx11 + vx22 * vx21
    s22 = vx20 * vx02 + vx21 * vx12 + vx22 * vx22
    return (
        (1.0 + vx00 + s00 * k, vx01 + s01 * k, vx02 + s02 * k),
        (vx10 + s10 * k, 1.0 + vx11 + s11 * k, vx12 + s12 * k),
        (vx20 + s20 * k, vx21 + s21 * k, 1.0 + vx22 + s22 * k),
    )


def _apply_linear(matrix: tuple[Vec3, Vec3, Vec3], vector: Sequence[float]
                  ) -> Vec3:
    return (
        matrix[0][0] * vector[0] + matrix[0][1] * vector[1]
        + matrix[0][2] * vector[2],
        matrix[1][0] * vector[0] + matrix[1][1] * vector[1]
        + matrix[1][2] * vector[2],
        matrix[2][0] * vector[0] + matrix[2][1] * vector[1]
        + matrix[2][2] * vector[2],
    )


def align_limb_piece(mesh: dict[str, Any], slot: str, side: str | None
                     ) -> dict[str, Any]:
    """Rotate an arm cut so its principal axis matches the T-pose bone."""

    if LONG_AXIS.get(slot) != "x":
        return mesh
    positions: list[Vec3] = list(mesh["positions"])
    if len(positions) < 8:
        return mesh
    axis = _principal_axis(positions)
    outward = -1.0 if side == "l" else 1.0
    target = (outward, 0.0, 0.0)
    if _dot3(axis, target) < 0.0:
        axis = (-axis[0], -axis[1], -axis[2])
    if _dot3(axis, target) > 0.90:
        return mesh
    rotation = _rotation_mapping(axis, target)
    cx = sum(p[0] for p in positions) / len(positions)
    cy = sum(p[1] for p in positions) / len(positions)
    cz = sum(p[2] for p in positions) / len(positions)
    centre = (cx, cy, cz)
    mesh["positions"] = [
        tuple(
            centre[axis_i] + value
            for axis_i, value in enumerate(
                _apply_linear(rotation, (
                    p[0] - centre[0], p[1] - centre[1], p[2] - centre[2],
                ))
            )
        )
        for p in positions
    ]
    mesh["normals"] = [
        _norm3(_apply_linear(rotation, n)) for n in mesh["normals"]
    ]
    mesh["aligned"] = True
    return mesh


def _bounds(mesh: dict[str, Any], offsets: Sequence[int]) -> list[tuple[float, float]]:
    points = mesh["positions"]
    vertices = {i for start in offsets for i in mesh["indices"][start:start + 3]}
    return [(min(points[i][axis] for i in vertices), max(points[i][axis] for i in vertices))
            for axis in range(3)]


def _islands(asset: dict[str, Any], offsets: Sequence[int]) -> list[list[int]]:
    """Group triangles sharing edges, including edges split at UV seams."""
    keys = {}
    vertices = []
    for point in asset["positions"]:
        key = tuple(round(v, 7) for v in point)
        vertices.append(keys.setdefault(key, len(keys)))
    indices = asset["indices"]
    parent = {i: i for i in offsets}

    def root(i: int) -> int:
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owners = {}
    for i in offsets:
        a, b, c = (vertices[j] for j in indices[i:i + 3])
        for u, v in ((a, b), (b, c), (c, a)):
            if u != v:
                other = owners.setdefault((min(u, v), max(u, v)), i)
                parent[root(i)] = root(other)
    groups: dict[int, list[int]] = {}
    for i in offsets:
        groups.setdefault(root(i), []).append(i)
    return list(groups.values())


def _close_surface(mesh: dict[str, Any]) -> bool:
    """Give a single open, oriented surface a thin inner wall along its normal."""
    points, faces = mesh["positions"], mesh["indices"]
    keys = [tuple(round(v, 7) for v in point) for point in points]
    edges = {}
    normals = {}
    for i in range(0, len(faces), 3):
        a, b, c = faces[i:i + 3]
        if len({keys[a], keys[b], keys[c]}) < 3:
            continue
        ab = tuple(y - x for x, y in zip(points[a], points[b]))
        ac = tuple(y - x for x, y in zip(points[a], points[c]))
        normal = _cross3(ab, ac)
        for u, v in ((a, b), (b, c), (c, a)):
            old = normals.get(keys[u], (0, 0, 0))
            normals[keys[u]] = tuple(x + y for x, y in zip(old, normal))
            edge = keys[u], keys[v]
            reverse = keys[v], keys[u]
            if edge in edges or (reverse in edges and edges[reverse] is None):
                raise SegmentError(f"{mesh['region']}: inconsistent or non-manifold edges. "
                                   "Check the source or use segment_armour=False.")
            if reverse in edges:
                edges[reverse] = None
            else:
                edges[edge] = (u, v)

    rim = [edge for edge in edges.values() if edge is not None]
    if not rim:
        return False
    if (len({keys[a] for a, _ in rim}) != len(rim)
            or len(_islands(mesh, range(0, len(faces), 3))) != 1):
        raise SegmentError(f"{mesh['region']}: cannot safely thicken disconnected or "
                           "branching surfaces. Separate the plates or use segment_armour=False.")

    # One offset per geometric vertex keeps seams welded across UV splits.
    depth = max(max(axis) - min(axis) for axis in zip(*points)) * 0.01
    n = len(points)
    inner = []
    for point, key in zip(points, keys):
        if key not in normals or not any(normals[key]):
            raise SegmentError(f"{mesh['region']}: degenerate surface has no offset direction")
        inner.append(tuple(x - depth * d for x, d in zip(point, _norm3(normals[key]))))
    points.extend(inner)
    mesh["normals"].extend([tuple(-v for v in normal) for normal in mesh["normals"]])
    mesh["uvs"] *= 2
    runs = mesh["material_runs"]
    runs.extend([{**run, "start": run["start"] + len(faces)} for run in runs])
    faces.extend([v + n for i in range(0, len(faces), 3) for v in faces[i:i + 3][::-1]])
    runs.append({"start": len(faces), "count": len(rim) * 6, "material": None})
    # The rim is a hard edge. Reusing the front and back normals here
    # interpolates opposite vectors through zero across the side wall.
    for a, b in rim:
        for triangle in ((b, a, a + n), (b, a + n, b + n)):
            u, v, w = (points[i] for i in triangle)
            normal = _norm3(_cross3(tuple(y - x for x, y in zip(u, v)),
                                   tuple(y - x for x, y in zip(u, w))))
            start = len(points)
            points.extend((u, v, w))
            mesh["normals"].extend([normal] * 3)
            mesh["uvs"].extend([(0.0, 0.0)] * 3)
            faces.extend((start, start + 1, start + 2))
    mesh["triangles"] = len(faces) // 3
    return True


def segment_mesh(
    source: str,
    *,
    trim: Sequence[float] | None = None,
    min_triangles: int = 8,
    regions: Sequence[str] | None = None,
    guide: str | None = None,
    info: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return region meshes with positions, normals, UVs, indices and triangle counts.

    Omit regions below ``min_triangles``. If source landmarks are unusable,
    apply ``guide`` landmark fractions to the source Y-span; fail without a guide.
    """

    from models.common.glb_writer import load_mesh_asset, select_triangles
    from . import figure_fit

    asset = load_mesh_asset(source, trim)
    # A closed plate can span multiple anatomical bands. Cutting its sides
    # independently from its caps would turn one solid into several open shells.
    groups: dict[str, list[int]] = {}
    unlabelled: list[int] = []
    for run in asset["material_runs"]:
        name = str(run.get("name") or "").lower().removeprefix("plate-").removeprefix("armour-")
        offsets = range(run["start"], run["start"] + run["count"], 3)
        if name in REGION_SLOTS:
            groups.setdefault(name, []).extend(offsets)
        else:
            unlabelled.extend(offsets)

    cut_guide = "nodes"
    if unlabelled and (regions is None or not set(regions).issubset(groups)):
        try:
            measured = figure_fit.measure_figure(source, trim=trim)
            reason = _unusable_for_cut(measured)
            if reason:
                raise SegmentError(reason)
            cut_guide = "armour"
        except ValueError as exc:
            if not guide:
                raise SegmentError(f"{source}: {exc}") from exc
            measured = figure_fit.measure_figure(guide)
            cut_guide = "body"
            if info is not None:
                info["cut_guide_reason"] = str(exc)

        ctx = _ctx_from_measured(asset, measured)
        positions, indices = asset["positions"], asset["indices"]
        for island in _islands(asset, unlabelled):
            # Keep individual shells intact, even when the asset lost its node names.
            bounds = _bounds(asset, island)
            if max(hi - lo for lo, hi in bounds) < ctx["span"] * 0.45:
                centre = tuple((lo + hi) / 2 for lo, hi in bounds)
                region = classify_point(centre, ctx)
                if region == "waist" and centre[1] < (ctx["hip_y"] + ctx["waist_y"]) / 2:
                    region = "hip"
                groups.setdefault(region, []).extend(island)
                continue
            for offset in island:
                corners = indices[offset:offset + 3]
                centroid = tuple(sum(positions[i][axis] for i in corners) / 3
                                 for axis in range(3))
                groups.setdefault(classify_point(centroid, ctx), []).append(offset)

    if info is not None:
        info["cut_guide"] = cut_guide
        info["stripped_cape_triangles"] = len(groups.get("_cape", ()))
        info["drop_cape"] = bool(info["stripped_cape_triangles"])
    wanted = set(regions) if regions is not None else set(REGION_SLOTS)
    unknown = wanted - set(REGION_SLOTS)
    if unknown:
        raise SegmentError(
            f"unknown region(s) {sorted(unknown)}. "
            f"Known: {sorted(REGION_SLOTS)}"
        )

    pieces: dict[str, dict[str, Any]] = {}
    for region in sorted(wanted.intersection(groups)):
        if not groups[region] or len(groups[region]) < min_triangles:
            continue
        extracted = select_triangles(asset, sorted(groups[region]))
        extracted["region"] = region
        extracted["slot"], extracted["side"] = REGION_SLOTS[region]
        if _close_surface(extracted) and info is not None:
            info.setdefault("thickened", []).append(region)
        _ensure_outward(extracted)
        align_limb_piece(extracted, extracted["slot"], extracted["side"])
        points = extracted["positions"]
        spans = [max(p[i] for p in points) - min(p[i] for p in points) for i in range(3)]
        extracted["long_axis"] = "xyz"[spans.index(max(spans))]
        pieces[region] = extracted

    if not pieces:
        raise SegmentError(
            f"{source}: no region held {min_triangles} triangles. "
            "The mesh is too coarse to cut, or it is not a standing figure."
        )
    return pieces


def write_segments(
    pieces: dict[str, dict[str, Any]],
    out_dir: str,
    *,
    material: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Write each segmented piece as a GLB and return region -> path."""

    from pathlib import Path

    from models.common.glb_writer import write_raw_mesh_glb
    from ..compose import DEFAULT_MATERIALS

    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}
    steel = material or DEFAULT_MATERIALS["steel"]
    for region, mesh in pieces.items():
        used = {run["material"] for run in mesh.get("material_runs", ())} - {None}
        textured = mesh.get("has_uvs") and any(
            i in used and entry and (entry.get("image") or entry.get("mrImage"))
            for i, entry in enumerate(mesh.get("materials") or ())
        )
        keep_materials = textured or (material is None and len(used) > 1)
        written[region] = write_raw_mesh_glb(
            mesh, directory / f"{region}.glb",
            name=region, material=None if keep_materials else steel,
        )
    return written


def piece_span(slot: str, landmarks: dict[str, Any], source: str,
               *, clearance: float = 1.08) -> float:
    """Compute piece span in metres from body girth or limb length."""

    from .armour_fit import span_to_wrap

    height = landmarks["height"]
    if slot in WRAP_SLOTS:
        girth = {
            "torso": {"x": landmarks["chest_width"], "z": landmarks["chest_depth"]},
            "waist": {"x": landmarks["waist_width"], "z": landmarks["waist_depth"]},
            "hip": {"x": landmarks["hip_width"], "z": landmarks["hip_depth"]},
            "neck": {"x": landmarks["neck_width"], "z": landmarks["neck_depth"]},
        }[slot]
        # Clamp girth estimates that include the wingspan.
        girth = {
            "x": min(float(girth["x"]), height * 0.38),
            "z": min(float(girth["z"]), height * 0.28),
        }
        return min(span_to_wrap(source, girth=girth, clearance=clearance),
                   height * 0.45)

    lengths = {
        "head": landmarks["height"] - landmarks["neck_y"],
        "shin": landmarks["knee_y"] - landmarks["ankle_y"],
        "thigh": landmarks["crotch_y"] - landmarks["knee_y"],
        "foot": max(landmarks.get("foot_height", 0.0), landmarks["ankle_y"]),
        "upperarm": abs(landmarks["elbow_x"] - landmarks["shoulder_x"]),
        "forearm": abs(landmarks["wrist_x"] - landmarks["elbow_x"]),
        "hand": min(0.12, max(0.08, abs(landmarks["arm_reach"] - landmarks["wrist_x"]))),
        "shoulder": max(0.10, landmarks["shoulder_x"] * 0.9),
    }
    span = float(lengths[slot])
    if span <= 0.02:
        raise SegmentError(
            f"slot {slot!r} has a {span:.4f} m span on this figure; "
            "a plate that small vanishes."
        )
    return span


# Check region slots at import time.
_MISSING_SLOTS = sorted({
    slot for slot, _side in REGION_SLOTS.values() if slot not in SLOTS
})
if _MISSING_SLOTS:
    raise RuntimeError(
        f"segment.REGION_SLOTS names slots armour_fit does not have: "
        f"{_MISSING_SLOTS}"
    )
