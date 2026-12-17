"""Stage the Unity bridge and any extra Editor scripts for one invocation."""

import errno
import os
import tempfile
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from . import native


@contextmanager
def temporary_editor_sources(root: Path, *scripts: Path):
    """Hold the same-project lock until the staged scripts have been restored."""
    project_key = sha256(os.fsencode(os.path.normcase(root.resolve()))).hexdigest()
    lock_path = Path(tempfile.gettempdir()) / f"a3game-unity-{project_key}.lock"
    # Keep the lock's inode stable across calls. Closing the handle releases the lock.
    with lock_path.open("ab") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in {errno.EACCES, errno.EAGAIN}:
                raise
            raise OSError(f"Another adapter operation is using temporary Editor scripts in {root}") from exc
        with _stage_sources(root, scripts):
            yield


@contextmanager
def _stage_sources(root: Path, scripts: tuple[Path, ...]):
    editor_dir = root / "Assets" / "Editor"
    targets = {root / native.BRIDGE: native.bridge_source().encode("utf-8")}
    targets.update({editor_dir / script.name: script.read_bytes() for script in scripts})
    snapshots = {}
    for target in targets:
        for path in (target, target.with_suffix(target.suffix + ".meta")):
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError(f"Expected a regular Editor script or metadata file: {path}")
            snapshots[path] = (path.read_bytes(), path.stat().st_mode) if path.is_file() else None
    editor_dir_existed = editor_dir.exists()
    editor_meta = editor_dir.with_suffix(".meta")
    editor_meta_existed = editor_meta.exists() or editor_meta.is_symlink()
    try:
        editor_dir.mkdir(parents=True, exist_ok=True)
        for target, content in targets.items():
            target.write_bytes(content)
        yield
    finally:
        for path, snapshot in snapshots.items():
            if snapshot is None:
                path.unlink(missing_ok=True)
            else:
                content, mode = snapshot
                if not path.is_file() or path.read_bytes() != content:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(content)
                if path.stat().st_mode != mode:
                    path.chmod(mode)
        if not editor_dir_existed:
            try:
                editor_dir.rmdir()
            except OSError:
                pass
            else:
                if not editor_meta_existed:
                    editor_meta.unlink(missing_ok=True)
