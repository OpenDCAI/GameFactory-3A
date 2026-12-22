"""Measure meshes and optimise embedded textures before staging scene props."""

from __future__ import annotations

import io
import json
import struct
from pathlib import Path
from typing import Any


def _glb_bounds(path: Path) -> dict[str, list[float]] | None:
    """World-space AABB of a GLB, from accessor min/max and node transforms.

    Reading the accessor bounds glTF already stores beats decoding vertex
    buffers, and walking the node tree beats assuming identity transforms
    — a service that emits ``scale: [0.01, 0.01, 0.01]`` on the root would
    otherwise report a prop a hundred times too big. Pure stdlib on
    purpose: staging must not need trimesh on the machine that runs it.
    """

    from models.common.glb_utils import glb_json_chunk

    data = path.read_bytes()
    try:
        gltf = glb_json_chunk(data)
    except Exception:  # pragma: no cover - non-GLB input
        return None

    accessors = gltf.get("accessors") or []
    meshes = gltf.get("meshes") or []
    nodes = gltf.get("nodes") or []

    def matrix_of(node: dict[str, Any]) -> list[float]:
        if node.get("matrix"):
            return [float(v) for v in node["matrix"]]
        tx, ty, tz = node.get("translation") or (0.0, 0.0, 0.0)
        qx, qy, qz, qw = node.get("rotation") or (0.0, 0.0, 0.0, 1.0)
        sx, sy, sz = node.get("scale") or (1.0, 1.0, 1.0)
        # Column-major, as glTF stores it.
        r00 = 1 - 2 * (qy * qy + qz * qz)
        r01 = 2 * (qx * qy + qz * qw)
        r02 = 2 * (qx * qz - qy * qw)
        r10 = 2 * (qx * qy - qz * qw)
        r11 = 1 - 2 * (qx * qx + qz * qz)
        r12 = 2 * (qy * qz + qx * qw)
        r20 = 2 * (qx * qz + qy * qw)
        r21 = 2 * (qy * qz - qx * qw)
        r22 = 1 - 2 * (qx * qx + qy * qy)
        return [
            r00 * sx, r01 * sx, r02 * sx, 0.0,
            r10 * sy, r11 * sy, r12 * sy, 0.0,
            r20 * sz, r21 * sz, r22 * sz, 0.0,
            float(tx), float(ty), float(tz), 1.0,
        ]

    def multiply(a: list[float], b: list[float]) -> list[float]:
        out = [0.0] * 16
        for column in range(4):
            for row in range(4):
                out[column * 4 + row] = sum(
                    a[k * 4 + row] * b[column * 4 + k] for k in range(4)
                )
        return out

    def transform(m: list[float], point: tuple[float, float, float]):
        x, y, z = point
        return (
            m[0] * x + m[4] * y + m[8] * z + m[12],
            m[1] * x + m[5] * y + m[9] * z + m[13],
            m[2] * x + m[6] * y + m[10] * z + m[14],
        )

    identity = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    seen = 0

    def visit(index: int, parent: list[float]) -> None:
        nonlocal seen
        if index < 0 or index >= len(nodes):
            return
        node = nodes[index]
        world = multiply(parent, matrix_of(node))
        mesh_index = node.get("mesh")
        if isinstance(mesh_index, int) and 0 <= mesh_index < len(meshes):
            for primitive in meshes[mesh_index].get("primitives") or []:
                accessor_index = (primitive.get("attributes") or {}).get("POSITION")
                if not isinstance(accessor_index, int):
                    continue
                accessor = accessors[accessor_index]
                low, high = accessor.get("min"), accessor.get("max")
                if not (low and high):
                    continue
                for cx in (low[0], high[0]):
                    for cy in (low[1], high[1]):
                        for cz in (low[2], high[2]):
                            wx, wy, wz = transform(world, (cx, cy, cz))
                            for axis, value in enumerate((wx, wy, wz)):
                                lo[axis] = min(lo[axis], value)
                                hi[axis] = max(hi[axis], value)
                            seen += 1
        for child in node.get("children") or []:
            visit(int(child), world)

    scenes = gltf.get("scenes") or []
    roots = (
        scenes[int(gltf.get("scene", 0))].get("nodes")
        if scenes
        else range(len(nodes))
    )
    for root in roots or []:
        visit(int(root), identity)

    if seen == 0:
        return None
    return {
        "min": [round(v, 6) for v in lo],
        "max": [round(v, 6) for v in hi],
        "size": [round(hi[i] - lo[i], 6) for i in range(3)],
        "center": [round((hi[i] + lo[i]) / 2, 6) for i in range(3)],
    }


