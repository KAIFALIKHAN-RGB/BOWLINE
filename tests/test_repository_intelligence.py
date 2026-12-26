from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.app import app
from src.utils import repositories, repository_paths


client = TestClient(
    app,
    base_url="http://localhost",
    client=("127.0.0.1", 50000),
)


@pytest.fixture
def demo_repository(tmp_path, monkeypatch):
    repository = tmp_path / "demo-repo"
    repository.mkdir()
    (repository / "app.py").write_text(
        "from helper import run\n\n"
        "def main():\n"
        "    return run()\n",
        encoding="utf-8",
    )
    (repository / "helper.py").write_text(
        "def run():\n"
        "    return 1\n",
        encoding="utf-8",
    )
    (repository / "README.md").write_text("notes\n", encoding="utf-8")

    monkeypatch.setattr(repositories, "REPO_FILE", str(tmp_path / "repositories.json"))
    monkeypatch.setattr(repositories, "LOCK_FILE", str(tmp_path / "repositories.lock"))
    monkeypatch.setattr(
        repository_paths,
        "REPO_PATH_FILE",
        str(tmp_path / "repository_paths.json"),
    )
    monkeypatch.setattr(
        repository_paths,
        "LOCK_FILE",
        str(tmp_path / "repository_paths.lock"),
    )

    repositories.save_repository("demo-repo")
    repository_paths.save_repository_path("demo-repo", str(repository))
    return repository


def test_files_returns_indexed_python_files(demo_repository):
    response = client.get("/repositories/demo-repo/files")

    assert response.status_code == 200
    assert response.json() == {
        "repository": "demo-repo",
        "files": ["app.py", "helper.py"],
    }


def test_file_returns_source_and_line_count(demo_repository):
    response = client.get(
        "/repositories/demo-repo/file",
        params={"path": "helper.py"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["path"] == "helper.py"
    assert body["language"] == "python"
    assert body["line_count"] == 2
    assert body["content"] == "def run():\n    return 1\n"


def test_file_rejects_traversal(demo_repository, tmp_path):
    (tmp_path / "secret.py").write_text("secret = True\n", encoding="utf-8")

    response = client.get(
        "/repositories/demo-repo/file",
        params={"path": "../secret.py"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "path must be a repository-relative file path."


def test_file_rejects_absolute_path(demo_repository):
    response = client.get(
        "/repositories/demo-repo/file",
        params={"path": str(Path("C:/Windows/System32/config.py"))},
    )

    assert response.status_code == 400


def test_file_rejects_non_python_files(demo_repository):
    response = client.get(
        "/repositories/demo-repo/file",
        params={"path": "README.md"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Only Python source files can be inspected."


def test_file_rejects_unknown_repository(demo_repository):
    response = client.get(
        "/repositories/unknown-repo/file",
        params={"path": "app.py"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Repository 'unknown-repo' is not indexed."


def test_file_returns_404_when_registered_path_is_missing(demo_repository, monkeypatch):
    monkeypatch.setattr(
        repository_paths,
        "load_repository_paths",
        lambda: {},
    )

    response = client.get(
        "/repositories/demo-repo/files",
    )

    assert response.status_code == 404


def test_graph_returns_real_file_level_imports(demo_repository):
    response = client.get("/repositories/demo-repo/graph")

    assert response.status_code == 200
    body = response.json()
    assert body["repository"] == "demo-repo"
    assert body["nodes"] == ["app.py", "helper.py"]
    assert body["edges"] == [{"source": "app.py", "target": "helper.py"}]
    assert body["total_nodes"] == 2
    assert body["truncated"] is False
