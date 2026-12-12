"""Load curated asset catalogues and download one asset from a Hugging Face Dataset."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping, Tuple, Type, Union
from urllib.parse import quote


DEFAULT_HF_REPO_ID = "czkk566/scene-library"
_PATH_COMPONENT = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_FILENAME = r"[A-Za-z0-9][A-Za-z0-9_. -]*"

FieldTypes = Mapping[str, Union[Type, Tuple[Type, ...]]]


def asset_source_url(entry: Mapping) -> str:
    """Return the configured source URL, or the Hub URL for a curated file."""
    if entry.get("url"):
        return entry["url"]
    source = entry["hf"]
    repo_id = source.get("repo_id", DEFAULT_HF_REPO_ID)
    revision = quote(source.get("revision", "main"), safe="")
    path = quote(f"{source['directory']}/{source['filename']}", safe="/")
    return f"https://huggingface.co/datasets/{repo_id}/resolve/{revision}/{path}"


def _allow_patterns(asset_id: str, source: Mapping[str, str]) -> list[str]:
    """Check the Hub paths of one asset and return its download scope."""
    directory = source["directory"]
    filename = source["filename"]
    if (
        not re.fullmatch(rf"{_PATH_COMPONENT}/{_PATH_COMPONENT}/{_PATH_COMPONENT}", directory)
        or directory.rsplit("/", 1)[-1] != asset_id
        or not re.fullmatch(_FILENAME, filename)
        or filename.endswith((" ", "."))
        or filename == "meta.json"
    ):
        raise ValueError(f"{asset_id}: expected category/type/asset_id and a primary filename")

    entry_path = f"{directory}/{filename}"
    download_path = source.get("download_path", f"{directory}/")
    if download_path == f"{directory}/":
        return [f"{directory}/*"]
    if download_path == entry_path:
        return [entry_path, f"{directory}/meta.json"]
    raise ValueError(f"{asset_id}: download_path must be the asset directory or primary file")


def load_catalog(
    path: Path,
    required: FieldTypes,
    optional: FieldTypes,
    build: Callable[[str, dict[str, Any]], dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Read a ``category -> [sample, ...]`` JSON catalogue as ``asset_id -> entry``.

    ``build`` turns one validated row into the runtime entry, which must
    carry an ``hf`` source. Only the local file is read.
    """

    def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        keys = [key for key, _ in pairs]
        duplicates = sorted({key for key in keys if keys.count(key) > 1})
        if duplicates:
            raise ValueError(f"{path.name}: duplicate keys {duplicates}")
        return dict(pairs)

    catalog = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys)
    if not isinstance(catalog, dict):
        raise ValueError(f"{path.name}: expected an object mapping categories to samples")
    fields = {**required, **optional}
    entries: dict[str, dict[str, Any]] = {}
    for category, rows in catalog.items():
        if not re.fullmatch(_PATH_COMPONENT, category) or not isinstance(rows, list):
            raise ValueError(f"{path.name}: category {category!r} must map to a list of samples")
        for row in rows:
            asset_id = row.get("id") if isinstance(row, dict) else None
            if not isinstance(asset_id, str) or not re.fullmatch(_PATH_COMPONENT, asset_id):
                raise ValueError(f"{path.name}: {category} has a sample without a valid id")
            if asset_id in entries:
                raise ValueError(f"{path.name}: duplicate id {asset_id}")
            missing = sorted(required.keys() - row.keys())
            unknown = sorted(row.keys() - fields.keys() - {"id"})
            if missing or unknown:
                raise ValueError(f"{path.name}: {asset_id} is missing {missing} or has unknown {unknown}")
            for name, value in row.items():
                expected = fields.get(name, str)
                kinds = expected if isinstance(expected, tuple) else (expected,)
                if not isinstance(value, kinds) or (isinstance(value, bool) and bool not in kinds):
                    raise ValueError(f"{path.name}: {asset_id}.{name} has the wrong type")
            entry = build(category, row)
            _allow_patterns(asset_id, entry["hf"])
            sha256 = entry["hf"].get("sha256")
            if sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
                raise ValueError(f"{path.name}: {asset_id} has an invalid SHA-256")
            entries[asset_id] = entry
    return entries


def merge_catalog(
    registry: dict[str, dict[str, Any]], entries: Mapping[str, dict[str, Any]], label: str
) -> None:
    """Add catalogue entries to a registry without replacing existing assets."""
    clashes = sorted(registry.keys() & entries.keys())
    if clashes:
        raise ValueError(f"{label}: asset ids already registered {clashes}")
    registry.update(entries)


def download_hf_asset(
    asset_id: str, source: Mapping[str, str], cache_dir: Path
) -> Path:
    """Fetch and check the primary file and its metadata in one Hub snapshot."""
    patterns = _allow_patterns(asset_id, source)
    entry_path = f"{source['directory']}/{source['filename']}"
    metadata_path = f"{source['directory']}/meta.json"

    try:
        from huggingface_hub import snapshot_download
        from huggingface_hub.constants import HF_HUB_OFFLINE
    except ImportError as exc:
        raise ImportError("Install huggingface_hub to download curated assets") from exc

    snapshot = Path(snapshot_download(
        repo_id=source.get("repo_id", DEFAULT_HF_REPO_ID),
        repo_type="dataset",
        revision=source.get("revision", "main"),
        allow_patterns=patterns,
        cache_dir=cache_dir,
        local_files_only=HF_HUB_OFFLINE,
    ))
    primary = snapshot / entry_path
    if not primary.is_file() or primary.stat().st_size == 0:
        raise FileNotFoundError(f"{asset_id}: missing or empty Hub asset {entry_path}")

    metadata = json.loads((snapshot / metadata_path).read_text(encoding="utf-8"))
    if not isinstance(metadata, dict):
        raise ValueError(f"{asset_id}: meta.json must contain a JSON object")
    expected_hashes = set()
    for label, record in (("the catalogue", source), ("meta.json", metadata)):
        if "sha256" not in record:
            continue
        expected = record["sha256"]
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
            raise ValueError(f"{asset_id}: invalid SHA-256 in {label}")
        expected_hashes.add(expected.lower())

    if expected_hashes:
        digest = hashlib.sha256()
        with primary.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        if expected_hashes != {digest.hexdigest()}:
            raise ValueError(f"{asset_id}: SHA-256 mismatch for {entry_path}")

    return primary
