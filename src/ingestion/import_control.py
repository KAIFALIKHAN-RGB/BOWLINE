"""Single-process GitHub imports. Stop requests must never wait on the repo lock."""
from contextvars import ContextVar
from dataclasses import dataclass, field
from secrets import compare_digest, token_urlsafe
from threading import Event, Lock


class ImportCancelled(Exception):
    pass


@dataclass
class ImportJob:
    token: str = field(default_factory=lambda: token_urlsafe(32), repr=False)
    stopped: Event = field(default_factory=Event)
    committing: bool = False


_lock = Lock()
_jobs: dict[str, ImportJob] = {}
_current = ContextVar("github_import", default=None)


def reserve_import(name, exclusive):
    with _lock:
        if name in _jobs or (exclusive and _jobs):
            return None
        job = _jobs[name] = ImportJob()
        return job


def release_import(name, job):
    with _lock:
        if _jobs.get(name) is job:
            del _jobs[name]


def run_import(job, task, url, name, target):
    context = _current.set(job)
    try:
        task(url, name, target)
    finally:
        _current.reset(context)
        release_import(name, job)


def request_stop(name, token):
    with _lock:
        job = _jobs.get(name)
        if not job or not compare_digest(job.token, token):
            return "unavailable"
        if job.committing:
            return "committing"
        job.stopped.set()
        return "stopping"


def is_managed_import():
    return _current.get() is not None


def check_import_cancelled():
    job = _current.get()
    if job and job.stopped.is_set():
        raise ImportCancelled()


def begin_import_commit():
    # Either stop wins or publication wins. Never interrupt a manifest switch.
    job = _current.get()
    if job:
        with _lock:
            check_import_cancelled()
            job.committing = True