def _split_glb(data: bytes) -> tuple[dict[str, Any], bytes]:
    """Return ``(json, bin)`` for a binary glTF container."""

    magic, _version, total = struct.unpack("<III", data[:12])
    if magic != 0x46546C67:
        raise ValueError("not a GLB container")
    offset = 12
    document: dict[str, Any] | None = None
    binary = b""
    while offset < total:
        length, kind = struct.unpack("<II", data[offset : offset + 8])
        chunk = data[offset + 8 : offset + 8 + length]
        if kind == 0x4E4F534A:
            document = json.loads(chunk.decode("utf-8"))
        elif kind == 0x004E4942:
            binary = chunk
        offset += 8 + length + ((-length) % 4)
    if document is None:
        raise ValueError("GLB has no JSON chunk")
    return document, binary


def _pack_glb(document: dict[str, Any], binary: bytes) -> bytes:
    json_chunk = json.dumps(document, separators=(",", ":")).encode("utf-8")
    json_chunk += b" " * ((-len(json_chunk)) % 4)
    binary = binary + b"\x00" * ((-len(binary)) % 4)
    total = 12 + 8 + len(json_chunk) + (8 + len(binary) if binary else 0)
    out = bytearray()
    out += struct.pack("<III", 0x46546C67, 2, total)
    out += struct.pack("<II", len(json_chunk), 0x4E4F534A) + json_chunk
    if binary:
        out += struct.pack("<II", len(binary), 0x004E4942) + binary
    return bytes(out)


