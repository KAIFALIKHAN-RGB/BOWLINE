import json
import asyncio
import subprocess
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from fastapi import BackgroundTasks

from src.api import app as app_module
from src.ingestion import github_import
from src.ingestion import import_control
from src.indexing import indexer
from src.ingestion.github_import import (
    GitHubImportError,
    InvalidGitHubUrl,
    clone_github_repository,
    delete_imported_repository_clone,
    managed_clone_path,
    parse_github_repository_url,
    record_imported_repository,
    remove_managed_clone,
)
from src.utils import index_status as index_status_module
from src.utils import repository_indexes, repository_lock


client = TestClient(
    app_module.app,
    base_url="http://localhost",
    client=("127.0.0.1", 50000),
)


@pytest.fixture(autouse=True)
def isolate_import_state(tmp_path, monkeypatch):
    monkeypatch.setattr(github_import, "MANAGED_DIR", tmp_path / "managed")
    monkeypatch.setattr(
        github_import, "MANIFEST_FILE", tmp_path / "imported_repositories.json"
    )
    monkeypatch.setattr(
        github_import, "LOCK_FILE", tmp_path / "imported_repositories.lock"
    )
    monkeypatch.setattr(
        index_status_module, "STATUS_FILE", tmp_path / "index_status.json"
    )
    monkeypatch.setattr(
        index_status_module, "LOCK_FILE", tmp_path / "index_status.lock"
    )
    monkeypatch.setattr(
        repository_indexes,
        "MANIFEST_FILE",
        tmp_path / "repository_indexes.json",
    )
    monkeypatch.setattr(
        repository_indexes,
        "LOCK_FILE",
        tmp_path / "repository_indexes.lock",
    )
    monkeypatch.setattr(
        repository_lock, "LOCK_DIR", str(tmp_path / "repository_locks")
    )
    index_status_module.index_status.clear()
    index_status_module.index_status_records.clear()
    yield
    index_status_module.index_status.clear()
    index_status_module.index_status_records.clear()


@pytest.mark.parametrize("stage", ["queued", "embedding", "staging"])
def test_stop_import_and_retry(stage, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app_module, "get_allowed_repository_roots", lambda: [tmp_path])
    monkeypatch.setattr(app_module, "load_repositories", lambda: [])
    monkeypatch.setattr(indexer, "get_repository_chunks", lambda name: {})
    monkeypatch.setattr(indexer, "load_repository_state", lambda *args: {})
    collection = MagicMock()
    cleanup = MagicMock()
    publish = MagicMock()
    monkeypatch.setattr(indexer, "create_repository_generation", lambda name: ("stage", collection))
    monkeypatch.setattr(indexer, "cleanup_repository_generation", cleanup)
    monkeypatch.setattr(indexer, "commit_repository_generation", publish)
    monkeypatch.setattr(indexer, "storage_access", nullcontext)
    monkeypatch.setattr(repository_indexes, "discard_staging", MagicMock())

    def clone(repo, target):
        Path(target).mkdir(parents=True)
        (Path(target) / "demo.py").write_text("def example():\n    return 1\n")

    monkeypatch.setattr(app_module, "clone_github_repository", clone)
    tasks = BackgroundTasks()
    request = app_module.GitHubImportRequest(url="https://github.com/example/demo")
    result = asyncio.run(app_module.import_github_repository(request, tasks))
    route = "/repositories/import/cancel"
    assert client.post(route, json={"repository": "demo", "cancel_token": "z"*43}).status_code == 409

    def stop(*args, **kwargs):
        payload = {"repository": "demo", "cancel_token": result["cancel_token"]}
        assert client.post(route, json=payload).status_code == 202
        return [0.1]

    if stage == "queued":
        stop()
    monkeypatch.setattr(indexer, "get_embeddings", stop if stage == "embedding" else lambda texts: [[0.1] for _ in texts])
    collection.upsert.side_effect = stop if stage == "staging" else None
    asyncio.run(tasks())
    assert app_module.get_index_status("demo") == "cancelled"
    assert not (github_import.MANAGED_DIR / "demo").exists()
    assert not app_module.get_repository_path("demo")
    publish.assert_not_called()
    assert cleanup.call_count == int(stage == "staging")
    retry = import_control.reserve_import("demo", True)
    assert retry is not None
    try:
        assert import_control.request_stop("demo", result["cancel_token"]) == "unavailable"
    finally:
        import_control.release_import("demo", retry)


