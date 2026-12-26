"""Durable accepted-task checkpoints and process locks (no third-party deps)."""
from __future__ import annotations

from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import time

from .cloud_api import CloudAPIError, CloudTaskFailed, _atomic_write


class PendingTaskStore:
    """One opaque request/account scope; callers must hold ``lock`` throughout.

    Lock files are intentionally retained: unlinking one while another process
    holds it would let a third process lock a different inode. OS locks are
    released on process exit, including a crash.
    """

    def __init__(self, root: Path, key: str):
        self.key = key
        self.ready_for_download = False
        self.idempotency_key: str | None = None
        self.path = root / "pending" / f"{key}.json"
        self.lock_path = self.path.with_suffix(".lock")

    def _error(self, detail: str, *, task_id: str | None = None) -> CloudAPIError:
        return CloudAPIError(
            f"{detail}. Checkpoint: {self.path}. Keep this file to recover the "
            "existing task; remove it only to explicitly allow a new paid task.",
            task_id=task_id,
        )

    @contextmanager
    def lock(self, *, timeout: float):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+b") as handle:
            # msvcrt locks a byte range; ensure the first byte exists.
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
            else:
                import fcntl

            deadline = time.monotonic() + timeout
            while True:
                try:
                    handle.seek(0)
                    if os.name == "nt":
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise self._error("Timed out waiting for another caller") from exc
                    time.sleep(min(0.05, remaining))
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _terminal_error(self, task_id: str, status: str) -> CloudTaskFailed:
        return CloudTaskFailed(
            f"Task {task_id} is {status} and cannot be resumed. Checkpoint: {self.path}. "
            "Remove it only to explicitly allow a new paid task.", task_id=task_id,
        )

    def load(self, *, max_age: float | None = None) -> str | None:
        try:
            record = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise self._error("Cannot read accepted-task checkpoint") from exc
        if (not isinstance(record, dict) or record.get("version") != 1
                or record.get("scope") != self.key):
            raise self._error("Invalid accepted-task checkpoint")
        if record.get("submission_uncertain") is True:
            if record.get("idempotency_key"):
                self.idempotency_key = record["idempotency_key"]
                return None
            raise self._error("The paid submission may have been accepted without a task ID")
        if not isinstance(record.get("task_id"), str) or not record["task_id"].strip():
            raise self._error("Invalid accepted-task checkpoint")
        task_id = record["task_id"]
        if record.get("terminal_status"):
            raise self._terminal_error(task_id, record["terminal_status"])
        created_at = record.get("created_at")
        if (max_age is not None and isinstance(created_at, (int, float))
                and time.time() - created_at >= max_age):
            raise self._terminal_error(task_id, "expired")
        self.ready_for_download = record.get("ready_for_download") is True
        return task_id

    def mark_terminal(self, task_id: str, status: str) -> CloudTaskFailed:
        self.save(task_id, terminal_status=status)
        return self._terminal_error(task_id, status)

    def begin_submission(self, *, idempotency_key: str | None = None) -> None:
        """Record a paid dispatch before sending it, in case its reply is lost.

        With the provider's idempotency key on record, ``load`` hands the key back
        so the caller can repeat the same submission without paying twice.
        """
        record = {"version": 1, "scope": self.key, "submission_uncertain": True}
        if idempotency_key is not None:
            record["idempotency_key"] = idempotency_key
        try:
            _atomic_write(self.path, json.dumps(record).encode("utf-8"))
        except OSError as exc:
            raise self._error("Could not record the paid submission before dispatch") from exc

    def save(self, task_id: str, *, terminal_status: str | None = None,
             ready_for_download: bool = False) -> None:
        record = {"version": 1, "scope": self.key, "task_id": task_id,
                  "created_at": time.time()}
        if ready_for_download:
            record["ready_for_download"] = True
        if terminal_status is not None:
            record["terminal_status"] = terminal_status
        try:
            _atomic_write(self.path, json.dumps(record).encode("utf-8"))
        except OSError as exc:
            raise self._error(
                f"Task {task_id} was accepted but its checkpoint could not be saved; "
                "preserve this task ID before retrying", task_id=task_id,
            ) from exc

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)
