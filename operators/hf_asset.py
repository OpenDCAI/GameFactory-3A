"""Download and verify one curated asset from a Hugging Face Dataset."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Mapping
from urllib.parse import quote


DEFAULT_HF_REPO_ID = "czkk566/scene-library"
_PATH_COMPONENT = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_FILENAME = r"[A-Za-z0-9][A-Za-z0-9_. -]*"


def asset_source_url(entry: Mapping) -> str:
    """Return the configured source URL, or the Hub URL for a curated file."""
    if entry.get("url"):
        return entry["url"]
    source = entry["hf"]
    repo_id = source.get("repo_id", DEFAULT_HF_REPO_ID)
    revision = quote(source.get("revision", "main"), safe="")
    path = quote(f"{source['directory']}/{source['filename']}", safe="/")
    return f"https://huggingface.co/datasets/{repo_id}/resolve/{revision}/{path}"


def download_hf_asset(
    asset_id: str, source: Mapping[str, str], cache_dir: Path
) -> Path:
    """Fetch and check the primary file and its metadata in one Hub snapshot."""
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
    metadata_path = f"{directory}/meta.json"
    download_path = source.get("download_path", f"{directory}/")
    if download_path == f"{directory}/":
        patterns = [f"{directory}/*"]
    elif download_path == entry_path:
        patterns = [entry_path, metadata_path]
    else:
        raise ValueError(f"{asset_id}: download_path must be the asset directory or primary file")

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