@pytest.mark.parametrize(
    ("raw_url", "owner", "name"),
    [
        ("https://github.com/psf/requests", "psf", "requests"),
        ("https://github.com/psf/requests.git", "psf", "requests"),
        ("https://github.com/psf/requests/", "psf", "requests"),
        ("https://www.github.com/psf/requests", "psf", "requests"),
        ("  https://GitHub.com/psf/requests  ", "psf", "requests"),
        ("https://github.com/psf/requests\n", "psf", "requests"),
    ],
)
def test_parse_accepts_public_repository_urls(raw_url, owner, name):
    repository = parse_github_repository_url(raw_url)

    assert repository.owner == owner
    assert repository.name == name
    assert repository.url == f"https://github.com/{owner}/{name}"
    assert repository.clone_url == f"https://github.com/{owner}/{name}.git"


@pytest.mark.parametrize(
    "raw_url",
    [
        "",
        "   ",
        None,
        "http://github.com/psf/requests",
        "git@github.com:psf/requests.git",
        "ssh://git@github.com/psf/requests",
        "file:///etc/passwd",
        "https://gitlab.com/psf/requests",
        "https://github.com.evil.example/psf/requests",
        "https://evil.example/github.com/psf/requests",
        "https://user:pass@github.com/psf/requests",
        "https://token@github.com/psf/requests",
        "https://github.com:443/psf/requests",
        "https://github.com/psf",
        "https://github.com/psf/requests/tree/main",
        "https://github.com/psf/requests/issues",
        "https://github.com/psf/requests?tab=readme",
        "https://github.com/psf/requests#readme",
        "https://github.com/../requests",
        "https://github.com/psf/..",
        "https://github.com//requests",
        "https://github.com/psf/req%75ests",
        "https://github.com/psf/requests\\evil",
        "https://github.com/-bad/requests",
        "https://github.com/psf/req\nuests",
    ],
)
def test_parse_rejects_unsupported_urls(raw_url):
    with pytest.raises(InvalidGitHubUrl):
        parse_github_repository_url(raw_url)


