"""Download only the Puppeteer and HumanML3D weights used by 3AGameFactory."""

from __future__ import annotations

import argparse
import hashlib
import os
import zipfile
import zlib
from pathlib import Path


PUPPETEER_FILES = (
    ("facebook/opt-350m", "config.json", "skeleton/third_partys/opt-350m"),
    (
        "Maikou/Michelangelo",
        "checkpoints/aligned_shape_latents/shapevae-256.ckpt",
        "skeleton/third_partys/Michelangelo",
    ),
    (
        "Seed3D/Puppeteer",
        "skeleton_ckpts/puppeteer_skeleton_w_diverse_pose.pth",
        "skeleton",
    ),
    (
        "mikaelaangel/partfield-ckpt",
        "model_objaverse.ckpt",
        "skinning/third_partys/PartField/ckpt",
    ),
    (
        "Seed3D/Puppeteer",
        "skinning_ckpts/puppeteer_skin_w_diverse_pose_depth1.pth",
        "skinning",
    ),
)
MOMASK_FILE_ID = "1vXS7SHJBgWPt59wupQ5UUzhFObrnGkQ0"
# SHA-256 of momask_humanml3d_models.zip (188067025 bytes) as served on
# 2026-12-03. The archive is unpacked next to code that loads it with torch.
MOMASK_SHA256 = "3ed737fe352c4cdc671b0c133d6c0090690468d58832bd883686188d5f333ec7"


def _data_root() -> Path:
    configured = os.environ.get("A3GF_RUNTIME_ROOT")
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    return Path(configured).expanduser() if configured else base / "gamefactory3a"


def _cache_root() -> Path:
    configured = os.environ.get("A3GF_CACHE_ROOT")
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return Path(configured).expanduser() if configured else base / "gamefactory3a"


def _safe_extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            target = (destination / item.filename).resolve()
            if target != root and root not in target.parents:
                raise RuntimeError(f"Unsafe path in MoMask archive: {item.filename}")
        bundle.extractall(destination)


def _download_puppeteer(source: Path) -> list[Path]:
    from huggingface_hub import hf_hub_download

    outputs = []
    for repo_id, filename, relative_root in PUPPETEER_FILES:
        local_dir = source / relative_root
        local_dir.mkdir(parents=True, exist_ok=True)
        print(f"[weights] {repo_id}/{filename}")
        output = hf_hub_download(
            repo_id=repo_id,
            filename=filename,
            local_dir=local_dir,
        )
        outputs.append(Path(output))
    return outputs


def _link_michelangelo(puppeteer: Path) -> None:
    target = puppeteer / "skinning/third_partys/Michelangelo"
    if target.exists() or target.is_symlink():
        return
    source = puppeteer / "skeleton/third_partys/Michelangelo"
    try:
        target.symlink_to(source, target_is_directory=True)
    except OSError as exc:
        raise RuntimeError(
            "Could not link the shared Michelangelo directory. Run on Linux "
            "or WSL2 and check filesystem symlink support."
        ) from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verified_extract(archive: Path, destination: Path, sha256: str) -> bool:
    """Extract ``archive`` only if it has the expected digest.

    Returns ``False`` without writing when every file already matches the
    archive, so a rerun does not rewrite the checkpoints.
    """
    actual = _sha256(archive)
    if actual != sha256:
        raise RuntimeError(
            f"MoMask archive {archive} has SHA-256 {actual}, expected "
            f"{sha256}. Delete the file to download it again. If upstream "
            "published a new archive, review it and update MOMASK_SHA256."
        )
    with zipfile.ZipFile(archive) as bundle:
        current = True
        for item in bundle.infolist():
            if item.is_dir():
                continue
            target = destination / item.filename
            if not target.is_file() or target.stat().st_size != item.file_size:
                current = False
                break
            crc = 0
            with target.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    crc = zlib.crc32(chunk, crc)
            if crc != item.CRC:
                current = False
                break
    if current:
        return False
    _safe_extract(archive, destination)
    return True


def _download_momask(source: Path, cache: Path) -> list[Path]:
    archive = cache / "momask_humanml3d_models.zip"
    if not archive.is_file() or not zipfile.is_zipfile(archive):
        import gdown

        partial = archive.with_suffix(".zip.partial")
        partial.parent.mkdir(parents=True, exist_ok=True)
        print("[weights] MoMask HumanML3D archive")
        result = gdown.download(
            id=MOMASK_FILE_ID,
            output=str(partial),
            quiet=False,
            resume=True,
        )
        if not result or not zipfile.is_zipfile(partial):
            raise RuntimeError(f"MoMask download is not a valid ZIP: {partial}")
        partial.replace(archive)

    destination = source / "checkpoints/t2m"
    if _verified_extract(archive, destination, MOMASK_SHA256):
        print(f"[weights] extracted HumanML3D models -> {destination}")
    else:
        print(f"[weights] HumanML3D models already match the archive: {destination}")
    return [
        destination
        / "t2m_nlayer8_nhead6_ld384_ff1024_cdp0.1_rvq6ns/model/latest.tar",
        destination
        / "tres_nlayer8_ld384_ff1024_rvq6ns_cdp0.2_sw/model/net_best_fid.tar",
        destination
        / "rvq_nq6_dc512_nc512_noshare_qdp0.2/model/net_best_fid.tar",
        destination / "length_estimator/model/finest.tar",
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--runtime-root",
        default=str(_data_root()),
        help="Source and weight root (default: A3GF_RUNTIME_ROOT).",
    )
    parser.add_argument(
        "--cache-root",
        default=str(_cache_root()),
        help="Download cache root (default: A3GF_CACHE_ROOT).",
    )
    parser.add_argument("--skip-puppeteer", action="store_true")
    parser.add_argument("--skip-momask", action="store_true")
    args = parser.parse_args()

    root = Path(args.runtime_root).expanduser().resolve()
    cache = Path(args.cache_root).expanduser().resolve() / "downloads"
    puppeteer = root / "sources/Puppeteer"
    momask = root / "sources/momask-codes"
    required: list[Path] = []

    if not args.skip_puppeteer:
        required.extend(_download_puppeteer(puppeteer))
        _link_michelangelo(puppeteer)
    if not args.skip_momask:
        required.extend(_download_momask(momask, cache))

    missing = [str(path) for path in required if not path.is_file() or not path.stat().st_size]
    if missing:
        raise RuntimeError("Required outputs are missing:\n  - " + "\n  - ".join(missing))
    print("[weights] selected motion weights are ready")


if __name__ == "__main__":
    main()
