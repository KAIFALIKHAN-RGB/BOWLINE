import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from filelock import FileLock


STATUS_FILE = Path("data/index_status.json")
LOCK_FILE = Path("data/index_status.lock")

# Keep the existing string lookup API used by the indexer and routes.
index_status = {}
index_status_records = {}
_PROCESS_LOCK = RLock()
_progress = {}


def report_progress(repo_name, stage, processed=0, total=0):
    """Transient counters for this single worker. Avoid a disk sync per batch."""
    with _PROCESS_LOCK:
        _progress[repo_name] = dict(stage=stage, processed=processed, total=total)


def get_progress(repo_name):
    with _PROCESS_LOCK:
        return _progress.get(repo_name)


def _timestamp():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _status_lock():
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _PROCESS_LOCK:
        with FileLock(LOCK_FILE):
            yield


def _read_records():
    if not STATUS_FILE.exists():
        return {}
    with STATUS_FILE.open("r", encoding="utf-8") as file:
        records = json.load(file)
    if not isinstance(records, dict):
        raise ValueError("Index status file must contain a JSON object.")
    return records


def _write_records(records):
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=STATUS_FILE.parent,
            prefix=f".{STATUS_FILE.name}.",
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(records, file, indent=4)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, STATUS_FILE)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _sync_memory(records):
    index_status_records.clear()
    index_status_records.update(records)
    index_status.clear()
    index_status.update(
        {
            repository: record["status"]
            for repository, record in records.items()
            if isinstance(record, dict) and isinstance(record.get("status"), str)
        }
    )


def recover_interrupted_indexing():
    """Load durable status and mark unfinished work interrupted by restart."""
    with _status_lock():
        records = _read_records()
        changed = False
        for record in records.values():
            if isinstance(record, dict) and record.get("status") in {
                "queued",
                "cloning",
                "indexing",
            }:
                record["status"] = "failed"
                record["updated_at"] = _timestamp()
                record["detail"] = "Indexing was interrupted by an application restart."
                changed = True
        if changed:
            _write_records(records)
        _sync_memory(records)


def set_index_status(repo_name, status, detail=None):
    with _status_lock():
        _progress.pop(repo_name, None)
        records = _read_records()
        record = {
            "status": status,
            "updated_at": _timestamp(),
        }
        if detail:
            record["detail"] = str(detail)
        elif status == "failed":
            previous = records.get(repo_name, {})
            if isinstance(previous, dict) and previous.get("detail"):
                record["detail"] = previous["detail"]
        records[repo_name] = record
        _write_records(records)
        _sync_memory(records)


def get_index_status(repo_name):
    with _status_lock():
        records = _read_records()
        _sync_memory(records)
    record = records.get(repo_name)
    if not isinstance(record, dict):
        return "not_found"
    return record.get("status", "not_found")


def get_index_status_record(repo_name):
    with _status_lock():
        records = _read_records()
        _sync_memory(records)
    record = records.get(repo_name)
    return dict(record) if isinstance(record, dict) else None


def list_index_statuses():
    """Return every repository status currently stored on disk."""
    with _status_lock():
        records = _read_records()
        _sync_memory(records)
    return {
        repository: record.get("status")
        for repository, record in records.items()
        if isinstance(record, dict)
    }


def clear_index_status(repo_name):
    with _status_lock():
        records = _read_records()
        records.pop(repo_name, None)
        _write_records(records)
        _sync_memory(records)