def test_clone_uses_safe_git_arguments_and_managed_target(monkeypatch):
    recorded = {}

    def fake_run(command, **kwargs):
        recorded["command"] = command
        recorded["kwargs"] = kwargs
        staging = Path(command[-1])
        staging.mkdir(parents=True)
        (staging / "app.py").write_text("value = 1\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(github_import.subprocess, "run", fake_run)
    repository = parse_github_repository_url("https://github.com/psf/requests")
    target = managed_clone_path(repository)

    result = clone_github_repository(repository, target, timeout=30)

    command = recorded["command"]
    assert command[:6] == ["git", "clone", "--depth", "1", "--single-branch", "--no-tags"]
    assert command[6] == "--"
    assert command[7] == "https://github.com/psf/requests.git"
    assert Path(command[8]).parent == github_import.MANAGED_DIR.resolve()
    assert recorded["kwargs"]["shell"] is False
    assert recorded["kwargs"]["timeout"] == 30
    assert recorded["kwargs"]["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert result == target.resolve()
    assert (target / "app.py").is_file()
    assert list(github_import.MANAGED_DIR.glob(".clone-*")) == []


@pytest.mark.parametrize(
    ("failure", "expected_message"),
    [
        (
            subprocess.CompletedProcess(
                ["git"], 128, "", "fatal: repository 'x' not found"
            ),
            "Repository not found",
        ),
        (
            subprocess.CompletedProcess(
                ["git"],
                128,
                "",
                "fatal: unable to access 'x': Could not resolve host: github.com",
            ),
            "Could not reach GitHub",
        ),
        (
            subprocess.CompletedProcess(
                ["git"], 128, "", "fatal: Authentication failed for 'x'"
            ),
            "private or requires authentication",
        ),
        (
            subprocess.TimeoutExpired(["git"], 5),
            "timed out",
        ),
        (
            FileNotFoundError("git"),
            "Git is not installed",
        ),
    ],
)
def test_clone_failures_are_actionable_and_clean_staging(
    monkeypatch, tmp_path, failure, expected_message
):
    def fake_run(command, **kwargs):
        staging = Path(command[-1])
        staging.mkdir(parents=True)
        (staging / "partial.py").write_text("value = 1\n", encoding="utf-8")
        if isinstance(failure, BaseException):
            raise failure
        return failure

    monkeypatch.setattr(github_import.subprocess, "run", fake_run)
    repository = parse_github_repository_url("https://github.com/psf/requests")
    target = managed_clone_path(repository)

    with pytest.raises(GitHubImportError) as error:
        clone_github_repository(repository, target, timeout=5)

    assert expected_message in str(error.value)
    assert str(tmp_path) not in str(error.value)
    assert not target.exists()
    assert list(github_import.MANAGED_DIR.glob(".clone-*")) == []


def test_clone_rejects_destination_outside_managed_directory(tmp_path, monkeypatch):
    fake_run = MagicMock()
    monkeypatch.setattr(github_import.subprocess, "run", fake_run)
    repository = parse_github_repository_url("https://github.com/psf/requests")

    with pytest.raises(GitHubImportError, match="outside the managed"):
        clone_github_repository(repository, tmp_path / "outside")

    fake_run.assert_not_called()
    assert not (tmp_path / "outside").exists()


def test_import_endpoint_rejects_invalid_url_and_does_not_schedule():
    with patch.object(app_module, "run_github_import_task") as mock_task:
        response = client.post(
            "/repositories/import",
            json={"url": "https://gitlab.com/psf/requests"},
        )

    assert response.status_code == 400
    assert "github.com" in response.json()["detail"]
    mock_task.assert_not_called()


def test_import_endpoint_rejects_embedded_credentials():
    with patch.object(app_module, "run_github_import_task") as mock_task:
        response = client.post(
            "/repositories/import",
            json={"url": "https://user:secret@github.com/psf/requests"},
        )

    assert response.status_code == 400
    assert "credentials" in response.json()["detail"]
    mock_task.assert_not_called()


def test_import_endpoint_queues_valid_repository():
    with (
        patch.object(app_module, "get_repo_lock", return_value=nullcontext()),
        patch.object(
            app_module.repository_indexes,
            "get_manifest_snapshot",
            return_value={"deleting": []},
        ),
        patch.object(app_module, "get_index_status", return_value="not_found"),
        patch.object(app_module, "load_imported_repositories", return_value={}),
        patch.object(app_module, "load_repositories", return_value=[]),
        patch.object(app_module, "get_repository_path", return_value=None),
        patch.object(app_module, "set_index_status") as mock_set_status,
        patch.object(app_module, "run_github_import_task") as mock_task,
    ):
        response = client.post(
            "/repositories/import",
            json={"url": "https://github.com/psf/requests"},
        )

    assert response.status_code == 202
    body = response.json()
    assert body["success"] is True
    assert body["repository"] == "requests"
    assert body["status"] == "queued"
    assert body["already_imported"] is False
    mock_set_status.assert_called_once_with("requests", "queued")
    repository = parse_github_repository_url("https://github.com/psf/requests")
    mock_task.assert_called_once_with(
        "https://github.com/psf/requests",
        "requests",
        str(managed_clone_path(repository)),
    )


def test_import_endpoint_returns_existing_import_without_duplicate_work():
    repository = parse_github_repository_url("https://github.com/psf/requests")
    target = managed_clone_path(repository)
    target.mkdir(parents=True)

    with (
        patch.object(app_module, "get_repo_lock", return_value=nullcontext()),
        patch.object(
            app_module.repository_indexes,
            "get_manifest_snapshot",
            return_value={"deleting": []},
        ),
        patch.object(app_module, "get_index_status", return_value="completed"),
        patch.object(
            app_module,
            "load_imported_repositories",
            return_value={
                "requests": {
                    "url": repository.url,
                    "owner": repository.owner,
                    "name": "requests",
                    "path": str(target),
                }
            },
        ),
        patch.object(app_module, "load_repositories", return_value=["requests"]),
        patch.object(app_module, "get_repository_path", return_value=str(target)),
        patch.object(app_module, "set_index_status") as mock_set_status,
        patch.object(app_module, "run_github_import_task") as mock_task,
    ):
        response = client.post(
            "/repositories/import",
            json={"url": "https://github.com/psf/requests"},
        )

    assert response.status_code == 202
    body = response.json()
    assert body["already_imported"] is True
    assert body["status"] == "completed"
    assert body["repository"] == "requests"
    mock_set_status.assert_not_called()
    mock_task.assert_not_called()


def test_import_endpoint_rejects_same_name_from_different_url():
    repository = parse_github_repository_url("https://github.com/psf/requests")

    with (
        patch.object(app_module, "get_repo_lock", return_value=nullcontext()),
        patch.object(
            app_module.repository_indexes,
            "get_manifest_snapshot",
            return_value={"deleting": []},
        ),
        patch.object(app_module, "get_index_status", return_value="completed"),
        patch.object(
            app_module,
            "load_imported_repositories",
            return_value={
                "requests": {
                    "url": "https://github.com/other-owner/requests",
                    "owner": "other-owner",
                    "name": repository.name,
                }
            },
        ),
        patch.object(app_module, "load_repositories", return_value=["requests"]),
        patch.object(app_module, "set_index_status") as mock_set_status,
        patch.object(app_module, "run_github_import_task") as mock_task,
    ):
        response = client.post(
            "/repositories/import",
            json={"url": "https://github.com/psf/requests"},
        )

    assert response.status_code == 409
    assert "another GitHub URL" in response.json()["detail"]
    mock_set_status.assert_not_called()
    mock_task.assert_not_called()


def test_import_endpoint_rejects_registered_local_repository_with_same_name():
    with (
        patch.object(app_module, "get_repo_lock", return_value=nullcontext()),
        patch.object(
            app_module.repository_indexes,
            "get_manifest_snapshot",
            return_value={"deleting": []},
        ),
        patch.object(app_module, "get_index_status", return_value="completed"),
        patch.object(app_module, "load_imported_repositories", return_value={}),
        patch.object(app_module, "load_repositories", return_value=["requests"]),
        patch.object(app_module, "set_index_status") as mock_set_status,
        patch.object(app_module, "run_github_import_task") as mock_task,
    ):
        response = client.post(
            "/repositories/import",
            json={"url": "https://github.com/psf/requests"},
        )

    assert response.status_code == 409
    assert "already registered from another source" in response.json()["detail"]
    mock_set_status.assert_not_called()
    mock_task.assert_not_called()


def test_import_endpoint_rejects_active_import_or_indexing():
    with (
        patch.object(app_module, "get_repo_lock", return_value=nullcontext()),
        patch.object(
            app_module.repository_indexes,
            "get_manifest_snapshot",
            return_value={"deleting": []},
        ),
        patch.object(app_module, "get_index_status", return_value="cloning"),
        patch.object(app_module, "run_github_import_task") as mock_task,
    ):
        response = client.post(
            "/repositories/import",
            json={"url": "https://github.com/psf/requests"},
        )

    assert response.status_code == 409
    assert "already in progress" in response.json()["detail"]
    mock_task.assert_not_called()


def test_import_task_clones_then_hands_off_to_existing_index_pipeline(monkeypatch, tmp_path):
    repository = parse_github_repository_url("https://github.com/psf/requests")
    target = tmp_path / "managed" / "requests"
    status_map = {"requests": "queued"}
    status_updates = []
    index_calls = []

    def fake_get_status(name):
        return status_map.get(name, "not_found")

    def fake_set_status(name, status, detail=None):
        status_map[name] = status
        status_updates.append((status, detail))

    def fake_clone(repo, clone_target):
        Path(clone_target).mkdir(parents=True)
        (Path(clone_target) / "app.py").write_text("value = 1\n", encoding="utf-8")
        return Path(clone_target)

    def fake_index(path, acquire_lock=True):
        index_calls.append((path, acquire_lock))
        status_map["requests"] = "indexing"

    monkeypatch.setattr(app_module, "parse_github_repository_url", lambda url: repository)
    monkeypatch.setattr(app_module, "get_repo_lock", lambda name: nullcontext())
    monkeypatch.setattr(app_module, "get_index_status", fake_get_status)
    monkeypatch.setattr(app_module, "set_index_status", fake_set_status)
    monkeypatch.setattr(app_module, "clone_github_repository", fake_clone)
    monkeypatch.setattr(
        app_module, "resolve_index_repository_path", lambda path: Path(path)
    )
    monkeypatch.setattr(app_module, "index_codebase", fake_index)
    mock_record = MagicMock()
    monkeypatch.setattr(app_module, "record_imported_repository", mock_record)
    mock_remove = MagicMock()
    monkeypatch.setattr(app_module, "remove_managed_clone", mock_remove)

    app_module.run_github_import_task(
        "https://github.com/psf/requests", "requests", str(target)
    )

    assert index_calls == [(str(target), False)]
    assert [status for status, _ in status_updates] == [
        "cloning",
        "indexing",
        "completed",
    ]
    assert status_map["requests"] == "completed"
    mock_record.assert_called_once_with(repository, Path(target))
    mock_remove.assert_not_called()


def test_import_task_reports_clone_failure_and_cleans_up(monkeypatch, tmp_path):
    repository = parse_github_repository_url("https://github.com/psf/requests")
    target = tmp_path / "managed" / "requests"
    status_map = {"requests": "queued"}
    status_updates = []

    def fake_get_status(name):
        return status_map.get(name, "not_found")

    def fake_set_status(name, status, detail=None):
        status_map[name] = status
        status_updates.append((status, detail))

    def fake_clone(repo, clone_target):
        raise GitHubImportError("Repository not found. Check the URL and make sure the repository is public.")

    monkeypatch.setattr(app_module, "parse_github_repository_url", lambda url: repository)
    monkeypatch.setattr(app_module, "get_repo_lock", lambda name: nullcontext())
    monkeypatch.setattr(app_module, "get_index_status", fake_get_status)
    monkeypatch.setattr(app_module, "set_index_status", fake_set_status)
    monkeypatch.setattr(app_module, "clone_github_repository", fake_clone)
    mock_index = MagicMock()
    monkeypatch.setattr(app_module, "index_codebase", mock_index)
    mock_record = MagicMock()
    monkeypatch.setattr(app_module, "record_imported_repository", mock_record)
    mock_remove = MagicMock()
    monkeypatch.setattr(app_module, "remove_managed_clone", mock_remove)

    app_module.run_github_import_task(
        "https://github.com/psf/requests", "requests", str(target)
    )

    assert status_map["requests"] == "failed"
    assert status_updates[-1][0] == "failed"
    assert "Repository not found" in status_updates[-1][1]
    mock_index.assert_not_called()
    mock_record.assert_not_called()
    mock_remove.assert_called_once_with("requests", str(target))


def test_import_task_reports_index_failure_without_leaking_paths(monkeypatch, tmp_path):
    repository = parse_github_repository_url("https://github.com/psf/requests")
    target = tmp_path / "managed" / "requests"
    status_map = {"requests": "queued"}
    status_updates = []

    def fake_get_status(name):
        return status_map.get(name, "not_found")

    def fake_set_status(name, status, detail=None):
        status_map[name] = status
        status_updates.append((status, detail))

    def fake_clone(repo, clone_target):
        Path(clone_target).mkdir(parents=True)
        return Path(clone_target)

    def fail_index(path, acquire_lock=True):
        raise RuntimeError(f"Could not read {tmp_path / 'managed' / 'requests'}")

    monkeypatch.setattr(app_module, "parse_github_repository_url", lambda url: repository)
    monkeypatch.setattr(app_module, "get_repo_lock", lambda name: nullcontext())
    monkeypatch.setattr(app_module, "get_index_status", fake_get_status)
    monkeypatch.setattr(app_module, "set_index_status", fake_set_status)
    monkeypatch.setattr(app_module, "clone_github_repository", fake_clone)
    monkeypatch.setattr(
        app_module, "resolve_index_repository_path", lambda path: Path(path)
    )
    monkeypatch.setattr(app_module, "index_codebase", fail_index)
    mock_record = MagicMock()
    monkeypatch.setattr(app_module, "record_imported_repository", mock_record)
    mock_remove = MagicMock()
    monkeypatch.setattr(app_module, "remove_managed_clone", mock_remove)

    app_module.run_github_import_task(
        "https://github.com/psf/requests", "requests", str(target)
    )

    assert status_map["requests"] == "failed"
    detail = status_updates[-1][1]
    assert "Indexing failed" in detail
    assert str(tmp_path) not in detail
    mock_record.assert_not_called()
    mock_remove.assert_called_once_with("requests", str(target))


def test_import_task_skips_when_import_was_cancelled(monkeypatch, tmp_path):
    repository = parse_github_repository_url("https://github.com/psf/requests")
    target = tmp_path / "managed" / "requests"

    monkeypatch.setattr(app_module, "parse_github_repository_url", lambda url: repository)
    monkeypatch.setattr(app_module, "get_repo_lock", lambda name: nullcontext())
    monkeypatch.setattr(app_module, "get_index_status", lambda name: "not_found")
    mock_clone = MagicMock()
    monkeypatch.setattr(app_module, "clone_github_repository", mock_clone)

    app_module.run_github_import_task(
        "https://github.com/psf/requests", "requests", str(target)
    )

    mock_clone.assert_not_called()


def test_delete_imported_clone_removes_managed_copy_only():
    repository = parse_github_repository_url("https://github.com/psf/requests")
    target = managed_clone_path(repository)
    target.mkdir(parents=True)
    (target / "app.py").write_text("value = 1\n", encoding="utf-8")
    local_repository = Path(github_import.MANAGED_DIR).parent / "local-requests"
    local_repository.mkdir()
    (local_repository / "app.py").write_text("value = 2\n", encoding="utf-8")
    record_imported_repository(repository, target)

    assert delete_imported_repository_clone("requests") is True

    assert not target.exists()
    assert github_import.get_imported_repository("requests") is None
    assert (local_repository / "app.py").is_file()
    assert delete_imported_repository_clone("requests") is False
    assert (local_repository / "app.py").is_file()


def test_delete_imported_clone_refuses_path_outside_managed_directory(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.py").write_text("value = 1\n", encoding="utf-8")
    github_import.MANIFEST_FILE.write_text(
        json.dumps(
            {
                "requests": {
                    "url": "https://github.com/psf/requests",
                    "owner": "psf",
                    "name": "requests",
                    "path": str(outside),
                }
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(GitHubImportError, match="outside the managed"):
        delete_imported_repository_clone("requests")

    assert (outside / "keep.py").is_file()
    assert github_import.get_imported_repository("requests") is not None


def test_remove_managed_clone_refuses_path_outside_managed_directory(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()

    with pytest.raises(GitHubImportError, match="outside the managed"):
        remove_managed_clone("requests", outside)

    assert outside.exists()


def test_finish_repository_deletion_cleans_imported_clone():
    with (
        patch.object(app_module, "get_repository_path", return_value=None),
        patch.object(app_module, "delete_repository_index_data"),
        patch.object(app_module, "delete_repository_state"),
        patch.object(app_module, "delete_repository_chunks"),
        patch.object(app_module, "delete_repository"),
        patch.object(app_module, "delete_repository_path"),
        patch.object(app_module, "clear_index_status"),
        patch.object(app_module.repository_indexes, "complete_deletion"),
        patch.object(
            app_module, "delete_imported_repository_clone", return_value=True
        ) as mock_delete_clone,
    ):
        app_module._finish_repository_deletion("requests")

    mock_delete_clone.assert_called_once_with("requests")


def test_index_status_exposes_failure_detail_and_recovers_cloning(monkeypatch, tmp_path):
    index_status_module.set_index_status(
        "requests", "failed", detail="Repository not found."
    )
    with patch.object(app_module, "get_index_status", return_value="failed"):
        response = client.get("/index/status/requests")
    assert response.status_code == 200
    assert response.json() == {
        "repository": "requests",
        "status": "failed",
        "detail": "Repository not found.",
    }

    index_status_module.STATUS_FILE.write_text(
        json.dumps(
            {
                "cloning_repo": {
                    "status": "cloning",
                    "updated_at": "old",
                }
            }
        ),
        encoding="utf-8",
    )
    index_status_module.recover_interrupted_indexing()

    record = index_status_module.get_index_status_record("cloning_repo")
    assert record["status"] == "failed"
    assert "interrupted" in record["detail"].lower()
