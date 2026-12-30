import json
import os
import re
import shutil
import signal
import subprocess
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from urllib.parse import urlsplit

from filelock import FileLock

from src.utils.atomic_json import atomic_write_json
from src.ingestion.import_control import ImportCancelled, check_import_cancelled, is_managed_import


MANAGED_DIR = Path("data/imported_repositories")
MANIFEST_FILE = Path("data/imported_repositories.json")
LOCK_FILE = Path("data/imported_repositories.lock")
CLONE_TIMEOUT_SECONDS = 120

_PROCESS_LOCK = RLock()
_OWNER_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_ALLOWED_HOSTS = {"github.com", "www.github.com"}


class InvalidGitHubUrl(ValueError):
    """Raised when a GitHub repository URL is not accepted."""


class GitHubImportError(RuntimeError):
    """Raised when a public repository cannot be imported."""


class GitHubImportConflict(GitHubImportError):
    """Raised when an import would conflict with an existing repository."""


@dataclass(frozen=True)
class GitHubRepository:
    owner: str
    name: str
    url: str
    clone_url: str


def _timestamp():
    return datetime.now(timezone.utc).isoformat()


def parse_github_repository_url(raw_url):
    """Accept only public HTTPS github.com repository URLs."""
    if not isinstance(raw_url, str):
        raise InvalidGitHubUrl("Repository URL must be text.")

    candidate = raw_url.strip()
    if not candidate:
        raise InvalidGitHubUrl("Enter a GitHub repository URL.")
    if len(candidate) > 300:
        raise InvalidGitHubUrl("Repository URL is too long.")
    if any(character in candidate for character in ("\\", "\n", "\r", "\t", " ")):
        raise InvalidGitHubUrl("Repository URL contains unsupported characters.")
    if "%" in candidate:
        raise InvalidGitHubUrl("Repository URL must not contain encoded characters.")

    parsed = urlsplit(candidate)
    if parsed.scheme.lower() != "https":
        raise InvalidGitHubUrl("Use an https://github.com/owner/repository URL.")
    if parsed.username is not None or parsed.password is not None:
        raise InvalidGitHubUrl("Repository URL must not include credentials.")
    if parsed.port is not None:
        raise InvalidGitHubUrl("Repository URL must not include a port.")
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise InvalidGitHubUrl("Only github.com repository URLs are supported.")
    if parsed.query or parsed.fragment:
        raise InvalidGitHubUrl("Repository URL must not include a query or fragment.")

    path = parsed.path
    if not path.startswith("/"):
        raise InvalidGitHubUrl("Use an https://github.com/owner/repository URL.")
    parts = path.strip("/").split("/")
    if any(part in {"", ".", ".."} for part in parts) or len(parts) != 2:
        raise InvalidGitHubUrl(
            "Use the repository root URL: https://github.com/owner/repository."
        )

    owner, repository_name = parts
    if repository_name.endswith(".git"):
        repository_name = repository_name[:-4]
    if not _OWNER_PATTERN.match(owner):
        raise InvalidGitHubUrl("GitHub repository owner is not valid.")
    if (
        not _REPOSITORY_PATTERN.match(repository_name)
        or repository_name in {".", ".."}
        or repository_name.endswith(".git")
    ):
        raise InvalidGitHubUrl("GitHub repository name is not valid.")

    canonical_url = f"https://github.com/{owner}/{repository_name}"
    return GitHubRepository(
        owner=owner,
        name=repository_name,
        url=canonical_url,
        clone_url=f"{canonical_url}.git",
    )


def managed_clone_path(repository):
    root = MANAGED_DIR.resolve()
    target = (root / repository.name).resolve()
    if target.parent != root:
        raise InvalidGitHubUrl("GitHub repository name is not valid.")
    return target


@contextmanager
def _manifest_lock():
    MANIFEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _PROCESS_LOCK:
        with FileLock(LOCK_FILE):
            yield


def _read_manifest():
    if not MANIFEST_FILE.exists():
        return {}
    with MANIFEST_FILE.open("r", encoding="utf-8") as file:
        manifest = json.load(file)
    if not isinstance(manifest, dict):
        raise ValueError("Imported repository manifest must be a JSON object.")
    return manifest


def load_imported_repositories():
    with _manifest_lock():
        return _read_manifest()


def get_imported_repository(repository_name):
    return load_imported_repositories().get(repository_name)


def record_imported_repository(repository, target):
    resolved_target = Path(target).resolve()
    if resolved_target.parent != MANAGED_DIR.resolve():
        raise GitHubImportError("Managed clone path is not valid.")
    record = {
        "url": repository.url,
        "owner": repository.owner,
        "name": repository.name,
        "path": str(resolved_target),
        "status": "completed",
        "imported_at": _timestamp(),
    }
    with _manifest_lock():
        manifest = _read_manifest()
        manifest[repository.name] = record
        atomic_write_json(MANIFEST_FILE, manifest)
    return record


def remove_imported_repository(repository_name):
    with _manifest_lock():
        manifest = _read_manifest()
        if repository_name not in manifest:
            return False
        del manifest[repository_name]
        atomic_write_json(MANIFEST_FILE, manifest)
        return True


