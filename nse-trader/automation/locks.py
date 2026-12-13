"""Cross-process file locking to prevent concurrent automation runs."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any


class JobLockError(RuntimeError):
    """Raised when an automation workflow lock is already held."""


class JobLock:
    """Exclusive lock file context manager using atomic O_CREAT | O_EXCL."""

    def __init__(self, lock_dir: str | Path, job_name: str) -> None:
        self.lock_dir = Path(lock_dir)
        self.job_name = str(job_name).strip()
        self.lock_path = self.lock_dir / f"{self.job_name}.lock"
        self._acquired = False

    def __enter__(self) -> "JobLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()

    def acquire(self) -> None:
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "job_name": self.job_name,
                "pid": os.getpid(),
                "acquired_at_utc": datetime.now(timezone.utc).isoformat(),
            },
            sort_keys=True,
        )
        try:
            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            holder = self.inspect()
            raise JobLockError(
                f"Job '{self.job_name}' is already running (lock: {self.lock_path}, holder: {holder})"
            ) from None
        try:
            os.write(fd, payload.encode("utf-8"))
        finally:
            os.close(fd)
        self._acquired = True

    def release(self) -> None:
        if self._acquired:
            try:
                self.lock_path.unlink(missing_ok=True)
            finally:
                self._acquired = False

    def inspect(self) -> dict[str, Any]:
        if not self.lock_path.is_file():
            return {}
        try:
            return json.loads(self.lock_path.read_text(encoding="utf-8"))
        except Exception:
            return {"raw": "unreadable lock file"}


def is_job_locked(lock_dir: str | Path, job_name: str) -> bool:
    return (Path(lock_dir) / f"{job_name}.lock").is_file()
