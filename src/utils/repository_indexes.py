import json
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

from filelock import FileLock

from src.utils.atomic_json import atomic_write_json


MANIFEST_FILE = Path("data/repository_indexes.json")
LOCK_FILE = Path("data/repository_indexes.lock")
LEGACY_COLLECTION = "code_chunks"
_PROCESS_LOCK = RLock()


class RepositoryIndexDeleting(RuntimeError):
    pass


def _empty_manifest():
    return {
        "active": {},
        "staging": {},
        "retired": {},
        "legacy_cleanup": [],
        "deleting": [],
    }


def _read_manifest():
    if not MANIFEST_FILE.exists():
        return _empty_manifest()
    with MANIFEST_FILE.open("r", encoding="utf-8") as file:
        manifest = json.load(file)
    if not isinstance(manifest, dict):
        raise ValueError("Repository index manifest must be a JSON object.")
    result = _empty_manifest()
    for key in result:
        if key in manifest:
            result[key] = manifest[key]
    if not all(isinstance(result[key], dict) for key in ("active", "staging", "retired")):
        raise ValueError("Repository index manifest maps must be JSON objects.")
    if not isinstance(result["legacy_cleanup"], list) or not isinstance(
        result["deleting"], list
    ):
        raise ValueError("Repository index manifest lists are invalid.")
    return result


@contextmanager
def _manifest_lock():
    MANIFEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _PROCESS_LOCK:
        with FileLock(LOCK_FILE):
            yield


def _write_manifest(manifest):
    atomic_write_json(MANIFEST_FILE, manifest)


def get_manifest_snapshot():
    with _manifest_lock():
        return _read_manifest()


def get_active_collection_name(repository):
    with _manifest_lock():
        manifest = _read_manifest()
        if repository in manifest["deleting"]:
            raise RepositoryIndexDeleting(repository)
        return manifest["active"].get(repository, LEGACY_COLLECTION)


def begin_staging(repository, collection_name):
    with _manifest_lock():
        manifest = _read_manifest()
        if repository in manifest["deleting"]:
            raise RepositoryIndexDeleting(repository)
        staging = manifest["staging"].setdefault(repository, [])
        if collection_name not in staging:
            staging.append(collection_name)
        _write_manifest(manifest)


def discard_staging(repository, collection_name):
    with _manifest_lock():
        manifest = _read_manifest()
        staging = manifest["staging"].get(repository, [])
        if collection_name in staging:
            staging.remove(collection_name)
        if staging:
            manifest["staging"][repository] = staging
        else:
            manifest["staging"].pop(repository, None)
        _write_manifest(manifest)


def commit_staging(repository, collection_name):
    """Atomically publish a completed generation and queue old data for cleanup."""
    with _manifest_lock():
        manifest = _read_manifest()
        if repository in manifest["deleting"]:
            raise RepositoryIndexDeleting(repository)
        if collection_name not in manifest["staging"].get(repository, []):
            raise ValueError("Staging generation is not registered.")

        previous = manifest["active"].get(repository, LEGACY_COLLECTION)
        manifest["active"][repository] = collection_name
        manifest["staging"][repository].remove(collection_name)
        if not manifest["staging"][repository]:
            manifest["staging"].pop(repository, None)

        if previous == LEGACY_COLLECTION:
            if repository not in manifest["legacy_cleanup"]:
                manifest["legacy_cleanup"].append(repository)
        elif previous != collection_name:
            retired = manifest["retired"].setdefault(repository, [])
            if previous not in retired:
                retired.append(previous)

        _write_manifest(manifest)


def finish_retired_collection(repository, collection_name):
    with _manifest_lock():
        manifest = _read_manifest()
        retired = manifest["retired"].get(repository, [])
        if collection_name in retired:
            retired.remove(collection_name)
        if retired:
            manifest["retired"][repository] = retired
        else:
            manifest["retired"].pop(repository, None)
        _write_manifest(manifest)


def finish_legacy_cleanup(repository):
    with _manifest_lock():
        manifest = _read_manifest()
        manifest["legacy_cleanup"] = [
            item for item in manifest["legacy_cleanup"] if item != repository
        ]
        _write_manifest(manifest)


def mark_deleting(repository):
    with _manifest_lock():
        manifest = _read_manifest()
        if repository not in manifest["deleting"]:
            manifest["deleting"].append(repository)
        _write_manifest(manifest)


def complete_deletion(repository):
    with _manifest_lock():
        manifest = _read_manifest()
        manifest["active"].pop(repository, None)
        manifest["staging"].pop(repository, None)
        manifest["retired"].pop(repository, None)
        manifest["legacy_cleanup"] = [
            item for item in manifest["legacy_cleanup"] if item != repository
        ]
        manifest["deleting"] = [
            item for item in manifest["deleting"] if item != repository
        ]
        _write_manifest(manifest)
