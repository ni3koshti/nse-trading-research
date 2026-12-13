"""Structured local job logging with automatic secret redaction."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
import uuid

SENSITIVE_KEY_PATTERN = re.compile(
    r"(secret|token|password|passwd|api[_-]?key|auth|cookie|bearer|credential|private[_-]?key)",
    re.I,
)
SENSITIVE_INLINE_PATTERN = re.compile(
    r"((?:password|secret|token|api[_-]?key|authorization|bearer)\s*[:=]\s*)([^\s,;\"']+)",
    re.I,
)


def redact_secrets(value: Any) -> Any:
    """Recursively mask secret values and inline credentials before persisting logs."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if SENSITIVE_KEY_PATTERN.search(str(key)):
                cleaned[str(key)] = "[REDACTED]"
            else:
                cleaned[str(key)] = redact_secrets(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item) for item in value]
    if isinstance(value, str):
        return SENSITIVE_INLINE_PATTERN.sub(r"\1[REDACTED]", value)
    return value


@dataclass
class JobRunRecord:
    job_name: str
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    start_time_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    completion_time_utc: str = ""
    status: str = "RUNNING"
    data_source: str = ""
    trading_date: str = ""
    files_processed: int = 0
    securities_processed: int = 0
    success_count: int = 0
    failure_count: int = 0
    error_details: str = ""
    source_hashes: dict[str, str] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)

    def finish(
        self,
        status: str,
        *,
        error_details: str = "",
        files_processed: int | None = None,
        securities_processed: int | None = None,
        success_count: int | None = None,
        failure_count: int | None = None,
        source_hashes: dict[str, str] | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.completion_time_utc = datetime.now(timezone.utc).isoformat()
        self.status = status
        if error_details:
            self.error_details = str(redact_secrets(error_details))
        if files_processed is not None:
            self.files_processed = int(files_processed)
        if securities_processed is not None:
            self.securities_processed = int(securities_processed)
        if success_count is not None:
            self.success_count = int(success_count)
        if failure_count is not None:
            self.failure_count = int(failure_count)
        if source_hashes is not None:
            self.source_hashes.update(source_hashes)
        if details is not None:
            self.details.update(details)
        return redact_secrets(asdict(self))


def write_job_run_log(log_dir: str | Path, record_dict: dict[str, Any]) -> Path:
    """Append a redacted job record to job_runs.jsonl and update latest job status."""
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    safe_record = redact_secrets(record_dict)

    history_path = log_dir / "job_runs.jsonl"
    with history_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(safe_record, sort_keys=True, default=str) + "\n")

    status_path = log_dir / "job_status_latest.json"
    current: dict[str, Any] = {}
    if status_path.is_file():
        try:
            loaded = json.loads(status_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                current = loaded
        except Exception:
            current = {}

    job_name = str(safe_record.get("job_name") or "unknown")
    job_bucket = current.get(job_name, {})
    if not isinstance(job_bucket, dict):
        job_bucket = {}
    job_bucket["last_run"] = safe_record
    if safe_record.get("status") in {"SUCCESS", "PARTIAL_SUCCESS", "PROPOSED_AWAITING_APPROVAL"}:
        job_bucket["last_successful"] = safe_record
    if safe_record.get("status") == "FAILED":
        job_bucket["last_failed"] = safe_record
    if safe_record.get("status") == "PENDING":
        job_bucket["last_pending"] = safe_record

    current[job_name] = job_bucket
    tmp_path = status_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(current, indent=2, sort_keys=True, default=str), encoding="utf-8")
    tmp_path.replace(status_path)
    return history_path


def load_job_history(log_dir: str | Path, limit: int = 50) -> list[dict[str, Any]]:
    history_path = Path(log_dir) / "job_runs.jsonl"
    if not history_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in history_path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            item = json.loads(text)
            if isinstance(item, dict):
                records.append(item)
        except json.JSONDecodeError:
            continue
    return list(reversed(records[-limit:]))


def load_latest_job_status(log_dir: str | Path) -> dict[str, Any]:
    status_path = Path(log_dir) / "job_status_latest.json"
    if not status_path.is_file():
        return {}
    try:
        loaded = json.loads(status_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}
