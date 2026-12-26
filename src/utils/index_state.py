import json
from pathlib import Path, PureWindowsPath

from filelock import FileLock

from src.utils.atomic_json import atomic_write_json


STATE_FILE = Path("data/file_hashes.json")
LOCK_FILE = Path("data/file_hashes.lock")


def _read_state_unlocked():
    if not STATE_FILE.exists():
        return {}
    with STATE_FILE.open("r", encoding="utf-8") as file:
        state = json.load(file)
    if not isinstance(state, dict):
        raise ValueError("File hash state must be a JSON object.")
    return state


def load_index_state():
    with FileLock(LOCK_FILE):
        return _read_state_unlocked()


def save_index_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(LOCK_FILE):
        atomic_write_json(STATE_FILE, state)


def _repository_prefix(repo_name):
    return f"{repo_name}/"


def _legacy_key_to_repository_key(file_key, repo_name, repository_root):
    prefix = repo_name + "\\"
    if file_key.startswith(prefix):
        relative = file_key[len(prefix):].replace("\\", "/")
        return _repository_prefix(repo_name) + relative

    slash_prefix = repo_name + "/"
    if file_key.startswith(slash_prefix):
        return file_key

    if repository_root is None:
        return None

    try:
        root = Path(repository_root).expanduser().resolve(strict=False)
        candidate = Path(file_key).expanduser()
        if not candidate.is_absolute():
            candidate = (Path.cwd() / candidate).resolve(strict=False)
        else:
            candidate = candidate.resolve(strict=False)
        relative = candidate.relative_to(root).as_posix()
    except (OSError, RuntimeError, ValueError):
        return None
    return _repository_prefix(repo_name) + relative


def _belongs_to_repository(file_key, repo_name, repository_root):
    if file_key.startswith(_repository_prefix(repo_name)):
        return True
    if file_key.startswith(repo_name + "\\"):
        return True
    normalized = _legacy_key_to_repository_key(
        file_key,
        repo_name,
        repository_root,
    )
    return normalized is not None


def _is_absolute_key(file_key):
    try:
        return Path(file_key).is_absolute() or PureWindowsPath(file_key).is_absolute()
    except (OSError, ValueError):
        return False


def load_repository_state(repo_name, repository_root=None):
    """Load namespaced relative keys and read legacy absolute-path keys."""
    with FileLock(LOCK_FILE):
        state = _read_state_unlocked()

    migrated = {}
    canonical = {}
    prefix = _repository_prefix(repo_name)
    for file_key, file_hash in state.items():
        if not isinstance(file_key, str):
            continue
        if file_key.startswith(prefix):
            canonical[file_key] = file_hash
            continue
        migrated_key = _legacy_key_to_repository_key(
            file_key,
            repo_name,
            repository_root,
        )
        if migrated_key is not None:
            migrated[migrated_key] = file_hash
    return {**migrated, **canonical}


def save_repository_state(repo_name, repo_state, repository_root=None):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(LOCK_FILE):
        state = _read_state_unlocked()
        state = {
            file_key: file_hash
            for file_key, file_hash in state.items()
            if not _belongs_to_repository(
                file_key,
                repo_name,
                repository_root,
            )
        }
        state.update(repo_state)
        atomic_write_json(STATE_FILE, state)


def delete_repository_state(repo_name, repository_root=None):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(LOCK_FILE):
        state = _read_state_unlocked()
        if repository_root is None and any(
            isinstance(file_key, str) and _is_absolute_key(file_key)
            for file_key in state
        ):
            raise ValueError(
                "Cannot safely delete legacy absolute-path hashes without the repository root."
            )
        new_state = {
            file_key: file_hash
            for file_key, file_hash in state.items()
            if not _belongs_to_repository(
                file_key,
                repo_name,
                repository_root,
            )
        }
        atomic_write_json(STATE_FILE, new_state)
