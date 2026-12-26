import asyncio
from contextlib import nullcontext
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from src.api.app import get_repo_lock, health, run_indexing_task
from src.utils.index_status import set_index_status
from src.utils import index_status as index_status_module
from src.utils import repository_indexes
from src.utils import repository_lock
from src.storage import storage_lock
from src.indexing import indexer
from src.embeddings import embedder
from src.storage import chroma_store
from src.storage.storage_lock import storage_access

from src.api.app import app


client = TestClient(
    app,
    base_url="http://localhost",
    client=("127.0.0.1", 50000),
)


@pytest.fixture(autouse=True)
def isolate_persisted_index_status(tmp_path, monkeypatch):
    monkeypatch.setattr(index_status_module, "STATUS_FILE", tmp_path / "index_status.json")
    monkeypatch.setattr(index_status_module, "LOCK_FILE", tmp_path / "index_status.lock")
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
    monkeypatch.setattr(repository_lock, "LOCK_DIR", str(tmp_path / "repository_locks"))
    monkeypatch.setattr(storage_lock, "LOCK_FILE", str(tmp_path / "chroma_storage.lock"))
    index_status_module.index_status.clear()
    index_status_module.index_status_records.clear()
    yield
    index_status_module.index_status.clear()
    index_status_module.index_status_records.clear()


def test_root_endpoint():
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {
        "message": "Codebase RAG API is running."
    }


def test_query_rejects_empty_query():
    response = client.post(
        "/query",
        json={"query": "", "repository": "sample_repo"},
    )

    assert response.status_code == 422


def test_query_rejects_whitespace_only_query():
    response = client.post(
        "/query",
        json={"query": "   ", "repository": "sample_repo"},
    )

    assert response.status_code == 422


def test_query_rejects_missing_repository():
    response = client.post(
        "/query",
        json={"query": "What does the code do?"},
    )

    assert response.status_code == 422


def test_query_defaults_to_vector_retrieval_mode():
    expected = {
        "answer": "The function adds two numbers.",
        "sources": [],
        "repository": "sample_repo",
    }

    with (
        patch("src.api.app.load_repositories", return_value=["sample_repo"]),
        patch("src.api.app.run_rag_pipeline", return_value=expected) as pipeline,
    ):
        response = client.post(
            "/query",
            json={"query": "What does add do?", "repository": "sample_repo"},
        )

    assert response.status_code == 200
    pipeline.assert_called_once_with("What does add do?", "sample_repo")


def test_query_accepts_graph_retrieval_mode_and_reports_graph_sources():
    expected = {
        "answer": "The function adds two numbers.",
        "sources": [
            {
                "code": "def helper(): return 1",
                "metadata": {
                    "repository": "sample_repo",
                    "file_path": "src/helper.py",
                },
                "distance": 0.2,
                "similarity": 80.0,
                "ranking_score": 83.0,
                "source_origin": "graph",
            }
        ],
        "repository": "sample_repo",
        "retrieval_time_ms": 4.0,
        "retrieval_mode": "graph",
        "retrieval_fallback": None,
    }

    with (
        patch("src.api.app.load_repositories", return_value=["sample_repo"]),
        patch("src.api.app.run_rag_pipeline", return_value=expected) as pipeline,
    ):
        response = client.post(
            "/query",
            json={
                "query": "What does add do?",
                "repository": "sample_repo",
                "retrieval_mode": "graph",
            },
        )

    assert response.status_code == 200
    assert response.json()["sources"][0]["source_origin"] == "graph"
    pipeline.assert_called_once_with(
        "What does add do?",
        "sample_repo",
        graph_aware=True,
    )


def test_query_rejects_unknown_retrieval_mode():
    response = client.post(
        "/query",
        json={
            "query": "What does the code do?",
            "repository": "sample_repo",
            "retrieval_mode": "rerank",
        },
    )

    assert response.status_code == 422