def optimise(
    path: Path,
    *,
    max_texture: int = 1024,
    # 92, not 88. Both services already deliver JPEG, so a resize is a
    # *second* lossy generation, and that is where visible artifacts come
    # from. The extra quality costs about 15% of the bytes and removes it.
    jpeg_quality: int = 92,
) -> dict[str, Any]:
    """Shrink a generated GLB's embedded textures, in place.

    Meshy and Tripo both return 2048² PBR sets, which is right for a
    render and wrong for a browser: one tree arrives as 9 MB and a
    dressed forest is a 60 MB download before the first frame. Halving
    each axis is a 4x saving that is invisible on scenery seen at ten
    metres, and it is the difference between a game that starts and a
    game that appears to hang.

    Two details make this safe to do generically:

    * every ``bufferView`` is rewritten in order with recomputed offsets,
      so accessors — which address data *relative to their view* — stay
      valid without being touched;
    * an all-black emissive map (which is what these services emit for
      anything that does not actually glow) is reduced to a stub and its
      ``emissiveFactor`` zeroed, removing a full-size texture *and* the
      self-lit look that comes from ``emissiveFactor: [1, 1, 1]``.

    Returns a summary. A file that is not a GLB, or has no embedded
    images, is left untouched rather than rejected — this is an
    optimisation, and it must never be the reason an asset is lost.
    """

    from PIL import Image

    original = path.read_bytes()
    try:
        document, binary = _split_glb(original)
    except Exception:  # pragma: no cover - non-GLB input
        return {"optimised": False, "reason": "not a GLB"}

    images = document.get("images") or []
    views = document.get("bufferViews") or []
    if not images or not views:
        return {"optimised": False, "reason": "no embedded images"}

    # bufferView index -> replacement bytes.
    replacements: dict[int, bytes] = {}
    emissive_views: set[int] = set()
    data_images = _non_colour_images(document)
    for index, image in enumerate(images):
        view_index = image.get("bufferView")
        if not isinstance(view_index, int):
            continue
        view = views[view_index]
        start = int(view.get("byteOffset", 0))
        payload = binary[start : start + int(view["byteLength"])]
        try:
            picture = Image.open(io.BytesIO(payload))
            picture.load()
        except Exception:  # pragma: no cover - unreadable image
            continue

        # An emissive slot that is uniformly black carries no information.
        is_emissive = any(
            (material.get("emissiveTexture") or {}).get("index") is not None
            and _texture_image(document, material["emissiveTexture"]["index"])
            == index
            for material in document.get("materials") or []
        )
        extrema = picture.convert("L").getextrema()
        if is_emissive and extrema[1] <= 8:
            emissive_views.add(view_index)
            stub = Image.new("RGB", (4, 4), (0, 0, 0))
            buffer = io.BytesIO()
            stub.save(buffer, format="JPEG", quality=70)
            replacements[view_index] = buffer.getvalue()
            continue

        longest = max(picture.size)
        if longest <= max_texture:
            continue
        ratio = max_texture / longest
        resized = picture.resize(
            (max(1, round(picture.width * ratio)), max(1, round(picture.height * ratio))),
            Image.LANCZOS,
        )
        buffer = io.BytesIO()
        # Preserve the *source's* format class rather than choosing one by
        # slot. A normal, roughness or occlusion map is data — its channels
        # are a vector or a scalar, and lossy compression mixes them into
        # blotchy shading on anything glossy — so if the service sent it
        # losslessly, keep it lossless.
        #
        # But Meshy and Tripo both send JPEG already, so for them the loss
        # has *already* happened, and re-encoding to PNG cannot undo it: on
        # the pistol that cost 3.3x the bytes and recovered nothing. What
        # actually made the pistol look soft was a second lossy generation
        # at quality 88 on top of a halved resolution. So the rule is not
        # "never JPEG a data map", it is **never be the one who introduces
        # the loss** — and when re-encoding is unavoidable, do it once and
        # at high quality.
        source_lossless = (picture.format or "").upper() in ("PNG", "BMP", "TIFF")
        lossless = resized.mode in ("RGBA", "LA", "P") or (
            source_lossless and index in data_images
        )
        if lossless:
            mode = "RGBA" if resized.mode in ("RGBA", "LA", "P") else "RGB"
            resized.convert(mode).save(buffer, format="PNG", optimize=True)
            image["mimeType"] = "image/png"
        else:
            resized.convert("RGB").save(
                buffer, format="JPEG", quality=int(jpeg_quality), optimize=True
            )
            image["mimeType"] = "image/jpeg"
        replacements[view_index] = buffer.getvalue()

    if not replacements:
        return {"optimised": False, "reason": "already within budget"}

    rebuilt = bytearray()
    for view_index, view in enumerate(views):
        payload = replacements.get(view_index)
        if payload is None:
            start = int(view.get("byteOffset", 0))
            payload = binary[start : start + int(view["byteLength"])]
        # glTF requires a view's offset to satisfy its component
        # alignment; 4 bytes covers every type the services emit.
        while len(rebuilt) % 4:
            rebuilt += b"\x00"
        view["byteOffset"] = len(rebuilt)
        view["byteLength"] = len(payload)
        rebuilt += payload

    buffers = document.get("buffers") or [{}]
    buffers[0]["byteLength"] = len(rebuilt)
    buffers[0].pop("uri", None)
    document["buffers"] = buffers

    if emissive_views:
        for material in document.get("materials") or []:
            if material.get("emissiveTexture") is not None:
                material["emissiveFactor"] = [0.0, 0.0, 0.0]

    path.write_bytes(_pack_glb(document, bytes(rebuilt)))
    return {
        "optimised": True,
        "bytes_before": len(original),
        "bytes_after": path.stat().st_size,
        "textures_resized": len(replacements) - len(emissive_views),
        "emissive_stubbed": len(emissive_views),
    }


def _texture_image(document: dict[str, Any], texture_index: int) -> int | None:
    textures = document.get("textures") or []
    if 0 <= texture_index < len(textures):
        return textures[texture_index].get("source")
    return None


def _non_colour_images(document: dict[str, Any]) -> set[int]:
    """Image indices bound to a slot that carries data rather than colour.

    Normal, metallic-roughness and occlusion maps are sampled as numbers,
    so they have to survive re-encoding exactly. Everything else — base
    colour, emissive — is looked at, and can be compressed perceptually.

    An image used by both kinds of slot counts as data: keeping a colour
    map lossless costs bytes, while lossily compressing a normal map costs
    correctness.
    """

    found: set[int] = set()
    for material in document.get("materials") or []:
        slots = [material.get("normalTexture"), material.get("occlusionTexture")]
        pbr = material.get("pbrMetallicRoughness") or {}
        slots.append(pbr.get("metallicRoughnessTexture"))
        for slot in slots:
            if not isinstance(slot, dict):
                continue
            texture_index = slot.get("index")
            if not isinstance(texture_index, int):
                continue
            image_index = _texture_image(document, texture_index)
            if isinstance(image_index, int):
                found.add(image_index)
    return found


def _glb_has_skin(path: Path) -> bool:
    from models.common.glb_utils import glb_json_chunk

    try:
        gltf = glb_json_chunk(path.read_bytes())
    except Exception:  # pragma: no cover
        return False
    return bool(gltf.get("skins"))