def _managed_target_for_name(repository_name):
    root = MANAGED_DIR.resolve()
    if (
        not repository_name
        or repository_name in {".", ".."}
        or os.path.basename(repository_name) != repository_name
        or "/" in repository_name
        or "\\" in repository_name
    ):
        raise GitHubImportError("Managed clone path is not valid.")
    target = (root / repository_name).resolve()
    if target.parent != root:
        raise GitHubImportError("Managed clone path is not valid.")
    return target


def cleanup_stale_clone_staging():
    """Remove leftover partial clones after an interrupted import."""
    root = MANAGED_DIR.resolve()
    if not root.is_dir():
        return
    for entry in root.iterdir():
        if entry.is_dir() and entry.name.startswith(".clone-"):
            shutil.rmtree(entry, ignore_errors=True)


def _describe_clone_failure(stderr):
    message = (stderr or "").lower()
    if any(
        marker in message
        for marker in (
            "could not resolve host",
            "unable to access",
            "failed to connect",
            "couldn't connect",
            "network is unreachable",
            "connection timed out",
            "connection reset",
        )
    ):
        return "Could not reach GitHub. Check your network connection and try again."
    if "remote branch" in message and "not found" in message:
        return "The repository has no branches to clone."
    if any(
        marker in message
        for marker in (
            "not found",
            "does not exist",
            "not a git repository",
        )
    ):
        return "Repository not found. Check the URL and make sure the repository is public."
    if any(
        marker in message
        for marker in (
            "authentication failed",
            "could not read username",
            "terminal prompts disabled",
            "permission denied",
            "could not read password",
        )
    ):
        return (
            "This repository is private or requires authentication. "
            "Only public repositories can be imported."
        )
    return "Could not clone the repository from GitHub."


def _run_clone(command, environment, timeout):
    if not is_managed_import():
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                              env=environment, shell=False, check=False)

    deadline = time.monotonic() + timeout
    with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          text=True, env=environment, start_new_session=os.name == "posix") as git:
        try:
            while True:
                check_import_cancelled()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    _, stderr = git.communicate(timeout=min(0.5, remaining))
                    return subprocess.CompletedProcess(command, git.returncode, stderr=stderr)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if git.poll() is None:
                try:
                    if os.name == "posix":
                        os.killpg(git.pid, signal.SIGKILL)
                    elif os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(git.pid), "/T", "/F"],
                                       capture_output=True, timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                git.kill()


def clone_github_repository(repository, target, timeout=CLONE_TIMEOUT_SECONDS):
    """Clone a validated public repository into the managed directory."""
    root = MANAGED_DIR.resolve()
    root.mkdir(parents=True, exist_ok=True)
    resolved_target = Path(target).resolve()
    if resolved_target.parent != root:
        raise GitHubImportError(
            "Clone destination is outside the managed repository directory."
        )
    if resolved_target.exists():
        raise GitHubImportConflict("A managed clone already exists for this repository.")

    staging = root / f".clone-{repository.name}-{uuid.uuid4().hex}"
    environment = os.environ.copy()
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GCM_INTERACTIVE"] = "Never"
    command = [
        "git",
        "clone",
        "--depth",
        "1",
        "--single-branch",
        "--no-tags",
        "--",
        repository.clone_url,
        str(staging),
    ]

    try:
        result = _run_clone(command, environment, timeout)
    except ImportCancelled:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except FileNotFoundError as error:
        shutil.rmtree(staging, ignore_errors=True)
        raise GitHubImportError(
            "Git is not installed or is not available on the server."
        ) from error
    except subprocess.TimeoutExpired as error:
        shutil.rmtree(staging, ignore_errors=True)
        raise GitHubImportError(
            f"Cloning timed out after {timeout} seconds."
        ) from error
    except OSError as error:
        shutil.rmtree(staging, ignore_errors=True)
        raise GitHubImportError("Git could not be started.") from error

    if result.returncode != 0:
        shutil.rmtree(staging, ignore_errors=True)
        raise GitHubImportError(_describe_clone_failure(result.stderr))

    if not staging.is_dir():
        raise GitHubImportError("Git did not create a repository directory.")
    try:
        os.replace(staging, resolved_target)
    except OSError as error:
        shutil.rmtree(staging, ignore_errors=True)
        raise GitHubImportError(
            "The cloned repository could not be moved into the managed directory."
        ) from error
    return resolved_target


def remove_managed_clone(repository_name, target=None):
    """Remove only a clone inside the managed directory and its manifest entry."""
    resolved_target = (
        Path(target).resolve()
        if target is not None
        else _managed_target_for_name(repository_name)
    )
    if resolved_target.parent != MANAGED_DIR.resolve():
        raise GitHubImportError(
            "Refusing to remove a path outside the managed repository directory."
        )
    if resolved_target.exists():
        shutil.rmtree(resolved_target)
    return remove_imported_repository(repository_name)


def delete_imported_repository_clone(repository_name):
    """Delete the managed clone for an imported repository, never a local folder."""
    entry = get_imported_repository(repository_name)
    if not entry:
        return False
    root = MANAGED_DIR.resolve()
    try:
        recorded_path = Path(entry.get("path", "")).resolve()
    except (OSError, RuntimeError, ValueError) as error:
        raise GitHubImportError("Recorded managed clone path is not valid.") from error
    if recorded_path.parent != root:
        raise GitHubImportError(
            "Recorded managed clone path is outside the managed repository directory."
        )
    if recorded_path.exists():
        shutil.rmtree(recorded_path)
    remove_imported_repository(repository_name)
    return True