def test_query_returns_404_for_unknown_repository():
    with patch(
        "src.api.app.load_repositories",
        return_value=[],
    ):
        response = client.post(
            "/query",
            json={
                "query": "What does the code do?",
                "repository": "unknown_repo",
            },
        )

    assert response.status_code == 404


def test_query_returns_pipeline_result():
    expected = {
        "answer": "The function adds two numbers.",
        "sources": [],
        "repository": "sample_repo",
    }

    with (
        patch(
            "src.api.app.load_repositories",
            return_value=["sample_repo"],
        ),
        patch(
            "src.api.app.run_rag_pipeline",
            return_value=expected,
        ) as mock_pipeline,
    ):
        response = client.post(
            "/query",
            json={
                "query": "What does add do?",
                "repository": "sample_repo",
            },
        )

    assert response.status_code == 200
    assert response.json() == expected
    mock_pipeline.assert_called_once_with(
        "What does add do?",
        "sample_repo",
    )


def test_query_holds_repository_lock_while_reading_generation(monkeypatch):
    entered = False

    class TrackedLock:
        def __enter__(self):
            nonlocal entered
            entered = True

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("src.api.app.get_repo_lock", lambda name: TrackedLock())
    monkeypatch.setattr("src.api.app.load_repositories", lambda: ["sample_repo"])

    def pipeline(query, repository):
        assert entered
        return {"answer": "grounded", "sources": [], "retrieval_time_ms": 1.0}

    monkeypatch.setattr("src.api.app.run_rag_pipeline", pipeline)
    response = client.post(
        "/query",
        json={"query": "where is it", "repository": "sample_repo"},
    )

    assert response.status_code == 200
    assert response.json()["answer"] == "grounded"


def test_query_can_opt_into_react_agent(monkeypatch):
    agent = MagicMock()
    agent.run.return_value = "The parser is in parser.py."
    agent_class = MagicMock(return_value=agent)

    with (
        patch(
            "src.api.app.load_repositories",
            return_value=["sample_repo"],
        ),
        patch("src.api.app.ReActAgent", agent_class),
        patch("src.api.app.run_rag_pipeline") as mock_pipeline,
    ):
        response = client.post(
            "/query",
            json={
                "query": "Where is parsing implemented?",
                "repository": "sample_repo",
                "agent": True,
            },
        )

    assert response.status_code == 200
    assert response.json() == {
        "answer": "The parser is in parser.py.",
        "sources": [],
        "repository": "sample_repo",
    }
    agent_class.assert_called_once_with("sample_repo")
    agent.run.assert_called_once_with("Where is parsing implemented?")
    mock_pipeline.assert_not_called()


def test_query_agent_executes_repository_tool_end_to_end(
    monkeypatch,
    tmp_path,
):
    repository = tmp_path / "demo-repository"
    source_file = repository / "src" / "sample.py"
    source_file.parent.mkdir(parents=True)
    source_file.write_text(
        "def greet():\n    return 'hello from the repository'\n",
        encoding="utf-8",
    )

    responses = iter(
        [
            SimpleNamespace(
                text=(
                    "TOOL_CALL\n"
                    '{"name":"read_source","arguments":'
                    '{"file_path":"src/sample.py","start_line":1,"end_line":2}}'
                )
            ),
            SimpleNamespace(
                text="FINAL_ANSWER\nThe repository defines greet in src/sample.py."
            ),
        ]
    )
    model = MagicMock()
    model.models.generate_content.side_effect = lambda **kwargs: next(responses)

    monkeypatch.setattr(
        "src.utils.repository_paths.load_repository_paths",
        lambda: {"demo-repository": str(repository)},
    )
    monkeypatch.setattr(
        "src.agents.react_agent._get_react_client",
        lambda: model,
    )
    monkeypatch.setattr(
        "src.agents.code_intelligence.retriever_module.collection",
        MagicMock(),
    )

    with patch(
        "src.api.app.load_repositories",
        return_value=["demo-repository"],
    ):
        response = client.post(
            "/query",
            json={
                "query": "Where is greet defined?",
                "repository": "demo-repository",
                "agent": True,
            },
        )

    assert response.status_code == 200
    assert response.json() == {
        "answer": "The repository defines greet in src/sample.py.",
        "sources": [],
        "repository": "demo-repository",
    }
    assert model.models.generate_content.call_count == 2
    second_prompt = model.models.generate_content.call_args_list[1].kwargs[
        "contents"
    ]
    assert "hello from the repository" in second_prompt


