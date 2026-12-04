"""Download only the Puppeteer and HumanML3D weights used by 3AGameFactory."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import tempfile
import zipfile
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
    with path.open("rb") as handle:
        return _stream_sha256(handle)


def _stream_sha256(handle) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1 << 20), b""):
        digest.update(chunk)
    return digest.hexdigest()


#: Prefix of the staging directory created inside the destination. Archive
#: members under such a name are refused so they can never collide with it.
STAGING_PREFIX = ".a3gf_staging_"


def _member_target(destination: Path, name: str) -> Path:
    """Path of an archive member below ``destination``.

    Refuses names that leave ``destination``, names under the staging
    prefix, and existing symbolic links on the way below ``destination``, so
    neither a comparison nor a write follows a link elsewhere. ``destination``
    itself and its parents may be links (for example a checkpoints folder
    kept on another disk); they are not checked.
    """
    parts = Path(name).parts
    if parts and parts[0].startswith(STAGING_PREFIX):
        raise RuntimeError(f"Reserved path in MoMask archive: {name}")
    root = destination.resolve()
    target = destination / name
    current = destination
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise RuntimeError(
                f"Refusing to use symbolic link in the MoMask checkpoints: {current}"
            )
    resolved = target.resolve()
    if resolved != root and root not in resolved.parents:
        raise RuntimeError(f"Unsafe path in MoMask archive: {name}")
    return target


def _verified_extract(archive: Path, destination: Path, sha256: str) -> bool:
    """Bring ``destination`` in line with ``archive`` if it has the digest.

    Files whose SHA-256 already equals the archive member are left alone.
    Before anything is replaced, every member is checked: a path that exists
    with the wrong type (a directory where a file belongs, or a file where a
    directory belongs) aborts the run with nothing replaced. Changed files are
    written to a hidden staging directory inside ``destination`` (same
    filesystem as the targets) and then moved into place one by one with
    ``os.replace``. Each file is replaced atomically, but the set is not: an
    error part-way through can leave some files new and others old, and a
    rerun finishes the job. Symbolic links are refused only for entries
    inside ``destination``; ``destination`` itself may be a link.
    Returns whether anything was written.
    """
    actual = _sha256(archive)
    if actual != sha256:
        raise RuntimeError(
            f"MoMask archive {archive} has SHA-256 {actual}, expected "
            f"{sha256}. Delete the file to download it again. If upstream "
            "published a new archive, review it and update MOMASK_SHA256."
        )
    destination.mkdir(parents=True, exist_ok=True)
    staging: Path | None = None
    try:
        with zipfile.ZipFile(archive) as bundle:
            members = [
                (item, _member_target(destination, item.filename))
                for item in bundle.infolist()
            ]
            _check_conflicts(destination, members)
            staging = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=destination))
            directories = [target for item, target in members if item.is_dir()]
            pending: list[tuple[Path, Path]] = []
            for item, target in members:
                if item.is_dir():
                    continue
                with bundle.open(item) as member:
                    wanted = _stream_sha256(member)
                if target.is_file() and _sha256(target) == wanted:
                    continue
                staged = staging / str(len(pending))
                with bundle.open(item) as member, staged.open("wb") as output:
                    shutil.copyfileobj(member, output, 1 << 20)
                pending.append((staged, target))
        missing = [target for target in directories if not target.is_dir()]
        for target in missing:
            target.mkdir(parents=True, exist_ok=True)
        for staged, target in pending:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged, target)
        return bool(pending or missing)
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


def _check_conflicts(destination: Path, members: list) -> None:
    """Refuse members whose path exists below ``destination`` as another type."""
    for item, target in members:
        relative = target.relative_to(destination)
        current = destination
        for part in relative.parts[:-1]:
            current = current / part
            if current.exists() and not current.is_dir():
                raise RuntimeError(
                    f"Cannot extract {item.filename}: {current} is a file, "
                    "expected a directory. Move it away and run again."
                )
        if item.is_dir():
            if target.exists() and not target.is_dir():
                raise RuntimeError(
                    f"Cannot extract {item.filename}: {target} is a file, "
                    "expected a directory. Move it away and run again."
                )
        elif target.exists() and not target.is_file():
            raise RuntimeError(
                f"Cannot extract {item.filename}: {target} is a directory, "
                "expected a file. Move it away and run again."
            )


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
            # gdown keeps unfinished data in its own temporary file and only
            # returns a path once the output is complete. A completed output
            # that is no ZIP (an HTML quota page, say) must go: with
            # resume=True gdown would hand it back on every retry.
            if result and partial.is_file():
                partial.unlink()
                raise RuntimeError(
                    f"MoMask download is not a valid ZIP: {partial}; it was "
                    "not kept. Run again to download it afresh."
                )
            raise RuntimeError(f"MoMask download is not a valid ZIP: {partial}")
        actual = _sha256(partial)
        if actual != MOMASK_SHA256:
            partial.unlink()
            raise RuntimeError(
                f"The downloaded MoMask archive has SHA-256 {actual}, expected "
                f"{MOMASK_SHA256}; it was not kept. If upstream published a "
                "new archive, review it and update MOMASK_SHA256."
            )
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