def test_query_exposes_typed_retrieval_sources_and_timing():
    source = {
        "code": "def example(): return 1",
        "metadata": {
            "repository": "sample_repo",
            "file_path": "src/example.py",
            "name": "example",
            "type": "FunctionDef",
            "start_line": 1,
            "end_line": 1,
            "parameters": "",
            "parent_class": "None",
            "return_type": "None",
        },
        "distance": 0.2,
        "similarity": 80.0,
        "ranking_score": 83.0,
        "source_origin": "vector",
    }
    with (
        patch("src.api.app.load_repositories", return_value=["sample_repo"]),
        patch(
            "src.api.app.run_rag_pipeline",
            return_value={
                "answer": "It returns one.",
                "sources": [source],
                "retrieval_time_ms": 4.5,
            },
        ),
    ):
        response = client.post(
            "/query",
            json={"query": "What does example do?", "repository": "sample_repo"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "answer": "It returns one.",
        "sources": [source],
        "repository": "sample_repo",
        "retrieval_time_ms": 4.5,
    }


def test_query_returns_500_when_pipeline_fails():
    with (
        patch(
            "src.api.app.load_repositories",
            return_value=["sample_repo"],
        ),
        patch(
            "src.api.app.run_rag_pipeline",
            side_effect=RuntimeError("Pipeline failure"),
        ),
    ):
        response = client.post(
            "/query",
            json={
                "query": "What does add do?",
                "repository": "sample_repo",
            },
        )

    assert response.status_code == 500
    assert response.json()["detail"] == "Internal server error."
    assert "Pipeline failure" not in response.json()["detail"]
    

def test_health_returns_healthy_when_chromadb_is_available():
    with (
        patch("src.api.app.check_connection") as check_connection,
        patch("src.api.app.get_model_status", return_value="not_loaded"),
    ):
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "api": "available",
        "chromadb": "connected",
        "embedding_model": "not_loaded",
    }
    check_connection.assert_called_once_with()


def test_health_returns_503_when_chromadb_fails():
    with patch(
        "src.api.app.check_connection",
        side_effect=RuntimeError("ChromaDB unavailable"),
    ), patch("src.api.app.get_model_status", return_value="unavailable"):
        response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "api": "available",
        "chromadb": "unavailable",
        "embedding_model": "unavailable",
        "detail": "ChromaDB unavailable.",
    }


def test_health_does_not_require_a_code_chunks_collection():
    with (
        patch("src.api.app.check_connection") as check_connection,
        patch("src.api.app.get_model_status", return_value="not_loaded"),
        patch(
            "src.storage.chroma_store.get_existing_collection_unlocked",
            side_effect=AssertionError("health must not open a collection"),
        ) as get_collection,
    ):
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["chromadb"] == "connected"
    assert response.json()["embedding_model"] == "not_loaded"
    check_connection.assert_called_once_with()
    get_collection.assert_not_called()


def test_app_import_does_not_load_model_or_open_chroma_collection():
    assert not embedder.is_model_loaded()
    assert chroma_store.client is None
    assert chroma_store.collection is None


def test_health_reports_unavailable_model_without_failing_chroma_health():
    with (
        patch("src.api.app.check_connection"),
        patch("src.api.app.get_model_status", return_value="unavailable"),
    ):
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "api": "available",
        "chromadb": "connected",
        "embedding_model": "unavailable",
    }


def test_non_loopback_clients_are_rejected():
    remote_client = TestClient(
        app,
        base_url="http://localhost",
        client=("192.0.2.10", 50000),
        headers={"X-Forwarded-For": "127.0.0.1"},
    )

    response = remote_client.get("/")

    assert response.status_code == 403
    assert response.json()["detail"] == "This API accepts local connections only."


def test_health_connectivity_check_waits_for_shared_storage_access():
    entered = Event()
    release = Event()
    counted = Event()
    async def call_health():
        def check_connection():
            with storage_access():
                counted.set()

        with (
            patch("src.api.app.check_connection", side_effect=check_connection),
            patch("src.api.app.get_model_status", return_value="not_loaded"),
        ):
            await health()

    def hold_storage():
        with storage_access():
            entered.set()
            release.wait(timeout=2)

    holder = Thread(target=hold_storage)
    holder.start()
    assert entered.wait(timeout=2)

    health_thread = Thread(target=lambda: asyncio.run(call_health()))
    health_thread.start()
    assert not counted.wait(timeout=0.1)

    release.set()
    health_thread.join(timeout=2)
    holder.join(timeout=2)
    assert counted.is_set()


def test_index_rejects_invalid_repository_path(tmp_path):
    response = client.post(
        "/index",
        json={"repo_path": str(tmp_path / "does-not-exist")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid repository path."


def test_index_rejects_existing_file_path_without_scheduling_task(tmp_path):
    file_path = tmp_path / "not_a_repository.py"
    file_path.write_text("value = 1\n", encoding="utf-8")
    with (
        patch("src.api.app.save_repository_path") as mock_save_path,
        patch("src.api.app.run_indexing_task") as mock_task,
    ):
        response = client.post(
            "/index",
            json={"repo_path": str(file_path)},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid repository path."
    mock_save_path.assert_not_called()
    mock_task.assert_not_called()


def test_index_rejects_paths_outside_allowed_roots(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEBASE_ALLOWED_REPOSITORY_ROOTS", "")

    with (
        patch("src.api.app.save_repository_path") as mock_save_path,
        patch("src.api.app.run_indexing_task") as mock_task,
    ):
        response = client.post("/index", json={"repo_path": str(Path.home())})

    assert response.status_code == 403
    assert response.json()["detail"] == (
        "Repository path is outside the configured allowed roots."
    )
    mock_save_path.assert_not_called()
    mock_task.assert_not_called()


def test_index_rejects_repository_symlink_that_resolves_outside_allowed_roots(
    tmp_path,
    monkeypatch,
):
    allowed_root = tmp_path / "allowed"
    allowed_root.mkdir()
    outside_repo = tmp_path / "outside" / "repo"
    outside_repo.mkdir(parents=True)
    linked_repo = allowed_root / "linked-repo"
    try:
        linked_repo.symlink_to(outside_repo, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("This Windows environment does not permit directory symlinks.")
    monkeypatch.setenv("CODEBASE_ALLOWED_REPOSITORY_ROOTS", str(allowed_root))

    with patch("src.api.app.run_indexing_task") as mock_task:
        response = client.post("/index", json={"repo_path": str(linked_repo)})

    assert response.status_code == 403
    mock_task.assert_not_called()


def test_index_rejects_missing_repo_path():
    response = client.post("/index", json={})

    assert response.status_code == 422


def test_index_starts_background_task_for_valid_repository(tmp_path, monkeypatch):
    from unittest.mock import patch

    repo_path = tmp_path / "sample_repo"
    repo_path.mkdir()
    monkeypatch.setenv("CODEBASE_ALLOWED_REPOSITORY_ROOTS", str(tmp_path))

    with (
        patch("src.api.app.os.path.exists", return_value=True),
        patch("src.api.app.os.path.isdir", return_value=True),
        patch("src.api.app.save_repository_path", return_value=None) as mock_save_path,
        patch("src.api.app.run_indexing_task") as mock_task,
        patch(
            "src.utils.repository_paths.REPO_PATH_FILE",
            str(tmp_path / "repository_paths.json"),
            
        ),
        patch(
            "src.utils.repository_paths.LOCK_FILE",
            str(tmp_path / "repository_paths.lock"),
            create=True,
        ),
    ):
        response = client.post(
            "/index",
            json={"repo_path": str(repo_path)},
        )

    assert response.status_code == 202
    assert response.json()["success"] is True
    assert response.json()["repositories"] == "sample_repo"
    mock_task.assert_called_once_with(str(repo_path), "sample_repo")
    mock_save_path.assert_called_once_with("sample_repo", str(repo_path))


def test_index_rejects_duplicate_active_indexing(tmp_path, monkeypatch):
    repo_path = tmp_path / "sample_repo"
    repo_path.mkdir()
    monkeypatch.setenv("CODEBASE_ALLOWED_REPOSITORY_ROOTS", str(tmp_path))
    set_index_status("sample_repo", "indexing")

    try:
        with (
            patch("src.api.app.os.path.exists", return_value=True),
            patch("src.api.app.os.path.isdir", return_value=True),
            patch("src.api.app.save_repository_path") as mock_save_path,
            patch("src.api.app.run_indexing_task") as mock_task,
        ):
            response = client.post("/index", json={"repo_path": str(repo_path)})
    finally:
        from src.utils.index_status import clear_index_status

        clear_index_status("sample_repo")

    assert response.status_code == 409
    mock_save_path.assert_not_called()
    mock_task.assert_not_called()


def test_index_status_returns_status():
    with patch(
        "src.api.app.get_index_status",
        return_value="completed",
    ):
        response = client.get("/index/status/sample_repo")

    assert response.status_code == 200
    assert response.json() == {
        "repository": "sample_repo",
        "status": "completed",
    }


def test_index_status_returns_404_for_unknown_repository():
    with patch(
        "src.api.app.get_index_status",
        return_value="not_found",
    ):
        response = client.get("/index/status/unknown_repo")

    assert response.status_code == 404


def test_app_startup_recovers_interrupted_index_status():
    set_index_status("startup_queued", "queued")
    set_index_status("startup_running", "indexing")
    set_index_status("startup_completed", "completed")
    set_index_status("startup_failed", "failed")

    with TestClient(app):
        assert index_status_module.get_index_status("startup_queued") == "failed"
        assert index_status_module.get_index_status("startup_running") == "failed"
        assert index_status_module.get_index_status("startup_completed") == "completed"
        assert index_status_module.get_index_status("startup_failed") == "failed"


def test_app_startup_retries_durable_repository_deletion(monkeypatch):
    repository_indexes.mark_deleting("startup_deleting")
    monkeypatch.setattr("src.api.app.recover_repository_generations", lambda: None)
    monkeypatch.setattr("src.api.app.get_repo_lock", lambda name: nullcontext())
    with patch("src.api.app._finish_repository_deletion") as finish_deletion:
        with TestClient(app):
            pass

    finish_deletion.assert_called_once_with("startup_deleting")


def test_repositories_returns_repository_list():
    with patch(
        "src.api.app.load_repositories",
        return_value=["repo_a", "repo_b"],
    ):
        response = client.get("/repositories")

    assert response.status_code == 200
    assert response.json() == {
        "repositories": ["repo_a", "repo_b"],
    }


def test_repositories_returns_empty_list():
    with patch(
        "src.api.app.load_repositories",
        return_value=[],
    ):
        response = client.get("/repositories")

    assert response.status_code == 200
    assert response.json() == {
        "repositories": [],
    }


def test_repository_availability_distinguishes_registered_empty_and_usable():
    with (
        patch("src.api.app.load_repositories", return_value=["usable", "empty"]),
        patch(
            "src.api.app.repository_has_chunks",
            side_effect=[True, False],
        ),
    ):
        response = client.get("/repositories/availability")

    assert response.status_code == 200
    assert response.json() == {
        "repositories": [
            {"repository": "usable", "registered": True, "index_usable": True},
            {"repository": "empty", "registered": True, "index_usable": False},
        ]
    }


def test_repository_availability_returns_503_on_storage_error():
    with (
        patch("src.api.app.load_repositories", return_value=["sample_repo"]),
        patch(
            "src.api.app.repository_has_chunks",
            side_effect=RuntimeError("storage unavailable"),
        ),
    ):
        response = client.get("/repositories/availability")

    assert response.status_code == 503
    assert response.json()["detail"] == "ChromaDB unavailable."


def test_repository_availability_returns_503_when_collection_is_missing():
    with (
        patch("src.api.app.load_repositories", return_value=["sample_repo"]),
        patch(
            "src.api.app.repository_has_chunks",
            side_effect=LookupError("collection missing"),
        ),
    ):
        response = client.get("/repositories/availability")

    assert response.status_code == 503
    assert response.json()["detail"] == "ChromaDB unavailable."


def test_repository_listing_contract_is_unchanged():
    with patch("src.api.app.load_repositories", return_value=["repo-a"]):
        response = client.get("/repositories")

    assert response.status_code == 200
    assert response.json() == {"repositories": ["repo-a"]}


def test_repository_details_returns_live_counts_and_index_status():
    with (
        patch("src.api.app.load_repositories", return_value=["usable", "empty"]),
        patch("src.api.app.get_repository_chunk_count", side_effect=[12, 0]),
        patch("src.api.app.get_repository_file_count", side_effect=[3, 0]),
        patch("src.api.app.load_repository_state", side_effect=[{}, {}]),
        patch("src.api.app.get_index_status", side_effect=["completed", "not_found"]),
    ):
        response = client.get("/repositories/details")

    assert response.status_code == 200
    assert response.json() == {
        "repositories": [
            {
                "repository": "usable",
                "registered": True,
                "index_usable": True,
                "status": "completed",
                "file_count": 3,
                "chunk_count": 12,
            },
            {
                "repository": "empty",
                "registered": True,
                "index_usable": False,
                "status": "not_found",
                "file_count": 0,
                "chunk_count": 0,
            },
        ]
    }


def test_repository_details_returns_503_for_storage_errors():
    with (
        patch("src.api.app.load_repositories", return_value=["repo-a"]),
        patch(
            "src.api.app.get_repository_chunk_count",
            side_effect=LookupError("collection missing"),
        ),
    ):
        response = client.get("/repositories/details")

    assert response.status_code == 503
    assert response.json()["detail"] == "Repository storage unavailable."


def test_repository_details_returns_empty_list_without_opening_storage():
    with (
        patch("src.api.app.load_repositories", return_value=[]),
        patch("src.api.app.get_repository_chunk_count") as chunk_count,
    ):
        response = client.get("/repositories/details")

    assert response.status_code == 200
    assert response.json() == {"repositories": []}
    chunk_count.assert_not_called()


def test_cors_preflight_allows_configured_vite_origin():
    response = client.options(
        "/query",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cors_preflight_rejects_other_origins():
    response = client.options(
        "/query",
        headers={
            "Origin": "http://localhost:5174",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_delete_returns_404_for_unknown_repository():
    with patch(
        "src.api.app.load_repositories",
        return_value=[],
    ):
        response = client.delete("/repositories/unknown_repo")

    assert response.status_code == 404
    assert response.json()["detail"] == "Repository not found."


def test_delete_repository_success():
    with (
        patch(
            "src.api.app.load_repositories",
            return_value=["sample_repo"],
        ),
        patch("src.api.app.get_repo_lock"),
        patch("src.api.app.repository_indexes.mark_deleting") as mock_mark,
        patch("src.api.app._finish_repository_deletion") as mock_finish,
        patch("src.api.app.get_index_status", return_value="completed"),
        patch("src.api.app.clear_index_status") as mock_clear_status,
    ):
        response = client.delete("/repositories/sample_repo")

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "message": "Repository 'sample_repo' deleted successfully.",
    }
    mock_mark.assert_called_once_with("sample_repo")
    mock_finish.assert_called_once_with("sample_repo")


def test_delete_rejects_queued_indexing_and_preserves_status():
    with (
        patch("src.api.app.load_repositories", return_value=["sample_repo"]),
        patch("src.api.app.get_index_status", return_value="queued"),
        patch("src.api.app.delete_chunks_by_repository") as mock_chunks,
    ):
        response = client.delete("/repositories/sample_repo")

    assert response.status_code == 409
    mock_chunks.assert_not_called()


def test_delete_rejects_newly_queued_repository_before_persistent_membership():
    with (
        patch("src.api.app.load_repositories", return_value=[]),
        patch("src.api.app.get_index_status", return_value="queued"),
        patch("src.api.app.delete_chunks_by_repository") as mock_chunks,
    ):
        response = client.delete("/repositories/sample_repo")

    assert response.status_code == 409
    mock_chunks.assert_not_called()


def test_run_indexing_task_skips_deleted_queued_work(tmp_path, monkeypatch):
    from src.api.app import run_indexing_task
    monkeypatch.setenv("CODEBASE_ALLOWED_REPOSITORY_ROOTS", str(tmp_path))

    with (
        patch("src.api.app.get_repo_lock"),
        patch("src.api.app.get_index_status", return_value="not_found"),
        patch("src.api.app.index_codebase") as mock_index,
    ):
        run_indexing_task(str(tmp_path), "sample_repo")

    mock_index.assert_not_called()


def test_run_indexing_task_does_not_restore_failed_after_deletion(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("CODEBASE_ALLOWED_REPOSITORY_ROOTS", str(tmp_path))
    statuses = {"sample_repo": "queued"}
    lock = MagicMock()

    def get_status(repo_name):
        return statuses.get(repo_name, "not_found")

    def set_status(repo_name, status):
        statuses[repo_name] = status

    def delete_during_indexing(*args, **kwargs):
        statuses.pop("sample_repo", None)
        raise RuntimeError("index failed")

    monkeypatch.setattr("src.api.app.get_repo_lock", lambda name: lock)
    monkeypatch.setattr("src.api.app.get_index_status", get_status)
    monkeypatch.setattr("src.api.app.set_index_status", set_status)
    monkeypatch.setattr(
        "src.api.app.index_codebase",
        delete_during_indexing,
    )

    run_indexing_task(str(tmp_path), "sample_repo")

    assert statuses == {}
def test_delete_repository_returns_500_on_failure():
    with (
        patch(
            "src.api.app.load_repositories",
            return_value=["sample_repo"],
        ),
        patch("src.api.app.get_repo_lock"),
        patch(
            "src.api.app._finish_repository_deletion",
            side_effect=RuntimeError("Delete failed"),
        ),
    ):
        response = client.delete("/repositories/sample_repo")

    assert response.status_code == 500
    assert response.json()["detail"] == "Failed to delete repository."

@pytest.mark.parametrize(
    "repo_name",
    ["", ".", "..", "../outside", "nested/repo", r"nested\repo"],
)
def test_get_repo_lock_rejects_invalid_repository_name(repo_name):
    with pytest.raises(ValueError, match="Invalid repository name"):
        get_repo_lock(repo_name)


def test_api_and_indexer_use_the_same_repository_lock_helper():
    assert get_repo_lock is indexer.get_repository_lock


def test_query_rejects_query_longer_than_max_length():
    response = client.post(
        "/query",
        json={
            "query": "a" * 4001,
            "repository": "sample_repo",
        },
    )

    assert response.status_code == 422

def test_index_returns_409_when_repository_name_conflicts(tmp_path, monkeypatch):
    repo_path = tmp_path / "sample_repo"
    repo_path.mkdir()
    monkeypatch.setenv("CODEBASE_ALLOWED_REPOSITORY_ROOTS", str(tmp_path))

    with (
        patch("src.api.app.os.path.exists", return_value=True),
        patch("src.api.app.os.path.isdir", return_value=True),
        patch(
            "src.api.app.save_repository_path",
            side_effect=ValueError(
                "Repository name already belongs to a different path."
            ),
        ),
        patch("src.api.app.run_indexing_task") as mock_task,
    ):
        response = client.post(
            "/index",
            json={"repo_path": str(repo_path)},
        )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Repository name already belongs to a different path."
    )
    mock_task.assert_not_called()
